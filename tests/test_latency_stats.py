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
        self.resubscribes = 2
        self.stats = LatencyStats(drop_counter=lambda: self.drops, clock=self.clock,
                                  resubscribe_counter=lambda: self.resubscribes)

    def prime(self):
        """First live frame after start is a wake frame; call this to get to steady state."""
        self.clock.now += 0.01
        self.stats.frame_shown(self.clock.now - 0.001, 1)
        self.clock.now += 0.01

    def play(self, latency_ms, count=1, step=0.01):
        for _ in range(count):
            self.clock.now += step
            self.stats.frame_shown(self.clock.now - latency_ms / 1000, 1)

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
        self.assertIn("plv_midi_resubscribes_total 2\n", text)
        self.assertIn("plv_led_frames_total 0\n", text)

    def test_render_quantiles_and_counters(self):
        self.prime()
        for ms in range(1, 101):
            self.clock.now += 0.01
            self.stats.frame_shown(self.clock.now - ms / 1000, 2)
        text = self.stats.render()
        self.assertIn('plv_receive_to_led_seconds{quantile="0.5"} 0.050000\n', text)
        self.assertIn('plv_receive_to_led_seconds{quantile="0.9"} 0.090000\n', text)
        self.assertIn('plv_receive_to_led_seconds{quantile="0.99"} 0.099000\n', text)
        self.assertIn("plv_receive_to_led_seconds_max 0.100000\n", text)
        self.assertIn("plv_receive_to_led_samples 100\n", text)
        self.assertIn("plv_midi_events_total 201\n", text)
        self.assertIn("plv_led_frames_total 101\n", text)

    def test_quantiles_wait_for_enough_samples(self):
        self.prime()
        self.play(5, count=30)
        self.play(200)  # one slow frame must not become p99
        text = self.stats.render()
        self.assertIn("plv_receive_to_led_samples 31\n", text)
        self.assertIn('quantile="0.5"', text)
        self.assertIn('quantile="0.9"', text)
        self.assertNotIn('quantile="0.99"', text)
        self.assertIn("plv_receive_to_led_seconds_max 0.200000\n", text)

    def test_few_samples_publish_no_quantiles_but_the_count(self):
        self.prime()
        self.play(5, count=4)
        text = self.stats.render()
        self.assertNotIn("quantile=", text)
        self.assertIn("plv_receive_to_led_samples 4\n", text)

    def test_first_frame_after_quiet_gap_is_a_wake_frame(self):
        self.prime()
        self.play(5, count=20)
        self.clock.now += latency_stats.WAKE_GAP_SECONDS + 5
        self.stats.frame_shown(self.clock.now - 0.19, 3)  # slow wake, event queued 190 ms ago
        self.play(5, count=20)
        text = self.stats.render()
        self.assertIn("plv_wake_to_led_seconds 0.190000\n", text)
        self.assertIn("plv_wake_frames_total 2\n", text)  # start + the idle gap
        self.assertIn("plv_receive_to_led_samples 40\n", text)
        self.assertIn("plv_receive_to_led_seconds_max 0.005000\n", text)
        self.assertIn("plv_midi_events_total 44\n", text)

    def test_short_pause_is_not_a_wake(self):
        self.prime()
        self.clock.now += latency_stats.WAKE_GAP_SECONDS - 2
        self.play(150, count=1, step=0.0)
        text = self.stats.render()
        self.assertIn("plv_wake_frames_total 1\n", text)
        self.assertIn("plv_receive_to_led_samples 1\n", text)

    def test_no_wake_gauge_before_first_wake(self):
        self.assertNotIn("plv_wake_to_led_seconds ", self.stats.render())

    def test_histogram_is_cumulative_and_steady_only(self):
        self.prime()
        self.play(1)
        self.play(5)    # le 0.005 (inclusive)
        self.play(30)
        self.play(500)  # only +Inf
        text = self.stats.render()
        self.assertIn('plv_receive_to_led_steady_seconds_bucket{le="0.002"} 1\n', text)
        self.assertIn('plv_receive_to_led_steady_seconds_bucket{le="0.005"} 2\n', text)
        self.assertIn('plv_receive_to_led_steady_seconds_bucket{le="0.02"} 2\n', text)
        self.assertIn('plv_receive_to_led_steady_seconds_bucket{le="0.05"} 3\n', text)
        self.assertIn('plv_receive_to_led_steady_seconds_bucket{le="0.25"} 3\n', text)
        self.assertIn('plv_receive_to_led_steady_seconds_bucket{le="+Inf"} 4\n', text)
        self.assertIn("plv_receive_to_led_steady_seconds_count 4\n", text)
        self.assertIn("plv_receive_to_led_steady_seconds_sum 0.536000\n", text)

    def test_old_samples_leave_the_window(self):
        self.prime()
        self.play(500)
        self.clock.now += latency_stats.WINDOW_SECONDS + 1
        text = self.stats.render()
        self.assertNotIn("plv_receive_to_led_seconds_max", text)
        self.assertIn("plv_receive_to_led_samples 0\n", text)

    def test_samples_are_bounded(self):
        self.prime()
        for _ in range(latency_stats.MAX_SAMPLES + 100):
            self.stats.frame_shown(self.clock.now, 1)
        self.assertEqual(len(self.stats._samples), latency_stats.MAX_SAMPLES)

    def test_write_is_atomic_and_leaves_no_temp_file(self):
        self.prime()
        self.play(4)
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
