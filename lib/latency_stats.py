"""Receive-to-LED latency stats, exported for node_exporter's textfile collector.

Latency is measured per frame: the time from the enqueue of the oldest live
MIDI event handled in the frame (midiports._enqueue_for_leds) to the return
of ledstrip.strip.show(). The hot path only appends to a bounded deque and
bumps a few integers; the quantiles are computed by a 15 s writer thread.

Frames whose oldest event arrived after WAKE_GAP_SECONDS without live MIDI are
wake frames: they include the cost of leaving idle (screensaver exit, port
reconnect, LCD redraw, backlight restore), not the steady-state path. They are
kept out of the steady-state quantiles and histogram and reported separately.
"""
import bisect
import os
import tempfile
import threading
import time
from collections import deque

from lib.log_setup import logger

TEXTFILE_DIR = "/var/lib/node_exporter/textfile"
PROM_NAME = "plv.prom"
WRITE_INTERVAL_SECONDS = 15
WINDOW_SECONDS = 60
MAX_SAMPLES = 4096
QUANTILES = (0.5, 0.9, 0.99)
# a quantile is published only with this many samples in the window; below it
# the value is just the slowest frame (nearest rank at q = 0.99 needs ~100)
MIN_SAMPLES = {0.5: 5, 0.9: 10, 0.99: 100}
# quiet time that makes the next live frame a wake frame; the backlight turns
# off after 10 s without playing (check_activity_backlight in visualizer.py)
WAKE_GAP_SECONDS = 10
# histogram upper bounds in seconds; +Inf is implicit
BUCKETS = (0.002, 0.005, 0.01, 0.015, 0.02, 0.05, 0.1, 0.25)


def quantile(sorted_values, q):
    """Nearest-rank quantile of a non-empty ascending list."""
    index = min(len(sorted_values) - 1, max(0, int(q * len(sorted_values) + 0.5) - 1))
    return sorted_values[index]


class LatencyStats:
    def __init__(self, drop_counter=lambda: 0, clock=time.perf_counter,
                 resubscribe_counter=lambda: 0):
        self._samples = deque(maxlen=MAX_SAMPLES)  # (clock time, latency seconds)
        self._drop_counter = drop_counter
        # MidiPorts.lost_subscription_reopens: inputs reopened because ALSA
        # dropped their connection (port re-created under the same address)
        self._resubscribe_counter = resubscribe_counter
        self._clock = clock
        self.events_total = 0
        self.frames_total = 0
        self.wake_frames_total = 0
        self.last_wake_seconds = None
        self._last_live_event_ts = None
        self._bucket_counts = [0] * (len(BUCKETS) + 1)  # per bucket, last is +Inf
        self._seconds_sum = 0.0

    def frame_shown(self, oldest_event_ts, event_count):
        """Call right after strip.show(); oldest_event_ts is None for frames without live MIDI."""
        self.frames_total += 1
        if oldest_event_ts is None:
            return
        now = self._clock()
        self.events_total += event_count
        latency = now - oldest_event_ts
        previous_event_ts = self._last_live_event_ts
        self._last_live_event_ts = now
        if previous_event_ts is None or oldest_event_ts - previous_event_ts > WAKE_GAP_SECONDS:
            self.wake_frames_total += 1
            self.last_wake_seconds = latency
            return
        self._bucket_counts[bisect.bisect_left(BUCKETS, latency)] += 1
        self._seconds_sum += latency
        self._samples.append((now, latency))

    def render(self):
        """Prometheus text exposition of the samples of the last WINDOW_SECONDS."""
        cutoff = self._clock() - WINDOW_SECONDS
        values = sorted(v for t, v in list(self._samples) if t >= cutoff)
        lines = [f"# HELP plv_receive_to_led_samples Steady-state frames in the last {WINDOW_SECONDS} s.",
                 "# TYPE plv_receive_to_led_samples gauge",
                 f"plv_receive_to_led_samples {len(values)}"]
        if values:
            lines += ["# HELP plv_receive_to_led_seconds MIDI receive to strip.show() done, "
                      f"per steady-state frame, last {WINDOW_SECONDS} s; a quantile needs MIN_SAMPLES frames.",
                      "# TYPE plv_receive_to_led_seconds summary"]
            for q in QUANTILES:
                if len(values) >= MIN_SAMPLES[q]:
                    lines.append(f'plv_receive_to_led_seconds{{quantile="{q}"}} {quantile(values, q):.6f}')
            lines += ["# TYPE plv_receive_to_led_seconds_max gauge",
                      f"plv_receive_to_led_seconds_max {values[-1]:.6f}"]
        lines += self._render_histogram()
        lines += ["# TYPE plv_wake_frames_total counter",
                  f"plv_wake_frames_total {self.wake_frames_total}"]
        if self.last_wake_seconds is not None:
            lines += ["# HELP plv_wake_to_led_seconds Receive to LED of the last wake frame "
                      f"(first live MIDI after {WAKE_GAP_SECONDS} s without playing).",
                      "# TYPE plv_wake_to_led_seconds gauge",
                      f"plv_wake_to_led_seconds {self.last_wake_seconds:.6f}"]
        lines += ["# TYPE plv_midi_drops_total counter",
                  f"plv_midi_drops_total {int(self._drop_counter())}",
                  "# HELP plv_midi_resubscribes_total MIDI inputs reopened after ALSA dropped their connection.",
                  "# TYPE plv_midi_resubscribes_total counter",
                  f"plv_midi_resubscribes_total {int(self._resubscribe_counter())}",
                  "# TYPE plv_led_frames_total counter",
                  f"plv_led_frames_total {self.frames_total}",
                  "# TYPE plv_midi_events_total counter",
                  f"plv_midi_events_total {self.events_total}"]
        return "\n".join(lines) + "\n"

    def _render_histogram(self):
        """Cumulative histogram of steady-state frames since start, for histogram_quantile()."""
        name = "plv_receive_to_led_steady_seconds"
        counts = list(self._bucket_counts)
        lines = [f"# HELP {name} Receive to LED per steady-state frame, since start.",
                 f"# TYPE {name} histogram"]
        running = 0
        for bound, count in zip(BUCKETS, counts):
            running += count
            lines.append(f'{name}_bucket{{le="{bound}"}} {running}')
        running += counts[-1]
        lines += [f'{name}_bucket{{le="+Inf"}} {running}',
                  f"{name}_sum {self._seconds_sum:.6f}",
                  f"{name}_count {running}"]
        return lines

    def write(self, directory=TEXTFILE_DIR):
        """Atomic write (tmp file in the same dir + rename); the collector only reads *.prom."""
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".plv.prom.")
        try:
            with os.fdopen(fd, "w") as f:
                f.write(self.render())
            os.chmod(tmp, 0o644)
            os.replace(tmp, os.path.join(directory, PROM_NAME))
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def start_writer(self, directory=None):
        directory = directory or os.environ.get("PLV_TEXTFILE_DIR", TEXTFILE_DIR)
        threading.Thread(target=self._writer_loop, args=(directory,),
                         name="plv-latency-writer", daemon=True).start()

    def _writer_loop(self, directory):
        warned = False
        while True:
            time.sleep(WRITE_INTERVAL_SECONDS)
            try:
                self.write(directory)
                warned = False
            except OSError as error:
                if not warned:  # once per outage, not every 15 s
                    logger.warning(f"[latency_stats] cannot write {directory}: {error}")
                    warned = True
