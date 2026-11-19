"""SIMULATED classroom: shows how EduLink's Adaptive Teaching Engine changes its decisions
as student performance changes. No camera, devices, AI provider or real records are used.

    python adaptive_demo.py
"""
from pathlib import Path
import tempfile

from core.classroom import Classroom
from core.db import Store
from core.sessions import Sessions
from core.students import Students

# Simulated students: probability-free, fixed behaviour so the run is repeatable.
ANSWERS = {
    'Ana (strong)': lambda topic: 'correct',
    'Ben (struggles with recursion)': lambda topic: 'incorrect' if 'Recursion' in topic else 'correct',
    'Cy (needs support)': lambda topic: 'partial' if 'Loops' in topic else 'incorrect',
    'Dee (steady)': lambda topic: 'correct' if 'Review' not in topic else 'partial',
}
SECTIONS = ['Loops', 'Recursion', 'Review']


class SimulatedBrain:
    def __init__(self):
        self.next_verdict = 'correct'
    def outline(self, lesson):
        return list(SECTIONS)
    def explain(self, lesson, section):
        return f'Explanation of {section}.'
    def question(self, lesson, student, section):
        return {'question': f'[{student.get("teaching_action")}] question on {section}', 'expected_answer': 'key idea'}
    def grade(self, question, expected, answer):
        return {'verdict': self.next_verdict, 'reason': 'simulated', 'feedback': 'Thanks for answering.'}
    def reteach(self, lesson, section, question, expected, answer):
        return f'(simpler re-explanation of {section})'
    def chat(self, lesson, section, text):
        return 'Simulated reply.'


class Silent:
    def say(self, text): pass
    def stop(self): pass


def run():
    with tempfile.TemporaryDirectory() as folder:
        store = Store(str(Path(folder)/'demo.db'))
        brain = SimulatedBrain()
        engine = Classroom(store, brain, Silent(), start_worker=False)
        sessions, students = Sessions(store), Students(store)
        people = {s['student_id']: s['full_name'] for s in (students.save({'full_name': n}) for n in ANSWERS)}
        try:
            for lesson_number in (1, 2, 3):
                print(f'\n=== SIMULATED LESSON {lesson_number} ===')
                sid = sessions.create({'subject': 'Computer Science', 'topic': 'Programming basics'})['session_id']
                for student_id in people:
                    sessions.attendance(sid, {'student_id': student_id, 'status': 'present'})
                sessions.transition(sid, 'prepare'); engine.handle('prepare', sid)
                sessions.transition(sid, 'begin'); engine.handle('begin', sid)
                for cursor in range(len(SECTIONS)):
                    engine.runtime['cursor'] = cursor + 1
                    for _ in range(2):                       # two questions per section
                        if not engine._ask():
                            break
                        p = engine.snapshot()['pending']
                        brain.next_verdict = ANSWERS[p['student']](p['topic'])
                        engine.handle('answer', sid, {'question_id': p['id'], 'student_id': p['student_id'], 'text': 'answer'})
                        print(f"{p['topic']:<10} {p['student']:<32} {p['action'].upper():<11} {brain.next_verdict:<9} | {p['reason']}")
                sessions.transition(sid, 'end')
            print('\n=== CATEGORIES AFTER THREE LESSONS (answer scores only) ===')
            for s in students.list():
                print(f"{s['full_name']:<32} {dict(GREEN='A', YELLOW='B', RED='C').get(s['category'], 'not yet')}")
        finally:
            engine.close(); store.close()


if __name__ == '__main__':
    run()
