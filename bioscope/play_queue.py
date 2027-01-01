# SPDX-License-Identifier: GPL-3.0-or-later
"""The queue of videos in a window. Owns order, shuffle and undo, not playback."""

import random
from collections.abc import Iterable
from urllib.parse import urlparse

from gi.repository import Gio, GLib, GObject

from bioscope.titles import clean_title, is_episode
from bioscope.util.signals import signal


class QueueEntry(GObject.Object):
    """One video in a queue. Compared by identity, so a file can be queued twice."""

    def __init__(self, gfile: Gio.File, *, title: str | None = None) -> None:
        super().__init__()
        self.gfile = gfile
        self.path = gfile.get_path()
        self.failed = False
        self.name = GLib.filename_display_name(gfile.get_basename() or gfile.get_uri())
        self.from_playlist = title is not None
        if title:
            self.title = title
            return
        self.title = clean_title(self.name)
        if not gfile.is_native():
            # The last part of an address is rarely a name, the site is until there is a title
            try:
                address = urlparse(gfile.get_uri())
            except ValueError:
                return
            if "." not in self.name or not address.path.strip("/"):
                self.title = (address.hostname or self.name).removeprefix("www.")

    @property
    def playback_uri(self) -> str:
        """Resolve local links only when they are about to play."""
        if self.gfile.is_native():
            try:
                info = self.gfile.query_info(
                    Gio.FILE_ATTRIBUTE_STANDARD_SYMLINK_TARGET,
                    Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS,
                )
            except GLib.Error:
                pass
            else:
                if (
                    info.has_attribute(Gio.FILE_ATTRIBUTE_STANDARD_SYMLINK_TARGET)
                    and (target := info.get_symlink_target())
                    and (parent := self.gfile.get_parent())
                ):
                    return parent.resolve_relative_path(target).get_uri()
        return self.gfile.get_uri()


class PlayQueue(GObject.Object):
    """An ordered list of videos with one current entry."""

    __gtype_name__ = "PlayQueue"

    changed = signal("changed")

    def __init__(self) -> None:
        super().__init__()
        self.revision = 0
        self.entries: list[QueueEntry] = []
        self.current: QueueEntry | None = None
        self.shuffled = False
        self._natural: list[QueueEntry] = []
        self._undo: (
            tuple[list[QueueEntry], list[QueueEntry], QueueEntry | None, bool] | None
        ) = None

    def _changed(self) -> None:
        self.revision += 1
        self.changed.emit()

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def index(self) -> int:
        """Position of the current entry, or -1."""
        return self.entries.index(self.current) if self.current else -1

    @property
    def can_undo(self) -> bool:
        return self._undo is not None

    @property
    def is_episode_set(self) -> bool:
        """Whether every entry looks like an episode of a show."""
        return len(self.entries) > 1 and all(
            is_episode(entry.name) for entry in self.entries
        )

    def sync_model(self, model: Gio.ListStore) -> None:
        """Splice only the range whose entries changed."""
        entries = self.entries
        # Keep the unchanged ends in place, including the focused item.
        start, end, stop = 0, len(model), len(entries)
        while start < min(end, stop) and model[start] is entries[start]:
            start += 1
        while start < min(end, stop) and model[end - 1] is entries[stop - 1]:
            end -= 1
            stop -= 1
        if start != end or start != stop:
            model.splice(start, end - start, entries[start:stop])

    def replace(self, files: Iterable[Gio.File], start: int = 0) -> None:
        """Select the requested file before shuffling the new queue."""
        self._remember()
        self.entries = [QueueEntry(gfile) for gfile in files]
        self._natural = list(self.entries)
        self.current = self.entries[start] if self.entries else None
        if self.shuffled:
            self._shuffle()
        self._changed()

    def expand_current(self, entries: list[QueueEntry], start: int) -> None:
        """Fill in a folder or playlist without replacing the user's undo point."""
        current = self.current
        if current is None:
            return
        index = self._natural.index(current)
        self._natural[index : index + 1] = entries
        self.current = entries[start]
        if self.shuffled:
            rest = [entry for entry in entries if entry is not self.current]
            random.shuffle(rest)
            index = self.entries.index(current)
            self.entries[index : index + 1] = [self.current, *rest]
        else:
            self.entries[:] = self._natural
        self._changed()

    def append(self, files: Iterable[Gio.File]) -> bool:
        """Add to the end. Returns whether the queue was idle and now has a current entry."""
        added = [QueueEntry(gfile) for gfile in files]
        if not added:
            return False
        self._undo = None
        self.entries += added
        self._natural += added
        started = self.current is None and bool(added)
        if started:
            self.current = added[0]
        self._changed()
        return started

    def select(self, entry: QueueEntry) -> None:
        """Make an entry current."""
        if entry in self.entries:
            entry.failed = False
            self.current = entry
            self._changed()

    def move(self, source: int, target: int) -> bool:
        """Move an entry to another position."""
        size = len(self.entries)
        if source == target or not (0 <= source < size and 0 <= target < size):
            return False
        self._undo = None
        self.entries.insert(target, self.entries.pop(source))
        if not self.shuffled:
            self._natural = list(self.entries)
        self._changed()
        return True

    def remove(self, index: int, *, wrap: bool = False) -> bool:
        """Remove an entry. Returns whether it was the current one."""
        if not 0 <= index < len(self.entries):
            return False
        self._remember()
        entry = self.entries[index]
        was_current = entry is self.current
        if was_current:
            self.current = self.neighbour(1, wrap=wrap) or self.neighbour(-1)
        self.entries.pop(index)
        self._natural.remove(entry)
        self._changed()
        return was_current

    def clear(self) -> None:
        """Remove everything."""
        self._remember()
        self.entries, self._natural, self.current = [], [], None
        self._changed()

    def undo(self) -> None:
        """Take back the last replace, remove or clear.

        When the current entry is part of the restored queue it stays current.
        """
        if self._undo is None:
            return
        playing = self.current
        self.entries, self._natural, self.current, was_shuffled = self._undo
        self._undo = None
        if playing in self.entries:
            self.current = playing
        if self.shuffled != was_shuffled:
            if self.shuffled:
                self._shuffle()
            else:
                self.entries = list(self._natural)
        self._changed()

    def neighbour(self, step: int, *, wrap: bool = False) -> QueueEntry | None:
        """Get the next (1) or previous (-1) entry that can play."""
        if (index := self.index) < 0:
            return None
        size = len(self.entries)
        for _ in range(size - 1):
            index += step
            if not wrap and not 0 <= index < size:
                break
            entry = self.entries[index % size]
            if not entry.failed:
                return entry
        return None

    def set_shuffled(self, shuffled: bool) -> None:
        """Shuffle what comes after the current entry, or restore the original order."""
        if shuffled == self.shuffled:
            return
        self.shuffled = shuffled
        if shuffled:
            self._shuffle()
        else:
            self.entries = list(self._natural)
        self._changed()

    def _shuffle(self) -> None:
        rest = [entry for entry in self.entries if entry is not self.current]
        random.shuffle(rest)
        self.entries = [self.current, *rest] if self.current else rest

    def _remember(self) -> None:
        self._undo = (
            list(self.entries),
            list(self._natural),
            self.current,
            self.shuffled,
        )
