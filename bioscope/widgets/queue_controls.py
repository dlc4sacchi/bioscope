# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Handle queue navigation, asynchronous expansion and undo feedback."""

from collections.abc import Callable, Iterable, Sequence
from threading import Event
from typing import TYPE_CHECKING

from gi.repository import Adw, Gio, GLib

from bioscope import state_settings, web_playlist
from bioscope.play_queue import QueueEntry
from bioscope.util.background import BackgroundTask
from bioscope.util.source import SourceId
from bioscope.utils import videos_in

if TYPE_CHECKING:
    from .window import Window


class QueueControls:
    """Coordinate queue edits with playback and pending file requests."""

    def __init__(self, window: "Window") -> None:
        self._window = window
        self.queue = window.queue
        self._playlist: Gio.Subprocess | None = None
        self._timeout = SourceId()
        self._expansion = BackgroundTask()
        self.queue_panel = window.queue_panel
        self.queue_panel.connect("files-dropped", window.opener.dropped)
        self.queue_panel.connect("play-entry", self._play_from_panel)
        self.queue_panel.connect("remove-entry", self._remove_entry)

    def replace(
        self,
        gfiles: Iterable[Gio.File],
        autoplay: bool = True,
        start: int = 0,
        *,
        queue_folder: bool = True,
    ) -> None:
        """Replace the queue and play the first video, or the one at `start`."""
        # A single video is easy to open again
        replaced = len(self.queue) > 1
        self.queue.replace(gfiles, start)
        self._window.session.play_current(autoplay)
        if queue_folder:
            self.queue_folder()
        if replaced:
            self.show_undo(_("Queue replaced"))

    def queue_folder(self) -> None:
        """Keep playing the opened file while finding its neighbours."""
        entry = self.queue.current
        if (
            len(self.queue) != 1
            or entry is None
            or not entry.gfile.is_native()
            or not state_settings.get_boolean("queue-folder")
            or not (folder := entry.gfile.get_parent())
        ):
            return
        revision = self.queue.revision

        def scan(stop: Event) -> tuple[list[QueueEntry], int]:
            files = videos_in(folder, recursive=False, cancelled=stop)
            for index, file in enumerate(files):
                if file.equal(entry.gfile):
                    return [
                        entry if i == index else QueueEntry(f)
                        for i, f in enumerate(files)
                    ], index
            return [], 0

        def found(result: tuple[list[QueueEntry], int]) -> None:
            entries, index = result
            if (
                self._window.session.entry is entry
                and self.queue.revision == revision
                and len(entries) > 1
            ):
                self.queue.expand_current(entries, index)

        self._expansion.start(scan, found)

    def open_playlist(self, entry: QueueEntry) -> bool:
        uri = entry.gfile.get_uri()
        if entry.from_playlist or not web_playlist.is_playlist(uri):
            return False
        try:
            process = web_playlist.start_playlist(uri)
        except GLib.Error:
            return False
        self._playlist = process
        self._timeout.add_timeout(30000, process.force_exit)

        def loaded(result: tuple[list[QueueEntry], int]) -> None:
            self._playlist = None
            self._timeout.remove()
            if (
                self.queue.current is not entry
                or self._window.session.entry is not entry
            ):
                return
            entries, start = result
            if not entries:
                self._window.session.load_failed()
                return
            self.queue.expand_current(entries, start)
            self._window.session.playlist_ready()

        self._expansion.start(
            lambda _stop: web_playlist.read_playlist(process, uri),
            loaded,
            lambda: loaded(([], 0)),
        )
        return True

    def cancel_expansion(self) -> None:
        self._expansion.cancel()
        self._timeout.remove()
        if self._playlist:
            self._playlist.force_exit()
            self._playlist = None

    def add_to_queue(self, gfiles: Sequence[Gio.File]) -> None:
        """Add videos to the end of the queue without interrupting playback."""
        if self.queue.append(gfiles):
            self._window.session.play_current()
        elif len(gfiles) == 1:
            title = self.queue.entries[-1].title
            self.show_toast(_("Added “{}” to the queue").format(title))
        elif gfiles:
            self.show_toast(_("Added {} videos to the queue").format(len(gfiles)))

    def _play_entry(
        self, entry: QueueEntry, *, autoplay: bool = True, automatic: bool = False
    ) -> None:
        if not automatic:
            self._window.opener.cancel_open()
        self.queue.select(entry)
        self._window.session.play_current(autoplay, ask=not automatic)

    def _play_from_panel(self, _panel: object, entry: QueueEntry) -> None:
        self.queue_panel.popdown()
        self._play_entry(entry)

    @property
    def next_entry(self) -> QueueEntry | None:
        """What the next button plays."""
        return self.queue.neighbour(1, wrap=self._window.repeat_mode == "Queue")

    @property
    def repeat_current(self) -> bool:
        mode = self._window.repeat_mode
        return mode == "One" or (mode == "Queue" and self.next_entry is None)

    def retry(self, *_args: object) -> None:
        self._window.opener.cancel_open()
        for entry in self.queue.entries:
            entry.failed = False
        self._window.session.play_current()

    def play_next(self, *, autoplay: bool = True, automatic: bool = False) -> None:
        """Play the next video in the queue."""
        if entry := self.next_entry:
            self._play_entry(entry, autoplay=autoplay, automatic=automatic)

    def play_previous(self, *, autoplay: bool = True) -> None:
        """Start over, or play the previous video when at the start already."""
        entry = self.queue.neighbour(-1, wrap=self._window.repeat_mode == "Queue")
        if entry is None or self._window.playback_state.position > 3_000_000_000:
            self._window.seeking.seek(0)
        else:
            self._play_entry(entry, autoplay=autoplay)

    def cycle_repeat(self) -> None:
        modes = ("Off", "Queue", "One")
        self._window.set_repeat_mode(
            modes[(modes.index(self._window.repeat_mode) + 1) % len(modes)]
        )

    def _remove_entry(self, _panel: object, index: int) -> None:
        title = self.queue.entries[index].title
        self._window.opener.cancel_open()
        if self.queue.remove(index, wrap=self._window.repeat_mode == "Queue"):
            self._window.session.play_current()
        self.show_undo(_("Removed “{}”").format(title))

    def clear_queue(self) -> None:
        self.queue_panel.popdown()
        self._window.opener.cancel()
        self.queue.clear()
        self._window.session.show_start_page()
        self.show_undo(_("Queue cleared"))

    # Messages

    def show_toast(
        self,
        title: str,
        button: str | None = None,
        clicked: Callable[[], None] | None = None,
        timeout: int = 5,
    ) -> Adw.Toast:
        toast = Adw.Toast(
            title=title, button_label=button, timeout=timeout, use_markup=False
        )
        if clicked:
            toast.connect("button-clicked", lambda *_: clicked())
        self._dismiss_toasts()
        shown_in = self.queue_panel if self.queue_panel.get_mapped() else self._window
        shown_in.toast_overlay.add_toast(toast)
        return toast

    def _dismiss_toasts(self) -> None:
        for shown_in in (self._window, self.queue_panel):
            shown_in.toast_overlay.dismiss_all()

    def show_undo(self, title: str) -> None:
        self.show_toast(title, _("Undo"), self.undo_queue, timeout=10)

    def undo_queue(self) -> None:
        self._dismiss_toasts()
        self._window.opener.cancel()
        self.queue.undo()
        if self.queue.current is not self._window.session.entry:
            self._window.session.play_current()

    def show_queue(self) -> None:
        self._window.reveal_controls()
        self._window.queue_button.set_visible(True)
        self._window.queue_button.popup()
