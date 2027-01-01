# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Sushi authors
"""Track a GLib source so its owner can replace or cancel it."""

# Adapted from https://gitlab.gnome.org/GNOME/sushi/-/tree/main/src/util/source.js

from collections.abc import Callable

from gi.repository import GLib


class SourceId:
    """A wrapper around a GLib source ID that simplifies removing/replacing the source."""

    def __init__(self) -> None:
        self._id = 0

    @property
    def added(self) -> bool:
        return self._id != 0

    def add_idle(self, fn: Callable[[], None]) -> None:
        """Run once after the current event has been handled."""
        self.remove()
        self._id = GLib.idle_add(self._run, fn, priority=GLib.PRIORITY_DEFAULT)

    def add_timeout(self, interval: int, fn: Callable[[], None]) -> None:
        """Replace the current source with a one-shot timeout."""
        self.remove()
        self._id = GLib.timeout_add(interval, self._run, fn)

    def ensure_timeout(self, interval: int, fn: Callable[[], None]) -> None:
        if not self.added:
            self.add_timeout(interval, fn)

    def _run(self, fn: Callable[[], None]) -> bool:
        # Clear first because the callback may schedule the next timeout.
        self._id = 0
        fn()
        return GLib.SOURCE_REMOVE

    def remove(self) -> None:
        if self._id != 0:
            GLib.source_remove(self._id)
            self._id = 0
