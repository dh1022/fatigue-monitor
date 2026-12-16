"""Camera logger v2: per-session calibration, standard PERCLOS, blink duration, look-away filter.

Writes one row per second to data/<day>/face.csv. No images are stored.

  python face_logger.py --calibrate --session S1   # 10-s calibration window, then logs headless
  python face_logger.py --preview                   # keep a preview window open (q to quit)
  python face_logger.py --simulate                  # fake data for testing

Calibration: 5 s looking at the screen with eyes open, then 4 s with eyes closed. That gives
this session's fully-open and fully-closed eye openness (lighting and camera angle change between
sessions) and your normal head angle. Eyelid closure per frame is then
    closure = (EAR_open - EAR) / (EAR_open - EAR_closed), clipped to 0..1
PERCLOS80 = share of frames with closure >= 0.8 (the standard definition).
Frames where the head is tilted more than LOOK_AWAY_DEG from the calibration pose (phone, notes)
are marked as looking away and left out of the eye measures.
"""
import argparse
import json
import math
import random
import time
import urllib.request

import numpy as np

import config
from ui import screen_size
from csvlog import CsvLog

HEADER = ["t", "face_frac", "valid_frac", "ear", "closure", "perclos80", "perclos50", "blinks",
          "blink_dur_sum", "long_closures", "yawns", "mar", "head_pitch"]
LEFT_EYE = [33, 160, 158, 133, 153, 144]
RIGHT_EYE = [362, 385, 387, 263, 373, 380]
MOUTH = (13, 14, 78, 308)
DEFAULT_CALIB = {"ear_open": 0.28, "ear_closed": 0.12, "pitch0": 0.0, "default": True}


def eye_aspect_ratio(pts, idx):
    p = [pts[i] for i in idx]
    return (math.dist(p[1], p[5]) + math.dist(p[2], p[4])) / (2 * math.dist(p[0], p[3]) + 1e-6)


def mouth_aspect_ratio(pts):
    top, bottom, left, right = (pts[i] for i in MOUTH)
    return math.dist(top, bottom) / (math.dist(left, right) + 1e-6)


def pitch_from_matrix(m):
    r = np.asarray(m)[:3, :3]
    return math.degrees(math.atan2(r[2, 1], r[2, 2]))


def closure_of(ear, calib):
    span = max(calib["ear_open"] - calib["ear_closed"], 1e-3)
    return float(np.clip((calib["ear_open"] - ear) / span, 0.0, 1.0))


def beep():
    try:
        import winsound
        winsound.Beep(880, 300)
    except Exception:  # noqa: BLE001
        print("\a", end="", flush=True)


class EventDetector:
    """Blinks (with duration), long closures and yawns from per-frame closure and MAR."""

    def __init__(self):
        self.closed_since = None
        self.open_since = None
        self.yawning = False

    def update(self, t, closure, mar):
        ev = {"blinks": 0, "blink_dur_sum": 0.0, "long_closures": 0, "yawns": 0}
        if closure >= config.BLINK_CLOSURE:
            self.closed_since = self.closed_since or t
        elif self.closed_since is not None:
            dur = t - self.closed_since
            if 0.05 <= dur <= config.BLINK_MAX_S:
                ev["blinks"], ev["blink_dur_sum"] = 1, dur
            elif dur > config.BLINK_MAX_S:
                ev["long_closures"] = 1
            self.closed_since = None
        if mar > config.MAR_YAWN:
            self.open_since = self.open_since or t
            if not self.yawning and t - self.open_since >= config.YAWN_MIN_S:
                ev["yawns"], self.yawning = 1, True
        else:
            self.open_since, self.yawning = None, False
        return ev


class SecondAggregator:
    def __init__(self, log):
        self.log, self.sec = log, None
        self._reset()

    def _reset(self):
        self.frames = self.face = self.valid = self.c80 = self.c50 = 0
        self.ears, self.closures, self.mars, self.pitches = [], [], [], []
        self.ev = {"blinks": 0, "blink_dur_sum": 0.0, "long_closures": 0, "yawns": 0}

    def add(self, t, face=False, valid=False, ear=None, closure=None, mar=None, pitch=None, ev=None):
        s = int(t)
        if self.sec is not None and s != self.sec:
            self.flush()
        self.sec = s
        self.frames += 1
        if not face:
            return
        self.face += 1
        self.pitches.append(pitch)
        self.mars.append(mar)
        if not valid:
            return
        self.valid += 1
        self.ears.append(ear)
        self.closures.append(closure)
        self.c80 += closure >= config.PERCLOS_CLOSURE
        self.c50 += closure >= config.BLINK_CLOSURE
        for k, v in (ev or {}).items():
            self.ev[k] += v

    def flush(self):
        if self.frames:
            m = lambda xs: f"{np.nanmean(xs):.4f}" if xs else ""  # noqa: E731
            v = self.valid
            self.log.write([self.sec, f"{self.face / self.frames:.2f}", f"{v / self.frames:.2f}", m(self.ears),
                            m(self.closures), f"{self.c80 / v:.3f}" if v else "", f"{self.c50 / v:.3f}" if v else "",
                            self.ev["blinks"], f"{self.ev['blink_dur_sum']:.3f}", self.ev["long_closures"],
                            self.ev["yawns"], m(self.mars), m(self.pitches)])
        self._reset()


def load_landmarker():
    from mediapipe.tasks.python.core.base_options import BaseOptions
    from mediapipe.tasks.python import vision
    config.MODELS_DIR.mkdir(exist_ok=True)
    model = config.MODELS_DIR / "face_landmarker.task"
    if not model.exists():
        print("Downloading MediaPipe face landmarker model...")
        urllib.request.urlretrieve(config.FACE_MODEL_URL, model)
    opts = vision.FaceLandmarkerOptions(base_options=BaseOptions(model_asset_path=str(model)),
                                        running_mode=vision.RunningMode.VIDEO, num_faces=1,
                                        output_facial_transformation_matrixes=True)
    return vision.FaceLandmarker.create_from_options(opts)


class Camera:
    def __init__(self):
        import cv2
        import mediapipe as mp
        self.cv2, self.mp = cv2, mp
        self.lm = load_landmarker()
        self.cap = cv2.VideoCapture(config.CAMERA_INDEX)
        if not self.cap.isOpened():
            raise SystemExit(f"Could not open camera {config.CAMERA_INDEX} (unplugged, wrong FM_CAMERA, "
                             "or another app such as Teams/Zoom using it? Run find_camera.py).")
        self.t0, self.last_ts = time.perf_counter(), -1
        self.fail_since = None

    def _reopen(self):
        """USB cameras can drop out briefly: reopen after 2 s of failed reads instead of logging nothing."""
        print(f"Camera {config.CAMERA_INDEX} stopped sending frames - reconnecting...")
        self.cap.release()
        time.sleep(1)
        self.cap = self.cv2.VideoCapture(config.CAMERA_INDEX)
        self.fail_since = None

    def read(self):
        """-> (frame, t, ear, mar, pitch) with ear=None when no face is found."""
        ok, frame = self.cap.read()
        if not ok:
            now = time.time()
            self.fail_since = self.fail_since or now
            if now - self.fail_since > 2:
                self._reopen()
            time.sleep(0.05)
            return None, now, None, None, None
        self.fail_since = None
        t = time.time()
        h, w = frame.shape[:2]
        img = self.mp.Image(image_format=self.mp.ImageFormat.SRGB, data=self.cv2.cvtColor(frame, self.cv2.COLOR_BGR2RGB))
        ts = max(int((time.perf_counter() - self.t0) * 1000), self.last_ts + 1)  # must strictly increase
        self.last_ts = ts
        res = self.lm.detect_for_video(img, ts)
        if not res.face_landmarks:
            return frame, t, None, None, None
        pts = [(p.x * w, p.y * h) for p in res.face_landmarks[0]]
        ear = (eye_aspect_ratio(pts, LEFT_EYE) + eye_aspect_ratio(pts, RIGHT_EYE)) / 2
        pitch = pitch_from_matrix(res.facial_transformation_matrixes[0]) if res.facial_transformation_matrixes else 0.0
        return frame, t, ear, mouth_aspect_ratio(pts), pitch

    def show(self, frame, text):
        if frame is not None:
            self.cv2.putText(frame, text, (20, 40), self.cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 255, 0), 2)
            if not getattr(self, "_placed", False):
                # Same screen spot as the n-back and check-in windows (centre), so calibration and task
                # use the same gaze direction and head pitch.
                self.cv2.namedWindow("Fatigue monitor camera", self.cv2.WINDOW_NORMAL)
                # Same size and centred position as the n-back window.
                sw, sh = screen_size()
                self.cv2.resizeWindow("Fatigue monitor camera", 760, 520)
                self.cv2.moveWindow("Fatigue monitor camera", max((sw - 760) // 2, 0), max((sh - 520) // 2, 0))
                self._placed = True
            self.cv2.imshow("Fatigue monitor camera", frame)
        return self.cv2.waitKey(1) & 0xFF

    def close(self, keep_window=False):
        self.cap.release()
        if not keep_window:
            self.cv2.destroyAllWindows()


def calibrate(cam, session):
    phases = [("open", config.CALIB_OPEN_S, "Look at the screen, eyes OPEN"),
              ("closed", config.CALIB_CLOSED_S, "CLOSE your eyes until the beep")]
    got = {"open": [], "closed": [], "pitch": []}
    for name, secs, msg in phases:
        prep_end = time.time() + 2
        while time.time() < prep_end:  # 2 s to read the instruction
            frame, *_ = cam.read()
            cam.show(frame, f"Get ready: {msg}")
        end = time.time() + secs
        while time.time() < end:
            frame, t, ear, mar, pitch = cam.read()
            if ear is not None:
                got[name].append(ear)
                if name == "open":
                    got["pitch"].append(pitch)
            cam.show(frame, f"{msg}  ({end - time.time():.0f}s)")
        beep()
    cam.cv2.destroyAllWindows()
    if len(got["open"]) < 20 or len(got["closed"]) < 10:
        print("Calibration: face not found well enough - using default values.")
        calib = dict(DEFAULT_CALIB)
    else:
        calib = {"ear_open": float(np.median(got["open"])), "ear_closed": float(np.median(got["closed"])),
                 "pitch0": float(np.median(got["pitch"])), "default": False}
        if calib["ear_open"] - calib["ear_closed"] < 0.04:
            print("Calibration: open and closed eyes look too similar (lighting?) - using defaults.")
            calib = dict(DEFAULT_CALIB)
    calib["session"] = session
    (config.day_dir() / f"calib_{session or 'nosession'}.json").write_text(json.dumps(calib, indent=2))
    print(f"Calibration: EAR open {calib['ear_open']:.3f}, closed {calib['ear_closed']:.3f}, "
          f"head angle {calib['pitch0']:+.1f} deg")
    return calib


def run_camera(log, session, do_calibrate, preview):
    cam = Camera()
    if do_calibrate:
        calib = calibrate(cam, session)
    else:
        files = sorted(config.day_dir().glob("calib_*.json"), key=lambda p: p.stat().st_mtime)
        calib = json.loads(files[-1].read_text()) if files else dict(DEFAULT_CALIB)
    agg, det = SecondAggregator(log), EventDetector()
    print("Camera logging. Ctrl-C to stop.")
    try:
        while True:
            frame, t, ear, mar, pitch = cam.read()
            if ear is None:
                agg.add(t)
                label = "no face"
            else:
                away = abs(pitch - calib["pitch0"]) > config.LOOK_AWAY_DEG
                closure = closure_of(ear, calib)
                ev = None if away else det.update(t, closure, mar)
                agg.add(t, True, not away, ear, closure, mar, pitch, ev)
                label = f"closure {closure:.2f}  pitch {pitch - calib['pitch0']:+.0f}" + ("  LOOKING AWAY" if away else "")
            if preview and cam.show(frame, label) == ord("q"):
                break
    finally:
        agg.flush()
        cam.close()


def run_simulated(log):
    start = time.time()
    while True:
        f = min(1.0, (time.time() - start) / 60 / 50)
        blinks = np.random.poisson((18 + 8 * f) / 60)
        c80 = float(np.clip(random.gauss(0.03 + 0.05 * f, 0.02), 0, 1))
        log.write([int(time.time()), "1.00", "0.97", f"{random.gauss(0.27, 0.01):.4f}", f"{0.1 + 0.05 * f:.4f}",
                   f"{c80:.3f}", f"{c80 + 0.05:.3f}", blinks, f"{blinks * (0.15 + 0.05 * f):.3f}",
                   int(random.random() < 0.01 * f), 0, f"{random.gauss(0.1, 0.03):.4f}", f"{random.gauss(0, 2):.2f}"])
        time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--calibrate", action="store_true")
    ap.add_argument("--session", default="")
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--simulate", action="store_true")
    args = ap.parse_args()
    log = CsvLog(config.day_dir() / "face.csv", HEADER)
    try:
        if args.simulate:
            if args.calibrate:
                (config.day_dir() / f"calib_{args.session or 'nosession'}.json").write_text(json.dumps(DEFAULT_CALIB))
            run_simulated(log)
        else:
            run_camera(log, args.session, args.calibrate, args.preview)
    except KeyboardInterrupt:
        pass
    finally:
        log.close()


if __name__ == "__main__":
    main()
