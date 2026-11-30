"""Live CSV of acquisition events and displayed estimates on a common clock."""

import csv
import threading
import time
from datetime import datetime
from pathlib import Path


class SessionLog:
    def __init__(self, path=None, *, demo=False):
        if path is None:
            directory = Path(__file__).resolve().parents[1] / "logs"
            stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
            path = directory / f"{'demo' if demo else 'arduino'}-{stamp}.csv"
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.file = self.path.open("x", newline="", encoding="utf-8", buffering=1)
        self.writer = csv.writer(self.file)
        self.writer.writerow(("elapsed_s", "event", "n1", "red", "n2", "ir", "red_net",
                              "ir_net", "bpm", "ratio", "spo2", "status"))
        self.start = time.monotonic()
        self.lock = threading.Lock()

    def write(self, now, event, channels=("",) * 6, metrics=("",) * 3, status=""):
        with self.lock:
            self.writer.writerow((f"{now - self.start:.6f}", event, *channels, *metrics, status))

    def sample(self, now, values):
        n1, red, n2, ir = values
        self.write(now, "sample", (*values, red - n1, ir - n2))
