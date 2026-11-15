# Run the student device with its own microphone and speaker

This firmware replaces the Stage 2 laptop microphone/speaker path. The laptop still
runs camera analysis, speech recognition, AI and Windows speech synthesis. Audio
travels over the same Wi-Fi hotspot as device commands. No additional TTS account
is required. OpenAI can provide both chat and speech recognition when `OPENAI_API_KEY` is set.
Alternatively, speech recognition uses Groq when `GROQ_API_KEY` is configured, or
local `faster-whisper` when installed.

## Upload once using USB

1. Open `firmware/edulink_device/edulink_device.ino` in Arduino IDE. Keep
   `device_audio.h` in the same folder. Do not upload the old pasted Stage 2 sketch.
2. Select **ESP32 Dev Module** (classic ESP32, not C3/S3), your board's port, and
   a partition scheme containing a filesystem (the default scheme is suitable).
   The project uses the legacy I2S driver available in Arduino-ESP32 2.x/3.x;
   do not mix it with another I2S library in this sketch.
3. Install Adafruit SSD1306 and Adafruit GFX if missing.
4. Copy `device_config.example.h` to `device_config.h` in the sketch folder, then set
   `WIFI_SSID`, `WIFI_PASS`, `SERVER` and `DEVICE_ID` there. The local header is ignored
   by Git; keep your existing header when updating the project.
   SERVER is the laptop's hotspot Wi-Fi IPv4 address, e.g. `http://172.20.10.3:8080`.
   Keep `dev1` as the device ID unless you change the server mapping too.
5. Upload; open Serial Monitor at 115200. Expect `Audio storage ready`,
   `WiFi connected`, and `Robot connected` after Python starts.
6. After uploading, the USB cable can connect to a power bank instead of the laptop.

## Pins (existing wiring)

| Module | ESP32 |
|---|---|
| INMP441 VDD / GND / L/R | 3.3V / GND / GND |
| INMP441 SCK / WS / SD | 32 / 33 / 35 |
| MAX98357A VIN / GND | 5V / GND |
| MAX98357A BCLK / LRC / DIN | 26 / 25 / 27 |
| Speaker | amplifier speaker + and −, neither to ESP32 GND |
| OLED SDA / SCL | 21 / 22 |
| Buttons 1 / 2 / 3 | 18 / 19 / 23; other contact to GND |
| Red / yellow / green / blue / orange LED | 4 / 16 / 17 / 13 / 14; individual resistors |
| Vibration module signal | 5 |

Playback starts at reduced digital volume. The microphone records at most **10 seconds**
and automatically sends at that limit; button 2 sends earlier. Recordings are buffered
in LittleFS to avoid exhausting ESP32 RAM. `LittleFS.begin(true)` may format the device
filesystem if it cannot mount it; do not store unrelated files there.

## Start Python

Connect laptop and device to the same hotspot. In `.env`, set a valid provider key and add:

```dotenv
OPENAI_API_KEY=your_new_key
EDULINK_DEVICES=dev1=Tanvir
EDULINK_ESP_PORT=8080
```

Use your enrolled student's exact name. Start from the project root:

```powershell
python main.py --demo --no-camera
```

Open `http://localhost:8080/teacher`. Confirm dev1 ONLINE, then click
**Test device speakers**. Sound should come from the device. Next press button 1,
speak into the INMP441 for 1–5 seconds, and press button 2. Orange remains on while
waiting; feedback and speech arrive over Wi-Fi. The Python console logs
`[device audio]` or `[device speech]` if a step fails. ESP32 logs the upload HTTP code:
202 means accepted, 409 means busy, and negative codes indicate a connection failure.

## Voice control

With the device online, press button 1, say a command, then press button 2. For example:

- "Turn on the green light" or "turn off all five lights"
- "Play Twinkle Twinkle", "Ode to Joy", or "Mary Had a Little Lamb"

Voice light commands override the normal LED status display until **Reset all devices**
is used. A warning's vibration still works, but its red light can be hidden by a voice
light setting.

Click **Start attendance**, then button 3. Blue lights only after the laptop confirms.
For camera-driven warnings and scheduled questions restart without `--no-camera`.
Green stays on except during the red/vibration warning. Yellow is steady for questions.
No-camera mode supports audio chat and attendance, but does not fabricate attention
or presence for automatic questions. Demo mode resets its demo database on startup.

## Limits of this prototype

- Hardware recording/playback must be verified on the actual board after flashing.
- Playback and HTTP requests block button scanning temporarily. Wait for speech to
  finish before pressing button 1. Keep answers under ten seconds.
- The existing polling server has no authentication. Use a trusted private hotspot;
  do not forward port 8080 to the internet.
- If Wi-Fi works but the server cannot be reached, recheck SERVER after reconnecting
  the laptop, confirm the `.env` mapping, and allow Python through Windows Firewall
  on the trusted network. Do not disable the entire firewall.
- The main Python installation must contain requirements.txt dependencies. Tests can
  be run with `python -m unittest tests.test_wireless_audio -v`.
