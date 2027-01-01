# SPDX-License-Identifier: GPL-3.0-or-later
"""Match preferred languages to the language tags reported by mpv."""

import gettext
from collections.abc import Sequence
from functools import cache
from pathlib import Path

from gi.repository import GLib


@cache
def _names() -> dict[str, str]:
    """Get English language names by their two and three letter codes, from iso-codes."""
    import json

    names: dict[str, str] = {}
    for directory in GLib.get_system_data_dirs():
        try:
            data = json.loads(
                Path(directory, "iso-codes/json/iso_639-2.json").read_text("utf-8")
            )
        except (OSError, ValueError):
            continue
        for language in data.get("639-2", ()):
            for key in ("alpha_2", "alpha_3", "bibliographic"):
                if code := language.get(key):
                    names[code] = language["name"]
        break
    return names


def language_name(code: str) -> str:
    """Get a readable name for a code like `eng` or `pt-BR`, or the code if it is unknown."""
    base, _separator, region = code.partition("-")
    if not (name := _names().get(base.lower())):
        return code
    # Some have several names, like “Spanish; Castilian”
    name = gettext.dgettext("iso_639-2", name).split(";")[0]
    return f"{name} ({region})" if region else name


def matching_language(codes: Sequence[str], wanted: Sequence[str]) -> int:
    """Get the index of the first code in a wanted language, or -1. `en`, `eng` and `en-GB` match."""

    def base(code: str) -> str:
        return language_name(code.replace("_", "-").partition("-")[0]).lower()

    names = [base(code) if code else "" for code in codes]
    for language in wanted:
        if language and (name := base(language)) in names:
            return names.index(name)
    return -1
