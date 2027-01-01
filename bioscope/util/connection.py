# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2026 The Sushi authors
"""Manage the lifetime of signal handlers connected to GObjects."""

# Adapted from https://gitlab.gnome.org/GNOME/sushi/-/tree/main/src/util/connection.js

from collections.abc import Callable
from typing import Any

from gi.repository import GObject


class Connection:
    """A wrapper around a GObject signal connection that simplifies disconnect/cleanup."""

    def __init__(
        self, signal: str, fn: Callable[..., Any], source: GObject.Object | None = None
    ) -> None:
        """Define the signal and callback the connection should manage."""
        self._id = 0
        self._object = None
        self._signal = signal
        self._function = fn
        if source is not None:
            self.connect(source)

    def connect(self, source: GObject.Object) -> None:
        """Create a connection to `source`, replacing any existing one."""
        self.disconnect()
        self._id = source.connect(self._signal, self._function)
        self._object = source

    def disconnect(self) -> None:
        """Release the signal source, including empty queues."""
        if self._object is not None:
            if self._object.handler_is_connected(self._id):
                self._object.disconnect(self._id)
            self._object = None
            self._id = 0
