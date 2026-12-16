"""Settings for fatigue monitor v2 (mental fatigue, session-relative baseline)."""
from datetime import date
from pathlib import Path

ROOT = Path(__file__).parent
DATA_DIR = ROOT / "data"
MODELS_DIR = ROOT / "models"
LOCAL_TZ = "Europe/London"

# ---- Chest strap ----
STRAP_NAME = "Polar"
HR_MEASUREMENT_CHAR = "00002a37-0000-1000-8000-00805f9b34fb"
RR_REJECT_MAX = 0.15          # a window with more rejected beats than this has no HRV
STRAP_WARN_STEPS = 4          # warn after this many 30-s steps in a row above RR_REJECT_MAX (2 min)
STRAP_WARN_COOLDOWN_MIN = 10

# ---- Camera ----
CAMERA_INDEX = 0              # overridden by FM_CAMERA in secrets.env (run find_camera.py to pick)
FACE_MODEL_URL = ("https://storage.googleapis.com/mediapipe-models/face_landmarker/"
                  "face_landmarker/float16/1/face_landmarker.task")
CALIB_OPEN_S = 5              # eyes-open phase of the per-session calibration
CALIB_CLOSED_S = 4            # eyes-closed phase
PERCLOS_CLOSURE = 0.8         # standard PERCLOS: eyelid at least 80% closed
BLINK_CLOSURE = 0.5           # a blink/closure event starts at 50% closure
BLINK_MAX_S = 0.5
MAR_YAWN = 0.60
YAWN_MIN_S = 1.5
LOOK_AWAY_DEG = 15            # head pitch this far from the calibration pose = looking away (phone, notes)

# ---- Session protocol ----
SESSION_MINUTES = 50          # task time, excluding check-ins
CHECKIN_EVERY_MIN = 15
PVT_DURATION_S = 120
BASELINE_FROM_MIN = 2         # baseline = task minutes 2-10 (skips the onset response)
BASELINE_TO_MIN = 10

# ---- n-back task ----
NBACK_N = 2                   # fixed difficulty so accuracy is comparable across the session
NBACK_TRIALS_PER_BLOCK = 40   # 40 x 2.5 s = 100 s per block
NBACK_STIM_MS = 500
NBACK_TRIAL_MS = 2500
NBACK_TARGET_RATE = 0.30
NBACK_REST_S = 5

# ---- Features and score ----
WINDOW_S = 180
STEP_S = 30
# Pre-specified (not fitted), equal weights. Directions from the mental-fatigue literature:
# +1: higher than the session baseline = more fatigued; 0: direction not assumed (|z|).
# (weight, direction). Weight 0 = still computed and logged as z_<name>, but not in the fatigue score.
# Amended 9 Dec 2026 (see report, Appendix B): the score uses RMSSD and blink rate only.
FEATURES = {
    "ln_rmssd":   (1.0, +1),   # vagal HRV rises with time-on-task (Matuz 2021; Goodman 2025 meta-analysis)
    "hr":         (0.0, 0),    # secondary: direction contested (rises in Goodman 2025, falls in Matuz 2021)
    "blink_rate": (1.0, +1),   # rises with time-on-task (Gergelyfi 2015; Zargari Marandi 2018)
    "blink_dur":  (0.0, +1),   # secondary: mixed evidence, closer to drowsiness (Gergelyfi 2015)
    "perclos80":  (0.0, +1),   # secondary: validated for sleepiness, not effort fatigue (Abe 2023)
}
SD_FLOOR = {"ln_rmssd": 0.10, "hr": 2.0, "blink_rate": 3.0, "blink_dur": 0.02, "perclos80": 0.02}
Z_CLIP = 4.0
SCORE_THRESHOLD = 1.0
SUSTAIN_MIN = 5
BREAK_COOLDOWN_MIN = 30
SNOOZE_MIN = 10


def day_dir(day: str | None = None) -> Path:
    p = DATA_DIR / (day or date.today().isoformat())
    p.mkdir(parents=True, exist_ok=True)
    return p

# ---- IoT pipeline (MQTT -> ingest -> SQLite -> REST API) ----
# Defaults run everything on this laptop: `python hub.py` starts a local broker, the ingest service
# and the API. For a cloud broker (e.g. HiveMQ Cloud, TLS on 8883), put these in secrets.env
# (never commit it): FM_MQTT_HOST, FM_MQTT_PORT, FM_MQTT_TLS=1, FM_MQTT_USER, FM_MQTT_PASS, FM_API_KEY
import os as _os


def _load_secrets():
    p = ROOT / "secrets.env"
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.strip().startswith("#"):
                k, v = line.split("=", 1)
                _os.environ.setdefault(k.strip(), v.strip())


_load_secrets()
DEVICE_ID = _os.environ.get("FM_DEVICE_ID", "desk-01")
MQTT_HOST = _os.environ.get("FM_MQTT_HOST", "127.0.0.1")
MQTT_PORT = int(_os.environ.get("FM_MQTT_PORT", "1883"))
MQTT_TLS = _os.environ.get("FM_MQTT_TLS", "0") == "1"
MQTT_USER = _os.environ.get("FM_MQTT_USER", "")
MQTT_PASS = _os.environ.get("FM_MQTT_PASS", "")
MQTT_ROOT = "fatigue"
MQTT_QOS = 1                  # at-least-once delivery
API_HOST = "0.0.0.0"          # reachable from your phone on the same Wi-Fi
API_PORT = 8000
API_KEY = _os.environ.get("FM_API_KEY", "change-me")
CAMERA_INDEX = int(_os.environ.get("FM_CAMERA", CAMERA_INDEX))
DB_PATH = DATA_DIR / "fatigue.db"
CHECKIN_LOCK = DATA_DIR / ".checkin_open"   # exists while a check-in window is open (pop-ups wait)
