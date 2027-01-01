# SPDX-License-Identifier: GPL-3.0-or-later
"""Typed declarations for GObject signals with no return value."""

from gi.repository import GObject


def signal(name: str, *types: type | GObject.GType) -> GObject.Signal:
    """Declare the signal name and positional argument types together."""
    # The stubs inherit str.__new__, which omits Signal's keywords,
    # and accept Python classes only, excluding native types such as TYPE_INT64.
    return GObject.Signal(name=name, arg_types=types)  # pyright: ignore[reportCallIssue, reportArgumentType]
