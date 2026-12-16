"""System monitor for the efficiency analysis: every 60 s, logs CPU and memory of the whole laptop and of each
fatigue-monitor process (loggers, monitor, n-back, check-ins and hub.py) to data/<day>/system.csv.
Also warns in the terminal if the hub stops during a session.

    python sysmon.py --session <id> --parent <pid of session.py>

Needs psutil (pip install psutil); without it, it prints a note and exits, and the session carries on.
"""
import argparse
import os
import time

import config
from csvlog import CsvLog

HEADER = ["t", "session_id", "n_cpus", "cpu_total_pct", "mem_used_pct", "process", "cpu_pct", "rss_mb", "hub_up"]
SCRIPTS = ("ecg_logger.py", "face_logger.py", "monitor.py", "nback.py", "checkin.py", "popup.py", "hub.py", "sysmon.py")


def hub_running():
    """Same check as session.py: is the local MQTT broker inside hub.py accepting connections?"""
    import socket
    if config.MQTT_HOST not in ("127.0.0.1", "localhost"):
        return True
    try:
        socket.create_connection((config.MQTT_HOST, config.MQTT_PORT), timeout=1).close()
        return True
    except OSError:
        return False


def script_name(p):
    try:
        for part in p.cmdline():
            base = os.path.basename(part)
            if base in SCRIPTS:
                return base
    except Exception:  # noqa: BLE001  (process ended or access denied)
        return None
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--session", required=True)
    ap.add_argument("--parent", type=int, required=True)
    ap.add_argument("--every", type=float, default=60)
    args = ap.parse_args()
    try:
        import psutil
    except ImportError:
        print("[sysmon] psutil not installed, so CPU/memory are not logged this session (pip install psutil).")
        return

    log = CsvLog(config.day_dir() / "system.csv", HEADER)
    tracked = {}            # pid -> psutil.Process, kept so cpu_percent has a previous sample
    psutil.cpu_percent(None)
    hub_was_up = hub_running()
    n_cpus = psutil.cpu_count() or 1
    while True:
        try:
            parent = psutil.Process(args.parent)
        except psutil.NoSuchProcess:
            break
        procs = [parent, *parent.children(recursive=True)]
        procs += [p for p in psutil.process_iter() if script_name(p) == "hub.py"]
        for p in procs:
            if p.pid not in tracked and script_name(p):
                tracked[p.pid] = p
                try:
                    p.cpu_percent(None)     # prime; the first reading is always 0
                except psutil.Error:
                    pass
        time.sleep(args.every)
        now = time.time()
        cpu_total = psutil.cpu_percent(None)
        mem = psutil.virtual_memory().percent
        hub_up = hub_running()
        if hub_was_up and not hub_up:
            print("\n" + "!" * 70 + "\n[sysmon] hub.py has STOPPED: nothing is reaching the database or dashboard.\n"
                  "Restart it in its own terminal: python hub.py   (data is still saved to CSV)\n" + "!" * 70)
        hub_was_up = hub_up
        for pid, p in list(tracked.items()):
            try:
                log.write([f"{now:.0f}", args.session, n_cpus, f"{cpu_total:.1f}", f"{mem:.1f}", script_name(p),
                           f"{p.cpu_percent(None):.1f}", f"{p.memory_info().rss / 2**20:.1f}", int(hub_up)])
            except psutil.Error:
                tracked.pop(pid)     # process has ended (e.g. a finished check-in)


if __name__ == "__main__":
    main()
