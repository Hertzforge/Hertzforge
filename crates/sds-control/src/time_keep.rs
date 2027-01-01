//! The control row's recent samples, kept for the time plots: every sample of the last few
//! seconds, and behind them the smallest and the largest of each short run of samples for the
//! longest window a plot can ask for. A window is drawn from the first while it holds it.

use std::collections::VecDeque;

/// The shortest and the longest window a time plot shows, seconds.
pub const MIN_WINDOW_S: f64 = 0.001;
pub const MAX_WINDOW_S: f64 = 60.0;

/// Every sample is kept for this many (4 s at 32,768 Hz).
const RAW_KEEP: usize = 1 << 17;
/// Samples to one smallest-and-largest pair. With `RAW_KEEP` past it, a window drawn from the
/// pairs has 32 samples or more to a drawn interval at the most points a plot takes.
const RUN: u64 = 32;

/// The kept samples.
#[derive(Debug, Default)]
pub struct TimeKeep {
    raw: VecDeque<f32>,
    /// The input frame after the last sample kept.
    end: u64,
    /// Each whole run of `RUN` frames, its first frame a multiple of `RUN`.
    runs: VecDeque<(f32, f32)>,
    /// The run being filled, and its samples so far.
    open: (f32, f32),
    open_n: u64,
    keep_runs: usize,
}

impl TimeKeep {
    /// Keep the longest window at `fs_hz`, from nothing.
    pub fn arm(&mut self, fs_hz: f64) {
        *self = TimeKeep {
            keep_runs: (MAX_WINDOW_S * fs_hz.max(0.0) / RUN as f64).ceil() as usize + 1,
            ..TimeKeep::default()
        };
    }

    /// Take samples from `first_frame`. One that does not follow the last kept starts again.
    pub fn push(&mut self, first_frame: u64, samples: impl Iterator<Item = f32>) {
        if self.end != first_frame {
            self.raw.clear();
            self.runs.clear();
            self.open_n = 0;
            self.end = first_frame;
        }
        for x in samples {
            // a run opens on a multiple of RUN, so that its bounds never depend on the start
            if self.open_n > 0 || self.end.is_multiple_of(RUN) {
                self.open = if self.open_n == 0 {
                    (x, x)
                } else {
                    (self.open.0.min(x), self.open.1.max(x))
                };
                self.open_n += 1;
                if self.open_n == RUN {
                    self.runs.push_back(self.open);
                    self.open_n = 0;
                }
            }
            self.raw.push_back(x);
            self.end += 1;
        }
        self.raw.drain(..self.raw.len().saturating_sub(RAW_KEEP));
        self.runs
            .drain(..self.runs.len().saturating_sub(self.keep_runs));
    }

    /// The last `frames` samples, or as many as there are.
    pub fn last(&self, frames: u64) -> Window {
        let raw_n = self.raw.len() as u64;
        if frames <= raw_n || self.runs.len() as u64 * RUN <= raw_n {
            let n = frames.min(raw_n);
            return Window::Every {
                first: self.end - n,
                samples: self.raw.range((raw_n - n) as usize..).copied().collect(),
            };
        }
        let runs_end = self.end - self.open_n;
        let n = (frames - self.open_n)
            .div_ceil(RUN)
            .min(self.runs.len() as u64);
        let from = self.runs.len() - n as usize;
        Window::Runs {
            first: runs_end - n * RUN,
            runs: self.runs.range(from..).copied().collect(),
        }
    }
}

/// The part of the kept samples one plot shows.
#[derive(Debug, Clone, PartialEq)]
pub enum Window {
    Every {
        first: u64,
        samples: Vec<f32>,
    },
    /// The smallest and the largest of each `RUN` frames from `first`.
    Runs {
        first: u64,
        runs: Vec<(f32, f32)>,
    },
}

impl Window {
    /// At most `points` of it as `(input frame, value)`: every sample when they fit, else the
    /// smallest and the largest of equal intervals, so no peak is lost. The intervals sit on
    /// multiples of their own length, so a peak is in the same one from frame to frame and the
    /// trace moves without shimmering.
    pub fn drawn(&self, points: usize) -> Vec<(u64, f64)> {
        let (first, step, n) = match self {
            Window::Every { first, samples } => {
                if samples.len() <= points {
                    return samples
                        .iter()
                        .enumerate()
                        .map(|(i, x)| (first + i as u64, f64::from(*x)))
                        .collect();
                }
                (*first, 1, samples.len())
            }
            Window::Runs { first, runs } => (*first, RUN, runs.len()),
        };
        let at = |i: usize| match self {
            Window::Every { samples, .. } => (samples[i], samples[i]),
            Window::Runs { runs, .. } => runs[i],
        };
        // one interval of the count is left for the part ones at the two ends
        let intervals = (points / 2).saturating_sub(1).max(1) as u64;
        let wide = (n as u64).div_ceil(intervals) * step;
        let mut out: Vec<(u64, f64)> = Vec::with_capacity(points);
        let mut i = 0;
        while i < n {
            let k = (first + i as u64 * step) / wide;
            let (mut lo, mut hi) = ((i, at(i).0), (i, at(i).1));
            i += 1;
            while i < n && (first + i as u64 * step) / wide == k {
                let (a, b) = at(i);
                if a < lo.1 {
                    lo = (i, a);
                }
                if b > hi.1 {
                    hi = (i, b);
                }
                i += 1;
            }
            let mut pair = [(lo.0, lo.1), (hi.0, hi.1)];
            if pair[1].0 < pair[0].0 {
                pair.swap(0, 1);
            }
            let frame = |j: usize| first + j as u64 * step;
            out.push((frame(pair[0].0), f64::from(pair[0].1)));
            if pair[0].1 != pair[1].1 {
                // both of one run: the second is set half a run on
                let same = if pair[0].0 == pair[1].0 { step / 2 } else { 0 };
                out.push((frame(pair[1].0) + same, f64::from(pair[1].1)));
            }
        }
        out
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn kept(fs: f64, n: u64, f: impl Fn(u64) -> f32) -> TimeKeep {
        let mut k = TimeKeep::default();
        k.arm(fs);
        let mut at = 0;
        while at < n {
            let m = 511.min(n - at);
            k.push(at, (at..at + m).map(&f));
            at += m;
        }
        k
    }

    #[test]
    fn a_short_window_is_every_sample_of_it() {
        let k = kept(32_768.0, 100_000, |i| i as f32);
        let d = k.last(328).drawn(4096);
        assert_eq!(d.len(), 328);
        assert_eq!(d[0], (99_672, 99_672.0));
        assert_eq!(d[327], (99_999, 99_999.0));
        // more than has come is what has come
        assert_eq!(k.last(200_000).drawn(4096)[0].0, 0);
    }

    #[test]
    fn a_long_window_reaches_back_as_asked_and_keeps_a_single_samples_peak() {
        let fs = 32_768.0;
        let n = (70.0 * fs) as u64;
        let spike = n - (45.0 * fs) as u64;
        let k = kept(fs, n, |i| {
            if i == spike {
                9.0
            } else {
                (i % 7) as f32 * 0.1
            }
        });
        for (seconds, peak) in [(2.0, false), (30.0, false), (60.0, true)] {
            let frames = (seconds * fs) as u64;
            let d = k.last(frames).drawn(4096);
            assert!(
                d.len() <= 4096 && d.len() > 2000,
                "{seconds} s: {}",
                d.len()
            );
            assert!(
                d.windows(2).all(|w| w[0].0 < w[1].0),
                "{seconds} s: in order"
            );
            let span = (n - d[0].0) as f64 / fs;
            assert!(
                (span - seconds).abs() < 0.05,
                "{seconds} s asked, {span} drawn"
            );
            assert_eq!(d.iter().any(|p| p.1 == 9.0), peak, "{seconds} s");
        }
        let d = k.last(60 * 32_768).drawn(4096);
        let at = d.iter().find(|p| p.1 == 9.0).unwrap().0;
        assert!(at.abs_diff(spike) <= RUN, "{at} for {spike}");
        // what is kept is bounded
        assert_eq!(k.raw.len(), RAW_KEEP);
        assert!(k.runs.len() <= k.keep_runs);
    }

    #[test]
    fn samples_that_do_not_follow_on_start_the_trace_again() {
        let mut k = kept(1000.0, 5_000, |_| 1.0);
        k.push(9_000, (0..100).map(|_| 2.0));
        let d = k.last(60_000).drawn(4096);
        assert_eq!((d.len(), d[0]), (100, (9_000, 2.0)));
    }
}
