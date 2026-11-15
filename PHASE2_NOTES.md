# Phase 2 delivery

Implemented a local teacher control center without altering `main.py`, voice,
vision, the scheduler, or ESP32 firmware behavior.

## Files and responsibilities

* `dashboard.py`: localhost-only application launcher; resolves the database
  relative to the project by default.
* `core/web_app.py`: dashboard routes, input validation boundary, local host
  restrictions, cross-origin mutation protection, and security headers.
* `core/migrations.py`: versioned additive schema for profiles, sessions, and
  attendance. Foreign keys, uniqueness checks, and lookup indexes included.
* `core/db.py`: runs additive migrations on opening an existing Store.
* `core/students.py`: stable profile IDs, explicit consent, duplicate checks,
  device assignment, non-destructive inactivation, and legacy answer retrieval.
* `core/sessions.py`: persistent lesson metadata/material/outline, guarded class
  transitions, a single active-or-paused session, and manual attendance.
* `web/`: responsive dashboard, student records, class wizard, and session controls.
* `tests/test_control_center.py`: temporary-database and local API checks.
* `requirements-dev.txt`, `README.md`: testing dependency and usage instructions.

## Verification

Installed Python 3.13.7 is available with elevated sandbox access, although the
default `python` command is absent from the execution shell PATH.

Six new tests pass. Full discovery: 36 tests, 29 passing, 7 errors in the existing
WebSocket-oriented `test_device_flow.py` against the polling VoiceAgent. These
fail at missing old methods/interfaces; existing tests were not removed or skipped.
JavaScript syntax passed `node --check web/app.js`. A real Uvicorn server started
successfully with `.build/control-center-qa.db`, separate from real records.

Browser verification was blocked: Computer Use could not determine Chrome's
current URL confidently enough to enforce its policy and ended UI automation.
Visual layout and browser interactions therefore remain unverified.

## Remaining integration

The dashboard manages records and preparation. It does not yet operate the
physical robot, report verified hardware readiness, calculate new categories,
generate AI outlines, or create the revised fair question plan. Those are the
next approved development phases. BEGIN CLASS records an active session while
teaching_state remains IDLE until orchestration is connected.

No deployment, GitHub push, destructive migration, or real hardware test was
performed. Test records are isolated from `data/edulink.db`.
