# SPDX-License-Identifier: GPL-3.0-or-later

import unittest
from types import SimpleNamespace
from unittest import mock

import gi

gi.require_version("Gtk", "4.0")

import bioscope

bioscope.logger = mock.Mock()
bioscope.state_settings = mock.Mock()

from bioscope import external_brightness

DETECTED = """Invalid display
   I2C bus:          /dev/i2c-3
   DRM connector:    card1-eDP-1
   Monitor:          BOE::

Display 1
   I2C bus:          /dev/i2c-18
   DRM connector:    card1-DP-6
   Monitor:          SAM:C34J79x:

Display 2
   I2C bus:          /dev/i2c-7
   DRM connector:    card1-HDMI-A-1
   Monitor:          DEL::
"""


class ExternalBrightnessTest(unittest.TestCase):
    def setUp(self):
        self.calls = []
        self.enabled = True
        bioscope.state_settings.get_boolean = lambda _key: self.enabled
        for name, value in (
            ("state_settings", bioscope.state_settings),
            ("ddcutil_installed", lambda: True),
            ("_run", lambda done, *arguments: self.calls.append((done, arguments))),
        ):
            patch = mock.patch.object(external_brightness, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.window = SimpleNamespace(connect=mock.Mock(), is_active=lambda: True)
        self.brightness = external_brightness.ExternalBrightness(self.window)

    def activate(self):
        self.brightness.read()

    def answer(self, output):
        done, arguments = self.calls.pop(0)
        done(output)
        return arguments

    def read_monitors(self):
        self.activate()
        self.answer(DETECTED)
        self.assertEqual(self.answer("VCP 10 C 40 80\n")[-1], "18")
        self.assertEqual(self.answer(None)[-1], "7")

    def test_reads_monitors_that_answer(self):
        self.read_monitors()
        self.assertEqual(self.brightness.level("DP-6"), 0.5)
        self.assertIsNone(self.brightness.level("HDMI-1"))
        self.assertIsNone(self.brightness.level("eDP-1"))

    def test_hdmi_is_named_like_in_gdk(self):
        self.activate()
        self.answer(DETECTED)
        self.answer(None)
        self.answer("VCP 10 C 25 100\n")
        self.assertEqual(self.brightness.level("HDMI-1"), 0.25)

    def test_only_the_newest_level_is_sent(self):
        self.read_monitors()
        for level in (0.6, 0.7, 0.8):
            self.brightness.set_level("DP-6", level)
            self.assertEqual(self.brightness.level("DP-6"), level)
        self.assertEqual(self.answer("")[:3], ("setvcp", "10", "48"))
        self.assertEqual(self.answer("")[:3], ("setvcp", "10", "64"))
        self.assertEqual(self.calls, [])
        self.assertEqual(self.brightness.level("DP-6"), 0.8)

    def test_pending_writes_stay_on_their_monitor(self):
        self.activate()
        self.answer(DETECTED)
        self.answer("VCP 10 C 40 80\n")
        self.answer("VCP 10 C 25 100\n")
        self.brightness.set_level("DP-6", 0.6)
        self.brightness.set_level("HDMI-1", 0.8)
        self.brightness.set_level("DP-6", 0.7)
        self.assertEqual(self.brightness.level("HDMI-1"), 0.8)
        writes = []
        while self.calls:
            command = self.answer("")
            writes.append((command[-1], command[2]))
        self.assertEqual(writes, [("18", "48"), ("7", "80"), ("18", "56")])

    def test_slow_read_does_not_replace_a_completed_write(self):
        self.read_monitors()
        self.activate()
        self.answer(DETECTED)
        self.brightness.set_level("DP-6", 0.75)
        written, _ = self.calls.pop()
        written("")
        self.answer("VCP 10 C 40 80\n")
        self.assertEqual(self.brightness.level("DP-6"), 0.75)

    def test_stale_read_cannot_restore_disabled_monitors(self):
        self.activate()
        self.answer(DETECTED)
        self.enabled = False
        self.activate()
        self.answer("VCP 10 C 40 80\n")
        self.assertIsNone(self.brightness.level("DP-6"))

    def test_unplugged_monitor_is_forgotten(self):
        self.read_monitors()
        self.activate()
        self.answer("")
        self.assertIsNone(self.brightness.level("DP-6"))

    def test_off_means_nothing_runs(self):
        self.read_monitors()
        self.enabled = False
        self.activate()
        self.assertEqual(self.calls, [])
        self.assertIsNone(self.brightness.level("DP-6"))


if __name__ == "__main__":
    unittest.main()
