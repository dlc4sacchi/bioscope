# SPDX-License-Identifier: GPL-3.0-or-later
"""The videos last played in Bioscope, with where they were left."""

import contextlib
import os
from collections.abc import Iterator
from itertools import islice
from threading import Event
from typing import Any

from gi.repository import Adw, Gio, GLib, Gtk

from bioscope import logger, state_settings
from bioscope.media_probe import MediaProbe
from bioscope.play_queue import QueueEntry
from bioscope.titles import clean_title
from bioscope.util.background import BackgroundTask
from bioscope.util.signals import signal
from bioscope.util.weak import weak
from bioscope.utils import (
    get_file_hash_identifier,
    nanoseconds_to_timestamp,
    read_state,
)

from .thumbnail import Thumbnail

MAX_VIDEOS = 60
MINUTE = 60_000_000_000


def remember_video(gfile: Gio.File) -> None:
    """Only native files belong in GTK's shared desktop history.

    Even a URL without a query string can contain a private path. Keep web
    titles and addresses out of the system-wide list of recent documents.
    """
    if gfile.is_native() and state_settings.get_boolean("remember-recent"):
        Gtk.RecentManager.get_default().add_item(gfile.get_uri())


def saved_positions() -> dict[str, int]:
    """Get where each video was left, keyed by file hash."""
    return read_state("playback_history.json")


def _load_history(uris: list[str], cancelled: Event) -> list[tuple[str, int]]:
    try:
        positions = saved_positions()
    except Exception:
        logger.exception("Cannot read playback positions")
        positions = {}
    results: list[tuple[str, int]] = []
    for uri in uris:
        if cancelled.is_set() or len(results) >= MAX_VIDEOS:
            break
        position = 0
        try:
            file = Gio.File.new_for_uri(uri)
            if path := file.get_path():
                if not os.path.isfile(path):
                    continue
                # Playback follows the link but RecentManager stores the original URI.
                source = QueueEntry(file).playback_uri if os.path.islink(path) else uri
                position = positions.get(get_file_hash_identifier(source), 0)
        except Exception:
            logger.exception("Cannot read history entry")
        results.append((uri, position))
    return results


def _day_name(day: GLib.DateTime) -> str:
    local = day.to_local()
    now = GLib.DateTime.new_now_local()
    if local is None or now is None:
        return day.format("%x") or ""
    if local.format("%F") == now.format("%F"):
        return _("Today")
    yesterday = now.add_days(-1)
    if yesterday and local.format("%F") == yesterday.format("%F"):
        return _("Yesterday")
    # Translators: Day and month, such as “24 December”
    return (
        local.format(_("%-d %B") if local.get_year() == now.get_year() else "%x") or ""
    )


class WatchHistory(Adw.Dialog):
    """Lists the videos by day."""

    __gtype_name__ = "WatchHistory"

    opened = signal("opened", object)

    def __init__(self) -> None:
        super().__init__(
            title=_("Watch History"), content_width=560, content_height=600
        )
        self._probe = MediaProbe()
        self._groups: list[Adw.PreferencesGroup] = []
        self._clear = Gtk.Button(label=_("Clear…"))
        self._clear.connect("clicked", weak(self._ask_to_clear))
        header = Adw.HeaderBar()
        header.pack_start(self._clear)
        self._page = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL,
            spacing=24,
            margin_top=12,
            margin_bottom=24,
            margin_start=12,
            margin_end=12,
        )
        scroller = Gtk.ScrolledWindow(child=Adw.Clamp(child=self._page))
        self._adjustment = scroller.get_vadjustment()
        self._adjustment.connect("value-changed", weak(self._check_rows))
        self._adjustment.connect("changed", weak(self._check_rows))
        empty = Adw.StatusPage(
            icon_name="document-open-recent-symbolic",
            title=_("No History"),
            description=_("Videos you play show up here"),
        )
        self._stack = Gtk.Stack()
        self._stack.add_named(scroller, "list")
        self._stack.add_named(empty, "empty")
        view = Adw.ToolbarView(content=self._stack)
        view.add_top_bar(header)
        self.set_child(view)
        self.connect("closed", WatchHistory._stop)
        self._history = BackgroundTask()
        self._cancelled = Event()
        self._source = 0
        self._fill()
        self.set_focus(scroller)

    def _stop(self) -> None:
        self._history.cancel()
        self._cancelled.set()
        self._probe.stop()
        if self._source:
            GLib.source_remove(self._source)
            self._source = 0

    def _fill(self) -> None:
        self._stop()
        self._cancelled = Event()
        for group in self._groups:
            self._page.remove(group)
        self._groups.clear()
        self._clear.set_sensitive(False)
        self._awaiting: dict[
            Adw.ActionRow, tuple[str, int, Thumbnail, Gtk.ProgressBar]
        ] = {}
        self._items: dict[str, Gtk.RecentInfo] = {}
        self._last_day = None
        self._source = GLib.idle_add(weak(self._collect))
        self._records = None

    def _collect(self) -> bool:
        # GtkRecentManager belongs to the main thread. Yield between batches.
        if self._records is None:
            self._records = iter(Gtk.RecentManager.get_default().get_items())
            self._dates: dict[str, int] = {}
        name = GLib.get_application_name()
        batch = list(islice(self._records, 64))
        for item in batch:
            if name and item.has_application(name):
                uri = item.get_uri()
                self._items[uri] = item
                self._dates[uri] = item.get_modified().to_unix()
        if batch:
            return True
        uris = sorted(self._items, key=self._dates.__getitem__, reverse=True)
        self._dates.clear()
        self._source = 0
        cancelled = self._cancelled
        append = weak(self._append)

        def schedule_append(results: list[tuple[str, int]]) -> None:
            GLib.idle_add(append, cancelled, iter(results))

        self._history.start(lambda stop: _load_history(uris, stop), schedule_append)
        return False

    def _check_rows(self, *_args: Any) -> None:
        if self._cancelled.is_set() or self._adjustment.get_page_size() <= 0:
            return
        top = self._adjustment.get_value()
        bottom = top + self._adjustment.get_page_size()
        for row in list(self._awaiting):
            ok, bounds = row.compute_bounds(self._page)
            if (
                ok
                and bounds.get_height() > 0
                and bounds.get_y() < bottom
                and bounds.get_y() + bounds.get_height() > top
            ):
                self._load_details(row, *self._awaiting.pop(row))

    def _append(self, cancelled: Event, results: Iterator[tuple[str, int]]) -> bool:
        if cancelled.is_set():
            return False
        batch = list(islice(results, 8))
        for uri, position in batch:
            item = self._items[uri]
            day = _day_name(item.get_modified())
            if day != self._last_day:
                self._last_day = day
                self._groups.append(Adw.PreferencesGroup(title=day))
                self._page.append(self._groups[-1])
            self._groups[-1].add(self._row(item, position))
        if not self._groups:
            self._stack.set_visible_child_name("empty")
        elif batch:
            self._clear.set_sensitive(True)
            self._stack.set_visible_child_name("list")
            GLib.idle_add(weak(self._check_rows))
        return bool(batch)

    def _row(self, item: Gtk.RecentInfo, position: int) -> Adw.ActionRow:
        gfile = Gio.File.new_for_uri(item.get_uri())
        path = gfile.get_path()
        name = (
            GLib.filename_display_basename(path) if path else item.get_display_name()
        ) or item.get_uri()
        row = Adw.ActionRow(
            activatable=True,
            use_markup=False,
            title=clean_title(name) if path else name,
            title_lines=1,
            tooltip_text=name,
        )
        row.add_css_class("video-row")
        thumbnail = Thumbnail(96, 54)
        progress = Gtk.ProgressBar(valign=Gtk.Align.END, visible=False)
        progress.add_css_class("osd")
        thumbnail.add_overlay(progress)
        row.add_prefix(thumbnail)
        remove = Gtk.Button(
            icon_name="edit-delete-symbolic",
            tooltip_text=_("Remove From History"),
            valign=Gtk.Align.CENTER,
        )
        remove.add_css_class("flat")
        remove.add_css_class("circular")
        remove_item, open_file = weak(self._remove), weak(self._open)
        remove.connect("clicked", lambda *_: remove_item([item]))
        row.add_suffix(remove)
        row.connect("activated", lambda *_: open_file(gfile))
        if path:
            self._awaiting[row] = (path, position, thumbnail, progress)
        else:
            with contextlib.suppress(GLib.Error):
                row.set_subtitle(
                    GLib.Uri.parse(
                        item.get_uri(), GLib.UriFlags.PARSE_RELAXED
                    ).get_host()
                    or ""
                )
        return row

    def _load_details(
        self,
        row: Adw.ActionRow,
        path: str,
        position: int,
        thumbnail: Thumbnail,
        progress: Gtk.ProgressBar,
    ) -> None:
        probe = self._probe

        def update() -> None:
            duration = probe.durations.get(path)
            if duration and MINUTE <= position < duration - 5_000_000_000:
                progress.set_fraction(position / duration)
                progress.set_visible(True)
                left = max(1, round((duration - position) / MINUTE))
                row.set_subtitle(_("{} min left").format(left))
            elif duration:
                row.set_subtitle(nanoseconds_to_timestamp(duration))

            probe.request_cover(
                path,
                lambda: thumbnail.set_paintable(probe.covers.get(path)),
                96 * thumbnail.get_scale_factor(),
            )

        probe.request_duration(path, update)

    def _open(self, gfile: Gio.File) -> None:
        self.close()
        self.opened.emit(gfile)

    def _remove(self, items: list[Gtk.RecentInfo]) -> None:
        manager = Gtk.RecentManager.get_default()
        for item in items:
            try:
                manager.remove_item(item.get_uri())
            except GLib.Error:
                continue
        self._fill()

    def _ask_to_clear(self, *_args: Any) -> None:
        dialog = Adw.AlertDialog(
            heading=_("Clear Watch History?"),
            body=_("The videos themselves are kept."),
            default_response="cancel",
            close_response="cancel",
        )
        dialog.add_response("cancel", _("Cancel"))
        dialog.add_response("clear", _("Clear"))
        dialog.set_response_appearance("clear", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.connect("response", weak(self._on_clear_response))
        dialog.present(self)

    def _on_clear_response(self, _dialog: Adw.AlertDialog, response: str) -> None:
        if response == "clear":
            self._remove(list(self._items.values()))
