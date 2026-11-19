"""Single-owner teaching worker. HTTP requests enqueue work; pauses cancel speech."""
import json
import queue
import threading
import time
from datetime import datetime, timedelta

from core.students import timestamp
from core.sessions import Sessions
from core.teaching import TeachingBrain, ClassroomSpeaker

DEFAULTS = {"speech_enabled": True, "monitoring_enabled": False, "segment_pause_s": 8,
            "answer_timeout_s": 45, "warning_cooldown_s": 60,
            "category_min_answers": 3, "category_mode": "absolute"}


class Classroom:
    def __init__(self, store, brain=None, speaker=None, start_worker=True):
        self.store, self.sessions = store, Sessions(store)
        self.brain, self.speaker = brain or TeachingBrain(), speaker or ClassroomSpeaker()
        self.lock = threading.RLock()
        self.jobs = queue.Queue(maxsize=32)
        self.running = True
        self.sid = None
        self.next_at = 0
        self.runtime = {}
        self.thread = None
        self.hardware = None
        self.connection_check = None
        # Never resume speech on application launch after an interrupted class.
        for row in store._q("SELECT session_id FROM class_sessions WHERE status='active'"):
            store._x("UPDATE class_sessions SET status='paused',teaching_state='IDLE' WHERE session_id=?", (row['session_id'],))
        # A preparation job does not survive a restart; never leave it "preparing".
        for row in store._q("SELECT session_id,payload FROM classroom_runtime"):
            saved = json.loads(row['payload'])
            if (saved.get('preparation') or {}).get('status') in ('queued', 'preparing'):
                saved['preparation'] = self._prep_record('failed', 'AI lesson preparation was interrupted',
                    'EduLink closed before preparation finished. Prepare the lesson again.')
                saved['state'] = 'IDLE'
                store._x("UPDATE classroom_runtime SET payload=? WHERE session_id=?", (json.dumps(saved), row['session_id']))
                store._x("UPDATE class_sessions SET teaching_state='IDLE' WHERE session_id=?", (row['session_id'],))
        paused=store._q("SELECT session_id FROM class_sessions WHERE status='paused' ORDER BY created_at DESC LIMIT 1")
        if paused:
            self.sid=paused[0]['session_id']
            self.runtime=self._load(self.sid)
            self.runtime['state']='IDLE'
        self.last_tick=time.monotonic()
        if start_worker:
            self.thread = threading.Thread(target=self._loop, daemon=True, name="classroom")
            self.thread.start()

    def settings(self, data=None):
        rows = self.store._q("SELECT payload FROM classroom_settings WHERE id=1")
        config = {**DEFAULTS, **(json.loads(rows[0]['payload']) if rows else {})}
        if data is not None:
            if set(data) - set(DEFAULTS):
                raise ValueError("Unknown setting")
            for name in ('speech_enabled', 'monitoring_enabled'):
                if name in data and type(data[name]) is not bool:
                    raise ValueError(f"{name} must be true or false")
            for name, low, high in [('segment_pause_s', 2, 120), ('answer_timeout_s', 10, 180),
                    ('warning_cooldown_s', 20, 600), ('category_min_answers', 3, 100)]:
                if name in data and (type(data[name]) is not int or not low <= data[name] <= high):
                    raise ValueError(f"{name} must be {low}–{high}")
            if 'category_mode' in data and data['category_mode'] not in ('absolute', 'percentile'):
                raise ValueError("Choose absolute or percentile categories")
            config.update(data)
            self.store._x("INSERT INTO classroom_settings VALUES(1,?) ON CONFLICT(id) DO UPDATE SET payload=excluded.payload", (json.dumps(config),))
        return config

    def event(self, kind, detail, student_id=None):
        self.store._x("INSERT INTO classroom_events(session_id,student_id,kind,detail,created_at) VALUES(?,?,?,?,?)",
                      (self.sid, student_id, kind, str(detail)[:4000], timestamp()))

    def _load(self, sid):
        rows = self.store._q("SELECT payload FROM classroom_runtime WHERE session_id=?", (sid,))
        return json.loads(rows[0]['payload']) if rows else {"sections": [], "cursor": 0, "pending": None,
                    "state": "IDLE", "last_text": "", "error": "", "greeted": False}

    def _save(self, state=None):
        with self.lock:
            if state:
                self.runtime['state'] = state
            self.store._x("INSERT INTO classroom_runtime VALUES(?,?) ON CONFLICT(session_id) DO UPDATE SET payload=excluded.payload",
                          (self.sid, json.dumps(self.runtime)))
            self.store._x("UPDATE class_sessions SET teaching_state=? WHERE session_id=?", (self.runtime['state'], self.sid))

    def snapshot(self):
        with self.lock:
            return {"session_id": self.sid, **json.loads(json.dumps(self.runtime)), "queued": self.jobs.qsize()}

    @staticmethod
    def _prep_record(status, message, error='', **extra):
        return {'status': status, 'message': message, 'error': error, 'updated_at': timestamp(), **extra}

    def _update_runtime(self, sid, **fields):
        """Persist runtime fields for any session without disturbing the worker's live copy."""
        with self.lock:
            if sid == self.sid:
                self.runtime.update(fields)
                self._save()
                return
            saved = self._load(sid)
            saved.update(fields)
            self.store._x("INSERT INTO classroom_runtime VALUES(?,?) ON CONFLICT(session_id) DO UPDATE SET payload=excluded.payload",
                          (sid, json.dumps(saved)))

    def preparation(self, sid):
        """Preparation status of one session: not_prepared, queued, preparing, ready or failed."""
        with self.lock:
            saved = json.loads(json.dumps(self.runtime if sid == self.sid else self._load(sid)))
        sections, slides = saved.get('sections') or [], saved.get('slides') or []
        prep = dict(saved.get('preparation') or {})
        if not prep:
            # Records written before preparation status existed.
            if sections:
                prep = {'status': 'ready', 'message': f'Lesson ready: {len(sections)} sections', 'error': ''}
            elif saved.get('error'):
                prep = {'status': 'failed', 'message': 'AI lesson preparation failed', 'error': saved['error']}
            else:
                prep = {'status': 'not_prepared', 'message': 'Not prepared yet', 'error': ''}
        if prep['status'] == 'ready' and not sections:
            prep = {'status': 'failed', 'message': 'Prepared lesson content is missing', 'error': 'Prepare the lesson again.'}
        prep['sections'] = list(sections) if prep['status'] == 'ready' else []
        prep['slide_titles'] = [s.get('title', '') for s in slides] if prep['status'] == 'ready' else []
        return prep

    def check_prepare(self, sid):
        """Validate before any session state changes, so a refused prepare changes nothing."""
        live = self.store._q("SELECT session_id FROM class_sessions WHERE status IN ('active','paused') AND session_id<>?", (sid,))
        if live:
            raise ValueError('End the current class before preparing a different lesson')
        if self.preparation(sid)['status'] in ('queued', 'preparing'):
            raise ValueError('This lesson is already being prepared; wait for it to finish')

    def request_prepare(self, sid):
        # Clear old content immediately so BEGIN cannot use a stale preparation.
        self._update_runtime(sid, sections=[], slides=[], display_index=0, cursor=0, pending=None, greeted=False,
                             error='', preparation=self._prep_record('queued', 'Waiting for the classroom worker…'))
        try:
            self.enqueue('prepare', sid)
        except Exception as exc:
            self._update_runtime(sid, preparation=self._prep_record('failed', 'AI lesson preparation could not start', str(exc)))
            raise

    def begin_blocker(self, sid):
        """Reason BEGIN CLASS is not allowed for this session, or None."""
        prep = self.preparation(sid)
        if prep['status'] == 'ready':
            return None
        if prep['status'] in ('queued', 'preparing'):
            return f"The AI lesson is still being prepared ({prep['message']}). Begin when it is ready."
        if prep['status'] == 'failed':
            return f"AI lesson preparation failed: {prep['error'] or prep['message']} Retry preparation before beginning."
        return "Prepare the AI lesson successfully first."

    def enqueue(self, action, sid, data=None):
        if action=='prepare':
            live=self.store._q("SELECT session_id FROM class_sessions WHERE status IN ('active','paused') AND session_id<>?",(sid,))
            if live:
                raise ValueError('End the current class before preparing a different lesson')
        if action in ('pause', 'end'):
            self.speaker.stop()
        if action == 'begin' and self.begin_blocker(sid):
            raise ValueError(self.begin_blocker(sid))
        if action == 'resume':
            if not self._load(sid).get('sections'):
                raise ValueError("Prepare the AI lesson successfully before beginning or resuming")
        try:
            self.jobs.put_nowait((action, sid, data or {}))
        except queue.Full as exc:
            raise ValueError("Classroom is busy; wait before sending another action") from exc

    def _active(self):
        return self.running and self.sid and self.sessions.get(self.sid)['status'] == 'active'

    def _say(self, text, state, student_id=None):
        if not self._active():
            return
        self.runtime['last_text'] = text
        self._save(state)
        self.event('speech', text)
        if student_id and self.hardware and self.hardware.hub:
            profiles=self.store._q("SELECT legacy_name FROM student_profiles WHERE student_id=?",(student_id,))
            dev=self.hardware.hub.dev_for(profiles[0]['legacy_name']) if profiles else None
            if dev:
                self.hardware.hub.send(dev,'ask' if state=='ASKING_QUESTION' else 'feedback',text=text)
                self.hardware.hub.say(dev,text)
                return
        if self.settings()['speech_enabled']:
            self.speaker.say(text)

    def handle(self, action, sid, data=None):
        data = data or {}
        if action in ('prepare','begin','resume') and self.connection_check and not self.connection_check():
            message='Required devices disconnected. Reconnect them before starting or resuming teaching.'
            if action=='prepare':
                self._update_runtime(sid,preparation=self._prep_record('failed','AI lesson preparation could not start',message))
            raise ValueError(message)
        if action=='hardware':
            self.hardware.execute_job(data['name'],data['job_id'])
            return
        if action=='review':
            verdict=data['verdict']
            score={'correct':1,'partial':.5,'incorrect':0,'unclear':None}[verdict]
            self.store._x("UPDATE learning_attempts SET verdict=?,score=?,reason=?,review_status='teacher',answered_at=COALESCE(answered_at,?) WHERE id=?",
                (verdict,score,data['reason'],timestamp(),data['question_id']))
            if self.runtime.get('pending',{} ) and self.runtime['pending']['id']==data['question_id']:
                self.runtime['pending']=None
                self._save('RESUMING_LESSON')
                self.next_at=time.monotonic()+self.settings()['segment_pause_s']
            self.categories()
            return
        with self.lock:
            if sid != self.sid:
                self.sid, self.runtime = sid, self._load(sid)
            self.runtime['error'] = ''
        lesson = self.sessions.get(sid)
        if action == 'prepare':
            self._prepare(sid, lesson)
        elif action in ('begin', 'resume'):
            if not self._active():
                return
            if not self.runtime.get('greeted'):
                self._say(f"Welcome, everyone. Today we will explore {lesson['topic']}.", 'GREETING')
                if self._active():
                    self.runtime['greeted'] = True
                    self._open_attendance(sid)
            self.next_at = time.monotonic() + 1
            self.last_tick=time.monotonic()
            if self.runtime.get('pending'):
                self.runtime['pending']['deadline']=time.time()+self.settings()['answer_timeout_s']
            self._save('WAITING_FOR_ANSWER' if self.runtime.get('pending') else 'OBSERVING')
        elif action in ('pause', 'end'):
            self._save('IDLE' if action == 'pause' else 'ENDING_CLASS')
            self.event(action, 'Teacher control')
        elif action == 'answer':
            self._answer(data)
        elif action == 'ask':
            if self._active() and not self.runtime.get('pending'):
                self._ask(data.get('student_id'))
        elif action == 'chat':
            if self._active():
                section = self._section()
                response = self.brain.chat(lesson, section, data['text'])
                device = data.get('device')
                if device and not data.get('student_id') and self.hardware and self.hardware.hub:
                    self.hardware.hub.send(device, 'feedback', text=response)  # end the device's waiting state
                # A question from a student device is answered on that device.
                self._say(response, 'ANSWERING_STUDENT', data.get('student_id'))
                if self.runtime.get('pending'):
                    self.runtime['pending']['deadline']=time.time()+self.settings()['answer_timeout_s']
                self._save('WAITING_FOR_ANSWER' if self.runtime.get('pending') else 'RESUMING_LESSON')
                self.next_at = time.monotonic() + self.settings()['segment_pause_s']

    PREP_ATTEMPTS = 3
    retry_wait_s = 20

    def _still_preparing(self, sid):
        return self.running and self.sessions.get(sid)['status'] == 'prepared'

    def _prep_step(self, sid, label, progress, call, **extra):
        """One AI step. Malformed AI output is retried; rate limits are waited out visibly."""
        from core.llm import LLMUnavailable
        for attempt in range(1, self.PREP_ATTEMPTS+1):
            if not self._still_preparing(sid):
                raise ValueError('The class was ended or changed during preparation; nothing was saved.')
            try:
                return call()
            except LLMUnavailable as exc:
                busy = any(word in str(exc) for word in ('rate limited', 'retry in', 'connection problem'))
                if not busy or attempt == self.PREP_ATTEMPTS:
                    raise
                wait = self.retry_wait_s*attempt
                progress(f'{label}: the AI provider is busy or rate limited; retrying in {wait} s '
                         f'(attempt {attempt+1} of {self.PREP_ATTEMPTS})…', **extra)
                deadline = time.monotonic()+wait
                while time.monotonic() < deadline and self._still_preparing(sid):
                    time.sleep(.25)
            except ValueError as exc:
                if attempt == self.PREP_ATTEMPTS:
                    raise ValueError(f'{label}: {exc} (AI returned invalid content {attempt} times)') from exc
                progress(f'{label}: the AI returned invalid content; retrying '
                         f'(attempt {attempt+1} of {self.PREP_ATTEMPTS})…', **extra)

    def _prepare(self, sid, lesson):
        """Generate outline and slides; record Preparing / Ready / Failed for the UI."""
        def progress(message, **extra):
            with self.lock:
                self.runtime['preparation'] = self._prep_record('preparing', message, **extra)
                self._save('PREPARING')
        with self.lock:
            self.runtime.update(sections=[], slides=[], display_index=0, cursor=0, pending=None, greeted=False)
        progress('Generating the lesson outline with AI…', step=0, total=0)
        self.event('lesson_preparing', f"AI lesson preparation started for {lesson['topic']}")
        try:
            sections = self._prep_step(sid, 'Lesson outline', progress, lambda: self.brain.outline(lesson),
                                       step=0, total=0)
            # Keep narration and visual content together, persisted before class.
            make_slide = getattr(self.brain, 'slide', None)
            slides = []
            if callable(make_slide):
                for number, section in enumerate(sections, 1):
                    label = f'Slide {number} of {len(sections)} ({section[:80]})'
                    progress(f'Generating slide {number} of {len(sections)}…', step=number, total=len(sections))
                    slides.append(self._prep_step(sid, label, progress,
                                                  lambda section=section: make_slide(lesson, section),
                                                  step=number, total=len(sections)))
            if self.sessions.get(sid)['status'] != 'prepared':
                raise ValueError('The class was ended or changed during preparation; nothing was saved.')
        except Exception as exc:
            error = str(exc)[:600] or type(exc).__name__
            with self.lock:
                self.runtime['error'] = error
                self.runtime['preparation'] = self._prep_record('failed', 'AI lesson preparation failed', error)
                self._save('IDLE')
            self.event('lesson_prepare_failed', error)
            return
        with self.lock:
            self.runtime.update(sections=sections, slides=slides, display_index=0,
                                cursor=0, pending=None, greeted=False, error='')
            self.runtime['preparation'] = self._prep_record(
                'ready', f'Lesson ready: {len(sections)} sections and {len(slides)} slides')
            self.store._x("UPDATE class_sessions SET outline=? WHERE session_id=?", ('\n'.join(sections), sid))
            self._save('IDLE')
        self.event('lesson_prepared', f'AI lesson prepared: {len(sections)} sections, {len(slides)} slides')

    def _notify_device(self, student_id, text):
        hub = self.hardware.hub if self.hardware else None
        if not hub:
            return
        rows = self.store._q("SELECT legacy_name FROM student_profiles WHERE student_id=?", (student_id,))
        dev = hub.dev_for(rows[0]['legacy_name']) if rows else None
        if dev:
            hub.send(dev, 'feedback', text=text)

    def _open_attendance(self, sid):
        """At the start of class, ask devices of students not yet checked in to press button 3."""
        if not (self.hardware and self.hardware.hub):
            return
        present = {r['student_id'] for r in self.store._q(
            "SELECT student_id FROM session_attendance WHERE session_id=? AND status='present'", (sid,))}
        active = {r['student_id'] for r in self.store._q(
            "SELECT student_id FROM student_profiles WHERE enrollment_status='active'")}
        if active - present:
            try:
                self.hardware.call_attendance(sid)
            except Exception as exc:  # never let attendance interrupt the lesson
                self.event('attendance_call', f'Attendance call not sent: {str(exc)[:200]}')

    def _section(self):
        parts = self.runtime.get('sections') or [self.sessions.get(self.sid)['topic']]
        return parts[max(0, min(len(parts)-1, self.runtime.get('cursor', 0)-1))]

    def week(self):
        y, w, _ = datetime.now().isocalendar()
        return f"{y}-W{w:02d}"

    def schedule(self):
        students = self.store._q("SELECT p.* FROM student_profiles p WHERE enrollment_status='active' ORDER BY full_name")
        asked = self.store._q("SELECT student_id,COUNT(*) AS n FROM learning_attempts WHERE week=? GROUP BY student_id", (self.week(),))
        counts = {r['student_id']: r['n'] for r in asked}
        today=datetime.now().date()
        monday=today-timedelta(days=today.weekday())
        for i,s in enumerate(students):
            s['opportunities'] = counts.get(s['student_id'], 0)
            s['planned_date']=(monday+timedelta(days=i%5)).isoformat()
        return students

    def coverage(self):
        rows=self.schedule()
        attendance=self.store._q("SELECT student_id,status FROM session_attendance WHERE session_id=?",(self.sid,)) if self.sid else []
        present={r['student_id'] for r in attendance if r['status']=='present'}
        missing=[s for s in rows if s['student_id'] in present and not s['opportunities']]
        duration=self.sessions.get(self.sid)['duration_minutes']*60 if self.sid else 0
        remaining=max(0,duration-self.runtime.get('elapsed_s',0))
        capacity=int(remaining/(self.settings()['answer_timeout_s']+self.settings()['segment_pause_s']+15))
        return {'enrolled':len(rows),'present':len(present),'asked':sum(s['opportunities']>0 for s in rows),
                'not_yet_asked':sum(s['opportunities']==0 for s in rows),
                'absent':sum(r['status']=='absent' for r in attendance),
                'needs_rescheduling':len(missing),'estimated_capacity':capacity,
                'capacity_warning':len(missing)>capacity,'total_questions':sum(s['opportunities'] for s in rows)}

    def _choose(self, target=None):
        present = {r['student_id'] for r in self.store._q(
            "SELECT student_id FROM session_attendance WHERE session_id=? AND status='present'", (self.sid,))}
        eligible = [s for s in self.schedule() if s['student_id'] in present]
        if target:
            return next((s for s in eligible if s['student_id'] == target), None)
        # 1) weekly fairness, 2) never the same student twice in a row, 3) due follow-ups,
        # 4) extra practice weighted by need.
        due = self._revisits_due()
        last = self.runtime.get('last_asked')
        return min(eligible, key=lambda s: (s['opportunities'] > 0,
            len(eligible) > 1 and s['student_id'] == last,
            s['student_id'] not in due,
            s['planned_date']>datetime.now().date().isoformat(),
            max(0,s['opportunities']-1)/self._need(s), s['student_id']), default=None)

    def _need(self, student):
        """Extra-practice weight: Category C 3, B 2, A 1. Before a category exists
        (fewer than the minimum answers), weight by accuracy so far (0% -> 3, 100% -> 1)."""
        weights = {'GREEN': 1, 'YELLOW': 2, 'RED': 3}
        if student.get('category') in weights:
            return weights[student['category']]
        from core.adaptive import mastery
        overall = mastery(self.store, student['student_id'])['overall']
        return 1.0 if overall is None else 1.0 + 2.0 * (1.0 - overall)

    def _revisits_due(self):
        cursor = self.runtime.get('cursor', 0)
        return {r['student_id'] for r in self.runtime.get('revisits') or [] if r['due_cursor'] <= cursor}

    def _ask(self, target=None):
        from core import adaptive
        student = self._choose(target)
        if student is None:
            if target:
                raise ValueError("Check this student's attendance as present before asking")
            return False
        self._save('ASKING_QUESTION')
        revisit = None if target else next((r for r in self.runtime.get('revisits') or []
            if r['student_id'] == student['student_id'] and r['due_cursor'] <= self.runtime.get('cursor', 0)), None)
        topic = revisit['topic'] if revisit else self._section()
        decision = adaptive.decide(self.store, student, topic, revisit=bool(revisit))
        selected = ('Selected after a warning or by the teacher.' if target else
                    adaptive.selection_reason(student, bool(revisit), student['category'],
                                              adaptive.mastery(self.store, student['student_id'])['overall']))
        q = self.brain.question(self.sessions.get(self.sid), {**student, 'teaching_action': decision['action']}, topic)
        if not self._active():
            return False
        if revisit:
            self.runtime['revisits'] = [r for r in self.runtime['revisits'] if r is not revisit]
        cur = self.store._x("INSERT INTO learning_attempts(session_id,student_id,week,topic,question,expected_answer,asked_at,decision) VALUES(?,?,?,?,?,?,?,?)",
            (self.sid,student['student_id'],self.week(),topic,q['question'],q['expected_answer'],timestamp(),adaptive.encode(selected, decision)))
        self.runtime['last_asked'] = student['student_id']
        self.runtime['pending'] = {'id': cur.lastrowid, 'student_id': student['student_id'],
            'student': student['full_name'], 'question': q['question'], 'expected_answer': q['expected_answer'],
            'topic': topic, 'action': decision['action'], 'reason': selected + ' ' + decision['reason'],
            'deadline': time.time()+self.settings()['answer_timeout_s']}
        self.event('decision', f"{decision['action']}: {selected} {decision['reason']}", student['student_id'])
        self._say(f"{student['full_name']}, {q['question']}", 'ASKING_QUESTION',student['student_id'])
        self.runtime['pending']['deadline'] = time.time()+self.settings()['answer_timeout_s']
        self._save('WAITING_FOR_ANSWER')
        return True

    def _answer(self, data):
        if not self._active():
            raise ValueError('Resume the active class before evaluating an answer')
        p = self.runtime.get('pending')
        if not p or data.get('question_id') != p['id'] or data.get('student_id') != p['student_id']:
            raise ValueError("The answer does not match the current student and question")
        text = data.get('text', '').strip()
        if not text:
            raise ValueError("Answer is empty; unclear audio is not marked incorrect")
        # Persist before calling AI so provider failure cannot lose the transcript.
        self.store._x("UPDATE learning_attempts SET answer=? WHERE id=?", (text, p['id']))
        self._save('EVALUATING_ANSWER')
        try:
            grade = self.brain.grade(p['question'], p['expected_answer'], text)
        except Exception:
            self._notify_device(p['student_id'], 'Your answer is saved. Your teacher will review it.')
            raise
        score = {'correct': 1, 'partial': .5, 'incorrect': 0, 'unclear': None}.get(grade['verdict'])
        self.store._x("UPDATE learning_attempts SET answer=?,verdict=?,score=?,reason=?,feedback=?,answered_at=?,review_status='ai' WHERE id=?",
            (text,grade['verdict'],score,grade['reason'],grade['feedback'],timestamp(),p['id']))
        self.runtime['pending'] = None
        self._save('GIVING_FEEDBACK')
        message = grade['feedback']
        if grade['verdict'] in ('incorrect', 'partial'):
            message += self._follow_up(p, text)
        self._say(message, 'GIVING_FEEDBACK',p['student_id'])
        self.categories()
        self._save('RESUMING_LESSON')
        self.next_at = time.monotonic()+self.settings()['segment_pause_s']

    def _follow_up(self, pending, answer):
        """After a wrong or partial answer: re-explain simply now, and revisit once later
        (after the next section, so the student is not questioned again on the spot)."""
        extra = ''
        reteach = getattr(self.brain, 'reteach', None)
        if callable(reteach):
            try:
                extra = ' ' + reteach(self.sessions.get(self.sid), pending.get('topic') or self._section(),
                                      pending['question'], pending['expected_answer'], answer)
            except Exception as exc:  # feedback still goes out without the re-explanation
                self.event('error', f'Re-explanation unavailable: {str(exc)[:200]}', pending['student_id'])
        revisited = self.runtime.setdefault('revisited', [])
        if pending.get('action') != 'revisit' and pending['student_id'] not in revisited:
            self.runtime.setdefault('revisits', []).append({'student_id': pending['student_id'],
                'topic': pending.get('topic') or self._section(), 'due_cursor': self.runtime.get('cursor', 0) + 1})
            revisited.append(pending['student_id'])
        return extra

    def categories(self):
        config = self.settings()
        rows = self.store._q("SELECT student_id,AVG(score) AS average,COUNT(score) AS n FROM learning_attempts GROUP BY student_id")
        eligible = sorted([r for r in rows if r['n'] >= config['category_min_answers']], key=lambda r: (-r['average'], r['student_id']))
        for i, r in enumerate(eligible):
            current = self.store._q("SELECT category FROM student_profiles WHERE student_id=?", (r['student_id'],))[0]['category']
            if self.store._q("SELECT 1 FROM category_history WHERE student_id=? AND source='teacher' ORDER BY id DESC LIMIT 1", (r['student_id'],)):
                continue
            # Answers only: Category A 70-100%, B 35-69%, C 0-34% (stored as GREEN/YELLOW/RED).
            # Whole percent, as displayed (three 70% answers average 69.999...% in floating point).
            percent = int(r['average'] * 100 + 0.5 + 1e-9)
            category = 'GREEN' if percent >= 70 else 'YELLOW' if percent >= 35 else 'RED'
            if config['category_mode'] == 'percentile':
                if len(eligible) < 6:
                    continue
                k = max(1, len(eligible)//3)
                category = 'GREEN' if i < k else 'RED' if i >= len(eligible)-k else 'YELLOW'
            if current != category:
                band = {'GREEN': 'A (70-100%)', 'YELLOW': 'B (35-69%)', 'RED': 'C (0-34%)'}[category]
                reason = (f"Category {band}: answer average {r['average']:.0%} across {r['n']} scored answers"
                          if config['category_mode'] == 'absolute' else
                          f"percentile: average {r['average']:.0%} across {r['n']} scored answers") + "; camera attention not used"
                self.store._x("UPDATE student_profiles SET category=? WHERE student_id=?", (category,r['student_id']))
                self.store._x("INSERT INTO category_history(student_id,category,reason,source,created_at) VALUES(?,?,?,?,?)",
                              (r['student_id'],category,reason,'ai',timestamp()))

    def pause_for_connection(self):
        if not self._active():return
        sid=self.sid
        self.speaker.stop()
        try:self.sessions.transition(sid,'pause')
        except ValueError:return # Teacher may already have paused/ended it.
        with self.lock:
            if self.sid!=sid:return
            self.runtime['error']='A required device disconnected. Reconnect, enter the classroom and resume when ready.'
            self._save('IDLE')
            self.event('connection_lost','Class paused because a required device disconnected')

    def tick(self):
        if self.connection_check and self._active() and not self.connection_check():
            self.pause_for_connection()
            return
        if self.hardware:
            self.hardware.observe()
        if not self._active() or time.monotonic() < self.next_at:
            return
        now=time.monotonic()
        self.runtime['elapsed_s']=self.runtime.get('elapsed_s',0)+max(0,now-self.last_tick)
        self.last_tick=now
        p = self.runtime.get('pending')
        if p:
            if time.time() > p['deadline']:
                self.store._x("UPDATE learning_attempts SET verdict='no_response',reason='Answer window elapsed; not scored',answered_at=? WHERE id=?", (timestamp(),p['id']))
                self.runtime['pending'] = None
                self._save('RESUMING_LESSON')
                self.next_at = time.monotonic()+self.settings()['segment_pause_s']
            return
        warning_target=self.runtime.pop('warning_target',None)
        if warning_target:
            target=self._choose(warning_target)
            # Warn first (red on the device), then call on that student (yellow).
            # Warnings have a per-student cooldown, so nobody is singled out constantly;
            # students still due their weekly question remain first for normal turns.
            if target:
                self._save('HANDLING_WARNING')
                self._ask(warning_target)
                return
        lesson = self.sessions.get(self.sid)
        cursor = self.runtime['cursor']
        expired=self.runtime['elapsed_s']>=lesson['duration_minutes']*60
        if cursor>=len(self.runtime['sections']) and not expired:
            eligible=self._choose()
            if eligible and eligible['opportunities']==0:
                self._ask();return
        if cursor >= len(self.runtime['sections']) or expired:
            self._say(f"That completes our lesson on {lesson['topic']}. Thank you for taking part.", 'ENDING_CLASS')
            if self._active():
                self.sessions.transition(self.sid, 'end')
            self._save('IDLE')
            return
        slides = self.runtime.get('slides') or []
        self.runtime['display_index'] = cursor
        slide = slides[cursor] if cursor < len(slides) else None
        if slide and slide.get('point_notes'):
            # Lecturer style: speak each point while the display points at it.
            parts = [(index, note) for index, note in enumerate(slide['point_notes'])]
            if slide.get('example'):
                parts.append(('example', 'For example: ' + slide['example']))
            for focus, text in parts:
                self.runtime['focus'] = focus
                self._say(text, 'TEACHING')
                if not self._active():
                    return
                self._dwell(text)
        else:
            self.runtime['focus'] = None
            text = slide['narration'] if slide else self.brain.explain(lesson, self.runtime['sections'][cursor])
            self._say(text, 'TEACHING')
        if not self._active():
            return
        self.runtime['focus'] = None
        self.runtime['cursor'] += 1
        self._save('OBSERVING')
        self.next_at = time.monotonic()+self.settings()['segment_pause_s']
        self._ask()

    def _dwell(self, text):
        """Without laptop speech, keep each highlighted point visible long enough to read."""
        if self.settings()['speech_enabled'] or self.thread is None:
            return
        deadline = time.monotonic() + min(6.0, max(1.5, len(text.split()) / 2.5))
        while time.monotonic() < deadline and self.jobs.empty() and self._active():
            time.sleep(.1)

    def _loop(self):
        while self.running:
            try:
                try:
                    action, sid, data = self.jobs.get(timeout=.25)
                except queue.Empty:
                    self.tick()
                    continue
                self.handle(action, sid, data)
            except Exception as exc:
                with self.lock:
                    self.runtime['error'] = str(exc)[:600]
                    if self.sid:
                        self._save('IDLE')
                        self.event('error', self.runtime['error'])
                        if self.sessions.get(self.sid)['status'] == 'active':
                            self.sessions.transition(self.sid, 'pause')
                self.speaker.stop()

    def close(self):
        self.running = False
        self.speaker.stop()
        if self.thread:
            self.thread.join(timeout=5)
        if self.hardware:
            self.hardware.close()
        return self.thread is None or not self.thread.is_alive()
