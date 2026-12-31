# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo

from collections.abc import Callable, Sequence
from functools import partial
from typing import TYPE_CHECKING

from gi.repository import Adw, Gdk, Gio, GLib, Gtk

from bioscope import (
    APP_ID,
    PREFIX,
    VERSION,
    install,
    log_file,
    logger,
    state_settings,
)
from bioscope.play_queue import QueueEntry
from bioscope.utils import (
    expand_folders,
    in_background,
    media_uri,
    nanoseconds_to_timestamp,
)

from .drag_overlay import is_subtitle
from .recent_videos import WatchHistory

if TYPE_CHECKING:
    from .window import Window


def show_media_details(window: "Window") -> None:
    from .media_details import MediaDetails

    if window.playing_gfile:
        MediaDetails(
            window.play, window.playing_gfile, window.playback_state.get_duration()
        ).present(window)


def show_history(window: "Window") -> None:
    history = WatchHistory()
    history.connect(
        "opened", lambda _history, gfile: window.play and window.play_video(gfile)
    )
    history.present(window)


def on_open_folder(
    window: "Window", dialog: Gtk.FileDialog, result: Gio.AsyncResult
) -> None:
    try:
        folder = dialog.select_folder_finish(result)
    except GLib.Error:
        return
    in_background(lambda: expand_folders([folder]), partial(_on_folder_read, window))


def _on_folder_read(window: "Window", found: tuple[list[Gio.File], bool]) -> None:
    videos, _nothing_inside = found
    if window.play is None:
        return
    if videos:
        window.play_files(videos, queue_folder=False)
    else:
        window.queue_controls.show_toast(_("No videos in this folder"))


def _choose_track(
    window: "Window", dialog: Gtk.FileDialog, add: Callable[[Sequence[Gio.File]], None]
) -> None:
    video = window.playing_gfile
    dialog.props.initial_folder = (
        video.get_parent() if video and video.is_native() else None
    )

    def chosen(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            gfile = dialog.open_finish(result)
        except GLib.Error:
            return
        if window.play and window.has_video and window.playing_gfile is video:
            add([gfile])

    dialog.open(window, callback=chosen)


def open_choose_audio(window: "Window") -> None:
    _choose_track(window, window.choose_audio_dialog, window.tracks.add_audio_files)


def open_choose_subtitles(window: "Window") -> None:
    _choose_track(
        window, window.choose_subtitles_dialog, window.tracks.add_subtitle_files
    )


def present_about_dialog(window: "Window") -> None:
    # Get the debug info from the log files
    about = Adw.AboutDialog.new_from_appdata(f"{PREFIX}/{APP_ID}.metainfo.xml", None)
    about.set_version(VERSION)
    about.props.developers = [
        "Bioscope contributors https://github.com/dlc4sacchi/bioscope",
        "kramo https://kramo.page",
    ]
    about.props.designers = [
        "Tobias Bernard https://tobiasbernard.com/",
        "Allan Day https://blogs.gnome.org/aday/",
        "kramo https://kramo.page",
    ]
    about.props.copyright = "© 2024-2025 kramo"
    # Translators: Replace this with your name for it to show up in the about dialog
    about.props.translator_credits = _("translator-credits")

    try:
        about.props.debug_info = log_file.read_text(encoding="utf-8", errors="replace")
    except OSError:
        pass
    else:
        about.props.debug_info_filename = log_file.name

    about.present(window)


def present_preferences(window: "Window", page: str = "general") -> None:
    from .preferences import Preferences

    preferences = Preferences()
    preferences.set_visible_page_name(page)
    preferences.present(window)


def ask_for_url(window: "Window") -> None:
    entry = Gtk.Entry(
        placeholder_text="https://",
        activates_default=True,
        input_purpose=Gtk.InputPurpose.URL,
    )
    entry.update_property((Gtk.AccessibleProperty.LABEL,), (_("URL"),))
    dialog = Adw.AlertDialog(
        heading=_("Open URL"),
        body=_("A link to a video file, or to a page with a video."),
        extra_child=entry,
        default_response="open",
        close_response="cancel",
    )
    dialog.add_response("cancel", _("Cancel"))
    dialog.add_response("open", _("Open"))
    dialog.set_response_appearance("open", Adw.ResponseAppearance.SUGGESTED)
    dialog.set_response_enabled("open", False)

    def get_url() -> str | None:
        url = entry.get_text().strip()
        return (
            media_uri(url) if url.lower().startswith(("https://", "http://")) else None
        )

    entry.connect(
        "changed", lambda *_: dialog.set_response_enabled("open", get_url() is not None)
    )

    def paste(clipboard: Gdk.Clipboard, result: Gio.AsyncResult) -> None:
        try:
            text = (clipboard.read_text_finish(result) or "").strip()
        except GLib.Error:
            return
        if text.startswith(("https://", "http://")) and not entry.get_text():
            entry.set_text(text)
            entry.select_region(0, -1)

    def responded(_dialog: Adw.AlertDialog, response: str) -> None:
        if window.play and response == "open" and (url := get_url()):
            window.play_video(Gio.File.new_for_uri(url))

    dialog.connect("response", responded)
    dialog.present(window)
    window.get_clipboard().read_text_async(None, paste)


def screenshot(window: "Window") -> None:
    if not (media_info := window.playback_state.media_info):
        logger.warning("Cannot take screenshot, no media loaded")
        return

    title = "".join(c for c in media_info.title if c.isprintable())
    title = title.replace("/", "-").strip()
    title = (title or _("Unknown Title"))[:120]
    time = nanoseconds_to_timestamp(window.playback_state.position, hours=True).replace(
        ":", "-"
    )
    suffix = f" {time}.png"
    title = title.encode()[: 255 - len(suffix)].decode(errors="ignore")
    Gtk.FileDialog(initial_name=title + suffix).save(
        window, None, partial(_on_screenshot_chosen, window)
    )


def _on_screenshot_chosen(
    window: "Window", dialog: Gtk.FileDialog, result: Gio.AsyncResult
) -> None:
    try:
        gfile = dialog.save_finish(result)
    except GLib.Error:
        return
    if window.play and window.has_video:
        save_screenshot(window, gfile)


def save_screenshot(window: "Window", gfile: Gio.File) -> None:
    """Save the current frame to a file."""
    if (path := gfile.get_path()) and window.play.screenshot_to_file(
        path, subtitles=state_settings.get_boolean("screenshot-subtitles")
    ):
        window.queue_controls.show_toast(
            _("Screenshot saved"),
            _("Show in Files"),
            lambda: Gtk.FileLauncher.new(gfile).open_containing_folder(
                window, None, None
            ),
        )
    else:
        window.queue_controls.show_toast(_("Couldn’t save the screenshot"))


def _chosen_files(dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> list[Gio.File]:
    try:
        return list(dialog.open_multiple_finish(result))
    except GLib.Error:
        return []


def on_open_video(
    window: "Window", dialog: Gtk.FileDialog, res: Gio.AsyncResult
) -> None:
    if window.play and (gfiles := _chosen_files(dialog, res)):
        window.play_files(gfiles)


def on_add_to_queue(
    window: "Window", dialog: Gtk.FileDialog, res: Gio.AsyncResult
) -> None:
    if window.play and (gfiles := _chosen_files(dialog, res)):
        window.add_to_queue(gfiles)


def use_dropped_files(
    window: "Window",
    usable: list[Gio.File],
    nothing_inside: bool,
    zone: str,
    *,
    originals: list[Gio.File] | None = None,
) -> None:
    if window.play is None:
        return
    if nothing_inside:
        window.queue_controls.show_toast(_("No videos in this folder"))
    subtitles = [gfile for gfile in usable if is_subtitle(gfile)]
    videos = [gfile for gfile in usable if gfile not in subtitles]
    if not videos:
        if subtitles and window.has_video:
            window.tracks.add_subtitle_files(subtitles)
        elif subtitles:
            window.queue_controls.show_toast(
                _("Open a video first, then drop its subtitles")
            )
    elif zone == "queue":
        window.add_to_queue(videos)
    else:
        if originals is None:
            originals = usable
        window.play_files(
            videos, queue_folder=len(originals) == 1 and videos[0] is originals[0]
        )
        # With several videos there is no telling which one they belong to.
        # The player finds subtitles with matching names by itself.
        window.tracks.pending = subtitles if len(videos) == 1 else ()


def show_error(window: "Window", entry: QueueEntry | None, message: str) -> None:
    def copy_details(*_args) -> None:
        window.get_clipboard().set(message)
        window.queue_controls.show_toast(_("Details copied"))

    retry = Adw.ButtonRow(title=_("Try Again"))
    retry.add_css_class("suggested-action")
    retry.connect("activated", window._try_again)
    another = Adw.ButtonRow(
        title=_("Open Another Video…"), action_name="win.open-video"
    )
    copy = Adw.ButtonRow(title=_("Copy Technical Details"))
    copy.connect("activated", copy_details)

    _show_status(
        window,
        window.error_status_page,
        _("“{}” may be damaged, missing or in a format that isn’t supported.").format(
            entry.title
        )
        if entry
        else "",
        retry,
        another,
        copy,
    )


def show_missing_codec(window: "Window", entry: QueueEntry, codec: str) -> None:
    """Tell which codec a video needs, and help to get it."""
    ready = install.can_install_codecs()
    get = Adw.ButtonRow(
        title=_("Install Codecs…") if ready else _("How to Get Codecs"),
        end_icon_name="" if ready else "adw-external-link-symbolic",
    )
    get.add_css_class("suggested-action")
    get.connect("activated", lambda *_: install.get_codecs(window))
    another = Adw.ButtonRow(
        title=_("Open Another Video…"), action_name="win.open-video"
    )
    _show_status(
        window,
        window.missing_codec_status_page,
        _("“{}” needs the {} codec. Reopen Bioscope after installing it.").format(
            entry.title, codec
        ),
        get,
        another,
    )


def _show_status(
    window: "Window", page: Adw.StatusPage, description: str, *rows: Adw.ButtonRow
) -> None:
    group = Adw.PreferencesGroup(
        halign=Gtk.Align.CENTER, width_request=250, separate_rows=True
    )
    for row in rows:
        group.add(row)
    page.props.child = group
    page.props.description = GLib.markup_escape_text(description)
    window.placeholder_stack.props.visible_child = page
