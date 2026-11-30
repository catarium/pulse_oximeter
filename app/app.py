#!/usr/bin/env python3
"""Read LED/photodiode measurements from Arduino Mega AVR and plot them live.

Expected serial data format (one line per loop iteration, see 10.ino):
    N1,<n1>,R,<r>,N2,<n2>,IR,<ir>
"""

import argparse
import re
import sys
import threading
import time
from collections import deque

import matplotlib
import matplotlib.pyplot as plt
from matplotlib import animation
from serial import Serial, SerialException

BAUDRATE = 115200
LINE_RE = re.compile(r"^N1,(?P<n1>\d+),R,(?P<r>\d+),N2,(?P<n2>\d+),IR,(?P<ir>\d+)")


def find_port() -> str | None:
    """Try common Arduino ports and return the first one that opens successfully."""
    candidates = ["/dev/ttyACM0", "/dev/ttyACM1", "/dev/ttyUSB0", "/dev/ttyUSB1"]
    for port in candidates:
        try:
            s = Serial(port, BAUDRATE, timeout=0.1)
            s.close()
            return port
        except (SerialException, OSError):
            continue
    return None


class Reader:
    """Continuously reads lines from the serial port, parses and stores samples."""

    def __init__(self, url: str):
        self.ser = Serial(url, BAUDRATE, timeout=1.0)
        self.lock = threading.Lock()
        self.samples = deque(maxlen=500)  # (n1, r, n2, ir)
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self) -> None:
        buffer = b""
        while True:
            try:
                data = self.ser.read(256)
                if not data:
                    continue
                self._parse(buffer + data)
            except SerialException:
                print("Serial connection lost, aborting reader.", file=sys.stderr)
                break

    def _parse(self, data: bytes) -> None:
        # Keep only whole lines
        if b"\n" in data:
            data, _, _ = data.rpartition(b"\n")
        self._raw = getattr(self, "_raw", b"") + data
        while b"\n" in self._raw:
            line, self._raw = self._raw.split(b"\n", 1)
            line = line.decode(errors="ignore").strip()
            if not line:
                continue
            m = LINE_RE.match(line)
            if not m:
                print(f"Unrecognized line: {line!r}", file=sys.stderr)
                continue
            try:
                sample = tuple(int(m[k]) for k in ("n1", "r", "n2", "ir"))
            except ValueError:
                print(f"Bad numbers in line: {line!r}", file=sys.stderr)
                continue
            with self.lock:
                self.samples.append(sample)

    def close(self) -> None:
        try:
            self.ser.close()
        except SerialException:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "-p",
        "--port",
        help=f"Serial port (default: auto-detect among {['/dev/ttyACM0', '/dev/ttyACM1', '/dev/ttyUSB0', '/dev/ttyUSB1']})",
    )
    parser.add_argument(
        "--duration",
        type=float,
        default=0,
        help="Seconds to run for (0 = until Ctrl+C). Default: 0",
    )
    args = parser.parse_args()

    port = args.port or find_port()
    if port is None:
        print("ERROR: No Arduino port found. Specify one with --port.", file=sys.stderr)
        sys.exit(1)
    print(f"Reading from {port} @ {BAUDRATE} baud...")

    reader = Reader(port)

    fig, (ax_top, ax_bottom) = plt.subplots(2, 1, figsize=(10, 7), sharex=False)
    ax_top.set_title("LED values (R = red pulse, IR = infrared pulse)")
    ax_top.set_ylabel("ADC value (0-1023)")
    ax_top.grid(True, alpha=0.3)
    ax_bottom.set_title(
        "Baselines (N1 = before, N2 = after red, IR baseline = N1 of next cycle)"
    )
    ax_bottom.set_ylabel("ADC value (0-1023)")
    ax_bottom.grid(True, alpha=0.3)
    fig.canvas.manager.set_window_title("Biophotonics — LED monitor")

    (line_r,) = ax_top.plot([], [], "r-", label="R (red pulse)", linewidth=1.5)
    (line_ir,) = ax_top.plot([], [], "b-", label="IR (pulse)", linewidth=1.5)
    (line_n1,) = ax_bottom.plot([], [], "g-", label="N1 (baseline)", linewidth=1)
    (line_n2,) = ax_bottom.plot([], [], "m--", label="N2 (post-red)", linewidth=1)
    ax_top.legend(loc="upper left")
    ax_bottom.legend(loc="upper left")
    fig.tight_layout()

    duration = args.duration

    class State:
        x: list[int] = []
        r: list[int] = []
        ir: list[int] = []
        n1: list[int] = []
        n2: list[int] = []

    state = State()
    MAX_POINTS = 200

    def update(frame):
        with reader.lock:
            samples = list(reader.samples)
        print(samples)
        if samples:
            state.x.append(len(state.x))
            state.r.append(samples[-1][1])
            state.ir.append(samples[-1][3])
            state.n1.append(samples[-1][0])
            state.n2.append(samples[-1][2])
            for attr in ("x", "r", "ir", "n1", "n2"):
                lst = getattr(state, attr)
                if len(lst) > MAX_POINTS:
                    del lst[0]

        for line, attr, ax in (
            (line_r, "r", ax_top),
            (line_ir, "ir", ax_top),
            (line_n1, "n1", ax_bottom),
            (line_n2, "n2", ax_bottom),
        ):
            line.set_data(state.x, getattr(state, attr))
            ax.set_xlim(0, (len(state.x) - 1) * 1.1 + 10)

        elapsed = frame * 0.2
        if duration and elapsed >= duration:
            anim.event_source.stop()
        return (line_r, line_ir, line_n1, line_n2)

    anim = animation.FuncAnimation(fig, update, interval=200, blit=False)

    try:
        plt.show()
    finally:
        reader.close()


if __name__ == "__main__":
    main()
