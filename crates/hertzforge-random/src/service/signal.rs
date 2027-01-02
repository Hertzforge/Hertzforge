//! A control signal lost while the drive is on: an amplifier that cut out, a cable or a gauge
//! that let go.
//!
//! The control law and the envelope work on spectra averaged over loops, so a signal gone for a
//! second or two reads there as a control a few dB low, and comes back into a drive nobody took
//! down. This judges the signal itself, block by block as the station delivers it: each control
//! channel's RMS over a short span against what the same channel read over the last whole loop,
//! both for the level they answer. Under [`LOST_DB`] of it for the whole span, the signal is lost
//! and the engine stops at once.

use std::collections::VecDeque;

/// How far under what it read a control signal is when it is lost, dB. A law moves a line 2 dB a
/// loop at most, and the level is allowed for.
pub(crate) const LOST_DB: f64 = 20.0;
/// The span judged, s, and the degrees of freedom it holds at least: a spectrum only a few Hz
/// wide has quiet half seconds of its own, and is judged over longer.
pub(crate) const SPAN_S: f64 = 0.5;
const SPAN_DOF: f64 = 20.0;
/// Parts the span is summed in: it is judged each time one fills.
const PARTS: usize = 10;

/// A control signal found lost.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SignalLoss {
    /// The channel's place among the inputs.
    pub slot: usize,
    /// How far under its expected level it read, dB (negative).
    pub level_db: f64,
    /// Over how long, s.
    pub seconds: f64,
}

/// What a control channel reads at 0 dB: its place among the inputs and its mean square.
pub type Expected = (usize, f64);

/// The span a spectrum `psd` at `df` Hz a line is judged over, s: [`SPAN_S`], or as long as it
/// takes to hold [`SPAN_DOF`] degrees of freedom of it.
pub(crate) fn span_s(psd: &[f64], df: f64) -> f64 {
    let (sum, sum2) = psd
        .iter()
        .filter(|p| p.is_finite())
        .fold((0.0, 0.0), |(a, b), p| (a + p, b + p * p));
    if !(sum > 0.0 && sum2 > 0.0 && df > 0.0) {
        return SPAN_S;
    }
    (SPAN_DOF / (2.0 * sum * sum / sum2 * df)).max(SPAN_S)
}

/// One part of the span: each watched channel's sum and sum of squares, and the lowest level the
/// drive was sent at meanwhile (power, 1 at 0 dB).
#[derive(Debug, Clone, Default)]
struct Part {
    frames: usize,
    sums: Vec<(f64, f64)>,
    level: f64,
}

/// The watch over one run's control signals, handed from segment to segment.
#[derive(Debug, Clone, Default)]
pub struct SignalWatch {
    expected: Vec<Expected>,
    fs_hz: f64,
    part_frames: usize,
    /// Parts the level is looked back over: the span, and the drive's way to the response.
    look_back: usize,
    parts: VecDeque<Part>,
    lost: Option<SignalLoss>,
}

impl SignalWatch {
    /// Judge `expected` from here on, over `span_s` at `fs_hz`, for a response `lag` frames
    /// behind the drive. Nothing expected watches nothing.
    pub fn expect(&mut self, expected: Vec<Expected>, fs_hz: f64, span_s: f64, lag: usize) {
        let part = ((span_s * fs_hz / PARTS as f64).ceil() as usize).max(1);
        let slots = |e: &[Expected]| e.iter().map(|e| e.0).collect::<Vec<_>>();
        if part != self.part_frames || slots(&expected) != slots(&self.expected) {
            self.parts.clear();
        }
        self.part_frames = part;
        self.look_back = PARTS + lag.div_ceil(part) + 1;
        self.fs_hz = fs_hz;
        self.expected = expected;
    }

    /// The stream starts anew (a cold start, a hold): what came before it says nothing.
    pub fn restart(&mut self) {
        self.parts.clear();
        self.expected.clear();
        self.lost = None;
    }

    pub fn lost(&self) -> Option<SignalLoss> {
        self.lost
    }

    /// One block of interleaved inputs, `ch` a frame, and the lowest level (power, 1 at 0 dB) the
    /// drive went out at with it.
    pub fn block(&mut self, input: &[f32], ch: usize, level: f64) {
        if self.expected.is_empty() || self.lost.is_some() || ch == 0 {
            return;
        }
        for frame in input.chunks_exact(ch) {
            if self
                .parts
                .back()
                .is_none_or(|p| p.frames >= self.part_frames)
            {
                let mut part = if self.parts.len() > self.look_back {
                    self.parts.pop_front().unwrap_or_default()
                } else {
                    Part::default()
                };
                part.frames = 0;
                part.level = f64::INFINITY;
                part.sums.clear();
                part.sums.resize(self.expected.len(), (0.0, 0.0));
                self.parts.push_back(part);
            }
            let Some(part) = self.parts.back_mut() else {
                return;
            };
            for (sum, &(slot, _)) in part.sums.iter_mut().zip(&self.expected) {
                let x = f64::from(frame.get(slot).copied().unwrap_or(0.0));
                sum.0 += x;
                sum.1 += x * x;
            }
            part.level = part.level.min(level);
            part.frames += 1;
            if part.frames == self.part_frames {
                self.judge();
                if self.lost.is_some() {
                    return;
                }
            }
        }
    }

    fn judge(&mut self) {
        // Until the drive has been on for the whole look-back, its response may not be here yet.
        if self.parts.len() < self.look_back {
            return;
        }
        let back = |n: usize| self.parts.iter().rev().take(n);
        let level = back(self.look_back)
            .map(|p| p.level)
            .fold(f64::INFINITY, f64::min);
        let frames = (PARTS * self.part_frames) as f64;
        let mut worst: Option<SignalLoss> = None;
        for (i, &(slot, at_0_db)) in self.expected.iter().enumerate() {
            let (sum, sum2) = back(PARTS)
                .map(|p| p.sums[i])
                .fold((0.0, 0.0), |a, b| (a.0 + b.0, a.1 + b.1));
            let read = (sum2 / frames - (sum / frames).powi(2)).max(0.0);
            let expected = at_0_db * level;
            if !(expected > 0.0 && expected.is_finite()) {
                continue;
            }
            // An input stuck at one value reads nothing at all.
            let level_db = (10.0 * (read / expected).log10()).max(-200.0);
            if level_db < -LOST_DB && worst.is_none_or(|w| level_db < w.level_db) {
                worst = Some(SignalLoss {
                    slot,
                    level_db,
                    seconds: frames / self.fs_hz,
                });
            }
        }
        self.lost = worst;
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const FS: f64 = 10_000.0;

    /// Repeatable noise of RMS 1, with a 3 g offset the watch must not read as signal.
    struct Noise(u64);
    impl Noise {
        fn next(&mut self) -> f64 {
            let mut u = || {
                self.0 = self
                    .0
                    .wrapping_mul(6364136223846793005)
                    .wrapping_add(1442695040888963407);
                (self.0 >> 33) as f64 / (1u64 << 31) as f64 - 0.5
            };
            (u() + u() + u() + u()) * 3f64.sqrt()
        }
    }

    /// Play `seconds` of one control at amplitude `at(t)` with the drive at level `db(t)`,
    /// answered `lag` frames later; when it was found lost, s.
    fn play(
        seconds: f64,
        lag: usize,
        at: impl Fn(f64) -> f64,
        db: impl Fn(f64) -> f64,
    ) -> Option<f64> {
        let mut w = SignalWatch::default();
        w.expect(vec![(1, 1.0)], FS, SPAN_S, lag);
        let (mut n, block) = (Noise(7), 64);
        for b in 0..(seconds * FS) as usize / block {
            let t = (b * block) as f64 / FS;
            let heard = db(t - lag as f64 / FS);
            let input: Vec<f32> = (0..block)
                .flat_map(|_| {
                    let x = n.next() * at(t) * 10f64.powf(heard / 20.0);
                    [0.0, (x + 3.0) as f32]
                })
                .collect();
            w.block(&input, 2, 10f64.powf(db(t) / 10.0));
            if w.lost().is_some() {
                return Some(t);
            }
        }
        None
    }

    #[test]
    fn a_signal_gone_is_found_within_the_span_and_a_part() {
        for lag in [0, 5800] {
            let t = play(6.0, lag, |t| if t < 3.0 { 1.0 } else { 2e-4 }, |_| 0.0).expect("lost");
            assert!((3.4..=3.57).contains(&t), "lag {lag}: found at {t:.2} s");
        }
    }

    #[test]
    fn a_signal_15_db_low_or_gone_a_moment_is_not_lost() {
        assert_eq!(
            play(6.0, 0, |t| if t < 3.0 { 1.0 } else { 0.18 }, |_| 0.0),
            None
        );
        let blink = |t: f64| if (3.0..3.3).contains(&t) { 0.0 } else { 1.0 };
        assert_eq!(play(6.0, 0, blink, |_| 0.0), None);
    }

    #[test]
    fn a_level_change_is_not_a_loss_however_late_it_is_answered() {
        for lag in [0, 5800, 20_000] {
            // Down 60 dB at once and back up, as a stop, a restart and a step would.
            let db = |t: f64| if (4.0..7.0).contains(&t) { -60.0 } else { 0.0 };
            assert_eq!(play(12.0, lag, |_| 1.0, db), None, "lag {lag}");
        }
    }

    #[test]
    fn a_narrow_spectrum_is_judged_over_longer() {
        assert_eq!(span_s(&[1.0; 1000], 1.0), SPAN_S);
        assert!((span_s(&[0.0, 1.0, 1.0, 0.0], 1.0) - 5.0).abs() < 1e-9);
        assert_eq!(span_s(&[], 1.0), SPAN_S);
    }
}
