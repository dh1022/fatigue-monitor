"""Windowed features from the raw logs (v2): artefact-gated HRV, blink rate and duration, PERCLOS80."""
import math

import numpy as np
import pandas as pd

import config


def read_csv(path):
    try:
        return pd.read_csv(path)
    except (FileNotFoundError, pd.errors.EmptyDataError):
        return pd.DataFrame()


def load_day(day: str | None = None):
    d = config.day_dir(day)
    return {k: read_csv(d / f"{k}.csv") for k in ["ecg", "face", "acc", "checkins", "events", "scores", "nback"]}


class TailReader:
    """Reads only the new lines of a growing CSV each call, keeping the last `keep_s` seconds.
    Re-reading whole files every 30 s would get slow once the 130 Hz ECG and 50 Hz ACC files grow."""

    def __init__(self, path, keep_s):
        self.path, self.keep_s, self.pos, self.cols, self.df = path, keep_s, 0, None, pd.DataFrame()

    def read(self):
        import io
        try:
            with open(self.path, "r", encoding="utf-8") as f:
                f.seek(self.pos)
                chunk = f.read()
        except FileNotFoundError:
            return self.df
        if not chunk:
            return self.df
        last_nl = chunk.rfind("\n")
        if last_nl < 0:
            return self.df
        complete = chunk[:last_nl + 1]
        self.pos += len(complete.encode("utf-8"))
        if self.cols is None:
            header, _, complete = complete.partition("\n")
            self.cols = header.strip().split(",")
        if complete.strip():
            new = pd.read_csv(io.StringIO(complete), names=self.cols, header=None)
            self.df = pd.concat([self.df, new], ignore_index=True) if len(self.df) else new
        if len(self.df):
            self.df = self.df[self.df.t > self.df.t.max() - self.keep_s].reset_index(drop=True)
        return self.df


def acc_features(acc: pd.DataFrame, t_end: float, window: int):
    """Breathing rate (breaths/min) and motion (mg) from the chest accelerometer.

    Motion: SD of the acceleration magnitude after removing its 1-s moving average.
    Breathing: down-sample to 5 Hz, remove each axis's linear trend, take the first principal
    component (the axis the chest moves along), and find the spectral peak between 0.1 and 0.6 Hz
    (6-36 breaths/min) in a Hann-windowed FFT. Returned as NaN when the window is short or noisy.
    """
    nan = float("nan")
    if acc.empty:
        return nan, nan
    a = acc[(acc.t > t_end - window) & (acc.t <= t_end)]
    if len(a) < 0.8 * window * 50:
        return nan, nan
    xyz = a[["x_mg", "y_mg", "z_mg"]].to_numpy(float)
    mag = np.linalg.norm(xyz, axis=1)
    k = 50
    smooth = np.convolve(mag, np.ones(k) / k, mode="same")
    motion = float(np.std((mag - smooth)[k:-k]))
    n5 = len(xyz) // 10
    ds = xyz[:n5 * 10].reshape(n5, 10, 3).mean(axis=1)
    tt = np.arange(n5)
    ds = ds - np.column_stack([np.polyval(np.polyfit(tt, ds[:, j], 1), tt) for j in range(3)])
    _, _, vt = np.linalg.svd(ds - ds.mean(axis=0), full_matrices=False)
    sig = ds @ vt[0]
    spec = np.abs(np.fft.rfft(sig * np.hanning(len(sig)))) ** 2
    freqs = np.fft.rfftfreq(len(sig), d=0.2)
    band = (freqs >= 0.1) & (freqs <= 0.6)
    if not band.any() or spec[band].sum() == 0:
        return nan, motion
    peak = freqs[band][np.argmax(spec[band])]
    share = spec[band].max() / spec[(freqs > 0.05) & (freqs < 2)].sum()
    resp = float(peak * 60) if share > 0.15 else nan       # no clear peak = no estimate
    return resp, motion


def rr_keep_mask(rr: np.ndarray) -> np.ndarray:
    """True for beats kept: 300-2000 ms and within 20% of the previous beat (ectopic/missed beats out)."""
    keep = (rr > 300) & (rr < 2000)
    if len(rr) > 1:
        keep[1:] &= np.abs(np.diff(rr)) / rr[:-1] < 0.2
    return keep


def window_features(ecg: pd.DataFrame, face: pd.DataFrame, t_end: float, window: int = config.WINDOW_S,
                    acc: pd.DataFrame | None = None) -> dict:
    nan = float("nan")
    out = {"t": t_end, "ln_rmssd": nan, "hr": nan, "rr_reject": nan, "blink_rate": nan, "blink_dur": nan,
           "perclos80": nan, "closure": nan, "head_pitch": nan, "resp_rate": nan, "motion": nan}
    if acc is not None:
        out["resp_rate"], out["motion"] = acc_features(acc, t_end, window)

    if not ecg.empty and "rr_ms" in ecg:
        e = ecg[(ecg.t > t_end - window) & (ecg.t <= t_end)]
        rr = e.rr_ms.dropna().to_numpy(float)
        if len(rr) >= 0.5 * window / 1.2:
            keep = rr_keep_mask(rr)
            out["rr_reject"] = 1 - keep.mean()
            good = rr[keep]
            out["hr"] = 60000 / good.mean() if len(good) else nan
            if out["rr_reject"] <= config.RR_REJECT_MAX and len(good) > 10:
                rmssd = math.sqrt(np.mean(np.diff(good) ** 2))
                out["ln_rmssd"] = math.log(rmssd) if rmssd > 0 else nan

    if not face.empty and "valid_frac" in face:
        f = face[(face.t > t_end - window) & (face.t <= t_end) & (face.valid_frac >= 0.5)]
        if len(f) >= 0.5 * window:
            mins = len(f) / 60
            out["blink_rate"] = f.blinks.sum() / mins
            out["blink_dur"] = f.blink_dur_sum.sum() / f.blinks.sum() if f.blinks.sum() > 0 else nan
            out["perclos80"] = f.perclos80.mean()
            out["closure"] = f.closure.mean()
        fa = face[(face.t > t_end - window) & (face.t <= t_end) & (face.face_frac >= 0.5)]
        if len(fa):
            out["head_pitch"] = fa.head_pitch.mean()
    return out


def feature_series(ecg, face, t_start, t_end, step=config.STEP_S, acc=None) -> pd.DataFrame:
    return pd.DataFrame([window_features(ecg, face, t, acc=acc) for t in np.arange(t_start, t_end + 1e-9, step)])


def robust_baseline(fs: pd.DataFrame) -> dict:
    """Median and MAD-based spread (floored) of each score feature over the baseline windows."""
    base = {}
    for name in config.FEATURES:
        col = fs[name].dropna() if name in fs else pd.Series(dtype=float)
        if len(col) >= 3:
            med = float(col.median())
            sd = max(float(1.4826 * (col - med).abs().median()), config.SD_FLOOR[name])
            base[name] = {"median": med, "sd": sd, "n": int(len(col))}
    return base


def fatigue_score(feats: dict, base: dict):
    zs = {}
    for name, (w, direction) in config.FEATURES.items():
        v, b = feats.get(name), base.get(name)
        if b is None or v is None or (isinstance(v, float) and math.isnan(v)):
            continue
        z = (v - b["median"]) / b["sd"]
        z = abs(z) if direction == 0 else z * direction
        zs[name] = max(-config.Z_CLIP, min(config.Z_CLIP, z))
    total = sum(config.FEATURES[k][0] for k in zs)
    score = sum(config.FEATURES[k][0] * z for k, z in zs.items()) / total if total else float("nan")
    return score, zs
