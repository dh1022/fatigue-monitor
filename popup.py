"""Break reminder pop-up. Logs your response to data/<day>/events.csv.

Run by monitor.py as a separate process so it never blocks the monitor.
  python popup.py --score 1.4
"""
import argparse
import time
import tkinter as tk

import config
from ui import centre
from csvlog import CsvLog


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--score", type=float, default=float("nan"))
    ap.add_argument("--reason", default="")
    ap.add_argument("--strap", help="show a strap-quality warning with this message instead")
    ap.add_argument("--threshold", type=float, default=config.SCORE_THRESHOLD)
    args = ap.parse_args()
    if args.strap:
        root = tk.Tk()
        root.title("Check the chest strap")
        root.attributes("-topmost", True)
        centre(root, 440, 170)
        root.configure(padx=20, pady=16)
        tk.Label(root, text="Heart signal is poor", font=("Helvetica", 16, "bold")).pack(anchor="w")
        tk.Label(root, text=f"{args.strap}.\nWet the strap's electrodes and tighten it slightly,\nthen carry on.",
                 justify="left").pack(anchor="w", pady=8)
        tk.Button(root, text="Done", command=root.destroy).pack(anchor="w")
        root.bell()
        root.mainloop()
        return
    log = CsvLog(config.day_dir() / "events.csv", ["t", "event", "score", "detail", "session_id"])
    shown = time.time()

    root = tk.Tk()
    root.title("Time for a break")
    root.attributes("-topmost", True)
    centre(root, 420, 210)
    root.configure(padx=20, pady=16)
    tk.Label(root, text="You're showing signs of fatigue", font=("Helvetica", 16, "bold")).pack(anchor="w")
    tk.Label(root, text=f"Fatigue score {args.score:.1f}  (threshold {args.threshold:.2f})\n{args.reason}",
             justify="left", fg="#555").pack(anchor="w", pady=(4, 10))
    tk.Label(root, text="Stand up, look at something far away, get some water - 5 to 10 minutes.",
             wraplength=380, justify="left").pack(anchor="w")

    def respond(choice):
        log.write([f"{time.time():.0f}", f"popup_{choice}", f"{args.score:.2f}", f"{time.time() - shown:.0f}s to respond", ""])
        log.close()
        root.destroy()

    row = tk.Frame(root)
    row.pack(anchor="w", pady=(14, 0))
    tk.Button(row, text="Taking a break", command=lambda: respond("break")).pack(side="left")
    tk.Button(row, text=f"Snooze {config.SNOOZE_MIN} min", command=lambda: respond("snooze")).pack(side="left", padx=8)
    tk.Button(row, text="I'm fine", command=lambda: respond("dismiss")).pack(side="left")
    root.protocol("WM_DELETE_WINDOW", lambda: respond("dismiss"))
    root.bell()
    root.lift()
    root.focus_force()
    root.mainloop()


if __name__ == "__main__":
    main()
