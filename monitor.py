"""Live monitor: every STEP_S seconds compute features, score fatigue, log it, and pop up
a break reminder when the score stays above threshold. Also prompts periodic check-ins.

  python monitor.py
  python monitor.py --no-checkins
"""
import argparse
import subprocess
import sys
import time
from collections import deque

import config
from csvlog import CsvLog
from fatigue import fatigue_score, load_baseline, threshold, weights
from features import load_day, window_features

HERE = config.ROOT


def spawn(script, *args):
    return subprocess.Popen([sys.executable, str(HERE / script), *map(str, args)])


def recent_popup_response(since: float):
    ev = load_day()["events"]
    if ev.empty:
        return None
    ev = ev[ev.t >= since]
    return None if ev.empty else ev.iloc[-1].event


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--no-checkins", action="store_true")
    ap.add_argument("--session-start", type=float, help="unix time run.py started (first check-in is timed from it)")
    args = ap.parse_args()

    baseline = load_baseline()
    w = weights()
    thr = threshold()
    names = list(config.FEATURES)
    scores_log = CsvLog(config.day_dir() / "scores.csv", ["t", "score", *names, *[f"z_{n}" for n in names]])
    events_log = CsvLog(config.day_dir() / "events.csv", ["t", "event", "score", "detail"])
    history = deque(maxlen=max(1, config.SUSTAIN_MIN * 60 // config.STEP_S))
    last_popup = 0.0
    popup_proc = checkin_proc = None
    # first check-in FIRST_CHECKIN_MIN after the session started (your "start" reference point),
    # then every CHECKIN_EVERY_MIN
    first_min = getattr(config, "FIRST_CHECKIN_MIN", 5)
    next_checkin = (args.session_start or time.time()) + first_min * 60
    checkin_trigger = "start"
    snooze_until = 0.0
    print(f"Monitoring. Pop-up when score > {thr:.2f} for {config.SUSTAIN_MIN} min. Ctrl-C to stop.")

    try:
        while True:
            now = time.time()
            data = load_day()
            feats = window_features(data["ecg"], data["face"], now)
            score, zs = fatigue_score(feats, baseline, w)
            scores_log.write([f"{now:.0f}", f"{score:.3f}",
                              *[f"{feats[n]:.4f}" for n in names],
                              *[f"{zs[n]:.3f}" if n in zs else "" for n in names]])
            history.append(score)
            top = sorted(zs.items(), key=lambda kv: -kv[1])[:2]
            reason = ", ".join(f"{k} {v:+.1f}σ" for k, v in top)
            print(f"{time.strftime('%H:%M:%S')}  score={score:+.2f}  {reason}")

            # Snooze handling: if the last pop-up was snoozed, hold off SNOOZE_MIN instead of the full cooldown
            if last_popup and popup_proc and popup_proc.poll() is not None:
                if recent_popup_response(last_popup) == "popup_snooze":
                    snooze_until = now + config.SNOOZE_MIN * 60
                    last_popup = 0.0
                popup_proc = None

            sustained = len(history) == history.maxlen and all(s > thr for s in history)
            cooled = now - last_popup > config.BREAK_COOLDOWN_MIN * 60 and now > snooze_until
            if sustained and cooled and popup_proc is None:
                events_log.write([f"{now:.0f}", "alert", f"{score:.2f}", reason])
                popup_proc = spawn("popup.py", "--score", f"{score:.2f}", "--threshold", f"{thr:.2f}", "--reason", f"Main drivers: {reason}")
                last_popup = now
                history.clear()

            if (not args.no_checkins and config.CHECKIN_EVERY_MIN and now >= next_checkin
                    and (checkin_proc is None or checkin_proc.poll() is not None) and popup_proc is None):
                checkin_proc = spawn("checkin.py", "--trigger", checkin_trigger)
                checkin_trigger = "scheduled"
                next_checkin = now + config.CHECKIN_EVERY_MIN * 60

            time.sleep(config.STEP_S)
    except KeyboardInterrupt:
        pass
    finally:
        scores_log.close()
        events_log.close()


if __name__ == "__main__":
    main()
