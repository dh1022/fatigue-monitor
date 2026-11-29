"""Generate a fake 6-hour recording day instantly, so you can try baseline/calibrate/dashboard
before you have real data.   python simulate_day.py --day 2000-01-01
"""
import argparse
import random

import numpy as np
import pandas as pd

import config


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--day", default="2000-01-01")
    ap.add_argument("--hours", type=float, default=6)
    args = ap.parse_args()
    rng = np.random.default_rng(1)
    t0 = pd.Timestamp(f"{args.day} 09:00").tz_localize(config.LOCAL_TZ).timestamp()
    t_end = t0 + args.hours * 3600

    def fatigue(t):  # rises through each 2-h block, partly recovers after a break, plus a post-lunch dip
        h = (t - t0) / 3600
        block = (h % 2) / 2
        return min(1, 0.15 + 0.6 * block + (0.25 if 4 < h < 5 else 0))

    ecg, t = [], t0
    while t < t_end:
        f = fatigue(t)
        rr = rng.normal(870 - 130 * f, 50 - 30 * f)
        if rng.random() < 0.003:
            rr *= 1.6  # occasional missed beat, to exercise the artefact filter
        ecg.append((round(t, 3), round(60000 / rr), round(rr, 1)))
        t += rr / 1000
    face = []
    for s in range(int(t0), int(t_end)):
        f = fatigue(s)
        present = rng.random() > 0.05
        face.append((s, 1.0 if present else 0.0, round(rng.normal(0.29 - 0.04 * f, 0.01), 4),
                     round(float(np.clip(rng.normal(0.02 + 0.12 * f, 0.02), 0, 1)), 3),
                     rng.poisson((14 + 12 * f) / 60), int(rng.random() < 0.01 * f), int(rng.random() < 0.003 * f),
                     round(rng.normal(0.1, 0.03), 4), round(rng.normal(-4 - 7 * f, 1.5), 2)))
    checkins = []
    for c in np.arange(t0 + 1200, t_end, 2400):
        f = fatigue(c)
        kss = int(np.clip(round(2 + 6.5 * f + rng.normal(0, 0.8)), 1, 9))
        med = rng.normal(260 + 120 * f, 15)
        checkins.append((int(c), kss, round(med), round(med * 1.1), int(rng.poisson(4 * f)), int(rng.random() < .3),
                         20, "scheduled"))

    d = config.day_dir(args.day)
    pd.DataFrame(ecg, columns=["t", "hr", "rr_ms"]).to_csv(d / "ecg.csv", index=False)
    pd.DataFrame(face, columns=["t", "face_frac", "ear", "perclos", "blinks", "long_closures", "yawns", "mar",
                                "head_pitch"]).to_csv(d / "face.csv", index=False)
    pd.DataFrame(checkins, columns=["t", "kss", "pvt_median_ms", "pvt_mean_ms", "pvt_lapses", "pvt_false_starts",
                                    "pvt_n", "trigger"]).to_csv(d / "checkins.csv", index=False)
    pd.DataFrame([(int(t0 + 6600), "alert", 1.6, "perclos +2.8σ"), (int(t0 + 6640), "popup_break", 1.6, "40s"),
                  (int(t0 + 13800), "alert", 1.9, "perclos +3.1σ"), (int(t0 + 13900), "popup_snooze", 1.9, "100s")],
                 columns=["t", "event", "score", "detail"]).to_csv(d / "events.csv", index=False)
    print(f"Wrote simulated day to {d}. Next:\n  python baseline.py --day {args.day} --start 09:00 --end 09:15\n"
          f"  python calibrate.py --days {args.day}\n  streamlit run dashboard.py")


if __name__ == "__main__":
    main()
