//! The size limits of the first version, and the split of a record too long
//! for one law-file call.

use hertzforge_mimo_twr_law_math::segment::SegmentPlan;

/// The most control channels a run controls.
pub const MAX_CONTROLS: usize = 24;

/// The most drives a run commands.
pub const MAX_DRIVES: usize = 12;

/// The most limit channels a run watches.
pub const MAX_LIMITS: usize = 8;

/// The most values a law may report on one call.
pub const MAX_LAW_VALUES: usize = hertzforge_shock_common::law_guard::MAX_LAW_VALUES;

/// The longest record, frames, on the padded grid: a power of two.
pub const MAX_RECORD_LEN: usize = 1 << 20;

/// The most samples a run with a built-in law holds per set of records:
/// (controls + monitors with a reference + limit channels + drives) x frames.
pub const BUILTIN_SAMPLE_CAP: usize = 16_777_216;

/// The most samples one law-file call carries: (2 x controls + limit channels
/// + 2 x drives) x the frames of the call (the record, or one segment of it).
pub const LAW_FILE_SAMPLE_CAP: usize = 4_194_304;

/// The most points on the identification's grid: a power of two.
pub const MAX_GRID_POINTS: usize = 16_384;

/// The default level ladder, dB against full level.
pub const DEFAULT_LADDER_DB: [f64; 5] = [-12.0, -9.0, -6.0, -3.0, 0.0];

/// The most plays at one rung.
pub const MAX_PLAYS_PER_RUNG: u32 = 8;

/// The default gate on each control's rms error about the mean, percent of
/// its reference's rms.
pub const DEFAULT_GATE_PCT: f64 = 10.0;

/// The default multiple-coherence floor under which a control's line is not
/// trusted.
pub const DEFAULT_COHERENCE_FLOOR: f64 = 0.8;

/// The default identification level: a control's rms this far under its
/// reference's rms, dB.
pub const DEFAULT_IDENTIFICATION_LEVEL_DB: f64 = -20.0;

/// The highest drive ceiling, volts peak.
pub const MAX_DRIVE_VPK: f64 = 10.0;

/// Samples a frame of a law-file call carries: every control's reference and
/// response, every limit channel's response, the drive in force and the drive
/// returned.
pub fn law_file_frame_samples(controls: usize, limits: usize, drives: usize) -> usize {
    2 * controls + limits + 2 * drives
}

/// A law file's linear memory cap in the law host, bytes.
pub const LAW_FILE_MEMORY_BYTES: usize = 256 << 20;

/// The bytes a law file holds of what the core hands it, at its largest: the
/// setup's model on `lines` lines (both responses, complex; both coherences;
/// the trusted mask, one byte a flag; the condition numbers), and one call's
/// records over `call_len` frames, the drive it returns included, as f64. The
/// setup's short lists (ceilings, weights, bounds, gates, ladder) are under a
/// kilobyte at the largest sizes and are not counted. The law's own working
/// memory is on top of this.
pub fn law_file_lowered_bytes(
    controls: usize,
    limits: usize,
    drives: usize,
    lines: usize,
    call_len: usize,
) -> usize {
    let model = (controls + limits) * drives * lines * 16
        + (controls + limits) * lines * 8
        + controls * lines
        + lines * 8;
    let call = law_file_frame_samples(controls, limits, drives) * call_len * 8;
    model + call
}

/// Samples a run with a built-in law holds per set of records.
pub fn builtin_samples(
    controls: usize,
    monitors_with_reference: usize,
    limits: usize,
    drives: usize,
    frames: usize,
) -> usize {
    (controls + monitors_with_reference + limits + drives).saturating_mul(frames)
}

/// How a record is split for a law file: the segment's length, the samples
/// two neighbours share, and the count. Mirrors `segmenting` of
/// `wit/control-law/twr-mimo.wit`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct Segmenting {
    pub segment_len: usize,
    pub overlap: usize,
    pub count: usize,
}

impl Segmenting {
    /// The first sample of segment `index`.
    pub fn start(&self, index: usize) -> usize {
        index * (self.segment_len - self.overlap)
    }

    /// Whether the segments cover a record of `record_len` frames exactly:
    /// one segment of the whole record without overlap, or two or more
    /// segments each sharing half its length with each neighbour (the only
    /// overlap the law math plays), the last ending at the record's end.
    pub fn covers(&self, record_len: usize) -> bool {
        if self.count == 1 {
            return self.segment_len == record_len && self.overlap == 0;
        }
        self.count >= 2
            && self.segment_len.is_power_of_two()
            && self.segment_len < record_len
            && self.overlap == self.segment_len / 2
            && self.start(self.count - 1) + self.segment_len == record_len
    }

    /// The split the core makes for a law file of `controls`, `limits` and
    /// `drives` on a record of `record_len` frames (a power of two): `None`
    /// when one call of the whole record fits [`LAW_FILE_SAMPLE_CAP`];
    /// otherwise the longest power-of-two segment that fits, half of it
    /// shared with each neighbour ([`Segmenting::law_file_plan`] as stated).
    /// `None` too when the law math has no plan for it.
    pub fn for_law_file(
        controls: usize,
        limits: usize,
        drives: usize,
        record_len: usize,
    ) -> Option<Segmenting> {
        Self::law_file_plan(controls, limits, drives, record_len)
            .as_ref()
            .and_then(Self::from_plan)
    }

    /// The law math's plan for a law file of `controls`, `limits` and
    /// `drives` on a record of `record_len` frames: the largest power-of-two
    /// segment whose [`law_file_frame_samples`] x frames is within
    /// [`LAW_FILE_SAMPLE_CAP`] (the whole record when it fits). `None` when
    /// the law math refuses the sizes.
    pub fn law_file_plan(
        controls: usize,
        limits: usize,
        drives: usize,
        record_len: usize,
    ) -> Option<SegmentPlan> {
        SegmentPlan::for_cap(
            record_len,
            law_file_frame_samples(controls, limits, drives),
            LAW_FILE_SAMPLE_CAP,
        )
        .ok()
    }

    /// A plan of the law math as a setup states it: `None` for one segment
    /// of the whole record (not split).
    pub fn from_plan(plan: &SegmentPlan) -> Option<Segmenting> {
        (plan.count() > 1).then(|| Segmenting {
            segment_len: plan.segment_len,
            overlap: plan.segment_len - plan.hop(),
            count: plan.count(),
        })
    }
}
