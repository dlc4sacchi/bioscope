# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in test of the installed player on real Wayland displays with GPU decoding."""

import os
import runpy
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from sample import make_video


def exercise(binary: Path, video: Path) -> None:
    # Load the installation paths and translated messages from the actual launcher.
    launcher = runpy.run_path(str(binary))
    import gi

    gi.require_version("Gtk", "4.0")
    gi.require_version("Adw", "1")
    from gi.repository import Gio, GLib

    def wait_for(condition, description):
        loop = GLib.MainLoop()
        deadline = time.monotonic() + 8

        def check():
            if condition() or time.monotonic() >= deadline:
                loop.quit()
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add(25, check)
        loop.run()
        if not condition():
            details = {
                name: window.play.get_option(name)
                for name in ("time-pos", "pause", "eof-reached", "hwdec-current")
            }
            raise TimeoutError(f"{description}, mpv reported {details}")

    resource = Path(launcher["pkgdatadir"]) / "bioscope.gresource"
    Gio.resources_register(Gio.Resource.load(str(resource)))
    GLib.set_application_name("Bioscope")
    GLib.set_prgname("bioscope")
    import bioscope
    from bioscope import main

    app = bioscope.app = main.Application()
    app.register()
    app.activate()
    window = app.get_windows()[0]
    try:
        display = window.get_display()
        monitors = list(display.get_monitors())
        if not monitors:
            raise RuntimeError("No Wayland monitors available")
        print(type(display).__name__, len(monitors), "displays")
        window.play_video(Gio.File.new_for_path(str(video)))
        wait_for(lambda: window.playback_state.position > 0, "playback did not start")
        decoder = window.play.get_option("hwdec-current")
        print("H.264 hardware decoder:", decoder)
        if not decoder or decoder == "no":
            raise RuntimeError("mpv fell back to software decoding")
        for monitor in monitors:
            connector = monitor.get_connector()
            rect = monitor.get_geometry()
            expected = (rect.width, rect.height)
            window.fullscreen_on_monitor(monitor)
            wait_for(
                lambda connector=connector, expected=expected: (
                    window.is_fullscreen()
                    and window.brightness._connector == connector
                    and window.shape.screen == expected
                ),
                f"fullscreen on {connector} at {expected}",
            )
            start = window.playback_state.position
            wait_for(
                lambda start=start: (
                    window.playback_state.position > start + 500_000_000
                ),
                f"playback stalled on {connector}",
            )
            if window.picture.get_error() or not window.picture.get_mapped():
                raise RuntimeError(f"No OpenGL picture on {connector}")
            print(connector, *expected, "fullscreen, playback advanced")
            window.unfullscreen()
            wait_for(lambda: not window.is_fullscreen(), "leaving fullscreen")
    finally:
        window.close()
        app.quit()


if __name__ == "__main__":
    if len(sys.argv) == 3:
        exercise(Path(sys.argv[1]), Path(sys.argv[2]))
    elif len(sys.argv) == 2 and os.environ.get("WAYLAND_DISPLAY"):
        binary = Path(sys.argv[1]).resolve(strict=True)
        with tempfile.TemporaryDirectory() as home:
            video = Path(home) / "sample.mp4"
            make_video(
                video, "testsrc2=size=1280x720:rate=24:duration=30", codec="libx264"
            )
            from gi.repository import Gio

            socket = Path(os.environ["XDG_RUNTIME_DIR"]) / os.environ["WAYLAND_DISPLAY"]
            bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
            bus.up()
            env = dict(
                os.environ,
                WAYLAND_DISPLAY=str(socket),
                XDG_RUNTIME_DIR=home,
                DBUS_SESSION_BUS_ADDRESS=bus.get_bus_address(),
                GDK_BACKEND="wayland",
                GSETTINGS_SCHEMA_DIR=str(binary.parents[1] / "share/glib-2.0/schemas"),
                GSETTINGS_BACKEND="memory",
                GIO_USE_VFS="local",
                GIO_USE_PORTALS="0",
                GTK_A11Y="none",
                XDG_DATA_HOME=home + "/data",
                XDG_STATE_HOME=home + "/state",
                XDG_CONFIG_HOME=home + "/config",
                XDG_CACHE_HOME=home + "/cache",
            )
            try:
                subprocess.run(
                    [sys.executable, __file__, binary, video],
                    env=env,
                    check=True,
                    timeout=60,
                )
            finally:
                bus.down()
    else:
        sys.exit(
            "Run in a Wayland session: python3 tests/displays.py /path/to/bin/bioscope"
        )
