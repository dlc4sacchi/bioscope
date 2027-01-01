# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Present playback transitions using the window's GTK controls."""

from functools import partial
from typing import TYPE_CHECKING

from bioscope import install
from bioscope.play import MediaInfo
from bioscope.play_queue import QueueEntry

from . import dialogs
from .player_settings import web_format
from .window_actions import set_video_actions_enabled

if TYPE_CHECKING:
    from .window import Window


class PlaybackView:
    """Apply playback events to GTK widgets owned by one window."""

    def __init__(self, window: "Window") -> None:
        self._window = window

    def save_position(self) -> bool:
        """Save the outgoing video while its window still belongs to the app."""
        if not (app := self._window.player_app):
            return False
        app.save_play_position(self._window)
        return True

    def show_video(self, entry: QueueEntry) -> None:
        window = self._window
        window.show_title(entry.title)
        window.drag_overlay.has_video = True
        window.toast_overlay.add_css_class("over-video")
        window.stack.props.visible_child = window.video_page
        # Leave the time blank until we know where playback will start.
        window.seek_scale.set_value(0)
        window.position_label.set_label("")
        window.timestamps.set_end_timestamp_label(0, None)
        if not entry.gfile.is_native():
            window.overlays.reveal(window.spinner)

    def reset_video_controls(self) -> None:
        window = self._window
        window.shape.reset_video()
        window.resume_prompt.hide()
        window.audio.reset()
        window.overlays.reset()
        window.seeking.reset()
        window.seeking.hide_preview()
        window.tracks.reset()
        window.chapter_controls.set_chapters(())
        window.loop.set_points(None, None)

    def hide_video(self) -> None:
        window = self._window
        window.set_title(_("Bioscope"))
        window.drag_overlay.has_video = False
        window.toast_overlay.remove_css_class("over-video")
        window.stack.props.visible_child = window.placeholder_page
        window.placeholder_stack.props.visible_child = window.open_status_page
        set_video_actions_enabled(window, False)

    def show_duration(self, duration: int) -> None:
        window = self._window
        window.loop.show_marks()
        window.chapter_controls.show_marks()
        window.timestamps.set_end_timestamp_label(
            window.playback_state.position, duration
        )

    def prepare(self, uri: str, *, web: bool) -> None:
        window = self._window
        if web:
            window.play.set_option("ytdl-format", web_format(window))
        window.changes.apply(window.changes.remembered(uri))

    def enable_controls(self, enabled: bool) -> None:
        if enabled:
            self._window.reveal_controls()
        set_video_actions_enabled(self._window, enabled)

    def show_metadata(self, entry: QueueEntry, info: MediaInfo) -> None:
        window = self._window
        window.show_title(info.title)
        if entry.title != info.title:
            entry.title = info.title
            window.queue_panel.refresh()
        window.tracks.load_subtitles(web=not entry.gfile.is_native())
        window.chapter_controls.set_chapters(info.chapters)

    def on_play(self) -> None:
        window = self._window
        window.overlays.reveal(window.controls_box)
        window.audio.check_sound_later()

    def on_end(self) -> None:
        self._window.reveal_controls()

    def on_stop(self) -> None:
        self._window.pip.leave()

    def buffering(self, active: bool) -> None:
        self._window.overlays.buffering(active)

    def missing_audio(self, codec: str) -> None:
        self._window.queue_controls.show_toast(
            _("No sound. {} isn’t supported.").format(codec.upper()),
            _("Get Codecs"),
            partial(install.get_codecs, self._window),
            timeout=10,
        )

    def skipped(self, entry: QueueEntry, codec: str | None) -> None:
        if codec:
            self._window.queue_controls.show_toast(
                _("“{}” needs {}").format(entry.title, codec),
                _("Get Codecs"),
                partial(install.get_codecs, self._window),
                timeout=10,
            )
        else:
            self._window.queue_controls.show_toast(
                _("Couldn’t play “{}”").format(entry.title)
            )

    def missing_codec(self, entry: QueueEntry, codec: str) -> None:
        dialogs.show_missing_codec(self._window, entry, codec)

    def error(self, entry: QueueEntry | None, message: str) -> None:
        dialogs.show_error(self._window, entry, message)
