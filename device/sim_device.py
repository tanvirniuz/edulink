"""
A simulated EduLink device, for testing without a phone or an ESP32.

    python device/sim_device.py --name Hisam
    python device/sim_device.py --name Hisam --url ws://192.168.1.20:8765/ws
    python device/sim_device.py --name Bot1 --auto "I think it is chlorophyll"

Interactive: whatever you type is sent as the answer while a question is open,
otherwise it is sent as a chat message to the robot. Ctrl+C to quit.
--auto answers every question automatically after a short delay (good for load tests).
"""

import argparse
import json
import sys
import threading
import time

from websockets.sync.client import connect


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--url", default="ws://127.0.0.1:8765/ws")
    ap.add_argument("--auto", help="answer every question with this text automatically")
    ap.add_argument("--delay", type=float, default=3.0, help="seconds before an automatic answer")
    args = ap.parse_args()

    open_q = {"qid": None}

    with connect(args.url) as ws:
        ws.send(json.dumps({"type": "hello", "student": args.name, "device": "sim"}))

        def heartbeat():
            while True:
                time.sleep(15)
                try:
                    ws.send(json.dumps({"type": "heartbeat"}))
                except Exception:
                    return

        def receiver():
            try:
                for raw in ws:
                    m = json.loads(raw)
                    t = m.get("type")
                    if t == "question":
                        open_q["qid"] = m["qid"]
                        print(f"\n[QUESTION #{m['qid']} {m.get('difficulty', '')}] {m['text']}  "
                              f"({m.get('timeout_s')}s)\n> ", end="", flush=True)
                        if args.auto:
                            def reply(qid=m["qid"]):
                                time.sleep(args.delay)
                                if open_q["qid"] == qid:
                                    ws.send(json.dumps({"type": "answer", "qid": qid, "text": args.auto}))
                                    print(f"(auto-answered: {args.auto})\n> ", end="", flush=True)
                            threading.Thread(target=reply, daemon=True).start()
                    elif t == "feedback":
                        open_q["qid"] = None
                        print(f"\n[FEEDBACK {m.get('verdict')}] {m['text']}\n> ", end="", flush=True)
                    elif t == "timeout":
                        open_q["qid"] = None
                        print("\n[TIMEOUT] the question closed\n> ", end="", flush=True)
                    elif t == "alert":
                        print(f"\n[ALERT {m.get('reason')}] {m['text']}\n> ", end="", flush=True)
                    elif t == "status":
                        print(f"\n[STATUS] group {m.get('tier')} | answered {m.get('answered')}/{m.get('planned')} "
                              f"this week | next: {m.get('next_day')}\n> ", end="", flush=True)
                    else:
                        print(f"\n[{t}] {m.get('text', m)}\n> ", end="", flush=True)
            except Exception as e:
                print("\nconnection closed:", type(e).__name__, e)
                sys.exit(0)

        threading.Thread(target=heartbeat, daemon=True).start()
        threading.Thread(target=receiver, daemon=True).start()
        print(f"Connected as {args.name}. Type to answer / chat, Ctrl+C to quit.")
        try:
            while True:
                line = input("> ").strip()
                if not line:
                    continue
                if open_q["qid"] is not None:
                    ws.send(json.dumps({"type": "answer", "qid": open_q["qid"], "text": line}))
                else:
                    ws.send(json.dumps({"type": "chat", "text": line}))
        except EOFError:                       # no terminal (scripted run): stay alive in --auto mode
            if args.auto:
                try:
                    while True:
                        time.sleep(1)
                except KeyboardInterrupt:
                    pass
        except KeyboardInterrupt:
            print("\nbye")


if __name__ == "__main__":
    main()
