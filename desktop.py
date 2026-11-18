"""EduLink desktop shell. Owns its local server and stops it with the window."""
import argparse
import logging
import os
from pathlib import Path
import socket
import sys
import threading
import time
import json
from urllib.request import urlopen


def workspace_path(explicit=None):
    if explicit:
        return Path(explicit).expanduser().resolve()
    if getattr(sys, "frozen", False):
        # Installed binaries can be replaced/uninstalled independently of records.
        base = Path(os.environ.get('LOCALAPPDATA') or (Path.home() / 'AppData' / 'Local'))
        return base / 'EduLink'
    return Path(__file__).resolve().parent


class DesktopServer:
    def __init__(self, db_path, workspace_root=None, require_devices=True):
        from core.web_app import create_app
        import uvicorn
        self.socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.socket.bind(("127.0.0.1", 0))
        self.socket.listen(128)
        self.url = f"http://127.0.0.1:{self.socket.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(
            create_app(str(db_path), runtime_enabled=True, workspace_root=workspace_root,
                       require_devices=require_devices), host="127.0.0.1", log_config=None,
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


class DesktopApi:
    """Exposed to the page as window.pywebview.api. Underscore attributes stay private."""
    def __init__(self, url):
        self._url = url
        self._display = None
        self._lock = threading.Lock()

    def open_display(self):
        import webview
        with self._lock:
            if self._display is not None:
                try:
                    self._display.restore()
                    self._display.show()
                    return {'opened': False, 'shown': True}
                except Exception:
                    self._display = None
            screens = list(getattr(webview, 'screens', []) or [])
            # Prefer a projector/second monitor; otherwise cover the laptop screen.
            screen = screens[1] if len(screens) > 1 else None
            window = webview.create_window('EduLink — Classroom display', self._url + '/display', js_api=self,
                                           screen=screen, width=1280, height=760, min_size=(640, 400),
                                           maximized=True, background_color='#f4f6f3')
            window.events.closed += self._closed
            self._display = window
            return {'opened': True, 'screen': 2 if screen else 1}

    def _closed(self):
        with self._lock:
            self._display = None

    def toggle_display_fullscreen(self):
        with self._lock:
            if self._display is None:
                return False
            self._display.toggle_fullscreen()
            return True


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
    parser.add_argument('--verify', help='Write an offline packaged-app check report and exit (no window)')
    parser.add_argument('--verify-camera', action='store_true',
                        help='With --verify, check configured external camera worker help (no camera opened)')
    args = parser.parse_args()
    root = workspace_path(args.workspace)
    server = None
    try:
        (root / "data").mkdir(parents=True, exist_ok=True)
        logging.basicConfig(filename=root / "data" / "desktop.log", level=logging.INFO,
                            format="%(asctime)s %(levelname)s %(name)s: %(message)s")
        from dotenv import load_dotenv
        load_dotenv(root / ".env")
        database = Path(args.db).resolve() if args.db else root / "data" / "edulink.db"
        server = DesktopServer(database, workspace_root=root)
        url = server.start()
        if args.verify:
            checks = {}
            connection_gate = {}
            for route in ('/', '/display', '/api/display', '/api/state', '/assets/display.js', '/assets/display.css'):
                with urlopen(url + route, timeout=5) as response:
                    checks[route] = response.status
                    if route == '/api/state':
                        connection=json.load(response).get('connection',{})
                        connection_gate={key:connection.get(key) for key in ('required','ready','admitted')}
            import openai
            import webview
            report = {'checks': checks, 'provider_sdk': True, 'desktop_renderer_import': True,
                      'connection_gate':connection_gate,
                      'frozen': bool(getattr(sys, 'frozen', False))}
            if args.verify_camera:
                from core.camera_runtime import worker_command, launch_worker
                command, source = worker_command(root,database,root/'data'/'verify-control.json',root/'data'/'verify-status.json')
                with (root/'data'/'camera-check.log').open('w',encoding='utf-8') as log:
                    worker=launch_worker(command+['--help'],source,log)
                    try:result=worker.wait(timeout=30)
                    except Exception:
                        worker.terminate();worker.wait(timeout=5)
                        raise
                if result:
                    raise RuntimeError('Configured external camera worker failed; see data/camera-check.log')
                report['external_camera_worker_help_exit']=result
            Path(args.verify).write_text(json.dumps(report, indent=2), encoding='utf-8')
            return 0
        try:
            import webview
        except ImportError as exc:
            raise RuntimeError("Desktop components are missing. Install requirements-desktop.txt first.") from exc
        webview.create_window("EduLink — AI Classroom Control Center", url, js_api=DesktopApi(url),
                              width=1280, height=850, min_size=(800, 600),
                              background_color="#f4f6f3")
        webview.start(gui="edgechromium", debug=False, private_mode=True)
    except Exception as exc:
        logging.exception("Desktop startup failed")
        if args.verify:
            Path(args.verify).write_text(json.dumps({'error_type':type(exc).__name__}),encoding='utf-8')
            return 1
        show_error(f"{exc}\n\nIf the window renderer failed, install Microsoft Edge WebView2 Runtime."
                   f"\nWorkspace: {root}")
        return 1
    finally:
        if server:
            server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
