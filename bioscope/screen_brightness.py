# SPDX-License-Identifier: GPL-3.0-or-later
"""The brightness of the screen a window is on, through GNOME or ddcutil."""

from collections.abc import Callable
from typing import Any

from gi.repository import Gio, GLib, Gtk

from bioscope import logger

from .external_brightness import ExternalBrightness

NAME = "org.gnome.Mutter.DisplayConfig"
PATH = "/org/gnome/Mutter/DisplayConfig"


class ScreenBrightness:
    """Reads and sets the brightness without ever waiting for it."""

    def __init__(self, window: Gtk.Window, on_set: Callable[[float], None]) -> None:
        self._window = window
        self._on_set = on_set
        self.external = ExternalBrightness(window)
        self._proxy: Gio.DBusProxy | None = None
        # Only the newest level is worth sending
        self._wanted: float | None = None
        self._sending = False
        Gio.DBusProxy.new_for_bus(
            Gio.BusType.SESSION,
            Gio.DBusProxyFlags.DO_NOT_AUTO_START,
            None,
            NAME,
            PATH,
            NAME,
            None,
            self._on_proxy,
        )

    def _on_proxy(self, _source: Gio.DBusProxy | None, result: Gio.AsyncResult) -> None:
        try:
            self._proxy = Gio.DBusProxy.new_for_bus_finish(result)
        except GLib.Error as error:
            logger.info("No control over the screen brightness: %s", error.message)

    @property
    def _connector(self) -> str | None:
        """Where the screen that the window is on is plugged in."""
        if not (surface := self._window.get_surface()):
            return None
        monitor = surface.get_display().get_monitor_at_surface(surface)
        return monitor and monitor.get_connector()

    @property
    def _backlight(self) -> tuple[int, dict[str, Any]] | None:
        """The backlight of the screen, and what identifies the state."""
        state = self._proxy and self._proxy.get_cached_property("Backlight")
        if not state or not (connector := self._connector):
            return None
        serial, backlights = state.unpack()
        for backlight in backlights:
            if (
                backlight.get("connector") == connector
                and backlight.get("active")
                and backlight.get("max", 0) > backlight.get("min", 0)
            ):
                return serial, backlight
        return None

    @property
    def level(self) -> float | None:
        """From 0 to 1, or `None` if this screen can't be adjusted."""
        if not (found := self._backlight):
            return self.external.level(self._connector or "")
        if self._wanted is not None:
            return self._wanted
        _serial, light = found
        level = (light["value"] - light["min"]) / (light["max"] - light["min"])
        return max(0.0, min(1.0, level))

    def set_level(self, level: float) -> None:
        self._on_set(level)
        if not self._backlight:
            self.external.set_level(self._connector or "", level)
            return
        self._wanted = level
        if not self._sending:
            self._send()

    def _send(self) -> None:
        if self._proxy is None or not (found := self._backlight):
            self._wanted = None
            return
        serial, light = found
        level = self._wanted
        value = round(light["min"] + (light["max"] - light["min"]) * level)
        self._sending = True

        def done(proxy: Gio.DBusProxy, result: Gio.AsyncResult) -> None:
            self._sending = False
            try:
                proxy.call_finish(result)
            except GLib.Error as error:
                logger.warning("Can’t set the brightness: %s", error.message)
                self._wanted = None
                return
            if self._wanted == level:
                self._wanted = None
            else:
                self._send()

        self._proxy.call(
            "SetBacklight",
            GLib.Variant("(usi)", (serial, light["connector"], value)),
            Gio.DBusCallFlags.NONE,
            1000,
            None,
            done,
        )
