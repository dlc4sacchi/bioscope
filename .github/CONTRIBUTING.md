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
