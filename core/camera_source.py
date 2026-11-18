"""Opens the configured classroom camera (shared by monitoring and live enrollment)."""
import os

import cv2


def open_camera():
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
