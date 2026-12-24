"""Decision engine for the Predictive Pathway Roof.

Listens to the ESP32, asks the rain model for a forecast and decides
whether the roof should open, close or prepare.
"""
import json
import threading
import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import paho.mqtt.client as mqtt
import requests

from rain_features import LAT, LON, TZ, predict_now

BROKER = "localhost"
PORT = 1883

TOPIC_TELEMETRY = "roof/telemetry"
TOPIC_STATUS = "roof/status"
TOPIC_CMD = "roof/cmd"
TOPIC_MODE = "roof/mode"
TOPIC_OVERRIDE = "roof/override"
TOPIC_ENGINE = "roof/engine"

# All in seconds.
# confirm: plate must stay wet this long before closing when no rain is forecast
# hold:    dry with no rain forecast this long before reopening
# maxwait: reopen after being dry this long, even if rain is still forecast
TIMERS = {
    "real": {"confirm": 15, "hold": 300, "maxwait": 900, "predict": 600},
    "demo": {"confirm": 5, "hold": 10, "maxwait": 15, "predict": 60},
}

START_MODE = "demo"
COMPARE_OPENMETEO = True
LOCAL_TZ = ZoneInfo(TZ)


class Rules:
    def __init__(self):
        self.wet_since = None
        self.dry_since = None
        self.clear_since = None  # dry and no rain forecast

    def check(self, now, wet, rain_expected, closed, preparing, timers):
        ignored = None

        if wet:
            if self.wet_since is None:
                self.wet_since = now
            self.dry_since = None
        else:
            # a short wet spell with no rain forecast is treated as a splash
            if (self.wet_since is not None and not closed and not rain_expected
                    and now - self.wet_since < timers["confirm"]):
                ignored = ("IGNORED", f"wet for {now - self.wet_since:.0f} s, dried before the "
                                      f"{timers['confirm']} s check (splash or cleaning?)")
            self.wet_since = None
            if self.dry_since is None:
                self.dry_since = now

        if not wet and not rain_expected:
            if self.clear_since is None:
                self.clear_since = now
        else:
            self.clear_since = None

        if wet and not closed:
            if rain_expected:
                return "CLOSE", "sensor wet and rain expected"
            wet_for = now - self.wet_since
            if wet_for >= timers["confirm"]:
                return "CLOSE", f"sensor wet for {wet_for:.0f} s, local rain not in forecast"
            return None, None

        if not wet and not closed:
            if rain_expected and not preparing:
                return "PREPARE", "rain expected, sensor still dry"
            if not rain_expected and preparing:
                return "OPEN", "rain no longer expected, warning cleared"

        if closed and not wet:
            if self.clear_since is not None and now - self.clear_since >= timers["hold"]:
                return "OPEN", f"dry and no rain expected for {now - self.clear_since:.0f} s"
            if now - self.dry_since >= timers["maxwait"]:
                return "OPEN", f"dry for {now - self.dry_since:.0f} s although rain is still forecast"

        return ignored or (None, None)


class Store:
    """MongoDB is optional: the roof keeps working if it's down."""

    def __init__(self):
        self.db = None
        try:
            from pymongo import MongoClient
            client = MongoClient("mongodb://localhost:27017/", serverSelectionTimeoutMS=2000)
            client.admin.command("ping")
            self.db = client["roof"]
            print("MongoDB connected")
        except Exception as e:
            print(f"MongoDB not available ({e}), running without storage")

    def save(self, collection, doc):
        if self.db is None:
            return
        try:
            self.db[collection].insert_one({"ts": datetime.now(timezone.utc), **doc})
        except Exception as e:
            print(f"Could not save to {collection}: {e}")


def openmeteo_rain_chance():
    """Open-Meteo's own forecast for the next 2 hours. Only shown for comparison."""
    r = requests.get("https://api.open-meteo.com/v1/forecast", params={
        "latitude": LAT,
        "longitude": LON,
        "hourly": "precipitation_probability",
        "forecast_days": 2,
        "timezone": TZ,
    }, timeout=20)
    r.raise_for_status()
    hourly = r.json()["hourly"]

    # the API answers in Malaysia time, so look up the hour in Malaysia time (the VM clock is UTC)
    this_hour = datetime.now(LOCAL_TZ).strftime("%Y-%m-%dT%H:00")
    if this_hour not in hourly["time"]:
        return None
    i = hourly["time"].index(this_hour)
    next_two = [p for p in hourly["precipitation_probability"][i + 1:i + 3] if p is not None]
    return max(next_two) / 100 if next_two else None


class Engine:
    def __init__(self):
        self.lock = threading.Lock()
        self.rules = Rules()
        self.store = Store()

        self.mode = START_MODE
        self.override = "auto"

        self.wet = False
        self.closed = False
        self.preparing = False
        self.esp_online = False
        self.has_data = False

        self.model = {"prob": None, "rain_expected": False, "threshold": None}
        self.openmeteo = None
        self.last_prediction = 0
        self.last_command = (None, 0)
        self.last_decision = None

        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id="roof-engine")
        self.client.on_connect = self.on_connect
        self.client.on_message = self.on_message

    def on_connect(self, client, userdata, flags, reason_code, properties):
        print(f"Connected to broker ({reason_code})")
        client.subscribe([(TOPIC_TELEMETRY, 0), (TOPIC_STATUS, 0), (TOPIC_MODE, 0), (TOPIC_OVERRIDE, 0)])

    def on_message(self, client, userdata, msg):
        text = msg.payload.decode("utf-8", "replace").strip()
        with self.lock:
            if msg.topic == TOPIC_TELEMETRY:
                try:
                    data = json.loads(text)
                except ValueError:
                    print(f"Bad telemetry: {text}")
                    return
                self.wet = bool(data.get("rain"))
                self.closed = data.get("roof") == "CLOSED"
                self.preparing = bool(data.get("prepare"))
                self.has_data = True
                self.esp_online = True
                self.store.save("telemetry", data)

            elif msg.topic == TOPIC_STATUS:
                self.esp_online = text == "online"
                print(f"ESP32 is {text}")

            elif msg.topic == TOPIC_MODE and text in TIMERS:
                self.mode = text
                self.last_prediction = 0
                self.log("MODE", f"switched to {text} timers {TIMERS[text]}")

            elif msg.topic == TOPIC_OVERRIDE and text in ("auto", "rain", "clear", "manual"):
                self.override = text
                self.log("OVERRIDE", f"forecast set to {text}")

    def rain_expected(self):
        if self.override == "rain":
            return True
        if self.override == "clear":
            return False
        return bool(self.model["rain_expected"])

    def predict(self):
        try:
            p = predict_now()
        except Exception as e:
            print(f"Prediction failed, keeping the last one: {e}")
            return
        self.model = {"prob": p["prob"], "rain_expected": p["rain_expected"],
                      "time": p["time"], "threshold": p["threshold"]}

        if COMPARE_OPENMETEO:
            try:
                self.openmeteo = openmeteo_rain_chance()
            except Exception as e:
                print(f"Open-Meteo comparison failed: {e}")

        self.store.save("predictions", {**self.model, "openmeteo_prob": self.openmeteo, "inputs": p["inputs"]})
        om = "n/a" if self.openmeteo is None else f"{self.openmeteo:.0%}"
        verdict = "rain expected" if self.model["rain_expected"] else "no rain expected"
        print(f"Prediction: our model {self.model['prob']:.0%} ({verdict}), Open-Meteo {om}")

    def log(self, action, reason):
        prob = self.model["prob"]
        if prob is not None:
            extra = f", override {self.override}" if self.override != "auto" else ""
            reason = f"{reason} (model {prob:.0%}{extra})"
        now = datetime.now(LOCAL_TZ).isoformat(timespec="seconds")
        self.last_decision = {"action": action, "reason": reason, "time": now}
        print(f"[{now}] {action}: {reason}")
        self.store.save("decisions", {"action": action, "reason": reason, "mode": self.mode,
                                      "override": self.override, "wet": self.wet,
                                      "model_prob": prob, "rain_expected": self.rain_expected()})

    def send(self, command, reason):
        last, sent_at = self.last_command
        if command == last and time.time() - sent_at < 5:
            return  # give the ESP32 a moment to report the new state
        self.client.publish(TOPIC_CMD, command)
        self.last_command = (command, time.time())
        self.log(command, reason)

    def publish_state(self):
        state = {
            "mode": self.mode,
            "override": self.override,
            "timers": TIMERS[self.mode],
            "model_prob": self.model["prob"],
            "threshold": self.model["threshold"],
            "rain_expected": self.rain_expected(),
            "openmeteo_prob": self.openmeteo,
            "esp_online": self.esp_online,
            "last_decision": self.last_decision,
        }
        self.client.publish(TOPIC_ENGINE, json.dumps(state), retain=True)

    def run(self):
        self.client.connect(BROKER, PORT, 60)
        self.client.loop_start()
        print(f"Decision engine running in {self.mode} mode. Ctrl+C to stop.")
        last_state = 0
        try:
            while True:
                now = time.time()
                if now - self.last_prediction >= TIMERS[self.mode]["predict"]:
                    self.last_prediction = now
                    self.predict()

                with self.lock:
                    if self.has_data and self.esp_online and self.override != "manual":
                        action, reason = self.rules.check(now, self.wet, self.rain_expected(),
                                                          self.closed, self.preparing, TIMERS[self.mode])
                        if action == "IGNORED":
                            self.log(action, reason)
                        elif action:
                            self.send(action, reason)

                    if now - last_state >= 2:
                        last_state = now
                        self.publish_state()

                time.sleep(0.5)
        except KeyboardInterrupt:
            print("Stopping")
        finally:
            self.client.loop_stop()
            self.client.disconnect()


if __name__ == "__main__":
    Engine().run()
