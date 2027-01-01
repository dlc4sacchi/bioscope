# SPDX-License-Identifier: GPL-3.0-or-later
"""Asks whether to go on with a video that was watched before, or to start again."""

from typing import TYPE_CHECKING

from gi.repository import Adw

from bioscope import logger

if TYPE_CHECKING:
    from .window import Window


class ResumeBin(Adw.BreakpointBin):
    """As large as the window to know its size, but only its buttons take clicks."""

    __gtype_name__ = "ResumeBin"

    def do_contains(self, _x: float, _y: float) -> bool:
        """Leave everything around the buttons to the controls below."""
        return False


class ResumePrompt:
    """Two buttons on the paused frame where the video was left."""

    def __init__(self, window: "Window") -> None:
        self.shown = False
        self._window = window

    def show(self) -> None:
        """Take the place of the playback controls until there is an answer."""
        window = self._window
        self.shown = True
        window.overlays.hide(window.controls_box)
        window.overlays.reveal(window.resume_bin)
        window.reveal_controls()
        window.resume_button.grab_focus()
        logger.debug("Asking whether to resume")

    def hide(self) -> None:
        """Give the place back to the playback controls."""
        if not self.shown:
            return
        self.shown = False
        window = self._window
        window.overlays.hide(window.resume_bin)
        window.overlays.reveal(window.controls_box)
        window.set_focus(None)
        window.reveal_controls()
