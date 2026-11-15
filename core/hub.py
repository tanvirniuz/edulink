"""
EduLink device hub.

Every student owns an EduLink device. The robot talks to each student through it:
questions, private nudges ("put your phone away"), feedback and free chat.

Prototype device : the student's phone, opened on  http://<laptop-ip>:8765
Later            : an ESP32 box (device/firmware) that speaks the same protocol.
No hardware      : python device/sim_device.py --name Hisam

Protocol: JSON messages over one WebSocket at /ws.

  device -> hub
    {"type": "hello", "student": "Hisam", "device": "phone-1"}   first message, registers
    {"type": "heartbeat"}                                          every ~15 s
    {"type": "answer", "qid": 12, "text": "chlorophyll"}           answer to a question
    {"type": "chat", "text": "what is a stoma?"}                   ask the robot something
  hub -> device
    {"type": "welcome", "student": "Hisam"}
    {"type": "question", "qid": 12, "text": "...", "timeout_s": 45, "difficulty": "easy"}
    {"type": "feedback", "qid": 12, "verdict": "correct", "text": "..."}
    {"type": "timeout", "qid": 12}
    {"type": "alert", "reason": "phone", "text": "..."}            private nudge
    {"type": "say", "text": "..."}                                 chat reply / information
    {"type": "status", ...}                                        tier, questions this week

Spoken answers: the device records audio and POSTs it to /api/answer_audio?student=..&qid=..
The hub transcribes it (same speech-to-text as the laptop mic) and treats it as an answer.

Everything the robot needs is thread-safe: `send()` can be called from any thread, and
incoming messages are queued in `hub.events` for the voice agent to consume.
"""

import asyncio
import contextlib
import json
import os
import queue
import socket
import threading
import time

import uvicorn
from starlette.applications import Starlette
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocketDisconnect

PAGES_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "device")
AUDIO_EXT = {"audio/webm": ".webm", "audio/ogg": ".ogg", "audio/wav": ".wav", "audio/x-wav": ".wav",
             "audio/wave": ".wav", "audio/mp4": ".m4a", "audio/mpeg": ".mp3", "audio/flac": ".flac"}


def lan_ip():
    """Best guess of this machine's LAN address (no packet is sent)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        return ip
    except OSError:
        return "127.0.0.1"


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class _Conn:
    __slots__ = ("ws", "device", "student", "connected_at", "last_seen")

    def __init__(self, ws, device, student):
        self.ws = ws
        self.device = device
        self.student = student
        self.connected_at = self.last_seen = time.time()


class DeviceHub:
    def __init__(self, store=None, host="0.0.0.0", port=8765, transcriber=None,
                 auto_enroll=True, online_s=45.0, ssl=None, audio_dir="data/device_audio"):
        self.store = store
        self.host = host
        self.port = port
        self.auto_enroll = auto_enroll
        self.online_s = online_s
        self.ssl = ssl                         # (certfile, keyfile) or None
        self.audio_dir = audio_dir
        self.transcriber = transcriber         # callable(path) -> text ; default: core.llm.transcribe
        self.events = queue.Queue()            # dicts: {"type", "student", ...}
        self.extra_status = None               # callable() -> dict, merged into /api/status
        self.loop = None
        self.server = None
        self.thread = None
        self.ready = threading.Event()
        self._lock = threading.Lock()
        self._conns = {}                       # student -> _Conn
        self._log = []                         # last messages, for the teacher page
        self.app = Starlette(routes=[
            Route("/", self._page("index.html")),
            Route("/teacher", self._page("teacher.html")),
            Route("/api/status", self._status),
            Route("/api/answer_audio", self._answer_audio, methods=["POST"]),
            Route("/health", lambda r: PlainTextResponse("ok")),
            WebSocketRoute("/ws", self._ws),
        ], lifespan=self._lifespan)

    # ------------------------------------------------------------------ lifecycle
    @contextlib.asynccontextmanager
    async def _lifespan(self, app):
        self.loop = asyncio.get_running_loop()
        self.ready.set()
        yield

    def url(self):
        scheme = "https" if self.ssl else "http"
        return f"{scheme}://{lan_ip() if self.host in ('0.0.0.0', '') else self.host}:{self.port}"

    def start(self, wait=5.0):
        kw = {}
        if self.ssl:
            kw.update(ssl_certfile=self.ssl[0], ssl_keyfile=self.ssl[1])
        config = uvicorn.Config(self.app, host=self.host, port=self.port, log_level="warning",
                                ws="auto", **kw)
        self.server = uvicorn.Server(config)
        self.thread = threading.Thread(target=self.server.run, daemon=True, name="device-hub")
        self.thread.start()
        if not self.ready.wait(wait):
            raise RuntimeError(f"device hub did not start on port {self.port} (port busy?)")
        return self

    def stop(self):
        if self.server:
            self.server.should_exit = True
        if self.thread:
            self.thread.join(timeout=5)

    # ------------------------------------------------------------------ registry
    def resolve_name(self, raw):
        """Match a typed name to an enrolled student (case-insensitive). Unknown names are
        enrolled on the spot when auto_enroll is on, so 3-4 friends can just type their names."""
        name = " ".join(str(raw or "").split())[:40]
        if not name:
            return None
        if self.store is not None:
            for s in self.store.students():
                if s.lower() == name.lower():
                    return s
            if not self.auto_enroll:
                return None
            self.store.add_student(name)
        return name

    def online(self, within=None):
        within = self.online_s if within is None else within
        now = time.time()
        with self._lock:
            return {s for s, c in self._conns.items() if now - c.last_seen <= within}

    def devices(self):
        now = time.time()
        with self._lock:
            return [{"student": s, "device": c.device, "since": round(now - c.connected_at),
                     "idle": round(now - c.last_seen)} for s, c in sorted(self._conns.items())]

    def _remember(self, direction, student, payload):
        self._log.append({"t": time.strftime("%H:%M:%S"), "dir": direction, "student": student,
                          "type": payload.get("type"), "text": str(payload.get("text", ""))[:120]})
        del self._log[:-60]

    # ------------------------------------------------------------------ sending (any thread)
    def send(self, student, payload):
        """Deliver a message to one student's device. Returns True if it was online."""
        with self._lock:
            conn = self._conns.get(student)
        if conn is None or self.loop is None:
            return False
        data = json.dumps(payload)
        coro = conn.ws.send_text(data)
        try:
            if threading.current_thread() is self.thread:
                self.loop.create_task(coro)
            else:
                asyncio.run_coroutine_threadsafe(coro, self.loop).result(timeout=3)
        except Exception as e:
            print(f"[hub] send to {student} failed: {type(e).__name__}")
            return False
        self._remember("out", student, payload)
        return True

    def broadcast(self, payload):
        return sum(1 for s in self.online(within=1e9) if self.send(s, payload))

    # ------------------------------------------------------------------ handlers
    def _page(self, name):
        path = os.path.join(PAGES_DIR, name)

        async def handler(request):
            if not os.path.exists(path):
                return PlainTextResponse(f"missing {name}", status_code=404)
            return FileResponse(path, headers={"Cache-Control": "no-store"})
        return handler

    async def _status(self, request):
        data = {"devices": self.devices(), "online": sorted(self.online()), "log": self._log[-30:]}
        if self.extra_status:
            try:
                data.update(await asyncio.to_thread(self.extra_status))
            except Exception as e:
                data["error"] = f"{type(e).__name__}: {e}"
        return JSONResponse(data)

    async def _answer_audio(self, request):
        student = self.resolve_name(request.query_params.get("student"))
        if not student:
            return JSONResponse({"error": "student missing"}, status_code=400)
        qid = request.query_params.get("qid")
        body = await request.body()
        if len(body) < 1000:
            return JSONResponse({"error": "no audio"}, status_code=400)
        ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
        ext = AUDIO_EXT.get(ctype, ".webm")
        os.makedirs(self.audio_dir, exist_ok=True)
        path = os.path.join(self.audio_dir, f"{student}_{int(time.time())}{ext}")
        with open(path, "wb") as f:
            f.write(body)
        transcriber = self.transcriber
        if transcriber is None:
            from core.llm import transcribe
            transcriber = transcribe
        try:
            text = (await asyncio.to_thread(transcriber, path)) or ""
        except Exception as e:
            print("[hub] transcription failed:", type(e).__name__, e)
            text = ""
        with contextlib.suppress(OSError):
            os.remove(path)
        if not text.strip():
            return JSONResponse({"text": "", "error": "nothing heard"})
        event = {"type": "answer", "student": student, "text": text.strip(),
                 "qid": int(qid) if qid and qid.isdigit() else None, "via": "audio"}
        self._touch(student)
        self._remember("in", student, event)
        self.events.put(event)
        return JSONResponse({"text": text.strip()})

    def _touch(self, student):
        with self._lock:
            c = self._conns.get(student)
            if c:
                c.last_seen = time.time()

    async def _ws(self, ws):
        await ws.accept()
        student = None
        try:
            while True:
                raw = await ws.receive_text()
                try:
                    msg = json.loads(raw)
                    assert isinstance(msg, dict)
                except Exception:
                    await ws.send_text(json.dumps({"type": "error", "text": "bad json"}))
                    continue
                t = msg.get("type")
                if t == "hello":
                    name = self.resolve_name(msg.get("student"))
                    if not name:
                        await ws.send_text(json.dumps({"type": "error", "text": "unknown student"}))
                        continue
                    conn = _Conn(ws, str(msg.get("device", ""))[:40], name)
                    with self._lock:
                        old = self._conns.get(name)
                        self._conns[name] = conn
                    if old is not None and old.ws is not ws:
                        with contextlib.suppress(Exception):
                            await old.ws.send_text(json.dumps(
                                {"type": "error", "text": "replaced by another device"}))
                            await old.ws.close()
                    student = name
                    await ws.send_text(json.dumps({"type": "welcome", "student": name}))
                    ev = {"type": "hello", "student": name, "device": conn.device}
                    self._remember("in", name, ev)
                    self.events.put(ev)
                    continue
                if student is None:
                    await ws.send_text(json.dumps({"type": "error", "text": "say hello first"}))
                    continue
                self._touch(student)
                if t == "heartbeat":
                    continue
                if t in ("answer", "chat"):
                    text = " ".join(str(msg.get("text", "")).split())[:600]
                    if not text:
                        continue
                    qid = msg.get("qid")
                    ev = {"type": t, "student": student, "text": text,
                          "qid": int(qid) if isinstance(qid, (int, str)) and str(qid).isdigit() else None,
                          "via": "device"}
                    self._remember("in", student, ev)
                    self.events.put(ev)
                else:
                    await ws.send_text(json.dumps({"type": "error", "text": f"unknown type {t}"}))
        except WebSocketDisconnect:
            pass
        except Exception as e:
            print("[hub] websocket error:", type(e).__name__, e)
        finally:
            if student:
                with self._lock:
                    if self._conns.get(student) is not None and self._conns[student].ws is ws:
                        del self._conns[student]
                self.events.put({"type": "bye", "student": student})


# ---------------------------------------------------------------------- optional HTTPS
def self_signed_cert(folder="data/certs"):
    """Create (once) a self-signed certificate so phones can use the microphone over the LAN
    (browsers only allow getUserMedia on https or localhost). Returns (certfile, keyfile)."""
    os.makedirs(folder, exist_ok=True)
    cert, key = os.path.join(folder, "edulink.crt"), os.path.join(folder, "edulink.key")
    if os.path.exists(cert) and os.path.exists(key):
        return cert, key
    import datetime
    import ipaddress
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import NameOID
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "EduLink")])
    now = datetime.datetime.now(datetime.timezone.utc)
    san = [x509.DNSName("localhost"), x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]
    with contextlib.suppress(ValueError):
        san.append(x509.IPAddress(ipaddress.ip_address(lan_ip())))
    c = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(k.public_key())
         .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
         .not_valid_after(now + datetime.timedelta(days=825))
         .add_extension(x509.SubjectAlternativeName(san), critical=False)
         .sign(k, hashes.SHA256()))
    with open(key, "wb") as f:
        f.write(k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.TraditionalOpenSSL,
                                serialization.NoEncryption()))
    with open(cert, "wb") as f:
        f.write(c.public_bytes(serialization.Encoding.PEM))
    return cert, key
