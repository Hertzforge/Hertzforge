//! The drive's ends at rest: every drive a law answers is tapered at both
//! ends before any guard judges it, by single-output TWR's rule, so every
//! play starts and ends at 0 V.
//!
//! The rule is single-output TWR's: the outer half of the quiet lead-in and
//! of the quiet time after the section (the lead-out and the padding to a
//! power of two) falls to zero on a raised cosine, `0` at the record's first
//! and last frame and rising to just under `1` at the inner end of the
//! taper. With quiet margins of 2 frames or more the section and the inner
//! halves of the margins are untouched. The one difference: a quiet margin
//! of 0 or 1 frames, where that rule would taper nothing, is given a taper
//! of one frame, the record's end frame set to 0 V, so the ends are at rest
//! whatever the setup's lead-in and lead-out. With a margin of 1 frame that
//! frame is the margin's own; with a margin of 0 it is the section's end
//! frame, the one frame of the section the taper changes. Every drive of a
//! record shares the one window.

use hertzforge_mimo_twr_law_math::clamp::clamp_line;
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft};
use hertzforge_mimo_twr_law_math::Refusal;
use hertzforge_sdm::C64;

/// The most times the line growth cap is applied to a drive at rest, its
/// change tapered each time ([`RestTaper::keep_rest`]). Each round leaves
/// over the cap about half of what the last left (measured on a drive asking
/// for 12 dB against a 10 dB cap: 0.64, 0.30, 0.14 and 0.07 dB); what is
/// left after the last is taken off by scaling every drive by one factor.
pub const REST_LINE_ROUNDS: usize = 4;

/// What [`RestTaper::cap_lines`] did to a drive.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LineCap {
    /// The worst line's rise over the drive in force, dB, measured on the
    /// answer as [`RestTaper::cap_lines`] is given it: already tapered to
    /// rest, before the line cap. Not the law's answer as it came: a rise
    /// the law asked for only in the tapered ends of the quiet margins reads
    /// lower here. `None` when no line could be compared.
    pub asked_db: Option<f64>,
    /// The rounds in which a line was over the cap and clamped (0: none
    /// was).
    pub rounds: usize,
    /// The one factor every drive was scaled by after the last round: 1
    /// when nothing was left over the cap, under 1 otherwise, never over 1.
    pub scale: f64,
}

impl LineCap {
    /// Whether any line was over the cap.
    pub fn clamped(&self) -> bool {
        self.rounds > 0
    }
}

/// `0` at `i = 0`, rising to just under `1` at `i = len - 1`.
fn rise(i: usize, len: usize) -> f64 {
    0.5 - 0.5 * (std::f64::consts::PI * i as f64 / len as f64).cos()
}

/// The rest taper of one record layout: `head` frames at the start and
/// `tail` at the end of every `record_len`-frame drive.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct RestTaper {
    pub record_len: usize,
    pub head: usize,
    pub tail: usize,
}

impl RestTaper {
    /// The taper of a record of `record_len` frames whose section starts at
    /// `section_start` and is `section_len` frames long: half the lead-in at
    /// the start and half the quiet time after the section at the end, each
    /// at least one frame. `None` for a record under 2 frames or a section
    /// that does not fit it.
    pub fn new(record_len: usize, section_start: usize, section_len: usize) -> Option<Self> {
        let after = record_len.checked_sub(section_start.checked_add(section_len)?)?;
        if record_len < 2 {
            return None;
        }
        Some(RestTaper {
            record_len,
            head: (section_start / 2).max(1),
            tail: (after / 2).max(1),
        })
    }

    /// The taper's weight at frame `i` of a record: 1 away from the ends.
    pub fn weight(&self, i: usize) -> f64 {
        if i < self.head {
            rise(i, self.head)
        } else if i + self.tail >= self.record_len {
            rise(self.record_len - 1 - i, self.tail)
        } else {
            1.0
        }
    }

    /// Taper every record of `x` (records of `record_len` frames, one after
    /// another) at both ends. A length that is not whole records is left as
    /// it is (the caller refuses it).
    pub fn apply(&self, x: &mut [f64]) {
        let n = self.record_len;
        if !x.len().is_multiple_of(n) {
            return;
        }
        for rec in x.chunks_exact_mut(n) {
            for (i, v) in rec.iter_mut().enumerate().take(self.head) {
                *v *= rise(i, self.head);
            }
            for (j, v) in rec.iter_mut().rev().enumerate().take(self.tail) {
                *v *= rise(j, self.tail);
            }
        }
    }

    /// `at_rest` (already tapered) moved toward `changed` with the change
    /// tapered: `at_rest + w (changed - at_rest)`. A change a guard makes in
    /// frequency to a tapered drive spreads to its ends; this keeps the ends
    /// at rest and applies the taper once to the law's answer and the change
    /// together (`w (answer + change)`), never twice to the answer.
    pub fn keep_rest(&self, at_rest: &mut [f64], changed: &[f64]) {
        let n = self.record_len;
        if at_rest.len() != changed.len() || !at_rest.len().is_multiple_of(n) {
            return;
        }
        for (k, (a, c)) in at_rest.iter_mut().zip(changed).enumerate() {
            *a += self.weight(k % n) * (c - *a);
        }
    }
}

impl RestTaper {
    /// The line growth cap on `cand`, an answer already at rest, against
    /// `old`, the drive in force (`nd` drives of `record_len` frames each):
    /// no record line's norm over the drives may exceed `10^(max_db / 20)`
    /// times the larger of its norm in `old` and `base`.
    ///
    /// Each line over the cap is clamped to it, and the change the clamp
    /// makes is tapered ([`Self::keep_rest`]), which keeps the ends at rest
    /// but moves the lines a little, so the cap is applied again to the
    /// result, up to [`REST_LINE_ROUNDS`] times. Whatever is still over it
    /// then is taken off by scaling every drive by the one factor that
    /// brings the worst line to its cap. The factor is never over 1, so the
    /// scaling only lowers the drive: every line ends at or under its cap
    /// (to rounding) and the ends stay at rest.
    pub fn cap_lines(
        &self,
        old: &[f64],
        cand: &mut [f64],
        nd: usize,
        max_db: f64,
        base: f64,
    ) -> Result<LineCap, Refusal> {
        let n = self.record_len;
        let lines = n / 2 + 1;
        let os = channels_rfft(old, nd, n)?;
        let line = |s: &[C64], k: usize| (0..nd).map(|d| s[d * lines + k]).collect::<Vec<_>>();
        let norm = |v: &[C64]| v.iter().map(|x| x.norm_sqr()).sum::<f64>().sqrt();
        let mut cap = LineCap {
            asked_db: None,
            rounds: 0,
            scale: 1.0,
        };
        for round in 0..REST_LINE_ROUNDS {
            let mut cs = channels_rfft(cand, nd, n)?;
            let mut worst = f64::NEG_INFINITY;
            let mut this = false;
            for k in 0..lines {
                let o = line(&os, k);
                let mut c = line(&cs, k);
                let (no, nn) = (norm(&o).max(base), norm(&c));
                if no > 0.0 && nn > 0.0 {
                    worst = worst.max(20.0 * (nn / no).log10());
                }
                if clamp_line(&o, &mut c, max_db, base) {
                    this = true;
                    for d in 0..nd {
                        cs[d * lines + k] = c[d];
                    }
                }
            }
            if round == 0 {
                cap.asked_db = worst.is_finite().then_some(worst);
            }
            if !this {
                break;
            }
            let c = channels_irfft(&cs, nd, n)?;
            self.keep_rest(cand, &c);
            cap.rounds += 1;
        }
        if cap.clamped() {
            let cs = channels_rfft(cand, nd, n)?;
            let most = 10f64.powf(max_db / 20.0);
            cap.scale = (0..lines)
                .map(|k| {
                    let (no, nn) = (norm(&line(&os, k)).max(base), norm(&line(&cs, k)));
                    if nn > no * most {
                        no * most / nn
                    } else {
                        1.0
                    }
                })
                .fold(1.0f64, f64::min);
            if cap.scale < 1.0 {
                cand.iter_mut().for_each(|v| *v *= cap.scale);
            }
        }
        Ok(cap)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_rest_taper_brings_both_ends_to_rest_and_leaves_the_section_alone() {
        // A 1024-frame record, the section 600 frames from frame 128.
        let t = RestTaper::new(1024, 128, 600).unwrap();
        assert_eq!((t.head, t.tail), (64, 148));
        let mut d = vec![1.0; 2 * 1024];
        t.apply(&mut d);
        for rec in d.chunks(1024) {
            assert_eq!(rec[0], 0.0);
            assert_eq!(rec[1023], 0.0);
            for (k, v) in rec.iter().enumerate().take(1024 - 148).skip(64) {
                assert_eq!(*v, 1.0, "frame {k}");
            }
            assert!(rec[1] > 0.0 && rec[1] < rec[63]);
            for (k, v) in rec.iter().enumerate() {
                assert_eq!(*v, t.weight(k), "frame {k}");
            }
        }
    }

    /// A quiet margin of 0 or 1 frames is given a taper of one frame: the
    /// record's end frame is set to 0 V and nothing else is changed. With a
    /// margin of 0 that frame is the section's own end frame, the one frame
    /// of the section the taper changes; with a margin of 1 it is the
    /// margin's frame, and the section is untouched.
    #[test]
    fn a_margin_under_two_frames_still_rests_its_end_frame() {
        // No margin: frames 0 and 1023 are the section's first and last.
        let t = RestTaper::new(1024, 0, 1024).unwrap();
        assert_eq!((t.head, t.tail), (1, 1));
        let mut d = vec![1.0; 1024];
        t.apply(&mut d);
        assert_eq!((d[0], d[1], d[1022], d[1023]), (0.0, 1.0, 1.0, 0.0));
        // A margin of 1 frame each side: the section, frames 1 to 1022, is
        // untouched.
        let t = RestTaper::new(1024, 1, 1022).unwrap();
        assert_eq!((t.head, t.tail), (1, 1));
        let mut d = vec![1.0; 1024];
        t.apply(&mut d);
        assert_eq!((d[0], d[1023]), (0.0, 0.0));
        assert!(d[1..1023].iter().all(|v| *v == 1.0));
        assert!(RestTaper::new(1024, 600, 600).is_none());
        assert!(RestTaper::new(1, 0, 1).is_none());
    }

    /// Every line of `x` against `old`'s at the cap: the worst line's norm
    /// over its cap (under 1 when every line is within it).
    fn worst_over_cap(
        t: &RestTaper,
        old: &[f64],
        x: &[f64],
        nd: usize,
        max_db: f64,
        base: f64,
    ) -> f64 {
        let n = t.record_len;
        let lines = n / 2 + 1;
        let (os, xs) = (
            channels_rfft(old, nd, n).unwrap(),
            channels_rfft(x, nd, n).unwrap(),
        );
        let norm = |s: &[C64], k: usize| {
            (0..nd)
                .map(|d| s[d * lines + k].norm_sqr())
                .sum::<f64>()
                .sqrt()
        };
        (0..lines)
            .map(|k| norm(&xs, k) / (norm(&os, k).max(base) * 10f64.powf(max_db / 20.0)))
            .fold(0.0f64, f64::max)
    }

    /// Two drives of a 512-frame record at rest, the section 256 frames from
    /// frame 128, and the floor under which a line's cap does not fall: 40
    /// dB under the top line, the engine's rule.
    fn at_rest_pair() -> (RestTaper, Vec<f64>, f64) {
        let t = RestTaper::new(512, 128, 256).unwrap();
        let mut old: Vec<f64> = (0..2 * 512)
            .map(|k| (k as f64 * 0.21).sin() + 0.5 * (k as f64 * 0.05).cos())
            .collect();
        t.apply(&mut old);
        let os = channels_rfft(&old, 2, 512).unwrap();
        let top = (0..257)
            .map(|k| (os[k].norm_sqr() + os[257 + k].norm_sqr()).sqrt())
            .fold(0.0f64, f64::max);
        (t, old, top * 1e-2)
    }

    /// An answer asking 12 dB over the drive in force against a 10 dB cap:
    /// the clamp's change, tapered, still leaves lines over the cap after
    /// the last round, and that is scaled off. The scale is under 1 (the
    /// drive is only lowered), nothing is left over the cap, the ends stay
    /// at rest, and without the scaling a line would be over it.
    #[test]
    fn a_line_left_over_its_cap_after_the_rounds_is_scaled_off_and_nothing_over_it_remains() {
        let (t, old, base) = at_rest_pair();
        let max_db = 10.0;
        let mut cand: Vec<f64> = old.iter().map(|v| 4.0 * v).collect();
        t.apply(&mut cand);
        let cap = t.cap_lines(&old, &mut cand, 2, max_db, base).unwrap();
        let over = worst_over_cap(&t, &old, &cand, 2, max_db, base);
        let unscaled: Vec<f64> = cand.iter().map(|v| v / cap.scale).collect();
        let over_unscaled = worst_over_cap(&t, &old, &unscaled, 2, max_db, base);
        eprintln!("{cap:?}: worst line at {over} of its cap; {over_unscaled} before the scale");
        assert_eq!(cap.rounds, REST_LINE_ROUNDS, "{cap:?}");
        assert!(cap.scale > 0.0 && cap.scale < 1.0, "{cap:?}");
        assert!(over_unscaled > 1.0 + 1e-6, "{over_unscaled}");
        assert!(over <= 1.0 + 1e-12, "a line at {over} of its cap");
        for rec in cand.chunks(512) {
            assert_eq!((rec[0], rec[511]), (0.0, 0.0));
        }
    }

    /// An answer within the cap is not touched: no round, a scale of 1, the
    /// same samples.
    #[test]
    fn an_answer_within_the_line_cap_is_left_as_it_came() {
        let (t, old, base) = at_rest_pair();
        let mut cand: Vec<f64> = old.iter().map(|v| 1.5 * v).collect();
        let came = cand.clone();
        let cap = t.cap_lines(&old, &mut cand, 2, 10.0, base).unwrap();
        assert_eq!((cap.rounds, cap.scale), (0, 1.0));
        assert_eq!(cand, came);
        let asked = cap.asked_db.unwrap();
        assert!((asked - 20.0 * 1.5f64.log10()).abs() < 1e-9, "{asked}");
    }

    #[test]
    fn keeping_rest_tapers_the_answer_and_the_change_once() {
        let t = RestTaper::new(256, 64, 128).unwrap();
        let answer: Vec<f64> = (0..256).map(|k| 1.0 + (k as f64 * 0.1).sin()).collect();
        let change: Vec<f64> = (0..256).map(|k| 0.3 * (k as f64 * 0.37).cos()).collect();
        let mut x = answer.clone();
        t.apply(&mut x);
        let changed: Vec<f64> = x.iter().zip(&change).map(|(a, c)| a + c).collect();
        t.keep_rest(&mut x, &changed);
        let mut once: Vec<f64> = answer.iter().zip(&change).map(|(a, c)| a + c).collect();
        t.apply(&mut once);
        for (k, (a, b)) in x.iter().zip(&once).enumerate() {
            assert!((a - b).abs() <= 1e-15, "frame {k}: {a} {b}");
        }
        assert_eq!((x[0], x[255]), (0.0, 0.0));
    }
}
