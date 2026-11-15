import cv2
import math

# Open the default webcam using DirectShow backend to avoid MSMF errors on Windows
camera = cv2.VideoCapture(0)

# Load the default frontal face Haar cascade classifier
detector = cv2.CascadeClassifier(
    cv2.data.haarcascades + "haarcascade_frontalface_default.xml"
)

tracks = {}
next_id = 1
frame_number = 0

try:
    while True:
        ok, frame = camera.read()
        if not ok:
            print("Failed to grab frame from camera.")
            break

        frame_number += 1
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)

        # Detect faces in the current grayscale frame
        faces = detector.detectMultiScale(
            gray, scaleFactor=1.1, minNeighbors=5, minSize=(35, 35)
        )

        detections = []
        for x, y, w, h in faces:
            detections.append((x + w // 2, y + h // 2, x, y, w, h))

        # Match detected faces to existing tracks based on Euclidean distance
        candidates = []
        for i, (cx, cy, *_) in enumerate(detections):
            for tid, t in tracks.items():
                distance = math.hypot(cx - t["cx"], cy - t["cy"])
                if distance < 80 and t["seen"] != frame_number:
                    candidates.append((distance, i, tid))

        assigned_detections = set()
        assigned_tracks = set()

        # Update matched tracks
        for distance, i, tid in sorted(candidates):
            if i in assigned_detections or tid in assigned_tracks:
                continue

            cx, cy, x, y, w, h = detections[i]
            tracks[tid].update(cx=cx, cy=cy, missed=0, seen=frame_number)
            assigned_detections.add(i)
            assigned_tracks.add(tid)

        # Register new tracks for unmatched detections
        for i, (cx, cy, x, y, w, h) in enumerate(detections):
            if i in assigned_detections:
                continue

            tracks[next_id] = {
                "cx": cx,
                "cy": cy,
                "missed": 0,
                "seen": frame_number,
            }
            next_id += 1

        # Purge tracks that haven't been detected for more than 10 frames
        for tid in list(tracks):
            if tracks[tid]["seen"] != frame_number:
                tracks[tid]["missed"] += 1
                if tracks[tid]["missed"] > 10:
                    del tracks[tid]

        # Draw bounding boxes and track labels on the frame
        for cx, cy, x, y, w, h in detections:
            nearest = [
                (math.hypot(cx - t["cx"], cy - t["cy"]), tid)
                for tid, t in tracks.items()
                if t["seen"] == frame_number
            ]

            if nearest:
                _, tid = min(nearest)
                cv2.rectangle(frame, (x, y), (x + w, y + h), (0, 255, 0), 2)
                cv2.putText(
                    frame,
                    f"Track {tid}",
                    (x, y - 10),
                    cv2.FONT_HERSHEY_SIMPLEX,
                    0.6,
                    (0, 255, 0),
                    2,
                )

        cv2.imshow("EduLink Face Tracking", frame)

        # Exit loop if 'q' is pressed or if the window is closed directly
        key = cv2.waitKey(1) & 0xFF
        if key == ord("q"):
            break
        if cv2.getWindowProperty("EduLink Face Tracking", cv2.WND_PROP_VISIBLE) < 1:
            break

finally:
    # Safely release the camera and clean up UI windows
    camera.release()
    cv2.destroyAllWindows()