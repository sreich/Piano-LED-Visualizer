#!/usr/bin/env python3

import sys
import os
import time
import unittest
from unittest import mock
from unittest.mock import MagicMock, patch

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from visualizer import VisualizerApp


class TestVisualizerIdleWake(unittest.TestCase):
    def _make_app(self):
        app = VisualizerApp.__new__(VisualizerApp)
        app.state_manager = MagicMock()
        app.backlight_cleared = True
        # Stub check_activity_backlight so we can observe the call.
        app.check_activity_backlight = MagicMock()
        return app

    def test_promote_activity_updates_state_and_backlight(self):
        app = self._make_app()
        midiports = MagicMock()
        menu = MagicMock()
        ledstrip = MagicMock()
        ledsettings = MagicMock()

        before = time.time()
        app._promote_activity_after_midi(midiports, menu, ledstrip, ledsettings)
        after = time.time()

        app.state_manager.update_state.assert_called_once()
        args, kwargs = app.state_manager.update_state.call_args
        self.assertIs(args[0], midiports)
        self.assertIs(args[1], menu)
        self.assertGreaterEqual(args[2], before)
        self.assertLessEqual(args[2], after)

        app.check_activity_backlight.assert_called_once_with(
            ledstrip, ledsettings, midiports, mock.ANY
        )
        # The timestamp passed to check_activity_backlight should be ~now.
        ts = app.check_activity_backlight.call_args[0][3]
        self.assertGreaterEqual(ts, before)
        self.assertLessEqual(ts, after)


if __name__ == "__main__":
    unittest.main()
