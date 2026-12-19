/*
 * ECOSMART RWANDA – smart bin node firmware (ESP32, Arduino framework)
 *
 * Measures fill level (HC-SR04 ultrasonic) and weight (load cell + HX711, or a
 * potentiometer in simulation mode), optional temperature (DHT22), and publishes
 * JSON telemetry over MQTT:
 *
 *   <prefix>/zones/<ZONE_ID>/bins/<BIN_ID>/telemetry   (QoS 1)  readings
 *   <prefix>/zones/<ZONE_ID>/bins/<BIN_ID>/status      (QoS 1)  heartbeat + last will
 *   <prefix>/zones/<ZONE_ID>/bins/<BIN_ID>/alerts      (QoS 1)  sensor faults
 *   Power: solar panel + charger + 18650 battery (config.h). Reports power_source, battery %, battery_voltage,
 *   solar_voltage, charging and power_mode; slows down below 30 % and deep-sleeps when critical and not charging.
 *   <prefix>/devices/<DEVICE_ID>/commands             (sub)    TARE, CALIBRATE, REPORT_NOW, SET_INTERVAL, REBOOT, BIN_EMPTIED
 *
 * Both sensor modes produce exactly the same payload structure.
 *
 * Libraries (Arduino Library Manager):
 *   - MQTT by Joel Gaehwiler (256dpi/arduino-mqtt)  >= 2.5
 *   - ArduinoJson by Benoit Blanchon                >= 7.0
 *   - HX711 Arduino Library by Bogdan Necula        (physical mode only)
 *   - DHT sensor library by Adafruit + Adafruit Unified Sensor (temperature)
 */
#include <Arduino.h>
#include <WiFi.h>
#include <WiFiClientSecure.h>
#include <MQTT.h>
#include <ArduinoJson.h>
#include <Preferences.h>
#include <time.h>
#include <esp_sleep.h>

#include "config.h"
#if __has_include("secrets.h")
#include "secrets.h"
#else
#include "secrets.example.h"
#warning "secrets.h not found - using placeholder credentials from secrets.example.h"
#endif

#ifndef WIFI_CHANNEL
#define WIFI_CHANNEL 0
#endif

#if USE_HX711
#include <HX711.h>
HX711 scale;
#endif
#if USE_TEMPERATURE
#include <DHT.h>
DHT dht(PIN_DHT, DHT22);
#endif

#if MQTT_USE_TLS
WiFiClientSecure net;
#else
WiFiClient net;
#endif
MQTTClient mqtt(1024);
Preferences prefs;

// declared before the first function: the Arduino builder puts auto-generated prototypes there
enum PowerMode { POWER_NORMAL, POWER_SAVER, POWER_CRITICAL };
PowerMode powerMode = POWER_NORMAL;

String telemetryTopic, statusTopic, alertTopic, commandTopic;
uint32_t bootCount = 0;
uint32_t seq = 0;
String bootToken = "0";  // random per start (see setup)
uint32_t reportIntervalS = REPORT_INTERVAL_S;
float calibration = HX711_DEFAULT_CALIBRATION;

unsigned long lastReport = 0, lastHeartbeat = 0, lastWifiAttempt = 0, lastMqttAttempt = 0, mqttBackoff = 2000;
uint16_t wifiReconnects = 0, mqttReconnects = 0, sensorErrors = 0;
uint8_t ultrasonicFailStreak = 0, weightFailStreak = 0;
float lastFill = 0;
bool sensorFault = false;

// pending command (set in the MQTT callback, executed in loop())
volatile bool reportNow = false;
String pendingCommand = "";
float pendingParam = 0;

// ring buffer for readings that could not be published
String ring[BUFFER_CAPACITY];
uint8_t ringHead = 0, ringCount = 0;

// ------------------------------------------------------------------ helpers
static float round1(float v) { return roundf(v * 10.0f) / 10.0f; }
static float round2(float v) { return roundf(v * 100.0f) / 100.0f; }

bool timeSynced() { return time(nullptr) > 1700000000; }

String isoNow() {
  time_t now = time(nullptr);
  struct tm t;
  gmtime_r(&now, &t);
  char buf[25];
  strftime(buf, sizeof(buf), "%Y-%m-%dT%H:%M:%SZ", &t);
  return String(buf);
}

void setLeds(float fill) {
  digitalWrite(PIN_LED_GREEN, !sensorFault && fill < THRESHOLD_ALMOST_FULL);
  digitalWrite(PIN_LED_ORANGE, !sensorFault && fill >= THRESHOLD_ALMOST_FULL && fill < THRESHOLD_FULL);
  digitalWrite(PIN_LED_RED, sensorFault || fill >= THRESHOLD_FULL);
}


// ------------------------------------------------------------------ sensors
float readDistanceCm() {
  float samples[5];
  int n = 0;
  for (int i = 0; i < 5; i++) {
    digitalWrite(PIN_TRIG, LOW);
    delayMicroseconds(2);
    digitalWrite(PIN_TRIG, HIGH);
    delayMicroseconds(10);
    digitalWrite(PIN_TRIG, LOW);
    unsigned long us = pulseIn(PIN_ECHO, HIGH, 30000UL);  // ~5 m timeout
    if (us > 0) {
      float cm = us / 58.0f;
      if (cm <= SENSOR_MAX_CM) samples[n++] = cm;
    }
    delay(30);
  }
  if (n < 3) return NAN;  // not enough valid echoes
  for (int i = 1; i < n; i++) {  // insertion sort -> median filters spikes
    float key = samples[i];
    int j = i - 1;
    while (j >= 0 && samples[j] > key) { samples[j + 1] = samples[j]; j--; }
    samples[j + 1] = key;
  }
  return samples[n / 2];
}

float fillFromDistance(float distanceCm) {
  if (distanceCm < SENSOR_MIN_CM) distanceCm = SENSOR_MIN_CM;  // waste inside the blind zone = full
  float level = (BIN_HEIGHT_CM - distanceCm) / BIN_HEIGHT_CM * 100.0f;
  if (level < 0) level = 0;
  if (level > 100) level = 100;
  return level;
}

bool readWeightKg(float &kg) {
#if USE_HX711
  if (!scale.wait_ready_timeout(500)) return false;
  kg = scale.get_units(5);
  return !isnan(kg);
#else
  // SIMULATION MODE: potentiometer 0..4095 -> 0..120 % of the bin's max weight
  // (values above 100 % let you test the backend's overload flagging).
  int raw = analogRead(WEIGHT_SIM_PIN);
  kg = (raw / 4095.0f) * BIN_MAX_WEIGHT_KG * 1.2f;
  return true;
#endif
}

// ------------------------------------------------------------------ power (solar + battery)
float readBatteryVoltage() {
  // 2:1 divider on PIN_BATTERY. Returns NAN when no battery is fitted (mains powered).
  uint32_t mv = analogReadMilliVolts(PIN_BATTERY) * 2;
  if (mv < 1000) return NAN;
  return mv / 1000.0f;
}

int readBatteryPercent() {
  // Li-ion 3.3 V = 0 %, 4.2 V = 100 %. Returns -1 when not fitted.
  float v = readBatteryVoltage();
  if (isnan(v)) return -1;
  return constrain((int)((v - 3.3f) * 100.0f / 0.9f), 0, 100);
}

float readSolarVoltage() {
  if (strcmp(POWER_SOURCE, "SOLAR") != 0) return NAN;
  return analogReadMilliVolts(PIN_SOLAR) * SOLAR_DIVIDER / 1000.0f;
}

bool isCharging(float solarV) {
#if PIN_CHARGE_STATUS >= 0
  if (strcmp(POWER_SOURCE, "SOLAR") == 0) return digitalRead(PIN_CHARGE_STATUS) == LOW;
#endif
  return !isnan(solarV) && solarV > SOLAR_CHARGING_V;
}

// (PowerMode is declared at the top of the file)

PowerMode evaluatePowerMode(int battery, bool charging) {
  if (strcmp(POWER_SOURCE, "MAINS") == 0 || battery < 0) return POWER_NORMAL;
  if (battery < CRITICAL_BATTERY_PERCENT && !charging) return POWER_CRITICAL;
  if (battery < SAVER_BATTERY_PERCENT) return POWER_SAVER;
  return POWER_NORMAL;
}

const char *powerModeName(PowerMode m) {
  return m == POWER_CRITICAL ? "CRITICAL" : (m == POWER_SAVER ? "SAVER" : "NORMAL");
}

/** Adds power_source, battery, solar_voltage, charging and power_mode to a telemetry/status message. */
void addPowerInfo(JsonDocument &doc) {
  float batteryV = readBatteryVoltage();
  int battery = readBatteryPercent();
  float solarV = readSolarVoltage();
  bool charging = isCharging(solarV);
  powerMode = evaluatePowerMode(battery, charging);
  doc["power_source"] = POWER_SOURCE;
  if (battery >= 0) {
    doc["battery_percentage"] = battery;
    doc["battery_voltage"] = round2(batteryV);
  }
  if (!isnan(solarV)) {
    doc["solar_voltage"] = round2(solarV);
    doc["charging"] = charging;
  }
  doc["power_mode"] = powerModeName(powerMode);
}

uint32_t effectiveReportInterval() {
  return powerMode == POWER_SAVER ? max(reportIntervalS, (uint32_t)SAVER_INTERVAL_S) : reportIntervalS;
}

/** Critical battery: let the last messages go out, then sleep until the panel has recharged a bit. */
void sleepUntilRecharged() {
  Serial.printf("Battery critical and not charging: deep sleep for %d s\n", CRITICAL_SLEEP_S);
  // RAM (and the offline buffer) is lost in deep sleep: try up to 20 s to connect and send it first.
  unsigned long t0 = millis();
  while (!mqtt.connected() && millis() - t0 < 20000) { ensureWifi(); ensureMqtt(); mqtt.loop(); delay(100); }
  t0 = millis();
  while (millis() - t0 < 1500) { mqtt.loop(); delay(50); }  // let QoS1 publishes complete
  mqtt.disconnect();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  digitalWrite(PIN_LED_GREEN, LOW);
  digitalWrite(PIN_LED_ORANGE, LOW);
  digitalWrite(PIN_LED_RED, LOW);
  esp_sleep_enable_timer_wakeup((uint64_t)CRITICAL_SLEEP_S * 1000000ULL);
  esp_deep_sleep_start();  // wakes up through setup() again
}

// ------------------------------------------------------------------ MQTT publishing
void bufferMessage(const String &msg) {
  uint8_t idx = (ringHead + ringCount) % BUFFER_CAPACITY;
  if (ringCount == BUFFER_CAPACITY) {  // full: overwrite oldest
    ring[ringHead] = msg;
    ringHead = (ringHead + 1) % BUFFER_CAPACITY;
  } else {
    ring[idx] = msg;
    ringCount++;
  }
}

void flushBuffer() {
  while (ringCount > 0 && mqtt.connected()) {
    if (!mqtt.publish(telemetryTopic, ring[ringHead], false, 1)) break;
    ring[ringHead] = "";
    ringHead = (ringHead + 1) % BUFFER_CAPACITY;
    ringCount--;
    mqtt.loop();
    delay(20);
  }
}

void publishTelemetryOrBuffer(const String &msg) {
  if (mqtt.connected() && mqtt.publish(telemetryTopic, msg, false, 1)) {
    Serial.printf("[telemetry] %s\n", msg.c_str());
  } else {
    bufferMessage(msg);
    Serial.printf("[buffered %u] %s\n", ringCount, msg.c_str());
  }
}

void publishAlert(const char *alert, const String &detail) {
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["bin_id"] = BIN_ID;
  doc["zone_id"] = ZONE_ID;
  doc["alert"] = alert;
  doc["detail"] = detail;
  if (timeSynced()) doc["timestamp"] = isoNow();
  String out;
  serializeJson(doc, out);
  if (mqtt.connected()) mqtt.publish(alertTopic, out, false, 1);
  Serial.printf("[alert] %s\n", out.c_str());
}

void publishStatus(const char *lastCommand = nullptr) {
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["bin_id"] = BIN_ID;
  doc["zone_id"] = ZONE_ID;
  doc["device_status"] = sensorFault ? "SENSOR_ERROR" : "ONLINE";
  doc["firmware_version"] = FIRMWARE_VERSION;
  doc["mode"] = USE_HX711 ? "PHYSICAL" : "SIMULATED";
  doc["rssi"] = WiFi.RSSI();
  doc["uptime_s"] = millis() / 1000;
  doc["free_heap"] = ESP.getFreeHeap();
  doc["wifi_reconnects"] = wifiReconnects;
  doc["mqtt_reconnects"] = mqttReconnects;
  doc["sensor_errors"] = sensorErrors;
  doc["buffered"] = ringCount;
  doc["report_interval_s"] = effectiveReportInterval();
  addPowerInfo(doc);
  if (lastCommand) doc["last_command"] = lastCommand;
  if (timeSynced()) doc["timestamp"] = isoNow();
  String out;
  serializeJson(doc, out);
  if (mqtt.connected()) mqtt.publish(statusTopic, out, false, 1);
}

void sendTelemetry() {
  JsonDocument doc;
  doc["device_id"] = DEVICE_ID;
  doc["bin_id"] = BIN_ID;
  doc["zone_id"] = ZONE_ID;
  doc["waste_type"] = WASTE_TYPE;
  doc["mode"] = USE_HX711 ? "PHYSICAL" : "SIMULATED";

  float distance = readDistanceCm();
  bool distanceOk = !isnan(distance);
  // The lid sensor cannot see past the bin floor: farther than the bin height = the floor = empty bin.
  // Clamping keeps the board and the backend on the same fill level and LED colour.
  if (distanceOk && distance > BIN_HEIGHT_CM) distance = BIN_HEIGHT_CM;
  if (distanceOk) {
    ultrasonicFailStreak = 0;
    lastFill = fillFromDistance(distance);
    doc["distance_cm"] = round1(distance);
    doc["fill_level"] = round1(lastFill);  // informative; the server recomputes from distance_cm
  } else {
    ultrasonicFailStreak++;
    sensorErrors++;
  }

  float kg = 0;
  bool weightOk = readWeightKg(kg);
  if (weightOk) {
    weightFailStreak = 0;
    doc["weight_kg"] = round2(kg);
  } else {
    weightFailStreak++;
    sensorErrors++;
  }

#if USE_TEMPERATURE
  float t = dht.readTemperature();
  if (!isnan(t)) doc["temperature_c"] = round1(t);
#endif

  addPowerInfo(doc);
  sensorFault = !distanceOk && !weightOk;
  doc["device_status"] = sensorFault ? "SENSOR_ERROR" : "ONLINE";
  doc["rssi"] = WiFi.RSSI();
  doc["firmware_version"] = FIRMWARE_VERSION;
  doc["message_id"] = String(DEVICE_ID) + "-" + bootCount + "-" + bootToken + "-" + (++seq);  // backend de-duplicates on this
  if (timeSynced()) doc["timestamp"] = isoNow();  // without NTP the server uses its receive time

  String out;
  serializeJson(doc, out);
  publishTelemetryOrBuffer(out);
  setLeds(lastFill);

  if (ultrasonicFailStreak == 3) publishAlert("ULTRASONIC_ERROR", "No valid echo for 3 consecutive readings");
  if (weightFailStreak == 3) publishAlert("WEIGHT_SENSOR_ERROR", "HX711 not ready for 3 consecutive readings");
}

// ------------------------------------------------------------------ commands
void onMessage(String &topic, String &payload) {
  // Runs inside mqtt.loop(): only record the command, execute it in loop().
  JsonDocument doc;
  if (deserializeJson(doc, payload)) return;
  pendingCommand = String((const char *)(doc["command"] | ""));
  JsonVariantConst params = doc["params"];
  if (params["seconds"].is<float>()) pendingParam = params["seconds"].as<float>();
  else if (params["known_weight_kg"].is<float>()) pendingParam = params["known_weight_kg"].as<float>();
  else pendingParam = 0;
}

void handleCommand() {
  if (pendingCommand.length() == 0) return;
  String cmd = pendingCommand;
  pendingCommand = "";
  Serial.printf("[command] %s %.2f\n", cmd.c_str(), pendingParam);
  if (cmd == "REPORT_NOW" || cmd == "BIN_EMPTIED") {
    // BIN_EMPTIED: the collector confirmed collection in the app -> measure now so the server can verify it.
    reportNow = true;
  } else if (cmd == "SET_INTERVAL") {
    if (pendingParam >= 5 && pendingParam <= 3600) {
      reportIntervalS = (uint32_t)pendingParam;
      prefs.putUInt("interval", reportIntervalS);
    }
  } else if (cmd == "TARE") {
#if USE_HX711
    scale.tare(15);
    prefs.putLong("offset", scale.get_offset());
#endif
  } else if (cmd == "CALIBRATE") {
#if USE_HX711
    if (pendingParam > 0) {  // place a known weight on the empty, tared bin first
      float raw = scale.get_value(15);
      calibration = raw / pendingParam;
      scale.set_scale(calibration);
      prefs.putFloat("cal", calibration);
    }
#endif
  } else if (cmd == "REBOOT") {
    publishStatus("REBOOT");
    mqtt.loop();
    delay(500);
    ESP.restart();
  }
  publishStatus(cmd.c_str());
}

// ------------------------------------------------------------------ connectivity
void ensureWifi() {
  if (WiFi.status() == WL_CONNECTED) return;
  if (millis() - lastWifiAttempt < 10000 && lastWifiAttempt != 0) return;
  lastWifiAttempt = millis();
  wifiReconnects++;
  Serial.println("[wifi] connecting...");
  WiFi.disconnect();
  WiFi.begin(WIFI_SSID, WIFI_PASSWORD, WIFI_CHANNEL);
}

void ensureMqtt() {
  if (WiFi.status() != WL_CONNECTED || mqtt.connected()) return;
  if (millis() - lastMqttAttempt < mqttBackoff) return;
  lastMqttAttempt = millis();
  static String will = String("{\"device_id\":\"") + DEVICE_ID + "\",\"device_status\":\"OFFLINE\",\"reason\":\"LWT\"}";
  mqtt.setWill(statusTopic.c_str(), will.c_str(), false, 1);
  Serial.printf("[mqtt] connecting to %s:%d ...\n", MQTT_HOST, MQTT_PORT);
  // unique MQTT client id: on a shared broker a duplicate id makes the broker drop the older connection
  static String clientId = String(DEVICE_ID) + "-" + String(esp_random() & 0xFFFFFF, HEX);
  if (mqtt.connect(clientId.c_str(), MQTT_USERNAME, MQTT_PASSWORD)) {
    mqttReconnects++;
    mqttBackoff = 2000;
    mqtt.subscribe(commandTopic, 1);
    Serial.println("[mqtt] connected");
    publishStatus();
    flushBuffer();
  } else {
    mqttBackoff = min(mqttBackoff * 2, 60000UL);  // exponential back-off
    Serial.printf("[mqtt] failed (%d), retry in %lus\n", mqtt.lastError(), mqttBackoff / 1000);
  }
}

void handleButton() {
  static unsigned long pressedAt = 0;
  bool pressed = digitalRead(PIN_BUTTON) == LOW;
  if (pressed && pressedAt == 0) pressedAt = millis();
  if (!pressed && pressedAt != 0) {
    unsigned long held = millis() - pressedAt;
    pressedAt = 0;
    if (held > 3000) { pendingCommand = "TARE"; } else if (held > 50) { reportNow = true; }
  }
}

// ------------------------------------------------------------------ setup / loop
void setup() {
  Serial.begin(115200);
  delay(200);
  pinMode(PIN_TRIG, OUTPUT);
  pinMode(PIN_ECHO, INPUT);
  pinMode(PIN_LED_GREEN, OUTPUT);
  pinMode(PIN_LED_ORANGE, OUTPUT);
  pinMode(PIN_LED_RED, OUTPUT);
  pinMode(PIN_BUTTON, INPUT_PULLUP);
  analogReadResolution(12);
#if PIN_CHARGE_STATUS >= 0
  pinMode(PIN_CHARGE_STATUS, INPUT_PULLUP);  // charger CHRG is open drain
#endif

  prefs.begin("ecosmart", false);
  bootCount = prefs.getUInt("boots", 0) + 1;
  prefs.putUInt("boots", bootCount);
  bootToken = String(esp_random() & 0xFFFFF, HEX);  // simulators wipe flash, so bootCount alone can repeat
  reportIntervalS = prefs.getUInt("interval", REPORT_INTERVAL_S);
  calibration = prefs.getFloat("cal", HX711_DEFAULT_CALIBRATION);

#if USE_HX711
  scale.begin(PIN_HX711_DOUT, PIN_HX711_SCK);
  scale.set_scale(calibration);
  if (prefs.isKey("offset")) scale.set_offset(prefs.getLong("offset"));
  else if (scale.wait_ready_timeout(1000)) { scale.tare(15); prefs.putLong("offset", scale.get_offset()); }
#endif
#if USE_TEMPERATURE
  dht.begin();
#endif

  String base = String(MQTT_TOPIC_PREFIX) + "/zones/" + ZONE_ID + "/bins/" + BIN_ID;
  telemetryTopic = base + "/telemetry";
  statusTopic = base + "/status";
  alertTopic = base + "/alerts";
  commandTopic = String(MQTT_TOPIC_PREFIX) + "/devices/" + DEVICE_ID + "/commands";

  WiFi.mode(WIFI_STA);
  ensureWifi();
#if MQTT_USE_TLS
  net.setCACert(MQTT_CA_CERT);
#endif
  mqtt.begin(MQTT_HOST, MQTT_PORT, net);
  mqtt.setKeepAlive(30);
  mqtt.setTimeout(10000);  // wait up to 10 s for broker replies (slow links / simulator gateway); default 1 s drops the connection
  mqtt.onMessage(onMessage);
  configTime(0, 0, "pool.ntp.org", "time.google.com");

  Serial.printf("ECOSMART node %s (%s, %s, %s mode) boot #%u\n", DEVICE_ID, BIN_ID, WASTE_TYPE,
                USE_HX711 ? "physical" : "simulation", bootCount);
}

void loop() {
  ensureWifi();
  ensureMqtt();
  mqtt.loop();
  handleCommand();
  handleButton();

  unsigned long now = millis();
  if (reportNow || lastReport == 0 || now - lastReport >= effectiveReportInterval() * 1000UL) {
    reportNow = false;
    lastReport = now;
    sendTelemetry();  // also re-evaluates the power mode from battery / solar
    if (powerMode == POWER_CRITICAL) {
      publishStatus();
      sleepUntilRecharged();
    }
  }
  if (now - lastHeartbeat >= HEARTBEAT_INTERVAL_S * 1000UL) {
    lastHeartbeat = now;
    publishStatus();
  }
  // report immediately when the bin crosses the full threshold between periodic reports
  static unsigned long lastQuickCheck = 0;
  // (power saver: check every 60 s and keep the LEDs off to save the battery)
  if (now - lastQuickCheck >= (powerMode == POWER_SAVER ? 60000UL : 5000UL)) {
    lastQuickCheck = now;
    float d = readDistanceCm();
    if (!isnan(d)) {
      float f = fillFromDistance(d);
      if ((f >= THRESHOLD_FULL) != (lastFill >= THRESHOLD_FULL)) reportNow = true;
      if (powerMode == POWER_SAVER) {
        digitalWrite(PIN_LED_GREEN, LOW);
        digitalWrite(PIN_LED_ORANGE, LOW);
        digitalWrite(PIN_LED_RED, LOW);
      } else {
        setLeds(f);
      }
    }
  }
  delay(10);
}
