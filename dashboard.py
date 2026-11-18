"""Run the local teacher control center: python dashboard.py."""
import argparse
import logging
from pathlib import Path
import threading
import time
import webbrowser


def main():
    from dotenv import load_dotenv
    import uvicorn
    from core.web_app import create_app
    root = Path(__file__).resolve().parent
    load_dotenv(root / ".env")
    parser = argparse.ArgumentParser(description="EduLink local classroom control center")
    parser.add_argument("--port", type=int, default=8090)
    parser.add_argument("--db", default=str(root / "data" / "edulink.db"))
    parser.add_argument('--open-browser',action='store_true',help='Open the classroom page after startup')
    args = parser.parse_args()
    print(f"EduLink control center: http://127.0.0.1:{args.port}")
    print("Teaching starts only after Prepare class and BEGIN CLASS.")
    (root/'data').mkdir(exist_ok=True)
    logging.basicConfig(filename=root/'data'/'web.log',level=logging.INFO,
                        format='%(asctime)s %(levelname)s %(name)s: %(message)s')
    server=uvicorn.Server(uvicorn.Config(create_app(args.db,runtime_enabled=True,require_devices=True),
        host='127.0.0.1',port=args.port,log_config=None))
    if args.open_browser:
        def open_when_ready():
            for _ in range(150):
                if server.started:
                    webbrowser.open(f'http://127.0.0.1:{args.port}');return
                time.sleep(.1)
        threading.Thread(target=open_when_ready,daemon=True).start()
    server.run()


if __name__ == "__main__":
    main()
