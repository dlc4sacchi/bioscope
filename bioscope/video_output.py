# SPDX-License-Identifier: GPL-3.0-or-later
"""Drawing video into GTK, and showing frames while the position keeps changing."""

import ctypes
import time
from typing import Any

from gi.repository import Gdk, GLib, GLibUnix, Gtk

from bioscope import logger
from bioscope.core import Core, Event, EventKind
from bioscope.util.source import SourceId
from bioscope.utils import media_uri

# In seconds. Exact frames that take longer than this make scrubbing choppy.
SLOW_SEEK = 0.12
# In milliseconds
SCRUB_TIMEOUT = 1000

RENDER_PARAM_X11_DISPLAY = 8
RENDER_PARAM_WL_DISPLAY = 9


class VideoOutput:
    """An mpv player that draws into a Gtk.GLArea, and seeks as fast as it can show frames."""

    def _load(self, uri: str) -> bool:
        source = media_uri(uri)
        return source is not None and self._core.call("load", source.encode()) >= 0

    def _set_up_output(self, *, still_frames: bool = False) -> None:
        self._core = Core(still_frames=still_frames)
        self._event_source = GLibUnix.fd_add_full(
            GLib.PRIORITY_DEFAULT,
            self._core.call("event_fd"),
            GLib.IOCondition.IN,
            self._handle_events,
        )
        self._frame_source = GLibUnix.fd_add_full(
            GLib.PRIORITY_HIGH_IDLE,
            self._core.call("frame_fd"),
            GLib.IOCondition.IN,
            self._queue_render,
        )
        self._generation = 0
        self._render_area: Gtk.GLArea | None = None
        self._render_ready = False
        self._restore_video: str | None = None
        self._render_context: Gdk.GLContext | None = None
        self._egl = ctypes.CDLL("libEGL.so.1")
        self._render_width = 0
        self._render_height = 0
        self._native_display_type = 0
        self._native_display = ctypes.c_void_p()
        self._scrub_target: int | None = None
        self._scrub_request: int | None = None
        self._scrub_since: float | None = None
        self._scrub_exact = False
        self._scrub_source = SourceId()
        self._exact_cost = 0.0

    @property
    def slow_to_seek(self) -> bool:
        """Whether exact frames of this video take too long for smooth scrubbing."""
        return self._exact_cost > SLOW_SEEK

    def _on_render_ready(self) -> None:
        """Do what had to wait until frames can be drawn."""

    def _handle(self, event: Event) -> None:
        """Do something about news from the player."""
        if event.kind not in (EventKind.RESTARTED, EventKind.SEEK_FAILED):
            return
        if self._scrub_request != event.value:
            return
        if self._scrub_since is not None and event.kind == EventKind.RESTARTED:
            self._record_cost(self._scrub_since)
        self._scrub_next()

    def _record_cost(self, since: float) -> None:
        taken = time.monotonic() - since
        self._exact_cost += (taken - self._exact_cost) * 0.3

    def _handle_events(self, *_args: Any) -> bool:
        generation = self._generation
        for event in self._core.poll():
            if generation != self._generation or not self._event_source:
                break
            self._handle(event)
        return GLib.SOURCE_CONTINUE

    def get_option(self, name: str) -> str | None:
        """Read an mpv property, or None when it is unavailable."""
        buffer = ctypes.create_string_buffer(4096)
        length = self._core.call("option", name.encode(), buffer, len(buffer))
        return buffer.value.decode("utf-8", "replace") if length >= 0 else None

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
        request = self._core.call("seek", target, exact)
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
        area.queue_render()

    def _on_scale_factor_changed(self, area: Gtk.GLArea, *_args: Any) -> None:
        self._update_render_size(area)
        area.queue_render()

    def _queue_render(self, *_args: Any) -> bool:
        self._core.call("lower_frame")
        if self._render_ready and self._render_area is not None:
            self._render_area.queue_render()
        return GLib.SOURCE_CONTINUE

    def set_native_display(self, display: Any) -> None:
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
                self._native_display_type = RENDER_PARAM_WL_DISPLAY
            elif display_name.endswith("X11Display"):
                getter = gtk.gdk_x11_display_get_xdisplay
                self._native_display_type = RENDER_PARAM_X11_DISPLAY
            else:
                return
            getter.argtypes = [ctypes.c_void_p]
            getter.restype = ctypes.c_void_p
            self._native_display = ctypes.c_void_p(getter(pointer))
        except (AttributeError, OSError, TypeError, ValueError):
            self._native_display_type = 0

    def _on_realize(self, area: Gtk.GLArea) -> None:
        if not self._event_source or self._render_ready:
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
        result = self._core.call(
            "create_renderer",
            self._egl.eglGetProcAddress,
            self._native_display_type,
            self._native_display,
        )
        if result < 0:
            logger.error("Could not create Rust libmpv OpenGL renderer")
            return
        self._render_context = context
        self._render_ready = True
        if self._restore_video:
            self._core.call("set_option", b"vid", self._restore_video.encode())
            self._restore_video = None
        area.queue_render()
        self._on_render_ready()

    def _free_renderer(self) -> bool:
        # The area can already be in an error state. Use the original context.
        context = self._render_context
        if context is not None:
            context.make_current()
            if Gdk.GLContext.get_current() != context:
                logger.error("Could not make the video context current")
                return False
            self._core.call("destroy_renderer")
            self._render_context = None
        return True

    def _on_unrealize(self, _area: Gtk.GLArea) -> None:
        self._render_ready = False
        if self._render_context and self._event_source:
            self._restore_video = self.get_option("options/vid")
        self._free_renderer()

    def _render(self, area: Gtk.GLArea, _context: Any) -> bool:
        if self._render_ready:
            result = self._core.call("render", self._render_width, self._render_height)
            if result < 0:
                logger.error(
                    "libmpv render failed at %dx%d",
                    self._render_width,
                    self._render_height,
                )
        return True

    def teardown(self) -> None:
        """Free the player."""
        if not self._event_source:
            return
        GLib.source_remove(self._event_source)
        GLib.source_remove(self._frame_source)
        self._event_source = self._frame_source = 0
        self._stop_scrubbing()
        if self._render_area is not None:
            for handler in self._render_handlers:
                self._render_area.disconnect(handler)
            self._on_unrealize(self._render_area)
            self._render_area = None
        if self._render_context is None:
            self._core.close()
        else:
            # libmpv cannot free a renderer without its GL context.
            self._core.call("set_paused", True)


class FramePlayer(VideoOutput):
    """Shows single frames of a video for the seek bar preview."""

    def __init__(self) -> None:
        self._set_up_output(still_frames=True)
        self._uri = ""
        self._pending_uri = ""
        self._loading = False

    def load(self, uri: str) -> None:
        """Open a video, if it isn't open yet."""
        if uri in (self._uri, self._pending_uri):
            return
        self._generation += 1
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

    def _handle(self, event: Event) -> None:
        if event.kind == EventKind.FILE_LOADED and self._loading:
            self._loading = False
            self._uri, self._pending_uri = self._pending_uri, ""
            self._scrub_next()
        elif event.kind == EventKind.LOAD_FAILED:
            self._loading = False
            self._pending_uri = self._uri = ""
            self._stop_scrubbing()
        else:
            super()._handle(event)

    def cancel(self) -> None:
        """Discard the last hover target, including one waiting for a file."""
        self._stop_scrubbing()

    def set_option(self, name: str, value: str) -> None:
        """Set an mpv property."""
        self._core.call("set_option", name.encode(), value.encode())
