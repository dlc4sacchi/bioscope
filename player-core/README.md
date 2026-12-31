# Bioscope player core

The core owns libmpv and consumes its events on a worker thread. The GTK adapter
watches two borrowed descriptors. Polling takes at most the supplied capacity.
The event descriptor stays readable while events remain. Acknowledge the frame
descriptor before queueing a render. Remove both watches before destroying the
player, and destroy the renderer with its GL context current.

Seek returns a request number. A matching playback restart means the frame is
ready. A failed request has its own event. Replacing a file discards pending
events from the previous file.

Run `cargo test` with ffmpeg available. Integration tests use null outputs.
