# The package needs its configured __init__.py, so test the files next to each other
test_env = environment()
test_env.set('PYTHONDONTWRITEBYTECODE', '1')
test_env.set('GSETTINGS_BACKEND', 'memory')
test_env.set('BIOSCOPE_PLAYER_CORE', rust_player_core.full_path())

foreach name : [
    'test_media_probe',
    'test_mpris',
    'test_play_queue',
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
        depends: rust_player_core,
        env: test_env,
    )
endforeach
