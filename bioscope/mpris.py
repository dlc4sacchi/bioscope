# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: 2019 The GNOME Music developers
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo

"""Expose the active window to desktop media controls."""

from math import isfinite
from typing import TYPE_CHECKING

from gi.repository import Gio, GLib

from bioscope import APP_ID
from bioscope.diagnostics import redact
from bioscope.play import PlayState
from bioscope.playback_state import MAX_RATE, MIN_RATE, PlaybackState
from bioscope.util.connection import Connection
from bioscope.utils import MEDIA_SCHEMES, media_uri, shareable_uri

if TYPE_CHECKING:
    from bioscope.main import Application
    from bioscope.widgets.window import Window

ROOT = "org.mpris.MediaPlayer2"
PLAYER = ROOT + ".Player"
PATH = "/org/mpris/MediaPlayer2"
PROPERTIES = "org.freedesktop.DBus.Properties"
LOOPS = {"Off": "None", "One": "Track", "Queue": "Playlist"}
MODES = {loop: mode for mode, loop in LOOPS.items()}

INTERFACE = """
<node>
    <interface name='org.mpris.MediaPlayer2'>
        <method name='Raise'/>
        <method name='Quit'/>
        <property name='CanQuit' type='b' access='read' />
        <property name='CanSetFullscreen' type='b' access='read' />
        <property name='CanRaise' type='b' access='read' />
        <property name='HasTrackList' type='b' access='read'/>
        <property name='Identity' type='s' access='read'/>
        <property name='DesktopEntry' type='s' access='read'/>
        <property name='SupportedUriSchemes' type='as' access='read'/>
        <property name='SupportedMimeTypes' type='as' access='read'/>
    </interface>
    <interface name='org.mpris.MediaPlayer2.Player'>
        <method name='Next'/>
        <method name='Previous'/>
        <method name='Pause'/>
        <method name='PlayPause'/>
        <method name='Stop'/>
        <method name='Play'/>
        <method name='Seek'>
            <arg direction='in' name='Offset' type='x'/>
        </method>
        <method name='SetPosition'>
            <arg direction='in' name='TrackId' type='o'/>
            <arg direction='in' name='Position' type='x'/>
        </method>
        <method name='OpenUri'>
            <arg direction='in' name='Uri' type='s'/>
        </method>
        <signal name='Seeked'>
            <arg name='Position' type='x'/>
        </signal>
        <property name='PlaybackStatus' type='s' access='read'/>
        <property name='LoopStatus' type='s' access='readwrite'/>
        <property name='Volume' type='d' access='readwrite'/>
        <property name='Rate' type='d' access='readwrite'/>
        <property name='Shuffle' type='b' access='readwrite'/>
        <property name='Metadata' type='a{sv}' access='read'/>
        <property name='Position' type='x' access='read'/>
        <property name='MinimumRate' type='d' access='read'/>
        <property name='MaximumRate' type='d' access='read'/>
        <property name='CanGoNext' type='b' access='read'/>
        <property name='CanGoPrevious' type='b' access='read'/>
        <property name='CanPlay' type='b' access='read'/>
        <property name='CanPause' type='b' access='read'/>
        <property name='CanSeek' type='b' access='read'/>
        <property name='CanControl' type='b' access='read'/>
    </interface>
</node>
"""


def _string(text: str) -> GLib.Variant:
    return GLib.Variant("s", text.replace("\0", "�").encode(errors="replace").decode())


class MPRIS:
    """GDBus handles introspection, property access and signature validation."""

    _state: PlaybackState

    def __init__(self, app: "Application") -> None:
        self._app = app
        bus = app.get_dbus_connection()
        if bus is None:
            return
        self._bus = bus

        self._track = 0
        self._uri = None
        self._signals: list[Connection] = []
        self._values: dict[str, GLib.Variant] = {}
        self._root = {
            "CanQuit": GLib.Variant("b", True),
            "CanSetFullscreen": GLib.Variant("b", False),
            "CanRaise": GLib.Variant("b", False),
            "HasTrackList": GLib.Variant("b", False),
            "Identity": _string("Bioscope"),
            "DesktopEntry": _string(APP_ID),
            "SupportedUriSchemes": GLib.Variant("as", MEDIA_SCHEMES),
            "SupportedMimeTypes": GLib.Variant("as", []),
        }
        self._switch()
        self._app_signals = [
            Connection("notify::active-window", self._switch, app),
            Connection("window-removed", self._removed, app),
            Connection("shutdown", self._shutdown, app),
        ]
        self._objects = [
            self._bus.register_object(PATH, iface, self._call, self._get, self._set)
            for iface in Gio.DBusNodeInfo.new_for_xml(INTERFACE).interfaces
        ]
        self._owner = Gio.bus_own_name_on_connection(
            self._bus, f"{ROOT}.{APP_ID}", Gio.BusNameOwnerFlags.NONE, None, None
        )

    def _shutdown(self, *_args: object) -> None:
        for connection in self._app_signals + self._signals:
            connection.disconnect()
        for registration in self._objects:
            self._bus.unregister_object(registration)
        Gio.bus_unown_name(self._owner)
        self._win = None
        del self._state

    def _removed(self, _app: "Application", win: "Window") -> None:
        if win is self._win:
            self._switch(removed=win)

    def _switch(self, *_args: object, removed: "Window | None" = None) -> None:
        win = self._app.win
        if win is removed or win is None or win.closed:
            win = None
        if self._values and win is self._win:
            return
        for connection in self._signals:
            connection.disconnect()
        self._signals.clear()
        can_raise = GLib.Variant("b", win is not None)
        if not can_raise.equal(self._root["CanRaise"]):
            self._root["CanRaise"] = can_raise
            if self._values:
                self._changed(ROOT, {"CanRaise": can_raise})
        self._win = win
        self._uri = None
        self._state = win.playback_state if win else PlaybackState()
        if win:
            self._signals = [
                Connection(f"notify::{name}", self._update, self._state)
                for name in ("state", "media-info", "volume", "rate")
            ]
            self._signals.append(Connection("seeked", self._seeked, self._state))
            self._signals.append(Connection("changed", self._update, win.queue))
        self._update()

    @property
    def _track_id(self) -> str:
        return f"/{APP_ID.replace('.', '/')}/Track/{self._track}"

    def _metadata(self) -> dict[str, GLib.Variant]:
        info = self._state.media_info
        if not info:
            self._uri = None
            return {}
        if self._uri != info.uri:
            self._track += 1
            self._uri = info.uri
        metadata = {
            "mpris:trackid": GLib.Variant("o", self._track_id),
            "xesam:title": _string(redact(info.title or _("Unknown Title"))),
        }
        if shareable_uri(info.uri):
            metadata["xesam:url"] = _string(info.uri)
        if info.length is not None and info.length >= 0:
            metadata["mpris:length"] = GLib.Variant("x", info.length // 1000)
        return metadata

    def _update(self, *_args: object) -> None:
        win, state = self._win, self._state
        loaded = state.media_info is not None
        status = "Stopped"
        if loaded and state.state != PlayState.STOPPED:
            status = "Playing" if state.is_playing() else "Paused"
        values = {
            "PlaybackStatus": _string(status),
            "Metadata": GLib.Variant("a{sv}", self._metadata()),
            "Volume": GLib.Variant("d", state.volume),
            "Rate": GLib.Variant("d", state.rate),
            "MinimumRate": GLib.Variant("d", MIN_RATE),
            "MaximumRate": GLib.Variant("d", MAX_RATE),
            "CanPlay": GLib.Variant("b", loaded),
            "CanPause": GLib.Variant("b", loaded),
            "CanSeek": GLib.Variant("b", (state.get_duration() or 0) > 0),
            "CanControl": GLib.Variant("b", win is not None),
            "CanGoNext": GLib.Variant(
                "b", win is not None and win.queue_controls.next_entry is not None
            ),
            "CanGoPrevious": GLib.Variant(
                "b", win is not None and win.queue.current is not None
            ),
            "LoopStatus": _string(LOOPS[win.repeat_mode] if win else "None"),
            "Shuffle": GLib.Variant("b", win is not None and win.queue.shuffled),
        }
        previous, self._values = self._values, values
        if not previous:
            return
        changed = {k: v for k, v in values.items() if not v.equal(previous[k])}
        if changed:
            self._changed(PLAYER, changed)

    def _changed(self, interface: str, changed: dict[str, GLib.Variant]) -> None:
        self._bus.emit_signal(
            None,
            PATH,
            PROPERTIES,
            "PropertiesChanged",
            GLib.Variant("(sa{sv}as)", (interface, changed, [])),
        )

    def _seeked(self, _state: PlaybackState, position: int) -> None:
        self._bus.emit_signal(
            None, PATH, PLAYER, "Seeked", GLib.Variant("(x)", (position // 1000,))
        )

    def _get(
        self,
        _bus: Gio.DBusConnection,
        _sender: str | None,
        _path: str,
        interface: str,
        name: str,
    ) -> GLib.Variant:
        if interface == ROOT:
            return self._root[name]
        if name == "Position":
            return GLib.Variant("x", self._state.position // 1000)
        return self._values[name]

    def _set(
        self,
        _bus: Gio.DBusConnection,
        _sender: str | None,
        _path: str,
        _interface: str,
        name: str,
        variant: GLib.Variant,
    ) -> bool:
        win = self._win
        if not win or win.closed:
            return False
        value = variant.unpack()
        match name:
            case "Rate" if value == 0:
                win.session.pause()
            case "Rate" if MIN_RATE <= value <= MAX_RATE:
                win.audio.set_rate(value)
            case "Volume" if isfinite(value):
                win.play.set_volume(max(0.0, value))
            case "LoopStatus" if value in MODES:
                win.set_repeat_mode(MODES[value])
            case "Shuffle":
                win.queue.set_shuffled(value)
            case _:
                return False
        return True

    def _navigate(self, method: str) -> None:
        if not self._values["CanGo" + method].unpack():
            return
        win = self._win
        if win is None:
            return
        autoplay = self._state.state not in (PlayState.PAUSED, PlayState.STOPPED)
        if method == "Next":
            win.queue_controls.play_next(autoplay=autoplay)
        else:
            win.queue_controls.play_previous(autoplay=autoplay)

    def _call(
        self,
        _bus: Gio.DBusConnection,
        _sender: str | None,
        _path: str,
        _interface: str,
        method: str,
        params: GLib.Variant,
        invocation: Gio.DBusMethodInvocation,
    ) -> None:
        win = self._win
        if method == "Quit":
            self._app.quit()
        elif not win or win.closed:
            invocation.return_dbus_error(
                "org.freedesktop.DBus.Error.NotSupported", "No active player"
            )
            return
        else:
            match method:
                case "Raise":
                    win.present()
                case "OpenUri":
                    (uri,) = params.unpack()
                    if not media_uri(uri):
                        invocation.return_dbus_error(
                            "org.freedesktop.DBus.Error.NotSupported",
                            "Unsupported URI scheme",
                        )
                        return
                    win.play_video(Gio.File.new_for_uri(uri))
                case "Next" | "Previous":
                    self._navigate(method)
                case "Play" if self._state.media_info:
                    win.session.unpause()
                case "Pause" if self._state.media_info:
                    win.session.pause()
                case "PlayPause" if self._state.media_info:
                    win.session.toggle_play_pause()
                case "Stop" if self._state.media_info:
                    win.session.pause()
                    win.seeking.seek(0)
                    self._state.state = PlayState.STOPPED
                case "Seek" if self._values["CanSeek"].unpack():
                    (offset,) = params.unpack()
                    target = self._state.position + offset * 1000
                    if target > (self._state.get_duration() or 0):
                        self._navigate("Next")
                    else:
                        win.seeking.seek(max(0, target))
                case "SetPosition" if self._values["CanSeek"].unpack():
                    track, position = params.unpack()
                    if track == self._track_id and 0 <= position * 1000 <= (
                        self._state.get_duration() or 0
                    ):
                        win.seeking.seek(position * 1000)
                case _:
                    # No-op when the requested control is unavailable.
                    pass
        invocation.return_value(None)
