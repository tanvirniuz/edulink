# Third-party review — incomplete, not a license clearance

Existing requirements files and the mobile package-lock.json are preserved.
Installed dependency trees and model binaries are excluded, not relicensed.
No source-level LICENSE/NOTICE files were found outside installed/generated
directories during preparation. Upstream and installed-package notices must
still be retained when distributing those components.

**Material conflict to resolve:** Python vision code imports Ultralytics and
uses YOLO models. Ultralytics describes AGPL-3.0 and Enterprise licensing:
https://www.ultralytics.com/license . Restricted first-party licensing alone
does not settle obligations for an integrated work. Confirm the exact versions,
model provenance, deployment and applicable license with a qualified reviewer
before distribution or network use. No Enterprise license was verified.

Other dependencies requiring version-specific notice/license review include
OpenCV, MediaPipe, NumPy, SciPy, OpenAI/Groq SDKs, python-dotenv, sounddevice,
keyboard, Starlette, Uvicorn, websockets, cryptography, httpx and pywebview;
Expo, React, React Native and expo-secure-store; Arduino-ESP32, Adafruit GFX
and SSD1306. Imported Google genai and optional faster-whisper/Ollama paths
also need dependency and terms verification. Legacy cv2.face requires an
OpenCV contrib build and is not supplied by opencv-python alone.

ONNX face detector/recognizer, FER+, MediaPipe task, YOLO and CLIP weights
need individual origin, version, checksum and model/dataset terms. Their
presence locally does not prove redistribution rights. models/yunet.onnx
is currently empty. No third-party model license is inferred from its filename.

Review school/employer/sponsor ownership, collaborators, copied snippets,
AI-assisted code provenance, icon rights and assignments. Do not represent
the whole repository as exclusively owned by one person until resolved.

**Bundled in the desktop app (web/vendor):** Mermaid 11.4.1 (`mermaid.min.js`,
MIT License, copyright Knut Sveidqvist and contributors). Taken from the npm
registry tarball; its sha512 matched the registry integrity value
`Mb01JT/x6CKDWaxigwfZYuYmDZ6xtrNwNlidKZwkSrDaY9n90tdrJTV5Umk+wP1fZscGptmKFXHsXMDEVZ+Q6A==`.
The license text ships alongside as `web/vendor/mermaid-LICENSE.txt`. Mermaid
bundles further MIT/BSD-style dependencies (for example d3, dagre, DOMPurify)
whose notices should be confirmed before external distribution.
