Name:           bioscope
Version:        0.1.0
Release:        1%{?dist}
Summary:        Video player for GNOME
License:        GPL-3.0-or-later AND LGPL-2.1-or-later
URL:            https://github.com/dlc4sacchi/bioscope
Source0:        %{name}-%{version}.tar.gz
Source1:        https://files.pythonhosted.org/packages/22/f3/4c632eaacebfc62ab9414586137aecf6c0ea2a1e99708cf5a4c0dec13ae0/python_mpv-1.0.8-py3-none-any.whl
BuildArch:      noarch
BuildRequires:  meson >= 1.8, gettext, blueprint-compiler >= 0.17, unzip
BuildRequires:  python3-devel, python3-gobject, gtk4-devel, libadwaita-devel, mpv-devel
BuildRequires:  desktop-file-utils, appstream, dbus-daemon, ffmpeg-free
Requires:       python3 >= 3.13, python3-gobject, gobject-introspection, gtk4 >= 4.18, libadwaita >= 1.8
Requires:       mpv-libs >= 0.41, libglvnd-glx, libglvnd-egl, libglvnd-gles
Requires:       /usr/bin/ffmpeg, /usr/bin/ffprobe, yt-dlp
Provides:       bundled(python3dist(python-mpv)) = 1.0.8

%description
Play local videos and streams with seek previews, subtitles and picture-in-picture.

%prep
%autosetup
# Fedora has libmpv but no python-mpv. Keep its module private to Bioscope.
unzip -j %{SOURCE1} mpv.py '*/licenses/LICENSE.LGPL'

%build
export PYTHONPATH=$PWD
%meson -Dprofile=release -Dpython.purelibdir=%{_datadir}/bioscope
%meson_build -j2

%install
%meson_install
install -m644 mpv.py %{buildroot}%{_datadir}/bioscope/
%find_lang bioscope

%check
export PYTHONPATH=$PWD
%meson_test

%files -f bioscope.lang
%license COPYING LICENSE.LGPL
%{_bindir}/bioscope
%{_datadir}/bioscope/
%{_datadir}/applications/*.desktop
%{_datadir}/dbus-1/services/*.service
%{_datadir}/glib-2.0/schemas/*.gschema.xml
%{_datadir}/icons/hicolor/*/apps/*.svg
%{_datadir}/metainfo/*.metainfo.xml
