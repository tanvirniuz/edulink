# Connect devices before entering EduLink

Version 0.3.0 starts the device hub as part of the app's connection screen, instead
of requiring access to Student Management first. The app must run to receive the
ESP32's polling requests; classroom controls remain locked until the checks pass.

1. Stop main.py and any other hub using port 8080. The app owns the hub now.
2. Connect laptop and ESP32 devices to the same trusted classroom network/hotspot.
3. Open EduLink. The first screen lists the required device IDs and live contact.
4. Confirm DEVICE_ID and SERVER in each board's existing firmware. SERVER must
   use the laptop address and port shown on the connection screen.
5. Wait for every required device to show connected, then choose Enter classroom.
   This does not start teaching. Prepare and begin the lesson separately.

The required list comes from saved connection setup, or existing EDULINK_DEVICES
configuration. If no local mapping exists, the app can reuse just device IDs,
labels and port from the source workspace explicitly selected for its camera
runtime. It does not import API keys, student records or images. Active profile
assignments fill in student routing, without automatically enrolling connection
labels as students. With no configured list, active profile assignments are used.

Use Configure required devices on the connection screen to set the devices needed
for this classroom. Enter one `ID=label` per line and the hub port (usually 8080).
Device IDs must match the firmware, e.g. `dev1`. This does not change the board's
Wi-Fi credentials or SERVER value. Configuration stays in ignored local
`device-connections.json`, outside the installer payload.

## What connected means

It means the known ESP32 has recently contacted this app's hub, not merely that
Windows reports Wi-Fi connected. The app does not claim to verify identical SSIDs.
A reachable local-network connection is the practical test. Connection status
does not establish microphone/speaker/LED/camera health; test those separately.
The existing prototype ESP32 protocol remains unauthenticated.

The current firmware blocks polling during microphone capture/upload and audio
playback. An ordinary contact remains current for 30 seconds; fetched audio has
a bounded playback grace period based on its actual length. Queuing audio alone
does not make an offline board connected. A dropped connection may therefore
take this bounded interval to appear offline.

If a required device drops offline, classroom access locks and active teaching
pauses, retaining lesson position and pending work. Reconnect, enter again, then
explicitly resume; reconnecting never automatically starts speech. Pause/end
remain accepted by the backend even when classroom entry is locked.

If the hub is busy, stop main.py and click Retry device connection. If a board
stays offline, check power, its SERVER address, hotspot connectivity and Windows
Firewall's permission for this app on your trusted private network. No firewall
rule, router forwarding or security setting is changed automatically.

For existing project records use Open EduLink.vbs; the Start-menu installation
uses its separate per-user workspace. Close other controllers before switching.
