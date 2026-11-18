# EduLink Classroom Preview 0.3.0

Open **EduLink** from the Windows Start menu after installation.

First stop any main.py device hub. The app opens at **Connection check**, starts
its own hub and shows the required ESP32 devices. Put the laptop and devices on
the same trusted network. All required devices must report connected before
**Enter classroom** unlocks the teaching workspace. Configure device IDs/labels
on that screen if needed; each ID and SERVER must match the device firmware.
If a required device disconnects, teaching pauses and must be resumed explicitly.

The app stores local configuration, records and logs in:

`%LOCALAPPDATA%\EduLink`

Its program files normally live separately in:

`%LOCALAPPDATA%\Programs\EduLink`

The uninstaller removes packaged program files and shortcuts; it preserves your
workspace. Back up classroom records before updates. No existing project data is
automatically imported, and no credentials are bundled.

## Initial configuration

Copy `env.example` from the installation directory into the workspace and rename
the copy to `.env`. Enter your own provider key locally and, if needed, your device
mapping. Never send keys in chat or put them in Git. Restart the app after editing.
Close any other teaching controller using the same database before launching.

Select a topic, prepare the class and open **Classroom display**. Preparation
creates saved slide content and narration and may make billed provider requests.
Review the output before teaching. Record attendance before selecting students.

## Current boundaries

Windows 10/11 x64 and Microsoft Edge WebView2 Runtime are required. If WebView2 is
missing, obtain it from Microsoft: https://developer.microsoft.com/microsoft-edge/webview2/
The installer does not bypass Windows security warnings or install prerequisites
silently. This preview is unsigned; public signing and distribution remain later work.

The bundled app has teaching, display, records and ESP32 polling/audio controls.
Camera monitoring can be started from this app after configuring the existing
Python runtime and EduLink source folder under Classroom Monitoring > Camera
runtime setup. Python vision dependencies and local models are still separate. The ESP32 protocol requires
trusted Wi-Fi and is not ready for internet exposure. A physical robot body and
a signed iPhone application are not included.

The workspace configuration is separate from Arduino device_config.h. For a new
classroom, configure the device's network/server address in its own firmware.

Existing project users: `Open EduLink.vbs` still selects that project's workspace.
The installed Start-menu app uses its own workspace; it does not share records
automatically. Do not copy a database while a classroom controller is running.
