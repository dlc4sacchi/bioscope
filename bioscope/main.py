# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo

import logging
import signal
import sys
from collections.abc import Callable, Sequence
from logging.handlers import RotatingFileHandler
from typing import TYPE_CHECKING

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("GLibUnix", "2.0")
from gi.repository import Adw, Gio, GLib, GLibUnix, Gtk

import bioscope
from bioscope import APP_ID, PROFILE, VERSION, log_file, logger, state_settings, system

from .utils import (
    expand_folders,
    flush_state,
    get_file_hash_identifier,
    in_background,
    media_uri,
    read_state,
    write_state,
)
from .widgets.window import Window

if TYPE_CHECKING:
    from .mpris import MPRIS

MAX_HIST_ITEMS = 1000


class Application(Adw.Application):
    """The main application singleton class."""

    inhibit_cookies: dict[Window, int]
    _mpris: "MPRIS | None" = None
    _closed_queue: dict[str, object] | None = None

    def __init__(self) -> None:
        super().__init__(
            application_id=APP_ID,
            flags=Gio.ApplicationFlags.HANDLES_OPEN,
        )

        self.inhibit_cookies = {}
        self._opening: dict[Window, object] = {}

        logger.debug("Starting %s v%s (%s)", APP_ID, VERSION, PROFILE)
        logger.debug("Python version: %s", sys.version)
        logger.debug("Playback backend: libmpv")

        self.set_option_context_parameter_string("[VIDEO FILES]")

        if system == "Darwin" and (settings := Gtk.Settings.get_default()):
            settings.props.gtk_decoration_layout = "close,minimize,maximize:"

        self.connect("window-removed", self._on_window_removed)
        self.connect("shutdown", self._on_shutdown)

    @property
    def win(self) -> Window | None:  # pyright: ignore[reportAttributeAccessIssue]
        """The currently active window."""
        return (
            win if isinstance(win := self.props.active_window, Window) else None  # pyright: ignore[reportAttributeAccessIssue]
        )

    def inhibit_win(self, win: Window) -> None:  # pyright: ignore[reportAttributeAccessIssue]
        """Try to add an inhibitor associated with `win`.

        This will automatically be removed when `win` is closed.
        """
        if self.inhibit_cookies.get(win):
            return
        self.inhibit_cookies[win] = self.inhibit(
            win, Gtk.ApplicationInhibitFlags.IDLE, _("Playing a video")
        )

    def uninhibit_win(self, win: Window) -> None:  # pyright: ignore[reportAttributeAccessIssue]
        """Remove the inhibitor associated with `win` if one exists."""
        if not (cookie := self.inhibit_cookies.pop(win, 0)):
            return

        self.uninhibit(cookie)

    def save_play_position(self, win: Window) -> None:
        """Save the play position of the currently playing video to restore later."""
        info = win.playback_state.media_info
        if not info or not (uri := win.play.props.uri) or info.uri != uri:
            return

        key = get_file_hash_identifier(uri)

        def remember(name: str, value: object) -> None:
            saved = read_state(name)
            if not value and key not in saved:
                return
            saved.pop(key, None)
            if value:
                saved[key] = value
            if len(saved) > MAX_HIST_ITEMS:
                saved = dict(list(saved.items())[-MAX_HIST_ITEMS:])
            write_state(name, saved)

        if not win.restoring:
            remember("playback_history.json", win.playback_state.position)
        if state_settings.get_boolean("remember-changes"):
            remember("video_changes.json", win.changes.saved)

    def _reopen_queue(self, win: Window) -> None:
        """Bring back the videos that were open last time, paused."""
        saved = read_state("queue.json")
        videos = saved.get("videos")
        if not isinstance(videos, list):
            return
        current = saved.get("current")
        files = []
        start = 0
        for index, uri in enumerate(videos):
            if not isinstance(uri, str) or not media_uri(uri):
                continue
            gfile = Gio.File.new_for_uri(uri)
            if gfile.is_native() and not gfile.query_exists():
                continue
            if type(current) is int and index == current:
                start = len(files)
            files.append(gfile)
        if files:
            win.play_files(files, autoplay=False, start=start, queue_folder=False)

    def do_startup(self) -> None:
        """Set up actions."""
        Adw.Application.do_startup(self)

        Adw.StyleManager.get_default().props.color_scheme = Adw.ColorScheme.PREFER_DARK

        self._create_action("new-window", lambda *_: self.activate(), ("<primary>n",))
        self._create_action("quit", lambda *_: self.quit(), ("<primary>q",))
        # Logging out ends apps this way. Without this it would lose the position and the queue.
        GLibUnix.signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, self.quit)

    def do_activate(self) -> None:
        win = self._new_window()
        if len(self.get_windows()) == 1 and state_settings.get_boolean("reopen-queue"):
            self._reopen_queue(win)

    def _new_window(self) -> Window:
        win = Window(
            application=self,  # pyright: ignore[reportAttributeAccessIssue]
            maximized=state_settings.get_boolean("is-maximized"),  # pyright: ignore[reportAttributeAccessIssue]
        )

        def remember_maximized(window: Window, _spec) -> None:
            if not window.pip.active:
                state_settings.set_boolean("is-maximized", window.props.maximized)

        win.connect("notify::maximized", remember_maximized)

        win.present()
        if self._mpris is None:
            GLib.idle_add(self._start_mpris)
        return win

    def _start_mpris(self) -> None:
        if self._mpris is None and self.get_windows():
            from .mpris import MPRIS

            self._mpris = MPRIS(self)

    def do_open(self, gfiles: Sequence[Gio.File], _n_files: int, _hint: str) -> None:  # pyright: ignore[reportIncompatibleMethodOverride]
        """Open the given files."""
        win = self.win
        if win is None or (
            (win.has_video or win in self._opening)
            and state_settings.get_boolean("new-windows")
        ):
            win = self._new_window()
        else:
            win.present()

        request = self._opening[win] = object()
        entries = win.queue.entries

        def opened(found: tuple[list[Gio.File], bool]) -> None:
            files, empty = found
            if self._opening.get(win) is not request:
                return
            del self._opening[win]
            if win.play is None or win.queue.entries is not entries:
                return
            if empty:
                win.queue_controls.show_toast(_("No videos in this folder"))
            if files:
                win.play_files(
                    files, queue_folder=len(gfiles) == 1 and files[0] is gfiles[0]
                )

        in_background(lambda: expand_folders(gfiles), opened)

    def _create_action(
        self,
        name: str,
        callback: Callable[[Gio.SimpleAction, GLib.Variant], None],
        shortcuts: Sequence[str] | None = None,
    ) -> None:
        action = Gio.SimpleAction.new(name, None)
        action.connect("activate", callback)
        self.add_action(action)

        if shortcuts:
            if system == "Darwin":
                shortcuts = tuple(s.replace("<primary>", "<meta>") for s in shortcuts)

            self.set_accels_for_action(f"app.{name}", shortcuts)

    def _cleanup_window(self, win: Window, *, uninhibit_manually: bool) -> None:
        try:
            self.save_play_position(win)
        except Exception:
            logger.exception("Could not save playback state")
        finally:
            if uninhibit_manually:
                self.uninhibit_win(win)
            else:
                self.inhibit_cookies.pop(win, None)
            win.teardown_playback()

    @staticmethod
    def _queue_state(win: Window) -> dict[str, object]:
        return {
            "videos": [entry.gfile.get_uri() for entry in win.queue.entries],
            "current": max(win.queue.index, 0),
        }

    def _on_window_removed(self, _obj, win: Window) -> None:
        if not isinstance(win, Window) or win.play is None:
            return
        self._opening.pop(win, None)
        if win.queue.entries or win.queue.can_undo:
            self._closed_queue = self._queue_state(win)
        self._cleanup_window(win, uninhibit_manually=False)

    def _on_shutdown(self, *_args) -> None:
        # Gtk.Application lists windows in most recently focused order.
        windows = [
            win for win in self.get_windows() if isinstance(win, Window) and win.play
        ]
        try:
            if state_settings.get_boolean("reopen-queue"):
                current = next((win for win in windows if win.queue.entries), None)
                if current is None:
                    current = next((win for win in windows if win.queue.can_undo), None)
                if current:
                    write_state("queue.json", self._queue_state(current))
                elif self._closed_queue is not None and (
                    not windows or not self._closed_queue["videos"]
                ):
                    write_state("queue.json", self._closed_queue)
        except Exception:
            logger.exception("Could not save queue")
        finally:
            for win in windows:
                self._cleanup_window(win, uninhibit_manually=True)
            flush_state()


def main() -> int:
    """Run the application."""
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if log_file:
        try:
            handlers.append(RotatingFileHandler(log_file, maxBytes=1_000_000))
        except OSError as error:
            logger.warning("Cannot open log file: %s", error)
    logging.basicConfig(
        level=logging.DEBUG if PROFILE == "development" else logging.INFO,
        format="%(levelname)s: %(name)s:%(lineno)d %(message)s",
        handlers=handlers,
    )

    bioscope.app = Application()
    return bioscope.app.run(sys.argv)
