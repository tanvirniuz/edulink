"""Phase 2 checks use temporary databases, never real student records."""
import os
import tempfile
import unittest

from core.db import Store
from core.sessions import Sessions
from core.students import Students


class RecordsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.folder.name, "test.db")
        self.store = Store(self.path)
        self.students = Students(self.store)
        self.sessions = Sessions(self.store)

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def lesson(self):
        return self.sessions.create({"subject": "Science", "topic": "Plants", "duration_minutes": 40})

    def test_registration_and_duplicate_device_are_atomic(self):
        student = self.students.save({"full_name": "Ana", "device_id": "dev1"})
        self.assertFalse(student["face_consent"])
        self.assertEqual(student["category"], "UNCLASSIFIED")
        with self.assertRaises(ValueError):
            self.students.save({"full_name": "Ben", "device_id": "dev1"})
        with self.assertRaises(ValueError):
            self.students.save({"full_name": "ana"})
        self.assertEqual(self.store.students(), ["Ana"])

    def test_legacy_import_preserves_answer_links_on_display_name_edit(self):
        self.store.add_student("Ana")
        self.store.record_question("2026-11-12", "2026-W46", "Ana", "Plants", "easy", "Why?", "Light", "correct", 1)
        student = self.students.list()[0]
        updated = self.students.save({"full_name": "Ana Smith"}, student["student_id"])
        self.assertEqual(updated["legacy_name"], "Ana")
        self.assertEqual(len(updated["answers"]), 1)
        self.assertEqual(updated["student_id"], student["student_id"])

    def test_session_transitions_and_single_active_class(self):
        first, second = self.lesson(), self.lesson()
        with self.assertRaises(ValueError):
            self.sessions.transition(first["session_id"], "begin")
        for session in (first, second):
            self.sessions.transition(session["session_id"], "prepare")
        started = self.sessions.transition(first["session_id"], "begin")
        self.assertIsNotNone(started["started_at"])
        self.assertEqual(started["teaching_state"], "IDLE")
        self.sessions.transition(first["session_id"], "pause")
        with self.assertRaises(ValueError):
            self.sessions.transition(second["session_id"], "begin")
        resumed = self.sessions.transition(first["session_id"], "resume")
        self.assertEqual(resumed["started_at"], started["started_at"])
        ended = self.sessions.transition(first["session_id"], "end")
        self.assertIsNotNone(ended["ended_at"])
        self.sessions.transition(second["session_id"], "begin")

    def test_restart_preserves_records_and_migration_is_idempotent(self):
        student = self.students.save({"full_name": "Ana"})
        lesson = self.lesson()
        self.sessions.attendance(lesson["session_id"], {"student_id": student["student_id"], "status": "present"})
        self.store.close()
        self.store = Store(self.path)
        self.assertEqual(Students(self.store).detail(student["student_id"])["attendance"][0]["status"], "present")
        self.assertEqual(Sessions(self.store).get(lesson["session_id"])["topic"], "Plants")
        self.assertEqual(self.store._q("SELECT COUNT(*) AS n FROM schema_migrations WHERE version=1")[0]["n"], 1)

    def test_validation_and_closed_attendance(self):
        for duration in (True, 0, 241, "40"):
            with self.assertRaises(ValueError):
                self.sessions.create({"subject":"S", "topic":"T", "duration_minutes":duration})
        with self.assertRaises(ValueError):
            self.students.save({"full_name":"Ana", "face_consent":"yes"})
        student = self.students.save({"full_name":"Ana"})
        lesson = self.lesson()
        with self.assertRaises(ValueError):
            self.sessions.attendance(lesson["session_id"], {"student_id":"unknown", "status":"present"})
        self.sessions.transition(lesson["session_id"], "end")
        with self.assertRaises(ValueError):
            self.sessions.attendance(lesson["session_id"], {"student_id":student["student_id"], "status":"present"})


class WebTest(unittest.TestCase):
    def test_local_workflow_and_request_protection(self):
        from starlette.testclient import TestClient
        from core.web_app import create_app
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(os.path.join(folder, "test.db")), base_url="http://localhost") as client:
                self.assertEqual(client.get('/').status_code, 200)
                self.assertEqual(client.get('/assets/app.js').status_code, 200)
                self.assertEqual(client.get('/api/state').json()['teaching_state'], 'IDLE')
                self.assertEqual(client.post('/api/students', json={'full_name':'Ana'}).status_code, 403)
                headers = {'X-Edulink-Client':'dashboard'}
                self.assertEqual(client.post('/api/students', json={'full_name':'Ana'}, headers={**headers,'Origin':'http://evil.example'}).status_code, 403)
                response = client.post('/api/students', json={'full_name':'Ana'}, headers=headers)
                self.assertEqual(response.status_code, 200)
                student = response.json()
                self.assertEqual(client.get('/api/students/'+student['student_id']).status_code, 200)
                self.assertEqual(client.get('/api/students/missing').status_code, 404)
                response = client.post('/api/sessions', json={'subject':'Science','topic':'Plants'}, headers=headers)
                sid = response.json()['session_id']
                self.assertEqual(client.post(f'/api/sessions/{sid}/begin',json={},headers=headers).status_code,400)
                self.assertEqual(client.post(f'/api/sessions/{sid}/prepare',json={},headers=headers).status_code,200)
                self.assertEqual(client.post(f'/api/sessions/{sid}/begin',json={},headers=headers).json()['status'],'active')
                self.assertEqual(client.post('/api/students',content='[]',headers={**headers,'Content-Type':'application/json'}).status_code,400)
                self.assertEqual(client.post('/api/students',content='x'*220001,headers={**headers,'Content-Type':'application/json'}).status_code,413)
                self.assertEqual(client.get('/',headers={'Host':'evil.example'}).status_code,400)


if __name__ == '__main__':
    unittest.main()
