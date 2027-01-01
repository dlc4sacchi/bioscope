# SPDX-License-Identifier: GPL-3.0-or-later

import tempfile
import unittest
from pathlib import Path
from unittest import mock

import gi

gi.require_version("Gtk", "4.0")

import bioscope

bioscope.logger = mock.Mock()
bioscope.APP_ID = "org.example.App"

from gi.repository import Gio, GLib

from bioscope import install


class InstallTest(unittest.TestCase):
    def setUp(self):
        patch = mock.patch.object(install, "open_guide")
        self.open_guide = patch.start()
        self.addCleanup(patch.stop)
        self.window = mock.Mock()
        self.window.weak_ref.return_value.return_value = self.window
        self.bus = self.window.get_application().get_dbus_connection()

    def answer(self, name=None):
        *_, finished = self.bus.call.call_args.args
        if name:
            error = Gio.DBusError.new_for_dbus_error(name, "message")
            self.bus.call_finish.side_effect = error
        finished(self.bus, None)

    def test_asks_the_software_app(self):
        install.install(self.window, "ddcutil", "monitors")
        arguments = self.bus.call.call_args.args[4]
        self.assertIsInstance(arguments, GLib.Variant)
        self.assertEqual(
            arguments.unpack(),
            (["ddcutil"], "hide-confirm-search", "org.example.App.desktop", {}),
        )
        self.answer()
        self.open_guide.assert_not_called()

    def test_guide_without_a_software_app(self):
        install.install(self.window, "ddcutil", "monitors")
        self.answer("org.freedesktop.DBus.Error.ServiceUnknown")
        self.open_guide.assert_called_once_with(self.window, "monitors")

    def test_monitor_guide_uses_host_command(self):
        for system, topic in (
            ("arch", "arch-linux"),
            ("debian", "debian-and-ubuntu"),
            ("ubuntu", "debian-and-ubuntu"),
            ("fedora", "fedora"),
            (None, "external-monitor-brightness"),
        ):
            with (
                self.subTest(system=system),
                mock.patch.object(GLib, "get_os_info", return_value=system),
            ):
                install.install_ddcutil(self.window)
                self.answer("org.freedesktop.DBus.Error.UnknownMethod")
                self.open_guide.assert_called_once_with(self.window, topic)
                self.open_guide.reset_mock()

    def test_no_guide_after_cancelling(self):
        install.install(self.window, "ddcutil", "monitors")
        self.answer("org.freedesktop.PackageKit.Modify2.Cancelled")
        self.open_guide.assert_not_called()

    def test_no_guide_after_closing_software(self):
        install.install(self.window, "ddcutil", "monitors")
        self.answer("org.freedesktop.DBus.Error.NoReply")
        self.open_guide.assert_not_called()

    def test_missing_package(self):
        install.install(self.window, "ddcutil", "monitors")
        self.answer("org.freedesktop.PackageKit.Modify2.NoPackagesFound")
        self.open_guide.assert_called_once_with(self.window, "monitors")

    def test_no_session_bus(self):
        self.window.get_application().get_dbus_connection.return_value = None
        install.install(self.window, "ddcutil", "monitors")
        self.open_guide.assert_called_once_with(self.window, "monitors")

    def test_codecs_need_an_enabled_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory, "rpmfusion-free.repo")
            override = Path(directory, "override.repo")
            with mock.patch.object(install, "REPO_FILES", (repo, override)):
                install.get_codecs(self.window)
                self.open_guide.assert_called_once_with(self.window, install.CODEC_HELP)
                repo.write_text("[rpmfusion-free]\nenabled=1\n")
                install.get_codecs(self.window)
                self.assertEqual(
                    self.bus.call.call_args.args[4].unpack()[0], [install.CODECS]
                )
                override.write_text("[rpmfusion-free]\nenabled=0\n")
                self.assertFalse(install.can_install_codecs())
                override.write_text("invalid")
                self.assertFalse(install.can_install_codecs())
        self.bus.call.assert_called_once()
