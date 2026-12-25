//! Several modules sampling as one, by the module's PTP commands (pages 49 to 55).
//!
//! The first module is the PTP master. The guide gives the order: the clocks are set the
//! master first, everything that readies or starts a set is sent the master last, and
//! everything that ends one is sent the master first.
//!
//! PTP keeps the modules' clocks in step. How well is a matter of the modules and the
//! switch between them, and is not measured here: this waits for the words the modules
//! have for it, ends a run when they take them back, and refuses streams whose time
//! stamps do not agree.

use crate::link::{Shared, StreamFault};
use hertzforge_lanxi_proto::{HttpError, PtpMode, PtpSwitch, Recorder, Status};
use std::sync::atomic::{AtomicBool, Ordering};
use std::thread;
use std::time::{Duration, Instant};

/// The PTP domain of a set, unless the operator gives another. The guide names none; this
/// is its example's (page 53). Domain 0 is left alone, as the one other PTP equipment is
/// likeliest to be on.
pub const PTP_DOMAIN: u8 = 45;

/// How often the modules are asked while they are waited for, and while they run.
const ASK_EVERY: Duration = Duration::from_millis(200);
const WATCH_EVERY: Duration = Duration::from_secs(1);

/// How a set keeps time.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Sync {
    pub domain: u8,
    pub switch: PtpSwitch,
}

impl Default for Sync {
    fn default() -> Self {
        Sync {
            domain: PTP_DOMAIN,
            switch: PtpSwitch::default(),
        }
    }
}

impl Sync {
    pub(crate) fn mode(self, master: bool) -> PtpMode {
        PtpMode {
            domain: self.domain,
            preferred_master: master,
            switch: self.switch,
        }
    }
}

/// A module of a set: its name in messages, and its commands.
#[derive(Debug, Clone)]
pub struct Member {
    pub device: String,
    pub recorder: Recorder,
}

/// Why modules did not come to where they were waited for.
pub(crate) enum NotYet {
    /// One could not be asked.
    Failed(String, HttpError),
    /// What each said last.
    Late(String),
}

/// Wait until every module is `there`, by its own word. `says` picks the word to show for
/// one that is not.
pub(crate) fn wait_for(
    members: &[Member],
    there: impl Fn(&Status) -> bool,
    says: impl Fn(&Status) -> &Option<String>,
    limit: Duration,
) -> Result<(), NotYet> {
    let until = Instant::now() + limit;
    loop {
        let mut all = true;
        let mut said = Vec::new();
        for m in members {
            let s = m
                .recorder
                .status()
                .map_err(|e| NotYet::Failed(m.device.clone(), e))?;
            all &= there(&s);
            let word = says(&s).as_deref().unwrap_or("nothing");
            said.push(format!("{} says {word}", m.device));
        }
        if all {
            return Ok(());
        }
        if Instant::now() >= until {
            return Err(NotYet::Late(said.join(", ")));
        }
        thread::sleep(ASK_EVERY);
    }
}

/// While a set records, ask each module whether it is still in step, and end the run when
/// one is not. The samples cannot say it: each module stamps them by its own clock.
///
/// Runs on a thread of its own, because an answer can take seconds and the sockets have
/// to be read meanwhile.
pub(crate) fn watch(members: &[Member], shared: &Shared, over: &AtomicBool, unsure: Duration) {
    let done = || over.load(Ordering::Relaxed) || shared.fault.get().is_some();
    let mut sure = vec![Instant::now(); members.len()];
    let mut next = Instant::now() + WATCH_EVERY;
    while !done() {
        if Instant::now() < next {
            thread::sleep(Duration::from_millis(20));
            continue;
        }
        next = Instant::now() + WATCH_EVERY;
        for (m, sure) in members.iter().zip(&mut sure) {
            let why = match m.recorder.status() {
                _ if done() => return,
                Ok(s) if s.locked() && s.synchronized() => {
                    *sure = Instant::now();
                    continue;
                }
                Ok(s) => format!(
                    "the LAN-XI module at {} is no longer in step with the others: its clock is \
                     {}, its inputs {}",
                    m.device,
                    s.ptp_status.as_deref().unwrap_or("not said"),
                    s.input_status.as_deref().unwrap_or("not said"),
                ),
                Err(_) if sure.elapsed() < unsure => continue,
                Err(e) => format!(
                    "the LAN-XI module at {} has not said for {:.1} s whether it is in step with \
                     the others: {e}",
                    m.device,
                    unsure.as_secs_f64()
                ),
            };
            let _ = shared.fault.set(StreamFault::Bad(why));
            return;
        }
    }
}
