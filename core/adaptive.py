"""Adaptive Teaching Engine v1: chooses a teaching action from stored learning history.

Inputs are only scored answers (learning_attempts). Camera observations are never
used here, so behaviour signals cannot lower or shape academic decisions.
Every decision carries a plain-language reason the teacher can inspect.
"""
import json

ACTIONS = ('standard', 'challenge', 'supportive', 'revisit')
CHALLENGE_MIN = 0.8      # topic mastery that earns a harder question
SUPPORT_BELOW = 0.5      # topic mastery that calls for a simpler question with a hint
CATEGORY_NAMES = {'GREEN': 'A', 'YELLOW': 'B', 'RED': 'C'}


def mastery(store, student_id):
    """Per-topic and overall mastery from scored answers (teacher corrections included)."""
    rows = store._q("SELECT topic, score, verdict, asked_at FROM learning_attempts "
                    "WHERE student_id=? AND score IS NOT NULL ORDER BY id", (student_id,))
    topics = {}
    for r in rows:
        t = topics.setdefault(r['topic'], {'scored': 0, 'total': 0.0, 'last_verdict': None, 'last_at': None})
        t['scored'] += 1
        t['total'] += r['score']
        t['last_verdict'], t['last_at'] = r['verdict'], r['asked_at']
    for t in topics.values():
        t['mastery'] = t['total'] / t['scored']
    scored = sum(t['scored'] for t in topics.values())
    overall = (sum(t['total'] for t in topics.values()) / scored) if scored else None
    return {'topics': topics, 'overall': overall, 'scored': scored}


def decide(store, student, topic, revisit=False):
    """Return {'action', 'reason'} for questioning this student on this topic."""
    history = mastery(store, student['student_id'])
    current = history['topics'].get(topic)
    if revisit:
        return {'action': 'revisit',
                'reason': f"Follow-up: earlier answer on “{topic[:60]}” was not fully correct; "
                          "asking a different question on the same idea."}
    if current and current['scored'] >= 2 and current['mastery'] >= CHALLENGE_MIN:
        return {'action': 'challenge',
                'reason': f"Topic mastery {current['mastery']:.0%} over {current['scored']} answers → harder, applied question."}
    if current and current['mastery'] < SUPPORT_BELOW:
        return {'action': 'supportive',
                'reason': f"Topic mastery {current['mastery']:.0%} over {current['scored']} answer(s) → simpler question with a hint."}
    if history['scored'] >= 3 and history['overall'] is not None:
        if history['overall'] >= 0.85:
            return {'action': 'challenge',
                    'reason': f"New topic; overall accuracy {history['overall']:.0%} across {history['scored']} answers → harder question."}
        if history['overall'] < 0.35:
            return {'action': 'supportive',
                    'reason': f"New topic; overall accuracy {history['overall']:.0%} across {history['scored']} answers → simpler question with a hint."}
    if not history['scored']:
        return {'action': 'standard', 'reason': 'No scored answers yet → standard question.'}
    return {'action': 'standard',
            'reason': (f"Topic mastery {current['mastery']:.0%}" if current else "New topic") +
                      f"; overall {history['overall']:.0%} → standard question."}


def selection_reason(student, revisit_due, category, overall=None):
    if student.get('opportunities', 0) == 0:
        return 'First question this week (weekly fairness: every present student is asked at least once).'
    if revisit_due:
        return 'Due for a follow-up on an idea answered incorrectly earlier in this lesson.'
    if category in CATEGORY_NAMES:
        return f"Extra practice, weighted by Category {CATEGORY_NAMES[category]} (C gets the most)."
    if overall is not None:
        return f"Extra practice, weighted by need: accuracy so far {overall:.0%} (no category yet)."
    return 'Extra practice for a student with no scored answers yet.'


def encode(selection, decision):
    return json.dumps({'selected': selection, **decision})


def decode(value):
    try:
        data = json.loads(value) if value else None
    except (TypeError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get('action') in ACTIONS else None
