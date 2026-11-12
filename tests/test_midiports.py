#!/usr/bin/env python3

import sys
import os
import unittest
from unittest.mock import patch

sys.path.append(os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

from lib.midiports import MidiPorts


class FakeSettings:
    def __init__(self, values=None):
        self.values = dict(values or {})
        self.changed = {}

    def get_setting_value(self, name):
        return self.values.get(name)

    def change_setting_value(self, name, value):
        self.values[name] = value
        self.changed[name] = value


class FakePort:
    def close(self):
        pass


class TestMidiPortHelpers(unittest.TestCase):
    def test_extract_descriptive_port_name_strips_trailing_client_port(self):
        self.assertEqual(
            MidiPorts._extract_descriptive_port_name("rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
            ),
            "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1",
        )

    def test_extract_descriptive_port_name_keeps_name_without_id(self):
        self.assertEqual(
            MidiPorts._extract_descriptive_port_name("Some Piano"),
            "Some Piano",
        )

    def test_extract_descriptive_port_name_handles_default(self):
        self.assertIsNone(MidiPorts._extract_descriptive_port_name("default"))

    def test_extract_device_name_uses_first_token(self):
        self.assertEqual(
            MidiPorts._extract_device_name("rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
            ),
            "rtpmidid",
        )

    def test_resolve_port_name_exact_match(self):
        available = ["rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"]
        self.assertEqual(
            MidiPorts._resolve_port_name(
                "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6",
                available,
            ),
            available[0],
        )

    def test_resolve_port_name_matches_renamed_port(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
        available = ["rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:9"]
        self.assertEqual(
            MidiPorts._resolve_port_name(configured, available),
            available[0],
        )

    def test_resolve_port_name_matches_by_descriptive_name(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
        available = ["rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:3"]
        self.assertEqual(
            MidiPorts._resolve_port_name(configured, available),
            available[0],
        )

    def test_resolve_port_name_returns_none_when_absent(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
        available = ["Midi Through-Midi Through Port-0"]
        self.assertIsNone(MidiPorts._resolve_port_name(configured, available))

    def test_resolve_port_name_handles_default_and_empty(self):
        self.assertIsNone(MidiPorts._resolve_port_name("default", ["a"]))
        self.assertIsNone(MidiPorts._resolve_port_name("a", []))
        self.assertIsNone(MidiPorts._resolve_port_name(None, ["a"]))


class TestFindAndSetPiano(unittest.TestCase):
    def setUp(self):
        self.opened_inputs = []
        self.opened_outputs = []

        def fake_open_input(name, *args, **kwargs):
            self.opened_inputs.append(name)
            return FakePort()

        def fake_open_output(name, *args, **kwargs):
            self.opened_outputs.append(name)
            return FakePort()

        self.patches = [
            patch("lib.midiports._refresh_port_cache", lambda: None),
            patch("lib.midiports.mido.open_input", side_effect=fake_open_input),
            patch("lib.midiports.mido.open_output", side_effect=fake_open_output),
            patch("lib.midiports.time.sleep", lambda *_: None),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()

    def _make_instance(self, configured, available_inputs, available_outputs=None):
        if available_outputs is None:
            available_outputs = available_inputs

        instance = MidiPorts.__new__(MidiPorts)
        instance.usersettings = FakeSettings({"piano_port": configured})
        instance.piano_in = None
        instance.piano_in_name = None
        instance.piano_out = None
        instance.inport = None
        instance.playport = None

        patchers = [
            patch("lib.midiports._get_cached_input_names", return_value=list(available_inputs)),
            patch("lib.midiports._get_cached_output_names", return_value=list(available_outputs)),
        ]
        for p in patchers:
            p.start()
        self.addCleanup(lambda: [p.stop() for p in patchers])
        return instance

    def test_configured_port_is_persisted_when_renamed(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
        available = ["rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:9"]
        instance = self._make_instance(configured, available)

        instance.find_and_set_piano()

        self.assertEqual(instance.usersettings.values["piano_port"], available[0])
        self.assertIn(available[0], self.opened_inputs)

    def test_absent_configured_port_uses_fallback_without_changing_settings(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
        available = ["Midi Through-Midi Through Port-0", "Network Export-Network Export 0"]
        instance = self._make_instance(configured, available)

        instance.find_and_set_piano()

        self.assertIsNotNone(instance.piano_in)
        self.assertEqual(instance.usersettings.values["piano_port"], configured)
        self.assertNotIn("piano_port", instance.usersettings.changed)

    def test_default_setup_discovers_and_persists_a_port(self):
        available = ["Some Piano-Some Piano MIDI 1"]
        instance = self._make_instance("default", available)

        instance.find_and_set_piano()

        self.assertEqual(instance.usersettings.values["piano_port"], available[0])
        self.assertIn(available[0], self.opened_inputs)

    def test_no_usable_port_leaves_instance_unopened(self):
        available = ["Midi Through-Midi Through Port-0"]
        instance = self._make_instance(
            "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6",
            available,
        )

        instance.find_and_set_piano()

        self.assertIsNone(instance.piano_in)




    def test_device_name_match_does_not_persist_settings(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:6"
        available = ["rtpmidid:Network Export 128:0", "rtpmidid:arch-piano 128:1"]
        instance = self._make_instance(configured, available)

        instance.find_and_set_piano()

        self.assertIsNotNone(instance.piano_in)
        self.assertEqual(instance.usersettings.values["piano_port"], configured)
        self.assertNotIn("piano_port", instance.usersettings.changed)


class TestPianoReopen(unittest.TestCase):
    def _make_instance(self, configured, available_inputs):
        instance = MidiPorts.__new__(MidiPorts)
        instance.usersettings = FakeSettings({"piano_port": configured})
        instance.piano_in = None
        instance.piano_in_name = None
        instance.piano_out = None
        instance.inport = None
        instance.playport = None

        patchers = [
            patch("lib.midiports._get_cached_input_names", return_value=list(available_inputs)),
            patch("lib.midiports._get_cached_output_names", return_value=list(available_inputs)),
        ]
        for pth in patchers:
            pth.start()
        self.addCleanup(lambda: [pth.stop() for pth in patchers])
        return instance

    def test_piano_needs_reopen_on_port_number_change(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:5"
        available = ["rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:4"]
        instance = self._make_instance(configured, available)
        instance.piano_in_name = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:5"

        self.assertTrue(instance._piano_needs_reopen(available))

    def test_piano_does_not_reopen_when_port_unchanged(self):
        configured = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:4"
        available = ["rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:4"]
        instance = self._make_instance(configured, available)
        instance.piano_in_name = "rtpmidid:Roland Digital Piano-Roland Digital Piano MIDI 1 128:4"

        self.assertFalse(instance._piano_needs_reopen(available))

    def test_piano_does_not_reopen_when_configured_absent(self):
        instance = self._make_instance("default", ["rtpmidid:Network Export 128:0"])
        instance.piano_in_name = None

        self.assertFalse(instance._piano_needs_reopen(["rtpmidid:Network Export 128:0"]))


class TestMidiActivityEvent(unittest.TestCase):
    def _make_instance(self):
        instance = MidiPorts.__new__(MidiPorts)
        instance.usersettings = FakeSettings({})
        instance._midi_mode_cache = "light_show"
        instance.last_activity = 0
        instance.midi_activity_event = __import__("threading").Event()
        instance._router = type("Router", (), {"from_piano": lambda self, msg: None, "reset": lambda self: None})()
        instance._enqueue_for_leds = lambda msg, source: None
        instance._maybe_forward_to_websocket = lambda msg: None
        instance._queue_thru = lambda dest, msg: None
        instance.log_midi = lambda msg, source: None
        instance.menu = None
        return instance

    def test_event_starts_unset(self):
        instance = self._make_instance()
        self.assertFalse(instance.midi_activity_event.is_set())

    def test_record_midi_activity_sets_event_and_timestamp(self):
        instance = self._make_instance()
        before = instance.last_activity
        instance._record_midi_activity()
        self.assertTrue(instance.midi_activity_event.is_set())
        self.assertGreater(instance.last_activity, before)

    def test_route_piano_sets_activity(self):
        import mido
        instance = self._make_instance()
        msg = mido.Message("note_on", note=60, velocity=100)
        instance.route_midi_message(msg, "piano")
        self.assertTrue(instance.midi_activity_event.is_set())
        self.assertGreater(instance.last_activity, 0)

    def test_route_computer_does_not_set_activity(self):
        import mido
        instance = self._make_instance()
        msg = mido.Message("note_on", note=60, velocity=100)
        instance.route_midi_message(msg, "computer")
        self.assertFalse(instance.midi_activity_event.is_set())
        self.assertEqual(instance.last_activity, 0)

    def test_event_wait_returns_after_set(self):
        instance = self._make_instance()
        instance._record_midi_activity()
        self.assertTrue(instance.midi_activity_event.wait(timeout=0.01))
        instance.midi_activity_event.clear()
        self.assertFalse(instance.midi_activity_event.is_set())

if __name__ == "__main__":
    unittest.main()
