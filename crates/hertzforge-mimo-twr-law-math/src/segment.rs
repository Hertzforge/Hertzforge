//! The segment split of the segmented law call: a record of `N` frames (a
//! power of two) is cut into `2 N / L - 1` segments of `L` frames (a power
//! of two, `L <= N`), each starting `L / 2` after the one before, and the
//! segments a law returns are joined by a cross-fade whose windows sum to
//! one at every frame.
//!
//! - **The split** is plain: a segment is the records' frames under it, not
//!   windowed, so a law sees the reference, the response and the drive in
//!   force as they are.
//! - **The join** weights each returned segment by its window and adds them.
//!   The window is the periodic Hann window `sin^2(pi i / L)`, whose two
//!   overlapping halves sum to one; the first segment's first half and the
//!   last segment's last half are one, since nothing overlaps them. A
//!   frame's drive is mostly the drive of the segment it sits in the middle
//!   of, so a law's errors at a segment's edges (where a transform sees the
//!   segment as periodic) are faded out.
//! - **A drive passed through unchanged is joined back exactly**, since the
//!   windows sum to one: only what a law changes is cross-faded.
//!
//! [`SegmentPlan::for_cap`] chooses the largest segment that keeps
//! `channel weight x L` within a cap, as the host does for a law file.

use crate::law::{RecordLaw, Step};
use crate::refusal::Refusal;
use crate::spectrum::valid_len;
use std::f64::consts::PI;

/// How a record is cut.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct SegmentPlan {
    /// The record's frames.
    pub record_len: usize,
    /// Each segment's frames.
    pub segment_len: usize,
}

impl SegmentPlan {
    /// A plan of `segment_len` frames over `record_len` frames, both powers
    /// of two of at least 4, the segment no longer than the record.
    pub fn new(record_len: usize, segment_len: usize) -> Result<Self, Refusal> {
        if !valid_len(record_len) || !valid_len(segment_len) || segment_len > record_len {
            return Err(Refusal::Segment(format!(
                "a segment of {segment_len} frames over a record of {record_len}: both must \
                 be powers of two of at least 4 and the segment no longer than the record"
            )));
        }
        Ok(SegmentPlan {
            record_len,
            segment_len,
        })
    }

    /// The largest power-of-two segment with `weight x segment_len <= cap`
    /// (the whole record when it fits). `weight` is what one frame costs,
    /// for a law file `2 x controls + limits + 2 x drives`, since each call
    /// carries its segment's reference beside the response.
    pub fn for_cap(record_len: usize, weight: usize, cap: usize) -> Result<Self, Refusal> {
        if weight == 0 {
            return Err(Refusal::Segment("a frame weight of zero".into()));
        }
        let mut len = record_len;
        while len >= 4 && weight * len > cap {
            len /= 2;
        }
        Self::new(record_len, len)
    }

    /// The number of segments, `2 N / L - 1` (one when the segment is the
    /// record).
    pub fn count(&self) -> usize {
        if self.segment_len == self.record_len {
            1
        } else {
            2 * self.record_len / self.segment_len - 1
        }
    }

    /// Frames between segment starts.
    pub fn hop(&self) -> usize {
        self.segment_len / 2
    }

    /// The first frame of segment `s`.
    pub fn start(&self, s: usize) -> usize {
        s * self.hop()
    }

    /// The window of segment `s`, `segment_len` values.
    pub fn window(&self, s: usize) -> Vec<f64> {
        let l = self.segment_len;
        let last = self.count() - 1;
        (0..l)
            .map(|i| {
                if (s == 0 && i < l / 2) || (s == last && i >= l / 2) {
                    1.0
                } else {
                    let x = (PI * i as f64 / l as f64).sin();
                    x * x
                }
            })
            .collect()
    }

    fn check_records(&self, what: &'static str, x: &[f64], channels: usize) -> Result<(), Refusal> {
        if channels == 0 || x.len() != channels * self.record_len {
            return Err(Refusal::RecordLength { what, len: x.len() });
        }
        Ok(())
    }

    /// Segment `s` of a flat record set of `channels` channels: flat,
    /// `channels x segment_len`.
    pub fn split(&self, x: &[f64], channels: usize, s: usize) -> Result<Vec<f64>, Refusal> {
        self.check_records("records to split", x, channels)?;
        if s >= self.count() {
            return Err(Refusal::Segment(format!("segment {s} of {}", self.count())));
        }
        let (n, l, a) = (self.record_len, self.segment_len, self.start(s));
        let mut out = Vec::with_capacity(channels * l);
        for c in 0..channels {
            out.extend_from_slice(&x[c * n + a..c * n + a + l]);
        }
        Ok(out)
    }

    /// Join returned segments (each flat, `channels x segment_len`) into a
    /// flat record set by the windows.
    pub fn join(&self, segments: &[Vec<f64>], channels: usize) -> Result<Vec<f64>, Refusal> {
        if segments.len() != self.count() {
            return Err(Refusal::Segment(format!(
                "{} segments returned, {} expected",
                segments.len(),
                self.count()
            )));
        }
        let (n, l) = (self.record_len, self.segment_len);
        let mut out = vec![0.0; channels * n];
        for (s, seg) in segments.iter().enumerate() {
            if seg.len() != channels * l {
                return Err(Refusal::Segment(format!(
                    "segment {s} holds {} values, {} expected",
                    seg.len(),
                    channels * l
                )));
            }
            let w = self.window(s);
            let a = self.start(s);
            for c in 0..channels {
                for i in 0..l {
                    out[c * n + a + i] += w[i] * seg[c * l + i];
                }
            }
        }
        Ok(out)
    }
}

fn joined(plan: &SegmentPlan, steps: Vec<Step>, drives: usize) -> Result<Step, Refusal> {
    let corrected_lines = steps.iter().map(|s| s.corrected_lines).sum();
    let clamped_lines = steps.iter().map(|s| s.clamped_lines).sum();
    let dropped_lines = steps.iter().map(|s| s.dropped_lines).sum();
    let mut peak_scale = vec![1.0f64; drives];
    for s in &steps {
        for (p, v) in peak_scale.iter_mut().zip(&s.peak_scale) {
            *p = p.min(*v);
        }
    }
    let drives_out: Vec<Vec<f64>> = steps.into_iter().map(|s| s.drive).collect();
    Ok(Step {
        drive: plan.join(&drives_out, drives)?,
        corrected_lines,
        clamped_lines,
        dropped_lines,
        peak_scale,
    })
}

/// A law's seed called once per segment and joined. The counts are summed
/// over segments and the peak scale is the smallest any segment used.
pub fn seed_segmented(
    law: &dyn RecordLaw,
    plan: &SegmentPlan,
    reference: &[f64],
) -> Result<Step, Refusal> {
    let n = law.controls();
    let steps = (0..plan.count())
        .map(|s| law.seed(&plan.split(reference, n, s)?))
        .collect::<Result<Vec<_>, _>>()?;
    joined(plan, steps, law.drives())
}

/// A law's iterate called once per segment and joined.
pub fn iterate_segmented(
    law: &dyn RecordLaw,
    plan: &SegmentPlan,
    reference: &[f64],
    response: &[f64],
    drive: &[f64],
) -> Result<Step, Refusal> {
    let (n, m) = (law.controls(), law.drives());
    plan.check_records("drive", drive, m)?;
    let steps = (0..plan.count())
        .map(|s| {
            law.iterate(
                &plan.split(reference, n, s)?,
                &plan.split(response, n, s)?,
                &plan.split(drive, m, s)?,
            )
        })
        .collect::<Result<Vec<_>, _>>()?;
    joined(plan, steps, m)
}
