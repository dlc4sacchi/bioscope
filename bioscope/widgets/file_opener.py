# SPDX-License-Identifier: GPL-3.0-or-later
"""One place to order file requests from the desktop, dialogs and drops."""

from collections import deque
from collections.abc import Sequence
from typing import TYPE_CHECKING

from gi.repository import Gio

from bioscope.util.background import BackgroundTask
from bioscope.utils import expand_folders

from .drag_overlay import is_subtitle

if TYPE_CHECKING:
    from .window import Window


class FileOpener:
    """A later open supersedes a pending scan. Queue additions are independent."""

    def __init__(self, window: "Window") -> None:
        self._window = window
        self._open = BackgroundTask()
        self._append = BackgroundTask()
        self._waiting: deque[list[Gio.File]] = deque()

    @property
    def pending(self) -> bool:
        return self._open.pending

    def cancel_open(self) -> None:
        """Selecting another entry should still let pending queue additions finish."""
        self._open.cancel()
        self._next_addition()

    def cancel(self) -> None:
        self._open.cancel()
        self._append.cancel()
        self._waiting.clear()

    def dropped(self, _widget: object, files: list[Gio.File], zone: str) -> None:
        self.open(files, zone=zone)

    def open(self, files: Sequence[Gio.File], *, zone: str | None = None) -> None:
        if self._window.closed or not files:
            return
        originals = list(files)
        if zone == "subtitles" or (
            zone is not None and all(map(is_subtitle, originals))
        ):
            # A subtitle belongs to the video playing at drop time. It does
            # not need a folder scan and must not interrupt a queued import.
            self._use_drop(originals, "subtitles", originals)
        elif zone == "queue":
            self._waiting.append(originals)
            self._next_addition()
        else:
            self.cancel()
            self._scan(self._open, originals, zone)

    def _next_addition(self) -> None:
        # Scan one batch per window at a time. A fast second drop must not
        # jump ahead of a slow folder or an outstanding replacement.
        if self._waiting and not self._open.pending and not self._append.pending:
            self._scan(self._append, self._waiting.popleft(), "queue")

    def _scan(
        self, task: BackgroundTask, originals: list[Gio.File], zone: str | None
    ) -> None:
        window = self._window

        def failed() -> None:
            window.queue_controls.show_toast(_("Couldn’t read the selected files"))
            self._next_addition()

        def opened(found: tuple[list[Gio.File], bool]) -> None:
            if window.closed:
                return
            videos, empty = found
            if empty:
                window.queue_controls.show_toast(_("No videos in this folder"))
            if zone is not None:
                self._use_drop(videos, zone, originals)
            elif videos:
                window.queue_controls.replace(
                    videos,
                    queue_folder=len(originals) == 1 and videos[0] is originals[0],
                )
            self._next_addition()

        task.start(
            lambda stop: expand_folders(originals, cancelled=stop), opened, failed
        )

    def _use_drop(
        self, usable: list[Gio.File], zone: str, originals: list[Gio.File]
    ) -> None:
        window = self._window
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
            window.queue_controls.add_to_queue(videos)
        else:
            window.queue_controls.replace(
                videos,
                queue_folder=len(originals) == 1 and videos[0] is originals[0],
            )
            # With several videos there is no telling which one they belong to.
            # The player finds subtitles with matching names by itself.
            window.tracks.pending = subtitles if len(videos) == 1 else ()
