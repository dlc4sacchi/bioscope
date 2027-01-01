# SPDX-License-Identifier: GPL-3.0-or-later
"""Seeking: with the seek bar, by scrolling and by a number of seconds."""

from typing import TYPE_CHECKING, Any, cast

from gi.repository import Gdk, Graphene, Gtk

from bioscope import state_settings
from bioscope.util.source import SourceId
from bioscope.utils import nanoseconds_to_timestamp

from .seek_preview import SeekPreview

if TYPE_CHECKING:
    from .window import Window

SECOND = 1_000_000_000

# So that seeking isn't too rough
SCALE_STEPS = 500

# How far above the seek bar there has to be room for a frame, in pixels
PREVIEW_ROOM = 190

# In pixels
SMALLEST_STEP = 0.25

# In milliseconds
EXACT_AFTER = 180
SERIES_ENDS_AFTER = 250
GIVE_UP_AFTER = 1500

# Seconds per pixel that the fingers move, and the pixels it takes for a whole video
SLOWEST_PULL = 0.04
FASTEST_PULL = 0.3
PULL_LENGTH = 6000


def seek_target(position: float, duration: int) -> int:
    # The very end counts as watched. Leave room even on clips shorter than 100 ms.
    margin = max(1, min(SECOND // 10, duration // 10))
    return int(max(0, min(duration - margin, position)))


class SeekControls:
    """Runs the seek bar of a window, and keeps it steady while the player catches up."""

    def __init__(self, window: "Window") -> None:
        self._window = window
        self._scale = window.seek_scale
        self._state = window.playback_state
        self.preview = SeekPreview()
        window.video_overlay.add_overlay(self.preview)
        self._preview_ratio: float | None = None
        self._shown: tuple[object, ...] | None = None

        # The user holds the handle
        self.held = False
        # Where the last seek goes, until the player is there
        self._target: int | None = None
        self._waiting = False
        self._cancelled = False

        self._exact_source = SourceId()
        self._give_up_source = SourceId()
        self._release_source = SourceId()
        self._failed_handler = window.play.connect("seek-failed", self._on_failed)

        self._change_handler = self._scale.connect(
            "change-value", self._on_change_value
        )

        motion = Gtk.EventControllerMotion()
        motion.connect("enter", lambda *_: self.prepare_preview())
        motion.connect("motion", self._on_motion)
        motion.connect("leave", lambda *_: self.held or self.hide_preview())
        self._scale.add_controller(motion)

        # The scale claims the pointer for itself, which cancels other gestures.
        # Raw events still tell when the button is released.
        events = Gtk.EventControllerLegacy(
            propagation_phase=Gtk.PropagationPhase.CAPTURE
        )
        events.connect("event", self._on_event)
        self._scale.add_controller(events)
        self._controllers = (events, motion)

    def teardown(self) -> None:
        """Stop everything that is still planned."""
        self.reset()
        self._scale.disconnect(self._change_handler)
        for controller in self._controllers:
            self._scale.remove_controller(controller)
        self._window.play.disconnect(self._failed_handler)
        self.preview.teardown()

    # The position

    def show(self, position: int) -> None:
        """Move the handle, and update everything that depends on the position."""
        duration = self._state.get_duration()
        self._scale.set_value(position / duration * SCALE_STEPS if duration else 0)
        self._window.timestamps.show_time(position)

    def report(self, position: int) -> None:
        """Follow the player, a few times per second and not while seeking."""
        if self._waiting:
            return
        # In a film the handle takes seconds to move by a pixel. Without this check every step
        # would draw the whole window again.
        duration = self._state.get_duration() or 0
        value = position / duration * SCALE_STEPS if duration else 0
        pixels = (
            abs(value - self._scale.get_value()) / SCALE_STEPS * self._scale.get_width()
        )
        if pixels >= SMALLEST_STEP:
            self._scale.set_value(value)
        self._window.timestamps.show_time(position)

    def reset(self) -> None:
        """Forget where the last seek was going."""
        self._give_up_source.remove()
        self._exact_source.remove()
        if self.held:
            self.held = False
            self._cancelled = not self._release_source.added
            self._window.play.hold(False)
        self._release_source.remove()
        self._target = None
        self._waiting = False

    def _on_failed(self, *_args: Any) -> None:
        if not self.held and not self._exact_source.added:
            self.reset()

    def arrive(self, position: int) -> bool:
        """Show where a seek ended, unless the user is already on the way somewhere else."""
        if self.held or self._exact_source.added:
            return False
        self.reset()
        # What is shown depends on it
        self._state.position = position
        self.show(position)
        return True

    # Seeking

    def seek(self, target: int) -> None:
        """Seek exactly, and keep showing the target until the player is there."""
        self._exact_source.remove()
        self._aim(target)
        self.show(target)

        # A superseded seek may never report back
        def give_up() -> None:
            if not self.held:
                self.reset()

        self._give_up_source.add_timeout(GIVE_UP_AFTER, give_up)
        self._window.play.seek(target)

    def seek_by(self, seconds: float, *, series: bool = False) -> None:
        """Seek relative to where the last seek is going.

        In a `series`, like scrolling, the exact seek happens after the last one.
        """
        if not (duration := self._state.get_duration()):
            return
        origin = self._state.position if self._target is None else self._target
        target = seek_target(origin + seconds * SECOND, duration)
        self._window.osd.show_message(
            "media-seek-forward-symbolic"
            if seconds > 0
            else "media-seek-backward-symbolic",
            f"{nanoseconds_to_timestamp(target)} / {nanoseconds_to_timestamp(duration)}",
        )
        if not series:
            self.seek(target)
            return
        self.show(target)
        self._scrub(target)

    def pull(self, pixels: float) -> None:
        """Move the position with the fingers, until `let_go`."""
        if not (duration := self._state.get_duration()):
            return
        if not self.held:
            self._take_hold()
        # One swipe gets further in a film than in a clip
        speed = max(SLOWEST_PULL, min(FASTEST_PULL, duration / SECOND / PULL_LENGTH))
        self.seek_by(pixels * speed, series=True)

    def _scrub(self, target: int) -> None:
        """Show something close to the target at once, and the exact frame a bit later."""
        self._aim(target)
        play = self._window.play
        play.scrub(target, exact=self._shows_every_second)
        if not self.held:
            self._seek_exactly_after(SERIES_ENDS_AFTER)
        elif play.slow_to_seek or not self._shows_every_second:
            # So far this showed key frames only. Resting somewhere shows the exact frame.
            self._seek_exactly_after(EXACT_AFTER)

    def _aim(self, target: int | None) -> None:
        self._give_up_source.remove()
        self._target = target
        self._waiting = True

    def _seek_exactly_after(self, delay: int) -> None:
        def seek() -> None:
            if self._target is None:
                return
            if self.held:
                self._window.play.seek(self._target)
            else:
                self.seek(self._target)

        self._exact_source.add_timeout(delay, seek)

    @property
    def _shows_every_second(self) -> bool:
        """Whether the seek bar is long enough to tell the seconds of this video apart."""
        return (self._state.get_duration() or 0) <= self._scale.get_width() * SECOND

    def _on_change_value(
        self, _scale: Gtk.Scale, scroll: Gtk.ScrollType, value: float
    ) -> bool:
        if not (duration := self._state.get_duration()):
            return False
        if self._cancelled and (not scroll or scroll == Gtk.ScrollType.JUMP):
            return True
        target = seek_target(duration * value / SCALE_STEPS, duration)
        self._window.timestamps.show_time(target)
        self._scrub(target)
        return False

    def _on_event(self, controller: Gtk.EventControllerLegacy, _event: None) -> bool:
        # PyGObject can't pass events to signal handlers, so ask for it
        if not (event := controller.get_current_event()):
            return False
        kinds = Gdk.EventType
        kind = event.get_event_type()
        if (
            kind in {kinds.BUTTON_PRESS, kinds.BUTTON_RELEASE}
            and cast(Gdk.ButtonEvent, event).get_button() != Gdk.BUTTON_PRIMARY
        ):
            return True
        if kind in {kinds.BUTTON_PRESS, kinds.TOUCH_BEGIN}:
            self._take_hold()
        elif kind in {
            kinds.BUTTON_RELEASE,
            kinds.TOUCH_END,
            kinds.TOUCH_CANCEL,
            kinds.GRAB_BROKEN,
        }:
            # The scale still has to handle this event
            self._release_source.add_idle(self.let_go)
        return False

    def _take_hold(self) -> None:
        self._release_source.remove()
        self._exact_source.remove()
        self._cancelled = False
        self.held = True
        self._aim(None)
        self._window.play.hold(True)

    def let_go(self) -> None:
        """Seek to where the handle or the fingers stopped, and play on."""
        self._cancelled = False
        if not self.held:
            return
        self.held = False
        self._exact_source.remove()
        if duration := self._state.get_duration():
            target = self._target
            if target is None:
                target = duration * self._scale.get_value() / SCALE_STEPS
            self.seek(seek_target(target, duration))
        else:
            self.reset()
        self._window.play.hold(False)

    # The preview

    def prepare_preview(self) -> None:
        """Prepare a preview with the same shape as the video."""
        if self.held:
            return
        window = self._window
        gfile = window.playing_gfile
        self._preview_ratio = None
        self._shown = None
        if (
            gfile
            and gfile.is_native()
            and state_settings.get_boolean("seek-previews")
            and (ratio := window.shape.ratio)
        ):
            self.preview.load(window.play.uri, window.play.preview_options)
            self._preview_ratio = ratio

    def hide_preview(self) -> None:
        """Fade the preview out."""
        self._shown = None
        self.preview.cancel()
        self.preview.set_reveal_child(False)
        self._uncover_title(0, 0)

    def _on_motion(
        self, _controller: Gtk.EventControllerMotion, x: float, _y: float
    ) -> None:
        duration = self._state.get_duration()
        trough = self._scale.get_range_rect()
        if not duration or trough.width <= 0:
            return

        overlay = self._window.video_overlay
        fraction = max(0.0, min(1.0, (x - trough.x) / trough.width))
        found, point = self._scale.compute_point(
            overlay, Graphene.Point().init(trough.x + trough.width * fraction, trough.y)
        )
        if not found:
            return

        target = int(duration * fraction)
        # While dragging, the video itself shows the frame
        ratio = (
            self._preview_ratio if point.y > PREVIEW_ROOM and not self.held else None
        )
        # GTK repeats the motion of a resting pointer after every redraw, and a new
        # preview frame is a redraw
        shown = (target, point.x, point.y, ratio, overlay.get_width())
        if shown == self._shown:
            return
        self._shown = shown
        self.preview.set_ratio(ratio)
        if ratio:
            self.preview.seek(target)
        bottom = overlay.get_height() - round(point.y) + 10
        chapter = self._window.chapter_controls.chapter_title_at(target)
        self._uncover_title(*self.preview.show_at(point.x, bottom, target, chapter))

    def _uncover_title(self, start: int, end: int) -> None:
        """Fade out what the preview would otherwise cut in half."""
        window = self._window
        child: Any = window.title_row.get_first_child()
        while child:
            found, area = child.compute_bounds(window.video_overlay)
            width = area.get_width()
            if child is window.title_label:
                width = min(width, child.measure(Gtk.Orientation.HORIZONTAL, -1)[1])
            left = area.get_x()
            covered = found and start < left + width and left < end
            (child.add_css_class if covered else child.remove_css_class)("covered")
            child = child.get_next_sibling()
