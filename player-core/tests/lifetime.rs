//! Run separately from playback so no other test changes /proc counts.
use bioscope_player_core::{PlayerConfig, PlayerCore};
use std::fs;
use std::time::{Duration, Instant};

fn counts() -> (usize, usize) {
    let count = |path| fs::read_dir(path).unwrap().count();
    (count("/proc/self/fd"), count("/proc/self/task"))
}

#[test]
#[cfg(target_os = "linux")]
fn repeated_creation_releases_threads_and_descriptors() {
    let cycle = || drop(PlayerCore::new(PlayerConfig::default()).unwrap());
    cycle();
    let before = counts();
    for _ in 0..200 {
        cycle();
    }
    let deadline = Instant::now() + Duration::from_secs(1);
    while counts() != before && Instant::now() < deadline {
        std::thread::sleep(Duration::from_millis(5));
    }
    assert_eq!(counts(), before);
}
