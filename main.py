import argparse
import os
import sys
import threading
import time

try:
    from dotenv import load_dotenv
    load_dotenv()                      # reads provider keys and settings from .env
except ImportError:
    pass

from core.config import Clock, make_settings
from core.db import Store
from core.device_hub import DeviceHub, parse_devices
from core.llm import LLMUnavailable
from core.scheduler import Scheduler
from core.tracker import ActivityTracker
from core.voice import VoiceAgent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true",
                    help="compressed school week: one 'day' = 5 minutes, for testing with 3-4 people")
    ap.add_argument("--no-camera", action="store_true", help="test device audio without a camera")
    ap.add_argument('--topic', help='Standalone lesson topic; an active app lesson takes priority')
    ap.add_argument('--context-db', default='data/edulink.db',
                    help='App database to read the current lesson from (read-only)')
    ap.add_argument('--lesson-file', help='Explicitly use a legacy topic file when no app lesson is active')
    args = ap.parse_args()

    print("=" * 60)
    print("Starting Unified EduLink System..." + ("  [DEMO MODE]" if args.demo else ""))
    print("Just speak: EduLink listens all the time (hands-free). Set EDULINK_LISTEN=space in .env for Space push-to-talk.")
    print("Press [q] on the camera window to exit cleanly.")
    print("Press [c] on the camera window to calibrate head direction.")
    if args.demo:
        print("Demo: one school day lasts 5 minutes, a week lasts about 25 minutes.")
        print("Demo data is kept separately and is reset every time you start.")
    print("=" * 60)

    if not (os.getenv("OPENAI_API_KEY") or os.getenv("GROQ_API_KEY")
            or os.getenv("GEMINI_API_KEY") or os.getenv("OLLAMA_MODEL")):
        print("\nNo API key found. Put OPENAI_API_KEY=... or GROQ_API_KEY=... in your .env file.")
        sys.exit(1)

    os.makedirs("data", exist_ok=True)
    print('Question topic: active app lesson, then --topic or an explicit --lesson-file.')
    print('Without a selected lesson, automatic quiz questions are skipped.')

    settings = make_settings(args.demo)
    if args.demo:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(settings.db_path + suffix)
            except OSError:
                pass
    clock = Clock(settings)
    store = Store(settings.db_path)

    vision = None
    if not args.no_camera:
        from core.vision import VisionEngine
        vision = VisionEngine()
    for name in (vision.database if vision else {}):
        store.add_student(name)
    print("Enrolled students:", ", ".join(store.students()) or "(none yet: add photos to faces/)")

    scheduler = Scheduler(store, settings, clock)
    scheduler.ensure_plan(clock.today())
    tracker = ActivityTracker(store, settings, clock)

    try:
        hub = None
        devs = parse_devices(os.getenv("EDULINK_DEVICES", ""))
        if devs:
            for name in devs.values():
                store.add_student(name)
            hub = DeviceHub(int(os.getenv("EDULINK_ESP_PORT", "8080")), devs)
            url = hub.start()
            print(f"Student devices: {devs}")
            print(f"Put this address in the device sketch (SERVER): {url}")
            print(f"Teacher panel (attendance): {url}/teacher")
        else:
            print("No student devices configured. Add EDULINK_DEVICES=dev1=YourStudentName to .env.")
        voice = VoiceAgent(store=store, scheduler=scheduler, clock=clock, settings=settings, hub=hub,
                           topic=args.topic, context_db=args.context_db,
                           lesson_file=args.lesson_file or 'data/lesson.txt',
                           use_lesson_file=bool(args.lesson_file))
    except LLMUnavailable as e:
        print("\n", e)
        sys.exit(1)

    threading.Thread(target=tracker.run, daemon=True).start()
    threading.Thread(target=voice.listen_and_reply, daemon=True).start()
    threading.Thread(target=voice.monitor_vision_state, daemon=True).start()
    if hub is None or not hub.any_connected():
        threading.Thread(target=voice.speak, args=("EduLink system ready.",), daemon=True).start()

    try:
        if vision is not None:
            vision.run()                   # camera + window must stay on the main thread
        else:
            print("Device audio test mode. Press Ctrl+C to stop.")
            while True:
                time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        if vision is not None:
            vision.running = False
        voice.running = False
        tracker.stop()
        if hub is not None:
            hub.stop()
        print("\nEduLink shutdown complete.")
        print("See the weekly summary with:  python report.py" + (" --demo" if args.demo else ""))


if __name__ == "__main__":
    main()
