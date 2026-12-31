# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless GLib integration tests against the Meson-built player core."""

import logging
import os
import subprocess
import tempfile
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import Mock, patch

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Gsk", "4.0")
gi.require_version("Graphene", "1.0")
from gi.repository import GLib

import bioscope

bioscope.logger = logging.getLogger("test")

from bioscope.core import Event, EventKind
from bioscope.play import SECOND, MediaInfo, MpvPlayer
from bioscope.utils import expand_folders, get_title, media_uri
from bioscope.video_output import FramePlayer


class MediaInput(unittest.TestCase):
    def test_allowed_media(self):
        for scheme in ("http", "https", "rtsp", "rtsps", "rtmp", "rtmps"):
            uri = f"{scheme}://example.invalid/video"
            self.assertEqual(media_uri(uri), uri)
        self.assertEqual(media_uri("FILE:///tmp/a%20b.m3u"), "file:///tmp/a%20b.m3u")
        mounted = Mock()
        mounted.get_path.return_value = "/run/user/mounted/a b"
        with patch("bioscope.utils.Gio.File.new_for_uri", return_value=mounted):
            self.assertEqual(
                media_uri("smb://server/video"), "file:///run/user/mounted/a%20b"
            )

    def test_bad_address_and_non_native_folder(self):
        uri = "http://[bad/video.mp4"
        self.assertIsNone(media_uri(uri))
        self.assertEqual(get_title(MediaInfo(uri, "Movie", None)), "Movie")
        remote = Mock()
        remote.is_native.return_value = False
        self.assertEqual(expand_folders([remote]), ([remote], False))
        remote.query_file_type.assert_not_called()


@unittest.skipUnless(
    os.environ.get("BIOSCOPE_PLAYER_CORE"), "Set BIOSCOPE_PLAYER_CORE to the test build"
)
class PlayerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.video = Path(directory.name, "sample.mp4")

    def make_video(self, source="testsrc2=size=160x90:rate=24:duration=2"):
        metadata = self.video.with_suffix(".txt")
        metadata.write_text(
            ";FFMETADATA1\ntitle=Sample\n[CHAPTER]\nTIMEBASE=1/1000\n"
            "START=0\nEND=2000\ntitle=First\n"
        )
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                source,
                "-i",
                str(metadata),
                "-map_metadata",
                "1",
                "-threads",
                "2",
                "-c:v",
                "mpeg4",
                "-y",
                str(self.video),
            ],
            check=True,
        )

    def player(self, cls):
        player = cls()
        self.addCleanup(player.teardown)
        for option in ("ao", "vo"):
            player.set_option(option, "null")
        player._render_ready = True
        return player

    def wait(self, ready):
        deadline = time.monotonic() + 2
        context = GLib.MainContext.default()
        while not ready():
            self.assertLess(time.monotonic(), deadline)
            context.iteration(False)
            time.sleep(0.001)

    def test_reject_unsupported_sources_before_loading(self):
        player = self.player(MpvPlayer)
        preview = self.player(FramePlayer)
        failed = Mock()
        player.connect("error", failed)
        sources = (
            "file:rel",
            "av://lavfi:test",
            "edl://test",
            "memory://#EXTM3U",
            "http://[bad/video.mp4",
        )
        with (
            patch.object(player._core, "call") as call,
            patch.object(preview._core, "call") as preview_call,
        ):
            for uri in sources:
                player.props.uri = uri
                preview.load(uri)
            self.assertEqual(failed.call_count, len(sources))
            call.assert_not_called()
            preview_call.assert_not_called()

    def test_local_playlist(self):
        self.make_video()
        playlist = self.video.with_suffix(".m3u")
        playlist.write_text("#EXTM3U\nsample.mp4\n")
        player = self.player(MpvPlayer)
        player.pause()
        player.props.uri = playlist.as_uri()
        self.wait(lambda: player.width and player._media_info)
        self.assertEqual(player.width, 160)
        self.assertEqual(player.get_number("network-timeout"), 20)

    def test_local_subtitles_and_invalid_file_bytes(self):
        player = self.player(MpvPlayer)
        with patch.object(player, "command", return_value=True) as command:
            for path in (
                "relative.srt",
                "memory://test",
                "https://example.invalid/a.srt",
                "/tmp/bad\0.srt",
            ):
                self.assertFalse(player.add_subtitles(path))
            command.assert_not_called()
            self.assertTrue(player.add_subtitles("/tmp/local.srt"))
            command.assert_called_once_with("sub-add", "/tmp/local.srt", "select")
        self.assertFalse(player.add_subtitles("/tmp/\udcff.srt"))
        self.assertFalse(player.screenshot_to_file("/tmp/\udcff.png"))
        with self.assertLogs("test"):
            self.assertFalse(player.set_option("glsl-shaders", "/tmp/\udcff"))

    def test_two_subtitles_and_external_audio(self):
        self.make_video("color=size=320x180:rate=24:duration=2")
        player = self.player(MpvPlayer)
        player.pause()
        player.props.uri = self.video.as_uri()
        self.wait(lambda: player.width and player._media_info)
        for name in ("one", "two"):
            path = self.video.with_name(name + ".srt")
            path.write_text(f"1\n00:00:00,000 --> 00:00:01,000\n{name}\n")
            self.assertTrue(player.add_subtitles(str(path)))
        player.select_subtitles(0)
        player.select_second_subtitles(1)
        self.assertEqual(player.get_option("secondary-sid"), "2")
        with patch.object(player._core, "call", side_effect=AssertionError):
            self.assertEqual(player.second_subtitles, 1)
        player.seek(SECOND // 2)
        self.wait(lambda: player.pending_seek is None)
        plain, captioned = (
            self.video.with_suffix(".png"),
            self.video.with_name("captions.png"),
        )
        self.assertTrue(player.screenshot_to_file(str(plain)))
        self.assertTrue(player.screenshot_to_file(str(captioned), subtitles=True))
        self.assertNotEqual(plain.read_bytes(), captioned.read_bytes())
        player.select_subtitles(1)
        self.assertEqual(player.second_subtitles, -1)
        self.assertEqual(player.get_option("secondary-sid"), "no")
        self.assertEqual(player.get_option("sid"), "2")
        player.select_second_subtitles(1)
        self.assertEqual(player.second_subtitles, -1)
        player.select_second_subtitles(0)
        self.assertEqual(player.second_subtitles, 0)
        player.select_second_subtitles(-1)
        self.assertEqual(player.get_option("secondary-sid"), "no")
        player.select_second_subtitles(0)
        audio = self.video.with_name("different.wav")
        with wave.open(str(audio), "wb") as stream:
            stream.setparams((1, 2, 8000, 0, "NONE", ""))
            stream.writeframes(bytes(32000))
        self.assertTrue(player.add_audio(str(audio)))
        self.assertEqual(player.get_option("aid"), "1")
        self.assertEqual(len(player.get_tracks()[0]), 1)
        player.props.uri = self.video.as_uri()
        self.wait(lambda: player.width and player._media_info)
        self.assertEqual(player.second_subtitles, -1)
        self.assertEqual(player.get_option("secondary-sid"), "no")

    def test_screenshot_mode_and_audio_paths(self):
        player = self.player(MpvPlayer)
        with patch.object(player, "command", return_value=True) as command:
            for path in (
                "relative.wav",
                "https://example.invalid/audio",
                "memory://test",
                "/tmp/bad\0.wav",
            ):
                self.assertFalse(player.add_audio(path))
            command.assert_not_called()
            for enabled, mode in ((False, "video"), (True, "subtitles")):
                player.screenshot_to_file("/tmp/test.png", subtitles=enabled)
                command.assert_called_with("screenshot-to-file", "/tmp/test.png", mode)

    def test_last_position_before_end(self):
        self.make_video("color=size=16x16:rate=24:duration=1200")
        player = self.player(MpvPlayer)
        positions, ended = [], []
        player.connect("position-updated", lambda _, pos: positions.append(pos))
        player.connect("end-of-stream", lambda _: ended.append(positions[-1]))
        player.pause()
        player.props.uri = self.video.as_uri()
        self.wait(lambda: player.width and player._media_info)
        player.seek(1200 * SECOND - SECOND // 5)
        player.play()
        self.wait(lambda: ended)
        self.assertAlmostEqual(ended[0] / SECOND, 1200 - 1 / 24, places=5)

    def test_nonfinite_volume_is_ignored(self):
        player = self.player(MpvPlayer)
        changes = []
        player.connect("volume-changed", lambda _, level: changes.append(level))
        for value in (float("nan"), float("inf"), -float("inf")):
            player.set_volume(value)
            self.assertLess(player._core.call("set_volume", value), 0)
        self.assertFalse(changes)

    def test_sidecar_tracks_and_missing_audio_selection(self):
        self.make_video()
        subs = self.video.parent / "Subtitles"
        subs.mkdir()
        (subs / "sample English.srt").write_text(
            "1\n00:00:00,000 --> 00:00:01,000\nHello\n"
        )
        subprocess.run(
            [
                "ffmpeg",
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc=duration=2",
                "-threads",
                "1",
                str(self.video.parent / "sample English.wav"),
            ],
            check=True,
        )
        player = self.player(MpvPlayer)
        player.pause()
        player.props.uri = self.video.as_uri()
        self.wait(lambda: player.width)
        audio, subtitles = player.get_tracks()
        self.assertEqual((len(audio), len(subtitles)), (1, 1))
        player.select_audio(99)
        self.assertEqual(player.get_option("aid"), "no")

    def test_seek_and_replacement(self):
        self.make_video()
        player = self.player(MpvPlayer)
        loaded, done, positions = [], [], []
        player.connect("media-info-updated", lambda _, info: loaded.append(info))
        player.connect(
            "seek-done", lambda _, request, target: done.append((request, target))
        )
        player.connect("position-updated", lambda _, pos: positions.append(pos))
        player.pause()
        player.props.uri = self.video.as_uri()
        self.wait(lambda: loaded and player.width)
        self.assertEqual(loaded[0].title, "Sample")
        self.assertEqual(loaded[0].length, 2 * SECOND)
        self.assertEqual(loaded[0].chapters[0].title, "First")
        self.assertEqual((player.dwidth, player.dheight), (160, 90))
        player.scrub(SECOND)
        request = player._scrub_request
        player.scrub(SECOND // 2)
        player._handle(Event(EventKind.RESTARTED, 0))
        self.assertEqual(player._scrub_request, request)
        self.wait(lambda: player._scrub_request is None)
        player.seek(SECOND)
        first = player.pending_seek
        self.assertIsNotNone(first)
        player.seek(SECOND)
        replacement = player.pending_seek
        self.assertNotEqual(first, replacement)
        self.assertFalse(done)
        self.wait(lambda: done)
        self.assertIsNone(player.pending_seek)
        player.seek(SECOND // 2)
        player.props.uri = self.video.as_uri()
        self.wait(lambda: len(loaded) == 2 and player.width)
        self.assertEqual(done, [(replacement, SECOND)])
        self.assertIsNone(player.pending_seek)
        positions.clear()
        player.play()
        self.wait(lambda: positions)
        player.teardown()
        with self.assertRaises(RuntimeError):
            player._core.call("event_fd")

    def test_playlist_redirects(self):
        self.make_video()
        player = self.player(MpvPlayer)
        loaded, failed = [], []
        player.connect("media-info-updated", lambda _, info: loaded.append(info))
        player.connect("load-failed", lambda *_: failed.append(True))
        playlist = self.video.with_suffix(".m3u")
        playlist.write_text("#EXTM3U\n")
        player.props.uri = playlist.as_uri()
        self.wait(lambda: failed)
        playlist.write_text(f"#EXTM3U\nmissing.mp4\n{self.video.name}\n")
        player.props.uri = playlist.as_uri()
        self.wait(lambda: loaded)
        self.assertEqual(failed, [True])

    def test_preview_retries_same_path_and_waits_for_load(self):
        player = self.player(FramePlayer)
        self.video.write_bytes(b"broken")
        player.load(self.video.as_uri())
        player.scrub(SECOND)
        self.assertIsNone(player._scrub_request)
        self.wait(lambda: not player._loading)
        self.assertFalse(player._uri)
        self.make_video()
        player.load(self.video.as_uri())
        player.scrub(SECOND)
        self.assertIsNone(player._scrub_request)
        self.wait(lambda: player._uri and player._scrub_request is None)
        self.assertIsNone(player._scrub_target)

    def test_teardown_disconnects_render_callbacks(self):
        area = Mock()
        area.connect.side_effect = range(1, 6)
        player = self.player(FramePlayer)
        player.attach_gl_area(area)
        player.teardown()
        self.assertEqual(
            [args[0][0] for args in area.disconnect.call_args_list], [1, 2, 3, 4, 5]
        )

    def test_bad_optional_property_keeps_playback_alive(self):
        self.make_video()
        player = self.player(MpvPlayer)
        errors = []
        player.connect("error", lambda _, message: errors.append(message))
        player.props.uri = self.video.as_uri()
        self.wait(lambda: player._media_info)
        player.set_option_later("panscan", "invalid")
        player.seek(SECOND)
        self.wait(lambda: player.pending_seek is None)
        self.assertFalse(errors)

    def test_unrealize_requires_original_context_and_keeps_video_disabled(self):
        player = self.player(FramePlayer)
        player.set_option("vid", "no")
        area = Mock()
        area.get_error.return_value = None
        area.get_width.return_value = area.get_height.return_value = 100
        area.get_scale_factor.return_value = 1
        player._render_context = area.get_context.return_value
        with patch("bioscope.video_output.Gdk") as gdk:
            with self.assertLogs("test", level="ERROR"):
                player._on_unrealize(area)
            self.assertIsNotNone(player._render_context)
            gdk.GLContext.get_current.return_value = player._render_context
            with patch.object(player._core, "call", return_value=0) as call:
                player._on_realize(area)
            call.assert_any_call("destroy_renderer")
            call.assert_called_with("set_option", b"vid", b"no")


class SeekControlsTest(unittest.TestCase):
    def test_reset_cancels_drag_and_pending_release(self):
        with patch.object(bioscope, "state_settings", Mock(), create=True):
            from bioscope.widgets import seek_controls

        window = Mock()
        window.playback_state.get_duration.return_value = 10 * SECOND
        with patch.object(seek_controls, "SeekPreview"):
            controls = seek_controls.SeekControls(window)
        controls.held = True
        controls._aim(SECOND)
        controls._seek_exactly_after(1)
        controls._release_source.add_idle(controls.let_go)
        controls.reset()
        self.assertFalse(controls._release_source.added)
        self.assertFalse(controls._exact_source.added)
        self.assertFalse(controls.held)
        window.play.hold.assert_called_once_with(False)
        controls.held = True
        controls.reset()
        self.assertTrue(controls._on_change_value(None, None, 100))
        controls.let_go()
        window.play.seek.assert_not_called()
        window.play.scrub.assert_not_called()
        controls.teardown()
