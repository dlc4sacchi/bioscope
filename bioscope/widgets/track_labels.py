# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel
"""Shared audio and subtitle labels for menus and on-screen feedback."""

from gettext import ngettext
from urllib.parse import unquote

from bioscope.languages import language_name
from bioscope.play import Track


def delay_label(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    return _("{:+d} ms").format(milliseconds) if milliseconds else _("0 ms")


def track_name(track: Track) -> str:
    """Describe an audio or subtitle track."""
    title = unquote(track.title)
    language = language_name(unquote(track.language))
    channels = track.channels
    if not language and not title:
        return (
            # Translators: The variable is the number of channels in an audio track
            ngettext(
                "Undetermined, {} Channel", "Undetermined, {} Channels", channels
            ).format(channels)
            if channels > 0
            else _("Undetermined Language")
        )
    return " – ".join(dict.fromkeys(part for part in (language, title) if part))
