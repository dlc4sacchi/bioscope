# SPDX-License-Identifier: GPL-3.0-or-later
import gc
import json
import logging
import os
import resource
import signal
import sys
import tempfile
import threading
import unittest
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from gi.repository import Gio, GLib

import bioscope
from bioscope.play_queue import PlayQueue

# tests/run.py supplies a package without schemas or compiled Gtk templates.
bioscope.logger = logging.getLogger("bioscope")
bioscope.APP_ID = "io.github.dlc4sacchi.Bioscope.Test"
bioscope.PROFILE = "release"
bioscope.VERSION = "test"
bioscope.system = "Linux"
bioscope.log_file = None
bioscope.state_settings = Mock()
bioscope.state_settings.get_boolean.return_value = True
from bioscope import utils
from bioscope.util import background as tasks


class Window:
    def __init__(self, uri=""):
        from bioscope.widgets.file_opener import FileOpener

        self.opener = FileOpener(self)
        self.play = SimpleNamespace(uri=uri)
        self.playback_state = SimpleNamespace(media_info=None, position=0)
        self.changes = SimpleNamespace(saved={})
        self.has_video = bool(uri)
        self.present = Mock()
        self.closed = False
        self.session = SimpleNamespace(restoring=False)
        self.queue = PlayQueue()
        if uri:
            self.queue.replace([Gio.File.new_for_uri(uri)])
        self.teardown_playback = Mock()
        self.play_files = Mock()
        self.queue_controls = Mock()


with patch.dict(
    sys.modules, {"bioscope.widgets.window": SimpleNamespace(Window=Window)}
):
    from bioscope import main


class State(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory()))
        bioscope.state_path = self.path
        self.addCleanup(utils.flush_state)
        self.app = main.Application()

    def test_partial_write(self):
        file = self.path / "queue.json"
        file.write_text('{"videos":[]}')
        # Force the kernel to accept only the first 32 bytes of the new file.
        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        previous = signal.signal(signal.SIGXFSZ, signal.SIG_IGN)
        try:
            resource.setrlimit(resource.RLIMIT_FSIZE, (32, limits[1]))
            with self.assertLogs("bioscope"):
                utils.write_state(file.name, {"videos": ["file:///a"] * 100})
                utils.flush_state()
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
            signal.signal(signal.SIGXFSZ, previous)
        self.assertEqual(file.read_text(), '{"videos":[]}')
        self.assertEqual(list(self.path.iterdir()), [file])

    def test_damage_before_first_write(self):
        file = self.path / "queue.json"
        file.write_text("broken")
        with self.assertLogs("bioscope"):
            utils.write_state(file.name, {"videos": []})
            utils.flush_state()
        self.assertEqual(json.loads(file.read_text()), {"videos": []})
        (backup,) = self.path.glob("queue.json.bad-*")
        self.assertEqual(backup.read_text(), "broken")

    def test_unreadable_cannot_be_moved(self):
        file = self.path / "queue.json"
        file.write_text("keep")
        with (
            patch.object(Path, "read_text", side_effect=PermissionError),
            patch.object(Path, "rename", side_effect=PermissionError),
            self.assertLogs("bioscope"),
        ):
            self.assertEqual(utils.read_state(file.name), {})
        utils.write_state(file.name, {})
        utils.flush_state()
        self.assertEqual(file.read_text(), "keep")

    def test_bad_values(self):
        (self.path / "playback_history.json").write_text(
            '{"ok":1,"bad":"1","bool":true}'
        )
        self.assertEqual(utils.read_state("playback_history.json"), {"ok": 1})
        (self.path / "video_changes.json").write_text('{"a":{"brightness":20}}')
        self.assertEqual(utils.read_state("video_changes.json")["a"]["brightness"], 20)
        win = Window()
        utils.write_state("queue.json", {"videos": None})
        self.app._reopen_queue(win)
        win.play_files.assert_not_called()
        utils.write_state(
            "queue.json",
            {
                "videos": [
                    None,
                    "bad",
                    "file:rel",
                    "memory://test",
                    "https://[broken",
                    "file:///\ud800",
                    "https://example.org/a",
                    "https://example.org/b",
                ],
                "current": 7,
            },
        )
        self.app._reopen_queue(win)
        self.assertEqual(
            win.play_files.call_args.kwargs,
            {"autoplay": False, "start": 1, "queue_folder": False},
        )

    def test_loading_or_failed_keeps_resume(self):
        win = Window("file:///movie")
        key = utils.get_file_hash_identifier(win.play.uri)
        file = self.path / "playback_history.json"
        file.write_text(json.dumps({key: 100}))
        self.app.save_play_position(win)
        win.playback_state.media_info = SimpleNamespace(uri="file:///old")
        self.app.save_play_position(win)
        self.assertEqual(utils.read_state(file.name), {key: 100})
        win.playback_state.media_info.uri = win.play.uri
        win.session.restoring = True
        self.app.save_play_position(win)
        self.assertEqual(utils.read_state(file.name), {key: 100})
        win.session.restoring = False
        utils.read_state("video_changes.json")
        with patch.object(Path, "read_text", side_effect=AssertionError):
            for value in (0, 20, 42):
                win.playback_state.position = value
                self.app.save_play_position(win)
                self.assertEqual(utils.read_state(file.name).get(key, 0), value)
            self.app._on_shutdown()
        self.assertEqual(json.loads(file.read_text()), {key: 42})

    def test_shutdown_order(self):
        windows = [Window(), Window("file:///recent"), Window("file:///older")]
        with (
            patch.object(self.app, "get_windows", return_value=windows),
            patch.object(main, "write_state", wraps=utils.write_state) as write,
        ):
            self.app._on_shutdown()
        write.assert_called_once_with(
            "queue.json", {"videos": ["file:///recent"], "current": 0}
        )
        for win in windows:
            win.teardown_playback.assert_called_once()

    def test_closed_window(self):
        self.app._on_window_removed(None, Window("file:///last"))
        self.app._on_window_removed(None, Window())
        self.app._on_shutdown()
        self.assertEqual(
            json.loads((self.path / "queue.json").read_text())["videos"],
            ["file:///last"],
        )

    def test_cleanup_after_error(self):
        win = Window()
        with (
            patch.object(self.app, "save_play_position", side_effect=OSError),
            self.assertLogs("bioscope"),
        ):
            self.app._cleanup_window(win, uninhibit_manually=False)
        win.teardown_playback.assert_called_once()

    def test_flatpak_fallback(self):
        existing = self.path / "video"
        existing.touch()
        with patch.dict(os.environ, {"FLATPAK_ID": "test"}):
            for uri in (
                "https://example.org/video",
                existing.as_uri(),
                (self.path / "missing").as_uri(),
            ):
                self.assertEqual(
                    utils.get_file_hash_identifier(uri),
                    sha256(uri.encode()).hexdigest(),
                )

    def test_folder_limit(self):
        for name in (".hidden", "a10", "a2", "a1"):
            (self.path / f"{name}.mp4").touch()
        with (
            patch.object(utils, "MAX_FOLDER_VIDEOS", 2),
            patch.object(os.path, "isfile", wraps=os.path.isfile) as guess,
        ):
            files = utils.videos_in(Gio.File.new_for_path(str(self.path)))
        self.assertEqual(guess.call_count, 2)
        self.assertEqual([f.get_basename() for f in files], ["a1.mp4", "a2.mp4"])

    def test_background_work(self):
        loop = GLib.MainLoop()
        calls = []

        def work():
            calls.append(threading.current_thread())
            return []

        def done(_result):
            calls.append(threading.current_thread())
            loop.quit()

        tasks.in_background(work, done)
        timeout = GLib.timeout_add_seconds(3, loop.quit)
        loop.run()
        if len(calls) == 2:
            GLib.source_remove(timeout)
        self.assertEqual(len(calls), 2)
        self.assertIsNot(calls[0], threading.main_thread())
        self.assertIs(calls[1], threading.main_thread())

    def test_background_work_is_bounded_and_cancelled_jobs_do_not_start(self):
        gate, full = threading.Event(), threading.Event()
        threads = set()
        lock = threading.Lock()

        def wait():
            with lock:
                threads.add(threading.get_ident())
                if len(threads) == 4:
                    full.set()
            gate.wait(5)

        jobs = [tasks.in_background(wait, lambda _result: None) for _ in range(4)]
        try:
            self.assertTrue(full.wait(3))
            work = Mock()
            task = tasks.BackgroundTask()
            task.start(work, Mock())
            task.cancel()
            jobs.extend(
                tasks.in_background(wait, lambda _result: None) for _ in range(8)
            )
        finally:
            gate.set()
            for job in jobs:
                job.result(timeout=3)
        self.assertEqual(len(threads), 4)
        work.assert_not_called()

    def test_empty_queue(self):
        saved = {"videos": ["file:///saved"], "current": 0}
        utils.write_state("queue.json", saved)
        self.app._on_window_removed(None, Window())
        self.app._on_shutdown()
        self.assertEqual(utils.read_state("queue.json"), saved)
        self.app._on_window_removed(None, Window("file:///closed"))
        empty = Window()
        with patch.object(self.app, "get_windows", return_value=[empty]):
            self.app._on_shutdown()
            self.assertEqual(utils.read_state("queue.json"), saved)
            empty.queue.replace([Gio.File.new_for_uri("file:///movie")])
            empty.queue.clear()
            self.app._on_shutdown()
            self.assertEqual(utils.read_state("queue.json")["videos"], [])

    def test_inhibit_once(self):
        win = Window()
        with (
            patch("builtins._", str, create=True),
            patch.object(self.app, "inhibit", return_value=101) as inhibit,
            patch.object(self.app, "uninhibit") as uninhibit,
        ):
            self.app.inhibit_win(win)
            self.app.inhibit_win(win)
            self.app.uninhibit_win(win)
            inhibit.assert_called_once()
            uninhibit.assert_called_once_with(101)

    def test_open_folder(self):
        (self.path / "broken.mp4").symlink_to("missing")
        (self.path / "ok.mp4").touch()
        win = Window()
        loop = GLib.MainLoop()
        win.queue_controls.replace.side_effect = lambda _files, **_kwargs: loop.quit()
        with patch.object(self.app, "_new_window", return_value=win):
            self.app.do_open([Gio.File.new_for_path(str(self.path))], 1, "")
            timeout = GLib.timeout_add_seconds(3, loop.quit)
            loop.run()
            win.queue_controls.replace.assert_called_once()
            self.assertFalse(
                win.queue_controls.replace.call_args.kwargs["queue_folder"]
            )
            GLib.source_remove(timeout)
        files = win.queue_controls.replace.call_args.args[0]
        self.assertEqual([f.get_basename() for f in files], ["ok.mp4"])

    def test_external_track_chooser_and_screenshot_preference(self):
        with patch.object(bioscope, "PREFIX", "/test", create=True):
            from bioscope.widgets import dialogs

        win = Mock(closed=False)
        win.playing_gfile = Gio.File.new_for_path("/tmp/movie.mp4")
        dialog = win.choose_audio_dialog
        audio = Gio.File.new_for_path("/tmp/song.wav")
        dialog.open_finish.return_value = audio
        dialogs.open_choose_audio(win)
        self.assertEqual(dialog.props.initial_folder.get_path(), "/tmp")
        callback = dialog.open.call_args.kwargs["callback"]
        callback(dialog, Mock())
        win.tracks.add_audio_files.assert_called_once_with([audio])
        win.playing_gfile = Gio.File.new_for_path("/tmp/other.mp4")
        callback(dialog, Mock())
        win.tracks.add_audio_files.assert_called_once()
        with patch("builtins._", str, create=True):
            for enabled in (False, True):
                with patch.object(
                    bioscope.state_settings, "get_boolean", return_value=enabled
                ) as setting:
                    dialogs.save_screenshot(
                        win, Gio.File.new_for_path("/tmp/frame.png")
                    )
                    setting.assert_called_once_with("screenshot-subtitles")
                    win.play.screenshot_to_file.assert_called_with(
                        "/tmp/frame.png", subtitles=enabled
                    )

    def test_queue_folder_only_for_a_single_dropped_file(self):
        from bioscope.widgets.file_opener import FileOpener

        win = Mock()
        video = Gio.File.new_for_path("/tmp/season/E2.mp4")
        FileOpener(win)._use_drop([video], "play", [video])
        win.queue_controls.replace.assert_called_once_with([video], queue_folder=True)
        FileOpener(win)._use_drop([video], "play", [video.get_parent()])
        win.queue_controls.replace.assert_called_with([video], queue_folder=False)
        FileOpener(win)._use_drop([video], "queue", [video])
        win.queue_controls.add_to_queue.assert_called_once_with([video])
        self.assertEqual(win.queue_controls.replace.call_count, 2)

    def test_screenshot_name(self):
        with patch.object(bioscope, "PREFIX", "/test", create=True):
            from bioscope.widgets import dialogs

        win = Mock()
        win.playback_state.position = 0
        with patch.object(dialogs.Gtk, "FileDialog") as dialog:
            for char in ("A", "猫"):
                win.playback_state.media_info.title = "a/\t\n" + char * 300
                dialogs.screenshot(win)
                name = dialog.call_args.kwargs["initial_name"]
                self.assertTrue(name.startswith("a-" + char))
                self.assertTrue(name.endswith(" 00-00-00.png"))
                self.assertLessEqual(len(name.encode()), 255)
                self.assertLessEqual(len(name.removesuffix(" 00-00-00.png")), 120)

    def test_timestamps(self):
        stamp = utils.nanoseconds_to_timestamp
        self.assertEqual(stamp(-1_000_000_000), "0:00")
        self.assertEqual(stamp(90_061_000_000_000), "25:01:01")
        self.assertEqual(stamp(61_000_000_000, hours=True), "00:01:01")

    def test_private_addresses_stay_out_of_recent_files(self):
        from bioscope.widgets import recent_videos as history

        with patch.object(history.Gtk.RecentManager, "get_default") as manager:
            for uri in (
                "https://example.org/movie?token=private",
                "https://user:password@example.org/movie",
                "rtsp://example.org/stream#private",
                "https://example.org/private/path",
            ):
                history.remember_video(Gio.File.new_for_uri(uri))
            manager.assert_not_called()
            local = Gio.File.new_for_path("/tmp/episode.mp4")
            history.remember_video(local)
            manager.return_value.add_item.assert_called_once_with(local.get_uri())

    def test_queue_restore_omits_private_urls_and_preserves_selection(self):
        win = Window()
        public = ["https://example.org/a", "https://example.org/b"]
        private = [
            "https://example.org/movie?token=private",
            "https://user:password@example.org/movie",
            "rtsp://example.org/stream#private",
        ]
        uris = [public[0], *private, public[1]]
        win.queue.replace(map(Gio.File.new_for_uri, uris), start=4)
        self.assertEqual(self.app._queue_state(win), {"videos": public, "current": 1})
        utils.write_state("queue.json", {"videos": uris, "current": 4})
        self.app._reopen_queue(win)
        self.assertEqual(
            [f.get_uri() for f in win.play_files.call_args.args[0]], public
        )
        self.assertEqual(win.play_files.call_args.kwargs["start"], 1)

    def test_history_entries(self):
        from bioscope.widgets import recent_videos as history

        target = self.path / "target.mp4"
        target.touch()
        link = self.path / "link.mp4"
        link.symlink_to(target.name)
        positions = {utils.get_file_hash_identifier(target.as_uri()): 123}
        uris = [(self.path / "missing").as_uri(), link.as_uri()]
        with patch.object(history, "saved_positions", return_value=positions):
            self.assertEqual(
                history._load_history(uris, threading.Event()), [(link.as_uri(), 123)]
            )
        with (
            patch.object(history, "saved_positions", side_effect=RuntimeError),
            self.assertLogs("bioscope"),
        ):
            self.assertEqual(
                history._load_history(uris, threading.Event()), [(link.as_uri(), 0)]
            )

    def test_history_dialog(self):
        from gi.repository import Adw, Gdk, Gtk

        from bioscope.widgets import recent_videos as history

        if not Gdk.Display.get_default():
            self.skipTest("Requires a display")
        Adw.init()
        manager = Mock()
        items = []
        for i in range(70):
            item = Mock()
            path = self.path / f"{i}.mp4"
            path.touch()
            item.get_uri.return_value = path.as_uri()
            item.get_modified.return_value = GLib.DateTime.new_now_local()
            items.append(item)
        manager.get_items.return_value = items
        loop = GLib.MainLoop()
        with (
            patch.object(Gtk.RecentManager, "get_default", return_value=manager),
            patch.object(GLib, "get_application_name", return_value="Bioscope"),
            patch("builtins._", str, create=True),
        ):
            parent = Adw.Window()
            self.addCleanup(parent.destroy)
            dialog = history.WatchHistory()
            dialog.present(parent)
            ref = dialog.weak_ref()
            del dialog

            def ready():
                if len(ref()._awaiting) == history.MAX_VIDEOS:
                    loop.quit()
                    return False
                return True

            source = GLib.timeout_add(10, ready)
            timeout = GLib.timeout_add_seconds(3, loop.quit)
            loop.run()
            if len(ref()._awaiting) != history.MAX_VIDEOS:
                GLib.source_remove(source)
            self.assertEqual(len(ref()._awaiting), history.MAX_VIDEOS)
            GLib.source_remove(timeout)
            self.assertTrue(ref().close())
            gc.collect()
            self.assertIsNone(ref())

    def test_concurrent_first_read(self):
        path = self.path / "playback_history.json"
        path.write_text("broken")
        barrier = threading.Barrier(8)

        def read():
            barrier.wait()
            utils.read_state(path.name)

        threads = [threading.Thread(target=read) for _ in range(8)]
        with self.assertLogs("bioscope") as logs:
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()
        self.assertEqual(len(logs.records), 1)
        utils.write_state(path.name, {"movie": 50})
        utils.flush_state()
        self.assertEqual(json.loads(path.read_text()), {"movie": 50})

    def test_latest_open_wins(self):
        win = Window()
        first, second = [
            Gio.File.new_for_uri(f"file:///{name}") for name in ("first", "second")
        ]
        with (
            patch.object(main.Application, "win", win),
            patch.object(bioscope.state_settings, "get_boolean", return_value=False),
            patch.object(tasks, "in_background") as background,
        ):
            self.app.do_open([first], 1, "")
            self.app.do_open([second], 1, "")
            older, newer = background.call_args_list
            newer.args[1](([second], False))
            older.args[1](([first], False))
        win.queue_controls.replace.assert_called_once_with([second], queue_folder=True)

    def test_folder_and_drop_share_the_latest_request(self):
        with patch.object(bioscope, "PREFIX", "/test", create=True):
            from bioscope.widgets import dialogs

        win = Window()
        dialog = Mock()
        folder = Gio.File.new_for_path(str(self.path))
        dialog.select_folder_finish.return_value = folder
        video = folder.get_child("new.mp4")
        with patch.object(tasks, "in_background") as background:
            dialogs.on_open_folder(win, dialog, None)
            win.opener.dropped(None, [folder], "play")
            win.opener.open([video])
            first, dropped, latest = background.call_args_list
            latest.args[1](([video], False))
            for old in (dropped, first):
                old.args[1](([folder.get_child("old.mp4")], False))
            self.assertFalse(win.opener.pending)
        win.queue_controls.replace.assert_called_once_with([video], queue_folder=True)

    def test_cancelled_scan_drops_success_and_failure(self):
        win = Window()
        video = Gio.File.new_for_path("/tmp/old.mp4")
        with patch.object(tasks, "in_background") as background:
            win.opener.open([video])
            work, done, failed = background.call_args.args
            win.opener.cancel()
            self.assertEqual(work(), ([], False))
            done(([video], False))
            failed()
        win.queue_controls.replace.assert_not_called()
        self.assertFalse(win.opener.pending)
