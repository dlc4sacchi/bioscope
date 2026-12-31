# SPDX-License-Identifier: GPL-3.0-or-later
"""Seek interactions without a display or a running player."""

import logging
import os
import unittest
from unittest.mock import Mock, call, patch

import gi

os.environ.update(DISPLAY="", WAYLAND_DISPLAY="", DBUS_SESSION_BUS_ADDRESS="disabled:")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gdk, GLib, Gtk

import bioscope

bioscope.logger = logging.getLogger("test")
bioscope.state_settings = Mock()

from bioscope.widgets.seek_controls import SECOND, SeekControls
from bioscope.widgets.seek_preview import SeekPreview


class Seeking(unittest.TestCase):
    def setUp(self):
        self.window = window = Mock()
        window.title_row.get_first_child.return_value = None
        window.playback_state.get_duration.return_value = 2 * SECOND
        window.playback_state.position = 0
        window.seek_scale.get_width.return_value = 640
        window.seek_scale.get_value.return_value = 500
        with patch("bioscope.widgets.seek_controls.SeekPreview"):
            self.controls = SeekControls(window)
        self.addCleanup(self.controls.teardown)

    def event(self, kind, button=1):
        controller = Mock()
        event = controller.get_current_event.return_value
        event.get_event_type.return_value = kind
        event.get_button.return_value = button
        self.controls._on_event(controller, None)
        GLib.MainContext.default().iteration(False)

    def test_primary_only(self):
        self.event(Gdk.EventType.BUTTON_PRESS, 3)
        self.window.play.hold.assert_not_called()
        self.event(Gdk.EventType.BUTTON_PRESS)
        self.event(Gdk.EventType.BUTTON_RELEASE, 2)
        self.assertTrue(self.controls.held)

    def test_lost_grab(self):
        self.event(Gdk.EventType.BUTTON_PRESS)
        self.event(Gdk.EventType.GRAB_BROKEN)
        self.assertFalse(self.controls.held)
        self.assertEqual(
            self.window.play.hold.call_args_list, [call(True), call(False)]
        )

    def test_cancelled_drag_allows_keyboard(self):
        self.event(Gdk.EventType.BUTTON_PRESS)
        self.controls.reset()
        self.controls._on_change_value(None, Gtk.ScrollType.JUMP, 100)
        self.window.play.scrub.assert_not_called()
        self.controls._on_change_value(None, Gtk.ScrollType.END, 500)
        self.window.play.scrub.assert_called_once()

    def test_release_at_end(self):
        self.event(Gdk.EventType.BUTTON_PRESS)
        self.event(Gdk.EventType.BUTTON_RELEASE)
        self.assertLess(self.window.play.seek.call_args.args[0], 2 * SECOND)

    def test_relative_end(self):
        self.controls.seek_by(10, series=True)
        self.controls.seek_by(10)
        for action in (self.window.play.scrub, self.window.play.seek):
            self.assertLess(action.call_args.args[0], 2 * SECOND)

    def test_short_clip(self):
        duration = 80_000_000
        self.window.playback_state.get_duration.return_value = duration
        self.event(Gdk.EventType.BUTTON_PRESS)
        self.controls._on_change_value(None, Gtk.ScrollType.JUMP, 250)
        self.window.play.scrub.assert_called_once_with(duration // 2, exact=True)
        self.controls._on_change_value(None, Gtk.ScrollType.JUMP, 500)
        self.event(Gdk.EventType.BUTTON_RELEASE)
        target = self.window.play.seek.call_args.args[0]
        self.assertTrue(0 < target < duration)
        self.assertEqual(self.window.play.scrub.call_args.args[0], target)

    def test_hide_cancels_but_keeps_loaded_preview(self):
        self.window.shape.ratio = 1.5
        self.controls.prepare_preview()
        self.assertEqual(self.controls._preview_ratio, 1.5)
        self.controls.hide_preview()
        self.controls.preview.cancel.assert_called_once()
        self.assertEqual(self.controls._preview_ratio, 1.5)

    def test_preview_dimensions(self):
        preview = Mock()
        for ratio in (400, 0.002):
            SeekPreview.set_ratio(preview, ratio)
            self.assertGreater(min(preview._frame.set_size_request.call_args.args), 0)
