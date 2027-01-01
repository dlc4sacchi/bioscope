# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Keep audio, timestamps and transport controls in sync with playback."""

from gettext import ngettext
from typing import TYPE_CHECKING

from gi.repository import Gio, GLib, Gtk

import bioscope
from bioscope import state_settings
from bioscope.util.source import SourceId
from bioscope.utils import lookup_action, nanoseconds_to_timestamp

from .player_settings import apply_setting

if TYPE_CHECKING:
    from .window import Window


def update_buttons(window: "Window") -> None:
    """Show the buttons over the video that fit the queue and the settings."""
    several = len(window.queue) > 1
    small = window.pip.active
    for button in (window.previous_button, window.next_button):
        button.set_visible(
            not small and several and state_settings.get_boolean("queue-buttons")
        )
    shown = state_settings.get_string("seek-buttons")
    step = state_settings.get_int("seek-step")
    for button, icon, fallback, label in (
        (
            window.backwards_button,
            "skip-backwards-10",
            "media-seek-backward-symbolic",
            ngettext("Go Back {} Second", "Go Back {} Seconds", step),
        ),
        (
            window.forwards_button,
            "skip-forward-10",
            "media-seek-forward-symbolic",
            ngettext("Go Forward {} Second", "Go Forward {} Seconds", step),
        ),
    ):
        button.set_visible(
            not small and (shown == "always" or (shown != "never" and not several))
        )
        # The icons have the number in them
        button.set_icon_name(icon if step == 10 else fallback)
        text = label.format(step)
        button.set_tooltip_text(text)
        button.update_property((Gtk.AccessibleProperty.LABEL,), (text,))

    for widget in (
        window.fullscreen_button,
        window.video_primary_menu_button,
        window.title_row,
        window.timestamp_box,
    ):
        widget.set_visible(not small)
    window.pip_button.set_visible(small or state_settings.get_boolean("pip-button"))
    window.pip_button.set_tooltip_text(
        _("Back to Window") if small else _("Picture-in-Picture")
    )
    window.seek_overlay.set_visible(
        not small or state_settings.get_boolean("pip-seek-bar")
    )
    if action := lookup_action(window, "show-queue"):
        action.set_enabled(bool(window.queue) and not small)
    window.chapter_controls.update_skip_button()


class Audio:
    """Synchronize rate, volume and mute with the current player."""

    def __init__(self, window: "Window") -> None:
        self.play = window.play
        self.playback_state = window.playback_state
        self.sound_options = window.sound_options
        self.osd = window.osd
        self.level_osd = window.volume_osd
        self._toast = window.queue_controls.show_toast
        self._checked_sound = False
        self._sound_source = SourceId()
        self._sound_warning = None
        self.volume_source = SourceId()

    def reset(self) -> None:
        self._sound_source.remove()
        if self._sound_warning:
            self._sound_warning.dismiss()
            self._sound_warning = None
        self._checked_sound = False

    def check_sound_later(self) -> None:
        """Wait for playback so the message never covers the resume buttons."""
        if self._checked_sound:
            return

        def check() -> None:
            self._checked_sound = True
            if self.play.get_option("current-ao") == "null":
                self._sound_warning = self._toast(_("No sound output available"))

        self._sound_source.ensure_timeout(1500, check)

    def teardown(self) -> None:
        self.reset()
        self.volume_source.remove()

    def set_rate(self, rate: float) -> None:
        """Set the playback rate."""
        if rate == self.playback_state.rate:
            return

        self.play.rate = self.playback_state.set_rate(rate)

    def step_rate(self, step: int) -> None:
        self.set_rate(self.playback_state.get_next_step_rate(step))
        self.osd.show_message("speedometer3", f"{self.playback_state.rate:g}×")

    @property
    def level(self) -> float:
        """The volume that can be heard, from 0 to 1."""
        return 0.0 if self.playback_state.mute else self.playback_state.volume

    def set_level(self, volume: float) -> None:
        self.playback_state.mute = False
        self.play.set_volume(volume)
        self._show_volume()

    def step_volume(self, step: float) -> None:
        self.set_level(max(0.0, min(1.0, self.playback_state.volume + step)))

    def _show_volume(self) -> None:
        self.level_osd.show_level(
            self.sound_options.menu_button.get_icon_name()
            or "audio-volume-muted-symbolic",
            self.level,
        )

    def toggle_mute(self) -> None:
        self.playback_state.toggle_mute()
        self._show_volume()

    def on_volume_changed(self, _obj: object, vol: float) -> None:
        if self.playback_state.volume == vol:
            return

        self.playback_state.volume = vol
        self.sound_options.adjustment.props.value = vol

        def save_volume() -> None:
            state_settings.set_double("volume", round(vol, 2))

        self.volume_source.add_timeout(500, save_volume)

    def on_mute_changed(self, *_args: object) -> None:
        self.play.mute = self.playback_state.mute


class Timestamps:
    """Render the current position and the selected end-time format."""

    def __init__(self, window: "Window") -> None:
        self.playback_state = window.playback_state
        self.position_label = window.position_label
        self.end_timestamp_button = window.end_timestamp_button
        self.seek_scale = window.seek_scale
        self.chapter_controls = window.chapter_controls

    def on_end_timestamp_type_changed(self, *_args: object) -> None:
        bioscope.end_timestamp_type = state_settings.get_enum("end-timestamp-type")
        self.set_end_timestamp_label(
            self.playback_state.position, self.playback_state.get_duration()
        )

    def set_end_timestamp_label(self, pos: int, dur: int | None) -> None:
        label = ""
        if dur is not None:
            if bioscope.end_timestamp_type == 1:
                label = "-" + nanoseconds_to_timestamp(dur - pos)
            else:
                label = nanoseconds_to_timestamp(dur)
        self.end_timestamp_button.props.label = label

    def show_time(self, pos: int) -> None:
        """Show a position, and the chapter it is in."""
        dur = self.playback_state.get_duration()
        text = nanoseconds_to_timestamp(pos)
        self.chapter_controls.show(pos)
        if text == self.position_label.props.label:
            return
        self.position_label.props.label = text
        self.set_end_timestamp_label(pos, dur)
        if dur:
            self.seek_scale.update_property(
                (Gtk.AccessibleProperty.VALUE_TEXT,),
                (_("{} of {}").format(text, nanoseconds_to_timestamp(dur)),),
            )


def update_queue(window: "Window") -> None:
    several = len(window.queue) > 1
    window.queue_button.set_visible(several)
    update_buttons(window)
    for name, enabled in (
        ("clear-queue", len(window.queue) > 0),
        ("next-video", window.queue_controls.next_entry is not None),
        ("previous-video", several),
        ("undo-queue", window.queue.can_undo),
    ):
        if action := lookup_action(window, name):
            action.set_enabled(enabled)
    if action := lookup_action(window, "toggle-shuffle"):
        action.set_state(GLib.Variant.new_boolean(window.queue.shuffled))


def on_setting_changed(window: "Window", settings: Gio.Settings, key: str) -> None:
    match key:
        case (
            "seek-buttons"
            | "seek-step"
            | "queue-buttons"
            | "pip-button"
            | "pip-seek-bar"
        ):
            update_buttons(window)
        case "skip-button":
            window.chapter_controls.update_skip_button()
        case "external-brightness":
            window.brightness.external.read()
        case "chapter-marks":
            window.chapter_controls.show_marks()
        case "lock-shape":
            window.shape.publish()

        case _:
            apply_setting(window.play, settings, key)
