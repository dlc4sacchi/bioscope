# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Translate user preferences into mpv options."""

from gi.repository import Gdk, Gio, Gtk, Pango, PangoCairo

from bioscope import state_settings
from bioscope.play import MpvPlayer

# The player's own, for a video 720 pixels high
SUBTITLE_SIZE = 38
BOX_MARGIN = 8


def subtitle_font(settings: Gio.Settings) -> str:
    return _resolve_family(settings.get_string("subtitle-font") or "Sans")


def _resolve_family(family: str) -> str:
    """Get a font that is installed.

    The player looks for names like "Sans" on its own, and finds one without Latin
    letters first. It then takes only the missing ones from another font.
    """
    fonts = PangoCairo.FontMap.get_default()
    wanted = Pango.FontDescription()
    wanted.set_family(family)
    font = fonts.load_font(fonts.create_context(), wanted)
    return (font and font.describe().get_family()) or "sans-serif"


def subtitle_color(settings: Gio.Settings, key: str) -> Gdk.RGBA:
    """Read a color. The player wants the opacity first: #AARRGGBB."""
    text = settings.get_string(key)
    if len(text) == 9:
        text = f"#{text[3:]}{text[1:3]}"
    color = Gdk.RGBA()
    color.parse(text)
    return color


def apply_setting(play: MpvPlayer, settings: Gio.Settings, key: str) -> None:
    """Pass a setting on to the player."""

    def languages() -> str:
        return ",".join(settings.get_string(key).replace(",", " ").split())

    options: dict[str, object] = {}
    match key:
        case "subtitle-scale":
            options["sub-scale"] = settings.get_double(key)
        case "subtitle-style":
            style = settings.get_string(key)
            options["sub-ass-override"] = (
                style if style in ("force", "strip") else "scale"
            )
        case "subtitle-font":
            family = subtitle_font(settings)
            # Some Fedora fontconfig rules redirect the family name in libass.
            # Use its alias only where it resolves to the same installed face.
            if family == "Nimbus Mono PS" and _resolve_family("Courier") == family:
                family = "Courier"
            options["sub-font"] = family
        case "subtitle-color" | "subtitle-outline-color":
            options[key.replace("subtitle", "sub")] = settings.get_string(key)
        case "subtitle-bold" | "subtitle-italic":
            options[key.replace("subtitle", "sub")] = settings.get_boolean(key)
        case "subtitle-spacing":
            options["sub-spacing"] = settings.get_double(key)
        case "subtitle-outline":
            options["sub-outline-size"] = settings.get_double(key)
        case (
            "subtitle-background"
            | "subtitle-background-color"
            | "subtitle-shadow"
            | "subtitle-shadow-color"
        ):
            # A box takes the place of the shadow, and its settings
            box = settings.get_boolean("subtitle-background")
            options["sub-border-style"] = (
                "background-box" if box else "outline-and-shadow"
            )
            options["sub-shadow-offset"] = (
                BOX_MARGIN if box else settings.get_double("subtitle-shadow")
            )
            options["sub-back-color"] = settings.get_string(
                "subtitle-background-color" if box else "subtitle-shadow-color"
            )
        case "subtitle-languages":
            options["slang"] = languages()
        case "audio-languages":
            options["alang"] = languages()
        case "even-loudness":
            options["af"] = (
                "lavfi=[dynaudnorm=f=250:g=11]" if settings.get_boolean(key) else ""
            )
        case "hardware-decoding":
            options["hwdec"] = "auto-safe" if settings.get_boolean(key) else "no"
        case _:
            return
    for option, value in options.items():
        play.set_option(option, value)


def web_format(window: Gtk.Window) -> str:
    """Limit videos from the web to what the screen can show. Smaller ones start faster."""
    quality = state_settings.get_string("web-quality")
    if quality == "best":
        return "bestvideo+bestaudio/best"
    if quality == "screen":
        height = 1080
        surface = window.get_surface()
        if surface and (
            monitor := surface.get_display().get_monitor_at_surface(surface)
        ):
            area = monitor.get_geometry()
            height = min(area.width, area.height) * monitor.get_scale()
        # The next step up, 1200 pixels are closer to 1080 than to 1440
        quality = next(
            (step for step in (720, 1080, 1440) if height <= step * 1.15), 2160
        )
    return f"bestvideo[height<=?{quality}]+bestaudio/best[height<=?{quality}]/best"
