"""MQTT publisher used by the monitor, check-ins, n-back and session runner.

Topics: fatigue/<device>/<kind>, kind in {features, events, checkins, nback, session}.
Payload: JSON with the data plus `sent` (unix time) so the ingest service can measure latency.
QoS 1 (at-least-once). Messages published while the broker is unreachable are kept in a local
buffer and sent on reconnect; the CSV files remain the primary record either way.
"""
import json
import math
import ssl
import threading
import time
from collections import deque

import config

try:
    import paho.mqtt.client as mqtt
except ImportError:  # pipeline optional: everything else works without it
    mqtt = None


def _clean(v):
    """JSON has no NaN/inf: send null instead (numpy numbers become plain floats)."""
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    try:
        f = float(v)
    except (TypeError, ValueError):
        return v
    if isinstance(v, bool) or isinstance(v, int):
        return v
    return f if math.isfinite(f) else None


class Publisher:
    def __init__(self, client_id: str, buffer_max: int = 20000):
        self.buffer = deque(maxlen=buffer_max)
        self.connected = False
        self.stats = {"published": 0, "buffered_max": 0}
        self.lock = threading.Lock()
        self.client = None
        if mqtt is None:
            print("[mqtt] paho-mqtt not installed - publishing disabled (pip install paho-mqtt)")
            return
        self.client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{config.DEVICE_ID}-{client_id}")
        if config.MQTT_USER:
            self.client.username_pw_set(config.MQTT_USER, config.MQTT_PASS)
        if config.MQTT_TLS:
            self.client.tls_set(cert_reqs=ssl.CERT_REQUIRED)
        self.client.on_connect = self._on_connect
        self.client.on_disconnect = lambda *a, **k: setattr(self, "connected", False)
        self.client.reconnect_delay_set(1, 30)
        try:
            self.client.connect_async(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
            self.client.loop_start()
        except Exception as e:  # noqa: BLE001
            print(f"[mqtt] cannot start client: {e}")

    def _on_connect(self, client, userdata, flags, reason_code, properties=None):
        if reason_code == 0:
            self.connected = True
            self._flush()
        else:
            print(f"[mqtt] broker refused connection: {reason_code}")

    def _flush(self):
        with self.lock:
            while self.buffer and self.connected:
                topic, payload = self.buffer.popleft()
                self.client.publish(topic, payload, qos=config.MQTT_QOS)
                self.stats["published"] += 1

    def publish(self, kind: str, data: dict):
        if self.client is None:
            return
        payload = json.dumps(_clean({**data, "device": config.DEVICE_ID, "sent": time.time()}), allow_nan=False)
        topic = f"{config.MQTT_ROOT}/{config.DEVICE_ID}/{kind}"
        with self.lock:
            self.buffer.append((topic, payload))
            self.stats["buffered_max"] = max(self.stats["buffered_max"], len(self.buffer))
        if self.connected:
            self._flush()

    def close(self, wait_s: float = 3.0):
        if self.client is None:
            return
        end = time.time() + wait_s
        while self.buffer and time.time() < end:
            time.sleep(0.1)
        self.client.loop_stop()
        self.client.disconnect()


def publish_once(kind: str, data: dict, wait_s: float = 3.0):
    """For short-lived scripts (a check-in): connect, publish one message, leave."""
    p = Publisher(kind)
    end = time.time() + wait_s
    while not p.connected and time.time() < end:
        time.sleep(0.05)
    p.publish(kind, data)
    p.close(wait_s)
