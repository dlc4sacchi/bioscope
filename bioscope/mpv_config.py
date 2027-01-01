# SPDX-License-Identifier: GPL-3.0-or-later
"""Configure libmpv for normal playback and low-latency preview frames."""

import locale
import os
from typing import Any

import mpv


def new_player(*, still_frames: bool) -> mpv.MPV:
    # libmpv requires a decimal point even in locales that use a comma.
    locale.setlocale(locale.LC_NUMERIC, "C")
    options: dict[str, Any]
    if still_frames:
        # Only decode keyframes, with a small buffer and no sound or subtitles.
        options = {
            "pause": True,
            "aid": "no",
            "sid": "no",
            "ao": "null",
            "ytdl": False,
            "scale": "bilinear",
            "cscale": "bilinear",
            "dscale": "bilinear",
            "sws-scaler": "fast-bilinear",
            "panscan": 1,
            "hr-seek": "no",
            "vd-lavc-threads": 2,
            "vd-lavc-fast": True,
            "vd-lavc-skiploopfilter": "all",
            "vd-lavc-software-fallback": 1,
            "demuxer-readahead-secs": 0,
            "demuxer-max-bytes": "128KiB",
            "dither": False,
            "linear-downscaling": False,
            "sigmoid-upscaling": False,
            "hdr-compute-peak": False,
        }
    else:
        options = {
            "vd-lavc-threads": 8,
            "demuxer-max-bytes": "64MiB",
            "demuxer-max-back-bytes": "32MiB",
            "sub-auto": "fuzzy",
            "audio-file-auto": "fuzzy",
            "sub-file-paths": "sub:subs:subtitles:Subs:Subtitles",
        }
    return mpv.MPV(
        vo="libmpv",
        gpu_context="wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11egl",
        hwdec="auto-safe",
        network_timeout=20,
        keep_open=True,
        video_timing_offset=0,
        audio_client_name="Bioscope",
        audio_fallback_to_null=True,
        title="${media-title}",
        msg_level="all=error",
        # Disable the scripts and shortcuts for mpv's own window.
        load_scripts=False,
        load_console=False,
        load_stats_overlay=False,
        load_auto_profiles="no",
        load_select=False,
        load_positioning=False,
        load_commands=False,
        load_context_menu=False,
        input_builtin_bindings=False,
        **options,
    )
