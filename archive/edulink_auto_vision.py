import json
import os
from collections import Counter, deque
import cv2
import numpy as np
from ultralytics import YOLO

# ==============================================================================
# 1. LOAD LOCAL VISION MODEL (YOLOv8s - Pre-trained on mouse, phone, laptop, etc.)
# ==============================================================================
print("🚀 Loading Local Vision Model (YOLOv8s)...")
# YOLOv8s has 80 built-in classes and requires NO external 'clip' library
model = YOLO("yolov8s.pt")

# Items relevant to classroom desk monitoring
RELEVANT_OBJECTS = {
    "cell phone",
    "mouse",
    "laptop",
    "keyboard",
    "book",
    "bottle",
    "cup",
}

# ==============================================================================
# 2. LOCAL FACE DETECTION & RECOGNITION (YuNet + SFace)
# ==============================================================================
detector = cv2.FaceDetectorYN.create(
    model="yunet.onnx",
    config="",
    input_size=(640, 480),
    score_threshold=0.75,
    nms_threshold=0.3,
    top_k=5000,
)
recognizer = cv2.FaceRecognizerSF.create(model="face_recognizer.onnx", config="")

# Load registered faces from 'faces/' directory
FACES_DIR = "faces"
database = {}

if os.path.exists(FACES_DIR):
  for file in os.listdir(FACES_DIR):
    if file.lower().endswith((".jpg", ".png", ".jpeg")):
      name = os.path.splitext(file)[0].split("_")[0]
      img = cv2.imread(os.path.join(FACES_DIR, file))
      if img is not None:
        h, w, _ = img.shape
        detector.setInputSize((w, h))
        _, faces = detector.detect(img)
        if faces is not None:
          aligned = recognizer.alignCrop(img, faces[0])
          feat = recognizer.feature(aligned)
          if name not in database:
            database[name] = []
          database[name].append(feat)

print(f"✅ Loaded student database for: {list(database.keys())}")


def match_face(face_feat):
  if not database:
    return "Unknown"
  best_name, best_score = "Unknown", 0.0
  for name, refs in database.items():
    scores = [
        recognizer.match(face_feat, r, cv2.FaceRecognizerSF_FR_COSINE)
        for r in refs
    ]
    max_score = max(scores, default=0.0)
    if max_score > best_score:
      best_score, best_name = max_score, name
  return best_name if best_score >= 0.38 else "Unknown"


# ==============================================================================
# 3. LIVE AUTOMATIC DETECTION PIPELINE
# ==============================================================================
cap = cv2.VideoCapture(0)
STATE_FILE = "classroom_state.json"

# Buffer to eliminate name flickering across frames
name_buffer = deque(maxlen=10)

print("\n🚀 EduLink Automatic Real-Time Vision Active.")
print("👉 No key pressing needed. 100% local, unlimited detection.")
print("👉 Press 'q' to quit.\n")

while True:
  ret, frame = cap.read()
  if not ret:
    break

  h, w, _ = frame.shape
  detector.setInputSize((w, h))

  # A. Automatic Local Object Detection (conf=0.20 catches small mice and peripherals)
  results = model.predict(frame, conf=0.20, verbose=False)
  detected_items = []

  if results and len(results[0].boxes) > 0:
    for box in results[0].boxes:
      cls_id = int(box.cls[0].cpu().numpy())
      label = model.names[cls_id]
      conf_val = float(box.conf[0].cpu().numpy())
      coords = box.xyxy[0].cpu().numpy().astype(int)

      if label in RELEVANT_OBJECTS:
        detected_items.append(label)

        # Draw bounding box for detected item
        cv2.rectangle(
            frame,
            (coords[0], coords[1]),
            (coords[2], coords[3]),
            (0, 215, 255),
            2,
        )
        cv2.putText(
            frame,
            f"{label} {int(conf_val * 100)}%",
            (coords[0], coords[1] - 5),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.55,
            (0, 215, 255),
            2,
        )

  # B. Fast Face Identification
  _, faces = detector.detect(frame)
  current_name = "Unknown"
  face_box = None

  if faces is not None and len(faces) > 0:
    face = faces[0]
    face_box = face[0:4].astype(int)
    aligned = recognizer.alignCrop(frame, face)
    current_name = match_face(recognizer.feature(aligned))

  name_buffer.append(current_name)
  stable_name = Counter(name_buffer).most_common(1)[0][0]

  # C. Activity Classification Logic
  if "cell phone" in detected_items:
    activity = "Using Phone (Distracted)"
    color = (0, 0, 255)  # Red
  elif (
      "mouse" in detected_items
      or "laptop" in detected_items
      or "keyboard" in detected_items
  ):
    activity = "Working on Computer"
    color = (0, 255, 0)  # Green
  elif "book" in detected_items:
    activity = "Reading / Studying"
    color = (0, 255, 0)  # Green
  else:
    activity = "Attentive"
    color = (0, 255, 0)  # Green

  # D. Draw Student Face Box
  if face_box is not None:
    fx, fy, fw, fh = face_box
    cv2.rectangle(frame, (fx, fy), (fx + fw, fy + fh), color, 2)
    cv2.putText(
        frame,
        stable_name,
        (fx, max(25, fy - 10)),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.75,
        color,
        2,
    )

  # E. HUD Display
  items_str = ", ".join(sorted(set(detected_items))) if detected_items else "None"
  cv2.putText(
      frame,
      f"Student: {stable_name}",
      (20, 35),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.8,
      (0, 255, 0),
      2,
  )
  cv2.putText(
      frame,
      f"Activity: {activity}",
      (20, 70),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.75,
      color,
      2,
  )
  cv2.putText(
      frame,
      f"Desk Items: {items_str}",
      (20, 105),
      cv2.FONT_HERSHEY_SIMPLEX,
      0.65,
      (0, 215, 255),
      2,
  )

  # F. Sync State to JSON for Robot
  state_payload = {
      stable_name: {
          "activity": activity,
          "detected_objects": list(set(detected_items)),
      }
  }
  with open(STATE_FILE, "w") as f:
    json.dump(state_payload, f, indent=2)

  cv2.imshow("EduLink Real-Time Vision", frame)
  if cv2.waitKey(1) & 0xFF == ord("q"):
    break

cap.release()
cv2.destroyAllWindows()