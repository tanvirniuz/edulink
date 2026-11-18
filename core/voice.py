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

import tempfile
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
from core.esp_link import ascii_text

WARN_SECONDS = 10          # device: red blink + vibration this long, then the robot asks a question
ATTEND_WINDOW = 20         # seconds the student has to press button 3
MAX_REC_SECONDS = 30       # one spoken answer / question is cut after this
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
                 store=None, scheduler=None, clock=None, settings=None, link=None, hub=None,
                 topic=None, context_db=None, use_lesson_file=False):
        if api_key and not os.getenv("GROQ_API_KEY"):
            os.environ["GROQ_API_KEY"] = api_key
        self.llm = LLMClient()
        self.data_file = data_file
        self.lesson_file = lesson_file
        self.lesson_topic = topic
        self.context_db = context_db
        self.use_lesson_file = use_lesson_file
        self.alert_unknown = alert_unknown
        self.settings = settings or make_settings(False)
        self.clock = clock or Clock(self.settings)
        self.store = store
        self.scheduler = scheduler
        self.log_file = "data/session_log.csv"
        self.link = link                 # (stage 1 screen link, not used with the device hub)
        self.hub = hub                   # EduLink student devices (stage 2)
        self.warn = {}                   # name -> {"since", "escalated", "dev"}
        self.attendance = None
        self._rec = None
        self._rec_seq = 0
        self._rec_lock = threading.Lock()
        self._device_work = threading.Lock()
        if hub is not None:
            hub.on_audio = self.receive_device_audio
            hub.on_button = self.on_device_button
            hub.on_teacher = self.on_teacher_command
        self._tts_proc = None
        if link is not None:
            link.on_button = self.handle_button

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
        from core.lesson_context import active_lesson_topic
        db = getattr(self, 'context_db', None)
        if db:
            current = active_lesson_topic(db)
            if current:
                return current
        explicit = getattr(self, 'lesson_topic', None)
        if explicit:
            return explicit
        if not getattr(self, 'use_lesson_file', False):
            return ''
        try:
            with open(self.lesson_file, "r", encoding="utf-8") as f:
                t = f.read().strip()
                if t:
                    return t[:300]
        except OSError:
            pass
        return ''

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
    def _show(self, state=None, text=None):
        if self.link is not None:
            self.link.set(state, text)

    def _idle_state(self):
        return "STANDBY" if (self.link is not None and self.link.gated()) else "LISTENING"

    def stop_speaking(self):
        p = self._tts_proc
        if p is not None and p.poll() is None:
            try:
                p.terminate()
            except OSError:
                pass

    def handle_button(self, btn):
        if btn == 1:                                         # start / activate
            if self.link is not None:
                self.link.active = True
            self.speak("The AI voice system activated. If you have an inquiry, tell here.",
                       display="The AI voice system activated, if you have inquiry tell here.")
        elif btn == 2:                                       # stop
            self.stop_speaking()
            if self.link is not None:
                self.link.active = False
            self._show("STANDBY", "Stopped. Press button 1 to talk again.")
            self._log("button", "", "stop")

    def speak(self, text, display=None):
        clean = " ".join(str(text).split())[:400]
        if not clean:
            return
        with self.speak_lock:
            self.is_speaking = True
            self._show("SPEAKING", display or clean)
            print(f'\nEduLink: "{clean}"\n')
            try:
                if os.name == "nt":
                    ps = ("Add-Type -AssemblyName System.Speech; "
                          "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
                          "$s.Rate = -1; $s.Speak($env:EDULINK_TEXT)")
                    env = dict(os.environ, EDULINK_TEXT=clean)
                    self._tts_proc = subprocess.Popen(["powershell", "-NoProfile", "-Command", ps],
                                                      env=env)
                    try:
                        self._tts_proc.wait(timeout=60)
                    except subprocess.TimeoutExpired:
                        self._tts_proc.kill()
                # Later: send this audio to the student's EduLink device instead.
            except Exception as e:
                print("[speak] failed:", type(e).__name__, e)
            finally:
                self._tts_proc = None
                time.sleep(0.3)
                self.is_speaking = False
                if self.link is not None and self.link.state == "SPEAKING":
                    self.link.set(self._idle_state(), None)      # keep the text on screen

    # ------------------------------------------------------------------ free chat
    def _execute_hardware_tool(self, name, raw_arguments, dev):
        if self.hub is None or dev is None:
            return "Use the EduLink device microphone to control its lights or speaker."
        try:
            args = json.loads(raw_arguments) if isinstance(raw_arguments, str) else dict(raw_arguments)
        except (TypeError, ValueError):
            return "I didn't understand that device command."

        if name == "control_led":
            led = str(args.get("led", "")).strip().lower()
            action = str(args.get("action", "")).strip().lower()
            if led not in {"all", "red", "yellow", "green", "blue", "orange"} or action not in {"on", "off"}:
                return "I can control the five EduLink lights."
            self.hub.send(dev, "led", 0, f"{led}:{action}")
            target = "all five lights" if led == "all" else f"the {led} light"
            return f"Turning {target} {action}."

        if name == "play_tune":
            from core.music import melody_pcm, tune_name
            tune = str(args.get("tune", "")).strip().lower()
            try:
                pcm = melody_pcm(tune)
                display_name = tune_name(tune)
            except ValueError:
                return "That tune isn't built in. Try Twinkle Twinkle, Ode to Joy, or Mary Had a Little Lamb."
            try:
                self.hub.play_pcm(dev, pcm)
            except (OSError, ValueError) as exc:
                print("[device music]", type(exc).__name__, exc)
                return "I couldn't start the music on your EduLink device."
            return f"Playing {display_name}."

        return "I can't do that with this device."

    def _chat_reply(self, text, dev=None):
        system = (
            "You are EduLink, a friendly classroom assistant robot. "
            f"Current lesson topic: {self._topic()}. "
            "Answer in at most two short spoken sentences. No markdown, no lists. "
            "For an explicit request to turn the EduLink red, yellow, green, blue or orange LED "
            "on or off, or all five on or off, call control_led. "
            "For an explicit request to play music, call play_tune using only a built-in tune: "
            "Twinkle Twinkle, Ode to Joy, or Mary Had a Little Lamb. "
            "If they request an unavailable tune, ask them to choose one of those. "
            "If the student asks to turn a classroom light or fan on or off, call control_device. "
            "Answer the student's current question directly, even when it is unrelated to the lesson. "
            "Use the lesson topic only when it is relevant; do not steer unrelated questions back to it. "
            "Do not repeat an earlier answer when the student asks a different question."
        )
        messages = [{"role": "system", "content": system}] + list(self.history) \
            + [{"role": "user", "content": text}]
        msg, used = self.llm.chat(messages, tools=TOOLS, max_tokens=500)

        results = []
        calls = getattr(msg, "tool_calls", None) or []
        lower = text.lower()
        explicit_action = any(w in lower for w in ("turn", "switch", "set", "make", "play", "start"))
        led_request = explicit_action and any(
            w in lower for w in ("light", "lights", "led", "red", "yellow", "green", "blue", "orange")
        )
        music_request = explicit_action and any(
            w in lower for w in ("music", "song", "tune", "melody", "twinkle", "ode to joy", "mary had")
        )
        if calls:
            for call in calls[:2]:
                name = call.function.name
                if name == "control_led" and led_request:
                    results.append(self._execute_hardware_tool(name, call.function.arguments, dev))
                elif name == "play_tune" and music_request:
                    results.append(self._execute_hardware_tool(name, call.function.arguments, dev))
                elif name == "control_device" and any(w in lower for w in ("light", "lamp", "fan")):
                    results.append(execute_tool_call(name, call.function.arguments))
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
        if not topic:
            self._log('question_skipped', name, 'No active lesson or explicitly selected topic')
            if self.scheduler and not row.get('adhoc'):
                self.scheduler.release(row)
            return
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
            if self.scheduler and not row.get("adhoc"):
                self.scheduler.release(row)            # try again later, nothing is lost
            return
        self.last_asked[name] = time.time()
        self.recent_questions.append(q)
        self.pending = {"row": row, "student": name, "tier": tier, "question": q, "topic": topic,
                        "asked_at": time.time(), "difficulty": difficulty}
        self._log("question", name, f"[tier {tier} {difficulty}] {q}")
        dev = self.hub.dev_for(name) if self.hub is not None else None
        if dev:
            self.hub.send(dev, "ask", 0, q)            # yellow light + the question on the OLED
            duration = self._device_say(dev, f"{name}, quick question. {q} Press button 1 to answer.")
            self.pending["asked_at"] = time.time() + duration + 1
        else:
            self.speak(f"{name}, quick question. {q} Please answer now.")

    def _device_say(self, dev, text):
        try:
            return self.hub.say(dev, text)
        except Exception as exc:
            print("[device speech]", type(exc).__name__, exc)
            self.hub.send(dev, "msg", 0, "Speech failed: " + text)
            return 0

    def receive_device_audio(self, dev, body):
        if not self._device_work.acquire(blocking=False):
            return False
        print(f"[device audio] received {len(body)} WAV bytes from {dev}; transcribing")
        def work():
            try:
                with tempfile.TemporaryDirectory() as folder:
                    path = os.path.join(folder, "answer.wav")
                    with open(path, "wb") as audio:
                        audio.write(body)
                    text = transcribe(path)
                if not text.strip():
                    print("[device audio] empty transcript; check INMP441 capture and STT provider configuration")
                    self.hub.send(dev, "feedback", 0, "Nothing heard. Press 1 and try again.")
                    self._device_say(dev, "I did not hear you. Please try again.")
                else:
                    print(f"[device audio] transcription succeeded ({len(text)} characters)")
                    self._handle_utterance(text, speaker=self.hub.name_of(dev), dev=dev)
            except Exception as exc:
                print("[device audio]", type(exc).__name__, exc)
                self.hub.send(dev, "feedback", 0, "Processing failed. Please try again.")
            finally:
                self._device_work.release()
        threading.Thread(target=work, daemon=True).start()
        return True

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
        if self.scheduler and not p["row"].get("adhoc"):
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
            if self.scheduler and not p["row"].get("adhoc"):
                self.scheduler.mark_no_answer(p["row"])
            self.pending = None

    # ------------------------------------------------------------------ listening loops
    def _process_audio(self, audio):
        if len(audio) / SAMPLE_RATE < MIN_AUDIO_SECONDS:
            return
        wav.write("data/temp_audio.wav", SAMPLE_RATE, audio)
        self._show("THINKING", "Thinking...")
        text = transcribe("data/temp_audio.wav")
        if not text:
            print("(nothing heard)")
            self._show(self._idle_state(), "I did not hear anything. Please try again.")
            return
        clean = text.strip().lower().strip(" .!?,")
        if clean in JUNK_PHRASES or len(clean) < 3:
            self._show(self._idle_state(), None)
            return
        print(f'You: "{text}"')
        if WAKE_WORDS and not self.pending:
            if not any(w in clean for w in WAKE_WORDS):
                print(f"(ignored: say one of {WAKE_WORDS} first)")
                self._show(self._idle_state(), None)
                return
        self._handle_utterance(text)

    def listen_and_reply(self):
        if LISTEN_MODE == "space":
            return self._listen_space()
        return self._listen_always()

    def _device_controls_mic(self):
        return self.hub is not None and self.hub.any_connected()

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
                        if self._device_controls_mic():
                            seg.reset()
                            while not q.empty():
                                q.get_nowait()
                            continue
                        if self.is_speaking:               # do not listen to our own voice
                            seg.reset()
                            while not q.empty():
                                q.get_nowait()
                            continue
                        if self.link is not None and self.link.gated() and not self.pending:
                            seg.reset()                    # standby: wait for button 1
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
                if self._device_controls_mic():
                    time.sleep(0.1)
                    continue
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

    def _handle_utterance(self, text, speaker=None, dev=None):
        self._show("THINKING", f"You: {text}")
        try:
            mine = (self.pending and (speaker is None or self.pending["student"] == speaker)
                    and time.time() - self.pending["asked_at"] <= self.settings.answer_timeout_s)
            if mine:
                reply = self._grade_answer(text)
            else:
                if speaker is None:
                    self.pending = None
                reply = self._chat_reply(text, dev=dev)
        except LLMUnavailable as e:
            print("[brain] unavailable:", e)
            reply = "Sorry, my brain is offline for a moment. Please try again."
        if dev and self.hub is not None:
            self.hub.send(dev, "feedback", 0, reply)      # orange off + feedback on the OLED
        if dev and self.hub is not None:
            self._device_say(dev, reply)
        else:
            self.speak(reply, display=f"You: {text}\nAI: {reply}")

    # ------------------------------------------------------------------ student devices
    def on_device_button(self, dev, b):
        name = self.hub.name_of(dev)
        print(f"[device] {dev} ({name}) button {b}")
        if b == 1:
            if self.pending and self.pending["student"] == name:
                self.pending["asked_at"] = time.time()
        elif b == 2:
            pass  # Recording is uploaded by the ESP32, not the laptop microphone.
        elif b == 3:
            self._attendance_press(dev, name)

    def _rec_start(self, dev, name):
        with self._rec_lock:
            if self._rec is not None:
                if self._rec["dev"] != dev:
                    self.hub.send(dev, "msg", 0, "The robot is listening to someone else. Wait, then press 1 again.")
                return
            frames = []
            try:
                stream = sd.InputStream(samplerate=SAMPLE_RATE, channels=1, dtype="int16",
                                        callback=lambda indata, *_: frames.append(indata.copy()))
                stream.start()
            except Exception as e:
                print("[device] microphone error:", type(e).__name__, e)
                self.hub.send(dev, "msg", 0, "The robot microphone has a problem.")
                return
            self._rec_seq += 1
            rid = self._rec_seq
            self._rec = {"id": rid, "dev": dev, "name": name, "frames": frames, "stream": stream}
        if self.pending and self.pending["student"] == name:
            self.pending["asked_at"] = time.time()          # the answer time starts when the mic opens
        t = threading.Timer(MAX_REC_SECONDS, self._rec_stop, args=(dev, name, rid))
        t.daemon = True
        t.start()

    def _rec_stop(self, dev, name, rid=None):
        with self._rec_lock:
            r = self._rec
            if r is None or r["dev"] != dev or (rid is not None and r["id"] != rid):
                return
            self._rec = None
        try:
            r["stream"].stop()
            r["stream"].close()
        except Exception:
            pass
        sorry = "I did not hear anything. Please press 1 and try again."
        if not r["frames"]:
            self.hub.send(dev, "feedback", 0, sorry)
            return
        audio = np.concatenate(r["frames"], axis=0)
        if len(audio) / SAMPLE_RATE < MIN_AUDIO_SECONDS:
            self.hub.send(dev, "feedback", 0, sorry)
            return
        path = f"data/rec_{dev}.wav"
        wav.write(path, SAMPLE_RATE, audio)
        try:
            text = transcribe(path)
        except Exception as e:
            print("[device] speech-to-text error:", type(e).__name__, e)
            text = ""
        clean = (text or "").strip().lower().strip(" .!?,")
        if not clean or clean in JUNK_PHRASES or len(clean) < 3:
            self.hub.send(dev, "feedback", 0, sorry)
            return
        print(f'{name}: "{text}"')
        self._handle_utterance(text, speaker=name, dev=dev)

    def start_attendance(self):
        devs = self.hub.connected_ids()
        self.attendance = {"start": time.time(), "window": ATTEND_WINDOW, "pressed": {},
                           "sent": list(devs), "closed": False}
        for d in devs:
            self.hub.send(d, "attend", ATTEND_WINDOW)
        self._log("attendance_start", "", f"{len(devs)} device(s)")
        for dev in devs:
            self._device_say(dev, "Attendance. Please press button 3 on your device.")

    def _attendance_press(self, dev, name):
        a = self.attendance
        now = time.time()
        if not a or a["closed"] or now - a["start"] > a["window"] + 2:
            self._log("attendance_press_late", name, "outside the attendance window")
            return
        a["pressed"][dev] = now
        self.hub.send(dev, "present")
        seen = name in {k.split("_")[0] for k, d in self._read_state().items()
                        if d.get("timestamp") and now - d["timestamp"] <= STATE_MAX_AGE}
        self._log("attendance_present", name,
                  "camera sees the student" if seen else "camera does NOT see this student (check for a proxy press)")

    def _attendance_tick(self, now):
        a = self.attendance
        if a and not a["closed"] and now - a["start"] > a["window"] + 2:
            a["closed"] = True
            for dev in a["sent"]:
                if dev not in a["pressed"]:
                    self._log("attendance_absent", self.hub.name_of(dev), "no button 3 press")

    def on_teacher_command(self, cmd):
        if cmd == "audio_test":
            def test_speakers():
                for dev in self.hub.connected_ids():
                    self._device_say(dev, "Hello. Your EduLink device speaker is connected.")
            threading.Thread(target=test_speakers, daemon=True).start()
            return "Speaker test queued for connected devices."
        if cmd == "attend":
            threading.Thread(target=self.start_attendance, daemon=True).start()
            return "Attendance started."
        if cmd == "reset":
            for dev in self.hub.devices:
                self.hub.send(dev, "reset")
            self.warn.clear()
            return "All devices reset."
        return "Unknown command."

    def _ask_distracted(self, name):
        row = None
        if self.scheduler:
            row = self.scheduler.next_due({name}, prefer={name}, exclude=set(), today=self.clock.today())
        if not row:
            row = {"student": name, "tier": 2, "adhoc": True}   # extra question (still counted in the score)
        self.ask_question(row)

    def _device_step(self, now, fresh):
        """Warning first (red + vibration), then, if still inattentive, the robot asks a question."""
        self._attendance_tick(now)
        asked = False
        for name in list(self.warn):
            if name not in fresh:                       # face lost: cancel the warning
                w = self.warn.pop(name)
                if not w["escalated"]:
                    self.hub.send(w["dev"], "unwarn")
        for name, d in fresh.items():
            dev = self.hub.dev_for(name)
            if not dev:
                continue
            reason = self._reason(d)
            w = self.warn.get(name)
            if reason:
                if w is None:
                    if now - self.last_alert.get(name, 0) < ALERT_COOLDOWN:
                        continue
                    self.warn[name] = {"since": now, "escalated": False, "dev": dev}
                    self.last_alert[name] = now
                    self._log("alert", name, reason)
                    self.hub.send(dev, "warn", WARN_SECONDS)
                    self._device_say(dev, ALERTS[reason].format(name=name))
                elif not w["escalated"] and now - w["since"] >= WARN_SECONDS:
                    if self.pending or self.is_speaking or asked:
                        continue                         # wait until the robot is free
                    w["escalated"] = True
                    self._log("escalate", name, reason)
                    self._ask_distracted(name)
                    asked = True
            elif w is not None:
                if not w["escalated"]:
                    self.hub.send(dev, "unwarn")
                del self.warn[name]
        return asked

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
        if not self._device_work.acquire(blocking=False):
            return
        try:
            self._monitor_step_unlocked()
        finally:
            self._device_work.release()

    def _monitor_step_unlocked(self):
        now = time.time()
        self._expire_pending(now)

        state = self._read_state()
        fresh = {}
        for key, d in state.items():
            ts = d.get("timestamp")
            if ts is not None and now - ts <= STATE_MAX_AGE:
                fresh[key.split("_")[0]] = d

        if self.hub is not None and self._device_step(now, fresh):
            return
        if self.is_speaking or self.pending:
            return

        if self.scheduler and now - self.last_plan_check >= 30:
            self.last_plan_check = now
            self.scheduler.ensure_plan(self.clock.today())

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

        # 2) laptop speech is only a fallback for students without an online device.
        for name, d in fresh.items():
            if name.startswith("Student") and not self.alert_unknown:
                continue
            if self.hub is not None and self.hub.dev_for(name):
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
