//! An even clock for a loop that drives, made from samples that come in bursts.
//!
//! The engine takes a tick that is half a block late for a thread that cannot keep up, and
//! stops the drive. Samples off a network are later than that when nothing is wrong: a
//! message may hold more than a block, and one may be held up on the way. So a run that
//! drives reads [`BEHIND_BLOCKS`] behind the module. The samples of a tick are there by
//! then, and the tick comes when they are due. Lateness past that is the engine's to judge.
//!
//! What the module's clock reads is known from the message that was held up the least.

use std::time::{Duration, Instant};

/// How far behind the module a run that drives reads, in blocks. A message may hold two
/// (`MOST_AT_A_TIME_BLOCKS` in [`crate::backend`]), and the third is for the network.
pub const BEHIND_BLOCKS: usize = 3;
/// How much the two clocks may differ, as a fraction. Crystals are within a fifth of it.
const DRIFT: f64 = 500e-6;

pub(crate) struct Pace {
    rate: f64,
    behind: f64,
    began: Instant,
    /// When the stream's frame 0 was sampled, seconds after `began`, and when that was
    /// worked out.
    zero: Option<(f64, f64)>,
}

impl Pace {
    pub fn new(rate: f64, block_frames: usize) -> Self {
        Pace {
            rate,
            behind: (BEHIND_BLOCKS * block_frames) as f64,
            began: Instant::now(),
            zero: None,
        }
    }

    /// Every frame before `complete` is here.
    pub fn arrived(&mut self, complete: u64, now: Instant) {
        let now = now.saturating_duration_since(self.began).as_secs_f64();
        let seen = now - complete as f64 / self.rate;
        let zero = self.zero.map_or(seen, |(zero, at)| {
            seen.min(zero + DRIFT * (now - at).max(0.0))
        });
        self.zero = Some((zero, now));
    }

    /// When a tick that ends with frame `end` is due.
    pub fn due(&self, end: u64) -> Instant {
        let zero = self.zero.map_or(0.0, |z| z.0);
        let at = zero + (end as f64 + self.behind) / self.rate;
        self.began + Duration::from_secs_f64(at.max(0.0))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const RATE: f64 = 65_536.0;
    const BLOCK: usize = 512;

    /// The longest time between two ticks, in blocks, and how far behind the last was, for
    /// messages of `message` frames held up by `held(i)` seconds, from a module whose clock
    /// is fast by `fast`.
    fn ticks(message: u64, fast: f64, held: impl Fn(u64) -> f64) -> (f64, f64) {
        let mut pace = Pace::new(RATE, BLOCK);
        let began = pace.began;
        let after = |s: f64| began + Duration::from_secs_f64(s);
        let sampled = |frame: u64| frame as f64 / (RATE * (1.0 + fast));
        let (mut here, mut latest, mut last) = (0, 0.0f64, None);
        let (mut longest, mut behind) = (0.0f64, 0.0);
        for i in 1..=60 * RATE as u64 / message {
            latest = latest.max(sampled(i * message) + held(i));
            pace.arrived(i * message, after(latest));
            // The ticks there are samples for before the next message.
            while here + BLOCK as u64 <= i * message {
                here += BLOCK as u64;
                let at = pace.due(here).max(after(latest));
                if let (Some(last), true) = (last, i > 100) {
                    let gap = at.saturating_duration_since(last).as_secs_f64();
                    longest = longest.max(gap * RATE / BLOCK as f64);
                }
                last = Some(at);
                behind = (at.saturating_duration_since(began).as_secs_f64() - sampled(here)) * RATE
                    / BLOCK as f64;
            }
        }
        (longest, behind)
    }

    #[test]
    fn ticks_are_a_block_apart_whatever_the_messages_are() {
        // The third block: every tenth message is held up by 6 of its 7.8 ms.
        let held = |i: u64| if i.is_multiple_of(10) { 0.006 } else { 0.0 };
        for message in [64, 256, 512, 1000, 1024] {
            for fast in [0.0, 100e-6, -100e-6] {
                let (longest, behind) = ticks(message, fast, held);
                assert!(longest < 1.1, "{message} at {fast}: {longest} blocks apart");
                let most = BEHIND_BLOCKS as f64 + 0.1;
                assert!(behind < most, "{message} at {fast}: {behind} blocks behind");
            }
        }
    }

    /// The engine is still told of a stream that is late past what is allowed for.
    #[test]
    fn a_stream_held_up_for_longer_is_late() {
        let held = |i: u64| if i == 5000 { 0.060 } else { 0.0 };
        assert!(ticks(256, 0.0, held).0 > 1.5);
    }
}
