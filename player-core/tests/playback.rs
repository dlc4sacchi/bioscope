use bioscope_player_core::ffi::*;
use std::ffi::{c_void, CString};
use std::process::Command;
use std::time::{Duration, Instant};

struct Player(*mut c_void);
impl Drop for Player {
    fn drop(&mut self) {
        unsafe { bioscope_player_destroy(self.0) }
    }
}

impl Player {
    fn new() -> Self {
        unsafe {
            let player = Self(bioscope_player_create(std::ptr::null(), false));
            assert!(!player.0.is_null());
            for key in [c"vo", c"ao"] {
                assert_eq!(
                    bioscope_player_set_option(player.0, key.as_ptr(), c"null".as_ptr()),
                    0
                );
            }
            assert_eq!(bioscope_player_set_paused(player.0, true), 0);
            player
        }
    }

    fn load(&self, path: &CString) {
        assert_eq!(unsafe { bioscope_player_load(self.0, path.as_ptr()) }, 0);
    }

    fn seek(&self, ms: i64) -> i32 {
        let id = unsafe { bioscope_player_seek(self.0, ms * 1_000_000, true) };
        assert!(id >= 100);
        id
    }

    fn until(&self, done: impl Fn(&BioscopeEvent) -> bool) -> Vec<BioscopeEvent> {
        let deadline = Instant::now() + Duration::from_secs(2);
        let mut events = Vec::new();
        loop {
            let mut event = BioscopeEvent::default();
            if unsafe { bioscope_player_poll(self.0, &mut event, 1) } == 1 {
                events.push(event);
                if done(&event) {
                    return events;
                }
            } else {
                std::thread::sleep(Duration::from_millis(1));
            }
            assert!(
                Instant::now() < deadline,
                "timed out after {:?}",
                events.iter().map(|e| (e.kind, e.value)).collect::<Vec<_>>()
            );
        }
    }
}

#[test]
fn load_seek_replace_and_destroy() {
    let dir = tempfile::tempdir().unwrap();
    let video = |name: &str, size: &str| {
        let path = dir.path().join(name);
        assert!(Command::new("ffmpeg")
            .args([
                "-loglevel",
                "error",
                "-f",
                "lavfi",
                "-i",
                &format!("testsrc2=size={size}:rate=24"),
                "-t",
                "3",
                "-threads",
                "2",
                "-c:v",
                "mpeg4"
            ])
            .arg(&path)
            .status()
            .unwrap()
            .success());
        CString::new(path.as_os_str().as_encoded_bytes()).unwrap()
    };
    let a = video("first.mp4", "160x90");
    let b = video("second.mp4", "192x108");
    let broken = dir.path().join("broken.mp4");
    std::fs::write(&broken, b"broken").unwrap();
    let p = Player::new();
    p.load(&CString::new(broken.as_os_str().as_encoded_bytes()).unwrap());
    p.until(|e| e.kind == 11);
    p.load(&a);
    let events = p.until(|e| e.kind == 1);
    assert!(events.iter().any(|e| e.kind == 3 && e.value == 3.0));
    p.until(|e| e.kind == 12);
    for i in 0..100 {
        p.seek(i * 22);
    }
    let last = p.seek(2350);
    p.until(|e| e.kind == 12 && e.value as i32 == last);
    let past = p.seek(6000);
    p.until(|e| matches!(e.kind, 9 | 12) && e.value == past as f64);
    let old = p.seek(1700);
    p.load(&b);
    let events = p.until(|e| e.kind == 5 && e.width == 192);
    assert!(!events
        .iter()
        .any(|e| matches!(e.kind, 9 | 12) && e.value == old as f64));
    p.seek(1250);
}
