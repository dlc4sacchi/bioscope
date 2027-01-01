subdir('resources')

configure_file(
    input: 'bioscope.in',
    output: bin_name,
    configuration: conf,
    install: true,
    install_dir: get_option('bindir'),
    install_mode: 'rwxr-xr-x',
)

bioscope_widgets_sources = [
    'widgets/__init__.py',
    'widgets/chapters.py',
    'widgets/dialogs.py',
    'widgets/drag_overlay.py',
    'widgets/file_opener.py',
    'widgets/media_details.py',
    'widgets/options.py',
    'widgets/osd.py',
    'widgets/overlays.py',
    'widgets/pip.py',
    'widgets/playback_controls.py',
    'widgets/playback_session.py',
    'widgets/playback_view.py',
    'widgets/player_settings.py',
    'widgets/preference_rows.py',
    'widgets/preferences.py',
    'widgets/queue_controls.py',
    'widgets/queue_panel.py',
    'widgets/recent_videos.py',
    'widgets/resume_prompt.py',
    'widgets/scroll.py',
    'widgets/seek_controls.py',
    'widgets/seek_preview.py',
    'widgets/sound_options.py',
    'widgets/subtitle_preferences.py',
    'widgets/subtitle_preview.py',
    'widgets/thumbnail.py',
    'widgets/track_labels.py',
    'widgets/tracks.py',
    'widgets/video_changes.py',
    'widgets/window.py',
    'widgets/window_actions.py',
    'widgets/window_shape.py',
]

bioscope_util_sources = [
    'util/__init__.py',
    'util/background.py',
    'util/connection.py',
    'util/weak.py',
    'util/source.py',
    'util/signals.py',
]

bioscope_sources = [
    configure_file(
        input: '__init__.py.in',
        output: '__init__.py',
        configuration: conf,
    ),
    'diagnostics.py',
    'external_brightness.py',
    'install.py',
    'languages.py',
    'main.py',
    'media_probe.py',
    'mpv_config.py',
    'mpris.py',
    'play.py',
    'play_queue.py',
    'playback_state.py',
    'screen_brightness.py',
    'titles.py',
    'utils.py',
    'video_output.py',
    'web_playlist.py',
]

py_installation.install_sources(
    bioscope_widgets_sources,
    subdir: 'bioscope/widgets',
)
py_installation.install_sources(
    bioscope_util_sources,
    subdir: 'bioscope/util',
)
py_installation.install_sources(bioscope_sources, subdir: 'bioscope')
