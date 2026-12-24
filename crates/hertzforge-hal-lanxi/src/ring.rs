//! Where the socket thread leaves each input's samples for the loop.
//!
//! One writer, one reader, no lock: neither side can hold the other up. The writer never
//! looks at the reader, so a reader that falls more than a ring behind has lost samples.
//! It finds out by counting, and that is an error, never skipped data.

use std::sync::atomic::{fence, AtomicU64, Ordering};

/// Samples in volts, a ring for each input, counted from each stream's first sample.
pub struct Ring {
    inputs: Vec<One>,
    capacity: u64,
}

struct One {
    slots: Vec<AtomicU64>,
    /// Samples the writer has begun to write, and those it has finished.
    begun: AtomicU64,
    written: AtomicU64,
}

/// The reader fell more than a ring behind.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Lapped;

impl Ring {
    pub fn new(inputs: usize, capacity: usize) -> Self {
        let one = |_| One {
            slots: (0..capacity).map(|_| AtomicU64::new(0)).collect(),
            begun: AtomicU64::new(0),
            written: AtomicU64::new(0),
        };
        Ring {
            inputs: (0..inputs).map(one).collect(),
            capacity: capacity as u64,
        }
    }

    /// Add samples to one input. The writer's side.
    pub fn push(&self, input: usize, volts: impl ExactSizeIterator<Item = f64>) {
        let r = &self.inputs[input];
        let from = r.written.load(Ordering::Relaxed);
        let to = from + volts.len() as u64;
        r.begun.store(to, Ordering::Relaxed);
        // A reader that sees any slot below also sees `begun`.
        fence(Ordering::Release);
        for (k, v) in (from..to).zip(volts) {
            r.slots[(k % self.capacity) as usize].store(v.to_bits(), Ordering::Relaxed);
        }
        r.written.store(to, Ordering::Release);
    }

    /// Samples every input has.
    pub fn complete(&self) -> u64 {
        self.inputs
            .iter()
            .map(|r| r.written.load(Ordering::Acquire))
            .min()
            .unwrap_or(0)
    }

    /// `frames` frames from sample `from` on, the inputs side by side, into `out`. They
    /// have to be [`complete`](Self::complete) already.
    pub fn copy(&self, from: u64, frames: usize, out: &mut Vec<f64>) -> Result<(), Lapped> {
        out.clear();
        for k in from..from + frames as u64 {
            let slot = (k % self.capacity) as usize;
            out.extend(
                self.inputs
                    .iter()
                    .map(|r| f64::from_bits(r.slots[slot].load(Ordering::Relaxed))),
            );
        }
        fence(Ordering::Acquire);
        // After the copy, so samples overwritten during it are caught as well.
        let lapped = |r: &One| r.begun.load(Ordering::Relaxed) > from + self.capacity;
        if self.inputs.iter().any(lapped) {
            return Err(Lapped);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn push(r: &Ring, input: usize, k: std::ops::Range<u32>) {
        let v: Vec<f64> = k.map(|k| f64::from(k) + 1000.0 * input as f64).collect();
        r.push(input, v.into_iter());
    }

    #[test]
    fn frames_are_whole_and_in_order_across_the_wrap() {
        let r = Ring::new(2, 8);
        push(&r, 0, 0..6);
        push(&r, 1, 0..3);
        assert_eq!(r.complete(), 3);
        push(&r, 1, 3..9);
        push(&r, 0, 6..10);
        assert_eq!(r.complete(), 9);
        let mut out = Vec::new();
        assert_eq!(r.copy(2, 7, &mut out), Ok(()));
        let want: Vec<f64> = (2..9)
            .flat_map(|k| [f64::from(k), 1000.0 + f64::from(k)])
            .collect();
        assert_eq!(out, want);
    }

    #[test]
    fn a_reader_one_sample_past_a_ring_behind_is_lapped() {
        let r = Ring::new(2, 8);
        push(&r, 0, 0..10);
        push(&r, 1, 0..8);
        let mut out = Vec::new();
        assert_eq!(r.copy(2, 1, &mut out), Ok(()));
        // Input 0 alone has overwritten its sample 1.
        assert_eq!(r.copy(1, 1, &mut out), Err(Lapped));
    }

    /// Every value read under a writer that never waits is the right one, or the read
    /// says it was lapped.
    #[test]
    fn a_torn_read_is_never_passed_on() {
        let r = Ring::new(1, 64);
        let total = 400_000u64;
        std::thread::scope(|s| {
            s.spawn(|| {
                for k in (0..total).step_by(16) {
                    r.push(
                        0,
                        (k..k + 16)
                            .map(|k| k as f64)
                            .collect::<Vec<_>>()
                            .into_iter(),
                    );
                }
            });
            let mut out = Vec::new();
            let (mut good, mut lapped) = (0u64, 0u64);
            loop {
                let end = r.complete();
                if end >= 48 {
                    // From a place the writer is about to reach.
                    match r.copy(end - 48, 48, &mut out) {
                        Ok(()) => {
                            good += 1;
                            for (k, v) in (end - 48..).zip(&out) {
                                assert_eq!(*v, k as f64);
                            }
                        }
                        Err(Lapped) => lapped += 1,
                    }
                }
                if end == total {
                    break;
                }
            }
            assert!(good > 0, "{good} good, {lapped} lapped");
        });
    }
}
