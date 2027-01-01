# SPDX-License-Identifier: GPL-3.0-or-later
"""Properties and notifications shared by GTK controls and MPRIS."""

from gi.repository import GObject

from bioscope.play import PlayState
from bioscope.util.signals import signal

RATES_ALLOWED = (0.5, 0.75, 1.0, 1.25, 1.5, 2.0)
MIN_RATE = RATES_ALLOWED[0]
MAX_RATE = RATES_ALLOWED[-1]


class PlaybackState(GObject.Object):
    """Observable playback state shared by the UI and MPRIS."""

    __gtype_name__ = "PlaybackState"

    volume = GObject.Property(type=float, default=1.0)
    state = GObject.Property(type=object, default=None)
    media_info = GObject.Property(type=object, default=None)
    # Nanosecond timestamps need a 64-bit GType. The stubs accept Python classes only.
    position = GObject.Property(type=GObject.TYPE_INT64, default=0)  # pyright: ignore[reportArgumentType]
    rate = GObject.Property(type=float, default=1.0)
    mute = GObject.Property(type=bool, default=False)

    seeked = signal("seeked", GObject.TYPE_INT64)

    def __init__(self, **kwargs: object) -> None:
        super().__init__(**kwargs)
        self.state = PlayState.STOPPED

    def is_playing(self) -> bool:
        return self.state == PlayState.PLAYING

    def get_duration(self) -> int | None:
        return self.media_info.length if self.media_info else None

    def get_next_step_rate(self, step: int) -> float:
        current = self.rate if self.rate in RATES_ALLOWED else 1.0
        index = RATES_ALLOWED.index(current)
        return RATES_ALLOWED[max(0, min(index + step, len(RATES_ALLOWED) - 1))]

    def set_rate(self, rate: float) -> float:
        closest_rate = min(RATES_ALLOWED, key=lambda r: abs(r - rate))
        self.rate = closest_rate
        return closest_rate

    def toggle_mute(self) -> None:
        self.mute = not self.mute
