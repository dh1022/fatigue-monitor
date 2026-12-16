"""Run one recording session from start to finish (v2 protocol).

  python session.py nback            # 50-min fixed 2-back task
  python session.py study            # 50 min of your own study/reading
  python session.py control          # 50 min watching a calm documentary (passive control)
  python session.py nback --minutes 3 --simulate   # quick test without strap or camera

Steps: short questionnaire -> strap check -> camera calibration (10 s) -> start check-in ->
task with check-ins every 15 min (live monitor running in the background) -> end check-in.
Everything is saved under data/<today>/, and one row per session in data/sessions.csv.
Press Ctrl-C ONCE to end a session early; the end check-in still opens.
"""
import argparse
import os
import subprocess
import sys
import time
import tkinter as tk
from datetime import datetime

import config
from ui import centre
from csvlog import CsvLog
from features import read_csv, rr_keep_mask


def hub_running():
    import socket
    if config.MQTT_HOST not in ("127.0.0.1", "localhost"):
        return True
    try:
        socket.create_connection((config.MQTT_HOST, config.MQTT_PORT), timeout=1).close()
        return True
    except OSError:
        return False

PY = sys.executable
TASK_TEXT = {
    "nback": "The n-back window will open. Keep going until it closes by itself.",
    "study": "Study or read at your desk, facing the screen. Phone away. Stay seated.",
    "control": "Watch a calm documentary on this screen. Don't use your phone. Stay seated.",
}
SESSION_HEADER = ["session_id", "type", "date", "start", "task_start", "end", "task_minutes", "sleep_hours",
                  "caffeine", "alcohol_24h", "notes", "ended_early"]


def run(script, *args, wait=True):
    cmd = [PY, str(config.ROOT / script), *map(str, args)]
    return subprocess.run(cmd) if wait else subprocess.Popen(cmd)


def questionnaire():
    root = tk.Tk()
    root.title("Before you start")
    root.attributes("-topmost", True)
    root.configure(padx=20, pady=16)
    fields = [("sleep", "Hours slept last night"), ("caffeine", "Caffeine today (what, when) - or 'none'"),
              ("alcohol", "Alcohol in the last 24 h? (y/n)"), ("notes", "Notes: 15-min lead-in done? Previous hour? Anything unusual (ill, stressed, music...)")]
    entries = {}
    for key, label in fields:
        tk.Label(root, text=label, anchor="w").pack(fill="x")
        e = tk.Entry(root, width=48)
        e.pack(fill="x", pady=(0, 8))
        entries[key] = e
    out = {}

    def ok():
        out.update({k: e.get().strip() for k, e in entries.items()})
        root.destroy()
    tk.Button(root, text="Start session", command=ok).pack(anchor="w", pady=6)
    centre(root)
    root.mainloop()
    return out


def strap_check(simulate):
    """Wait for heartbeats and check that few are rejected as noise."""
    print("\nChecking the chest strap (wet electrodes, strap snug)...")
    path = config.day_dir() / "ecg.csv"
    while True:
        time.sleep(30 if not simulate else 5)
        ecg = read_csv(path)
        recent = ecg[ecg.t > time.time() - 30] if not ecg.empty else ecg
        rr = recent.rr_ms.dropna().to_numpy(float) if not recent.empty else []
        if len(rr) < 15:
            msg = f"only {len(rr)} heartbeats in the last 30 s - is the strap on and connected?"
        else:
            rej = 1 - rr_keep_mask(rr).mean()
            if rej <= config.RR_REJECT_MAX:
                print(f"Strap OK: {len(rr)} beats, {rej:.0%} rejected.")
                return
            msg = f"{rej:.0%} of heartbeats look like noise"
        ans = input(f"Strap problem: {msg}.\nWet the electrodes / tighten the strap, then press Enter to re-check "
                    f"(or type s + Enter to start anyway): ")
        if ans.strip().lower() == "s":
            return


def wait_for_calibration(session, timeout=120):
    target = config.day_dir() / f"calib_{session}.json"
    end = time.time() + timeout
    while time.time() < end:
        if target.exists():
            return True
        time.sleep(1)
    print("Camera calibration did not finish - continuing without it.")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("type", choices=["nback", "study", "control"])
    ap.add_argument("--minutes", type=float, default=config.SESSION_MINUTES)
    ap.add_argument("--simulate", action="store_true")
    ap.add_argument("--live-alerts", action="store_true")
    ap.add_argument("--address", help="BLE address of the strap")
    ap.add_argument("--no-hub", action="store_true", help="run without hub.py (CSV only; nothing reaches the database)")
    args = ap.parse_args()

    start = datetime.now()
    session = f"{start:%Y%m%d_%H%M}_{args.type}"
    print(f"Session {session}")
    if not hub_running() and not args.no_hub:
        print("\nSTOPPED: hub.py isn't running, so this session would not reach the database or dashboard.\n"
              "Start it in another terminal first:  python hub.py\n"
              "(To record to CSV only on purpose, add --no-hub.)")
        sys.exit(1)
    q = questionnaire()
    procs, ended_early, task_start = [], False, None
    try:
        procs.append(run("sysmon.py", "--session", session, "--parent", os.getpid(), wait=False))
        ecg_args = ["--simulate"] if args.simulate else (["--address", args.address] if args.address else [])
        procs.append(run("ecg_logger.py", *ecg_args, wait=False))
        strap_check(args.simulate)
        print("\nCamera calibration: a window opens. Look at the screen with eyes open, then close your eyes "
              "until the beep.")
        procs.append(run("face_logger.py", "--calibrate", "--session", session, *(["--simulate"] if args.simulate else []), wait=False))
        wait_for_calibration(session)

        print("\nStart-of-session check-in...")
        run("checkin.py", "--trigger", "start", "--session", session)

        task_start = time.time()
        procs.append(run("monitor.py", "--session", session, "--task-start", f"{task_start:.0f}",
                         *(["--live-alerts"] if args.live_alerts else []), wait=False))
        print(f"\nTASK ({args.type}, {args.minutes:g} min): {TASK_TEXT[args.type]}")
        if args.type == "nback":
            run("nback.py", "--minutes", args.minutes, "--session", session)
        else:
            done, since = 0.0, 0.0
            while done < args.minutes * 60:
                time.sleep(1)
                done += 1
                since += 1
                if since >= config.CHECKIN_EVERY_MIN * 60 and done < args.minutes * 60 - 60:
                    run("checkin.py", "--trigger", "scheduled", "--session", session)
                    since = 0.0
                if int(done) % 300 == 0:
                    print(f"  {done / 60:.0f} of {args.minutes:g} min")
    except KeyboardInterrupt:
        ended_early = True
        print("\nEnding session early.")
    finally:
        try:
            print("\nEnd-of-session check-in...")
            run("checkin.py", "--trigger", "end", "--session", session)
        except KeyboardInterrupt:
            print("End check-in skipped.")
        for p in procs:
            if p.poll() is None:
                p.terminate()
        for p in procs:
            try:
                p.wait(timeout=5)
            except subprocess.TimeoutExpired:
                p.kill()
        end = datetime.now()
        log = CsvLog(config.DATA_DIR / "sessions.csv", SESSION_HEADER)
        log.write([session, args.type, f"{start:%Y-%m-%d}", f"{start:%H:%M:%S}",
                   datetime.fromtimestamp(task_start).strftime("%H:%M:%S") if task_start else "",
                   f"{end:%H:%M:%S}", f"{(end.timestamp() - task_start) / 60:.1f}" if task_start else "",
                   q.get("sleep", ""), q.get("caffeine", ""), q.get("alcohol", ""), q.get("notes", ""), int(ended_early)])
        log.close()
        try:
            from mqtt_pub import publish_once
            publish_once("session", {"session_id": session, "t": end.timestamp(), "type": args.type,
                                     "task_start": task_start, "end": end.timestamp(), "sleep_hours": q.get("sleep", ""),
                                     "caffeine": q.get("caffeine", ""), "alcohol_24h": q.get("alcohol", ""),
                                     "ended_early": ended_early})
        except Exception as e:  # noqa: BLE001
            print(f"[session] summary not published: {e}")
        print(f"Session {session} saved.")


if __name__ == "__main__":
    main()
