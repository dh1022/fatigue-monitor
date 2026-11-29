"""Baseline-relative fatigue score.

Each feature is z-scored against YOUR rested baseline, signed so positive = more
fatigued, clipped, and combined as a weighted mean over whichever features are
available right now (so it degrades gracefully if you look away or the strap drops).
"""
import json
import math

import config


def load_baseline(path=config.BASELINE_FILE) -> dict:
    if not path.exists():
        raise SystemExit("No baseline yet - record 10-15 min rested, then run: python baseline.py")
    return json.loads(path.read_text())


def weights() -> dict:
    """Config weights, overridden by calibrate.py output if present."""
    w = {k: v[0] for k, v in config.FEATURES.items()}
    try:
        w.update(json.loads(config.BASELINE_FILE.read_text()).get("weights", {}))
    except Exception:  # noqa: BLE001
        pass
    return w


def threshold() -> float:
    """Config threshold, overridden by calibrate.py --save if present."""
    try:
        return float(json.loads(config.BASELINE_FILE.read_text()).get("threshold", config.SCORE_THRESHOLD))
    except Exception:  # noqa: BLE001
        return config.SCORE_THRESHOLD


def zscores(feats: dict, baseline: dict) -> dict:
    zs = {}
    for name, (_, direction) in config.FEATURES.items():
        v, b = feats.get(name), baseline["features"].get(name)
        if v is None or b is None or (isinstance(v, float) and math.isnan(v)):
            continue
        z = (v - b["mean"]) / b["sd"]
        z = abs(z) if direction == 0 else z * direction
        zs[name] = max(-config.Z_CLIP, min(config.Z_CLIP, z))
    return zs


def fatigue_score(feats: dict, baseline: dict, w: dict | None = None):
    w = w or weights()
    zs = zscores(feats, baseline)
    total = sum(w[k] for k in zs)
    score = sum(w[k] * z for k, z in zs.items()) / total if total else float("nan")
    return score, zs
