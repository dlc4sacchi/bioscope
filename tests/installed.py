# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the installed GTK application on a disposable display and session bus."""

import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from threading import Thread

from gi.repository import Gio, GLib
from sample import make_video

APP = "io.github.dlc4sacchi.Bioscope"
ROOT = "org.mpris.MediaPlayer2"
PLAYER = ROOT + ".Player"
PROPERTIES = "org.freedesktop.DBus.Properties"
TIMEOUT_SECONDS = 10


class InstalledPlayer(unittest.TestCase):
    def setUp(self):
        # No desktop services or file portals on this private bus. TestDBus
        # clears DISPLAY, so preserve the isolated Xvfb display for the child.
        display = os.environ["DISPLAY"]
        bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        bus.up()
        self.addCleanup(bus.down)
        os.environ["DISPLAY"] = display
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.first = folder / "first.mp4"
        self.second = folder / "second.mp4"
        make_video(self.first, "testsrc2=size=320x180:rate=24:duration=30")
        shutil.copyfile(self.first, self.second)
        self.output = self.enterContext(tempfile.TemporaryFile())
        self.app = subprocess.Popen(
            [sys.argv[1], self.first, self.second],
            stdout=self.output,
            stderr=subprocess.STDOUT,
        )
        self.addCleanup(self.stop)
        subprocess.run(
            ["gdbus", "wait", "--session", "--timeout", "15", f"{ROOT}.{APP}"],
            check=True,
        )
        flags = Gio.DBusConnectionFlags
        self.bus = Gio.DBusConnection.new_for_address_sync(
            bus.get_bus_address(),
            flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION,
        )
        self.addCleanup(self.bus.close_sync, None)

    def stop(self):
        if self.app.poll() is None:
            self.app.kill()
            self.app.wait()
        self.output.seek(0)
        log = self.output.read().decode(errors="replace")
        if self.app.returncode:
            print(log, file=sys.stderr)
        self.assertNotIn("Traceback", log)
        self.assertNotIn("CRITICAL", log)
        self.assertNotIn("PRIVATE_TEST_TOKEN", log)
        for key in ("XDG_DATA_HOME", "XDG_STATE_HOME"):
            for file in Path(os.environ[key]).rglob("*"):
                if file.is_file():
                    self.assertNotIn(
                        b"PRIVATE_TEST_TOKEN", file.read_bytes(), str(file)
                    )

    def call(self, interface, method, params=None):
        return self.bus.call_sync(
            f"{ROOT}.{APP}",
            "/org/mpris/MediaPlayer2",
            interface,
            method,
            params,
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_SECONDS * 1000,
            None,
        ).unpack()

    def read(self, name):
        return self.call(PROPERTIES, "Get", GLib.Variant("(ss)", (PLAYER, name)))[0]

    def activate(self, name):
        self.bus.call_sync(
            APP,
            "/" + APP.replace(".", "/") + "/window/1",
            "org.gtk.Actions",
            "Activate",
            GLib.Variant("(sava{sv})", (name, [], {})),
            None,
            Gio.DBusCallFlags.NONE,
            TIMEOUT_SECONDS * 1000,
            None,
        )

    def wait_for(self, name, matches):
        deadline = time.monotonic() + TIMEOUT_SECONDS
        while not matches(value := self.read(name)):
            if time.monotonic() > deadline:
                self.fail(f"Timed out waiting for {name}, last value {value!r}")
            time.sleep(0.05)

    def test_private_stream(self):
        """Play a real signed link without contacting an external service."""
        video = self.first.read_bytes()

        class Stream(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/sample.mp4?token=PRIVATE_TEST_TOKEN":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "video/mp4")
                self.send_header("Content-Length", str(len(video)))
                self.end_headers()
                self.wfile.write(video)

            def log_message(self, *_args):
                pass

        with HTTPServer(("127.0.0.1", 0), Stream) as server:
            worker = Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                self.wait_for(
                    "Metadata", lambda m: m.get("xesam:url") == self.first.as_uri()
                )
                track = self.read("Metadata")["mpris:trackid"]
                link = f"http://127.0.0.1:{server.server_port}/sample.mp4?token=PRIVATE_TEST_TOKEN"
                self.call(PLAYER, "OpenUri", GLib.Variant("(s)", (link,)))
                self.wait_for(
                    "Metadata", lambda m: bool(m) and m["mpris:trackid"] != track
                )
                self.wait_for("PlaybackStatus", lambda status: status == "Playing")
                self.wait_for("Position", lambda pos: pos > 0)
                metadata = self.read("Metadata")
                self.assertNotIn("xesam:url", metadata)
                self.assertNotIn("PRIVATE_TEST_TOKEN", str(metadata))
                self.call(ROOT, "Quit")
                self.assertEqual(self.app.wait(timeout=TIMEOUT_SECONDS), 0)
            finally:
                server.shutdown()
                worker.join()

    def test_playback_and_queue(self):
        self.wait_for("Metadata", lambda m: m.get("xesam:url") == self.first.as_uri())
        self.wait_for("PlaybackStatus", lambda status: status == "Playing")
        self.wait_for("Position", lambda pos: pos > 0)
        self.activate("toggle-playback")
        self.wait_for("PlaybackStatus", lambda status: status == "Paused")
        start = self.read("Position")
        self.call(PLAYER, "Seek", GLib.Variant("(x)", (4_000_000,)))
        self.wait_for("Position", lambda pos: pos >= start + 3_900_000)
        self.call(PLAYER, "Next")
        self.wait_for("Metadata", lambda m: m.get("xesam:url") == self.second.as_uri())
        self.wait_for("PlaybackStatus", lambda status: status == "Paused")
        self.activate("show-queue")
        self.activate("clear-queue")
        self.wait_for("Metadata", lambda m: not m)
        self.activate("undo-queue")
        self.wait_for("Metadata", lambda m: m.get("xesam:url") == self.second.as_uri())
        self.wait_for("PlaybackStatus", lambda status: status == "Playing")
        self.activate("subtitle-style")
        self.call(ROOT, "Quit")
        self.assertEqual(self.app.wait(timeout=TIMEOUT_SECONDS), 0)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Usage: python3 tests/installed.py /path/to/bin/bioscope")
    if os.environ.get("BIOSCOPE_TEST_SESSION"):
        unittest.main(argv=[sys.argv[0]], verbosity=2)
    binary = Path(sys.argv[1]).resolve(strict=True)
    subprocess.run(
        [sys.executable, Path(__file__).with_name("installed_translations.py"), binary],
        check=True,
    )
    with tempfile.TemporaryDirectory() as home:
        env = os.environ.copy()
        env.pop("WAYLAND_DISPLAY", None)
        env.update(
            BIOSCOPE_TEST_SESSION="1",
            GSETTINGS_SCHEMA_DIR=str(binary.parents[1] / "share/glib-2.0/schemas"),
            GSETTINGS_BACKEND="memory",
            GIO_USE_VFS="local",
            GIO_USE_PORTALS="0",
            GDK_BACKEND="x11",
            LIBGL_ALWAYS_SOFTWARE="1",
            GTK_A11Y="none",
            XDG_DATA_HOME=home + "/data",
            XDG_STATE_HOME=home + "/state",
            XDG_CONFIG_HOME=home + "/config",
            XDG_CACHE_HOME=home + "/cache",
            XDG_RUNTIME_DIR=home,
        )
        sys.exit(
            subprocess.call(
                [
                    "xvfb-run",
                    "-a",
                    sys.executable,
                    __file__,
                    binary,
                ],
                env=env,
            )
        )
