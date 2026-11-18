"""Permanent student deletion: everything about that student goes, nothing else does."""
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.db import Store
from core.students import Students
from core.web_app import create_app
from tests.test_classroom import FakeSpeaker
from tests.test_presentation import SlideBrain

HEADERS = {'X-Edulink-Client': 'dashboard'}
TABLES_BY_ID = ('student_profiles', 'session_attendance', 'learning_attempts', 'category_history', 'classroom_events')
TABLES_BY_NAME = (('daily_stats', 'student'), ('questions', 'student'), ('plan', 'student'), ('tiers', 'student'), ('students', 'name'))


class StudentDeleteTest(unittest.TestCase):
    def setUp(self):
        self._env = patch.dict('os.environ', {'EDULINK_DEVICES': ''})
        self._env.start(); self.addCleanup(self._env.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        self.db = str(self.root/'t.db')
        factory = lambda store: Classroom(store, SlideBrain(), FakeSpeaker())
        self.client = TestClient(create_app(self.db, runtime_enabled=True, classroom_factory=factory,
                                            workspace_root=self.root), base_url='http://localhost')
        self.client.__enter__()
        self.store = self.client.app.state.store
        self.sid_class = self.post('/api/sessions', {'subject': 'OOP', 'topic': 'UML'}).json()['session_id']
        self.old = self.make('TANVIR')
        self.keep = self.make('Ana Lee')

    def tearDown(self):
        self.client.__exit__(None, None, None)
        self.folder.cleanup()

    def post(self, path, data):
        return self.client.post(path, json=data, headers=HEADERS)

    def make(self, name):
        s = self.post('/api/students', {'full_name': name, 'face_consent': True}).json()
        sid, store = s['student_id'], self.store
        self.post(f'/api/sessions/{self.sid_class}/attendance', {'student_id': sid, 'status': 'present'})
        store._x("INSERT INTO learning_attempts(session_id,student_id,week,topic,question,expected_answer,score,asked_at) VALUES(?,?,?,?,?,?,?,?)",
                 (self.sid_class, sid, '2026-W47', 't', 'q', 'e', 1, 'now'))
        store._x("INSERT INTO category_history(student_id,category,reason,source,created_at) VALUES(?,?,?,?,?)", (sid, 'GREEN', 'r', 'ai', 'now'))
        store._x("INSERT INTO classroom_events(session_id,student_id,kind,detail,created_at) VALUES(?,?,?,?,?)", (self.sid_class, sid, 'monitoring', 'd', 'now'))
        store.add_stats('2026-11-18', name, {'observed_s': 60, 'attentive_s': 60})
        store._x("INSERT INTO questions(student,question) VALUES(?,?)", (name, 'q'))
        store._x("INSERT INTO plan(week,student,day) VALUES(?,?,?)", ('2026-W47', name, 'Mon'))
        store._x("INSERT INTO tiers(week,student,tier) VALUES(?,?,?)", ('2026-W47', name, 1))
        (self.root/'faces').mkdir(exist_ok=True)
        (self.root/'faces'/f'{name}_1.jpg').write_bytes(b'\xff\xd8\xff')
        return s

    def count(self, student):
        sid, name = student['student_id'], student['legacy_name']
        by_id = sum(self.store._q(f"SELECT COUNT(*) AS n FROM {t} WHERE student_id=?", (sid,))[0]['n'] for t in TABLES_BY_ID)
        by_name = sum(self.store._q(f"SELECT COUNT(*) AS n FROM {t} WHERE {c}=?", (name,))[0]['n'] for t, c in TABLES_BY_NAME)
        return by_id + by_name

    def delete(self, student, typed):
        return self.post(f"/api/students/{student['student_id']}/delete", {'confirm_name': typed})

    def test_wrong_or_missing_name_deletes_nothing(self):
        before = self.count(self.old)
        for typed in ('', 'tanvir', 'TANVIR NIUZ', None):
            self.assertEqual(self.delete(self.old, typed).status_code, 400, typed)
        self.assertEqual(self.count(self.old), before)
        self.assertTrue((self.root/'faces'/'TANVIR_1.jpg').exists())

    def test_delete_removes_every_record_and_photo_but_nothing_of_others(self):
        keep_before = self.count(self.keep)
        result = self.delete(self.old, ' TANVIR ').json()
        self.assertEqual((result['deleted'], result['face_photos_removed']), (True, 1))
        self.assertEqual(self.count(self.old), 0)
        self.assertFalse((self.root/'faces'/'TANVIR_1.jpg').exists())
        self.assertEqual(self.count(self.keep), keep_before)
        self.assertTrue((self.root/'faces'/'Ana Lee_1.jpg').exists())
        self.assertEqual(self.delete(self.old, 'TANVIR').status_code, 404)

    def test_deleted_student_does_not_come_back_after_restart(self):
        self.delete(self.old, 'TANVIR')
        self.client.__exit__(None, None, None)
        store = Store(self.db)
        try:
            names = [p['full_name'] for p in Students(store).list()]
        finally:
            store.close()
        self.assertEqual(names, ['Ana Lee'])
        self.client.__enter__()

    def test_student_with_open_question_cannot_be_deleted(self):
        classroom = self.client.app.state.classroom
        classroom.runtime['pending'] = {'id': 1, 'student_id': self.old['student_id']}
        refused = self.delete(self.old, 'TANVIR')
        self.assertEqual(refused.status_code, 400)
        self.assertIn('open question', refused.json()['error'])
        classroom.runtime['pending'] = None


if __name__ == '__main__':
    unittest.main()
