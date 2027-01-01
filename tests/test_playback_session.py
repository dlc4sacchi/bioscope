# SPDX-License-Identifier: GPL-3.0-or-later
"""Playback transitions without a GTK window or decoder."""

import logging
import unittest
from unittest.mock import Mock, patch

import gi

gi.require_version("Adw", "1")
gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
from gi.repository import Gio

import bioscope

bioscope.logger = logging.getLogger("test")
bioscope.state_settings = Mock()

from bioscope.play import MediaInfo, PlayState
from bioscope.play_queue import PlayQueue
from bioscope.playback_state import PlaybackState
from bioscope.utils import get_file_hash_identifier
from bioscope.widgets import playback_session as playback

SECOND = 1_000_000_000


class SessionTest(unittest.TestCase):
    def setUp(self):
        self.player = Mock(pending_seek=None)
        self.state = PlaybackState()
        self.controls = Mock(queue=PlayQueue(), repeat_current=False, next_entry=None)
        self.seeking = Mock(held=False)
        self.prompt = Mock(shown=False)
        self.view = Mock()
        self.session = playback.PlaybackSession(
            player=self.player,
            state=self.state,
            controls=self.controls,
            seeking=self.seeking,
            prompt=self.prompt,
            view=self.view,
        )
        self.addCleanup(self.session.teardown)
        self.callbacks = dict(call.args for call in self.player.connect.call_args_list)
        self.files = [Gio.File.new_for_path(f"/video-{i}.mp4") for i in range(2)]
        self.queue = self.controls.queue
        self.queue.replace(self.files)
        self.info = MediaInfo(self.files[0].get_uri(), "Episode", 180 * SECOND)
        self.history = self.enterContext(patch.object(playback, "remember_video"))
        self.saved = self.enterContext(
            patch.object(playback, "saved_positions", return_value={})
        )
        bioscope.state_settings.get_string.return_value = "ask"

    def emit(self, signal, *args):
        self.callbacks[signal](self.player, *args)

    def test_metadata_from_previous_file_is_ignored(self):
        self.session.play_current()
        self.queue.select(self.queue.entries[1])
        self.session.play_current()
        self.emit("media-info-updated", self.info)
        self.assertIsNone(self.state.media_info)
        self.history.assert_not_called()
        self.player.play.assert_not_called()

    def test_paused_load_stays_paused_after_metadata(self):
        self.session.play_current(autoplay=False)
        self.emit("media-info-updated", self.info)
        self.history.assert_called_once_with(self.files[0])
        self.player.play.assert_not_called()
        self.view.show_metadata.assert_called_once_with(
            self.queue.current, self.state.media_info
        )

    def test_resume_waits_for_choice_and_recovers_from_failed_seek(self):
        self.saved.return_value = {get_file_hash_identifier(self.info.uri): 65 * SECOND}
        self.session.play_current()
        self.player.pending_seek = 9
        self.emit("media-info-updated", self.info)
        self.player.seek.assert_called_once_with(65 * SECOND)
        self.prompt.show.assert_called_once()
        self.assertTrue(self.session.restoring)
        self.player.play.assert_not_called()
        self.prompt.shown = True
        self.emit("seek-failed", 9)
        self.assertFalse(self.session.restoring)
        self.assertEqual(self.state.position, 0)
        self.player.play.assert_called_once()

    def test_finished_video_restarts_without_prompt(self):
        self.saved.return_value = {
            get_file_hash_identifier(self.info.uri): 178 * SECOND
        }
        self.session.play_current()
        self.emit("media-info-updated", self.info)
        self.player.seek.assert_not_called()
        self.prompt.show.assert_not_called()
        self.player.play.assert_called_once()

    def test_repeat_seeks_back_and_automatic_advance_does_not_prompt(self):
        self.session.play_current()
        self.controls.repeat_current = True
        self.emit("end-of-stream")
        self.seeking.seek.assert_called_once_with(0)
        self.player.play.assert_called_once()
        self.controls.repeat_current = False
        self.controls.next_entry = self.queue.entries[1]
        self.emit("end-of-stream")
        self.controls.play_next.assert_called_once_with(automatic=True)

    def test_failure_skips_to_next_and_stops_if_none_are_playable(self):
        self.session.play_current()
        first, second = self.queue.entries
        self.controls.next_entry = second
        with self.assertLogs("test"):
            self.emit("load-failed")
            self.view.skipped.assert_called_once_with(first, None)
            self.assertIs(self.session.entry, second)
            self.controls.next_entry = None
            self.emit("missing-codec", "vp9", True)
        self.assertIsNone(self.session.entry)
        self.assertEqual(self.state.state, PlayState.STOPPED)
        self.view.missing_codec.assert_called_once_with(second, "VP9")
