# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Coordinate control visibility, pointer activity and buffering feedback."""

from typing import TYPE_CHECKING

from gi.repository import Adw, Gtk

from bioscope.util.source import SourceId

if TYPE_CHECKING:
    from .window import Window


class Overlays:
    """Show controls on activity and hide them when playback can continue unaided."""

    def __init__(self, window: "Window") -> None:
        self._window = window
        self.overlay_widgets = (
            window.shade,
            window.toolbar_clamp,
            window.header_handle_start,
            window.header_handle_end,
        )
        self.overlay_menu_buttons = (
            window.video_primary_menu_button,
            window.options.menu_button,
            window.sound_options.menu_button,
            window.queue_button,
        )
        self.spinner = window.spinner
        self._hide_overlays_source = SourceId()
        self._buffering_source = SourceId()
        self._prev_motion_xy = (None, None)
        window.connect("notify::is-active", self._on_active_changed)
        self._animations: dict[Gtk.Widget, Adw.Animation] = {}
        self.overlay_motions: list[Gtk.EventControllerMotion] = []
        for widget in (
            window.controls_box,
            window.bottom_overlay_box,
            window.header_start,
            window.header_end,
        ):
            widget.add_controller(controller := Gtk.EventControllerMotion())
            self.overlay_motions.append(controller)

    def reset(self) -> None:
        self._hide_overlays_source.remove()
        self._buffering_source.remove()
        self._window.set_cursor_from_name(None)
        self._prev_motion_xy = (None, None)
        self.hide(self.spinner)

    def buffering(self, active: bool) -> None:
        if active:
            self._buffering_source.ensure_timeout(
                1000, lambda: self.reveal(self.spinner)
            )
        else:
            self._buffering_source.remove()
            self.hide(self.spinner)

    def _set_overlay_revealed(self, widget: Gtk.Widget, reveal: bool) -> None:
        if animation := self._animations.get(widget):
            if widget.props.can_target == reveal:
                return
            if animation.props.state == Adw.AnimationState.PLAYING:
                animation.pause()
        self._animations[widget] = Adw.TimedAnimation.new(
            widget,
            widget.props.opacity,
            int(reveal),
            250,
            Adw.PropertyAnimationTarget.new(widget, "opacity"),
        )

        widget.props.can_target = reveal
        self._animations[widget].play()

    def reveal(self, widget: Gtk.Widget) -> None:
        self._set_overlay_revealed(widget, True)

    def hide(self, widget: Gtk.Widget) -> None:
        self._set_overlay_revealed(widget, False)

    def _hide_overlays(self) -> None:
        if (
            any(motion.props.contains_pointer for motion in self.overlay_motions)
            or any(button.props.active for button in self.overlay_menu_buttons)
            or self._window.options.context_menu.get_mapped()
            or not self._window.has_video
            or self._window.session.at_end
            or self._window.resume_prompt.shown
            or self._window.seeking.held
        ):
            return
        self._window.seeking.hide_preview()
        for widget in self.overlay_widgets:
            self.hide(widget)
        self._window.tracks.place_subtitles()

        if self._window.is_active() and self._window.overlay_motion.contains_pointer():
            self._window.set_cursor_from_name("none")

    def _on_active_changed(self, window: "Window", *_args: object) -> None:
        if not window.is_active():
            window.set_cursor_from_name(None)
            self._hide_overlays()

    def motion(self, x: float | None = None, y: float | None = None) -> None:
        if None not in (x, y):
            if (x, y) == self._prev_motion_xy:
                return

            self._prev_motion_xy = (x, y)

        self._window.set_cursor_from_name(None)

        for widget in self.overlay_widgets:
            self.reveal(widget)
        self._window.tracks.place_subtitles()

        self._hide_overlays_source.add_timeout(2000, self._hide_overlays)

    @property
    def pointer(self) -> tuple[float, float]:
        x, y = self._prev_motion_xy
        return x or 0, y or 0
