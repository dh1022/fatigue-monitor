"""Tiny append-only CSV writer that flushes every row (safe if a script is killed)."""
import csv
from pathlib import Path


class CsvLog:
    def __init__(self, path: Path, header: list[str]):
        new = not path.exists() or path.stat().st_size == 0
        # utf-8 explicitly: Windows defaults to cp1252, which can't write characters like σ
        self.f = open(path, "a", newline="", encoding="utf-8")
        self.w = csv.writer(self.f)
        if new:
            self.w.writerow(header)
            self.f.flush()

    def write(self, row):
        self.w.writerow(row)
        self.f.flush()

    def write_many(self, rows):
        self.w.writerows(rows)
        self.f.flush()

    def close(self):
        self.f.close()
