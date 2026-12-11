"""Receive-to-LED latency stats, exported for node_exporter's textfile collector.

Latency is measured per frame: the time from the enqueue of the oldest live
MIDI event handled in the frame (midiports._enqueue_for_leds) to the return
of ledstrip.strip.show(). The hot path only appends to a bounded deque and
bumps two integers; the quantiles are computed by a 15 s writer thread.
"""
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


def quantile(sorted_values, q):
    """Nearest-rank quantile of a non-empty ascending list."""
    index = min(len(sorted_values) - 1, max(0, int(q * len(sorted_values) + 0.5) - 1))
    return sorted_values[index]


class LatencyStats:
    def __init__(self, drop_counter=lambda: 0, clock=time.perf_counter):
        self._samples = deque(maxlen=MAX_SAMPLES)  # (clock time, latency seconds)
        self._drop_counter = drop_counter
        self._clock = clock
        self.events_total = 0
        self.frames_total = 0

    def frame_shown(self, oldest_event_ts, event_count):
        """Call right after strip.show(); oldest_event_ts is None for frames without live MIDI."""
        self.frames_total += 1
        if oldest_event_ts is None:
            return
        now = self._clock()
        self.events_total += event_count
        self._samples.append((now, now - oldest_event_ts))

    def render(self):
        """Prometheus text exposition of the samples of the last WINDOW_SECONDS."""
        cutoff = self._clock() - WINDOW_SECONDS
        values = sorted(v for t, v in list(self._samples) if t >= cutoff)
        lines = []
        if values:
            lines += ["# HELP plv_receive_to_led_seconds MIDI receive to strip.show() done, "
                      f"per frame, last {WINDOW_SECONDS} s.",
                      "# TYPE plv_receive_to_led_seconds summary"]
            for q in QUANTILES:
                lines.append(f'plv_receive_to_led_seconds{{quantile="{q}"}} {quantile(values, q):.6f}')
            lines += ["# TYPE plv_receive_to_led_seconds_max gauge",
                      f"plv_receive_to_led_seconds_max {values[-1]:.6f}"]
        lines += ["# TYPE plv_midi_drops_total counter",
                  f"plv_midi_drops_total {int(self._drop_counter())}",
                  "# TYPE plv_led_frames_total counter",
                  f"plv_led_frames_total {self.frames_total}",
                  "# TYPE plv_midi_events_total counter",
                  f"plv_midi_events_total {self.events_total}"]
        return "\n".join(lines) + "\n"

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
