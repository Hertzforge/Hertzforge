//! MIMO time waveform replication laws: the `twr-mimo` world (several drives,
//! several control channels, one whole record at a time, the loop closed
//! between plays).
//!
//! A MIMO TWR law is called between plays, never while one plays:
//! [`TwrMimoLaw::seed`] once before the first play, [`TwrMimoLaw::iterate`]
//! after each played, measured and judged play the controller wants
//! corrected. It returns the next drive at full level, volts, one record per
//! drive, its own fault judgement, up to [`MAX_VALUES`] values its manifest
//! declares, and optionally the lines on which it moved its model.
//!
//! Everything a law sees and returns is at full level. The controller scales
//! the drive to the rung it plays at and refers each measured response back
//! up by that rung's attenuation, so on a structure that changes with level a
//! law sees a linear extrapolation of the rung's response.
//!
//! The SDK hands the law plain Rust ([`Setup`], [`Inputs`]) and takes plain
//! Rust back ([`Outputs`]). The identification is the law math's [`Model`]
//! (`controls x drives` per grid line, on the identification's own grid);
//! [`Setup::context`] gives the rate, the band and the control weights the
//! law math's laws take. [`lines::LineWalk`] walks the record's lines: it
//! interpolates the model to each line, hands the law that line's matrix and
//! the controls' spectra, and transforms the drive back, so no law holds a
//! matrix per record line. [`line_inverse`] is the per-line inverse by shape
//! (square, least squares, least norm).
//!
//! When a record is too long for one call the controller splits it
//! ([`Setup::segmenting`]) and calls the law once per segment, in index
//! order, each call carrying that segment's records only. A law that says so
//! in its manifest ([`ManifestBuilder::segmented`]) accepts that; one that
//! does not is refused a record the controller would split.
//!
//! The controller checks what a law returns before it plays it: one record
//! per drive of the call's length, finite samples, declared values, a
//! well-formed model report, each drive's ceiling, the growth caps and the
//! first-drive bound. A law needs none of that for safety; its answer is a
//! request.
//!
//! ```ignore
//! use hertzforge_law_sdk::twr_mimo::*;
//! use hertzforge_law_sdk::{export_twr_mimo_law, Params};
//!
//! struct Keep { controls: usize, drives: usize }
//!
//! impl TwrMimoLaw for Keep {
//!     fn describe() -> MimoTwrManifest {
//!         ManifestBuilder::new("keep", "0.1.0")
//!             .summary("Keeps the drive in force.")
//!             .shapes(&ALL_SHAPES)
//!             .segmented(true)
//!             .build()
//!     }
//!     fn new(setup: Setup, _params: Params) -> Result<Self, String> {
//!         Ok(Keep { controls: setup.controls, drives: setup.drives })
//!     }
//!     fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
//!         Ok(Outputs::drive(vec![0.0; self.drives * inputs.len_for(self.controls)]))
//!     }
//!     fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String> {
//!         Ok(Outputs::drive(inputs.drive_in_force.clone()))
//!     }
//! }
//!
//! export_twr_mimo_law!(Keep);
//! ```

use crate::__bindings::hertzforge::control_law::types::{
    ChoiceSpec, DiagnosticSpec, IntegerSpec, Manifest, NumberSpec, ParamKind, ParamSpec,
};
use crate::__twr_mimo_bindings::exports::hertzforge::control_law::twr_mimo_law as wit_law;
use crate::{DiagnosticValue, Param, Params};
use core::cell::RefCell;

/// The world's records, as the interface generates them. A law written with
/// this module does not need them; [`Setup`], [`Inputs`] and [`Outputs`] are
/// their plain forms.
pub mod wit {
    pub use crate::__twr_mimo_bindings::hertzforge::control_law::mimo_twr_types::{
        Complex, ControlVerdict, LimitBound, MatrixStack, MimoTwrInputs, MimoTwrOutputs,
        MimoTwrSetup, Model, ModelChange, PlayKind, PlayVerdict, Segmenting, TwrShape,
        TwrTolerance,
    };
}

pub use crate::__twr_mimo_bindings::hertzforge::control_law::mimo_twr_types::MimoTwrManifest;

/// The MIMO TWR laws' mathematics: the model on its grid and its
/// interpolation, the per-line inverse by shape, the growth clamps, the
/// transforms, the segment split and the built-in laws (`matrix`,
/// `gradient`, `paired`). Plain math that builds for `wasm32-wasip2`.
pub use hertzforge_mimo_twr_law_math as math;
pub use math::clamp::GrowthLimits;
pub use math::inverse::{line_inverse, mat_h_vec, mat_vec, LineInverse, Regularization};
pub use math::model::ModelGrid;
pub use math::segment::SegmentPlan;
pub use math::{Context, Model, RecordLaw, Refusal, Shape, Step, C64};

pub mod builtin;
pub mod lines;

/// The most values a MIMO TWR law may report on one call.
pub const MAX_VALUES: usize = 8;

/// The longest record the world carries, frames.
pub const MAX_RECORD_LEN: usize = 1 << 20;

/// Every shape, in the order the world lists them.
pub const ALL_SHAPES: [Shape; 3] = [Shape::Square, Shape::Tall, Shape::Wide];

/// The stable name of a shape: `square`, `more_controls_than_drives` or
/// `fewer_controls_than_drives`.
pub fn shape_name(s: Shape) -> &'static str {
    match s {
        Shape::Square => "square",
        Shape::Tall => "more_controls_than_drives",
        Shape::Wide => "fewer_controls_than_drives",
    }
}

fn shape_to_wit(s: Shape) -> wit::TwrShape {
    match s {
        Shape::Square => wit::TwrShape::Square,
        Shape::Tall => wit::TwrShape::MoreControlsThanDrives,
        Shape::Wide => wit::TwrShape::FewerControlsThanDrives,
    }
}

fn shape_from_wit(s: wit::TwrShape) -> Shape {
    match s {
        wit::TwrShape::Square => Shape::Square,
        wit::TwrShape::MoreControlsThanDrives => Shape::Tall,
        wit::TwrShape::FewerControlsThanDrives => Shape::Wide,
    }
}

fn wit_c(c: &C64) -> wit::Complex {
    wit::Complex { re: c.re, im: c.im }
}

// ---------------------------------------------------------------------------
// Plain values

/// One limit channel's bounds, each absent where it has none.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct LimitBound {
    /// The bound on the channel's peak about its mean, in its units.
    pub peak: Option<f64>,
    /// The bound on its running rms about its mean, in its units.
    pub running_rms: Option<f64>,
    /// The running rms's window, seconds.
    pub rms_window_s: f64,
}

/// How a record is split into segments: the segment's length, the samples
/// two neighbours share and the count.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Segmenting {
    /// Frames in every segment.
    pub segment_len: usize,
    /// Frames two neighbours share.
    pub overlap: usize,
    /// Segments in the record.
    pub count: usize,
}

/// What a MIMO TWR law is built for: fixed for the run.
#[derive(Debug, Clone, PartialEq)]
pub struct Setup {
    /// Control channels.
    pub controls: usize,
    /// Drives the law commands.
    pub drives: usize,
    /// Limit channels.
    pub limits: usize,
    /// The station's sample rate, Hz.
    pub fs_hz: f64,
    /// Frames in every record: a power of two.
    pub record_len: usize,
    /// The replicated section's first frame.
    pub section_start: usize,
    /// The replicated section's length, frames.
    pub section_len: usize,
    /// The count of controls against the count of drives.
    pub shape: Shape,
    /// The band the law corrects, Hz, inclusive.
    pub band_hz: (f64, f64),
    /// Each drive's ceiling at full level, volts peak.
    pub drive_ceiling_v: Vec<f64>,
    /// The identification's controls-by-drives response on its own grid,
    /// with the trust mask per control and line.
    pub model: Model,
    /// The limit channels' response to the drives on the same grid, `lines x
    /// limits x drives`, row-major per line.
    pub limit_response: Vec<C64>,
    /// Each control's multiple coherence, `controls x lines`.
    pub coherence: Vec<f64>,
    /// Each limit channel's multiple coherence, `limits x lines`.
    pub limit_coherence: Vec<f64>,
    /// The floor the trust mask was drawn at: the multiple coherence at or
    /// over which the controller trusts a control's line, when it states it.
    pub coherence_floor: Option<f64>,
    /// The response's condition number on each grid line.
    pub condition: Vec<f64>,
    /// The level the model was taken at, dB against full level, when the
    /// controller could measure it.
    pub identification_level_db: Option<f64>,
    /// Each control's weight in the law's sense of error.
    pub weights: Vec<f64>,
    /// Each limit channel's bounds.
    pub limit_bounds: Vec<LimitBound>,
    /// Each control's gate, percent rms error about the mean.
    pub gate_pct: Vec<f64>,
    /// The envelope's alarm band, a fraction of the reference's peak.
    pub envelope_alarm_frac: f64,
    /// The envelope's abort band, a fraction of the reference's peak.
    pub envelope_abort_frac: f64,
    /// The level ladder, dB, ascending, ending at 0.
    pub ladder_db: Vec<f64>,
    /// How the record is split, or none when each call covers it whole.
    pub segmenting: Option<Segmenting>,
}

impl Setup {
    /// Lines on the model's grid.
    pub fn lines(&self) -> usize {
        self.model.lines
    }

    /// Frames one call covers: a segment's, or the record's.
    pub fn call_len(&self) -> usize {
        self.segmenting
            .map(|s| s.segment_len)
            .unwrap_or(self.record_len)
    }

    /// Calls in one seed or iterate: 1 when the record is not split.
    pub fn segment_count(&self) -> usize {
        self.segmenting.map(|s| s.count).unwrap_or(1)
    }

    /// The rate, the band and the weights, as the law math's laws take them.
    pub fn context(&self) -> Context {
        Context {
            fs_hz: self.fs_hz,
            band_hz: self.band_hz,
            weights: self.weights.clone(),
        }
    }
}

/// What a call follows.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum PlayKind {
    /// No play yet: the first drive.
    Seed,
    /// A play on the ladder.
    Play,
    /// A repeat after full level passed.
    Repeat,
}

/// The controller's judgement of one control on the last play.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ControlVerdict {
    /// At or under the control's gate.
    pub passed: bool,
    /// rms error about the mean, percent of the reference's rms.
    pub rms_error_pct: f64,
    /// Peak error about the mean, percent of the reference's peak.
    pub peak_error_pct: f64,
    /// Mean spectral error over the control's trusted lines in the band, dB.
    pub spectral_error_db: f64,
}

/// The controller's judgement of the last play.
#[derive(Debug, Clone, PartialEq)]
pub struct PlayVerdict {
    /// Every control passed.
    pub passed: bool,
    /// The energy-weighted global rms error, percent.
    pub global_rms_error_pct: f64,
    /// Each control's judgement, in control order.
    pub controls: Vec<ControlVerdict>,
}

/// Everything a law sees on one call. Every record is flat, channel after
/// channel, over the call's span (the record, or one segment of it).
#[derive(Debug, Clone, PartialEq)]
pub struct Inputs {
    /// Plays judged so far: 0 at the seed.
    pub play_index: u64,
    /// The rung the last play was played at, dB (the first rung at the seed).
    pub rung_db: f64,
    /// Plays judged at that rung.
    pub plays_at_rung: u32,
    /// What the call follows.
    pub kind: PlayKind,
    /// The segment this call covers, from 0.
    pub segment_index: usize,
    /// Every control's full-level reference over the span, EU.
    pub reference: Vec<f64>,
    /// The last play's control responses referred to full level. Empty at
    /// the seed.
    pub response: Vec<f64>,
    /// The last play's limit channels referred to full level. Empty at the
    /// seed.
    pub limits: Vec<f64>,
    /// The drive the last play played, referred to full level, volts, after
    /// every guard. Empty at the seed.
    pub drive_in_force: Vec<f64>,
    /// A guard changed the drive the law last returned before it played.
    pub limited: bool,
    /// The last play's judgement; none at the seed.
    pub verdict: Option<PlayVerdict>,
}

impl Inputs {
    /// Frames this call covers, read from the reference with `controls`
    /// control channels.
    pub fn len_for(&self, controls: usize) -> usize {
        self.reference.len().checked_div(controls).unwrap_or(0)
    }
}

/// One line on which a law moved its model.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ModelChange {
    /// The line on the model's grid.
    pub line: usize,
    /// `||new - old|| / ||old||` of that line's matrix, 0 or more.
    pub relative_change: f64,
}

/// One call's answer.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Outputs {
    /// The next drive at full level, volts: `drives x len`, drive after drive.
    pub drive: Vec<f64>,
    /// The law's own judgement that it is faulted (shown, never relied on).
    pub fault: bool,
    /// Values under keys the manifest declares, at most [`MAX_VALUES`].
    pub values: Vec<(String, f64)>,
    /// The lines on which the law moved its model on this call, or none.
    pub model_report: Option<Vec<ModelChange>>,
}

impl Outputs {
    /// A drive and nothing else.
    pub fn drive(drive: Vec<f64>) -> Self {
        Outputs {
            drive,
            ..Outputs::default()
        }
    }

    /// A value to report with the drive. A value that is not a finite number
    /// is left out (the controller refuses a whole answer for one).
    pub fn with_value(mut self, key: &str, value: f64) -> Self {
        if value.is_finite() {
            self.values.push((key.to_string(), value));
        }
        self
    }

    /// A law math step's answer, with three counts: `corrected_lines`,
    /// `clamped_lines` and `peak_scale` (the smallest factor any drive's
    /// step was scaled by to meet the peak clamp). A law whose manifest
    /// declares those three (as the template's did before `dropped_lines`)
    /// keeps working unchanged.
    pub fn from_step(step: Step) -> Self {
        let peak_scale = step.peak_scale.iter().copied().fold(1.0f64, f64::min);
        Outputs::drive(step.drive)
            .with_value(CORRECTED_LINES, step.corrected_lines as f64)
            .with_value(CLAMPED_LINES, step.clamped_lines as f64)
            .with_value(PEAK_SCALE, peak_scale)
    }

    /// [`Outputs::from_step`] with `dropped_lines` too: the four counts the
    /// built-in laws report. The manifest must declare all four (a value it
    /// does not declare is a law fault).
    pub fn from_step_with_dropped(step: Step) -> Self {
        let dropped = step.dropped_lines as f64;
        Outputs::from_step(step).with_value(DROPPED_LINES, dropped)
    }
}

/// The key of the count of record lines a law changed on a call.
pub const CORRECTED_LINES: &str = "corrected_lines";
/// The key of the count of record lines whose growth hit the per-line clamp.
pub const CLAMPED_LINES: &str = "clamped_lines";
/// The key of the smallest factor a drive's step was scaled by for the peak
/// clamp.
pub const PEAK_SCALE: &str = "peak_scale";
/// The key of the count of record lines in the band, with a trusted control,
/// a law left uncorrected because their matrix gives no inverse (an entry
/// not finite, the weighted matrix zero, or the decomposition not
/// converging).
pub const DROPPED_LINES: &str = "dropped_lines";

// ---------------------------------------------------------------------------
// The interface's flat records to plain values and back

/// A stack's data as plain complex values, in place: the interface's
/// complex record and `C64` are both two `f64`, so the collect reuses the
/// lifted list's allocation and a law never holds the model twice while it
/// is converted.
fn into_flat(m: wit::MatrixStack) -> Vec<C64> {
    m.data.into_iter().map(|c| C64::new(c.re, c.im)).collect()
}

fn stack(lines: usize, rows: usize, cols: usize, data: &[C64]) -> wit::MatrixStack {
    wit::MatrixStack {
        lines: lines as u32,
        rows: rows as u32,
        cols: cols as u32,
        data: data.iter().map(wit_c).collect(),
    }
}

fn check_stack(
    what: &str,
    m: &wit::MatrixStack,
    lines: usize,
    rows: usize,
    cols: usize,
) -> Result<(), String> {
    if m.lines as usize != lines || m.rows as usize != rows || m.cols as usize != cols {
        return Err(format!(
            "{what} is {} lines of {} by {}; {lines} lines of {rows} by {cols} are expected",
            m.lines, m.rows, m.cols
        ));
    }
    if m.data.len() != lines * rows * cols {
        return Err(format!(
            "{what} holds {} values; {} are expected",
            m.data.len(),
            lines * rows * cols
        ));
    }
    Ok(())
}

/// The interface's setup as plain values. A setup whose stacks do not match
/// its stated sizes is refused with the reason.
pub fn setup_from_wit(s: wit::MimoTwrSetup) -> Result<Setup, String> {
    let (n, m, p) = (s.controls as usize, s.drives as usize, s.limits as usize);
    let lines = s.model.lines as usize;
    check_stack("the model's response", &s.model.response, lines, n, m)?;
    check_stack(
        "the limit channels' response",
        &s.model.limit_response,
        lines,
        p,
        m,
    )?;
    let model = Model {
        df_hz: s.model.grid_df_hz,
        lines,
        controls: n,
        drives: m,
        // Moved, not copied: the lifted stack's memory becomes the model's.
        response: into_flat(s.model.response),
        trusted: s.model.trusted,
    };
    Ok(Setup {
        controls: n,
        drives: m,
        limits: p,
        fs_hz: s.fs_hz,
        record_len: s.record_len as usize,
        section_start: s.section_start as usize,
        section_len: s.section_len as usize,
        shape: shape_from_wit(s.shape),
        band_hz: (s.band_lo_hz, s.band_hi_hz),
        drive_ceiling_v: s.drive_ceiling_v,
        model,
        limit_response: into_flat(s.model.limit_response),
        coherence: s.model.coherence,
        limit_coherence: s.model.limit_coherence,
        coherence_floor: s
            .model
            .coherence_floor
            .is_finite()
            .then_some(s.model.coherence_floor),
        condition: s.model.condition,
        identification_level_db: s
            .identification_level_db
            .is_finite()
            .then_some(s.identification_level_db),
        weights: s.weights,
        limit_bounds: s
            .limit_bounds
            .iter()
            .map(|b| LimitBound {
                peak: b.peak,
                running_rms: b.running_rms,
                rms_window_s: b.rms_window_s,
            })
            .collect(),
        gate_pct: s.tolerance.gate_pct,
        envelope_alarm_frac: s.tolerance.envelope_alarm_frac,
        envelope_abort_frac: s.tolerance.envelope_abort_frac,
        ladder_db: s.ladder_db,
        segmenting: s.segmenting.map(|g| Segmenting {
            segment_len: g.segment_len as usize,
            overlap: g.overlap as usize,
            count: g.count as usize,
        }),
    })
}

/// A plain setup as the interface carries it (for a law's own tests and for
/// a host written in Rust).
pub fn setup_to_wit(s: &Setup) -> wit::MimoTwrSetup {
    let lines = s.model.lines;
    wit::MimoTwrSetup {
        controls: s.controls as u32,
        drives: s.drives as u32,
        limits: s.limits as u32,
        fs_hz: s.fs_hz,
        record_len: s.record_len as u32,
        section_start: s.section_start as u32,
        section_len: s.section_len as u32,
        shape: shape_to_wit(s.shape),
        band_lo_hz: s.band_hz.0,
        band_hi_hz: s.band_hz.1,
        drive_ceiling_v: s.drive_ceiling_v.clone(),
        model: wit::Model {
            grid_df_hz: s.model.df_hz,
            lines: lines as u32,
            response: stack(lines, s.controls, s.drives, &s.model.response),
            limit_response: stack(lines, s.limits, s.drives, &s.limit_response),
            coherence: s.coherence.clone(),
            limit_coherence: s.limit_coherence.clone(),
            trusted: s.model.trusted.clone(),
            coherence_floor: s.coherence_floor.unwrap_or(f64::NAN),
            condition: s.condition.clone(),
        },
        identification_level_db: s.identification_level_db.unwrap_or(f64::NAN),
        weights: s.weights.clone(),
        limit_bounds: s
            .limit_bounds
            .iter()
            .map(|b| wit::LimitBound {
                peak: b.peak,
                running_rms: b.running_rms,
                rms_window_s: b.rms_window_s,
            })
            .collect(),
        tolerance: wit::TwrTolerance {
            gate_pct: s.gate_pct.clone(),
            envelope_alarm_frac: s.envelope_alarm_frac,
            envelope_abort_frac: s.envelope_abort_frac,
        },
        ladder_db: s.ladder_db.clone(),
        segmenting: s.segmenting.map(|g| wit::Segmenting {
            segment_len: g.segment_len as u32,
            overlap: g.overlap as u32,
            count: g.count as u32,
        }),
    }
}

fn kind_from_wit(k: wit::PlayKind) -> PlayKind {
    match k {
        wit::PlayKind::Seed => PlayKind::Seed,
        wit::PlayKind::Play => PlayKind::Play,
        wit::PlayKind::Repeat => PlayKind::Repeat,
    }
}

fn kind_to_wit(k: PlayKind) -> wit::PlayKind {
    match k {
        PlayKind::Seed => wit::PlayKind::Seed,
        PlayKind::Play => wit::PlayKind::Play,
        PlayKind::Repeat => wit::PlayKind::Repeat,
    }
}

/// One call's interface inputs as plain values.
pub fn inputs_from_wit(i: wit::MimoTwrInputs) -> Inputs {
    Inputs {
        play_index: i.play_index,
        rung_db: i.rung_db,
        plays_at_rung: i.plays_at_rung,
        kind: kind_from_wit(i.kind),
        segment_index: i.segment_index as usize,
        reference: i.reference,
        response: i.response,
        limits: i.limits,
        drive_in_force: i.drive_in_force,
        limited: i.limited,
        verdict: i.verdict.map(|v| PlayVerdict {
            passed: v.passed,
            global_rms_error_pct: v.global_rms_error_pct,
            controls: v
                .controls
                .iter()
                .map(|c| ControlVerdict {
                    passed: c.passed,
                    rms_error_pct: c.rms_error_pct,
                    peak_error_pct: c.peak_error_pct,
                    spectral_error_db: c.spectral_error_db,
                })
                .collect(),
        }),
    }
}

/// Plain inputs as the interface carries them.
pub fn inputs_to_wit(i: &Inputs) -> wit::MimoTwrInputs {
    wit::MimoTwrInputs {
        play_index: i.play_index,
        rung_db: i.rung_db,
        plays_at_rung: i.plays_at_rung,
        kind: kind_to_wit(i.kind),
        segment_index: i.segment_index as u32,
        reference: i.reference.clone(),
        response: i.response.clone(),
        limits: i.limits.clone(),
        drive_in_force: i.drive_in_force.clone(),
        limited: i.limited,
        verdict: i.verdict.as_ref().map(|v| wit::PlayVerdict {
            passed: v.passed,
            global_rms_error_pct: v.global_rms_error_pct,
            controls: v
                .controls
                .iter()
                .map(|c| wit::ControlVerdict {
                    passed: c.passed,
                    rms_error_pct: c.rms_error_pct,
                    peak_error_pct: c.peak_error_pct,
                    spectral_error_db: c.spectral_error_db,
                })
                .collect(),
        }),
    }
}

/// Plain outputs as the interface carries them.
pub fn outputs_to_wit(o: Outputs) -> wit::MimoTwrOutputs {
    wit::MimoTwrOutputs {
        drive: o.drive,
        fault: o.fault,
        values: o
            .values
            .into_iter()
            .map(|(key, value)| DiagnosticValue { key, value })
            .collect(),
        model_report: o.model_report.map(|r| {
            r.iter()
                .map(|c| wit::ModelChange {
                    line: c.line as u32,
                    relative_change: c.relative_change,
                })
                .collect()
        }),
    }
}

/// The interface's outputs as plain values.
pub fn outputs_from_wit(o: wit::MimoTwrOutputs) -> Outputs {
    Outputs {
        drive: o.drive,
        fault: o.fault,
        values: o.values.into_iter().map(|v| (v.key, v.value)).collect(),
        model_report: o.model_report.map(|r| {
            r.iter()
                .map(|c| ModelChange {
                    line: c.line as usize,
                    relative_change: c.relative_change,
                })
                .collect()
        }),
    }
}

// ---------------------------------------------------------------------------
// Manifest

/// Builds a [`MimoTwrManifest`]: the name, version, parameters and values
/// every law declares, and the shapes this one accepts, whether it changes
/// its model, the longest record it accepts and whether it accepts a
/// segmented call.
#[derive(Debug, Clone)]
pub struct ManifestBuilder {
    law: Manifest,
    shapes: Vec<wit::TwrShape>,
    changes_model: bool,
    max_record_len: u32,
    segmented: bool,
}

impl ManifestBuilder {
    /// A manifest named `name` at `version`, accepting no shape yet, not
    /// changing its model, accepting the world's longest record and not
    /// accepting a segmented call.
    pub fn new(name: &str, version: &str) -> Self {
        ManifestBuilder {
            law: Manifest {
                name: name.into(),
                version: version.into(),
                author: String::new(),
                summary: String::new(),
                params: Vec::new(),
                diagnostics: Vec::new(),
            },
            shapes: Vec::new(),
            changes_model: false,
            max_record_len: MAX_RECORD_LEN as u32,
            segmented: false,
        }
    }

    /// Who wrote the law.
    pub fn author(mut self, author: &str) -> Self {
        self.law.author = author.into();
        self
    }

    /// One paragraph on what the law does.
    pub fn summary(mut self, summary: &str) -> Self {
        self.law.summary = summary.into();
        self
    }

    /// The shapes the law accepts (at least one).
    pub fn shapes(mut self, shapes: &[Shape]) -> Self {
        self.shapes = shapes.iter().map(|s| shape_to_wit(*s)).collect();
        self
    }

    /// Whether the law changes its model as the run goes.
    pub fn changes_model(mut self, changes: bool) -> Self {
        self.changes_model = changes;
        self
    }

    /// The longest record the law accepts, frames.
    pub fn max_record_len(mut self, frames: u32) -> Self {
        self.max_record_len = frames;
        self
    }

    /// Whether the law accepts a record split into segments.
    pub fn segmented(mut self, accepts: bool) -> Self {
        self.segmented = accepts;
        self
    }

    /// Any parameter.
    pub fn param(mut self, spec: ParamSpec) -> Self {
        self.law.params.push(spec);
        self
    }

    /// A number parameter.
    #[allow(clippy::too_many_arguments)]
    pub fn number(
        self,
        key: &str,
        label: &str,
        unit: &str,
        help: &str,
        min: f64,
        max: f64,
        step: f64,
        default: f64,
    ) -> Self {
        self.param(ParamSpec {
            key: key.into(),
            label: label.into(),
            help: help.into(),
            kind: ParamKind::Number(NumberSpec {
                unit: unit.into(),
                min,
                max,
                step,
                default,
            }),
        })
    }

    /// An integer parameter.
    #[allow(clippy::too_many_arguments)]
    pub fn integer(
        self,
        key: &str,
        label: &str,
        unit: &str,
        help: &str,
        min: i64,
        max: i64,
        default: i64,
    ) -> Self {
        self.param(ParamSpec {
            key: key.into(),
            label: label.into(),
            help: help.into(),
            kind: ParamKind::Integer(IntegerSpec {
                unit: unit.into(),
                min,
                max,
                step: 1,
                default,
            }),
        })
    }

    /// An on or off parameter.
    pub fn toggle(self, key: &str, label: &str, help: &str, default: bool) -> Self {
        self.param(ParamSpec {
            key: key.into(),
            label: label.into(),
            help: help.into(),
            kind: ParamKind::Toggle(default),
        })
    }

    /// A choice among named options.
    pub fn choice(
        self,
        key: &str,
        label: &str,
        help: &str,
        options: &[&str],
        default: &str,
    ) -> Self {
        self.param(ParamSpec {
            key: key.into(),
            label: label.into(),
            help: help.into(),
            kind: ParamKind::Choice(ChoiceSpec {
                options: options.iter().map(|o| (*o).to_string()).collect(),
                default: default.into(),
            }),
        })
    }

    /// A value the law may report on a call.
    pub fn value(mut self, key: &str, label: &str, unit: &str, help: &str) -> Self {
        self.law.diagnostics.push(DiagnosticSpec {
            key: key.into(),
            label: label.into(),
            unit: unit.into(),
            help: help.into(),
        });
        self
    }

    /// The manifest.
    pub fn build(self) -> MimoTwrManifest {
        MimoTwrManifest {
            law: self.law,
            shapes: self.shapes,
            changes_model: self.changes_model,
            max_record_len: self.max_record_len,
            segmented: self.segmented,
        }
    }
}

/// The shapes a manifest accepts, in plain form.
pub fn manifest_shapes(m: &MimoTwrManifest) -> Vec<Shape> {
    m.shapes.iter().map(|s| shape_from_wit(*s)).collect()
}

// ---------------------------------------------------------------------------
// The law

/// A MIMO TWR control law.
///
/// The host builds one value per run with [`Self::new`], after
/// identification, calls [`Self::seed`] for the first drive, then
/// [`Self::iterate`] after each judged play. When the record is split, each
/// is one call per segment, in index order. Calls never overlap.
pub trait TwrMimoLaw: Sized + 'static {
    /// The law's name, version, parameters, values, shapes, whether it
    /// changes its model, the longest record it accepts and whether it
    /// accepts a segmented call. Read once, when the file is loaded; it must
    /// not depend on anything but the code. Build it with
    /// [`ManifestBuilder`].
    fn describe() -> MimoTwrManifest;

    /// Build the law for a run. `params` holds every declared parameter,
    /// already checked against the manifest and completed with defaults. An
    /// error refuses the run with its text as the reason.
    fn new(setup: Setup, params: Params) -> Result<Self, String>;

    /// The first drive, before any play (one call per segment when split).
    fn seed(&mut self, inputs: &Inputs) -> Result<Outputs, String>;

    /// The next drive, after a play was played, measured and judged (one
    /// call per segment when split).
    fn iterate(&mut self, inputs: &Inputs) -> Result<Outputs, String>;
}

/// The resource the interface exports: a [`TwrMimoLaw`] behind a `RefCell`.
#[doc(hidden)]
pub struct TwrMimoLawResource<L: TwrMimoLaw> {
    law: RefCell<L>,
}

const REENTERED: &str = "the law was called while a call was in flight";

impl<L: TwrMimoLaw> wit_law::GuestLaw for TwrMimoLawResource<L> {
    fn new(setup: wit::MimoTwrSetup, params: Vec<Param>) -> Result<Self, String> {
        let setup = setup_from_wit(setup)?;
        L::new(setup, Params(params)).map(|law| TwrMimoLawResource {
            law: RefCell::new(law),
        })
    }

    fn seed(&self, inputs: wit::MimoTwrInputs) -> Result<wit::MimoTwrOutputs, String> {
        let inputs = inputs_from_wit(inputs);
        self.law
            .try_borrow_mut()
            .map_err(|_| REENTERED.to_string())?
            .seed(&inputs)
            .map(outputs_to_wit)
    }

    fn iterate(&self, inputs: wit::MimoTwrInputs) -> Result<wit::MimoTwrOutputs, String> {
        let inputs = inputs_from_wit(inputs);
        self.law
            .try_borrow_mut()
            .map_err(|_| REENTERED.to_string())?
            .iterate(&inputs)
            .map(outputs_to_wit)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_the_builder_states_shapes_model_changes_record_and_segmenting() {
        let m = ManifestBuilder::new("keep", "0.1.0")
            .shapes(&[Shape::Square, Shape::Tall])
            .changes_model(true)
            .max_record_len(65_536)
            .segmented(true)
            .number("gain", "Gain", "", "g", 0.05, 1.0, 0.01, 0.5)
            .value("v", "V", "", "a value")
            .build();
        assert_eq!(manifest_shapes(&m), vec![Shape::Square, Shape::Tall]);
        assert!(m.changes_model && m.segmented);
        assert_eq!(m.max_record_len, 65_536);
        assert_eq!(m.law.params.len(), 1);
        assert_eq!(m.law.diagnostics.len(), 1);
        let d = ManifestBuilder::new("d", "0.1.0").build();
        assert!(!d.changes_model && !d.segmented);
        assert_eq!(d.max_record_len as usize, MAX_RECORD_LEN);
    }

    #[test]
    fn mimo_twr_a_value_that_is_not_finite_is_not_reported() {
        let o = Outputs::drive(vec![0.0; 4])
            .with_value("a", f64::NAN)
            .with_value("b", 1.0);
        assert_eq!(o.values, vec![("b".to_string(), 1.0)]);
    }

    #[test]
    fn mimo_twr_a_stack_that_does_not_match_its_sizes_is_refused() {
        let s = sample_setup();
        let mut w = setup_to_wit(&s);
        assert_eq!(setup_from_wit(w.clone()).unwrap(), s);
        w.model.response.data.pop();
        assert!(setup_from_wit(w)
            .unwrap_err()
            .contains("the model's response"));
    }

    #[test]
    fn mimo_twr_inputs_and_outputs_cross_the_interface_unchanged() {
        let i = Inputs {
            play_index: 3,
            rung_db: -6.0,
            plays_at_rung: 2,
            kind: PlayKind::Play,
            segment_index: 1,
            reference: vec![1.0, 2.0],
            response: vec![0.5, 1.5],
            limits: vec![],
            drive_in_force: vec![0.1, 0.2],
            limited: true,
            verdict: Some(PlayVerdict {
                passed: false,
                global_rms_error_pct: 12.0,
                controls: vec![ControlVerdict {
                    passed: false,
                    rms_error_pct: 12.0,
                    peak_error_pct: 20.0,
                    spectral_error_db: 1.0,
                }],
            }),
        };
        assert_eq!(inputs_from_wit(inputs_to_wit(&i)), i);
        let o = Outputs {
            drive: vec![1.0, 2.0],
            fault: true,
            values: vec![("k".into(), 2.0)],
            model_report: Some(vec![ModelChange {
                line: 3,
                relative_change: 0.25,
            }]),
        };
        assert_eq!(outputs_from_wit(outputs_to_wit(o.clone())), o);
    }

    fn sample_setup() -> Setup {
        let lines = 3;
        Setup {
            controls: 1,
            drives: 1,
            limits: 0,
            fs_hz: 1024.0,
            record_len: 8,
            section_start: 0,
            section_len: 8,
            shape: Shape::Square,
            band_hz: (0.0, 512.0),
            drive_ceiling_v: vec![10.0],
            model: Model {
                df_hz: 256.0,
                lines,
                controls: 1,
                drives: 1,
                response: vec![C64::new(1.0, 0.5); lines],
                trusted: vec![true; lines],
            },
            limit_response: Vec::new(),
            coherence: vec![1.0; lines],
            limit_coherence: Vec::new(),
            coherence_floor: Some(0.8),
            condition: vec![1.0; lines],
            identification_level_db: Some(-20.0),
            weights: vec![1.0],
            limit_bounds: Vec::new(),
            gate_pct: vec![10.0],
            envelope_alarm_frac: 0.2,
            envelope_abort_frac: 0.4,
            ladder_db: vec![-6.0, 0.0],
            segmenting: None,
        }
    }
}
