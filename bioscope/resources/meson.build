subdir('ui')

gnome.compile_resources(
    'bioscope',
    configure_file(
        input: 'bioscope.gresource.xml.in',
        output: 'bioscope.gresource.xml',
        configuration: conf,
    ),
    source_dir: [
        meson.current_source_dir(),
        meson.current_source_dir() / 'icon',
        # the compiled ui/*.ui files
        meson.current_build_dir(),
    ],
    gresource_bundle: true,
    install: true,
    install_dir: pkgdatadir,
    dependencies: [blueprints, appstream_file],
)
