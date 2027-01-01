# SPDX-License-Identifier: GPL-3.0-or-later
"""Folder and web queue expansion without a display or network."""

import json
import logging
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib

import bioscope

bioscope.logger = logging.getLogger("test")
bioscope.state_settings = Mock()

from bioscope import web_playlist
from bioscope.play_queue import PlayQueue, QueueEntry
from bioscope.widgets.file_opener import FileOpener
from bioscope.widgets.queue_controls import QueueControls


class Expansion(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.window = Mock()
        self.queue = self.window.queue = PlayQueue()
        self.window.closed = False
        self.opener = self.window.opener = FileOpener(self.window)
        self.controls = self.window.queue_controls = QueueControls(self.window)
        self.addCleanup(self.controls.cancel_expansion)
        bioscope.state_settings.get_boolean.return_value = True
        self.enterContext(patch("builtins._", str, create=True))

    def open(self, uri):
        self.queue.replace([Gio.File.new_for_uri(uri)])
        self.window.session.entry = self.queue.current
        return self.queue.current

    def test_subtitles_do_not_cancel_a_queue_addition(self):
        self.open("file:///playing.mp4")
        video = Gio.File.new_for_path("/next.mp4")
        subtitle = Gio.File.new_for_path("/playing.srt")
        with patch("bioscope.util.background.in_background") as background:
            self.opener.dropped(None, [video], "queue")
            self.opener.dropped(None, [subtitle], "subtitles")
            for request in background.call_args_list:
                work, done, _ = request.args
                done(work())
        self.window.tracks.add_subtitle_files.assert_called_once_with([subtitle])
        self.assertEqual(
            [entry.name for entry in self.queue.entries], ["playing.mp4", "next.mp4"]
        )

    def test_queue_drops_are_applied_in_submission_order(self):
        self.open("file:///playing.mp4")
        with patch("bioscope.util.background.in_background") as background:
            for name in ("first", "second", "third"):
                self.opener.dropped(
                    None, [Gio.File.new_for_path(f"/{name}.mp4")], "queue"
                )
            for index in range(3):
                self.assertEqual(background.call_count, index + 1)
                work, done, _ = background.call_args_list[index].args
                done(work())
        self.assertEqual(
            [entry.name for entry in self.queue.entries],
            ["playing.mp4", "first.mp4", "second.mp4", "third.mp4"],
        )

    def test_addition_waits_for_a_pending_open(self):
        self.open("file:///old.mp4")
        video = Gio.File.new_for_path("/new.mp4")
        extra = Gio.File.new_for_path("/extra.mp4")
        bioscope.state_settings.get_boolean.return_value = False
        with patch("bioscope.util.background.in_background") as background:
            self.opener.open([video])
            self.opener.dropped(None, [extra], "queue")
            self.assertEqual(background.call_count, 1)
            for index in range(2):
                work, done, _ = background.call_args_list[index].args
                done(work())
        self.assertEqual(
            [entry.name for entry in self.queue.entries], ["new.mp4", "extra.mp4"]
        )

    def test_failed_addition_does_not_block_the_next(self):
        self.open("file:///playing.mp4")
        with patch("bioscope.util.background.in_background") as background:
            for name in ("bad", "ok"):
                self.opener.open([Gio.File.new_for_path(f"/{name}.mp4")], zone="queue")
            background.call_args_list[0].args[2]()
            work, done, _ = background.call_args_list[1].args
            done(work())
        self.assertEqual(
            [entry.name for entry in self.queue.entries], ["playing.mp4", "ok.mp4"]
        )

    def test_clear_discards_running_and_waiting_additions(self):
        self.open("file:///playing.mp4")
        with patch("bioscope.util.background.in_background") as background:
            for name in ("first", "second"):
                self.opener.open([Gio.File.new_for_path(f"/{name}.mp4")], zone="queue")
            self.controls.clear_queue()
            for request in background.call_args_list:
                work, done, _ = request.args
                done(work())
        self.assertEqual(len(self.queue), 0)

    def test_siblings_in_order(self):
        for name in ("E10.mp4", "E1.mp4", "E2.mp4", ".hidden.mp4", "audio.wav"):
            (self.folder / name).touch()
        (self.folder / "link.mp4").symlink_to("missing")
        (self.folder / "nested").mkdir()
        (self.folder / "nested/child.mp4").touch()
        previous = self.open((self.folder / "E1.mp4").as_uri())
        opened = self.open((self.folder / "E2.mp4").as_uri())
        with (
            patch("bioscope.util.background.in_background") as background,
            patch("bioscope.utils.MAX_FOLDER_VIDEOS", 1),
        ):
            self.controls.queue_folder()
            self.assertEqual(self.queue.entries, [opened])
            scan, done, _failed = background.call_args.args
            done(scan())
        self.assertIs(self.queue.current, opened)
        self.assertEqual(self.queue.neighbour(-1).name, "E1.mp4")
        self.assertEqual(self.queue.neighbour(1).name, "E10.mp4")
        self.assertEqual(len(self.queue), 3)
        self.window.session.play_current.assert_not_called()
        self.queue.undo()
        self.assertIs(self.queue.current, previous)

    def test_late_results_after_edit(self):
        opened = self.open((self.folder / "E2.mp4").as_uri())
        other = Gio.File.new_for_path("/tmp/other.mp4")
        with patch("bioscope.util.background.in_background") as background:
            self.controls.queue_folder()
            done = background.call_args.args[1]
            self.queue.append([other])
            self.queue.remove(1)
            done(([opened, QueueEntry(other)], 0))
        self.assertEqual(self.queue.entries, [opened])

    def test_folder_exclusions(self):
        with patch("bioscope.util.background.in_background") as background:
            self.open("https://example.invalid/video")
            self.controls.queue_folder()
            self.open("file:///tmp/one.mp4")
            bioscope.state_settings.get_boolean.return_value = False
            self.controls.queue_folder()
            bioscope.state_settings.get_boolean.return_value = True
            self.queue.append([Gio.File.new_for_path("/tmp/two.mp4")])
            self.controls.queue_folder()
            background.assert_not_called()

    def fake_extractor(self, entries):
        script = self.folder / "yt-dlp"
        script.write_text(
            "#!/bin/sh\n"
            'case "$*" in *--flat-playlist*--playlist-end\\ 500*-J*) ;; *) exit 2 ;; esac\n'
            "cat <<'EOF'\n" + json.dumps({"entries": entries}) + "\nEOF\n"
        )
        script.chmod(0o700)
        self.enterContext(patch.dict(os.environ, {"PATH": f"{self.folder}:/usr/bin"}))

    def test_playlist_async_with_selected_video(self):
        self.fake_extractor([
            None,
            {"title": "First", "url": "https://example.invalid/watch?v=first"},
            {
                "title": "Private",
                "availability": "private",
                "url": "https://example.invalid/private",
            },
            {"title": "Invalid", "url": "file:///tmp/track.mp4"},
            {"title": "[Deleted video]", "url": "https://example.invalid/gone"},
            {
                "title": "Last",
                "id": "last",
                "url": "https://example.invalid/watch?v=last",
            },
        ])
        first = self.open("https://example.invalid/watch?v=last&list=id")
        loop = GLib.MainLoop()
        self.window.session.playlist_ready.side_effect = lambda *_, **_kw: loop.quit()
        self.window.session.load_failed.side_effect = lambda *_: loop.quit()
        self.assertTrue(self.controls.open_playlist(first))
        self.assertIs(self.queue.current, first)
        timeout = GLib.timeout_add_seconds(4, loop.quit)
        loop.run()
        GLib.source_remove(timeout)
        self.window.session.load_failed.assert_not_called()
        self.window.session.playlist_ready.assert_called_once_with()
        self.assertEqual([e.title for e in self.queue.entries], ["First", "Last"])
        self.assertEqual(self.queue.index, 1)
        self.assertEqual(
            self.queue.current.playback_uri, "https://example.invalid/watch?v=last"
        )
        self.assertFalse(self.controls.open_playlist(self.queue.current))

    def test_playlist_without_output(self):
        process = Mock()
        process.communicate.return_value = (False, None, None)
        self.assertEqual(
            web_playlist.read_playlist(process, "https://example.invalid"), ([], 0)
        )

    def test_playlist_limit_and_first(self):
        self.fake_extractor([
            {"url": f"https://example.invalid/{i}"} for i in range(510)
        ])
        uri = "https://example.invalid/playlist?list=id"
        entries, start = web_playlist.read_playlist(
            web_playlist.start_playlist(uri), uri
        )
        self.assertEqual((len(entries), start), (500, 0))

    def test_cancelled_playlist_cannot_replace_new_selection(self):
        self.fake_extractor([{"url": "https://example.invalid/first"}])
        entry = self.open("https://example.invalid/playlist?list=id")
        with patch("bioscope.util.background.in_background") as background:
            self.assertTrue(self.controls.open_playlist(entry))
            scan, done, _failed = background.call_args.args
            result = scan()
            self.controls.cancel_expansion()
            newer = self.open("file:///tmp/new.mp4")
            done(result)
        self.assertEqual(self.queue.entries, [newer])
        self.window.session.playlist_ready.assert_not_called()
        self.assertFalse(self.controls._timeout.added)

    def test_direct_video_never_starts_extractor(self):
        with patch.object(web_playlist, "start_playlist") as start:
            for uri in (
                "https://example.invalid/watch?v=one",
                "https://example.invalid/movie.mp4",
                "https://[bad/playlist",
            ):
                self.assertFalse(self.controls.open_playlist(self.open(uri)))
            start.assert_not_called()
