from pathlib import Path
from dotenv import load_dotenv
load_dotenv(Path(__file__).resolve().parent.parent / ".env")
import os
import json
import time
import cv2
import numpy as np
from google import genai
from google.genai import types

# ==============================================================================
# 1. INITIALIZE GEMINI CLIENT
# ==============================================================================
GEMINI_KEY = os.environ["GEMINI_API_KEY"]
client = genai.Client(api_key=GEMINI_KEY)

# ==============================================================================
# 2. LOCAL FACE MODELS (FAST REAL-TIME TRACKING)
# ==============================================================================
detector = cv2.FaceDetectorYN.create(
    model="yunet.onnx",
    config="",
    input_size=(640, 480),
    score_threshold=0.75,
    nms_threshold=0.3,
    top_k=5000
)
recognizer = cv2.FaceRecognizerSF.create(model="face_recognizer.onnx", config="")

# Load enrolled database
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
                    aligned = recognizer.alignCrop(img, faces[0])
                    if name not in database:
                        database[name] = []
                    database[name].append(recognizer.feature(aligned))

print(f"✅ Loaded student database for: {list(database.keys())}")

def match_face(face_feat):
    best_name, best_score = "Unknown", 0.0
    for name, refs in database.items():
        scores = [recognizer.match(face_feat, r, cv2.FaceRecognizerSF_FR_COSINE) for r in refs]
        score = max(scores, default=0.0)
        if score > best_score:
            best_score, best_name = score, name
    return best_name if best_score >= 0.38 else "Unknown"

# ==============================================================================
# 3. GEMINI "GOOGLE LENS" VISION ENGINE
# ==============================================================================
def ask_gemini_lens(frame):
    """Encodes frame and queries Gemini with strict JSON enforcement."""
    try:
        print("\n🔍 Inspecting frame with Gemini Lens...")
        # Encode to JPEG
        _, buffer = cv2.imencode(".jpg", frame, [cv2.IMWRITE_JPEG_QUALITY, 85])
        image_bytes = buffer.tobytes()

        prompt = (
            "You are the visual sensor of EduLink classroom robot. "
            "Analyze what the student in this camera frame is doing and what they are holding or using. "
            "Specifically look for: smartphone / iPhone / cell phone, optical mouse, keyboard, laptop, book, notebook, water bottle. "
            "Return a JSON object with: "
            '{"detected_objects": ["cell phone"], "activity": "Using Phone", "summary": "Student is holding an iPhone in their hand"}'
        )

        response = client.models.generate_content(
            model="gemini-3.8-flash",
            contents=[
                types.Part.from_bytes(data=image_bytes, mime_type="image/jpeg"),
                prompt
            ],
            config=types.GenerateContentConfig(
                response_mime_type="application/json"
            )
        )

        raw = response.text.strip()
        print("🤖 Gemini Response:\n", raw)

        data = json.loads(raw)
        return data

    except Exception as e:
        print("⚠️ Gemini query error:", e)
        # Resilient fallback so the UI still displays the detection
        raw_text = str(response.text if 'response' in locals() and hasattr(response, 'text') else "").lower()
        items = []
        if "phone" in raw_text or "iphone" in raw_text:
            items.append("Smartphone")
        if "mouse" in raw_text:
            items.append("Mouse")
        if "laptop" in raw_text:
            items.append("Laptop")

        act = "Using Phone" if "Smartphone" in items else ("Working on Computer" if "Mouse" in items or "Laptop" in items else "Attentive")
        return {"detected_objects": items, "activity": act, "summary": str(e)}

# ==============================================================================
# 4. LIVE CAMERA PIPELINE
# ==============================================================================
cap = cv2.VideoCapture(0)
STATE_FILE = "classroom_state.json"

lens_state = {"detected_objects": [], "activity": "Attentive", "summary": "Press SPACEBAR to analyze"}
student_name = "Tanvir"
status_msg = "Press [SPACEBAR] to analyze desk"

print("\n🚀 EduLink Lens Perception Active!")
print("👉 Click camera window, then press [SPACEBAR] to run Lens inspection.")
print("👉 Press 'q' to quit.\n")

while True:
    ret, frame = cap.read()
    if not ret:
        break

    h, w, _ = frame.shape
    detector.setInputSize((w, h))

    # Fast Local Face Detection (Yunet + SFace)
    _, faces = detector.detect(frame)
    if faces is not None and len(faces) > 0:
        aligned = recognizer.alignCrop(frame, faces[0])
        student_name = match_face(recognizer.feature(aligned))
        box = faces[0][0:4].astype(int)
        cv2.rectangle(frame, (box[0], box[1]), (box[0] + box[2], box[1] + box[3]), (0, 255, 0), 2)

    # Key Listeners
    key = cv2.waitKey(1) & 0xFF
    if key == 32:  # SPACEBAR
        status_msg = "Analyzing with Lens..."
        # Visual cue on screen while querying API
        cv2.putText(frame, "ANALYZING...", (w // 2 - 120, h // 2),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 3)
        cv2.imshow("EduLink Lens Perception", frame)
        cv2.waitKey(1)

        lens_state = ask_gemini_lens(frame)
        status_msg = "Done! Press [SPACEBAR] to re-check"

        # Update persistent JSON state
        snapshot = {
            student_name: {
                "activity": lens_state.get("activity", "Attentive"),
                "detected_objects": lens_state.get("detected_objects", []),
                "summary": lens_state.get("summary", "")
            }
        }
        with open(STATE_FILE, "w") as f:
            json.dump(snapshot, f, indent=2)

    elif key == ord('q'):
        break

    # HUD Overlay
    activity_str = lens_state.get("activity", "Attentive")
    detected_list = lens_state.get("detected_objects", [])
    objects_str = ", ".join(detected_list) if detected_list else "None"

    # Color coded: Red if distracting, green if attentive / working
    is_distracted = any("phone" in str(x).lower() for x in detected_list) or "phone" in activity_str.lower()
    color = (0, 0, 255) if is_distracted else (0, 255, 0)

    cv2.putText(frame, f"Student: {student_name}", (20, 35), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
    cv2.putText(frame, f"Activity: {activity_str}", (20, 70), cv2.FONT_HERSHEY_SIMPLEX, 0.75, color, 2)
    cv2.putText(frame, f"Detected Items: {objects_str}", (20, 105), cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 215, 255), 2)
    cv2.putText(frame, f"[{status_msg}]", (20, h - 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (200, 200, 200), 1)

    cv2.imshow("EduLink Lens Perception", frame)

cap.release()
cv2.destroyAllWindows()