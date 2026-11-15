import os
import cv2
import numpy as np

FACES_DIR = "faces"

# 1. Load OpenCV DNN Face Detector (YuNet) and Recognizer (SFace)
detector = cv2.FaceDetectorYN.create(
    model="yunet.onnx",
    config="",
    input_size=(320, 320),
    score_threshold=0.7,
    nms_threshold=0.3,
    top_k=5000,
)

recognizer = cv2.FaceRecognizerSF.create(
    model="face_recognizer.onnx",
    config=""
)

# 2. Extract Deep Feature Embeddings for Enrolled Students
known_embeddings = {}

print("🧠 Extracting deep face embeddings for database...")
for file in os.listdir(FACES_DIR):
    if file.lower().endswith((".jpg", ".png", ".jpeg")):
        name = os.path.splitext(file)[0].split("_")[0]
        img_path = os.path.join(FACES_DIR, file)
        img = cv2.imread(img_path)
        if img is None:
            continue

        h, w, _ = img.shape
        detector.setInputSize((w, h))
        _, faces = detector.detect(img)

        if faces is not None:
            # Align face and generate 128D neural feature vector
            aligned = recognizer.alignCrop(img, faces[0])
            feature = recognizer.feature(aligned)
            known_embeddings[name] = feature
            print(f"  ✅ Enrolled: {name}")

print(f"Loaded {len(known_embeddings)} student profiles.")

# 3. Real-Time Camera Feed Test
cap = cv2.VideoCapture(0)
cv2.namedWindow("EduLink Face AI", cv2.WINDOW_NORMAL)

while True:
    ret, frame = cap.read()
    if not ret:
        break

    h, w, _ = frame.shape
    detector.setInputSize((w, h))
    _, faces = detector.detect(frame)

    if faces is not None:
        for face in faces:
            # Bounding box
            box = face[0:4].astype(int)
            x, y, bw, bh = box[0], box[1], box[2], box[3]

            # Extract embedding of real-time camera face
            aligned_face = recognizer.alignCrop(frame, face)
            curr_feature = recognizer.feature(aligned_face)

            best_name = "Unknown"
            best_score = 0.0

            # Compare against enrolled database using Cosine Similarity
            for name, emb in known_embeddings.items():
                score = recognizer.match(curr_feature, emb, cv2.FaceRecognizerSF_FR_COSINE)
                if score > best_score:
                    best_score = score
                    best_name = name

            # SFace Cosine similarity threshold: >= 0.363 is verified match
            if best_score >= 0.363:
                color = (0, 255, 0)
                label = f"{best_name} ({int(best_score * 100)}%)"
            else:
                color = (0, 0, 255)
                label = f"Unknown ({int(best_score * 100)}%)"

            cv2.rectangle(frame, (x, y), (x + bw, y + bh), color, 2)
            cv2.putText(frame, label, (x, y - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)

    cv2.imshow("EduLink Face AI", frame)
    if cv2.waitKey(1) & 0xFF == ord('q'):
        break

cap.release()
cv2.destroyAllWindows()