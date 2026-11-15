"""Camera-only process; recognition is limited to active consented profiles."""
import argparse
import json
import threading
import time
from pathlib import Path
from dotenv import load_dotenv
from core.db import Store


def main():
    root=Path(__file__).resolve().parent
    load_dotenv(root/'.env')
    ap=argparse.ArgumentParser();ap.add_argument('--db',required=True)
    ap.add_argument('--control-file');ap.add_argument('--status-file');args=ap.parse_args()
    from core.vision import VisionEngine
    store=Store(args.db)
    engine=None
    def desired():
        if not args.control_file:return 'running'
        try:return json.loads(Path(args.control_file).read_text())['desired']
        except (OSError,ValueError,KeyError):return 'stopped'
    def status(phase,error=''):
        if args.status_file:
            path=Path(args.status_file);tmp=path.with_suffix('.tmp')
            tmp.write_text(json.dumps({'phase':phase,'error':error}));tmp.replace(path)
    try:
        status('loading')
        allowed={p['legacy_name'] for p in store._q("SELECT legacy_name FROM student_profiles WHERE face_consent=1 AND enrollment_status='active'")}
        engine=VisionEngine(allowed_names=allowed)
        if not args.control_file:
            engine.run();return
        def watch():
            while desired()!='shutdown':
                if desired()!='running':engine.running=False
                time.sleep(.1)
            engine.running=False
        threading.Thread(target=watch,daemon=True).start()
        while desired()!='shutdown':
            if desired()!='running':
                status('stopped');time.sleep(.15);continue
            allowed={p['legacy_name'] for p in store._q("SELECT legacy_name FROM student_profiles WHERE face_consent=1 AND enrollment_status='active'")}
            engine.database=engine._load_face_database('faces',allowed)
            engine.tracks=[];engine.running=True
            status('opening')
            worked=engine.run(close_models=False)
            if desired()=='running':
                Path(args.control_file).write_text(json.dumps({'desired':'stopped'}))
            status('stopped' if worked else 'failed','' if worked else 'Cannot open/read the configured camera. Close other camera apps and check EDULINK_CAMERA.')
            if not worked:
                while desired()=='stopped':time.sleep(.15)
    except Exception as exc:
        status('failed',str(exc)[:600]);raise
    finally:
        if engine and args.control_file:engine.landmarker.close()
        store.close()


if __name__=='__main__':main()
