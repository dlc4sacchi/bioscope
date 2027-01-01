# SPDX-License-Identifier: GPL-3.0-or-later
"""Diagnostic output from the player, including logs from older installations."""

import io
import logging
import tempfile
import unittest
from pathlib import Path

from bioscope import diagnostics


class DiagnosticsTest(unittest.TestCase):
    def setUp(self):
        self.log = Path(self.enterContext(tempfile.TemporaryDirectory())) / "app.log"
        self.console = io.StringIO()
        self.logger = logging.getLogger(self.id())
        self.logger.propagate = False
        for handler in diagnostics.handlers(self.log, self.console):
            self.addCleanup(handler.close)
            self.logger.addHandler(handler)
            self.addCleanup(self.logger.removeHandler, handler)

    def test_urls_hidden_in_console_file_and_legacy_export(self):
        for uri in (
            "https://user:password@host/secret?token=private#fragment",
            "RTSPS://host/secret",
            "file:///home/user/secret",
        ):
            self.logger.error("Could not open %s", uri)
            self.assertNotIn("secret", self.console.getvalue())
            self.assertNotIn("secret", self.log.read_text())
            legacy = self.log.with_name("old.log")
            legacy.write_text(f"Old log: {uri}\n")
            self.assertEqual(diagnostics.debug_info(legacy), "Old log: [URI]\n")

    def test_rotation_keeps_only_one_backup(self):
        for message in ("first", "second", "third"):
            self.logger.warning("%s %s", message, "x" * 600_000)
        self.assertLess(self.log.stat().st_size, 1_000_000)
        self.assertIn("third", self.log.read_text())
        self.assertIn("second", self.log.with_suffix(".log.1").read_text())
        self.assertEqual(len(list(self.log.parent.iterdir())), 2)
