"""No provider calls, camera, microphone, or physical speech in these tests."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from starlette.testclient import TestClient
from core.classroom import Classroom
from core.db import Store
from core.students import Students
from core.sessions import Sessions
from core.web_app import create_app


class FakeBrain:
    def outline(self,lesson):return ['Introduction','Example']
    def explain(self,lesson,section):return f"Explanation of {section} in {lesson['topic']}"
    def question(self,lesson,student,section):return {'question':'What do plants need?','expected_answer':'Light and water'}
    def grade(self,q,e,a):return {'verdict':'correct','reason':'Contains the expected concepts','feedback':'Well done. Plants need light and water.'}
    def chat(self,lesson,section,text):return 'A short answer. Returning to '+section


class FakeSpeaker:
    def __init__(self):self.spoken=[];self.stopped=False
    def say(self,text):self.spoken.append(text)
    def stop(self):self.stopped=True


class ClassroomTest(unittest.TestCase):
    def setUp(self):
        self.folder=tempfile.TemporaryDirectory()
        self.store=Store(str(Path(self.folder.name)/'test.db'))
        self.students=Students(self.store);self.sessions=Sessions(self.store)
        self.brain=FakeBrain();self.speaker=FakeSpeaker()
        self.engine=Classroom(self.store,self.brain,self.speaker,start_worker=False)
        self.lesson=self.sessions.create({'subject':'Science','topic':'Plants'})
        self.sid=self.lesson['session_id']

    def tearDown(self):
        self.engine.close();self.store.close();self.folder.cleanup()

    def begin(self):
        self.sessions.transition(self.sid,'prepare');self.engine.handle('prepare',self.sid)
        self.sessions.transition(self.sid,'begin');self.engine.handle('begin',self.sid)

    def present(self,name):
        student=self.students.save({'full_name':name})
        self.sessions.attendance(self.sid,{'student_id':student['student_id'],'status':'present'})
        return student

    def answer(self):
        p=self.engine.snapshot()['pending']
        self.engine.handle('answer',self.sid,{'question_id':p['id'],'student_id':p['student_id'],'text':'Light and water'})

    def test_teach_question_grade_interrupt_and_resume(self):
        self.present('Ana');self.begin()
        self.engine.next_at=0;self.engine.tick()
        self.assertEqual(self.engine.snapshot()['state'],'WAITING_FOR_ANSWER')
        self.assertEqual(self.engine.snapshot()['cursor'],1)
        self.answer()
        self.engine.handle('chat',self.sid,{'text':'What is sunlight?'})
        self.assertEqual(self.engine.snapshot()['cursor'],1)
        self.assertEqual(self.engine.snapshot()['state'],'RESUMING_LESSON')
        self.engine.next_at=0;self.engine.tick()
        self.assertEqual(self.engine.snapshot()['cursor'],2)
        rows=self.store._q('SELECT * FROM learning_attempts ORDER BY id')
        self.assertEqual(rows[0]['score'],1)
        self.assertTrue(rows[0]['reason'])

    def test_wrong_student_or_stale_question_does_not_grade(self):
        self.present('Ana');self.begin();self.engine.next_at=0;self.engine.tick()
        p=self.engine.snapshot()['pending']
        with self.assertRaises(ValueError):
            self.engine.handle('answer',self.sid,{'question_id':p['id'],'student_id':'unknown','text':'Light'})
        self.assertIsNone(self.store._q('SELECT score FROM learning_attempts')[0]['score'])

    def test_invalid_ai_preserves_answer_and_timeout_never_scores(self):
        self.present('Ana');self.begin();self.engine.next_at=0;self.engine.tick()
        def fail(*args):raise ValueError('Invalid AI grade')
        self.brain.grade=fail
        with self.assertRaises(ValueError):self.answer()
        row=self.store._q('SELECT * FROM learning_attempts')[0]
        self.assertEqual(row['answer'],'Light and water');self.assertIsNone(row['score'])
        self.engine.runtime['pending']['deadline']=0
        self.engine.next_at=0;self.engine.tick()
        row=self.store._q('SELECT * FROM learning_attempts')[0]
        self.assertEqual(row['verdict'],'no_response');self.assertIsNone(row['score'])

    def test_pause_stops_speech_restart_keeps_checkpoint_without_autoplay(self):
        self.present('Ana');self.begin();self.engine.next_at=0;self.engine.tick()
        self.sessions.transition(self.sid,'pause');self.engine.enqueue('pause',self.sid)
        self.assertTrue(self.speaker.stopped)
        self.engine.handle('pause',self.sid)
        other=Classroom(self.store,FakeBrain(),FakeSpeaker(),start_worker=False)
        try:
            self.assertEqual(other._load(self.sid)['cursor'],1)
            self.assertEqual(self.sessions.get(self.sid)['status'],'paused')
            self.assertEqual(other.speaker.spoken,[])
        finally:other.close()

    def test_100_students_all_get_opportunity_before_repeat_and_absence_waits(self):
        students=[self.present(f'Synthetic {i:03d}') for i in range(100)]
        absent=students[-1]
        self.sessions.attendance(self.sid,{'student_id':absent['student_id'],'status':'absent'})
        self.begin()
        picked=[]
        for _ in range(99):
            self.engine._ask();picked.append(self.engine.snapshot()['pending']['student_id']);self.answer()
        self.assertEqual(len(set(picked)),99);self.assertNotIn(absent['student_id'],picked)
        self.sessions.attendance(self.sid,{'student_id':absent['student_id'],'status':'present'})
        self.engine._ask()
        self.assertEqual(self.engine.snapshot()['pending']['student_id'],absent['student_id'])

    def test_categories_need_learning_evidence_not_camera_data(self):
        student=self.present('Ana')
        self.store.add_stats('2026-11-14','Ana',{'observed_s':9000,'sleepy_s':9000})
        self.engine.categories()
        self.assertEqual(self.students.detail(student['student_id'])['category'],'UNCLASSIFIED')
        self.begin()
        for _ in range(3):self.engine._ask();self.answer()
        self.assertEqual(self.students.detail(student['student_id'])['category'],'GREEN')
        self.assertIn('camera attention not used',self.students.detail(student['student_id'])['category_history'][0]['reason'])

    def test_teacher_review_closes_pending_answer_without_ai_overwrite(self):
        self.present('Ana');self.begin();self.engine._ask()
        p=self.engine.snapshot()['pending']
        self.engine.handle('review',self.sid,{'question_id':p['id'],'verdict':'unclear','reason':'Microphone was unclear'})
        self.assertIsNone(self.engine.snapshot()['pending'])
        row=self.store._q('SELECT * FROM learning_attempts')[0]
        self.assertEqual(row['review_status'],'teacher');self.assertIsNone(row['score'])

    def test_observation_persistence_cooldown_and_consent(self):
        from core.classroom_hardware import ClassroomHardware
        student=self.present('Ana')
        self.students.save({'full_name':'Ana','face_consent':True},student['student_id'])
        self.begin();self.engine.settings({'monitoring_enabled':True})
        root=Path(self.folder.name);(root/'data').mkdir()
        hardware=ClassroomHardware(self.engine,root)
        class Camera:
            def poll(self):return None
        hardware.camera=Camera()
        hardware.camera_requested=True
        def observe(now):
            (root/'data'/'classroom_state.json').write_text(json.dumps({'Ana':{'activity':'Using Phone','timestamp':now}}))
            with patch('core.classroom_hardware.time.time',return_value=now):hardware.observe()
        observe(100);observe(104);observe(105)
        self.assertEqual(len(self.store._q("SELECT * FROM classroom_events WHERE kind='monitoring'")),1)
        observe(170)
        self.assertEqual(len(self.store._q("SELECT * FROM classroom_events WHERE kind='monitoring'")),2)
        self.students.save({'full_name':'Ana','face_consent':False},student['student_id'])
        observe(240)
        self.assertEqual(len(self.store._q("SELECT * FROM classroom_events WHERE kind='monitoring'")),2)

    def test_hardware_job_reports_success_and_failure_without_pausing_teaching(self):
        from core.classroom_hardware import ClassroomHardware
        self.begin()
        hardware=ClassroomHardware(self.engine,Path(self.folder.name))
        hardware.action=lambda name:None
        hardware.execute_job('ai_test','one')
        self.assertEqual(hardware.jobs['one']['status'],'success')
        def fail(name):raise ValueError('Port is already in use')
        hardware.action=fail
        hardware.execute_job('devices_start','two')
        self.assertEqual(hardware.jobs['two']['status'],'failed')
        self.assertIn('Port',hardware.jobs['two']['message'])
        self.assertEqual(self.sessions.get(self.sid)['status'],'active')

    def test_camera_empty_scene_still_counts_as_fresh_output(self):
        from core.classroom_hardware import ClassroomHardware
        root=Path(self.folder.name);(root/'data').mkdir()
        (root/'data'/'classroom_state.json').write_text('{}')
        hardware=ClassroomHardware(self.engine,root)
        class Camera:
            def poll(self):return None
        hardware.camera=Camera()
        hardware.camera_requested=True
        hardware.camera_started_at=time.time()-1
        hardware.jobs['camera']={'name':'camera_start','status':'starting','message':'Loading'}
        hardware.observe()
        status=hardware.status()
        self.assertTrue(status['camera_fresh'])
        self.assertEqual(status['visible_faces'],0)
        self.assertEqual(status['jobs']['camera']['status'],'success')

    def test_camera_restart_reuses_worker_instead_of_reloading_models(self):
        from core.classroom_hardware import ClassroomHardware
        from unittest.mock import Mock
        root=Path(self.folder.name);(root/'data').mkdir()
        hardware=ClassroomHardware(self.engine,root)
        process=Mock();process.poll.return_value=None
        with patch('core.classroom_hardware.subprocess.Popen',return_value=process) as launch:
            hardware.action('camera_start')
            hardware.action('camera_stop')
            self.assertFalse(hardware.camera_requested)
            self.assertEqual(hardware.camera,process)
            hardware.action('camera_start')
            self.assertTrue(hardware.camera_requested)
            self.assertEqual(launch.call_count,1)
            process.terminate.assert_not_called()


class ClassroomWebTest(unittest.TestCase):
    def test_only_one_controller_can_own_a_database(self):
        from core.runtime_lock import RuntimeLock
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'test.db'
            first=RuntimeLock(path).acquire()
            try:
                with self.assertRaises(RuntimeError):RuntimeLock(path).acquire()
            finally:first.release()
            second=RuntimeLock(path).acquire();second.release()

    def test_live_api_prepares_and_controls_mocked_teaching(self):
        def factory(store):return Classroom(store,FakeBrain(),FakeSpeaker())
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(str(Path(folder)/'test.db'),runtime_enabled=True,classroom_factory=factory),base_url='http://localhost') as client:
                headers={'X-Edulink-Client':'dashboard'}
                sid=client.post('/api/sessions',json={'subject':'Science','topic':'Plants'},headers=headers).json()['session_id']
                client.post(f'/api/sessions/{sid}/prepare',json={},headers=headers)
                deadline=time.monotonic()+3
                while time.monotonic()<deadline:
                    if client.get('/api/state').json()['classroom'].get('sections'):break
                    time.sleep(.02)
                self.assertEqual(client.post(f'/api/sessions/{sid}/begin',json={},headers=headers).status_code,200)
                self.assertTrue(client.get('/api/state').json()['capabilities']['teaching'])
                self.assertEqual(client.post('/api/classroom/settings',json={'answer_timeout_s':0},headers=headers).status_code,400)
                self.assertEqual(client.get('/api/export').status_code,200)
                self.assertEqual(client.post(f'/api/sessions/{sid}/pause',json={},headers=headers).status_code,200)


if __name__=='__main__':unittest.main()
