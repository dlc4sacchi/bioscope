# SPDX-License-Identifier: GPL-3.0-or-later
"""Changes to the picture and timing that only apply to one video."""

from typing import TYPE_CHECKING, Any

from gi.repository import GLib

import bioscope
from bioscope import state_settings
from bioscope.utils import get_file_hash_identifier, read_state

if TYPE_CHECKING:
    from .window import Window

CROPS = ("", "fill", "16:9", "2.35:1", "4:3", "1:1", "9:16")

# Limits match the controls in the options menu.
LIMITS = {
    "audio-delay": (-60, 60),
    "sub-delay": (-60, 60),
    "video-aspect-override": (0.01, 100),
    "video-zoom": (-1, 2),
    "video-rotate": (0, 270),
    **dict.fromkeys(
        ("brightness", "contrast", "saturation", "gamma", "hue"), (-100, 100)
    ),
}


def option_value(name: str, value):
    """Older versions saved mpv's numeric strings."""
    neutral = -1 if name == "video-aspect-override" else 0
    if name == "video-aspect-override" and value in CROPS[2:]:
        across, down = map(float, value.split(":"))
        return across / down
    if isinstance(value, bool):
        return neutral
    try:
        number = float(value)
    except (ValueError, TypeError, OverflowError):
        return neutral
    low, high = LIMITS[name]
    if not low <= number <= high or (name == "video-rotate" and number % 90):
        return neutral
    return int(number) if number.is_integer() else number


def crop_size(crop: str, width: int, height: int, par: float) -> tuple[float, float]:
    """Visible source pixels, allowing for non-square pixels."""
    if crop not in CROPS[2:] or min(width, height, par) <= 0:
        return width, height
    across, down = map(float, crop.split(":"))
    ratio = across / down / par
    return min(width, height * ratio), min(height, width / ratio)


def crop_rectangle(crop: str, width: int, height: int, par: float) -> str:
    """Centre the crop in source pixels."""
    if crop not in CROPS[2:] or min(width, height, par) <= 0:
        return ""
    wide, tall = crop_size(crop, width, height, par)
    return f"{wide:.0f}x{tall:.0f}+{(width - wide) / 2:.0f}+{(height - tall) / 2:.0f}"


def zoom_label(zoom: float) -> str:
    return f"{2**zoom * 100:.0f}%"


def color_label(value: float) -> str:
    return f"{value:+.0f}" if value else "0"


def pan_after_zoom(
    length: float, space: float, before: float, after: float, pan: float, point: float
) -> float:
    """Where to move one axis of the video so that a point stays where it is.

    `length` is how long the video is without zoom, `space` how long the window is, and
    `point` counts from the middle. Like in mpv, the pan is relative to the zoomed video.
    """
    old, new = length * 2**before, length * 2**after
    # No black bars where the video is larger than the window
    room = max(0.0, (1 - space / new) / 2)
    return max(-room, min(room, pan + point / new - point / old))


# Mirrors the video. Unlike a video filter this works with hardware decoding.
FLIP_SHADER = """//!HOOK MAIN
//!BIND HOOKED
//!DESC flip
vec4 hook() {{ return HOOKED_tex({}); }}
"""


class VideoChanges:
    """What was changed for the video in a window."""

    def __init__(self, window: "Window") -> None:
        self._window = window
        self._crop = self._wanted_crop = ""
        self._flips = (False, False)
        self._zoom = 0.0
        self._pan = (0.0, 0.0)

    @property
    def active(self) -> list[str]:
        """Names of the per-video options that are not neutral."""
        names = {
            "height": _("subtitle height"),
            "crop": _("fill") if self._crop == "fill" else _("crop"),
            "flips": _("flip"),
            "audio-delay": _("audio delay"),
            "sub-delay": _("subtitle delay"),
            "video-aspect-override": _("shape"),
            "video-zoom": _("zoom"),
            "video-rotate": _("rotation"),
            "brightness": _("brightness"),
            "contrast": _("contrast"),
            "saturation": _("saturation"),
            "gamma": _("gamma"),
            "hue": _("hue"),
        }
        return [names[key] for key in self.saved]

    def reset(self) -> None:
        """Set every per-video option back to neutral."""
        self.apply({})
        self._window.shape.update_crop()

    @property
    def saved(self) -> dict[str, Any]:
        """The per-video options that are not neutral, to bring them back later."""
        changes: dict[str, Any] = {}
        play = self._window.play
        for name in LIMITS:
            raw = play.preview_options.get(name)
            value = option_value(name, play.get_number(name) if raw is None else raw)
            if value != 0 and not (name == "video-aspect-override" and value < 0):
                changes[name] = value
        for name, value in (
            ("height", self._window.tracks.subtitle_height),
            ("crop", self._wanted_crop or self._crop),
            ("flips", list(self._flips) if any(self._flips) else None),
        ):
            if value:
                changes[name] = value
        return changes

    def apply(self, changes: dict[str, Any]) -> None:
        """Set every option, neutral if it isn’t in `changes`."""
        if not isinstance(changes, dict):
            changes = {}
        self._window.shape.uncover()
        play = self._window.play
        for name in LIMITS:
            play.set_option(name, option_value(name, changes.get(name)))
        self._zoom = option_value("video-zoom", changes.get("video-zoom"))
        self._set_pan((0.0, 0.0))
        height = changes.get("height")
        self._window.tracks.set_subtitle_height(
            height if type(height) is int and 0 <= height <= 100 else 0
        )
        flips = changes.get("flips")
        if (
            not isinstance(flips, list)
            or len(flips) != 2
            or not all(isinstance(v, bool) for v in flips)
        ):
            flips = [False, False]
        self.set_flips(*flips)
        self._crop = ""
        play.set_option("panscan", 0)
        play.set_option("video-crop", "")
        crop = changes.get("crop")
        self._wanted_crop = crop if crop in CROPS else ""

    def apply_crop(self) -> None:
        """Recalculate the requested crop when the source dimensions change."""
        if crop := self._wanted_crop or self._crop:
            self.set_crop(crop)
        else:
            self._window.shape.update_crop()

    @staticmethod
    def remembered(uri: str) -> dict[str, Any]:
        """Get the changes from the last time a video was watched."""
        if not state_settings.get_boolean("remember-changes"):
            return {}
        return read_state("video_changes.json").get(get_file_hash_identifier(uri), {})

    @property
    def crop(self) -> str:
        """The shape the video is cropped to, or `fill` for that of the window."""
        return self._crop

    def set_crop(self, crop: str) -> None:
        """Cut off the edges of the video."""
        window = self._window
        crop = crop if crop in CROPS else ""
        rect = crop_rectangle(crop, *window.shape.source_size)
        if crop in CROPS[2:] and not rect:
            self._wanted_crop = crop
            return
        self._wanted_crop = ""
        self._crop = crop
        window.shape.uncover()
        window.play.set_option("panscan", int(self._crop == "fill"))
        window.play.set_option("video-crop", rect)
        window.shape.update_crop()

    @property
    def flips(self) -> tuple[bool, bool]:
        """Whether the video is mirrored sideways and upside down."""
        return self._flips

    def set_flips(self, across: bool, down: bool) -> None:
        """Mirror the video."""
        self._flips = (across, down)
        path = ""
        if across or down:
            x, y = (
                f"{'1.0 - ' if flip else ''}HOOKED_pos.{axis}"
                for flip, axis in ((across, "x"), (down, "y"))
            )
            shader = bioscope.state_path / f"flip-{int(across)}{int(down)}.glsl"
            try:
                shader.parent.mkdir(parents=True, exist_ok=True)
                GLib.file_set_contents_full(
                    str(shader),
                    FLIP_SHADER.format(f"vec2({x}, {y})").encode(),
                    GLib.FileSetContentsFlags.CONSISTENT,
                    0o600,
                )
                path = str(shader).replace(":", r"\:")
            except (OSError, GLib.Error) as error:
                bioscope.logger.warning("Cannot write flip shader: %s", error)
                self._flips = (False, False)
        self._window.play.set_option("glsl-shaders", path)

    @property
    def zoom(self) -> float:
        """How often the size of the video is doubled, 0 fits the window."""
        return self._zoom

    def set_zoom(self, zoom: float, pointer: tuple[float, float] | None = None) -> None:
        """Zoom, and keep what is under the pointer in place."""
        low, high = LIMITS["video-zoom"]
        zoom = max(low, min(high, zoom))
        # Stop at the original size on the way past it
        if zoom * self._zoom < 0 or abs(zoom) < 0.001:
            zoom = 0.0
        shape = self._window.shape
        area = self._window.video_overlay
        size = area.get_width(), area.get_height()
        if shape.ratio and all(size):
            fitted = min(size[0], size[1] * shape.ratio)
            self._set_pan(
                tuple(
                    pan_after_zoom(
                        length,
                        space,
                        self._zoom,
                        zoom,
                        pan,
                        0.0 if pointer is None else pointer[axis] - space / 2,
                    )
                    for axis, (length, space, pan) in enumerate(
                        zip(
                            (fitted, fitted / shape.ratio), size, self._pan, strict=True
                        )
                    )
                )
            )
        self._zoom = zoom
        self._window.play.set_option("video-zoom", f"{zoom:.4f}")

    def zoom_by(self, step: float, pointer: tuple[float, float] | None = None) -> None:
        self.set_zoom(self._zoom + step, pointer)
        icon = "zoom-in-symbolic" if step > 0 else "zoom-out-symbolic"
        self._window.osd.show_message(icon, zoom_label(self._zoom))

    def reset_zoom(self) -> None:
        self.set_zoom(0)
        self._window.osd.show_message("zoom-original-symbolic", zoom_label(0))

    def _set_pan(self, pan: tuple[float, float]) -> None:
        if pan == self._pan:
            return
        self._pan = pan
        for name, value in zip(("video-pan-x", "video-pan-y"), pan, strict=True):
            self._window.play.set_option(name, f"{value:.5f}")

    def step_color(self, name: str, step: int) -> None:
        """Change contrast and the like, a step at a time."""
        play = self._window.play
        low, high = LIMITS[name]
        value = max(low, min(high, round(play.get_number(name)) + step))
        play.set_option(name, value)
        names = {
            "brightness": _("Brightness"),
            "contrast": _("Contrast"),
            "saturation": _("Saturation"),
            "gamma": _("Gamma"),
        }
        self._window.osd.show_message(
            "preferences-color-symbolic", f"{names[name]} {color_label(value)}"
        )

    def rotate(self, degrees: int) -> None:
        """Rotate the video clockwise, relative to its current rotation."""
        self._window.play.rotate(degrees)
