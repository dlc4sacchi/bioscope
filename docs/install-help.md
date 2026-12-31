# Installing Bioscope 0.1.0

Choose a package from the [beta release](https://github.com/dlc4sacchi/bioscope/releases/tag/v0.1.0).
Open Bioscope from the applications menu or run the AppImage directly.
For Debian 13, use the Flatpak or AppImage.

[Flatpak](#flatpak) · [AppImage](#appimage) · [Fedora](#fedora-45) ·
[Ubuntu and Debian](#ubuntu-and-debian) · [Arch](#arch-package) · [Uninstall](#uninstall)

## Flatpak

On x86-64 Linux, install Flatpak first.
The first install also downloads GNOME 51 and its media codecs from Flathub.

```sh
curl -fLO https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/Bioscope-x86_64.flatpak && flatpak install --user ./Bioscope-x86_64.flatpak
```

The Flatpak can read your Videos folder for nearby subtitles and episodes.
Use the file picker for other locations. For [external monitor brightness](#external-monitor-brightness),
choose the AppImage or a native package.

## AppImage

The x86-64 AppImage is a single executable with
HEVC support and access to the host’s monitor controls. It runs without a sandbox.

```sh
curl -fLO https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/Bioscope-x86_64.AppImage && chmod +x Bioscope-x86_64.AppImage
```

Run `./Bioscope-x86_64.AppImage` from the download folder. Without FUSE,
use `./Bioscope-x86_64.AppImage --appimage-extract-and-run`.

## Fedora 45

The RPM may need [extra codecs for HEVC](#hevc-videos-on-fedora).
With RPM Fusion Free enabled, **Install Codecs…** asks Software for the package.

```sh
sudo dnf install https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/bioscope-0.1.0-1.fc45.noarch.rpm
```

## Ubuntu and Debian

The DEB requires Ubuntu 26.04 LTS or Debian testing with GTK 4.18+, libadwaita 1.8+,
libmpv 0.41+ and python3-mpv 1.0.8+. Debian 13 has an older libadwaita.

```sh
curl -fLO https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/bioscope_0.1.0-1_all.deb && sudo apt install ./bioscope_0.1.0-1_all.deb
```

## Arch package

Update Arch Linux before installing the package.

```sh
curl -fLO https://github.com/dlc4sacchi/bioscope/releases/download/v0.1.0/bioscope-0.1.0-1-any.pkg.tar.zst && sudo pacman -U ./bioscope-0.1.0-1-any.pkg.tar.zst
```

## Uninstall

To uninstall, use the matching command. Your settings and history stay in your account.

| Package | Remove |
| --- | --- |
| Flatpak | `flatpak uninstall --user io.github.dlc4sacchi.Bioscope` |
| AppImage | `rm ./Bioscope-x86_64.AppImage` in the download folder |
| Fedora | `sudo dnf remove bioscope` |
| Ubuntu or Debian | `sudo apt remove bioscope` |
| Arch | `sudo pacman -R bioscope` |

## HEVC videos on Fedora

The Bioscope RPM uses Fedora’s media libraries. The standard FFmpeg package
lacks an HEVC (H.265) decoder. The Flatpak and AppImage already include one.

If Bioscope shows **Install Codecs…**, choose it and confirm the installation
of `libavcodec-freeworld` in your software manager. Close and reopen Bioscope.
If you see **How to Get Codecs** instead, follow the steps below.

To keep the RPM, close Bioscope and enable the third-party
[RPM Fusion Free repository](https://rpmfusion.org/Configuration). Skip the
first command if you already have it. Then add the
[extra codecs](https://rpmfusion.org/Howto/Multimedia).

```sh
sudo dnf install https://mirrors.rpmfusion.org/free/fedora/rpmfusion-free-release-$(rpm -E %fedora).noarch.rpm
sudo dnf install libavcodec-freeworld
```

Reopen Bioscope and try the same file. On Fedora 45 this keeps
`ffmpeg-free` installed. If DNF reports a version conflict, cancel the
transaction and try again after the repositories finish updating.

## External monitor brightness

Use the AppImage or a native package. The Flatpak sandbox cannot access
the monitor’s I²C devices or run the host’s `ddcutil`.

In **Preferences → Controls → Mouse and Menu**, choose **Install…** beside
**Brightness of External Monitors**. If your software manager offers
`ddcutil`, confirm the installation and [check your monitor](#check-your-monitor).
If you see this guide or an empty search result, copy the command for your
system into a terminal.

### Fedora

```sh
sudo dnf install ddcutil
```

[Check your monitor](#check-your-monitor)

### Debian and Ubuntu

Ubuntu 24.04 ships `ddcutil` 1.4.1. It can detect displays but lacks the
`--skip-ddc-checks` option Bioscope uses. For brightness control, use a
newer version such as the one in Ubuntu 26.04.

```sh
sudo apt install ddcutil
```

[Check your monitor](#check-your-monitor)

### Arch Linux

```sh
sudo pacman -S ddcutil
```

### Check your monitor

1. Turn on **DDC/CI** in the monitor’s own menu, if available.
2. Run `ddcutil detect` in a terminal as your regular user. Look for your
   monitor under **Display** and its I²C bus.
3. Return to Bioscope. In **Preferences → Controls → Mouse and Menu**, enable
   **Scroll on the Video** and **Brightness of External Monitors**. Move the
   window to that monitor and scroll vertically over the right half of the video.

The packages on Fedora 45, Ubuntu 26.04, Debian 13 and Arch install
[udev rules for the active desktop user](https://www.ddcutil.com/i2c_permissions/)
and load `i2c-dev` at boot. Usually no group change is needed. If detection
fails after installation, restart the computer once. Ubuntu 24.04 also ships
the access rule, but you may need `sudo modprobe i2c-dev` if no I²C devices
appear. If the monitor is still missing, try connecting it directly instead
of through a dock and check the [ddcutil diagnostics](https://www.ddcutil.com/config/).
