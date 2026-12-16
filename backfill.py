"""Backfill the database from the CSV files for sessions recorded while hub.py was not running.

    python backfill.py                # every complete session with no messages in the database
    python backfill.py <session_id>   # one session

Writes the same message kinds the live system publishes (features, checkins, nback, events, session) straight
into data/fatigue.db, with "backfilled": true in each payload and no send time, so latency statistics
(received - sent) ignore them. Safe to run while hub.py is running; it refuses a session that already has
messages of that kind. Prints counts only.
"""
import json
import math
import sqlite3
import sys
import time
from datetime import datetime

import pandas as pd

import config

TIME_COLS = {"t"}


def clean(v):
    if isinstance(v, float) and math.isnan(v):
        return None
    if hasattr(v, "item"):
        v = v.item()
    return None if (isinstance(v, float) and math.isnan(v)) else v


def rows_for(path, sid):
    if not path.exists():
        return []
    df = pd.read_csv(path)
    if "session_id" not in df.columns:
        return []
    return [{k: clean(v) for k, v in r.items()} for r in df[df.session_id == sid].to_dict("records")]


def backfill(con, s):
    sid, day = s["session_id"], s["date"]
    d = config.DATA_DIR / day
    existing = dict(con.execute("SELECT kind, COUNT(*) FROM messages WHERE session_id=? GROUP BY kind", (sid,)).fetchall())
    to_ts = lambda hms: datetime.strptime(f"{day} {hms}", "%Y-%m-%d %H:%M:%S").timestamp() if isinstance(hms, str) and hms else None
    end = to_ts(s["end"])
    msgs = {
        "features": rows_for(d / "scores.csv", sid),
        "checkins": rows_for(d / "checkins.csv", sid),
        "nback": [],
        "events": rows_for(d / "events.csv", sid),
        "session": [{"session_id": sid, "t": end, "type": s["type"], "task_start": to_ts(s["task_start"]), "end": end,
                     "sleep_hours": clean(s.get("sleep_hours")), "caffeine": clean(s.get("caffeine")),
                     "alcohol_24h": clean(s.get("alcohol_24h")), "ended_early": bool(s.get("ended_early"))}],
    }
    nb = rows_for(d / "nback.csv", sid)
    if nb:   # one message per block, as nback.py publishes: block accuracy from the trial rows
        df = pd.DataFrame(nb)
        for b, g in df.groupby("block"):
            m = {"session_id": sid, "t": float(g.t.max()), "block": int(b)}
            if "n" in g:
                m["n"] = int(g.n.iloc[0])
            if "correct" in g:
                m["accuracy"] = float(g.correct.mean())
            if {"is_target", "responded"} <= set(g.columns):
                tg, nt = g[g.is_target == 1], g[g.is_target == 0]
                m["hit_rate"] = float(tg.responded.mean()) if len(tg) else None
                m["false_alarm_rate"] = float(nt.responded.mean()) if len(nt) else None
            msgs["nback"].append(m)
    now, added = time.time(), {}
    for kind, items in msgs.items():
        if not items:
            continue
        if existing.get(kind):
            print(f"  {kind}: already has {existing[kind]} messages, skipped")
            continue
        for p in items:
            p = {**p, "device": config.DEVICE_ID, "backfilled": True}
            con.execute("INSERT INTO messages(kind, device, session_id, t, sent, received, payload) VALUES (?,?,?,?,?,?,?)",
                        (kind, config.DEVICE_ID, sid, p.get("t"), None, now, json.dumps(p, allow_nan=False)))
        added[kind] = len(items)
    con.commit()
    print(f"  added: {added or 'nothing'}")


def main():
    sessions = pd.read_csv(config.DATA_DIR / "sessions.csv", dtype=str).fillna("")
    con = sqlite3.connect(config.DB_PATH, timeout=10)
    if len(sys.argv) > 1:
        chosen = sessions[sessions.session_id == sys.argv[1]]
        if chosen.empty:
            sys.exit(f"No session {sys.argv[1]} in sessions.csv")
    else:
        have = {r[0] for r in con.execute("SELECT DISTINCT session_id FROM messages")}
        chosen = sessions[(~sessions.session_id.isin(have)) & (sessions.ended_early != "1")]
    if chosen.empty:
        print("Nothing to backfill: every complete session is already in the database.")
    for _, s in chosen.iterrows():
        print(f"Backfilling {s.session_id}")
        backfill(con, s.to_dict())
    con.close()


if __name__ == "__main__":
    main()
