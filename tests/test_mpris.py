# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the exported object through a second connection to a private bus."""

import gc
import logging
import os
import unittest
from unittest.mock import Mock

import gi

os.environ.update(DISPLAY="", WAYLAND_DISPLAY="", DBUS_SESSION_BUS_ADDRESS="disabled:")
gi.require_version("Gtk", "4.0")
from gi.repository import Gio, GLib, GObject

import bioscope

bioscope.APP_ID = "org.example.Test"
bioscope.logger = logging.getLogger("test")

from bioscope.mpris import MPRIS, PATH, PLAYER, PROPERTIES, ROOT
from bioscope.play import MediaInfo, PlayState
from bioscope.play_queue import PlayQueue
from bioscope.playback_state import PlaybackState


class App(GObject.Object):
    active_window = GObject.Property(type=object)
    window_removed = GObject.Signal(arg_types=(object,))
    shutdown = GObject.Signal()

    @property
    def win(self):
        return self.active_window

    def get_dbus_connection(self):
        return self.bus


class Window(GObject.Object):
    def __init__(self):
        super().__init__()
        self.closed = False
        self.play = Mock()
        self.seeking = Mock()
        self.queue = PlayQueue()
        self.next_entry = None
        self.repeat_mode = "Off"
        self.playback_state = PlaybackState()
        self.steps = []

    @property
    def session(self):
        return self

    @property
    def queue_controls(self):
        return self

    @property
    def audio(self):
        return self.playback_state

    def pause(self):
        self.playback_state.state = PlayState.PAUSED

    def load(self):
        self.playback_state.media_info = MediaInfo("file:///a", "a\udcff\0b", 10000000)
        self.pause()

    def play_next(self, *, autoplay):
        self.steps.append(1)
        self._autoplay = autoplay

    def play_previous(self, *, autoplay):
        self.steps.append(-1)
        self._autoplay = autoplay


class BusTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bus = Gio.TestDBus.new(Gio.TestDBusFlags.NONE)
        cls.bus.up()
        cls.addClassCleanup(cls.bus.down)

    def connect_bus(self):
        flags = Gio.DBusConnectionFlags
        connection = Gio.DBusConnection.new_for_address_sync(
            self.bus.get_bus_address(),
            flags.AUTHENTICATION_CLIENT | flags.MESSAGE_BUS_CONNECTION,
        )
        self.addCleanup(connection.close_sync, None)
        return connection

    def setUp(self):
        self.app = App()
        self.app.bus = self.connect_bus()
        self.client = self.connect_bus()
        self.win = self.app.active_window = Window()
        self.service = MPRIS(self.app)
        self.addCleanup(self.app.shutdown.emit)
        self.events = []
        subscription = self.client.signal_subscribe(
            self.app.bus.get_unique_name(),
            None,
            None,
            PATH,
            None,
            Gio.DBusSignalFlags.NONE,
            lambda _c, _s, _p, _i, name, args: self.events.append((
                name,
                args.unpack(),
            )),
        )
        self.addCleanup(self.client.signal_unsubscribe, subscription)
        self.properties()

    def call(self, method, signature="", *args, interface=PLAYER):
        loop = GLib.MainLoop()
        results = []

        def done(_client, result):
            results.append(result)
            loop.quit()

        self.client.call(
            self.app.bus.get_unique_name(),
            PATH,
            interface,
            method,
            GLib.Variant(f"({signature})", args),
            None,
            Gio.DBusCallFlags.NONE,
            2000,
            None,
            done,
        )
        loop.run()
        return self.client.call_finish(results[0]).unpack()

    def properties(self):
        return self.call("GetAll", "s", PLAYER, interface=PROPERTIES)[0]

    def set_double(self, prop, value):
        self.call(
            "Set", "ssv", PLAYER, prop, GLib.Variant("d", value), interface=PROPERTIES
        )

    def test_signed_link_is_not_broadcast_by_desktop_controls(self):
        uri = "https://example.org/video?token=private"
        self.win.playback_state.media_info = MediaInfo(uri, uri, 10_000_000)
        metadata = self.properties()["Metadata"]
        self.assertNotIn("xesam:url", metadata)
        self.assertNotIn("private", str(metadata))

    def test_seek(self):
        self.assertFalse(self.properties()["CanSeek"])
        self.call("Seek", "x", 10)
        self.win.load()
        props = self.properties()
        self.assertTrue(props["CanSeek"])
        metadata = props["Metadata"]
        self.assertEqual(metadata["mpris:length"], 10000)
        self.assertTrue(metadata["xesam:title"].endswith("b"))
        track = metadata["mpris:trackid"]
        self.assertFalse(track.startswith("/org/mpris"))
        state = self.win.playback_state
        state.media_info = state.media_info.with_length(11000000)
        self.assertEqual(self.properties()["Metadata"]["mpris:trackid"], track)
        state.media_info = None
        self.win.load()
        current = self.properties()["Metadata"]["mpris:trackid"]
        self.assertNotEqual(track, current)
        for key, pos in ((track, 50), (current, -1), (current, 10001)):
            self.call("SetPosition", "ox", key, pos)
        self.win.seeking.seek.assert_not_called()
        self.call("SetPosition", "ox", current, 10000)
        self.win.seeking.seek.assert_called_once_with(10000000)
        state.position = 1000000
        self.call("Seek", "x", -2000)
        self.win.seeking.seek.assert_called_with(0)
        self.call("Seek", "x", 50)
        self.win.seeking.seek.assert_called_with(1050000)
        state.media_info = state.media_info.with_length(None)
        self.assertFalse(self.properties()["CanSeek"])

    def test_paused_navigation(self):
        self.win.load()
        self.win.next_entry = object()
        self.win.queue.replace([Gio.File.new_for_uri("file:///a")])
        for method in ("Next", "Previous", "Seek"):
            if method == "Seek":
                self.call(method, "x", 10001)
            else:
                self.call(method)
            # Match the window's delayed restore after metadata arrives.
            self.win.load()
            if self.win._autoplay:
                self.win.playback_state.state = PlayState.PLAYING
            self.assertEqual(self.properties()["PlaybackStatus"], "Paused")
        self.assertEqual(self.win.steps, [1, -1, 1])

    def test_switch_and_disconnect(self):
        self.win.load()
        other = Window()
        other.load()
        other.next_entry = object()
        other.queue.replace([Gio.File.new_for_uri("file:///b")])
        other.queue.shuffled = True
        other.repeat_mode = "One"
        other.playback_state.volume = 0.3
        other.playback_state.rate = 1.5
        self.properties()
        self.events.clear()
        self.app.active_window = other
        self.properties()
        self.assertEqual(len(self.events), 1)
        changed = self.events[0][1][1]
        self.assertEqual(
            set(changed),
            {
                "CanGoNext",
                "CanGoPrevious",
                "LoopStatus",
                "Shuffle",
                "Rate",
                "Volume",
                "Metadata",
            },
        )
        self.assertEqual(changed["LoopStatus"], "Track")
        self.events.clear()
        self.win.playback_state.seeked.emit(3000)
        self.win.queue.changed.emit()
        other.playback_state.position = 43000
        other.playback_state.rate = 1.5
        other.playback_state.seeked.emit(43000)
        self.assertEqual(self.properties()["Position"], 43)
        self.assertEqual(self.events, [("Seeked", (43,))])
        ref = other.weak_ref()
        self.app.window_removed.emit(other)
        self.assertFalse(self.properties()["CanSeek"])
        self.app.active_window = None
        del other
        gc.collect()
        self.assertIsNone(ref())

    def test_stop(self):
        self.win.load()
        self.win.playback_state.state = PlayState.PLAYING
        self.call("Stop")
        self.win.seeking.seek.assert_called_once_with(0)
        self.assertEqual(self.properties()["PlaybackStatus"], "Stopped")

    def test_writes(self):
        self.win.load()
        self.set_double("Volume", -0.5)
        self.win.play.set_volume.assert_called_once_with(0.0)
        self.set_double("Rate", 1.5)
        for rate in (0.25, 3.0, float("nan")):
            with self.assertRaises(GLib.Error):
                self.set_double("Rate", rate)
        self.assertEqual(self.properties()["Rate"], 1.5)
        self.win.playback_state.state = PlayState.PLAYING
        self.set_double("Rate", 0)
        self.assertEqual(self.properties()["PlaybackStatus"], "Paused")
        self.win.closed = True
        with self.assertRaises(GLib.Error):
            self.set_double("Volume", 0.7)

    def test_loading_and_control(self):
        state = self.win.playback_state
        state.state = PlayState.PLAYING
        self.assertEqual(self.properties()["PlaybackStatus"], "Stopped")
        self.win.load()
        state.media_info = state.media_info.with_length(-1)
        state.state = PlayState.BUFFERING
        props = self.properties()
        self.assertEqual(props["PlaybackStatus"], "Paused")
        self.assertNotIn("mpris:length", props["Metadata"])
        self.win.play_video = Mock()
        for uri in ("file:rel", "memory://test", "http://[bad/video.mp4"):
            with self.assertRaises(GLib.Error):
                self.call("OpenUri", "s", uri)
        self.win.play_video.assert_not_called()
        self.call("OpenUri", "s", "https://example.invalid/movie.mp4")
        self.assertEqual(
            self.win.play_video.call_args.args[0].get_uri(),
            "https://example.invalid/movie.mp4",
        )
        self.call("OpenUri", "s", "FILE:///movie.mp4")
        self.assertEqual(self.win.play_video.call_args.args[0].get_path(), "/movie.mp4")
        self.app.active_window = None
        self.assertFalse(self.properties()["CanControl"])
        with self.assertRaises(GLib.Error):
            self.call("OpenUri", "s", "file:///movie.mp4")
        with self.assertRaises(GLib.Error):
            self.call("Raise", interface=ROOT)
        self.assertFalse(
            self.call("GetAll", "s", ROOT, interface=PROPERTIES)[0]["CanRaise"]
        )
