"""Regression tests for AI lesson preparation state. All AI calls are mocked here."""
import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.db import Store
from core.llm import LLMUnavailable
from core.sessions import Sessions
from core.teaching import TeachingBrain
from core.web_app import create_app
from tests.test_classroom import FakeSpeaker
from tests.test_presentation import SlideBrain

HEADERS = {'X-Edulink-Client': 'dashboard'}
NO_PROVIDER = 'No LLM provider configured. Put OPENAI_API_KEY or GROQ_API_KEY in your .env file.'


class SwitchableBrain(SlideBrain):
    """Fails until `fail` is cleared; optionally blocks inside outline()."""
    def __init__(self):
        self.fail = True
        self.gate = None

    def outline(self, lesson):
        if self.gate:
            self.gate.wait(5)
        if self.fail:
            raise LLMUnavailable(NO_PROVIDER)
        return ['Introduction', 'Example']


class PreparationApiTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.brain = SwitchableBrain()
        factory = lambda store: Classroom(store, self.brain, FakeSpeaker())
        self.client = TestClient(create_app(str(Path(self.folder.name)/'t.db'), runtime_enabled=True,
                                            classroom_factory=factory), base_url='http://localhost')
        self.client.__enter__()
        self.sid = self.post('/api/sessions', {'subject': 'OOP', 'topic': 'UML diagram'}).json()['session_id']

    def tearDown(self):
        if self.brain.gate:
            self.brain.gate.set()
        self.client.__exit__(None, None, None)
        self.folder.cleanup()

    def post(self, path, data=None):
        return self.client.post(path, json=data or {}, headers=HEADERS)

    def prep(self):
        return self.client.get('/api/state').json()['preparation'][self.sid]

    def wait_for(self, *statuses):
        deadline = time.monotonic()+5
        while time.monotonic() < deadline:
            prep = self.prep()
            if prep['status'] in statuses:
                return prep
            time.sleep(.02)
        self.fail(f'preparation stayed {prep}')

    def session(self):
        return next(s for s in self.client.get('/api/state').json()['sessions'] if s['session_id'] == self.sid)

    def test_failed_preparation_is_reported_and_begin_changes_nothing(self):
        self.assertEqual(self.prep()['status'], 'not_prepared')
        response = self.post(f'/api/sessions/{self.sid}/prepare')
        self.assertEqual(response.status_code, 200)
        self.assertIn(response.json()['preparation']['status'], ('queued', 'preparing', 'failed'))
        prep = self.wait_for('failed')
        self.assertIn('No LLM provider configured', prep['error'])
        self.assertEqual(prep['sections'], [])
        before = self.session()
        self.assertEqual(before['outline'], '', 'no placeholder outline may look like a prepared lesson')
        begin = self.post(f'/api/sessions/{self.sid}/begin')
        self.assertEqual(begin.status_code, 400)
        self.assertIn('preparation failed', begin.json()['error'].lower())
        self.assertIn('No LLM provider configured', begin.json()['error'])
        after = self.session()
        self.assertEqual((after['status'], after['started_at'], after['teaching_state']),
                         (before['status'], None, 'IDLE'))
        kinds = [e['kind'] for e in self.client.get('/api/state').json()['events']]
        self.assertIn('lesson_prepare_failed', kinds)

    def test_retry_after_fix_prepares_slides_then_begin_display_and_pause(self):
        self.post(f'/api/sessions/{self.sid}/prepare')
        self.wait_for('failed')
        self.brain.fail = False
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/prepare').status_code, 200)
        prep = self.wait_for('ready')
        self.assertEqual(prep['sections'], ['Introduction', 'Example'])
        self.assertEqual(prep['slide_titles'], ['Introduction', 'Example'])
        self.assertEqual(prep['error'], '')
        state = self.client.get('/api/state').json()
        self.assertEqual(state['classroom']['error'], '', 'old failure must be cleared after success')
        self.assertEqual(self.session()['outline'], 'Introduction\nExample')
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/begin').json()['status'], 'active')
        display = self.client.get('/api/display').json()
        self.assertEqual((display['mode'], display['title'], display['total']), ('lesson', 'Introduction', 2))
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/pause').json()['status'], 'paused')

    def test_preparing_state_blocks_begin_and_duplicate_prepare(self):
        self.brain.fail, self.brain.gate = False, threading.Event()
        self.post(f'/api/sessions/{self.sid}/prepare')
        prep = self.wait_for('preparing')
        self.assertIn('outline', prep['message'])
        self.assertEqual(self.client.get('/api/display').json()['mode'], 'preparing')
        begin = self.post(f'/api/sessions/{self.sid}/begin')
        self.assertEqual(begin.status_code, 400)
        self.assertIn('still being prepared', begin.json()['error'])
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/prepare').status_code, 400)
        self.assertEqual(self.session()['status'], 'prepared')
        self.brain.gate.set()
        self.wait_for('ready')
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/begin').status_code, 200)

    def test_reprepare_clears_previous_lesson_until_new_one_succeeds(self):
        self.brain.fail = False
        self.post(f'/api/sessions/{self.sid}/prepare')
        self.wait_for('ready')
        self.brain.fail = True
        self.post(f'/api/sessions/{self.sid}/prepare')
        self.wait_for('failed')
        self.assertEqual(self.post(f'/api/sessions/{self.sid}/begin').status_code, 400)

    def test_refused_prepare_does_not_change_session(self):
        self.brain.fail = False
        other = self.post('/api/sessions', {'subject': 'Science', 'topic': 'Plants'}).json()['session_id']
        self.post(f'/api/sessions/{other}/prepare')
        deadline = time.monotonic()+5
        while self.client.get('/api/state').json()['preparation'][other]['status'] != 'ready':
            self.assertLess(time.monotonic(), deadline)
            time.sleep(.02)
        self.post(f'/api/sessions/{other}/begin')
        refused = self.post(f'/api/sessions/{self.sid}/prepare')
        self.assertEqual(refused.status_code, 400)
        self.assertEqual((self.session()['status'], self.prep()['status']), ('draft', 'not_prepared'))


class PreparationRecordTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.folder.name)/'t.db'))
        self.sessions = Sessions(self.store)
        self.sid = self.sessions.create({'subject': 'OOP', 'topic': 'UML'})['session_id']

    def tearDown(self):
        self.store.close()
        self.folder.cleanup()

    def write_runtime(self, payload):
        self.store._x("INSERT INTO classroom_runtime VALUES(?,?)", (self.sid, json.dumps(payload)))

    def test_legacy_failed_record_reports_failure_and_blocks_begin(self):
        # Exactly the installed-app state found on 18 Nov: prepared, placeholder outline, no sections.
        self.sessions.transition(self.sid, 'prepare')
        self.write_runtime({'sections': [], 'cursor': 0, 'pending': None, 'state': 'IDLE',
                            'last_text': '', 'error': NO_PROVIDER, 'greeted': False})
        engine = Classroom(self.store, SlideBrain(), FakeSpeaker(), start_worker=False)
        self.assertEqual(engine.preparation(self.sid)['status'], 'failed')
        with self.assertRaisesRegex(ValueError, 'preparation failed'):
            engine.enqueue('begin', self.sid)
        engine.close()

    def test_interrupted_preparation_is_marked_failed_on_restart(self):
        self.sessions.transition(self.sid, 'prepare', placeholder_outline=False)
        self.write_runtime({'sections': [], 'state': 'PREPARING',
                            'preparation': {'status': 'preparing', 'message': 'Generating slide 1 of 3…'}})
        engine = Classroom(self.store, SlideBrain(), FakeSpeaker(), start_worker=False)
        prep = engine.preparation(self.sid)
        self.assertEqual(prep['status'], 'failed')
        self.assertIn('closed before preparation finished', prep['error'])
        engine.close()

    # Shape actually returned by groq/openai/gpt-oss-20b on 18 Nov: example and
    # narration leaked into the points array and the top-level keys were missing.
    MANGLED = {'title': 'Class diagrams', 'points': ['Classes have attributes', 'Operations', 'Inheritance',
               'Association', 'example', ':', 'A Car extends Vehicle', 'narration', ':', 'Today we look']}
    GOOD = {'title': 'Class diagrams', 'points': ['Classes have attributes', 'Inheritance links classes'],
            'example': 'A Car class extends a Vehicle class.', 'narration': 'A class diagram shows structure.'}

    def prepare_with(self, replies):
        brain = TeachingBrain()
        replies = iter(replies)
        engine = Classroom(self.store, brain, FakeSpeaker(), start_worker=False)
        engine.retry_wait_s = 0
        self.sessions.transition(self.sid, 'prepare', placeholder_outline=False)
        def reply(*args, **kwargs):
            value = next(replies)
            if isinstance(value, Exception):
                raise value
            return value
        with patch.object(brain, 'complete', side_effect=reply):
            engine.handle('prepare', self.sid)
        return engine

    def test_invalid_ai_slide_json_fails_preparation_with_reason_after_retries(self):
        engine = self.prepare_with([{'sections': ['Classes', 'Relationships']}] + [self.MANGLED]*3)
        prep = engine.preparation(self.sid)
        self.assertEqual(prep['status'], 'failed')
        self.assertIn('Slide 1 of 2 (Classes)', prep['error'])
        self.assertIn('invalid content 3 times', prep['error'])
        self.assertEqual(engine._load(self.sid)['sections'], [])
        engine.close()

    def test_one_malformed_slide_is_retried_instead_of_failing_the_lesson(self):
        engine = self.prepare_with([{'sections': ['Classes', 'Relationships']}, self.MANGLED, self.GOOD, self.GOOD])
        prep = engine.preparation(self.sid)
        self.assertEqual(prep['status'], 'ready', prep)
        self.assertEqual(len(engine._load(self.sid)['slides']), 2)
        engine.close()

    def test_rate_limit_is_waited_out_and_missing_provider_is_not_retried(self):
        limited = LLMUnavailable('All providers failed: groq/openai/gpt-oss-20b: rate limited')
        engine = self.prepare_with([{'sections': ['Classes']}, limited, self.GOOD])
        self.assertEqual(engine.preparation(self.sid)['status'], 'ready')
        engine.close()
        engine = self.prepare_with([LLMUnavailable(NO_PROVIDER), {'sections': ['never used']}])
        self.assertIn('No LLM provider configured', engine.preparation(self.sid)['error'])
        engine.close()

    def test_previously_prepared_lesson_without_status_stays_ready(self):
        self.sessions.transition(self.sid, 'prepare')
        self.write_runtime({'sections': ['A', 'B'], 'slides': [], 'state': 'IDLE', 'error': ''})
        engine = Classroom(self.store, SlideBrain(), FakeSpeaker(), start_worker=False)
        self.assertEqual(engine.preparation(self.sid)['status'], 'ready')
        self.assertIsNone(engine.begin_blocker(self.sid))
        engine.close()


if __name__ == '__main__':
    unittest.main()
