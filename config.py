"""Central settings. Tweak these rather than editing the scripts."""
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
MODELS_DIR = ROOT / "models"
BASELINE_FILE = DATA_DIR / "baseline.json"
LOCAL_TZ = "Europe/London"

# ---- Chest strap (standard BLE Heart Rate profile) ----
STRAP_NAME = "Polar"          # any substring of the strap's Bluetooth name; or pass --address
HR_MEASUREMENT_CHAR = "00002a37-0000-1000-8000-00805f9b34fb"

# ---- Camera ----
CAMERA_INDEX = 0
FACE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                  "face_landmarker/float16/1/face_landmarker.task")
EAR_CLOSED_DEFAULT = 0.20     # eye-aspect-ratio below this = eye closed (personalised by baseline.py)
MAR_YAWN = 0.60               # mouth-aspect-ratio above this = mouth wide open
YAWN_MIN_S = 1.5              # mouth must stay open this long to count as a yawn
BLINK_MAX_S = 0.5             # closures longer than this are "long closures", not blinks

# ---- Feature windows ----
WINDOW_S = 180                # features are computed over the last 3 minutes
STEP_S = 30                   # ...every 30 seconds

# ---- Fatigue score ----
# name: (weight, direction). direction +1 => higher than baseline = more fatigued,
# -1 => lower = more fatigued, 0 => any deviation counts (|z|).
FEATURES = {
    "ln_rmssd":   (1.0, -1),   # HRV drops with fatigue / sustained mental load
    "hr":         (0.5, +1),
    "blink_rate": (1.0, +1),   # blinks per minute
    "perclos":    (1.5, +1),   # fraction of time eyes closed: strongest single drowsiness marker
    "yawn_rate":  (0.75, +1),  # yawns per 10 min
    "head_pitch": (0.5, 0),    # head tilt drift from your baseline posture (degrees)
}
# Minimum std used when z-scoring, so a very stable baseline doesn't explode the z-scores
SD_FLOOR = {"ln_rmssd": 0.10, "hr": 3.0, "blink_rate": 3.0, "perclos": 0.03,
            "yawn_rate": 0.5, "head_pitch": 3.0}
Z_CLIP = 4.0

SCORE_THRESHOLD = 1.0         # weighted mean z above this = "fatigued"
SUSTAIN_MIN = 5               # ...for this many minutes before a break pop-up
BREAK_COOLDOWN_MIN = 30       # no repeat pop-up within this period
SNOOZE_MIN = 10
CHECKIN_EVERY_MIN = 30        # KSS + reaction-time check-in cadence (0 disables)
PVT_DURATION_S = 120


def day_dir(day: str | None = None) -> Path:
    p = DATA_DIR / (day or date.today().isoformat())
    p.mkdir(parents=True, exist_ok=True)
    return p
