# SPDX-License-Identifier: GPL-3.0-or-later
# SPDX-FileCopyrightText: Copyright 2024-2026 kramo
"""Map playback positions to chapters, timeline marks and skip actions."""

from bisect import bisect_right
from collections.abc import Iterable
from typing import TYPE_CHECKING

from bioscope import state_settings
from bioscope.play import Chapter
from bioscope.utils import lookup_action

if TYPE_CHECKING:
    from .window import Window

INTRO_KEYWORDS = ("intro", "opening")
OUTRO_KEYWORDS = ("outro", "ending", "credits")


class Chapters:
    """Track chapter boundaries and offer skips for named segments."""

    def __init__(self, window: "Window") -> None:
        self._window = window
        self.playback_state = window.playback_state
        self.chapter_label = window.chapter_label
        self.skip_button = window.skip_button
        self.chapters: tuple[Chapter, ...] = ()
        self._times: tuple[int, ...] = ()
        self._shown = -1

    def show(self, position: int, *, force: bool = False) -> None:
        index = self._chapter_index_at(position)
        if force or index != self._shown:
            self._shown = index
            self.chapter_label.props.label = (
                self.chapter_title(index) if index >= 0 else ""
            )
            self.update_skip_button()

    def on_chapters_updated(
        self, _obj: object, chapters: Iterable[Chapter] | None
    ) -> None:
        self.set_chapters(chapters or ())

    def set_chapters(self, chapters: Iterable[Chapter]) -> None:
        self.chapters = tuple(chapters)
        self._times = tuple(chapter.time for chapter in self.chapters)
        self.show_marks()
        for name in ("previous-chapter", "next-chapter"):
            if action := lookup_action(self._window, name):
                action.set_enabled(bool(self.chapters))

        self.show(self.playback_state.position, force=True)

    def show_marks(self) -> None:
        duration = self.playback_state.get_duration()
        self._window.seek_overlay.set_chapters(
            [chapter.time / duration for chapter in self.chapters]
            if duration and state_settings.get_boolean("chapter-marks")
            else ()
        )

    @property
    def current_chapter(self) -> int:
        """Index of the chapter that is playing, or -1."""
        return self._chapter_index_at(self.playback_state.position)

    def chapter_title(self, index: int) -> str:
        """Get the title of a chapter, or its number when it has none."""
        title = self.chapters[index].title.strip()
        if not title or title == "(unnamed)":
            return _("Chapter {}").format(index + 1)
        return title

    def chapter_title_at(self, position: int) -> str:
        """Get the title of the chapter at a position, empty when there is none."""
        index = self._chapter_index_at(position)
        return self.chapter_title(index) if index >= 0 else ""

    def _skippable_chapter(self) -> tuple[int, str] | None:
        """Get the current chapter and a label if it is an intro or the credits of an episode."""
        index = self._shown
        if index < 0 or not self._window.queue.is_episode_set:
            return None
        chapter = self.chapters[index]
        if self._chapter_has_keyword(chapter, ("recap",)):
            return index, _("Skip Recap")
        if self._chapter_has_keyword(chapter, INTRO_KEYWORDS):
            return index, _("Skip Intro")
        if self._chapter_has_keyword(chapter, OUTRO_KEYWORDS):
            last = index + 1 == len(self.chapters)
            if last and self._window.queue_controls.next_entry is not None:
                return index, _("Next Episode")
            return index, _("Skip Credits")
        return None

    def update_skip_button(self) -> None:
        found = self._skippable_chapter()
        self.skip_button.set_visible(
            found is not None
            and state_settings.get_boolean("skip-button")
            and not self._window.pip.active
        )
        if found:
            self.skip_button.set_label(found[1])
        if action := lookup_action(self._window, "skip-chapter"):
            action.set_enabled(found is not None)

    def skip(self) -> None:
        if not (found := self._skippable_chapter()):
            return
        following = found[0] + 1
        if following < len(self.chapters):
            self._window.seeking.seek(self.chapters[following].time)
        elif self._window.queue_controls.next_entry is not None:
            self._window.queue_controls.play_next()
        elif duration := self.playback_state.get_duration():
            self._window.seeking.seek(duration)

    @staticmethod
    def _chapter_has_keyword(chapter: Chapter, keywords: tuple[str, ...]) -> bool:
        title = chapter.title.casefold()
        return any(keyword in title for keyword in keywords)

    def _chapter_index_at(self, position: int) -> int:
        return bisect_right(self._times, position) - 1

    def select_chapter(self, index: int) -> None:
        """Go to the start of a chapter."""
        if 0 <= index < len(self.chapters):
            self._window.seeking.seek(self.chapters[index].time)
            self._window.osd.show_message(
                "view-list-bullet-symbolic", self.chapter_title(index)
            )

    def previous(self) -> None:
        index = self.current_chapter
        if index < 0:
            return
        chapter = self.chapters[index]
        if self.playback_state.position - chapter.time > 3_000_000_000:
            self.select_chapter(index)
        elif index > 0:
            self.select_chapter(index - 1)

    def next(self) -> None:
        index = self.current_chapter
        if index + 1 < len(self.chapters):
            self.select_chapter(index + 1)
