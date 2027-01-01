# SPDX-License-Identifier: GPL-3.0-or-later
"""Verify the installed launcher's Python gettext bindings against each catalog."""

import gettext
import os
import runpy
import sys
from pathlib import Path


def check_catalog(launcher, language):
    os.environ["LANGUAGE"] = language
    # Run startup without entering GTK's main loop. This installs _ in builtins.
    config = runpy.run_path(str(launcher))
    catalog = Path(config["localedir"]) / language / "LC_MESSAGES/bioscope.mo"
    with catalog.open("rb") as stream:
        expected = gettext.GNUTranslations(stream)

    if _("Play videos") != expected.gettext("Play videos"):
        raise AssertionError(f"{language}: wrong catalog for singular messages")
    singular, plural = "Go Back {} Second", "Go Back {} Seconds"
    for count in (1, 2, 5, 21):
        label = gettext.ngettext(singular, plural, count)
        if label != expected.ngettext(singular, plural, count):
            raise AssertionError(f"{language}: wrong plural translation for {count}")
        label.format(count)


if __name__ == "__main__":
    catalogs = sorted((Path(__file__).resolve().parents[1] / "po").glob("*.po"))
    for source in catalogs:
        check_catalog(Path(sys.argv[1]), source.stem)
    print(f"Checked singular and plural translations in {len(catalogs)} locales.")
