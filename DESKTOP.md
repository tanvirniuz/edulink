# EduLink Windows desktop app

Camera update 0.2.1 connects the packaged controller to a configured external
Python vision worker. See [camera runtime setup](device/CAMERA_RUNTIME.md).
The prior unconditional EXE camera block is removed. The vision dependencies and
models still need to exist locally; they are not bundled by the setup package.

Double-click **Open EduLink.vbs** in the project folder after building the app.
It opens EduLink in its own window, starts its internal localhost server on an
available port, and uses this project's existing `data/edulink.db` and `.env`.
No browser tab, terminal command, or separate dashboard process is required.
Closing the window shuts down its server. The browser dashboard can still run
separately if needed; the desktop app does not depend on port 8090.

## Run from Python

```powershell
py -m pip install -r requirements-desktop.txt
py desktop.py
```

Requires Windows and Microsoft Edge WebView2 Runtime. The desktop UI reuses the
existing dashboard inside a native window using pywebview. The current rebuild
includes the teaching controller, saved AI slides/narration, classroom display,
student-device controls and AI-provider error/retry fixes. It is not a Windows
installer or a full bundled camera runtime.

## Build a double-click executable

For a normal Windows setup wizard, see [installer/README.md](installer/README.md).
The setup package is `dist/installer/EduLink-Setup-0.2.0.exe`, generated separately
from this executable build. The 17 November package passed disposable installation,
installed-app API checks and uninstall/data-preservation checks.

```powershell
py -m pip install pyinstaller
py -m PyInstaller --noconfirm --distpath dist --workpath .build/desktop EduLink.spec
```

Output: `dist/EduLink/EduLink.exe`. Keep its `_internal` folder beside it.
**Open EduLink.vbs** supplies the original project directory, so records and keys
stay in their existing locations. The installer-ready EXE defaults to the separate
`%LOCALAPPDATA%\EduLink` workspace; it does not silently copy or migrate project records.
You can also explicitly select a workspace:

```powershell
.\dist\EduLink\EduLink.exe --workspace T:\Edulink
```

The bundle includes UI assets and application code, not `.env`, student records,
photos, video, or model weights. It is a control-center build, not a standalone
camera/robot distribution. Camera monitoring still requires the Python web app;
the packaged app reports this limitation when camera start is requested.
Errors are written to `<workspace>/data/desktop.log` and shown in a startup dialog.

## Test without real records

```powershell
py -m unittest tests.test_desktop tests.test_control_center -v
py desktop.py --db .build/desktop_trial.db
```

Do not enter synthetic participants in your real database.

## Verification on this laptop

### Desktop update — 17 November 2026

The rebuild is staged separately before replacing `dist/EduLink`. The previous
package is retained under `.build/desktop-backup-*` when the replacement is
installed. The launcher path stays the same and continues using this project's
existing `.env` and records. No credentials, records or models are packaged.

The 17 November rebuild was completed and placed at `dist/EduLink/EduLink.exe`.
The installed executable hash matches the staged, verified build. Fifteen
desktop/presentation/provider tests passed. The frozen EXE's offline check exited
successfully with HTTP 200 for dashboard, display, both state APIs and display
JS/CSS; the OpenAI SDK and pywebview imports also passed. Package scanning found
no environment files, local databases/keys, recordings or model weights. Native
window interaction, physical audio/devices and camera are not covered by that check.

The packaged application supports an offline diagnostic mode:

```powershell
.\dist\EduLink\EduLink.exe --workspace .build\desktop-qa --verify .build\desktop-qa\verification.json
```

Use an isolated workspace for this check. It starts its own local server, checks
the dashboard/display/API/assets and provider/renderer imports, writes a report
and exits without opening a window or making an AI call. It does not validate
actual speaker/camera/device behavior.

### Historical first build

The executable built successfully and opened in its own Windows/Edge WebView2
window. The dashboard visibly reported LOCAL · CONNECTED and IDLE using an
isolated empty workspace at `.build/desktop-qa`. Eight desktop/control-center
automated tests passed, including internal server lifecycle and restart checks.
The empty test window is separate from the real records: close it and use
`Open EduLink.vbs` for the original project database. Manual interaction through
every desktop form and physical robot behavior are not yet verified.
