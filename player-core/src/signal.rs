//! Tells the main loop from any thread that there is something to do.

use std::io::{Read, Result, Write};
use std::os::fd::{AsRawFd, RawFd};
use std::os::unix::net::UnixStream;

/// A nonblocking wake-up socket. A single read coalesces pending notifications.
#[derive(Debug)]
pub struct Signal {
    sender: UnixStream,
    receiver: UnixStream,
}

impl Signal {
    pub fn new() -> Result<Self> {
        let (sender, receiver) = UnixStream::pair()?;
        sender.set_nonblocking(true)?;
        receiver.set_nonblocking(true)?;
        Ok(Self { sender, receiver })
    }

    /// The file descriptor that can be read for as long as the signal is raised.
    pub fn fd(&self) -> RawFd {
        self.receiver.as_raw_fd()
    }

    pub fn raise(&self) {
        // A full socket is already readable. Keep readiness entirely in the
        // socket so a concurrent read cannot clear a separate pending flag.
        let _ = (&self.sender).write_all(&[1]);
    }

    /// Drain pending notifications before inspecting the work they announce.
    pub fn lower(&self) {
        while let Ok(256) = (&self.receiver).read(&mut [0; 256]) {}
    }

    #[cfg(test)]
    pub fn take_byte(&self) -> bool {
        (&self.receiver).read_exact(&mut [0]).is_ok()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn raising_twice_wakes_once() {
        let signal = Signal::new().unwrap();
        signal.raise();
        signal.raise();
        signal.lower();
        assert!(!signal.take_byte());
    }

    #[test]
    fn raise_immediately_after_socket_read_is_not_lost() {
        let signal = Signal::new().unwrap();
        signal.raise();
        assert!(signal.take_byte());
        std::thread::scope(|scope| {
            scope.spawn(|| signal.raise());
        });
        assert!(signal.take_byte());
    }

    #[test]
    fn can_be_raised_again_after_lowering() {
        let signal = Signal::new().unwrap();
        signal.raise();
        signal.lower();
        assert!(!signal.take_byte());
        signal.raise();
        assert!(signal.take_byte());
    }
}
