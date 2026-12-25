//! Holding off the computer's idle sleep while a run is live (macOS).
//!
//! A test can run for hours with nobody at the keyboard, which is when macOS puts a
//! computer to sleep, on mains power too. The hold is Apple's own `caffeinate`, run as
//! a child told to watch this process (`-w`): it lets go when it is ended here, and by
//! itself if this process dies. It holds off idle sleep only (`-i`): the display may
//! still go dark, and closing a laptop's lid still puts it to sleep, which no program
//! can prevent.

use std::os::unix::process::CommandExt;
use std::process::{Child, Command, Stdio};

const CAFFEINATE: &str = "/usr/bin/caffeinate";

/// The hold, taken and let go as [`KeepAwake::set`] is told whether a run is live.
#[derive(Default)]
pub struct KeepAwake {
    held: Option<Child>,
    live: bool,
}

impl KeepAwake {
    /// Hold idle sleep off from the first call with `live` until the first without. A
    /// hold that cannot be taken is said once and never stops a run.
    pub fn set(&mut self, live: bool) {
        if live == self.live {
            return;
        }
        self.live = live;
        self.release();
        if !live {
            return;
        }
        match Command::new(CAFFEINATE)
            .args(["-i", "-w", &std::process::id().to_string()])
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            // a group of its own: a Ctrl-C at the terminal starts this service's
            // controlled stop, and the hold lasts until that has ended the run
            .process_group(0)
            .spawn()
        {
            Ok(child) => self.held = Some(child),
            Err(e) => eprintln!(
                "sds-control: cannot hold off the computer's idle sleep ({CAFFEINATE}: {e}); \
                 it may go to sleep during the run"
            ),
        }
    }

    fn release(&mut self) {
        if let Some(mut child) = self.held.take() {
            let _ = child.kill();
            let _ = child.wait();
        }
    }
}

impl Drop for KeepAwake {
    fn drop(&mut self) {
        self.release();
    }
}
