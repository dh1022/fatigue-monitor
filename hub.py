"""The 'server side' of the system, in one process. Leave it running in its own terminal:

  python hub.py

  * MQTT broker   (local, 127.0.0.1:1883; skipped when secrets.env points at a cloud broker)
  * Ingest        subscribes to fatigue/#, stores every message in SQLite (data/fatigue.db)
                  with the time it was sent and received, so delivery latency can be measured
  * REST API      http://<this laptop>:8000/api/...  (needs the API key)
  * Web dashboard http://<this laptop>:8000/?key=<API key>  - open it on your phone on the same Wi-Fi

The broker is bound to this laptop only; only the API is reachable from the network, and only with
the key. No video or raw ECG ever leaves the laptop - only 30-s feature summaries and events.
"""
import asyncio
import json
import socket
import sqlite3
import threading
import time
from pathlib import Path

import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS messages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT, device TEXT, session_id TEXT, t REAL, sent REAL, received REAL, payload TEXT);
CREATE INDEX IF NOT EXISTS idx_kind_session ON messages(kind, session_id, t);
"""


def db_connect():
    config.DATA_DIR.mkdir(exist_ok=True)
    con = sqlite3.connect(config.DB_PATH, check_same_thread=False)
    con.executescript(SCHEMA)
    return con


# ---------------- ingest ----------------
def start_ingest():
    import paho.mqtt.client as mqtt
    con = db_connect()
    lock = threading.Lock()
    stats = {"n": 0}

    def on_connect(client, userdata, flags, rc, props=None):
        client.subscribe(f"{config.MQTT_ROOT}/#", qos=config.MQTT_QOS)
        print("[ingest] subscribed")

    def on_message(client, userdata, msg):
        received = time.time()
        try:
            p = json.loads(msg.payload)
            kind = msg.topic.rsplit("/", 1)[-1]
            with lock:
                con.execute("INSERT INTO messages(kind, device, session_id, t, sent, received, payload) VALUES (?,?,?,?,?,?,?)",
                            (kind, p.get("device"), p.get("session_id", ""), p.get("t", p.get("sent")),
                             p.get("sent"), received, msg.payload.decode()))
                con.commit()
            stats["n"] += 1
        except Exception as e:  # noqa: BLE001
            print(f"[ingest] bad message on {msg.topic}: {e}")

    c = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=f"{config.DEVICE_ID}-ingest")
    if config.MQTT_USER:
        c.username_pw_set(config.MQTT_USER, config.MQTT_PASS)
    if config.MQTT_TLS:
        import ssl
        c.tls_set(cert_reqs=ssl.CERT_REQUIRED)
    c.on_connect, c.on_message = on_connect, on_message
    c.reconnect_delay_set(1, 30)
    c.connect_async(config.MQTT_HOST, config.MQTT_PORT, keepalive=30)
    c.loop_start()
    return c


# ---------------- API ----------------
def make_app():
    from fastapi import FastAPI, Header, HTTPException, Query
    from fastapi.responses import HTMLResponse

    app = FastAPI(title="Fatigue monitor API")
    con = db_connect()

    def check(key_header, key_query):
        if (key_header or key_query) != config.API_KEY:
            raise HTTPException(status_code=401, detail="missing or wrong API key")

    def rows(sql, args=()):
        cur = con.execute(sql, args)
        return [dict(zip([c[0] for c in cur.description], r)) for r in cur.fetchall()]

    @app.get("/", response_class=HTMLResponse)
    def index():
        return (Path(__file__).parent / "web" / "index.html").read_text(encoding="utf-8")

    @app.get("/api/sessions")
    def sessions(x_api_key: str | None = Header(None), key: str | None = Query(None)):
        check(x_api_key, key)
        return rows("""SELECT session_id, MIN(t) AS start, MAX(t) AS last, COUNT(*) AS messages
                       FROM messages WHERE session_id != '' GROUP BY session_id ORDER BY start DESC""")

    @app.get("/api/{kind}")
    def data(kind: str, session: str | None = None, since: float = 0, limit: int = 5000,
             x_api_key: str | None = Header(None), key: str | None = Query(None)):
        check(x_api_key, key)
        if kind == "stats":
            s = rows("""SELECT kind, COUNT(*) AS n, AVG(received - sent) * 1000 AS mean_latency_ms,
                        MAX(received - sent) * 1000 AS max_latency_ms FROM messages GROUP BY kind""")
            size = config.DB_PATH.stat().st_size if config.DB_PATH.exists() else 0
            return {"by_kind": s, "db_bytes": size}
        q = "SELECT payload FROM messages WHERE kind = ? AND t > ?"
        args = [kind, since]
        if session:
            q += " AND session_id = ?"
            args.append(session)
        q += " ORDER BY t LIMIT ?"
        args.append(limit)
        return [json.loads(r["payload"]) for r in rows(q, args)]

    return app


# ---------------- broker ----------------
async def run_broker():
    from amqtt.broker import Broker
    cfg = {"listeners": {"default": {"type": "tcp", "bind": f"127.0.0.1:{config.MQTT_PORT}"}},
           "sys_interval": 0, "auth": {"allow-anonymous": True, "plugins": ["auth_anonymous"]},
           "topic-check": {"enabled": False}}
    broker = Broker(cfg)
    await broker.start()
    print(f"[broker] MQTT broker on 127.0.0.1:{config.MQTT_PORT}")
    return broker


def lan_ip():
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("10.255.255.255", 1))
        return s.getsockname()[0]
    except Exception:  # noqa: BLE001
        return "127.0.0.1"


async def main():
    import uvicorn
    local = config.MQTT_HOST in ("127.0.0.1", "localhost")
    broker = await run_broker() if local else None
    if not local:
        print(f"[broker] using external broker {config.MQTT_HOST}:{config.MQTT_PORT} (TLS={config.MQTT_TLS})")
    await asyncio.sleep(0.5)
    ingest = start_ingest()
    if config.API_KEY == "change-me":
        print("[api] WARNING: default API key - set FM_API_KEY in secrets.env")
    print(f"[api] dashboard: http://{lan_ip()}:{config.API_PORT}/?key={config.API_KEY}")
    server = uvicorn.Server(uvicorn.Config(make_app(), host=config.API_HOST, port=config.API_PORT, log_level="warning"))
    try:
        await server.serve()
    finally:
        ingest.loop_stop()
        if broker:
            await broker.shutdown()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
