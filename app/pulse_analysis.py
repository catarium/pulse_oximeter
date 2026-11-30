"""Обработка оптических каналов и оценка пульса по последним N интервалам."""

from dataclasses import dataclass
from typing import NamedTuple

import numpy as np


@dataclass(frozen=True)
class PulseSettings:
    interval_count: int = 3
    unchecked_pulse: bool = False
    sample_rate_hz: int = 50
    min_window_s: float = 10.0
    warmup_s: float = 3.0
    baseline_time_s: float = 1.0
    smoothing_samples: int = 9
    peak_threshold_std: float = 0.45
    min_interval_s: float = 0.30
    max_interval_s: float = 1.60
    max_interval_deviation: float = 0.25
    min_channel_correlation: float = 0.70
    pulse_min_rms_adc: float = 0.5
    ratio_min_rms_adc: float = 1.0
    max_peak_to_rms: float = 4.0
    max_gap_s: float = 0.15
    stale_after_s: float = 0.50

    @property
    def history_seconds(self):
        # Allow a complete peak at either edge, even at the slowest pulse.
        return max(self.min_window_s, self.warmup_s + self.smoothing_samples / self.sample_rate_hz
                   + (self.interval_count + 2) * self.max_interval_s)


DEFAULTS = PulseSettings()
MISSING = float("nan")


class Estimate(NamedTuple):
    bpm: float = MISSING
    ratio: float = MISSING
    message: str = ""


class Channel(NamedTuple):
    wave: np.ndarray
    relative_amplitude: float
    rms_adc: float


def moving_average(values, width):
    if len(values) < width:
        return np.empty(0)
    return np.convolve(values, np.full(width, 1 / width), mode="valid")


def filtered_wave(signal, settings):
    baseline = signal[0]
    ac = np.empty_like(signal)
    alpha = -np.expm1(-1 / (settings.sample_rate_hz * settings.baseline_time_s))
    for index, value in enumerate(signal):
        baseline += alpha * (value - baseline)
        ac[index] = value - baseline

    start = round(settings.warmup_s * settings.sample_rate_hz)
    width = settings.smoothing_samples
    wave = moving_average(ac[start:], width)
    wave -= wave.mean()
    return wave


def analyze_channel(times, grid, raw, dark, settings, min_rms_adc):
    corrected = raw - dark
    if raw.min() <= 1 or max(raw.max(), dark.max()) >= 1022 or corrected.min() <= 2:
        return None

    signal = np.interp(grid, times, corrected)
    wave = filtered_wave(signal, settings)
    rms = np.sqrt(np.mean(wave ** 2))
    if rms < min_rms_adc or np.max(np.abs(wave)) > settings.max_peak_to_rms * rms:
        return None
    dc_start = round(settings.warmup_s * settings.sample_rate_hz) + settings.smoothing_samples // 2
    dc = signal[dc_start:dc_start + len(wave)].mean()
    return Channel(wave, rms / dc, rms)


def pulse_intervals(wave, settings):
    """Find one peak per complete excursion above the detection threshold."""
    above = np.r_[False, wave > settings.peak_threshold_std * wave.std(), False]
    edges = np.flatnonzero(above[1:] != above[:-1])
    peaks = [
        left + np.argmax(wave[left:right])
        for left, right in edges.reshape(-1, 2)
        if left > 0 and right < len(wave)
    ]
    return np.diff(peaks) / settings.sample_rate_hz


def heart_rate(intervals, settings):
    count = settings.interval_count
    if len(intervals) < count:
        return Estimate(message=f"Накоплено интервалов: {len(intervals)} из {count}")
    recent = intervals[-count:]
    median = np.median(recent)
    if (recent.min() < settings.min_interval_s or recent.max() > settings.max_interval_s
            or np.max(np.abs(recent - median)) > settings.max_interval_deviation * median):
        return Estimate(message="Нестабильные интервалы пульса")
    return Estimate(bpm=60 / recent.mean())


def estimate(samples, now, settings=DEFAULTS):
    if len(samples) == 0 or now - samples[-1][0] > settings.stale_after_s:
        return Estimate(message="Ожидание данных")
    data = np.asarray(samples, dtype=float)
    times, n1, red, n2, ir = data[data[:, 0] >= data[-1, 0] - settings.history_seconds].T
    result = checked_estimate(times, n1, red, n2, ir, settings)
    if not settings.unchecked_pulse or np.isfinite(result.bpm):
        return result

    # Use the same peak detector for comparison, counting only real, contiguous data.
    gaps = np.flatnonzero(np.diff(times) > settings.max_gap_s)
    start = gaps[-1] + 1 if gaps.size else 0
    times = times[start:]
    grid = np.arange(times[0], times[-1], 1 / settings.sample_rate_hz)
    warmup = round(settings.warmup_s * settings.sample_rate_hz)
    if len(grid) < warmup + settings.smoothing_samples:
        return Estimate(message="Накопление ИК-сигнала")
    signal = np.interp(grid, times, (ir - n2)[start:])
    intervals = pulse_intervals(filtered_wave(signal, settings), settings)
    if len(intervals) < settings.interval_count:
        return Estimate(message=f"Накоплено интервалов: {len(intervals)} из {settings.interval_count}")
    bpm = 60 / intervals[-settings.interval_count:].mean()
    return Estimate(bpm=bpm, message=f"Обычный режим: {result.message}")


def checked_estimate(times, n1, red, n2, ir, settings):
    # Restart the analysis window after loss of optical contrast or clipping.
    invalid_ir = (ir <= 1) | (ir >= 1022) | (n2 >= 1022) | (ir - n2 <= 2)
    if invalid_ir[-1]:
        if ir[-1] <= 1 or max(ir[-1], n2[-1]) >= 1022:
            return Estimate(message="ИК-канал у границы АЦП")
        return Estimate(message=f"Нет ИК-контраста: IR − N2 = {ir[-1] - n2[-1]:.0f} отсч. Проверьте положение пальца")
    if invalid_ir.any():
        start = np.flatnonzero(invalid_ir)[-1] + 1
        times, n1, red, n2, ir = (values[start:] for values in (times, n1, red, n2, ir))
    if times[-1] - times[0] < settings.min_window_s - 0.1:
        return Estimate(message=f"Накопление сигнала: {times[-1] - times[0]:.0f} из {settings.min_window_s:g} с")
    if np.max(np.diff(times)) > settings.max_gap_s:
        return Estimate(message="Пропуск данных")

    grid = np.arange(times[0], times[-1], 1 / settings.sample_rate_hz)
    infrared = analyze_channel(times, grid, ir, n2, settings, settings.pulse_min_rms_adc)
    if infrared is None:
        return Estimate(message="ИК-пульсация слишком мала или содержит резкий выброс")
    pulse = heart_rate(pulse_intervals(infrared.wave, settings), settings)
    if pulse.message:
        return pulse
    if infrared.rms_adc < settings.ratio_min_rms_adc:
        return Estimate(bpm=pulse.bpm, message="Слабая ИК-пульсация для расчёта R")
    visible = analyze_channel(times, grid, red, n1, settings, settings.ratio_min_rms_adc)
    if visible is None or np.corrcoef(infrared.wave, visible.wave)[0, 1] < settings.min_channel_correlation:
        return Estimate(bpm=pulse.bpm, message="Проверьте красный канал")
    return Estimate(pulse.bpm, visible.relative_amplitude / infrared.relative_amplitude)
