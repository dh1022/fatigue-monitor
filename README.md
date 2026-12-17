# DESKTIGUE: real-time mental fatigue monitoring during desk work

The project uses a polar H10 chest strap and a USB webcam to compute HRV and eye features every 30 seconds to try and detect a desk worker's mental fatigue.

- `main` branch: v2 (this version, used in the report)
- `v1` branch: the first working version

To run the files, you need "hub.py" running the background so it connects to the API and dashboard whilst "session.py study" logs your physiological markers as you work.

`data/` holds the ten sessions recorded on 9 to 12 December 2026, one folder per day (`2026-12-08` is a hardware test). `data/sessions.csv` lists every session and `data/fatigue.db` holds every MQTT message received by the hub.

Parts of this code were generated with Claude (Anthropic) from my specifications and tested by me on my own hardware. See the AI declaration in the report.
