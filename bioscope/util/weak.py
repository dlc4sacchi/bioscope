# SPDX-License-Identifier: GPL-3.0-or-later
"""Callbacks that do not keep their widget alive."""

from collections.abc import Callable
from types import MethodType
from typing import Any, cast

from gi.repository import GObject


def weak_ref[T: GObject.Object](owner: T) -> Callable[[], T | None]:
    """Preserve the concrete widget type when resolving a GObject weak reference."""
    return cast(Callable[[], T | None], owner.weak_ref())


def weak(method: Callable[..., Any]) -> Callable[..., Any]:
    """Wrap a method of a GObject. Once the object is gone, calls do nothing.

    Python's own weak references do not work here: PyGObject drops the Python side
    of a widget and creates it again while the widget itself lives on.
    """
    if not isinstance(method, MethodType):
        raise TypeError("Expected a bound GObject method")
    owner = cast(GObject.Object, method.__self__).weak_ref()
    function = method.__func__

    def call(*args: Any) -> Any:
        target = owner()
        return function(target, *args) if target is not None else None

    return call
