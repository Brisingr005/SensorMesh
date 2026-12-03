#pragma once
// Copied as node.h into each sketch folder. See README.md for wiring.
#include <Arduino.h>
#include <ArduinoJson.h>
#include <DHT.h>
#include <HTTPClient.h>
#include <NetworkClientSecure.h>
#include <WebServer.h>
#include <WiFi.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <time.h>
#include "secrets.h"
#include "flame_config.h"

class SensorMeshNode {
 public:
  void begin() {
    Serial.begin(115200);
    delay(300);
    Serial.printf("\nSensorMesh %s | DHT22 GPIO15 | flame GPIO2 | override OFF\n", DEVICE_ID);
    // Bias an open/floating digital input toward the inactive state. Use DO,
    // not the module's analog AO output. Never drive GPIO2 as an output LED.
    pinMode(2, SENSOR_FLAME_ACTIVE_LOW ? INPUT_PULLUP : INPUT_PULLDOWN);
    dht_.begin();
    if (xTaskCreate(sampleTask, "sensors", 4096, this, 1, nullptr) != pdPASS) {
      Serial.println("ERROR: sampler failed; measurements will remain invalid.");
    }
    WiFi.persistent(false);
    WiFi.mode(WIFI_STA);
    WiFi.setAutoReconnect(true);
    WiFi.begin(WIFI_SSID, WIFI_PASSWORD);
    configTime(0, 0, "pool.ntp.org", "time.google.com");
    secureClient_.setCACert(CA_CERT);
    secureClient_.setHandshakeTimeout(3);
    if (!SECURE_NODE) {
      web_.on("/api/sensor", HTTP_GET, [this]() {
        JsonDocument doc;
        fill(doc);
        // Diagnostic from this SAME bait, not an independent reference.
        const Sample s = snapshot();
        doc["flame_raw_level"] = s.raw;
        doc["flame_stable_level"] = s.stableRaw;
        doc["flame_active_low"] = SENSOR_FLAME_ACTIVE_LOW;
        if (s.flameValid) { doc["sensor_flame_diagnostic"] = s.flame; }
        else { doc["sensor_flame_diagnostic"] = nullptr; }
        if (s.dhtValid && now()-s.dhtAt<=10000) {
          doc["sensor_temperature_c_diagnostic"] = s.temperature;
        } else { doc["sensor_temperature_c_diagnostic"] = nullptr; }
        doc["firmware_version"] = "bait-auth-v3";
        respond(200, doc);
      });
      web_.on("/api/override", HTTP_POST, [this]() { if (authorizedOperator()) overrideRequest(); });
      web_.on("/api/override/reset", HTTP_POST, [this]() {
        if (!authorizedOperator()) return;
        overrideOn_ = false;
        pending_ = true;
        JsonDocument doc; doc["ok"] = true; doc["message"] = "Sensor reporting restored";
        respond(200, doc);
      });
      web_.onNotFound([this]() { error(404, "Unknown endpoint"); });
    }
  }

  void tick() {
    expire();
    if (now()-lastFlameDiagnostic_>=1000) {
      lastFlameDiagnostic_=now();
      const Sample s=snapshot();
      Serial.printf("FLAME_INPUT %s GPIO2 raw=%d stable=%d active_low=%d sensor_flame=%d valid=%d override=%d\n",
                    DEVICE_ID,s.raw,s.stableRaw,SENSOR_FLAME_ACTIVE_LOW ? 1 : 0,
                    s.flame ? 1 : 0,s.flameValid ? 1 : 0,overrideOn_ ? 1 : 0);
    }
    if (WiFi.status() != WL_CONNECTED) {
      if (now() - lastWifiRetry_ >= 10000) {
        lastWifiRetry_ = now(); WiFi.reconnect();
        Serial.println("Wi-Fi not connected; retrying.");
      }
      delay(5); return;
    }
    if (!bootReady_) {
      uint8_t bytes[8]; esp_fill_random(bytes, sizeof(bytes));
      for (size_t i=0; i<8; ++i) { snprintf(boot_+i*2, 3, "%02x", bytes[i]); }
      bootReady_ = true;
      Serial.printf("%s IP: %s\n", DEVICE_ID, WiFi.localIP().toString().c_str());
      if (!SECURE_NODE) { web_.begin(); }
    }
    if (!SECURE_NODE) { web_.handleClient(); }
    if (SECURE_NODE && time(nullptr) < 1735689600) {
      if (now()-lastAttempt_ > 5000) {
        lastAttempt_ = now(); Serial.println("Waiting for NTP time to validate HTTPS certificate.");
      }
      delay(5); return;
    }
    if ((pending_ && now()-lastAttempt_ >= 250) || now()-lastAttempt_ >= 2500) {
      JsonDocument doc; fill(doc);
      doc["seq"] = sequence_++;
      String payload; serializeJson(doc, payload);
      HTTPClient http;
      http.setConnectTimeout(1500); http.setTimeout(1500); http.setReuse(false);
      const String url = String(SECURE_NODE ? "https://" : "http://") + PI_HOST +
                         (SECURE_NODE ? ":8443/telemetry" : ":5000/telemetry");
      bool started = SECURE_NODE ? http.begin(secureClient_, url) : http.begin(plainClient_, url);
      int code = -1;
      if (started) {
        http.addHeader("Authorization", String("Bearer ") + DEVICE_TOKEN);
        http.addHeader("Content-Type", "application/json");
        code = http.POST(payload); http.end();
      }
      secureClient_.stop(); plainClient_.stop();
      lastAttempt_ = now(); pending_ = false;
      // Do not print the authentication token or Wi-Fi password.
      Serial.printf("%s | ", DEVICE_ID);
      serializeJson(doc, Serial);
      Serial.printf(" | Pi HTTP=%d (200=saved; negative=connection/TLS failure)\n", code);
    }
    delay(2);
  }

 private:
  struct Sample {
    int raw = -1, stableRaw = -1;
    float temperature = NAN, humidity = NAN;
    bool dhtValid = false, flame = false, flameValid = false;
    uint64_t sampledAt = 0, dhtAt = 0;
  };
  DHT dht_{15, DHT22};
  WebServer web_{80};
  NetworkClient plainClient_;
  NetworkClientSecure secureClient_;
  portMUX_TYPE mux_ = portMUX_INITIALIZER_UNLOCKED;
  Sample sample_;
  bool bootReady_ = false, overrideOn_ = false, forcedFlame_ = false, pending_ = true;
  bool overrideFlame_ = false, overrideTemperature_ = false;
  float forcedTemperature_ = 0;
  uint64_t overrideUntil_ = 0, lastAttempt_ = 0, lastWifiRetry_ = 0;
  uint64_t sequence_ = 0;
  uint64_t lastFlameDiagnostic_ = 0;
  char boot_[17] = "";
  static constexpr bool FLAME_ACTIVE_LOW = SENSOR_FLAME_ACTIVE_LOW;
  static uint64_t now() { return static_cast<uint64_t>(esp_timer_get_time())/1000; }

  static void sampleTask(void* context) {
    auto* self = static_cast<SensorMeshNode*>(context);
    uint64_t candidateSince = now(), nextDht = now()+2100;
    bool candidate = digitalRead(2) == (FLAME_ACTIVE_LOW ? LOW : HIGH);
    for (;;) {
      uint64_t stamp = now();
      int raw=digitalRead(2);
      bool observed = raw == (FLAME_ACTIVE_LOW ? LOW : HIGH);
      if (observed != candidate) { candidate=observed; candidateSince=stamp; }
      portENTER_CRITICAL(&self->mux_);
      self->sample_.sampledAt = stamp;
      self->sample_.raw = raw;
      if (stamp-candidateSince >= 100) {
        self->sample_.flame = candidate; self->sample_.flameValid = true;
        self->sample_.stableRaw = raw;
      }
      portEXIT_CRITICAL(&self->mux_);
      if (stamp >= nextDht) {
        float h=self->dht_.readHumidity(), t=self->dht_.readTemperature();
        bool valid=isfinite(t) && isfinite(h) && t>=-40 && t<=80 && h>=0 && h<=100;
        portENTER_CRITICAL(&self->mux_);
        self->sample_.temperature=t; self->sample_.humidity=h;
        self->sample_.dhtValid=valid; self->sample_.dhtAt=now();
        portEXIT_CRITICAL(&self->mux_);
        nextDht=now()+2500;
      }
      vTaskDelay(pdMS_TO_TICKS(20));
    }
  }

  Sample snapshot() {
    portENTER_CRITICAL(&mux_); Sample s=sample_; portEXIT_CRITICAL(&mux_); return s;
  }
  void expire() {
    if (overrideOn_ && now()>=overrideUntil_) {
      overrideOn_=false; pending_=true; Serial.println("Override expired; sensor reporting restored.");
    }
  }
  void fill(JsonDocument& doc) {
    expire(); const Sample s=snapshot();
    doc["device_id"]=DEVICE_ID; doc["boot_id"]=boot_; doc["seq"]=sequence_;
    if (s.dhtValid && now()-s.dhtAt<=10000) {
      doc["temperature_c"]=(overrideOn_ && overrideTemperature_) ? forcedTemperature_ : s.temperature;
      doc["humidity_percent"]=s.humidity;
    } else { doc["temperature_c"]=nullptr; doc["humidity_percent"]=nullptr; }
    if (s.flameValid && now()-s.sampledAt<=1000) {
      doc["flame"] = (overrideOn_ && overrideFlame_) ? forcedFlame_ : s.flame;
    } else { doc["flame"]=nullptr; }
  }
  void respond(int status, const JsonDocument& doc) {
    String body; serializeJson(doc, body);
    web_.sendHeader("Cache-Control", "no-store"); web_.send(status, "application/json", body);
    Serial.printf("bait access | source=%s | endpoint=%s | response=%d\n",
                  web_.client().remoteIP().toString().c_str(), web_.uri().c_str(), status);
  }
  void error(int status, const char* message) {
    JsonDocument doc; doc["error"]=message; respond(status,doc);
  }
  bool authorizedOperator() {
    static_assert(sizeof(CONTROL_PASSWORD) >= 33, "Configure a separate random operator password in secrets.h");
    if (web_.header("Authorization").startsWith("Digest ") &&
        web_.authenticate("operator", CONTROL_PASSWORD)) return true;
    web_.requestAuthentication(DIGEST_AUTH, "SensorMesh bait");
    Serial.printf("bait access | source=%s | endpoint=%s | response=401\n",
                  web_.client().remoteIP().toString().c_str(), web_.uri().c_str());
    return false;
  }
  void overrideRequest() {
    String raw=web_.arg("plain");
    if (raw.length()>256) { error(413,"Body too large"); return; }
    JsonDocument body;
    if (deserializeJson(body,raw,DeserializationOption::NestingLimit(2)) ||
        !body.is<JsonObject>()) {
      error(400,"Use flame (boolean), temperature_c (number), and ttl_seconds 1..120"); return;
    }
    uint32_t ttl=30;
    bool hasFlame=false, hasTemperature=false;
    float temperature=0;
    for (JsonPair field : body.as<JsonObject>()) {
      if (!strcmp(field.key().c_str(),"ttl_seconds")) {
        if (field.value().is<bool>() || !field.value().is<uint32_t>()) { error(400,"Invalid TTL"); return; }
        ttl=field.value().as<uint32_t>();
      } else if (!strcmp(field.key().c_str(),"flame")) {
        if (!field.value().is<bool>()) { error(400,"flame must be a JSON boolean"); return; }
        hasFlame=true;
      } else if (!strcmp(field.key().c_str(),"temperature_c")) {
        if (field.value().is<bool>() || !field.value().is<double>()) {
          error(400,"temperature_c must be a number in -40..80"); return;
        }
        temperature=field.value().as<float>();
        if (!isfinite(temperature) || temperature < -40 || temperature > 80) {
          error(400,"temperature_c must be in -40..80"); return;
        }
        hasTemperature=true;
      } else { error(400,"Unknown field"); return; }
    }
    if (!hasFlame && !hasTemperature) { error(400,"Supply flame or temperature_c or both"); return; }
    if (ttl<1 || ttl>120) { error(400,"TTL must be 1..120"); return; }
    // This changes reporting only, not sensor sampling or firmware execution.
    // Each successful request replaces the previous override. Unspecified
    // channels follow their sensors. Invalid requests preserve the old state.
    forcedFlame_=body["flame"].as<bool>(); forcedTemperature_=temperature;
    overrideFlame_=hasFlame; overrideTemperature_=hasTemperature; overrideOn_=true;
    overrideUntil_=now()+ttl*1000ULL; pending_=true;
    JsonDocument reply; reply["ok"]=true; reply["expires_in_seconds"]=ttl; respond(200,reply);
  }
};
