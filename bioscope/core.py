# SPDX-License-Identifier: GPL-3.0-or-later
"""The Rust player core, loaded with ctypes."""

import ctypes
import locale
import os
from ctypes import (
    POINTER,
    c_bool,
    c_char_p,
    c_double,
    c_int,
    c_int32,
    c_int64,
    c_size_t,
    c_uint32,
)
from enum import IntEnum
from functools import cache
from typing import Any

HANDLE = ctypes.c_void_p


class EventKind(IntEnum):
    """What happened in the player. Has to match `ffi.rs`."""

    FILE_LOADED = 1
    POSITION = 2
    DURATION = 3
    VIDEO_SIZE = 5
    ENDED = 7
    COMMAND_FAILED = 8
    SEEK_FAILED = 9
    CHAPTERS = 10
    LOAD_FAILED = 11
    # The first frame after loading or seeking is on screen
    RESTARTED = 12
    TITLE = 13


class Event(ctypes.Structure):
    _fields_ = (
        ("kind", c_uint32),
        ("value", c_double),
        ("width", c_int32),
        ("height", c_int32),
        ("dwidth", c_int32),
        ("dheight", c_int32),
        ("rotation", c_int32),
    )


class RawTrack(ctypes.Structure):
    _fields_ = (
        ("kind", c_uint32),
        ("id", c_int64),
        ("channels", c_int64),
        ("language", ctypes.c_char * 128),
        ("title", ctypes.c_char * 256),
    )


class RawChapter(ctypes.Structure):
    _fields_ = (("id", c_int64), ("time", c_double), ("title", ctypes.c_char * 256))


# Functions of the library without their prefix: the result, then what follows the handle
_FUNCTIONS: dict[str, tuple[Any, ...]] = {
    "destroy": (None,),
    "load": (c_int, c_char_p),
    "set_paused": (c_int, c_bool),
    "set_speed": (c_int, c_double),
    "set_volume": (c_int, c_double),
    "set_muted": (c_int, c_bool),
    "select_audio": (c_int, c_size_t),
    "select_subtitle": (c_int, c_int64),
    "seek": (c_int, c_int64, c_bool),
    "event_fd": (c_int,),
    "frame_fd": (c_int,),
    "lower_frame": (None,),
    "poll": (c_size_t, POINTER(Event), c_size_t),
    "title": (c_size_t, ctypes.c_void_p, c_size_t),
    "tracks": (c_size_t, ctypes.c_void_p, c_size_t),
    "chapters": (c_size_t, ctypes.c_void_p, c_size_t),
    "set_option": (c_int, c_char_p, c_char_p),
    "set_option_later": (c_int, c_char_p, c_char_p),
    "option": (c_int64, c_char_p, ctypes.c_void_p, c_size_t),
    "command": (c_int, POINTER(c_char_p), c_size_t),
    "create_renderer": (c_int, ctypes.c_void_p, c_int32, ctypes.c_void_p),
    "render": (c_int, c_int32, c_int32),
    "destroy_renderer": (None,),
}


@cache
def _load_library() -> tuple[Any, dict[str, Any]]:
    path = os.environ.get("BIOSCOPE_PLAYER_CORE")
    if not path:
        raise RuntimeError("Bioscope Rust player core is not configured")

    library = ctypes.CDLL(path)
    library.bioscope_player_create.argtypes = (c_char_p, c_bool)
    library.bioscope_player_create.restype = HANDLE
    functions = {}
    for function, (result, *arguments) in _FUNCTIONS.items():
        entry = getattr(library, f"bioscope_player_{function}")
        entry.argtypes = (HANDLE, *arguments)
        entry.restype = result
        functions[function] = entry
    return library.bioscope_player_create, functions


class Core:
    """One player. `still_frames` makes one that only shows frames for the seek bar preview."""

    def __init__(self, *, still_frames: bool = False) -> None:
        # libmpv refuses to work with decimal commas
        locale.setlocale(locale.LC_NUMERIC, "C")
        create, self._functions = _load_library()
        self._events = (Event * 16)()
        context = b"wayland" if os.environ.get("WAYLAND_DISPLAY") else b"x11egl"
        self._handle = create(context, still_frames)
        if not self._handle:
            raise RuntimeError("Could not create the Rust libmpv player core")

    def call(self, function: str, *arguments: Any) -> Any:
        """Call a function of the library for this player."""
        if not self._handle:
            raise RuntimeError("The player is closed")
        return self._functions[function](self._handle, *arguments)

    def poll(self) -> list[Event]:
        """Get what happened since the last call."""
        events = self._events
        count = self.call("poll", events, len(events))
        return events[:count]

    def close(self) -> None:
        """Free the player."""
        if self._handle:
            self.call("destroy")
            self._handle = None
