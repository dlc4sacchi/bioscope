# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo

from collections.abc import Iterable
from dataclasses import replace
from functools import partial
from typing import Any

from gi.repository import Adw, Gio, GLib, GObject, Gtk

import bioscope
from bioscope import (
    APP_ID,
    PREFIX,
    PROFILE,
    install,
    logger,
    state_settings,
    system,
)
from bioscope.media_probe import MediaProbe
from bioscope.play import Chapter, MediaInfo, MpvPlayer, PlayState
from bioscope.play_queue import PlayQueue, QueueEntry
from bioscope.playback_state import PlaybackState
from bioscope.screen_brightness import ScreenBrightness
from bioscope.util.connection import Connection
from bioscope.util.source import SourceId
from bioscope.utils import (
    expand_folders,
    get_file_hash_identifier,
    get_title,
    in_background,
)

from . import dialogs
from .chapters import Chapters
from .drag_overlay import DragOverlay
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
from .player_settings import web_format
from .queue_controls import QueueControls
from .queue_panel import QueuePanel
from .recent_videos import remember_video, saved_positions
from .resume_prompt import ResumeBin, ResumePrompt
from .scroll import Scroll
from .seek_controls import SeekControls
from .seek_preview import SeekBar
from .sound_options import SoundOptions
from .tracks import Loop, Tracks
from .video_changes import VideoChanges
from .window_actions import create_actions, set_video_actions_enabled
from .window_shape import WindowShape

MINUTE_IN_NS = 6e10
SECOND_IN_NS = 1_000_000_000

# Closer to the end than this, a video counts as finished
END_MARGIN = 5 * SECOND_IN_NS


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
    window_controls_start: Adw.WindowControls = Gtk.Template.Child()
    window_controls_end: Adw.WindowControls = Gtk.Template.Child()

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

    spinner: Adw.Spinner = Gtk.Template.Child()  # pyright: ignore[reportAttributeAccessIssue]

    open_video_dialog: Gtk.FileDialog = Gtk.Template.Child()
    add_to_queue_dialog: Gtk.FileDialog = Gtk.Template.Child()
    choose_audio_dialog: Gtk.FileDialog = Gtk.Template.Child()
    choose_subtitles_dialog: Gtk.FileDialog = Gtk.Template.Child()

    _playback_state: PlaybackState | None = None
    playing_gfile: Gio.File | None = None
    _autoplay: bool = True

    _playing_entry: QueueEntry | None = None
    _at_end: bool = False
    _restore_seek: int | None = None
    _may_ask: bool = True
    _resume_after_drag = False

    # Off, One or Queue, until the window closes
    repeat_mode = GObject.Property(type=str, default="Off")

    @GObject.Property(type=PlaybackState)
    def playback_state(self) -> PlaybackState:
        """Get the current playback state."""
        if self._playback_state is None:
            self._playback_state = PlaybackState()

        return self._playback_state

    @property
    def has_video(self) -> bool:
        """Whether a video has been opened in this window."""
        return self.playing_gfile is not None

    @property
    def restoring(self) -> bool:
        # A scrub or another exact seek can replace this request without a completion signal.
        return (
            self._restore_seek is not None
            and self._restore_seek == self.play.pending_seek
        )

    @property
    def chapters(self) -> tuple[Chapter, ...]:
        return self.chapter_controls.chapters

    def __init__(self, **kwargs: Any) -> None:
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

        self.queue_controls = QueueControls(self)
        self.add_to_queue = self.queue_controls.add_to_queue
        self.tracks = Tracks(self)
        self.loop = Loop(self)
        self.chapter_controls = Chapters(self)
        self.audio = Audio(self)
        self.timestamps = Timestamps(self)
        self.overlays = Overlays(self)
        self.resume_prompt = ResumePrompt(self)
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
            Connection("video-size-changed", self._on_video_size, self.play),
            Connection("state-changed", self._on_playback_state_changed, self.play),
            Connection("duration-changed", self._on_duration_changed, self.play),
            Connection("position-updated", self._on_position_updated, self.play),
            Connection("seek-failed", self._on_seek_failed, self.play),
            Connection("seek-done", self._on_seek_done, self.play),
            Connection("media-info-updated", self._on_media_info_updated, self.play),
            Connection(
                "chapters-updated", self.chapter_controls.on_chapters_updated, self.play
            ),
            Connection("volume-changed", self.audio.on_volume_changed, self.play),
            Connection("end-of-stream", self._on_end_of_stream, self.play),
            Connection("missing-codec", self._on_missing_codec, self.play),
            Connection("load-failed", self._on_load_failed, self.play),
            Connection("error", self._on_error, self.play),
            Connection(
                "changed::end-timestamp-type",
                self.timestamps.on_end_timestamp_type_changed,
                state_settings,
            ),
            Connection("changed", partial(on_setting_changed, self), state_settings),
        ]

        # Pending timeouts, removed in teardown
        self._fullscreen_restore_source = SourceId()

        self.playback_state.connect("notify::state", self._on_state_changed)
        self.playback_state.connect("notify::mute", self.audio.on_mute_changed)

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

        for key in state_settings.props.settings_schema.list_keys():
            on_setting_changed(self, state_settings, key)
        self.play.set_volume(state_settings.get_double("volume"))

        self.connect("notify::fullscreened", self._on_fullscreened)

    def _on_video_size(self, _play, width: int, height: int) -> None:
        self.shape.on_video_size(width, height)
        self.tracks.on_video_size()
        self.seeking.prepare_preview()

    def _on_fullscreened(self, *_args) -> None:
        self.shape.cancel_resize()

        if self.props.fullscreened:
            self._fullscreen_restore_source.remove()
        elif not self.pip.active:
            # The fullscreen transition is asynchronous. Restore after the
            # compositor has applied the windowed state.
            self._fullscreen_restore_source.add_timeout(
                100,
                self.shape.restore_windowed_size,
            )

        for controls in (self.window_controls_start, self.window_controls_end):
            controls.set_visible(
                not self.props.fullscreened and not controls.get_empty()
            )

    def _toggle_fullscreen(self) -> None:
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
        if (
            width > 0
            and height > 0
            and not self.pip.active
            and self.shape.is_floating
            and not self._fullscreen_restore_source.added
        ):
            self.shape.windowed_size = (width, height)
        if self.has_video and self.play:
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
        # A single video is easy to open again
        replaced = len(self.queue) > 1
        self.queue.replace(gfiles, start)
        self._play_current(autoplay)
        if queue_folder:
            self.queue_controls.queue_folder()
        if replaced:
            self.queue_controls.show_undo(_("Queue replaced"))

    def _play_current(self, autoplay: bool = True, *, ask: bool = True) -> None:
        """Load the current queue entry."""
        entry = self.queue.current
        if entry is None:
            self._show_start_page()
            return
        if not (app := self.props.application):
            return

        app.save_play_position(self)  # pyright: ignore[reportAttributeAccessIssue]

        gfile = entry.gfile
        self._reset_video()
        self._autoplay = autoplay
        self._may_ask = ask
        self._playing_entry = entry
        self.playing_gfile = gfile

        uri = entry.playback_uri
        logger.debug("Playing video: %s", uri)

        self.title_label.props.label = entry.title
        self._show_title(entry.title)
        self.drag_overlay.props.has_video = True
        self.toast_overlay.add_css_class("over-video")
        self.stack.props.visible_child = self.video_page
        # Leave the time blank until we know where playback will start.
        self.seek_scale.set_value(0)
        self.position_label.set_label("")
        self.timestamps.set_end_timestamp_label(0, None)

        if not gfile.is_native():
            self.overlays.reveal(self.spinner)
            if self.queue_controls.open_playlist(entry):
                self.play.command("stop")
                self.play.props.uri = ""
                self.playback_state.state = PlayState.STOPPED
                set_video_actions_enabled(self, False)
                return
            self.play.set_option("ytdl-format", web_format(self))

        self.changes.apply(self.changes.remembered(uri))
        self.play.set_option("aid", "auto")
        self.play.set_option("sid", "auto")

        self.play.props.uri = uri
        if not self.has_video:
            return
        self.play.pause()
        self._on_motion()
        set_video_actions_enabled(self, True)

    def _show_start_page(self) -> None:
        """Stop and go back to the page for opening videos."""
        if app := self.props.application:
            app.save_play_position(self)
        self._stop_video()
        self.placeholder_stack.props.visible_child = self.open_status_page

    def _reset_video(self) -> None:
        self.queue_controls.cancel_playlist()
        self.shape.reset_video()
        self.resume_prompt.hide()
        self.audio.reset()
        self.overlays.reset()
        self.seeking.reset()
        self.seeking.hide_preview()
        self._at_end = self._resume_after_drag = False
        self._restore_seek = None
        self.tracks.reset()
        self.playback_state.media_info = None
        self.playback_state.position = 0
        self.chapter_controls.set_chapters(())
        self.loop.set_points(None, None)

    def _stop_video(self) -> None:
        self.pip.leave()
        self.pause()
        self._reset_video()
        self.play.command("stop")
        self.play.props.uri = ""
        self._playing_entry = None
        self.playing_gfile = None
        self.playback_state.state = PlayState.STOPPED
        self.set_title(_("Bioscope"))
        self.drag_overlay.props.has_video = False
        self.toast_overlay.remove_css_class("over-video")
        self.stack.props.visible_child = self.placeholder_page
        set_video_actions_enabled(self, False)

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
        self._fullscreen_restore_source.remove()
        self.set_size_request(*((160, 90) if small else (360, 202)))
        self.controls_box.props.margin_top = 0 if small else 48
        if small:
            self.add_css_class("pip")
        else:
            self.remove_css_class("pip")
        self.shape.publish()
        update_buttons(self)
        self._show_title(
            self._playing_entry.title if self._playing_entry else _("Bioscope")
        )

    def _show_title(self, title: str) -> None:
        self.set_title(TITLE if self.pip.active else title)

    def toggle_play_pause(self) -> None:
        """Toggle between play and pause states."""
        if self.playback_state.is_playing():
            self.pause()
        else:
            self.unpause()

    def unpause(self) -> None:
        """Start playing the current video."""
        self.resume_prompt.hide()
        self.overlays.reveal(self.controls_box)
        if self._at_end:
            self._at_end = False
            self.seeking.seek(0)
        self.play.play()
        self.audio.check_sound_later()
        logger.debug("Video unpaused")

    def pause(self, *_args) -> None:
        """Pause the currently playing video."""
        self._resume_after_drag = self._autoplay = False
        self.play.pause()
        logger.debug("Video paused")

    def teardown_playback(self) -> None:
        """Stop playback and clear all references to self."""
        if self.play is None:
            return
        self.pip.teardown()
        for connection in self._connections:
            connection.disconnect()

        self._fullscreen_restore_source.remove()
        self.audio.teardown()

        self.overlays.reset()
        self.scroll.teardown()
        for feedback in (self.osd, self.volume_osd, self.brightness_osd):
            feedback.teardown()
        self.seeking.teardown()
        self.shape.teardown()
        self.tracks.reset()
        self.queue_controls.cancel_playlist()
        self.queue_panel.teardown()
        self.queue_button.set_popover(None)
        self.options.teardown()
        Gio.Settings.unbind(self.options, "profile")

        for name in self.list_actions():
            self.remove_action(name)

        self._restore_seek = None
        self.play.teardown()
        self.play = None

    @Gtk.Template.Callback()
    def _cycle_end_timestamp_type(self, *_args) -> None:
        state_settings.set_enum(
            "end-timestamp-type",
            int(not bioscope.end_timestamp_type),
        )

    @Gtk.Template.Callback()
    def _on_rate_selected(self, _obj, rate: float) -> None:
        self.audio.set_rate(rate)

    @Gtk.Template.Callback()
    def _on_files_dropped(self, _obj, gfiles: list[Gio.File], zone: str) -> None:
        in_background(
            lambda: expand_folders(gfiles),
            lambda found: dialogs.use_dropped_files(
                self, *found, zone, originals=gfiles
            ),
        )

    @Gtk.Template.Callback()
    def _resume(self, *_args) -> None:
        self.unpause()

    @Gtk.Template.Callback()
    def _start_again(self, *_args) -> None:
        self.seeking.seek(0)
        self.unpause()

    def _restore_saved_position(self) -> None:
        position = 0
        if (resume := state_settings.get_string("resume")) != "never":
            uri = self.play.props.uri
            position = saved_positions().get(get_file_hash_identifier(uri)) or 0

        # A finished video starts over, resuming at its end would skip it right away
        duration = self.playback_state.get_duration()
        finished = duration is not None and duration - position < END_MARGIN
        if position >= MINUTE_IN_NS and not finished:
            self.play.seek(position)
            self._restore_seek = self.play.pending_seek
            logger.debug("Previous play position restored: %i", position)
            if self.restoring:
                self.playback_state.position = position
                self.seeking.show(position)
                if resume == "ask" and self._may_ask:
                    self.resume_prompt.show()
                    return

        if not self.restoring:
            self.seeking.show(0)

        if self._autoplay:
            self.unpause()

    @Gtk.Template.Callback()
    def _schedule_volume_change(self, _obj, value: float) -> None:
        if play := getattr(self, "play", None):
            play.set_volume(value)

    @Gtk.Template.Callback()
    def _schedule_mute_change(self, _obj, mute: bool) -> None:
        self.playback_state.mute = mute

    def do_move_focus(  # pyright: ignore[reportIncompatibleMethodOverride]
        self, direction: Gtk.DirectionType
    ) -> None:
        self._on_motion()
        Adw.ApplicationWindow.do_move_focus(self, direction)

    @Gtk.Template.Callback()
    def _on_motion(
        self, _obj=None, x: float | None = None, y: float | None = None
    ) -> None:
        if self.has_video and self.play:
            self.overlays.motion(x, y)

    def _on_state_changed(self, *_args) -> None:
        paused = not self.playback_state.is_playing()

        label = _("Play") if paused else _("Pause")
        self.play_button.set_tooltip_text(label)
        self.play_button.update_property(
            (Gtk.AccessibleProperty.LABEL,),
            (label,),
        )

        if not (app := self.props.application):
            return

        (app.uninhibit_win if paused else app.inhibit_win)(self)  # pyright: ignore[reportAttributeAccessIssue]

    def _on_playback_state_changed(self, _obj, state: PlayState) -> None:
        self.overlays.buffering(state == PlayState.BUFFERING)
        if state == PlayState.BUFFERING:
            return
        if state == PlayState.STOPPED and self.seeking.held:
            self._resume_after_drag = self.playback_state.is_playing()
        if self.playback_state.state != state:
            self.playback_state.state = state

    def _on_duration_changed(self, _obj, duration: int) -> None:
        if self.playback_state.media_info is not None:
            self.playback_state.media_info = self.playback_state.media_info.with_length(
                duration
            )

        self.loop.show_marks()
        self.chapter_controls.show_marks()
        self.timestamps.set_end_timestamp_label(self.playback_state.position, duration)

    def _on_position_updated(self, _obj, pos: int) -> None:
        self.playback_state.position = pos
        self.seeking.report(pos)

    def _on_seek_failed(self, _obj, request: int) -> None:
        if request == self._restore_seek:
            self.playback_state.position = 0
            self.seeking.show(0)
            if self.resume_prompt.shown:
                self.resume_prompt.hide()
                if self._autoplay:
                    self.unpause()
        self._restore_seek = None
        if not self.seeking.held:
            self._resume_after_drag = False

    def _on_seek_done(self, _obj, request: int, pos: int) -> None:
        if request != self._restore_seek:
            # Going somewhere else is an answer too
            self.resume_prompt.hide()
        self._restore_seek = None
        if not self.seeking.arrive(pos):
            return
        dur = self.playback_state.get_duration()
        self._at_end = self._at_end and dur is not None and dur - pos < SECOND_IN_NS
        if self._resume_after_drag:
            self._resume_after_drag = False
            self.unpause()
        self.playback_state.seeked.emit(pos)
        logger.debug("Seeked to %i", pos)

    def _on_media_info_updated(self, _obj, media_info: MediaInfo) -> None:
        title = get_title(media_info)

        self.playback_state.media_info = replace(media_info, title=title)

        self.title_label.props.label = title
        self._show_title(title)
        if (entry := self._playing_entry) and entry.title != title:
            entry.title = title
            self.queue_panel.refresh()

        gfile = self.playing_gfile
        self.tracks.load_subtitles(web=gfile is not None and not gfile.is_native())
        if self.playing_gfile:
            remember_video(self.playing_gfile, title)
        self._restore_saved_position()
        self.chapter_controls.set_chapters(media_info.chapters)

    def _on_end_of_stream(self, _obj) -> None:
        if self.seeking.held:
            return
        if self.repeat_mode == "One" or (
            self.repeat_mode == "Queue" and self.queue_controls.next_entry is None
        ):
            self._at_end = True
            self.unpause()
        elif self.queue_controls.next_entry:
            # Nobody may be there to answer
            self.queue_controls.play_next(ask=False)
        else:
            # Stay on the last frame. Playing again starts over.
            self._at_end = True
            self.pause()
            self._on_motion()

    def _on_missing_codec(self, _obj, codec: str, video: bool) -> None:
        if self._playing_entry is None:
            return
        if video:
            self._on_load_failed(None, codec.upper())
        else:
            self.queue_controls.show_toast(
                _("No sound. {} isn’t supported.").format(codec.upper()),
                _("Get Codecs"),
                partial(install.get_codecs, self),
                timeout=10,
            )

    def _on_load_failed(self, _obj, codec: str | None = None) -> None:
        entry = self._playing_entry
        if entry is None:
            return
        entry.failed = True
        logger.warning("Could not play %s", entry.gfile.get_uri())
        following = self.queue_controls.next_entry
        if other := following or self.queue.neighbour(-1):
            if codec:
                self.queue_controls.show_toast(
                    _("“{}” needs {}").format(entry.title, codec),
                    _("Get Codecs"),
                    partial(install.get_codecs, self),
                    timeout=10,
                )
            else:
                self.queue_controls.show_toast(_("Couldn’t play “{}”").format(entry.title))
            self.queue.select(other)
            # Going back is no reason to start that one again
            self._play_current(
                autoplay=self._autoplay and following is not None, ask=self._may_ask
            )
        else:
            self.queue.changed.emit()
            if codec:
                self._stop_video()
                dialogs.show_missing_codec(self, entry, codec)
            else:
                self._on_error(None, f"libmpv could not open {entry.gfile.get_uri()}")

    def _on_error(self, _obj, error: GLib.Error | str) -> None:
        entry = self._playing_entry
        self._stop_video()
        message = getattr(error, "message", str(error))
        logger.error(message)
        dialogs.show_error(self, entry, message)

    @Gtk.Template.Callback()
    def _on_primary_click_released(self, gesture: Gtk.Gesture, n: int, *_args) -> None:
        gesture.set_state(Gtk.EventSequenceState.CLAIMED)
        self._on_motion()

        if state_settings.get_string("primary-click") == "play-pause":
            self.toggle_play_pause()
        if not n % 2:
            self._toggle_fullscreen()

    @Gtk.Template.Callback()
    def _on_secondary_click_pressed(
        self, gesture: Gtk.Gesture, _n, x: int, y: int
    ) -> None:
        if self.pip.active:
            return
        match state_settings.get_string("secondary-click"):
            case "play-pause":
                gesture.set_state(Gtk.EventSequenceState.CLAIMED)
                self.toggle_play_pause()
            case "menu":
                self.options.on_secondary_click_pressed(gesture, x, y)

    def _try_again(self, *_args) -> None:
        for entry in self.queue.entries:
            entry.failed = False
        self._play_current()

    @Gtk.Template.Callback()
    def _get_play_icon(self, _obj, state: PlayState) -> str:
        return (
            "media-playback-start-symbolic"
            if state != PlayState.PLAYING
            else "media-playback-pause-symbolic"
        )

    @Gtk.Template.Callback()
    def _get_fullscreen_icon(self, _obj, fullscreened: bool) -> str:
        return "view-restore-symbolic" if fullscreened else "view-fullscreen-symbolic"

    def _step_frame(self, command: str) -> None:
        if self.playback_state.is_playing():
            self.pause()
        self.play.command(command)
