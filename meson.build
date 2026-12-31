project(
    'bioscope',
    version: '52.alpha',
    meson_version: '>= 1.8.0',
    default_options: [
        'warning_level=2',
        'werror=false',
    ],
)

dependency('gtk4', version: '>= 4.18.0')
dependency('libadwaita-1', version: '>= 1.8.alpha')
dependency('blueprint-compiler', version: '>= 0.17')
dependency('mpv', version: '>= 2.5.0')

cargo = find_program('cargo')
rust_player_core = custom_target(
    'bioscope-player-core',
    output: 'libbioscope_player_core.so',
    command: [
        find_program('sh'), '-c',
        '"$1" build --locked --manifest-path "$2/Cargo.toml" --release --target-dir "$3" && cp "$3/release/libbioscope_player_core.so" "$4"',
        'sh', cargo.full_path(), meson.project_source_root(), meson.current_build_dir() / 'cargo', '@OUTPUT@',
    ],
    depend_files: files(
        'Cargo.toml',
        'Cargo.lock',
        'player-core/Cargo.toml',
        'player-core/src/events.rs',
        'player-core/src/ffi.rs',
        'player-core/src/lib.rs',
        'player-core/src/signal.rs',
    ),
    build_by_default: true,
    install: true,
    install_dir: get_option('libdir'),
)

i18n = import('i18n')
gnome = import('gnome')
python = import('python')

python_exec_option = get_option('python_exec')
if python_exec_option == ''
    py_installation = python.find_installation()
else
    py_installation = python.find_installation(python_exec_option)
endif

pkgdatadir = get_option('prefix') / get_option('datadir') / meson.project_name()

profile = get_option('profile')
if profile == 'development'
    app_id = 'io.github.dlc4sacchi.Bioscope.Devel'
    prefix = '/io/github/dlc4sacchi/Bioscope/Devel'
elif profile == 'release'
    app_id = 'io.github.dlc4sacchi.Bioscope'
    prefix = '/io/github/dlc4sacchi/Bioscope'
endif

bin_name = 'bioscope'

conf = configuration_data()
python_exec = get_option('python_exec')
if python_exec == ''
    conf.set('PYTHON', py_installation.full_path())
else
    conf.set('PYTHON', python_exec)
endif
conf.set('VERSION', meson.project_version())
conf.set('APP_ID', app_id)
conf.set('BIN_NAME', bin_name)
conf.set('PREFIX', prefix)
conf.set('PROFILE', profile)
conf.set('localedir', get_option('prefix') / get_option('localedir'))
conf.set('pkgdatadir', pkgdatadir)
conf.set('pythondir', py_installation.get_install_dir())
conf.set('player_core', get_option('prefix') / get_option('libdir') / 'libbioscope_player_core.so')
conf.set('exe_path', get_option('prefix') / get_option('bindir') / bin_name)

snapshot_release = ''
if profile == 'development'
  snapshot_release = '<release version="@0@" type="snapshot" />'.format(
    meson.project_version(),
  )
endif
conf.set('snapshot_release', snapshot_release)

subdir('data')
subdir('bioscope')
subdir('po')
subdir('tests')

gnome.post_install(
    glib_compile_schemas: true,
    gtk_update_icon_cache: true,
    update_desktop_database: true,
)
