# Repository preparation record — 15 November 2026

This is a historical preparation record. The repository has since been uploaded
to https://github.com/tanvirniuz/edulink and verified Private, with commit b11d64e.
See PROJECT_STATUS.md for subsequent software/model checks and repaired issues;
the missing dependencies and empty model observations below describe the earlier
inspection, not the current main Python installation.

## Local state and scope

Started from an initialized Git repository with no commits, no remotes and all
source untracked. No applicable AGENTS.md was found in the workspace. Existing
Git author configuration was retained. No existing history needed secret removal.
No local files were deleted, no history rewritten and no application redesign made.

README now describes the current web/polling implementation separately from
legacy clients. Requirements and mobile lockfile were preserved. Added scoped
copyright, third-party review and model inventory. Confidential IP questions
are only in ignored `.local-private/IP_REVIEW.md`.

## Credentials and exclusions

Hardcoded Groq/Gemini credentials were removed from robot_agent.py,
voice_brain.py, archive/check_groq.py, archive/check_api.py and
archive/google_lens_vision.py. They now read root .env via python-dotenv.
Original copies remain under ignored .local-private/; .env was not overwritten.
If a legacy script used a different account, choose its appropriate key in your
local environment before running it. The firmware's Wi-Fi/server/device settings
were moved unchanged to ignored device_config.h; a placeholder header is included.
Credentials appeared during initial terminal inspection. Rotate affected API
credentials and Wi-Fi password through their owners' normal settings before
further use; update local configuration yourself. No values are recorded here.

Excluded local databases and student data (`data/`, `faces/`, root classroom state
and learning CSV), recordings, dependencies, environments, caches, build output,
editor settings, partial browser downloads, model binaries and empty shell
artifacts. Ignored directories were reviewed: models/ and weights/ hold downloaded
binaries, data/ and faces/ hold private runtime material, .build/ and dist/ hold
build/tool output, and mobile/node_modules/ is installed dependencies. No required
application source was intentionally excluded. mobile/assets/icon.png is included;
its ownership remains unverified. Model files require license/provenance review.
No LFS or paid storage was enabled. No project source was sent to a scanner or
public service; web lookups used only general licensing/patent questions.

## Validation actually performed

- Mobile transport tests: 3 passed using the existing Node 22 helper.
- Python unittest discovery: 24 test entries, 14 errors (10 passed); missing
  starlette, numpy, websockets and openai prevented substantial coverage. This
  environment is not a verified complete installation. Detailed output is local
  in `.local-private/python-tests.log`.
- Local staged-file credential matching against preserved secret literals,
  common token/private-key patterns, private-path exclusions and size checks.
  This is a local heuristic review, not a guarantee no secret exists.
- Python AST parsing: 58 source files parsed; device/sim_device.py has an existing
  unterminated string at line 96. Retained unchanged because it is unrelated to
  repository preparation; the legacy simulator cannot run until repaired.
- Git whitespace check found pre-existing trailing whitespace in firmware and
  several older Python files; no broad formatting changes were made.
- models/yunet.onnx is empty. Camera startup needs a valid compatible model.
- No live AI calls, physical hardware tests, Arduino compilation or iOS build.

## Remote status

GitHub CLI was not found and Git Credential Manager listed no authenticated
GitHub accounts. The available GitHub integration was not connected at the last
check. No repository was created, no remote was configured and nothing was
uploaded. Account and private destination must be verified after authentication.
Prefer an empty private `edulink` repository; do not overwrite conflicting content.

Ultralytics licensing and all model provenance, contributor rights, employer/
school assignments, possible disclosure dates and patent advice remain open.
This work grants no patent status and performs no filing.
