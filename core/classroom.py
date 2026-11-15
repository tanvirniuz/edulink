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
        # Never resume speech on application launch after an interrupted class.
        for row in store._q("SELECT session_id FROM class_sessions WHERE status='active'"):
            store._x("UPDATE class_sessions SET status='paused',teaching_state='IDLE' WHERE session_id=?", (row['session_id'],))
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

    def enqueue(self, action, sid, data=None):
        if action=='prepare':
            live=self.store._q("SELECT session_id FROM class_sessions WHERE status IN ('active','paused') AND session_id<>?",(sid,))
            if live:
                raise ValueError('End the current class before preparing a different lesson')
        if action in ('pause', 'end'):
            self.speaker.stop()
        if action in ('begin', 'resume'):
            saved = self._load(sid)
            if not saved.get('sections'):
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
        if sid != self.sid:
            self.sid, self.runtime = sid, self._load(sid)
        self.runtime['error'] = ''
        lesson = self.sessions.get(sid)
        if action == 'prepare':
            self._save('PREPARING')
            sections = self.brain.outline(lesson)
            if self.sessions.get(sid)['status'] != 'prepared':
                return
            self.runtime.update(sections=sections, cursor=0, pending=None, greeted=False)
            self.store._x("UPDATE class_sessions SET outline=? WHERE session_id=?", ('\n'.join(sections), sid))
            self._save('IDLE')
            self.event('lesson_prepared', 'AI outline generated')
        elif action in ('begin', 'resume'):
            if not self._active():
                return
            if not self.runtime.get('greeted'):
                self._say(f"Welcome, everyone. Today we will explore {lesson['topic']}.", 'GREETING')
                if self._active():
                    self.runtime['greeted'] = True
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
                self._say(response, 'ANSWERING_STUDENT')
                if self.runtime.get('pending'):
                    self.runtime['pending']['deadline']=time.time()+self.settings()['answer_timeout_s']
                self._save('WAITING_FOR_ANSWER' if self.runtime.get('pending') else 'RESUMING_LESSON')
                self.next_at = time.monotonic() + self.settings()['segment_pause_s']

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
        # Guaranteed opportunities always precede category-weighted extra practice.
        weights = {'GREEN': 1, 'YELLOW': 2, 'RED': 3, 'UNCLASSIFIED': 1}
        return min(eligible, key=lambda s: (s['opportunities'] > 0,
            s['planned_date']>datetime.now().date().isoformat(),
            max(0,s['opportunities']-1)/weights.get(s['category'], 1), s['student_id']), default=None)

    def _ask(self, target=None):
        student = self._choose(target)
        if student is None:
            if target:
                raise ValueError("Check this student's attendance as present before asking")
            return False
        self._save('ASKING_QUESTION')
        q = self.brain.question(self.sessions.get(self.sid), student, self._section())
        if not self._active():
            return False
        cur = self.store._x("INSERT INTO learning_attempts(session_id,student_id,week,topic,question,expected_answer,asked_at) VALUES(?,?,?,?,?,?,?)",
            (self.sid,student['student_id'],self.week(),self._section(),q['question'],q['expected_answer'],timestamp()))
        self.runtime['pending'] = {'id': cur.lastrowid, 'student_id': student['student_id'],
            'student': student['full_name'], 'question': q['question'], 'expected_answer': q['expected_answer'],
            'deadline': time.time()+self.settings()['answer_timeout_s']}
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
        grade = self.brain.grade(p['question'], p['expected_answer'], text)
        score = {'correct': 1, 'partial': .5, 'incorrect': 0, 'unclear': None}.get(grade['verdict'])
        self.store._x("UPDATE learning_attempts SET answer=?,verdict=?,score=?,reason=?,feedback=?,answered_at=?,review_status='ai' WHERE id=?",
            (text,grade['verdict'],score,grade['reason'],grade['feedback'],timestamp(),p['id']))
        self.runtime['pending'] = None
        self._save('GIVING_FEEDBACK')
        self._say(grade['feedback'], 'GIVING_FEEDBACK',p['student_id'])
        self.categories()
        self._save('RESUMING_LESSON')
        self.next_at = time.monotonic()+self.settings()['segment_pause_s']

    def categories(self):
        config = self.settings()
        rows = self.store._q("SELECT student_id,AVG(score) AS average,COUNT(score) AS n FROM learning_attempts GROUP BY student_id")
        eligible = sorted([r for r in rows if r['n'] >= config['category_min_answers']], key=lambda r: (-r['average'], r['student_id']))
        for i, r in enumerate(eligible):
            current = self.store._q("SELECT category FROM student_profiles WHERE student_id=?", (r['student_id'],))[0]['category']
            if self.store._q("SELECT 1 FROM category_history WHERE student_id=? AND source='teacher' ORDER BY id DESC LIMIT 1", (r['student_id'],)):
                continue
            category = 'GREEN' if r['average'] >= .8 else 'YELLOW' if r['average'] >= .5 else 'RED'
            if config['category_mode'] == 'percentile':
                if len(eligible) < 6:
                    continue
                k = max(1, len(eligible)//3)
                category = 'GREEN' if i < k else 'RED' if i >= len(eligible)-k else 'YELLOW'
            if current != category:
                reason = f"{config['category_mode']}: average {r['average']:.0%} across {r['n']} scored answers; no visual evidence used"
                self.store._x("UPDATE student_profiles SET category=? WHERE student_id=?", (category,r['student_id']))
                self.store._x("INSERT INTO category_history(student_id,category,reason,source,created_at) VALUES(?,?,?,?,?)",
                              (r['student_id'],category,reason,'ai',timestamp()))

    def tick(self):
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
            eligible=self._choose()
            target=self._choose(warning_target)
            # Supportive interruption must not displace somebody's weekly minimum.
            if target and (target['opportunities']==0 or not eligible or eligible['opportunities']>0):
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
        text = self.brain.explain(lesson, self.runtime['sections'][cursor])
        self._say(text, 'TEACHING')
        if not self._active():
            return
        self.runtime['cursor'] += 1
        self._save('OBSERVING')
        self.next_at = time.monotonic()+self.settings()['segment_pause_s']
        self._ask()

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
