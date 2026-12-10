//! The size limits of the first version, and the split of a record too long
//! for one law-file call.

use crate::engine::{LevelRule, RungRule};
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

/// **The identification level's rule when the setup does not name one.**
/// The owner's decision (2026-11-29): identification once, at the first
/// rung's drive level ([`LevelRule::FirstRungDrive`]); the model is not
/// retaken at each rung. The design's rule, a control 20 dB under its
/// reference ([`LevelRule::UnderReference`]), stays selectable. This is the
/// one place the default is set.
pub const DEFAULT_LEVEL_RULE: LevelRule = LevelRule::FirstRungDrive;

/// **How a rung is left when the setup does not say.** The owner's decision
/// (2026-11-29): a lower rung is left when the error has stopped falling and
/// no guard has tripped, and only full level is judged against the
/// tolerance ([`RungRule::WhenSettled`]). Leaving a rung only on a pass
/// ([`RungRule::OnPass`], the design's rule) stays selectable. This is the
/// one place the default is set.
pub const DEFAULT_RUNG_RULE: RungRule = RungRule::WhenSettled;

/// [`RungRule::WhenSettled`]: a lower rung is left on a plateau, when the
/// worst control's rms error on the last play is within this fraction
/// (relative) of the best seen at the rung, or improved on it by less than
/// this fraction. A rise of more than this fraction from one play to the
/// next is growth; a smaller one is the plateau's own scatter.
pub const SETTLED_IMPROVEMENT_FRACTION: f64 = 0.05;

/// [`RungRule::WhenSettled`]: the fewest plays at a rung before its plateau
/// may be left.
pub const PLATEAU_MIN_PLAYS: u32 = 2;

/// A run whose worst control's error has grown on this many plays in a row
/// at one rung ends there as diverged.
pub const DIVERGED_RISES: usize = 2;

/// A run ends as diverged when the worst control's error after a play is
/// more than this times the best at its rung (the rung's first play sets
/// that best). A rung's first play is not compared with the rung before: on
/// a structure that changes with level it is often well over the rung
/// before's best on runs that go on to complete.
pub const DIVERGED_FACTOR: f64 = 1.5;

/// A rung below full level may be left, by the rung rule or by the
/// operator's jump up, only when every control's rms error on the rung's
/// best play is at most this many times its tolerance (its gate): 50 % at
/// the default 10 %. A rung on a plateau above it ends the run as not
/// converged there. Only full level is judged against the tolerance itself.
///
/// Basis, provisional until the screen's data confirms it: on the four
/// tuning structures of the testbed no completed run left a rung above
/// 49.4 % (288 rungs left, 11 % of them above 30 %), while 91 % of the
/// rungs left by runs on a shaped reference that then diverged were above
/// 50 %. Without it a law whose error grows only at rung changes climbs to
/// full level with nothing but the envelope to stop it.
pub const RUNG_LEAVE_MAX_TOLERANCES: f64 = 5.0;

/// The widest envelope abort band a setup may enter, a fraction of each
/// control's reference peak: the envelope is the one guard on a law whose
/// error grows only at rung changes, so it cannot be set out of the way.
/// The alarm band is at most the abort band.
pub const MAX_ENVELOPE_ABORT_FRAC: f64 = 1.0;

/// The first drive's bound by default: each control's predicted response
/// peak at most twice its reference's. Single-output TWR's default and the
/// engine tests' value. A first drive that inverts the model exactly
/// predicts close to the reference's own peak, above or below it by chance,
/// so a ratio of 1 refuses such a drive on some references and not others.
pub const DEFAULT_FIRST_DRIVE_RATIO: f64 = 2.0;

/// The largest rise a setup may allow the drive's peak or a line of it
/// from one call to the next, dB. The shipped `matrix` declares growth
/// limits of 120 dB a play (A-19; the law SDK's `MATRIX_GROWTH_LIMITS`, not
/// the law math's default of 6 dB), so a controller limit above that adds nothing a
/// law can use, and with no bound a setup at 1,000 dB left the ceiling as
/// the only bound on growth between plays.
pub const MAX_RISE_DB: f64 = 120.0;

/// The largest first-drive ratio a setup may enter: ten times the
/// reference's peak, five times the default. Single-output TWR's shell
/// bounds its ratio at 10 too.
pub const MAX_FIRST_DRIVE_RATIO: f64 = 10.0;

/// The unseen drive's share of the whole drive's energy that raises
/// the alarm, percent, by default. The built-in laws read at most 0.03
/// percent on the law check's wide rows.
pub const DEFAULT_UNSEEN_SHARE_ALARM_PCT: f64 = 5.0;

/// The unseen drive's share that stops the play before it is sent, percent,
/// by default: an opposition ratio of 1.12 when all of the drive is in
/// the band.
pub const DEFAULT_UNSEEN_SHARE_STOP_PCT: f64 = 20.0;

/// The unseen drive's peak on any drive, as a share of that drive's
/// ceiling, that raises the alarm, percent, by default. The built-in laws
/// read at most 0.05 percent of a 10 V ceiling on the law check's wide
/// rows.
pub const DEFAULT_UNSEEN_PEAK_ALARM_PCT: f64 = 10.0;

/// The unseen drive's peak on any drive, as a share of its ceiling, that
/// stops the play before it is sent, percent, by default.
pub const DEFAULT_UNSEEN_PEAK_STOP_PCT: f64 = 25.0;

/// The most a setup may enter for any of the unseen drive's limits,
/// percent: a share is at most the whole, and a peak over the ceiling is
/// the ceiling's to refuse. A setup that wants a limit gone sets it off.
pub const MAX_UNSEEN_LIMIT_PCT: f64 = 100.0;

/// Samples in a row outside the envelope's abort band that abort, by
/// default: 1, the first sample over the band (ruling A-20, which withdrew
/// A-10's 8). With 8 in a row, a tone between 512 and 1,500 Hz at
/// 8192 Hz reaching 2.6 to 4.2 times the abort band never tripped in a
/// 1 s play: the count, reset by any sample back inside, could not see it.
pub const DEFAULT_ENVELOPE_POINTS_OUT: u32 = 1;

/// The most samples in a row a setup may allow outside the envelope's abort
/// band before it aborts. With the abort band capped, a large count was a
/// second way to set the envelope aside. The default is
/// [`DEFAULT_ENVELOPE_POINTS_OUT`].
pub const MAX_ENVELOPE_POINTS_OUT: u32 = 64;

/// The probe before identification plays every drive this far under the
/// identification's highest drive, dB. It measures the pipeline lag and
/// gives each level rule what it needs. Nothing is known of the structure's
/// gain before it plays, so it is low: at -20 dB the first simulator plate
/// read 9 dB over its full level.
pub const PROBE_LEVEL_DB: f64 = -60.0;

/// The probe's length in grid blocks.
pub const PROBE_BLOCKS: usize = 16;

/// Identification's averages: this many grid blocks per drive, and never
/// fewer than [`IDENTIFICATION_MIN_BLOCKS`].
pub const IDENTIFICATION_BLOCKS_PER_DRIVE: usize = 8;
/// See [`IDENTIFICATION_BLOCKS_PER_DRIVE`].
pub const IDENTIFICATION_MIN_BLOCKS: usize = 32;

/// The overlap of identification's averages.
pub const IDENTIFICATION_OVERLAP: f64 = 0.5;

/// An excitation's measured peak is held at or under this share of its
/// drive's ceiling. The peak is measured on the record actually generated,
/// not taken from a crest allowance: a Gaussian record's crest is not
/// bounded (Linear 4x4's identification read 4.96).
pub const EXCITATION_PEAK_MARGIN: f64 = 0.9;

/// Identification rises from the probe to its level in steps of at most
/// this, dB, each a probe-length check play under the watch. After each the
/// control levels are measured again and the identification level backed
/// off if a control would pass the rule's level.
pub const IDENTIFICATION_STEP_DB: f64 = 10.0;

/// The most check plays identification takes: the probe is
/// [`PROBE_LEVEL_DB`] under the highest identification drive, so this many
/// steps of [`IDENTIFICATION_STEP_DB`] and the identification itself cover
/// the whole rise.
pub const IDENTIFICATION_MAX_STEPS: usize = 5;

/// A control is identified when at least this share of its lines in the band
/// is trusted; under it the run holds (`coherence_hold`).
pub const MIN_TRUSTED_SHARE: f64 = 0.5;

/// The quiet frames before and after every record are at least the derived
/// pipeline lag and one block, and never fewer than this.
pub const MIN_QUIET_FRAMES: usize = 2048;

/// Input overload: a sample at this fraction of its channel's range raises
/// the alarm; at [`hertzforge_hal::INPUT_OVERLOAD_FRACTION`] the play stops.
pub const INPUT_OVERLOAD_ALARM_FRACTION: f64 = 0.9;

/// Loss of response: over a window of this length, seconds, where the
/// reference's rms is at least [`RESPONSE_LOSS_ACTIVE_FRACTION`] of its whole
/// rms, a control whose rms is under [`RESPONSE_LOSS_FRACTION`] of the
/// reference's in that window has lost its response.
pub const RESPONSE_LOSS_WINDOW_S: f64 = 0.25;
/// See [`RESPONSE_LOSS_WINDOW_S`].
pub const RESPONSE_LOSS_ACTIVE_FRACTION: f64 = 0.1;
/// See [`RESPONSE_LOSS_WINDOW_S`] (-40 dB).
pub const RESPONSE_LOSS_FRACTION: f64 = 0.01;

/// The alignment check: the measured response matches the model's prediction
/// of it at the lag in force to within this many frames, or the play trips
/// `alignment` (single-output TWR's default).
pub const ALIGNMENT_FRAMES: usize = 1;

/// The search either side of the lag in force for the alignment check,
/// frames.
pub const ALIGNMENT_SEARCH_FRAMES: usize = 16;

/// A law call's budget: this fraction of the record's length in seconds, the
/// record taken as at least [`MIN_BUDGET_BASIS_S`] (single-output TWR's).
pub const LAW_BUDGET_FRACTION: f64 = 0.25;
/// See [`LAW_BUDGET_FRACTION`].
pub const MIN_BUDGET_BASIS_S: f64 = 4.0;
/// The first solve's budget, a multiple of a call's: the seed is the call
/// that builds what the later ones reuse.
pub const FIRST_SOLVE_BUDGET_FACTOR: f64 = 4.0;

/// Short-time rms: windows of this length, seconds.
pub const SHORT_TIME_RMS_WINDOW_S: f64 = 0.1;

/// The drive's peak rise is counted against the drive in force only above
/// this floor, dB under the largest line.
pub const LINE_RISE_FLOOR_DB: f64 = 40.0;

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

/// The widest a control's envelope may be when it is judged against its
/// reachable reference, as a multiple of the envelope its own reference
/// gives: a reachable target can narrow the band, never widen it.
pub const REACHABLE_BAND_FACTOR: f64 = 1.0;
