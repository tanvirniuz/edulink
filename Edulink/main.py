import argparse
import os
import sys
import threading

try:
    from dotenv import load_dotenv
    load_dotenv()                      # reads provider keys and settings from .env
except ImportError:
    pass

from core.config import Clock, make_settings
from core.db import Store
from core.llm import LLMUnavailable
from core.scheduler import Scheduler
from core.tracker import ActivityTracker
from core.vision import VisionEngine
from core.voice import VoiceAgent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true",
                    help="compressed school week: one 'day' = 5 minutes, for testing with 3-4 people")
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
    if not os.path.exists("data/lesson.txt"):
        print("Tip: write today's lesson topic in data/lesson.txt "
              "(for example: Photosynthesis, grade 7). Using a general topic for now.")

    settings = make_settings(args.demo)
    if args.demo:
        for suffix in ("", "-wal", "-shm"):
            try:
                os.remove(settings.db_path + suffix)
            except OSError:
                pass
    clock = Clock(settings)
    store = Store(settings.db_path)

    vision = VisionEngine()
    for name in vision.database:                       # everyone with a photo in faces/ is enrolled
        store.add_student(name)
    print("Enrolled students:", ", ".join(store.students()) or "(none yet: add photos to faces/)")

    scheduler = Scheduler(store, settings, clock)
    scheduler.ensure_plan(clock.today())
    tracker = ActivityTracker(store, settings, clock)

    try:
        voice = VoiceAgent(store=store, scheduler=scheduler, clock=clock, settings=settings)
    except LLMUnavailable as e:
        print("\n", e)
        sys.exit(1)

    threading.Thread(target=tracker.run, daemon=True).start()
    threading.Thread(target=voice.listen_and_reply, daemon=True).start()
    threading.Thread(target=voice.monitor_vision_state, daemon=True).start()
    threading.Thread(target=voice.speak, args=("EduLink system ready.",), daemon=True).start()

    try:
        vision.run()                   # camera + window must stay on the main thread
    except KeyboardInterrupt:
        pass
    finally:
        vision.running = False
        voice.running = False
        tracker.stop()
        print("\nEduLink shutdown complete.")
        print("See the weekly summary with:  python report.py" + (" --demo" if args.demo else ""))


if __name__ == "__main__":
    main()
