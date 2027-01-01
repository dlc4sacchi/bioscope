# SPDX-License-Identifier: GPL-3.0-or-later
"""Subset of python-mpv 1.0.8 used by Bioscope, including dynamic properties."""

from collections.abc import Callable
from concurrent.futures import Future
from typing import ClassVar, NotRequired, TypedDict

class MpvEventID:
    value: int
    START_FILE: ClassVar[int]
    END_FILE: ClassVar[int]
    FILE_LOADED: ClassVar[int]
    LOG_MESSAGE: ClassVar[int]
    SEEK: ClassVar[int]
    PLAYBACK_RESTART: ClassVar[int]

class MpvEventEndFile:
    EOF: ClassVar[int]
    REDIRECT: ClassVar[int]
    ERROR: ClassVar[int]
    reason: int
    playlist_insert_num_entries: int

class MpvEventLogMessage:
    prefix: str
    text: str | bytes

class MpvEvent:
    event_id: MpvEventID
    data: object

_Track = TypedDict(
    "_Track",
    {
        "type": str,
        "id": int,
        "lang": NotRequired[str | bytes],
        "title": NotRequired[str | bytes],
        "audio-channels": NotRequired[int],
    },
)
type _Observer = Callable[[str, object], None]
type _Reply = Callable[[Exception | None, object], None]

class MPV:
    pause: bool
    track_list: list[_Track] | None

    def __init__(self, **options: object) -> None: ...
    def register_event_callback(self, callback: Callable[[MpvEvent], None]) -> None: ...
    def unregister_event_callback(
        self, callback: Callable[[MpvEvent], None]
    ) -> None: ...
    def set_loglevel(self, level: str) -> None: ...
    def observe_property(self, name: str, handler: _Observer) -> None: ...
    def unobserve_property(self, name: str, handler: _Observer) -> None: ...
    def command(self, name: str, *args: object) -> object: ...
    def command_async(
        self, name: str, *args: object, callback: _Reply | None = ...
    ) -> Future[object]: ...
    def expand_text(self, text: str) -> str | bytes: ...
    def terminate(self) -> None: ...

class MpvGlGetProcAddressFn:
    def __init__(self, callback: Callable[[int | None, bytes], int | None]) -> None: ...

class MpvRenderContext:
    update_cb: Callable[[], object] | None

    def __init__(self, mpv: MPV, api_type: str, **kwargs: object) -> None: ...
    def update(self) -> bool: ...
    def render(
        self, *, opengl_fbo: dict[str, int], flip_y: bool, block_for_target_time: bool
    ) -> None: ...
    def free(self) -> None: ...
