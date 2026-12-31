# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
# SPDX-FileCopyrightText: Copyright 2025 Jamie Gravendeel

from collections.abc import Callable
from gettext import ngettext
from typing import TYPE_CHECKING
from urllib.parse import unquote

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk

from bioscope import PREFIX, state_settings
from bioscope.languages import language_name
from bioscope.play import Track
from bioscope.playback_state import RATES_ALLOWED
from bioscope.utils import nanoseconds_to_timestamp

from .video_changes import CROPS, LIMITS, color_label, zoom_label

if TYPE_CHECKING:
    from bioscope.widgets.window import Window

SHAPES = {"16:9": 16 / 9, "4:3": 4 / 3, "2.35:1": 2.35, "1:1": 1.0, "9:16": 9 / 16}
MAX_NAME_LENGTH = 34


def delay_label(seconds: float) -> str:
    milliseconds = round(seconds * 1000)
    return _("{:+d} ms").format(milliseconds) if milliseconds else _("0 ms")


def track_name(track: Track) -> str:
    """Describe an audio or subtitle track."""
    title = unquote(track.title)
    language = language_name(unquote(track.language))
    channels = track.channels
    if not language and not title:
        return (
            # Translators: The variable is the number of channels in an audio track
            ngettext(
                "Undetermined, {} Channel", "Undetermined, {} Channels", channels
            ).format(channels)
            if channels > 0
            else _("Undetermined Language")
        )
    return " – ".join(dict.fromkeys(part for part in (language, title) if part))


def _item(label: str, action: str) -> Gio.MenuItem:
    # Menus are as wide as their longest item
    if len(label) > MAX_NAME_LENGTH:
        label = f"{label[: MAX_NAME_LENGTH - 1].rstrip()}…"
    # Underscores in names from files aren't mnemonics
    return Gio.MenuItem.new(label.replace("_", "__"), action)


def _is_typing(_keys, key: int, _code: int, state: Gdk.ModifierType) -> bool:
    if state & (Gtk.accelerator_get_default_mod_mask() & ~Gdk.ModifierType.SHIFT_MASK):
        return False
    character = chr(Gdk.keyval_to_unicode(key))
    return key in (Gdk.KEY_BackSpace, Gdk.KEY_Delete) or character.isprintable()


@Gtk.Template.from_resource(f"{PREFIX}/options.ui")
class Options(Adw.Bin):
    """The playback options button, and the same menu for a right-click on the video."""

    __gtype_name__ = "Options"

    menu_button: Gtk.MenuButton = Gtk.Template.Child()
    popover: Gtk.PopoverMenu = Gtk.Template.Child()

    rate_selected = GObject.Signal(arg_types=(float,))

    rate = GObject.Property(type=float, default=1.0)
    profile = GObject.Property(type=str, default="Simple")

    window: "Window | None" = None

    def set_up(self, window: "Window") -> None:
        """Connect the menu to the window it controls."""
        self.window = window
        self.context_menu = Gtk.PopoverMenu(has_arrow=False, halign=Gtk.Align.START)
        self.context_menu.set_parent(window)
        self._widgets: dict[str, Gtk.Widget] = {}
        self._actions = Gio.SimpleActionGroup()
        for popover in self.popovers:
            popover.insert_action_group("video", self._actions)
        self._add_choice("audio", lambda value: window.tracks.choose_audio(int(value)))
        self._add_choice(
            "subtitles", lambda value: window.tracks.choose_subtitles(int(value))
        )
        self._add_choice(
            "second-subtitles",
            lambda value: window.tracks.choose_second_subtitles(int(value)),
        )
        self._add_choice(
            "chapter", lambda value: window.chapter_controls.select_chapter(int(value))
        )
        self._actions.add_action(state_settings.create_action("chapter-marks"))
        self._add_choice("shape", self._choose_shape)
        self._add_choice("crop", window.changes.set_crop)
        for index, name in enumerate(("flip-across", "flip-down")):
            flip = Gio.SimpleAction.new_stateful(name, None, GLib.Variant("b", False))
            flip.connect("change-state", self._on_flip, index)
            self._actions.add_action(flip)
        reset = Gio.SimpleAction.new("reset", None)
        reset.connect("activate", lambda *_: window.changes.reset())
        self._actions.add_action(reset)
        self.menu_button.set_create_popup_func(lambda *_: self.refresh(self.popover))

    @property
    def popovers(self) -> tuple[Gtk.PopoverMenu, Gtk.PopoverMenu]:
        """The menu of the button and the one for a right-click."""
        return self.popover, self.context_menu

    def _add_choice(self, name: str, chosen: Callable[[str], None]) -> None:
        action = Gio.SimpleAction.new_stateful(
            name, GLib.VariantType.new("s"), GLib.Variant.new_string("")
        )

        def on_change_state(action: Gio.SimpleAction, value: GLib.Variant) -> None:
            action.set_state(value)
            chosen(value.get_string())

        action.connect("change-state", on_change_state)
        self._actions.add_action(action)

    def _set_state(self, name: str, value: GLib.Variant) -> None:
        self._actions.lookup_action(name).set_state(value)

    @property
    def _medium(self) -> bool:
        return self.profile in ("Medium", "Advanced")

    @property
    def _advanced(self) -> bool:
        return self.profile == "Advanced"

    def on_secondary_click_pressed(
        self, gesture: Gtk.Gesture, x: float, y: float
    ) -> None:
        """Open the menu at the pointer."""
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        place = Gdk.Rectangle()
        place.x, place.y = round(x), round(y)
        self.context_menu.set_pointing_to(place)
        self.refresh(self.context_menu)
        self.context_menu.popup()

    def teardown(self) -> None:
        self.menu_button.set_create_popup_func(None)
        for popover in self.popovers:
            popover.popdown()
            popover.set_menu_model(None)
            popover.insert_action_group("video", None)
        self.context_menu.unparent()
        self._widgets.clear()
        self._actions = None
        self.window = None

    # The menu

    def refresh(self, popover: Gtk.PopoverMenu) -> None:
        """Build the menu again, so that it is never out of date."""
        window = self.window
        if window is None or window.play is None:
            return
        self._widgets = {}
        menu = Gio.Menu()

        pages = Gio.Menu()
        pages.append_submenu(_("_Audio"), self._audio_menu())
        pages.append_submenu(_("_Subtitles"), self._subtitles_menu())
        if window.chapters:
            pages.append_submenu(_("_Chapters"), self._chapters_menu())
        pages.append_submenu(_("_Picture"), self._picture_menu())
        menu.append_section(None, pages)

        start, end = window.loop.loop_points
        if self._medium or start is not None:
            loop = Gio.Menu()
            loop.append(
                _("_Loop From Here")
                if start is None
                else _("_Loop Until Here")
                if end is None
                else _("Stop _Looping"),
                "win.loop-part",
            )
            menu.append_section(None, loop)

        speed = Gio.Menu()
        self._add_number(
            speed,
            "speed",
            _("Speed"),
            value=min(
                range(len(RATES_ALLOWED)),
                key=lambda i: abs(RATES_ALLOWED[i] - self.rate),
            ),
            limits=(0, len(RATES_ALLOWED) - 1),
            describe=lambda index: f"{RATES_ALLOWED[round(index)]:g}×",
            changed=lambda index: self.rate_selected.emit(RATES_ALLOWED[round(index)]),
        )
        menu.append_section(None, speed)

        if window.changes.active:
            reset = Gio.Menu()
            reset.append(_("_Reset Changes to This Video"), "video.reset")
            menu.append_section(None, reset)

        popover.set_menu_model(menu)
        for name, widget in self._widgets.items():
            popover.add_child(widget, name)

    def _add_number(
        self,
        menu: Gio.Menu,
        name: str,
        title: str,
        *,
        value: float,
        limits: tuple[float, float],
        step: float = 1,
        describe: Callable[[float], str],
        changed: Callable[[float], None],
        wrap: bool = False,
    ) -> None:
        """Add a number with buttons to change it."""
        number = Gtk.SpinButton(
            adjustment=Gtk.Adjustment(
                value=value, lower=limits[0], upper=limits[1], step_increment=step
            ),
            digits=3,
            width_chars=7,
            xalign=1,
            wrap=wrap,
            # What is shown isn't always the number itself
            update_policy=Gtk.SpinButtonUpdatePolicy.IF_VALID,
        )
        # Only for the buttons and arrow keys. They need a field that is editable.
        number.get_delegate().set_can_target(False)
        keys = Gtk.EventControllerKey(propagation_phase=Gtk.PropagationPhase.CAPTURE)
        keys.connect("key-pressed", _is_typing)
        number.add_controller(keys)
        number.update_property((Gtk.AccessibleProperty.LABEL,), (title,))

        def show(number: Gtk.SpinButton) -> bool:
            text = describe(number.get_value())
            if number.get_text() != text:
                number.set_text(text)
            number.update_property((Gtk.AccessibleProperty.VALUE_TEXT,), (text,))
            return True

        number.connect("output", show)
        # The button itself also reports unchanged values, such as when it loses focus
        number.get_adjustment().connect(
            "value-changed", lambda adjustment: changed(adjustment.get_value())
        )
        number.update()
        row, item = Gio.Menu(), Gio.MenuItem()
        item.set_attribute_value("custom", GLib.Variant("s", name))
        row.append_item(item)
        self._append_inline(menu, title, row)
        self._widgets[name] = number

    def _append_inline(self, menu: Gio.Menu, title: str, row: Gio.Menu) -> None:
        """Add a section that is a single line with its title in front."""
        line = Gio.MenuItem.new_section(title, row)
        line.set_attribute_value("display-hint", GLib.Variant("s", "inline-buttons"))
        menu.append_item(line)

    def _add_delay(self, menu: Gio.Menu, option: str, step: float) -> None:
        play = self.window.play
        self._add_number(
            menu,
            option,
            _("Delay"),
            value=play.get_number(option),
            limits=LIMITS[option],
            step=step,
            describe=delay_label,
            changed=lambda value: play.set_option(option, f"{value:.3f}"),
        )

    def _audio_menu(self) -> Gio.Menu:
        menu, tracks = Gio.Menu(), Gio.Menu()
        audio = self.window.play.get_tracks()[0]
        for index, track in enumerate(audio):
            tracks.append_item(_item(track_name(track), f"video.audio::{index}"))
        if not audio:
            # An action that doesn't exist makes the item insensitive
            tracks.append(_("No Audio"), "video.none")
        self._set_state(
            "audio",
            GLib.Variant.new_string(str(self.window.tracks.active_index(audio, "aid"))),
        )
        menu.append_section(None, tracks)

        add = Gio.Menu()
        add.append(_("Add Audio _File…"), "win.add-audio")
        menu.append_section(None, add)

        if audio and self._medium:
            adjustments = Gio.Menu()
            self._add_delay(adjustments, "audio-delay", 0.05)
            menu.append_section(None, adjustments)
        return menu

    def _second_menu(self, subtitles: tuple[Track, ...]) -> Gio.Menu:
        """A translation to show at the top, next to the subtitles at the bottom."""
        menu = Gio.Menu()
        first = self.window.tracks.active_index(subtitles, "sid")
        menu.append(_("_Off"), "video.second-subtitles::-1")
        for index, track in enumerate(subtitles):
            if index != first:
                menu.append_item(
                    _item(track_name(track), f"video.second-subtitles::{index}")
                )
        self._set_state(
            "second-subtitles",
            GLib.Variant.new_string(str(self.window.play.second_subtitles)),
        )
        return menu

    def _subtitles_menu(self) -> Gio.Menu:
        window = self.window
        menu, tracks = Gio.Menu(), Gio.Menu()
        subtitles = window.play.get_tracks()[1]
        tracks.append(_("_Off"), "video.subtitles::-1")
        for index, track in enumerate(subtitles):
            tracks.append_item(_item(track_name(track), f"video.subtitles::{index}"))
        self._set_state(
            "subtitles",
            GLib.Variant.new_string(
                str(self.window.tracks.active_index(subtitles, "sid"))
            ),
        )
        menu.append_section(None, tracks)

        add = Gio.Menu()
        if len(subtitles) > 1:
            add.append_submenu(_("S_econd Subtitles"), self._second_menu(subtitles))
        add.append(_("Add Subtitle _File…"), "win.choose-subtitles")
        menu.append_section(None, add)

        if subtitles:
            adjustments = Gio.Menu()
            self._add_number(
                adjustments,
                "sub-scale",
                _("Size"),
                value=state_settings.get_double("subtitle-scale"),
                limits=(0.5, 3),
                step=0.1,
                describe=lambda value: f"{value * 100:.0f}%",
                changed=lambda value: state_settings.set_double(
                    "subtitle-scale", round(value, 2)
                ),
            )
            if self._medium:
                self._add_delay(adjustments, "sub-delay", 0.1)
            if self._advanced:
                self._add_number(
                    adjustments,
                    "sub-height",
                    _("Height"),
                    value=window.tracks.subtitle_height,
                    limits=(0, 100),
                    step=5,
                    describe=lambda value: f"{value:.0f}%",
                    changed=lambda value: window.tracks.set_subtitle_height(
                        round(value)
                    ),
                )
            menu.append_section(None, adjustments)
        style = Gio.Menu()
        style.append(_("St_yle…"), "win.subtitle-style")
        menu.append_section(None, style)
        return menu

    def _chapters_menu(self) -> Gio.Menu:
        window = self.window
        menu, chapters, marks = Gio.Menu(), Gio.Menu(), Gio.Menu()
        marks.append(_("_Mark on Seek Bar"), "video.chapter-marks")
        menu.append_section(None, marks)
        menu.append_section(None, chapters)
        for index, chapter in enumerate(window.chapters):
            time = nanoseconds_to_timestamp(chapter.time)
            chapters.append_item(
                _item(
                    f"{time}  {window.chapter_controls.chapter_title(index)}",
                    f"video.chapter::{index}",
                )
            )
        self._set_state(
            "chapter",
            GLib.Variant.new_string(str(window.chapter_controls.current_chapter)),
        )
        return menu

    def _choose_shape(self, name: str) -> None:
        self.window.play.set_option("video-aspect-override", name)

    def _on_flip(
        self, action: Gio.SimpleAction, value: GLib.Variant, index: int
    ) -> None:
        action.set_state(value)
        flips = list(self.window.changes.flips)
        flips[index] = value.get_boolean()
        self.window.changes.set_flips(*flips)

    def _picture_menu(self) -> Gio.Menu:
        window = self.window
        play, changes = window.play, window.changes
        menu, frame, turns = Gio.Menu(), Gio.Menu(), Gio.Menu()

        ratio = play.get_number("video-aspect-override", -1)
        shape = (
            min(SHAPES, key=lambda name: abs(SHAPES[name] - ratio))
            if ratio > 0
            else "-1"
        )
        self._set_state("shape", GLib.Variant("s", shape))
        self._set_state("crop", GLib.Variant("s", changes.crop))
        shapes, crops = Gio.Menu(), Gio.Menu()
        for name in ("-1", *SHAPES):
            shapes.append(_("Auto") if name == "-1" else name, f"video.shape::{name}")
        for name in CROPS:
            label = {"": _("Off"), "fill": _("Fill")}.get(name, name)
            crops.append(label, f"video.crop::{name}")
        frame.append_submenu(_("_Shape"), shapes)
        frame.append_submenu(_("_Crop"), crops)
        menu.append_section(None, frame)

        def rotate(turn: float) -> None:
            play.set_option("video-rotate", round(turn) * 90)

        self._add_number(
            turns,
            "zoom",
            _("Zoom"),
            value=changes.zoom,
            limits=LIMITS["video-zoom"],
            step=0.1,
            describe=zoom_label,
            changed=changes.set_zoom,
        )
        self._add_number(
            turns,
            "rotate",
            _("Rotate"),
            value=play.get_number("video-rotate") // 90 % 4,
            limits=(0, 3),
            describe=lambda turn: f"{turn * 90:.0f}°",
            changed=rotate,
            wrap=True,
        )
        flips = Gio.Menu()
        for name, label, icon, active in zip(
            ("flip-across", "flip-down"),
            (_("Flip Horizontally"), _("Flip Vertically")),
            ("object-flip-horizontal-symbolic", "object-flip-vertical-symbolic"),
            changes.flips,
            strict=True,
        ):
            self._set_state(name, GLib.Variant("b", active))
            item = Gio.MenuItem.new(label, f"video.{name}")
            item.set_attribute_value("verb-icon", GLib.Variant("s", icon))
            flips.append_item(item)
        self._append_inline(turns, _("Flip"), flips)
        menu.append_section(None, turns)

        if self._medium:
            colors = Gio.Menu()
            for option, title in (
                ("brightness", _("Brightness")),
                ("contrast", _("Contrast")),
                ("saturation", _("Saturation")),
                *((("gamma", _("Gamma")), ("hue", _("Hue"))) if self._advanced else ()),
            ):
                self._add_number(
                    colors,
                    option,
                    title,
                    value=play.get_number(option),
                    limits=(-100, 100),
                    step=5,
                    describe=color_label,
                    changed=lambda value, option=option: play.set_option(
                        option, round(value)
                    ),
                )
            menu.append_section(None, colors)
        return menu
