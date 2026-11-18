"""Offline readiness check: no cameras, student data, credentials or API calls."""
import argparse
import ast
import importlib
import importlib.metadata
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
PACKAGES = {
    "numpy": "numpy", "scipy": "scipy", "opencv-python": "cv2",
    "mediapipe": "mediapipe", "ultralytics": "ultralytics",
    "groq": "groq", "openai": "openai", "python-dotenv": "dotenv",
    "sounddevice": "sounddevice", "keyboard": "keyboard",
    "starlette": "starlette", "uvicorn": "uvicorn",
    "websockets": "websockets", "cryptography": "cryptography", "httpx": "httpx",
}
FACE_MODELS = ("models/yunet.onnx", "models/face_recognizer.onnx",
               "models/face_landmarker.task")


def check(root=ROOT, load_face_models=False):
    failures = []
    print("Python:", sys.version.split()[0])
    print("Interpreter:", sys.executable)
    for package, module in PACKAGES.items():
        try:
            version = importlib.metadata.version(package)
            # Metadata alone can describe an installation whose imports are broken.
            if module != "ultralytics":
                importlib.import_module(module)
            print("OK dependency:", package, version)
        except Exception as exc:
            failures.append(package)
            print("FAIL dependency:", package, type(exc).__name__)
    paths = subprocess.check_output(
        ["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z",
         "--", "*.py"], cwd=root
    ).decode().split("\0")
    for name in filter(None, paths):
        try:
            ast.parse((root / name).read_text(encoding="utf-8-sig"), filename=name)
        except (SyntaxError, OSError) as exc:
            failures.append(name)
            print("FAIL source:", name, type(exc).__name__)
    for name in FACE_MODELS:
        path = root / name
        if not path.is_file() or path.stat().st_size == 0:
            failures.append(name)
            print("FAIL model:", name, "missing or empty; see MODELS.md")
        else:
            print("OK local model:", name)
    if load_face_models and not any(name in failures for name in FACE_MODELS):
        try:
            import cv2
            from mediapipe.tasks import python
            from mediapipe.tasks.python import vision
            cv2.FaceDetectorYN.create(str(root / FACE_MODELS[0]), "", (640, 480))
            cv2.FaceRecognizerSF.create(str(root / FACE_MODELS[1]), "")
            options = vision.FaceLandmarkerOptions(base_options=python.BaseOptions(
                model_asset_path=str(root / FACE_MODELS[2])), num_faces=1)
            with vision.FaceLandmarker.create_from_options(options):
                pass
            print("OK face model loading (no camera opened)")
        except Exception as exc:
            failures.append("face model loading")
            print("FAIL face model loading:", type(exc).__name__)
    if not any((root / name).is_file() for name in ("models/yolov8s.pt", "yolov8n.pt")):
        failures.append("object detector weights")
        print("FAIL object detector weights: see MODELS.md")
    print("Readiness issues:", len(failures))
    print("Not tested: provider access, camera capture, audio, ESP32 or iPhone.")
    return not failures


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--load-face-models", action="store_true",
                        help="Also open the existing face models locally; no downloads")
    args = parser.parse_args()
    raise SystemExit(0 if check(load_face_models=args.load_face_models) else 1)
