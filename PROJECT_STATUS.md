# EduLink development status — 16 November 2026

## Completed in this review

- Found the working main Python 3.13 installation. The separate environment at
  C:\python.Tanvir\.venv had only pip; it was the cause of the earlier import
  failures. No packages or system settings were changed.
- All 54 existing Python tests passed in the main installation. They cover
  teaching preparation and recovery, scoring/review, consent and warning routing,
  device audio, legacy WebSocket behavior, API authentication and persistence.
  These tests use mocked AI/audio and temporary synthetic data.
- Repaired the unterminated string in device/sim_device.py. It remains a legacy
  WebSocket client, not a polling ESP32 simulator.
- Local YuNet, SFace recognizer and MediaPipe landmarker models loaded successfully
  without opening a camera. The previously empty YuNet file is now populated.
- Added check_setup.py for repeatable offline dependency/source/model checks.
  It does not read .env, student records or face images, download models, open
  a camera/microphone or make provider requests. Optional --load-face-models
  validates the face model files by opening them locally.
- Fixed camera-worker dependency imports so startup failures update the dashboard
  status instead of leaving it at loading; added a synthetic regression test.
- Final Python suite: 55 tests passed, including that regression test.
- All 3 mobile transport tests passed; simulator --help and the offline readiness
  check (including face model loading) passed.
- Updated stale model, test and remote-status documentation.

## Reproduce locally

From the project root, use the main Python installation (or install requirements
in your chosen virtual environment first):

```powershell
py -3 check_setup.py --load-face-models
py -3 -m unittest discover -s tests -v
py -3 device/sim_device.py --help
.\mobile\tools.ps1 test
```

If py selects an empty or different environment, compare the interpreter printed
by check_setup.py. Current verified installation:
C:\Users\tanvi\AppData\Local\Programs\Python\Python313\python.exe.
Do not confuse an installed package with a tested physical capability.

## Remaining acceptance work

1. On a trusted prototype network, start the web application with synthetic
   profiles and verify page controls. Prepare/begin/pause/resume/end a short
   lesson. Live provider calls require valid local credentials and may incur fees;
   this review did not make any.
2. With a consenting adult tester, verify camera opening, stop/start, calibration,
   unknown-face handling and consent changes. Model loading alone does not verify
   detection/recognition accuracy. Do not use observations as proof of attention.
3. Verify actual laptop speaker/microphone and browser recording, transcript
   correction and explicit answer submission. Confirm no answer means no score.
4. Compile/flash ESP32 with the existing local device_config.h; verify pin wiring,
   button attendance, ten-second recording limit, individual feedback, red LED
   and vibration. Arduino CLI was unavailable; no firmware build is claimed.
5. Validate iPhone native screens, signing, network trust and installation when
   Apple/Expo account prerequisites are available. Mobile source/bundling is not
   a signed installable application.

The polling ESP32 protocol remains unauthenticated; internet deployment is not
ready. Authentication across firmware/server needs a separately designed and
physically tested change. No public hosting, new cloud builds or charges were
initiated. Credential rotation, third-party/model license clearance, ownership
and patent advice still require their respective account owners/professionals.

This status is not a declaration that EduLink is 100% complete or ready for real
student deployment. The current work stays local until explicitly uploaded.
