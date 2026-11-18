"""Audience-only projection: never return evaluations or teacher records."""


def display_snapshot(lesson, runtime):
    if not lesson:
        return {'mode': 'idle', 'title': 'A new idea starts here.', 'subject': '',
                'topic': '', 'points': [], 'section': 0, 'total': 0, 'status': 'idle'}
    sections = runtime.get('sections') or []
    slides = runtime.get('slides') or []
    index = max(0, min(len(sections)-1, runtime.get('display_index', 0))) if sections else 0
    slide = slides[index] if index < len(slides) else {}
    payload = {'mode': 'lesson', 'subject': lesson['subject'], 'topic': lesson['topic'],
               'title': slide.get('title') or (sections[index] if sections else lesson['topic']),
               'points': slide.get('points', []), 'example': slide.get('example', ''),
               'section': index+1 if sections else 0, 'total': len(sections),
               'status': lesson['status'], 'diagram': slide.get('diagram', ''), 'focus': None, 'diagram_focus': ''}
    focus = runtime.get('focus')
    if runtime.get('state') == 'TEACHING' and (focus == 'example' or isinstance(focus, int)):
        payload['focus'] = focus
        if isinstance(focus, int) and focus < len(slide.get('diagram_focus') or []):
            payload['diagram_focus'] = slide['diagram_focus'][focus]
    if lesson['status'] == 'ended':
        payload.update(mode='complete', title='Carry the idea forward.',
                       points=[s for s in sections], example='', diagram='', focus=None, diagram_focus='')
    elif runtime.get('state') == 'PREPARING':
        payload.update(mode='preparing', title='Preparing your lesson…', points=[], example='', diagram='', focus=None, diagram_focus='')
    elif runtime.get('pending'):
        pending = runtime['pending']
        payload.update(mode='question', title=pending['question'],
                       student=pending.get('student', ''), points=[], example='', diagram='', focus=None, diagram_focus='')
    return payload
