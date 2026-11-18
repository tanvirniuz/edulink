"""EduLink student devices <-> laptop (WiFi, plain text, no extra libraries).

Each ESP32 device has an id (dev1, dev2, ...). The laptop pairs an id with a student's name:
    EDULINK_DEVICES=dev1=Tanvir,dev2=Rafi          (in .env; names = the photo names in faces/)

Device -> laptop     GET /dev/poll?id=dev1        returns the commands waiting for that device
                     GET /dev/btn?id=dev1&b=1     a button (1, 2 or 3) was pressed
Teacher (browser)    http://localhost:8080/teacher

A command line looks like   cmd|seconds|text    e.g.   warn|10|     ask|0|What is a noun?
Use this only on your own WiFi / phone hotspot: there is no password on this link.
"""
import io
import secrets
import wave
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from core.esp_link import ascii_text, local_ip

# Current firmware blocks polling during <=10s capture and <=15s upload.
ONLINE_SECONDS = 30.0


def parse_devices(spec):
    out = {}
    for part in (spec or "").split(","):
        if "=" in part:
            dev, name = part.split("=", 1)
            if dev.strip() and name.strip():
                out[dev.strip()] = name.strip()
    return out


TEACHER_PAGE = """<!doctype html><html><head><meta name="viewport" content="width=device-width,initial-scale=1">
<title>EduLink teacher</title><style>
body{font-family:Arial,sans-serif;background:#111;color:#eee;padding:16px;text-align:center}
button{font-size:18px;padding:14px 18px;margin:6px;border:0;border-radius:10px;background:#2a7;color:#fff}
button.g{background:#555} pre{text-align:left;background:#1c1c1c;padding:12px;border-radius:8px;white-space:pre-wrap}
</style></head><body><h2>EduLink teacher panel</h2>
<button onclick="d('attend')">Start attendance (20 s)</button>
<button class="g" onclick="d('reset')">Reset all devices</button>
<button onclick="d('audio_test')">Test device speakers</button>
<pre id="s">loading...</pre>
<script>
function d(c){fetch('/teacher/do?cmd='+c).then(r=>r.text()).then(t=>{document.getElementById('s').innerText=t})}
setInterval(()=>d('status'),2000);d('status');
</script></body></html>"""


class DeviceHub:
    def __init__(self, port=8080, devices=None):
        self.port = port
        self.devices = {}
        for dev, name in (devices or {}).items():
            self.devices[dev] = {"name": name, "last": 0.0, "queue": []}
        self.lock = threading.Lock()
        self.on_audio = None
        self.audio = {}
        self.on_button = None          # function(dev_id, button_number)
        self.on_teacher = None         # function(cmd) -> status text
        self.server = None
        self._warned_unknown = set()

    # ---- looking things up
    def connected(self, dev):
        d = self.devices.get(dev)
        now=time.time()
        return bool(d) and d['last']>0 and (now-d["last"] < ONLINE_SECONDS or now<d.get('busy_until',0))

    def connected_ids(self):
        return [dev for dev in self.devices if self.connected(dev)]

    def any_connected(self):
        return bool(self.connected_ids())

    def dev_for(self, name):
        """The connected device that belongs to this student, or None."""
        wanted = str(name or "").strip().casefold()
        for dev, d in self.devices.items():
            # Labels in .env and enrolled names often differ only in capitals.
            if str(d["name"]).strip().casefold() == wanted and self.connected(dev):
                return dev
        return None

    def name_of(self, dev):
        d = self.devices.get(dev)
        return d["name"] if d else dev

    # ---- sending to a device
    def send(self, dev, cmd, secs=0, text=""):
        d = self.devices.get(dev)
        if not d:
            return
        text = ascii_text(text, 150).replace("|", "/").replace("\n", " ")
        with self.lock:
            d["queue"].append(f"{cmd}|{int(secs)}|{text}")
            if len(d["queue"]) > 20:
                d["queue"] = d["queue"][-20:]

    def say(self, dev, text):
        from core.device_audio import speech_pcm
        return self.play_pcm(dev, speech_pcm(text))

    def play_pcm(self, dev, pcm):
        if dev not in self.devices:
            raise ValueError(f"Unknown device: {dev}")
        if not isinstance(pcm, bytes) or not pcm or len(pcm) % 2:
            raise ValueError("Audio must be non-empty mono PCM16")
        token = secrets.token_hex(16)
        with self.lock:
            now = time.time()
            self.audio = {k: v for k, v in self.audio.items() if now - v[2] < 180}
            self.audio[token] = (dev, pcm, now)
        self.send(dev, "play", 0, token)
        return len(pcm) / 32000

    def broadcast(self, cmd, secs=0, text=""):
        for dev in self.connected_ids():
            self.send(dev, cmd, secs, text)

    def status_text(self):
        lines = []
        for dev, d in self.devices.items():
            age = time.time() - d["last"] if d["last"] else None
            state = "ONLINE" if self.connected(dev) else ("offline" if age is None else f"offline ({int(age)} s ago)")
            lines.append(f"{dev}  ->  {d['name']:<12} {state}")
        return "\n".join(lines) or "No devices configured (EDULINK_DEVICES in .env)"

    # ---- web server
    def start(self):
        hub = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *a):
                pass

            def _send(self, body, ctype="text/plain; charset=utf-8", code=200):
                data = body if isinstance(body, bytes) else body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_POST(self):
                u = urlparse(self.path)
                dev = parse_qs(u.query).get("id", [""])[0]
                if u.path != "/dev/audio" or dev not in hub.devices:
                    return self._send("Unknown device", code=404)
                try:
                    size = int(self.headers.get("Content-Length", "0"))
                except ValueError:
                    size = 0
                if not 1000 <= size <= 1024 * 1024:
                    return self._send("Invalid recording size", code=413)
                self.connection.settimeout(15)
                hub.devices[dev]['last']=time.time()
                body = self.rfile.read(size)
                try:
                    with wave.open(io.BytesIO(body), "rb") as a:
                        if (a.getframerate(), a.getnchannels(), a.getsampwidth(), a.getcomptype()) != (16000, 1, 2, "NONE"):
                            raise ValueError("Expected mono 16kHz PCM16 WAV")
                        n = a.getnframes()
                        if n > 480000 or len(a.readframes(n)) != n * 2:
                            raise ValueError("Truncated or overlong recording")
                    if len(body) != size or hub.on_audio is None:
                        raise ValueError("Audio unavailable")
                except (ValueError, wave.Error, EOFError) as exc:
                    return self._send(str(exc), code=400)
                hub.devices[dev]["last"] = time.time()
                if not hub.on_audio(dev, body):
                    return self._send("Busy", code=409)
                self._send("Accepted", code=202)

            def do_GET(self):
                u = urlparse(self.path)
                q = {k: v[0] for k, v in parse_qs(u.query).items()}
                if u.path == "/dev/speech":
                    with hub.lock:
                        item = hub.audio.get(q.get("token", ""))
                    if not item or item[0] != q.get("id") or time.time() - item[2] > 180:
                        return self._send("Audio expired", code=404)
                    with hub.lock:
                        device=hub.devices.get(item[0])
                        if device:
                            device['last']=time.time()
                            device['busy_until']=time.time()+min(180,len(item[1])/32000+10)
                    return self._send(item[1], "application/octet-stream")
                if u.path == "/dev/poll":
                    dev = q.get("id", "")
                    d = hub.devices.get(dev)
                    if d is None:
                        if dev not in hub._warned_unknown:
                            hub._warned_unknown.add(dev)
                            print(f"[devices] unknown device '{dev}': add it to EDULINK_DEVICES in .env")
                        return self._send("Unknown device", code=404)
                    was_online = hub.connected(dev)
                    d["last"] = time.time()
                    d['server_ip']=self.connection.getsockname()[0]
                    if not was_online:
                        print(f"[devices] {dev} ({d['name']}) connected")
                    with hub.lock:
                        out, d["queue"] = d["queue"], []
                    self._send("\n".join(out))
                elif u.path == "/dev/btn":
                    dev = q.get("id", "")
                    try:
                        b = int(q.get("b", "0"))
                    except ValueError:
                        b = 0
                    if dev in hub.devices and b in (1, 2, 3) and hub.on_button:
                        hub.devices[dev]["last"] = time.time()
                        threading.Thread(target=hub.on_button, args=(dev, b), daemon=True).start()
                    self._send("OK")
                elif u.path == "/teacher":
                    self._send(TEACHER_PAGE, "text/html; charset=utf-8")
                elif u.path == "/teacher/do":
                    cmd = q.get("cmd", "status")
                    if cmd == "status" or not hub.on_teacher:
                        self._send(hub.status_text())
                    else:
                        res = hub.on_teacher(cmd) or "OK"
                        self._send(res + "\n\n" + hub.status_text())
                else:
                    self._send("EduLink")

        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://{local_ip()}:{self.port}"

    def stop(self):
        if self.server:
            self.server.shutdown()
