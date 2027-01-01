# How Bioscope plays a video

## From files to frames

1. `Application.do_open` in [main.py](../bioscope/main.py) picks a window.
   [FileOpener](../bioscope/widgets/file_opener.py) expands folders for desktop
   opens, the folder chooser and drag-and-drop. A direct open from history or the
   video chooser can go straight to `Window.play_files`.
2. Direct opens cancel pending requests. Both paths use
   [QueueControls.replace](../bioscope/widgets/queue_controls.py) to start playback.
   [PlayQueue](../bioscope/play_queue.py) owns order, selection, shuffle and undo.
   QueueControls also expands folders and web playlists.
3. [PlaybackSession](../bioscope/widgets/playback_session.py) saves the outgoing
   position, resets the controls, loads the selected entry and handles mpv
   signals. It owns resume, pause intent, replay and recovery from load failures.
   [PlaybackView](../bioscope/widgets/playback_view.py) updates GTK, so session
   tests can drive player signals without constructing a window.
   The queue selection can change before the player switches files. Use
   `session.entry` for the loaded file and `queue.current` for the selection.
4. [MpvPlayer](../bioscope/play.py) wraps libmpv. [VideoOutput](../bioscope/video_output.py)
   renders into a GTK GL area. [PlaybackState](../bioscope/playback_state.py)
   exposes position, metadata, playback status and audio settings to GTK and
   [MPRIS](../bioscope/mpris.py). Positions and durations are nanoseconds inside
   Bioscope. Convert at the mpv and MPRIS boundaries.

## Async work and shutdown

Keep GTK calls on the main loop. Use [BackgroundTask](../bioscope/util/background.py)
for replaceable work. Four workers serve all windows. Check the cancellation event during long operations.
Starting another job or cancelling suppresses both callbacks, including results
already waiting for GTK. Cancel subprocesses and timers separately.

A new open supersedes a pending scan. Each window processes queue additions in
submission order, including additions made while a folder is opening. A
subtitle-only drop applies immediately to the playing video. Clear, undo and
window teardown discard pending additions.
Before expanding a single video into its folder, check the entry identity and the
queue revision so a late scan cannot undo a user's edits.

When adding a controller, connect it in [Window](../bioscope/widgets/window.py)
and release its sources and signal handlers in `teardown_playback`. Callbacks
from native dialogs can still arrive after the window closes. Check `closed`
and, for per-video actions, the identity of the target video.

## Saved state and diagnostics

Settings live in GSettings. [utils.py](../bioscope/utils.py) serializes JSON
snapshots on one worker and flushes pending writes at shutdown. Playback history
and per-video changes use hashed identifiers. GTK recent documents receive
only local files. When session restore is enabled, `queue.json` contains paths
and plain addresses needed to reopen videos. Keep it out of bug reports.

Session restore and MPRIS metadata omit URLs with user credentials, query
strings, path parameters or fragments. The player still needs the complete
address to stream a video. A private identifier embedded in an ordinary path
cannot be distinguished reliably from a public file name. Earlier installations
may have left URLs in recent documents or a saved session.

Log operations and queue positions without media URLs. [diagnostics.py](../bioscope/diagnostics.py)
also filters addresses from formatted messages and exported diagnostics,
including logs from older builds. Raw log files from older versions may still
contain addresses.

See the [contributor guide](../.github/CONTRIBUTING.md) for build, test and
translation commands. Register new Python modules in
[bioscope/meson.build](../bioscope/meson.build) so installed packages include them.
