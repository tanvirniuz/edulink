"""
EduLink voice agent, version 2: scheduled questions + tiers.

What it does
------------
* Alerts: short spoken reminders when a student is sleepy, on a phone, looking away or laughing
  (with a cooldown so it never nags).
* Scheduled questions: the Scheduler decides WHO is due this week. The agent asks them
  when they are present, spaced by `min_gap_s`, then grades the spoken answer with the AI.
* Tier-based care: tier 3 students get an easier starting level, warmer feedback, a hint and the
  correct answer in simple words. Tier 1 gets short feedback.
* Chat: anyone can just speak (hands-free) and ask the robot a question or say "turn on the light".
* Everything is stored in data/edulink.db and data/session_log.csv.

For the prototype the mic and speaker are the laptop's (push-to-talk with Space). Later each
EduLink device will replace speak() and the recording step, nothing else has to change.
"""

import csv
import json
import os
import subprocess
import queue
import threading
import time
from collections import deque
from datetime import timedelta

import numpy as np
import scipy.io.wavfile as wav
import sounddevice as sd

try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

from core.llm import LLMClient, LLMUnavailable, transcribe
from core.devices import TOOLS, execute_tool_call
from core.config import Clock, make_settings

ALERT_COOLDOWN = 20.0       # seconds between spoken alerts per student
STATE_MAX_AGE = 3.0         # ignore vision data older than this
MIN_AUDIO_SECONDS = 0.4
SAMPLE_RATE = 16000

# ---- hands-free listening (voice activity detection)
LISTEN_MODE = os.getenv("EDULINK_LISTEN", "always").lower()   # "always" or "space"
WAKE_WORDS = [w.strip().lower() for w in os.getenv("EDULINK_WAKE", "").split(",") if w.strip()]
BLOCK_S = 0.03              # audio block length
VAD_MIN_ABS = 0.012         # speech level never below this (0..1 scale)
VAD_NOISE_MULT = 3.0        # speech must be this many times louder than the room noise
START_BLOCKS = 4            # ~120 ms of speech to start a phrase
END_SILENCE_S = 0.9         # silence that ends a phrase
MAX_PHRASE_S = 15.0
PREROLL_BLOCKS = 10         # keep ~300 ms before the start so the first word is not cut
# Speech-to-text often invents these from silence or noise: ignore them
JUNK_PHRASES = {"you", "thank you", "thanks", "thank you.", "thanks for watching", "bye", "okay",
                "uh", "um", "hmm", "mm", "the", "so", "yeah", "."}


class Segmenter:
    """Cuts a continuous microphone stream into spoken phrases (energy based, no extra install)."""

    def __init__(self, rate=SAMPLE_RATE):
        self.block = int(rate * BLOCK_S)
        self.noise = 0.01
        self.pre = deque(maxlen=PREROLL_BLOCKS)
        self.buf = []
        self.speaking = False
        self.voiced = 0
        self.silent = 0

    def reset(self):
        self.pre.clear()
        self.buf = []
        self.speaking = False
        self.voiced = self.silent = 0

    def feed(self, block):
        """block: int16 array. Returns a finished phrase (int16 array) or None."""
        x = block.astype(np.float32) / 32768.0
        level = float(np.sqrt(np.mean(x * x))) if len(x) else 0.0
        loud = level > max(VAD_MIN_ABS, self.noise * VAD_NOISE_MULT)
        if not self.speaking:
            if not loud:                                   # learn the room noise only from quiet blocks
                self.noise = 0.95 * self.noise + 0.05 * level
            self.pre.append(block)
            self.voiced = self.voiced + 1 if loud else 0
            if self.voiced >= START_BLOCKS:
                self.speaking = True
                self.buf = list(self.pre)
                self.silent = 0
            return None
        self.buf.append(block)
        self.silent = 0 if loud else self.silent + 1
        too_long = len(self.buf) * BLOCK_S >= MAX_PHRASE_S
        if self.silent * BLOCK_S >= END_SILENCE_S or too_long:
            audio = np.concatenate(self.buf, axis=0)
            self.reset()
            return audio
        return None

ALERTS = {
    "sleepy": "{name}, you look sleepy. Please sit up and stay with us.",
    "phone": "{name}, please put your phone away.",
    "away": "{name}, please look back to the lesson.",
    "laughing": "{name}, let's refocus on the lesson, please.",
}

CARE_STYLE = {
    1: "Keep the feedback short and positive.",
    2: "Keep the feedback friendly and brief.",
    3: ("This student needs extra support: be especially warm and encouraging, give one short hint, "
        "and explain the correct answer in very simple words."),
}


class VoiceAgent:
    def __init__(self, api_key=None, data_file="data/classroom_state.json",
                 lesson_file="data/lesson.txt", alert_unknown=False,
                 store=None, scheduler=None, clock=None, settings=None):
        if api_key and not os.getenv("GROQ_API_KEY"):
            os.environ["GROQ_API_KEY"] = api_key
        self.llm = LLMClient()
        self.data_file = data_file
        self.lesson_file = lesson_file
        self.alert_unknown = alert_unknown
        self.settings = settings or make_settings(False)
        self.clock = clock or Clock(self.settings)
        self.store = store
        self.scheduler = scheduler
        self.log_file = "data/session_log.csv"

        self.running = True
        self.is_speaking = False
        self.speak_lock = threading.Lock()
        self.log_lock = threading.Lock()

        self.history = deque(maxlen=8)
        self.pending = None
        self.recent_questions = deque(maxlen=20)
        self.last_alert = {}
        self.last_asked = {}
        self.started = time.time()
        self.last_scheduled = 0.0
        self.last_plan_check = 0.0
        os.makedirs("data", exist_ok=True)

    # ------------------------------------------------------------------ helpers
    def _topic(self):
        try:
            with open(self.lesson_file, "r", encoding="utf-8") as f:
                t = f.read().strip()
                if t:
                    return t[:300]
        except OSError:
            pass
        return "general school knowledge"

    def _log(self, event, student="", detail=""):
        try:
            new = not os.path.exists(self.log_file)
            with self.log_lock, open(self.log_file, "a", newline="", encoding="utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["time", "student", "event", "detail"])
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), student, event, detail])
        except OSError as e:
            print("[log] failed:", e)

    @staticmethod
    def _parse_json(text):
        try:
            return json.loads(text)
        except Exception:
            a, b = text.find("{"), text.rfind("}")
            if a != -1 and b > a:
                try:
                    return json.loads(text[a:b + 1])
                except Exception:
                    pass
        return {}

    # ------------------------------------------------------------------ speech out
    def speak(self, text):
        clean = " ".join(str(text).split())[:400]
        if not clean:
            return
        with self.speak_lock:
            self.is_speaking = True
            print(f'\nEduLink: "{clean}"\n')
            try:
                if os.name == "nt":
                    ps = ("Add-Type -AssemblyName System.Speech; "
                          "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                          "$s.Rate = -1; $s.Speak($env:EDULINK_TEXT)")
                    env = dict(os.environ, EDULINK_TEXT=clean)
                    subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                   env=env, timeout=60, check=False)
                # Later: send this audio to the student's EduLink device instead.
            except Exception as e:
                print("[speak] failed:", type(e).__name__, e)
            finally:
                time.sleep(0.3)
                self.is_speaking = False

    # ------------------------------------------------------------------ free chat
    def _chat_reply(self, text):
        system = (
            "You are EduLink, a friendly classroom assistant robot. "
            f"Current lesson topic: {self._topic()}. "
            "Answer in at most two short spoken sentences. No markdown, no lists. "
            "If the student asks to turn the light or fan on or off, call the control_device tool. "
            "If the question is unrelated to learning, answer briefly and steer back to the lesson."
        )
        messages = [{"role": "system", "content": system}] + list(self.history) \
            + [{"role": "user", "content": text}]
        msg, used = self.llm.chat(messages, tools=TOOLS, max_tokens=500)

        results = []
        calls = getattr(msg, "tool_calls", None) or []
        if calls and any(w in text.lower() for w in ("light", "lamp", "fan")):
            for call in calls[:2]:
                results.append(execute_tool_call(call.function.name, call.function.arguments))
        reply = " ".join(results) if results else (msg.content or "").strip()
        if not reply:
            reply = "Sorry, could you say that again?"
        self.history.append({"role": "user", "content": text})
        self.history.append({"role": "assistant", "content": reply})
        self._log("chat", "", f"{used}: {text[:80]}")
        return reply

    # ------------------------------------------------------------------ scheduled questions
    def _difficulty_for(self, name, tier):
        if self.store is not None:
            today = self.clock.today()
            start = (today - timedelta(days=self.settings.lookback_days)).isoformat()
            total, n = self.store.perf(name, start, today.isoformat())
            if n >= 2:
                acc = total / n
                return "easy" if acc < 0.45 else "hard" if acc > 0.8 else "medium"
        return "easy" if tier == 3 else "medium"

    def ask_question(self, row):
        name, tier = row["student"], row["tier"]
        difficulty = self._difficulty_for(name, tier)
        topic = self._topic()
        avoid = "; ".join(list(self.recent_questions)[-5:]) or "none"
        prompt = (f"Write ONE {difficulty} spoken quiz question for a student about: {topic}. "
                  "Maximum 20 words, open-ended (not yes/no). "
                  f"Do not repeat these: {avoid}. Output only the question.")
        try:
            msg, used = self.llm.chat([{"role": "user", "content": prompt}], max_tokens=300)
            q = (msg.content or "").strip().strip('"')
        except LLMUnavailable as e:
            print("[question] brain unavailable:", e)
            q = ""
        if not q:
            if self.scheduler:
                self.scheduler.release(row)            # try again later, nothing is lost
            return
        self.last_asked[name] = time.time()
        self.recent_questions.append(q)
        self.pending = {"row": row, "student": name, "tier": tier, "question": q, "topic": topic,
                        "asked_at": time.time(), "difficulty": difficulty}
        self._log("question", name, f"[tier {tier} {difficulty}] {q}")
        self.speak(f"{name}, quick question. {q} Please answer now.")

    def _grade_answer(self, text):
        p = self.pending
        prompt = (
            f"Lesson topic: {p['topic']}\nQuestion: {p['question']}\n"
            f"Student answer (speech-to-text, may contain small errors): {text}\n\n"
            f"{CARE_STYLE.get(p['tier'], CARE_STYLE[2])}\n"
            'Reply with JSON only: {"verdict": "correct" | "partial" | "incorrect", '
            '"feedback": "one or two short spoken sentences; state the right answer if not fully correct"}'
        )
        msg, used = self.llm.chat([{"role": "user", "content": prompt}],
                                  json_mode=True, max_tokens=400, temperature=0.0)
        data = self._parse_json(msg.content or "")
        verdict = str(data.get("verdict", "incorrect")).lower()
        if verdict not in ("correct", "partial", "incorrect"):
            verdict = "incorrect"
        feedback = str(data.get("feedback", "")).strip() or \
            {"correct": "Correct, well done!", "partial": "Almost there.",
             "incorrect": "Not quite. Let's review it together."}[verdict]
        score = {"correct": 1.0, "partial": 0.5, "incorrect": 0.0}[verdict]
        self.pending = None                              # only cleared after a successful grade
        today = self.clock.today()
        if self.store is not None:
            week = self.scheduler.week_key(today) if self.scheduler else ""
            self.store.record_question(today.isoformat(), week, p["student"], p["topic"],
                                       p["difficulty"], p["question"], text[:500], verdict, score)
        if self.scheduler:
            self.scheduler.mark_done(p["row"])
        self._log("answer", p["student"], f"{verdict} | Q: {p['question']} | A: {text[:120]}")
        return feedback

    def _expire_pending(self, now):
        p = self.pending
        if p and now - p["asked_at"] > self.settings.answer_timeout_s:
            self._log("no_answer", p["student"], p["question"])
            today = self.clock.today()
            if self.store is not None:
                week = self.scheduler.week_key(today) if self.scheduler else ""
                self.store.record_question(today.isoformat(), week, p["student"], p["topic"],
                                           p["difficulty"], p["question"], "", "no_answer", None)
            if self.scheduler:
                self.scheduler.mark_no_answer(p["row"])
            self.pending = None

    # ------------------------------------------------------------------ listening loops
    def _process_audio(self, audio):
        if len(audio) / SAMPLE_RATE < MIN_AUDIO_SECONDS:
            return
        wav.write("data/temp_audio.wav", SAMPLE_RATE, audio)
        text = transcribe("data/temp_audio.wav")
        if not text:
            print("(nothing heard)")
            return
        clean = text.strip().lower().strip(" .!?,")
        if clean in JUNK_PHRASES or len(clean) < 3:
            return
        print(f'You: "{text}"')
        if WAKE_WORDS and not self.pending:
            if not any(w in clean for w in WAKE_WORDS):
                print(f"(ignored: say one of {WAKE_WORDS} first)")
                return
        self._handle_utterance(text)

    def listen_and_reply(self):
        if LISTEN_MODE == "space":
            return self._listen_space()
        return self._listen_always()

    def _listen_always(self):
        """Hands-free: always listening, replies whenever someone finishes speaking."""
        seg = Segmenter()
        q = queue.Queue(maxsize=400)

        def cb(indata, frames, t, status):
            try:
                q.put_nowait(indata[:, 0].copy())
            except queue.Full:
                pass

        print("Hands-free mode: just speak, EduLink listens all the time."
              + (f" Say {WAKE_WORDS} first." if WAKE_WORDS else ""))
        while self.running:
            try:
                with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                    blocksize=seg.block, callback=cb):
                    while self.running:
                        try:
                            block = q.get(timeout=0.5)
                        except queue.Empty:
                            continue
                        if self.is_speaking:               # do not listen to our own voice
                            seg.reset()
                            while not q.empty():
                                q.get_nowait()
                            continue
                        audio = seg.feed(block)
                        if audio is not None:
                            self._process_audio(audio)
                            seg.reset()
                            while not q.empty():           # drop audio recorded while thinking/speaking
                                q.get_nowait()
            except Exception as e:
                print("[listen] error:", type(e).__name__, e, "(retrying in 2 s)")
                time.sleep(2.0)

    def _listen_space(self):
        """Old push-to-talk mode: hold Space (set EDULINK_LISTEN=space)."""
        import keyboard
        while self.running:
            try:
                keyboard.wait("space")
                if self.is_speaking:
                    while keyboard.is_pressed("space"):
                        time.sleep(0.05)
                    continue
                frames = []
                print("\nListening... (release Space to finish)")
                with sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                    callback=lambda indata, *_: frames.append(indata.copy())):
                    while keyboard.is_pressed("space"):
                        time.sleep(0.04)
                if frames:
                    self._process_audio(np.concatenate(frames, axis=0))
            except Exception as e:
                print("[listen] error:", type(e).__name__, e)
                time.sleep(0.5)

    def _handle_utterance(self, text):
        try:
            if self.pending and time.time() - self.pending["asked_at"] <= self.settings.answer_timeout_s:
                reply = self._grade_answer(text)
            else:
                self.pending = None
                reply = self._chat_reply(text)
        except LLMUnavailable as e:
            print("[brain] unavailable:", e)
            reply = "Sorry, my brain is offline for a moment. Please try again."
        self.speak(reply)

    # ------------------------------------------------------------------ vision monitor
    def _read_state(self):
        try:
            with open(self.data_file, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            return {}

    @staticmethod
    def _reason(d):
        if d.get("is_sleepy"):
            return "sleepy"
        act = d.get("activity", "")
        if "Phone" in act:
            return "phone"
        if "Looking Away" in act:
            return "away"
        if "Laughing" in act:
            return "laughing"
        return None

    def _monitor_step(self):
        now = time.time()
        self._expire_pending(now)
        if self.is_speaking or self.pending:
            return

        if self.scheduler and now - self.last_plan_check >= 30:
            self.last_plan_check = now
            self.scheduler.ensure_plan(self.clock.today())

        state = self._read_state()
        fresh = {}
        for key, d in state.items():
            ts = d.get("timestamp")
            if ts is not None and now - ts <= STATE_MAX_AGE:
                fresh[key.split("_")[0]] = d

        # 1) scheduled question
        if (self.scheduler and now - self.started >= self.settings.first_question_delay_s
                and now - self.last_scheduled >= self.settings.min_gap_s):
            present = {n for n in fresh if not n.startswith("Student")}
            distracted = {n for n, d in fresh.items() if self._reason(d)}
            recent = {n for n, t in self.last_asked.items()
                      if now - t < self.settings.student_retry_gap_s}
            row = self.scheduler.next_due(present, prefer=distracted, exclude=recent,
                                          today=self.clock.today())
            if row:
                self.last_scheduled = now
                self.ask_question(row)
                return

        # 2) alerts
        for name, d in fresh.items():
            if name.startswith("Student") and not self.alert_unknown:
                continue
            reason = self._reason(d)
            if reason and now - self.last_alert.get(name, 0) >= ALERT_COOLDOWN:
                self.last_alert[name] = now
                self._log("alert", name, reason)
                self.speak(ALERTS[reason].format(name=name))
                return

    def monitor_vision_state(self):
        while self.running:
            try:
                self._monitor_step()
            except Exception as e:
                print("[monitor] error:", type(e).__name__, e)
            time.sleep(0.5)
