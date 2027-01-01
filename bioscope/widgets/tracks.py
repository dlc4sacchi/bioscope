# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Select audio and subtitle tracks and control playback loops."""

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from gi.repository import Gio, GLib

from bioscope import state_settings
from bioscope.languages import matching_language
from bioscope.play import Track
from bioscope.util.source import SourceId
from bioscope.utils import nanoseconds_to_timestamp

from .track_labels import delay_label, track_name
from .video_changes import LIMITS

if TYPE_CHECKING:
    from .window import Window

SECOND_IN_NS = 1_000_000_000


PICTURE_SUBTITLES = "dvd_subtitle", "hdmv_pgs_subtitle", "dvb_subtitle"
# How far above the bottom picture subtitles usually are, in percent
PICTURE_MARGIN = 6
DISC_SHAPE = 16 / 9
# Milliseconds, longer than the window takes to change its shape
LOOK_DELAY = 600


def picture_margin(codec: str | None, ratio: float) -> float:
    """Get the room below subtitles that are pictures. They were placed for a whole disc frame.

    Those from DVDs are stretched over the video. On a wide film that includes
    the black bars, and the subtitles stay out of them.
    """
    if codec not in PICTURE_SUBTITLES:
        return 0
    bar = 50 * (1 - DISC_SHAPE / ratio) if codec == "dvd_subtitle" else 0
    return max(PICTURE_MARGIN, bar)


class Tracks:
    """Select tracks and position primary and secondary subtitles."""

    def __init__(self, window: "Window") -> None:
        self.play = window.play
        self.osd = window.osd
        self._show_toast = window.queue_controls.show_toast
        self.toolbar_clamp = window.toolbar_clamp
        self.video_overlay = window.video_overlay
        self.bottom_overlay_box = window.bottom_overlay_box
        self.headers = (window.header_handle_start, window.header_handle_end)
        self._top_place = 0
        self.pending: Sequence[Gio.File] = ()
        self._subtitles_wanted: bool | None = None
        self.subtitle_height = 0
        self._subtitle_place = 100
        self._subtitle_margin = 0.0
        self._select_first = False
        self._select_language = False
        self._look_later = SourceId()
        self._shape = window.shape

    def set_subtitle_height(self, height: int) -> None:
        """Move subtitles up from the bottom."""
        self.subtitle_height = height
        self.place_subtitles()

    def place_subtitles(self) -> None:
        """Keep subtitles above the controls while those are visible."""
        covered = top = 0.0
        if self.toolbar_clamp.props.can_target and (
            total := self.video_overlay.get_height()
        ):
            controls = self.bottom_overlay_box.get_height() + self._controls_margin
            covered = min(50, 100 * controls / total)
            covered = max(0, covered - self._subtitle_margin)
            if self.play.second_subtitles >= 0:
                top = min(
                    50,
                    100 * max(header.get_height() for header in self.headers) / total,
                )
        place = round(100 - max(covered, self.subtitle_height))
        if place != self._subtitle_place:
            self._subtitle_place = place
            self.play.set_option("sub-pos", place)

        if round(top) != self._top_place:
            self._top_place = round(top)
            self.play.set_option("secondary-sub-pos", self._top_place)

    @property
    def _controls_margin(self) -> int:
        parent = self.bottom_overlay_box.get_parent()
        return parent.get_margin_bottom() if parent else 0

    def choose_audio(self, index: int) -> None:
        """Play an audio track, and prefer its language in this window from now on."""
        self.play.select_audio(index)
        self._prefer_language("alang", self.play.get_tracks()[0][index])

    def choose_subtitles(self, index: int) -> None:
        """Show a subtitle track, or none for -1. The next videos follow the choice."""
        self._subtitles_wanted = index >= 0
        self._select_first = False
        self._select_language = False
        if index < 0:
            self.play.select_subtitles(-1)
            return
        self.play.select_subtitles(index)
        self._measure_subtitles()
        self._prefer_language("slang", self.play.get_tracks()[1][index])

    def choose_second_subtitles(self, index: int) -> None:
        self.play.select_second_subtitles(index)
        self.place_subtitles()

    def active_index(self, tracks: Sequence[Track], option: str) -> int:
        """Which track is chosen by `aid` or `sid`, -1 for none."""
        active = self.play.get_option(option)
        return next((i for i, t in enumerate(tracks) if str(t.id) == active), -1)

    def step_audio(self, step: int) -> None:
        """Play the next or previous audio track."""
        tracks = self.play.get_tracks()[0]
        icon = "audio-x-generic-symbolic"
        if not tracks:
            self.osd.show_message(icon, _("No Audio"))
            return
        index = (max(0, self.active_index(tracks, "aid")) + step) % len(tracks)
        self.choose_audio(index)
        self.osd.show_message(icon, track_name(tracks[index]))

    def step_subtitles(self, step: int) -> None:
        """Show the next or previous subtitles. After the last ones they are off."""
        tracks = self.play.get_tracks()[1]
        index = self._step(tracks, self.active_index(tracks, "sid"), step)
        self.choose_subtitles(index)
        self._show_subtitles(tracks, index, _("Subtitles Off"))

    def step_second_subtitles(self) -> None:
        tracks = self.play.get_tracks()[1]
        first = self.active_index(tracks, "sid")
        index = self._step(tracks, self.play.second_subtitles, 1)
        if index == first >= 0:
            index = self._step(tracks, index, 1)
        self.choose_second_subtitles(index)
        self._show_subtitles(tracks, index, _("Second Subtitles Off"))

    @staticmethod
    def _step(tracks: Sequence[Track], index: int, step: int) -> int:
        return (index + 1 + step) % (len(tracks) + 1) - 1

    def _show_subtitles(self, tracks: Sequence[Track], index: int, off: str) -> None:
        self.osd.show_message(
            "media-view-subtitles-symbolic",
            _("No Subtitles")
            if not tracks
            else track_name(tracks[index])
            if index >= 0
            else off,
        )

    def _prefer_language(self, option: str, track: Track) -> None:
        if language := track.language:
            others = (self.play.get_option(option) or "").split(",")
            languages = dict.fromkeys(name for name in (language, *others) if name)
            self.play.set_option(option, ",".join(languages))

    def toggle_subtitles(self) -> None:
        tracks = self.play.get_tracks()[1]
        icon = "media-view-subtitles-symbolic"
        if not tracks:
            self.osd.show_message(icon, _("No Subtitles"))
        elif self.play.get_option("sid") not in (None, "no"):
            self.choose_subtitles(-1)
            self.osd.show_message(icon, _("Subtitles Off"))
        else:
            languages = (self.play.get_option("slang") or "").split(",")
            index = next(
                (i for i, t in enumerate(tracks) if t.language in languages), 0
            )
            self.choose_subtitles(index)
            self.osd.show_message(icon, track_name(tracks[index]))

    def shift_subtitles(self, milliseconds: int) -> None:
        delay = self.play.get_number("sub-delay") + milliseconds / 1000
        low, high = LIMITS["sub-delay"]
        delay = min(high, max(low, delay))
        self.play.set_option("sub-delay", f"{delay:.3f}")
        self.osd.show_message(
            "media-view-subtitles-symbolic",
            _("Subtitles {}").format(delay_label(delay)),
        )

    def _add_files(
        self,
        gfiles: Sequence[Gio.File],
        add: Callable[[str], bool],
        icon: str,
        error: str,
    ) -> bool:
        last = None
        for gfile in gfiles:
            if (path := gfile.get_path()) and add(path):
                last = gfile
        if last is None:
            self._show_toast(error)
            return False
        self.osd.show_message(
            icon, GLib.filename_display_name(last.get_basename() or "")
        )
        return True

    def add_audio_files(self, gfiles: Sequence[Gio.File]) -> None:
        self._add_files(
            gfiles,
            self.play.add_audio,
            "audio-x-generic-symbolic",
            _("Couldn’t read that audio file"),
        )

    def add_subtitle_files(self, gfiles: Sequence[Gio.File]) -> None:
        if self._add_files(
            gfiles,
            self.play.add_subtitles,
            "media-view-subtitles-symbolic",
            _("Couldn’t read that subtitle file"),
        ):
            self._subtitles_wanted = True
            self._measure_subtitles()

    def load_subtitles(self, *, web: bool) -> None:
        if self.pending:
            self.add_subtitle_files(self.pending)
            self.pending = ()
            return
        wanted = self._subtitles_wanted
        if wanted is None:
            wanted = state_settings.get_boolean("show-subtitles")
        if not wanted:
            self.play.select_subtitles(-1)
        elif web:
            self._select_language = True
            self._look_later.ensure_timeout(LOOK_DELAY, self._look)
        else:
            self._select_first = True

    def on_video_size(self) -> None:
        """Look at the subtitles once the window has its shape and mpv has time to answer."""
        self._look_later.add_timeout(LOOK_DELAY, self._look)

    def reset(self) -> None:
        self._look_later.remove()
        self._select_first = False
        self._select_language = False
        self.pending = ()

    def _look(self) -> None:
        if self._select_language:
            # Web videos come in many languages, and mpv takes the first
            preferred = (self.play.get_option("slang") or "").split(",")
            if not any(preferred):
                preferred = [n.partition(".")[0] for n in GLib.get_language_names()]
            codes = [track.language for track in self.play.get_tracks()[1]]
            self.play.select_subtitles(matching_language(codes, preferred))
        elif (
            self._select_first
            and self.play.get_option("sid") in (None, "no", "auto")
            and self.play.get_tracks()[1]
        ):
            self.play.select_subtitles(0)
        self._select_first = False
        self._select_language = False
        self._measure_subtitles()

    def _measure_subtitles(self) -> None:
        codec = self.play.get_option("current-tracks/sub/codec")
        self._subtitle_margin = picture_margin(codec, self._shape.ratio or DISC_SHAPE)
        self.place_subtitles()


class Loop:
    """Manage the start and end points of a repeating segment."""

    def __init__(self, window: "Window") -> None:
        self.play = window.play
        self.playback_state = window.playback_state
        self.seek_overlay = window.seek_overlay
        self.osd = window.osd
        self._loop: tuple[int | None, int | None] = (None, None)

    @property
    def loop_points(self) -> tuple[int | None, int | None]:
        """Start and end of the loop, as far as they are set."""
        return self._loop

    def set_points(self, start: int | None, end: int | None) -> None:
        self._loop = (start, end)
        for option, point in (("ab-loop-a", start), ("ab-loop-b", end)):
            self.play.set_option(
                option, "no" if point is None else f"{point / SECOND_IN_NS:.3f}"
            )
        self.show_marks()

    def show_marks(self) -> None:
        duration = self.playback_state.get_duration()
        self.seek_overlay.set_loop(
            *(
                point / duration if point is not None and duration else None
                for point in self._loop
            )
        )

    def cycle(self) -> None:
        """Set the start, then the end, then clear the loop."""
        icon = "media-playlist-repeat-symbolic"
        position = self.playback_state.position
        start, end = self._loop
        if start is None:
            self.set_points(position, None)
            self.osd.show_message(
                icon, _("Loop from {}").format(nanoseconds_to_timestamp(position))
            )
        elif end is None and position != start:
            start, end = sorted((start, position))
            self.set_points(start, end)
            self.osd.show_message(
                icon,
                f"{nanoseconds_to_timestamp(start)} – {nanoseconds_to_timestamp(end)}",
            )
        else:
            self.set_points(None, None)
            self.osd.show_message(icon, _("Loop Off"))
