# SPDX-License-Identifier: GPL-3.0-or-later

import unittest
from types import SimpleNamespace
from unittest import mock

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Gdk, GLib  # noqa: E402

import bioscope  # noqa: E402

bioscope.state_settings = SimpleNamespace(get_boolean=lambda _name: True)

from bioscope.widgets import scroll  # noqa: E402

Direction = Gdk.ScrollRelativeDirection


class Fingers:
    def __init__(self, direction=Direction.IDENTICAL, unit=Gdk.ScrollUnit.SURFACE):
        self.direction, self.unit, self.state = direction, unit, 0

    def get_current_event_state(self):
        return self.state

    def get_unit(self):
        return self.unit

    def get_current_event(self):
        return SimpleNamespace(get_relative_direction=lambda: self.direction)


class Fake:
    def __init__(self, level=0.5):
        self.level, self.levels = level, []

    def set_level(self, level):
        self.levels.append(level)


class Seeking:
    def __init__(self):
        self.pulled, self.let_go_calls = [], 0

    def pull(self, pixels):
        self.pulled.append(pixels)

    def let_go(self):
        self.let_go_calls += 1


class ScrollTest(unittest.TestCase):
    def setUp(self):
        self.pointer = 100
        self.zoomed = []
        self.seeking, self.volume, self.brightness = Seeking(), Fake(), Fake()
        with mock.patch.object(scroll.Scroll, "_listen"):
            self.scroll = scroll.Scroll(
                SimpleNamespace(get_width=lambda: 1000),
                None,
                None,
                self.seeking,
                self.volume,
                self.brightness,
                lambda: True,
                lambda *args: self.zoomed.append(args),
                lambda: (self.pointer, 50),
            )
        self.addCleanup(self.scroll.teardown)

    def swipe(self, *moves, fingers=None):
        fingers = fingers or Fingers()
        self.scroll._on_begin(fingers)
        for dx, dy in moves:
            self.scroll._on_scroll(fingers, dx, dy, self.scroll._pick_on_video)
        self.scroll._on_end(fingers)

    def test_fingers_up_is_always_louder(self):
        self.swipe(*[(0, -10)] * 5)
        self.swipe(*[(0, 10)] * 5, fingers=Fingers(Direction.INVERTED))
        self.assertAlmostEqual(self.volume.levels[4], 0.6)
        self.assertAlmostEqual(self.volume.levels[9], 0.6)
        self.assertEqual(self.volume.levels, sorted(self.volume.levels[:5]) * 2)

    def test_right_half_is_brightness(self):
        self.pointer = 700
        self.swipe(*[(0, 10)] * 3)
        self.assertEqual(self.volume.levels, [])
        self.assertAlmostEqual(self.brightness.levels[-1], 0.44)

    def test_screen_without_brightness(self):
        self.pointer = 700
        self.brightness.level = None
        self.swipe(*[(0, 10)] * 3)
        self.assertEqual(len(self.volume.levels), 3)

    def test_crossing_the_middle_keeps_the_volume(self):
        fingers = Fingers()
        self.scroll._on_begin(fingers)
        for self.pointer in (100, 700):
            self.scroll._on_scroll(fingers, 0, -10, self.scroll._pick_on_video)
        self.assertEqual(len(self.volume.levels), 2)
        self.assertEqual(self.brightness.levels, [])

    def test_drifting_changes_one_thing(self):
        self.swipe((10, 1), (10, 30), (5, 2))
        self.assertEqual(self.seeking.pulled, [10, 10, 5])
        self.assertEqual(self.seeking.let_go_calls, 1)
        self.assertEqual(self.volume.levels, [])

    def test_tiny_movements_do_nothing(self):
        self.swipe((1, 1), (-1, -1), (2, 0))
        self.assertEqual(self.seeking.pulled, [])
        self.assertEqual(self.seeking.let_go_calls, 0)

    def test_lost_end_lets_go(self):
        with mock.patch.object(scroll, "LET_GO_AFTER", 1):
            fingers = Fingers()
            self.scroll._on_begin(fingers)
            self.scroll._on_scroll(fingers, 20, 0, self.scroll._pick_on_video)
            loop = GLib.MainLoop()
            GLib.timeout_add(30, loop.quit)
            loop.run()
        self.assertEqual(self.seeking.let_go_calls, 1)

    def test_wheel(self):
        wheel = Fingers(unit=Gdk.ScrollUnit.WHEEL)
        self.scroll._on_scroll(wheel, 0, -1, self.scroll._pick_on_video)
        self.assertAlmostEqual(self.volume.levels[0], 0.55)

    def test_ctrl_zooms_at_the_pointer(self):
        wheel = Fingers(unit=Gdk.ScrollUnit.WHEEL)
        wheel.state = Gdk.ModifierType.CONTROL_MASK
        self.scroll._on_scroll(wheel, 0, -1, self.scroll._pick_on_video)
        self.assertEqual(self.zoomed, [(0.1, (100, 50))])
        self.assertEqual(self.volume.levels, [])

    def test_limits(self):
        self.swipe(*[(0, -400)] * 3)
        self.assertEqual(self.volume.levels[-1], 1.0)


if __name__ == "__main__":
    unittest.main()
