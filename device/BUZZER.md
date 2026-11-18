# Optional 5V passive low-trigger buzzer module

The supplied listing shows four variants. These instructions are only for the
user-selected three-pin **passive module**, labelled GND, I/O, VCC and low-level
trigger. A listing picture does not establish the actual board's component values.
Do not use direct GPIO wiring based solely on those labels.

## Interface (power off while wiring)

### Simple lower-voltage prototype test for the photographed module

The user's actual photo shows an onboard driver component and the Chinese
low-level-trigger label. It does not establish the exact voltage/current ratings
or active/passive variant. A lower-voltage trial avoids a 5V I/O connection:

| Module | Existing classic ESP32 |
| --- | --- |
| GND | GND |
| VCC | 3V3 (not 5V for this direct connection) |
| I/O | GPIO15 |

Use this only with a module that has an onboard driver, as photographed. It may
be quieter or may not operate at 3.3V; that is not a reason to move VCC to 5V with
I/O still attached. If its specification requires 5V, use the interface below.
Connect by printed labels, not jumper colors. Power off before changing wires.
Direct mode uses HIGH to silence the low-trigger input. Keep I/O disconnected
until the correct firmware is loaded. A 10 kohm I/O-to-3V3 pull-up can hold it
silent during reset; never pull it up to 5V in direct mode.

### 5V operation with an additional NPN interface

Use an NPN small-signal transistor such as 2N3904/BC547 as a signal switch,
not as the buzzer's power supply. Identify B/C/E from that exact transistor's
datasheet: different models have different lead orders.

| Connection | Destination |
| --- | --- |
| Module VCC | Regulated 5V supply |
| Module GND | ESP32 GND / supply ground |
| Module I/O | NPN collector |
| NPN emitter | Common GND |
| ESP32 GPIO15 | Through 4.7 kohm resistor to NPN base |
| NPN base | Through 10 kohm resistor to GND |
| Module I/O | Through 10 kohm resistor to module 5V VCC |

The transistor isolates the module's 5V control line from the GPIO. Never connect
5V to an ESP32 GPIO or the 3V3 pin. Use a properly regulated supply; a board's
5V/VIN label is not by itself proof that it supplies regulated 5V. Do not connect
two independent 5V sources together. The existing speaker/amplifier wiring stays.

GPIO15 is unused in this project's classic ESP32 pin map but is a strapping pin:
pulling it low at reset can suppress ROM boot messages. This circuit does pull
it low. It is intended for the existing classic ESP32 prototype, not ESP32-C3/S3
or a generic board. Avoid conflicts with any additional hardware not in this repo.
The direct 3.3V module may bias GPIO15 differently; GPIO15 is still a strapping
pin, not an unrestricted choice for arbitrary ESP32 boards.
Reference: https://docs.espressif.com/projects/esptool/en/latest/esp32/advanced-topics/boot-mode-selection.html

## Enable after checking the circuit

In the existing ignored device_config.h add:

```cpp
#define EDULINK_BUZZER_ENABLED 1
```

The default is the direct 3.3V, active-LOW interface. **Only if using the external
NPN 5V circuit above**, also add `#define EDULINK_BUZZER_EXTERNAL_NPN 1`.
Do not leave the old NPN circuit connected with direct-mode settings.

The sketch defaults this feature off, preserving the current device until wired.
No credentials need changing. Compile/upload the updated sketch AND device_audio.h
with your existing Arduino ESP32 setup. No Python change is needed for buzzer
warnings: the existing warn command drives the timed beeps.

Expected behavior: short 2kHz pulses during the red warning phase, stopped before
recording and speaker playback, and silent during grading. Tone generation uses
hardware PWM rather than delay-based beeping. This does not remove existing
blocking HTTP/playback behavior or establish the cause of the button-1 fault.
The 120ms beep envelope is serviced by the main loop, so a blocking network call
can extend a pulse; this is not a hard real-time duration guarantee.

Compiled successfully on 18 November 2026 for esp32:esp32:esp32 with Arduino-ESP32
3.3.12 and local buzzer support enabled (86% program storage, 15% global RAM).
Not flashed or physically tested in this check: Windows listed only Bluetooth
serial ports, with no identified USB ESP32 port. Compiled firmware embeds local
Wi-Fi settings, so keep the ignored .build binaries private. First test at idle,
then a warning, then button-1 recording AFTER speech ends. Report the OLED/Serial
error if recording fails. If the purchased unit is the ACTIVE module, do not
assume this passive-tone implementation is the correct drive mode.
