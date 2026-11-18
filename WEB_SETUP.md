# Current EduLink web setup

## Question topics in the standalone robot

The updated `main.py` reads the active app lesson (course, topic and current
section) from `data/edulink.db` for questions. The old `data/lesson.txt` is no
longer used automatically. Without an active app lesson or an explicitly selected
standalone topic, automatic quiz questions are skipped. Device warnings remain.

For a standalone device test, choose your topic explicitly:

```powershell
py main.py --demo --no-camera --topic "Physics: electric circuits"
```

Use `--context-db path/to/app.db` if the app uses another database. For intentional
legacy-file operation, use `--lesson-file data/lesson.txt`. Active app lessons
take priority and are read again for each new question. A pending question keeps
its original topic for grading. Restart an already running robot process to load
this change. Do not start a second hub or camera owner alongside the web app;
the app's own device connection already uses its current lesson controller.

Use **Start EduLink Web.cmd** in the project folder, or:

```powershell
py dashboard.py --open-browser
```

The app stays on this laptop at http://127.0.0.1:8090. Keep the terminal running;
Ctrl+C stops it. Startup/runtime logs are in `data/web.log`. No iPhone build or
publishing is involved. Stop the old dashboard process before launching updates.
Only one teaching controller may own a database at once; close a second desktop
or web instance before switching. This prevents duplicate speech and class actions.
The previously packaged EXE has the older code until rebuilt; use this web launcher
for the updated teaching setup.

## First class

1. Student Management: register participants. Optionally assign their existing
   ESP32 device IDs. Face consent is off by default.
2. Robot Status: test AI and laptop speech explicitly. Windows speech uses your
   default output device. The AI test performs one small provider request.
3. Settings: choose laptop speech, monitoring, answer-window duration, and pauses.
4. START → New Class: enter topic, objectives, duration, and optional text material.
5. Prepare class: wait for the AI outline. Errors appear in the live workspace.
6. Record attendance as present for those taking part. Unknown identities are not
   automatically enrolled; device or manual check-in works without face consent.
7. BEGIN CLASS → Open live classroom. The teacher gives short explanations,
   selects present students, asks questions, evaluates confirmed answers, then
   returns to the lesson.
8. Submit typed answers or record audio. Browser audio is transcribed, displayed
   for correction, and **not** graded until you submit it.
9. Ask a student question in the live workspace to interrupt without losing the
   saved lesson section. Pause/end controls remain available.

Provider failures pause the class and preserve the transcript/checkpoint. Fix
the configuration, then resume or prepare again as appropriate. Restarted active
sessions become paused: opening the application never starts speaking by itself.
An unclear answer, failed transcription, or no response is not a zero score.

## Monitoring and devices

Classroom Monitoring → Start camera launches a camera-only worker using the
existing vision engine. Do not also run `main.py` on the same camera. Only active,
consented profile names are used for recognition. Other faces remain unknown.
Face photos are still enrolled through the existing `faces/` workflow; enrolling
consent does not create images. Unknown face images are not saved by the worker.
Press C in the camera window to calibrate. Camera errors are in `data/camera.log`.
Changing consent or enrollment requires a camera restart to refresh its face set.
Stop releases the camera and closes its preview while keeping the vision models
loaded in an idle worker. Start reuses that worker and refreshes consented names.
The first start still loads the models; later starts avoid that delay. Closing the
web server also shuts down the idle worker. The physical stop/start cycle was
verified on this laptop, with fresh frames returning in about one second.

Monitoring can be enabled in Settings. Persistent configured observations are
recorded as uncertain evidence, with a cooldown. Connected devices receive the
existing private warning command. Teachers can dismiss observations. Camera
observations never feed learning-support categories.

EduLink Device Status → Connect student devices starts the existing polling hub
on `EDULINK_ESP_PORT` (default 8080). Stop `main.py` first if it owns that port.
Firmware and the existing WAV/PCM protocol are retained. Device button 3 checks
attendance into the current session. Questions and feedback route to a connected
student device when available; otherwise laptop speech is used. Device recordings
can answer the matching pending question or ask a lesson question.

The existing ESP32 protocol is unauthenticated: use trusted prototype Wi-Fi only.
Authenticated acknowledged firmware messaging is not claimed by this update.

## Scheduling, reviews, and records

Question Scheduler shows planned weekdays, actual weekly opportunities, coverage,
attendance, and a rough time-capacity warning. Present students who have no weekly
opportunity come before repeat practice. Additional practice is weighted by support
category. Unasked students are never marked completed. Plans are indicative rather
than a guarantee that absent students or an overloaded class can all be asked.

Profiles begin UNCLASSIFIED. Absolute categories use scored answers with at least
three observations by default (GREEN >=80%, YELLOW >=50%, RED below 50%). Optional
percentile categories require at least six eligible students. All categories have
recorded reasons; teachers can override them with a reason. A teacher override is
retained rather than overwritten by the next AI answer.

Student Performance allows review of saved AI evaluations. Teacher reviews are
serialized after in-flight grading so AI cannot overwrite them. Student profiles
include category and answer histories. Export answer records from the live workspace.
New tables are additive; original records and legacy tables are retained.

## Verification and remaining physical checks

Automated tests use mocked AI/audio and temporary synthetic records, including
100-student opportunity selection, absent-student return, recovery, review,
observation cooldown, consent, and persistent records. A separate real-provider
smoke check successfully prepared, taught, asked, graded with an explanation,
and ended a synthetic class with physical speech disabled.

The graphical preview was minimized and Computer Use could not inspect it.
Physical camera, browser microphone capture, speaker playback, and ESP32 audio
must still be verified with the actual hardware. These are not reported as tested.

```powershell
py -m unittest tests.test_classroom tests.test_control_center tests.test_phone_api tests.test_desktop -v
```
