import os
import json
import time
import cv2
import numpy as np
from ultralytics import YOLOWorld

# ==============================================================================
# 1. INITIALIZE OPEN-VOCABULARY YOLO-WORLD
# ==============================================================================
print("🚀 Loading EduLink Open-Vocabulary Perception (YOLO-World)...")
yolo_model = YOLOWorld("yolov8s-world.pt")

# Detailed vocabulary prevents forced-classification onto 'smartphone'
CUSTOM_CLASSES = [
    "smartphone",
    "sunglasses",
    "eyeglasses",
    "book",
    "notebook",
    "pen",
    "pencil",
    "water bottle",
    "coffee mug",
    "laptop",
    "computer mouse",
    "keyboard",
    "scientific calculator"
]
yolo_model.set_classes(CUSTOM_CLASSES)
print(f"✅ Dynamic vocabulary active: {CUSTOM_CLASSES}")

# Face detection and recognition setup
detector = cv2.FaceDetectorYN.create(
    model="yunet.onnx",
    config="",
    input_size=(640, 480),
    score_threshold=0.75,
    nms_threshold=0.3,
    top_k=5000
)
recognizer = cv2.FaceRecognizerSF.create(model="face_recognizer.onnx", config="")

# Local Emotion Classifier (ONNX FER+)
emotion_net = None
if os.path.exists("emotion-ferplus.onnx"):
    try:
        emotion_net = cv2.dnn.readNetFromONNX("emotion-ferplus.onnx")
        print("✅ Local Emotion Classifier loaded successfully.")
    except Exception as e:
        print("⚠️ Could not load emotion model:", e)

# Enrolled student database
FACES_DIR = "faces"
database = {}
if os.path.exists(FACES_DIR):
    for file in os.listdir(FACES_DIR):
        if file.lower().endswith((".jpg", ".png", ".jpeg")):
            name = os.path.splitext(file)[0].split("_")[0]
            img = cv2.imread(os.path.join(FACES_DIR, file))
            if img is not None:
                detector.setInputSize((img.shape[1], img.shape[0]))
                _, faces = detector.detect(img)
                if faces is not None:
                    feat = recognizer.feature(recognizer.alignCrop(img, faces[0]))
                    if name not in database:
                        database[name] = []
                    database[name].append(feat)

print(f"✅ Loaded student database for: {list(database.keys())}")

def match_face(face_feat):
    if not database:
        return "Unknown"
    best_name, best_score = "Unknown", 0.0
    for name, refs in database.items():
        score = max([recognizer.match(face_feat, r, cv2.FaceRecognizerSF_FR_COSINE) for r in refs], default=0.0)
        if score > best_score:
            best_score, best_name = score, name
    return best_name if best_score >= 0.38 else "Unknown"

def predict_emotion(face_img, mouth_landmarks=None):
    if emotion_net is None or face_img.size == 0:
        return "Neutral / Calm"
    try:
        gray = cv2.cvtColor(face_img, cv2.COLOR_BGR2GRAY)
        resized = cv2.resize(gray, (64, 64))
        blob = cv2.dnn.blobFromImage(resized, scalefactor=1.0, size=(64, 64), mean=(0,), swapRB=False)
        emotion_net.setInput(blob)
        raw_preds = emotion_net.forward()[0]
        
        exp_preds = np.exp(raw_preds - np.max(raw_preds))
        probs = exp_preds / exp_preds.sum()
        
        happy_score = probs[1]
        sad_score   = probs[3]
        angry_score = probs[4]
        fear_score  = probs[6]

        frown_geometry = False
        if mouth_landmarks is not None:
            rm_y, lm_y, nose_y = mouth_landmarks
            avg_mouth_y = (rm_y + lm_y) / 2.0
            if (avg_mouth_y - nose_y) > (face_img.shape[0] * 0.36):
                frown_geometry = True

        if happy_score > 0.45:
            return "Smiling / Happy"
        elif sad_score > 0.20 or (sad_score > 0.14 and frown_geometry):
            return "Crying / Sad"
        elif angry_score > 0.28 or fear_score > 0.28:
            return "Tense / Stressed"
        return "Neutral / Calm"
    except Exception:
        return "Neutral / Calm"

def evaluate_eye_band(face_roi):
    if face_roi.size == 0 or face_roi.shape[0] < 20 or face_roi.shape[1] < 20:
        return False, 0.0
    
    fh, fw = face_roi.shape[:2]
    eye_band = face_roi[int(fh * 0.28):int(fh * 0.50), int(fw * 0.15):int(fw * 0.85)]
    if eye_band.size == 0:
        return False, 0.0

    gray = cv2.cvtColor(eye_band, cv2.COLOR_BGR2GRAY)
    laplacian_var = float(cv2.Laplacian(gray, cv2.CV_64F).var())
    is_closed = laplacian_var < 68.0
    return is_closed, laplacian_var

# ==============================================================================
# 2. RUNTIME PERCEPTION PIPELINE
# ==============================================================================
cap = cv2.VideoCapture(0)
STATE_FILE = "classroom_state.json"
sleep_timers = {}

print("\n🎥 EduLink Integrated Perception Active. Press 'q' to stop.\n")

while True:
    ret, frame = cap.read()
    if not ret:
        break

    h, w, _ = frame.shape
    detector.setInputSize((w, h))
    now = time.time()

    # --- A. OPEN-VOCABULARY OBJECT DETECTION ---
    # Raised threshold to 0.48 to reject false positive guesses
    obj_results = yolo_model.predict(frame, conf=0.48, verbose=False)
    detected_items = []
    has_phone = False
    has_drink = False
    has_study_material = False

    if obj_results and len(obj_results[0].boxes) > 0:
        for box in obj_results[0].boxes:
            class_id = int(box.cls[0].cpu().numpy())
            label = CUSTOM_CLASSES[class_id]
            coords = box.xyxy[0].cpu().numpy().astype(int)
            bx1, by1, bx2, by2 = coords
            bw_box, bh_box = bx2 - bx1, by2 - by1

            # Phone geometric sanity check
            if label == "smartphone":
                aspect_ratio = bh_box / max(1, bw_box)
                if bw_box > (w * 0.25) or aspect_ratio < 1.25:
                    continue  # Ignore large/wide non-phone objects
                has_phone = True
                box_color = (0, 0, 255)
            elif label in ["sunglasses", "eyeglasses"]:
                box_color = (255, 200, 0)
            elif label in ["water bottle", "coffee mug"]:
                has_drink = True
                box_color = (0, 215, 255)
            elif label in ["book", "notebook", "pen", "pencil", "scientific calculator"]:
                has_study_material = True
                box_color = (0, 255, 0)
            else:
                box_color = (0, 215, 255)

            detected_items.append(label)
            cv2.rectangle(frame, (bx1, by1), (bx2, by2), box_color, 2)
            cv2.putText(frame, label, (bx1, by1 - 5),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.55, box_color, 2)

    # --- B. FACE & BEHAVIOR ANALYSIS ---
    _, faces = detector.detect(frame)
    current_snapshot = {}

    hud_name = "None"
    hud_activity = "None"
    hud_emotion = "Neutral / Calm"
    hud_color = (0, 255, 0)
    hud_energy = 0

    if faces is not None and len(faces) > 0:
        for idx, face in enumerate(faces):
            box = face[0:4].astype(int)
            fx, fy = max(0, box[0]), max(0, box[1])
            fw, fh = min(w - fx, box[2]), min(h - fy, box[3])
            if fw < 30 or fh < 30:
                continue

            aligned = recognizer.alignCrop(frame, face)
            student_name = match_face(recognizer.feature(aligned))

            face_roi = frame[fy:fy + fh, fx:fx + fw]

            landmarks = face[4:14].reshape((5, 2)).astype(int)
            re_y = landmarks[0][1]
            le_y = landmarks[1][1]
            nose_y = landmarks[2][1]
            mouth_data = (landmarks[3][1], landmarks[4][1], nose_y)

            emotion_label = predict_emotion(face_roi, mouth_landmarks=mouth_data)
            eyes_shut, variance = evaluate_eye_band(face_roi)

          # The line causing this bug:
            head_droop_down = (nose_y - fy) > (0.60 * fh)
            head_tilt_side = abs(re_y - le_y) > (0.20 * fw)

            drowsy_event = eyes_shut or head_droop_down or head_tilt_side

            is_sleepy = False
            if drowsy_event:
                if student_name not in sleep_timers:
                    sleep_timers[student_name] = now
                elif (now - sleep_timers[student_name]) >= 1.0:
                    is_sleepy = True
            else:
                sleep_timers.pop(student_name, None)

            # Activity Priority Hierarchy
            if is_sleepy:
                activity = "Sleepy / Head Down"
                box_color = (0, 0, 255)
            elif has_phone:
                activity = "Using Phone (Distracted)"
                box_color = (0, 0, 255)
            elif has_drink:
                activity = "Drinking / Hydrating"
                box_color = (0, 255, 0)
            elif has_study_material or "book" in detected_items or "notebook" in detected_items:
                activity = "Reading / Taking Notes"
                box_color = (0, 255, 0)
            elif any(x in detected_items for x in ["computer mouse", "laptop", "keyboard"]):
                activity = "Working on Computer"
                box_color = (0, 255, 0)
            else:
                activity = "Attentive"
                box_color = (0, 255, 0)

            # Draw Face Box & Identity
            cv2.rectangle(frame, (fx, fy), (fx + fw, fy + fh), box_color, 2)
            cv2.putText(frame, f"{student_name}", (fx, max(25, fy - 8)),
                        cv2.FONT_HERSHEY_SIMPLEX, 0.65, box_color, 2)

            # Draw Eye Energy Region
            cv2.rectangle(frame,
                          (fx + int(fw * 0.15), fy + int(fh * 0.28)),
                          (fx + int(fw * 0.85), fy + int(fh * 0.50)),
                          (0, 0, 255) if eyes_shut else (0, 255, 0), 1)

            if idx == 0:
                hud_name = student_name
                hud_activity = activity
                hud_emotion = emotion_label
                hud_color = box_color
                hud_energy = int(variance)

            current_snapshot[student_name] = {
                "activity": activity,
                "emotion": emotion_label,
                "items": detected_items,
                "is_sleepy": is_sleepy
            }

    for name in list(sleep_timers.keys()):
        if name not in current_snapshot:
            sleep_timers.pop(name, None)

    # --- C. ON-SCREEN HUD ---
    items_str = ", ".join(detected_items) or "None"
    
    cv2.putText(frame, f"Student: {hud_name}", (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2)
    cv2.putText(frame, f"Activity: {hud_activity}", (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.75, hud_color, 2)
    cv2.putText(frame, f"Mood: {hud_emotion}", (20, 105), cv2.FONT_HERSHEY_SIMPLEX, 0.70, (255, 255, 0), 2)
    cv2.putText(frame, f"Desk: {items_str}", (20, 140), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 215, 255), 2)
    cv2.putText(frame, f"Eye Energy: {hud_energy}", (20, 175), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)

    # --- D. WRITE CURRENT STATE ---
    if current_snapshot:
        with open(STATE_FILE, "w") as f:
            json.dump(current_snapshot, f, indent=2)

    cv2.imshow("EduLink Open-World Perception", frame)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()