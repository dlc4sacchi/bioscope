<div align="center">
  <img src="data/icons/hicolor/scalable/apps/io.github.dlc4sacchi.Bioscope.svg" width="112" height="112" alt="">

  # Bioscope

  A video player for GNOME.

  <img src="data/screenshots/readme/preview.webp" alt="Bioscope showing a seek preview and chapter name">
</div>

## Features

- Seek previews and chapter markers
- Resume playback where it stopped
- Automatic queue for local folders
- Two subtitle tracks at once
- Picture-in-picture, with the optional [PiP Corner](https://github.com/dlc4sacchi/pip-corner) extension to keep it on top
- Audio and subtitle synchronization
- Online videos and playlists via [yt-dlp](https://github.com/yt-dlp/yt-dlp)

## Install 0.1.0

[Download the Flatpak](https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/Bioscope-x86_64.flatpak) for x86-64 Linux, then run this command in the download folder.

```sh
flatpak install --user ./Bioscope-x86_64.flatpak
```

[AppImage](docs/install-help.md#appimage) · [Fedora 45](docs/install-help.md#fedora-45) · [Ubuntu and Debian](docs/install-help.md#ubuntu-and-debian) · [Arch Linux](docs/install-help.md#arch-package) · [Installation guide](docs/install-help.md)

Bioscope is in beta. [Report a bug](https://github.com/dlc4sacchi/bioscope/issues/new/choose).

## Screenshots

| Queue | Dual subtitles |
| :---: | :---: |
| ![Video queue](data/screenshots/readme/queue.webp) | ![Two subtitle tracks](data/screenshots/readme/subtitles.webp) |
| **Subtitle settings** | **Picture-in-picture** |
| ![Subtitle style preview](data/screenshots/readme/style.webp) | ![Floating video window](data/screenshots/readme/pip-over-app.webp) |

## Contributing

Bioscope uses Python, GTK 4, libadwaita and mpv.
See the [build and test instructions](.github/CONTRIBUTING.md).

## License

Bioscope is a fork of [Showtime](https://gitlab.gnome.org/GNOME/showtime), licensed under the [GNU GPL, version 3 or later](COPYING).

[Screenshot credits](data/screenshots/CREDITS.md)
