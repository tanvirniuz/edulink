"""Legacy WebSocket robot <-> device flow without camera, microphone or internet.

The LLM is replaced by a stub and the hub by an in-memory fake, so this checks the glue:
question goes to the device, the device's answer is graded and stored, feedback comes back,
alerts go to the device when it is online and to the speaker when it is not.

    python -m unittest tests.test_device_flow
"""

import json
import os
import queue
import tempfile
import time
import types
import unittest

os.environ.setdefault("GROQ_API_KEY", "test-key-not-used")      # LLMClient needs one to construct

from core.config import Clock, make_settings
from core.db import Store
from core.scheduler import Scheduler
# This suite exercises the retained WebSocket agent, not the polling agent in core/voice.py.
from voice import VoiceAgent


class FakeLLM:
    def chat(self, messages, tools=None, max_tokens=400, json_mode=False, temperature=0.4):
        text = messages[-1]["content"]
        if json_mode:
            content = json.dumps({"verdict": "correct", "feedback": "Well done, that is right."})
        elif "quiz question" in text:
            content = "What does chlorophyll do in a leaf?"
        else:
            content = "Stomata are tiny pores on a leaf."
        return types.SimpleNamespace(content=content, tool_calls=None), "fake/model"


class FakeHub:
    def __init__(self):
        self.events = queue.Queue()
        self.sent = []
        self._online = set()

    def online(self, within=None):
        return set(self._online)

    def send(self, student, payload):
        if student not in self._online:
            return False
        self.sent.append((student, payload))
        return True

    def of(self, kind):
        return [(s, p) for s, p in self.sent if p["type"] == kind]


class DeviceFlowTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(prefix="edulink_flow_")
        self.settings = make_settings(True)
        self.settings.db_path = os.path.join(self.folder, "t.db")
        self.store = Store(self.settings.db_path)
        for n in ("Ana", "Ben", "Cid"):
            self.store.add_student(n)
        self.clock = Clock(self.settings)
        self.sched = Scheduler(self.store, self.settings, self.clock)
        self.sched.ensure_plan(self.clock.today())
        self.hub = FakeHub()
        self.state_file = os.path.join(self.folder, "state.json")
        self.agent = VoiceAgent(data_file=self.state_file, lesson_file=os.path.join(self.folder, "no.txt"),
                                store=self.store, scheduler=self.sched, clock=self.clock,
                                settings=self.settings, hub=self.hub)
        self.agent.llm = FakeLLM()
        self.spoken = []
        self.agent.speak = lambda text: self.spoken.append(text)

    def tearDown(self):
        self.store.close()

    def _ask(self, present):
        row = self.sched.next_due(present, today=self.clock.today())
        self.assertIsNotNone(row)
        self.agent.ask_question(row)
        return row

    def test_question_answer_feedback_over_device(self):
        self.hub._online = {"Ana", "Ben", "Cid"}
        row = self._ask({"Ana", "Ben", "Cid"})
        name = row["student"]
        q = self.hub.of("question")
        self.assertEqual(len(q), 1)
        self.assertEqual(q[0][0], name)
        self.assertIn("EduLink device", self.spoken[-1])
        qid = q[0][1]["qid"]

        self.agent._handle_device_event({"type": "answer", "student": name, "qid": qid, "text": "it makes food"})
        fb = self.hub.of("feedback")
        self.assertEqual(fb[0][1]["verdict"], "correct")
        self.assertIsNone(self.agent.pending)
        self.assertEqual(self.store.perf(name, "2000-01-01", "2100-01-01"), (1.0, 1))
        done = [r for r in self.store.plan_rows(row["week"]) if r["student"] == name and r["status"] == "done"]
        self.assertEqual(len(done), 1)
        self.assertTrue(any(name in s for s in self.spoken))             # verdict also said aloud
        status = self.hub.of("status")[-1][1]
        self.assertEqual(status["answered"], 1)

        # a late or foreign answer does not crash and is politely refused
        self.agent._handle_device_event({"type": "answer", "student": name, "qid": qid, "text": "again"})
        self.assertEqual(self.hub.of("say")[-1][1]["text"], "That question has already closed.")

    def test_answer_from_wrong_student_is_ignored(self):
        self.hub._online = {"Ana", "Ben", "Cid"}
        row = self._ask({"Ana", "Ben", "Cid"})
        other = next(n for n in ("Ana", "Ben", "Cid") if n != row["student"])
        self.agent._handle_device_event({"type": "answer", "student": other, "text": "me me me"})
        self.assertIsNotNone(self.agent.pending)                     # still waiting for the right student
        self.assertEqual(self.hub.of("feedback"), [])

    def test_timeout_notifies_device(self):
        self.hub._online = {"Ana", "Ben", "Cid"}
        row = self._ask({"Ana", "Ben", "Cid"})
        self.agent.pending["asked_at"] -= self.settings.answer_timeout_s + 1
        self.agent._expire_pending(time.time())
        self.assertEqual(self.hub.of("timeout")[0][0], row["student"])
        self.assertIsNone(self.agent.pending)

    def test_spacebar_fallback_when_no_device(self):
        self.hub._online = set()
        self._ask({"Ana", "Ben", "Cid"})
        self.assertIn("space bar", self.spoken[-1])
        self.agent._handle_utterance("it makes food")
        self.assertIsNone(self.agent.pending)
        self.assertEqual(self.hub.of("feedback"), [])                 # nothing to send to

    def test_chat_and_hello(self):
        self.hub._online = {"Ben"}
        self.agent._handle_device_event({"type": "hello", "student": "Ben", "device": "phone"})
        self.assertEqual(self.hub.of("status")[0][0], "Ben")
        self.agent._handle_device_event({"type": "chat", "student": "Ben", "text": "what is a stoma?"})
        self.assertIn("pores", self.hub.of("say")[-1][1]["text"])
        self.assertEqual(self.spoken, [])                             # private chat is not spoken aloud

    def _write_state(self, name, activity):
        with open(self.state_file, "w", encoding="utf-8") as f:
            json.dump({name: {"activity": activity, "is_sleepy": False, "timestamp": time.time()}}, f)

    def test_alert_goes_to_device_else_speaker(self):
        self.agent.started = time.time()                              # no scheduled question yet
        self._write_state("Cid", "Using Phone")
        self.hub._online = {"Cid"}
        self.agent._monitor_step()
        self.assertEqual(self.hub.of("alert")[0][1]["reason"], "phone")
        self.assertEqual(self.spoken, [])

        self.agent.last_alert.clear()
        self.hub._online = set()
        self.agent._monitor_step()
        self.assertIn("phone", self.spoken[-1])

    def test_device_presence_counts_for_scheduling(self):
        self.agent.started = time.time() - self.settings.first_question_delay_s - 1
        self.hub._online = {"Ana"}
        self._write_state("Nobody", "Attentive")
        self.agent._monitor_step()                                    # Ana not on camera, but online
        self.assertIsNotNone(self.agent.pending)
        self.assertEqual(self.agent.pending["student"], "Ana")


if __name__ == "__main__":
    unittest.main()
