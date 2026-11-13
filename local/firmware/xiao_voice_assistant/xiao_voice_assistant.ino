/*
  XIAO ESP32S3 Sense — Voice + Vision Assistant (Wi-Fi)

  What it does:
    1. Records your voice from the onboard PDM microphone
    2. Takes a photo with the onboard camera when you finish speaking
    3. Sends both to server.py on your laptop over Wi-Fi
    4. The laptop runs Speech-to-Text -> vision LLM -> Text-to-Speech and plays the answer
    5. Between questions it streams a live camera preview to the laptop dashboard

  Requirements (Arduino IDE):
    - Board package "esp32" by Espressif, version 3.x
    - Tools > Board: "XIAO_ESP32S3"
    - Tools > PSRAM: "OPI PSRAM"   <-- required, camera and audio buffers live there
    - Edit config.h first
*/

#include <WiFi.h>
#include <HTTPClient.h>
#include "ESP_I2S.h"
#include "esp_camera.h"
#include "config.h"

// Forward declarations
void ledOn();
void ledOff();
size_t readChunk(uint8_t *dst, size_t bytes);
float chunkLevel(const int16_t *s, size_t n);

// ---------------- Pins (XIAO ESP32S3 Sense) ----------------
#define BUTTON_PIN 0     // BOOT button, LOW when pressed
#define LED_PIN    21    // user LED, active LOW

#define MIC_CLK_PIN  42
#define MIC_DATA_PIN 41

#define PWDN_GPIO_NUM  -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM  10
#define SIOD_GPIO_NUM  40
#define SIOC_GPIO_NUM  39
#define Y9_GPIO_NUM    48
#define Y8_GPIO_NUM    11
#define Y7_GPIO_NUM    12
#define Y6_GPIO_NUM    14
#define Y5_GPIO_NUM    16
#define Y4_GPIO_NUM    18
#define Y3_GPIO_NUM    17
#define Y2_GPIO_NUM    15
#define VSYNC_GPIO_NUM 38
#define HREF_GPIO_NUM  47
#define PCLK_GPIO_NUM  13

// ---------------- Audio ----------------
static const uint32_t SAMPLE_RATE   = 16000;
static const size_t   CHUNK_SAMPLES = 320;                       // 20 ms
static const size_t   CHUNK_BYTES   = CHUNK_SAMPLES * 2;
static const size_t   MAX_AUDIO_BYTES = SAMPLE_RATE * 2 * MAX_RECORD_SECONDS;
static const size_t   PREROLL_CHUNKS = 15;                       // keep 300 ms before speech starts

I2SClass i2s;
uint8_t *audioBuf = nullptr;
volatile size_t audioLen = 0;

// ---------------- Shared state ----------------
SemaphoreHandle_t cameraMutex;
volatile bool busy = false;          // true while recording / waiting for the laptop
String serverBase;

// ============================================================
// LED helpers
// ============================================================
void ledOn()  { digitalWrite(LED_PIN, LOW); }
void ledOff() { digitalWrite(LED_PIN, HIGH); }

// ============================================================
// Wi-Fi
// ============================================================
void connectWiFi() {
  if (WiFi.status() == WL_CONNECTED) return;
  Serial.printf("Connecting to Wi-Fi \"%s\"", WIFI_SSID);
  WiFi.mode(WIFI_STA);
  WiFi.setSleep(false);              // lower latency
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED) {
    delay(400);
    Serial.print(".");
    digitalWrite(LED_PIN, !digitalRead(LED_PIN));
    if (millis() - start > 20000) {
      Serial.println("\nWi-Fi failed. Check SSID/password in config.h (2.4 GHz only). Retrying...");
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
      start = millis();
    }
  }
  ledOff();
  Serial.printf("\nWi-Fi connected. Device IP: %s\n", WiFi.localIP().toString().c_str());
}

// ============================================================
// Camera
// ============================================================
bool setupCamera() {
  camera_config_t config = {};
  config.ledc_channel = LEDC_CHANNEL_0;
  config.ledc_timer   = LEDC_TIMER_0;
  config.pin_d0 = Y2_GPIO_NUM;  config.pin_d1 = Y3_GPIO_NUM;
  config.pin_d2 = Y4_GPIO_NUM;  config.pin_d3 = Y5_GPIO_NUM;
  config.pin_d4 = Y6_GPIO_NUM;  config.pin_d5 = Y7_GPIO_NUM;
  config.pin_d6 = Y8_GPIO_NUM;  config.pin_d7 = Y9_GPIO_NUM;
  config.pin_xclk  = XCLK_GPIO_NUM;
  config.pin_pclk  = PCLK_GPIO_NUM;
  config.pin_vsync = VSYNC_GPIO_NUM;
  config.pin_href  = HREF_GPIO_NUM;
  config.pin_sccb_sda = SIOD_GPIO_NUM;
  config.pin_sccb_scl = SIOC_GPIO_NUM;
  config.pin_pwdn  = PWDN_GPIO_NUM;
  config.pin_reset = RESET_GPIO_NUM;
  config.xclk_freq_hz = 20000000;
  config.pixel_format = PIXFORMAT_JPEG;
  config.frame_size   = FRAMESIZE_VGA;     // 640x480: good detail for the vision model
  config.jpeg_quality = 12;                // 10-63, lower = better quality
  config.fb_count     = 2;
  config.fb_location  = CAMERA_FB_IN_PSRAM;
  config.grab_mode    = CAMERA_GRAB_LATEST;

  esp_err_t err = esp_camera_init(&config);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed: 0x%x (is the camera ribbon seated? is PSRAM = OPI PSRAM?)\n", err);
    return false;
  }
  return true;
}

// Returns a fresh frame. Caller must esp_camera_fb_return() it.
camera_fb_t *captureFresh() {
  camera_fb_t *fb = esp_camera_fb_get();   // discard a possibly stale buffer
  if (fb) esp_camera_fb_return(fb);
  return esp_camera_fb_get();
}

// ============================================================
// Microphone
// ============================================================
bool setupMic() {
  i2s.setPinsPdmRx(MIC_CLK_PIN, MIC_DATA_PIN);
  if (!i2s.begin(I2S_MODE_PDM_RX, SAMPLE_RATE, I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO)) {
    Serial.println("Microphone init failed!");
    return false;
  }
  return true;
}

size_t readChunk(uint8_t *dst, size_t bytes) {
  return i2s.readBytes((char *)dst, bytes);
}

// Loudness of a chunk with DC offset removed
float chunkLevel(const int16_t *s, size_t n) {
  int64_t sum = 0;
  for (size_t i = 0; i < n; i++) sum += s[i];
  float mean = (float)sum / n;
  float acc = 0;
  for (size_t i = 0; i < n; i++) { float d = s[i] - mean; acc += d * d; }
  return sqrtf(acc / n);
}

// ============================================================
// Streaming to the laptop
// ============================================================
// The mic loop (core 1) records into audioBuf. The network task (core 0) opens the
// request the moment you start talking, sends the photo, then streams audio as it is
// recorded (HTTP chunked upload). When you stop, only the last few ms are left to send,
// so the laptop can answer immediately.

enum AskState { ASK_IDLE, ASK_START, ASK_STREAMING, ASK_DONE };
volatile AskState askState = ASK_IDLE;
volatile bool recording = false;      // mic loop still adding audio
volatile bool abortAsk = false;       // too short / noise: drop the request
volatile long lastSpeakMs = 0;

// Tiny JSON helpers so we don't need an extra library
long jsonNumber(const String &json, const char *key, long fallback) {
  String k = String("\"") + key + "\":";
  int i = json.indexOf(k);
  if (i < 0) return fallback;
  return json.substring(i + k.length()).toInt();
}

String jsonString(const String &json, const char *key) {
  String k = String("\"") + key + "\":\"";
  int i = json.indexOf(k);
  if (i < 0) return "";
  i += k.length();
  String out;
  for (int j = i; j < (int)json.length(); j++) {
    char c = json[j];
    if (c == '\\' && j + 1 < (int)json.length()) { out += json[++j]; continue; }
    if (c == '"') break;
    out += c;
  }
  return out;
}

static bool writeChunk(WiFiClient &c, const uint8_t *data, size_t n) {
  if (!n) return true;
  char hdr[12];
  int h = snprintf(hdr, sizeof(hdr), "%X\r\n", (unsigned)n);
  if (c.write((const uint8_t *)hdr, h) != (size_t)h) return false;
  size_t off = 0;
  while (off < n) {
    size_t w = c.write(data + off, n - off);
    if (w == 0) return false;
    off += w;
  }
  return c.write((const uint8_t *)"\r\n", 2) == 2;
}

// Runs on core 0, called when the mic loop sets askState = ASK_START
void streamAsk() {
  askState = ASK_STREAMING;
  lastSpeakMs = 0;

  xSemaphoreTake(cameraMutex, portMAX_DELAY);
  camera_fb_t *fb = captureFresh();          // what you're looking at as you start talking
  size_t imgLen = fb ? fb->len : 0;

  WiFiClient c;
  c.setNoDelay(true);
  if (!c.connect(SERVER_HOST, SERVER_PORT, 3000)) {
    if (fb) esp_camera_fb_return(fb);
    xSemaphoreGive(cameraMutex);
    Serial.printf("Could not reach server at %s. Is server.py running and the IP right?\n",
                  serverBase.c_str());
    askState = ASK_DONE;
    return;
  }
  c.printf("POST /ask HTTP/1.1\r\nHost: %s:%d\r\nContent-Type: application/octet-stream\r\n"
           "Transfer-Encoding: chunked\r\nX-Image-Length: %u\r\nX-Sample-Rate: %u\r\n"
           "X-Device-Token: %s\r\nConnection: close\r\n\r\n",
           SERVER_HOST, SERVER_PORT, (unsigned)imgLen, (unsigned)SAMPLE_RATE, DEVICE_TOKEN);
  bool ok = writeChunk(c, fb ? fb->buf : nullptr, imgLen);
  if (fb) esp_camera_fb_return(fb);
  xSemaphoreGive(cameraMutex);

  // Stream audio while it is being recorded
  size_t sent = 0;
  while (ok) {
    if (abortAsk) { c.stop(); askState = ASK_DONE; Serial.println("(ignored: too short)"); return; }
    bool finished = !recording;
    size_t avail = audioLen;
    if (avail > sent) {
      size_t n = min((size_t)4096, avail - sent);
      ok = writeChunk(c, audioBuf + sent, n);
      sent += n;
    } else if (finished) {
      break;
    } else {
      vTaskDelay(pdMS_TO_TICKS(8));
    }
  }
  if (!ok) { c.stop(); Serial.println("Upload failed (Wi-Fi?)"); askState = ASK_DONE; return; }
  c.print("0\r\n\r\n");

  // Read the response (server answers as soon as Jarvis has finished generating)
  String resp;
  unsigned long deadline = millis() + 60000;
  while ((c.connected() || c.available()) && (long)(deadline - millis()) > 0) {
    while (c.available()) resp += (char)c.read();
    vTaskDelay(pdMS_TO_TICKS(5));
  }
  c.stop();
  int sp = resp.indexOf(' ');
  int code = sp > 0 ? resp.substring(sp + 1, sp + 4).toInt() : 0;
  int bodyAt = resp.indexOf("\r\n\r\n");
  String body = bodyAt >= 0 ? resp.substring(bodyAt + 4) : "";
  if (code == 200) {
    String you = jsonString(body, "transcript");
    if (you.length()) Serial.println("You:    " + you);
    Serial.println("Jarvis: " + jsonString(body, "reply"));
    lastSpeakMs = jsonNumber(body, "speak_ms", 0);
  } else {
    Serial.printf("Server error %d: %s\n", code, body.c_str());
  }
  askState = ASK_DONE;
}

// Called by the mic loop: begin a streamed question with what's already in audioBuf
void beginAsk() {
  abortAsk = false;
  recording = true;
  askState = ASK_START;
}

// Called by the mic loop when you stop talking; waits for the answer
void finishAsk(bool tooShort) {
  if (tooShort) abortAsk = true;
  recording = false;
  uint8_t scratch[CHUNK_BYTES];
  while (askState != ASK_DONE) readChunk(scratch, CHUNK_BYTES);   // keep the mic drained
  // In hands-free mode, don't listen while the laptop is talking (it would hear itself)
  if (HANDS_FREE_MODE && lastSpeakMs > 0) {
    unsigned long until = millis() + lastSpeakMs + 300;
    while ((long)(until - millis()) > 0) readChunk(scratch, CHUNK_BYTES);
  }
  askState = ASK_IDLE;
}

// ============================================================
// Push-to-talk recording
// ============================================================
void handlePushToTalk() {
  if (digitalRead(BUTTON_PIN) != LOW) {
    uint8_t scratch[CHUNK_BYTES];
    readChunk(scratch, CHUNK_BYTES);       // keep the mic buffer fresh
    return;
  }
  busy = true;
  ledOn();
  Serial.println("Listening... (release BOOT to send)");
  audioLen = 0;
  beginAsk();
  while (digitalRead(BUTTON_PIN) == LOW && audioLen + CHUNK_BYTES <= MAX_AUDIO_BYTES) {
    audioLen += readChunk(audioBuf + audioLen, CHUNK_BYTES);
  }
  ledOff();
  finishAsk(audioLen < SAMPLE_RATE * 2 * VAD_MIN_SPEECH_MS / 1000);
  while (digitalRead(BUTTON_PIN) == LOW) delay(10);   // wait for release if max length hit
  busy = false;
}

// ============================================================
// Hands-free recording (voice activity detection)
// ============================================================
float noiseFloor = 100;
uint8_t *preroll = nullptr;          // ring buffer of recent chunks
size_t prerollHead = 0, prerollCount = 0;

void calibrateNoise() {
  Serial.println("Calibrating background noise, stay quiet for 1 second...");
  uint8_t chunk[CHUNK_BYTES];
  for (int i = 0; i < 10; i++) readChunk(chunk, CHUNK_BYTES);   // settle
  float total = 0;
  for (int i = 0; i < 50; i++) {
    readChunk(chunk, CHUNK_BYTES);
    total += chunkLevel((int16_t *)chunk, CHUNK_SAMPLES);
  }
  noiseFloor = total / 50;
  Serial.printf("Noise floor: %.0f  ->  speech threshold: %.0f\n",
                noiseFloor, max(noiseFloor * VAD_SENSITIVITY, VAD_MIN_LEVEL));
}

void handleHandsFree() {
  float threshold = max(noiseFloor * VAD_SENSITIVITY, VAD_MIN_LEVEL);
  uint8_t *slot = preroll + prerollHead * CHUNK_BYTES;
  readChunk(slot, CHUNK_BYTES);
  float level = chunkLevel((int16_t *)slot, CHUNK_SAMPLES);
  prerollHead = (prerollHead + 1) % PREROLL_CHUNKS;
  if (prerollCount < PREROLL_CHUNKS) prerollCount++;

  static int loudRun = 0;
  if (level > threshold) loudRun++; else { loudRun = 0; noiseFloor = noiseFloor * 0.995f + level * 0.005f; }
  if (loudRun < 3) return;                 // need ~60 ms of sound to start

  // ---- Speech started ----
  busy = true;
  loudRun = 0;
  ledOn();
  Serial.println("Heard you, listening...");

  // Copy the pre-roll so the first word isn't cut off
  audioLen = 0;
  size_t start = (prerollHead + PREROLL_CHUNKS - prerollCount) % PREROLL_CHUNKS;
  for (size_t i = 0; i < prerollCount; i++) {
    memcpy(audioBuf + audioLen, preroll + ((start + i) % PREROLL_CHUNKS) * CHUNK_BYTES, CHUNK_BYTES);
    audioLen += CHUNK_BYTES;
  }
  prerollCount = 0;
  beginAsk();                              // start uploading right away

  unsigned long lastLoud = millis();
  unsigned long loudMs = 0;
  while (audioLen + CHUNK_BYTES <= MAX_AUDIO_BYTES) {
    size_t got = readChunk(audioBuf + audioLen, CHUNK_BYTES);
    float lv = chunkLevel((int16_t *)(audioBuf + audioLen), got / 2);
    audioLen += got;
    if (lv > threshold * 0.7f) { lastLoud = millis(); loudMs += 20; }
    if (millis() - lastLoud > VAD_SILENCE_MS) break;
  }
  ledOff();
  finishAsk(loudMs < VAD_MIN_SPEECH_MS);   // a cough or a bang is dropped, not answered
  busy = false;
}

// ============================================================
// Network task (core 0): streams questions and sends the live preview
// ============================================================
void netTask(void *) {
  HTTPClient http;
  unsigned long lastPreview = 0;
  for (;;) {
    if (askState == ASK_START) { streamAsk(); continue; }
    if (PREVIEW_INTERVAL_MS > 0 && !busy && WiFi.status() == WL_CONNECTED &&
        millis() - lastPreview >= PREVIEW_INTERVAL_MS &&
        xSemaphoreTake(cameraMutex, pdMS_TO_TICKS(50)) == pdTRUE) {
      lastPreview = millis();
      camera_fb_t *fb = esp_camera_fb_get();
      if (fb) {
        http.begin(serverBase + "/frame");
        http.setTimeout(2000);
        http.addHeader("Content-Type", "image/jpeg");
        http.addHeader("X-Device-Token", DEVICE_TOKEN);
        http.POST(fb->buf, fb->len);
        http.end();
        esp_camera_fb_return(fb);
      }
      xSemaphoreGive(cameraMutex);
    }
    vTaskDelay(pdMS_TO_TICKS(5));
  }
}

// ============================================================
// Setup / loop
// ============================================================
void setup() {
  Serial.begin(115200);
  delay(1500);
  Serial.println("\n=== JARVIS on XIAO ESP32S3 Sense ===");

  pinMode(BUTTON_PIN, INPUT_PULLUP);
  pinMode(LED_PIN, OUTPUT);
  ledOff();

  if (!psramFound()) {
    Serial.println("ERROR: PSRAM not found. Set Tools > PSRAM to \"OPI PSRAM\" and re-upload.");
    while (true) { ledOn(); delay(100); ledOff(); delay(100); }
  }

  audioBuf = (uint8_t *)ps_malloc(MAX_AUDIO_BYTES);
  preroll  = (uint8_t *)ps_malloc(PREROLL_CHUNKS * CHUNK_BYTES);
  cameraMutex = xSemaphoreCreateMutex();

  bool camOk = setupCamera();
  bool micOk = setupMic();
  Serial.printf("Camera: %s   Microphone: %s\n", camOk ? "OK" : "FAILED", micOk ? "OK" : "FAILED");

  connectWiFi();
  serverBase = String("http://") + SERVER_HOST + ":" + SERVER_PORT;
  Serial.println("Laptop server: " + serverBase);

  xTaskCreatePinnedToCore(netTask, "net", 12288, nullptr, 1, nullptr, 0);

  if (HANDS_FREE_MODE) {
    calibrateNoise();
    Serial.println("Ready. Just talk — pause when you're done.");
  } else {
    Serial.println("Ready. Hold the BOOT button, speak, then release.");
  }
}

void loop() {
  if (WiFi.status() != WL_CONNECTED) connectWiFi();
  if (HANDS_FREE_MODE) handleHandsFree();
  else handlePushToTalk();
}
