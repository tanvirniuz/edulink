import os
import json
import cv2
import numpy as np
from collections import deque, Counter
from ultralytics import YOLO

# 1. Models Initialization
print("🚀 Loading Vision Models...")
pose_model = YOLO("yolov8n-pose.pt")
object_model = YOLO("yolov8s.pt")

detector = cv2.FaceDetectorYN.create(
    model="yunet.onnx",
    config="",
    input_size=(640, 480),
    score_threshold=0.75,
    nms_threshold=0.3,
    top_k=5000
)

recognizer = cv2.FaceRecognizerSF.create(
    model="face_recognizer.onnx",
    config=""
)

# 2. Multi-Profile Enroller
FACES_DIR = "faces"
database = {}  # {name: [list of feature embeddings]}

if os.path.exists(FACES_DIR):
    for file in os.listdir(FACES_DIR):
        if file.lower().endswith((".jpg", ".png", ".jpeg")):
            raw_name = os.path.splitext(file)[0]
            name = raw_name.split("_")[0]  # Tanvir_1 -> Tanvir
            img_path = os.path.join(FACES_DIR, file)
            img = cv2.imread(img_path)
            if img is None:
                continue

            h, w, _ = img.shape
            detector.setInputSize((w, h))
            _, faces = detector.detect(img)
            if faces is not None:
                aligned = recognizer.alignCrop(img, faces[0])
                feat = recognizer.feature(aligned)
                if name not in database:
                    database[name] = []
                database[name].append(feat)
                print(f"  ✅ Enrolled {raw_name} -> Identity: {name}")

print(f"Profiles loaded for identities: {list(database.keys())}")

# 3. Recognition Function
def get_best_match(face_feat):
    if not database:
        return "Unknown", 0.0

    best_identity = "Unknown"
    highest_score = -1.0

    for name, embeddings in database.items():
        # Compare against all reference angles for this identity
        scores = [recognizer.match(face_feat, ref, cv2.FaceRecognizerSF_FR_COSINE) for ref in embeddings]
        max_for_person = max(scores) if scores else 0.0

        if max_for_person > highest_score:
            highest_score = max_for_person
            best_identity = name

    # SFace cosine similarity threshold: 0.38 gives high-precision matching
    if highest_score >= 0.38:
        return best_identity, highest_score
    return "Unknown", highest_score

# 4. Temporal Smoothing Buffer (Holds last 12 detections to prevent flickering)
history_buffer = deque(maxlen=12)

# 5. Live Processing Loop
cap = cv2.VideoCapture(0)
STATE_FILE = "classroom_state.json"

print("\n🎥 Running Stabilized Perception Engine. Press 'q' to stop.")

while True:
    ret, frame = cap.read()
    if not ret:
        break

    h, w, _ = frame.shape
    detector.setInputSize((w, h))

    # A. Detect Objects (Mouse, Phone, Laptop, etc.)
    obj_results = object_model(frame, conf=0.40, verbose=False)
    detected_items = []
    if obj_results and len(obj_results[0].boxes) > 0:
        for obox in obj_results[0].boxes:
            lbl = object_model.names[int(obox.cls[0].cpu().numpy())]
            coords = obox.xyxy[0].cpu().numpy().astype(int)
            if lbl != "person":
                detected_items.append(lbl)
                cv2.rectangle(frame, (coords[0], coords[1]), (coords[2], coords[3]), (0, 215, 255), 2)
                cv2.putText(frame, lbl, (coords[0], coords[1] - 5),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 215, 255), 2)

    # B. Detect Faces Directly on High-Res Frame
    _, faces = detector.detect(frame)
    current_frame_id = "Unknown"
    current_score = 0.0
    face_box = None

    if faces is not None and len(faces) > 0:
        face = faces[0]  # Primary detected student
        face_box = face[0:4].astype(int)
        aligned = recognizer.alignCrop(frame, face)
        feat = recognizer.feature(aligned)
        current_frame_id, current_score = get_best_match(feat)

    # Push result to smoothing buffer
    history_buffer.append(current_frame_id)

    # Take majority vote across recent frames
    stable_name = Counter(history_buffer).most_common(1)[0][0]

    # C. Classify Activity
    if "cell phone" in detected_items:
        activity = "Using Phone"
    elif "laptop" in detected_items or "mouse" in detected_items:
        activity = "Working on Computer"
    elif "book" in detected_items:
        activity = "Reading Book"
    else:
        activity = "Attentive"

    # D. Render Stabilized Overlay
    if face_box is not None:
        fx, fy, fw, fh = face_box
        color = (0, 255, 0) if stable_name != "Unknown" else (0, 0, 255)
        cv2.rectangle(frame, (fx, fy), (fx + fw, fy + fh), color, 2)
        cv2.putText(frame, f"{stable_name}: {activity}", (fx, max(25, fy - 10)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

    # E. Update State JSON for Robot Brain
    with open(STATE_FILE, "w") as f:
        json.dump({stable_name: activity}, f, indent=2)

    cv2.imshow("EduLink Stabilized Vision", frame)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()