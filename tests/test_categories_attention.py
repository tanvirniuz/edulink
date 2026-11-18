"""Category bands (answers only), warn-then-ask and daily attention recording. No camera or AI."""
from datetime import date
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import MagicMock

from core.classroom import Classroom
from core.classroom_hardware import ClassroomHardware
from core.db import Store
from core.sessions import Sessions
from core.students import Students
from tests.test_classroom import FakeBrain, FakeSpeaker


class Base(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.store = Store(str(Path(self.folder.name)/'t.db'))
        self.students, self.sessions = Students(self.store), Sessions(self.store)
        self.engine = Classroom(self.store, FakeBrain(), FakeSpeaker(), start_worker=False)
        self.sid = self.sessions.create({'subject': 'Science', 'topic': 'Plants'})['session_id']

    def tearDown(self):
        self.engine.close(); self.store.close(); self.folder.cleanup()

    def student(self, name):
        s = self.students.save({'full_name': name})
        self.sessions.attendance(self.sid, {'student_id': s['student_id'], 'status': 'present'})
        return s

    def scores(self, student, values):
        for v in values:
            self.store._x("INSERT INTO learning_attempts(session_id,student_id,week,topic,question,expected_answer,score,asked_at) "
                          "VALUES(?,?,?,?,?,?,?,?)", (self.sid, student['student_id'], self.engine.week(), 't', 'q', 'e', v, 'now'))

    def category(self, student):
        return self.students.detail(student['student_id'])['category']


class CategoryBandTest(Base):
    def test_bands_a_70_b_35_c_below(self):
        cases = {'Ana': ([.7, .7, .7], 'GREEN'), 'Ben': ([.69, .69, .69], 'YELLOW'),
                 'Cy': ([.35, .35, .35], 'YELLOW'), 'Dee': ([.34, .34, .34], 'RED'),
                 'Eve': ([1, 1, 1], 'GREEN'), 'Fay': ([0, 0, 0], 'RED')}
        made = {}
        for name, (values, _) in cases.items():
            made[name] = self.student(name)
            self.scores(made[name], values)
        self.engine.categories()
        for name, (_, expected) in cases.items():
            self.assertEqual(self.category(made[name]), expected, name)
        reason = self.students.detail(made['Ben']['student_id'])['category_history'][0]['reason']
        self.assertIn('Category B (35-69%)', reason)

    def test_camera_attention_never_changes_the_category(self):
        ana = self.student('Ana')
        self.scores(ana, [1, 1, 1])
        self.store.add_stats(date.today().isoformat(), 'Ana', {'observed_s': 3600, 'sleepy_s': 3600})
        self.engine.categories()
        self.assertEqual(self.category(ana), 'GREEN')


class WarnThenAskTest(Base):
    def test_warned_student_is_questioned_even_if_others_still_need_their_weekly_turn(self):
        ana, ben = self.student('Ana'), self.student('Ben')
        self.scores(ana, [1])            # Ana already had a turn this week; Ben has not
        self.sessions.transition(self.sid, 'prepare'); self.engine.handle('prepare', self.sid)
        self.sessions.transition(self.sid, 'begin'); self.engine.handle('begin', self.sid)
        self.engine.runtime['warning_target'] = ana['student_id']
        self.engine.next_at = 0
        self.engine.tick()
        self.assertEqual(self.engine.snapshot()['pending']['student_id'], ana['student_id'])


class DailyAttentionTest(Base):
    def test_seconds_recorded_per_recognised_student_only_during_class(self):
        hw = ClassroomHardware(self.engine, Path(self.folder.name))
        self.engine.hardware = hw
        ana = self.student('Ana')
        hw.observed = {'Ana': {'activity': 'Attentive', 'identified': True},
                       'Student7': {'activity': 'Sleepy', 'identified': False}}
        start = time.time()
        hw._record_attention(start); hw._record_attention(start + 2)   # class not active yet
        hw.flush_attention()
        self.assertEqual(self.store.totals('Ana', '2000-01-01', '2999-01-01')['observed_s'], 0)
        self.sessions.transition(self.sid, 'prepare'); self.engine.handle('prepare', self.sid)
        self.sessions.transition(self.sid, 'begin'); self.engine.handle('begin', self.sid)
        hw._record_attention(start + 3); hw._record_attention(start + 5)
        hw.observed['Ana']['activity'] = 'Looking away'
        hw._record_attention(start + 6)
        hw.flush_attention()
        totals = self.store.totals('Ana', '2000-01-01', '2999-01-01')
        # active from start+2: +1 s and +2 s attentive, then +1 s looking away
        self.assertEqual((totals['observed_s'], totals['attentive_s'], totals['away_s']), (4.0, 3.0, 1.0))
        self.assertEqual(self.store._q("SELECT COUNT(*) AS n FROM daily_stats WHERE student LIKE 'Student%'")[0]['n'], 0,
                         'unidentified faces are never recorded')
        self.assertTrue(ana)


if __name__ == '__main__':
    unittest.main()
