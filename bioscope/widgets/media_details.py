# SPDX-License-Identifier: GPL-3.0-or-later
"""Format container, video and audio metadata for the information dialog."""

from typing import TYPE_CHECKING

from gi.repository import Adw, Gio, GLib

from bioscope.utils import nanoseconds_to_timestamp

if TYPE_CHECKING:
    from bioscope.play import MpvPlayer


def _bitrate(value: float) -> str | None:
    if value <= 0:
        return None
    if value >= 1_000_000:
        return _("{:.1f} Mbit/s").format(value / 1_000_000)
    return _("{:.0f} kbit/s").format(value / 1000)


def _channels(count: int) -> str | None:
    names = {1: _("Mono"), 2: _("Stereo"), 6: _("5.1 Surround"), 8: _("7.1 Surround")}
    return names.get(count, _("{} channels").format(count)) if count else None


class MediaDetails(Adw.Dialog):
    """Technical details about the current video."""

    __gtype_name__ = "MediaDetails"

    def __init__(
        self, play: "MpvPlayer", gfile: Gio.File, duration: int | None
    ) -> None:
        super().__init__(
            title=_("Media Information"), content_width=460, content_height=560
        )
        parent = gfile.get_parent() if gfile.is_native() else None
        number = play.get_number
        width, height = int(number("video-params/w")), int(number("video-params/h"))
        frame_rate = number("container-fps") or number("estimated-vf-fps")
        decoder = play.get_option("hwdec-current")
        size = number("file-size")
        page = Adw.PreferencesPage()
        for title, rows in (
            (
                _("File"),
                (
                    (_("Name"), GLib.filename_display_name(gfile.get_basename() or "")),
                    (_("Location"), parent.get_parse_name() if parent else gfile.get_uri()),
                    (_("Duration"), nanoseconds_to_timestamp(duration) if duration else None),
                    (_("Size"), GLib.format_size(int(size)) if size > 0 else None),
                    (_("Container"), play.get_option("file-format")),
                ),
            ),
            (
                _("Video"),
                (
                    (_("Resolution"), f"{width} × {height}" if width and height else None),
                    (_("Codec"), play.get_option("video-codec")),
                    (_("Frame Rate"), _("{:g} fps").format(round(frame_rate, 3)) if frame_rate else None),
                    (_("Bitrate"), _bitrate(number("video-bitrate"))),
                    (_("Color"), play.get_option("video-params/colormatrix")),
                    (_("Decoding"), _("Hardware ({})").format(decoder) if decoder not in (None, "", "no") else _("Software")),
                ),
            ),
            (
                _("Audio"),
                (
                    (_("Codec"), play.get_option("audio-codec")),
                    (_("Channels"), _channels(int(number("audio-params/channel-count")))),
                    (_("Sample Rate"), _("{:g} kHz").format(number("audio-params/samplerate") / 1000) if number("audio-params/samplerate") else None),
                    (_("Bitrate"), _bitrate(number("audio-bitrate"))),
                ),
            ),
        ):  # fmt: skip
            known = [(name, value) for name, value in rows if value]
            if not known:
                continue
            group = Adw.PreferencesGroup(title=title)
            for name, value in known:
                row = Adw.ActionRow(
                    title=name,
                    subtitle=value,
                    subtitle_selectable=True,
                    use_markup=False,
                )
                row.add_css_class("property")
                group.add(row)
            page.add(group)

        view = Adw.ToolbarView(content=page)
        view.add_top_bar(Adw.HeaderBar())
        self.set_child(view)
