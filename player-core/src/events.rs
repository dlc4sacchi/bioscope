//! Turns the many events of mpv into the few that matter, on a thread of its own.
//!
//! The main loop only wakes up when there is something to show, and mpv never has to wait for it.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard, PoisonError};
use std::thread::{self, JoinHandle};
use std::time::{Duration, Instant};

use rsmpv::{EndFileReason, Event, Format, Mpv, Node, PropertyData, Result as MpvResult};

use crate::{chapters, signal::Signal, ChapterInfo, LOAD_REQUEST, OPTION_REQUEST};

/// Requests from here on are seeks.
pub(crate) const SEEK_REQUEST_BASE: u64 = 100;

const FILE_PROPERTIES: u64 = 13;
const PAUSE_PROPERTY: u64 = 15;
const METADATA: [(&str, Format); 3] = [
    ("duration", Format::Double),
    ("media-title", Format::String),
    ("chapter-list", Format::Node),
];

#[derive(Debug, Clone, Copy, PartialEq, Default)]
pub struct VideoSize {
    pub width: i32,
    pub height: i32,
    pub dwidth: i32,
    pub dheight: i32,
    pub rotation: i32,
}

impl VideoSize {
    fn read(fields: &[(String, Node)]) -> Option<Self> {
        let number = |name| {
            fields.iter().find_map(|(key, value)| match value {
                Node::Int64(n) if key == name => i32::try_from(*n).ok(),
                _ => None,
            })
        };
        let (width, height) = (number("w")?, number("h")?);
        Some(Self {
            width,
            height,
            dwidth: number("dw").unwrap_or(width),
            dheight: number("dh").unwrap_or(height),
            rotation: number("rotate").unwrap_or_default(),
        })
    }
}

/// The seek bar of a long video needs seconds to move by a pixel. This many steps look smooth on
/// any screen.
const POSITION_STEPS: u32 = 4000;
const SHORTEST_INTERVAL: Duration = Duration::from_millis(33);
const LONGEST_INTERVAL: Duration = Duration::from_millis(250);

/// Events surfaced by the player core.
#[derive(Debug, Clone, PartialEq)]
pub enum PlayerEvent {
    /// A file has finished loading.
    FileLoaded,
    Title(String),
    /// The file could not be opened or played.
    LoadFailed,
    /// The playback position changed.
    Position(Duration),
    /// The length became known or changed.
    Duration(Duration),
    /// The size or shape of the video changed.
    VideoSize(VideoSize),
    /// The chapters changed.
    Chapters(Vec<ChapterInfo>),
    /// The first frame after loading or seeking is there, with the seek it belongs to.
    Restarted(Option<u64>),
    /// A seek could not be carried out.
    SeekFailed(u64),
    /// The video played to its end.
    Ended,
    /// Another command failed.
    CommandFailed,
}

/// The state that is needed to make sense of single events.
#[derive(Debug, Default)]
struct Tracker {
    replacing: bool,
    playlist_remaining: i32,
    paused: bool,
    /// A seek mpv accepted, but didn't start yet.
    accepted_seek: Option<u64>,
    running_seek: Option<u64>,
    size: Option<VideoSize>,
    initial: [bool; METADATA.len()],
    duration: Duration,
    position: Option<Duration>,
    position_sent: Option<Instant>,
}

impl Tracker {
    fn interval(&self) -> Duration {
        (self.duration / POSITION_STEPS).clamp(SHORTEST_INTERVAL, LONGEST_INTERVAL)
    }

    /// Take in an event, and say what it means for the window.
    fn take(&mut self, event: Event) -> Option<PlayerEvent> {
        match event {
            Event::StartFile { .. } => {
                *self = Self {
                    paused: self.paused,
                    playlist_remaining: (self.playlist_remaining - 1).max(0),
                    ..Default::default()
                };
                None
            }
            Event::Seek => {
                // Without a new one, something else like a loop moved on from the running seek
                self.running_seek = self.accepted_seek.take().or(self.running_seek);
                self.position = None;
                None
            }
            Event::PlaybackRestart => {
                self.position_sent = None;
                Some(PlayerEvent::Restarted(self.running_seek.take()))
            }
            // Opening another file also ends the current one, that isn't the end of the video
            Event::EndFile {
                reason: EndFileReason::Eof,
                ..
            } => Some(PlayerEvent::Ended),
            Event::EndFile {
                reason: EndFileReason::Redirect,
                playlist_insert_num_entries,
                ..
            } => {
                self.playlist_remaining += playlist_insert_num_entries;
                (self.playlist_remaining == 0).then_some(PlayerEvent::LoadFailed)
            }
            // mpv tries the next entry itself when a playlist contains a broken file.
            Event::EndFile {
                reason: EndFileReason::Error,
                ..
            } => (self.playlist_remaining == 0).then_some(PlayerEvent::LoadFailed),
            Event::CommandReply { userdata, result } if userdata >= SEEK_REQUEST_BASE => {
                if result.is_err() {
                    return Some(PlayerEvent::SeekFailed(userdata));
                }
                self.accepted_seek = Some(userdata);
                None
            }
            // Optional layout and track changes must not interrupt playback.
            Event::SetPropertyReply {
                userdata: OPTION_REQUEST,
                ..
            } => None,
            Event::CommandReply { result: Err(_), .. }
            | Event::SetPropertyReply { result: Err(_), .. } => Some(PlayerEvent::CommandFailed),
            Event::PropertyChange { name, data, .. } => self.take_property(&name, data),
            _ => None,
        }
    }

    fn take_property(&mut self, name: &str, data: PropertyData) -> Option<PlayerEvent> {
        match (name, data) {
            ("pause", PropertyData::Flag(paused)) => self.paused = paused,
            ("playback-time", PropertyData::Double(value)) => {
                self.position = seconds(value).or(self.position);
            }
            ("duration", PropertyData::Double(value)) => {
                self.duration = seconds(value)?;
                return Some(PlayerEvent::Duration(self.duration));
            }
            ("eof-reached", PropertyData::Flag(true)) => return Some(PlayerEvent::Ended),
            ("media-title", PropertyData::String(title)) => return Some(PlayerEvent::Title(title)),
            ("chapter-list", PropertyData::Node(Node::Array(entries))) => {
                return Some(PlayerEvent::Chapters(chapters(entries)))
            }
            ("chapter-list", _) => return Some(PlayerEvent::Chapters(Vec::new())),
            ("video-params", PropertyData::Node(Node::Map(fields))) => {
                let size = VideoSize::read(&fields)?;
                if self.size.replace(size) != Some(size) {
                    return Some(PlayerEvent::VideoSize(size));
                }
            }
            _ => {}
        }
        None
    }

    /// The position, if it is time to show it again.
    fn take_position(&mut self, now: Instant) -> Option<PlayerEvent> {
        if self.time_to_position(now)? > Duration::ZERO {
            return None;
        }
        self.position_sent = Some(now);
        self.position.take().map(PlayerEvent::Position)
    }

    /// Time until the next pending position is due.
    fn time_to_position(&self, now: Instant) -> Option<Duration> {
        self.position?;
        if self.paused {
            return Some(Duration::ZERO);
        }
        let due = self
            .position_sent
            .map_or(now, |sent| sent + self.interval());
        Some(due.saturating_duration_since(now))
    }
}

pub(crate) fn seconds(value: f64) -> Option<Duration> {
    // Seek targets cross the C ABI as signed nanoseconds.
    if value >= i64::MAX as f64 / 1e9 {
        return None;
    }
    Duration::try_from_secs_f64(value).ok()
}

#[derive(Default)]
struct Queue {
    pending_loads: usize,
    events: VecDeque<PlayerEvent>,
}

struct Shared {
    still_frames: bool,
    mpv: Arc<Mpv>,
    queue: Mutex<Queue>,
    signal: Signal,
    stopped: AtomicBool,
}

impl Shared {
    fn queue(&self) -> MutexGuard<'_, Queue> {
        self.queue.lock().unwrap_or_else(PoisonError::into_inner)
    }

    fn send(&self, event: Option<PlayerEvent>) {
        let Some(event) = event else { return };
        let mut queue = self.queue();
        if queue.pending_loads == 0 {
            queue.events.push_back(event);
            if queue.events.len() == 1 {
                self.signal.raise();
            }
        }
    }

    fn run(&self) {
        let mut tracker = Tracker::default();
        while !self.stopped.load(Ordering::Acquire) {
            while let Some(event) = self.mpv.poll_event() {
                self.dispatch(&mut tracker, event);
            }
            self.send(tracker.take_position(Instant::now()));
            match tracker.time_to_position(Instant::now()) {
                Some(wait) => thread::park_timeout(wait),
                None => thread::park(),
            }
        }
    }

    fn dispatch(&self, tracker: &mut Tracker, event: Event) {
        match event {
            Event::CommandReply {
                userdata: LOAD_REQUEST,
                result,
            } => {
                let mut queue = self.queue();
                queue.pending_loads -= 1;
                // loadfile replies before the old file ends. Ignore its last frames and errors.
                *tracker = Tracker {
                    replacing: true,
                    paused: tracker.paused,
                    ..Default::default()
                };
                if result.is_err() && queue.pending_loads == 0 {
                    queue.events.push_back(PlayerEvent::LoadFailed);
                    self.signal.raise();
                }
            }
            Event::StartFile { .. } => {
                tracker.take(event);
                if !self.still_frames {
                    let _ = self.mpv.unobserve_property(FILE_PROPERTIES);
                }
            }
            Event::PropertyChange {
                userdata: PAUSE_PROPERTY,
                ..
            } => {
                tracker.take(event);
            }
            _ if tracker.replacing => {}
            Event::FileLoaded => {
                if !self.still_frames {
                    self.observe_file(tracker);
                }
                if !tracker.initial.contains(&true) {
                    self.send(Some(PlayerEvent::FileLoaded));
                }
            }
            Event::PropertyChange {
                userdata: FILE_PROPERTIES,
                name,
                data,
            } => {
                self.send(tracker.take_property(&name, data));
                if let Some(i) = METADATA.iter().position(|(key, _)| name == *key) {
                    if std::mem::take(&mut tracker.initial[i]) && !tracker.initial.contains(&true) {
                        self.send(Some(PlayerEvent::FileLoaded));
                    }
                }
            }
            _ => {
                let event = tracker.take(event);
                if event == Some(PlayerEvent::Ended) {
                    self.send(tracker.position.take().map(PlayerEvent::Position));
                }
                self.send(event);
            }
        }
    }

    // Subscribe again so even identical values arrive for each file.
    fn observe_file(&self, tracker: &mut Tracker) {
        for (pending, (name, format)) in tracker.initial.iter_mut().zip(METADATA) {
            *pending = self
                .mpv
                .observe_property(FILE_PROPERTIES, name, format)
                .is_ok();
        }
        let _ = self
            .mpv
            .observe_property(FILE_PROPERTIES, "video-params", Format::Node);
    }
}

/// The events of a player, for the thread that shows it.
pub struct Events {
    shared: Arc<Shared>,
    thread: Option<JoinHandle<()>>,
}

impl Events {
    /// Start listening to `mpv`.
    pub fn new(mpv: Arc<Mpv>, still_frames: bool) -> MpvResult<Self> {
        if !still_frames {
            mpv.observe_property(10, "playback-time", Format::Double)?;
            mpv.observe_property(PAUSE_PROPERTY, "pause", Format::Flag)?;
            mpv.observe_property(16, "eof-reached", Format::Flag)?;
        }
        let failed = |_| rsmpv::Error::CreateFailed;
        let shared = Arc::new(Shared {
            mpv,
            still_frames,
            queue: Mutex::default(),
            signal: Signal::new().map_err(failed)?,
            stopped: AtomicBool::new(false),
        });
        let runner = Arc::clone(&shared);
        let thread = thread::Builder::new()
            .name("player-events".to_owned())
            .spawn(move || runner.run())
            .map_err(failed)?;
        let waker = thread.thread().clone();
        shared.mpv.set_wakeup_callback(move || waker.unpark());
        Ok(Self {
            shared,
            thread: Some(thread),
        })
    }

    /// The signal that is raised when there are new events.
    pub fn signal(&self) -> &Signal {
        &self.shared.signal
    }

    pub fn load(&self, uri: &str) -> MpvResult<()> {
        let mut queue = self.shared.queue();
        self.shared
            .mpv
            .command_async(LOAD_REQUEST, &["loadfile", uri, "replace"])?;
        queue.events.clear();
        queue.pending_loads += 1;
        Ok(())
    }

    pub fn poll(&self, count: usize, mut write: impl FnMut(PlayerEvent)) -> usize {
        let mut queue = self.shared.queue();
        let taken = queue.events.len().min(count);
        for event in queue.events.drain(..taken) {
            write(event);
        }
        if queue.events.is_empty() {
            self.shared.signal.lower();
        }
        taken
    }
}

impl Drop for Events {
    fn drop(&mut self) {
        self.shared.mpv.clear_wakeup_callback();
        self.shared.stopped.store(true, Ordering::Release);
        if let Some(thread) = self.thread.take() {
            thread.thread().unpark();
            let _ = thread.join();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use rsmpv::Error;

    fn reply(seek: u64) -> Event {
        Event::CommandReply {
            userdata: seek,
            result: Ok(Node::None),
        }
    }

    fn property(name: &str, data: PropertyData) -> Event {
        Event::PropertyChange {
            userdata: 0,
            name: name.to_owned(),
            data,
        }
    }

    fn start() -> Event {
        Event::StartFile {
            playlist_entry_id: 1,
        }
    }

    #[test]
    fn partial_poll_keeps_the_descriptor_readable() {
        let mpv = Arc::new(Mpv::builder().unwrap().build().unwrap());
        let events = Events::new(mpv, true).unwrap();
        for _ in 0..3 {
            events.shared.send(Some(PlayerEvent::FileLoaded));
        }
        assert_eq!(events.poll(1, |_| {}), 1);
        assert!(events.signal().take_byte());
        events.signal().lower();
        events.signal().raise();
        assert_eq!(events.poll(4, |_| {}), 2);
        assert!(!events.signal().take_byte());
    }

    #[test]
    fn a_seek_is_done_when_its_own_frame_is_there() {
        let mut tracker = Tracker::default();
        tracker.take(reply(100));
        tracker.take(Event::Seek);
        // The next one was accepted while the first is still running
        tracker.take(reply(101));
        assert_eq!(
            tracker.take(Event::PlaybackRestart),
            Some(PlayerEvent::Restarted(Some(100)))
        );
        tracker.take(Event::Seek);
        assert_eq!(
            tracker.take(Event::PlaybackRestart),
            Some(PlayerEvent::Restarted(Some(101)))
        );
        assert_eq!(
            tracker.take(Event::PlaybackRestart),
            Some(PlayerEvent::Restarted(None))
        );
    }

    #[test]
    fn a_failed_seek_is_reported() {
        let failed = Event::CommandReply {
            userdata: 107,
            result: Err(Error::CreateFailed),
        };
        assert_eq!(
            Tracker::default().take(failed),
            Some(PlayerEvent::SeekFailed(107))
        );
    }

    #[test]
    fn another_file_forgets_the_seek_and_the_size() {
        let mut tracker = Tracker {
            size: Some(VideoSize::default()),
            ..Default::default()
        };
        tracker.take(reply(100));
        tracker.take(start());
        assert_eq!(tracker.size, None);
        tracker.take(Event::Seek);
        assert_eq!(
            tracker.take(Event::PlaybackRestart),
            Some(PlayerEvent::Restarted(None))
        );
    }

    #[test]
    fn positions_wait_but_the_last_one_arrives() {
        let mut tracker = Tracker::default();
        let begin = Instant::now();
        let at = |ms| begin + Duration::from_millis(ms);
        tracker.take(property("duration", PropertyData::Double(7200.0)));
        tracker.take(property("playback-time", PropertyData::Double(1.0)));
        let shown = |seconds| Some(PlayerEvent::Position(Duration::from_secs_f64(seconds)));
        assert_eq!(tracker.take_position(at(0)), shown(1.0));
        assert_eq!(tracker.time_to_position(at(0)), None);
        tracker.take(property("playback-time", PropertyData::Double(1.04)));
        tracker.take(property("playback-time", PropertyData::Double(1.08)));
        assert_eq!(tracker.take_position(at(80)), None);
        assert_eq!(
            tracker.time_to_position(at(80)),
            Some(Duration::from_millis(170))
        );
        assert_eq!(tracker.take_position(at(250)), shown(1.08));
    }

    #[test]
    fn last_position_precedes_end_even_inside_throttle_window() {
        let mpv = Arc::new(Mpv::builder().unwrap().build().unwrap());
        let events = Events::new(mpv, true).unwrap();
        let mut tracker = Tracker {
            duration: Duration::from_secs(1200),
            position_sent: Some(Instant::now()),
            ..Default::default()
        };
        tracker.take(property("playback-time", PropertyData::Double(1199.958)));
        events
            .shared
            .dispatch(&mut tracker, property("eof-reached", PropertyData::Flag(true)));
        let mut seen = Vec::new();
        events.poll(2, |event| seen.push(event));
        assert_eq!(
            seen,
            [
                PlayerEvent::Position(Duration::from_millis(1_199_958)),
                PlayerEvent::Ended
            ]
        );
    }

    #[test]
    fn paused_steps_and_restart_keep_the_latest_position() {
        let mut tracker = Tracker::default();
        let now = Instant::now();
        tracker.take(property("pause", PropertyData::Flag(true)));
        tracker.take(start());
        for n in 1..=2 {
            tracker.take(property("playback-time", PropertyData::Double(n as f64)));
            assert_eq!(
                tracker.take_position(now),
                Some(PlayerEvent::Position(Duration::from_secs(n)))
            );
        }
        tracker.take(property("pause", PropertyData::Flag(false)));
        tracker.take(property("playback-time", PropertyData::Double(3.0)));
        tracker.take(Event::PlaybackRestart);
        assert_eq!(
            tracker.take_position(now),
            Some(PlayerEvent::Position(Duration::from_secs(3)))
        );
    }

    #[test]
    fn positions_from_before_a_seek_are_dropped() {
        let mut tracker = Tracker::default();
        tracker.take(property("playback-time", PropertyData::Double(1.0)));
        tracker.take(Event::Seek);
        assert_eq!(tracker.take_position(Instant::now()), None);
    }

    #[test]
    fn unusable_numbers_are_ignored() {
        let mut tracker = Tracker::default();
        for value in [f64::NAN, f64::INFINITY, -1.0, 1e10, 1e15, 1e300] {
            assert_eq!(
                tracker.take(property("duration", PropertyData::Double(value))),
                None
            );
            tracker.take(property("playback-time", PropertyData::Double(value)));
            assert_eq!(tracker.take_position(Instant::now()), None);
        }
    }
}
