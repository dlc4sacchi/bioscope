# SPDX-License-Identifier: GPL-3.0-or-later
import gc
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

import gi

gi.require_version("Gdk", "4.0")
gi.require_version("Gtk", "4.0")
from gi.repository import GLib, GObject

from bioscope.media_probe import SECOND, MediaProbe, _frame_command, _Job, _save


class Probe(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.folder = Path(directory.name)
        self.path = str(self.folder / "-a:b [猫] 'test'.mp4")
        self.probe = MediaProbe()
        self.addCleanup(self.probe.stop)
        self.enterContext(
            patch.object(GLib, "get_user_cache_dir", return_value=directory.name)
        )

    def wait(self, request, path, *args):
        loop = GLib.MainLoop()
        called = []

        def done():
            called.append(True)
            loop.quit()

        request(path, done, *args)
        timeout = GLib.timeout_add_seconds(10, loop.quit)
        loop.run()
        self.assertEqual(called, [True])
        GLib.source_remove(timeout)

    def test_bad_inputs(self):
        Path(self.path).touch()
        for path in (
            self.path,
            "",
            "/missing.mp4",
            "https://example.invalid/a.mp4",
            str(self.folder),
        ):
            self.wait(self.probe.request_cover, path)
            self.assertIsNone(self.probe.covers[path])
        Path(self.path).write_bytes(b"not a video")
        self.wait(self.probe.request_duration, self.path)
        self.assertIsNone(self.probe.durations[self.path])
        self.wait(self.probe.request_cover, self.path)
        self.assertIsNone(self.probe.covers[self.path])

    def test_cancel_running_and_release_callback(self):
        started = Event()
        calls = []

        class View(GObject.Object):
            def loaded(self):
                calls.append(True)

        view = View()
        owner = view.weak_ref()
        process = subprocess.Popen
        running = []

        def spawn(*_args, **kwargs):
            child = process(
                [sys.executable, "-B", "-c", "import time; time.sleep(20)"], **kwargs
            )
            running.append(child)
            started.set()
            return child

        Path(self.path).write_bytes(b"test")
        with patch("subprocess.Popen", spawn):
            self.probe.request_duration(self.path, view.loaded)
            self.assertTrue(started.wait(3))
            self.probe.stop()
            del view
            gc.collect()
            self.assertIsNone(owner())
            self.assertLess(running[0].wait(timeout=3), 0)
        self.wait(self.probe.request_duration, "")
        self.assertFalse(calls)

    def test_stop_during_delivery(self):
        called = []
        loop = GLib.MainLoop()

        def stop():
            self.probe.stop()
            loop.quit()

        self.probe.request_duration("", stop)
        self.probe.request_duration("", lambda: called.append(True))
        timeout = GLib.timeout_add_seconds(3, loop.quit)
        loop.run()
        self.assertEqual(self.probe._generation, 1)
        GLib.source_remove(timeout)
        self.assertFalse(called)

    def test_nonfinite_and_long_durations(self):
        Path(self.path).write_bytes(b"test")
        for raw, expected in (
            (b"inf", None),
            (b"nan", None),
            (b"-1", None),
            (b"360000.5", 360000500000000),
        ):
            with patch.object(_Job, "run", return_value=raw):
                self.wait(self.probe.request_duration, self.path)
                self.assertEqual(self.probe.durations[self.path], expected)

    @unittest.skipUnless(shutil.which("ffmpeg"), "optional tool")
    def test_audio_only(self):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "anullsrc",
                "-t",
                "1",
                "-threads",
                "1",
                "-c:a",
                "aac",
                self.path,
            ],
            check=True,
        )
        self.wait(self.probe.request_cover, self.path)
        self.assertIsNone(self.probe.covers[self.path])

    def test_playlist_demuxers_are_excluded_for_both_probes(self):
        Path(self.path).write_text(
            "#EXTM3U\n#EXT-X-TARGETDURATION:1\n#EXTINF:1,\nother.ts\n#EXT-X-ENDLIST\n"
        )
        with patch.object(_Job, "run", return_value=b"") as run:
            job = _Job(0)
            for width in (0, 96):
                self.assertIsNone(job.read(self.path, width, 0))
                command = run.call_args.args[0]
                formats = command[command.index("-format_whitelist") + 1].split(",")
                self.assertFalse({"hls", "dash", "concat"}.intersection(formats))
                self.assertIn("mov", formats)

    def test_command(self):
        cmd = _frame_command(self.path, 10 * SECOND, 192)
        self.assertLess(cmd.index("-ss"), cmd.index("-i"))
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "1")
        self.assertIn("-an", cmd)
        self.assertIn("-sn", cmd)

    def test_prune(self):
        with patch("bioscope.media_probe._CACHE_LIMIT", 3):
            for i in range(6):
                _save(self.folder / f"{i}.jpg", b"test")
        self.assertEqual(len(list(self.folder.glob("*.jpg"))), 3)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"), "optional tools"
    )
    def test_cover_sizes_cache_and_file_change(self):
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=240x160:r=5",
                "-t",
                "2",
                "-threads",
                "1",
                "-c:v",
                "mpeg4",
                self.path,
            ],
            check=True,
        )
        self.wait(self.probe.request_duration, self.path)
        self.assertEqual(self.probe.durations[self.path], 2 * SECOND)
        for width in (64, 96, 128, 192):
            self.wait(self.probe.request_cover, self.path, width)
            texture = self.probe.covers[self.path]
            self.assertEqual(
                (texture.get_width(), texture.get_height()), (width, width * 9 // 16)
            )
        with patch.object(_Job, "run", return_value=b"") as run:
            self.wait(self.probe.request_cover, self.path, 192)
            run.assert_not_called()
            os.utime(self.path, (100, 100))
            self.wait(self.probe.request_cover, self.path, 192)
            run.assert_called_once()
            self.assertIsNone(self.probe.covers[self.path])

    def test_worker_failure_finishes_request(self):
        with (
            patch.object(_Job, "read", side_effect=RuntimeError),
            self.assertLogs("bioscope"),
        ):
            self.wait(self.probe.request_duration, self.path)
        self.assertIsNone(self.probe.durations[self.path])
        self.assertFalse(self.probe._jobs)
