<div align="center">
  <img src="data/icons/hicolor/scalable/apps/io.github.dlc4sacchi.Bioscope.svg" width="112" height="112" alt="">

  # Bioscope

  A video player for GNOME built with GTK 4, libadwaita and mpv.

  <img src="data/screenshots/1.png" alt="Bioscope playing Big Buck Bunny with the playback controls visible">
</div>

Open a video, drop a folder onto the window, or paste a link. Move the pointer
over the seek bar to preview a frame. When you return to a video, choose
**Resume** or **Start Again** on the saved frame.

- Rearrange the queue, shuffle it, or undo a removal.
- Jump between chapters and skip marked intros and credits.
- Select two subtitle tracks and preview font, outline and shadow changes.
- Adjust speed, crop, rotation and audio timing for individual videos.
- Control playback with media keys or the GNOME media panel.

## Picture-in-picture

Press **I** to enter picture-in-picture. To return to the player, move the
pointer over the small window and click **Back to Window** in the top left.
When the window has keyboard focus, you can also press **I** again.

Bioscope works on its own. The optional [PiP Corner GNOME Shell extension](https://github.com/dlc4sacchi/pip-corner)
places the small window in a corner, keeps it on top and locks the video
shape while you resize. Its **Never in Focus** setting lets you keep typing
in another app. Tiled, maximized and fullscreen windows keep the space
assigned by the desktop.

## Build and install

Use Python 3.13 or newer with PyGObject, GTK 4.18+, libadwaita 1.8+,
Blueprint Compiler 0.17+, Meson 1.8+, Ninja, gettext, Rust with Cargo, and
the development files for libmpv (mpv client API 2.5+). Install FFmpeg and
ffprobe for thumbnails and media details. Web playlists use yt-dlp.

From the repository root, install for your user account with the system Python.

```sh
meson setup _build --prefix="$HOME/.local" -Dbuildtype=release -Dpython_exec=/usr/bin/python3
meson compile -C _build
meson install -C _build
"$HOME/.local/bin/bioscope" /path/to/video.mkv
```

## Contributing

[Report a bug](https://github.com/dlc4sacchi/bioscope/issues/new/choose) with
the steps to reproduce it and your desktop and player versions. Please follow
the [GNOME Code of Conduct](https://conduct.gnome.org/).

Run the Python integration tests, desktop metadata checks and Rust player tests
from the repository root.

```sh
meson test -C _build --print-errorlogs
cargo test --locked
```

The interface is written in Python and Blueprint. The [Rust core](player-core/)
handles libmpv events and rendering.

## Credits and license

Bioscope is an independent project based on [Showtime](https://gitlab.gnome.org/GNOME/showtime).
The source is available under the [GNU GPL, version 3 or later](COPYING).

The screenshot shows [Big Buck Bunny](https://peach.blender.org/), © 2008
Blender Foundation, licensed under [CC BY 3.0](https://creativecommons.org/licenses/by/3.0/).
