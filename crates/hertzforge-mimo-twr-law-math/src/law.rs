//! What the three laws share: the context, the shape, the record checks, the
//! mask, and the walk over record lines that forms each line's matrix from
//! the model, uses it and drops it.

use crate::clamp::{clamp_line, clamp_peak, GrowthLimits};
use crate::model::{Model, ModelGrid};
use crate::refusal::{finite, in_range, Refusal};
use crate::spectrum::{channels_irfft, channels_rfft, valid_len};
use crate::C64;

const ZERO: C64 = C64::new(0.0, 0.0);

/// The setup's shape.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Shape {
    /// As many controls as drives.
    Square,
    /// More controls than drives.
    Tall,
    /// More drives than controls.
    Wide,
}

impl Shape {
    /// The shape of `controls x drives`.
    pub fn of(controls: usize, drives: usize) -> Shape {
        match controls.cmp(&drives) {
            std::cmp::Ordering::Equal => Shape::Square,
            std::cmp::Ordering::Greater => Shape::Tall,
            std::cmp::Ordering::Less => Shape::Wide,
        }
    }

    /// The shape's name.
    pub fn name(self) -> &'static str {
        match self {
            Shape::Square => "square",
            Shape::Tall => "tall",
            Shape::Wide => "wide",
        }
    }
}

/// What every law is told once: the rate, the band and the control weights.
/// The record length is read from each call's records, so the same law
/// serves a whole record and its segments.
#[derive(Clone, Debug, PartialEq)]
pub struct Context {
    /// The record's rate, Hz. Stated, never assumed.
    pub fs_hz: f64,
    /// The band the law corrects in, Hz, inclusive.
    pub band_hz: (f64, f64),
    /// A weight per control (non-negative, not all zero). A tall setup's
    /// least squares is weighted by these.
    pub weights: Vec<f64>,
}

/// One law call's answer.
#[derive(Clone, Debug, PartialEq)]
pub struct Step {
    /// The next drive at full level, flat, `drives x record_len`.
    pub drive: Vec<f64>,
    /// Record lines the law changed.
    pub corrected_lines: usize,
    /// Record lines whose growth hit the per-line clamp.
    pub clamped_lines: usize,
    /// Record lines in the band, with a trusted control, that the law left
    /// as it leaves a line with no trusted control (no correction there)
    /// because the model's matrix there gives no inverse: an entry not
    /// finite, the weighted matrix zero, or the decomposition not converging
    /// ([`crate::inverse::Dropped`]).
    pub dropped_lines: usize,
    /// Per drive, the factor its step was scaled by to meet the peak clamp
    /// (1 where it was not).
    pub peak_scale: Vec<f64>,
}

/// A law between plays, on plain records at full level.
pub trait RecordLaw {
    /// The law's id.
    fn id(&self) -> &'static str;
    /// Controls.
    fn controls(&self) -> usize;
    /// Drives.
    fn drives(&self) -> usize;
    /// The first drive, from the reference alone.
    fn seed(&self, reference: &[f64]) -> Result<Step, Refusal>;
    /// The next drive from the reference, the last play's response and the
    /// drive in force, all at full level.
    fn iterate(&self, reference: &[f64], response: &[f64], drive: &[f64]) -> Result<Step, Refusal>;
}

/// The checked model, context and square roots of the weights.
#[derive(Clone, Debug)]
pub(crate) struct Prepared {
    pub grid: ModelGrid,
    pub fs_hz: f64,
    pub band_hz: (f64, f64),
    pub sqrt_w: Vec<f64>,
}

impl Prepared {
    pub fn new(model: &Model, ctx: &Context) -> Result<Self, Refusal> {
        let grid = ModelGrid::new(model)?;
        if !(ctx.fs_hz.is_finite() && ctx.fs_hz > 0.0) {
            return Err(Refusal::Rate(ctx.fs_hz));
        }
        let (lo, hi) = ctx.band_hz;
        if !(lo.is_finite() && hi.is_finite() && lo >= 0.0 && hi > lo && hi <= ctx.fs_hz / 2.0) {
            return Err(Refusal::Band {
                lo_hz: lo,
                hi_hz: hi,
            });
        }
        if model.top_hz() < hi.min(ctx.fs_hz / 2.0) - model.df_hz {
            return Err(Refusal::Model(format!(
                "the grid ends at {} Hz, under the band's top {hi} Hz",
                model.top_hz()
            )));
        }
        let n = model.controls;
        if ctx.weights.len() != n {
            return Err(Refusal::Weights(format!(
                "{} weights for {n} controls",
                ctx.weights.len()
            )));
        }
        if ctx.weights.iter().any(|w| !w.is_finite() || *w < 0.0) {
            return Err(Refusal::Weights(
                "a weight is negative or not finite".into(),
            ));
        }
        if ctx.weights.iter().all(|w| *w == 0.0) {
            return Err(Refusal::Weights("every weight is zero".into()));
        }
        Ok(Prepared {
            grid,
            fs_hz: ctx.fs_hz,
            band_hz: ctx.band_hz,
            sqrt_w: ctx.weights.iter().map(|w| w.sqrt()).collect(),
        })
    }

    pub fn n(&self) -> usize {
        self.grid.controls()
    }

    pub fn m(&self) -> usize {
        self.grid.drives()
    }

    pub fn in_band(&self, f: f64) -> bool {
        f >= self.band_hz.0 && f <= self.band_hz.1
    }

    /// The square roots of the weights on a record line, zero for a control
    /// not trusted there. `false` when no control is left.
    pub fn line_weights(&self, f: f64, out: &mut [f64]) -> bool {
        let mut any = false;
        for (c, o) in out.iter_mut().enumerate() {
            *o = if self.grid.trusted_at(f, c) {
                self.sqrt_w[c]
            } else {
                0.0
            };
            any |= *o > 0.0;
        }
        any
    }
}

/// The record length of a flat buffer of `channels` channels.
pub(crate) fn record_len(what: &'static str, x: &[f64], channels: usize) -> Result<usize, Refusal> {
    if channels == 0 || !x.len().is_multiple_of(channels) || !valid_len(x.len() / channels) {
        return Err(Refusal::RecordLength { what, len: x.len() });
    }
    finite(what, x)?;
    Ok(x.len() / channels)
}

/// Refuse a gain outside 0.05 to 1 and a start scale outside -12 to 0 dB.
pub(crate) fn check_gain(gain: f64, start_scale_db: f64) -> Result<(), Refusal> {
    in_range("gain", gain, 0.05, 1.0)?;
    in_range("start_scale_db", start_scale_db, -12.0, 0.0)
}

/// What a line step is given: the frequency, the model's matrix there, the
/// weights' square roots (zero where a control is untrusted), and the
/// controls' vector (the reference for a seed, the error for an iterate).
/// It writes the drives' change and returns whether it changed the line.
pub(crate) type LineStep<'a> =
    dyn FnMut(f64, &[C64], &[f64], &[C64], &mut [C64]) -> Result<bool, Refusal> + 'a;

/// The seed: `D = scale x step(R)` on lines in the band with a trusted
/// control, zero elsewhere.
pub(crate) fn seed_with(
    p: &Prepared,
    reference: &[f64],
    scale: f64,
    step: &mut LineStep<'_>,
) -> Result<Step, Refusal> {
    let (n, m) = (p.n(), p.m());
    let nr = record_len("reference", reference, n)?;
    let lines = nr / 2 + 1;
    let r = channels_rfft(reference, n, nr)?;
    let mut d = vec![ZERO; m * lines];
    let mut h = vec![ZERO; n * m];
    let mut w = vec![0.0; n];
    let mut rv = vec![ZERO; n];
    let mut dv = vec![ZERO; m];
    let mut corrected = 0;
    for k in 0..lines {
        let f = k as f64 * p.fs_hz / nr as f64;
        if !p.in_band(f) || !p.line_weights(f, &mut w) {
            continue;
        }
        p.grid.response_at(f, &mut h);
        for c in 0..n {
            rv[c] = r[c * lines + k];
        }
        dv.fill(ZERO);
        if step(f, &h, &w, &rv, &mut dv)? {
            corrected += 1;
            for j in 0..m {
                d[j * lines + k] = dv[j] * scale;
            }
        }
    }
    Ok(Step {
        drive: channels_irfft(&d, m, nr)?,
        corrected_lines: corrected,
        clamped_lines: 0,
        dropped_lines: 0,
        peak_scale: vec![1.0; m],
    })
}

/// The iterate: `D+ = D + step(R - Y)` on lines in the band with a trusted
/// control, the drive in force held elsewhere, then the clamps.
pub(crate) fn iterate_with(
    p: &Prepared,
    limits: &GrowthLimits,
    reference: &[f64],
    response: &[f64],
    drive: &[f64],
    step: &mut LineStep<'_>,
) -> Result<Step, Refusal> {
    let (n, m) = (p.n(), p.m());
    let nr = record_len("reference", reference, n)?;
    if record_len("response", response, n)? != nr {
        return Err(Refusal::RecordLength {
            what: "response",
            len: response.len(),
        });
    }
    if record_len("drive", drive, m)? != nr {
        return Err(Refusal::RecordLength {
            what: "drive",
            len: drive.len(),
        });
    }
    let lines = nr / 2 + 1;
    let err: Vec<f64> = reference.iter().zip(response).map(|(r, y)| r - y).collect();
    let e = channels_rfft(&err, n, nr)?;
    drop(err);
    let mut d = channels_rfft(drive, m, nr)?;
    // The base a line may always grow from: floor_db under the largest line
    // in the band.
    let mut largest = 0.0f64;
    for k in 0..lines {
        let f = k as f64 * p.fs_hz / nr as f64;
        if p.in_band(f) {
            let s: f64 = (0..m).map(|j| d[j * lines + k].norm_sqr()).sum();
            largest = largest.max(s.sqrt());
        }
    }
    let base = largest * 10f64.powf(-limits.floor_db / 20.0);
    let mut h = vec![ZERO; n * m];
    let mut w = vec![0.0; n];
    let mut ev = vec![ZERO; n];
    let mut dv = vec![ZERO; m];
    let mut old = vec![ZERO; m];
    let (mut corrected, mut clamped) = (0, 0);
    for k in 0..lines {
        let f = k as f64 * p.fs_hz / nr as f64;
        if !p.in_band(f) || !p.line_weights(f, &mut w) {
            continue;
        }
        p.grid.response_at(f, &mut h);
        for c in 0..n {
            ev[c] = e[c * lines + k];
        }
        dv.fill(ZERO);
        if !step(f, &h, &w, &ev, &mut dv)? {
            continue;
        }
        corrected += 1;
        for j in 0..m {
            old[j] = d[j * lines + k];
            dv[j] += old[j];
        }
        if clamp_line(&old, &mut dv, limits.max_db_per_play, base) {
            clamped += 1;
        }
        for j in 0..m {
            d[j * lines + k] = dv[j];
        }
    }
    let mut next = channels_irfft(&d, m, nr)?;
    drop(d);
    let peak_scale = (0..m)
        .map(|j| {
            clamp_peak(
                &drive[j * nr..(j + 1) * nr],
                &mut next[j * nr..(j + 1) * nr],
                limits.max_peak_db_per_play,
            )
        })
        .collect();
    Ok(Step {
        drive: next,
        corrected_lines: corrected,
        clamped_lines: clamped,
        dropped_lines: 0,
        peak_scale,
    })
}
