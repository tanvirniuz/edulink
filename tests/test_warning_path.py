"""Camera -> device warning prerequisites, face photos and the display window. No camera or window opened."""
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.web_app import create_app
from tests.test_classroom import FakeSpeaker
from tests.test_presentation import SlideBrain

HEADERS = {'X-Edulink-Client': 'dashboard'}
JPEG = b'\xff\xd8\xff\xe0' + b'0'*2000


class FakeHub:
    def __init__(self, mapping):
        import threading
        self.mapping, self.sent, self.spoken = mapping, [], []
        self.lock, self.devices, self.server = threading.Lock(), {}, None
    def name_of(self, dev):
        return self.mapping.get(dev, dev)
    def dev_for(self, name):
        return next((d for d, n in self.mapping.items() if n == name), None)
    def send(self, dev, kind, *args, **kwargs):
        self.sent.append((dev, kind) + args)
    def say(self, dev, text):
        self.spoken.append(dev)
    def connected(self, dev):
        return True
    def stop(self):
        pass


class WarningPathTest(unittest.TestCase):
    def setUp(self):
        # Hermetic: another test may have loaded a real .env with EDULINK_DEVICES.
        self._env = patch.dict('os.environ', {'EDULINK_DEVICES': ''})
        self._env.start()
        self.addCleanup(self._env.stop)
        self.folder = tempfile.TemporaryDirectory()
        self.root = Path(self.folder.name)
        factory = lambda store: Classroom(store, SlideBrain(), FakeSpeaker())
        self.client = TestClient(create_app(str(self.root/'t.db'), runtime_enabled=True, classroom_factory=factory,
                                            workspace_root=self.root), base_url='http://localhost')
        self.client.__enter__()
        self.app = self.client.app
        self.hw = self.app.state.classroom.hardware

    def tearDown(self):
        self.hw.hub = None
        self.client.__exit__(None, None, None)
        self.folder.cleanup()

    def student(self, consent=True, name='Tanvir', device='dev1'):
        return self.client.post('/api/students', json={'full_name': name, 'face_consent': consent, 'device_id': device},
                                headers=HEADERS).json()

    def upload(self, sid, body=JPEG, ctype='image/jpeg'):
        return self.client.post(f'/api/students/{sid}/face', content=body,
                                headers={**HEADERS, 'Content-Type': ctype})

    def readiness(self):
        return {r['name']: r for r in self.client.get('/api/state').json()['warning_readiness']}

    def test_face_photo_requires_consent_and_valid_image(self):
        no_consent = self.student(consent=False)
        self.assertEqual(self.upload(no_consent['student_id']).status_code, 400)
        sid = self.student(consent=True, name='Ana', device='dev2')['student_id']
        self.assertEqual(self.upload(sid, b'not an image', 'image/jpeg').status_code, 400)
        self.assertEqual(self.upload(sid, JPEG, 'image/gif').status_code, 400)
        self.assertEqual(self.client.post(f'/api/students/{sid}/face', content=JPEG,
                                          headers={'Content-Type': 'image/jpeg'}).status_code, 403)
        self.assertEqual(self.upload(sid).status_code, 200)
        self.assertEqual([p.name for p in (self.root/'faces').iterdir()], ['Ana.jpg'])

    def test_withdrawn_consent_deletes_face_photo(self):
        s = self.student()
        self.upload(s['student_id'])
        self.assertTrue((self.root/'faces'/'Tanvir.jpg').exists())
        self.client.put(f"/api/students/{s['student_id']}", json={'full_name': 'Tanvir', 'face_consent': False},
                        headers=HEADERS)
        self.assertFalse((self.root/'faces'/'Tanvir.jpg').exists())

    def test_readiness_names_each_missing_condition_like_the_installed_app(self):
        # Installed state found on 18 Nov: warnings off, no consent, no photo, camera off.
        self.student(consent=False)
        rows = self.readiness()
        for name in ('Warnings enabled', 'Students with face consent', 'Face photos in this app',
                     'Camera recognises them', 'Class running'):
            self.assertEqual(rows[name]['status'], 'missing', name)
        self.assertIn('Settings', rows['Warnings enabled']['detail'])

    def test_all_conditions_ready_then_observation_blinks_device_and_lesson_continues(self):
        s = self.student()
        self.upload(s['student_id'])
        self.client.post('/api/classroom/settings', json={'monitoring_enabled': True}, headers=HEADERS)
        classroom = self.app.state.classroom
        self.hw.hub = FakeHub({'dev1': 'Tanvir'})
        sid = self.client.post('/api/sessions', json={'subject': 'OOP', 'topic': 'UML'}, headers=HEADERS).json()['session_id']
        self.client.post(f'/api/sessions/{sid}/prepare', json={}, headers=HEADERS)
        deadline = time.monotonic()+5
        while self.client.get('/api/state').json()['preparation'][sid]['status'] != 'ready':
            self.assertLess(time.monotonic(), deadline); time.sleep(.02)
        self.assertEqual(self.client.post(f'/api/sessions/{sid}/begin', json={}, headers=HEADERS).status_code, 200)
        # Simulate a running camera that loaded this student's face.
        self.hw.camera_requested, self.hw.camera = True, MagicMock(poll=MagicMock(return_value=None))
        self.hw.camera_started_at = time.time()-10
        self.hw.status_file.parent.mkdir(parents=True, exist_ok=True)
        self.hw.status_file.write_text(json.dumps({'phase': 'opening', 'recognisable': ['Tanvir']}))
        state_file = self.root/'data'/'classroom_state.json'
        def frame():
            state_file.write_text(json.dumps({'Tanvir': {'timestamp': time.time(), 'activity': 'looking away'}}))
        frame()
        rows = self.readiness()
        self.assertTrue(all(r['status'] == 'ready' for r in rows.values()), rows)
        frame(); self.hw.observe()
        self.hw.evidence_since[s['student_id']] = ('sustained head/gaze deviation', time.time()-5)
        frame(); self.hw.observe()
        self.assertIn(('dev1', 'warn', 10), self.hw.hub.sent)
        self.assertEqual(self.client.get('/api/state').json()['sessions'][0]['status'], 'active')
        classroom.runtime.pop('warning_target', None)


class DisplayWindowTest(unittest.TestCase):
    def test_display_opens_once_on_second_screen_and_reopens_after_close(self):
        from desktop import DesktopApi
        fake = MagicMock()
        fake.screens = ['laptop', 'projector']
        window = MagicMock()
        fake.create_window.return_value = window
        with patch.dict('sys.modules', {'webview': fake}):
            api = DesktopApi('http://127.0.0.1:5000')
            self.assertEqual(api.open_display(), {'opened': True, 'screen': 2})
            args, kwargs = fake.create_window.call_args
            self.assertEqual(args[1], 'http://127.0.0.1:5000/display')
            self.assertEqual(kwargs['screen'], 'projector')
            self.assertEqual(api.open_display()['shown'], True)
            self.assertEqual(fake.create_window.call_count, 1)
            api._closed()
            api.open_display()
            self.assertEqual(fake.create_window.call_count, 2)


if __name__ == '__main__':
    unittest.main()
