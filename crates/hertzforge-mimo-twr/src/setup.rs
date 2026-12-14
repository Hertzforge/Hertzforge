//! What a MIMO TWR law is built with ([`Setup`]): fixed for the run, checked
//! before the law is built.
//!
//! Mirrors `mimo-twr-setup` of `wit/control-law/twr-mimo.wit` field for
//! field. Conventions are the world's: the record grid at `fs_hz`, stated
//! always; spectra under the negative-exponent transform, so a linear
//! structure gives `Y = H D`; the model on the identification's own grid;
//! channel records flat, channel after channel; matrices row-major, controls
//! (or limit channels) by drives; everything at full level; metrics about the
//! mean.

use crate::limits::{Segmenting, MAX_CONTROLS, MAX_DRIVES, MAX_LIMITS, MAX_RECORD_LEN};
use hertzforge_sdm::law::MimoShape;
use hertzforge_sdm::MatrixStack;
use serde::{Deserialize, Serialize};
use std::fmt;

/// The stable name of a shape.
pub fn shape_name(shape: MimoShape) -> &'static str {
    match shape {
        MimoShape::Square => "square",
        MimoShape::MoreControlsThanDrives => "more_controls_than_drives",
        MimoShape::FewerControlsThanDrives => "fewer_controls_than_drives",
    }
}

/// The identification taken before the run, on its own grid.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Model {
    /// The grid's spacing, Hz: line `l` is at `l * grid_df_hz`.
    pub grid_df_hz: f64,
    /// Every control's response to every drive, EU per volt: one matrix of
    /// controls by drives per line.
    pub response: MatrixStack,
    /// Every limit channel's response to every drive: one matrix of limit
    /// channels by drives per line (no lines when the run has none).
    pub limit_response: MatrixStack,
    /// Each control's multiple coherence, `controls * lines` values.
    pub coherence: Vec<f64>,
    /// Each limit channel's multiple coherence, `limits * lines` values.
    pub limit_coherence: Vec<f64>,
    /// Whether each control's line is trusted, `controls * lines` values.
    pub trusted: Vec<bool>,
    /// The floor `trusted` was drawn at: the multiple coherence at or over
    /// which a control's line is trusted, 0 to 1; `None` when not stated.
    #[serde(default)]
    pub coherence_floor: Option<f64>,
    /// The response's condition number on each line, 1 or more (infinite
    /// where a line is singular), `lines` values.
    pub condition: Vec<f64>,
}

impl Model {
    /// Lines on the grid, from 0 Hz.
    pub fn lines(&self) -> usize {
        self.response.lines()
    }
}

/// One limit channel's bounds, each `None` where it has none.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct LimitBound {
    /// The bound on its peak about its mean, in its units.
    pub peak: Option<f64>,
    /// The bound on its running rms about its mean, in its units.
    pub running_rms: Option<f64>,
    /// The running rms's window, seconds (above 0).
    pub rms_window_s: f64,
}

/// How close the core holds each control.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Tolerance {
    /// Each control's gate, percent rms error about the mean, one per
    /// control (above 0).
    pub gate_pct: Vec<f64>,
    /// The envelope's alarm and abort bands, a fraction of each control's
    /// reference peak at the rung (above 0, alarm at most abort).
    pub envelope_alarm_frac: f64,
    pub envelope_abort_frac: f64,
}

/// What a MIMO TWR law is built for.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
pub struct Setup {
    /// Control channels, 1 to [`MAX_CONTROLS`].
    pub controls: usize,
    /// Drives, 1 to [`MAX_DRIVES`].
    pub drives: usize,
    /// Limit channels, 0 to [`MAX_LIMITS`].
    pub limits: usize,
    /// The station's sample rate, Hz.
    pub fs_hz: f64,
    /// Frames in every record: a power of two, at most [`MAX_RECORD_LEN`].
    pub record_len: usize,
    /// The replicated section's first frame and length within the record.
    pub section_start: usize,
    pub section_len: usize,
    pub shape: MimoShape,
    /// The band the law corrects, Hz.
    pub band_lo_hz: f64,
    pub band_hi_hz: f64,
    /// Each drive's ceiling at full level, volts peak.
    pub drive_ceiling_v: Vec<f64>,
    pub model: Model,
    /// The level the model was taken at, dB against full level; `None` when
    /// the core could not measure it.
    pub identification_level_db: Option<f64>,
    /// Each control's weight in the law's sense of error, 0 or more, at
    /// least one above 0.
    pub weights: Vec<f64>,
    /// Each limit channel's bounds.
    pub limit_bounds: Vec<LimitBound>,
    pub tolerance: Tolerance,
    /// The level ladder, dB, ascending, ending at 0.
    pub ladder_db: Vec<f64>,
    /// How the record is split, `None` when each call covers the whole
    /// record.
    pub segmenting: Option<Segmenting>,
}

/// The rule a [`Setup`] broke.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum SetupRule {
    /// A count is 0 or over its limit (limit channels may be 0).
    SizeOutOfRange,
    /// The rate is not a number above 0.
    RateInvalid,
    /// The record is not a power of two of 2 frames or more, at most the cap.
    RecordLenInvalid,
    /// The section is empty or runs past the record.
    SectionInvalid,
    /// The band is not inside 0 to half the rate, low under high.
    BandInvalid,
    /// The shape is not the shape of the counts.
    ShapeMismatch,
    /// A list or a matrix is not the length its counts ask for.
    WrongLength,
    /// A number that must be finite, in range or positive, is not.
    ValueInvalid,
    /// The model's grid spacing is not above 0, or the grid does not reach
    /// the band's top.
    ModelGridInvalid,
    /// No control has a weight above 0.
    WeightsInvalid,
    /// The ladder is empty, not ascending, or does not end at 0 dB.
    LadderInvalid,
    /// A gate is not above 0, or the envelope's alarm is not at most its
    /// abort.
    ToleranceInvalid,
    /// The segments do not cover the record exactly.
    SegmentingInvalid,
}

impl SetupRule {
    /// The stable name.
    pub fn as_str(self) -> &'static str {
        match self {
            SetupRule::SizeOutOfRange => "size_out_of_range",
            SetupRule::RateInvalid => "rate_invalid",
            SetupRule::RecordLenInvalid => "record_len_invalid",
            SetupRule::SectionInvalid => "section_invalid",
            SetupRule::BandInvalid => "band_invalid",
            SetupRule::ShapeMismatch => "shape_mismatch",
            SetupRule::WrongLength => "wrong_length",
            SetupRule::ValueInvalid => "value_invalid",
            SetupRule::ModelGridInvalid => "model_grid_invalid",
            SetupRule::WeightsInvalid => "weights_invalid",
            SetupRule::LadderInvalid => "ladder_invalid",
            SetupRule::ToleranceInvalid => "tolerance_invalid",
            SetupRule::SegmentingInvalid => "segmenting_invalid",
        }
    }
}

/// Why a [`Setup`] was refused.
#[derive(Debug, Clone, PartialEq)]
pub struct SetupError {
    pub rule: SetupRule,
    pub message: String,
}

impl fmt::Display for SetupError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}: {}", self.rule.as_str(), self.message)
    }
}

impl std::error::Error for SetupError {}

fn err(rule: SetupRule, message: impl Into<String>) -> SetupError {
    SetupError {
        rule,
        message: message.into(),
    }
}

fn want(name: &str, got: usize, want: usize) -> Result<(), SetupError> {
    if got == want {
        Ok(())
    } else {
        Err(err(
            SetupRule::WrongLength,
            format!("{name} has {got} values; {want} are needed"),
        ))
    }
}

fn positive(x: f64) -> bool {
    x.is_finite() && x > 0.0
}

impl Setup {
    /// Lines on the model's grid.
    pub fn lines(&self) -> usize {
        self.model.lines()
    }

    /// Frames one call covers: a segment's length, or the record's.
    pub fn call_len(&self) -> usize {
        self.segmenting
            .map(|s| s.segment_len)
            .unwrap_or(self.record_len)
    }

    /// Segments one seed or iterate is called in: 1 when not split.
    pub fn segment_count(&self) -> usize {
        self.segmenting.map(|s| s.count).unwrap_or(1)
    }

    /// Check the sizes, lengths and values; the first rule broken is named.
    pub fn validate(&self) -> Result<(), SetupError> {
        let (nc, nd, nl) = (self.controls, self.drives, self.limits);
        if nc == 0 || nc > MAX_CONTROLS || nd == 0 || nd > MAX_DRIVES || nl > MAX_LIMITS {
            return Err(err(
                SetupRule::SizeOutOfRange,
                format!(
                    "{nc} controls, {nd} drives and {nl} limit channels; 1 to {MAX_CONTROLS}, \
                     1 to {MAX_DRIVES} and 0 to {MAX_LIMITS} are accepted"
                ),
            ));
        }
        if !positive(self.fs_hz) {
            return Err(err(
                SetupRule::RateInvalid,
                "the sample rate is not a number above 0",
            ));
        }
        let n = self.record_len;
        if n < 2 || !n.is_power_of_two() || n > MAX_RECORD_LEN {
            return Err(err(
                SetupRule::RecordLenInvalid,
                format!(
                    "the record is {n} frames; a power of two from 2 to {MAX_RECORD_LEN} is needed"
                ),
            ));
        }
        if self.section_len == 0 || self.section_start.saturating_add(self.section_len) > n {
            return Err(err(
                SetupRule::SectionInvalid,
                format!(
                    "the section starts at {} for {} frames in a record of {n}",
                    self.section_start, self.section_len
                ),
            ));
        }
        let nyquist = self.fs_hz / 2.0;
        if !(self.band_lo_hz.is_finite()
            && self.band_hi_hz.is_finite()
            && 0.0 <= self.band_lo_hz
            && self.band_lo_hz < self.band_hi_hz
            && self.band_hi_hz <= nyquist)
        {
            return Err(err(
                SetupRule::BandInvalid,
                format!(
                    "the band {} to {} Hz is not inside 0 to {nyquist} Hz, low under high",
                    self.band_lo_hz, self.band_hi_hz
                ),
            ));
        }
        if self.shape != MimoShape::of(nc, nd) {
            return Err(err(
                SetupRule::ShapeMismatch,
                format!(
                    "the shape is {}; {nc} controls and {nd} drives are {}",
                    shape_name(self.shape),
                    shape_name(MimoShape::of(nc, nd))
                ),
            ));
        }
        want("the drive ceilings", self.drive_ceiling_v.len(), nd)?;
        if !self.drive_ceiling_v.iter().all(|v| positive(*v)) {
            return Err(err(
                SetupRule::ValueInvalid,
                "a drive ceiling is not a number above 0",
            ));
        }
        self.validate_model()?;
        if let Some(l) = self.identification_level_db {
            if !l.is_finite() {
                return Err(err(
                    SetupRule::ValueInvalid,
                    "the identification's level is not finite",
                ));
            }
        }
        want("the weights", self.weights.len(), nc)?;
        if !self.weights.iter().all(|w| w.is_finite() && *w >= 0.0) {
            return Err(err(SetupRule::ValueInvalid, "a weight is not 0 or more"));
        }
        if !self.weights.iter().any(|w| *w > 0.0) {
            return Err(err(
                SetupRule::WeightsInvalid,
                "no control has a weight above 0",
            ));
        }
        want("the limit bounds", self.limit_bounds.len(), nl)?;
        for b in &self.limit_bounds {
            if !b.peak.iter().chain(&b.running_rms).all(|x| positive(*x))
                || !positive(b.rms_window_s)
            {
                return Err(err(
                    SetupRule::ValueInvalid,
                    "a limit bound or its rms window is not a number above 0",
                ));
            }
        }
        let t = &self.tolerance;
        want("the gates", t.gate_pct.len(), nc)?;
        if !t.gate_pct.iter().all(|g| positive(*g))
            || !positive(t.envelope_alarm_frac)
            || !positive(t.envelope_abort_frac)
            || t.envelope_alarm_frac > t.envelope_abort_frac
        {
            return Err(err(
                SetupRule::ToleranceInvalid,
                "a gate or an envelope band is not above 0, or the alarm is over the abort",
            ));
        }
        let l = &self.ladder_db;
        if l.is_empty()
            || !l.iter().all(|x| x.is_finite() && *x <= 0.0)
            || l.windows(2).any(|w| w[1] <= w[0])
            || *l.last().unwrap_or(&f64::NAN) != 0.0
        {
            return Err(err(
                SetupRule::LadderInvalid,
                "the ladder is not ascending to 0 dB",
            ));
        }
        if let Some(s) = self.segmenting {
            if !s.covers(n) {
                return Err(err(
                    SetupRule::SegmentingInvalid,
                    format!(
                        "{} segments of {} frames sharing {} do not cover a record of {n}; \
                         neighbours share half a segment",
                        s.count, s.segment_len, s.overlap
                    ),
                ));
            }
        }
        Ok(())
    }

    fn validate_model(&self) -> Result<(), SetupError> {
        let (nc, nd, nl) = (self.controls, self.drives, self.limits);
        let m = &self.model;
        let lines = m.lines();
        if !positive(m.grid_df_hz)
            || lines < 2
            || ((lines - 1) as f64) * m.grid_df_hz < self.band_hi_hz
        {
            return Err(err(
                SetupRule::ModelGridInvalid,
                format!(
                    "the model has {lines} lines {} Hz apart; it must reach {} Hz",
                    m.grid_df_hz, self.band_hi_hz
                ),
            ));
        }
        let (r, lr) = (&m.response, &m.limit_response);
        if r.dims() != (lines, nc, nd) {
            return Err(err(
                SetupRule::WrongLength,
                format!(
                    "the response is {} lines of {} x {}; {lines} lines of {nc} x {nd} are needed",
                    r.lines(),
                    r.rows(),
                    r.cols()
                ),
            ));
        }
        let want_limit = if nl == 0 { 0 } else { lines };
        if lr.lines() != want_limit || (nl > 0 && (lr.rows(), lr.cols()) != (nl, nd)) {
            return Err(err(
                SetupRule::WrongLength,
                format!(
                    "the limit response is {} lines of {} x {}; {want_limit} lines of {nl} x \
                     {nd} are needed",
                    lr.lines(),
                    lr.rows(),
                    lr.cols()
                ),
            ));
        }
        if !r.is_finite() || !lr.is_finite() {
            return Err(err(
                SetupRule::ValueInvalid,
                "the model holds a value that is not finite",
            ));
        }
        want("the coherence", m.coherence.len(), nc * lines)?;
        want("the limit coherence", m.limit_coherence.len(), nl * lines)?;
        if !m
            .coherence
            .iter()
            .chain(&m.limit_coherence)
            .all(|c| (0.0..=1.0).contains(c))
        {
            return Err(err(
                SetupRule::ValueInvalid,
                "a coherence is not between 0 and 1",
            ));
        }
        want("the trusted flags", m.trusted.len(), nc * lines)?;
        if let Some(f) = m.coherence_floor {
            if !(0.0..=1.0).contains(&f) {
                return Err(err(
                    SetupRule::ValueInvalid,
                    "the coherence floor is not between 0 and 1",
                ));
            }
        }
        want("the condition numbers", m.condition.len(), lines)?;
        if !m.condition.iter().all(|k| *k >= 1.0) {
            return Err(err(
                SetupRule::ValueInvalid,
                "a condition number is not 1 or more",
            ));
        }
        Ok(())
    }
}
