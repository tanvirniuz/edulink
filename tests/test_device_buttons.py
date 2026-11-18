"""ESP32 buttons through the real device hub over HTTP, as the firmware calls it.
The device is simulated (no hardware); transcription and device speech are mocked."""
import io
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError
import wave

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.web_app import create_app
from tests.test_classroom import FakeSpeaker
from tests.test_presentation import SlideBrain

HEADERS = {'X-Edulink-Client': 'dashboard'}


def wav_seconds(seconds=1.0):
    out = io.BytesIO()
    with wave.open(out, 'wb') as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
        w.writeframes(b'\x00\x00' * int(16000 * seconds))
    return out.getvalue()


class SimulatedDevice:
    """Speaks the firmware's HTTP protocol: poll, button and audio upload."""
    def __init__(self, base, dev):
        self.base, self.dev, self.received = base, dev, []

    def poll(self):
        with urlopen(f'{self.base}/dev/poll?id={self.dev}', timeout=5) as r:
            body = r.read().decode()
        self.received += [line.split('|', 2) for line in body.splitlines() if line]
        return self.received

    def press(self, button):
        with urlopen(f'{self.base}/dev/btn?id={self.dev}&b={button}', timeout=5) as r:
            return r.read().decode()

    def upload(self, body):
        request = Request(f'{self.base}/dev/audio?id={self.dev}', data=body, method='POST')
        try:
            with urlopen(request, timeout=5) as r:
                return r.status
        except HTTPError as exc:
            return exc.code

    def wait_for(self, command, text=None, timeout=5):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            for cmd, _secs, body in self.poll():
                if cmd == command and (text is None or text in body):
                    return body
            time.sleep(.05)
        raise AssertionError(f'device never received {command} {text or ""}; got {self.received}')


class DeviceButtonsTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        root = Path(self.folder.name)
        (root/'device-connections.json').write_text(json.dumps({'devices': {'dev1': 'Tanvir', 'dev9': 'Spare'}, 'port': 0}))
        self.patches = [patch('core.device_hub.DeviceHub.say', return_value=None),
                        patch('core.llm.transcribe', return_value='What is a class diagram?')]
        for p in self.patches:
            p.start()
        factory = lambda store: Classroom(store, SlideBrain(), FakeSpeaker())
        self.client = TestClient(create_app(str(root/'t.db'), runtime_enabled=True, classroom_factory=factory,
                                            workspace_root=root), base_url='http://localhost')
        self.client.__enter__()
        self.hw = self.client.app.state.classroom.hardware
        self.student = self.post('/api/students', {'full_name': 'Tanvir', 'device_id': 'dev1'}).json()
        self.hw.action('devices_start')
        base = f'http://127.0.0.1:{self.hw.hub.server.server_port}'
        self.device, self.spare = SimulatedDevice(base, 'dev1'), SimulatedDevice(base, 'dev9')
        self.device.poll(); self.spare.poll()   # both come online
        self.sid = self.post('/api/sessions', {'subject': 'OOP', 'topic': 'UML'}).json()['session_id']

    def tearDown(self):
        self.client.__exit__(None, None, None)
        for p in self.patches:
            p.stop()
        self.folder.cleanup()

    def post(self, path, data):
        return self.client.post(path, json=data, headers=HEADERS)

    def attendance(self):
        rows = [a for a in self.client.get('/api/state').json()['attendance'] if a['session_id'] == self.sid]
        return {a['student_id']: a['status'] for a in rows}

    def begin(self):
        self.post(f'/api/sessions/{self.sid}/prepare', {})
        deadline = time.monotonic() + 5
        while self.client.get('/api/state').json()['preparation'][self.sid]['status'] != 'ready':
            self.assertLess(time.monotonic(), deadline); time.sleep(.05)
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/begin', {}).status_code, 200)

    def test_class_start_opens_attendance_and_button_3_checks_in(self):
        self.begin()
        self.assertEqual(self.device.wait_for('attend'), '')
        self.assertEqual(self.attendance(), {})
        self.device.press(3)
        self.device.wait_for('present')
        self.assertEqual(self.attendance(), {self.student['student_id']: 'present'})

    def test_teacher_can_call_attendance_manually(self):
        result = self.post('/api/classroom/attendance_call', {'session_id': self.sid}).json()
        self.assertEqual(result, {'sent': 1, 'window': 30}, 'only devices linked to a student')
        self.device.wait_for('attend')
        self.device.press(3)
        self.device.wait_for('present')
        self.assertEqual(self.attendance(), {self.student['student_id']: 'present'})

    def test_unlinked_device_is_told_instead_of_waiting(self):
        self.spare.press(3)
        self.spare.wait_for('msg', 'not linked to a student')

    def test_question_from_device_is_answered_on_that_device(self):
        self.begin()
        self.assertEqual(self.device.upload(wav_seconds()), 202)
        answer = self.device.wait_for('feedback', 'Returning to')
        self.assertTrue(answer.startswith('A short answer'))

    def test_recording_before_class_or_on_failure_still_ends_waiting(self):
        self.assertEqual(self.device.upload(wav_seconds()), 202)
        self.device.wait_for('feedback', 'has not started')
        with patch('core.llm.transcribe', side_effect=RuntimeError('provider down')):
            self.assertEqual(self.device.upload(wav_seconds()), 202)
            self.device.wait_for('feedback', 'could not be processed')

    def test_board_label_matches_student_name_in_any_capitals(self):
        # Found on 18 Nov: .env labels dev9 "Spare" style names, the profile is stored in capitals.
        self.post('/api/students', {'full_name': 'SPARE'})
        result = self.post('/api/classroom/attendance_call', {'session_id': self.sid}).json()
        self.assertEqual(result['sent'], 2, 'dev1 by Device ID and dev9 by its label')
        self.spare.wait_for('attend')
        self.spare.press(3)
        self.spare.wait_for('present')
        self.assertEqual(self.hw.hub.dev_for('spare'), 'dev9')

    def test_student_number_in_device_box_is_rejected(self):
        bad = self.post('/api/students', {'full_name': 'Ana', 'device_id': '231020036-5'})
        self.assertEqual(bad.status_code, 400)
        self.assertIn('Choose one of your boards: dev1, dev9', bad.json()['error'])
        self.assertEqual(self.post('/api/classroom/enroll_start', {'full_name': 'Ana', 'student_code': 'X1',
                                   'device_id': '231020036-5', 'face_consent': True}).status_code, 400)
        self.assertEqual(self.post('/api/students', {'full_name': 'Ana', 'device_id': 'dev9'}).status_code, 200)

    def test_missed_attendance_window_is_logged_not_marked_absent(self):
        self.post('/api/classroom/attendance_call', {'session_id': self.sid})
        self.hw.attendance_call['start'] -= 100
        self.hw._attendance_tick(time.time())
        events = [e['kind'] for e in self.client.get('/api/state').json()['events']]
        self.assertIn('attendance_missed', events)
        self.assertEqual(self.attendance(), {})


if __name__ == '__main__':
    unittest.main()
