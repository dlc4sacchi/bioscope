# Source tests use a stub package. The installed GTK test runs after packaging.
test_env = environment()
test_env.set('PYTHONDONTWRITEBYTECODE', '1')
test_env.set('GSETTINGS_BACKEND', 'memory')

foreach name : [
    'test_diagnostics',
    'test_external_brightness',
    'test_install',
    'test_media_probe',
    'test_mpris',
    'test_play_queue',
    'test_playback_session',
    'test_queue_controls',
    'test_player',
    'test_scroll',
    'test_seek_controls',
    'test_state',
    'test_subtitle_settings',
    'test_titles',
    'test_window_shape',
]
    test(
        name,
        py_installation,
        args: [files('run.py'), meson.project_source_root(), name],
        env: test_env,
    )
endforeach
