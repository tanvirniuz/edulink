// Classic ESP32 Dev Module, Arduino-ESP32 2.x/3.x (legacy I2S driver).
// INMP441: BCLK=32 WS=33 DATA=35 L/R=GND. MAX98357A: BCLK=26 WS=25 DIN=27.
#include <driver/i2s.h>
#include <LittleFS.h>

bool audioReady = false, i2sActive = false;
File recording;
uint32_t recordedBytes = 0;
const uint32_t MAX_AUDIO_BYTES = 16000 * 2 * 10; // ten seconds, stored in flash
unsigned long lastMicDebug = 0;

void stopI2S() {
  if (i2sActive) { i2s_driver_uninstall(I2S_NUM_0); i2sActive = false; }
}

bool beginI2S(bool input) {
  stopI2S();
  i2s_config_t cfg = {};
  cfg.mode = (i2s_mode_t)(I2S_MODE_MASTER | (input ? I2S_MODE_RX : I2S_MODE_TX));
  cfg.sample_rate = 16000;
  cfg.bits_per_sample = input ? I2S_BITS_PER_SAMPLE_32BIT : I2S_BITS_PER_SAMPLE_16BIT;
  cfg.channel_format = input ? I2S_CHANNEL_FMT_ONLY_LEFT : I2S_CHANNEL_FMT_RIGHT_LEFT;
  cfg.communication_format = I2S_COMM_FORMAT_STAND_I2S;
  cfg.intr_alloc_flags = ESP_INTR_FLAG_LEVEL1;
  cfg.dma_buf_count = 4;
  cfg.dma_buf_len = 256;
  cfg.tx_desc_auto_clear = true;
  if (i2s_driver_install(I2S_NUM_0, &cfg, 0, NULL) != ESP_OK) return false;
  i2sActive = true;
  i2s_pin_config_t pins = {};
  pins.mck_io_num = I2S_PIN_NO_CHANGE;
  pins.bck_io_num = input ? 32 : 26;
  pins.ws_io_num = input ? 33 : 25;
  pins.data_out_num = input ? I2S_PIN_NO_CHANGE : 27;
  pins.data_in_num = input ? 35 : I2S_PIN_NO_CHANGE;
  if (i2s_set_pin(I2S_NUM_0, &pins) != ESP_OK) { stopI2S(); return false; }
  return true;
}

void wavHeader(File &f, uint32_t bytes) {
  uint8_t h[44] = {'R','I','F','F',0,0,0,0,'W','A','V','E','f','m','t',' ',
    16,0,0,0,1,0,1,0,0x80,0x3e,0,0,0,0x7d,0,0,2,0,16,0,'d','a','t','a',0,0,0,0};
  uint32_t size = bytes + 36;
  memcpy(h + 4, &size, 4); memcpy(h + 40, &bytes, 4);
  f.seek(0); f.write(h, sizeof(h));
}

bool startDeviceMic() {
  stopWarningBuzzer();
  if (!audioReady || !serverOk || WiFi.status() != WL_CONNECTED) {
    show("NOT READY", "Check WiFi/server and LittleFS in Serial Monitor."); return false;
  }
  recording = LittleFS.open("/answer.wav", "w");
  if (!recording) {
    Serial.println("INMP441 recording failed: cannot open LittleFS file");
    show("MIC ERROR", "Cannot open recording storage."); return false;
  }
  if (!beginI2S(true)) {
    Serial.println("INMP441 I2S setup failed; check I2S pins and ESP32 board type");
    recording.close(); show("MIC ERROR", "Check INMP441 pins 32,33,35 and 3.3V."); return false;
  }
  recordedBytes = 0; wavHeader(recording, 0);
  lastMicDebug = millis();
  Serial.println("INMP441 recording started; speak, then press button 2");
  return true;
}

void captureDeviceMic() {
  if (!micOn || !recording) return;
  int32_t samples[256]; size_t got = 0;
  esp_err_t result = i2s_read(I2S_NUM_0, samples, sizeof(samples), &got, pdMS_TO_TICKS(20));
  if (result != ESP_OK) {
    Serial.printf("INMP441 I2S read failed: %s\n", esp_err_to_name(result));
    return;
  }
  if (got == 0) return;
  int16_t pcm[256];
  size_t count = min(got / 4, (size_t)((MAX_AUDIO_BYTES - recordedBytes) / 2));
  int32_t peak = 0;
  for (size_t i = 0; i < count; i++) {
    int32_t value = samples[i] >> 14;
    pcm[i] = (int16_t)constrain(value, -32768, 32767);
    int32_t magnitude = abs((int32_t)pcm[i]);
    if (magnitude > peak) peak = magnitude;
  }
  if (recording.write((uint8_t*)pcm, count * 2) != count * 2) {
    Serial.println("INMP441 recording failed: LittleFS write error");
    micOn = false; recording.close(); stopI2S(); show("STORAGE ERROR", "Recording failed."); return;
  }
  recordedBytes += count * 2;
  if (millis() - lastMicDebug >= 1000) {
    Serial.printf("INMP441 capture: peak=%ld/32768, total=%lu bytes\n",
                  (long)peak, (unsigned long)recordedBytes);
    lastMicDebug = millis();
  }
  if (recordedBytes >= MAX_AUDIO_BYTES) pressButton(2);
}

bool uploadDeviceMic() {
  stopI2S();
  if (!recording) return false;
  wavHeader(recording, recordedBytes); recording.close();
  if (recordedBytes < 16000 * 2 / 2) { show("TOO SHORT", "Press 1 and speak for at least half a second."); return false; }
  File input = LittleFS.open("/answer.wav", "r");
  HTTPClient http;
  http.setConnectTimeout(2000); http.setTimeout(15000);
  if (!http.begin(String(SERVER) + "/dev/audio?id=" + DEVICE_ID)) { input.close(); return false; }
  http.addHeader("Content-Type", "audio/wav");
  int code = http.sendRequest("POST", &input, input.size());
  Serial.printf("INMP441 upload: %lu bytes, HTTP %d\n",
                (unsigned long)input.size(), code);
  if (code != 202 && code > 0) Serial.println(http.getString());
  http.end(); input.close(); LittleFS.remove("/answer.wav");
  if (code != 202) { show("UPLOAD FAILED", "Robot busy or offline. Press 1 to retry."); return false; }
  return true;
}

void playDeviceAudio(const String &token) {
  if (micOn) return; // Do not interrupt a student's recording.
  stopWarningBuzzer();
  HTTPClient http; http.setConnectTimeout(2000); http.setTimeout(5000);
  if (!http.begin(String(SERVER) + "/dev/speech?id=" + DEVICE_ID + "&token=" + token)) return;
  int code = http.GET();
  if (code != 200 || !beginI2S(false)) {
    http.end(); show("SPEAKER ERROR", "Cannot download or play speech."); return;
  }
  WiFiClient *stream = http.getStreamPtr();
  int remaining = http.getSize();
  int16_t mono[256], stereo[512];
  unsigned long lastData = millis();
  while (remaining > 0 && millis() - lastData < 5000) {
    if (!stream->available()) { delay(1); continue; }
    size_t wanted = min((size_t)remaining, sizeof(mono));
    size_t got = stream->readBytes((uint8_t*)mono, wanted);
    if (!got || got % 2) break;
    lastData = millis(); remaining -= got;
    // Duplicate mono into both slots, independent of MAX98357A channel selection.
    for (size_t i = 0; i < got / 2; i++) stereo[2*i] = stereo[2*i+1] = mono[i] / 3;
    size_t written = 0;
    if (i2s_write(I2S_NUM_0, stereo, got * 2, &written, pdMS_TO_TICKS(1000)) != ESP_OK) break;
  }
  delay(80); stopI2S(); http.end();
  if (remaining > 0) show("AUDIO INTERRUPTED", "Check WiFi. Press 1 to ask again.");
}
