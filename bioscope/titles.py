# SPDX-License-Identifier: GPL-3.0-or-later
"""Readable titles for file names."""

import re

# File names have at most 255 bytes, only web titles are longer
MAX_LENGTH = 300

_EXTENSION = re.compile(r"\.(?=[a-z0-9]*[a-z])[a-z0-9]{2,4}$", re.IGNORECASE)
_EPISODE = re.compile(
    r"\b(?:s(\d{1,2})[ ._-]*e|(\d{1,2})x)(\d{1,3})((?:-?[ex]\d{1,3}|-\d{1,3})*)\b",
    re.IGNORECASE,
)
_EXTRA = re.compile(r"(-?)[ex]?(\d{1,3})", re.IGNORECASE)
_YEAR = re.compile(r"[\s(\[]+((?:19|20)\d\d)[\s)\]]*$")
_RELEASE_TAG = re.compile(
    r"[\s(\[]+\b(?:480p|576p|720p|1080[pi]|1440p|2160p|4k|uhd|hdr(?:10)?|10-?bit|"
    r"web[ -]?(?:dl|rip)|blu[ -]?ray|b[dr]rip|dvd(?:rip)?|hdtv|(?:bd)?remux|proper|repack|"
    r"x26[45]|h[ .]?26[45]|hevc|avc|av1|xvid)\b",
    re.IGNORECASE,
)
_GENERIC = re.compile(r"(?:video|audio|title|track|untitled)[\s_-]*\d*", re.IGNORECASE)
_GROUP = re.compile(r"^\[[^\]]+\]\s*")
_SUFFIX = re.compile(r"(?:\s*\[(?!(?:19|20)\d\d\])[^\]]*\])+$")
_SPACES = re.compile(r"\s+")
_DOTS = re.compile(r"\.+(?!\s)")
_DATE = re.compile(r"\b((?:19|20)\d\d)[. _-](\d\d)[. _-](\d\d)\b")


def _episode(match: re.Match[str]) -> str:
    season = int(match[1] or match[2])
    extra = _EXTRA.sub(lambda m: f"{m[1]}E{int(m[2]):02}", match[4])
    return f"S{season:02}E{int(match[3]):02}{extra}"


def clean_title(name: str) -> str:
    """Drop release information while keeping dates and episode numbers."""
    name = name[:MAX_LENGTH]
    stem = _EXTENSION.sub("", name) or name
    title = _GROUP.sub("", stem).replace("_", " ")
    title = _DATE.sub(r"\1-\2-\3", title)
    title = _DOTS.sub(" ", title)
    title = _SUFFIX.sub("", title)
    if tag := _RELEASE_TAG.search(title):
        title = title[: tag.start()]
    title = _EPISODE.sub(_episode, title)
    title = _SPACES.sub(" ", title).strip(" -_.")
    if (year := _YEAR.search(title)) and year.start() > 0:
        title = f"{title[: year.start()]} ({year[1]})"
    return title or stem


def is_generic(title: str) -> bool:
    """Whether an embedded title says nothing about the video."""
    return not title.strip() or _GENERIC.fullmatch(title.strip()) is not None


def is_episode(name: str) -> bool:
    """Whether a file name contains a season and episode number."""
    return _EPISODE.search(name[:MAX_LENGTH].replace("_", " ")) is not None
