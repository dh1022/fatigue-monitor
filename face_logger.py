"""Log per-second face features from the laptop camera to data/<day>/face.csv.

Per second: mean eye-aspect-ratio (EAR), PERCLOS (fraction of frames eyes closed),
blinks, long eye closures, yawns, head pitch, and how much of the second a face was visible.
Only these numbers are saved - no video or images are stored.

  python face_logger.py              # run (first run downloads the ~4 MB MediaPipe model)
  python face_logger.py --preview    # show camera window with live values (press q to quit)
  python face_logger.py --simulate   # fake data for testing without a camera
"""
import argparse
import json
import math
import random
import time
import urllib.request

import numpy as np

import config
from csvlog import CsvLog

HEADER = ["t", "face_frac", "ear", "perclos", "blinks", "long_closures", "yawns", "mar", "head_pitch"]

# MediaPipe face-mesh landmark indices (p1..p6 for the EAR formula)
LEFT_EYE = [33, 160, 158, 133, 153, 144]
RIGHT_EYE = [362, 385, 387, 263, 373, 380]
MOUTH = (13, 14, 78, 308)  # upper lip, lower lip, left corner, right corner


def _d(a, b):
    return math.dist(a, b)


def eye_aspect_ratio(pts, idx):
    p = [pts[i] for i in idx]
    return (_d(p[1], p[5]) + _d(p[2], p[4])) / (2 * _d(p[0], p[3]) + 1e-6)


def mouth_aspect_ratio(pts):
    top, bottom, left, right = (pts[i] for i in MOUTH)
    return _d(top, bottom) / (_d(left, right) + 1e-6)


def pitch_from_matrix(m):
    r = np.asarray(m)[:3, :3]
    return math.degrees(math.atan2(r[2, 1], r[2, 2]))


def ear_threshold():
    try:
        return json.loads(config.BASELINE_FILE.read_text())["ear_closed"]
    except Exception:  # noqa: BLE001
        return config.EAR_CLOSED_DEFAULT


class EventDetector:
    """Turns per-frame EAR / MAR into blink, long-closure and yawn events."""

    def __init__(self, ear_closed):
        self.ear_closed = ear_closed
        self.closed_since = None
        self.open_since = None
        self.yawning = False

    def update(self, t, ear, mar):
        events = {"blinks": 0, "long_closures": 0, "yawns": 0}
        if ear < self.ear_closed:
            self.closed_since = self.closed_since or t
        elif self.closed_since is not None:
            dur = t - self.closed_since
            if 0.05 <= dur <= config.BLINK_MAX_S:
                events["blinks"] = 1
            elif dur > config.BLINK_MAX_S:
                events["long_closures"] = 1
            self.closed_since = None
        if mar > config.MAR_YAWN:
            self.open_since = self.open_since or t
            if not self.yawning and t - self.open_since >= config.YAWN_MIN_S:
                events["yawns"] = 1
                self.yawning = True
        else:
            self.open_since, self.yawning = None, False
        return events


class SecondAggregator:
    def __init__(self, log: CsvLog, ear_closed: float):
        self.log, self.ear_closed = log, ear_closed
        self.sec = None
        self._reset()

    def _reset(self):
        self.frames = self.face_frames = self.closed = 0
        self.ears, self.mars, self.pitches = [], [], []
        self.ev = {"blinks": 0, "long_closures": 0, "yawns": 0}

    def add(self, t, ear=None, mar=None, pitch=None, events=None):
        s = int(t)
        if self.sec is not None and s != self.sec:
            self.flush()
        self.sec = s
        self.frames += 1
        if ear is None:
            return
        self.face_frames += 1
        self.ears.append(ear)
        self.mars.append(mar)
        self.pitches.append(pitch)
        self.closed += ear < self.ear_closed
        for k, v in (events or {}).items():
            self.ev[k] += v

    def flush(self):
        if self.frames:
            n = self.face_frames
            mean = lambda xs: f"{np.mean(xs):.4f}" if xs else ""  # noqa: E731
            self.log.write([self.sec, f"{n / self.frames:.2f}", mean(self.ears),
                            f"{self.closed / n:.3f}" if n else "", self.ev["blinks"],
                            self.ev["long_closures"], self.ev["yawns"], mean(self.mars), mean(self.pitches)])
        self._reset()


def load_landmarker():
    from mediapipe.tasks.python.core.base_options import BaseOptions
    from mediapipe.tasks.python import vision
    config.MODELS_DIR.mkdir(exist_ok=True)
    model = config.MODELS_DIR / "face_landmarker.task"
    if not model.exists():
        print("Downloading MediaPipe face landmarker model...")
        urllib.request.urlretrieve(config.FACE_MODEL_URL, model)
    opts = vision.FaceLandmarkerOptions(
        base_options=BaseOptions(model_asset_path=str(model)),
        running_mode=vision.RunningMode.VIDEO,
        num_faces=1,
        output_facial_transformation_matrixes=True,
    )
    return vision.FaceLandmarker.create_from_options(opts)


def run_camera(log: CsvLog, preview: bool):
    import cv2
    import mediapipe as mp

    ear_closed = ear_threshold()
    print(f"Eye-closed threshold EAR < {ear_closed:.3f}")
    landmarker = load_landmarker()
    cap = cv2.VideoCapture(config.CAMERA_INDEX)
    if not cap.isOpened():
        raise SystemExit("Could not open camera (on macOS, allow Camera access for your terminal app).")
    agg, det = SecondAggregator(log, ear_closed), EventDetector(ear_closed)
    t0 = time.perf_counter()
    last_ts = -1
    try:
        while True:
            ok, frame = cap.read()
            if not ok:
                time.sleep(0.05)
                continue
            t = time.time()
            h, w = frame.shape[:2]
            rgb = cv2.cvtColor(frame, cv2.COLOR_BGR2RGB)
            img = mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb)
            # MediaPipe needs strictly increasing timestamps; Windows' clock can repeat a value
            ts_ms = max(int((time.perf_counter() - t0) * 1000), last_ts + 1)
            last_ts = ts_ms
            res = landmarker.detect_for_video(img, ts_ms)
            if res.face_landmarks:
                pts = [(p.x * w, p.y * h) for p in res.face_landmarks[0]]
                ear = (eye_aspect_ratio(pts, LEFT_EYE) + eye_aspect_ratio(pts, RIGHT_EYE)) / 2
                mar = mouth_aspect_ratio(pts)
                pitch = pitch_from_matrix(res.facial_transformation_matrixes[0]) \
                    if res.facial_transformation_matrixes else float("nan")
                agg.add(t, ear, mar, pitch, det.update(t, ear, mar))
                label = f"EAR {ear:.2f}  MAR {mar:.2f}  pitch {pitch:+.0f}"
            else:
                agg.add(t)
                label = "no face"
            if preview:
                cv2.putText(frame, label, (10, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.8, (0, 255, 0), 2)
                cv2.imshow("face_logger (q to quit)", frame)
                if cv2.waitKey(1) & 0xFF == ord("q"):
                    break
    finally:
        agg.flush()
        cap.release()
        if preview:
            cv2.destroyAllWindows()


def run_simulated(log: CsvLog):
    """1 row/s of plausible values that drift towards 'tired' over ~90 min."""
    start = time.time()
    while True:
        f = min(1.0, (time.time() - start) / 60 / 90)
        blinks = np.random.poisson((15 + 10 * f) / 60)
        closed = min(1.0, max(0.0, random.gauss(0.03 + 0.10 * f, 0.02)))
        log.write([int(time.time()), "1.00", f"{random.gauss(0.28 - 0.04 * f, 0.01):.4f}", f"{closed:.3f}",
                   blinks, int(random.random() < 0.01 * f), int(random.random() < 0.002 + 0.01 * f),
                   f"{random.gauss(0.1, 0.03):.4f}", f"{random.gauss(-5 - 6 * f, 1.5):.2f}"])
        time.sleep(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--preview", action="store_true")
    ap.add_argument("--simulate", action="store_true")
    args = ap.parse_args()
    path = config.day_dir() / "face.csv"
    log = CsvLog(path, HEADER)
    print(f"Logging to {path}")
    try:
        run_simulated(log) if args.simulate else run_camera(log, args.preview)
    except KeyboardInterrupt:
        pass
    finally:
        log.close()


if __name__ == "__main__":
    main()
