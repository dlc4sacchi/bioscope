# SPDX-License-Identifier: GPL-3.0-or-later
"""Display scaled preview frames in the queue and watch history."""

from gi.repository import Gdk, Gtk


class Thumbnail(Gtk.Overlay):
    """A small rounded still, with an icon until there is a picture."""

    __gtype_name__ = "BioscopeThumbnail"

    def __init__(self, width: int, height: int) -> None:
        super().__init__(overflow=Gtk.Overflow.HIDDEN, valign=Gtk.Align.CENTER)
        self.add_css_class("thumbnail")
        self.set_size_request(width, height)
        self.set_child(Gtk.Image(icon_name="video-x-generic-symbolic"))
        self._picture = Gtk.Picture(content_fit=Gtk.ContentFit.COVER, can_shrink=True)
        self.add_overlay(self._picture)

    def set_paintable(self, paintable: Gdk.Paintable | None) -> None:
        self._picture.set_paintable(paintable)
