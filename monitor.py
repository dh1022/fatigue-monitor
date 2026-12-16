"""Live monitor v2, started by session.py.

Every STEP_S seconds: compute the last 3 minutes of features. Task minutes 2-10 build this session's
baseline; after that, each window is scored against it. Strap quality is checked continuously and
you are told to re-wet the strap when too many beats are rejected.

Break alerts are logged silently by default, because a pop-up in the middle of a recording would
interrupt the fatigue being measured. Use --live-alerts to show them (for a demo).
"""
import argparse
import json
import subprocess
import sys
import time
from collections import deque

import config
from csvlog import CsvLog
from features import TailReader, fatigue_score, robust_baseline, window_features
from mqtt_pub import Publisher

NAMES = list(config.FEATURES)
EXTRA = ["rr_reject", "closure", "head_pitch", "resp_rate", "motion"]


def checkin_open():
    """True while a check-in window is open (lock younger than 10 min, so a crashed check-in can't block forever)."""
    try:
        return time.time() - config.CHECKIN_LOCK.stat().st_mtime < 600
    except FileNotFoundError:
        return False


def popup(*args):
    return subprocess.Popen([sys.executable, str(config.ROOT / "popup.py"), *map(str, args)])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--task-start", type=float, required=True)
    ap.add_argument("--live-alerts", action="store_true")
    args = ap.parse_args()

    d = config.day_dir()
    scores = CsvLog(d / "scores.csv", ["t", "session_id", "phase", "score", *NAMES, *EXTRA, *[f"z_{n}" for n in NAMES]])
    events = CsvLog(d / "events.csv", ["t", "event", "score", "detail", "session_id"])
    b_lo = args.task_start + (config.BASELINE_FROM_MIN * 60 + config.WINDOW_S)
    b_hi = args.task_start + config.BASELINE_TO_MIN * 60
    base_rows, base = [], None
    keep = config.WINDOW_S + 120
    readers = {k: TailReader(d / f"{k}.csv", keep) for k in ["ecg", "face", "acc"]}
    pub = Publisher("monitor")
    history = deque(maxlen=max(1, config.SUSTAIN_MIN * 60 // config.STEP_S))
    bad_strap = 0
    last_strap_warn = last_alert = 0.0
    print(f"[monitor] baseline from task minute {config.BASELINE_FROM_MIN} to {config.BASELINE_TO_MIN}")

    try:
        while True:
            now = time.time()
            data = {k: r.read() for k, r in readers.items()}
            f = window_features(data["ecg"], data["face"], now, acc=data["acc"])
            phase, score, zs = "warmup", float("nan"), {}
            if b_lo <= now <= b_hi + config.STEP_S:
                phase = "baseline"
                base_rows.append(f)
            if base is None and now > b_hi:
                import pandas as pd
                base = robust_baseline(pd.DataFrame(base_rows)) if base_rows else {}
                (d / f"baseline_{args.session}.json").write_text(json.dumps(base, indent=2))
                print(f"[monitor] session baseline set from {len(base_rows)} windows: "
                      + ", ".join(f"{k}={v['median']:.3g}" for k, v in base.items()))
            if base is not None and phase != "baseline":
                phase = "scoring"
                score, zs = fatigue_score(f, base)
                history.append(score)
                scored = {k: v for k, v in zs.items() if config.FEATURES[k][0] > 0}
                top = ", ".join(f"{k} {v:+.1f}" for k, v in sorted(scored.items(), key=lambda kv: -kv[1])[:2])
                print(f"[monitor] {time.strftime('%H:%M:%S')} score {score:+.2f}  {top}")
                sustained = len(history) == history.maxlen and all(s > config.SCORE_THRESHOLD for s in history)
                if sustained and now - last_alert > config.BREAK_COOLDOWN_MIN * 60:
                    ev = "alert" if args.live_alerts else "alert_silent"
                    events.write([f"{now:.0f}", ev, f"{score:.2f}", top, args.session])
                    pub.publish("events", {"session_id": args.session, "t": now, "event": ev, "score": score, "detail": top})
                    if args.live_alerts:
                        popup("--score", f"{score:.2f}", "--reason", f"Main drivers: {top}")
                    last_alert = now
                    history.clear()
            pub.publish("features", {"session_id": args.session, "t": now, "phase": phase, "score": score,
                                     **{n: f[n] for n in NAMES + EXTRA}, **{f"z_{n}": zs[n] for n in zs}})
            scores.write([f"{now:.0f}", args.session, phase, f"{score:.3f}",
                          *[f"{f[n]:.4f}" for n in NAMES], *[f"{f[n]:.4f}" for n in EXTRA],
                          *[f"{zs[n]:.3f}" if n in zs else "" for n in NAMES]])

            rej = f["rr_reject"]
            bad_strap = bad_strap + 1 if (rej != rej or rej > config.RR_REJECT_MAX) else 0  # NaN counts as bad
            # Held while a check-in is open so it never interrupts a PVT; it fires at the first step after.
            if (bad_strap >= config.STRAP_WARN_STEPS and now - last_strap_warn > config.STRAP_WARN_COOLDOWN_MIN * 60
                    and not checkin_open()):
                msg = "no heartbeats received" if rej != rej else f"{rej:.0%} of heartbeats are noise"
                print(f"[monitor] STRAP WARNING: {msg} - wet the electrodes and tighten the strap")
                events.write([f"{now:.0f}", "strap_warning", "", msg, args.session])
                pub.publish("events", {"session_id": args.session, "t": now, "event": "strap_warning", "detail": msg})
                popup("--strap", msg)
                last_strap_warn = now
            time.sleep(config.STEP_S)
    except KeyboardInterrupt:
        pass
    finally:
        scores.close()
        events.close()
        pub.close()


if __name__ == "__main__":
    main()
