"""Start everything for a recording session. Ctrl-C stops all of it.

  python run.py                      # strap + camera, no monitor (use this for the baseline recording)
  python run.py --monitor            # + live fatigue score, break pop-ups and check-ins (needs baseline.json)
  python run.py --monitor --preview  # + camera preview window
  python run.py --simulate --monitor # no hardware: fake strap and face data, for testing

With --monitor, a "start" check-in opens 5 min in (FIRST_CHECKIN_MIN) and an "end" check-in
opens when you press Ctrl-C (skip it with --no-end-checkin), so every session has a clear
start-vs-end comparison.
"""
import argparse
import subprocess
import sys
import time

import config

ap = argparse.ArgumentParser()
ap.add_argument("--monitor", action="store_true")
ap.add_argument("--preview", action="store_true")
ap.add_argument("--simulate", action="store_true")
ap.add_argument("--no-face", action="store_true")
ap.add_argument("--no-ecg", action="store_true")
ap.add_argument("--address", help="BLE address of the strap")
ap.add_argument("--no-end-checkin", action="store_true")
args = ap.parse_args()
session_start = time.time()

py = [sys.executable]
procs = []
if not args.no_ecg:
    cmd = py + [str(config.ROOT / "ecg_logger.py")]
    cmd += ["--simulate"] if args.simulate else (["--address", args.address] if args.address else [])
    procs.append(subprocess.Popen(cmd))
if not args.no_face:
    cmd = py + [str(config.ROOT / "face_logger.py")]
    cmd += ["--simulate"] if args.simulate else (["--preview"] if args.preview else [])
    procs.append(subprocess.Popen(cmd))
monitoring = args.monitor and config.BASELINE_FILE.exists()
if args.monitor and not monitoring:
    print("No baseline.json yet - record ~15 min rested with `python run.py`, then `python baseline.py`.")

print("Running. Ctrl-C (once) to stop. Dashboard: streamlit run dashboard.py")
interrupted = False
try:
    if monitoring:
        time.sleep(config.WINDOW_S if not args.simulate else 2)  # let the first window fill
        procs.append(subprocess.Popen(py + [str(config.ROOT / "monitor.py"),
                                            "--session-start", f"{session_start:.0f}"]))
    while all(p.poll() is None for p in procs):
        time.sleep(1)
    print("A process exited - stopping the rest.")
except KeyboardInterrupt:
    interrupted = True
finally:
    for p in procs:
        if p.poll() is None:
            p.terminate()
    for p in procs:
        try:
            p.wait(timeout=5)
        except subprocess.TimeoutExpired:
            p.kill()

if monitoring and interrupted and not args.no_end_checkin:
    print("Recording stopped. Opening your end-of-session check-in...")
    try:
        subprocess.run(py + [str(config.ROOT / "checkin.py"), "--trigger", "end"])
    except KeyboardInterrupt:
        print("End check-in skipped.")
