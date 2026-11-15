"""EduLink desktop shell. Owns its local server and stops it with the window."""
import argparse
import logging
import os
from pathlib import Path
import socket
import sys
import threading
import time


def workspace_path(explicit=None):
    if explicit:
        return Path(explicit).expanduser().resolve()
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


class DesktopServer:
    def __init__(self, db_path):
        from core.web_app import create_app
        import uvicorn
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(
            create_app(str(db_path), runtime_enabled=True), host="127.0.0.1", log_config=None,
            access_log=False, loop="asyncio", http="h11", ws="none", lifespan="on"))
        self.thread = threading.Thread(target=self.server.run,
                                       kwargs={"sockets": [self.socket]}, daemon=True)

    def start(self, timeout=15):
        self.thread.start()
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.server.started:
                return self.url
            if not self.thread.is_alive():
                break
            time.sleep(0.05)
        self.stop()
        raise RuntimeError("The classroom database/server could not start. See data/desktop.log.")

    def stop(self):
        self.server.should_exit = True
        if self.thread.is_alive():
            self.thread.join(timeout=10)
        self.socket.close()


def show_error(message):
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, str(message), "EduLink — Startup error", 0x10)
    else:
        print(message, file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(description="EduLink Windows desktop application")
    parser.add_argument("--workspace", help="Folder containing your data/ directory and .env")
    parser.add_argument("--db", help="Optional separate database path for testing")
    args = parser.parse_args()
    root = workspace_path(args.workspace)
    server = None
    try:
        (root / "data").mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=root / "data" / "desktop.log", level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from dotenv import load_dotenv
        load_dotenv(root / ".env")
        try:
            import webview
        except ImportError as exc:
            raise RuntimeError("Desktop components are missing. Install requirements-desktop.txt first.") from exc
        database = Path(args.db).resolve() if args.db else root / "data" / "edulink.db"
        server = DesktopServer(database)
        url = server.start()
        webview.create_window("EduLink — AI Classroom Control Center", url,
                              width=1280, height=850, min_size=(800, 600),
                              background_color="#f4f6f3")
        webview.start(gui="edgechromium", debug=False, private_mode=True)
    except Exception as exc:
        logging.exception("Desktop startup failed")
        show_error(f"{exc}\n\nIf the window renderer failed, install Microsoft Edge WebView2 Runtime."
                   f"\nWorkspace: {root}")
        return 1
    finally:
        if server:
            server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
