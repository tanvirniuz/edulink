"""Local teacher API. Does not start cameras, microphones, or the legacy robot."""
import importlib.util
import os
import secrets
import asyncio
import json
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from starlette.applications import Starlette
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route, Mount
from starlette.staticfiles import StaticFiles

from core.db import Store
from core.sessions import Sessions
from core.students import Students

ROOT = Path(__file__).resolve().parent.parent


def create_app(db_path=None, *, access_token=None, allowed_hosts=None, runtime_enabled=False, classroom_factory=None,
               workspace_root=None, require_devices=False):
    if access_token is not None and (not isinstance(access_token, str) or len(access_token) < 32):
        raise ValueError("Phone access token must be at least 32 characters")
    @asynccontextmanager
    async def lifespan(app):
        app.state.store = Store(str(db_path or ROOT / "data" / "edulink.db"))
        app.state.students = Students(app.state.store)
        app.state.sessions = Sessions(app.state.store)
        app.state.classroom = None
        app.state.connections = None
        lease=None
        if runtime_enabled:
            from core.runtime_lock import RuntimeLock
            try:
                lease=RuntimeLock(app.state.store.path).acquire()
            except Exception:
                app.state.store.close()
                raise
            from core.classroom import Classroom
            app.state.classroom = (classroom_factory or Classroom)(app.state.store)
            from core.classroom_hardware import ClassroomHardware
            app.state.classroom.hardware = ClassroomHardware(app.state.classroom, workspace_root or ROOT)
            from core.connections import ConnectionGate
            app.state.connections=ConnectionGate(app.state.classroom,required=require_devices)
            if require_devices:
                app.state.classroom.connection_check=app.state.connections.allowed
                app.state.connections.start()
                app.state.connections.start_monitor()
        try:
            yield
        finally:
            stopped=True
            if app.state.connections:app.state.connections.close()
            if app.state.classroom:
                stopped=await asyncio.to_thread(app.state.classroom.close)
            if stopped:
                app.state.store.close()
                if lease:lease.release()
            else:
                import threading
                def cleanup():
                    app.state.classroom.thread.join()
                    app.state.store.close()
                    if lease:lease.release()
                threading.Thread(target=cleanup,daemon=True).start()

    def readiness(request):
        active = [s for s in request.app.state.students.list() if s["enrollment_status"] == "active"]
        classroom=request.app.state.classroom
        hardware=classroom.hardware.status() if classroom and classroom.hardware else {}
        return [
            {"name": "Student records", "status": "ready" if active else "warning",
             "detail": f"{len(active)} active students; check in attendance before class."},
            {"name": "Persistent database", "status": "ready", "detail": "SQLite records available."},
            {"name": "AI configuration", "status": "configured" if any(os.getenv(k) for k in
             ("OPENAI_API_KEY", "GROQ_API_KEY", "GEMINI_API_KEY", "OLLAMA_MODEL")) else "warning",
             "detail": "Configuration only; provider connectivity has not been tested."},
            {"name": "Audio software", "status": "installed" if importlib.util.find_spec("sounddevice") else "warning",
             "detail": "Microphone and speaker require a physical test."},
            {"name": "Camera", "status": "observing" if hardware.get('camera_fresh') else "started" if hardware.get('camera_running') else "off",
             "detail": "Start camera in Classroom Monitoring; only consented enrolled names are matched."},
            {"name": "Robot and student devices", "status": "connected" if any(d['online'] for d in hardware.get('devices',[])) else "offline",
             "detail": "Connect the polling hub under Device Status; stop a separate main.py first."},
            {"name": "Teaching engine", "status": "ready" if classroom else "off",
             "detail": "Prepare generates an AI outline; BEGIN CLASS starts short explanations and interaction."},
            {"name": "Lesson outline", "status": "per session",
             "detail": "Each lesson shows its own Preparing / Ready / Failed status. BEGIN CLASS unlocks only when Ready."},
        ]

    async def home(request):
        return FileResponse(ROOT / "web" / "index.html")

    async def display_page(request):
        return FileResponse(ROOT / 'web' / 'display.html')

    async def display_state(request):
        from core.presentation import display_snapshot
        gate=request.app.state.connections
        if gate and not gate.allowed():
            payload=display_snapshot(None,{})
            payload['title']='Waiting for classroom devices.'
            return JSONResponse(payload)
        classroom = request.app.state.classroom
        runtime = classroom.snapshot() if classroom else {}
        sid = runtime.get('session_id')
        lesson = request.app.state.sessions.get(sid) if sid else None
        return JSONResponse(display_snapshot(lesson, runtime))

    def performance(store, profiles):
        """Answer average (decides the category) and this week's camera attention (shown only)."""
        from datetime import date, timedelta
        today = date.today()
        monday = (today - timedelta(days=today.weekday())).isoformat()
        scores = {r['student_id']: r for r in store._q(
            "SELECT student_id,AVG(score) AS average,COUNT(score) AS n FROM learning_attempts GROUP BY student_id")}
        result = {}
        for p in profiles:
            week = store.totals(p['legacy_name'], monday, today.isoformat())
            score = scores.get(p['student_id'])
            result[p['student_id']] = {
                'answer_pct': int(score['average']*100 + 0.5 + 1e-9) if score and score['n'] else None,
                'scored': score['n'] if score else 0,
                'attentive_week_pct': round(100*week['attentive_s']/week['observed_s']) if week['observed_s'] else None,
                'observed_week_min': round(week['observed_s']/60, 1)}
        return result

    async def state(request):
        store = request.app.state.store
        gate=request.app.state.connections
        connection=gate.snapshot() if gate else {'required':False,'ready':True,'admitted':True}
        if gate and not gate.allowed():
            return JSONResponse({'connection':connection,'teaching_state':'IDLE','mode':'real'})
        profiles = request.app.state.students.list()
        sessions = request.app.state.sessions.list()
        week = store.latest_week()
        classroom = request.app.state.classroom
        live = classroom.snapshot() if classroom else {}
        return JSONResponse({"connection":connection,"students": profiles, "sessions": sessions,
            "attendance": store._q("SELECT * FROM session_attendance"),
            "readiness": readiness(request), "week": week,
            "plan": store.plan_rows(week) if week else [],
            "capabilities": {"teaching": bool(classroom), "live_monitoring": bool(classroom)},
            "classroom": live,
            "settings": classroom.settings() if classroom else {},
            "events": store._q("SELECT e.*,p.full_name FROM classroom_events e LEFT JOIN student_profiles p USING(student_id) ORDER BY e.id DESC LIMIT 100"),
            "attempts": store._q("SELECT a.*,p.full_name FROM learning_attempts a JOIN student_profiles p USING(student_id) ORDER BY a.id DESC LIMIT 200"),
            "preparation": {s['session_id']: classroom.preparation(s['session_id'])
                            for s in sessions if s['status'] != 'ended'} if classroom else {},
            "performance": performance(store, profiles),
            "schedule": classroom.schedule() if classroom else [],
            "coverage": classroom.coverage() if classroom else {},
            "hardware": classroom.hardware.status() if classroom and classroom.hardware else {},
            "warning_readiness": classroom.hardware.warning_readiness() if classroom and classroom.hardware else [],
            "enrollment": classroom.hardware.enrollment_status() if classroom and classroom.hardware else None,
            "mode": "real", "teaching_state": live.get('state', 'IDLE')})

    async def detail(request):
        return JSONResponse(request.app.state.students.detail(request.path_params["sid"]))

    def check_device_id(request, data):
        """A Device ID must be one of the configured EduLink boards (e.g. dev1)."""
        classroom = request.app.state.classroom
        device = data.get('device_id')
        if not classroom or not classroom.hardware or not isinstance(device, str) or not device.strip():
            return
        from core.connections import configuration
        configured = configuration(classroom.hardware.root)['devices']
        if configured and device.strip() not in configured:
            raise ValueError(f"Unknown device ID '{device.strip()[:40]}'. Choose one of your boards: {', '.join(sorted(configured))} "
                             "(the DEVICE_ID in the ESP32 firmware). The student's ID number goes in Student ID.")

    async def mutate(request):
        # Custom header + JSON prevent cross-origin browser form submissions.
        if request.headers.get("x-edulink-client") != "dashboard":
            return JSONResponse({"error": "Use the local EduLink dashboard"}, status_code=403)
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/"):
            return JSONResponse({"error": "Cross-origin action refused"}, status_code=403)
        if request.headers.get("content-type", "").split(";")[0] != "application/json":
            return JSONResponse({"error": "Expected JSON"}, status_code=415)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 220000:
                return JSONResponse({"error": "Request too large"}, status_code=413)
        import json
        try:
            data = json.loads(body)
        except (ValueError, UnicodeDecodeError):
            raise ValueError("Invalid JSON")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        students = request.app.state.students
        sessions = request.app.state.sessions
        path = request.url.path
        sid = request.path_params.get("sid")
        if path.startswith("/api/students") and path.endswith("/delete"):
            classroom = request.app.state.classroom
            if classroom:
                pending = classroom.snapshot().get('pending') or {}
                if pending.get('student_id') == sid:
                    raise ValueError("This student has an open question in the live class. Answer, review or end it first.")
            confirmed = isinstance(data.get('confirm_name'), str) and students.store._q(
                "SELECT 1 FROM student_profiles WHERE student_id=? AND full_name=?", (sid, data['confirm_name'].strip()))
            # Face photos are found through the profile, so remove them first (only once confirmed).
            photos = classroom.hardware.remove_face_photos(sid) if confirmed and classroom and classroom.hardware else 0
            result = {**students.delete(sid, data.get('confirm_name')), 'face_photos_removed': photos,
                      'restart_camera': bool(classroom and classroom.hardware and classroom.hardware.camera_requested)}
            return JSONResponse(result)
        if path.startswith("/api/students"):
            check_device_id(request, data)
            result = students.save(data, sid)
            classroom = request.app.state.classroom
            # Withdrawn consent (or inactivation) removes the stored face photo.
            if classroom and classroom.hardware and (not result.get('face_consent') or result.get('enrollment_status') != 'active'):
                classroom.hardware.remove_face_photos(result['student_id'])
        elif path.startswith('/api/classroom/'):
            classroom = request.app.state.classroom
            if classroom is None:
                raise ValueError("Start this app with teaching enabled through dashboard.py")
            action = request.path_params['action']
            if action == 'settings':
                result = classroom.settings(data)
            elif action == 'connection_setup':
                result=request.app.state.connections.configure(data)
            elif action == 'connection_retry':
                request.app.state.connections.start()
                result=request.app.state.connections.snapshot()
            elif action == 'enter':
                result=request.app.state.connections.enter()
            elif action == 'attendance_call':
                if not isinstance(data.get('session_id'), str):
                    raise ValueError('Choose a class session')
                result = classroom.hardware.call_attendance(data['session_id'])
            elif action == 'enroll_start':
                check_device_id(request, data)
                result = classroom.hardware.enrollment_start(data)
            elif action == 'enroll_cancel':
                result = classroom.hardware.enrollment_cancel() or {}
            elif action == 'camera_setup':
                from core.camera_runtime import save_runtime
                if classroom.hardware.camera is not None and classroom.hardware.camera.poll() is None:
                    raise ValueError('Close and reopen EduLink before changing a loaded camera runtime')
                result = save_runtime(classroom.hardware.root,data)
            elif action == 'hardware':
                if data.get('name') not in ('camera_start','camera_stop','devices_start','devices_stop','speaker_test','ai_test'):
                    raise ValueError('Unknown hardware action')
                import uuid
                job_id=str(uuid.uuid4())
                # Keep bounded history; each request gets its own observable result.
                jobs=classroom.hardware.jobs
                while len(jobs)>=20:jobs.pop(next(iter(jobs)))
                jobs[job_id]={'name':data['name'],'status':'queued','message':'Waiting for the classroom worker.'}
                try:classroom.enqueue('hardware',classroom.sid,{**data,'job_id':job_id})
                except Exception:
                    jobs.pop(job_id,None);raise
                result={'queued':True,'job_id':job_id}
            elif action == 'dismiss':
                store = request.app.state.store
                store._x("UPDATE classroom_events SET dismissed=1 WHERE id=?", (data.get('event_id'),))
                result = {'ok': True}
            elif action == 'review':
                verdict = data.get('verdict')
                reason = data.get('reason', '').strip()
                if verdict not in ('correct','partial','incorrect','unclear') or not reason or len(reason)>2000:
                    raise ValueError("Choose a valid verdict and give a review reason")
                if not request.app.state.store._q('SELECT id FROM learning_attempts WHERE id=?',(data.get('question_id'),)):
                    raise LookupError('Question not found')
                classroom.enqueue('review',classroom.sid,{'question_id':data['question_id'],'verdict':verdict,'reason':reason})
                result = {'queued': True}
            elif action == 'category':
                category = data.get('category')
                reason = data.get('reason', '').strip()
                if category not in ('GREEN','YELLOW','RED','UNCLASSIFIED') or not reason or len(reason)>2000:
                    raise ValueError("Choose a category and explain the correction")
                from core.students import timestamp
                store = request.app.state.store
                with store.lock, store.conn:
                    store.conn.execute("UPDATE student_profiles SET category=? WHERE student_id=?",(category,data.get('student_id')))
                    store.conn.execute("INSERT INTO category_history(student_id,category,reason,source,created_at) VALUES(?,?,?,?,?)",
                        (data.get('student_id'),category,reason,'teacher',timestamp()))
                result = {'ok':True}
            elif action in ('ask','chat','answer'):
                session = sessions.get(data.get('session_id', ''))
                if session['status'] != 'active':
                    raise ValueError("Begin or resume the class first")
                if action in ('chat','answer') and (not isinstance(data.get('text'),str) or not 1<=len(data['text'].strip())<=4000):
                    raise ValueError("Enter a question or answer (up to 4,000 characters)")
                classroom.enqueue(action,session['session_id'],data)
                result = {'queued':True}
            else:
                raise ValueError("Unknown classroom action")
        elif path.endswith("/attendance"):
            result = sessions.attendance(sid, data)
        elif sid:
            classroom = request.app.state.classroom
            action = request.path_params['action']
            if classroom and action == 'prepare':
                # Validate first: a refused prepare must not change the saved session.
                sessions.get(sid)
                classroom.check_prepare(sid)
                result = sessions.transition(sid, 'prepare', placeholder_outline=False)
                classroom.request_prepare(sid)
                result = {**result, 'preparation': classroom.preparation(sid)}
                return JSONResponse(result)
            if classroom and action == 'begin' and classroom.begin_blocker(sid):
                raise ValueError(classroom.begin_blocker(sid))
            if classroom and action == 'resume' and not classroom._load(sid).get('sections'):
                raise ValueError("Prepare the AI lesson successfully first")
            result = sessions.transition(sid, request.path_params["action"])
            if classroom:
                classroom.enqueue(action, sid)
        else:
            result = sessions.create(data)
        return JSONResponse(result)

    async def invalid(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=400)

    async def missing(request, exc):
        return JSONResponse({"error": str(exc)}, status_code=404)

    async def audio(request):
        if request.headers.get('x-edulink-client') != 'dashboard':
            return JSONResponse({'error':'Use the classroom controls'},status_code=403)
        origin = request.headers.get('origin')
        if origin and origin != str(request.base_url).rstrip('/'):
            return JSONResponse({'error':'Cross-origin recording refused'},status_code=403)
        classroom = request.app.state.classroom
        if classroom is None:
            raise ValueError('Teaching is not enabled')
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body)>2*1024*1024:
                return JSONResponse({'error':'Recording too long; keep it under 30 seconds'},status_code=413)
        if len(body)<1000:
            raise ValueError('Recording is empty or too short; no score has been assigned')
        ctype = request.headers.get('content-type','').split(';')[0]
        extensions = {'audio/webm':'.webm','audio/mp4':'.m4a','audio/ogg':'.ogg','audio/wav':'.wav'}
        if ctype not in extensions:
            raise ValueError('Unsupported recording format')
        from core.llm import transcribe
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/('recording'+extensions[ctype])
            path.write_bytes(body)
            text=await asyncio.to_thread(transcribe,str(path))
        return JSONResponse({'text':text,'requires_confirmation':True})

    async def face_photo(request):
        if request.headers.get('x-edulink-client') != 'dashboard':
            return JSONResponse({'error':'Use the local EduLink dashboard'},status_code=403)
        origin = request.headers.get('origin')
        if origin and origin != str(request.base_url).rstrip('/'):
            return JSONResponse({'error':'Cross-origin upload refused'},status_code=403)
        classroom = request.app.state.classroom
        if classroom is None or classroom.hardware is None:
            raise ValueError('Face photos require the EduLink desktop app')
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > 6*1024*1024:
                return JSONResponse({'error':'Face photo is too large; use an image under 6 MB'},status_code=413)
        ctype = request.headers.get('content-type','').split(';')[0]
        result = classroom.hardware.save_face_photo(request.path_params['sid'], bytes(body), ctype)
        return JSONResponse(result)

    async def export(request):
        import csv
        import io
        from starlette.responses import Response
        out=io.StringIO()
        fields=['student','topic','question','answer','verdict','score','reason','review_status','asked_at']
        writer=csv.writer(out);writer.writerow(fields)
        for r in request.app.state.store._q("SELECT a.*,p.full_name AS student FROM learning_attempts a JOIN student_profiles p USING(student_id) ORDER BY a.id"):
            # Spreadsheet formula neutralization for student and AI supplied text.
            writer.writerow([("'"+str(r[k])) if isinstance(r[k],str) and r[k].lstrip().startswith(('=','+','-','@')) else r[k] for k in fields])
        return Response(out.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename="edulink_answers.csv"'})

    app = Starlette(lifespan=lifespan, routes=[
        Route("/", home), Route("/api/state", state),
        Route('/display', display_page), Route('/api/display', display_state),
        Route("/api/students", mutate, methods=["POST"]),
        Route("/api/students/{sid}", detail),
        Route("/api/students/{sid}", mutate, methods=["PUT"]),
        Route("/api/students/{sid}/face", face_photo, methods=["POST"]),
        Route("/api/students/{sid}/delete", mutate, methods=["POST"]),
        Route("/api/sessions", mutate, methods=["POST"]),
        Route("/api/sessions/{sid}/attendance", mutate, methods=["POST"]),
        Route("/api/sessions/{sid}/{action}", mutate, methods=["POST"]),
        Route("/api/classroom/{action}", mutate, methods=["POST"]),
        Route("/api/audio",audio,methods=['POST']),
        Route("/api/export",export),
        Mount("/assets", StaticFiles(directory=ROOT / "web"), name="assets"),
    ], exception_handlers={ValueError: invalid, LookupError: missing})
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts or ["127.0.0.1", "localhost", "[::1]"])

    async def headers(request, call_next):
        if access_token is not None:
            supplied = request.headers.get("authorization", "")
            if not secrets.compare_digest(supplied.encode("utf-8"), ("Bearer " + access_token).encode("utf-8")):
                return JSONResponse({"error": "Phone access key is missing or invalid"}, status_code=401,
                                    headers={"Cache-Control": "no-store"})
        gate=getattr(request.app.state,'connections',None)
        allowed_paths=('/', '/display','/api/state','/api/display',
                       '/api/classroom/connection_setup','/api/classroom/connection_retry','/api/classroom/enter')
        safety_action=request.url.path.endswith(('/pause','/end'))
        if (gate and request.url.path.startswith('/api/') and request.url.path not in allowed_paths
                and not safety_action and not gate.allowed()):
            return JSONResponse({'error':'Connect all required devices and enter the classroom first'},status_code=403,
                                headers={'Cache-Control':'no-store'})
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        # The classroom display renders Mermaid diagrams, which emit inline SVG
        # styles. Scripts stay restricted to this app's own files everywhere.
        style_src = "'self' 'unsafe-inline'" if request.url.path == '/display' else "'self'"
        response.headers["Content-Security-Policy"] = (
            f"default-src 'self'; script-src 'self'; style-src {style_src}; "
            "object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'")
        return response
    app.add_middleware(BaseHTTPMiddleware, dispatch=headers)
    return app
