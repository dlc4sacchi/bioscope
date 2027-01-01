# SPDX-License-Identifier: GPL-3.0-or-later
"""Ask the desktop software manager to install optional packages."""

import configparser

from gi.repository import Gio, GLib, Gtk

from bioscope import APP_ID, logger
from bioscope.util.weak import weak_ref

GUIDE = "https://github.com/dlc4sacchi/bioscope/blob/main/docs/install-help.md"
CODECS = "libavcodec-freeworld"
CODEC_HELP = "hevc-videos-on-fedora"
SERVICE = "org.freedesktop.PackageKit"
# DNF 5 ships vendor repositories in /usr and keeps local overrides in /etc.
REPO_FILES = (
    "/usr/share/dnf5/repos.d/rpmfusion-free.repo",
    "/etc/yum.repos.d/rpmfusion-free.repo",
    "/etc/dnf/repos.override.d/99-config_manager.repo",
)


def can_install_codecs() -> bool:
    """Only offer the Fedora package when RPM Fusion Free is enabled."""
    config = configparser.ConfigParser(interpolation=None)
    try:
        config.read(REPO_FILES)
        return config.getboolean("rpmfusion-free", "enabled", fallback=False)
    except (configparser.Error, ValueError):
        return False


def get_codecs(window: Gtk.Window) -> None:
    if can_install_codecs():
        install(window, CODECS, CODEC_HELP)
    else:
        open_guide(window, CODEC_HELP)


def install_ddcutil(window: Gtk.Window) -> None:
    """Link directly to the host's command if Software cannot install it."""
    topic = {
        "arch": "arch-linux",
        "debian": "debian-and-ubuntu",
        "ubuntu": "debian-and-ubuntu",
        "fedora": "fedora",
    }.get(GLib.get_os_info("ID") or "", "external-monitor-brightness")
    install(window, "ddcutil", topic)


def install(window: Gtk.Window, package: str, topic: str) -> None:
    """Leave confirmation to the software manager. Fall back to the guide."""
    app = window.get_application()
    bus = app and app.get_dbus_connection()
    if not bus:
        open_guide(window, topic)
        return

    # Closing Software can leave the request unanswered.
    parent = weak_ref(window)

    def finished(bus: Gio.DBusConnection, result: Gio.AsyncResult) -> None:
        try:
            bus.call_finish(result)
        except GLib.Error as error:
            name = Gio.DBusError.get_remote_error(error) or ""
            if name.endswith((".Cancelled", ".NoReply")) or any(
                error.matches(Gio.io_error_quark(), code)
                for code in (Gio.IOErrorEnum.CANCELLED, Gio.IOErrorEnum.TIMED_OUT)
            ):
                return
            logger.warning("Cannot install %s: %s", package, error.message)
            if (target := parent()) and target.get_application():
                open_guide(target, topic)

    bus.call(
        SERVICE,
        "/org/freedesktop/PackageKit",
        f"{SERVICE}.Modify2",
        "InstallPackageNames",
        # Open the result directly. Software still asks before installing.
        GLib.Variant(
            "(asssa{sv})", ([package], "hide-confirm-search", f"{APP_ID}.desktop", {})
        ),
        None,
        Gio.DBusCallFlags.NONE,
        120_000,
        None,
        finished,
    )


def open_guide(window: Gtk.Window, topic: str) -> None:
    Gtk.UriLauncher.new(f"{GUIDE}#{topic}").launch(window, None, None)
