# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Read and persist local state, validate addresses and discover videos."""

import os
import re
from collections.abc import Iterable
from pathlib import Path
from threading import Event, Lock
from typing import TYPE_CHECKING, Any, TypeGuard
from urllib.parse import unquote, urlparse

from gi.repository import Gio, GLib

import bioscope
from bioscope import logger
from bioscope.titles import clean_title, is_generic

if TYPE_CHECKING:
    from concurrent.futures import ThreadPoolExecutor

    from bioscope.play import MediaInfo

MAX_FOLDER_VIDEOS = 500
MEDIA_SCHEMES = ("file", "http", "https", "rtsp", "rtsps", "rtmp", "rtmps")

_state_lock = Lock()
_states: dict[Path, dict[str, Any]] = {}
_blocked: set[Path] = set()
_writer: "ThreadPoolExecutor | None" = None


def is_json_object(value: object) -> TypeGuard[dict[str, object]]:
    """Narrow a decoded JSON value without assuming the types of its fields."""
    return isinstance(value, dict)


def is_json_array(value: object) -> TypeGuard[list[object]]:
    """Check that the decoded value is a JSON array."""
    return isinstance(value, list)


def _load_state(path: Path) -> dict[str, Any]:
    import json
    from time import time_ns

    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        if not is_json_object(state):
            raise ValueError("Expected an object")
        if path.name == "playback_history.json":
            return {k: v for k, v in state.items() if type(v) is int and 0 <= v < 2**63}
        return state
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError) as error:
        logger.warning("Cannot read %s: %s", path, error)
        try:
            path.rename(path.with_suffix(f".json.bad-{time_ns()}"))
        except OSError as error:
            _blocked.add(path)
            logger.warning("Cannot move %s aside, disabling saves: %s", path, error)
        return {}


def read_state(name: str) -> dict[str, Any]:
    """Give callers their own mapping so edits never race the writer."""
    path = bioscope.state_path / name
    with _state_lock:
        if path not in _states:
            _states[path] = _load_state(path)
        return _states[path].copy()


def _save_state(path: Path, state: dict[str, Any]) -> None:
    import json

    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        flags = GLib.FileSetContentsFlags
        GLib.file_set_contents_full(
            str(path),
            json.dumps(state).encode(),
            flags.CONSISTENT | flags.DURABLE,
            0o600,
        )
    except (GLib.Error, OSError, TypeError, ValueError, RecursionError):
        logger.exception("Cannot save %s", path)


def write_state(name: str, state: dict[str, Any]) -> None:
    """Serialize snapshots in order on one worker."""
    global _writer
    path = bioscope.state_path / name
    with _state_lock:
        if path not in _states:
            _load_state(path)
        _states[path] = state.copy()
        if path in _blocked:
            return
        if _writer is None:
            from concurrent.futures import ThreadPoolExecutor

            _writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="state")
        _writer.submit(_save_state, path, _states[path])


def flush_state() -> None:
    """Wait for all pending replacements on shutdown."""
    global _writer
    with _state_lock:
        if _writer is not None:
            _writer.shutdown()
            _writer = None


def media_uri(uri: str) -> str | None:
    """Only give mpv ordinary media URLs or absolute files, including GIO mounts."""
    if uri != uri.strip() or any(ord(c) < 32 for c in uri):
        return None
    try:
        uri.encode()
        address = urlparse(uri)
        if address.scheme in MEDIA_SCHEMES and address.scheme != "file":
            if address.hostname and address.port != 0:
                return uri
            return None
        if not address.scheme:
            return None
        path = Gio.File.new_for_uri(uri).get_path()
        if path and os.path.isabs(path):
            return Path(path).as_uri()
    except ValueError:
        pass
    return None


def shareable_uri(uri: str) -> bool:
    """Keep credentials and opaque URL parameters inside the player."""
    try:
        address = urlparse(uri)
    except ValueError:
        return False
    return (
        address.scheme in MEDIA_SCHEMES
        and address.username is None
        and not (address.query or address.fragment or address.params)
    )


def media_name(uri: str) -> str:
    try:
        return Path(unquote(urlparse(uri).path)).name
    except ValueError:
        return ""


def videos_in(
    folder: Gio.File, *, recursive: bool = True, cancelled: Event | None = None
) -> list[Gio.File]:
    """List videos in natural order, limiting recursive folder imports."""

    def order(name: str) -> list[tuple[int, int | str]]:
        parts = re.split(r"(\d+)", name.casefold())
        return [
            (0, int(part)) if part.isdecimal() else (1, part) for part in parts if part
        ]

    found: list[Gio.File] = []
    if not (top := folder.get_path()):
        return found
    for path, folders, names in os.walk(top):
        if cancelled and cancelled.is_set():
            return []
        folders[:] = (
            sorted((f for f in folders if not f.startswith(".")), key=order)
            if recursive
            else []
        )
        for name in sorted(names, key=order):
            if cancelled and cancelled.is_set():
                return []
            if name.startswith("."):
                continue
            kind = Gio.content_type_guess(GLib.filename_display_name(name), None)[0]
            if Gio.content_type_is_mime_type(kind, "video/*"):
                full_path = os.path.join(path, name)
                if not os.path.isfile(full_path):
                    continue
                found.append(Gio.File.new_for_path(full_path))
                if recursive and len(found) >= MAX_FOLDER_VIDEOS:
                    return found
    return found


def expand_folders(
    gfiles: Iterable[Gio.File], *, cancelled: Event | None = None
) -> tuple[list[Gio.File], bool]:
    """Replace folders by the videos inside. Also tells whether one had none."""
    files: list[Gio.File] = []
    nothing_inside = False
    for gfile in gfiles:
        if cancelled and cancelled.is_set():
            return [], False
        if (
            not gfile.is_native()
            or gfile.query_file_type(Gio.FileQueryInfoFlags.NONE)
            != Gio.FileType.DIRECTORY
        ):
            files.append(gfile)
        elif videos := videos_in(gfile, cancelled=cancelled):
            files += videos
        else:
            nothing_inside = True
    return files, nothing_inside


def nanoseconds_to_timestamp(ns: int, *, hours: bool = False) -> str:
    """Convert `ns` to a human readable time stamp.

    In the format 1:23 or 1:23:45 depending on length.

    If `hours` is set to True, always return a string in the format 01:23:45.
    """
    h, remainder = divmod(max(0, int(ns) // 1_000_000_000), 3600)
    m, seconds = divmod(remainder, 60)
    if hours:
        return f"{h:02}:{m:02}:{seconds:02}"
    if h:
        return f"{h}:{m:02}:{seconds:02}"
    return f"{m}:{seconds:02}"


def get_title(media_info: "MediaInfo") -> str:
    """Get a useful title: the embedded one if it says something, or a clean file name."""
    name = media_name(media_info.uri)
    title = media_info.title
    if title and title not in (name, Path(name).stem) and not is_generic(title):
        return title
    return clean_title(name) if name else title


def lookup_action(action_map: Gio.ActionMap, name: str) -> Gio.SimpleAction | None:
    """Look up an action in `action_map` with type checking."""
    if isinstance(action := action_map.lookup_action(name), Gio.SimpleAction):
        return action

    return None


def get_file_hash_identifier(uri: str) -> str:
    """Prefer a stable host path for documents shared through the portal."""
    from hashlib import sha256

    if os.getenv("FLATPAK_ID") and uri.startswith("file:"):
        attr = "xattr::document-portal.host-path"
        try:
            info = Gio.File.new_for_uri(uri).query_info(
                attr, Gio.FileQueryInfoFlags.NONE
            )
            uri = info.get_attribute_as_string(attr) or uri
        except GLib.Error:
            pass
    return sha256(uri.encode()).hexdigest()
