# SPDX-License-Identifier: GPL-3.0-or-later
"""The player behind the window."""

import math
import time
from dataclasses import dataclass, replace
from enum import IntEnum
from pathlib import Path
from typing import Any

from gi.repository import GLib, GObject

from bioscope.util.source import SourceId
from bioscope.utils import media_name
from bioscope.video_output import MPV_ERRORS, SECOND, VideoOutput

METADATA = ("duration", "media-title", "chapter-list")
FILE_PROPERTIES = (*METADATA, "video-params", "playback-time", "eof-reached")


def _nanoseconds(value: float | None) -> int | None:
    if value is not None and 0 <= value < 2**63 / SECOND:
        return round(value * SECOND)
    return None


class PlayState(IntEnum):
    """Playback state reported to the window."""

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
    """A chapter and its start time in nanoseconds."""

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


def _text(value: str | bytes) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else value


class MpvPlayer(VideoOutput, GObject.Object):
    """Play one video at a time and report changes in nanoseconds."""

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
    missing_codec = GObject.Signal(name="missing-codec", arg_types=(str, bool))
    load_failed = GObject.Signal(name="load-failed")
    error = GObject.Signal(name="error", arg_types=(object,))
    video_size_changed = GObject.Signal(name="video-size-changed", arg_types=(int, int))

    uri = GObject.Property(type=str, default="")
    rate = GObject.Property(type=float, default=1.0)
    mute = GObject.Property(type=bool, default=False)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._second_subtitles = -1
        self._exact_seek: tuple[int, int, float] | None = None
        self.preview_options = {"video-rotate": "0", "video-aspect-override": "-1"}
        self._paused = False
        self._position_source = SourceId()
        self._observing = False
        self._mpv.observe_property("pause", self._property_changed)
        self._reset_media()
        self._state = PlayState.STOPPED
        self._pending_uri: str | None = None
        self._handlers = (
            self.connect("notify::uri", self._on_uri_changed),
            self.connect(
                "notify::rate", lambda *_: self.set_option("speed", self.rate)
            ),
            self.connect("notify::mute", lambda *_: self.set_option("mute", self.mute)),
        )

    def teardown(self) -> None:
        """Detach property observers and release the player."""
        if self._closed:
            return
        self._stop_observing_file()
        self._mpv.unobserve_property("pause", self._property_changed)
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
        self._active = False
        self._position_source.remove()
        self._position: int | None = None
        self._last_position = 0.0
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
        self._set_async("pause", "no")
        self._set_state(PlayState.PLAYING)

    def pause(self) -> None:
        """Stand still."""
        self._set_async("pause", "yes")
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
        request = self._seek(target, exact=True)
        if request < 0:
            self._exact_seek = None
            self.seek_failed.emit(request)
        else:
            self._exact_seek = (request, target, since)

    def scrub(self, nanoseconds: int, *, exact: bool = False) -> None:
        """Follow the pointer, cancelling any pending exact seek."""
        self._exact_seek = None
        super().scrub(nanoseconds, exact=exact)

    def hold(self, held: bool) -> None:
        """Hold a frame during a drag without changing the playback state."""
        if self._state == PlayState.PLAYING:
            self._set_async("pause", "yes" if held else "no")

    def set_volume(self, volume: float) -> None:
        """Set the volume, from 0 to 1."""
        if not math.isfinite(volume):
            return
        volume = max(0.0, min(1.0, volume))
        self._set_async("volume", str(volume * 100))
        self.volume_changed.emit(volume)

    def select_audio(self, index: int) -> None:
        """Play an audio track, counted from 0."""
        audio, _ = self.get_tracks()
        self.set_option("aid", audio[index].id if 0 <= index < len(audio) else "no")

    def select_subtitles(self, index: int) -> None:
        """Show a subtitle track, counted from 0. None are shown with -1."""
        if index >= 0 and index == self._second_subtitles:
            self.select_second_subtitles(-1)
        if index < 0:
            self.set_option_later("sid", "no")
        else:
            _, subtitles = self.get_tracks()
            self.set_option(
                "sid", subtitles[index].id if index < len(subtitles) else "no"
            )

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
        return self._chapters

    def get_tracks(self) -> tuple[tuple[Track, ...], tuple[Track, ...]]:
        """Get the audio and subtitle tracks of the current file."""
        audio, subtitles = [], []
        for track in self._mpv.track_list or ():
            if track["type"] not in ("audio", "sub"):
                continue
            entry = Track(
                _text(track.get("lang", "")),
                _text(track.get("title", "")),
                track.get("audio-channels", 0),
                track["id"],
            )
            (audio if track["type"] == "audio" else subtitles).append(entry)
        return tuple(audio), tuple(subtitles)

    def _set_async(self, name: str, value: str, *, optional: bool = False) -> bool:
        def reply(error: Exception | None, _result: object) -> None:
            if error and not optional:
                GLib.idle_add(self._command_failed)

        try:
            self._mpv.command_async("set", name, value, callback=reply)
        except MPV_ERRORS:
            if not optional:
                self._command_failed()
            return False
        return True

    def _command_failed(self) -> None:
        if self._active and not self._closed:
            self._stop_scrubbing()
            self._exact_seek = None
            self.error.emit("libmpv command failed")

    def set_option_later(self, name: str, value: str) -> None:
        """Set a layout or track option without waiting for a file to open."""
        self._set_async(name, value, optional=True)

    def set_option(self, name: str, value: object) -> bool:
        """Return whether the change was applied or queued during loading."""
        # Switching again resets the old video's settings while mpv is still
        # opening it. Queue those changes on the same client as loadfile.
        if self._state == PlayState.BUFFERING:
            if isinstance(value, bool):
                value = "yes" if value else "no"
            accepted = self._set_async(name, str(value), optional=True)
        else:
            accepted = super().set_option(name, value)
        if not accepted:
            return False
        if name in self.preview_options:
            self.preview_options[name] = str(value)
        return True

    def get_number(self, name: str, default: float = 0.0) -> float:
        """Read a numeric mpv property."""
        try:
            return float(self.get_option(name) or default)
        except ValueError:
            return default

    def command(self, *args: str) -> bool:
        """Run an mpv command. Returns whether it succeeded."""
        try:
            self._mpv.command(*args)
        except MPV_ERRORS:
            return False
        return True

    def screenshot_to_file(self, path: str, *, subtitles: bool = False) -> bool:
        """Save the current frame with or without subtitles."""
        return self.command(
            "screenshot-to-file", path, "subtitles" if subtitles else "video"
        )

    def _add_track(self, command: str, path: str) -> bool:
        return (
            Path(path).is_absolute()
            and "\0" not in path
            and self.command(command, path, "select")
        )

    def add_audio(self, path: str) -> bool:
        """Add and select a local audio file."""
        return self._add_track("audio-add", path)

    def add_subtitles(self, path: str) -> bool:
        """Add and select a local subtitle file."""
        return self._add_track("sub-add", path)

    def rotate(self, degrees: int) -> None:
        """Rotate the video clockwise, relative to its current rotation."""
        self.set_option(
            "video-rotate",
            (int(float(self.preview_options["video-rotate"])) + degrees) % 360,
        )

    # Events

    def _stop_observing_file(self) -> None:
        if self._observing:
            for name in FILE_PROPERTIES:
                self._mpv.unobserve_property(name, self._property_changed)
            self._observing = False

    def _on_start_file(self) -> None:
        self._stop_observing_file()
        # A playlist can advance to another entry without a change of URI.
        self._reset_media()
        self._active = bool(self.uri) and not self._pending_uri

    def _on_file_loaded(self) -> None:
        # Even two identical files need an initial notification for every property.
        # Reading the metadata synchronously here can stall GTK during startup.
        self._metadata_pending = set(METADATA)
        self._observing = True
        for name in FILE_PROPERTIES:
            self._mpv.observe_property(name, self._property_changed)

    def _property_changed(self, name: str, value: Any) -> None:
        GLib.idle_add(self._handle_property, name, value)

    def _handle_property(self, name: str, value: Any) -> None:
        if self._closed:
            return
        if name == "pause":
            self._paused = value
            if value:
                self._show_position()
            return
        if not self._active or not self._observing:
            return
        match name:
            case "playback-time":
                position = _nanoseconds(value)
                if position is not None:
                    self._position = position
                    self._schedule_position()
            case "eof-reached" if value:
                self._on_end()
            case "media-title":
                self._title = _text(value or "")
            case "duration":
                duration = _nanoseconds(value)
                if duration is not None:
                    self._duration = duration
                    if self._media_info:
                        self.duration_changed.emit(duration)
            case "chapter-list":
                self._chapters = tuple(
                    Chapter(start, _text(chapter.get("title", "")))
                    for chapter in value or ()
                    if (start := _nanoseconds(chapter.get("time"))) is not None
                )
                if self._media_info:
                    self.chapters_updated.emit(self._chapters)
            case "video-params" if value:
                self._update_size(value)
        if name in self._metadata_pending:
            self._metadata_pending.remove(name)
            if not self._metadata_pending:
                self._publish_media_info()

    def _update_size(self, params: dict[str, Any]) -> None:
        width, height = params.get("w", 0), params.get("h", 0)
        if width <= 0 or height <= 0:
            return
        size = (
            width,
            height,
            params.get("dw", width),
            params.get("dh", height),
            params.get("rotate", 0),
        )
        if size != (self.width, self.height, self.dwidth, self.dheight, self.rotation):
            self.width, self.height, self.dwidth, self.dheight, self.rotation = size
            self.video_size_changed.emit(width, height)

    def _publish_media_info(self) -> None:
        title = self._title or Path(media_name(self.uri)).stem
        self._media_info = MediaInfo(self.uri, title, self._duration, self._chapters)
        self._set_state(PlayState.PAUSED)
        self.media_info_updated.emit(self._media_info)
        if self._duration is not None:
            self.duration_changed.emit(self._duration)

    def _schedule_position(self) -> None:
        # On long videos a pixel of the seek bar can span several seconds.
        interval = min(0.25, max(0.033, (self._duration or 0) / SECOND / 4000))
        remaining = self._last_position + interval - time.monotonic()
        if self._paused or remaining <= 0:
            self._show_position()
        else:
            self._position_source.ensure_timeout(
                math.ceil(remaining * 1000), self._show_position
            )

    def _show_position(self) -> None:
        self._position_source.remove()
        if self._position is not None and self._media_info and not self._exact_seek:
            position, self._position = self._position, None
            self._last_position = time.monotonic()
            self.position_updated.emit(position)

    def _on_seek(self) -> None:
        self._position_source.remove()
        self._position = None

    def _on_restart(self) -> None:
        self._last_position = 0
        self._show_position()

    def _finish_seek(self, request: int, *, success: bool) -> None:
        if not self._exact_seek or request != self.pending_seek:
            super()._finish_seek(request, success=success)
            return
        _, target, since = self._exact_seek
        self._exact_seek = None
        if success:
            self._record_cost(since)
            self.seek_done.emit(request, target)
        else:
            self.seek_failed.emit(request)

    def _on_end(self) -> None:
        self._show_position()
        self._set_state(PlayState.STOPPED)
        self.end_of_stream.emit()

    def _on_missing_codec(self, codec: str, video: bool) -> None:
        self.missing_codec.emit(codec, video)

    def _on_load_failed(self) -> None:
        self._reset_media()
        self._set_state(PlayState.STOPPED)
        self.load_failed.emit()
