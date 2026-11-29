"""Windowed features from the raw ECG and face logs."""
import math

import numpy as np
import pandas as pd

import config


def _read(path, **kw):
    try:
        return pd.read_csv(path, **kw)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame()


def load_day(day: str | None = None):
    d = config.day_dir(day)
    return {
        "ecg": _read(d / "ecg.csv"),
        "face": _read(d / "face.csv"),
        "checkins": _read(d / "checkins.csv"),
        "events": _read(d / "events.csv"),
        "scores": _read(d / "scores.csv"),
    }


def clean_rr(rr: np.ndarray) -> np.ndarray:
    """Drop physiologically implausible beats and ectopic/missed beats (>20% jump from the previous beat)."""
    rr = rr[(rr > 300) & (rr < 2000)]
    if len(rr) < 3:
        return rr
    keep = np.ones(len(rr), bool)
    keep[1:] = np.abs(np.diff(rr)) / rr[:-1] < 0.2
    return rr[keep]


def window_features(ecg: pd.DataFrame, face: pd.DataFrame, t_end: float, window: int = config.WINDOW_S) -> dict:
    nan = float("nan")
    out = {k: nan for k in config.FEATURES}
    out["t"] = t_end

    if not ecg.empty:
        e = ecg[(ecg.t > t_end - window) & (ecg.t <= t_end)]
        rr = clean_rr(e.rr_ms.dropna().to_numpy(float))
        if len(rr) >= 0.5 * window / 1.2:   # need roughly half the expected beats
            rmssd = math.sqrt(np.mean(np.diff(rr) ** 2))
            out["ln_rmssd"] = math.log(rmssd) if rmssd > 0 else nan
            out["hr"] = 60000 / rr.mean()
        elif len(e):
            out["hr"] = e.hr.mean()

    if not face.empty:
        f = face[(face.t > t_end - window) & (face.t <= t_end) & (face.face_frac >= 0.5)]
        if len(f) >= 0.5 * window:           # face visible for at least half the window
            mins = len(f) / 60
            out["blink_rate"] = f.blinks.sum() / mins
            out["perclos"] = f.perclos.mean()
            out["yawn_rate"] = f.yawns.sum() / mins * 10
            out["head_pitch"] = f.head_pitch.mean()
    return out


def feature_series(ecg, face, t_start=None, t_end=None, step=config.STEP_S) -> pd.DataFrame:
    ts = [s.t for s in (ecg, face) if not s.empty]
    if not ts:
        return pd.DataFrame()
    lo = t_start or min(s.min() for s in ts) + config.WINDOW_S
    hi = t_end or max(s.max() for s in ts)
    rows = [window_features(ecg, face, t) for t in np.arange(lo, hi + 1e-9, step)]
    return pd.DataFrame(rows)
