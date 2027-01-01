# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
"""Expose mute and volume controls in a GTK popover."""

from gi.repository import Adw, GObject, Gtk

from bioscope import PREFIX
from bioscope.util.signals import signal

HIGH_VOLUME = 0.7
MEDIUM_VOLUME = 0.3


@Gtk.Template.from_resource(f"{PREFIX}/sound-options.ui")
class SoundOptions(Adw.Bin):
    """A bin containing the volume menu button and its popover."""

    __gtype_name__ = "SoundOptions"

    menu_button: Gtk.MenuButton = Gtk.Template.Child()
    popover: Gtk.Popover = Gtk.Template.Child()
    adjustment: Gtk.Adjustment = Gtk.Template.Child()

    mute = GObject.Property(type=bool, default=True)
    volume = GObject.Property(type=float)

    schedule_volume_change = signal("schedule-volume-change", float)
    schedule_mute_change = signal("schedule-mute-change", bool)

    @Gtk.Template.Callback()
    def _schedule_volume_change(self, adjustment: Gtk.Adjustment, _) -> None:
        self.emit("schedule-volume-change", adjustment.props.value)

    @Gtk.Template.Callback()
    def _schedule_mute_change(self, mute_toggle: Gtk.ToggleButton) -> None:
        self.emit("schedule-mute-change", mute_toggle.get_active())

    @Gtk.Template.Callback()
    def _get_volume_icon(self, _obj: object, mute: bool, volume: float) -> str:
        return (
            "audio-volume-muted-symbolic"
            if mute or round(volume, 2) == 0
            else "audio-volume-high-symbolic"
            if volume > HIGH_VOLUME
            else "audio-volume-medium-symbolic"
            if volume > MEDIUM_VOLUME
            else "audio-volume-low-symbolic"
        )

    @Gtk.Template.Callback()
    def _get_volume_text(self, _obj: object, mute: bool, volume: float) -> str:
        return _("Muted") if mute else f"{volume * 100:.0f}%"
