"""Ground-truth check-in: Karolinska Sleepiness Scale + a short Psychomotor Vigilance Task.

These are your labels: without them there's no way to show the fatigue score means anything.
  python checkin.py            # KSS + 2-min PVT
  python checkin.py --pvt 60   # shorter PVT
Writes to data/<day>/checkins.csv.
"""
import argparse
import random
import statistics
import time
import tkinter as tk

import config
from csvlog import CsvLog

KSS = ["1  Extremely alert", "2  Very alert", "3  Alert", "4  Rather alert", "5  Neither alert nor sleepy",
       "6  Some signs of sleepiness", "7  Sleepy, no effort to stay awake", "8  Sleepy, some effort to stay awake",
       "9  Very sleepy, fighting sleep"]
HEADER = ["t", "kss", "pvt_median_ms", "pvt_mean_ms", "pvt_lapses", "pvt_false_starts", "pvt_n", "trigger"]
LAPSE_MS, TIMEOUT_MS = 500, 3000


class Checkin(tk.Tk):
    def __init__(self, duration, trigger):
        super().__init__()
        self.duration, self.trigger = duration, trigger
        self.title("Fatigue check-in")
        self.attributes("-topmost", True)
        self.geometry("520x420+80+80")
        self.kss = tk.IntVar(value=0)
        self.rts, self.false_starts = [], 0
        self.state = "idle"
        self.frame = tk.Frame(self, padx=20, pady=16)
        self.frame.pack(fill="both", expand=True)
        self.show_kss()

    def clear(self):
        for w in self.frame.winfo_children():
            w.destroy()

    def show_kss(self):
        tk.Label(self.frame, text="How sleepy do you feel right now?", font=("Helvetica", 15, "bold")).pack(anchor="w")
        tk.Label(self.frame, text="(over the last 5 minutes)", fg="#666").pack(anchor="w", pady=(0, 8))
        for i, txt in enumerate(KSS, 1):
            tk.Radiobutton(self.frame, text=txt, variable=self.kss, value=i, anchor="w").pack(fill="x")
        tk.Button(self.frame, text="Next: reaction test", command=self.show_pvt_intro).pack(anchor="w", pady=12)

    def show_pvt_intro(self):
        if not self.kss.get():
            return
        self.clear()
        tk.Label(self.frame, text=f"Reaction test ({self.duration} s)", font=("Helvetica", 15, "bold")).pack(anchor="w")
        tk.Label(self.frame, justify="left", wraplength=470, text=(
            "A red counter will appear at random intervals.\nPress SPACE as fast as you can when it does.\n"
            "Don't press before it appears.")).pack(anchor="w", pady=10)
        tk.Button(self.frame, text="Start", command=self.start_pvt).pack(anchor="w")

    def start_pvt(self):
        self.clear()
        self.canvas = tk.Label(self.frame, text="", font=("Helvetica", 64, "bold"), fg="red")
        self.canvas.pack(expand=True)
        self.status = tk.Label(self.frame, text="", fg="#666")
        self.status.pack()
        self.bind("<space>", self.on_space)
        self.focus_force()
        self.t_start = time.perf_counter()
        self.next_trial()

    def next_trial(self):
        if time.perf_counter() - self.t_start >= self.duration:
            return self.finish()
        self.state = "waiting"
        self.canvas.config(text="")
        self.after(random.randint(2000, 10000), self.stimulus)

    def stimulus(self):
        if self.state != "waiting":
            return
        self.state, self.t_stim = "stim", time.perf_counter()
        self.trial_id = getattr(self, "trial_id", 0) + 1
        self.tick(self.trial_id)
        self.after(TIMEOUT_MS, lambda tid=self.trial_id: self.timeout(tid))

    def tick(self, tid):
        if self.state == "stim" and tid == self.trial_id:
            self.canvas.config(text=f"{(time.perf_counter() - self.t_stim) * 1000:.0f}")
            self.after(16, lambda: self.tick(tid))

    def timeout(self, tid):
        if self.state == "stim" and tid == self.trial_id:
            self.rts.append(TIMEOUT_MS)
            self.next_trial()

    def on_space(self, _):
        if self.state == "waiting":
            self.false_starts += 1
            self.status.config(text="Too early!")
        elif self.state == "stim":
            rt = (time.perf_counter() - self.t_stim) * 1000
            self.rts.append(rt)
            self.state = "feedback"
            self.canvas.config(text=f"{rt:.0f}")
            self.status.config(text="")
            self.after(700, self.next_trial)

    def finish(self):
        self.state = "done"
        rts = self.rts or [float("nan")]
        log = CsvLog(config.day_dir() / "checkins.csv", HEADER)
        log.write([f"{time.time():.0f}", self.kss.get(), f"{statistics.median(rts):.0f}", f"{statistics.mean(rts):.0f}",
                   sum(r > LAPSE_MS for r in self.rts), self.false_starts, len(self.rts), self.trigger])
        log.close()
        self.clear()
        tk.Label(self.frame, text="Done - thanks!", font=("Helvetica", 15, "bold")).pack(anchor="w")
        tk.Label(self.frame, text=f"Median reaction time {statistics.median(rts):.0f} ms, "
                                  f"lapses {sum(r > LAPSE_MS for r in self.rts)}").pack(anchor="w", pady=8)
        self.after(1500, self.destroy)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pvt", type=int, default=config.PVT_DURATION_S)
    ap.add_argument("--trigger", default="manual")
    args = ap.parse_args()
    Checkin(args.pvt, args.trigger).mainloop()


if __name__ == "__main__":
    main()
