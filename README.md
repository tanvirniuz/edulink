# EduLink

EduLink is a classroom robot prototype by **Ahamed Md Tanvir Niuz**. The laptop
runs AI, teaching control and camera analysis; ESP32 student devices provide
individual questions, answers, LEDs and vibration. This repository contains
current and legacy implementations. Hardware behavior is not certified.

See [COPYRIGHT.md](COPYRIGHT.md) and [THIRD_PARTY_REVIEW.md](THIRD_PARTY_REVIEW.md).
First-party rights are reserved subject to ownership review. No patent or patent
pending status has been verified. Keep this repository private.

## Current implementation

- Local web classroom control: student profiles, consent, attendance, AI lesson
  preparation, short teaching turns, questions, confirmed answers and evaluations.
- Persistent SQLite sessions, restart-to-paused recovery, teacher review, answer
  histories, configurable support categories and weekly opportunity scheduling.
- Optional camera worker: face recognition, eye/head observations and phone
  detection. These are uncertain observations, not reliable measures of learning.
  Current web monitoring is consent-gated; legacy entry points differ.
- ESP32 polling hub: individual questions/feedback, microphone uploads, device
  speech, button attendance, private warnings with red LED and vibration. Voice
  LED overrides can hide the warning light; see the hardware guide.
- Windows desktop wrapper and Expo iPhone companion source. Native Apple signing,
  physical iPhone installation and hardware validation are separate work.

Planned/unverified work includes authenticated acknowledged ESP32 messaging,
reliable deployment across hardware, model provenance/license clearance and
full physical acceptance checks. Weekly schedules are indicative, not guaranteed.
No humanoid locomotion or autonomous physical robot actuation is claimed here.

## Install and start (Windows)

Use Python 3.11 or 3.12 as a starting compatibility choice; this preparation did
not verify a complete dependency installation. Run from the project folder:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
Copy-Item core\env.example .env
python dashboard.py --open-browser
```

Do not overwrite an existing `.env`. Set your provider key locally. The app binds
to http://127.0.0.1:8090; Ctrl+C stops it. `Start EduLink Web.cmd` uses the Windows
`py` launcher, which must have an installed Python. [WEB_SETUP.md](WEB_SETUP.md)
describes Prepare class, BEGIN CLASS, teacher review and optional monitoring.
Provider calls may be billed. Tests below use mocks; do not call providers just
to verify repository preparation. Existing model identifiers are configuration,
not a guarantee that a provider currently offers them.

Camera use requires compatible local models; see [MODELS.md](MODELS.md). Model
binaries are excluded from Git, so a fresh checkout needs local model setup. Keep
face images local under `faces/`, with appropriate permission. Use synthetic
records for testing and back up real databases before classroom use.

The standalone polling robot is a separate entry point:

```powershell
python main.py --demo --no-camera
```

Demo mode resets its demo database each start. Use normal mode only deliberately.
Do not run it and the web camera/controller simultaneously on the same resources.
Current `main.py` accepts `--demo` and `--no-camera`; historical `--https`
instructions do not apply to it.

## Configuration and hardware

Copy `core/env.example` to `.env` once. Set provider credentials, optional model
lists, `EDULINK_DEVICES=dev1=SyntheticStudent` (replace locally) and
`EDULINK_ESP_PORT=8080`. Never commit `.env` or device credentials. Older API
scripts now load keys from `.env` too. Original credential-bearing files are
preserved only in ignored `.local-private/`; treat those backups as secrets.

Follow [device/WIRELESS_AUDIO.md](device/WIRELESS_AUDIO.md) for supported wiring:
classic ESP32, INMP441 microphone, MAX98357A amplifier/speaker, SSD1306 OLED,
three buttons, five LEDs and vibration. Copy `device_config.example.h` to
`device_config.h` beside the sketch and fill in local Wi-Fi/server settings.
An existing local header should be preserved. Arduino IDE requires ESP32 board
support, Adafruit GFX and SSD1306. Firmware has not been compiled in this review.
The polling server is unauthenticated; use a trusted private network.

## Source map

| Path | Purpose |
| --- | --- |
| dashboard.py, core/web_app.py, web/ | Current localhost teacher web interface |
| core/classroom.py, teaching.py, students.py, sessions.py | Teaching and record orchestration (all under core/) |
| core/vision.py, camera_worker.py | Vision pipeline and optional web worker |
| main.py, core/voice.py, core/device_hub.py | Standalone polling robot/audio path |
| core/hub.py, device/*.html, device/sim_device.py | Older WebSocket hub and clients; not interchangeable with polling |
| device/firmware/ | ESP32 sketch, audio header and configuration template |
| desktop.py, EduLink.spec, DESKTOP.md | Desktop packaging and launcher |
| phone_server.py, mobile/ | Authenticated phone API and Expo companion |
| report.py, simulate.py | Legacy reporting and synthetic scheduling simulation |
| archive/, Edulink/, root vision/voice scripts | Earlier prototypes retained for source preservation |
| tests/ | Existing Python tests using temporary/synthetic data |

Python dependencies remain in existing requirements files (mostly unpinned).
Desktop additions use `requirements-desktop.txt`; tests use
`requirements-dev.txt`. Mobile uses `package.json` and its existing lockfile:
Node >=22.13, then `npm ci` and `npm test` inside `mobile/`, or the existing
`mobile/tools.ps1` helper. See [mobile/README.md](mobile/README.md) and
[DESKTOP.md](DESKTOP.md). Older phase notes document their original scope and
are not proof of current end-to-end behavior.

## Checks and limits

```powershell
python check_setup.py --load-face-models
python -m pip install -r requirements-dev.txt
python -m unittest discover -s tests -v
.\mobile\tools.ps1 test
```

See [PROJECT_STATUS.md](PROJECT_STATUS.md) for current verification and remaining
physical checks. The retained WebSocket tests exercise the legacy agent separately
from the polling interface. Run checks using the same Python as the application;
an empty virtual environment cannot use globally installed dependencies.
No physical camera/microphone/speaker/ESP32 or iPhone success is inferred from
unit tests. Legacy cv2.face code needs an OpenCV contrib build; do not install
conflicting OpenCV wheels blindly. Existing unpinned dependencies and model
origins remain reproducibility limitations.

## Future private updates

Review `git status` and `git diff`, add specific source files, inspect
`git diff --cached`, then `git commit -m "Describe the change"` and
`git push`. Confirm the destination is still private before pushing. Do not use
`git add -f` on ignored files. Keep credentials, student records, face images,
recordings and model binaries out of commits. Upload status is recorded separately
from local preparation; a local commit alone is not a GitHub backup.
