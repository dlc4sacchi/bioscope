# SPDX-License-Identifier: GPL-3.0-or-later

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from gi.repository import Gio

from bioscope.play_queue import PlayQueue, QueueEntry


def files(names: str) -> list[Gio.File]:
    return [Gio.File.new_for_path(f"/videos/{name}.mkv") for name in names]


class Queue(unittest.TestCase):
    def setUp(self) -> None:
        self.queue = PlayQueue()
        self.queue.replace(files("ABCD"))

    @property
    def order(self) -> str:
        return "".join(entry.title for entry in self.queue.entries)

    @property
    def current(self) -> str | None:
        return self.queue.current.title if self.queue.current else None

    def select(self, title: str) -> None:
        self.queue.select(next(e for e in self.queue.entries if e.title == title))

    def test_replace_starts_with_the_first(self) -> None:
        self.assertEqual((self.order, self.current), ("ABCD", "A"))

    def test_replace_selects_before_shuffle(self):
        self.queue.set_shuffled(True)
        self.queue.replace(files("ABCD"), start=2)
        self.assertEqual(self.current, "C")
        self.assertEqual(self.queue.index, 0)
        self.queue.set_shuffled(False)
        self.assertEqual((self.order, self.queue.index), ("ABCD", 2))

    def test_model_keeps_unchanged_entries(self):
        model = Gio.ListStore.new(QueueEntry)
        self.queue.sync_model(model)
        changes = []
        model.connect("items-changed", lambda _, *args: changes.append(args))
        self.queue.current.title = "Renamed"
        self.queue.select(self.queue.entries[1])
        self.queue.sync_model(model)
        self.assertEqual(changes, [])
        self.assertEqual(model[0].title, "Renamed")
        self.queue.move(1, 2)
        self.queue.sync_model(model)
        self.queue.remove(1)
        self.queue.sync_model(model)
        self.queue.undo()
        self.queue.sync_model(model)
        self.queue.append(files("A"))
        self.queue.sync_model(model)
        self.assertEqual(changes, [(1, 2, 2), (1, 1, 0), (1, 0, 1), (4, 0, 1)])
        self.assertEqual(list(model), self.queue.entries)
        self.assertIsNot(model[0], model[4])

    def test_non_utf8_file_name(self):
        self.queue.replace([Gio.File.new_for_uri("file:///tmp/a%FF.mkv")])
        entry = self.queue.current
        self.assertEqual(entry.playback_uri, "file:///tmp/a%FF.mkv")
        self.assertIn("�", entry.name)
        entry.title.encode()

    def test_playback_uri_follows_local_links(self):
        with TemporaryDirectory() as directory:
            video = Path(directory) / "video.mkv"
            video.touch()
            self.queue.replace([Gio.File.new_for_path(str(video))])
            self.assertEqual(self.queue.current.playback_uri, video.as_uri())
            link = video.with_name("link.mkv")
            link.symlink_to(video.name)
            self.queue.replace([Gio.File.new_for_path(str(link))])
            self.assertEqual(self.queue.current.playback_uri, video.as_uri())
            self.assertEqual(self.queue.current.gfile.get_uri(), link.as_uri())

    def test_single_video_has_no_distinct_neighbour(self):
        self.queue.replace(files("A"))
        self.assertIsNone(self.queue.neighbour(1, wrap=True))
        self.queue.remove(0, wrap=True)
        self.assertIsNone(self.queue.current)

    def test_append_never_interrupts(self) -> None:
        self.assertFalse(self.queue.append(files("E")))
        self.assertEqual((self.order, self.current), ("ABCDE", "A"))

    def test_append_starts_an_empty_queue(self) -> None:
        queue = PlayQueue()
        self.assertTrue(queue.append(files("AB")))
        self.assertEqual(queue.current.title, "A")

    def test_move_keeps_the_current_video(self) -> None:
        self.queue.move(0, 2)
        self.assertEqual((self.order, self.current, self.queue.index), ("BCAD", "A", 2))
        self.assertFalse(self.queue.move(0, 9))

    def test_remove_another_video(self) -> None:
        self.assertFalse(self.queue.remove(2))
        self.assertEqual((self.order, self.current), ("ABD", "A"))

    def test_remove_the_current_video(self) -> None:
        self.assertTrue(self.queue.remove(0))
        self.assertEqual((self.order, self.current), ("BCD", "B"))

    def test_remove_the_last_video_while_current(self) -> None:
        self.select("D")
        self.queue.remove(3)
        self.assertEqual(self.current, "C")
        self.select("C")
        self.queue.remove(2, wrap=True)
        self.assertEqual(self.current, "A")

    def test_undo_remove_keeps_what_plays_now(self) -> None:
        self.queue.remove(0)
        self.queue.undo()
        self.assertEqual((self.order, self.current), ("ABCD", "B"))
        self.assertFalse(self.queue.can_undo)

    def test_undo_clear_and_replace(self) -> None:
        self.select("C")
        self.queue.clear()
        self.assertIsNone(self.queue.current)
        self.queue.undo()
        self.assertEqual((self.order, self.current), ("ABCD", "C"))
        self.queue.replace(files("X"))
        self.queue.undo()
        self.assertEqual((self.order, self.current), ("ABCD", "C"))

    def test_neighbours(self) -> None:
        self.assertEqual(self.queue.neighbour(1).title, "B")
        self.assertIsNone(self.queue.neighbour(-1))
        self.assertEqual(self.queue.neighbour(-1, wrap=True).title, "D")
        self.select("D")
        self.assertIsNone(self.queue.neighbour(1))
        self.assertEqual(self.queue.neighbour(1, wrap=True).title, "A")

    def test_neighbours_skip_failed_videos(self) -> None:
        self.queue.entries[1].failed = True
        self.assertEqual(self.queue.neighbour(1).title, "C")

    def test_shuffle_keeps_current_first_and_restores_order(self) -> None:
        self.select("C")
        self.queue.set_shuffled(True)
        self.assertEqual(self.order[0], "C")
        self.assertEqual(sorted(self.order), list("ABCD"))
        self.queue.append(files("E"))
        self.queue.set_shuffled(False)
        self.assertEqual((self.order, self.current), ("ABCDE", "C"))

    def test_the_same_file_twice(self) -> None:
        self.queue.replace(files("AA"))
        self.queue.remove(0)
        self.assertEqual(self.order, "A")
        self.assertIsNone(self.queue.neighbour(1))

    def test_empty_and_last(self):
        self.queue.replace(files("A"))
        self.assertTrue(self.queue.remove(0, wrap=True))
        self.assertEqual(self.queue.index, -1)
        self.assertFalse(self.queue.remove(0))
        self.assertFalse(self.queue.move(0, 1))
        self.assertIsNone(self.queue.neighbour(1, wrap=True))
        self.assertFalse(self.queue.append([]))
        self.queue.undo()
        self.assertEqual(self.current, "A")

    def test_duplicate_identity(self):
        self.queue.replace(files("AAA"))
        first, second, third = self.queue.entries
        self.queue.select(second)
        self.assertFalse(self.queue.remove(0))
        self.assertIs(self.queue.current, second)
        self.assertTrue(self.queue.remove(0))
        self.assertIs(self.queue.current, third)
        self.assertNotIn(first, self.queue.entries)

    def test_shuffle_repeat_and_previous(self):
        self.queue.set_shuffled(True)
        start = self.queue.current
        self.queue.select(self.queue.neighbour(1))
        self.assertIs(self.queue.neighbour(-1), start)
        self.queue.select(self.queue.entries[-1])
        self.assertIs(self.queue.neighbour(1, wrap=True), start)
        self.queue.append(files("EF"))
        self.assertEqual(self.queue.neighbour(1).title, "E")
        self.queue.remove(1)
        self.queue.set_shuffled(False)
        self.queue.undo()
        self.assertEqual(self.order, "ABCDEF")

    def test_undo_across_shuffle_switch(self):
        self.select("C")
        self.queue.clear()
        self.queue.set_shuffled(True)
        self.queue.undo()
        self.assertEqual(self.queue.index, 0)
        self.queue.clear()
        self.queue.set_shuffled(False)
        self.queue.undo()
        self.assertEqual(self.order, "ABCD")

    def test_no_playable_successor(self):
        for entry in self.queue.entries[1:]:
            entry.failed = True
        self.queue.remove(0, wrap=True)
        self.assertIsNone(self.current)
        self.assertTrue(self.queue.append(files("E")))
        self.assertEqual(self.current, "E")

    def test_episode_set(self) -> None:
        self.assertFalse(self.queue.is_episode_set)
        self.queue.replace(files(["Show.S01E01", "Show.S01E02"]))
        self.assertTrue(self.queue.is_episode_set)


if __name__ == "__main__":
    unittest.main()
