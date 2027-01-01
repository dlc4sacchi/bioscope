# SPDX-License-Identifier: GPL-3.0-or-later
"""Build and bind the controls shared by preference pages."""

from collections.abc import Callable
from typing import Any

from gi.repository import Adw, Gio, Gtk

from bioscope import state_settings


def follow(
    widget: Gtk.Widget,
    key: str,
    show: Callable[[Any], None],
    settings: Gio.Settings = state_settings,
) -> None:
    """Show a setting now and when it changes. `show` must not refer to the widget."""
    reference = widget.weak_ref()

    def changed(*_args: Any) -> None:
        if (target := reference()) is not None:
            show(target)

    handler = settings.connect(f"changed::{key}", changed)
    widget.weak_ref(lambda: settings.disconnect(handler))
    show(widget)


def switch(
    key: str, title: str, subtitle: str = "", settings: Gio.Settings = state_settings
) -> Adw.SwitchRow:
    row = Adw.SwitchRow(title=title, subtitle=subtitle)
    settings.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)
    return row


def number(
    key: str,
    title: str,
    limits: tuple[float, float, float],
    subtitle: str = "",
    settings: Gio.Settings = state_settings,
) -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(*limits)
    row.set_title(title)
    row.set_subtitle(subtitle)
    settings.bind(key, row, "value", Gio.SettingsBindFlags.DEFAULT)
    return row


def choice(
    key: str,
    title: str,
    options: dict[str, str],
    subtitle: str = "",
    settings: Gio.Settings = state_settings,
) -> Adw.ComboRow:
    values = list(options)
    row = Adw.ComboRow(
        title=title,
        subtitle=subtitle,
        model=Gtk.StringList.new(list(options.values())),
    )

    def show(row: Adw.ComboRow) -> None:
        current = settings.get_string(key)
        row.set_selected(values.index(current) if current in values else 0)

    follow(row, key, show, settings)

    def selected(row: Adw.ComboRow, _pspec: object) -> None:
        index = row.get_selected()
        if 0 <= index < len(values):
            settings.set_string(key, values[index])

    row.connect("notify::selected", selected)
    return row


def languages(key: str, title: str) -> Adw.EntryRow:
    row = Adw.EntryRow(
        title=title,
        show_apply_button=True,
        text=state_settings.get_string(key),
    )

    def apply(row: Adw.EntryRow) -> None:
        state_settings.set_string(key, row.get_text().strip())

    row.connect("apply", apply)
    return row


def with_button(row: Adw.ActionRow, button: Gtk.Widget) -> Adw.ActionRow:
    row.add_suffix(button)
    return row


def group(title: str, *rows: Gtk.Widget, description: str = "") -> Adw.PreferencesGroup:
    group = Adw.PreferencesGroup(title=title, description=description)
    for row in rows:
        group.add(row)
    return group
