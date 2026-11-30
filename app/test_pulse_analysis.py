import unittest
from dataclasses import replace

import numpy as np

from pulse_analysis import DEFAULTS, estimate, heart_rate


class PulseAveragingTests(unittest.TestCase):
    def test_only_requested_intervals_contribute(self):
        intervals = np.array([2.0, 0.7, 0.8, 0.9])
        for count in (1, 2, 3):
            with self.subTest(count=count):
                settings = replace(DEFAULTS, interval_count=count)
                self.assertAlmostEqual(heart_rate(intervals, settings).bpm,
                                       60 / np.mean(intervals[-count:]))

    def test_requires_full_count_and_stable_intervals(self):
        for intervals in ([0.8, 0.8], [0.8, 0.4, 0.8]):
            self.assertTrue(np.isnan(heart_rate(np.array(intervals), DEFAULTS).bpm))

    def test_long_average_at_slow_rate(self):
        settings = replace(DEFAULTS, interval_count=12)
        times = np.arange(0, settings.history_seconds, 0.02)
        wave = np.sin(2 * np.pi * times / 1.5)
        dark = np.full_like(times, 40)
        data = np.column_stack((times, dark, 340 + 6 * wave, dark, 440 + 16 * wave))
        result = estimate(data, times[-1], settings)
        self.assertAlmostEqual(result.bpm, 40, delta=0.1)
        self.assertAlmostEqual(result.ratio, 0.5, delta=0.01)

    def test_unchecked_pulse_accepts_weak_periodic_ir_without_reporting_ratio(self):
        times = np.arange(0, 12, 0.02)
        wave = np.sin(2 * np.pi * times)
        dark = np.full_like(times, 40)
        samples = np.column_stack((times, dark, 340 + 6 * wave, dark, 440 + 0.4 * wave))
        checked = estimate(samples, times[-1])
        unchecked = estimate(samples, times[-1], replace(DEFAULTS, unchecked_pulse=True))
        self.assertTrue(np.isnan(checked.bpm))
        self.assertAlmostEqual(unchecked.bpm, 60, delta=0.5)
        self.assertTrue(np.isnan(unchecked.ratio))
