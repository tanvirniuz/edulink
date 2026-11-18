import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.db import Store
from core.presentation import display_snapshot
from core.sessions import Sessions
from core.students import Students
from core.teaching import TeachingBrain
from core.web_app import create_app
from tests.test_classroom import FakeBrain, FakeSpeaker


class SlideBrain(FakeBrain):
    def slide(self, lesson, section):
        return {'title': section, 'points': ['First concept', 'Second concept'],
                'example': 'A concrete example.', 'narration': 'Saved speech for '+section}


class PresentationTest(unittest.TestCase):
    def test_slides_persist_speech_matches_question_overlays_then_resumes(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(str(Path(folder)/'lesson.db'))
            speaker = FakeSpeaker()
            engine = Classroom(store, SlideBrain(), speaker, start_worker=False)
            try:
                sessions = Sessions(store)
                lesson = sessions.create({'subject': 'Science', 'topic': 'Plants'})
                sid = lesson['session_id']
                student = Students(store).save({'full_name':'Synthetic participant'})
                sessions.attendance(sid, {'student_id':student['student_id'], 'status':'present'})
                sessions.transition(sid,'prepare');engine.handle('prepare',sid)
                self.assertEqual(len(engine._load(sid)['slides']),2)
                engine.brain.explain = Mock(side_effect=AssertionError('Must use saved narration'))
                sessions.transition(sid,'begin');engine.handle('begin',sid)
                engine.next_at=0;engine.tick()
                snapshot=engine.snapshot()
                audience=display_snapshot(sessions.get(sid),snapshot)
                self.assertEqual(audience['mode'],'question')
                self.assertEqual(audience['title'],snapshot['pending']['question'])
                self.assertNotIn('expected_answer',json.dumps(audience))
                self.assertNotIn('score',audience)
                self.assertIn('Saved speech for Introduction',speaker.spoken)
                p=snapshot['pending']
                engine.handle('answer',sid,{'question_id':p['id'], 'student_id':p['student_id'], 'text':'Light and water'})
                audience=display_snapshot(sessions.get(sid),engine.snapshot())
                self.assertEqual(audience['mode'],'lesson')
                self.assertEqual(audience['title'],'Introduction')
                engine.handle('chat',sid,{'text':'What is sunlight?'})
                self.assertEqual(engine.runtime['display_index'],0)
                sessions.transition(sid,'pause');engine.handle('pause',sid)
                saved=engine._load(sid)
                self.assertEqual(saved['slides'][0]['narration'],'Saved speech for Introduction')
                self.assertEqual(saved['display_index'],0)
            finally:
                engine.close();store.close()

    def test_display_api_excludes_teacher_data_and_is_authenticated_on_phone(self):
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(str(Path(folder)/'test.db')),base_url='http://localhost') as client:
                self.assertEqual(client.get('/display').status_code,200)
                self.assertEqual(client.get('/assets/display.js').status_code,200)
                data=client.get('/api/display').json()
                self.assertEqual(data['mode'],'idle')
                for field in ('students','attempts','events','settings','expected_answer','category'):
                    self.assertNotIn(field,data)
            with TestClient(create_app(str(Path(folder)/'phone.db'),access_token='x'*40),base_url='http://localhost') as client:
                self.assertEqual(client.get('/api/display').status_code,401)
                self.assertEqual(client.get('/display').status_code,401)

    def test_slide_validation_rejects_invalid_ai_output(self):
        brain=TeachingBrain()
        lesson={'subject':'Science','topic':'Plants','difficulty':'moderate','objectives':'Learn','material':''}
        brain.complete=Mock(return_value={'title':'Leaves','points':['Only one'], 'example':'Example', 'narration':'Speech'})
        with self.assertRaises(ValueError):brain.slide(lesson,'Leaves')

    def test_paused_and_ended_states_keep_public_content_only(self):
        lesson={'subject':'Science','topic':'Plants','status':'paused'}
        runtime={'sections':['Leaves'], 'display_index':0, 'error':'private provider details',
                 'last_text':'private feedback', 'pending':None}
        data=display_snapshot(lesson,runtime)
        self.assertEqual(data['status'],'paused')
        self.assertNotIn('private',json.dumps(data))
        lesson['status']='ended'
        self.assertEqual(display_snapshot(lesson,runtime)['mode'],'complete')
