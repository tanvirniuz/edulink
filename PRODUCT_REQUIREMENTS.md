# EduLink product requirements

Captured from Ahamed Md Tanvir Niuz's instructions on 16 November 2026.
This is the target product, not a claim that the capabilities below are complete.

## Purpose and current hardware

Build a useful classroom teaching system with an installable operator application.
The laptop is the first robot host: its display presents the lesson, its audio
delivers speech, and it runs teaching, records and device coordination. Use the
existing iPhone camera connection as the prototype camera source. Retain the
existing built ESP32 student devices for individual communication. A physical
humanoid body is a later hardware integration, not a prerequisite for this version.
Claims such as human-equivalent teaching or superiority require evaluation and
are not acceptance criteria that software tests alone can establish.

## Intended operator journey

Connection-first requirement (18 November): open a connection screen that starts
the device hub, lists all required ESP32s and admits the teacher only when all
are reachable. Block classroom API actions before admission. Pause on required
device loss and require explicit entry/resume after reconnection. Opening the
connection screen is necessary for the ESP32 to contact the laptop; the process
itself must not exit just because the devices are initially offline.

1. Install EduLink on Windows 11 through a normal setup wizard with Start menu
   entry, uninstaller and clear prerequisite/setup instructions. A recipient must
   not need the developer's project folder, Python installation or credentials.
2. Complete first-run setup and operator sign-in. Distinguish a local teacher
   profile from a real authenticated account; do not present a name form as login.
   Real account recovery/sync requires a separate account-service decision.
3. Select a saved course and topic; set level, objectives, duration and material.
4. Prepare a visually polished lesson with slides and synchronized teaching.
   Preserve the generated content so resuming does not create a different lesson.
5. Review readiness for display, audio, camera and individual student devices.
6. Start the lesson from the operator app. The audience sees the lesson display,
   not teacher controls, student categories, credentials or private records.
7. Teach, show the corresponding slide, handle student interruptions/questions,
   deliver individual device interactions and return to the saved lesson position.
8. Store attendance, questions, answers, evaluations, teacher corrections and
   progress. Use accumulated learning evidence to schedule fair opportunities and
   additional supportive practice. Preserve existing action rules while separating
   the current web controller from legacy attention-weighted ranking behavior.
9. Pause/stop immediately when requested. Recover interrupted classes paused.
10. Show a useful lesson report and retain history for subsequent teaching.

## Performance and observation behavior

Preserve individual feedback, weekly opportunities and additional practice for
students needing support. Existing category thresholds and teacher overrides must
remain explicit and traceable. Unclear/no answers must not become invented scores.
Camera observations can drive optional discreet reminders, including the existing
red LED/vibration behavior, with persistence thresholds and cooldowns. They must
not silently become measures of understanding, intelligence or disciplinary facts.
Retain consent gating in the current controller and non-face attendance options.

## Current gaps found in source inspection

- TeachingBrain produces section titles and spoken text, not a designed persisted
  slide deck coordinated with a dedicated audience presentation view.
- The current desktop shell wraps the local web controller. EduLink.spec excludes
  camera/ML dependencies and therefore does not deliver a full classroom runtime.
- Packaged desktop data defaults beside the executable; an installer must instead
  separate protected installed application assets from writable per-user records.
- No Windows installer definition was found in this inspection.
- Current lesson entry accepts a subject/topic; a reusable course library and
  authenticated operator journey require implementation beyond relabelling.
- Mobile is an Expo companion connecting to the laptop, not an independent robot
  runtime or a verified signed iPhone app.
- Existing Python/mobile tests verify important components, not this entire
  installed teaching experience or classroom effectiveness.

## Delivery order and evidence

1. **Coordinated teaching/display slice:** persisted structured lesson sections,
   presentation content, audience view, synchronized speech/slide progression,
   pause/resume and question interruption. Use a clean presentation template and
   separate operator controls. Validate using synthetic participants and mocked AI
   first, then the user's configured provider/audio with explicit cost awareness.
2. **Operator application:** a consistent professional interface around setup,
   course selection, lesson preparation, live operation and reports. Keep honest
   loading/error states; no fake connections, statistics or finished features.
3. **Portable Windows product:** choose a supported runtime bundle, package all
   needed modules, document model acquisition/terms, move writable data to a user
   directory, add installer/uninstaller and test on a clean Windows user/machine
   without Python. Never bundle the author's .env, Wi-Fi credentials or records.
4. **Devices and classroom acceptance:** test physical audio, attendance, warnings,
   interruptions, reconnects and camera behavior using current components. Improve
   device authentication and acknowledgements before broader classroom use.
5. **Distribution:** only after the above, prepare a download website, versioning,
   update strategy and support documentation. Signing certificates, hosting,
   account services and paid builds need explicit choices; none are purchased here.

First complete experience: install on another Windows machine, configure that
operator's own credentials and devices, choose a course/topic, run a short lesson
with synchronized slides/audio, handle a device question, pause/resume and review
saved synthetic progress. Record failures and limitations. A polished screen or
passing unit suite alone does not satisfy this milestone.

## Boundaries

Keep the GitHub repository private. Preserve local working changes and records.
No public website, cloud account service, paid build or repository upload is
authorized merely by this requirements document. Licensing, student-use review,
ownership and patent decisions remain separate from software implementation.
