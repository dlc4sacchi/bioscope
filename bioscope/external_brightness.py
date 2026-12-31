# SPDX-License-Identifier: GPL-3.0-or-later
"""The brightness of external monitors, through ddcutil if it is installed."""

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from gi.repository import Gio, GLib, Gtk

from bioscope import logger, state_settings

# What monitors call their brightness
FEATURE = "10"
MONITOR = re.compile(
    r"^Display \d+\n\s+I2C bus:\s+/dev/i2c-(\d+)\n\s+DRM connector:\s+card\d+-(\S+)",
    re.MULTILINE,
)
VALUE = re.compile(rf"^VCP {FEATURE} C (\d+) ([1-9]\d*)", re.MULTILINE)

# The sandbox keeps monitors out of reach
SANDBOXED = Path("/.flatpak-info").exists()


@dataclass
class _Monitor:
    bus: str
    level: float
    maximum: int


def ddcutil_installed() -> bool:
    return GLib.find_program_in_path("ddcutil") is not None


def monitors_reachable() -> bool:
    """Whether the system lets this user talk to monitors.

    That can take a restart after installing ddcutil.
    """
    return any(
        os.access(path, os.R_OK | os.W_OK) for path in Path("/dev").glob("i2c-*")
    )


class ExternalBrightness:
    """Reads the monitors whenever the window becomes active, setting is then instant."""

    def __init__(self, window: Gtk.Window) -> None:
        self._window = window
        self._monitors: dict[str, _Monitor] = {}
        # Only the newest level is worth sending
        self._wanted: float | None = None
        self._sending = False
        window.connect("notify::is-active", self.read)

    def read(self, *_args: object) -> None:
        """Find the monitors and their levels, if they are wanted."""
        if not self._window.is_active():
            return
        if state_settings.get_boolean("external-brightness") and ddcutil_installed():
            _run(self._on_detected, "detect", "--brief")
        else:
            self._monitors = {}

    def _on_detected(self, output: str | None) -> None:
        found = {
            # Without the letter that only the kernel uses
            connector.replace("HDMI-A-", "HDMI-"): bus
            for bus, connector in MONITOR.findall(output or "")
        }
        self._monitors = {
            connector: monitor
            for connector, monitor in self._monitors.items()
            if found.get(connector) == monitor.bus
        }
        for connector, bus in found.items():

            def read(output: str | None, connector=connector, bus=bus) -> None:
                if match := VALUE.search(output or ""):
                    value, maximum = map(int, match.groups())
                    self._monitors[connector] = _Monitor(bus, value / maximum, maximum)

            _run(read, "getvcp", FEATURE, "--brief", "--bus", bus)

    def level(self, connector: str) -> float | None:
        """From 0 to 1, or `None` if this monitor can't be adjusted."""
        if not (monitor := self._monitors.get(connector)):
            return None
        return monitor.level if self._wanted is None else self._wanted

    def set_level(self, connector: str, level: float) -> None:
        self._wanted = level
        if not self._sending:
            self._send(connector)

    def _send(self, connector: str) -> None:
        level, self._wanted = self._wanted, None
        if level is None or not (monitor := self._monitors.get(connector)):
            return
        monitor.level = level
        self._sending = True

        def done(_output: str | None) -> None:
            self._sending = False
            self._send(connector)

        value = str(round(level * monitor.maximum))
        _run(done, "setvcp", FEATURE, value, "--noverify", "--bus", monitor.bus)


def _run(done: Callable[[str | None], None], *arguments: str) -> None:
    """Call `done` with what ddcutil prints, or `None` if it fails."""

    def finished(process: Gio.Subprocess, result: Gio.AsyncResult) -> None:
        try:
            _success, output, _error = process.communicate_utf8_finish(result)
        except GLib.Error as error:
            logger.warning("Can’t read from ddcutil: %s", error.message)
            output = None
        done(output if process.get_successful() else None)

    try:
        Gio.Subprocess.new(
            ["ddcutil", "--skip-ddc-checks", *arguments],
            Gio.SubprocessFlags.STDOUT_PIPE | Gio.SubprocessFlags.STDERR_SILENCE,
        ).communicate_utf8_async(None, None, finished)
    except GLib.Error as error:
        logger.warning("Can’t start ddcutil: %s", error.message)
        done(None)
