"""Build your personal baseline ("what normal, alert you looks like").

Two ways:

1. From your alert check-ins (recommended once you have a few days of data):
     python baseline.py --from-checkins
     python baseline.py --from-checkins --days 2026-11-24 2026-11-26 2026-11-27 --kss-max 4 --lookback 30
   Pools every 3-min feature window from the LOOKBACK minutes before each check-in
   where you rated KSS <= KSS_MAX, across the given days.

2. From one stretch of one recording:
     python baseline.py                              # first 15 min of today's recording
     python baseline.py --day 2026-11-24 --start 09:00 --end 09:15

Both use robust statistics: the median as the "normal" value and a MAD-based spread
(1.4826 x median absolute deviation, which equals the SD for normally distributed data
but ignores outliers such as heart-rate spikes when you stand up), floored at SD_FLOOR.
"""
import argparse
import json
from datetime import datetime

import numpy as np
import pandas as pd

import config
from features import feature_series, load_day


def to_ts(day: str, hhmm: str) -> float:
    return pd.Timestamp(f"{day} {hhmm}").tz_localize(config.LOCAL_TZ).timestamp()


def robust_stats(col: pd.Series, floor: float):
    med = float(col.median())
    mad_sd = float(1.4826 * (col - med).abs().median())
    return med, max(mad_sd, floor)


def windows_from_stretch(args):
    data = load_day(args.day)
    ecg, face = data["ecg"], data["face"]
    if ecg.empty and face.empty:
        raise SystemExit(f"No data for {args.day}")
    first = min(s.t.min() for s in (ecg, face) if not s.empty)
    t0 = to_ts(args.day, args.start) if args.start else first
    t1 = to_ts(args.day, args.end) if args.end else t0 + args.minutes * 60
    if t1 - t0 < config.WINDOW_S * 2:
        raise SystemExit(f"Baseline stretch too short; need at least {2 * config.WINDOW_S // 60} min.")
    fs = feature_series(ecg[(ecg.t >= t0) & (ecg.t <= t1)] if not ecg.empty else ecg,
                        face[(face.t >= t0) & (face.t <= t1)] if not face.empty else face,
                        t_start=t0 + config.WINDOW_S, t_end=t1)
    desc = f"{args.day} {datetime.fromtimestamp(t0):%H:%M}-{datetime.fromtimestamp(t1):%H:%M}"
    meta = {"method": "stretch", "day": args.day, "start": t0, "end": t1}
    return fs, desc, meta


def windows_from_checkins(args):
    days = args.days or sorted(p.name for p in config.DATA_DIR.iterdir() if p.is_dir())
    parts, used = [], []
    for day in days:
        d = load_day(day)
        if d["checkins"].empty:
            continue
        fs = feature_series(d["ecg"], d["face"])
        if fs.empty:
            continue
        for _, c in d["checkins"][d["checkins"].kss <= args.kss_max].iterrows():
            # windows that END before the check-in started, within the lookback period
            w = fs[(fs.t > c.t - args.lookback * 60) & (fs.t <= c.t - 5)]
            if len(w):
                parts.append(w)
                used.append(f"{day} {pd.Timestamp(c.t, unit='s', tz='UTC').tz_convert(config.LOCAL_TZ):%H:%M} "
                            f"(KSS {int(c.kss)}, {len(w)} windows)")
    if not parts:
        raise SystemExit("No check-ins with usable data found.")
    # overlapping lookbacks from close check-ins would double count: drop duplicate windows
    fs = pd.concat(parts).drop_duplicates(subset="t")
    print("Check-ins used:\n  " + "\n  ".join(used))
    desc = f"{len(used)} alert check-ins across {len({u[:10] for u in used})} day(s)"
    meta = {"method": "checkins", "days": days, "kss_max": args.kss_max,
            "lookback_min": args.lookback, "checkins_used": used}
    return fs, desc, meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--from-checkins", action="store_true")
    ap.add_argument("--days", nargs="*")
    ap.add_argument("--kss-max", type=int, default=4)
    ap.add_argument("--lookback", type=float, default=30, help="minutes before each check-in")
    ap.add_argument("--day", default=datetime.now().date().isoformat())
    ap.add_argument("--start")
    ap.add_argument("--end")
    ap.add_argument("--minutes", type=float, default=15)
    args = ap.parse_args()

    fs, desc, meta = windows_from_checkins(args) if args.from_checkins else windows_from_stretch(args)
    old = json.loads(config.BASELINE_FILE.read_text()) if config.BASELINE_FILE.exists() else {}
    out = {**meta, "created": datetime.now().isoformat(timespec="seconds"), "n_windows": int(len(fs)),
           "features": {}}
    for key in ("weights", "threshold"):          # keep calibration results
        if key in old:
            out[key] = old[key]

    print(f"\nBaseline from {desc} ({len(fs)} windows of {config.WINDOW_S // 60} min)")
    for name in config.FEATURES:
        col = fs[name].dropna() if name in fs else pd.Series(dtype=float)
        if len(col) < 3:
            print(f"  {name:11s} not enough data - skipped")
            continue
        med, sd = robust_stats(col, config.SD_FLOOR[name])
        out["features"][name] = {"mean": med, "sd": sd, "n": int(len(col))}
        floored = " (floor)" if sd == config.SD_FLOOR[name] else ""
        print(f"  {name:11s} normal={med:8.3f}  spread={sd:6.3f}{floored}  n={len(col)}")

    if args.from_checkins and "ear_closed" in old:
        # past face.csv files were computed with this threshold; keep it so PERCLOS stays comparable
        out["ear_closed"] = old["ear_closed"]
        print(f"  eye-closed threshold kept at EAR < {out['ear_closed']:.3f} (keeps PERCLOS comparable with past data)")
    elif not args.from_checkins:
        face = load_day(args.day)["face"]
        if not face.empty:
            f = face[(face.t >= meta["start"]) & (face.t <= meta["end"]) & (face.face_frac >= 0.5)].ear.dropna()
            if len(f) > 30:
                out["ear_closed"] = float(np.median(f) * 0.7)   # eyes "closed" = below 70% of normal open-eye EAR
                print(f"  personal eye-closed threshold: EAR < {out['ear_closed']:.3f} (restart face_logger to use it)")

    config.DATA_DIR.mkdir(exist_ok=True)
    if config.BASELINE_FILE.exists():
        backup = config.DATA_DIR / f"baseline_backup_{datetime.now():%Y%m%d_%H%M%S}.json"
        backup.write_text(config.BASELINE_FILE.read_text())
        print(f"Previous baseline backed up to {backup.name}")
    config.BASELINE_FILE.write_text(json.dumps(out, indent=2))
    print(f"Saved {config.BASELINE_FILE}")


if __name__ == "__main__":
    main()