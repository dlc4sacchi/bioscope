# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Playback transitions for one window, from loading through replay or failure."""

from dataclasses import replace
from typing import TYPE_CHECKING

from gi.repository import GLib

from bioscope import logger, state_settings
from bioscope.play import MediaInfo, MpvPlayer, PlayState
from bioscope.play_queue import QueueEntry
from bioscope.playback_state import PlaybackState
from bioscope.util.connection import Connection
from bioscope.utils import get_file_hash_identifier, get_title

from .recent_videos import remember_video, saved_positions

if TYPE_CHECKING:
    from .playback_view import PlaybackView
    from .queue_controls import QueueControls
    from .resume_prompt import ResumePrompt
    from .seek_controls import SeekControls

SECOND_IN_NS = 1_000_000_000
MINUTE_IN_NS = 60 * SECOND_IN_NS
END_MARGIN = 5 * SECOND_IN_NS


class PlaybackSession:
    """Own the loaded entry and transient intent while mpv reports asynchronous events."""

    def __init__(
        self,
        *,
        player: MpvPlayer,
        state: PlaybackState,
        controls: "QueueControls",
        seeking: "SeekControls",
        prompt: "ResumePrompt",
        view: "PlaybackView",
    ) -> None:
        self._player = player
        self._state = state
        self._controls = controls
        self._queue = controls.queue
        self._seeking = seeking
        self._prompt = prompt
        self._view = view
        self.entry: QueueEntry | None = None
        self.at_end = False
        self._autoplay = True
        self._may_ask = True
        self._restore_seek: int | None = None
        self._resume_after_drag = False
        self._connections = [
            Connection("duration-changed", self._on_duration_changed, self._player),
            Connection("position-updated", self._on_position_updated, self._player),
            Connection("state-changed", self._on_playback_state_changed, self._player),
            Connection("seek-failed", self._on_seek_failed, self._player),
            Connection("seek-done", self._on_seek_done, self._player),
            Connection("media-info-updated", self._on_media_info_updated, self._player),
            Connection("end-of-stream", self._on_end_of_stream, self._player),
            Connection("missing-codec", self._on_missing_codec, self._player),
            Connection("load-failed", self.load_failed, self._player),
            Connection("error", self._on_error, self._player),
        ]

    def teardown(self) -> None:
        for connection in self._connections:
            connection.disconnect()
        self.entry = None
        self._restore_seek = None

    @property
    def restoring(self) -> bool:
        # A scrub or another exact seek can replace this request without a completion signal.
        return (
            self._restore_seek is not None
            and self._restore_seek == self._player.pending_seek
        )

    def playlist_ready(self) -> None:
        """Continue a resolved playlist with the original playback intent."""
        self.play_current(self._autoplay, ask=self._may_ask)

    def play_current(self, autoplay: bool = True, *, ask: bool = True) -> None:
        """Load the current queue entry."""
        entry = self._queue.current
        if entry is None:
            self.show_start_page()
            return
        if not self._view.save_position():
            return

        gfile = entry.gfile
        self._reset_video()
        self._autoplay = autoplay
        self._may_ask = ask
        self.entry = entry

        uri = entry.playback_uri
        logger.debug("Opening video")

        self._view.show_video(entry)
        web = not gfile.is_native()
        if web and self._controls.open_playlist(entry):
            self._stop_player()
            self._view.enable_controls(False)
            return

        self._view.prepare(uri, web=web)
        self._player.set_option("aid", "auto")
        self._player.set_option("sid", "auto")

        self._player.uri = uri
        # mpv can report a synchronous load failure and switch to another file.
        if self.entry is entry:
            self._player.pause()
            self._view.enable_controls(True)

    def show_start_page(self) -> None:
        """Stop and go back to the page for opening videos."""
        self._view.save_position()
        self._stop_video()

    def _reset_video(self) -> None:
        self._controls.cancel_expansion()
        self.at_end = self._resume_after_drag = False
        self._restore_seek = None
        self._state.media_info = None
        self._state.position = 0
        self._view.reset_video_controls()

    def _stop_video(self) -> None:
        self._view.on_stop()
        self.pause()
        self._reset_video()
        self._stop_player()
        self.entry = None
        self._view.hide_video()

    def _stop_player(self) -> None:
        self._player.command("stop")
        self._player.uri = ""
        self._state.state = PlayState.STOPPED

    def toggle_play_pause(self) -> None:
        """Toggle between play and pause states."""
        if self._state.is_playing():
            self.pause()
        else:
            self.unpause()

    def unpause(self) -> None:
        """Start playing the current video."""
        self._autoplay = True
        self._prompt.hide()
        if self.at_end:
            self.at_end = False
            self._seeking.seek(0)
        self._player.play()
        self._view.on_play()
        logger.debug("Video unpaused")

    def pause(self) -> None:
        """Pause the currently playing video."""
        self._resume_after_drag = self._autoplay = False
        self._player.pause()
        logger.debug("Video paused")

    def _restore_saved_position(self) -> None:
        position = 0
        if (resume := state_settings.get_string("resume")) != "never":
            uri = self._player.uri
            position = saved_positions().get(get_file_hash_identifier(uri)) or 0

        # A finished video starts over, resuming at its end would skip it right away
        duration = self._state.get_duration()
        finished = duration is not None and duration - position < END_MARGIN
        if position >= MINUTE_IN_NS and not finished:
            self._player.seek(position)
            self._restore_seek = self._player.pending_seek
            logger.debug("Previous play position restored: %i", position)
            if self.restoring:
                self._state.position = position
                self._seeking.show(position)
                if resume == "ask" and self._may_ask:
                    self._prompt.show()
                    return

        if not self.restoring:
            self._seeking.show(0)

        if self._autoplay:
            self.unpause()

    def _on_duration_changed(self, _obj: MpvPlayer, duration: int) -> None:
        if info := self._state.media_info:
            self._state.media_info = info.with_length(duration)
        self._view.show_duration(duration)

    def _on_position_updated(self, _obj: MpvPlayer, pos: int) -> None:
        self._state.position = pos
        self._seeking.report(pos)

    def _on_playback_state_changed(self, _obj: MpvPlayer, state: PlayState) -> None:
        self._view.buffering(state == PlayState.BUFFERING)
        if state == PlayState.BUFFERING:
            return
        if state == PlayState.STOPPED and self._seeking.held:
            self._resume_after_drag = self._state.is_playing()
        if self._state.state != state:
            self._state.state = state

    def _on_seek_failed(self, _obj: MpvPlayer, request: int) -> None:
        if request == self._restore_seek:
            self._state.position = 0
            self._seeking.show(0)
            if self._prompt.shown:
                self._prompt.hide()
                if self._autoplay:
                    self.unpause()
        self._restore_seek = None
        if not self._seeking.held:
            self._resume_after_drag = False

    def _on_seek_done(self, _obj: MpvPlayer, request: int, pos: int) -> None:
        if request != self._restore_seek:
            # Going somewhere else is an answer too
            self._prompt.hide()
        self._restore_seek = None
        if not self._seeking.arrive(pos):
            return
        dur = self._state.get_duration()
        self.at_end = self.at_end and dur is not None and dur - pos < SECOND_IN_NS
        if self._resume_after_drag:
            self._resume_after_drag = False
            self.unpause()
        self._state.seeked.emit(pos)
        logger.debug("Seeked to %i", pos)

    def _on_media_info_updated(self, _obj: MpvPlayer, media_info: MediaInfo) -> None:
        entry = self.entry
        if entry is None or media_info.uri != self._player.uri:
            return
        info = replace(media_info, title=get_title(media_info))
        self._state.media_info = info
        self._view.show_metadata(entry, info)
        remember_video(entry.gfile)
        self._restore_saved_position()

    def _on_end_of_stream(self, _obj: MpvPlayer) -> None:
        if self._seeking.held:
            return
        if self._controls.repeat_current:
            self.at_end = True
            self.unpause()
        elif self._controls.next_entry:
            # Nobody may be there to answer
            self._controls.play_next(automatic=True)
        else:
            # Stay on the last frame. Playing again starts over.
            self.at_end = True
            self.pause()
            self._view.on_end()

    def _on_missing_codec(self, _obj: MpvPlayer, codec: str, video: bool) -> None:
        if self.entry is None:
            return
        if video:
            self.load_failed(codec=codec.upper())
        else:
            self._view.missing_audio(codec)

    def load_failed(
        self, _obj: MpvPlayer | None = None, codec: str | None = None
    ) -> None:
        entry = self.entry
        if entry is None:
            return
        entry.failed = True
        logger.warning("Could not play queue entry %d", self._queue.index + 1)
        following = self._controls.next_entry
        if other := following or self._queue.neighbour(-1):
            self._view.skipped(entry, codec)
            self._queue.select(other)
            # Going back is no reason to start that one again
            self.play_current(
                autoplay=self._autoplay and following is not None, ask=self._may_ask
            )
        else:
            self._queue.changed.emit()
            if codec:
                self._stop_video()
                self._view.missing_codec(entry, codec)
            else:
                self._on_error(None, "libmpv could not open the media")

    def _on_error(self, _obj: MpvPlayer | None, error: GLib.Error | str) -> None:
        entry = self.entry
        self._stop_video()
        message = getattr(error, "message", str(error))
        logger.error(message)
        self._view.error(entry, message)

    def step_frame(self, command: str) -> None:
        if self._state.is_playing():
            self.pause()
        self._player.command(command)
