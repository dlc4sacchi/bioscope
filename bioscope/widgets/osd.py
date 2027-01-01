# SPDX-License-Identifier: GPL-3.0-or-later
"""Feedback that briefly shows on the video."""

from typing import Any

from gi.repository import Adw, Gtk

from bioscope.util.source import SourceId

SHOWN_FOR = 1100

# Bigger steps than this, from a key or a wheel, glide to the new level
JUMP = 0.03

# In lower windows the bar has to fit between the controls
ROOMY_HEIGHT = 340
MARGINS = (6, 6)
TIGHT_MARGINS = (46, 88)


def _overlaid[T: Gtk.Widget](widget: T, *classes: str) -> T:
    """Style a widget like the controls on the video."""
    for name in ("overlaid", *classes):
        widget.add_css_class(name)
    return widget


class _Feedback(Gtk.Revealer):
    """Shows up for a moment."""

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(
            transition_type=Gtk.RevealerTransitionType.CROSSFADE,
            transition_duration=150,
            can_target=False,
            **kwargs,
        )
        self._hide_source = SourceId()

    def _show_briefly(self) -> None:
        self.set_reveal_child(True)
        self._hide_source.add_timeout(SHOWN_FOR, lambda: self.set_reveal_child(False))

    def teardown(self) -> None:
        self._hide_source.remove()


class Osd(_Feedback):
    """A line at the top that confirms a change made with the keyboard or a gesture."""

    __gtype_name__ = "Osd"

    def __init__(self) -> None:
        super().__init__(halign=Gtk.Align.CENTER, valign=Gtk.Align.START, margin_top=56)
        self._icon = _overlaid(Gtk.Image())
        self._label = _overlaid(Gtk.Label(), "numeric", "heading")
        box = Gtk.Box(spacing=10)
        box.add_css_class("feedback")
        box.append(self._icon)
        box.append(self._label)
        self.set_child(box)

    def show_message(self, icon: str, text: str) -> None:
        self._icon.set_from_icon_name(icon)
        self._label.set_label(text)
        self._show_briefly()


class SideLevel(_Feedback):
    """An upright level at one side of the video, where the fingers change it."""

    __gtype_name__ = "SideLevel"

    def __init__(self, side: Gtk.PositionType) -> None:
        # The sides stay the same in right-to-left languages, like the gesture
        starts_left = Gtk.Widget.get_default_direction() != Gtk.TextDirection.RTL
        at_start = (side == Gtk.PositionType.LEFT) == starts_left
        super().__init__(
            halign=Gtk.Align.START if at_start else Gtk.Align.END,
            margin_start=24,
            margin_end=24,
        )
        self._bar = Gtk.ProgressBar(
            orientation=Gtk.Orientation.VERTICAL,
            inverted=True,
            vexpand=True,
            halign=Gtk.Align.CENTER,
        )
        self._icon = _overlaid(Gtk.Image())
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.add_css_class("feedback")
        box.append(self._bar)
        box.append(self._icon)
        self.set_child(
            Adw.Clamp(
                orientation=Gtk.Orientation.VERTICAL,
                maximum_size=180,
                tightening_threshold=180,
                child=box,
            )
        )
        self._glide = Adw.TimedAnimation(
            widget=self._bar,
            duration=120,
            target=Adw.PropertyAnimationTarget.new(self._bar, "fraction"),
        )

    def show_level(self, icon: str, level: float) -> None:
        self._icon.set_from_icon_name(icon)
        parent = self.get_parent()
        roomy = parent is not None and parent.get_height() >= ROOMY_HEIGHT
        top, bottom = MARGINS if roomy else TIGHT_MARGINS
        self.set_margin_top(top)
        self.set_margin_bottom(bottom)

        now = self._bar.get_fraction()
        self._glide.pause()
        if self.get_child_revealed() and abs(level - now) > JUMP:
            self._glide.set_value_from(now)
            self._glide.set_value_to(level)
            self._glide.play()
        else:
            self._bar.set_fraction(level)
        self._show_briefly()

    def teardown(self) -> None:
        self._glide.pause()
        super().teardown()
