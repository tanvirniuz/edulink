import os
import cv2
import numpy as np

class FaceManager:
    def __init__(self, faces_dir="faces"):
        self.faces_dir = faces_dir
        self.face_cascade = cv2.CascadeClassifier(
            cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
        )
        self.recognizer = cv2.face.LBPHFaceRecognizer_create()
        self.label_map = {}
        self.is_trained = False
        
        self.train_from_folder()

    def train_from_folder(self):
        """Loads images from faces/ and trains the recognizer."""
        if not os.path.exists(self.faces_dir):
            os.makedirs(self.faces_dir)
            print(f"📁 Created '{self.faces_dir}'. Please add student photos here.")
            return

        faces_data = []
        labels = []
        current_id = 0

        print("🔍 Scanning faces directory...")
        for filename in os.listdir(self.faces_dir):
            if filename.lower().endswith((".jpg", ".png", ".jpeg")):
                name = os.path.splitext(filename)[0]
                img_path = os.path.join(self.faces_dir, filename)

                img = cv2.imread(img_path, cv2.IMREAD_GRAYSCALE)
                if img is None:
                    continue

                detected = self.face_cascade.detectMultiScale(img, scaleFactor=1.1, minNeighbors=4)
                for (x, y, w, h) in detected:
                    face_roi = cv2.resize(img[y:y+h, x:x+w], (150, 150))
                    faces_data.append(face_roi)
                    labels.append(current_id)

                self.label_map[current_id] = name
                print(f"  ✅ Enrolled student: {name}")
                current_id += 1

        if faces_data:
            self.recognizer.train(faces_data, np.array(labels))
            self.is_trained = True
            print("🎉 Student facial recognition trained successfully!")
        else:
            print("⚠️ No valid face photos found in 'faces/' folder.")

    def recognize_face(self, frame_gray, x, y, w, h):
        """Matches a detected face against enrolled students."""
        if not self.is_trained:
            return "Unknown"

        face_roi = cv2.resize(frame_gray[y:y+h, x:x+w], (150, 150))
        label_id, confidence = self.recognizer.predict(face_roi)

        # Confidence lower than 85 indicates a confident match
        if confidence < 85:
            return self.label_map.get(label_id, "Unknown")
        return "Unknown"