"""Adaptive Teaching Engine v1. Simulated students; AI mocked."""
from datetime import date
from pathlib import Path
import tempfile
import unittest

from core import adaptive
from core.classroom import Classroom
from core.db import Store
from core.presentation import display_snapshot
from core.sessions import Sessions
from core.students import Students
from tests.test_classroom import FakeBrain, FakeSpeaker


class RecordingBrain(FakeBrain):
    def __init__(self):
        self.asked, self.reteach_calls, self.verdict = [], [], 'correct'
    def outline(self, lesson):
        return ['Loops', 'Recursion', 'Review']
    def question(self, lesson, student, section):
        self.asked.append((student['full_name'], student.get('teaching_action'), section))
        return {'question': f'Q about {section}', 'expected_answer': 'key idea'}
    def grade(self, q, e, a):
        return {'verdict': self.verdict, 'reason': 'r', 'feedback': 'Feedback.'}
    def reteach(self, lesson, section, question, expected, answer):
        self.reteach_calls.append(section)
        return f'Think of {section} like stairs.'


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.folder.name)/'t.db'))
        self.students, self.sessions = Students(self.store), Sessions(self.store)
        self.brain, self.speaker = RecordingBrain(), FakeSpeaker()
        self.engine = Classroom(self.store, self.brain, self.speaker, start_worker=False)
        self.sid = self.sessions.create({'subject': 'CS', 'topic': 'Programming'})['session_id']

    def tearDown(self):
        self.engine.close(); self.store.close(); self.folder.cleanup()

    def student(self, name):
        s = self.students.save({'full_name': name})
        self.sessions.attendance(self.sid, {'student_id': s['student_id'], 'status': 'present'})
        return {**s, 'opportunities': 0, 'category': s['category']}

    def history(self, student, topic, scores, week='2026-W01'):
        for score in scores:
            self.store._x("INSERT INTO learning_attempts(session_id,student_id,week,topic,question,expected_answer,score,verdict,asked_at) "
                          "VALUES(?,?,?,?,?,?,?,?,?)", (self.sid, student['student_id'], week, topic, 'q', 'e', score,
                                                         'correct' if score == 1 else 'incorrect', 'then'))

    def begin(self):
        self.sessions.transition(self.sid, 'prepare'); self.engine.handle('prepare', self.sid)
        self.sessions.transition(self.sid, 'begin'); self.engine.handle('begin', self.sid)

    def answer(self, verdict):
        self.brain.verdict = verdict
        p = self.engine.snapshot()['pending']
        self.engine.handle('answer', self.sid, {'question_id': p['id'], 'student_id': p['student_id'], 'text': 'my answer'})
        return p


class DecisionRulesTest(Base):
    def test_strategy_follows_topic_history_not_just_category(self):
        strong, weak, mixed, new = (self.student(n) for n in ('Ana', 'Ben', 'Cy', 'Dee'))
        self.history(strong, 'Recursion', [1, 1, 1])
        self.history(weak, 'Recursion', [0, 0.5])
        self.history(weak, 'Loops', [1, 1])                    # good at loops, weak at recursion
        self.history(mixed, 'Recursion', [1, 0.5])
        cases = {('Ana', 'Recursion'): 'challenge', ('Ben', 'Recursion'): 'supportive', ('Ben', 'Loops'): 'challenge',
                 ('Cy', 'Recursion'): 'standard', ('Dee', 'Recursion'): 'standard'}
        people = {'Ana': strong, 'Ben': weak, 'Cy': mixed, 'Dee': new}
        for (name, topic), expected in cases.items():
            result = adaptive.decide(self.store, people[name], topic)
            self.assertEqual(result['action'], expected, (name, topic, result))
            self.assertTrue(result['reason'])
        self.assertIn('Topic mastery 25%', adaptive.decide(self.store, weak, 'Recursion')['reason'])

    def test_new_topic_uses_overall_accuracy_only_with_enough_evidence(self):
        top, low = self.student('Ana'), self.student('Ben')
        self.history(top, 'Loops', [1, 1, 1])
        self.history(low, 'Loops', [0, 0, 0])
        self.assertEqual(adaptive.decide(self.store, top, 'Recursion')['action'], 'challenge')
        self.assertEqual(adaptive.decide(self.store, low, 'Recursion')['action'], 'supportive')

    def test_teacher_correction_changes_the_next_decision(self):
        ana = self.student('Ana')
        self.history(ana, 'Recursion', [0, 0])
        self.assertEqual(adaptive.decide(self.store, ana, 'Recursion')['action'], 'supportive')
        self.store._x("UPDATE learning_attempts SET score=1,verdict='correct',review_status='teacher' WHERE student_id=?", (ana['student_id'],))
        self.assertEqual(adaptive.decide(self.store, ana, 'Recursion')['action'], 'challenge')

    def test_camera_attention_never_affects_decisions(self):
        ana = self.student('Ana')
        self.history(ana, 'Recursion', [1, 1])
        before = adaptive.decide(self.store, ana, 'Recursion')
        self.store.add_stats(date.today().isoformat(), 'Ana', {'observed_s': 3600, 'sleepy_s': 3600})
        self.assertEqual(adaptive.decide(self.store, ana, 'Recursion'), before)


class ClassroomFlowTest(Base):
    def test_wrong_answer_reteaches_now_and_revisits_once_after_the_next_section(self):
        ana, ben = self.student('Ana'), self.student('Ben')
        self.begin()
        self.engine.next_at = 0; self.engine.tick()               # teach Loops, ask first student
        first = self.engine.snapshot()['pending']
        self.answer('incorrect')
        self.assertEqual(self.brain.reteach_calls, ['Loops'])
        self.assertIn('Think of Loops like stairs.', self.speaker.spoken[-1])
        self.assertEqual(self.engine.snapshot()['revisits'][0]['student_id'], first['student_id'])
        # Not questioned again on the spot: the other student is next.
        self.engine._ask()
        self.assertNotEqual(self.engine.snapshot()['pending']['student_id'], first['student_id'])
        self.answer('correct')
        # After the next section the follow-up is due.
        self.engine.runtime['cursor'] = 2
        self.engine._ask()
        follow = self.engine.snapshot()['pending']
        self.assertEqual((follow['student_id'], follow['action'], follow['topic']), (first['student_id'], 'revisit', 'Loops'))
        self.answer('incorrect')
        self.assertEqual(self.engine.snapshot()['revisits'], [], 'only one follow-up per student per lesson')

    def test_correct_answer_has_no_reteach_or_follow_up(self):
        self.student('Ana')
        self.begin()
        self.engine.next_at = 0; self.engine.tick()
        self.answer('correct')
        self.assertEqual(self.brain.reteach_calls, [])
        self.assertFalse(self.engine.snapshot().get('revisits'))

    def test_weekly_fairness_first_and_never_twice_in_a_row(self):
        names = [self.student(n)['full_name'] for n in ('Ana', 'Ben', 'Cy')]
        self.begin()
        order = []
        for _ in range(6):
            self.engine._ask()
            order.append(self.engine.snapshot()['pending']['student'])
            self.answer('correct')
        self.assertEqual(sorted(order[:3]), sorted(names), 'everyone once before anyone twice')
        self.assertTrue(all(a != b for a, b in zip(order, order[1:])), order)

    def test_struggling_student_without_a_category_gets_more_extra_practice(self):
        # Found by adaptive_demo.py: an uncategorised struggling student was asked least.
        strong, weak = self.student('Ana'), self.student('Cy')
        self.history(strong, 'Loops', [1, 1], week=self.engine.week())
        self.history(weak, 'Loops', [0, 0], week=self.engine.week())
        self.begin()
        self.assertGreater(self.engine._need({**weak, 'category': 'UNCLASSIFIED'}),
                           self.engine._need({**strong, 'category': 'UNCLASSIFIED'}))
        self.engine.runtime['last_asked'] = None
        self.engine._ask()
        pending = self.engine.snapshot()['pending']
        self.assertEqual(pending['student'], 'Cy')
        self.assertIn('accuracy so far 0%', pending['reason'])

    def test_every_question_stores_an_inspectable_reason_hidden_from_the_class_display(self):
        self.student('Ana')
        self.begin()
        self.engine._ask()
        pending = self.engine.snapshot()['pending']
        stored = adaptive.decode(self.store._q('SELECT decision FROM learning_attempts WHERE id=?', (pending['id'],))[0]['decision'])
        self.assertEqual(stored['action'], 'standard')
        self.assertIn('weekly fairness', stored['selected'])
        self.assertIn('weekly fairness', pending['reason'])
        shown = display_snapshot(self.sessions.get(self.sid), self.engine.snapshot())
        self.assertNotIn('reason', shown)
        self.assertNotIn('weekly', str(shown))

    def test_failed_reteach_still_gives_feedback(self):
        self.student('Ana')
        self.brain.reteach = lambda *a: (_ for _ in ()).throw(RuntimeError('provider down'))
        self.begin()
        self.engine.next_at = 0; self.engine.tick()
        self.answer('incorrect')
        self.assertEqual(self.speaker.spoken[-1], 'Feedback.')
        self.assertEqual(len(self.engine.snapshot()['revisits']), 1)


if __name__ == '__main__':
    unittest.main()
