"""Lecturer-style teaching: per-point narration with pointer focus, diagrams and their validation. AI mocked."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from starlette.testclient import TestClient
from core.classroom import Classroom
from core.db import Store
from core.presentation import display_snapshot
from core.sessions import Sessions
from core.teaching import TeachingBrain
from core.web_app import create_app
from tests.test_classroom import FakeBrain

DIAGRAM = 'classDiagram\n  class Vehicle\n  class Car\n  Vehicle <|-- Car'
GOOD = {'title': 'Inheritance', 'points': ['A superclass shares attributes', 'A subclass extends it'],
        'example': 'Car extends Vehicle.', 'narration': 'Inheritance lets classes share structure.',
        'point_notes': ['Vehicle holds what every vehicle has.', 'Car adds what only cars have.'],
        'diagram': DIAGRAM, 'diagram_focus': ['Vehicle', 'Car']}


class LecturerBrain(FakeBrain):
    def outline(self, lesson):
        return ['Inheritance']
    def slide(self, lesson, section):
        return dict(GOOD)


class RecordingSpeaker:
    """Records what was on the display at the moment each sentence was spoken."""
    def __init__(self):
        self.engine, self.seen = None, []
    def say(self, text):
        sid = self.engine.sid
        snap = display_snapshot(self.engine.sessions.get(sid), self.engine.snapshot())
        self.seen.append((text, snap['focus'], snap['diagram_focus']))
    def stop(self):
        pass


class LecturerFlowTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.folder.name)/'t.db'))
        self.speaker = RecordingSpeaker()
        self.engine = Classroom(self.store, LecturerBrain(), self.speaker, start_worker=False)
        self.speaker.engine = self.engine
        self.sessions = Sessions(self.store)
        self.sid = self.sessions.create({'subject': 'OOP', 'topic': 'UML'})['session_id']
        self.sessions.transition(self.sid, 'prepare')
        self.engine.handle('prepare', self.sid)
        self.sessions.transition(self.sid, 'begin')
        self.engine.handle('begin', self.sid)

    def tearDown(self):
        self.engine.close(); self.store.close(); self.folder.cleanup()

    def test_each_point_is_spoken_while_the_display_points_at_it(self):
        self.engine.next_at = 0
        self.engine.tick()
        teaching = [entry for entry in self.speaker.seen if not entry[0].startswith('Welcome')]
        self.assertEqual(teaching, [
            ('Vehicle holds what every vehicle has.', 0, 'Vehicle'),
            ('Car adds what only cars have.', 1, 'Car'),
            ('For example: Car extends Vehicle.', 'example', '')])
        after = display_snapshot(self.sessions.get(self.sid), self.engine.snapshot())
        self.assertIsNone(after['focus'], 'pointer leaves the slide once the section is taught')
        self.assertEqual(after['diagram'], DIAGRAM)

    def test_pause_mid_slide_stops_and_resume_restarts_the_slide(self):
        spoken = []
        def say(text):
            spoken.append(text)
            if len(spoken) == 2:
                self.sessions.transition(self.sid, 'pause')
        self.speaker.say = say
        self.engine.next_at = 0
        self.engine.tick()
        self.assertEqual(self.engine.snapshot()['cursor'], 0, 'unfinished slide is not skipped')
        self.assertEqual(len(spoken), 2)


class SlideValidationTest(unittest.TestCase):
    def slide_from(self, reply):
        brain = TeachingBrain()
        with patch.object(brain, 'complete', return_value=reply):
            return brain.slide({'subject': 'OOP', 'topic': 'UML', 'difficulty': 'moderate', 'objectives': '', 'material': ''}, 'Inheritance')

    def test_complete_reply_keeps_notes_diagram_and_focus(self):
        slide = self.slide_from(dict(GOOD))
        self.assertEqual(slide['point_notes'], GOOD['point_notes'])
        self.assertEqual(slide['diagram'], DIAGRAM)
        self.assertEqual(slide['diagram_focus'], ['Vehicle', 'Car'])

    def test_bad_extras_are_dropped_without_failing_the_slide(self):
        bad = dict(GOOD, point_notes=['only one note'], diagram='graph TD\n A-->B\n click A "https://x"',
                   diagram_focus=['<b>', 'Car'])
        slide = self.slide_from(bad)
        self.assertNotIn('point_notes', slide)
        self.assertNotIn('diagram', slide)
        self.assertEqual(slide['title'], 'Inheritance')

    def test_ai_numbering_is_removed_from_points(self):
        slide = self.slide_from(dict(GOOD, points=['1. Class structure', '2) Visibility', '- Relationships']))
        self.assertEqual(slide['points'], ['Class structure', 'Visibility', 'Relationships'])

    def test_diagram_cleaning(self):
        clean = TeachingBrain.clean_diagram
        self.assertEqual(clean('```mermaid\nflowchart TD\n A-->B\n```'), 'flowchart TD\n A-->B')
        for rejected in ('', None, 'not a diagram', '%%{init: {}}%%\nflowchart TD', 'flowchart TD\n style A fill:#f00',
                         'flowchart TD\n A["<script>"]', 'flowchart TD\n' + 'A-->B\n'*50):
            self.assertEqual(clean(rejected), '', rejected)
        focus = self.slide_from(dict(GOOD, diagram_focus=['Vehicle', 'bad id!']))['diagram_focus']
        self.assertEqual(focus, ['Vehicle', ''])


class DisplayRulesTest(unittest.TestCase):
    LESSON = {'subject': 'OOP', 'topic': 'UML', 'status': 'active'}

    def test_focus_only_while_teaching_and_never_during_questions(self):
        runtime = {'sections': ['Inheritance'], 'slides': [dict(GOOD)], 'display_index': 0, 'state': 'TEACHING', 'focus': 1}
        self.assertEqual((display_snapshot(self.LESSON, runtime)['focus'], display_snapshot(self.LESSON, runtime)['diagram_focus']), (1, 'Car'))
        self.assertIsNone(display_snapshot(self.LESSON, {**runtime, 'state': 'OBSERVING'})['focus'])
        question = display_snapshot(self.LESSON, {**runtime, 'pending': {'question': 'Why?', 'student': 'Ana'}})
        self.assertEqual((question['mode'], question['diagram'], question['focus']), ('question', '', None))
        self.assertNotIn('point_notes', display_snapshot(self.LESSON, runtime))

    def test_display_page_allows_diagram_styles_but_not_scripts(self):
        with tempfile.TemporaryDirectory() as folder:
            with TestClient(create_app(str(Path(folder)/'t.db')), base_url='http://localhost') as client:
                display = client.get('/display').headers['content-security-policy']
                teacher = client.get('/').headers['content-security-policy']
                self.assertIn("style-src 'self' 'unsafe-inline'", display)
                self.assertIn("script-src 'self';", display)
                self.assertIn("style-src 'self';", teacher)
                self.assertEqual(client.get('/assets/vendor/mermaid-11.4.1.min.js').status_code, 200)


if __name__ == '__main__':
    unittest.main()
