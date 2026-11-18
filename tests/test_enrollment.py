"""Live enrollment: liveness logic, student IDs and the app flow. No camera; the worker is simulated."""
import json
from pathlib import Path
import random
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.db import Store
from core.liveness import LivenessSession, Observation, TURN_MIN, STEP_TIMEOUT_S, same_person
from core.students import Students
from core.web_app import create_app
from tests.test_classroom import FakeSpeaker
from tests.test_presentation import SlideBrain

HEADERS = {'X-Edulink-Client': 'dashboard'}


def play(session, frames, start=0.0, fps=15):
    """frames: list of (seconds, Observation). Returns captured labels."""
    now, captured = start, []
    for seconds, obs in frames:
        for _ in range(int(seconds*fps)):
            captured += session.update(obs, now)
            now += 1/fps
    return captured, now


STRAIGHT, LEFT, RIGHT = Observation(1, 2.0), Observation(1, -30.0), Observation(1, 31.0)
OPEN, CLOSED = Observation(1, 1.0, blink=.05), Observation(1, 1.0, blink=.9)


def live_person(session):
    """A cooperative person following whatever order the session asks for."""
    frames = []
    for step in session.steps:
        key = step['key']
        if key.startswith('center'):
            frames.append((1.4, STRAIGHT))
        elif key == 'turn_1':
            frames.append((.6, LEFT))
        elif key == 'turn_2':
            frames.append((.6, RIGHT))
        else:
            frames += [(.3, OPEN), (.3, CLOSED), (.3, OPEN), (.3, CLOSED), (.3, OPEN)]
    return frames


class LivenessTest(unittest.TestCase):
    def test_live_person_passes_in_any_random_order_and_samples_are_captured(self):
        orders = set()
        for seed in range(12):
            session = LivenessSession(0.0, random.Random(seed))
            orders.add(tuple(s['key'] for s in session.steps))
            captured, _ = play(session, live_person(session))
            self.assertTrue(session.done, (seed, session.snapshot()))
            self.assertEqual(sorted(captured), ['front', 'front2', 'side1', 'side2'])
        self.assertGreater(len(orders), 1, 'blink position must be randomised')

    def test_still_photo_never_passes(self):
        session = LivenessSession(0.0, random.Random(1))
        captured, _ = play(session, [(STEP_TIMEOUT_S*3, STRAIGHT)])
        self.assertFalse(session.done)
        self.assertIn('Timed out', session.error)
        self.assertEqual(captured, ['front'])

    def test_second_turn_must_be_the_opposite_side(self):
        session = LivenessSession(0.0, random.Random(3))
        session.steps = [s for s in session.steps if s['key'] in ('center', 'turn_1', 'turn_2')]
        play(session, [(1.4, STRAIGHT), (.6, LEFT)])
        self.assertEqual(session.current['key'], 'turn_2')
        play(session, [(2, LEFT)], start=3)
        self.assertEqual(session.current['key'], 'turn_2')
        self.assertEqual(session.hint, 'The other way, please.')
        play(session, [(.6, RIGHT)], start=6)
        self.assertTrue(session.done)

    def test_second_person_or_bad_quality_resets_progress(self):
        session = LivenessSession(0.0, random.Random(2))
        play(session, [(.8, STRAIGHT), (.1, Observation(2, 1.0)), (.8, STRAIGHT)])
        self.assertEqual(session.current['key'], 'center', 'hold must restart after a second face')
        crowded = LivenessSession(0.0, random.Random(0))
        self.assertEqual(crowded.update(Observation(2, 1.0), 0.0), [])
        self.assertIn('Only the student', crowded.hint)
        dark = LivenessSession(0.0, random.Random(2))
        play(dark, [(3, Observation(1, 1.0, quality='light'))])
        self.assertEqual(dark.current['key'], 'center')
        self.assertIn('light', dark.hint)

    def test_small_turn_is_not_accepted(self):
        session = LivenessSession(0.0, random.Random(5))
        session.steps = [s for s in session.steps if s['key'] in ('center', 'turn_1')]
        play(session, [(1.4, STRAIGHT), (3, Observation(1, TURN_MIN-5))])
        self.assertFalse(session.done)

    def test_same_person_threshold(self):
        self.assertTrue(same_person([.6, .41]))
        self.assertFalse(same_person([.6, .1]))


class StudentCodeTest(unittest.TestCase):
    def test_student_id_is_optional_unique_validated_and_kept_on_edit(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(str(Path(folder)/'t.db'))
            try:
                students = Students(store)
                ana = students.save({'full_name': 'Ana', 'student_code': '2026-CS-014'})
                self.assertEqual(ana['student_code'], '2026-CS-014')
                with self.assertRaisesRegex(ValueError, 'already registered'):
                    students.save({'full_name': 'Ben', 'student_code': '2026-CS-014'})
                with self.assertRaises(ValueError):
                    students.save({'full_name': 'Cy', 'student_code': '<script>'})
                edited = students.save({'full_name': 'Ana Lee'}, ana['student_id'])
                self.assertEqual(edited['student_code'], '2026-CS-014')
                self.assertIsNone(students.save({'full_name': 'Dee'})['student_code'])
            finally:
                store.close()


class FakeProcess:
    def __init__(self):
        self.code = None
        self.waited = False
    def poll(self):
        return self.code
    def wait(self, timeout=None):
        self.waited = True
        self.code = 0
        return 0
    def terminate(self):
        self.code = 1


class EnrollmentApiTest(unittest.TestCase):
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
        self.hw = self.client.app.state.classroom.hardware
        self.process = FakeProcess()
        self.launches = []
        def command(workspace, staging, control, status, name):
            self.paths = {'staging': Path(staging), 'control': Path(control), 'status': Path(status)}
            return ['python', 'enroll_worker.py'], self.root
        def launch(cmd, cwd, log):
            self.launches.append(cmd)
            return self.process
        self.patches = [patch('core.camera_runtime.enroll_command', side_effect=command),
                        patch('core.camera_runtime.launch_worker', side_effect=launch)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.client.__exit__(None, None, None)
        self.folder.cleanup()

    def start(self, **extra):
        data = {'full_name': 'Tanvir', 'student_code': 'CS-001', 'device_id': 'dev1', 'face_consent': True, **extra}
        return self.client.post('/api/classroom/enroll_start', json=data, headers=HEADERS)

    def worker_reports(self, phase, **extra):
        self.paths['status'].write_text(json.dumps({'phase': phase, **extra}))

    def state(self):
        return self.client.get('/api/state').json()

    def test_successful_live_check_creates_student_and_stores_samples(self):
        self.assertEqual(self.start().status_code, 200)
        self.assertEqual(len(self.launches), 1)
        self.worker_reports('running', step=2, total=5, instruction='Blink your eyes twice', steps=[])
        self.assertEqual(self.state()['enrollment']['instruction'], 'Blink your eyes twice')
        self.assertEqual(self.state()['students'], [], 'no student before the live check passes')
        self.paths['staging'].mkdir(parents=True, exist_ok=True)
        for label in ('front', 'side1', 'side2', 'front2'):
            (self.paths['staging']/f'{label}.jpg').write_bytes(b'\xff\xd8\xff' + label.encode())
        self.worker_reports('success', samples=['front.jpg', 'side1.jpg', 'side2.jpg', 'front2.jpg'])
        job = self.state()['enrollment']
        self.assertEqual(job['phase'], 'saved', job)
        self.assertEqual(job['samples'], 4)
        student = self.state()['students'][0]
        self.assertEqual((student['full_name'], student['student_code'], student['device_id'], student['face_consent']),
                         ('Tanvir', 'CS-001', 'dev1', 1))
        self.assertEqual(sorted(p.name for p in (self.root/'faces').iterdir()),
                         ['Tanvir_1.jpg', 'Tanvir_2.jpg', 'Tanvir_3.jpg', 'Tanvir_4.jpg'])
        self.assertFalse(self.paths['staging'].exists())
        self.assertEqual(self.state()['enrollment']['phase'], 'saved', 'commit happens once')
        self.assertEqual(len(self.state()['students']), 1)

    def test_failed_or_crashed_check_saves_nothing(self):
        self.start()
        self.worker_reports('failed', error='This face is already enrolled as Ana.')
        job = self.state()['enrollment']
        self.assertEqual((job['phase'], job['error']), ('failed', 'This face is already enrolled as Ana.'))
        self.assertEqual(self.state()['students'], [])
        self.start(full_name='Ben', student_code='CS-002', device_id='')
        self.worker_reports('running')
        self.process.code = 1
        self.assertEqual(self.state()['enrollment']['phase'], 'failed')
        self.assertEqual(self.state()['students'], [])

    def test_cancel_signals_worker_and_cleans_up(self):
        self.start()
        result = self.client.post('/api/classroom/enroll_cancel', json={}, headers=HEADERS).json()
        self.assertEqual(result['phase'], 'cancelled')
        self.assertTrue(self.process.waited)
        self.assertFalse(self.paths['control'].exists())

    def test_invalid_requests_are_refused_before_the_camera_opens(self):
        self.client.post('/api/students', json={'full_name': 'Ana', 'student_code': 'CS-009'}, headers=HEADERS)
        cases = [{'face_consent': False}, {'full_name': 'Ana'}, {'student_code': 'CS-009'},
                 {'full_name': 'Bad_name'}, {'full_name': 'Student3'}]
        for extra in cases:
            self.assertEqual(self.start(**extra).status_code, 400, extra)
        self.hw.camera_requested, self.hw.camera = True, MagicMock(poll=MagicMock(return_value=None))
        refused = self.start()
        self.assertIn('Stop the classroom camera', refused.json()['error'])
        self.assertEqual(self.launches, [])

    def test_only_one_enrollment_at_a_time(self):
        self.start()
        self.assertEqual(self.start(full_name='Ben', student_code='CS-002', device_id='').status_code, 400)


if __name__ == '__main__':
    unittest.main()
