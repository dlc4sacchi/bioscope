# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Scrolling on the video: to seek, for volume and brightness, and with Ctrl to zoom."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Protocol, cast

from gi.repository import Gdk, Gtk

from bioscope import state_settings
from bioscope.util.source import SourceId

if TYPE_CHECKING:
    from .seek_controls import SeekControls

# Touchpads report pixels, wheels report clicks
DEAD_ZONE = 6
SECONDS_PER_CLICK = 5
LEVEL_PER_CLICK = 0.05
LEVEL_PER_PIXEL = 0.002
ZOOM_PER_CLICK = 0.1
ZOOM_PER_PIXEL = 0.005

# In milliseconds. Fingers may rest, but the end of a gesture can also get lost.
LET_GO_AFTER = 2000

type Change = Callable[[float, bool], None]


class Level(Protocol):
    """Something between 0 and 1, `None` if it can’t be changed right now."""

    @property
    def level(self) -> float | None: ...

    def set_level(self, level: float, /) -> None: ...


class Scroll:
    """Turns scrolling into changes. Moving the fingers up or to the right always adds."""

    def __init__(
        self,
        video: Gtk.Widget,
        seek_bar: Gtk.Widget,
        sound_button: Gtk.Widget,
        seeking: "SeekControls",
        volume: Level,
        brightness: Level,
        has_video: Callable[[], bool],
        zoom_by: Callable[[float, tuple[float, float]], None],
        pointer: Callable[[], tuple[float, float]],
    ) -> None:
        self._video = video
        self._seeking = seeking
        self._volume = volume
        self._brightness = brightness
        self._has_video = has_video
        self._zoom_by = zoom_by
        self._pointer = pointer
        self._ctrl = False

        self._moved = [0.0, 0.0]
        # What this gesture changes, so that drifting never changes two things
        self._change: Change | None = None
        self._level: float | None = None
        self._let_go_source = SourceId()

        self._listen(video, self._pick_on_video)
        # Before the seek bar moves its handle by itself
        self._listen(seek_bar, lambda _sideways: self._seek, capture=True)
        self._listen(sound_button, lambda _sideways: self._change_volume)

    def _listen(
        self,
        widget: Gtk.Widget,
        pick: Callable[[bool], Change | None],
        *,
        capture: bool = False,
    ) -> None:
        phase = Gtk.PropagationPhase
        controller = Gtk.EventControllerScroll(
            flags=Gtk.EventControllerScrollFlags.BOTH_AXES,
            propagation_phase=phase.CAPTURE if capture else phase.BUBBLE,
        )
        controller.connect("scroll-begin", self._on_begin)
        controller.connect("scroll", self._on_scroll, pick)
        controller.connect("scroll-end", self._on_end)
        widget.add_controller(controller)

    def _on_begin(self, _controller: Gtk.EventControllerScroll) -> None:
        self._moved = [0.0, 0.0]
        self._change = None
        self._level = None

    def _on_scroll(
        self,
        controller: Gtk.EventControllerScroll,
        dx: float,
        dy: float,
        pick: Callable[[bool], Change | None],
    ) -> bool:
        if not self._has_video():
            return False
        right, up = (dx, -dy) if _follows_fingers(controller) else (-dx, dy)
        self._ctrl = bool(
            controller.get_current_event_state() & Gdk.ModifierType.CONTROL_MASK
        )

        if wheel := controller.get_unit() == Gdk.ScrollUnit.WHEEL:
            change = pick(abs(right) > abs(up))
            self._level = None
        else:
            if not self._change:
                self._moved[0] += right
                self._moved[1] += up
                sideways, upwards = map(abs, self._moved)
                if max(sideways, upwards) < DEAD_ZONE:
                    return True
                self._change = pick(sideways > upwards)
            change = self._change
            # Keep to the axis the gesture started on
            sideways, upwards = map(abs, self._moved)
            right, up = (right, 0) if sideways > upwards else (0, up)

        if not change:
            return False
        if amount := right if abs(right) > abs(up) else up:
            change(amount, wheel)
        return True

    def _on_end(self, _controller: Gtk.EventControllerScroll) -> None:
        self._change = None
        if self._let_go_source.added:
            self._let_go_source.remove()
            self._seeking.let_go()

    def _pick_on_video(self, sideways: bool) -> Change | None:
        if self._ctrl:
            return None if sideways else self._zoom
        if not state_settings.get_boolean("scroll-gestures"):
            return None
        if sideways:
            return self._seek
        on_the_right = self._pointer()[0] > self._video.get_width() / 2
        if on_the_right and self._brightness.level is not None:
            return self._change_brightness
        return self._change_volume

    def _seek(self, amount: float, wheel: bool) -> None:
        if wheel:
            self._seeking.seek_by(amount * SECONDS_PER_CLICK, series=True)
            return
        self._seeking.pull(amount)
        self._let_go_source.add_timeout(LET_GO_AFTER, self._seeking.let_go)

    def _zoom(self, amount: float, wheel: bool) -> None:
        step = ZOOM_PER_CLICK if wheel else ZOOM_PER_PIXEL
        self._zoom_by(amount * step, self._pointer())

    def _change_volume(self, amount: float, wheel: bool) -> None:
        self._change_level(self._volume, amount, wheel)

    def _change_brightness(self, amount: float, wheel: bool) -> None:
        self._change_level(self._brightness, amount, wheel)

    def _change_level(self, target: Level, amount: float, wheel: bool) -> None:
        # Add up here, what `target` reports may lag behind the fingers
        level = target.level if self._level is None else self._level
        if level is None:
            return
        level += amount * (LEVEL_PER_CLICK if wheel else LEVEL_PER_PIXEL)
        self._level = max(0.0, min(1.0, level))
        target.set_level(self._level)

    def teardown(self) -> None:
        self._let_go_source.remove()


class _ScrollEvent(Protocol):
    """PyGObject exposes the direction on the event instance."""

    def get_relative_direction(self) -> Gdk.ScrollRelativeDirection: ...


def _follows_fingers(controller: Gtk.EventControllerScroll) -> bool:
    """Whether scrolling down means moving the fingers down, unlike “natural scrolling”."""
    event = cast(_ScrollEvent | None, controller.get_current_event())
    return (
        not event
        or event.get_relative_direction() != Gdk.ScrollRelativeDirection.INVERTED
    )
