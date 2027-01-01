# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Register window actions and enable shortcuts according to focus."""

from collections.abc import Callable, Sequence
from functools import partial
from typing import TYPE_CHECKING

from gi.repository import Gio, GLib, Gtk

from bioscope import state_settings, system
from bioscope.utils import lookup_action

from . import dialogs

if TYPE_CHECKING:
    from .window import Window

MOUSE_BACK = 8
MOUSE_FORWARD = 9


def create_actions(window: "Window") -> None:
    plain: dict[str, Sequence[str]] = {}

    def add(
        name: str,
        callback: Callable[[], object],
        shortcuts: Sequence[str] | None = None,
    ) -> Gio.SimpleAction:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", lambda *_: callback())
        window.add_action(action)

        if shortcuts and (app := window.props.application):
            if system == "Darwin":
                shortcuts = tuple(s.replace("<primary>", "<meta>") for s in shortcuts)

            if (
                not app.get_active_window()
                or app.get_active_window() == window
                or all("<" in s for s in shortcuts)
            ):
                app.set_accels_for_action(f"win.{name}", shortcuts)
            if not all("<" in shortcut for shortcut in shortcuts):
                plain[name] = shortcuts

        return action

    def _set_plain_shortcuts(*_args: object) -> None:
        """Turn the shortcuts without a modifier key on or off."""
        if not (app := window.props.application):
            return
        if not window.is_active():
            return
        enabled = window.props.visible_dialog is None and not any(
            p.get_mapped() for p in popovers
        )
        for name, shortcuts in plain.items():
            active = [s for s in shortcuts if enabled or "<" in s]
            app.set_accels_for_action(f"win.{name}", active)

    # Panels and dialogs need the arrow keys, space, Escape and letters for themselves
    popovers = tuple(
        p
        for p in (
            window.queue_panel,
            *window.options.popovers,
            window.sound_options.popover,
            window.video_primary_menu_button.get_popover(),
            window.placeholder_primary_menu_button.get_popover(),
        )
        if p is not None
    )
    for popover in popovers:
        popover.connect("map", _set_plain_shortcuts)
        popover.connect("unmap", _set_plain_shortcuts)
    window.connect("notify::visible-dialog", _set_plain_shortcuts)
    window.connect("notify::is-active", _set_plain_shortcuts)

    add(
        "close-window",
        window.close,
        ("<primary>w", "q"),
    )

    add(
        "about",
        partial(dialogs.present_about_dialog, window),
    )

    add(
        "preferences",
        partial(dialogs.present_preferences, window),
        ("<primary>comma",),
    )
    add(
        "subtitle-style",
        lambda: dialogs.present_preferences(window, "subtitles"),
    )

    add(
        "media-information",
        partial(dialogs.show_media_details, window),
        ("<primary>i",),
    )

    add("cycle-repeat", window.queue_controls.cycle_repeat)
    add("undo-queue", window.queue_controls.undo_queue, ("<primary>z",))
    add("clear-queue", window.queue_controls.clear_queue)
    add(
        "next-video",
        window.queue_controls.play_next,
        ("<primary>Right", "n"),
    )
    add(
        "previous-video",
        window.queue_controls.play_previous,
        ("<primary>Left", "b"),
    )
    add(
        "add-to-queue",
        lambda: window.add_to_queue_dialog.open_multiple(
            window, None, partial(dialogs.on_add_to_queue, window)
        ),
        ("<primary><shift>o",),
    )
    shuffle_action = Gio.SimpleAction.new_stateful(
        "toggle-shuffle", None, GLib.Variant.new_boolean(False)
    )
    shuffle_action.connect(
        "activate", lambda *_: window.queue.set_shuffled(not window.queue.shuffled)
    )
    window.add_action(shuffle_action)

    add("toggle-pip", window.pip.toggle, ("i",))
    add("loop-part", window.loop.cycle, ("l",))
    add(
        "previous-frame",
        lambda: window.session.step_frame("frame-back-step"),
        ("comma",),
    )
    add("next-frame", lambda: window.session.step_frame("frame-step"), ("period",))
    add("toggle-subtitles", window.tracks.toggle_subtitles, ("c",))
    add("subtitles-earlier", lambda: window.tracks.shift_subtitles(-100), ("z",))
    add("subtitles-later", lambda: window.tracks.shift_subtitles(100), ("x",))

    add("next-subtitles", lambda: window.tracks.step_subtitles(1), ("v",))
    add(
        "previous-subtitles",
        lambda: window.tracks.step_subtitles(-1),
        ("<shift>v",),
    )
    add(
        "next-second-subtitles",
        window.tracks.step_second_subtitles,
        ("u",),
    )
    add("next-audio", lambda: window.tracks.step_audio(1), ("a",))
    add("previous-audio", lambda: window.tracks.step_audio(-1), ("<shift>a",))

    # The same keys as in mpv
    for color, less, more in (
        ("contrast", "1", "2"),
        ("brightness", "3", "4"),
        ("gamma", "5", "6"),
        ("saturation", "7", "8"),
    ):
        for name, key, step in (("less", less, -5), ("more", more, 5)):
            add(
                f"{name}-{color}",
                partial(window.changes.step_color, color, step),
                (key,),
            )
    add(
        "zoom-in",
        lambda: window.changes.zoom_by(0.1),
        ("plus", "equal", "KP_Add"),
    )
    add("zoom-out", lambda: window.changes.zoom_by(-0.1), ("minus", "KP_Subtract"))
    add("reset-zoom", window.changes.reset_zoom, ("0", "KP_0"))

    def on_mouse_button(action: str, *_args: object) -> None:
        window.activate_action(action)

    for button, action in (
        (MOUSE_BACK, "win.previous-video"),
        (MOUSE_FORWARD, "win.next-video"),
    ):
        click = Gtk.GestureClick(button=button)
        click.connect("pressed", partial(on_mouse_button, action))
        window.video_overlay.add_controller(click)

    add(
        "leave-fullscreen",
        window.unfullscreen,
        ("Escape",),
    )

    add(
        "toggle-fullscreen",
        window.toggle_fullscreen,
        ("F11", "f"),
    )

    add(
        "toggle-playback",
        window.session.toggle_play_pause,
        ("p", "k", "space"),
    )

    add(
        "increase-volume",
        lambda: window.audio.step_volume(0.05),
        ("Up",),
    )

    add(
        "decrease-volume",
        lambda: window.audio.step_volume(-0.05),
        ("Down",),
    )

    add(
        "toggle-mute",
        window.audio.toggle_mute,
        ("m",),
    )

    add(
        "backwards",
        lambda: window.seeking.seek_by(-state_settings.get_int("seek-step")),
        ("Left",),
    )

    add(
        "forwards",
        lambda: window.seeking.seek_by(state_settings.get_int("seek-step")),
        ("Right",),
    )

    add(
        "previous-chapter",
        window.chapter_controls.previous,
        ("<shift>Left", "<primary>Page_Up"),
    ).props.enabled = False

    add(
        "next-chapter",
        window.chapter_controls.next,
        ("<shift>Right", "<primary>Page_Down"),
    ).props.enabled = False

    add("skip-chapter", window.chapter_controls.skip, ("s",))

    add(
        "decrease-rate",
        lambda: window.audio.step_rate(-1),
        (
            "bracketleft",
            "less",
        ),
    )

    add(
        "increase-rate",
        lambda: window.audio.step_rate(1),
        (
            "bracketright",
            "greater",
        ),
    )

    add(
        "rotate-left",
        lambda: window.changes.rotate(-90),
    )

    add(
        "rotate-right",
        lambda: window.changes.rotate(90),
    )

    add(
        "screenshot",
        partial(dialogs.screenshot, window),
        ("<primary><alt>s",),
    ).props.enabled = False

    add(
        "show-in-files",
        lambda: Gtk.FileLauncher.new(window.playing_gfile).open_containing_folder(
            window, None, None
        ),
    ).props.enabled = False

    add(
        "open-video",
        lambda: window.open_video_dialog.open_multiple(
            window, None, partial(dialogs.on_open_video, window)
        ),
        ("<primary>o",),
    )

    add(
        "open-folder",
        lambda: Gtk.FileDialog(title=_("Open Folder")).select_folder(
            window, None, partial(dialogs.on_open_folder, window)
        ),
        ("<primary><shift>f",),
    )

    add("show-history", partial(dialogs.show_history, window), ("<primary>h",))

    add("open-url", partial(dialogs.ask_for_url, window), ("<primary>l",))

    add(
        "show-queue",
        window.queue_controls.show_queue,
        ("<primary>j",),
    )

    add("add-audio", partial(dialogs.open_choose_audio, window))
    add(
        "choose-subtitles",
        partial(dialogs.open_choose_subtitles, window),
    )


def set_video_actions_enabled(window: "Window", enabled: bool) -> None:
    """Turn everything that needs a video on or off."""
    local = window.playing_gfile is not None and window.playing_gfile.is_native()
    for name in (
        "screenshot", "show-in-files", "media-information", "add-to-queue", "toggle-playback",
        "backwards", "forwards", "loop-part", "previous-frame", "next-frame",
        "toggle-subtitles", "subtitles-earlier", "subtitles-later", "rotate-left",
        "rotate-right", "add-audio", "choose-subtitles", "toggle-pip",
        "next-subtitles", "previous-subtitles", "next-second-subtitles", "next-audio",
        "previous-audio", "less-contrast", "more-contrast", "less-brightness",
        "more-brightness", "less-gamma", "more-gamma", "less-saturation",
        "more-saturation", "zoom-in", "zoom-out", "reset-zoom",
    ):  # fmt: skip
        if action := lookup_action(window, name):
            action.set_enabled(enabled and (name != "show-in-files" or local))
