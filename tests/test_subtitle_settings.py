# SPDX-License-Identifier: GPL-3.0-or-later
"""How the subtitle settings reach the player."""

import logging
import os
import unittest
from unittest.mock import Mock, patch

import gi

os.environ.update(DISPLAY="", WAYLAND_DISPLAY="", DBUS_SESSION_BUS_ADDRESS="disabled:")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("PangoCairo", "1.0")
from gi.repository import PangoCairo

import bioscope

bioscope.logger = logging.getLogger("test")
bioscope.state_settings = Mock()

from bioscope.widgets.player_settings import (
    apply_setting,
    subtitle_color,
    subtitle_font,
)


class SubtitleSettings(unittest.TestCase):
    def setUp(self):
        values = self.values = {
            "subtitle-font": "",
            "subtitle-shadow": 3.0,
            "subtitle-shadow-color": "#80112233",
            "subtitle-background": False,
            "subtitle-background-color": "#B3000000",
        }
        self.settings = Mock()
        for name in ("string", "double", "boolean"):
            getattr(self.settings, f"get_{name}").side_effect = values.__getitem__

    def options(self, key):
        play = Mock()
        apply_setting(play, self.settings, key)
        return dict(call.args for call in play.set_option.call_args_list)

    def test_fonts_are_installed(self):
        installed = {
            family.get_name()
            for family in PangoCairo.FontMap.get_default().list_families()
        }
        for name in ("", "Sans", "Serif", "Monospace", "No Such Font"):
            self.values["subtitle-font"] = name
            font = subtitle_font(self.settings)
            self.assertIn(font, installed)
            self.assertNotIn(font, ("Sans", "Serif", "Monospace"))
            self.assertEqual(self.options("subtitle-font"), {"sub-font": font})

    def test_nimbus_alias_requires_matching_family(self):
        self.values["subtitle-font"] = "Nimbus Mono PS"
        for alias in ("Nimbus Mono PS", "Courier New"):
            with patch(
                "bioscope.widgets.player_settings._resolve_family",
                side_effect=lambda name, alias=alias: (
                    alias if name == "Courier" else name
                ),
            ):
                expected = "Courier" if alias == "Nimbus Mono PS" else "Nimbus Mono PS"
                self.assertEqual(self.options("subtitle-font"), {"sub-font": expected})

    def test_box_or_shadow(self):
        for key in ("subtitle-shadow", "subtitle-background"):
            self.values["subtitle-background"] = False
            self.assertEqual(
                self.options(key),
                {
                    "sub-border-style": "outline-and-shadow",
                    "sub-shadow-offset": 3.0,
                    "sub-back-color": "#80112233",
                },
            )
            self.values["subtitle-background"] = True
            self.assertEqual(
                self.options(key),
                {
                    "sub-border-style": "background-box",
                    "sub-shadow-offset": 8,
                    "sub-back-color": "#B3000000",
                },
            )

    def test_opacity_comes_first(self):
        color = subtitle_color(self.settings, "subtitle-shadow-color")
        self.assertAlmostEqual(color.alpha, 0x80 / 255, 2)
        self.assertAlmostEqual(color.blue, 0x33 / 255, 2)
