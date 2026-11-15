import os
import json
import time
import cv2
import numpy as np
from ultralytics import YOLO

class VisionEngine:
    def __init__(self, data_file="data/classroom_state.json"):
        self.data_file = data_file
        self.running = True

        # Load models from the models directory
        self.detector = cv2.FaceDetectorYN.create(
            model="models/yunet.onnx",
            config="",
            input_size=(640, 480),
            score_threshold=0.75,
            nms_threshold=0.3,
            top_k=5000
        )
        self.recognizer = cv2.FaceRecognizerSF.create(model="models/face_recognizer.onnx", config="")
        self.yolo = YOLO("models/yolov8s.pt")

        self.target_objects = {"cell phone", "bottle", "cup", "laptop", "mouse", "keyboard", "book"}
        self.database = self._load_face_database("faces")
        self.sleep_timers = {}

    def _load_face_database(self, faces_dir):
        db = {}
        if not os.path.exists(faces_dir):
            return db
        for f in os.listdir(faces_dir):
            if f.lower().endswith((".jpg", ".png", ".jpeg")):
                name = os.path.splitext(f)[0].split("_")[0]
                img = cv2.imread(os.path.join(faces_dir, f))
                if img is not None:
                    self.detector.setInputSize((img.shape[1], img.shape[0]))
                    _, faces = self.detector.detect(img)
                    if faces is not None:
                        feat = self.recognizer.feature(self.recognizer.alignCrop(img, faces[0]))
                        db.setdefault(name, []).append(feat)
        return db

    def _match_face(self, feat):
        if not self.database:
            return "Unknown"
        best_name, best_score = "Unknown", 0.0
        for name, refs in self.database.items():
            score = max([self.recognizer.match(feat, r, cv2.FaceRecognizerSF_FR_COSINE) for r in refs], default=0.0)
            if score > best_score:
                best_score, best_name = score, name
        return best_name if best_score >= 0.38 else "Unknown"

    def run(self):
        cap = cv2.VideoCapture(0)
        while self.running:
            ret, frame = cap.read()
            if not ret:
                break

            h, w, _ = frame.shape
            self.detector.setInputSize((w, h))
            now = time.time()

            # Object Detection
            obj_results = self.yolo.predict(frame, conf=0.45, verbose=False)
            has_phone = False
            has_drink = False
            detected_items = []

            if obj_results and len(obj_results[0].boxes) > 0:
                for box in obj_results[0].boxes:
                    label = self.yolo.names[int(box.cls[0].cpu().numpy())]
                    coords = box.xyxy[0].cpu().numpy().astype(int)
                    bx1, by1, bx2, by2 = coords
                    bw, bh = bx2 - bx1, by2 - by1

                    if label in self.target_objects:
                        # Bottle vs Phone filter
                        if label == "cell phone":
                            if bw > (w * 0.25) or (bh / max(1, bw)) < 1.25:
                                label = "bottle"

                        if label == "cell phone":
                            has_phone = True
                        elif label in ["bottle", "cup"]:
                            has_drink = True

                        detected_items.append(label)
                        cv2.rectangle(frame, (bx1, by1), (bx2, by2), (0, 215, 255), 2)
                        cv2.putText(frame, label, (bx1, by1 - 5), cv2.FONT_HERSHEY_SIMPLEX, 0.5, (0, 215, 255), 2)

            # Face & Gaze Tracking
            _, faces = self.detector.detect(frame)
            current_snapshot = {}

            if faces is not None and len(faces) > 0:
                for face in faces:
                    box = face[0:4].astype(int)
                    fx, fy = max(0, box[0]), max(0, box[1])
                    fw, fh = min(w - fx, box[2]), min(h - fy, box[3])
                    if fw < 30 or fh < 30:
                        continue

                    aligned = self.recognizer.alignCrop(frame, face)
                    student_name = self._match_face(self.recognizer.feature(aligned))

                    # Eye Band Laplacian Energy
                    face_roi = frame[fy:fy + fh, fx:fx + fw]
                    eye_band = face_roi[int(fh * 0.28):int(fh * 0.50), int(fw * 0.15):int(fw * 0.85)]
                    eyes_closed = False
                    if eye_band.size > 0:
                        gray_band = cv2.cvtColor(eye_band, cv2.COLOR_BGR2GRAY)
                        variance = float(cv2.Laplacian(gray_band, cv2.CV_64F).var())
                        eyes_closed = variance < 68.0

                    # Require genuine eye closure over 1.5 seconds to trigger sleep
                    is_sleepy = False
                    if eyes_closed:
                        if student_name not in self.sleep_timers:
                            self.sleep_timers[student_name] = now
                        elif (now - self.sleep_timers[student_name]) >= 1.5:
                            is_sleepy = True
                    else:
                        self.sleep_timers.pop(student_name, None)

                    # State Assignment
                    if is_sleepy:
                        activity = "Sleepy / Head Down"
                        box_col = (0, 0, 255)
                    elif has_phone:
                        activity = "Using Phone (Distracted)"
                        box_col = (0, 0, 255)
                    elif has_drink:
                        activity = "Drinking / Hydrating"
                        box_col = (0, 255, 0)
                    elif any(x in detected_items for x in ["mouse", "laptop", "keyboard"]):
                        activity = "Working on Computer"
                        box_col = (0, 255, 0)
                    elif "book" in detected_items:
                        activity = "Reading / Studying"
                        box_col = (0, 255, 0)
                    else:
                        activity = "Attentive"
                        box_col = (0, 255, 0)

                    cv2.rectangle(frame, (fx, fy), (fx + fw, fy + fh), box_col, 2)
                    cv2.putText(frame, f"{student_name} - {activity}", (fx, max(25, fy - 8)),
                                cv2.FONT_HERSHEY_SIMPLEX, 0.6, box_col, 2)

                    current_snapshot[student_name] = {
                        "activity": activity,
                        "items": detected_items,
                        "is_sleepy": is_sleepy
                    }

            if current_snapshot:
                with open(self.data_file, "w") as f:
                    json.dump(current_snapshot, f, indent=2)

            cv2.imshow("EduLink Integrated Perception", frame)
            if cv2.waitKey(1) & 0xFF == ord('q'):
                self.running = False
                break

        cap.release()
        cv2.destroyAllWindows()