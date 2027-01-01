# SPDX-License-Identifier: GPL-3.0-or-later
"""Assemble the settings pages and detect optional desktop integrations."""

from typing import Any

from gi.repository import Adw, Gtk

from bioscope.external_brightness import (
    SANDBOXED,
    ddcutil_installed,
    monitors_reachable,
)
from bioscope.install import install_ddcutil

from . import preference_rows as rows
from .pip import (
    EXTENSION_URL,
    FOLLOWS_TITLE,
    ExtensionInfo,
    extension_settings,
    find_extension,
)
from .subtitle_preferences import subtitle_groups


def _lock_shape() -> Adw.SwitchRow:
    row = rows.switch("lock-shape", _("Lock Window to Video Shape"))

    def found(info: ExtensionInfo | None) -> None:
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
    switch = rows.switch("external-brightness", title)
    button = Gtk.Button(label=_("Install…"), valign=Gtk.Align.CENTER)
    missing = rows.with_button(
        Adw.ActionRow(title=title, subtitle=_("Needs ddcutil")), button
    )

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

    def install(button: Gtk.Button) -> None:
        if isinstance(window := button.get_root(), Gtk.Window):
            install_ddcutil(window)

    button.connect("clicked", install)
    refresh()
    return switch, missing


def _general() -> tuple[Adw.PreferencesGroup, ...]:
    return (
        rows.group(
            _("Opening Videos"),
            rows.switch(
                "new-windows",
                _("Open Files in New Windows"),
                _("When a video is already playing"),
            ),
            rows.switch(
                "queue-folder",
                _("Queue the Whole Folder"),
                _("Opening one video adds the others next to it"),
            ),
            rows.choice(
                "resume",
                _("Videos Watched Before"),
                {
                    "ask": _("Ask"),
                    "always": _("Resume"),
                    "never": _("Start Again"),
                },
                _("Longer than a minute, and not to the end"),
            ),
            rows.switch(
                "remember-changes",
                _("Remember Changes to Each Video"),
                _("Such as crop, colors and subtitle delay"),
            ),
            rows.switch(
                "reopen-queue",
                _("Reopen Last Videos"),
                _("Brings back the queue when Bioscope starts"),
            ),
            rows.switch(
                "remember-recent",
                _("Keep a Watch History"),
            ),
        ),
        rows.group(_("Window"), _lock_shape()),
    )


def _playback() -> tuple[Adw.PreferencesGroup, ...]:
    return (
        rows.group(
            _("Audio"),
            rows.languages(
                "audio-languages", _("Preferred Languages, Such as “en, pl”")
            ),
            rows.switch(
                "even-loudness",
                _("Even Out Loudness"),
                _("Makes quiet speech louder and loud scenes quieter"),
            ),
        ),
        rows.group(
            _("Video"),
            rows.switch(
                "hardware-decoding",
                _("Hardware Decoding"),
                _("Turn off if videos show glitches"),
            ),
            rows.choice(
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
            rows.switch("screenshot-subtitles", _("Subtitles in Screenshots")),
        ),
    )


def _controls() -> tuple[Adw.PreferencesGroup, ...]:
    return (
        rows.group(
            _("Mouse and Menu"),
            rows.choice(
                "primary-click",
                _("Click"),
                {"none": _("Do Nothing"), "play-pause": _("Play or Pause")},
                _("Double-click is always fullscreen"),
            ),
            rows.choice(
                "secondary-click",
                _("Right Click"),
                {
                    "menu": _("Show Options"),
                    "play-pause": _("Play or Pause"),
                    "none": _("Do Nothing"),
                },
            ),
            rows.choice(
                "profile",
                _("Options Shown"),
                {
                    "Simple": _("Simple"),
                    "Medium": _("Medium"),
                    "Advanced": _("Advanced"),
                },
                _("In the playback options menu"),
            ),
            rows.switch(
                "scroll-gestures",
                _("Scroll on the Video"),
                _(
                    "Sideways to seek, up and down for volume, or for brightness on the right half"
                ),
            ),
            *_external_brightness(),
        ),
        rows.group(
            _("Buttons"),
            rows.choice(
                "seek-buttons",
                _("Seek Buttons"),
                {
                    "auto": _("Hide With a Queue"),
                    "always": _("Always Show"),
                    "never": _("Never Show"),
                },
            ),
            rows.switch(
                "queue-buttons",
                _("Previous and Next Buttons"),
                _("Appear when there is a queue"),
            ),
            rows.switch(
                "skip-button",
                _("Skip Intro Button"),
                _("For episodes with named chapters"),
            ),
        ),
        rows.group(
            _("Seeking"),
            rows.number(
                "seek-step",
                _("Seek Step"),
                (1, 300, 5),
                _("Seconds for the seek buttons and arrow keys"),
            ),
            rows.switch(
                "seek-previews",
                _("Seek Bar Previews"),
                _("Show the frame under the pointer"),
            ),
            rows.switch(
                "chapter-marks",
                _("Chapters on the Seek Bar"),
                _("Small gaps where they start"),
            ),
        ),
    )


def _pip() -> tuple[Adw.PreferencesGroup, ...]:
    placement = rows.group(_("Placement"))

    def show_placement(info: ExtensionInfo | None) -> None:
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

            def open_extension(row: Adw.ButtonRow) -> None:
                if isinstance(window := row.get_root(), Gtk.Window):
                    Gtk.UriLauncher.new(EXTENSION_URL).launch(window, None, None)

            link.connect("activated", open_extension)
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
            rows.switch("always-on-top", _("Always on Top"), settings=settings),
            rows.switch(
                "always-on-all-workspaces", _("On All Workspaces"), settings=settings
            ),
            rows.choice("corner", _("Corner"), corners, settings=settings),
            rows.number(
                "offset", _("Distance From the Edge"), (0, 50, 2), settings=settings
            ),
        ):
            placement.add(row)

    find_extension(show_placement)
    return (
        rows.group(
            _("Picture-in-Picture Window"),
            rows.number(
                "pip-width",
                _("Width"),
                (240, 1200, 20),
                _("Follows the size you last gave the window"),
            ),
            rows.switch("pip-seek-bar", _("Seek Bar")),
            rows.switch(
                "pip-button",
                _("Picture-in-Picture Button"),
                _("In the corner of the normal window"),
            ),
        ),
        placement,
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
                subtitle_groups(),
            ),
        ):
            page = Adw.PreferencesPage(name=name, title=title, icon_name=icon)
            for group in groups:
                page.add(group)
            self.add(page)
