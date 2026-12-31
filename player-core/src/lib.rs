//! Bioscope's typed libmpv playback core.
//!
//! This crate deliberately contains no GTK code. The GTK adapter owns the
//! render surface and forwards user commands to [`PlayerCore`]. Keeping the
//! player state independent makes seeking and event handling testable without
//! a window system.

use rsmpv::{Mpv, Result as MpvResult};
use std::ffi::{c_char, c_void};
use std::ptr::NonNull;
use std::sync::Arc;
use std::time::Duration;

mod events;
pub mod ffi;
mod signal;
use events::Events;
use signal::Signal;

const LOAD_REQUEST: u64 = 1;
const PAUSE_REQUEST: u64 = 2;
const VOLUME_REQUEST: u64 = 3;
const OPTION_REQUEST: u64 = 4;

/// Quality doesn't matter at the size of a preview, the time to a frame does.
const STILL_FRAME_OPTIONS: &[(&str, &str)] = &[
    ("pause", "yes"),
    ("aid", "no"),
    ("sid", "no"),
    ("ao", "null"),
    ("ytdl", "no"),
    ("scale", "bilinear"),
    ("cscale", "bilinear"),
    ("dscale", "bilinear"),
    ("sws-scaler", "fast-bilinear"),
    ("panscan", "1"),
    ("hr-seek", "no"),
    ("vd-lavc-threads", "2"),
    ("vd-lavc-fast", "yes"),
    ("vd-lavc-skiploopfilter", "all"),
    ("vd-lavc-software-fallback", "1"),
    ("demuxer-readahead-secs", "0"),
    ("demuxer-max-bytes", "128KiB"),
    ("dither", "no"),
    ("linear-downscaling", "no"),
    ("sigmoid-upscaling", "no"),
    ("hdr-compute-peak", "no"),
];

/// How a seek should trade precision for responsiveness.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SeekMode {
    /// Seek to a nearby keyframe. This is used while the user is dragging.
    Preview,
    /// Decode from the nearest keyframe to the exact requested timestamp.
    Accurate,
}

impl SeekMode {
    fn mpv_name(self) -> &'static str {
        match self {
            Self::Preview => "absolute+keyframes",
            Self::Accurate => "absolute+exact",
        }
    }
}

/// A chapter advertised by the current media file.
#[derive(Debug, Clone, PartialEq)]
pub struct ChapterInfo {
    /// The zero-based chapter index used by libmpv.
    pub id: i64,
    /// Start position of the chapter.
    pub time: Duration,
    /// Display title, or an empty string when the file has no title.
    pub title: String,
}

/// Configuration for [`PlayerCore`].
#[derive(Debug, Clone)]
pub struct PlayerConfig {
    /// Hardware decoder selection. `auto-safe` is portable across AMD, Intel,
    /// and NVIDIA systems while preserving a software fallback.
    pub hwdec: String,
    /// GPU context selected by the platform adapter, usually `wayland` or
    /// `x11egl`.
    pub gpu_context: Option<String>,
    /// Only show still frames, as fast and light as possible.
    pub still_frames: bool,
}

impl Default for PlayerConfig {
    fn default() -> Self {
        Self {
            hwdec: "auto-safe".to_owned(),
            gpu_context: None,
            still_frames: false,
        }
    }
}

/// The thread-safe libmpv player core.
pub struct PlayerCore {
    events: Events,
    frame: Arc<Signal>,
    mpv: Arc<Mpv>,
}

/// A selectable media track.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct TrackInfo {
    /// mpv track id.
    pub id: i64,
    /// `audio` or `sub`.
    pub kind: String,
    /// Language tag, if present.
    pub language: String,
    /// Display title, if present.
    pub title: String,
    /// Audio channel count.
    pub channels: i64,
}

impl PlayerCore {
    /// Create an initialized libmpv instance with embedding-safe defaults.
    pub fn new(config: PlayerConfig) -> MpvResult<Self> {
        let mut builder = Mpv::builder()?
            .set_property("vo", "libmpv")?
            .set_property("load-scripts", false)?
            .set_property("network-timeout", 20.0_f64)?
            .set_property("load-console", false)?
            .set_property("load-stats-overlay", false)?
            .set_property("load-auto-profiles", "no")?
            // Scripts for mpv's own window, each with a thread and a Lua state
            .set_property("load-select", false)?
            .set_property("load-positioning", false)?
            .set_property("load-commands", false)?
            .set_property("load-context-menu", false)?
            .set_property("input-builtin-bindings", false)?
            .set_property("msg-level", "all=error")?
            .set_property("video-timing-offset", 0_i64)?
            // Keep the last frame at the end, so that a video can be replayed
            .set_property("keep-open", true)?
            // The system remembers volume and mute by name. As "mpv" they would
            // be shared with every other app that plays through libmpv.
            .set_property("audio-client-name", "Bioscope")?
            .set_property("title", "${media-title}")?
            // Without a sound device the audio track would be turned off for good
            .set_property("audio-fallback-to-null", true)?
            .set_property("hwdec", config.hwdec.as_str())?;

        if let Some(context) = config.gpu_context {
            builder = builder.set_property("gpu-context", context)?;
        }

        if config.still_frames {
            for (name, value) in STILL_FRAME_OPTIONS {
                builder = builder.set_property(name, *value)?;
            }
        } else {
            builder = builder
                .set_property("vd-lavc-threads", 8_i64)?
                .set_property("demuxer-max-bytes", "64MiB")?
                .set_property("demuxer-max-back-bytes", "32MiB")?
                .set_property("sub-auto", "fuzzy")?
                .set_property("audio-file-auto", "fuzzy")?
                .set_property("sub-file-paths", "sub:subs:subtitles:Subs:Subtitles")?;
        }
        let mpv = Arc::new(builder.build()?);
        let events = Events::new(Arc::clone(&mpv), config.still_frames)?;
        let frame = Arc::new(Signal::new().map_err(|_| rsmpv::Error::CreateFailed)?);
        Ok(Self { mpv, events, frame })
    }

    /// Load a URI without blocking the GTK main loop.
    pub fn load(&self, uri: &str) -> MpvResult<()> {
        self.events.load(uri)
    }

    /// Set playback state, without waiting for a seek that is still running.
    pub fn set_paused(&self, paused: bool) -> MpvResult<()> {
        self.mpv.set_property_async(PAUSE_REQUEST, "pause", paused)
    }

    /// Set playback speed.
    pub fn set_speed(&self, speed: f64) -> MpvResult<()> {
        self.mpv.set_property("speed", speed)
    }

    /// Set volume in the range 0.0 to 1.0.
    pub fn set_volume(&self, volume: f64) -> MpvResult<()> {
        if !volume.is_finite() {
            return Err(rsmpv::Error::InvalidParameter);
        }
        self.mpv
            .set_property_async(VOLUME_REQUEST, "volume", volume.clamp(0.0, 1.0) * 100.0)
    }

    /// Set mute state.
    pub fn set_muted(&self, muted: bool) -> MpvResult<()> {
        self.mpv.set_property("mute", muted)
    }

    /// Send a non-blocking seek command.
    pub fn seek(&self, position: Duration, mode: SeekMode, request_id: u64) -> MpvResult<()> {
        let seconds = position.as_secs_f64();
        self.mpv.command_async(
            request_id,
            &["seek", &format!("{seconds:.6}"), mode.mpv_name()],
        )
    }

    /// Return the audio and subtitle tracks advertised by mpv.
    pub fn tracks(&self) -> Vec<TrackInfo> {
        let Ok(rsmpv::Node::Array(entries)) = self.mpv.get_property::<rsmpv::Node>("track-list")
        else {
            return Vec::new();
        };
        entries
            .into_iter()
            .filter_map(|entry| {
                let rsmpv::Node::Map(fields) = entry else {
                    return None;
                };
                let get = |name: &str| {
                    fields
                        .iter()
                        .find(|(key, _)| key == name)
                        .map(|(_, value)| value)
                };
                let kind = match get("type") {
                    Some(rsmpv::Node::String(value)) if value == "audio" || value == "sub" => {
                        value.clone()
                    }
                    _ => return None,
                };
                let id = match get("id") {
                    Some(rsmpv::Node::Int64(value)) => *value,
                    _ => return None,
                };
                let language = match get("lang") {
                    Some(rsmpv::Node::String(value)) => value.clone(),
                    _ => String::new(),
                };
                let title = match get("title") {
                    Some(rsmpv::Node::String(value)) => value.clone(),
                    _ => String::new(),
                };
                let channels = match get("audio-channels") {
                    Some(rsmpv::Node::Int64(value)) => *value,
                    _ => 0,
                };
                Some(TrackInfo {
                    id,
                    kind,
                    language,
                    title,
                    channels,
                })
            })
            .collect()
    }

    /// Select an audio track by its zero-based menu index.
    pub fn select_audio(&self, index: usize) -> MpvResult<()> {
        let id = self
            .tracks()
            .into_iter()
            .filter(|track| track.kind == "audio")
            .nth(index)
            .map(|track| track.id)
            .unwrap_or(0);
        self.mpv.set_property("aid", id)
    }

    /// Select a subtitle track by its zero-based menu index, or disable it.
    pub fn select_subtitle(&self, index: Option<usize>) -> MpvResult<()> {
        let id = index
            .and_then(|index| {
                self.tracks()
                    .into_iter()
                    .filter(|track| track.kind == "sub")
                    .nth(index)
                    .map(|track| track.id)
            })
            .unwrap_or(0);
        self.mpv.set_property("sid", id)
    }

    /// Set any mpv property from its string form.
    pub fn set_option(&self, name: &str, value: &str) -> MpvResult<()> {
        self.mpv.set_property(name, value)
    }

    /// Set any mpv property without waiting. mpv can be busy for a while when a file opens.
    pub fn set_option_later(&self, name: &str, value: &str) -> MpvResult<()> {
        self.mpv.set_property_async(OPTION_REQUEST, name, value)
    }

    /// Read any mpv property in its string form.
    pub fn option(&self, name: &str) -> Option<String> {
        self.mpv.get_property::<String>(name).ok()
    }

    /// Run an mpv command and wait for its result.
    pub fn command(&self, args: &[String]) -> MpvResult<()> {
        self.mpv.command(args)
    }
}

fn chapters(entries: Vec<rsmpv::Node>) -> Vec<ChapterInfo> {
    entries
        .into_iter()
        .enumerate()
        .filter_map(|(index, entry)| {
            let rsmpv::Node::Map(fields) = entry else {
                return None;
            };
            let get = |name: &str| {
                fields
                    .iter()
                    .find(|(key, _)| key == name)
                    .map(|(_, value)| value)
            };
            let seconds = match get("time") {
                Some(rsmpv::Node::Double(value)) if value.is_finite() && *value >= 0.0 => *value,
                Some(rsmpv::Node::Int64(value)) if *value >= 0 => *value as f64,
                _ => return None,
            };
            let title = match get("title") {
                Some(rsmpv::Node::String(value)) => value.clone(),
                _ => String::new(),
            };
            Some(ChapterInfo {
                id: index as i64,
                time: events::seconds(seconds)?,
                title,
            })
        })
        .collect()
}

type GetProcAddress = unsafe extern "C" fn(*const c_char) -> *mut c_void;
type GetInteger = unsafe extern "C" fn(u32, *mut i32);

unsafe extern "C" fn resolve_proc(context: *mut c_void, name: *const c_char) -> *mut c_void {
    unsafe { (*context.cast::<GetProcAddress>())(name) }
}

unsafe extern "C" fn frame_ready(context: *mut c_void) {
    unsafe { &*context.cast::<Signal>() }.raise();
}

/// OpenGL renderer owned by the player adapter.
pub struct OpenGlRenderer {
    context: NonNull<rsmpv::sys::mpv_render_context>,
    _resolver: Box<GetProcAddress>,
    get_integer: GetInteger,
    _frame: Arc<Signal>,
}

impl OpenGlRenderer {
    /// Create an OpenGL render context for `player`.
    ///
    /// # Safety
    /// The caller must keep the intended GL context current for this call and
    /// every later method call and drop of the returned renderer.
    pub unsafe fn new(
        player: &PlayerCore,
        get_proc_address: GetProcAddress,
        display_type: i32,
        display: *mut c_void,
    ) -> MpvResult<Self> {
        let mut resolver = Box::new(get_proc_address);
        let get_integer = unsafe { get_proc_address(c"glGetIntegerv".as_ptr()) };
        if get_integer.is_null() {
            return Err(rsmpv::Error::CreateFailed);
        }
        let get_integer = unsafe { std::mem::transmute::<*mut c_void, GetInteger>(get_integer) };
        let mut init = rsmpv::sys::mpv_opengl_init_params {
            get_proc_address: Some(resolve_proc),
            get_proc_address_ctx: (&mut *resolver) as *mut GetProcAddress as *mut c_void,
        };
        let display_param = rsmpv::sys::mpv_render_param {
            type_: display_type,
            data: display,
        };
        let mut params = [
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_API_TYPE,
                data: rsmpv::sys::MPV_RENDER_API_TYPE_OPENGL.as_ptr() as *mut c_void,
            },
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_OPENGL_INIT_PARAMS,
                data: &mut init as *mut _ as *mut c_void,
            },
            display_param,
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_INVALID,
                data: std::ptr::null_mut(),
            },
        ];
        let mut raw = std::ptr::null_mut();
        let result = unsafe {
            rsmpv::sys::mpv_render_context_create(
                &mut raw,
                player.mpv.as_raw(),
                params.as_mut_ptr(),
            )
        };
        if result < 0 {
            return Err(rsmpv::Error::from_raw(result));
        }
        let Some(context) = NonNull::new(raw) else {
            return Err(rsmpv::Error::CreateFailed);
        };
        let frame = Arc::clone(&player.frame);
        unsafe {
            rsmpv::sys::mpv_render_context_set_update_callback(
                context.as_ptr(),
                Some(frame_ready),
                Arc::as_ptr(&frame).cast_mut().cast(),
            );
        }
        Ok(Self {
            context,
            _resolver: resolver,
            get_integer,
            _frame: frame,
        })
    }

    /// GTK can bind a different framebuffer on every render.
    pub fn render(&mut self, width: i32, height: i32) -> MpvResult<()> {
        const GL_FRAMEBUFFER_BINDING: u32 = 0x8CA6;
        let mut fbo = 0;
        unsafe {
            rsmpv::sys::mpv_render_context_update(self.context.as_ptr());
            (self.get_integer)(GL_FRAMEBUFFER_BINDING, &mut fbo);
        }
        let mut raw_fbo = rsmpv::sys::mpv_opengl_fbo {
            fbo,
            w: width,
            h: height,
            internal_format: 0,
        };
        let mut flip = 1_i32;
        let mut block = 0_i32;
        let mut params = [
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_OPENGL_FBO,
                data: &mut raw_fbo as *mut _ as *mut c_void,
            },
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_BLOCK_FOR_TARGET_TIME,
                data: &mut block as *mut _ as *mut c_void,
            },
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_FLIP_Y,
                data: &mut flip as *mut _ as *mut c_void,
            },
            rsmpv::sys::mpv_render_param {
                type_: rsmpv::sys::MPV_RENDER_PARAM_INVALID,
                data: std::ptr::null_mut(),
            },
        ];
        let result = unsafe {
            rsmpv::sys::mpv_render_context_render(self.context.as_ptr(), params.as_mut_ptr())
        };
        if result < 0 {
            Err(rsmpv::Error::from_raw(result))
        } else {
            Ok(())
        }
    }
}

impl Drop for OpenGlRenderer {
    fn drop(&mut self) {
        unsafe {
            rsmpv::sys::mpv_render_context_set_update_callback(
                self.context.as_ptr(),
                None,
                std::ptr::null_mut(),
            );
            rsmpv::sys::mpv_render_context_free(self.context.as_ptr())
        };
    }
}
