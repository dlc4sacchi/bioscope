# SPDX-License-Identifier: GPL-3.0-or-later

from collections.abc import Callable
from typing import Any

from gi.repository import Adw, Gio, Gtk, Pango

from bioscope import state_settings
from bioscope.external_brightness import (
    SANDBOXED,
    ddcutil_installed,
    monitors_reachable,
)
from bioscope.install import install_ddcutil

from .pip import EXTENSION_URL, FOLLOWS_TITLE, extension_settings, find_extension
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


def _follow(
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


def _switch(
    key: str, title: str, subtitle: str = "", settings: Gio.Settings = state_settings
) -> Adw.SwitchRow:
    row = Adw.SwitchRow(title=title, subtitle=subtitle)
    settings.bind(key, row, "active", Gio.SettingsBindFlags.DEFAULT)
    return row


def _number(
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


def _choice(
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

    _follow(row, key, show, settings)
    row.connect(
        "notify::selected",
        lambda row, _pspec: settings.set_string(key, values[row.get_selected()]),
    )
    return row


def _languages(key: str, title: str) -> Adw.EntryRow:
    row = Adw.EntryRow(
        title=title,
        show_apply_button=True,
        text=state_settings.get_string(key),
    )
    row.connect(
        "apply", lambda row: state_settings.set_string(key, row.get_text().strip())
    )
    return row


def _percent(key: str, title: str) -> Adw.SpinRow:
    row = Adw.SpinRow.new_with_range(50, 300, 10)
    row.set_title(title)
    row.set_subtitle(_("Percent of the normal size"))
    _follow(
        row, key, lambda row: row.set_value(round(state_settings.get_double(key) * 100))
    )
    row.connect(
        "notify::value",
        lambda row, _pspec: state_settings.set_double(
            key, round(row.get_value()) / 100
        ),
    )
    return row


def _color(key: str, title: str, *, alpha: bool = False) -> Gtk.ColorDialogButton:
    button = Gtk.ColorDialogButton(
        dialog=Gtk.ColorDialog(title=title, with_alpha=alpha),
        valign=Gtk.Align.CENTER,
        tooltip_text=title,
    )
    _follow(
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


def _with(row: Adw.PreferencesRow, button: Gtk.Widget) -> Adw.PreferencesRow:
    row.add_suffix(button)
    return row


def _group(
    title: str, *rows: Gtk.Widget, description: str = ""
) -> Adw.PreferencesGroup:
    group = Adw.PreferencesGroup(title=title, description=description)
    for row in rows:
        group.add(row)
    return group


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
        family = button.get_font_desc().get_family()
        # Displaying the system default must leave the setting empty.
        if family and family != subtitle_font(state_settings):
            state_settings.set_string(key, family)

    _follow(button, key, show)
    _follow(
        reset,
        key,
        lambda reset: reset.set_visible(bool(state_settings.get_string(key))),
    )
    button.connect("notify::font-desc", chosen)
    row = Adw.ActionRow(title=_("Font"), activatable_widget=button)
    row.add_suffix(reset)
    row.add_suffix(button)
    return row


def _lock_shape() -> Adw.SwitchRow:
    row = _switch("lock-shape", _("Lock Window to Video Shape"))

    def found(info: dict | None) -> None:
        able = info is not None and bool(info.get(FOLLOWS_TITLE))
        row.set_sensitive(able)
        row.set_subtitle(
            _("No black bars, unless tiled, maximized or fullscreen")
            if able
            else _("Needs the PiP Corner extension")
        )

    find_extension(found)
    return row


def _external_brightness() -> tuple[Adw.PreferencesRow, ...]:
    """Get the switch, and what is shown in its place while ddcutil is missing."""
    if SANDBOXED:
        return ()
    title = _("Brightness of External Monitors")
    switch = _switch("external-brightness", title)
    button = Gtk.Button(label=_("Install…"), valign=Gtk.Align.CENTER)
    missing = _with(Adw.ActionRow(title=title, subtitle=_("Needs ddcutil")), button)

    def refresh(*_args: Any) -> None:
        installed = ddcutil_installed()
        switch.set_visible(installed)
        missing.set_visible(not installed)
        if installed:
            switch.set_subtitle(
                _("Changed with ddcutil")
                if monitors_reachable()
                else _("No monitor access. Try restarting the computer.")
            )

    def on_state_changed(row: Gtk.Widget, previous: Gtk.StateFlags) -> None:
        # The software manager may have installed ddcutil while we were away.
        backdrop = Gtk.StateFlags.BACKDROP
        if previous & backdrop and not row.get_state_flags() & backdrop:
            refresh()

    missing.connect("state-flags-changed", on_state_changed)
    missing.connect("map", refresh)
    button.connect("clicked", lambda button: install_ddcutil(button.get_root()))
    refresh()
    return switch, missing


def _general() -> tuple[Adw.PreferencesGroup, ...]:
    return (
        _group(
            _("Opening Videos"),
            _switch(
                "new-windows",
                _("Open Files in New Windows"),
                _("When a video is already playing"),
            ),
            _switch(
                "queue-folder",
                _("Queue the Whole Folder"),
                _("Opening one video adds the others next to it"),
            ),
            _choice(
                "resume",
                _("Videos Watched Before"),
                {
                    "ask": _("Ask"),
                    "always": _("Resume"),
                    "never": _("Start Again"),
                },
                _("Longer than a minute, and not to the end"),
            ),
            _switch(
                "remember-changes",
                _("Remember Changes to Each Video"),
                _("Such as crop, colors and subtitle delay"),
            ),
            _switch(
                "reopen-queue",
                _("Reopen Last Videos"),
                _("Brings back the queue when Bioscope starts"),
            ),
            _switch(
                "remember-recent",
                _("Keep a Watch History"),
            ),
        ),
        _group(_("Window"), _lock_shape()),
    )


def _playback() -> tuple[Adw.PreferencesGroup, ...]:
    return (
        _group(
            _("Audio"),
            _languages("audio-languages", _("Preferred Languages, Such as “en, pl”")),
            _switch(
                "even-loudness",
                _("Even Out Loudness"),
                _("Makes quiet speech louder and loud scenes quieter"),
            ),
        ),
        _group(
            _("Video"),
            _switch(
                "hardware-decoding",
                _("Hardware Decoding"),
                _("Turn off if videos show glitches"),
            ),
            _choice(
                "web-quality",
                _("Quality of Web Videos"),
                {
                    "screen": _("Match Screen"),
                    "best": _("Best"),
                    "1080": _("1080p"),
                    "720": _("720p"),
                    "480": _("480p"),
                },
                _("Lower ones start faster"),
            ),
            _switch("screenshot-subtitles", _("Subtitles in Screenshots")),
        ),
    )


def _controls() -> tuple[Adw.PreferencesGroup, ...]:
    return (
        _group(
            _("Mouse and Menu"),
            _choice(
                "primary-click",
                _("Click"),
                {"none": _("Do Nothing"), "play-pause": _("Play or Pause")},
                _("Double-click is always fullscreen"),
            ),
            _choice(
                "secondary-click",
                _("Right Click"),
                {
                    "menu": _("Show Options"),
                    "play-pause": _("Play or Pause"),
                    "none": _("Do Nothing"),
                },
            ),
            _choice(
                "profile",
                _("Options Shown"),
                {
                    "Simple": _("Simple"),
                    "Medium": _("Medium"),
                    "Advanced": _("Advanced"),
                },
                _("In the playback options menu"),
            ),
            _switch(
                "scroll-gestures",
                _("Scroll on the Video"),
                _(
                    "Sideways to seek, up and down for volume, or for brightness on the right half"
                ),
            ),
            *_external_brightness(),
        ),
        _group(
            _("Buttons"),
            _choice(
                "seek-buttons",
                _("Seek Buttons"),
                {
                    "auto": _("Hide With a Queue"),
                    "always": _("Always Show"),
                    "never": _("Never Show"),
                },
            ),
            _switch(
                "queue-buttons",
                _("Previous and Next Buttons"),
                _("Appear when there is a queue"),
            ),
            _switch(
                "skip-button",
                _("Skip Intro Button"),
                _("For episodes with named chapters"),
            ),
        ),
        _group(
            _("Seeking"),
            _number(
                "seek-step",
                _("Seek Step"),
                (1, 300, 5),
                _("Seconds for the seek buttons and arrow keys"),
            ),
            _switch(
                "seek-previews",
                _("Seek Bar Previews"),
                _("Show the frame under the pointer"),
            ),
            _switch(
                "chapter-marks",
                _("Chapters on the Seek Bar"),
                _("Small gaps where they start"),
            ),
        ),
    )


def _pip() -> tuple[Adw.PreferencesGroup, ...]:
    placement = _group(_("Placement"))

    def show_placement(info: dict | None) -> None:
        settings = extension_settings(info) if info else None
        if settings is None:
            placement.set_description(
                _(
                    "GNOME needs an extension to keep windows on top, "
                    "on all workspaces or in a corner"
                )
            )
            link = Adw.ButtonRow(
                title=_("Get PiP Corner"),
                end_icon_name="adw-external-link-symbolic",
            )
            link.connect(
                "activated",
                lambda row: Gtk.UriLauncher.new(EXTENSION_URL).launch(
                    row.get_root(), None, None
                ),
            )
            placement.add(link)
            return

        placement.set_description(
            _("Shared with other apps through the PiP Corner extension")
        )
        corners = {
            "top-left": _("Top Left"),
            "top-right": _("Top Right"),
            "bottom-left": _("Bottom Left"),
            "bottom-right": _("Bottom Right"),
        }
        for row in (
            _switch("always-on-top", _("Always on Top"), settings=settings),
            _switch(
                "always-on-all-workspaces", _("On All Workspaces"), settings=settings
            ),
            _choice("corner", _("Corner"), corners, settings=settings),
            _number(
                "offset", _("Distance From the Edge"), (0, 50, 2), settings=settings
            ),
        ):
            placement.add(row)

    find_extension(show_placement)
    return (
        _group(
            _("Picture-in-Picture Window"),
            _number(
                "pip-width",
                _("Width"),
                (240, 1200, 20),
                _("Follows the size you last gave the window"),
            ),
            _switch("pip-seek-bar", _("Seek Bar")),
            _switch(
                "pip-button",
                _("Picture-in-Picture Button"),
                _("In the corner of the normal window"),
            ),
        ),
        placement,
    )


def _subtitles() -> tuple[Adw.PreferencesGroup, ...]:
    button = _color("subtitle-color", _("Color"))
    color = Adw.ActionRow(title=_("Color"), activatable_widget=button)
    color.add_suffix(button)
    shadow = _with(
        _number("subtitle-shadow", _("Shadow"), (0, 10, 0.5)),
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
        _group(_("Appearance"), SubtitlePreview()),
        _group(
            "",
            _font_row(),
            _percent("subtitle-scale", _("Size")),
            color,
            _with(
                _number(
                    "subtitle-outline",
                    _("Outline"),
                    (0, 10, 0.5),
                    _("The border around each letter"),
                ),
                _color("subtitle-outline-color", _("Outline Color")),
            ),
            shadow,
            _with(
                _switch(
                    "subtitle-background",
                    _("Background"),
                    _("A box instead of the shadow"),
                ),
                _color("subtitle-background-color", _("Background Color"), alpha=True),
            ),
            _switch("subtitle-bold", _("Bold")),
            _switch("subtitle-italic", _("Italic")),
            _number("subtitle-spacing", _("Letter Spacing"), (0, 10, 0.5)),
        ),
        _group(
            "",
            _choice(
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
        _group(
            _("Language"),
            _switch("show-subtitles", _("Show Subtitles When Available")),
            _languages(
                "subtitle-languages", _("Preferred Languages, Such as “en, pl”")
            ),
        ),
    )


class Preferences(Adw.PreferencesDialog):
    """Settings that stay between videos. Per-video controls live in Playback Options."""

    __gtype_name__ = "BioscopePreferences"

    def __init__(self) -> None:
        super().__init__(
            title=_("Preferences"),
            content_width=900,
            content_height=740,
            search_enabled=True,
        )
        for name, title, icon, groups in (
            ("general", _("General"), "preferences-system-symbolic", _general()),
            (
                "playback",
                _("Playback"),
                "media-playback-start-symbolic",
                _playback(),
            ),
            ("controls", _("Controls"), "input-mouse-symbolic", _controls()),
            ("pip", _("PiP"), "picture-in-picture-symbolic", _pip()),
            (
                "subtitles",
                _("Subtitles"),
                "media-view-subtitles-symbolic",
                _subtitles(),
            ),
        ):
            page = Adw.PreferencesPage(name=name, title=title, icon_name=icon)
            for group in groups:
                page.add(group)
            self.add(page)
