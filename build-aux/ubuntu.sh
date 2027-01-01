#!/bin/sh
# Run in Ubuntu 26.04 from the source root.
set -eu
build=$(mktemp -d)
trap 'rm -rf "$build"' EXIT
meson setup "$build" --prefix=/usr -Dprofile=release -Dbuildtype=release -Dpython.bytecompile=-1
meson compile -C "$build" -j2
meson test -C "$build" --print-errorlogs
root="$build/pkg"
meson install -C "$build" --destdir "$root"
version=$(meson introspect "$build" --projectinfo | python3 -c 'import json,sys; print(json.load(sys.stdin)["version"])')
mkdir -p "$root/DEBIAN" "$root/usr/share/doc/bioscope" artifacts
cp COPYING "$root/usr/share/doc/bioscope/copyright"
cat > "$root/DEBIAN/control" <<CONTROL
Package: bioscope
Version: $version-1
Architecture: all
Maintainer: Bioscope contributors <dlc4sacchi@users.noreply.github.com>
Homepage: https://github.com/dlc4sacchi/bioscope
Depends: python3 (>= 3.13), python3-gi, gir1.2-gtk-4.0 (>= 4.18), gir1.2-adw-1 (>= 1.8), python3-mpv (>= 1.0.8), libmpv2 (>= 0.41), libegl1, libgl1, ffmpeg, yt-dlp
Description: Video player for GNOME
 Play local videos and streams with seek previews, subtitles and picture-in-picture.
CONTROL
dpkg-deb --root-owner-group --build "$root" artifacts/
