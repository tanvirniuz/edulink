"""Live face-enrollment check: a camera-independent state machine.

The enrollment worker feeds one observation per frame; this module decides which
instruction to show, when to capture a face sample and whether the person passed.
A printed photo cannot turn its head or blink, and the random step order makes a
pre-recorded video unlikely to follow along. This is a classroom-grade liveness
check, not certified anti-spoofing (it does not detect masks or screen replays
that react live).
"""
import random

STRAIGHT_MAX = 12.0      # degrees of head yaw that still count as "looking straight"
TURN_MIN = 22.0          # degrees of head yaw that count as a deliberate turn
HOLD_STRAIGHT_S = 1.0
HOLD_TURN_S = 0.3
BLINK_CLOSED = 0.5       # MediaPipe eyeBlink blendshape average
BLINK_OPEN = 0.25
BLINKS_NEEDED = 2
STEP_TIMEOUT_S = 25.0
TOTAL_TIMEOUT_S = 120.0
SAME_PERSON_MIN = 0.30   # SFace cosine between samples of one enrollment
DUPLICATE_MIN = 0.45     # SFace cosine that means "already enrolled" (stricter than recognition)


def head_yaw(matrix):
    """Head yaw in degrees from MediaPipe's facial transformation matrix.
    The sign convention can differ between setups; the check only compares sides."""
    import math
    import numpy as np
    rotation = np.array(matrix, dtype=float)[:3, :3]
    norms = np.linalg.norm(rotation, axis=0)
    norms[norms == 0] = 1.0
    rotation = rotation / norms
    return math.degrees(math.atan2(-rotation[2, 0], math.hypot(rotation[0, 0], rotation[1, 0])))


def blink_score(blend):
    return (float(blend.get('eyeBlinkLeft', 0.0)) + float(blend.get('eyeBlinkRight', 0.0))) / 2.0


def same_person(scores, minimum=SAME_PERSON_MIN):
    return all(score >= minimum for score in scores)


class Observation:
    """What the camera saw in one frame. turn: head yaw in degrees (None if unreadable).
    quality: None or 'closer' / 'light' / 'blur'."""
    def __init__(self, faces, turn=None, blink=0.0, quality=None):
        self.faces, self.turn, self.blink, self.quality = faces, turn, blink, quality


class LivenessSession:
    def __init__(self, now, rng=None):
        rng = rng or random.SystemRandom()
        first_left = rng.random() < 0.5
        turns = [('turn_1', 'Slowly turn your head to the ' + ('LEFT' if first_left else 'RIGHT')),
                 ('turn_2', 'Now turn your head to the ' + ('RIGHT' if first_left else 'LEFT'))]
        blink = [('blink', 'Blink your eyes twice')]
        middle = turns + blink if rng.random() < 0.5 else blink + turns
        self.steps = [{'key': k, 'label': t, 'done': False} for k, t in
                      [('center', 'Look straight at the camera')] + middle + [('center_end', 'Look straight at the camera again')]]
        self.index = 0
        self.started = self.step_started = now
        self.hold_since = None
        self.first_sign = None
        self.blinks = 0
        self.eyes_closed = False
        self.error = ''
        self.hint = ''
        self.done = False

    @property
    def failed(self):
        return bool(self.error)

    @property
    def current(self):
        return self.steps[self.index] if self.index < len(self.steps) else None

    @property
    def instruction(self):
        if self.done:
            return 'Verified. Thank you!'
        if self.error:
            return self.error
        return self.current['label']

    def fail(self, message):
        if not self.error and not self.done:
            self.error = message

    def _advance(self, now):
        self.current['done'] = True
        self.index += 1
        self.step_started, self.hold_since = now, None
        if self.index >= len(self.steps):
            self.done = True

    def _held(self, condition, seconds, now):
        if not condition:
            self.hold_since = None
            return False
        if self.hold_since is None:
            self.hold_since = now
        return now - self.hold_since >= seconds

    def update(self, obs, now):
        """Process one frame. Returns the sample labels to capture from this frame."""
        if self.done or self.error:
            return []
        if now - self.started > TOTAL_TIMEOUT_S:
            self.fail('Live check timed out. Please try again.')
            return []
        if now - self.step_started > STEP_TIMEOUT_S:
            self.fail(f"Timed out at: {self.current['label']}. Please try again.")
            return []
        self.hint = ''
        if obs.faces == 0:
            self.hint = 'No face found. Look at the camera.'
        elif obs.faces > 1:
            self.hint = 'Only the student being enrolled should be in view.'
        elif obs.turn is None:
            self.hint = 'Face not clear. Face the camera in good light.'
        if self.hint:
            self.hold_since = None
            if self.current['key'] == 'blink':
                self.eyes_closed = False
            return []
        key = self.current['key']
        if key in ('center', 'center_end'):
            if obs.quality == 'closer':
                self.hint = 'Move a little closer to the camera.'
            elif obs.quality == 'light':
                self.hint = 'More light on your face, please.'
            elif obs.quality == 'blur':
                self.hint = 'Hold still for a moment.'
            if self._held(abs(obs.turn) <= STRAIGHT_MAX and not obs.quality, HOLD_STRAIGHT_S, now):
                label = 'front' if key == 'center' else 'front2'
                self._advance(now)
                return [label]
            return []
        if key == 'turn_1':
            if self._held(abs(obs.turn) >= TURN_MIN, HOLD_TURN_S, now):
                self.first_sign = 1 if obs.turn > 0 else -1
                self._advance(now)
                return ['side1']
            return []
        if key == 'turn_2':
            if abs(obs.turn) >= TURN_MIN and obs.turn * self.first_sign > 0:
                self.hint = 'The other way, please.'
            if self._held(obs.turn * self.first_sign <= -TURN_MIN, HOLD_TURN_S, now):
                self._advance(now)
                return ['side2']
            return []
        if key == 'blink':
            if obs.blink >= BLINK_CLOSED:
                self.eyes_closed = True
            elif obs.blink <= BLINK_OPEN and self.eyes_closed:
                self.eyes_closed = False
                self.blinks += 1
            if self.blinks >= BLINKS_NEEDED:
                self._advance(now)
            return []
        return []

    def snapshot(self):
        return {'steps': [dict(s) for s in self.steps], 'step': min(self.index + 1, len(self.steps)),
                'total': len(self.steps), 'instruction': self.instruction, 'hint': self.hint,
                'done': self.done, 'error': self.error}
