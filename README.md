# DESKTIGUE: real-time mental fatigue monitoring during desk work

Coursework for DESE71003 Sensing and Internet of Things, Imperial College London (Dylan Hoang).

A Polar H10 chest strap and a USB webcam feed a laptop that computes heart rate variability and blink features every 30 seconds, scores mental fatigue against the session's own baseline, and suggests a break. Only 30-second summaries are published over MQTT to a local hub, which stores them in SQLite and serves them through an authenticated REST API and a phone dashboard.

- `main` branch: v2 (this version, used in the report)
- `v1` branch: the first working version

## Hardware
- Polar H10 chest strap (Bluetooth Low Energy)
- USB webcam
- Windows laptop with Python 3.11

## Files
| File | Purpose |
|---|---|
| `session.py` | Runs one full session: questionnaire, strap check, eye calibration, task with check-ins |
| `ecg_logger.py` | Logs RR intervals, raw ECG (130 Hz) and acceleration (50 Hz) from the H10 |
| `face_logger.py` | Eye closure, blinks and head tilt from the webcam at 1 Hz (no images stored) |
| `features.py` | 3-minute window features: ln RMSSD, heart rate, blink rate, blink duration, PERCLOS80 |
| `monitor.py` | Live fatigue score against the session baseline; break and strap alerts |
| `mqtt_pub.py` | MQTT publisher (QoS 1) with a local buffer |
| `hub.py` | MQTT broker, SQLite ingest, FastAPI REST API and web dashboard |
| `nback.py`, `checkin.py`, `popup.py` | 2-back task, check-ins (KSS, fatigue rating, PVT), break prompt |
| `backfill.py`, `sysmon.py`, `find_camera.py` | Database backfill, CPU and memory logging, camera selection |
| `config.py` | All thresholds and settings |
| `web/index.html` | Dashboard page |
| `figures/` | Figures used in the report |

## Setup
1. `pip install -r requirements.txt`
2. Download the MediaPipe Face Landmarker model (`face_landmarker.task`) from Google's MediaPipe documentation and place it in `models/`.
3. Copy `secrets.env.example` to `secrets.env` and set an API key. Run `python find_camera.py` to choose the camera number.

## Running
```
python hub.py                 # terminal 1: broker, database, API and dashboard
python session.py study       # terminal 2: nback, study or control
```
Open the dashboard on a phone on the same Wi-Fi at `http://<laptop-ip>:8000/?key=<API key>`.

To test without the strap or camera: `python session.py nback --minutes 3 --simulate`.
Add `--live-alerts` to show break prompts on screen (they are logged silently by default).

## Data
`data/` holds the ten sessions recorded on 9 to 12 December 2026, one folder per day (`2026-12-08` is a hardware test). `data/sessions.csv` lists every session and `data/fatigue.db` holds every MQTT message received by the hub.

Raw ECG (`ecg_raw.csv`) and acceleration (`acc.csv`) files are too large for this repository and are available here: [link]

## AI use
Parts of this code were generated with Claude (Anthropic) from my specifications and tested by me on my own hardware. See the AI declaration in the report.

The Read Me doc was help created by Claude
