"""Fixed-level letter n-back task that logs every trial, with check-ins built in.

  python nback.py --minutes 50 --session S3      (normally started by session.py)
  python nback.py --minutes 2 --practice         (practice, nothing logged)

A letter appears every 2.5 s. Press SPACE when it matches the letter N steps back.
The level stays fixed (config.NBACK_N) so accuracy can be compared across the session.
Blocks of 40 trials (~100 s); a check-in opens every CHECKIN_EVERY_MIN minutes of task time.
Writes data/<day>/nback.csv: one row per trial.
"""
import argparse
import random
import subprocess
import sys
import time
import tkinter as tk

import config
from ui import centre
from csvlog import CsvLog
from mqtt_pub import Publisher

LETTERS = "BCDFGHJKLMNPQRSTVWXZ"
HEADER = ["t", "session_id", "block", "trial", "n", "letter", "is_target", "responded", "correct", "rt_ms"]


def make_block(n, trials, target_rate, rng):
    """Letter sequence with exactly round(target_rate * (trials - n)) targets, so every block is equally hard."""
    k = round(target_rate * (trials - n))
    target_pos = set(rng.sample(range(n, trials), k))
    seq = []
    for i in range(trials):
        if i in target_pos:
            seq.append(seq[i - n])
        else:
            seq.append(rng.choice([c for c in LETTERS if i < n or c != seq[i - n]]))
    return seq, [i in target_pos for i in range(trials)]


def score_block(rows):
    """Hit rate, false-alarm rate and accuracy for a block of trial rows."""
    tgt = [r for r in rows if r["is_target"]]
    non = [r for r in rows if not r["is_target"]]
    hits = sum(r["responded"] for r in tgt) / len(tgt) if tgt else float("nan")
    fas = sum(r["responded"] for r in non) / len(non) if non else float("nan")
    acc = sum(r["correct"] for r in rows) / len(rows)
    return hits, fas, acc


class NBack(tk.Tk):
    def __init__(self, minutes, n, session, practice):
        super().__init__()
        self.minutes, self.n, self.session, self.practice = minutes, n, session, practice
        self.rng = random.Random()
        self.log = None if practice else CsvLog(config.day_dir() / "nback.csv", HEADER)
        self.pub = None if practice else Publisher("nback")
        self.title(f"{n}-back task")
        self.attributes("-topmost", True)
        centre(self, 760, 520)
        self.configure(bg="#111")
        self.lbl = tk.Label(self, text="", font=("Helvetica", 120, "bold"), fg="white", bg="#111")
        self.lbl.pack(expand=True)
        self.info = tk.Label(self, text="", font=("Helvetica", 14), fg="#aaa", bg="#111")
        self.info.pack(pady=16)
        self.bind("<space>", self.on_space)
        self.task_time = 0.0          # task seconds done, excluding check-ins and rests
        self.since_checkin = 0.0
        self.block = 0
        self.countdown(5)

    def countdown(self, k):
        self.lbl.config(text=str(k) if k else "")
        self.info.config(text=f"Press SPACE when the letter matches the one {self.n} back.  Starting...")
        self.focus_force()
        if k:
            self.after(1000, lambda: self.countdown(k - 1))
        else:
            self.start_block()

    def start_block(self):
        self.block += 1
        self.seq, self.targets = make_block(self.n, config.NBACK_TRIALS_PER_BLOCK, config.NBACK_TARGET_RATE, self.rng)
        self.rows, self.i = [], -1
        self.info.config(text=f"Block {self.block}   (SPACE = match)")
        self.block_t0 = time.perf_counter()
        self.next_trial()

    def next_trial(self):
        if self.i >= 0:
            self.finish_trial()
        self.i += 1
        if self.i >= len(self.seq):
            return self.end_block()
        self.responded, self.rt = False, ""
        self.t_on = time.perf_counter()
        self.t_unix = time.time()
        self.lbl.config(text=self.seq[self.i])
        self.after(config.NBACK_STIM_MS, lambda i=self.i: self.i == i and self.lbl.config(text=""))
        self.after(config.NBACK_TRIAL_MS, self.next_trial)

    def on_space(self, _):
        if 0 <= self.i < len(self.seq) and not self.responded:
            self.responded = True
            self.rt = round((time.perf_counter() - self.t_on) * 1000)
            self.info.config(text=f"Block {self.block}   (SPACE = match)   •")

    def finish_trial(self):
        is_t = self.targets[self.i]
        row = {"is_target": is_t, "responded": self.responded, "correct": self.responded == is_t}
        self.rows.append(row)
        if self.log:
            self.log.write([f"{self.t_unix:.3f}", self.session, self.block, self.i + 1, self.n, self.seq[self.i],
                            int(is_t), int(self.responded), int(row["correct"]), self.rt])
        self.info.config(text=f"Block {self.block}   (SPACE = match)")

    def end_block(self):
        dur = time.perf_counter() - self.block_t0
        self.task_time += dur
        self.since_checkin += dur
        hits, fas, acc = score_block(self.rows)
        print(f"[n-back] block {self.block}: accuracy {acc:.0%}, hits {hits:.0%}, false alarms {fas:.0%}")
        if self.pub:
            self.pub.publish("nback", {"session_id": self.session, "t": time.time(), "block": self.block, "n": self.n,
                                       "accuracy": acc, "hit_rate": hits, "false_alarm_rate": fas})
        self.lbl.config(text="")
        self.info.config(text=f"Block {self.block} done: {acc:.0%} correct")
        if self.task_time >= self.minutes * 60:
            return self.after(1500, self.finish)
        if not self.practice and self.since_checkin >= config.CHECKIN_EVERY_MIN * 60:
            return self.after(1500, self.run_checkin)
        self.after(config.NBACK_REST_S * 1000, self.start_block)

    def run_checkin(self):
        self.withdraw()
        subprocess.run([sys.executable, str(config.ROOT / "checkin.py"), "--trigger", "scheduled",
                        "--session", self.session])
        self.since_checkin = 0.0
        self.deiconify()
        self.countdown(3)

    def finish(self):
        if self.log:
            self.log.close()
        if self.pub:
            self.pub.close()
        self.destroy()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=config.SESSION_MINUTES)
    ap.add_argument("--n", type=int, default=config.NBACK_N)
    ap.add_argument("--session", default="")
    ap.add_argument("--practice", action="store_true")
    args = ap.parse_args()
    NBack(args.minutes, args.n, args.session, args.practice).mainloop()


if __name__ == "__main__":
    main()
