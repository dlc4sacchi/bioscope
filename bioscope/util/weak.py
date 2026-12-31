# SPDX-License-Identifier: GPL-3.0-or-later
"""Callbacks that do not keep their widget alive."""

from collections.abc import Callable
from typing import Any


def weak(method: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a method of a GObject. Once the object is gone, calls do nothing.

    Python's own weak references do not work here: PyGObject drops the Python side
    of a widget and creates it again while the widget itself lives on.
    """
    owner, function = method.__self__.weak_ref(), method.__func__

    def call(*args: Any) -> Any:
        target = owner()
        return function(target, *args) if target is not None else None

    return call
