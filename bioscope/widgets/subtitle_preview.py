# SPDX-License-Identifier: GPL-3.0-or-later
"""How subtitles look with the current settings, for the preferences."""

from typing import Any

from gi.repository import Gdk, Graphene, Gsk, Gtk, Pango

from bioscope import state_settings
from bioscope.util.weak import weak

from .player_settings import (
    BOX_MARGIN,
    SUBTITLE_SIZE,
    subtitle_color,
    subtitle_font,
)

HEIGHT = 84


class SubtitlePreview(Gtk.Widget):
    """Draws a line of text the way the player does, as in a window 720 pixels high."""

    __gtype_name__ = "SubtitlePreview"

    def __init__(self) -> None:
        super().__init__(
            css_classes=["subtitle-preview"],
            overflow=Gtk.Overflow.HIDDEN,
            accessible_role=Gtk.AccessibleRole.IMG,
        )
        self.update_property(
            (Gtk.AccessibleProperty.LABEL,), (_("Preview of the subtitles"),)
        )
        changed = state_settings.connect("changed", weak(self._on_changed))
        self.weak_ref(lambda: state_settings.disconnect(changed))

    def _on_changed(self, *_args: Any) -> None:
        self.queue_draw()

    def do_measure(
        self, orientation: Gtk.Orientation | str, _for_size: int, /
    ) -> tuple[int, int, int, int]:
        size = HEIGHT if orientation == Gtk.Orientation.VERTICAL else 0
        return size, size, -1, -1

    def _layout(self, width: float) -> tuple[Pango.Layout, float]:
        """Lay out the text, smaller if it doesn't fit, and tell how much smaller."""
        layout = self.create_pango_layout(_("Subtitles look like this"))
        font = Pango.FontDescription()
        font.set_family(subtitle_font(state_settings))
        if state_settings.get_boolean("subtitle-bold"):
            font.set_weight(Pango.Weight.BOLD)
        if state_settings.get_boolean("subtitle-italic"):
            font.set_style(Pango.Style.ITALIC)
        wanted = SUBTITLE_SIZE * state_settings.get_double("subtitle-scale")
        spacing = state_settings.get_double("subtitle-spacing")

        def fit(scale: float) -> float:
            attributes = Pango.AttrList()
            attributes.insert(
                Pango.attr_letter_spacing_new(round(spacing * scale * Pango.SCALE))
            )
            layout.set_attributes(attributes)
            # The size of a subtitle is that of the whole line, not of the letters
            font.set_absolute_size(wanted * scale * Pango.SCALE)
            layout.set_font_description(font)
            line = layout.get_pixel_size()[1] / (wanted * scale)
            font.set_absolute_size(wanted * scale / line * Pango.SCALE)
            layout.set_font_description(font)
            return layout.get_pixel_size()[0]

        natural = fit(1)
        shrink = min(1.0, max(1, width) / max(1, natural), (HEIGHT - 16) / wanted)
        if shrink < 1:
            fit(shrink)
        return layout, shrink

    def do_snapshot(self, snapshot: Gtk.Snapshot) -> None:
        width, height = self.get_width(), self.get_height()
        layout, scale = self._layout(width - 24)
        text_width, text_height = layout.get_pixel_size()
        x, y = (width - text_width) / 2, (height - text_height) / 2
        number = state_settings.get_double
        outline = number("subtitle-outline") * scale
        builder = Gsk.PathBuilder()
        builder.add_layout(layout)
        path = builder.to_path()
        stroke = Gsk.Stroke.new(2 * outline) if outline else None
        if stroke is not None:
            stroke.set_line_join(Gsk.LineJoin.ROUND)

        def draw(letters: Gdk.RGBA, border: Gdk.RGBA) -> None:
            if stroke is not None:
                snapshot.append_stroke(path, stroke, border)
            snapshot.append_fill(path, Gsk.FillRule.WINDING, letters)

        snapshot.save()
        snapshot.translate(Graphene.Point().init(x, y))
        if state_settings.get_boolean("subtitle-background"):
            margin = BOX_MARGIN * scale
            snapshot.append_color(
                subtitle_color(state_settings, "subtitle-background-color"),
                Graphene.Rect().init(
                    -margin, -margin, text_width + 2 * margin, text_height + 2 * margin
                ),
            )
        elif offset := number("subtitle-shadow") * scale:
            color = subtitle_color(state_settings, "subtitle-shadow-color")
            opacity, color.alpha = color.alpha, 1
            snapshot.push_opacity(opacity)
            snapshot.save()
            snapshot.translate(Graphene.Point().init(offset, offset))
            draw(color, color)
            snapshot.restore()
            snapshot.pop()
        draw(
            subtitle_color(state_settings, "subtitle-color"),
            subtitle_color(state_settings, "subtitle-outline-color"),
        )
        snapshot.restore()
