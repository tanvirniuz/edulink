# Windows installer
## Adaptive Teaching Engine v1 — 0.4.0 (includes 0.3.10 page-script fix)
Setup: `dist/installer/EduLink-Setup-0.4.0.exe` (SHA-256
`73f0d8b368736a676c760e8980b175a14c2df7fabe0bd709fc0dd4b582aa4889`).
core/adaptive.py: per-topic mastery from scored answers; each question gets an action
(standard / challenge / supportive / revisit) and an inspectable reason (migration 4:
learning_attempts.decision). Wrong or partial answers get a short re-explanation and
one later follow-up (after the next section, never twice in a row). Weekly fairness
first; extra practice weighted by category, or by accuracy before a category exists.
Camera data is never used. `python adaptive_demo.py` runs a SIMULATED classroom.
Verified: 141 tests; browser check of all pages incl. the live "why" line; migration on
a copy of the real database. Not verified: a real lesson with people and real AI output.
## App icon and student deletion 0.3.8 / 0.3.9
Setup: `dist/installer/EduLink-Setup-0.3.9.exe` (SHA-256
`8e086c15754aeafc520c371f474da278543b5c4cbc8b3d625f764e53fb676f35`).
0.3.8: EduLink robot icon (installer/edulink.ico) for the app, installer and the
Installed-apps entry. 0.3.9: Edit student -> Delete student permanently, confirmed by
typing the exact full name; removes profile, attendance, answers, categories, events,
legacy name-keyed rows (daily_stats, questions, plan, tiers, students) and face photos;
refused while the student has an open question. Verified: 131 tests; installed --verify.
## Categories, attention and boards 0.3.7 (includes 0.3.6)
Setup: `dist/installer/EduLink-Setup-0.3.7.exe` (SHA-256
`2f1a180c6827243794153d33a4404fc4eff77008d0085a12ad09d8d3055482b0`).
Categories from answer scores only: A 70-100%, B 35-69%, C 0-34% (whole percent).
The app now records daily attention seconds per recognised student during class
(daily_stats, same rules as main.py) and shows it; it does not change categories.
A warned student is always questioned next (yellow), subject to the warning cooldown.
0.3.6: board labels match student names in any capitals; Device ID is a dropdown of
configured boards and unknown IDs are refused. Verified: 127 tests; installed check
pending. Not verified: physical ESP32 / live camera session.
## Device buttons 0.3.5
Setup: `dist/installer/EduLink-Setup-0.3.5.exe` (SHA-256
`a0737d61dcd0d4521af76f247af01d80189be41a604a28dbb249f2a51cc41714`).
Button 3: the firmware only reports it during an attendance call, which the app never
sent. BEGIN CLASS now sends a 30-second call to linked devices (and the class dialog
has a manual "Call attendance on devices" button); presses mark the student present
and the device shows PRESENT. Missed calls are logged, not marked absent.
Buttons 1/2: device questions are answered on the device, and every outcome (not
started, unclear, error, grading failure) ends the device's "Checking..." wait.
No firmware change. Verified: 121 tests including a simulated ESP32 over the real hub
HTTP protocol; installed EXE --verify. Not verified: physical ESP32 buttons.
## Lecturer-style slides 0.3.4
Setup: `dist/installer/EduLink-Setup-0.3.4.exe` (SHA-256
`04bb249949ae0edd52f1e2a8d1a9cd9e9054f7618fad9d2d06850f9f37555704`).
Slides now carry one spoken note per point and an optional Mermaid diagram with a
per-point focus node. While teaching, the display moves a pointer to the point being
spoken, marks it with a highlighter sweep and highlights the matching diagram node; the
diagram draws itself. Mermaid 11.4.1 (MIT) is bundled locally (web/vendor). The display
page alone allows inline styles for diagrams; scripts remain self-only.
Verified: 115 tests (AI mocked); real Groq slides for two lessons (10/10 with notes,
8/10 with diagrams); 7/8 real diagrams rendered in Edge, the invalid one is skipped;
18/18 focus ids matched diagram nodes; frozen and installed EXE --verify.
Not verified: a full lesson with real laptop speech in the installed app.
## Live face enrollment 0.3.3
Setup: `dist/installer/EduLink-Setup-0.3.3.exe` (SHA-256
`cb4e4f61cd293d1fdece4259fa692780a33c6295ab28b498c0b525a217235e0d`).
Student Management → Enroll with live face check: name, student ID, optional device,
consent, then a camera window (enroll_worker.py in the camera runtime) asks the student
to look straight, turn left/right and blink twice in a random order. Samples are saved
only after the check passes and the student is created. Duplicate faces are refused.
Unknown faces show as "Unidentified". Schema migration 3 adds an optional unique
student ID. Verified: 107 tests (simulated), still-photo self-test rejected with real
models, real camera window opened and cancelled cleanly, migration on a copy of the real
database kept every record. Not verified: a complete live enrollment by a person.
## Display, warnings and redesign 0.3.2
Setup: `dist/installer/EduLink-Setup-0.3.2.exe` (SHA-256
`cdbd009eb250f4b9a676828ac384931c782fac0d0633edba322f625866b67e38`).
BEGIN/Resume opens a dedicated classroom display window (second screen if present).
Monitoring shows a Warning readiness checklist; consented students can have a face
photo stored in the app workspace (removed when consent is withdrawn). The camera
state file write retries on Windows file locks. New white/indigo interface.
Verified: 95 Python tests (mocked), display window opened in real WebView2, frozen and
installed EXE --verify. Not verified: real camera to physical ESP32 warning.
## Lesson preparation fix 0.3.1
Latest setup: `dist/installer/EduLink-Setup-0.3.1.exe` (SHA-256
`38e4d22aa17c721bd9247af72f493550e13d48e51329cadc6a7dd6d19989b9c4`).
Each lesson now shows NOT PREPARED / PREPARING (with slide progress) / READY / FAILED
with the current error. BEGIN CLASS stays disabled until READY. Preparing no longer
writes a placeholder outline that looked like a ready lesson. Malformed AI slide JSON
is retried (up to 3 attempts per step) and provider rate limits are waited out.
A refused prepare or begin no longer changes the saved session.
Verified on 18 November 2026: 90 Python tests (AI mocked); the frozen EXE completed a
real Groq preparation, BEGIN, slide display and pause on a copy of the classroom
database with a simulated polling device; disposable /TESTMODE install and the
installed EXE passed --verify. A physical ESP32 run was not performed in these checks.

## Connection-first update 0.3.0

Latest setup: `dist/installer/EduLink-Setup-0.3.0.exe`. The app starts its hub on a
connection screen, requires every configured device before entry and pauses
teaching on a required-device disconnection. See
[CONNECTION_SETUP.md](../CONNECTION_SETUP.md). No live classroom or device testing
is implied by the synthetic/package checks recorded below.

## Camera update 0.2.1

The latest setup is `dist/installer/EduLink-Setup-0.2.1.exe`. It adds the installed
app's connection to an existing Python camera runtime and a Camera runtime setup
form. Vision dependencies/models are still separate. See
[CAMERA_RUNTIME.md](../device/CAMERA_RUNTIME.md) for setup and workspace behavior.
No machine-specific runtime paths are included in the installer.

Verified on 18 November 2026: the final 0.2.1 setup installed in a disposable
folder, the installed frozen EXE passed all six route checks and launched the
configured external worker with --help (exit 0). Test uninstall removed the app
and preserved its database and camera-runtime configuration. SHA-256:
`58cb699253e699143fad23191073f800ebd4efcb847c407ee4a6bf625ae09ae0`.
The full 74-test Python suite passed, followed by the additional camera-setup API
protection test. Physical camera capture was not performed in these checks.

## Earlier 0.2.0 verification record

The normal setup artifact is `dist/installer/EduLink-Setup-0.2.0.exe`.
This is an unsigned, private development preview for Windows 10/11 x64.
Do not publish it as a complete classroom robot distribution.

Built and tested locally on 17 November 2026. Final artifact size: 58,540,339
bytes. SHA-256:
`354364f53a3cf398ccd63674bce6026db35cabc17bffb5b4ad9bfe626c1ff57d`.

Verification completed:

- 69 synthetic Python tests passed.
- Setup `/S /TESTMODE` installed the actual final payload in a fresh disposable
  workspace; the app and uninstaller were present and the template matched source.
- The installed frozen EXE's verification returned exit 0, all six HTTP checks
  returned 200, and provider SDK/desktop-renderer imports passed.
- The real uninstaller removed the packaged app while retaining a user-added
  file, workspace notes and the SQLite database. The database hash was unchanged.
- Test mode skipped actual Start-menu/desktop/HKCU registration; those native
  integrations and interactive wizard screens still need user acceptance checks.

The wizard provides Welcome, preview notes, components, destination, progress and
finish pages; a Start-menu entry; optional desktop shortcut; and Windows Installed
Apps uninstall registration. It installs only for the current user and requests
no administrator elevation. It does not bypass Windows security prompts.

Program files default to `%LOCALAPPDATA%\Programs\EduLink`.
Records/configuration default to `%LOCALAPPDATA%\EduLink`; uninstall deliberately
retains them. A project launcher supplying `--workspace` still selects that
project's own records. Installation never silently imports the developer's data.

WebView2 is required and is not installed automatically. Camera monitoring still
requires the Python web app and local models. Provider credentials, online
accounts, hardware firmware and paid services are not included.

## Build

1. Build and verify `EduLink.spec` in a fresh staging directory.
2. Obtain portable NSIS 3.11 from the official distribution or an archive whose
   checksum matches its official SourceForge page. Used archive SHA-256:
   `c7d27f780ddb6cffb4730138cd1591e841f4b7edb155856901cdf5f214394fa1`.
   Official checksum page:
   https://sourceforge.net/projects/nsis/files/NSIS%203/3.11/nsis-3.11.zip/download
3. Run using a Python installation with the app/build dependencies:

```powershell
py installer/build_installer.py --payload path\to\verified\EduLink --compiler path\to\makensis.exe
```

The build checks for common private/runtime assets and generates an exact-file
uninstall manifest. The public certifi CA certificate bundle is allowed; private
keys are not. This heuristic check is not a complete license/security clearance.
Keep bundled dependency notices and complete THIRD_PARTY_REVIEW.md before external
distribution. The installer includes first-party copyright and review documents.

## Disposable installation test

The setup accepts `/S /TESTMODE /D=<absolute disposable workspace path>`.
Test mode skips registry registration and shortcuts while installing the exact
payload and creating the real uninstaller. It is only for QA. Never use your
project root, a real installation or a folder containing important files.

Run the extracted app with an isolated `--workspace` and `--verify <report>`.
Place a synthetic user-added file in the test installation; run its uninstaller
with `/S` and confirm that file and the separate workspace remain. The uninstaller
deletes an explicit packaged-file manifest rather than recursively erasing a
directory. Its installation marker must match before removal.

Full native wizard interaction, actual HKCU/shortcut registration and a clean
Windows machine without Python still need acceptance checks unless separately
recorded. Passing extraction/API checks is not proof of those interactions.

## Connection-first release verification — 2026-11-18

Version 0.3.0 setup SHA-256: `ff0abe026e93da581a30d25e516bb1e495d9bbf45af6a538922d84e8ab573637`.
The final installer passed disposable installation and frozen-app API checks (six routes HTTP 200, device gate required and locked with no device). Disposable uninstall removed packaged files while preserving an added user file and the separate database. The existing closed per-user installation was updated to 0.3.0; its executable matched the verified payload, HKCU reported 0.3.0, and existing workspace settings/database hashes were unchanged. A backup of the previous program files is retained under `.build`.

Source tests: full suite 79 passed; after the final device button/audio admission guard, 17 focused connection/classroom tests passed. Real ESP32 Wi-Fi interaction and native screen appearance still require hands-on acceptance testing.
