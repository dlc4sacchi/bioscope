# SPDX-License-Identifier: GPL-3.0-or-later
"""Subtitle style, preview, font selection and reset controls."""

from typing import Any

from gi.repository import Adw, Gio, Gtk, Pango

from bioscope import state_settings

from . import preference_rows as rows
from .player_settings import subtitle_color, subtitle_font
from .subtitle_preview import SubtitlePreview

SUBTITLE_LOOK = (
    "style",
    "font",
    "scale",
    "bold",
    "italic",
    "spacing",
    "color",
    "outline",
    "outline-color",
    "shadow",
    "shadow-color",
    "background",
    "background-color",
)


def _percent(key: str, title: str) -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(50, 300, 10)
    row.set_title(title)
    row.set_subtitle(_("Percent of the normal size"))
    rows.follow(
        row, key, lambda row: row.set_value(round(state_settings.get_double(key) * 100))
    )

    def save(row: Adw.SpinRow, _pspec: object) -> None:
        state_settings.set_double(key, round(row.get_value()) / 100)

    row.connect("notify::value", save)
    return row


def _color(key: str, title: str, *, alpha: bool = False) -> Gtk.ColorDialogButton:
    button = Gtk.ColorDialogButton(
        dialog=Gtk.ColorDialog(title=title, with_alpha=alpha),
        valign=Gtk.Align.CENTER,
        tooltip_text=title,
    )
    rows.follow(
        button, key, lambda button: button.set_rgba(subtitle_color(state_settings, key))
    )

    def changed(button: Gtk.ColorDialogButton, _pspec: Any) -> None:
        color = button.get_rgba()
        parts = [color.red, color.green, color.blue]
        if alpha:
            parts.insert(0, color.alpha)
        state_settings.set_string(
            key, "#" + "".join(f"{round(part * 255):02X}" for part in parts)
        )

    button.connect("notify::rgba", changed)
    return button


def _font_row() -> Adw.ActionRow:
    key = "subtitle-font"
    button = Gtk.FontDialogButton(
        dialog=Gtk.FontDialog(), level=Gtk.FontLevel.FAMILY, valign=Gtk.Align.CENTER
    )
    reset = Gtk.Button(
        icon_name="edit-undo-symbolic", tooltip_text=_("Reset"), valign=Gtk.Align.CENTER
    )
    reset.add_css_class("flat")
    reset.connect("clicked", lambda *_: state_settings.reset(key))

    def show(button: Gtk.FontDialogButton) -> None:
        font = Pango.FontDescription()
        font.set_family(subtitle_font(state_settings))
        button.set_font_desc(font)

    def chosen(button: Gtk.FontDialogButton, _pspec: Any) -> None:
        description = button.get_font_desc()
        family = description and description.get_family()
        # Displaying the system default must leave the setting empty.
        if family and family != subtitle_font(state_settings):
            state_settings.set_string(key, family)

    rows.follow(button, key, show)
    rows.follow(
        reset,
        key,
        lambda reset: reset.set_visible(bool(state_settings.get_string(key))),
    )
    button.connect("notify::font-desc", chosen)
    row = Adw.ActionRow(title=_("Font"), activatable_widget=button)
    row.add_suffix(reset)
    row.add_suffix(button)
    return row


def subtitle_groups() -> tuple[Adw.PreferencesGroup, ...]:
    button = _color("subtitle-color", _("Color"))
    color = Adw.ActionRow(title=_("Color"), activatable_widget=button)
    color.add_suffix(button)
    shadow = rows.with_button(
        rows.number("subtitle-shadow", _("Shadow"), (0, 10, 0.5)),
        _color("subtitle-shadow-color", _("Shadow Color"), alpha=True),
    )
    state_settings.bind(
        "subtitle-background",
        shadow,
        "sensitive",
        Gio.SettingsBindFlags.GET
        | Gio.SettingsBindFlags.NO_SENSITIVITY
        | Gio.SettingsBindFlags.INVERT_BOOLEAN,
    )
    reset = Adw.ButtonRow(title=_("Reset Appearance"))

    def reset_all(_row: Adw.ButtonRow) -> None:
        for name in SUBTITLE_LOOK:
            state_settings.reset(f"subtitle-{name}")

    reset.connect("activated", reset_all)
    return (
        rows.group(_("Appearance"), SubtitlePreview()),
        rows.group(
            "",
            _font_row(),
            _percent("subtitle-scale", _("Size")),
            color,
            rows.with_button(
                rows.number(
                    "subtitle-outline",
                    _("Outline"),
                    (0, 10, 0.5),
                    _("The border around each letter"),
                ),
                _color("subtitle-outline-color", _("Outline Color")),
            ),
            shadow,
            rows.with_button(
                rows.switch(
                    "subtitle-background",
                    _("Background"),
                    _("A box instead of the shadow"),
                ),
                _color("subtitle-background-color", _("Background Color"), alpha=True),
            ),
            rows.switch("subtitle-bold", _("Bold")),
            rows.switch("subtitle-italic", _("Italic")),
            rows.number("subtitle-spacing", _("Letter Spacing"), (0, 10, 0.5)),
        ),
        rows.group(
            "",
            rows.choice(
                "subtitle-style",
                _("Subtitles With Their Own Look"),
                {
                    "keep": _("Keep It"),
                    "force": _("My Font and Colors"),
                    "strip": _("Plain, Mine Everywhere"),
                },
                _("Those made of pictures, as on discs, always keep it"),
            ),
            reset,
        ),
        rows.group(
            _("Language"),
            rows.switch("show-subtitles", _("Show Subtitles When Available")),
            rows.languages(
                "subtitle-languages", _("Preferred Languages, Such as “en, pl”")
            ),
        ),
    )
