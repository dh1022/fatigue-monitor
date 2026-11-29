# Fatigue monitor: ECG chest strap + laptop camera

A personal mental-fatigue monitor. It logs heart rate / HRV from a Bluetooth chest strap
and eye, mouth and head features from the laptop camera. It scores fatigue against **your own
rested baseline**, pops up a break reminder when the score stays high, and shows the day on a dashboard.
Periodic check-ins (sleepiness rating + reaction-time test) give you ground truth to validate against.

No video is stored. Only per-second numbers go to `data/<date>/*.csv`.

```
strap --BLE--> ecg_logger.py --> ecg.csv  --+
camera ------> face_logger.py -> face.csv --+--> features.py --> fatigue.py --> monitor.py --> popup.py
                                            |     (3-min windows)  (z vs baseline)   |  --> checkin.py
                             checkin.py -> checkins.csv                              scores.csv / events.csv
                                            +--> dashboard.py (Streamlit)  <--  calibrate.py (tune weights/threshold)
```

## Setup (once)

```bash
python3 -m venv .venv && source .venv/bin/activate     # Python 3.10-3.12 is safest for mediapipe
pip install -r requirements.txt
python -c "import tkinter"   # if this fails on macOS with Homebrew Python: brew install python-tk
```

macOS: the first run will ask for **Bluetooth** and **Camera** permission for your terminal app.
If it doesn't ask and nothing works, add them in System Settings → Privacy & Security.

## Day 0: check the hardware (do this first)

```bash
python ecg_logger.py --scan            # find your strap, look for "<-- heart rate service"
python ecg_logger.py                   # or --address <addr>; it warns if no RR intervals arrive
python face_logger.py --preview        # check EAR drops when you blink, MAR rises when you yawn
```
Wet the strap's electrodes and **disconnect it from your phone/watch app** (most straps only allow one connection).
Set `STRAP_NAME` in `config.py` to part of its name.

## Try everything with fake data first (2 min)

```bash
python simulate_day.py --day 2000-01-01
python baseline.py --day 2000-01-01 --start 09:00 --end 09:15
python calibrate.py --days 2000-01-01
streamlit run dashboard.py
```
Delete `data/` afterwards (or just `data/baseline.json` and `data/2000-01-01`) before recording for real.

## Daily routine

1. **Morning baseline** (rested, sitting as you normally work, light task, 15 min):
   `python run.py` → after 15 min Ctrl-C → `python baseline.py`
   (Do this on day 1. After that, re-run it on mornings when you feel fresh. Strap placement and lighting change between days.)
2. **Work session:** `python run.py --monitor`
   - prints the score every 30 s
   - pops up a break reminder after `SUSTAIN_MIN` minutes above threshold, and logs whether you took it
   - opens a check-in every `CHECKIN_EVERY_MIN` (40) minutes. **Do them.** They're your labels.
   - extra check-ins any time: `python checkin.py`
3. **Dashboard:** `streamlit run dashboard.py`
4. **After 2-3 days:** `python calibrate.py`, then `python calibrate.py --save` once you have about 20 check-ins.

## How the score works

Every 30 s, over the last 3 min:

| Feature | Source | Fatigue direction |
|---|---|---|
| ln RMSSD (HRV) | RR intervals, artefact-filtered | ↓ |
| Heart rate | RR intervals | ↑ |
| Blink rate /min | EAR below personal threshold, ≤0.5 s | ↑ |
| PERCLOS | fraction of frames eyes closed | ↑ (strongest single marker) |
| Yawns /10 min | mouth aspect ratio > 0.6 for ≥1.5 s | ↑ |
| Head pitch | MediaPipe face transform | any drift from baseline posture |

Each feature is z-scored against your baseline, signed so + means more fatigued, clipped to ±4
and combined as a weighted mean of whatever is available. That way it still works when you look away
or the strap drops out. The weights and threshold live in `config.py`; `calibrate.py --save` overrides them
in `baseline.json` with values fitted to your check-ins.

## Validating it (for the report)

- `calibrate.py` gives the Spearman correlation of the score with KSS and PVT reaction time,
  the best threshold for KSS ≥ 7 (hit rate / false-alarm rate), and logistic-regression weights
  with cross-validated AUC. It saves the per-check-in table to `data/calibration_points.csv`.
- Confounds to discuss: time of day (circadian dip after lunch), caffeine, posture/lighting changes,
  talking or eating (it affects MAR and HR), and that a week of one person's data is a pilot, not a model.
- A negative fitted coefficient means that signal moved the "wrong" way for you. That's a finding worth
  reporting, not a bug.

## Notes and limits

- HRV from a 3-min window is "ultra-short-term" HRV. It's fine for trends; 5 min is the clinical standard.
- Straps that only send HR (no RR) will still work, but without HRV.
- Polar H10 can also stream raw ECG (130 Hz) via Polar's SDK. This project doesn't need it.
- Tuning knobs are all in `config.py`: `SCORE_THRESHOLD`, `SUSTAIN_MIN`, `BREAK_COOLDOWN_MIN`, `MAR_YAWN`, weights.
