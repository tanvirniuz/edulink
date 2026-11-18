# Camera monitoring from the installed desktop app

Version 0.2.1 removes the unconditional EXE camera block. The installed controller
can start/stop the existing local Python camera worker. This is an external-runtime
connection, not a bundled standalone vision distribution.

## This laptop

The configured runtime uses:

- Python: `C:\Users\tanvi\AppData\Local\Programs\Python\Python313\python.exe`
- Camera source/model folder: `T:\Edulink`

Configuration was saved separately for the project workspace and the installed
app workspace at `%LOCALAPPDATA%\EduLink`. It contains paths only; keys and student
data were not copied. Existing runtime configurations are preserved rather than
overwritten. The file is `camera-runtime.json` and is ignored by Git/excluded
from installer payloads.

Close EduLink and install 0.2.1, then reopen it. In **Classroom Monitoring**, use
**Start camera**. Use **Camera runtime setup** if your paths change. That form
does not install dependencies or download models. The selected Python must
already contain the vision dependencies from requirements.txt, and the source
folder must have camera_worker.py, core/vision.py and valid local model files.

An already loaded worker must be shut down by closing the app before changing
runtime paths. Do not run main.py or another camera owner simultaneously.

## Records, images and configuration

The Python worker uses the app's database, consent list and state-output path.
Consented face images come from `<app workspace>/faces`, not an arbitrary source
folder. Models remain in the selected source folder. Thus a new installed
workspace does not silently borrow the developer's student/face data.

Camera input configuration uses the app's environment, then workspace .env, then
source .env as a fallback; existing values take priority. Check EDULINK_CAMERA if
your iPhone/DroidCam connection changes. Do not place credentials in a camera URL
shared in screenshots or Git. Unknown faces are not automatically enrolled.

## What is verified

Synthetic tests cover runtime validation, the frozen-app command, explicit
workspace separation, failure reporting and external Python environment cleanup.
The packaged diagnostic can additionally check launching the actual configured
worker with --help without opening a camera:

```powershell
EduLink.exe --workspace path\to\isolated-workspace --verify report.json --verify-camera
```

That workspace needs its own camera-runtime.json pointing to the installed
Python/source. This verifies process startup, not physical capture, recognition
accuracy or warning delivery. Physical iPhone/camera operation still needs a test
on the device. Full camera-runtime installation on a clean PC remains future work.

The 0.2.1 installer and installed EXE passed this help-only worker check on
18 November 2026. The project package used by Open EduLink.vbs was also updated;
the already-running installed 0.2.0 process was left untouched.
