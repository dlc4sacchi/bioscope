# Contributing to Bioscope

Bug reports, translations and patches are welcome. Bioscope is an independent
fork of [Showtime](https://gitlab.gnome.org/GNOME/showtime). Send patches here
and [report problems with Bioscope](https://github.com/dlc4sacchi/bioscope/issues/new/choose)
in this repository. Please follow the [GNOME Code of Conduct](https://conduct.gnome.org/).

## Build and install

Use Python 3.13 or newer with PyGObject, GTK 4.18+, libadwaita 1.8+,
Blueprint Compiler 0.17+, Meson 1.8+, Ninja, gettext, python-mpv 1.0.8+, and
the development files for libmpv (mpv client API 2.5+). Install FFmpeg and
ffprobe for thumbnails and media details. Web playlists use yt-dlp.

From the repository root, install for your user account with the system Python.

```sh
meson setup _build --prefix="$HOME/.local" -Dbuildtype=release -Dpython_exec=/usr/bin/python3
meson compile -C _build
meson install -C _build
"$HOME/.local/bin/bioscope" video.mkv
```

## Run the tests

From the repository root, run the suite after building.

```sh
meson test -C _build --print-errorlogs
```

The source tests use a stub package so they can run before installation. After
installing a release build, run the GTK test with the system Python. It needs
Xvfb, xauth, gdbus, dbus-daemon, FFmpeg and Mesa software rendering.

```sh
/usr/bin/python3 tests/installed.py "$HOME/.local/bin/bioscope"
```

This checks singular and plural messages in each installed catalog, then
launches the installed player on a temporary display and a private session
bus with isolated settings. It plays two files, pauses, seeks, changes tracks,
clears and restores the queue, opens subtitle preferences and quits. A second
test streams a fixture from the loopback interface and checks that its test
token stays out of logs, desktop history, saved state and MPRIS metadata.

For a hardware check, use a Wayland session with an H.264 decoder and FFmpeg
with libx264. This test briefly puts the installed player in fullscreen on
each connected monitor. It checks which decoder mpv selected, the screen
geometry, the OpenGL widget and playback progress. It uses isolated settings
and leaves display brightness unchanged.

```sh
/usr/bin/python3 tests/displays.py "$HOME/.local/bin/bioscope"
```

## Code checks

Start with the [playback and architecture guide](../docs/architecture.md).
Run the same checks as CI from the project root. Keep the tooling environment
separate from the system Python that provides GTK.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install --group dev
.venv/bin/python -m pip install --no-deps --group gtk-stubs
.venv/bin/ruff check bioscope tests typings
.venv/bin/ruff format --check bioscope tests typings
.venv/bin/pyright --pythonpath .venv/bin/python
```

Pyright checks the application in strict mode. PyGObject-stubs supplies the
GTK types. [The mpv definitions](../typings/mpv.pyi) cover the python-mpv API
that Bioscope uses. Keep them in sync with the pinned development version.
Installing the GTK stubs separately avoids compiling PyGObject and Cairo in the tooling
environment. The installed tests exercise the actual system bindings.

## Translations

Add files containing translatable text to [POTFILES.in](../po/POTFILES.in).
After changing English strings, regenerate the template and merge it into the
catalogs. Translate each new message and review changed messages before
clearing their fuzzy flags. Preserve placeholders, mnemonics and plural forms.

```sh
meson compile -C _build bioscope-pot
for catalog in po/*.po; do
    msgmerge --update --backup=none --no-fuzzy-matching --add-location=file "$catalog" po/bioscope.pot
done
build-aux/check-translations.sh
```

The check compares each catalog with the current source strings and validates
formats, plural forms, installation and desktop keyword separators. It runs on
pull requests and rejects missing, empty or fuzzy messages in every shipped
locale. It cannot verify meaning or tone. Catalogs with machine-assisted
additions are marked in their headers. Fluent speakers can help by checking
those messages in the player and removing the note after review.
