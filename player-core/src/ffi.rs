//! Small C ABI used by the Python GTK adapter.

use std::ffi::{c_char, c_void, CStr};
use std::ptr;
use std::time::Duration;

use super::{
    events::{PlayerEvent, SEEK_REQUEST_BASE},
    ChapterInfo, GetProcAddress, OpenGlRenderer, PlayerConfig, PlayerCore,
};

const EVENT_FILE_LOADED: u32 = 1;
const EVENT_POSITION: u32 = 2;
const EVENT_DURATION: u32 = 3;
const EVENT_VIDEO_RECONFIGURED: u32 = 5;
const EVENT_ENDED: u32 = 7;
const EVENT_COMMAND_ERROR: u32 = 8;
const EVENT_SEEK_FAILED: u32 = 9;
const EVENT_CHAPTERS_CHANGED: u32 = 10;
const EVENT_FAILED: u32 = 11;
const EVENT_RESTARTED: u32 = 12;
const EVENT_TITLE: u32 = 13;

/// A fixed-size event record that is easy to consume from ctypes.
#[repr(C)]
#[derive(Clone, Copy, Default)]
pub struct BioscopeEvent {
    /// Event discriminator.
    pub kind: u32,
    /// Seconds for time and duration events, or a seek request number.
    pub value: f64,
    /// Video width for a reconfiguration event.
    pub width: i32,
    /// Video height for a reconfiguration event.
    pub height: i32,
    pub dwidth: i32,
    pub dheight: i32,
    pub rotation: i32,
}

/// Track metadata returned through the C ABI.
#[repr(C)]
pub struct BioscopeTrack {
    /// 1 for audio, 2 for subtitles.
    pub kind: u32,
    /// mpv track id.
    pub id: i64,
    /// Number of audio channels.
    pub channels: i64,
    /// UTF-8 language buffer.
    pub language: [c_char; 128],
    /// UTF-8 title buffer.
    pub title: [c_char; 256],
}

/// Chapter metadata returned through the C ABI.
#[repr(C)]
pub struct BioscopeChapter {
    /// Zero-based chapter index.
    pub id: i64,
    /// Chapter start in seconds.
    pub time: f64,
    /// UTF-8 title buffer.
    pub title: [c_char; 256],
}

impl Default for BioscopeChapter {
    fn default() -> Self {
        Self {
            id: 0,
            time: 0.0,
            title: [0; 256],
        }
    }
}

impl Default for BioscopeTrack {
    fn default() -> Self {
        Self {
            kind: 0,
            id: 0,
            channels: 0,
            language: [0; 128],
            title: [0; 256],
        }
    }
}

struct PlayerHandle {
    renderer: Option<OpenGlRenderer>,
    player: PlayerCore,
    next_seek: i32,
    title: String,
    chapters: Vec<ChapterInfo>,
}

fn c_string(value: *const c_char) -> Option<String> {
    if value.is_null() {
        return None;
    }
    unsafe { CStr::from_ptr(value).to_str().ok().map(str::to_owned) }
}

fn write_string(value: &str, buffer: *mut c_char, capacity: usize) -> usize {
    let bytes = value.as_bytes();
    if !buffer.is_null() && capacity > 0 {
        let length = value.floor_char_boundary(capacity - 1);
        unsafe {
            ptr::copy_nonoverlapping(bytes.as_ptr(), buffer.cast(), length);
            *buffer.add(length) = 0;
        }
    }
    bytes.len()
}

/// Create a player, or with `still_frames` one that only shows frames for the
/// seek bar preview. Returns null when libmpv cannot be initialized.
///
/// # Safety
/// The optional GPU context must be a NUL-terminated string.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_create(
    gpu_context: *const c_char,
    still_frames: bool,
) -> *mut c_void {
    let config = PlayerConfig {
        gpu_context: c_string(gpu_context),
        still_frames,
        ..Default::default()
    };
    let Ok(player) = PlayerCore::new(config) else {
        return ptr::null_mut();
    };
    Box::into_raw(Box::new(PlayerHandle {
        renderer: None,
        player,
        next_seek: SEEK_REQUEST_BASE as i32,
        title: String::new(),
        chapters: Vec::new(),
    }))
    .cast()
}

/// Destroy a player. The caller must destroy the renderer while its GL context
/// is current before calling this function.
///
/// # Safety
/// The handle must be null or exclusively owned and live. Never use it again.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_destroy(handle: *mut c_void) {
    if !handle.is_null() {
        drop(unsafe { Box::from_raw(handle.cast::<PlayerHandle>()) });
    }
}

/// Load a URI asynchronously.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The URI must be NUL-terminated.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_load(handle: *mut c_void, uri: *const c_char) -> i32 {
    let Some(uri) = c_string(uri) else {
        return -1;
    };
    let player = unsafe { &mut *handle.cast::<PlayerHandle>() };
    player.title.clear();
    player.chapters.clear();
    player.player.load(&uri).map_or(-1, |_| 0)
}

/// Set pause state.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_set_paused(handle: *mut c_void, paused: bool) -> i32 {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.set_paused(paused).map_or(-1, |_| 0)
}

/// Set playback speed.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_set_speed(handle: *mut c_void, speed: f64) -> i32 {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.set_speed(speed).map_or(-1, |_| 0)
}

/// Set volume in the range 0.0 to 1.0.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_set_volume(handle: *mut c_void, volume: f64) -> i32 {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.set_volume(volume).map_or(-1, |_| 0)
}

/// Set mute state.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_set_muted(handle: *mut c_void, muted: bool) -> i32 {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.set_muted(muted).map_or(-1, |_| 0)
}

/// Select an audio track by menu index.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_select_audio(handle: *mut c_void, index: usize) -> i32 {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.select_audio(index).map_or(-1, |_| 0)
}

/// Select a subtitle track by menu index. A negative index disables subtitles.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_select_subtitle(handle: *mut c_void, index: i64) -> i32 {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player
        .player
        .select_subtitle((index >= 0).then_some(index as usize))
        .map_or(-1, |_| 0)
}

fn copy_c_string(value: &str, output: &mut [c_char]) {
    write_string(value, output.as_mut_ptr(), output.len());
}

#[test]
fn metadata_ends_on_a_character_boundary() {
    let mut buffer = [1; 4];
    copy_c_string("a猫", &mut buffer);
    assert_eq!(&buffer[..2], &[97, 0]);
    copy_c_string("猫", &mut buffer);
    assert_eq!(buffer[3], 0);
}

/// Return all currently available audio and subtitle tracks.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The output must hold `capacity` writable track records.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_tracks(
    handle: *mut c_void,
    output: *mut BioscopeTrack,
    capacity: usize,
) -> usize {
    if handle.is_null() || output.is_null() || capacity == 0 {
        return 0;
    }
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    let tracks = player.player.tracks();
    let mut written = 0;
    for track in tracks.into_iter().take(capacity) {
        let mut record = BioscopeTrack {
            kind: if track.kind == "audio" { 1 } else { 2 },
            id: track.id,
            channels: track.channels,
            ..Default::default()
        };
        copy_c_string(&track.language, &mut record.language);
        copy_c_string(&track.title, &mut record.title);
        unsafe {
            *output.add(written) = record;
        }
        written += 1;
    }
    written
}

/// Return all chapters advertised by the current file.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The output must hold `capacity` writable chapter records.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_chapters(
    handle: *mut c_void,
    output: *mut BioscopeChapter,
    capacity: usize,
) -> usize {
    if handle.is_null() || output.is_null() || capacity == 0 {
        return 0;
    }
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    let chapters = &player.chapters;
    let count = chapters.len().min(capacity);
    for (index, chapter) in chapters.iter().take(count).enumerate() {
        let record = chapter_record(chapter);
        unsafe {
            *output.add(index) = record;
        }
    }
    count
}

fn chapter_record(chapter: &ChapterInfo) -> BioscopeChapter {
    let mut record = BioscopeChapter {
        id: chapter.id,
        time: chapter.time.as_secs_f64(),
        ..Default::default()
    };
    copy_c_string(&chapter.title, &mut record.title);
    record
}

/// Seek to a nanosecond position. `accurate` selects exact or keyframe mode.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_seek(
    handle: *mut c_void,
    nanoseconds: i64,
    accurate: bool,
) -> i32 {
    let player = unsafe { &mut *handle.cast::<PlayerHandle>() };
    let mode = if accurate {
        super::SeekMode::Accurate
    } else {
        super::SeekMode::Preview
    };
    let request_id = player.next_seek;
    player.next_seek = request_id
        .checked_add(1)
        .unwrap_or(SEEK_REQUEST_BASE as i32);
    match player.player.seek(
        Duration::from_nanos(nanoseconds.max(0) as u64),
        mode,
        request_id as u64,
    ) {
        Ok(()) => request_id,
        Err(_) => -1,
    }
}

/// Borrow the descriptor for queued player events.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_event_fd(handle: *mut c_void) -> i32 {
    unsafe { &*handle.cast::<PlayerHandle>() }
        .player
        .events
        .signal()
        .fd()
}

/// Borrow the descriptor for render updates.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_frame_fd(handle: *mut c_void) -> i32 {
    unsafe { &*handle.cast::<PlayerHandle>() }.player.frame.fd()
}

/// Acknowledge render updates before scheduling the draw.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_lower_frame(handle: *mut c_void) {
    unsafe { &*handle.cast::<PlayerHandle>() }
        .player
        .frame
        .lower();
}

/// Drain queued events into a caller-owned array.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The output must hold `capacity` writable event records.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_poll(
    handle: *mut c_void,
    output: *mut BioscopeEvent,
    capacity: usize,
) -> usize {
    if handle.is_null() || output.is_null() || capacity == 0 {
        return 0;
    }
    let player = unsafe { &mut *handle.cast::<PlayerHandle>() };
    let mut offset = 0;
    player.player.events.poll(capacity, |event| {
        let mut record = BioscopeEvent::default();
        record.kind = match event {
            PlayerEvent::FileLoaded => EVENT_FILE_LOADED,
            PlayerEvent::Position(value) => {
                record.value = value.as_secs_f64();
                EVENT_POSITION
            }
            PlayerEvent::Duration(value) => {
                record.value = value.as_secs_f64();
                EVENT_DURATION
            }
            PlayerEvent::VideoSize(size) => {
                record.width = size.width;
                record.height = size.height;
                record.dwidth = size.dwidth;
                record.dheight = size.dheight;
                record.rotation = size.rotation;
                EVENT_VIDEO_RECONFIGURED
            }
            PlayerEvent::Restarted(id) => {
                record.value = id.unwrap_or_default() as f64;
                EVENT_RESTARTED
            }
            PlayerEvent::SeekFailed(id) => {
                record.value = id as f64;
                EVENT_SEEK_FAILED
            }
            PlayerEvent::Chapters(chapters) => {
                player.chapters = chapters;
                EVENT_CHAPTERS_CHANGED
            }
            PlayerEvent::Title(title) => {
                player.title = title;
                EVENT_TITLE
            }
            PlayerEvent::Ended => EVENT_ENDED,
            PlayerEvent::LoadFailed => EVENT_FAILED,
            PlayerEvent::CommandFailed => EVENT_COMMAND_ERROR,
        };
        unsafe { *output.add(offset) = record };
        offset += 1;
    })
}

/// Copy the current media title into a caller-owned buffer.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The buffer must hold `capacity` writable bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_title(
    handle: *mut c_void,
    buffer: *mut c_char,
    capacity: usize,
) -> usize {
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    write_string(&player.title, buffer, capacity)
}

/// Set an mpv property from its string form.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// Both strings must be NUL-terminated.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_set_option(
    handle: *mut c_void,
    name: *const c_char,
    value: *const c_char,
) -> i32 {
    let (Some(name), Some(value)) = (c_string(name), c_string(value)) else {
        return -1;
    };
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.set_option(&name, &value).map_or(-1, |_| 0)
}

/// Set an mpv property from its string form without waiting for mpv.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// Both strings must be NUL-terminated.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_set_option_later(
    handle: *mut c_void,
    name: *const c_char,
    value: *const c_char,
) -> i32 {
    let (Some(name), Some(value)) = (c_string(name), c_string(value)) else {
        return -1;
    };
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player
        .player
        .set_option_later(&name, &value)
        .map_or(-1, |_| 0)
}

/// Copy an mpv property into a caller-owned buffer. Returns its length in
/// bytes, or -1 when the property is unavailable.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The name must be NUL-terminated and the buffer writable for `capacity` bytes.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_option(
    handle: *mut c_void,
    name: *const c_char,
    buffer: *mut c_char,
    capacity: usize,
) -> i64 {
    let Some(name) = c_string(name) else {
        return -1;
    };
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    match player.player.option(&name) {
        Some(value) => write_string(&value, buffer, capacity) as i64,
        None => -1,
    }
}

/// Run an mpv command given as an array of `count` strings.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The array must contain `count` pointers to NUL-terminated strings.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_command(
    handle: *mut c_void,
    args: *const *const c_char,
    count: usize,
) -> i32 {
    if args.is_null() || count == 0 {
        return -1;
    }
    let args = unsafe { std::slice::from_raw_parts(args, count) };
    let Some(args) = args
        .iter()
        .map(|arg| c_string(*arg))
        .collect::<Option<Vec<_>>>()
    else {
        return -1;
    };
    let player = unsafe { &*handle.cast::<PlayerHandle>() };
    player.player.command(&args).map_or(-1, |_| 0)
}

/// Create the OpenGL render context. The callback must resolve GL symbols
/// using the current GTK context.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The GL context must be current. The resolver and native display must outlive the renderer.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_create_renderer(
    handle: *mut c_void,
    get_proc_address: Option<GetProcAddress>,
    display_type: i32,
    display: *mut c_void,
) -> i32 {
    let Some(get_proc_address) = get_proc_address else {
        return -1;
    };
    let player = unsafe { &mut *handle.cast::<PlayerHandle>() };
    if player.renderer.is_some() {
        return 0;
    }
    let renderer =
        unsafe { OpenGlRenderer::new(&player.player, get_proc_address, display_type, display) };
    match renderer {
        Ok(renderer) => {
            player.renderer = Some(renderer);
            0
        }
        Err(_) => -1,
    }
}

/// Render into the currently bound framebuffer.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The original GL context must be current with a framebuffer bound.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_render(
    handle: *mut c_void,
    width: i32,
    height: i32,
) -> i32 {
    let player = unsafe { &mut *handle.cast::<PlayerHandle>() };
    let Some(renderer) = player.renderer.as_mut() else {
        return -1;
    };
    renderer.render(width, height).map_or(-1, |_| 0)
}

/// Destroy only the OpenGL context while its GTK context is current.
///
/// # Safety
/// The caller must have exclusive access to a live player handle.
/// The original GL context must be current.
#[unsafe(no_mangle)]
pub unsafe extern "C" fn bioscope_player_destroy_renderer(handle: *mut c_void) {
    let player = unsafe { &mut *handle.cast::<PlayerHandle>() };
    player.renderer = None;
}
