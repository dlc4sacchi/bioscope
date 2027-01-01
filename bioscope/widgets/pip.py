# SPDX-License-Identifier: GPL-3.0-or-later
"""Picture-in-picture: the same window, small and with only the controls that matter.

Apps can't place windows or keep them on top on Wayland. GNOME extensions can, and find
picture-in-picture windows by their title. Some only look at it when a window opens. For
those the window closes and opens again instead of shrinking in place.
"""

from collections.abc import Callable
from math import sqrt
from typing import TYPE_CHECKING, Any

from gi.repository import Gio, GLib

from bioscope import logger, state_settings
from bioscope.util.source import SourceId

from .window_shape import Size, fit_size

type ExtensionInfo = dict[str, Any]

if TYPE_CHECKING:
    from bioscope.widgets.window import Window

# Not translated, extensions look for it
TITLE = "Picture-in-Picture"

WIDE = 16 / 9
MIN_WIDTH, MAX_WIDTH = 240, 1200
# Both have the same settings
EXTENSIONS = (
    "pip-corner@dlc4sacchi.github.io",
    "nextpinp@leonid.nasedkin",
)
EXTENSION_URL = "https://github.com/dlc4sacchi/pip-corner"
EXTENSION_ACTIVE = 1
# In the metadata of an extension that notices when an open window gets the title, and
# keeps windows in the shape they ask for
FOLLOWS_TITLE = "follows-title"

# Milliseconds
CLOSING_TIME = 60
RESTORING_TIME = 150


class PictureInPicture:
    """Switches a window between its normal and its small form."""

    def __init__(self, window: "Window") -> None:
        self.active = False
        self._window = window
        self._size = (0, 0)
        self._maximized = False
        self._transition = SourceId()
        self._opened: Size | None = None
        self._reopens = False
        find_extension(self._found_extension)

    def _found_extension(self, info: ExtensionInfo | None) -> None:
        self._reopens = info is not None and not info.get(FOLLOWS_TITLE)

    @property
    def transitioning(self) -> bool:
        return self._transition.added

    def toggle(self) -> None:
        """Enter or leave picture-in-picture."""
        if self.transitioning:
            return
        if self.active:
            self.leave()
        else:
            self.enter()

    def enter(self) -> None:
        """Open the video in a small window."""
        window = self._window
        ratio = window.shape.ratio
        if self.active or self.transitioning or ratio is None:
            return
        self._maximized = window.props.maximized
        # Also right while maximized, or on the way from an earlier change
        self._size = (
            window.shape.floating_size
            if window.props.fullscreened
            else window.get_default_size()
        )
        self.active = True
        self._change()

    def leave(self) -> None:
        """Go back to the normal window."""
        if not self.active:
            return
        self.remember_size()
        self.active = False
        self._change()

    def fit(self, ratio: float) -> None:
        """Take on a new shape."""
        if self.active and not self.transitioning and ratio > 0:
            self.remember_size()
            self._change()

    def teardown(self) -> None:
        """Remember the size and stop."""
        self.remember_size()
        self._transition.remove()

    def remember_size(self) -> None:
        """Use the current size the next time."""
        if not self.active or self.transitioning or not self._window.shape.is_floating:
            return
        size = self._window.get_width(), self._window.get_height()
        if min(size) > 0 and size != self._opened:
            width = round(sqrt(size[0] * size[1] * WIDE))
            state_settings.set_int("pip-width", max(MIN_WIDTH, min(MAX_WIDTH, width)))

    def _small_size(self, ratio: float) -> Size:
        width = max(MIN_WIDTH, min(MAX_WIDTH, state_settings.get_int("pip-width")))
        return fit_size(ratio, width**2 / WIDE, self._window.shape.screen, (160, 90))

    def _change(self) -> None:
        window = self._window
        self._transition.remove()
        window.shape.cancel_fullscreen_restore()
        window.shape.cancel_resize()
        window.close_popups()
        change = self._close if self._reopens else self._show
        if window.props.fullscreened or window.props.maximized:
            # The size and the next window would still be the ones from before
            window.unfullscreen()
            if window.props.maximized:
                window.unmaximize()

            def restore() -> None:
                window.set_default_size(*self._size)
                self._transition.add_timeout(RESTORING_TIME, change)

            self._transition.add_timeout(100, restore)
        else:
            change()

    def _close(self) -> None:
        self._window.set_visible(False)
        # A frame still on its way to the closed window would be an error on Wayland
        self._transition.add_timeout(CLOSING_TIME, self._show)

    def _show(self) -> None:
        window = self._window
        ratio = window.shape.ratio
        size = self._small_size(ratio) if self.active and ratio else self._size
        self._opened = size
        window.show_form()
        window.set_default_size(*size)
        window.present()
        if not self.active and self._maximized:
            # The system remembers the size the window has at that moment
            self._transition.add_timeout(RESTORING_TIME, window.maximize)


def find_extension(found: Callable[[ExtensionInfo | None], None]) -> None:
    """Look for an extension that places picture-in-picture windows."""
    try:
        bus = Gio.bus_get_sync(Gio.BusType.SESSION)
    except GLib.Error:
        found(None)
        return
    names = iter(EXTENSIONS)

    def look() -> None:
        if (name := next(names, None)) is None:
            found(None)
            return
        bus.call(
            "org.gnome.Shell",
            "/org/gnome/Shell",
            "org.gnome.Shell.Extensions",
            "GetExtensionInfo",
            GLib.Variant("(s)", (name,)),
            None,
            Gio.DBusCallFlags.NO_AUTO_START,
            2000,
            None,
            finished,
        )

    def finished(bus: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
        try:
            info = bus.call_finish(result).unpack()[0]
            if info.get("state") == EXTENSION_ACTIVE:
                found(info)
                return
        except GLib.Error as error:
            logger.debug("No picture-in-picture extension: %s", error)
        look()

    look()


def extension_settings(info: ExtensionInfo) -> Gio.Settings | None:
    """Get the settings of an extension."""
    try:
        source = Gio.SettingsSchemaSource.new_from_directory(
            f"{info['path']}/schemas", Gio.SettingsSchemaSource.get_default(), True
        )
        schema = source.lookup(info["settings-schema"], False)
    except (GLib.Error, KeyError) as error:
        logger.debug("No settings for the extension: %s", error)
        return None
    return schema and Gio.Settings.new_full(schema, None, None)
