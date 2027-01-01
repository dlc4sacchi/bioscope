# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""The size of a new window, and the shape it should keep after that."""

from math import sqrt
from typing import TYPE_CHECKING, cast

from gi.repository import Gdk, Gio, GLib, Gtk

from bioscope import state_settings
from bioscope.util.connection import Connection
from bioscope.util.source import SourceId

from .video_changes import crop_size

if TYPE_CHECKING:
    from .window import Window

Size = tuple[int, int]
SMALL_SCREEN_AREA = 1280 * 1024
SAME_SHAPE = 0.02
State = Gdk.ToplevelState
FIXED = (
    State.FULLSCREEN
    | State.MAXIMIZED
    | State.TILED
    | State.TOP_TILED
    | State.RIGHT_TILED
    | State.BOTTOM_TILED
    | State.LEFT_TILED
)


def rotated(width: int, height: int, rotation: int) -> Size:
    return (height, width) if rotation % 180 else (width, height)


def fit_size(ratio: float, area: float, screen: Size, minimum: Size = (1, 1)) -> Size:
    """Preserve area within the available space. Round only the final dimensions."""
    least = max(minimum[0], minimum[1] * ratio)
    most = min(screen[0], screen[1] * ratio)
    width = min(max(sqrt(area * ratio), least), most)
    return max(1, minimum[0], round(width)), max(1, minimum[1], round(width / ratio))


def initial_size(video: Size, screen: Size, scale: float) -> Size:
    """Fit the video without upscaling, allowing for the panel and window controls."""
    width, height = screen
    area = width * height
    panel = 105  # Monitor geometry is already in logical pixels
    share = 0.8 if area * scale**2 <= SMALL_SCREEN_AREA else 0.4
    return fit_size(
        video[0] / video[1],
        min(video[0] * video[1], area * share),
        (
            width - 20 if width > 20 else width,
            height - panel if height > panel else height,
        ),
    )


class WindowShape:
    """Sizes the window for its first video. The rest is up to the system.

    Apps can't hold a window to a shape while an edge is dragged, and resizing it in steps
    stutters while a video loads. `wanted` tells GNOME extensions which shape to keep.
    """

    source_size: tuple[int, int, float]

    def __init__(self, window: "Window") -> None:
        self._window = window
        self.ratio: float | None = None
        self.source_size = (0, 0, 1.0)
        self.windowed_size: Size | None = None
        self._sized = False
        # GTK makes the actions of a window available on D-Bus
        self.wanted = Gio.SimpleAction.new_stateful(
            "aspect-ratio", None, GLib.Variant("d", 0)
        )
        self._covering = False
        self._resize_source = SourceId()
        self._restore_source = SourceId()
        self._map = Connection("map", self._size_window)

    def teardown(self) -> None:
        self.cancel_resize()
        self.cancel_fullscreen_restore()

    def remember_size(self, width: int, height: int) -> None:
        if (
            width > 0
            and height > 0
            and not self._window.pip.active
            and self.is_floating
            and not self._restore_source.added
        ):
            self.windowed_size = (width, height)

    def cancel_fullscreen_restore(self) -> None:
        self._restore_source.remove()

    def on_fullscreened(self, window: "Window", _spec: object) -> None:
        self.cancel_resize()
        if window.props.fullscreened:
            self.cancel_fullscreen_restore()
        elif not window.pip.active:
            # Give the compositor time to apply the windowed state.
            self._restore_source.add_timeout(100, self.restore_windowed_size)
        for controls in (window.window_controls_start, window.window_controls_end):
            controls.set_visible(
                not window.props.fullscreened and not controls.get_empty()
            )

    def cancel_resize(self) -> None:
        self._map.disconnect()
        self._resize_source.remove()

    @property
    def is_floating(self) -> bool:
        window = self._window
        surface = window.get_surface()
        return (
            not window.props.fullscreened
            and not window.props.maximized
            and surface is not None
            and not cast(Gdk.Toplevel, surface).get_state() & FIXED
        )

    @property
    def screen(self) -> Size:
        window = self._window
        surface = window.get_surface()
        if surface and (
            monitor := surface.get_display().get_monitor_at_surface(surface)
        ):
            rect = monitor.get_geometry()
            return rect.width, rect.height
        return (2**31 - 1, 2**31 - 1)

    @property
    def floating_size(self) -> Size:
        window = self._window
        if window.props.fullscreened and self.windowed_size:
            return self.windowed_size
        if not self.is_floating:
            return window.get_default_size()
        return window.get_width(), window.get_height()

    def reset_video(self) -> None:
        """Release the old shape, including on errors and the start page."""
        self.cancel_resize()
        self.ratio = None
        self.source_size = (0, 0, 1.0)
        self._covering = False
        self.publish()

    def update_crop(self) -> None:
        """mpv reports source dimensions even when the picture is cropped."""
        width, height, par = self.source_size
        if not width or not height:
            return
        wide, tall = crop_size(self._window.changes.crop, width, height, par)
        self._video = rotated(
            max(1, round(wide * par)), max(1, round(tall)), self._window.play.rotation
        )
        self.ratio = self._video[0] / self._video[1]
        if self._sized:
            self.fit()

    def on_video_size(self, width: int, height: int) -> None:
        """Take over the size of a new video."""
        if min(width, height) <= 0:
            return
        window = self._window
        play = window.play
        dw = play.dwidth if play.dwidth > 0 else width
        dh = play.dheight if play.dheight > 0 else height
        self.source_size = width, height, dw * height / (dh * width)
        window.changes.apply_crop()
        if self._sized:
            return
        self._sized = True
        if not window.is_visible():
            self._map.connect(window)
        elif self.is_floating:
            self._resize_source.add_timeout(100, self._size_window)
        else:
            self.publish()

    def _size_window(self, *_args: object) -> None:
        self._map.disconnect()
        window = self._window
        if self.is_floating and not window.pip.active:
            scale = window.get_scale_factor()
            window.set_gravity(Gtk.WindowGravity.CENTER)
            window.set_default_size(*initial_size(self._video, self.screen, scale))
            window.set_gravity(Gtk.WindowGravity.TOP_START)
        self.publish()

    def fit(self) -> None:
        """Ask for the shape of the current video."""
        window = self._window
        width, height = window.get_width(), window.get_height()
        if (
            window.pip.active
            and not window.pip.transitioning
            and self.ratio
            and height
            and abs(width / height / self.ratio - 1) > SAME_SHAPE
        ):
            window.pip.fit(self.ratio)
        else:
            self.publish()
            self.hide_rounding(width, height)

    def publish(self) -> None:
        """Tell the system which shape to keep, or 0 for any."""
        locked = self._window.pip.active or state_settings.get_boolean("lock-shape")
        ratio = self.ratio if locked else None
        self.wanted.set_state(GLib.Variant("d", ratio or 0))

    def uncover(self) -> None:
        self._covering = False

    def hide_rounding(self, width: int, height: int) -> None:
        """Cover the thin black line that is left because sizes are whole pixels."""
        ratio = self.ratio
        covering = ratio is not None and abs(width - height * ratio) <= 1 + ratio
        if covering != self._covering and self._window.changes.crop != "fill":
            self._covering = covering
            self._window.play.set_option_later("panscan", str(int(covering)))

    def restore_windowed_size(self) -> None:
        if (
            self.windowed_size
            and self.is_floating
            and not self._window.pip.active
            and not self._window.pip.transitioning
            and self.floating_size != self.windowed_size
        ):
            self._window.set_default_size(*self.windowed_size)
