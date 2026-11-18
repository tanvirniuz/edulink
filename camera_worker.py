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
    ap=argparse.ArgumentParser();ap.add_argument('--db',required=True)
    ap.add_argument('--workspace',help='Recordings/state and consented face folder; models stay in source folder')
    ap.add_argument('--control-file');ap.add_argument('--status-file');args=ap.parse_args()
    workspace=Path(args.workspace).resolve() if args.workspace else root
    load_dotenv(workspace/'.env')
    if workspace!=root:load_dotenv(root/'.env')
    store=None
    engine=None
    def desired():
        if not args.control_file:return 'running'
        try:return json.loads(Path(args.control_file).read_text())['desired']
        except (OSError,ValueError,KeyError):return 'stopped'
    recognised=[]
    def status(phase,error=''):
        if args.status_file:
            path=Path(args.status_file);tmp=path.with_suffix('.tmp')
            # Names whose consented face photo produced a usable face template.
            tmp.write_text(json.dumps({'phase':phase,'error':error,'recognisable':sorted(recognised)}))
            for attempt in range(10):
                try:tmp.replace(path);break
                except PermissionError:
                    if attempt==9:raise
                    time.sleep(.01)
    try:
        status('loading')
        # Import/model dependency errors must reach the same failure reporting
        # path as camera errors, rather than leaving the dashboard at loading.
        from core.vision import VisionEngine
        store=Store(args.db)
        allowed={p['legacy_name'] for p in store._q("SELECT legacy_name FROM student_profiles WHERE face_consent=1 AND enrollment_status='active'")}
        engine=VisionEngine(data_file=str(workspace/'data'/'classroom_state.json'),
                            allowed_names=allowed,faces_dir=str(workspace/'faces'))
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
            engine.database=engine._load_face_database(str(workspace/'faces'),allowed)
            recognised[:]=list(engine.database)
            engine.tracks=[];engine.running=True
            status('opening')
            worked=engine.run(close_models=False)
            if desired()=='running':
                Path(args.control_file).write_text(json.dumps({'desired':'stopped'}))
            status('stopped' if worked else 'failed','' if worked else 'Cannot open/read the configured camera. Close other camera apps and check EDULINK_CAMERA.')
            if not worked:
                while desired()=='stopped':time.sleep(.15)
    except (Exception, SystemExit) as exc:
        status('failed',str(exc)[:600]);raise
    finally:
        if engine and args.control_file:engine.landmarker.close()
        if store:store.close()


if __name__=='__main__':main()
