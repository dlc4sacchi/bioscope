# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Connect the GTK window template to per-window controllers."""

from collections.abc import Iterable
from functools import partial
from typing import TYPE_CHECKING, Any, cast

from gi.repository import Adw, Gio, GObject, Gtk

import bioscope
from bioscope import (
    APP_ID,
    PREFIX,
    PROFILE,
    state_settings,
    system,
)
from bioscope.media_probe import MediaProbe
from bioscope.play import Chapter, MpvPlayer, PlayState
from bioscope.play_queue import PlayQueue
from bioscope.playback_state import PlaybackState
from bioscope.screen_brightness import ScreenBrightness
from bioscope.util.connection import Connection

from .chapters import Chapters
from .drag_overlay import DragOverlay
from .file_opener import FileOpener
from .options import Options
from .osd import Osd, SideLevel
from .overlays import Overlays
from .pip import TITLE, PictureInPicture
from .playback_controls import (
    Audio,
    Timestamps,
    on_setting_changed,
    update_buttons,
    update_queue,
)
from .playback_session import PlaybackSession
from .playback_view import PlaybackView
from .queue_controls import QueueControls
from .queue_panel import QueuePanel
from .resume_prompt import ResumeBin, ResumePrompt
from .scroll import Scroll
from .seek_controls import SeekControls
from .seek_preview import SeekBar
from .sound_options import SoundOptions
from .tracks import Loop, Tracks
from .video_changes import VideoChanges
from .window_actions import create_actions, set_video_actions_enabled
from .window_shape import WindowShape

if TYPE_CHECKING:
    from bioscope.main import Application


@Gtk.Template.from_resource(f"{PREFIX}/window.ui")
class Window(Adw.ApplicationWindow):
    """The main application window."""

    __gtype_name__ = "Window"

    drag_overlay: DragOverlay = Gtk.Template.Child()
    toast_overlay: Adw.ToastOverlay = Gtk.Template.Child()
    stack: Gtk.Stack = Gtk.Template.Child()

    placeholder_page: Adw.ToolbarView = Gtk.Template.Child()
    placeholder_stack: Gtk.Stack = Gtk.Template.Child()
    placeholder_primary_menu_button: Gtk.MenuButton = Gtk.Template.Child()
    open_status_page: Adw.StatusPage = Gtk.Template.Child()
    error_status_page: Adw.StatusPage = Gtk.Template.Child()
    missing_codec_status_page: Adw.StatusPage = Gtk.Template.Child()

    video_page: Gtk.WindowHandle = Gtk.Template.Child()
    video_overlay: Gtk.Overlay = Gtk.Template.Child()
    overlay_motion: Gtk.EventControllerMotion = Gtk.Template.Child()
    picture_offload: Gtk.GraphicsOffload = Gtk.Template.Child()
    picture: Gtk.GLArea = Gtk.Template.Child()

    header_handle_start: Gtk.WindowHandle = Gtk.Template.Child()
    header_handle_end: Gtk.WindowHandle = Gtk.Template.Child()
    header_start: Gtk.Box = Gtk.Template.Child()
    header_end: Gtk.Box = Gtk.Template.Child()
    fullscreen_button: Gtk.Button = Gtk.Template.Child()
    pip_button: Gtk.Button = Gtk.Template.Child()
    title_row: Gtk.Box = Gtk.Template.Child()
    video_primary_menu_button: Gtk.MenuButton = Gtk.Template.Child()
    window_controls_start: Gtk.WindowControls = Gtk.Template.Child()
    window_controls_end: Gtk.WindowControls = Gtk.Template.Child()

    shade: Adw.Bin = Gtk.Template.Child()
    toolbar_clamp: Adw.Clamp = Gtk.Template.Child()
    controls_box: Gtk.Box = Gtk.Template.Child()
    bottom_overlay_box: Gtk.Box = Gtk.Template.Child()
    resume_bin: ResumeBin = Gtk.Template.Child()
    resume_button: Gtk.Button = Gtk.Template.Child()

    title_label: Gtk.Label = Gtk.Template.Child()
    queue_button: Gtk.MenuButton = Gtk.Template.Child()
    play_button: Gtk.Button = Gtk.Template.Child()
    previous_button: Gtk.Button = Gtk.Template.Child()
    next_button: Gtk.Button = Gtk.Template.Child()
    backwards_button: Gtk.Button = Gtk.Template.Child()
    forwards_button: Gtk.Button = Gtk.Template.Child()
    skip_button: Gtk.Button = Gtk.Template.Child()
    position_label: Gtk.Label = Gtk.Template.Child()
    chapter_label: Gtk.Label = Gtk.Template.Child()
    seek_overlay: SeekBar = Gtk.Template.Child()
    seek_scale: Gtk.Scale = Gtk.Template.Child()
    timestamp_box: Gtk.Box = Gtk.Template.Child()
    end_timestamp_button: Gtk.Button = Gtk.Template.Child()

    sound_options: SoundOptions = Gtk.Template.Child()

    options: Options = Gtk.Template.Child()

    spinner: Adw.Spinner = Gtk.Template.Child()

    open_video_dialog: Gtk.FileDialog = Gtk.Template.Child()
    add_to_queue_dialog: Gtk.FileDialog = Gtk.Template.Child()
    choose_audio_dialog: Gtk.FileDialog = Gtk.Template.Child()
    choose_subtitles_dialog: Gtk.FileDialog = Gtk.Template.Child()

    # Off, One or Queue, until the window closes
    repeat_mode = GObject.Property(type=str, default="Off")

    def _get_playback_state(self) -> PlaybackState:
        """Get the current playback state."""
        return self._playback_state

    playback_state = cast(
        PlaybackState, GObject.Property(type=PlaybackState, getter=_get_playback_state)
    )

    @property
    def player_app(self) -> "Application | None":
        return cast("Application | None", self.get_application())

    @property
    def playing_gfile(self) -> Gio.File | None:
        entry = self.session.entry
        return entry.gfile if entry else None

    @property
    def has_video(self) -> bool:
        """Whether a video has been opened in this window."""
        return self.playing_gfile is not None

    @property
    def chapters(self) -> tuple[Chapter, ...]:
        return self.chapter_controls.chapters

    def __init__(self, **kwargs: Any) -> None:
        # Template bindings read these properties during GTK construction.
        self._playback_state = PlaybackState()
        self.closed = False
        super().__init__(decorated=system != "Darwin", **kwargs)

        Gtk.WindowGroup().add_window(self)

        if system == "Darwin":
            self.header_start.props.visible = False

        self.play = MpvPlayer()
        self.play.set_native_display(self.get_display())
        self.play.attach_gl_area(self.picture)
        self.picture_offload.set_enabled(Gtk.GraphicsOffloadEnabled.ENABLED)

        self.pip = PictureInPicture(self)
        self.shape = WindowShape(self)
        self.changes = VideoChanges(self)
        self.queue = PlayQueue()
        self.queue_panel = QueuePanel(self.queue, MediaProbe())
        self.queue_button.set_direction(Gtk.ArrowType.UP)
        self.queue_button.set_popover(self.queue_panel)

        self.open_status_page.set_icon_name(APP_ID)
        self.seeking = SeekControls(self)
        self.osd = Osd()
        self.volume_osd = SideLevel(Gtk.PositionType.LEFT)
        self.brightness_osd = SideLevel(Gtk.PositionType.RIGHT)
        for feedback in (self.osd, self.volume_osd, self.brightness_osd):
            self.video_overlay.add_overlay(feedback)

        self.opener = FileOpener(self)
        self.queue_controls = QueueControls(self)
        self.tracks = Tracks(self)
        self.loop = Loop(self)
        self.chapter_controls = Chapters(self)
        self.audio = Audio(self)
        self.timestamps = Timestamps(self)
        self.overlays = Overlays(self)
        self.resume_prompt = ResumePrompt(self)
        self.session = PlaybackSession(
            player=self.play,
            state=self.playback_state,
            controls=self.queue_controls,
            seeking=self.seeking,
            prompt=self.resume_prompt,
            view=PlaybackView(self),
        )
        self.brightness = ScreenBrightness(
            self,
            lambda level: self.brightness_osd.show_level(
                "display-brightness-symbolic", level
            ),
        )
        self.scroll = Scroll(
            video=self.video_overlay,
            seek_bar=self.seek_scale,
            sound_button=self.sound_options,
            seeking=self.seeking,
            volume=self.audio,
            brightness=self.brightness,
            has_video=lambda: self.has_video,
            zoom_by=self.changes.zoom_by,
            pointer=lambda: self.overlays.pointer,
        )

        # Connections to objects that may outlive the window, disconnected in teardown
        self._connections = [
            Connection("notify::state", self._on_state_changed, self.playback_state),
            Connection("notify::mute", self.audio.on_mute_changed, self.playback_state),
            Connection("video-size-changed", self._on_video_size, self.play),
            Connection(
                "chapters-updated", self.chapter_controls.on_chapters_updated, self.play
            ),
            Connection("volume-changed", self.audio.on_volume_changed, self.play),
            Connection(
                "changed::end-timestamp-type",
                self.timestamps.on_end_timestamp_type_changed,
                state_settings,
            ),
            Connection("changed", partial(on_setting_changed, self), state_settings),
        ]

        if PROFILE == "development":
            self.add_css_class("devel")

        # Force playback controls and progress bar to be Left-to-Right
        for widget in (
            self.controls_box,
            self.seek_scale,
            self.timestamp_box,
            self.position_label,
            self.end_timestamp_button,
        ):
            widget.set_direction(Gtk.TextDirection.LTR)

        self.options.set_up(self)
        create_actions(self)
        self.add_action(self.shape.wanted)
        state_settings.bind(
            "profile", self.options, "profile", Gio.SettingsBindFlags.DEFAULT
        )
        self.queue.connect("changed", lambda *_: update_queue(self))
        self.set_repeat_mode("Off")
        set_video_actions_enabled(self, False)

        schema = state_settings.props.settings_schema
        assert schema is not None
        for key in schema.list_keys():
            on_setting_changed(self, state_settings, key)
        self.play.set_volume(state_settings.get_double("volume"))

        self.connect("notify::fullscreened", self.shape.on_fullscreened)

    def _on_video_size(self, _play: MpvPlayer, width: int, height: int) -> None:
        self.shape.on_video_size(width, height)
        self.tracks.on_video_size()
        self.seeking.prepare_preview()

    def toggle_fullscreen(self) -> None:
        if self.pip.active:
            self.pip.leave()
        elif self.props.fullscreened:
            self.unfullscreen()
        else:
            self.fullscreen()

    def do_size_allocate(self, width: int, height: int, baseline: int) -> None:
        """Call to set the allocation, if the widget does not have a layout manager."""
        Adw.ApplicationWindow.do_size_allocate(self, width, height, baseline)
        # Popovers get their size and place from the widget they belong to
        self.options.context_menu.present()
        self.shape.remember_size(width, height)
        if not self.closed and self.has_video:
            self.tracks.place_subtitles()
            self.shape.hide_rounding(width, height)

    def play_video(self, gfile: Gio.File, autoplay: bool = True) -> None:
        """Replace the queue with one video and play it."""
        self.play_files([gfile], autoplay)

    def play_files(
        self,
        gfiles: Iterable[Gio.File],
        autoplay: bool = True,
        start: int = 0,
        *,
        queue_folder: bool = True,
    ) -> None:
        """Replace the queue and play the first video, or the one at `start`."""
        self.opener.cancel()
        self.queue_controls.replace(gfiles, autoplay, start, queue_folder=queue_folder)

    def set_repeat_mode(self, mode: str) -> None:
        """Set the repeat mode to Off, One or Queue."""
        self.repeat_mode = mode
        self.queue_panel.show_repeat(mode)
        # What comes next depends on it
        self.queue.changed.emit()

    def close_popups(self) -> None:
        """Close everything on top of the video."""
        for button in self.overlays.overlay_menu_buttons:
            button.popdown()
        self.options.context_menu.popdown()
        if dialog := self.props.visible_dialog:
            dialog.force_close()

    def show_form(self) -> None:
        """Change between the normal and the picture-in-picture window."""
        small = self.pip.active
        self.shape.cancel_fullscreen_restore()
        self.set_size_request(*((160, 90) if small else (360, 202)))
        self.controls_box.props.margin_top = 0 if small else 48
        if small:
            self.add_css_class("pip")
        else:
            self.remove_css_class("pip")
        self.shape.publish()
        update_buttons(self)
        self.show_title(
            self.session.entry.title if self.session.entry else _("Bioscope")
        )

    def show_title(self, title: str) -> None:
        self.title_label.props.label = title
        self.set_title(TITLE if self.pip.active else title)

    def teardown_playback(self) -> None:
        """Stop playback and clear all references to self."""
        if self.closed:
            return
        self.closed = True
        self.opener.cancel()
        self.session.teardown()
        self.pip.teardown()
        for connection in self._connections:
            connection.disconnect()

        self.audio.teardown()

        self.overlays.reset()
        self.scroll.teardown()
        for feedback in (self.osd, self.volume_osd, self.brightness_osd):
            feedback.teardown()
        self.seeking.teardown()
        self.shape.teardown()
        self.tracks.reset()
        self.queue_controls.cancel_expansion()
        self.queue_panel.teardown()
        self.queue_button.set_popover(None)
        self.options.teardown()
        Gio.Settings.unbind(self.options, "profile")

        for name in self.list_actions():
            self.remove_action(name)

        self.play.teardown()

    @Gtk.Template.Callback()
    def _cycle_end_timestamp_type(self, *_args: object) -> None:
        state_settings.set_enum(
            "end-timestamp-type",
            int(not bioscope.end_timestamp_type),
        )

    @Gtk.Template.Callback()
    def _on_rate_selected(self, _obj: object, rate: float) -> None:
        self.audio.set_rate(rate)

    @Gtk.Template.Callback()
    def _on_files_dropped(
        self, _obj: object, gfiles: list[Gio.File], zone: str
    ) -> None:
        self.opener.dropped(_obj, gfiles, zone)

    @Gtk.Template.Callback()
    def _resume(self, *_args: object) -> None:
        self.session.unpause()

    @Gtk.Template.Callback()
    def _start_again(self, *_args: object) -> None:
        self.seeking.seek(0)
        self.session.unpause()

    @Gtk.Template.Callback()
    def _schedule_volume_change(self, _obj: object, value: float) -> None:
        if not getattr(self, "closed", True) and (play := getattr(self, "play", None)):
            play.set_volume(value)

    @Gtk.Template.Callback()
    def _schedule_mute_change(self, _obj: object, mute: bool) -> None:
        self.playback_state.mute = mute

    def do_move_focus(self, direction: Gtk.DirectionType | str) -> None:
        self.reveal_controls()
        Adw.ApplicationWindow.do_move_focus(self, cast(Gtk.DirectionType, direction))

    def reveal_controls(self, x: float | None = None, y: float | None = None) -> None:
        if not self.closed and self.has_video:
            self.overlays.motion(x, y)

    @Gtk.Template.Callback()
    def _on_motion(
        self, _obj: object = None, x: float | None = None, y: float | None = None
    ) -> None:
        self.reveal_controls(x, y)

    def _on_state_changed(self, *_args: object) -> None:
        paused = not self.playback_state.is_playing()

        label = _("Play") if paused else _("Pause")
        self.play_button.set_tooltip_text(label)
        self.play_button.update_property(
            (Gtk.AccessibleProperty.LABEL,),
            (label,),
        )

        if not (app := self.player_app):
            return

        (app.uninhibit_win if paused else app.inhibit_win)(self)

    @Gtk.Template.Callback()
    def _on_primary_click_released(
        self, gesture: Gtk.Gesture, n: int, *_args: object
    ) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self.reveal_controls()

        if state_settings.get_string("primary-click") == "play-pause":
            self.session.toggle_play_pause()
        if not n % 2:
            self.toggle_fullscreen()

    @Gtk.Template.Callback()
    def _on_secondary_click_pressed(
        self, gesture: Gtk.Gesture, _n: int, x: int, y: int
    ) -> None:
        if self.pip.active:
            return
        match state_settings.get_string("secondary-click"):
            case "play-pause":
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                self.session.toggle_play_pause()
            case "menu":
                self.options.on_secondary_click_pressed(gesture, x, y)
            case _:
                return

    @Gtk.Template.Callback()
    def _get_play_icon(self, _obj: object, state: PlayState) -> str:
        return (
            "media-playback-start-symbolic"
            if state != PlayState.PLAYING
            else "media-playback-pause-symbolic"
        )

    @Gtk.Template.Callback()
    def _get_fullscreen_icon(self, _obj: object, fullscreened: bool) -> str:
        return "view-restore-symbolic" if fullscreened else "view-fullscreen-symbolic"
