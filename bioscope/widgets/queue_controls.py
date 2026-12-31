# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo

from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from gi.repository import Adw, Gio, GLib

from bioscope import state_settings, web_playlist
from bioscope.play_queue import QueueEntry
from bioscope.util.source import SourceId
from bioscope.utils import in_background, videos_in

if TYPE_CHECKING:
    from .window import Window


class QueueControls:
    def __init__(self, window: "Window") -> None:
        self._window = window
        self.queue = window.queue
        self._playlist: Gio.Subprocess | None = None
        self._timeout = SourceId()
        self.queue_panel = window.queue_panel
        self.queue_panel.connect("files-dropped", window._on_files_dropped)
        self.queue_panel.connect("play-entry", self._play_from_panel)
        self.queue_panel.connect("remove-entry", self._remove_entry)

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

        def scan() -> tuple[list[QueueEntry], int]:
            files = videos_in(folder, recursive=False)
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
                self._window.play
                and self._window._playing_entry is entry
                and self.queue.revision == revision
                and len(entries) > 1
            ):
                self.queue.expand_current(entries, index)

        in_background(scan, found)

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
            if self._playlist is not process:
                return
            self._playlist = None
            self._timeout.remove()
            if (
                self.queue.current is not entry
                or self._window._playing_entry is not entry
            ):
                return
            entries, start = result
            if not entries:
                self._window._on_load_failed(None)
                return
            self.queue.expand_current(entries, start)
            self._window._play_current(
                self._window._autoplay, ask=self._window._may_ask
            )

        in_background(lambda: web_playlist.read_playlist(process, uri), loaded)
        return True

    def cancel_playlist(self) -> None:
        self._timeout.remove()
        if self._playlist:
            self._playlist.force_exit()
            self._playlist = None

    def add_to_queue(self, gfiles: Sequence[Gio.File]) -> None:
        """Add videos to the end of the queue without interrupting playback."""
        if self.queue.append(gfiles):
            self._window._play_current()
        elif len(gfiles) == 1:
            title = self.queue.entries[-1].title
            self.show_toast(_("Added “{}” to the queue").format(title))
        elif gfiles:
            self.show_toast(_("Added {} videos to the queue").format(len(gfiles)))

    def _play_entry(self, entry: QueueEntry, *, ask: bool = True) -> None:
        self.queue.select(entry)
        self._window._play_current(ask=ask)

    def _play_from_panel(self, _panel, entry: QueueEntry) -> None:
        self.queue_panel.popdown()
        self._play_entry(entry)

    @property
    def next_entry(self) -> QueueEntry | None:
        """What the next button plays."""
        return self.queue.neighbour(1, wrap=self._window.repeat_mode == "Queue")

    def play_next(self, *, ask: bool = True) -> None:
        """Play the next video in the queue."""
        if entry := self.next_entry:
            self._play_entry(entry, ask=ask)

    def play_previous(self) -> None:
        """Start over, or play the previous video when at the start already."""
        entry = self.queue.neighbour(-1, wrap=self._window.repeat_mode == "Queue")
        if entry is None or self._window.playback_state.position > 3_000_000_000:
            self._window.seeking.seek(0)
        else:
            self._play_entry(entry)

    def cycle_repeat(self) -> None:
        modes = ("Off", "Queue", "One")
        self._window.set_repeat_mode(
            modes[(modes.index(self._window.repeat_mode) + 1) % len(modes)]
        )

    def _remove_entry(self, _panel, index: int) -> None:
        title = self.queue.entries[index].title
        if self.queue.remove(index, wrap=self._window.repeat_mode == "Queue"):
            self._window._play_current()
        self.show_undo(_("Removed “{}”").format(title))

    def clear_queue(self) -> None:
        self.queue_panel.popdown()
        self.queue.clear()
        self._window._show_start_page()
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
        self.queue.undo()
        if self.queue.current is not self._window._playing_entry:
            self._window._play_current()

    def show_queue(self) -> None:
        self._window._on_motion()
        self._window.queue_button.set_visible(True)
        self._window.queue_button.popup()
