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
* Chat: anyone can hold Space and ask the robot a question or say "turn on the light".
* Everything is stored in data/edulink.db and data/session_log.csv.

* EduLink devices: when a student's device is online (phone page or ESP32, see core/hub.py)
  the question, the feedback, private nudges and chat go to that device. The laptop speaker
  and the Space bar keep working as a fallback, so a class can mix both.
"""

import csv
import json
import os
import subprocess
import threading
import time
from collections import deque
from datetime import timedelta

import numpy as np
import scipy.io.wavfile as wav
import sounddevice as sd
import keyboard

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
                 store=None, scheduler=None, clock=None, settings=None, hub=None):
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

        self.hub = hub                                   # DeviceHub or None
        self.histories = {}                              # chat history per student ("" = laptop)
        self.pending = None
        self.pending_lock = threading.RLock()
        self.qid = 0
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
    def _chat_reply(self, text, student=""):
        history = self.histories.setdefault(student, deque(maxlen=8))
        system = (
            "You are EduLink, a friendly classroom assistant robot. "
            f"Current lesson topic: {self._topic()}. "
            "Answer in at most two short spoken sentences. No markdown, no lists. "
            "If the student asks to turn the light or fan on or off, call the control_device tool. "
            "If the question is unrelated to learning, answer briefly and steer back to the lesson."
        )
        messages = [{"role": "system", "content": system}] + list(history) \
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
        history.append({"role": "user", "content": text})
        history.append({"role": "assistant", "content": reply})
        self._log("chat", student, f"{used}: {text[:80]}")
        return reply

    # ------------------------------------------------------------------ EduLink devices
    def _device_online(self, name):
        return self.hub is not None and name in self.hub.online()

    def _tell(self, name, payload):
        """Send a message to one student's device. False if the device is not online."""
        if self.hub is None:
            return False
        try:
            return self.hub.send(name, payload)
        except Exception as e:
            print("[device] send failed:", type(e).__name__, e)
            return False

    def _week_status(self, name):
        """What the device shows on its home screen: group, questions this week, next day."""
        today = self.clock.today()
        week = self.scheduler.week_key(today) if self.scheduler else ""
        out = {"type": "status", "tier": 2, "confident": False, "planned": 0, "answered": 0,
               "next_day": None, "lesson": self._topic(), "week": week}
        if self.store is None or not self.scheduler:
            return out
        t = self.store.tiers_get(week).get(name)
        if t:
            out["tier"], out["confident"] = t["tier"], bool(t["confident"])
        rows = [r for r in self.store.plan_rows(week) if r["student"] == name]
        out["planned"] = len(rows)
        out["answered"] = sum(1 for r in rows if r["status"] == "done")
        nxt = sorted(r["day"] for r in rows if r["status"] == "pending")
        out["next_day"] = nxt[0] if nxt else None
        return out

    def _handle_device_event(self, ev):
        """One message from a device: answer, chat, hello or bye."""
        t, name = ev.get("type"), ev.get("student", "")
        if t == "hello":
            self._log("device", name, f"online ({ev.get('device', '')})")
            if self.scheduler:
                self.scheduler.ensure_plan(self.clock.today())      # late joiner gets a plan now
            self._tell(name, self._week_status(name))
            return
        if t == "bye":
            self._log("device", name, "offline")
            return
        text = ev.get("text", "")
        if not text:
            return
        if t == "answer":
            with self.pending_lock:
                p = self.pending
                mine = (p and p["student"] == name
                        and (ev.get("qid") is None or ev.get("qid") == p.get("qid"))
                        and time.time() - p["asked_at"] <= self.settings.answer_timeout_s)
                if not mine:
                    self._tell(name, {"type": "say", "text": "That question has already closed."})
                    return
                print(f'{name} (device): "{text}"')
                try:
                    feedback = self._grade_answer(text)        # also sends feedback to the device
                except LLMUnavailable as e:
                    print("[brain] unavailable:", e)
                    self._tell(name, {"type": "say",
                                      "text": "My brain is offline for a moment, please try again."})
                    return
            if self.settings.speak_device_feedback:
                self.speak(f"{name}: {feedback}")
            self._tell(name, self._week_status(name))
            return
        if t == "chat":
            print(f'{name} (device): "{text}"')
            try:
                reply = self._chat_reply(text, student=name)
            except LLMUnavailable as e:
                print("[brain] unavailable:", e)
                reply = "My brain is offline for a moment, please try again."
            self._tell(name, {"type": "say", "text": reply})

    def device_loop(self):
        """Thread: consume messages coming from the EduLink devices."""
        if self.hub is None:
            return
        while self.running:
            try:
                ev = self.hub.events.get(timeout=1.0)
            except Exception:
                continue
            try:
                self._handle_device_event(ev)
            except Exception as e:
                print("[device] error:", type(e).__name__, e)

    def status(self):
        """Snapshot for the teacher page (/teacher)."""
        today = self.clock.today()
        week = self.scheduler.week_key(today) if self.scheduler else ""
        now = time.time()
        state = self._read_state()
        cam = {k.split("_")[0]: d.get("activity", "") for k, d in state.items()
               if d.get("timestamp") and now - d["timestamp"] <= STATE_MAX_AGE
               and not k.startswith("Student")}
        out = {"today": today.isoformat(), "week": week, "lesson": self._topic(),
               "camera_present": sorted(cam), "pending": None, "tiers": {}, "plan": [],
               "students_info": {}}
        with self.pending_lock:
            p = self.pending
            if p:
                out["pending"] = {"student": p["student"], "tier": p["tier"], "question": p["question"],
                                  "difficulty": p["difficulty"], "seconds": round(now - p["asked_at"])}
        if self.store is not None and self.scheduler:
            out["tiers"] = {k: {"tier": v["tier"], "confident": v["confident"]}
                            for k, v in self.store.tiers_get(week).items()}
            rows = self.store.plan_rows(week)
            out["plan"] = [r for r in rows if r["day"] == today.isoformat()] or rows[:20]
            for s in self.store.students():
                mine = [r for r in rows if r["student"] == s]
                out["students_info"][s] = {"planned": len(mine),
                                           "answered": sum(1 for r in mine if r["status"] == "done"),
                                           "activity": cam.get(s, "")}
        return out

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
        with self.pending_lock:
            self.qid += 1
            self.pending = {"row": row, "student": name, "tier": tier, "question": q, "topic": topic,
                            "asked_at": time.time(), "difficulty": difficulty, "qid": self.qid}
        self._log("question", name, f"[tier {tier} {difficulty}] {q}")
        on_device = self._tell(name, {"type": "question", "qid": self.qid, "text": q,
                                      "timeout_s": int(self.settings.answer_timeout_s),
                                      "difficulty": difficulty, "tier": tier})
        how = "Answer on your EduLink device." if on_device else "Hold the space bar to answer."
        self.speak(f"{name}, quick question. {q} {how}")

    def _grade_answer(self, text):
        with self.pending_lock:
            return self._grade_locked(text)

    def _grade_locked(self, text):
        p = self.pending
        if p is None:
            return "That question has already closed."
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
        self._tell(p["student"], {"type": "feedback", "qid": p.get("qid"), "verdict": verdict,
                                  "text": feedback})
        return feedback

    def _expire_pending(self, now):
        with self.pending_lock:
            p = self.pending
            if not (p and now - p["asked_at"] > self.settings.answer_timeout_s):
                return
            self._log("no_answer", p["student"], p["question"])
            self._tell(p["student"], {"type": "timeout", "qid": p.get("qid")})
            today = self.clock.today()
            if self.store is not None:
                week = self.scheduler.week_key(today) if self.scheduler else ""
                self.store.record_question(today.isoformat(), week, p["student"], p["topic"],
                                           p["difficulty"], p["question"], "", "no_answer", None)
            if self.scheduler:
                self.scheduler.mark_no_answer(p["row"])
            self.pending = None

    # ------------------------------------------------------------------ push-to-talk loop
    def listen_and_reply(self):
        path = "data/temp_audio.wav"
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
                if not frames:
                    continue
                audio = np.concatenate(frames, axis=0)
                if len(audio) / SAMPLE_RATE < MIN_AUDIO_SECONDS:
                    continue
                wav.write(path, SAMPLE_RATE, audio)
                text = transcribe(path)
                if not text:
                    print("(nothing heard)")
                    continue
                print(f'You: "{text}"')
                self._handle_utterance(text)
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
            if self.hub is not None:
                present |= self.hub.online()               # a device online counts as present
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
                text = ALERTS[reason].format(name=name)
                mode = self.settings.alert_mode
                on_device = mode in ("device", "both") and \
                    self._tell(name, {"type": "alert", "reason": reason, "text": text})
                if mode == "both" or not on_device:
                    self.speak(text)
                return

    def monitor_vision_state(self):
        while self.running:
            try:
                self._monitor_step()
            except Exception as e:
                print("[monitor] error:", type(e).__name__, e)
            time.sleep(0.5)
