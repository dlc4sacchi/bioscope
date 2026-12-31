# SPDX-License-Identifier: GPL-3.0-or-later
"""Drawing video into GTK, and showing frames while the position keeps changing."""

import ctypes
import locale
import os
import re
import time
from typing import Any

import mpv
from gi.repository import Gdk, GLib, Gtk
from mpv import MpvEventEndFile, MpvEventID

from bioscope import logger
from bioscope.util.source import SourceId
from bioscope.utils import media_uri

SECOND = 1_000_000_000
# mpv goes on without the picture or the sound, and only its log says why.
NO_DECODER = re.compile(r"Failed to initialize a decoder for codec '([^']+)'")
# In seconds. Exact frames that take longer than this make scrubbing choppy.
SLOW_SEEK = 0.12
# In milliseconds
SCRUB_TIMEOUT = 1000

# python-mpv translates libmpv errors to built-in exceptions.
MPV_ERRORS = (AttributeError, RuntimeError, SystemError, TypeError, ValueError)


def _new_player(*, still_frames: bool) -> mpv.MPV:
    # libmpv requires a decimal point even in locales that use a comma.
    locale.setlocale(locale.LC_NUMERIC, "C")
    if still_frames:
        # Only decode keyframes, with a small buffer and no sound or subtitles.
        options = {
            "pause": True,
            "aid": "no",
            "sid": "no",
            "ao": "null",
            "ytdl": False,
            "scale": "bilinear",
            "cscale": "bilinear",
            "dscale": "bilinear",
            "sws-scaler": "fast-bilinear",
            "panscan": 1,
            "hr-seek": "no",
            "vd-lavc-threads": 2,
            "vd-lavc-fast": True,
            "vd-lavc-skiploopfilter": "all",
            "vd-lavc-software-fallback": 1,
            "demuxer-readahead-secs": 0,
            "demuxer-max-bytes": "128KiB",
            "dither": False,
            "linear-downscaling": False,
            "sigmoid-upscaling": False,
            "hdr-compute-peak": False,
        }
    else:
        options = {
            "vd-lavc-threads": 8,
            "demuxer-max-bytes": "64MiB",
            "demuxer-max-back-bytes": "32MiB",
            "sub-auto": "fuzzy",
            "audio-file-auto": "fuzzy",
            "sub-file-paths": "sub:subs:subtitles:Subs:Subtitles",
        }
    return mpv.MPV(
        vo="libmpv",
        gpu_context="wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11egl",
        hwdec="auto-safe",
        network_timeout=20,
        keep_open=True,
        video_timing_offset=0,
        audio_client_name="Bioscope",
        audio_fallback_to_null=True,
        title="${media-title}",
        msg_level="all=error",
        # Disable the scripts and shortcuts for mpv's own window.
        load_scripts=False,
        load_console=False,
        load_stats_overlay=False,
        load_auto_profiles="no",
        load_select=False,
        load_positioning=False,
        load_commands=False,
        load_context_menu=False,
        input_builtin_bindings=False,
        **options,
    )


class VideoOutput:
    """Draw into a Gtk.GLArea and seek as fast as the player can show frames."""

    def __init__(self, *, still_frames: bool = False, **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._closed = False
        self._mpv = _new_player(still_frames=still_frames)
        self._pending_loads = 0
        self._active = False
        self._playlist_remaining = 0
        self._next_seek = 0
        self._accepted_seek: int | None = None
        self._running_seek: int | None = None
        self._render_area: Gtk.GLArea | None = None
        self._render_ready = False
        self._restore_video: str | None = None
        self._render_context: Gdk.GLContext | None = None
        self._renderer: mpv.MpvRenderContext | None = None
        self._native_display: dict[str, int] = {}
        self._render_width = self._render_height = 0
        self._scrub_target: int | None = None
        self._scrub_request: int | None = None
        self._scrub_since: float | None = None
        self._scrub_exact = False
        self._scrub_source = SourceId()
        self._exact_cost = 0.0
        self._mpv.register_event_callback(self._on_mpv_event)
        if not still_frames:
            self._mpv.set_loglevel("error")

    def _load(self, uri: str) -> bool:
        self._active = False
        self._playlist_remaining = 0
        source = media_uri(uri)
        if source is None:
            return False

        def reply(error: Exception | None, _result: object) -> None:
            GLib.idle_add(self._load_reply, error is None)

        try:
            self._mpv.command_async("loadfile", source, "replace", callback=reply)
        except MPV_ERRORS:
            return False
        self._pending_loads += 1
        return True

    def _load_reply(self, success: bool) -> None:
        self._pending_loads -= 1
        if not self._closed and not self._pending_loads and not success:
            self._on_load_failed()

    def _on_mpv_event(self, event: mpv.MpvEvent) -> None:
        # The event belongs to mpv's thread and expires when the callback returns.
        kind = event.event_id.value
        if kind == MpvEventID.END_FILE:
            end = event.data
            GLib.idle_add(self._end_file, end.reason, end.playlist_insert_num_entries)
        elif kind == MpvEventID.LOG_MESSAGE:
            message = event.data
            if message.prefix in ("vd", "ad") and (match := NO_DECODER.search(message.text)):
                GLib.idle_add(self._missing_codec, match[1], message.prefix == "vd")
        elif kind in (
            MpvEventID.START_FILE,
            MpvEventID.FILE_LOADED,
            MpvEventID.SEEK,
            MpvEventID.PLAYBACK_RESTART,
        ):
            GLib.idle_add(self._handle_event, kind)

    def _handle_event(self, kind: int) -> None:
        if self._closed or self._pending_loads:
            return
        if kind == MpvEventID.START_FILE:
            # loadfile replies before the old file ends. Ignore it up to this point.
            self._active = True
            self._playlist_remaining = max(0, self._playlist_remaining - 1)
            self._accepted_seek = self._running_seek = None
            self._on_start_file()
        elif not self._active:
            return
        elif kind == MpvEventID.FILE_LOADED:
            self._on_file_loaded()
        elif kind == MpvEventID.SEEK:
            # A command can be accepted while the previous frame is still decoding.
            if self._accepted_seek is not None:
                self._running_seek, self._accepted_seek = self._accepted_seek, None
            self._on_seek()
        elif kind == MpvEventID.PLAYBACK_RESTART:
            request, self._running_seek = self._running_seek, None
            if request is not None:
                self._finish_seek(request, success=True)
            self._on_restart()

    def _end_file(self, reason: int, inserted: int) -> None:
        if self._closed or not self._active:
            return
        if reason == MpvEventEndFile.EOF:
            self._on_end()
        elif reason in (MpvEventEndFile.REDIRECT, MpvEventEndFile.ERROR):
            # mpv tries the next playlist entry itself after a broken file.
            self._playlist_remaining += inserted
            if not self._playlist_remaining:
                self._on_load_failed()

    def _missing_codec(self, codec: str, video: bool) -> None:
        if self._active and not self._closed and not self._pending_loads:
            self._on_missing_codec(codec, video)

    def _on_missing_codec(self, codec: str, video: bool) -> None:
        """Handle a picture or sound that can't be decoded."""

    def _on_start_file(self) -> None:
        """Forget the previous file's properties."""

    def _on_file_loaded(self) -> None:
        """Handle the opened file."""

    def _on_load_failed(self) -> None:
        """Handle an unreadable file."""

    def _on_seek(self) -> None:
        """Discard positions from before the seek."""

    def _on_restart(self) -> None:
        """Show the new position immediately."""

    def _on_end(self) -> None:
        """Handle the end of the video."""

    def _on_render_ready(self) -> None:
        """Do what had to wait until frames can be drawn."""

    def get_option(self, name: str) -> str | None:
        """Read a property in mpv's raw string format, including flags and lists."""
        try:
            return self._mpv.expand_text("${=" + name + "}") or None
        except MPV_ERRORS:
            return None

    def set_option(self, name: str, value: object) -> bool:
        """Return whether mpv accepted this property."""
        if isinstance(value, bool):
            value = "yes" if value else "no"
        try:
            self._mpv.command("set", name, str(value))
        except MPV_ERRORS:
            logger.warning("mpv rejected %s=%s", name, value)
            return False
        return True

    @property
    def slow_to_seek(self) -> bool:
        """Whether exact frames of this video take too long for smooth scrubbing."""
        return self._exact_cost > SLOW_SEEK

    def _seek(self, target: int, *, exact: bool) -> int:
        self._next_seek += 1
        request = self._next_seek
        mode = "absolute+exact" if exact else "absolute+keyframes"

        def reply(error: Exception | None, _result: object) -> None:
            GLib.idle_add(self._seek_reply, request, error is None)

        try:
            self._mpv.command_async(
                "seek", f"{target / SECOND:.6f}", mode, callback=reply
            )
        except MPV_ERRORS:
            return -1
        return request

    def _seek_reply(self, request: int, success: bool) -> None:
        if self._closed:
            return
        if success:
            self._accepted_seek = request
        else:
            self._finish_seek(request, success=False)

    def _finish_seek(self, request: int, *, success: bool) -> None:
        if self._scrub_request == request:
            if success and self._scrub_since is not None:
                self._record_cost(self._scrub_since)
            self._scrub_next()

    def _record_cost(self, since: float) -> None:
        taken = time.monotonic() - since
        self._exact_cost += (taken - self._exact_cost) * 0.3

    # Scrubbing

    def scrub(self, nanoseconds: int, *, exact: bool = False) -> None:
        """Show the frame at a position that keeps changing.

        A new seek would cancel the one before it and nothing would ever be shown, so
        this waits for each frame and then goes on with the latest position.
        """
        self._scrub_target = max(0, int(nanoseconds))
        self._scrub_exact = exact
        if self._scrub_request is None:
            self._scrub_next()

    def _scrub_next(self) -> None:
        self._scrub_request = self._scrub_since = None
        self._scrub_source.remove()
        if self._scrub_target is None:
            return
        target, self._scrub_target = self._scrub_target, None
        exact = self._scrub_exact and not self.slow_to_seek
        since = time.monotonic() if exact else None
        request = self._seek(target, exact=exact)
        if request < 0:
            return
        self._scrub_since = since
        self._scrub_request = request
        self._scrub_source.add_timeout(SCRUB_TIMEOUT, self._scrub_next)

    def _stop_scrubbing(self) -> None:
        self._scrub_request = self._scrub_target = self._scrub_since = None
        self._scrub_source.remove()

    # Drawing

    def attach_gl_area(self, area: Gtk.GLArea) -> None:
        """Draw into this widget."""
        self._render_area = area
        area.set_auto_render(False)
        self._render_handlers = (
            area.connect("realize", self._on_realize),
            area.connect("unrealize", self._on_unrealize),
            area.connect("render", self._render),
            area.connect("resize", self._on_resize),
            area.connect("notify::scale-factor", self._on_scale_factor_changed),
        )

    def _update_render_size(self, area: Gtk.GLArea) -> None:
        scale = area.get_scale_factor()
        self._render_width = area.get_width() * scale
        self._render_height = area.get_height() * scale

    def _on_resize(self, area: Gtk.GLArea, width: int, height: int) -> None:
        self._render_width, self._render_height = width, height
        # GLArea can resize during a snapshot. Queue another draw once the new
        # framebuffer is in place, even when paused and mpv sends no new frame.
        GLib.idle_add(self._queue_render, priority=GLib.PRIORITY_HIGH_IDLE)

    def _on_scale_factor_changed(self, area: Gtk.GLArea, *_args: Any) -> None:
        self._update_render_size(area)
        area.queue_render()

    def _queue_render(self) -> None:
        if self._render_ready and self._render_area is not None:
            self._render_area.queue_render()

    def set_native_display(self, display: Gdk.Display) -> None:
        """Pass GTK's native Wayland/X11 display to libmpv for VA-API interop."""
        try:
            ctypes.pythonapi.PyCapsule_GetPointer.restype = ctypes.c_void_p
            ctypes.pythonapi.PyCapsule_GetPointer.argtypes = (
                ctypes.py_object,
                ctypes.c_void_p,
            )
            pointer = ctypes.pythonapi.PyCapsule_GetPointer(display.__gpointer__, None)
            gtk = ctypes.CDLL("libgtk-4.so.1")
            display_name = display.__class__.__name__
            if display_name.endswith("WaylandDisplay"):
                getter = gtk.gdk_wayland_display_get_wl_display
                parameter = "wl_display"
            elif display_name.endswith("X11Display"):
                getter = gtk.gdk_x11_display_get_xdisplay
                parameter = "x11_display"
            else:
                return
            getter.argtypes = [ctypes.c_void_p]
            getter.restype = ctypes.c_void_p
            self._native_display = {parameter: getter(pointer)}
        except (AttributeError, OSError, TypeError, ValueError):
            self._native_display = {}

    def _on_realize(self, area: Gtk.GLArea) -> None:
        if self._closed or self._render_ready:
            return
        if self._render_context and not self._free_renderer():
            return
        area.make_current()
        context = area.get_context()
        if (
            area.get_error()
            or context is None
            or Gdk.GLContext.get_current() != context
        ):
            return
        self._update_render_size(area)
        egl = ctypes.CDLL("libEGL.so.1")
        egl.eglGetProcAddress.restype = ctypes.c_void_p
        self._get_proc = mpv.MpvGlGetProcAddressFn(
            lambda _ctx, name: egl.eglGetProcAddress(name)
        )
        self._get_integer = ctypes.CDLL("libGL.so.1").glGetIntegerv
        self._get_integer.restype = None
        try:
            self._renderer = mpv.MpvRenderContext(
                self._mpv,
                "opengl",
                opengl_init_params={"get_proc_address": self._get_proc},
                **self._native_display,
            )
        except MPV_ERRORS:
            logger.exception("Could not create libmpv OpenGL renderer")
            return
        self._renderer.update_cb = lambda: GLib.idle_add(
            self._queue_render, priority=GLib.PRIORITY_HIGH_IDLE
        )
        self._render_context = context
        self._render_ready = True
        if self._restore_video:
            self.set_option("vo", "libmpv")
            self.set_option("vid", self._restore_video)
            self._restore_video = None
        GLib.idle_add(self._queue_render, priority=GLib.PRIORITY_HIGH_IDLE)
        self._on_render_ready()

    def _free_renderer(self) -> bool:
        # The area can already be in an error state. Use the original context.
        context = self._render_context
        if context is not None and self._renderer is not None:
            context.make_current()
            if Gdk.GLContext.get_current() != context:
                logger.error("Could not make the video context current")
                return False
            self._renderer.free()
            self._renderer = None
            self._render_context = None
        return True

    def _on_unrealize(self, _area: Gtk.GLArea) -> None:
        self._render_ready = False
        if self._render_context and not self._closed:
            # Freeing the only output can end a silent video. Keep the track
            # active until GTK supplies a new GL context.
            self._restore_video = self.get_option("options/vid") or "auto"
            self.set_option("vo", "null")
        self._free_renderer()

    def _render(self, _area: Gtk.GLArea, _context: Gdk.GLContext) -> bool:
        if self._render_ready and self._renderer is not None:
            # GTK can bind a different framebuffer on every draw.
            fbo = ctypes.c_int()
            self._get_integer(0x8CA6, ctypes.byref(fbo))  # GL_FRAMEBUFFER_BINDING
            try:
                self._renderer.update()
                self._renderer.render(
                    opengl_fbo={
                        "fbo": fbo.value,
                        "w": self._render_width,
                        "h": self._render_height,
                    },
                    flip_y=True,
                    block_for_target_time=False,
                )
            except MPV_ERRORS:
                logger.exception("libmpv render failed")
        return True

    def teardown(self) -> None:
        """Free the renderer with its GL context current, then stop mpv."""
        if self._closed:
            return
        self._closed = True
        self._mpv.unregister_event_callback(self._on_mpv_event)
        self._stop_scrubbing()
        if self._render_area is not None:
            for handler in self._render_handlers:
                self._render_area.disconnect(handler)
            self._on_unrealize(self._render_area)
            self._render_area = None
        if self._render_context is None:
            self._mpv.terminate()
        else:
            # libmpv cannot free a renderer without its GL context.
            self._mpv.pause = True


class FramePlayer(VideoOutput):
    """Shows single frames of a video for the seek bar preview."""

    def __init__(self) -> None:
        super().__init__(still_frames=True)
        self._uri = ""
        self._pending_uri = ""
        self._loading = False

    def load(self, uri: str) -> None:
        """Open a video, if it isn't open yet."""
        if uri in (self._uri, self._pending_uri):
            return
        self._stop_scrubbing()
        self._uri = ""
        self._pending_uri = uri
        self._loading = False
        if self._render_ready:
            self._on_render_ready()

    def _on_render_ready(self) -> None:
        if self._pending_uri and not self._loading:
            self._loading = self._load(self._pending_uri)
            if not self._loading:
                self._pending_uri = ""

    def _scrub_next(self) -> None:
        if self._uri:
            super()._scrub_next()

    def _on_file_loaded(self) -> None:
        if self._loading:
            self._loading = False
            self._uri, self._pending_uri = self._pending_uri, ""
            self._scrub_next()

    def _on_load_failed(self) -> None:
        self._loading = False
        self._pending_uri = self._uri = ""
        self._stop_scrubbing()

    def cancel(self) -> None:
        """Discard the last hover target, including one waiting for a file."""
        self._stop_scrubbing()
