#!/bin/bash
# Run in a fresh Arch container with the Bioscope package installed.
set -euo pipefail
out=$PWD
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cd "$work"

rev=754773023517207b7bce4113b3d34f0f3c85ec26
curl -fsSL "https://raw.githubusercontent.com/pkgforge-dev/Anylinux-AppImages/$rev/useful-tools/quick-sharun.sh" -o quick-sharun
curl -fsSL https://github.com/AppImage/appimagetool/releases/download/1.9.1/appimagetool-x86_64.AppImage -o appimagetool
sha256sum -c <<'HASHES'
8c546551b90a8576031143c4ce3f63227c7f082745090e063b6feb55721cf5f1  quick-sharun
ed4ce84f0d9caff66f50bcca6ff6f35aae54ce8135408b3fa33abfc3cb384eb0  appimagetool
HASHES

id=io.github.dlc4sacchi.Bioscope
export MAIN_BIN=bioscope STRACE_MODE=0 DEPLOY_PYTHON=1 USE_HOST_DRIVERS=1
export DESKTOP=/usr/share/applications/$id.desktop
export ICON=/usr/share/icons/hicolor/scalable/apps/$id.svg
bash quick-sharun /usr/bin/{bioscope,ffmpeg,ffprobe,yt-dlp} \
    /usr/lib/{libmpv,libadwaita-1,libgtk-4,libGL,libEGL}.so \
    /usr/lib/python*/{site-packages/gi/*.so,lib-dynload/{_ssl,_hashlib}*.so}

# Resolve data and imports from the bundled interpreter, wherever it was mounted.
sed -i -e 's|"/usr/share/|sys.prefix + "/share/|g' -e '/^sys.path.insert/d' AppDir/bin/bioscope
sed -i 's/^DBusActivatable=true/DBusActivatable=false/' AppDir/*.desktop
# Arch container images omit translations when installing packages.
bsdtar -xf "$out"/bioscope-*.pkg.tar.zst --strip-components 1 -C AppDir usr/share/locale
# Never let the generated compatibility hook delete an unrelated file in /tmp.
sed -i 's/if rm -f "\$_symlink_dst"; then/if [ -L "$_symlink_dst" ] || [ ! -e "$_symlink_dst" ]; then/; s/ln -sf /ln -sfnT /' AppDir/bin/01-path-mapping-hardcoded.hook

chmod +x appimagetool
ARCH=x86_64 ./appimagetool --appimage-extract-and-run --mksquashfs-opt=-processors \
    --mksquashfs-opt=2 AppDir "$out/Bioscope-x86_64.AppImage"
