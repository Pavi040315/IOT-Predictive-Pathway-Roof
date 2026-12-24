#include <WiFi.h>
#include <PubSubClient.h>
#include <ESP32Servo.h>

const char* WIFI_SSID = "Pavithran";
const char* WIFI_PASS = "pavithran";
const char* MQTT_HOST = "34.158.55.242"; //EDIT external ip
const uint16_t MQTT_PORT = 1883;

// ---------- Pins ----------
const int PIN_RAIN   = 23;  // rain module DO (LOW = wet)
const int PIN_SERVO  = 17;  // servo orange wire (may be printed TX2)
const int PIN_GREEN  = 25;  // roof open
const int PIN_YELLOW = 26;  // prepare (rain expected)
const int PIN_RED    = 27;  // roof closed

// ---------- Roof angles (adjust to your model) ----------
const int ANGLE_OPEN   = 90;
const int ANGLE_CLOSED = 0;

// ---------- MQTT topics ----------
const char* T_TELEMETRY = "roof/telemetry";  // ESP32 -> cloud (uplink)
const char* T_CMD       = "roof/cmd";        // cloud -> ESP32 (downlink): OPEN, CLOSE, PREPARE
const char* T_STATUS    = "roof/status";     // online / offline

// ---------- Timing ----------
const unsigned long PUBLISH_MS  = 2000;   // send readings every 2 s
const unsigned long FALLBACK_MS = 10000;  // cloud unreachable this long -> local rain rule

WiFiClient net;
PubSubClient mqtt(net);
Servo roof;

bool roofClosed = false;
bool preparing  = false;
bool localMode  = false;     // true while the cloud is unreachable
bool lastWet    = false;
unsigned long lastPublish  = 0;
unsigned long lastMqttTry  = 0;
unsigned long lastWifiTry  = 0;
unsigned long offlineSince = 0;
char clientId[32];

bool isWet() {
  return digitalRead(PIN_RAIN) == LOW;   // module pulls DO low when water is on the plate
}

void showLeds() {
  digitalWrite(PIN_RED,    roofClosed ? HIGH : LOW);
  digitalWrite(PIN_YELLOW, (!roofClosed && preparing) ? HIGH : LOW);
  digitalWrite(PIN_GREEN,  (!roofClosed && !preparing) ? HIGH : LOW);
}

void publishTelemetry() {
  if (!mqtt.connected()) return;
  char msg[160];
  snprintf(msg, sizeof(msg),
           "{\"rain\":%d,\"roof\":\"%s\",\"prepare\":%d,\"mode\":\"%s\",\"rssi\":%d,\"uptime\":%lu}",
           isWet() ? 1 : 0,
           roofClosed ? "CLOSED" : "OPEN",
           preparing ? 1 : 0,
           localMode ? "local" : "cloud",
           WiFi.RSSI(),
           millis() / 1000);
  mqtt.publish(T_TELEMETRY, msg);
  Serial.println(msg);
}

void setRoof(bool closed, const char* reason) {
  if (closed != roofClosed) {
    roof.write(closed ? ANGLE_CLOSED : ANGLE_OPEN);
    roofClosed = closed;
  }
  if (closed) preparing = false;
  showLeds();
  Serial.printf("Roof %s (%s)\n", closed ? "CLOSED" : "OPEN", reason);
  publishTelemetry();   // report the change straight away
}

// Runs every time a message arrives on roof/cmd (the downlink)
void onMessage(char* topic, byte* payload, unsigned int length) {
  String cmd;
  for (unsigned int i = 0; i < length; i++) cmd += (char)payload[i];
  cmd.trim();
  cmd.toUpperCase();
  Serial.printf("Command on %s: %s\n", topic, cmd.c_str());

  if (cmd == "CLOSE") {
    setRoof(true, "cloud command");
  } else if (cmd == "OPEN") {
    preparing = false;
    setRoof(false, "cloud command");
  } else if (cmd == "PREPARE") {
    if (!roofClosed) preparing = true;
    showLeds();
    publishTelemetry();
  } else {
    Serial.println("Unknown command, ignored");
  }
}

void listNetworks() {
  Serial.println("Scanning for Wi-Fi networks...");
  int n = WiFi.scanNetworks();
  if (n <= 0) Serial.println("  none found");
  for (int i = 0; i < n; i++) {
    Serial.printf("  \"%s\"  signal %d  channel %d\n", WiFi.SSID(i).c_str(), WiFi.RSSI(i), WiFi.channel(i));
  }
}

void connectWiFi() {
  WiFi.begin(WIFI_SSID, WIFI_PASS);
  Serial.printf("Connecting to Wi-Fi \"%s\"", WIFI_SSID);
  unsigned long start = millis();
  while (WiFi.status() != WL_CONNECTED && millis() - start < 20000) {
    delay(500);
    Serial.print(".");
  }
  if (WiFi.status() == WL_CONNECTED) {
    Serial.print(" connected, IP ");
    Serial.println(WiFi.localIP());
  } else {
    // 1 = network not found (5 GHz, hidden or wrong name), 4 = wrong password
    Serial.printf(" failed (status %d), will keep trying\n", WiFi.status());
  }
}

bool connectMqtt() {
  Serial.print("Connecting to MQTT... ");
  // Last will: the broker publishes "offline" on roof/status if the ESP32 drops off
  if (mqtt.connect(clientId, nullptr, nullptr, T_STATUS, 0, true, "offline")) {
    Serial.println("connected");
    mqtt.publish(T_STATUS, "online", true);
    mqtt.subscribe(T_CMD);
    return true;
  }
  Serial.printf("failed, state %d\n", mqtt.state());
  return false;
}

void setup() {
  Serial.begin(115200);
  pinMode(PIN_RAIN, INPUT);
  pinMode(PIN_GREEN, OUTPUT);
  pinMode(PIN_YELLOW, OUTPUT);
  pinMode(PIN_RED, OUTPUT);

  roof.setPeriodHertz(50);
  roof.attach(PIN_SERVO, 500, 2400);
  roof.write(ANGLE_OPEN);
  showLeds();

  snprintf(clientId, sizeof(clientId), "roof-esp32-%04X", (uint16_t)(ESP.getEfuseMac() & 0xFFFF));
  WiFi.mode(WIFI_STA);
  WiFi.disconnect();
  delay(100);
  listNetworks();
  connectWiFi();
  mqtt.setServer(MQTT_HOST, MQTT_PORT);
  mqtt.setCallback(onMessage);
  offlineSince = millis();
}

void loop() {
  unsigned long now = millis();

  if (WiFi.status() != WL_CONNECTED) {
    if (now - lastWifiTry > 15000) {
      lastWifiTry = now;
      Serial.printf("Wi-Fi not connected (status %d), retrying\n", WiFi.status());
      WiFi.disconnect();
      WiFi.begin(WIFI_SSID, WIFI_PASS);
    }
  } else if (!mqtt.connected()) {
    if (now - lastMqttTry > 3000) {
      lastMqttTry = now;
      connectMqtt();
    }
  }

  if (mqtt.connected()) {
    mqtt.loop();
    offlineSince = now;
    if (localMode) {
      localMode = false;
      Serial.println("Cloud back: following cloud commands again");
    }
  } else if (now - offlineSince > FALLBACK_MS) {
    // Local fallback: no cloud for a while, so close by itself when it rains
    if (!localMode) {
      localMode = true;
      Serial.println("Cloud unreachable: local rain rule active");
    }
    if (isWet() && !roofClosed) setRoof(true, "local fallback, rain detected offline");
  }

  // Send immediately when the sensor changes, plus every 2 s
  bool wet = isWet();
  if (wet != lastWet) {
    lastWet = wet;
    publishTelemetry();
  }
  if (now - lastPublish > PUBLISH_MS) {
    lastPublish = now;
    publishTelemetry();
  }
}
