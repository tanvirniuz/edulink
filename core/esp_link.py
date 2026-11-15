"""EduLink <-> ESP32 link (prototype).

The laptop runs a tiny web server. The ESP32 (OLED + 2 buttons) does two things:
  * GET /poll        -> the laptop answers with:  STATE \n SEQ \n TEXT   (what to show on the OLED)
  * GET /btn?id=1|2  -> the ESP32 tells the laptop that button 1 or 2 was pressed

Only plain text is used, so the ESP32 sketch needs no extra libraries.
Use it on your own WiFi or phone hotspot only: there is no password on this link.
"""
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

_REPL = {"‘": "'", "’": "'", "“": '"', "”": '"', "–": "-", "—": "-",
         "…": "...", " ": " "}


def ascii_text(text, limit=700):
    t = str(text)
    for k, v in _REPL.items():
        t = t.replace(k, v)
    t = t.encode("ascii", "replace").decode("ascii").replace("\r", "")
    return t[:limit]


def local_ip():
    """The laptop's address on the WiFi (no packet is actually sent)."""
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        s.close()


class EspLink:
    def __init__(self, port=8080):
        self.port = port
        self.lock = threading.Lock()
        self.active = False            # False = standby: the robot does not answer voice
        self.state = "STANDBY"
        self.text = "Press button 1 to start the AI voice system."
        self.seq = 1
        self.last_poll = 0.0
        self.on_button = None          # set by VoiceAgent
        self.server = None

    # ---- state shown on the OLED
    def set(self, state=None, text=None):
        with self.lock:
            if state is not None:
                self.state = state
            if text is not None:
                self.text = ascii_text(text)
            self.seq += 1

    def connected(self):
        return time.time() - self.last_poll < 5.0

    def gated(self):
        """True when a screen is attached and the user has not pressed button 1 yet."""
        return self.connected() and not self.active

    # ---- server
    def start(self):
        link = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"

            def log_message(self, *args):          # keep the console clean
                pass

            def _send(self, body, code=200):
                data = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                u = urlparse(self.path)
                if u.path == "/poll":
                    link.last_poll = time.time()
                    with link.lock:
                        self._send(f"{link.state}\n{link.seq}\n{link.text}")
                elif u.path == "/btn":
                    try:
                        bid = int(parse_qs(u.query).get("id", ["0"])[0])
                    except ValueError:
                        bid = 0
                    if bid in (1, 2) and link.on_button:
                        threading.Thread(target=link.on_button, args=(bid,), daemon=True).start()
                    self._send("OK")
                else:
                    self._send("EduLink", 200)

        self.server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://{local_ip()}:{self.port}"

    def stop(self):
        if self.server:
            self.server.shutdown()
