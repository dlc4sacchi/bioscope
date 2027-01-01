# SPDX-License-Identifier: GPL-3.0-or-later
"""Geometry, saved options and teardown without creating a GTK window."""

import logging
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import gi

os.environ.update(DISPLAY="", WAYLAND_DISPLAY="", DBUS_SESSION_BUS_ADDRESS="disabled:")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Gdk, Gio, GLib, Gtk

import bioscope

bioscope.logger = logging.getLogger("test")
bioscope.state_settings = Mock()

from bioscope.play import MpvPlayer
from bioscope.widgets.pip import PictureInPicture
from bioscope.widgets.video_changes import (
    LIMITS,
    VideoChanges,
    crop_rectangle,
    pan_after_zoom,
)
from bioscope.widgets.window_shape import (
    WindowShape,
    fit_size,
    initial_size,
    rotated,
)

with (
    patch.object(bioscope, "PREFIX", "/test", create=True),
    patch.object(Gtk.Template, "from_resource", return_value=lambda cls: cls),
):
    from bioscope.widgets.options import _is_typing
    from bioscope.widgets.track_labels import delay_label
    from bioscope.widgets.tracks import Tracks

SCREEN = (1920, 1080)


class Controls(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("builtins._", str, create=True))

    def test_modified_keys_are_not_typing(self):
        self.assertTrue(_is_typing(None, Gdk.KEY_1, 0, Gdk.ModifierType(0)))
        self.assertFalse(_is_typing(None, Gdk.KEY_w, 0, Gdk.ModifierType.CONTROL_MASK))

    def test_two_subtitle_positions(self):
        window = Mock()
        window.video_overlay.get_height.return_value = 500
        window.bottom_overlay_box.get_height.return_value = 90
        window.bottom_overlay_box.get_parent.return_value.get_margin_bottom.return_value = 10
        window.header_handle_start.get_height.return_value = 55
        window.header_handle_end.get_height.return_value = 60
        window.play.second_subtitles = 1
        tracks = Tracks(window)
        tracks.choose_second_subtitles(1)
        window.play.select_second_subtitles.assert_called_once_with(1)
        self.assertEqual(
            window.play.set_option.call_args_list,
            [call("sub-pos", 80), call("secondary-sub-pos", 12)],
        )
        tracks.place_subtitles()
        self.assertEqual(window.play.set_option.call_count, 2)
        window.toolbar_clamp.props.can_target = False
        tracks.place_subtitles()
        self.assertEqual(
            window.play.set_option.call_args_list[-2:],
            [call("sub-pos", 100), call("secondary-sub-pos", 0)],
        )

    def test_adding_audio(self):
        window = Mock()
        tracks = Tracks(window)
        tracks.add_audio_files([
            Gio.File.new_for_uri("https://example.invalid/track.wav")
        ])
        window.play.add_audio.assert_not_called()
        window.queue_controls.show_toast.assert_called_once()
        tracks.add_audio_files([Gio.File.new_for_path("/tmp/track.wav")])
        window.play.add_audio.assert_called_once_with("/tmp/track.wav")
        window.osd.show_message.assert_called_once_with(
            "audio-x-generic-symbolic", "track.wav"
        )

    def test_delays(self):
        window = Mock()
        tracks = Tracks(window)
        self.assertEqual(delay_label(-1e-12), "0 ms")
        self.assertEqual(delay_label(1e-12), "0 ms")
        self.assertEqual(delay_label(0.1001), "+100 ms")
        for value, step in ((60, 100), (-60, -100)):
            window.play.get_number.return_value = value
            tracks.shift_subtitles(step)
            window.play.set_option.assert_called_with("sub-delay", f"{value:.3f}")


class Geometry(unittest.TestCase):
    def test_initial(self):
        self.assertEqual(initial_size((640, 480), SCREEN, 1), (640, 480))
        self.assertEqual(initial_size((1080, 1920), SCREEN, 1), (548, 975))
        self.assertEqual(initial_size((8000, 400), SCREEN, 1), (1900, 95))
        self.assertEqual(initial_size((1920, 1080), (800, 600), 1), (780, 439))
        self.assertEqual(initial_size((1920, 1080), (800, 600), 2), (584, 329))
        self.assertEqual(rotated(1080, 1920, 90), (1920, 1080))
        self.assertEqual(rotated(1080, 1920, 180), (1080, 1920))

    def test_crop(self):
        self.assertEqual(crop_rectangle("1:1", 1920, 1080, 1), "1080x1080+420+0")
        self.assertEqual(crop_rectangle("4:3", 720, 576, 16 / 15), "720x576+0+0")
        self.assertEqual(crop_rectangle("16:9", 1080, 1920, 1), "1080x608+0+656")
        self.assertEqual(crop_rectangle("1:0", 720, 576, 1), "")


class PictureSubtitles(unittest.TestCase):
    def test_margin(self):
        from bioscope.widgets.tracks import picture_margin

        self.assertEqual(picture_margin("subrip", 2.39), 0)
        self.assertEqual(picture_margin(None, 2.39), 0)
        self.assertEqual(picture_margin("dvd_subtitle", 16 / 9), 6)
        self.assertEqual(picture_margin("hdmv_pgs_subtitle", 2.39), 6)
        self.assertAlmostEqual(picture_margin("dvd_subtitle", 2.39), 12.8, 1)


class Zoom(unittest.TestCase):
    def test_the_point_stays(self):
        # Where a point of the video is, counted from the middle of the window
        def place(u, zoom, pan):
            return (u + pan) * 1000 * 2**zoom

        pan = pan_after_zoom(1000, 1000, 0, 1, 0, 300)
        self.assertAlmostEqual(place(0.3, 1, pan), 300)
        self.assertAlmostEqual(
            place(0.3, 1.5, pan_after_zoom(1000, 1000, 1, 1.5, pan, 300)), 300
        )

    def test_no_bars_and_centred_when_small(self):
        self.assertAlmostEqual(pan_after_zoom(1000, 1000, 1, 1, -5, 0), -0.25)
        self.assertEqual(pan_after_zoom(1000, 1000, 1, 0, 0.25, 400), 0)
        self.assertEqual(pan_after_zoom(500, 1000, 0, 0.5, 0, 400), 0)


class WindowTest(unittest.TestCase):
    def setUp(self):
        bioscope.state_settings.reset_mock()
        bioscope.state_settings.get_boolean.return_value = True
        bioscope.state_settings.get_int.return_value = 480
        window = self.window = Mock()
        window.play.rotation = 0
        window.props.fullscreened = window.props.maximized = False
        window.props.width_request, window.props.height_request = 200, 100
        window.get_width.return_value, window.get_height.return_value = 800, 600
        window.get_default_size.return_value = (810, 610)
        surface = self.surface = Mock(spec=[*dir(Gdk.Toplevel), "get_display"])
        surface.get_state.return_value = Gdk.ToplevelState(0)
        window.get_surface.return_value = surface
        monitor = surface.get_display.return_value.get_monitor_at_surface.return_value
        monitor.get_geometry.return_value = SimpleNamespace(width=1920, height=1080)
        window.play.preview_options = {
            "video-rotate": "0",
            "video-aspect-override": "-1",
        }
        window.shape = self.shape = WindowShape(window)
        self.shape.ratio = 16 / 9
        window.changes = VideoChanges(window)
        window.pip = PictureInPicture(window)
        self.addCleanup(window.pip.teardown)
        self.addCleanup(self.shape.teardown)

    def test_fullscreen_back(self):
        window = self.window
        self.shape.windowed_size = (710, 415)
        window.props.fullscreened = True
        self.assertEqual(self.shape.floating_size, (710, 415))
        self.shape.restore_windowed_size()
        window.set_default_size.assert_not_called()
        window.props.fullscreened = False
        self.shape.restore_windowed_size()
        window.set_default_size.assert_called_once_with(710, 415)

    def test_compositor_owns_size(self):
        states = Gdk.ToplevelState
        for state in (
            states.MAXIMIZED,
            states.TILED,
            states.LEFT_TILED,
            states.FULLSCREEN,
        ):
            self.surface.get_state.return_value = state
            self.shape.windowed_size = (700, 500)
            self.shape.restore_windowed_size()
            self.assertFalse(self.shape.is_floating)
        self.window.set_default_size.assert_not_called()

    def test_pip(self):
        window = self.window
        window.props.maximized = True
        window.pip.enter()
        self.assertEqual(window.pip._size, (810, 610))
        self.assertEqual(window.pip._small_size(16 / 9), (480, 270))
        self.assertEqual(window.pip._small_size(9 / 16), (270, 480))
        window.unmaximize.assert_called_once()
        window.pip.teardown()
        self.assertFalse(window.pip._transition.added)
        window.present.assert_not_called()
        bioscope.state_settings.set_int.assert_not_called()

    def test_next_video(self):
        window, play = self.window, self.window.play
        play.rotation = 0
        window.is_visible.return_value = False
        for size, ratio in (((1920, 1080), 0), ((640, 480), 4 / 3)):
            play.dwidth, play.dheight = size
            self.shape.on_video_size(*size)
            self.assertEqual(self.shape.wanted.get_state().unpack(), ratio)
        # Resizing for it is up to the system
        window.set_default_size.assert_not_called()

    def test_first_video(self):
        window, play = self.window, self.window.play
        play.rotation, play.dwidth, play.dheight = 0, 640, 480
        window.get_scale_factor.return_value = 1
        self.shape.on_video_size(640, 480)
        self.shape._size_window()
        window.set_default_size.assert_called_once_with(640, 480)
        self.assertEqual(self.shape.wanted.get_state().unpack(), 4 / 3)

    def test_wanted_shape(self):
        def wanted():
            return self.shape.wanted.get_state().unpack()

        self.shape.publish()
        self.assertEqual(wanted(), 16 / 9)
        bioscope.state_settings.get_boolean.return_value = False
        self.shape.publish()
        self.assertEqual(wanted(), 0)
        self.window.pip.active = True
        self.shape.publish()
        self.assertEqual(wanted(), 16 / 9)

    def test_pip_in_place(self):
        window = self.window
        window.pip._found_extension({"follows-title": True})
        window.pip.enter()
        window.show_form.assert_called_once()
        window.set_visible.assert_not_called()
        window.set_default_size.assert_called_once_with(480, 270)
        window.pip.leave()
        window.set_default_size.assert_called_with(810, 610)

    def test_pip_for_other_extensions(self):
        window = self.window
        window.pip._found_extension({"name": "Legacy PiP"})
        window.pip.enter()
        window.set_visible.assert_called_once_with(False)
        window.show_form.assert_not_called()

    def test_video_attributes_and_map_cleanup(self):
        window = self.window
        window.play.width = window.play.dwidth = 1920
        window.play.height = window.play.dheight = 1080
        window.play.rotation = 90
        window.is_visible.return_value = False
        self.shape.on_video_size(1920, 1080)
        self.assertEqual(self.shape.ratio, 9 / 16)
        window.play.get_number.assert_not_called()
        self.shape.teardown()
        window.disconnect.assert_called_once_with(window.connect.return_value)

    def test_saved_crop_waits_for_size(self):
        window = self.window
        window.play.width = 0
        window.changes.apply({"crop": "1:1"})
        window.changes.apply_crop()
        self.assertEqual(window.changes.crop, "")
        window.play.width = window.play.dwidth = 1920
        window.play.height = window.play.dheight = 1080
        window.play.rotation = 0
        self.shape.on_video_size(1920, 1080)
        self.assertEqual(window.changes.crop, "1:1")
        window.play.set_option.assert_any_call("video-crop", "1080x1080+420+0")

    def test_crop_and_clear_publish_visible_shape(self):
        play = self.window.play
        play.dwidth, play.dheight, play.rotation = 1920, 1080, 0
        self.shape.on_video_size(1920, 1080)
        self.window.changes.set_crop("1:1")
        self.assertEqual(self.shape.wanted.get_state().unpack(), 1)
        self.shape.hide_rounding(960, 540)
        play.set_option_later.assert_not_called()
        play.rotation = 90
        self.shape.on_video_size(1920, 1080)
        self.window.changes.set_crop("4:3")
        self.assertEqual(self.shape.wanted.get_state().unpack(), 3 / 4)
        self.window.changes.reset()
        self.assertEqual(self.shape.wanted.get_state().unpack(), 9 / 16)
        self.shape.reset_video()
        self.assertEqual(self.shape.wanted.get_state().unpack(), 0)

    def test_saved_ratio_and_rotation(self):
        window = self.window
        window.play.preview_options.update({
            "video-rotate": "270",
            "video-aspect-override": "16:9",
        })
        window.play.get_number.return_value = window.tracks.subtitle_height = 0
        self.assertEqual(
            window.changes.saved, {"video-rotate": 270, "video-aspect-override": 16 / 9}
        )
        window.play.rotate.side_effect = lambda degrees: MpvPlayer.rotate(
            window.play, degrees
        )
        window.changes.rotate(90)
        window.play.set_option.assert_any_call("video-rotate", 0)

    def test_bad_saved_options(self):
        window = self.window
        for flips in ([True], [False, 1], "xx", None, {}, 2):
            window.changes.apply({
                "height": "50",
                "video-rotate": "45",
                "crop": "invalid",
                "flips": flips,
                "gamma": float("nan"),
                "video-zoom": "0.5",
                "audio-delay": "nonnumeric",
            })
            window.changes.apply_crop()
            self.assertEqual(window.changes.flips, (False, False))
            self.assertEqual(window.changes.crop, "")
            window.tracks.set_subtitle_height.assert_called_with(0)
            options = dict(c.args for c in window.play.set_option.call_args_list)
            self.assertEqual(options["video-zoom"], 0.5)
            for name in ("gamma", "video-rotate", "audio-delay"):
                self.assertEqual(options[name], 0)
        window.tracks.subtitle_height = 0
        window.play.get_number.return_value = 0
        self.assertEqual(window.changes.saved, {})
        self.assertEqual(
            window.play.get_number.call_args_list,
            [call(name) for name in LIMITS if name not in window.play.preview_options],
        )

    def test_minimum(self):
        self.assertEqual(fit_size(10, 500000, SCREEN, (360, 240)), (1920, 240))

    def test_tiny_screen(self):
        width, height = initial_size((1920, 1080), (400, 200), 2)
        self.assertTrue(1 < width <= 400 and 1 < height <= 200)

    def test_pip_leave_fullscreen(self):
        window = self.window
        window.pip.active = True
        window.props.fullscreened = True
        window.pip.leave()
        bioscope.state_settings.set_int.assert_not_called()
        window.props.fullscreened = False
        self.shape.windowed_size = (480, 270)
        self.shape.restore_windowed_size()
        window.set_default_size.assert_not_called()

    def test_pip_enter_while_leaving(self):
        window = self.window
        window.pip.active = True
        window.pip._size = (960, 540)
        window.set_default_size.side_effect = lambda *size: (
            window.get_default_size.configure_mock(return_value=size)
        )
        window.pip.leave()
        window.pip.enter()
        self.assertEqual(window.pip._size, (960, 540))
        self.assertTrue(window.pip.active)
        # Closed for a moment
        window.pip._reopens = True
        window.pip.leave()
        window.pip.enter()
        self.assertFalse(window.pip.active)

    def test_pending_crop(self):
        window = self.window
        window.play.get_number.return_value = window.tracks.subtitle_height = 0
        window.changes.apply({"crop": "1:1"})
        self.assertEqual(window.changes.saved, {"crop": "1:1"})
        window.changes.set_crop("4:3")
        self.assertEqual(window.changes.crop, "")
        self.assertEqual(window.changes.saved, {"crop": "4:3"})
        self.shape.source_size = (1920, 1080, 1.0)
        window.changes.apply_crop()
        self.assertEqual(window.changes.crop, "4:3")

    def test_flip_path_with_colon(self):
        with (
            TemporaryDirectory(prefix="state:") as directory,
            patch.object(bioscope, "state_path", Path(directory), create=True),
        ):
            self.window.changes.set_flips(True, False)
            self.window.play.set_option.assert_called_with(
                "glsl-shaders", str(Path(directory, "flip-10.glsl")).replace(":", r"\:")
            )

    def test_flip_unwritable(self):
        with patch.object(bioscope, "state_path", Path("/dev/null/state"), create=True):
            self.window.changes.set_flips(True, False)
        self.window.play.set_option.assert_called_with("glsl-shaders", "")
        self.assertEqual(self.window.changes.flips, (False, False))

    def test_flip_write_failure(self):
        with (
            TemporaryDirectory() as directory,
            patch.object(bioscope, "state_path", Path(directory), create=True),
        ):
            changes = self.window.changes
            changes.set_flips(True, False)
            shader = Path(directory, "flip-10.glsl")
            self.assertIn("vec2(1.0 - HOOKED_pos.x, HOOKED_pos.y)", shader.read_text())
            self.window.play.set_option.assert_called_with("glsl-shaders", str(shader))
            with patch.object(
                GLib, "file_set_contents_full", side_effect=GLib.Error("Disk full")
            ):
                changes.set_flips(False, True)
            self.assertEqual(changes.flips, (False, False))
            self.window.play.set_option.assert_called_with("glsl-shaders", "")

    def test_nearly_covers_rounding(self):
        self.shape.hide_rounding(961, 540)
        self.window.play.set_option_later.assert_called_once_with("panscan", "1")
