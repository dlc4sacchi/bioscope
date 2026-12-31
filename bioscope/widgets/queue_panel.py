# SPDX-License-Identifier: GPL-3.0-or-later

from typing import Any

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango

from bioscope.media_probe import MediaProbe
from bioscope.play_queue import PlayQueue, QueueEntry
from bioscope.util.weak import weak
from bioscope.utils import nanoseconds_to_timestamp

from .thumbnail import Thumbnail


class QueuePanel(Gtk.Popover):
    """The list of queued videos."""

    __gtype_name__ = "QueuePanel"

    play_entry = GObject.Signal(name="play-entry", arg_types=(object,))
    files_dropped = GObject.Signal(name="files-dropped", arg_types=(object, str))
    remove_entry = GObject.Signal(name="remove-entry", arg_types=(int,))

    def __init__(self, queue: PlayQueue, probe: MediaProbe) -> None:
        super().__init__()
        self.add_css_class("queue-panel")
        self._queue = queue
        self._probe = probe
        self._model: Gio.ListStore | None = None
        self._visible: set[QueueRow] = set()
        # The file whose length is being read for the total
        self._counting: str | None = None
        self._summary = Adw.WindowTitle(title=_("Queue"))
        self.repeat_button = Gtk.ToggleButton(action_name="win.cycle-repeat")
        self.shuffle_button = Gtk.ToggleButton(
            icon_name="media-playlist-shuffle-symbolic",
            tooltip_text=_("Shuffle"),
            action_name="win.toggle-shuffle",
        )
        add = Gtk.Button(
            icon_name="list-add-symbolic",
            tooltip_text=_("Add to Queue…"),
            action_name="win.add-to-queue",
        )
        clear = Gtk.Button(
            icon_name="edit-clear-all-symbolic",
            tooltip_text=_("Clear Queue"),
            action_name="win.clear-queue",
        )
        header = Adw.HeaderBar(
            title_widget=self._summary,
            show_start_title_buttons=False,
            show_end_title_buttons=False,
        )
        for button in (self.shuffle_button, self.repeat_button):
            header.pack_start(button)
        for button in (add, clear):
            header.pack_end(button)

        factory = Gtk.SignalListItemFactory()
        factory.connect("setup", weak(self._setup))
        factory.connect("bind", weak(self._bind))
        factory.connect("unbind", weak(self._unbind))
        self._list = Gtk.ListView(factory=factory, single_click_activate=True)
        self._list.add_css_class("navigation-sidebar")
        self._list.connect("activate", weak(self._on_row_activated))
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", weak(self._on_key_pressed))
        self.add_controller(keys)
        files = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)
        files.connect("drop", weak(self._on_files_dropped))
        self.add_controller(files)

        scroller = Gtk.ScrolledWindow(
            hscrollbar_policy=Gtk.PolicyType.NEVER,
            propagate_natural_height=True,
            max_content_height=420,
            child=self._list,
        )
        view = Adw.ToolbarView(content=scroller)
        view.add_top_bar(header)
        # Messages in the window would be hidden behind the panel
        self.toast_overlay = Adw.ToastOverlay(child=view)
        self.set_child(self.toast_overlay)

        self._handler = queue.connect("changed", weak(self.refresh))
        self.connect("map", lambda panel: panel._focus(panel._queue.index))
        self.connect("unmap", QueuePanel._on_unmap)

    def teardown(self) -> None:
        self._queue.disconnect(self._handler)
        self._on_unmap()
        self.set_child(None)
        self._list.set_factory(None)

    def show_repeat(self, mode: str) -> None:
        """Reflect the repeat mode in the header."""
        self.repeat_button.set_icon_name(
            "media-playlist-repeat-song-symbolic"
            if mode == "One"
            else "media-playlist-repeat-symbolic"
        )
        names = {"One": _("Repeat: This Video"), "Queue": _("Repeat: Whole Queue")}
        self.repeat_button.set_tooltip_text(names.get(mode, _("Repeat: Off")))
        self.repeat_button.set_active(mode != "Off")

    def _setup(self, _factory, item: Gtk.ListItem) -> None:
        row = QueueRow(self, item)
        row.connect("map", QueueRow._on_map)
        row.connect("unmap", weak(self._cancel_details))
        item.set_child(row)

    def _bind(self, _factory, item: Gtk.ListItem) -> None:
        row = item.get_child()
        row.entry = item.get_item()
        item.set_accessible_label(row.entry.title)
        if row.get_mapped():
            row._on_map()

    def _unbind(self, _factory, item: Gtk.ListItem) -> None:
        row = item.get_child()
        row.entry = None
        self._cancel_details(row)

    def _cancel_details(self, row: "QueueRow") -> None:
        if row in self._visible:
            self._visible.remove(row)
            row.remove_css_class("current")
            row.thumbnail.set_paintable(None)
            paths = {r.entry.path for r in self._visible} | {self._counting}
            self._probe.keep_visible(paths - {None})

    def _on_files_dropped(self, _target, files: Gdk.FileList, _x, _y) -> bool:
        self.files_dropped.emit(files.get_files(), "queue")
        return True

    def _on_row_activated(self, _list: Gtk.ListView, position: int) -> None:
        self.play_entry.emit(self._queue.entries[position])

    def refresh(self, *_args: Any) -> None:
        if self._model is None:
            return
        self._queue.sync_model(self._model)
        for row in self._visible:
            row.update()
        self._update_summary()
        self._next_length()

    def _next_length(self) -> None:
        """Read what the total still needs, one file at a time behind visible rows."""
        if self._counting or self._model is None:
            return
        for entry in self._queue.entries[self._queue.index + 1 :]:
            if entry.path and entry.path not in self._probe.durations:
                self._counting = entry.path
                self._probe.request_duration(entry.path, weak(self._length_ready))
                return
        self._update_summary()

    def _length_ready(self) -> None:
        self._counting = None
        self._next_length()

    def _focus(self, index: int) -> None:
        if 0 <= index < len(self._queue):
            self._list.scroll_to(index, Gtk.ListScrollFlags.FOCUS, None)

    def _update_summary(self) -> None:
        remaining = len(self._queue) - self._queue.index - 1
        if self._queue.index < 0 or remaining <= 0:
            self._summary.set_subtitle("")
            return
        lengths = []
        for entry in self._queue.entries[self._queue.index + 1 :]:
            if not (duration := self._probe.durations.get(entry.path)):
                break
            lengths.append(duration)
        text = _("{} up next").format(remaining)
        if len(lengths) == remaining:
            minutes = sum(lengths) // 60_000_000_000
            hours, minutes = divmod(minutes, 60)
            text += " · " + (
                _("{} h {} min").format(hours, minutes)
                if hours
                else _("{} min").format(minutes)
            )
        self._summary.set_subtitle(text)

    def _load_details(self, row: "QueueRow") -> None:
        entry = row.entry
        path = entry.path
        if not path:
            return
        weak_row = row.weak_ref()
        probe = self._probe

        def cover() -> None:
            if (target := weak_row()) and target.entry is entry and target.get_mapped():
                target.thumbnail.set_paintable(probe.covers.get(path))

        def duration() -> None:
            if (target := weak_row()) and target.entry is entry and target.get_mapped():
                target.update_detail()
                target._panel._update_summary()
                probe.request_cover(path, cover, 64 * target.get_scale_factor())

        if path in probe.durations:
            probe.request_cover(path, cover, 64 * row.get_scale_factor())
        else:
            probe.request_duration(path, duration)

    def duration_of(self, entry: QueueEntry) -> str | None:
        duration = self._probe.durations.get(entry.path)
        return nanoseconds_to_timestamp(duration) if duration else None

    def do_show(self) -> None:
        if window := self.get_root():
            # The smallest window is narrower than the panel likes to be
            self.set_size_request(min(400, window.get_width() - 24), -1)
        self._model = Gio.ListStore.new(QueueEntry)
        self.refresh()
        self._list.set_model(Gtk.NoSelection.new(self._model))
        Gtk.Popover.do_show(self)

    def _on_unmap(self) -> None:
        self._list.set_model(None)
        self._probe.stop()
        self._model = self._counting = None

    def _on_key_pressed(
        self, _keys: Any, key: int, _code: int, state: Gdk.ModifierType
    ) -> bool:
        if (
            state & Gdk.ModifierType.CONTROL_MASK
            and Gdk.keyval_to_lower(key) == Gdk.KEY_z
        ):
            # An open popover keeps shortcuts of the window from working
            self.activate_action("win.undo-queue")
            return True
        if not (item := self._list.get_focus_child()):
            return False
        row = item.get_first_child()
        if not isinstance(row, QueueRow) or not row.entry:
            return False
        index = row.place
        if key in (Gdk.KEY_Delete, Gdk.KEY_BackSpace):
            self.remove_entry.emit(index)
            self._focus(min(index, len(self._queue) - 1))
            return True
        if state & Gdk.ModifierType.ALT_MASK and key in (Gdk.KEY_Up, Gdk.KEY_Down):
            self.move(index, index + (-1 if key == Gdk.KEY_Up else 1))
            return True
        return False

    def move(self, source: int, target: int) -> bool:
        """Move a row and keep the keyboard focus on it. Returns whether it moved."""
        if not self._queue.move(source, target):
            return False
        self._focus(target)
        if row := self._list.get_focus_child():
            # GTK crashes when it falls back to this context without an accessibility service
            context = row.get_at_context()
            if context and context.__gtype__.name != "GtkTestATContext":
                row.announce(
                    _("Moved to position {}").format(target + 1),
                    Gtk.AccessibleAnnouncementPriority.MEDIUM,
                )
        return True


def _apply_action(weak_row, entry, name) -> None:
    # Let the menu close first. The row may already have been recycled.
    row = weak_row()
    if not row or row.entry is not entry or not row.get_visible():
        return
    row.get_parent().grab_focus()
    if name == "remove":
        row._panel.remove_entry.emit(row.place)
    else:
        row._panel.move(row.place, row.place + (-1 if name == "move-up" else 1))


class QueueRow(Gtk.Box):
    """One video in the queue. Drag it to reorder."""

    __gtype_name__ = "QueueRow"

    def __init__(self, panel: QueuePanel, item: Gtk.ListItem) -> None:
        super().__init__(spacing=12, height_request=60)
        self.entry = None
        self._weak_panel = panel.weak_ref()
        self._item = item.weak_ref()

    @property
    def place(self) -> int:
        return self._item().get_position()

    def _on_map(self) -> None:
        # GTK maps its whole prefetch buffer before the first allocation.
        if self._show_entry():
            self.add_tick_callback(QueueRow._show_entry)

    def _show_entry(self, *_args) -> bool:
        if self.get_mapped() and not self.get_width():
            return True
        if self.entry and self.get_mapped() and self not in self._panel._visible:
            self._populate()
            self._state = None
            self.update()
            self._panel._visible.add(self)
            self._panel._load_details(self)
        return False

    def _populate(self) -> None:
        if self.get_first_child():
            return
        self.thumbnail = Thumbnail(64, 36)
        self._badge = Gtk.Image(icon_name="media-playback-start-symbolic")
        self._badge.add_css_class("osd")
        self.thumbnail.add_overlay(self._badge)
        handle = Gtk.Image(icon_name="list-drag-handle-symbolic")
        handle.add_css_class("dimmed")
        self.append(handle)
        self.append(self.thumbnail)
        labels = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, valign=Gtk.Align.CENTER, hexpand=True
        )
        self._title = Gtk.Label(
            xalign=0, ellipsize=Pango.EllipsizeMode.END, single_line_mode=True
        )
        self._detail = Gtk.Label(xalign=0, ellipsize=Pango.EllipsizeMode.END)
        self._detail.add_css_class("dimmed")
        self._detail.add_css_class("caption")
        labels.append(self._title)
        labels.append(self._detail)
        self.append(labels)

        self._actions = Gio.SimpleActionGroup()
        self.insert_action_group("row", self._actions)
        menu, order, removal = Gio.Menu(), Gio.Menu(), Gio.Menu()
        weak_row = self.weak_ref()

        def activate(action, _parameter):
            if (row := weak_row()) and row.entry:
                GLib.idle_add(_apply_action, weak_row, row.entry, action.get_name())

        for section, name, label in (
            (order, "move-up", _("Move _Up")),
            (order, "move-down", _("Move _Down")),
            (removal, "remove", _("_Remove")),
        ):
            action = Gio.SimpleAction.new(name, None)
            action.connect("activate", activate)
            self._actions.add_action(action)
            section.append(label, f"row.{name}")
        menu.append_section(None, order)
        menu.append_section(None, removal)
        self.more_button = Gtk.MenuButton(
            icon_name="view-more-symbolic",
            tooltip_text=_("More Options"),
            valign=Gtk.Align.CENTER,
            menu_model=menu,
        )
        self.more_button.add_css_class("flat")
        self.append(self.more_button)
        self._set_up_drag()

    @property
    def _panel(self) -> QueuePanel:
        return self._weak_panel()

    def update(self) -> None:
        queue = self._panel._queue
        total = len(queue)
        current = self.entry is queue.current
        index = self.place
        state = self.entry.title, self.entry.failed, current, index, total
        if self._state == state:
            return
        self._state = state
        self._current = current
        if current:
            self.add_css_class("current")
        else:
            self.remove_css_class("current")
        self._title.set_label(self.entry.title)
        self.set_tooltip_text(self.entry.name)
        self._badge.set_visible(current)
        self.get_parent().update_relation(
            [Gtk.AccessibleRelation.POS_IN_SET, Gtk.AccessibleRelation.SET_SIZE],
            [index + 1, total],
        )
        self._actions.lookup_action("move-up").set_enabled(index > 0)
        self._actions.lookup_action("move-down").set_enabled(index + 1 < total)
        self.update_detail()

    def update_detail(self) -> None:
        """Show the state and duration below the title."""
        state = (
            _("Couldn’t play")
            if self.entry.failed
            else _("Now playing")
            if self._current
            else None
        )
        subtitle = " · ".join(
            part for part in (state, self._panel.duration_of(self.entry)) if part
        )
        self._detail.set_label(subtitle)
        self._detail.set_visible(bool(subtitle))
        self._item().set_accessible_label(
            ", ".join(filter(None, (self.entry.title, subtitle)))
        )

    def _set_up_drag(self) -> None:
        # GTK highlights the row under the pointer, the dragged one takes its place
        source = Gtk.DragSource(actions=Gdk.DragAction.MOVE)
        source.connect("prepare", weak(self._on_drag_prepare))
        self.add_controller(source)
        target = Gtk.DropTarget.new(QueueEntry, Gdk.DragAction.MOVE)
        target.connect("drop", weak(self._on_drop))
        self.add_controller(target)

    def _on_drag_prepare(
        self, source: Gtk.DragSource, x: float, y: float
    ) -> Gdk.ContentProvider:
        source.set_icon(Gtk.WidgetPaintable.new(self), round(x), round(y))
        return Gdk.ContentProvider.new_for_value(self.entry)

    def _on_drop(self, _target: Any, entry: QueueEntry, _x: float, _y: float) -> bool:
        entries = self._panel._queue.entries
        if entry not in entries:
            return False
        return self._panel.move(entries.index(entry), self.place)
