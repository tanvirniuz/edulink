#include <WiFi.h>
#include <HTTPClient.h>
#include <Wire.h>
#include <Adafruit_GFX.h>
#include <Adafruit_SSD1306.h>
#include "device_config.h"
#include <esp_arduino_version.h>
// ============================
#define SIMULATE_BRAIN false                
#define GRADING_TIMEOUT_S 120                 
#define VIB_ACTIVE_HIGH true                 
#define BLINK_MS 300                         
#define ATTEND_SECONDS 20
#define QUESTION_SECONDS 45

// Optional passive module powered at 3.3V, directly controlled active LOW.
// See device/BUZZER.md. Never wire a 5V-powered I/O directly to GPIO.
#ifndef EDULINK_BUZZER_ENABLED
#define EDULINK_BUZZER_ENABLED 0
#endif
#define BUZZER_PIN 15
bool buzzerPulse = false;
bool buzzerReady = false;
unsigned long buzzerStarted = 0;
#ifndef EDULINK_BUZZER_EXTERNAL_NPN
#define EDULINK_BUZZER_EXTERNAL_NPN 0
#endif

void writeBuzzerDuty(uint32_t duty) {
#if EDULINK_BUZZER_ENABLED
  if (!buzzerReady) return;
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(BUZZER_PIN, duty);
#else
  ledcWrite(0, duty);
#endif
#endif
}

void stopWarningBuzzer() {
#if EDULINK_BUZZER_ENABLED
  writeBuzzerDuty(EDULINK_BUZZER_EXTERNAL_NPN ? 0 : 255);
#endif
  buzzerPulse = false;
}

void updateWarningBuzzer(bool on) {
#if EDULINK_BUZZER_ENABLED
  if (on && !buzzerPulse) {
    writeBuzzerDuty(128); // 2kHz, 50% PWM for the passive buzzer.
    buzzerStarted = millis();
    buzzerPulse = true;
  } else if (on && buzzerPulse && millis() - buzzerStarted >= 120) {
    writeBuzzerDuty(EDULINK_BUZZER_EXTERNAL_NPN ? 0 : 255);
  } else if (!on && buzzerPulse) {
    stopWarningBuzzer();
  }
#endif
}

// ---------------- pins
#define BTN1_PIN 18
#define BTN2_PIN 19
#define BTN3_PIN 23
#define LED_RED 4
#define LED_YEL 16
#define LED_GRN 17
#define LED_BLU 13
#define LED_ORG 14
#define VIB_PIN 5
const int ledPins[5] = {LED_RED, LED_YEL, LED_GRN, LED_BLU, LED_ORG};
int8_t manualLed[5] = {-1, -1, -1, -1, -1};

Adafruit_SSD1306 display(128, 64, &Wire, -1);
bool oledOk = false;
bool serverOk = false;
int failCount = 0;
unsigned long lastPoll = 0, lastWifiTry = 0;
int btnQueue[6]; int btnQueued = 0;

// ---------------- device state
bool warnActive = false;      unsigned long warnEnd = 0;
bool asking = false;          unsigned long askEnd = 0;       // yellow
bool micOn = false;
bool grading = false;         unsigned long gradingEnd = 0;   // orange
bool attPending = false;      unsigned long attEnd = 0;
bool present = false;                                         // blue
String statusText = "READY";
String bodyText = "Ready. Press button 1 to ask the robot.";

// vibration pulses (attendance missed = 3 pulses)
int pulsesLeft = 0; bool pulseOn = false; unsigned long pulseT = 0;

// text paging on the OLED
#define COLS 21
#define LINES_PER_PAGE 6
#define MAX_LINES 40
String lines[MAX_LINES];
int nLines = 0, page = 0;
unsigned long pageStart = 0, lastDraw = 0;
String wrappedFor = "";

void pressButton(int b);
void updateOutputs(unsigned long now);
void drawScreen(unsigned long now);
void queueBtn(int b) { if (btnQueued < 6) btnQueue[btnQueued++] = b; }

// ---------------- helpers
String cleanText(String t) {
  String out = "";
  for (unsigned i = 0; i < t.length() && out.length() < 150; i++)
    out += (t[i] >= 32 && t[i] < 127) ? t[i] : '?';          // the OLED font is ASCII only
  return out;
}

void setVib(bool on) { digitalWrite(VIB_PIN, (on == VIB_ACTIVE_HIGH) ? HIGH : LOW); }

void startPulses(int n) { pulsesLeft = n; pulseOn = false; pulseT = millis(); }

bool pulseState(unsigned long now) {
  if (pulsesLeft <= 0 && !pulseOn) return false;
  if ((long)(now - pulseT) >= 0) {
    if (!pulseOn) { pulseOn = true; pulseT = now + 350; }               // buzz
    else          { pulseOn = false; pulsesLeft--; pulseT = now + 300; } // pause
  }
  return pulseOn;
}

void show(const String& status, const String& body) {
  statusText = status;
  bodyText = cleanText(body);
}

#include "device_audio.h"

void setManualLed(const String& command) {
  int split = command.indexOf(':');
  if (split < 1) { show("LIGHT ERROR", "Use a color and on/off."); return; }
  String target = command.substring(0, split);
  String action = command.substring(split + 1);
  if (action != "on" && action != "off") {
    show("LIGHT ERROR", "Use on or off."); return;
  }
  int value = action == "on" ? 1 : 0;
  if (target == "all") {
    for (int i = 0; i < 5; i++) manualLed[i] = value;
  } else {
    const char* names[5] = {"red", "yellow", "green", "blue", "orange"};
    int index = -1;
    for (int i = 0; i < 5; i++) {
      if (target == names[i]) { index = i; break; }
    }
    if (index < 0) { show("LIGHT ERROR", "Unknown light color."); return; }
    manualLed[index] = value;
  }
  show("LIGHTS", target == "all" ? "All five lights set by voice." : target + " light set by voice.");
}

// ---------------- laptop commands
void applyCommand(const String& c, int s, const String& t) {
  unsigned long now = millis();
  if (c == "play") { playDeviceAudio(t);
  } else if (c == "led") {
    setManualLed(t);
  } else if (c == "present") { attPending = false; present = true; show("PRESENT", "Attendance confirmed.");
  } else if (c == "warn") {                                   // red blink + vibration
    warnActive = true;
    warnEnd = now + (unsigned long)(s > 0 ? s : 10) * 1000UL;
    show("WARNING", "Please focus on the lesson!");
  } else if (c == "unwarn") {
    warnActive = false;
    show("READY", "Ready. Press button 1 to ask the robot.");
  } else if (c == "ask") {                             // yellow ON until the student answers
    warnActive = false;
    asking = true;
    grading = false;
    askEnd = now + (unsigned long)QUESTION_SECONDS * 1000UL;
    show("QUESTION", t.length() ? t : "What is photosynthesis?");
  } else if (c == "attend") {                          // attendance call
    attPending = true;
    present = false;
    attEnd = now + (unsigned long)(s > 0 ? s : ATTEND_SECONDS) * 1000UL;
    show("ATTENDANCE", "Attendance! Press button 3 now.");
  } else if (c == "feedback") {                        // robot's feedback: orange and yellow off
    grading = false;
    asking = false;
    show("FEEDBACK", t.length() ? t : "Good answer!");
  } else if (c == "msg") {
    show("MESSAGE", t);
  } else if (c == "reset") {
    recording.close(); stopI2S(); btnQueued = 0;
    warnActive = asking = micOn = grading = attPending = present = false;
    for (int i = 0; i < 5; i++) manualLed[i] = -1;
    pulsesLeft = 0; pulseOn = false;
    show("READY", "Ready. Press button 1 to ask the robot.");
  }
}

// ---------------- buttons
void pressButton(int b) {
  unsigned long now = millis();
  Serial.printf("Button %d\n", b);
  if (b == 1) {                                        // microphone ON
    if (grading) { show("WAIT", "Please wait for the robot's feedback."); return; }
    if (micOn) return;
    if (!startDeviceMic()) return;
    micOn = true;
    if (asking) askEnd = now + (unsigned long)QUESTION_SECONDS * 1000UL;
    show("MIC ON", "Speak now. Press button 2 when you have finished.");
  } else if (b == 2) {                                 // microphone OFF = answer sent
    if (!micOn) { show("PRESS 1 FIRST", "Press button 1, then speak, then press button 2."); return; }
    micOn = false;
    asking = false;
    grading = true;
    show("SENDING", "Sending your recording...");
    updateOutputs(millis());
    drawScreen(millis());
    if (!uploadDeviceMic()) { asking = false; grading = false; return; }
    asking = false;                                    // yellow off
    grading = true;                                    // orange on
    gradingEnd = millis() + (unsigned long)GRADING_TIMEOUT_S * 1000UL;
    show("GRADING", "Checking your answer...");
  } else if (b == 3) {                                 // attendance
    if (attPending) {
      attPending = false;
      present = false;                                 // wait for server acknowledgement
      queueBtn(3);
      show("SENDING", "Waiting for attendance confirmation...");
    } else if (present) {
      show("PRESENT", "You are already marked present.");
    } else {
      show("NO CALL", "There is no attendance call right now.");
    }
  }
}

bool lastBtn[3] = {HIGH, HIGH, HIGH};
unsigned long lastPress[3] = {0, 0, 0};

void readButtons(unsigned long now) {
  const int pins[3] = {BTN1_PIN, BTN2_PIN, BTN3_PIN};
  for (int i = 0; i < 3; i++) {
    bool v = digitalRead(pins[i]);
    if (lastBtn[i] == HIGH && v == LOW && now - lastPress[i] > 250) {
      lastPress[i] = now;
      pressButton(i + 1);
    }
    lastBtn[i] = v;
  }
}

// ---------------- timers and outputs
void updateLogic(unsigned long now) {
  if (warnActive && (long)(now - warnEnd) >= 0) {
    warnActive = false;
    show("READY", "Ready. Press button 1 to ask the robot.");
  }
  if (attPending && (long)(now - attEnd) >= 0) {       // attendance missed -> vibrate 3 times
    attPending = false;
    present = false;
    startPulses(3);
    show("ABSENT?", "Attendance missed! Please tell your teacher.");
  }
  if (asking && !micOn && !grading && (long)(now - askEnd) >= 0) {
    asking = false;
    show("NO ANSWER", "Time is up. The robot will ask again later.");
  }
  if (grading && (long)(now - gradingEnd) >= 0) {
    grading = false;
    if (SIMULATE_BRAIN) show("FEEDBACK", "Test feedback: well done!");
    else show("NO REPLY", "The robot did not answer. Press button 1 to try again.");
  }
}

void updateOutputs(unsigned long now) {
  bool blinkOn = ((now / BLINK_MS) % 2) == 0;
  int statusLed[5] = {
    (warnActive && blinkOn) ? 1 : 0,
    asking ? 1 : 0,
    warnActive ? 0 : 1,
    present ? 1 : 0,
    grading ? 1 : 0
  };
  for (int i = 0; i < 5; i++)
    digitalWrite(ledPins[i], (manualLed[i] >= 0 ? manualLed[i] : statusLed[i]) ? HIGH : LOW);
  bool vib = (warnActive && blinkOn) || pulseState(now);   // red + vibration together
  setVib(vib);
  updateWarningBuzzer(warnActive && blinkOn && !micOn && !grading);
}

// ---------------- OLED
void pushLine(const String& s) { if (nLines < MAX_LINES) lines[nLines++] = s; }

void wrapText(const String& t) {
  nLines = 0;
  String cur = "", word = "";
  int n = t.length();
  for (int i = 0; i <= n; i++) {
    char ch = (i < n) ? t[i] : ' ';
    if (ch == ' ' || ch == '\n') {
      if (word.length() > 0) {
        while ((int)word.length() > COLS) {
          if (cur.length() > 0) { pushLine(cur); cur = ""; }
          pushLine(word.substring(0, COLS));
          word = word.substring(COLS);
        }
        if (cur.length() == 0) cur = word;
        else if ((int)(cur.length() + 1 + word.length()) <= COLS) cur += " " + word;
        else { pushLine(cur); cur = word; }
        word = "";
      }
      if (ch == '\n') { pushLine(cur); cur = ""; }
    } else {
      word += ch;
    }
  }
  if (cur.length() > 0) pushLine(cur);
}

void drawScreen(unsigned long now) {
  if (!oledOk) return;
  if (bodyText != wrappedFor) {                        // new text: re-wrap and start at page 1
    wrappedFor = bodyText;
    wrapText(bodyText);
    page = 0;
    pageStart = now;
  }
  int pages = (nLines + LINES_PER_PAGE - 1) / LINES_PER_PAGE;
  if (pages > 1 && now - pageStart >= 3000) { page = (page + 1) % pages; pageStart = now; }

  display.clearDisplay();
  display.setTextSize(1);
  display.setTextColor(SSD1306_WHITE);
  display.setCursor(0, 0);
  display.print("EduLink");
  if (micOn) { display.setCursor(128 - 36, 0); display.print("MIC ON"); }
  else if (present) { display.setCursor(128 - 42, 0); display.print("PRESENT"); }

  String st = statusText;
  if (attPending) {
    long left = (long)(attEnd - now) / 1000 + 1;
    st = "ATTENDANCE " + String(left > 0 ? left : 0) + "s";
  }
  display.setCursor(0, 8);
  display.print(st);
  if (!serverOk) {
    display.setCursor(128 - 42, 8);
    display.print("OFFLINE");
  } else if (pages > 1) {
    char b[24];
    snprintf(b, sizeof(b), "%d/%d", page + 1, pages);
    display.setCursor(128 - 6 * strlen(b), 8);
    display.print(b);
  }
  display.drawFastHLine(0, 15, 128, SSD1306_WHITE);
  for (int i = 0; i < LINES_PER_PAGE; i++) {
    int idx = page * LINES_PER_PAGE + i;
    if (idx >= nLines) break;
    display.setCursor(0, 16 + 8 * i);
    display.print(lines[idx]);
  }
  display.display();
}

// ---------------- WiFi link to the laptop
bool httpGet(const String& path, String& out) {
  if (WiFi.status() != WL_CONNECTED) return false;
  HTTPClient http;
  http.setConnectTimeout(1000);
  http.setTimeout(1500);
  if (!http.begin(String(SERVER) + path)) return false;
  int code = http.GET();
  bool ok = (code == 200);
  static unsigned long lastError = 0;
  if (!ok && (lastError == 0 || millis() - lastError >= 5000)) {
    lastError = millis();
    Serial.printf("Server request failed: %s%s HTTP=%d (%s)\n", SERVER, path.c_str(),
                  code, code < 0 ? HTTPClient::errorToString(code).c_str() : "server response");
  }
  if (ok) out = http.getString();
  http.end();
  return ok;
}

void connectWifi() {
  if (oledOk) {
    display.clearDisplay(); display.setTextColor(SSD1306_WHITE); display.setTextSize(1);
    display.setCursor(0, 0); display.print("EduLink");
    display.setCursor(0, 16); display.print("Connecting to WiFi...");
    display.display();
  }
  WiFi.mode(WIFI_STA);
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  unsigned long t0 = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - t0 < 15000) delay(250);
  Serial.println(WiFi.status() == WL_CONNECTED ? "WiFi connected" : "WiFi failed");
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print("ESP32 IP: "); Serial.println(WiFi.localIP());
    Serial.print("Subnet: "); Serial.println(WiFi.subnetMask());
    Serial.print("Gateway: "); Serial.println(WiFi.gatewayIP());
    Serial.print("Laptop server: "); Serial.println(SERVER);
  }
}

void handleLine(const String& line) {                  // cmd|seconds|text
  int i1 = line.indexOf('|');
  int i2 = line.indexOf('|', i1 + 1);
  if (i1 < 0 || i2 < 0) return;
  String cmd = line.substring(0, i1);
  int secs = line.substring(i1 + 1, i2).toInt();
  String text = line.substring(i2 + 1);
  Serial.println("cmd: " + line);
  applyCommand(cmd, secs, cleanText(text));
}

void networkStep(unsigned long now) {
  if (WiFi.status() != WL_CONNECTED) {
    serverOk = false;
    if (now - lastWifiTry > 8000) { lastWifiTry = now; WiFi.disconnect(); WiFi.begin(WIFI_SSID, WIFI_PASS); }
    return;
  }
  String dummy;
  while (btnQueued > 0) {                              // report button presses first
    if (!httpGet(String("/dev/btn?id=") + DEVICE_ID + "&b=" + btnQueue[0], dummy)) { failCount++; btnQueued = 0; break; }
    for (int i = 1; i < btnQueued; i++) btnQueue[i - 1] = btnQueue[i];
    btnQueued--;
  }
  if (now - lastPoll < 300) return;
  lastPoll = now;
  String payload;
  if (!httpGet(String("/dev/poll?id=") + DEVICE_ID, payload)) {
    if (++failCount >= 3) serverOk = false;
    return;
  }
  failCount = 0;
  if (!serverOk) { serverOk = true; Serial.println("Robot connected"); }
  int start = 0;
  while (start < (int)payload.length()) {
    int nl = payload.indexOf('\n', start);
    if (nl < 0) nl = payload.length();
    String line = payload.substring(start, nl);
    line.trim();
    if (line.length() > 0) handleLine(line);
    start = nl + 1;
  }
}

// ---------------- start-up check: every light and the motor, one by one
void selfTest() {
  for (int i = 0; i < 5; i++) {
    digitalWrite(ledPins[i], HIGH);
    if (oledOk) {
      display.clearDisplay(); display.setTextColor(SSD1306_WHITE); display.setTextSize(1);
      display.setCursor(0, 0); display.print("EduLink self-test");
      display.setCursor(0, 20); display.print("Light ");
      display.print(i + 1); display.print(" of 5");
      display.display();
    }
    delay(250);
    digitalWrite(ledPins[i], LOW);
  }
  setVib(true); delay(250); setVib(false);
}

void setup() {
  Serial.begin(115200);
#if EDULINK_BUZZER_ENABLED
  digitalWrite(BUZZER_PIN, EDULINK_BUZZER_EXTERNAL_NPN ? LOW : HIGH);
  pinMode(BUZZER_PIN, OUTPUT);
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  buzzerReady = ledcAttach(BUZZER_PIN, 2000, 8);
#else
  buzzerReady = ledcSetup(0, 2000, 8) > 0;
  if (buzzerReady) ledcAttachPin(BUZZER_PIN, 0);
#endif
  stopWarningBuzzer();
  if (!buzzerReady) Serial.println("Buzzer PWM setup failed");
#endif
  pinMode(BTN1_PIN, INPUT_PULLUP);
  pinMode(BTN2_PIN, INPUT_PULLUP);
  pinMode(BTN3_PIN, INPUT_PULLUP);
  for (int i = 0; i < 5; i++) { pinMode(ledPins[i], OUTPUT); digitalWrite(ledPins[i], LOW); }
  pinMode(VIB_PIN, OUTPUT);
  setVib(false);

  Wire.begin(21, 22);
  Wire.setClock(400000);
  oledOk = display.begin(SSD1306_SWITCHCAPVCC, 0x3C);
  if (!oledOk) Serial.println("OLED not found - check SDA/SCK wires");

  audioReady = LittleFS.begin(true);
  Serial.println(audioReady ? "Audio storage ready" : "LittleFS mount failed");
  selfTest();

  connectWifi();
}

void loop() {
  unsigned long now = millis();
  if (!micOn) networkStep(now);
  now = millis();
  readButtons(now);
  captureDeviceMic();
  updateLogic(now);
  updateOutputs(now);
  if (now - lastDraw >= 150) { lastDraw = now; drawScreen(now); }
  delay(2);
}
