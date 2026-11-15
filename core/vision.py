"""
EduLink vision engine (rewritten).

What changed vs. the old version
--------------------------------
* Eye open/closed now comes from MediaPipe Face Landmarker *blendshapes*
  (eyeBlinkLeft / eyeBlinkRight), not Laplacian texture variance. Texture
  variance changes with lighting, glasses and distance, which is why your
  eyes-open / eyes-closed detection kept failing.
* Head pose (yaw / pitch) comes from MediaPipe's facial transformation matrix
  -> "looking away" detection. Press 'c' while the student looks at the board
  to calibrate the baseline.
* Laughing / smiling come from mouthSmile + jawOpen blendshapes. The FER+
  "Mood" classifier was removed: it was trained on posed low-res faces and
  gave unreliable labels.
* Every person gets a Track, so timers are per student (before, all unknown
  people shared one timer) and each person is only matched to objects near them.
* Phone detection: removed the "wide box -> bottle" hack (it turned real
  phones held sideways into bottles). Replaced with temporal smoothing
  plus a proximity check.
* YOLO runs every few frames (it was running every frame and made the video
  stutter), and the JSON state file is written atomically, so the voice
  thread never reads a half-written file. An empty state is written when
  nobody is visible (before, stale data stayed forever).

State file format is unchanged: {"StudentName": {...}} so voice.py keeps working.
"""

import json
import math
import os
import threading
import time
import urllib.request
from collections import deque

import cv2
import numpy as np

try:
    import mediapipe as mp
    from mediapipe.tasks import python as mp_python
    from mediapipe.tasks.python import vision as mp_vision
except ImportError as e:  # pragma: no cover
    raise SystemExit(
        "mediapipe is not installed. Run: pip install mediapipe\n"
        "If that fails on Python 3.13, create a Python 3.11 or 3.12 virtual environment."
    ) from e

from ultralytics import YOLO

# ----------------------------------------------------------------- settings
LANDMARKER_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
LANDMARKER_PATH = "models/face_landmarker.task"

BLINK_CLOSE = 0.40        # blink score above this -> eyes closed
BLINK_OPEN = 0.28         # below this -> eyes open again (hysteresis)
SLEEP_SECONDS = 1.5       # continuous closure needed (normal blink < 0.4 s)
PERCLOS_WINDOW = 10.0     # seconds
PERCLOS_LIMIT = 0.50      # >50% closed in the window -> drowsy

YAW_AWAY_DEG = 30.0       # head turned this far from baseline
PITCH_AWAY_DEG = 25.0
AWAY_SECONDS = 3.0

SMILE_ON = 0.45
LAUGH_JAW = 0.25
LAUGH_SECONDS = 0.6

# ---- Auto-zoom: find EVERY face in the full picture first, then crop and enlarge each face
# before reading the eyes. Far-away faces are analysed as if the camera had zoomed in.
MAX_FACES = 8             # how many faces to analyse per frame (more faces = slower)
MIN_FACE_PX = 20          # faces narrower than this (pixels) are ignored completely
CLEAR_FACE_PX = 50        # narrower than this: shown as "Face unclear", eyes are NOT judged
CROP_SCALE = 2.2          # the crop is this many times the face size
CROP_MIN_SIDE = 384       # small crops are enlarged to at least this many pixels
GAZE_AWAY = 0.55          # eyes looking this far sideways (0-1) count as looking away
OBJECT_IMGSZ = 640        # picture size for object detection (bigger = finds small things)

YOLO_EVERY_N_FRAMES = 5
RECOG_EVERY_N_FRAMES = 10
RECOG_THRESHOLD = 0.38
STATE_WRITE_INTERVAL = 0.5

# COCO class ids -> short names
YOLO_CLASSES = {67: "phone", 73: "book", 63: "laptop", 39: "bottle",
                41: "cup", 64: "mouse", 66: "keyboard"}
YOLO_MIN_CONF = {"phone": 0.45}   # others use 0.35
YOLO_DEFAULT_CONF = 0.35

# ---- Open-vocabulary object detection (YOLO-World): type any names, no training.
# "world" = YOLO-World (list below), "coco" = fixed 80 classes (old behaviour).
# If YOLO-World cannot load, the program prints why and falls back to "coco".
OBJECT_MODE = "world"
WORLD_MODEL = "yolov8s-worldv2.pt"      # downloads automatically the first time
WORLD_MIN_CONF = {"phone": 0.50}        # per label; others use WORLD_DEFAULT_CONF
WORLD_DEFAULT_CONF = 0.30
# (name the detector searches for, label the rest of the code uses). Edit freely.
# Shorter lists are faster and make fewer mistakes: keep only what you care about.
WORLD_PROMPTS = [
    ("cell phone", "phone"), ("smartphone", "phone"),
    ("book", "book"), ("notebook", "book"),
    ("laptop", "laptop"), ("computer keyboard", "keyboard"), ("computer mouse", "mouse"),
    ("water bottle", "bottle"), ("cup", "cup"),
    ("earbuds", "earbuds"), ("earbuds charging case", "earbuds"), ("airpods case", "earbuds"),
    ("headphones", "headphones"),
    ("calculator", "calculator"), ("pen", "pen"),
]
# Things that look like phones. They are detected only to REJECT false phones:
# a "phone" box that overlaps one of these (with similar confidence) is dropped.
DISTRACTOR_PROMPTS = ["sunglasses", "eyeglasses", "glasses case", "wallet", "remote control",
                      "power bank", "white plastic box", "eraser", "usb flash drive"]
DISTRACTOR_OVERLAP = 0.4


# ----------------------------------------------------------------- helpers
def _ensure_landmarker_model():
    if os.path.exists(LANDMARKER_PATH):
        return
    os.makedirs(os.path.dirname(LANDMARKER_PATH), exist_ok=True)
    print("Downloading face_landmarker.task (one time, ~4 MB)...")
    urllib.request.urlretrieve(LANDMARKER_URL, LANDMARKER_PATH)


def head_pose(matrix):
    """Return (yaw, pitch) in degrees from MediaPipe's 4x4 transform.

    abs() on R[2,2] avoids +-180 flips caused by axis conventions. Signs can
    differ between setups, which is why the code only uses deviation from a
    baseline and compares magnitudes.
    """
    R = np.array(matrix, dtype=float)[:3, :3]
    norms = np.linalg.norm(R, axis=0)
    norms[norms == 0] = 1.0
    R = R / norms
    sy = math.hypot(R[0, 0], R[1, 0])
    yaw = math.degrees(math.atan2(-R[2, 0], sy))
    pitch = math.degrees(math.atan2(R[2, 1], abs(R[2, 2])))
    return yaw, pitch


MAX_FRAME_WIDTH = 1920     # keep full detail: far faces need every pixel
DISPLAY_WIDTH = 1280       # the window is shrunk to this width so it fits the screen


class _LatestFrame:
    """Reads a network stream in a background thread and keeps only the newest frame.
    Without this, OpenCV queues old frames and the picture lags several seconds behind."""

    def __init__(self, cap):
        self.cap = cap
        self.frame = None
        self.alive = True
        self.running = True
        self.lock = threading.Lock()
        threading.Thread(target=self._loop, daemon=True).start()

    def _loop(self):
        fails = 0
        while self.running:
            ok, f = self.cap.read()
            if not ok:
                fails += 1
                if fails > 100:
                    self.alive = False
                    return
                time.sleep(0.05)
                continue
            fails = 0
            with self.lock:
                self.frame = f

    def read(self):
        for _ in range(300):                                  # wait up to ~6 s for a new frame
            with self.lock:
                f, self.frame = self.frame, None
            if f is not None:
                return True, f
            if not self.alive:
                break
            time.sleep(0.02)
        return False, None

    def stop(self):
        self.running = False


class Track:
    _next_id = 1

    def __init__(self, center, size, now):
        self.id = Track._next_id
        Track._next_id += 1
        self.center = center
        self.size = size
        self.last_seen = now
        self.name = None
        self.eyes_closed = False
        self.closed_since = None
        self.closed_hist = deque()   # (time, closed_bool)
        self.away_since = None
        self.laugh_since = None


# ----------------------------------------------------------------- engine
class VisionEngine:
    def __init__(self, data_file="data/classroom_state.json", allowed_names=None):
        self.data_file = data_file
        self.running = True
        self.latest = {}
        os.makedirs(os.path.dirname(data_file) or ".", exist_ok=True)

        # 1. Face landmarks, blendshapes and head pose (MediaPipe)
        _ensure_landmarker_model()
        opts = mp_vision.FaceLandmarkerOptions(
            base_options=mp_python.BaseOptions(model_asset_path=LANDMARKER_PATH),
            running_mode=mp_vision.RunningMode.IMAGE,       # one enlarged face crop at a time
            num_faces=1,
            output_face_blendshapes=True,
            output_facial_transformation_matrixes=True,
            min_face_detection_confidence=0.5,
        )
        self.landmarker = mp_vision.FaceLandmarker.create_from_options(opts)

        # 2. Face finder (YuNet, also used for names). Runs on the FULL picture every frame.
        self.detector = cv2.FaceDetectorYN.create(
            "models/yunet.onnx", "", (640, 480), 0.6, 0.3, 5000)
        self.recognizer = cv2.FaceRecognizerSF.create("models/face_recognizer.onnx", "")
        self.database = self._load_face_database("faces", allowed_names)

        # 3. Objects (YOLO). The nano model is much faster on CPU.
        self.obj_mode = "coco"
        self.prompt_to_label = dict(WORLD_PROMPTS)
        if OBJECT_MODE == "world":
            try:
                world_path = os.path.join("models", WORLD_MODEL)
                self.yolo = YOLO(world_path if os.path.exists(world_path) else WORLD_MODEL)
                self.yolo.set_classes([p for p, _ in WORLD_PROMPTS] + DISTRACTOR_PROMPTS)
                self.obj_mode = "world"
                print("Object detector: YOLO-World (open vocabulary)")
            except Exception as e:
                print("YOLO-World could not load -> using standard YOLO instead.")
                print("   Reason:", type(e).__name__, e)
        if self.obj_mode == "coco":
            yolo_path = "models/yolov8s.pt" if os.path.exists("models/yolov8s.pt") else "yolov8n.pt"
            self.yolo = YOLO(yolo_path)
            print("Object detector: standard YOLO (80 fixed classes)")
        self.labels = sorted(set(YOLO_CLASSES.values()) | {l for _, l in WORLD_PROMPTS})
        self.obj_hist = {n: deque(maxlen=5) for n in self.labels}
        self.obj_boxes = {n: [] for n in self.labels}

        self.tracks = []
        self.base_yaw = 0.0
        self.base_pitch = 0.0
        self._latest_pose = {}

    # ------------------------------------------------------ face database
    def _load_face_database(self, faces_dir, allowed_names=None):
        db = {}
        if not os.path.isdir(faces_dir):
            return db
        for f in os.listdir(faces_dir):
            if not f.lower().endswith((".jpg", ".png", ".jpeg")):
                continue
            name = os.path.splitext(f)[0].split("_")[0]
            if allowed_names is not None and name not in allowed_names:
                continue
            img = cv2.imread(os.path.join(faces_dir, f))
            if img is None:
                continue
            self.detector.setInputSize((img.shape[1], img.shape[0]))
            _, faces = self.detector.detect(img)
            if faces is not None and len(faces) > 0:
                feat = self.recognizer.feature(self.recognizer.alignCrop(img, faces[0]))
                db.setdefault(name, []).append(feat)
        print("Loaded student database:", list(db.keys()))
        return db

    def _match_face(self, feat):
        best_name, best = None, 0.0
        for name, refs in self.database.items():
            s = max(self.recognizer.match(feat, r, cv2.FaceRecognizerSF_FR_COSINE) for r in refs)
            if s > best:
                best, best_name = s, name
        return best_name if best >= RECOG_THRESHOLD else None

    # ------------------------------------------------------ face finding + auto-zoom
    @staticmethod
    def _crop_face(frame, x, y, bw, bh):
        """Cut a square-ish window around the face and enlarge it if it is small ('digital zoom')."""
        H, W = frame.shape[:2]
        cx, cy = x + bw / 2.0, y + bh / 2.0
        side = max(bw, bh) * CROP_SCALE
        x1, y1 = int(max(0, cx - side / 2)), int(max(0, cy - side / 2))
        x2, y2 = int(min(W, cx + side / 2)), int(min(H, cy + side / 2))
        crop = frame[y1:y2, x1:x2]
        if crop.size == 0:
            return None
        ch, cw = crop.shape[:2]
        m = min(ch, cw)
        if m < CROP_MIN_SIDE:
            s = CROP_MIN_SIDE / float(m)
            crop = cv2.resize(crop, (int(cw * s), int(ch * s)), interpolation=cv2.INTER_CUBIC)
        return crop

    def _analyse_crop(self, crop):
        """Run the face-landmark model on one enlarged face. Returns (found, blend, yaw, pitch)."""
        rgb = np.ascontiguousarray(cv2.cvtColor(crop, cv2.COLOR_BGR2RGB))
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
        res = self.landmarker.detect(image)
        if not res.face_landmarks:
            return False, {}, 0.0, 0.0
        blend = {}
        if res.face_blendshapes:
            blend = {c.category_name: c.score for c in res.face_blendshapes[0]}
        yaw = pitch = 0.0
        if res.facial_transformation_matrixes:
            yaw, pitch = head_pose(res.facial_transformation_matrixes[0])
        return True, blend, yaw, pitch

    def _detect_faces(self, frame):
        H, W = frame.shape[:2]
        self.detector.setInputSize((W, H))
        _, rows = self.detector.detect(frame)              # 1) find every face in the whole picture
        faces = []
        if rows is None:
            return faces
        for row in rows[:MAX_FACES]:
            x, y, bw, bh = [float(v) for v in row[:4]]
            if bw < MIN_FACE_PX or bh < MIN_FACE_PX:
                continue
            x1, y1 = max(0, int(x)), max(0, int(y))
            x2, y2 = min(W, int(x + bw)), min(H, int(y + bh))
            face = {"bbox": (x1, y1, x2, y2), "px": int(bw), "yrow": row,
                    "blend": {}, "yaw": 0.0, "pitch": 0.0, "valid": False}
            if bw >= CLEAR_FACE_PX:                        # 2) big enough: zoom in and read the face
                crop = self._crop_face(frame, x, y, bw, bh)
                if crop is None:
                    continue
                try:
                    found, blend, yaw, pitch = self._analyse_crop(crop)
                except Exception as e:
                    if not getattr(self, "_lm_err_shown", False):
                        print("Face analysis error (skipping this face):", type(e).__name__, e)
                        self._lm_err_shown = True
                    continue
                if not found:                              # probably not a real face
                    continue
                face.update(blend=blend, yaw=yaw, pitch=pitch, valid=True)
            faces.append(face)                             # too-small faces stay as "unclear"
        return faces

    # ------------------------------------------------------ tracking
    def _update_tracks(self, faces, now):
        used = set()
        pairs = []
        for f in faces:
            x1, y1, x2, y2 = f["bbox"]
            c = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
            size = max(x2 - x1, y2 - y1)
            best, best_d = None, 1e9
            for t in self.tracks:
                if t.id in used:
                    continue
                d = math.hypot(c[0] - t.center[0], c[1] - t.center[1])
                if d < best_d and d < 0.8 * max(size, t.size):
                    best, best_d = t, d
            if best is None:
                best = Track(c, size, now)
                self.tracks.append(best)
            best.center, best.size, best.last_seen = c, size, now
            used.add(best.id)
            pairs.append((best, f))
        self.tracks = [t for t in self.tracks if now - t.last_seen < 3.0]
        return pairs

    def _recognize(self, frame, pairs):
        """Names come from the same face rows that were found this frame."""
        if not self.database:
            return
        for tr, f in pairs:
            if f.get("px", 0) < 40:                        # too small to recognise reliably
                continue
            try:
                feat = self.recognizer.feature(self.recognizer.alignCrop(frame, f["yrow"]))
            except Exception:
                continue
            name = self._match_face(feat)
            tr.name = name  # A failed match must clear a previous track identity.
        # A frame cannot confidently assign one enrolled identity to two people.
        counts = {}
        for tr, _ in pairs:
            if tr.name:
                counts[tr.name] = counts.get(tr.name, 0) + 1
        for tr, _ in pairs:
            if tr.name and counts[tr.name] > 1:
                tr.name = None

    # ------------------------------------------------------ objects
    @staticmethod
    def _iou(a, b):
        ix1, iy1 = max(a[0], b[0]), max(a[1], b[1])
        ix2, iy2 = min(a[2], b[2]), min(a[3], b[3])
        inter = max(0, ix2 - ix1) * max(0, iy2 - iy1)
        union = (a[2] - a[0]) * (a[3] - a[1]) + (b[2] - b[0]) * (b[3] - b[1]) - inter
        return inter / union if union > 0 else 0.0

    def _update_objects(self, frame):
        found = {n: [] for n in self.labels}
        if self.obj_mode == "world":
            res = self.yolo.predict(frame, conf=0.2, imgsz=OBJECT_IMGSZ, verbose=False)
            cands, distractors = [], []
            if res and len(res[0].boxes) > 0:
                names = res[0].names
                for b in res[0].boxes:
                    prompt = names[int(b.cls[0])]
                    conf = float(b.conf[0])
                    box = tuple(b.xyxy[0].cpu().numpy().astype(int))
                    label = self.prompt_to_label.get(prompt)
                    if label is None:                       # a distractor prompt
                        distractors.append((box, conf))
                    elif conf >= WORLD_MIN_CONF.get(label, WORLD_DEFAULT_CONF):
                        cands.append((label, box, conf))
            # a phone box is also rejected when ANY other object (earbuds, calculator, ...)
            # sits on the same spot with similar confidence: the model was unsure which it is
            competitors = distractors + [(b, c) for l, b, c in cands if l != "phone"]
            for label, box, conf in cands:
                if label == "phone" and any(
                        self._iou(box, d) > DISTRACTOR_OVERLAP and dc >= conf - 0.10
                        for d, dc in competitors):
                    continue                                # looks like another object
                found[label].append(box)
        else:
            res = self.yolo.predict(frame, conf=YOLO_DEFAULT_CONF, imgsz=OBJECT_IMGSZ,
                                    classes=list(YOLO_CLASSES.keys()), verbose=False)
            if res and len(res[0].boxes) > 0:
                for b in res[0].boxes:
                    label = YOLO_CLASSES.get(int(b.cls[0]))
                    conf = float(b.conf[0])
                    if label is None or conf < YOLO_MIN_CONF.get(label, YOLO_DEFAULT_CONF):
                        continue
                    found[label].append(tuple(b.xyxy[0].cpu().numpy().astype(int)))
        for label, boxes in found.items():
            self.obj_hist[label].append(len(boxes) > 0)
            if boxes:
                self.obj_boxes[label] = boxes

    def _items_near(self, bbox):
        x1, y1, x2, y2 = bbox
        fc = ((x1 + x2) / 2.0, (y1 + y2) / 2.0)
        reach = 2.5 * max(x2 - x1, y2 - y1)
        items = []
        for label, hist in self.obj_hist.items():
            need = 3 if label == "phone" else 2
            if sum(hist) < need:
                continue
            for (ox1, oy1, ox2, oy2) in self.obj_boxes[label]:
                oc = ((ox1 + ox2) / 2.0, (oy1 + oy2) / 2.0)
                if math.hypot(oc[0] - fc[0], oc[1] - fc[1]) <= reach:
                    items.append(label)
                    break
        return items

    # ------------------------------------------------------ per-student logic
    def _analyze(self, tr, f, now):
        if not f.get("valid", True):
            # Face too small to read the eyes: say so honestly instead of guessing "attentive".
            tr.eyes_closed, tr.closed_since = False, None
            tr.away_since = tr.laugh_since = None
            return {
                "activity": "Face unclear (too far)", "expression": "Unknown", "items": [],
                "is_sleepy": False, "is_distracted": False, "eyes_closed": False,
                "debug": {"blink": 0.0, "yaw": 0.0, "pitch": 0.0, "perclos": 0.0, "L": 0.0, "R": 0.0,
                          "gaze": 0.0, "px": f.get("px", 0), "eyes": "?", "closed_for": 0.0},
            }, (150, 150, 150)
        b = f["blend"]
        blink = (b.get("eyeBlinkLeft", 0.0) + b.get("eyeBlinkRight", 0.0)) / 2.0
        look_down = (b.get("eyeLookDownLeft", 0.0) + b.get("eyeLookDownRight", 0.0)) / 2.0
        blink_eff = max(0.0, blink - 0.2 * look_down)   # looking down lowers lids a little

        if tr.eyes_closed:
            if blink_eff < BLINK_OPEN:
                tr.eyes_closed = False
        elif blink_eff > BLINK_CLOSE:
            tr.eyes_closed = True

        if tr.eyes_closed:
            if tr.closed_since is None:
                tr.closed_since = now
        else:
            tr.closed_since = None

        tr.closed_hist.append((now, tr.eyes_closed))
        while tr.closed_hist and now - tr.closed_hist[0][0] > PERCLOS_WINDOW:
            tr.closed_hist.popleft()
        perclos = 0.0
        if len(tr.closed_hist) >= 60:
            perclos = sum(1 for _, c in tr.closed_hist if c) / len(tr.closed_hist)

        is_sleepy = (tr.closed_since is not None and now - tr.closed_since >= SLEEP_SECONDS) \
            or perclos >= PERCLOS_LIMIT

        # head direction relative to calibrated baseline
        dyaw = f["yaw"] - self.base_yaw
        dpitch = f["pitch"] - self.base_pitch
        yaw_away = abs(dyaw) > YAW_AWAY_DEG
        pitch_away = abs(dpitch) > PITCH_AWAY_DEG
        # eye direction from the eyes themselves (works even when the head faces forward):
        # + = eyes toward the person's right, - = toward their left. Only the size matters here.
        gaze_h = ((b.get("eyeLookInLeft", 0.0) + b.get("eyeLookOutRight", 0.0))
                  - (b.get("eyeLookOutLeft", 0.0) + b.get("eyeLookInRight", 0.0))) / 2.0
        gaze_side = abs(gaze_h) > GAZE_AWAY and not tr.eyes_closed
        if yaw_away or pitch_away or gaze_side:
            if tr.away_since is None:
                tr.away_since = now
        else:
            tr.away_since = None
        looking_away = tr.away_since is not None and now - tr.away_since >= AWAY_SECONDS

        # expression
        smile = (b.get("mouthSmileLeft", 0.0) + b.get("mouthSmileRight", 0.0)) / 2.0
        jaw = b.get("jawOpen", 0.0)
        if smile > SMILE_ON and jaw > LAUGH_JAW:
            if tr.laugh_since is None:
                tr.laugh_since = now
        else:
            tr.laugh_since = None
        laughing = tr.laugh_since is not None and now - tr.laugh_since >= LAUGH_SECONDS
        smiling = smile > SMILE_ON

        items = self._items_near(f["bbox"])
        studying_item = any(i in items for i in ("book", "laptop", "keyboard", "mouse"))

        if is_sleepy:
            activity, color = "Sleepy", (0, 0, 255)
        elif tr.eyes_closed:
            # visible immediately, before the sleepy timer finishes
            activity, color = "Eyes Closed", (0, 165, 255)
        elif "phone" in items:
            activity, color = "Using Phone (Distracted)", (0, 0, 255)
        elif laughing:
            activity, color = "Laughing", (0, 165, 255)
        elif looking_away and not (studying_item and not yaw_away):
            activity, color = "Looking Away (Distracted)", (0, 165, 255)
        elif "book" in items and pitch_away:
            activity, color = "Reading / Writing", (0, 255, 0)
        elif any(i in items for i in ("laptop", "keyboard", "mouse")):
            activity, color = "Working on Computer", (0, 255, 0)
        else:
            activity, color = "Attentive", (0, 255, 0)

        expression = "Laughing" if laughing else "Smiling" if smiling else "Neutral"
        return {
            "activity": activity,
            "expression": expression,
            "items": items,
            "is_sleepy": bool(is_sleepy),
            "is_distracted": activity in ("Using Phone (Distracted)", "Looking Away (Distracted)"),
            "eyes_closed": bool(tr.eyes_closed),
            "debug": {"blink": round(blink_eff, 2), "yaw": round(dyaw, 1),
                      "pitch": round(dpitch, 1), "perclos": round(perclos, 2),
                      "L": round(b.get("eyeBlinkLeft", 0.0), 2),
                      "R": round(b.get("eyeBlinkRight", 0.0), 2),
                      "gaze": round(gaze_h, 2), "px": f.get("px", 0),
                      "eyes": "CLOSED" if tr.eyes_closed else "open",
                      "closed_for": round(now - tr.closed_since, 1) if tr.closed_since else 0.0},
        }, color

    # ------------------------------------------------------ state output
    def _write_state(self, snapshot):
        self.latest = snapshot
        tmp = self.data_file + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(snapshot, fh, indent=2)
            os.replace(tmp, self.data_file)      # atomic: readers never see half a file
        except OSError as e:
            print("State write failed:", e)

    # ------------------------------------------------------ camera source
    @staticmethod
    def _open_camera():
        """EDULINK_CAMERA in .env picks the camera:
             0, 1, 2 ...            a camera index (laptop webcam, or a phone app that installs a PC webcam driver)
             http://IP:PORT/video   a phone IP-camera app (MJPEG over Wi-Fi)
             rtsp://IP:PORT/...     a phone IP-camera app (RTSP over Wi-Fi)
        Returns (cap, is_network_stream, description)."""
        src = os.getenv("EDULINK_CAMERA", "0").strip()
        if src.isdigit():
            idx = int(src)
            # Windows has two camera systems; virtual cameras (DroidCam, OBS, ...) sometimes only
            # show up in one of them, so try each until a real picture arrives.
            backends = [("DirectShow", cv2.CAP_DSHOW), ("MediaFoundation", cv2.CAP_MSMF),
                        ("default", cv2.CAP_ANY)] if os.name == "nt" else [("default", cv2.CAP_ANY)]
            for bname, be in backends:
                cap = cv2.VideoCapture(idx, be)
                if cap.isOpened():
                    ok = False
                    for _ in range(10):
                        ok, _frame = cap.read()
                        if ok and _frame is not None and _frame.size > 0:
                            break
                    if ok:
                        return cap, False, f"camera index {idx} ({bname})"
                cap.release()
            return cv2.VideoCapture(idx), False, f"camera index {idx} (no picture from any backend)"
        if "://" in src:
            cap = cv2.VideoCapture(src)
            try:
                cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            except Exception:
                pass
            return cap, True, "network stream " + src.split("@")[-1]
        return cv2.VideoCapture(0), False, "camera index 0 (EDULINK_CAMERA value not understood)"

    # ------------------------------------------------------ main loop
    def run(self, close_models=True):
        cap, is_stream, desc = self._open_camera()
        if not cap.isOpened():
            print(f"Could not open {desc}.")
            print("  - Close other apps that use the camera.")
            print("  - Run:  python list_cameras.py   to see which camera numbers work.")
            print("  - For a phone over Wi-Fi: phone and laptop must be on the same network,")
            print("    and the URL in .env (EDULINK_CAMERA=...) must open in your browser first.")
            return False
        print("Camera opened:", desc)
        if not is_stream:
            cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280 if os.getenv("EDULINK_CAMERA", "0").strip() != "0" else 640)
            cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720 if os.getenv("EDULINK_CAMERA", "0").strip() != "0" else 480)
        grabber = _LatestFrame(cap) if is_stream else None   # network streams: always use the newest frame

        frame_i = 0
        last_write = 0.0
        while self.running:
            ok, frame = grabber.read() if grabber else cap.read()
            if not ok:
                print("No more frames from the camera (stream stopped or camera unplugged).")
                break
            if frame.shape[1] > MAX_FRAME_WIDTH:                # phone cameras are big: shrink for speed
                scale = MAX_FRAME_WIDTH / frame.shape[1]
                frame = cv2.resize(frame, (MAX_FRAME_WIDTH, int(frame.shape[0] * scale)))
            frame_i += 1
            now = time.time()

            if frame_i % YOLO_EVERY_N_FRAMES == 0:
                try:
                    self._update_objects(frame)
                except Exception as e:      # never let object detection stop the camera loop
                    if not getattr(self, "_obj_err_shown", False):
                        print("Object detection error (continuing without it):", type(e).__name__, e)
                        self._obj_err_shown = True

            faces = self._detect_faces(frame)
            pairs = self._update_tracks(faces, now)
            if frame_i % RECOG_EVERY_N_FRAMES == 0:
                self._recognize(frame, pairs)

            snapshot = {}
            hud = None
            for tr, f in pairs:
                info, color = self._analyze(tr, f, now)
                label = tr.name or f"Student{tr.id}"
                key = label if label not in snapshot else f"{label}_{tr.id}"
                info["timestamp"] = now
                snapshot[key] = info
                if f.get("valid", True):
                    self._latest_pose[tr.id] = (f["yaw"], f["pitch"])

                x1, y1, x2, y2 = f["bbox"]
                cv2.rectangle(frame, (x1, y1), (x2, y2), color, 2)
                cv2.putText(frame, f"{label}: {info['activity']}", (x1, max(20, y1 - 8)),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, color, 2)
                if hud is None:
                    hud = (key, info, color)

            # draw detected objects
            for label, hist in self.obj_hist.items():
                need = 3 if label == "phone" else 2
                if sum(hist) >= need:
                    for (ox1, oy1, ox2, oy2) in self.obj_boxes[label]:
                        col = (0, 0, 255) if label == "phone" else (0, 215, 255)
                        cv2.rectangle(frame, (ox1, oy1), (ox2, oy2), col, 1)
                        cv2.putText(frame, label, (ox1, oy1 - 4),
                                    cv2.FONT_HERSHEY_SIMPLEX, 0.45, col, 1)

            if hud:
                key, info, color = hud
                d = info["debug"]
                lines = [
                    (f"Student: {key}", (0, 255, 0)),
                    (f"Activity: {info['activity']}", color),
                    (f"Expression: {info['expression']}", (255, 255, 0)),
                    (f"Desk: {', '.join(info['items']) or 'None'}", (0, 215, 255)),
                    (f"Eyes: {d['eyes']} ({d['closed_for']}s)  blink L {d['L']} R {d['R']}",
                     (0, 0, 255) if d['eyes'] == "CLOSED" else (200, 200, 200)),
                    (f"yaw {d['yaw']}  pitch {d['pitch']}  gaze {d['gaze']}  face {d['px']}px",
                     (200, 200, 200)),
                ]
                for i, (txt, col) in enumerate(lines):
                    cv2.putText(frame, txt, (15, 30 + 30 * i), cv2.FONT_HERSHEY_SIMPLEX,
                                0.6 if i < 4 else 0.5, col, 2 if i < 4 else 1)
            else:
                cv2.putText(frame, "No face detected", (15, 30),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 0, 255), 2)
            cv2.putText(frame, "q = quit   c = calibrate (look at the board)", (15, frame.shape[0] - 12),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.45, (255, 255, 255), 1)

            if now - last_write >= STATE_WRITE_INTERVAL:
                self._write_state(snapshot)       # writes {} when nobody is visible
                last_write = now

            shown = frame
            if frame.shape[1] > DISPLAY_WIDTH:                   # only the picture on screen is shrunk
                k = DISPLAY_WIDTH / frame.shape[1]
                shown = cv2.resize(frame, (DISPLAY_WIDTH, int(frame.shape[0] * k)))
            cv2.imshow("EduLink Integrated Perception", shown)
            key_press = cv2.waitKey(1) & 0xFF
            if key_press == ord("q"):
                self.running = False
            elif key_press == ord("c") and self._latest_pose:
                yaws = [p[0] for p in self._latest_pose.values()]
                pitches = [p[1] for p in self._latest_pose.values()]
                self.base_yaw = float(np.mean(yaws))
                self.base_pitch = float(np.mean(pitches))
                print(f"Calibrated: yaw={self.base_yaw:.1f} pitch={self.base_pitch:.1f}")

        if grabber:
            grabber.stop()
        cap.release()
        cv2.destroyAllWindows()
        if close_models:
            self.landmarker.close()
        return frame_i > 0
