"""Start everything for a recording session. Ctrl-C stops all of it.

  python run.py                      # strap + camera, no monitor (use this for the baseline recording)
  python run.py --monitor            # + live fatigue score, break pop-ups and check-ins (needs baseline.json)
  python run.py --monitor --preview  # + camera preview window
  python run.py --simulate --monitor # no hardware: fake strap and face data, for testing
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
args = ap.parse_args()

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
if args.monitor:
    if not config.BASELINE_FILE.exists():
        print("No baseline.json yet - record ~15 min rested with `python run.py`, then `python baseline.py`.")
    else:
        time.sleep(config.WINDOW_S if not args.simulate else 2)  # let the first window fill
        procs.append(subprocess.Popen(py + [str(config.ROOT / "monitor.py")]))

print("Running. Ctrl-C to stop. Dashboard: streamlit run dashboard.py")
try:
    while all(p.poll() is None for p in procs):
        time.sleep(1)
    print("A process exited - stopping the rest.")
except KeyboardInterrupt:
    pass
finally:
    for p in procs:
        p.terminate()
    for p in procs:
        p.wait(timeout=5)
