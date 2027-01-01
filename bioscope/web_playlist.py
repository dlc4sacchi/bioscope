# SPDX-License-Identifier: GPL-3.0-or-later
"""Read web playlists without resolving each video's streams."""

import json
from urllib.parse import parse_qs, urlparse

from gi.repository import Gio, GLib

from bioscope.play_queue import QueueEntry
from bioscope.utils import is_json_array, is_json_object, media_uri

MAX_ENTRIES = 500


def is_playlist(uri: str) -> bool:
    """Leave direct video links on the normal mpv path."""
    if not uri.lower().startswith(("http://", "https://")) or not media_uri(uri):
        return False
    address = urlparse(uri)
    query = parse_qs(address.query)
    return bool(
        {"list", "playlist"} & query.keys()
        or {"playlist", "playlists", "sets", "album", "showcase"}
        & set(address.path.lower().split("/"))
    )


def start_playlist(uri: str) -> Gio.Subprocess:
    return Gio.Subprocess.new(
        [
            "yt-dlp",
            "--ignore-config",
            "--flat-playlist",
            "--yes-playlist",
            "--ignore-errors",
            "--playlist-end",
            str(MAX_ENTRIES),
            "-J",
            "--",
            uri,
        ],
        Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
    )


def read_playlist(process: Gio.Subprocess, uri: str) -> tuple[list[QueueEntry], int]:
    """Collect playable web URLs and locate the requested video among them."""
    try:
        _, output, _ = process.communicate()
        if output is None:
            return [], 0
        data = json.loads(output.get_data() or b"")
    except (GLib.Error, ValueError, RecursionError):
        return [], 0
    if not is_json_object(data) or not is_json_array(items := data.get("entries")):
        return [], 0
    address = urlparse(uri)
    wanted = parse_qs(address.query).get("v", [None])[0]
    if address.hostname == "youtu.be":
        wanted = address.path.strip("/")
    entries: list[QueueEntry] = []
    start = None
    for item in items[:MAX_ENTRIES]:
        if not is_json_object(item) or item.get("availability") not in (
            None,
            "public",
            "unlisted",
        ):
            continue
        url = item.get("webpage_url") or item.get("url")
        if (
            not isinstance(url, str)
            or not url.lower().startswith(("https://", "http://"))
            or not media_uri(url)
        ):
            continue
        title = item.get("title")
        if title in ("[Deleted video]", "[Private video]"):
            continue
        if not isinstance(title, str) or not title:
            title = url
        if (
            start is None
            and wanted
            and (
                item.get("id") == wanted
                or wanted in parse_qs(urlparse(url).query).get("v", [])
            )
        ):
            start = len(entries)
        title = title.replace("\0", "").encode(errors="replace").decode()
        entries.append(QueueEntry(Gio.File.new_for_uri(url), title=title))
    return entries, start or 0
