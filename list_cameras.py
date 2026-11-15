
"""
Find out which camera works, trying BOTH Windows camera systems.

    python list_cameras.py
    python list_cameras.py http://192.168.1.20:4747/video     (test a phone stream URL)

Pictures are saved in data/camera_test/ so you can see what each camera shows.
"""
import os
import sys

import cv2

BACKENDS = [("dshow", cv2.CAP_DSHOW), ("msmf", cv2.CAP_MSMF), ("any", cv2.CAP_ANY)] if os.name == "nt" \
    else [("any", cv2.CAP_ANY)]


def try_open(src, backend=None):
    cap = cv2.VideoCapture(src) if backend is None else cv2.VideoCapture(src, backend)
    ok, frame = False, None
    if cap.isOpened():
        for _ in range(20):                      # first frames are often black
            ok, frame = cap.read()
        ok = ok and frame is not None and frame.size > 0
    cap.release()
    return ok, frame


def save(frame, label):
    os.makedirs("data/camera_test", exist_ok=True)
    path = f"data/camera_test/{label}.jpg"
    cv2.imwrite(path, frame)
    h, w = frame.shape[:2]
    print(f"  {label}: WORKS  {w}x{h}   picture: {path}")


def main():
    try:
        cv2.setLogLevel(0)                       # hide the long OpenCV warnings
    except Exception:
        pass
    if len(sys.argv) > 1:
        print("Testing stream:", sys.argv[1])
        ok, frame = try_open(sys.argv[1])
        if ok:
            save(frame, "stream")
        else:
            print("  stream: no picture (open the address in a browser first)")
        return
    print("Testing camera numbers 0-5 with every Windows camera system...")
    found = []
    for i in range(6):
        for name, be in BACKENDS:
            ok, frame = try_open(i, be)
            if ok:
                save(frame, f"camera_{i}_{name}")
                found.append((i, name))
                break
        else:
            print(f"  camera_{i}: no picture")
    print()
    if found:
        print("Working cameras:", found)
        print("Put the number in your .env file, for example:  EDULINK_CAMERA=" + str(found[-1][0]))
    else:
        print("No camera found. Open the Windows Camera app: if it also shows nothing, the problem is Windows,")
        print("not EduLink. Check Settings > Privacy & security > Camera, and Device Manager > Cameras.")


if __name__ == "__main__":
    main()
