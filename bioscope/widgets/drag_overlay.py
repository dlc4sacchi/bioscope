# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2023-2024 Sophie Herold
# SPDX-FileCopyrightText: Copyright 2023 FineFindus
# SPDX-FileCopyrightText: Copyright 2024-2025 kramo
"""Choose a drop target from file types and the pointer position."""

# Based on the drag overlay from Loupe, rewritten in PyGObject
# https://gitlab.gnome.org/GNOME/loupe/-/blob/d66dd0f16bf45b3cd46e3a084409513eaa1c9af5/src/widgets/drag_overlay.rs

from typing import Any

from gi.repository import Adw, Gdk, Gio, GObject, Gtk

from bioscope.util.signals import signal
from bioscope.util.weak import weak

SUBTITLE_SUFFIXES = (".srt", ".ssa", ".ass", ".vtt", ".sub")

# Share of the window that plays right away, the rest adds to the queue
PLAY_SHARE = 0.65
COLUMNS = 20
NARROW_WIDTH = 550


def is_subtitle(gfile: Gio.File) -> bool:
    """Whether a file is a subtitle file, going by its name."""
    return (gfile.get_basename() or "").lower().endswith(SUBTITLE_SUFFIXES)


class DropZone(Adw.Bin):
    """A labeled area that lights up while a drag is over it."""

    __gtype_name__ = "DropZone"

    def __init__(self, icon: str, title: str) -> None:
        page = Adw.StatusPage(icon_name=icon, title=title, hexpand=True, vexpand=True)
        page.add_css_class("compact")
        page.add_css_class("bioscope-dragging-area-highlight")
        super().__init__(child=page)

    def set_active(self, active: bool) -> None:
        (self.add_css_class if active else self.remove_css_class)("active")


class DragOverlay(Adw.Bin):
    """Shows where a dragged video or subtitle file will go."""

    __gtype_name__ = "DragOverlay"

    # The files, and one of "play", "queue" or "subtitles"
    files_dropped = signal("files-dropped", object, str)

    # Whether there is a video to add subtitles or queue items to
    has_video = GObject.Property(type=bool, default=False)

    def _get_child(self) -> Gtk.Widget | None:
        """Usual content."""
        return self.overlay.props.child

    def _set_child(self, child: Gtk.Widget) -> None:
        self.overlay.props.child = child

    child = GObject.Property(type=Gtk.Widget, getter=_get_child, setter=_set_child)

    def __init__(self, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self.overlay = Gtk.Overlay()
        self.set_css_name("bioscope-drag-overlay")
        self.set_child(self.overlay)

        self._zones = {
            "play": DropZone("media-playback-start-symbolic", _("Play Now")),
            "queue": DropZone("view-list-symbolic", _("Add to Queue")),
            "subtitles": DropZone("media-view-subtitles-symbolic", _("Add Subtitles")),
        }
        self._grid = Gtk.Grid(column_homogeneous=True, row_homogeneous=True)
        background = Adw.Bin(child=self._grid)
        background.add_css_class("background")
        self.revealer = Gtk.Revealer(
            can_target=False,
            transition_type=Gtk.RevealerTransitionType.CROSSFADE,
            transition_duration=150,
            reveal_child=False,
            child=background,
        )
        self.revealer.bind_property(
            "child-revealed", self.revealer, "visible", GObject.BindingFlags.SYNC_CREATE
        )
        self.overlay.add_overlay(self.revealer)

        # Preload, so that the labels can depend on what is being dragged
        self._target = Gtk.DropTarget(
            formats=Gdk.ContentFormats.new_for_gtype(Gdk.FileList),
            actions=Gdk.DragAction.COPY,
            preload=True,
        )
        self._target.connect("enter", weak(self._on_motion))
        self._target.connect("motion", weak(self._on_motion))
        self._target.connect("notify::value", weak(self._on_value_changed))
        self._target.connect("leave", weak(self._on_leave))
        self._target.connect("drop", weak(self._on_drop))
        self.add_controller(self._target)

    def _set_revealed(self, revealed: bool) -> None:
        if revealed:
            self.revealer.set_visible(True)
        self.revealer.set_reveal_child(revealed)

    def _dragged_files(self) -> list[Gio.File]:
        value = self._target.get_value()
        return value.get_files() if value else []

    def _available(self) -> list[str]:
        if not self.has_video:
            return ["play"]
        files = self._dragged_files()
        return (
            ["subtitles"]
            if files and all(map(is_subtitle, files))
            else ["play", "queue"]
        )

    def _lay_out(self, available: list[str]) -> None:
        narrow = self.get_width() < NARROW_WIDTH
        for zone in self._zones.values():
            if zone.get_parent():
                self._grid.remove(zone)
        first = round(COLUMNS * PLAY_SHARE) if len(available) > 1 else COLUMNS
        start = 0
        for name, size in zip(available, (first, COLUMNS - first), strict=False):
            area = (0, start, 1, size) if narrow else (start, 0, size, 1)
            self._grid.attach(self._zones[name], *area)
            start += size

    def _zone_at(self, x: float, y: float, available: list[str]) -> str:
        if len(available) == 1:
            return available[0]
        if self.get_width() < NARROW_WIDTH:
            share = y / max(1, self.get_height())
        else:
            share = x / max(1, self.get_width())
            if self.get_direction() == Gtk.TextDirection.RTL:
                share = 1 - share
        return available[0] if share < PLAY_SHARE else available[1]

    def _on_value_changed(self, *_args: Any) -> None:
        if self._target.get_value():
            self._lay_out(self._available())

    def _on_motion(self, _target: Any, x: float, y: float) -> Gdk.DragAction:
        available = self._available()
        if not self.revealer.get_reveal_child():
            self._lay_out(available)
            self._set_revealed(True)
        active = self._zone_at(x, y, available)
        for name, zone in self._zones.items():
            zone.set_active(name == active)
        return Gdk.DragAction.COPY

    def _on_leave(self, _target: Any) -> None:
        self._set_revealed(False)

    def _on_drop(self, _target: Any, files: Gdk.FileList, x: float, y: float) -> bool:
        self._set_revealed(False)
        self.files_dropped.emit(
            files.get_files(), self._zone_at(x, y, self._available())
        )
        return True
