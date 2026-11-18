"""Live face enrollment window. Runs in the camera Python runtime (OpenCV + MediaPipe).

The EduLink app launches this with a staging folder. Face samples are written there
only; the app moves them into the workspace faces folder after it saves the student.
"""
import argparse
import json
import os
from pathlib import Path
import sys
import time

WINDOW = 'EduLink - Live student enrollment'
INDIGO, WHITE, GREEN, AMBER, RED, INK = (229, 70, 79), (255, 255, 255), (94, 197, 34), (11, 158, 245), (68, 68, 239), (51, 23, 17)


def main():
    root = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--workspace', required=True)
    ap.add_argument('--staging', required=True)
    ap.add_argument('--status-file', required=True)
    ap.add_argument('--control-file')
    ap.add_argument('--name', default='Student')
    ap.add_argument('--self-test', help='Run the live check on one still image (no camera, no window)')
    args = ap.parse_args()
    workspace, staging, status_path = Path(args.workspace).resolve(), Path(args.staging).resolve(), Path(args.status_file)
    sys.path.insert(0, str(root))
    os.chdir(root)  # model files are referenced relative to the source folder
    from dotenv import load_dotenv
    load_dotenv(workspace / '.env')
    if workspace != root:
        load_dotenv(root / '.env')

    def status(phase, **extra):
        tmp = status_path.with_suffix('.tmp')
        tmp.write_text(json.dumps({'phase': phase, **extra}))
        for attempt in range(10):
            try:
                tmp.replace(status_path)
                break
            except PermissionError:
                if attempt == 9:
                    raise
                time.sleep(.01)

    def cancelled():
        if not args.control_file:
            return False
        try:
            return json.loads(Path(args.control_file).read_text()).get('desired') == 'cancel'
        except (OSError, ValueError):
            return False

    status('loading', instruction='Loading face models…')
    try:
        engine = Enroller(workspace / 'faces')
    except Exception as exc:
        status('failed', error=f'Face models could not load: {type(exc).__name__}: {exc}'[:600])
        return 1
    if args.self_test:
        return engine.self_test(args.self_test)
    staging.mkdir(parents=True, exist_ok=True)
    try:
        result = engine.run(args.name, staging, status, cancelled)
    except Exception as exc:
        status('failed', error=f'Enrollment stopped: {type(exc).__name__}: {exc}'[:600])
        raise
    finally:
        engine.close()
    return 0 if result == 'success' else 1


class Enroller:
    def __init__(self, faces_dir):
        import cv2
        import numpy as np
        import mediapipe as mp
        from mediapipe.tasks import python as mp_python
        from mediapipe.tasks.python import vision as mp_vision
        self.cv2, self.np, self.mp = cv2, np, mp
        options = mp_vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path='models/face_landmarker.task'),
            running_mode=mp_vision.RunningMode.IMAGE, num_faces=1, output_face_blendshapes=True,
            output_facial_transformation_matrixes=True)
        self.landmarker = mp_vision.FaceLandmarker.create_from_options(options)
        self.detector = cv2.FaceDetectorYN.create('models/yunet.onnx', '', (640, 480), 0.7, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create('models/face_recognizer.onnx', '')
        self.existing = self._existing_faces(Path(faces_dir))

    def close(self):
        try:
            self.landmarker.close()
        except Exception:
            pass

    # ---------------------------------------------------------------- faces
    def _existing_faces(self, folder):
        found = {}
        if not folder.is_dir():
            return found
        for path in folder.iterdir():
            if path.suffix.lower() not in ('.jpg', '.jpeg', '.png'):
                continue
            image = self.cv2.imread(str(path))
            row = self._single_face(image) if image is not None else None
            if row is not None:
                found.setdefault(path.stem.split('_')[0], []).append(self._feature(image, row))
        return found

    def _detect(self, frame):
        h, w = frame.shape[:2]
        self.detector.setInputSize((w, h))
        _, rows = self.detector.detect(frame)
        return [] if rows is None else [r for r in rows if r[2] >= 40 and r[3] >= 40]

    def _single_face(self, frame):
        rows = self._detect(frame)
        return max(rows, key=lambda r: r[2]*r[3]) if rows else None

    def _feature(self, frame, row):
        return self.recognizer.feature(self.recognizer.alignCrop(frame, row))

    def _similarity(self, a, b):
        return float(self.recognizer.match(a, b, self.cv2.FaceRecognizerSF_FR_COSINE))

    def _crop(self, frame, row, scale):
        h, w = frame.shape[:2]
        x, y, bw, bh = [float(v) for v in row[:4]]
        side = max(bw, bh) * scale
        cx, cy = x + bw/2, y + bh/2
        x1, y1 = int(max(0, cx - side/2)), int(max(0, cy - side/2))
        x2, y2 = int(min(w, cx + side/2)), int(min(h, cy + side/2))
        return frame[y1:y2, x1:x2]

    def observe(self, frame):
        """One frame -> (Observation, face row or None)."""
        from core.liveness import Observation, head_yaw, blink_score
        rows = self._detect(frame)
        if len(rows) != 1:
            return Observation(len(rows)), None
        row = rows[0]
        crop = self._crop(frame, row, 2.2)
        if crop.size == 0:
            return Observation(1), row
        side = min(crop.shape[:2])
        if side < 384:
            factor = 384.0 / side
            crop = self.cv2.resize(crop, (int(crop.shape[1]*factor), int(crop.shape[0]*factor)), interpolation=self.cv2.INTER_CUBIC)
        rgb = self.np.ascontiguousarray(self.cv2.cvtColor(crop, self.cv2.COLOR_BGR2RGB))
        result = self.landmarker.detect(self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=rgb))
        if not result.face_landmarks:
            return Observation(1), row
        if not result.facial_transformation_matrixes:
            return Observation(1), row
        turn = head_yaw(result.facial_transformation_matrixes[0])
        blend = {c.category_name: c.score for c in result.face_blendshapes[0]} if result.face_blendshapes else {}
        face = self._crop(frame, row, 1.0)
        gray = self.cv2.cvtColor(face, self.cv2.COLOR_BGR2GRAY) if face.size else None
        quality = None
        if row[2] < 110:
            quality = 'closer'
        elif gray is not None and gray.mean() < 60:
            quality = 'light'
        elif gray is not None and self.cv2.Laplacian(gray, self.cv2.CV_64F).var() < 15:
            quality = 'blur'
        return Observation(1, turn, blink_score(blend), quality), row

    # ---------------------------------------------------------------- live run
    def run(self, name, staging, status, cancelled):
        from core.camera_source import open_camera
        from core.liveness import LivenessSession, SAME_PERSON_MIN, DUPLICATE_MIN
        cv2 = self.cv2
        cap, _stream, description = open_camera()
        if not cap.isOpened():
            status('failed', error='Cannot open the camera. Stop the classroom camera and close other camera apps.')
            return 'failed'
        cv2.namedWindow(WINDOW, cv2.WINDOW_NORMAL)
        cv2.resizeWindow(WINDOW, 960, 720)
        try:
            cv2.setWindowProperty(WINDOW, cv2.WND_PROP_TOPMOST, 1)
        except Exception:
            pass
        session = LivenessSession(time.monotonic())
        features, samples, failures, last_status, outcome = {}, [], 0, 0.0, None
        try:
            while outcome is None:
                if cancelled():
                    outcome = 'cancelled'
                    break
                ok, frame = cap.read()
                if not ok or frame is None:
                    failures += 1
                    if failures > 50:
                        session.fail('The camera stopped sending pictures.')
                    time.sleep(.02)
                else:
                    failures = 0
                    obs, row = self.observe(frame)
                    for label in session.update(obs, time.monotonic()):
                        feature = self._feature(frame, row)
                        if label == 'front':
                            best = max(((self._similarity(feature, ref), who) for who, refs in self.existing.items() for ref in refs), default=(0.0, ''))
                            if best[0] >= DUPLICATE_MIN:
                                session.fail(f'This face is already enrolled as {best[1]}.')
                        elif 'front' in features and self._similarity(feature, features['front']) < SAME_PERSON_MIN:
                            session.fail('A different face appeared during the check. Please try again with one person in view.')
                        features[label] = feature
                        path = staging / f'{label}.jpg'
                        cv2.imwrite(str(path), self._crop(frame, row, 1.8), [cv2.IMWRITE_JPEG_QUALITY, 95])
                        samples.append(path.name)
                    self._draw(frame, row, name, session)
                    cv2.imshow(WINDOW, self._view)
                now = time.monotonic()
                if now - last_status > .2 or session.done or session.failed:
                    last_status = now
                    status('running', camera=description, **session.snapshot())
                if session.done:
                    outcome = 'success'
                elif session.failed:
                    outcome = 'failed'
                key = cv2.waitKey(1) & 0xFF
                if key in (27, ord('q')):
                    outcome = 'cancelled'
                try:
                    if cv2.getWindowProperty(WINDOW, cv2.WND_PROP_VISIBLE) < 1:
                        outcome = outcome or 'cancelled'
                except Exception:
                    pass
            final = session.snapshot()
            if outcome == 'success':
                status('success', **{**final, 'samples': samples})
            elif outcome == 'failed':
                status('failed', **{**final, 'error': session.error})
            else:
                status('cancelled', **{**final, 'error': 'Enrollment was cancelled.'})
            if outcome in ('success', 'failed') and getattr(self, '_view', None) is not None:
                self._banner(outcome == 'success', session.instruction)
                cv2.imshow(WINDOW, self._view)
                cv2.waitKey(1600)
        finally:
            cap.release()
            cv2.destroyAllWindows()
        return outcome

    # ---------------------------------------------------------------- drawing
    def _text(self, image, text, org, scale, color, thick=2):
        self.cv2.putText(image, text, org, self.cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, self.cv2.LINE_AA)

    def _draw(self, frame, row, name, session):
        cv2 = self.cv2
        view = cv2.flip(frame, 1)  # mirror like a selfie camera
        h, w = view.shape[:2]
        overlay = view.copy()
        cv2.rectangle(overlay, (0, 0), (w, 118), WHITE, -1)
        cv2.rectangle(overlay, (0, h - 46), (w, h), WHITE, -1)
        view = cv2.addWeighted(overlay, .88, view, .12, 0)
        center, axes = (w // 2, h // 2 + 30), (int(w * .17), int(h * .30))
        snap = session.snapshot()
        guide = GREEN if session.done else RED if session.failed else INDIGO
        cv2.ellipse(view, center, axes, 0, 0, 360, guide, 3, cv2.LINE_AA)
        if row is not None:
            x, y, bw, bh = [int(v) for v in row[:4]]
            cv2.rectangle(view, (w - x - bw, y), (w - x, y + bh), (230, 230, 230), 1, cv2.LINE_AA)
        self._text(view, f'LIVE ENROLLMENT  -  {name}', (24, 32), .62, INDIGO, 2)
        self._text(view, f"Step {snap['step']} of {snap['total']}", (w - 170, 32), .6, INK, 1)
        self._text(view, snap['instruction'], (24, 76), .9, INK, 2)
        if snap['hint']:
            self._text(view, snap['hint'], (24, 106), .6, AMBER, 2)
        for i, step in enumerate(snap['steps']):
            cx = 30 + i * 30
            done, current = step['done'], i == snap['step'] - 1 and not session.done
            cv2.circle(view, (cx, h - 23), 9, GREEN if done else INDIGO if current else (200, 200, 200), -1 if (done or current) else 2, cv2.LINE_AA)
        self._text(view, 'Esc = cancel', (w - 150, h - 16), .55, (120, 120, 120), 1)
        self._view = view

    def _banner(self, success, text):
        view, cv2 = self._view, self.cv2
        h, w = view.shape[:2]
        cv2.rectangle(view, (0, h // 2 - 50), (w, h // 2 + 50), GREEN if success else RED, -1)
        self._text(view, ('Verified!  ' if success else 'Not verified: ') + text[:60], (30, h // 2 + 12), .8, WHITE, 2)

    # ---------------------------------------------------------------- self-test
    def self_test(self, image_path):
        """Feed one still photo for longer than a step timeout: it must never pass."""
        from core.liveness import LivenessSession, STEP_TIMEOUT_S
        frame = self.cv2.imread(image_path)
        if frame is None:
            print(json.dumps({'error': 'image could not be read'}))
            return 2
        obs, row = self.observe(frame)
        session, now = LivenessSession(0.0), 0.0
        captured = []
        while now < STEP_TIMEOUT_S * 2.5 and not (session.done or session.failed):
            captured += session.update(obs, now)
            now += 1 / 15
        report = {'faces': obs.faces, 'turn': None if obs.turn is None else round(obs.turn, 3),
                  'blink': round(obs.blink, 3), 'quality': obs.quality, 'captured': captured,
                  'passed': session.done, 'error': session.error,
                  'steps_done': [s['key'] for s in session.steps if s['done']],
                  'existing_names_loaded': len(self.existing)}
        print(json.dumps(report))
        return 0 if not session.done else 3


if __name__ == '__main__':
    sys.exit(main())
