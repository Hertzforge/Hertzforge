//! The transient-run rails: what a run that fires one pulse at a time needs from the
//! control service, whatever the pulse is (classical shock now; SRS shares them).
//!
//! - [`rails`]: the published view and the run log, the job queue the run thread
//!   takes requests from, the signals Stop, Abort and an absent controller raise
//!   without the run thread (the cancel flag a fire in flight reads at every block,
//!   the hold that keeps the next pulse from starting), the fire's progress written
//!   from the per-block observer, a wait that keeps answering requests, and
//!   `catch_unwind` around each step so a panic ends in the emergency stop.
//! - [`live`]: the samples a run's plots show while the station plays, and the
//!   identification as it is heard.
//! - [`spec_scale`]: the spec run higher or lower than it was sent, and a run above it.
//! - [`ring`]: the bounded store of the most recent pulses' figures.
//! - [`observe`]: the station's backend seen from the run, for a controller that
//!   gives the run no per-block observer of its own: the stop bridged at every
//!   block, the fire's progress, and the simulator's pace.

pub mod live;
pub mod observe;
pub mod rails;
pub mod review;
pub mod ring;
pub mod spec_scale;

/// A controller's words as a sentence: a capital first, a stop at the end.
pub(crate) fn sentence(words: &str) -> String {
    let mut c = words.chars();
    let mut s = match c.next() {
        Some(f) => format!("{}{}", f.to_uppercase(), c.as_str()),
        None => return String::new(),
    };
    if !s.ends_with('.') {
        s.push('.');
    }
    s
}
