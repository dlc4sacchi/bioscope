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
    sending: bool = False
    wanted: float | None = None
    revision: int = 0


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
        self._scan = 0
        window.connect("notify::is-active", self.read)

    def read(self, *_args: object) -> None:
        """Find the monitors and their levels, if they are wanted."""
        if (
            not state_settings.get_boolean("external-brightness")
            or not ddcutil_installed()
        ):
            self._scan += 1
            self._monitors.clear()
            return
        if self._window.is_active():
            self._scan += 1
            scan = self._scan
            _run(lambda output: self._on_detected(scan, output), "detect", "--brief")

    def _on_detected(self, scan: int, output: str | None) -> None:
        if scan != self._scan:
            return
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
            self._read_level(scan, connector, bus)

    def _read_level(self, scan: int, connector: str, bus: str) -> None:
        monitor = self._monitors.get(connector)
        if monitor and monitor.sending:
            return
        revision = monitor.revision if monitor else 0

        def read(output: str | None) -> None:
            # A write can start and finish while getvcp is still running.
            if scan != self._scan or (monitor and monitor.revision != revision):
                return
            if match := VALUE.search(output or ""):
                value, maximum = map(int, match.groups())
                self._monitors[connector] = _Monitor(bus, value / maximum, maximum)

        _run(read, "getvcp", FEATURE, "--brief", "--bus", bus)

    def level(self, connector: str) -> float | None:
        """From 0 to 1, or `None` if this monitor can't be adjusted."""
        if not (monitor := self._monitors.get(connector)):
            return None
        return monitor.level if monitor.wanted is None else monitor.wanted

    def set_level(self, connector: str, level: float) -> None:
        if monitor := self._monitors.get(connector):
            monitor.revision += 1
            monitor.wanted = level
            if not monitor.sending:
                self._send(connector, monitor)

    def _send(self, connector: str, monitor: _Monitor) -> None:
        # Coalesce only writes to the same physical monitor.
        level, monitor.wanted = monitor.wanted, None
        if level is None or self._monitors.get(connector) is not monitor:
            return
        monitor.level = level
        monitor.sending = True

        def done(_output: str | None) -> None:
            monitor.sending = False
            self._send(connector, monitor)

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
