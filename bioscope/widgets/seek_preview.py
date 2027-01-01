# SPDX-License-Identifier: GPL-3.0-or-later
"""The seek bar, and what floats above it."""

from collections.abc import Sequence

from gi.repository import Gdk, GLib, Graphene, Gsk, Gtk

from bioscope.utils import nanoseconds_to_timestamp
from bioscope.video_output import FramePlayer

FRAME_WIDTH = 200
PORTRAIT_HEIGHT = 168
EDGE = 6
GAP = 3


class SeekPreview(Gtk.Revealer):
    """The frame under the pointer, with its time and chapter below.

    It lives inside the window instead of a popover, so it follows without lag.
    """

    __gtype_name__ = "SeekPreview"

    def __init__(self) -> None:
        super().__init__(
            transition_type=Gtk.RevealerTransitionType.CROSSFADE,
            transition_duration=175,
            valign=Gtk.Align.END,
            can_target=False,
        )
        self.add_css_class("seek-preview")
        self.set_direction(Gtk.TextDirection.LTR)
        self._area = Gtk.GLArea()
        self._player: FramePlayer | None = None
        self._options: dict[str, str] = {}
        # The size comes from the empty child
        self._frame = Gtk.Overlay(
            child=Gtk.Box(),
            overflow=Gtk.Overflow.HIDDEN,
            halign=Gtk.Align.START,
            visible=False,
        )
        self._frame.add_css_class("frame")
        self._frame.add_overlay(self._area)
        self._label = Gtk.Label(halign=Gtk.Align.START, use_markup=True)
        self._label.add_css_class("numeric")
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(self._frame)
        box.append(self._label)
        self.set_child(box)

    def show_at(
        self, x: float, bottom: int, position: int, chapter: str
    ) -> tuple[int, int]:
        """Center on `x`, `bottom` pixels above the window edge. Returns where it starts and ends."""
        text = nanoseconds_to_timestamp(position)
        if chapter:
            text += f" ‐ <b>{GLib.markup_escape_text(chapter)}</b>"
        self._label.set_markup(text)
        self.props.margin_bottom = bottom
        self.set_reveal_child(True)
        total = parent.get_width() if (parent := self.get_parent()) else 0
        start, end = total, 0
        for widget in (self._frame, self._label):
            if not widget.get_visible():
                continue
            widget.set_margin_start(0)
            width = widget.measure(Gtk.Orientation.HORIZONTAL, -1)[1]
            left = max(EDGE, min(round(x - width / 2), total - width - EDGE))
            widget.set_margin_start(left)
            start, end = min(start, left), max(end, left + width)
        return start, end

    def set_ratio(self, ratio: float | None) -> None:
        """Make room for frames of this shape, or show only the time."""
        self._frame.set_visible(ratio is not None)
        if ratio is None:
            return
        if ratio >= 1.2:
            size = FRAME_WIDTH, max(1, round(FRAME_WIDTH / ratio))
        else:
            size = max(1, round(PORTRAIT_HEIGHT * ratio)), PORTRAIT_HEIGHT
        self._frame.set_size_request(*size)

    def load(self, uri: str, options: dict[str, str]) -> None:
        """Get ready to show frames of a video."""
        if self._player is None:
            self._player = FramePlayer()
            self._player.set_native_display(self.get_display())
            self._player.attach_gl_area(self._area)
            self._area.realize()
        for name, value in options.items():
            if self._options.get(name) != value:
                self._player.set_option(name, value)
                self._options[name] = value
        self._player.load(uri)

    def seek(self, position: int) -> None:
        """Show the frame closest to `position` as soon as possible."""
        if self._player:
            self._player.scrub(position)

    def cancel(self) -> None:
        if self._player:
            self._player.cancel()

    def teardown(self) -> None:
        """Free the player."""
        if self._player:
            self._player.teardown()
            self._player = None
            self._options.clear()


class SeekBar(Gtk.Overlay):
    """Cuts see-through gaps into the seek bar at chapters, and marks the A–B loop."""

    __gtype_name__ = "SeekBar"

    def __init__(self) -> None:
        super().__init__()
        self._chapters: tuple[float, ...] = ()
        self._loop: tuple[float | None, float | None] = (None, None)

    def set_chapters(self, fractions: Sequence[float]) -> None:
        self._chapters = tuple(f for f in fractions if 0.002 < f < 0.998)
        self.queue_draw()

    def set_loop(self, start: float | None, end: float | None) -> None:
        self._loop = (start, end)
        self.queue_draw()

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        scale = self.get_child()
        if not isinstance(scale, Gtk.Scale):
            Gtk.Overlay.do_snapshot(self, snapshot)
            return
        trough = scale.get_range_rect()
        found, origin = scale.compute_point(self, Graphene.Point())
        if not found or trough.width <= 0:
            Gtk.Overlay.do_snapshot(self, snapshot)
            return
        left, middle = origin.x + trough.x, origin.y + trough.y + trough.height / 2

        knob_start, knob_end = scale.get_slider_range()
        gaps: list[float] = []
        for fraction in self._chapters:
            x = round(trough.width * fraction)
            # Never through the round handle
            if not knob_start - GAP <= trough.x + x <= knob_end + GAP:
                gaps.append(left + x - GAP / 2)

        if gaps:
            snapshot.push_mask(Gsk.MaskMode.INVERTED_ALPHA)
            for x in gaps:
                snapshot.append_color(
                    Gdk.RGBA(0, 0, 0, 1), Graphene.Rect().init(x, middle - 5, GAP, 10)
                )
            snapshot.pop()
        Gtk.Overlay.do_snapshot(self, snapshot)
        if gaps:
            snapshot.pop()
        self._draw_loop(snapshot, left, middle, trough.width)

    def _draw_loop(
        self, snapshot: Gtk.Snapshot, left: float, middle: float, width: int
    ) -> None:
        start, end = self._loop
        if start is None:
            return
        white = Gdk.RGBA(1, 1, 1, 1)
        begin = left + width * start
        finish = left + width * end if end is not None else begin
        snapshot.append_color(
            white,
            Graphene.Rect().init(begin, middle + 5, max(finish - begin, 2), 2),
        )
        for x in {begin, finish}:
            area = Graphene.Rect().init(x - 1.5, middle - 7, 3, 14)
            outline = Gsk.RoundedRect()
            outline.init_from_rect(area, 1.5)
            snapshot.push_rounded_clip(outline)
            snapshot.append_color(white, area)
            snapshot.pop()
