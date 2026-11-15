"""Device hub protocol test: real server, real WebSocket client, no camera, no LLM.

    python -m unittest tests.test_hub
"""

import json
import os
import queue
import tempfile
import time
import unittest
import urllib.request

from websockets.sync.client import connect

from core.db import Store
from core.hub import DeviceHub, free_port


def drain(q, want, timeout=3.0):
    end = time.time() + timeout
    while time.time() < end:
        try:
            ev = q.get(timeout=0.2)
        except queue.Empty:
            continue
        if ev["type"] == want:
            return ev
    raise AssertionError(f"no {want} event")


class HubTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.folder = tempfile.mkdtemp(prefix="edulink_hub_")
        cls.store = Store(os.path.join(cls.folder, "t.db"))
        cls.store.add_student("Tanvir")
        cls.port = free_port()
        cls.hub = DeviceHub(cls.store, host="127.0.0.1", port=cls.port,
                            transcriber=lambda path: "fake transcript",
                            audio_dir=os.path.join(cls.folder, "audio")).start()
        cls.url = f"ws://127.0.0.1:{cls.port}/ws"

    @classmethod
    def tearDownClass(cls):
        cls.hub.stop()
        cls.store.close()

    def test_round_trip(self):
        with connect(self.url) as ws:
            ws.send(json.dumps({"type": "answer", "text": "too early"}))
            self.assertEqual(json.loads(ws.recv(timeout=3))["type"], "error")

            ws.send(json.dumps({"type": "hello", "student": "tanvir", "device": "sim"}))
            welcome = json.loads(ws.recv(timeout=3))
            self.assertEqual(welcome, {"type": "welcome", "student": "Tanvir"})   # case-insensitive match
            drain(self.hub.events, "hello")
            self.assertIn("Tanvir", self.hub.online())

            self.assertTrue(self.hub.send("Tanvir", {"type": "question", "qid": 7, "text": "Why?"}))
            self.assertEqual(json.loads(ws.recv(timeout=3))["qid"], 7)
            self.assertFalse(self.hub.send("Nobody", {"type": "say", "text": "x"}))

            ws.send(json.dumps({"type": "answer", "qid": "7", "text": "  because   of light "}))
            ev = drain(self.hub.events, "answer")
            self.assertEqual((ev["student"], ev["qid"], ev["text"]), ("Tanvir", 7, "because of light"))

            ws.send(json.dumps({"type": "chat", "text": "what is a leaf?"}))
            self.assertEqual(drain(self.hub.events, "chat")["text"], "what is a leaf?")

            # spoken answer: audio upload -> transcriber -> answer event
            req = urllib.request.Request(
                f"http://127.0.0.1:{self.port}/api/answer_audio?student=Tanvir&qid=7",
                data=b"\0" * 4000, headers={"Content-Type": "audio/webm"}, method="POST")
            body = json.loads(urllib.request.urlopen(req, timeout=5).read())
            self.assertEqual(body["text"], "fake transcript")
            ev = drain(self.hub.events, "answer")
            self.assertEqual((ev["via"], ev["qid"]), ("audio", 7))

            status = json.loads(urllib.request.urlopen(
                f"http://127.0.0.1:{self.port}/api/status", timeout=5).read())
            self.assertEqual(status["online"], ["Tanvir"])
        time.sleep(0.3)
        self.assertNotIn("Tanvir", self.hub.online())
        drain(self.hub.events, "bye")

    def test_unknown_name_is_enrolled_and_second_device_replaces_first(self):
        with connect(self.url) as a:
            a.send(json.dumps({"type": "hello", "student": "Hisam"}))
            a.recv(timeout=3)
            self.assertIn("Hisam", self.store.students())
            with connect(self.url) as b:
                b.send(json.dumps({"type": "hello", "student": "Hisam"}))
                b.recv(timeout=3)
                self.assertEqual(json.loads(a.recv(timeout=3))["type"], "error")   # replaced
                self.assertTrue(self.hub.send("Hisam", {"type": "say", "text": "hi"}))
                self.assertEqual(json.loads(b.recv(timeout=3))["text"], "hi")

    def test_pages_served(self):
        for path in ("/", "/teacher"):
            html = urllib.request.urlopen(f"http://127.0.0.1:{self.port}{path}", timeout=5).read()
            self.assertIn(b"EduLink", html)


if __name__ == "__main__":
    unittest.main()
