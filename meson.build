project(
    'bioscope',
    version: '0.1.0',
    meson_version: '>= 1.8.0',
    default_options: [
        'warning_level=2',
        'werror=false',
    ],
)

dependency('gtk4', version: '>= 4.18.0')
dependency('libadwaita-1', version: '>= 1.8.0')
dependency('blueprint-compiler', version: '>= 0.17')
dependency('mpv', version: '>= 2.5.0')

i18n = import('i18n')
gnome = import('gnome')
python = import('python')

python_exec_option = get_option('python_exec')
if python_exec_option == ''
    py_installation = python.find_installation(modules: ['mpv'])
else
    py_installation = python.find_installation(python_exec_option, modules: ['mpv'])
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
