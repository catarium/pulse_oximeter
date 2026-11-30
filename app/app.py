#!/usr/bin/env python3
"""Монитор пульса и сатурации для прошивки 10.ino (115200 бод)."""

import argparse
import math
import re
import threading
import time
from collections import deque
from dataclasses import replace

import matplotlib.pyplot as plt
import numpy as np
from matplotlib.animation import FuncAnimation
from serial import Serial, SerialException
from serial.tools import list_ports

from session_log import SessionLog
from pulse_analysis import DEFAULTS, MISSING, estimate, moving_average

FRAME = re.compile(rb"N1,(\d{1,4}),R,(\d{1,4}),N2,(\d{1,4}),IR,(\d{1,4})")


class Reader:
    def __init__(self, port, history_seconds, journal):
        self.journal = journal
        self.ser = Serial(port, 115200, timeout=0.2)
        self.history_seconds = history_seconds
        self.samples = deque()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.error = ""
        self.thread = threading.Thread(target=self.read, daemon=True)
        self.thread.start()

    def read(self):
        pending = b""
        try:
            while not self.stop.is_set():
                pending += self.ser.read_until(b"\n", size=128)
                if not pending.endswith(b"\n"):
                    if len(pending) > 128:
                        self.journal.write(time.monotonic(), "invalid_frame", status=repr(pending))
                        pending = b""
                    continue
                match = FRAME.fullmatch(pending.strip())
                if match:
                    values = tuple(map(int, match.groups()))
                    if max(values) <= 1023:
                        self.append_sample(time.monotonic(), values)
                        pending = b""
                        continue
                self.journal.write(time.monotonic(), "invalid_frame", status=repr(pending))
                pending = b""
        except (SerialException, OSError):
            self.error = "Ошибка чтения платы или записи журнала"

    def append_sample(self, now, values):
        self.journal.sample(now, values)
        with self.lock:
            self.samples.append((now, *values))
            while self.samples[0][0] < now - self.history_seconds:
                self.samples.popleft()

    def snapshot(self):
        with self.lock:
            return list(self.samples)

    def close(self):
        self.stop.set()
        self.thread.join()
        self.ser.close()


def make_monitor(snapshot, error, calibration, duration, demo, settings, journal):
    fig, (red_ax, ir_ax, *axes) = plt.subplots(4, 1, figsize=(10, 8))
    ir_ax.sharex(red_ax)
    red_ax.tick_params(labelbottom=False)
    axes[1].sharex(axes[0])
    fig.subplots_adjust(top=.87, bottom=.08, hspace=.67)
    fig.canvas.manager.set_window_title("Пульсоксиметр")
    fig.suptitle("Пульсоксиметр" + (" · демонстрация" if demo else ""), fontsize=18)
    status = fig.text(.5, .915, "", ha="center")
    signal_lines = []
    for ax, title, color in ((red_ax, "Красный канал (R − N1)", "#ac3853"),
                             (ir_ax, "ИК-канал (IR − N2)", "#157a81")):
        ax.set_title(title, loc="left")
        ax.set_ylabel("Отсчёты АЦП")
        ax.grid(alpha=.24)
        raw, = ax.plot([], [], ".", color=color, alpha=.22, markersize=2, label="Исходный")
        smooth, = ax.plot([], [], color=color, label=f"Среднее по {settings.smoothing_samples}")
        ax.legend(loc="upper right", ncols=2, fontsize="small")
        signal_lines.append((raw, smooth))
    pulse_label = "ЧСС без проверки, уд/мин" if settings.unchecked_pulse else "ЧСС, уд/мин"
    labels = [pulse_label, "SpO₂, %" if calibration else "Отношение каналов R"]
    lines = []
    for ax, label, color in zip(axes, labels, ["#ac3853", "#157a81"]):
        ax.set_ylabel(label)
        ax.grid(alpha=.24)
        lines.append(ax.plot([], [], ".-", color=color)[0])
    axes[-1].set_xlabel("Время от запуска, с")
    history = deque(maxlen=122)
    start = journal.start
    last_demo_sample = start

    def update(_):
        nonlocal last_demo_sample
        now = time.monotonic()
        elapsed = now - start
        if duration and elapsed >= duration:
            plt.close(fig)
            return
        samples = snapshot()
        if len(samples):
            data = np.asarray(samples)
            times, n1, red, n2, ir = data.T
            visible = (times >= max(start, now - 10)) & (times <= now)
            seconds = times[visible] - start
            grid = np.arange(seconds[0], seconds[-1], 1 / settings.sample_rate_hz) if seconds.size else seconds
            width = settings.smoothing_samples
            for (raw, smooth), signal in zip(signal_lines, (red - n1, ir - n2)):
                values = signal[visible]
                raw.set_data(seconds, values)
                filtered = np.empty(0)
                if grid.size:
                    uniform = np.interp(grid, seconds, values)
                    for gap in np.flatnonzero(np.diff(seconds) > settings.max_gap_s):
                        uniform[(grid > seconds[gap]) & (grid < seconds[gap + 1])] = np.nan
                    filtered = moving_average(uniform, width)
                centers = grid[:len(filtered)] + (width - 1) / (2 * settings.sample_rate_hz)
                smooth.set_data(centers, filtered)
                raw.axes.relim()
                raw.axes.autoscale_view(scalex=False)
            if demo:
                for timestamp, *values in data[times > last_demo_sample]:
                    journal.sample(timestamp, values)
                last_demo_sample = times[-1]
        red_ax.set_xlim(max(0, elapsed - 10), max(10, elapsed))
        bpm, ratio, message = estimate(samples, now, settings)
        value = ratio
        if calibration and np.isfinite(ratio):
            a, b, low, high = calibration
            value = a + b * ratio
            if not low <= ratio <= high or not 0 <= value <= 100:
                value, message = MISSING, "За пределами калибровки"
        message = error() or message or ("" if calibration else "Для SpO₂ нужна калибровка датчика")
        status.set_text(message)
        metrics = (bpm, ratio, value if calibration else MISSING)
        journal.write(now, "estimate", metrics=[v if np.isfinite(v) else "" for v in metrics], status=message)
        history.append((elapsed, bpm, value))
        times, *series = np.asarray(history).T
        for ax, line, points, label in zip(axes, lines, series, labels):
            line.set_data(times, points)
            ax.set_title(f"{label}   {points[-1]:.2f}" if np.isfinite(points[-1]) else f"{label}   —", loc="left")
            ax.relim()
            ax.autoscale_view(scalex=False)
        axes[-1].set_xlim(max(0, elapsed - 60), max(10, elapsed))

    anim = FuncAnimation(fig, update, interval=500, cache_frame_data=False)
    return fig, anim


def demo_samples(now, origin, settings):
    times = now + np.arange(-settings.history_seconds, 0.001, 1 / settings.sample_rate_hz)
    wave = np.sin(2 * np.pi * 1.2 * (times - origin))
    dark = np.full_like(times, 40)
    return np.column_stack((times, dark, 340 + 6 * wave, dark, 440 + 16 * wave))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("-p", "--port", help="Порт Arduino, например /dev/ttyACM0")
    source.add_argument("--demo", action="store_true", help="Синтетический сигнал и демонстрационная калибровка")
    parser.add_argument("--log", metavar="FILE", help="Путь для нового CSV-журнала (по умолчанию logs/ внутри проекта)")
    parser.add_argument("--duration", type=float, default=0, help="Время работы в секундах")
    parser.add_argument("--calibration", type=float, nargs=4, metavar=("A", "B", "R_MIN", "R_MAX"),
                        help="Калибровка датчика SpO₂ = A + B × R и её проверенный диапазон R")
    parser.add_argument(
        "--pulse-intervals", type=int, default=DEFAULTS.interval_count, metavar="N",
        help="Число последних полных межударных интервалов для усреднения ЧСС (по умолчанию %(default)s)",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--checked-pulse", dest="unchecked_pulse", action="store_false",
                      help="Проверять качество ИК-сигнала и интервалов (по умолчанию)")
    mode.add_argument("--unchecked-pulse", action="store_true",
                        help="Показывать частоту ИК-пиков без проверки качества сигнала и интервалов")
    parser.set_defaults(unchecked_pulse=False)
    args = parser.parse_args()
    if args.pulse_intervals < 1:
        parser.error("--pulse-intervals должно быть положительным целым числом")
    settings = replace(DEFAULTS, interval_count=args.pulse_intervals, unchecked_pulse=args.unchecked_pulse)
    cal = args.calibration
    if cal and (not all(map(math.isfinite, cal)) or not 0 <= cal[2] < cal[3]):
        parser.error("Проверьте коэффициенты и границы диапазона R")
    reader = None
    if args.demo:
        origin = time.monotonic()

        def snapshot():
            return demo_samples(time.monotonic(), origin, settings)

        cal = cal or (110, -25, 0.2, 1.2)  # demo only
    else:
        port = args.port or next((p.device for p in list_ports.comports()
                                  if p.vid is not None or p.device.startswith(("/dev/ttyACM", "/dev/ttyUSB"))), None)
        if not port:
            parser.exit(1, "Плата не найдена. Укажите --port или запустите --demo.\n")
    try:
        journal = SessionLog(args.log, demo=args.demo)
    except OSError as exc:
        parser.exit(1, f"Не удалось создать CSV-журнал: {exc}\n")
    try:
        if not args.demo:
            try:
                reader = Reader(port, settings.history_seconds, journal)
            except (SerialException, OSError) as exc:
                parser.exit(1, f"Не удалось открыть {port}: {exc}\n")
            snapshot = reader.snapshot
        mode_name = "unchecked" if settings.unchecked_pulse else "checked"
        journal.write(time.monotonic(), "mode", status=mode_name)
        print(f"Журнал: {journal.path}", flush=True)
        fig, anim = make_monitor(snapshot, lambda: reader.error if reader else "", cal,
                                 args.duration, args.demo, settings, journal)
        plt.show()
    finally:
        if reader:
            reader.close()
        journal.file.close()


if __name__ == "__main__":
    main()
