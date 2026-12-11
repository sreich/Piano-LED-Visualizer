#!/usr/bin/env python3

import os
import sys
import tempfile
import unittest

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from lib import latency_stats  # noqa: E402
from lib.latency_stats import LatencyStats, quantile  # noqa: E402


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class LatencyStatsTest(unittest.TestCase):
    def setUp(self):
        self.clock = FakeClock()
        self.drops = 7
        self.stats = LatencyStats(drop_counter=lambda: self.drops, clock=self.clock)

    def test_quantile_nearest_rank(self):
        values = [float(i) for i in range(1, 101)]
        self.assertEqual(quantile(values, 0.5), 50.0)
        self.assertEqual(quantile(values, 0.9), 90.0)
        self.assertEqual(quantile(values, 0.99), 99.0)
        self.assertEqual(quantile([3.0], 0.99), 3.0)

    def test_frame_without_live_midi_counts_frame_only(self):
        self.stats.frame_shown(None, 0)
        self.assertEqual((self.stats.frames_total, self.stats.events_total), (1, 0))
        self.assertEqual(len(self.stats._samples), 0)

    def test_render_without_samples_has_counters_only(self):
        text = self.stats.render()
        self.assertNotIn("plv_receive_to_led_seconds", text)
        self.assertIn("plv_midi_drops_total 7\n", text)
        self.assertIn("plv_led_frames_total 0\n", text)

    def test_render_quantiles_and_counters(self):
        for ms in range(1, 11):
            self.clock.now += 0.01
            self.stats.frame_shown(self.clock.now - ms / 1000, 2)
        text = self.stats.render()
        self.assertIn('plv_receive_to_led_seconds{quantile="0.5"} 0.005000\n', text)
        self.assertIn('plv_receive_to_led_seconds{quantile="0.99"} 0.010000\n', text)
        self.assertIn("plv_receive_to_led_seconds_max 0.010000\n", text)
        self.assertIn("plv_midi_events_total 20\n", text)
        self.assertIn("plv_led_frames_total 10\n", text)

    def test_old_samples_leave_the_window(self):
        self.stats.frame_shown(self.clock.now - 0.5, 1)
        self.clock.now += latency_stats.WINDOW_SECONDS + 1
        self.assertNotIn("plv_receive_to_led_seconds", self.stats.render())

    def test_samples_are_bounded(self):
        for _ in range(latency_stats.MAX_SAMPLES + 100):
            self.stats.frame_shown(self.clock.now, 1)
        self.assertEqual(len(self.stats._samples), latency_stats.MAX_SAMPLES)

    def test_write_is_atomic_and_leaves_no_temp_file(self):
        self.stats.frame_shown(self.clock.now - 0.004, 1)
        with tempfile.TemporaryDirectory() as directory:
            self.stats.write(directory)
            self.assertEqual(os.listdir(directory), ["plv.prom"])
            with open(os.path.join(directory, "plv.prom")) as f:
                self.assertIn("plv_receive_to_led_seconds_max 0.004000", f.read())
            self.assertEqual(os.stat(os.path.join(directory, "plv.prom")).st_mode & 0o777, 0o644)

    def test_write_to_missing_directory_raises_oserror(self):
        with self.assertRaises(OSError):
            self.stats.write("/nonexistent-plv-dir")


if __name__ == "__main__":
    unittest.main()
