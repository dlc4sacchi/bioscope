# SPDX-License-Identifier: GPL-3.0-or-later
"""The player behind the window."""

import ctypes
import math
import os
import time
from dataclasses import dataclass, replace
from enum import IntEnum
from pathlib import Path
from typing import Any

from gi.repository import GObject

from bioscope import logger
from bioscope.core import Event, EventKind, RawChapter, RawTrack
from bioscope.utils import media_name
from bioscope.video_output import VideoOutput

SECOND = 1_000_000_000

# Kind of a track, the other one is subtitles
AUDIO = 1


class PlayState(IntEnum):
    STOPPED = 0
    PLAYING = 1
    PAUSED = 2
    BUFFERING = 3


@dataclass(frozen=True)
class Track:
    """An audio or subtitle track. Text the file doesn't have is empty."""

    language: str
    title: str
    channels: int
    id: int


@dataclass(frozen=True)
class Chapter:
    time: int
    title: str


@dataclass(frozen=True)
class MediaInfo:
    """What is known about a video. Without a duration it is a live stream."""

    uri: str
    title: str
    length: int | None
    chapters: tuple[Chapter, ...] = ()

    def with_length(self, length: int | None) -> "MediaInfo":
        """Get a copy with another duration."""
        return replace(self, length=length)


def _text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


class MpvPlayer(VideoOutput, GObject.Object):
    """Plays one video at a time and tells about it with signals. Times are in nanoseconds."""

    __gtype_name__ = "MpvPlayer"

    state_changed = GObject.Signal(name="state-changed", arg_types=(object,))
    duration_changed = GObject.Signal(name="duration-changed", arg_types=(object,))
    position_updated = GObject.Signal(name="position-updated", arg_types=(object,))
    seek_failed = GObject.Signal(name="seek-failed", arg_types=(int,))
    seek_done = GObject.Signal(name="seek-done", arg_types=(int, object))
    media_info_updated = GObject.Signal(name="media-info-updated", arg_types=(object,))
    chapters_updated = GObject.Signal(name="chapters-updated", arg_types=(object,))
    volume_changed = GObject.Signal(name="volume-changed", arg_types=(object,))
    end_of_stream = GObject.Signal(name="end-of-stream")
    load_failed = GObject.Signal(name="load-failed")
    error = GObject.Signal(name="error", arg_types=(object,))
    video_size_changed = GObject.Signal(name="video-size-changed", arg_types=(int, int))

    uri = GObject.Property(type=str, default="")
    rate = GObject.Property(type=float, default=1.0)
    mute = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._set_up_output()
        self._second_subtitles = -1
        self._exact_seek: tuple[int, int, float] | None = None
        self.preview_options = {"video-rotate": "0", "video-aspect-override": "-1"}
        self._reset_media()
        self._state = PlayState.STOPPED
        self._pending_uri: str | None = None
        self._handlers = (
            self.connect("notify::uri", self._on_uri_changed),
            self.connect(
                "notify::rate", lambda *_: self._core.call("set_speed", self.rate)
            ),
            self.connect(
                "notify::mute", lambda *_: self._core.call("set_muted", self.mute)
            ),
        )

    def teardown(self) -> None:
        for handler in self._handlers:
            self.disconnect(handler)
        self._handlers = ()
        self._reset_media()
        super().teardown()

    def _set_state(self, state: PlayState) -> None:
        if self._state != state:
            self._state = state
            self.state_changed.emit(state)

    def _reset_media(self) -> None:
        self._generation += 1
        self._stop_scrubbing()
        self._exact_seek = None
        self._exact_cost = 0.0
        self._media_info: MediaInfo | None = None
        self._title = ""
        self._duration: int | None = None
        self._chapters: tuple[Chapter, ...] = ()
        self.dwidth = self.dheight = self.rotation = 0
        self.width = self.height = 0

    def _on_uri_changed(self, *_args: Any) -> None:
        self._reset_media()
        if self._second_subtitles >= 0:
            self.select_second_subtitles(-1)
        self._pending_uri = self.uri
        if self._render_ready:
            self._load_pending_uri()

    def _on_render_ready(self) -> None:
        self._load_pending_uri()

    def _load_pending_uri(self) -> None:
        if not self._pending_uri:
            return
        uri = self._pending_uri
        self._pending_uri = None
        self._set_state(PlayState.BUFFERING)
        if not self._load(uri):
            self._set_state(PlayState.STOPPED)
            self.error.emit("Could not load media")

    def play(self) -> None:
        """Start or go on."""
        self._core.call("set_paused", False)
        self._set_state(PlayState.PLAYING)

    def pause(self) -> None:
        """Stand still."""
        self._core.call("set_paused", True)
        if self._media_info:
            self._set_state(PlayState.PAUSED)

    @property
    def pending_seek(self) -> int | None:
        """Request number of the exact seek still in progress."""
        return self._exact_seek[0] if self._exact_seek else None

    def seek(self, nanoseconds: int) -> None:
        """Go to an exact position. `seek-done` tells when it is there."""
        self._stop_scrubbing()
        target = max(0, int(nanoseconds))
        since = time.monotonic()
        request = self._core.call("seek", target, True)
        if request < 0:
            self._exact_seek = None
            self.seek_failed.emit(request)
        else:
            self._exact_seek = (request, target, since)

    def scrub(self, nanoseconds: int, *, exact: bool = False) -> None:
        self._exact_seek = None
        super().scrub(nanoseconds, exact=exact)

    def hold(self, held: bool) -> None:
        """Stand still while the user drags the seek bar. This doesn't count as pausing."""
        if self._state == PlayState.PLAYING:
            self._core.call("set_paused", held)

    def set_volume(self, volume: float) -> None:
        """Set the volume, from 0 to 1."""
        if not math.isfinite(volume):
            return
        volume = max(0.0, min(1.0, volume))
        self._core.call("set_volume", volume)
        self.volume_changed.emit(volume)

    def select_audio(self, index: int) -> None:
        """Play an audio track, counted from 0."""
        self._core.call("select_audio", index)

    def select_subtitles(self, index: int) -> None:
        """Show a subtitle track, counted from 0. None are shown with -1."""
        if index >= 0 and index == self._second_subtitles:
            self.select_second_subtitles(-1)
        if index < 0:
            self.set_option_later("sid", "no")
        else:
            self._core.call("select_subtitle", index)

    @property
    def second_subtitles(self) -> int:
        """Selected upper track, available during layout without querying mpv."""
        return self._second_subtitles

    def select_second_subtitles(self, index: int) -> None:
        """Show another subtitle track at the top, or turn it off with -1."""
        sid = "no"
        if index >= 0:
            tracks = self.get_tracks()[1]
            if index >= len(tracks):
                return
            sid = str(tracks[index].id)
            if sid == self.get_option("sid"):
                return
        if self.set_option("secondary-sid", sid):
            self._second_subtitles = index

    def get_chapters(self) -> tuple[Chapter, ...]:
        """Get the chapters of the current file."""
        chapters = (RawChapter * 256)()
        count = self._core.call("chapters", chapters, len(chapters))
        return tuple(
            Chapter(max(0, int(chapter.time * SECOND)), _text(chapter.title))
            for chapter in chapters[:count]
        )

    def get_tracks(self) -> tuple[tuple[Track, ...], tuple[Track, ...]]:
        """Get the audio and subtitle tracks of the current file."""
        tracks = (RawTrack * 128)()
        count = self._core.call("tracks", tracks, len(tracks))
        audio, subtitles = [], []
        for track in tracks[:count]:
            (audio if track.kind == AUDIO else subtitles).append(
                Track(
                    _text(track.language), _text(track.title), track.channels, track.id
                )
            )
        return tuple(audio), tuple(subtitles)

    def set_option_later(self, name: str, value: str) -> None:
        """Set an mpv property without waiting, for when mpv is busy opening a file."""
        self._core.call("set_option_later", name.encode(), value.encode())

    def set_option(self, name: str, value: object) -> bool:
        """Set an mpv property. Returns whether mpv accepted the value."""
        if isinstance(value, bool):
            value = "yes" if value else "no"
        result = self._core.call("set_option", name.encode(), os.fsencode(str(value)))
        if result < 0:
            logger.warning("mpv rejected %s=%s", name, value)
        elif name in self.preview_options:
            self.preview_options[name] = str(value)
        return result >= 0

    def get_number(self, name: str, default: float = 0.0) -> float:
        """Read a numeric mpv property."""
        try:
            return float(self.get_option(name) or default)
        except ValueError:
            return default

    def command(self, *args: str) -> bool:
        """Run an mpv command. Returns whether it succeeded."""
        encoded = (ctypes.c_char_p * len(args))(*(os.fsencode(arg) for arg in args))
        return self._core.call("command", encoded, len(args)) >= 0

    def screenshot_to_file(self, path: str, *, subtitles: bool = False) -> bool:
        """Save the current frame with or without subtitles."""
        return self.command(
            "screenshot-to-file", path, "subtitles" if subtitles else "video"
        )

    def _add_track(self, command: str, path: str) -> bool:
        return (
            os.path.isabs(path)
            and "\0" not in path
            and self.command(command, path, "select")
        )

    def add_audio(self, path: str) -> bool:
        return self._add_track("audio-add", path)

    def add_subtitles(self, path: str) -> bool:
        return self._add_track("sub-add", path)

    def rotate(self, degrees: int) -> None:
        """Rotate the video clockwise, relative to its current rotation."""
        self.set_option(
            "video-rotate",
            (int(float(self.preview_options["video-rotate"])) + degrees) % 360,
        )

    # Events

    def _handle(self, event: Event) -> None:
        if not self.uri or self._pending_uri:
            return
        match event.kind:
            case EventKind.FILE_LOADED:
                self._on_file_loaded()
            case EventKind.POSITION:
                if self._exact_seek is None and self._media_info:
                    self.position_updated.emit(max(0, int(event.value * SECOND)))
            case EventKind.TITLE:
                buffer = ctypes.create_string_buffer(1024)
                self._core.call("title", buffer, len(buffer))
                self._title = _text(buffer.value)
            case EventKind.DURATION:
                self._duration = int(event.value * SECOND)
                if self._media_info:
                    self.duration_changed.emit(self._duration)
            case EventKind.VIDEO_SIZE if event.width > 0 and event.height > 0:
                self.width, self.height = event.width, event.height
                self.dwidth, self.dheight = event.dwidth, event.dheight
                self.rotation = event.rotation
                self.video_size_changed.emit(event.width, event.height)
            case EventKind.RESTARTED | EventKind.SEEK_FAILED:
                if self._exact_seek and self._exact_seek[0] == event.value:
                    request, target, since = self._exact_seek
                    self._exact_seek = None
                    if event.kind == EventKind.RESTARTED:
                        self._record_cost(since)
                        self.seek_done.emit(request, target)
                    else:
                        self.seek_failed.emit(request)
                else:
                    super()._handle(event)
            case EventKind.CHAPTERS:
                self._chapters = self.get_chapters()
                if self._media_info:
                    self.chapters_updated.emit(self._chapters)
            case EventKind.ENDED:
                self._set_state(PlayState.STOPPED)
                self.end_of_stream.emit()
            case EventKind.LOAD_FAILED:
                self._reset_media()
                self._set_state(PlayState.STOPPED)
                self.load_failed.emit()
            case EventKind.COMMAND_FAILED:
                self._stop_scrubbing()
                self._exact_seek = None
                self.error.emit("libmpv command failed")

    def _on_file_loaded(self) -> None:
        title = self._title or Path(media_name(self.uri)).stem
        self._media_info = MediaInfo(self.uri, title, self._duration, self._chapters)
        self._set_state(PlayState.PAUSED)
        self.media_info_updated.emit(self._media_info)
        if self._duration is not None:
            self.duration_changed.emit(self._duration)
