<div align="center">
  <img src="data/icons/hicolor/scalable/apps/io.github.dlc4sacchi.Bioscope.svg" width="112" height="112" alt="">

  # Bioscope

  A video player for GNOME.

  <img src="data/screenshots/readme/preview.webp" alt="Pointing at the seek bar shows a frame from Pather Panchali with its time and chapter name">
</div>

I'm Saintin, a student in Warsaw. I like how simple GNOME's Showtime is, but I wanted a queue, seek previews and two subtitle tracks, so I built on it. The name comes from the bioscope, the hand-cranked picture box from Bengal.

## Install 0.1.0

On x86-64 Linux, [download the Flatpak](https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/Bioscope-x86_64.flatpak).
With Flatpak installed, run this in the download folder.

```sh
flatpak install --user ./Bioscope-x86_64.flatpak
```

[AppImage](docs/install-help.md#appimage) · [Fedora 45](docs/install-help.md#fedora-45) ·
[Ubuntu and Debian](docs/install-help.md#ubuntu-and-debian) · [Arch Linux](docs/install-help.md#arch-package) ·
[Install and uninstall guide](docs/install-help.md)

This is a beta. [Report a problem](https://github.com/dlc4sacchi/bioscope/issues/new/choose).

## Watching a film

Point anywhere on the timeline to see a frame and the chapter name before
you jump. If you stop halfway through, you can pick up where you left off.

Open one episode and Bioscope queues the other videos in the folder.
You can shuffle them, drag them into a different order or undo a removal.

<img src="data/screenshots/readme/queue.webp" alt="The three films in the Apu Trilogy in the queue, with their running times">

You can read two subtitle tracks at once. In this scene from *Apur Sansar*,
Aparna’s words appear in Bengali at the bottom and in English at the top.

<img src="data/screenshots/readme/subtitles.webp" alt="Aparna in Apur Sansar, with “Shall I tell you?” at the top and “আমি বলব?” at the bottom">

The preview shows how the subtitles will look as you change the font,
size, color, outline or background.

<img src="data/screenshots/readme/style.webp" alt="Subtitle settings with a preview of the text">

Press **I** for picture-in-picture. Press **I** again or click **Back to Window**
to return. On GNOME, the optional [PiP Corner extension](https://github.com/dlc4sacchi/pip-corner)
keeps the small window on top and puts it in a corner.

<img src="data/screenshots/readme/pip-over-app.webp" alt="A boat on the river in Apur Sansar, playing in a small window over a text editor">

For online videos, paste a direct link or a page that [yt-dlp](https://github.com/yt-dlp/yt-dlp) supports.

If the sound or subtitles are late, you can adjust the timing. You can also
crop, rotate or flip the picture and change the colors.

Scroll sideways to seek. Scroll up or down on the left for volume or on the
right for brightness. [External monitors need ddcutil](docs/install-help.md#external-monitor-brightness).

## Contributing

[Build Bioscope, run the tests or send a patch](CONTRIBUTING.md).

## Credits and license

Thanks to kramo and the [Showtime](https://gitlab.gnome.org/GNOME/showtime)
contributors for the player, its controls and the resume dialog.

The [GNU GPL, version 3 or later](COPYING) covers the source code.
See the [screenshot credits](data/screenshots/CREDITS.md) for the films and fonts,
including Satyajit Ray’s *Pather Panchali*, *Aparajito* and *Apur Sansar*.
