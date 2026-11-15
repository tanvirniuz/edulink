# EduLink Windows desktop app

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
existing dashboard inside a native window using pywebview. It has the same Phase 2
features; this packaging change does not add automated teaching or hardware integration.

## Build a double-click executable

```powershell
py -m pip install pyinstaller
py -m PyInstaller --noconfirm --distpath dist --workpath .build/desktop EduLink.spec
```

Output: `dist/EduLink/EduLink.exe`. Keep its `_internal` folder beside it.
**Open EduLink.vbs** supplies the original project directory, so records and keys
stay in their existing locations. Launching the EXE directly uses `data/` and
`.env` beside the EXE; it does not silently copy or migrate the project's records.
You can also explicitly select a workspace:

```powershell
.\dist\EduLink\EduLink.exe --workspace T:\Edulink
```

The bundle includes UI assets and application code, not `.env`, student records,
photos, video, or model weights. It is a control-center build, not a standalone
camera/robot distribution. Future teaching and hardware phases will extend it.
Errors are written to `<workspace>/data/desktop.log` and shown in a startup dialog.

## Test without real records

```powershell
py -m unittest tests.test_desktop tests.test_control_center -v
py desktop.py --db .build/desktop_trial.db
```

Do not enter synthetic participants in your real database.

## Verification on this laptop

The executable built successfully and opened in its own Windows/Edge WebView2
window. The dashboard visibly reported LOCAL · CONNECTED and IDLE using an
isolated empty workspace at `.build/desktop-qa`. Eight desktop/control-center
automated tests passed, including internal server lifecycle and restart checks.
The empty test window is separate from the real records: close it and use
`Open EduLink.vbs` for the original project database. Manual interaction through
every desktop form and physical robot behavior are not yet verified.
