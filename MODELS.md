# Local model inventory and restoration

Model binaries stay on this computer and are ignored by Git. Source code is
included. No Git LFS, paid storage or model upload has been configured.

| Local path | Approximate size | Use / restoration |
| --- | ---: | --- |
| models/face_landmarker.task | 3.8 MB | core/vision.py downloads its configured Google MediaPipe URL if missing |
| models/face_recognizer.onnx | 38.7 MB | Recognition; restore from a verified original provider/backup |
| models/yunet.onnx | 0 bytes | Required detector file is empty; obtain a valid compatible YuNet ONNX from OpenCV Zoo before camera use |
| models/yolov8s.pt | 22.6 MB | Existing detector path; restore verified compatible Ultralytics weights |
| models/yolov8s-world.pt | 27.2 MB | Legacy/local model; verify caller and origin |
| models/emotion-ferplus.onnx | 35.0 MB | Legacy emotion model; not the current blendshape classifier |
| yolov8n.pt | 6.5 MB | Detector fallback; Ultralytics may download missing weights |
| yolov8n-pose.pt | 6.8 MB | Legacy pose paths; verify caller |
| yolov8s-worldv2.pt | 25.9 MB | Current configured world detector; may download automatically |
| weights/clip/ViT-B-32.pt | 354 MB | Local CLIP weights; exceeds GitHub's ordinary single-file limit |

Do not rename an arbitrary model to satisfy a missing filename. Check model
compatibility and upstream licenses first. Consult the exact URLs/model names
in each source entry point; legacy scripts have different requirements.
The model restoration inventory is not proof these files are valid or licensed.
