//! `tempered`: `matrix` whose gain is tempered line by line, with a step
//! back where a band's error grew.
//!
//! The step is `matrix`'s, `D+ = D + g Z (R - Y)` through the Tikhonov
//! inverse of the identification, but the gain is set on each record line
//! and each play:
//!
//! ```text
//! g = gain x min(1, margin) x step_factor
//! margin = (gamma2 - floor) / (margin_full - floor), at least 0
//! ```
//!
//! - **The margin** is the identification's quality there: `gamma2` is the
//!   lowest multiple coherence, on the grid line nearest the record line,
//!   of the controls that are trusted and weighted there. Full gain from
//!   `margin_full` up, none at the trust floor: the setup's coherence floor
//!   (the one the trust mask was drawn at, [`TemperedLaw::with_trust_floor`]),
//!   or [`DEFAULT_TRUST_FLOOR`] where the setup states none. Without a
//!   coherence the margin is 1.
//! - **The step factor** belongs to the grid line nearest the record line
//!   (the error of one record line is too noisy to steer by near the end):
//!   the grid line's error is the weighted error power summed over its
//!   record lines. After each play the factor halves on a grid line whose
//!   error grew since the play before and grows by 1.5, to at most 1, on
//!   one whose error did not. It has no lower bound.
//! - **The step back.** The law keeps, for each third-octave band (base-two
//!   centres 1000 x 2^(k/3) Hz, k = -17 to 3, so 20 Hz to 2 kHz; edges at
//!   2^(1/6) either side, the lower inclusive), the lowest weighted error
//!   power a play has had there at the rung and the drive that gave it.
//!   When a band's error power is more than `step_back_db` over that best,
//!   the band's lines are given the best drive back instead of a step.
//!   Lines outside every band never step back.
//!
//! A line whose matrix gives no inverse ([`crate::inverse::Dropped`]) keeps
//! the drive in force, as in `matrix`, and is counted in the step's
//! `dropped_lines`; the model never moves, so the same lines are dropped on
//! every call. The growth clamps of [`crate::clamp`] then apply as `matrix`
//! applies them. Errors at different rungs are never compared: at a new rung the
//! step factors return to 1 and the bests are cleared. Where every line's
//! error falls, the first play at a rung and every play after it is
//! `matrix`'s step exactly (at full margin).
//!
//! **Under a segmented call** each segment keeps its own step factors,
//! errors and bests, as if it were a record of its own: the rule is the
//! same arithmetic on the segment's lines, and nothing waits for the end of
//! the play. It is not required to match the whole-record call.
//!
//! **What it holds** between plays, per segment: the step factor and the
//! last error power of every grid line, the best error power of every band,
//! and the best drive on the record lines inside the bands. No matrix is
//! held per record line. [`held_bytes`] states the total and
//! [`check_hold`] refuses a setup over [`HOLD_BUDGET_BYTES`].

use crate::clamp::{clamp_line, clamp_peak, GrowthLimits};
use crate::followed::Span;
use crate::inverse::{mat_vec, tikhonov_mu, try_line_inverse, Regularization};
use crate::law::{check_gain, record_len, seed_with, Context, Prepared, Step};
use crate::model::Model;
use crate::refusal::{in_range, Refusal};
use crate::spectrum::{channels_irfft, channels_rfft};
use crate::C64;

/// The law's id.
pub const ID: &str = "tempered";

/// The multiple coherence at which the margin is zero where the setup states
/// no coherence floor (the research testbed's, and the controller's default
/// floor).
pub const DEFAULT_TRUST_FLOOR: f64 = 0.8;

/// What a grid line's step factor is multiplied by after a play whose error
/// grew there.
pub const STEP_DOWN: f64 = 0.5;

/// What a grid line's step factor is multiplied by (to at most 1) after a
/// play whose error did not grow there.
pub const STEP_UP: f64 = 1.5;

/// The base-two third-octave band centres the step back is judged in, Hz:
/// `1000 x 2^(k/3)`, k = -17 to 3.
pub fn band_centres_hz() -> [f64; 21] {
    let mut c = [0.0; 21];
    for (i, v) in c.iter_mut().enumerate() {
        *v = 1000.0 * 2f64.powf((i as f64 - 17.0) / 3.0);
    }
    c
}

/// The band a frequency falls in (lower edge inclusive), if any. Two
/// neighbours' computed edges may overlap by rounding; there the upper band
/// takes the frequency, as in the research testbed.
fn band_of(f: f64, edges: &[(f64, f64); 21]) -> Option<usize> {
    edges.iter().rposition(|(lo, hi)| f >= *lo && f < *hi)
}

fn band_edges() -> [(f64, f64); 21] {
    let c = band_centres_hz();
    let mut e = [(0.0, 0.0); 21];
    for (i, v) in e.iter_mut().enumerate() {
        *v = (c[i] * 2f64.powf(-1.0 / 6.0), c[i] * 2f64.powf(1.0 / 6.0));
    }
    e
}

/// The most it may hold between calls, bytes ([`held_bytes`]). A setup
/// that would need more is refused by name.
pub const HOLD_BUDGET_BYTES: usize = 144 << 20;

/// `tempered`'s parameters.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct TemperedParams {
    /// `gain`, the gain at full margin and step factor, 0.05 to 1.
    pub gain: f64,
    /// Tikhonov's floor, a fraction of the band's largest singular value of
    /// the identification, 0.01 to 0.3.
    pub floor: f64,
    /// The multiple coherence from which the full gain is used, 0.85 to 1.
    pub margin_full: f64,
    /// How far a band's error power may rise over its best at the rung
    /// before the band steps back to its best drive, dB, 0.1 to 6.
    pub step_back_db: f64,
    /// The first drive's back-off, -12 to 0 dB.
    pub start_scale_db: f64,
    /// The growth clamps.
    pub limits: GrowthLimits,
}

impl Default for TemperedParams {
    fn default() -> Self {
        TemperedParams {
            gain: 0.25,
            floor: 0.01,
            margin_full: 0.95,
            step_back_db: 1.0,
            start_scale_db: 0.0,
            limits: GrowthLimits::default(),
        }
    }
}

impl TemperedParams {
    /// Refuse a value outside its range.
    pub fn check(&self) -> Result<(), Refusal> {
        check_gain(self.gain, self.start_scale_db)?;
        in_range("floor", self.floor, 0.01, 0.3)?;
        in_range("margin_full", self.margin_full, 0.85, 1.0)?;
        in_range("step_back_db", self.step_back_db, 0.1, 6.0)?;
        self.limits.check()
    }
}

/// What the rule did on one call.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub struct RuleReport {
    /// Bands whose lines were given their best drive back.
    pub step_back_bands: usize,
    /// The mean gain over the lines it corrected (0 where it corrected none).
    pub mean_gain: f64,
}

/// One call's answer: the step and what the rule did.
#[derive(Clone, Debug, PartialEq)]
pub struct TemperedStep {
    /// The drive and the step's counts.
    pub step: Step,
    /// The rule on this call (zero for a seed).
    pub rule: RuleReport,
}

/// The record lines of a transform of `nr` frames at `fs_hz` that fall in
/// both the band and a third-octave band.
fn banded_lines(nr: usize, fs_hz: f64, band_hz: (f64, f64)) -> usize {
    let edges = band_edges();
    (0..=nr / 2)
        .filter(|&k| {
            let f = k as f64 * fs_hz / nr as f64;
            f >= band_hz.0 && f <= band_hz.1 && band_of(f, &edges).is_some()
        })
        .count()
}

/// What the law holds between calls at a setup, bytes: per segment, the step
/// factor and last error power of each grid line, the best error power of
/// each band, and the best drive on the record lines of a call that fall in
/// a band.
pub fn held_bytes(
    drives: usize,
    lines: usize,
    fs_hz: f64,
    band_hz: (f64, f64),
    call_len: usize,
    segments: usize,
) -> usize {
    let per =
        (lines + 1) * 2 * 8 + 21 * (8 + 24) + drives * banded_lines(call_len, fs_hz, band_hz) * 16;
    per * segments.max(1)
}

/// Refuse a setup whose hold ([`held_bytes`]) is over
/// [`HOLD_BUDGET_BYTES`], with the reason.
pub fn check_hold(
    drives: usize,
    lines: usize,
    fs_hz: f64,
    band_hz: (f64, f64),
    call_len: usize,
    segments: usize,
) -> Result<(), Refusal> {
    let held = held_bytes(drives, lines, fs_hz, band_hz, call_len, segments);
    if held > HOLD_BUDGET_BYTES {
        return Err(Refusal::Segment(format!(
            "{ID} would hold {:.1} MiB between plays (the best drive of each band), over its \
             {} MiB; shorten the record or narrow the band",
            held as f64 / (1u64 << 20) as f64,
            HOLD_BUDGET_BYTES >> 20
        )));
    }
    Ok(())
}

/// One segment's (or the whole record's) state.
#[derive(Clone, Debug, Default)]
struct Rule {
    /// The call's frames the bests were kept for.
    frames: usize,
    /// Step factor per grid line.
    factor: Vec<f64>,
    /// The last play's error power per grid line, none before the first
    /// play at the rung.
    last: Option<Vec<f64>>,
    /// The best error power per band.
    best_power: Vec<f64>,
    /// The best drive per band, its lines in order, the drives of each line
    /// together.
    best_drive: Vec<Vec<C64>>,
}

impl Rule {
    fn new(bins: usize, frames: usize) -> Self {
        Rule {
            frames,
            factor: vec![1.0; bins],
            last: None,
            best_power: vec![f64::INFINITY; 21],
            best_drive: vec![Vec::new(); 21],
        }
    }
}

/// `tempered` built for one setup. It keeps its rule between calls, so
/// unlike the fixed-model laws it is called with `&mut self` and told where
/// each call sits ([`Span`]) and the rung of the play it follows.
#[derive(Clone, Debug)]
pub struct TemperedLaw {
    p: Prepared,
    params: TemperedParams,
    mu: f64,
    /// Each control's multiple coherence on the grid, `controls x lines`,
    /// or none.
    coherence: Option<Vec<f64>>,
    /// The coherence at which the margin is zero.
    trust_floor: f64,
    edges: [(f64, f64); 21],
    rung: Option<f64>,
    rules: Vec<Rule>,
}

impl TemperedLaw {
    /// Build the law, refusing a parameter, a model, a context or a
    /// coherence by name. `coherence` is each control's multiple coherence
    /// on the model's grid, `controls x lines` (`data[c * lines + k]`), or
    /// none, when the margin is 1 everywhere.
    pub fn new(
        model: &Model,
        ctx: &Context,
        coherence: Option<&[f64]>,
        params: TemperedParams,
    ) -> Result<Self, Refusal> {
        params.check()?;
        let p = Prepared::new(model, ctx)?;
        let mu = tikhonov_mu(
            &p.grid,
            p.band_hz,
            &p.sqrt_w,
            Regularization::Tikhonov {
                floor: params.floor,
            },
        )?;
        if let Some(c) = coherence {
            if c.len() != model.controls * model.lines {
                return Err(Refusal::Model(format!(
                    "{} coherence values for {} controls on {} lines",
                    c.len(),
                    model.controls,
                    model.lines
                )));
            }
            if c.iter()
                .any(|v| !(v.is_finite() && (0.0..=1.0).contains(v)))
            {
                return Err(Refusal::Model("a coherence is not between 0 and 1".into()));
            }
        }
        Ok(TemperedLaw {
            p,
            params,
            mu,
            coherence: coherence.map(|c| c.to_vec()),
            trust_floor: DEFAULT_TRUST_FLOOR,
            edges: band_edges(),
            rung: None,
            rules: Vec::new(),
        })
    }

    /// The law with its margin zero at `floor`, the setup's coherence floor
    /// (the one the trust mask was drawn at) in place of
    /// [`DEFAULT_TRUST_FLOOR`]. Refused unless it is a number from 0 up to
    /// under `margin_full`.
    pub fn with_trust_floor(mut self, floor: f64) -> Result<Self, Refusal> {
        if !(floor.is_finite() && floor >= 0.0) {
            return Err(Refusal::Model(format!(
                "the coherence floor {floor} is not a number of 0 or more"
            )));
        }
        if floor >= self.params.margin_full {
            return Err(Refusal::Model(format!(
                "the coherence floor {floor} is not under margin_full {}; lower the floor \
                 or raise margin_full",
                self.params.margin_full
            )));
        }
        self.trust_floor = floor;
        Ok(self)
    }

    /// The coherence at which the margin is zero.
    pub fn trust_floor(&self) -> f64 {
        self.trust_floor
    }

    /// Controls.
    pub fn controls(&self) -> usize {
        self.p.n()
    }

    /// Drives.
    pub fn drives(&self) -> usize {
        self.p.m()
    }

    /// Grid lines a step factor is kept for (one past the grid, so a record
    /// line just over its top has one).
    fn bins(&self) -> usize {
        self.p.grid.lines() + 1
    }

    fn grid_bin(&self, f: f64) -> usize {
        (f / self.p.grid.df_hz() + 0.5).floor() as usize
    }

    /// The margin on a record line at `f`, given the line's weights.
    fn margin(&self, f: f64, w: &[f64]) -> f64 {
        let Some(coh) = &self.coherence else {
            return 1.0;
        };
        let lines = self.p.grid.lines();
        let g = self.grid_bin(f).min(lines - 1);
        let low = w
            .iter()
            .enumerate()
            .filter(|(_, w)| **w > 0.0)
            .map(|(c, _)| coh[c * lines + g])
            .fold(f64::INFINITY, f64::min);
        let low = if low.is_finite() { low } else { 1.0 };
        ((low - self.trust_floor) / (self.params.margin_full - self.trust_floor)).max(0.0)
    }

    /// `Z x` on one line; `false`, and the line counted in `dropped`, where
    /// the line gives no inverse.
    fn line(
        &self,
        h: &[C64],
        w: &[f64],
        x: &[C64],
        out: &mut [C64],
        dropped: &mut usize,
    ) -> Result<bool, Refusal> {
        let (n, m) = (self.p.n(), self.p.m());
        let regularization = Regularization::Tikhonov {
            floor: self.params.floor,
        };
        match try_line_inverse(h, n, m, w, regularization, self.mu)? {
            Ok(inv) => {
                mat_vec(&inv.z, m, n, x, out);
                Ok(true)
            }
            Err(_) => {
                *dropped += 1;
                Ok(false)
            }
        }
    }

    /// The first drive, `matrix`'s through the identification.
    pub fn seed(&mut self, reference: &[f64], span: Span) -> Result<Step, Refusal> {
        span.check()?;
        let scale = 10f64.powf(self.params.start_scale_db / 20.0);
        let me = &*self;
        let mut dropped = 0;
        let mut step = seed_with(&me.p, reference, scale, &mut |_, h, w, r, d| {
            me.line(h, w, r, d, &mut dropped)
        })?;
        step.dropped_lines = dropped;
        Ok(step)
    }

    /// The next drive from the play at `rung_db` over the call's span.
    pub fn iterate(
        &mut self,
        reference: &[f64],
        response: &[f64],
        drive: &[f64],
        rung_db: f64,
        span: Span,
    ) -> Result<TemperedStep, Refusal> {
        span.check()?;
        let (n, m) = (self.p.n(), self.p.m());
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
        if !rung_db.is_finite() {
            return Err(Refusal::NonFinite { what: "rung" });
        }
        if self.rung != Some(rung_db) || self.rules.len() != span.count {
            self.rung = Some(rung_db);
            self.rules = vec![Rule::new(self.bins(), nr); span.count];
        }
        if self.rules[span.index].frames != nr {
            self.rules[span.index] = Rule::new(self.bins(), nr);
        }
        let mut rule = std::mem::take(&mut self.rules[span.index]);
        let out = self.step(&mut rule, reference, response, drive, nr);
        self.rules[span.index] = rule;
        out
    }

    fn step(
        &self,
        rule: &mut Rule,
        reference: &[f64],
        response: &[f64],
        drive: &[f64],
        nr: usize,
    ) -> Result<TemperedStep, Refusal> {
        let (n, m) = (self.p.n(), self.p.m());
        let p = &self.p;
        let limits = &self.params.limits;
        let lines = nr / 2 + 1;
        let err: Vec<f64> = reference.iter().zip(response).map(|(r, y)| r - y).collect();
        let e = channels_rfft(&err, n, nr)?;
        drop(err);
        let mut d = channels_rfft(drive, m, nr)?;
        let freq = |k: usize| k as f64 * p.fs_hz / nr as f64;
        let mut w = vec![0.0; n];

        // First pass: the weighted error power by grid line and by band.
        let bins = self.bins();
        let mut power = vec![0.0; bins];
        let mut band_power = [0.0f64; 21];
        let mut band_lines = [0usize; 21];
        for k in 0..lines {
            let f = freq(k);
            if !p.in_band(f) || !p.line_weights(f, &mut w) {
                continue;
            }
            let pw: f64 = (0..n)
                .map(|c| e[c * lines + k].norm_sqr() * w[c] * w[c])
                .sum();
            power[self.grid_bin(f).min(bins - 1)] += pw;
            if let Some(b) = band_of(f, &self.edges) {
                band_power[b] += pw;
                band_lines[b] += 1;
            }
        }
        if let Some(last) = &rule.last {
            for (s, (now, before)) in rule.factor.iter_mut().zip(power.iter().zip(last)) {
                *s = if now > before {
                    STEP_DOWN * *s
                } else {
                    (STEP_UP * *s).min(1.0)
                };
            }
        }
        rule.last = Some(power);
        // Each band: step back, or keep this play's drive as its best.
        let over = 10f64.powf(self.params.step_back_db / 10.0);
        let mut back = [false; 21];
        let mut keep = [false; 21];
        for b in 0..21 {
            if band_lines[b] == 0 {
                continue;
            }
            if band_power[b] > rule.best_power[b] * over {
                back[b] = true;
            } else if band_power[b] < rule.best_power[b] {
                rule.best_power[b] = band_power[b];
                keep[b] = true;
            }
        }
        let mut kept: Vec<Vec<C64>> = (0..21)
            .map(|b| {
                if keep[b] {
                    Vec::with_capacity(band_lines[b] * m)
                } else {
                    Vec::new()
                }
            })
            .collect();
        let mut at = [0usize; 21];

        // The base a line may always grow from, as `matrix` sets it.
        let mut largest = 0.0f64;
        for k in 0..lines {
            if p.in_band(freq(k)) {
                let s: f64 = (0..m).map(|j| d[j * lines + k].norm_sqr()).sum();
                largest = largest.max(s.sqrt());
            }
        }
        let base = largest * 10f64.powf(-limits.floor_db / 20.0);

        // Second pass: the step.
        let mut h = vec![C64::new(0.0, 0.0); n * m];
        let mut ev = vec![C64::new(0.0, 0.0); n];
        let mut dv = vec![C64::new(0.0, 0.0); m];
        let mut old = vec![C64::new(0.0, 0.0); m];
        let (mut corrected, mut clamped, mut dropped) = (0usize, 0usize, 0usize);
        let mut gain_sum = 0.0;
        for k in 0..lines {
            let f = freq(k);
            if !p.in_band(f) || !p.line_weights(f, &mut w) {
                continue;
            }
            p.grid.response_at(f, &mut h);
            for c in 0..n {
                ev[c] = e[c * lines + k];
            }
            if !self.line(&h, &w, &ev, &mut dv, &mut dropped)? {
                continue;
            }
            let g = self.params.gain
                * self.margin(f, &w).min(1.0)
                * rule.factor[self.grid_bin(f).min(bins - 1)];
            gain_sum += g;
            corrected += 1;
            for j in 0..m {
                old[j] = d[j * lines + k];
                dv[j] = old[j] + dv[j] * g;
            }
            if let Some(b) = band_of(f, &self.edges) {
                if back[b] {
                    let i = at[b];
                    dv.copy_from_slice(&rule.best_drive[b][i * m..(i + 1) * m]);
                    at[b] += 1;
                } else if keep[b] {
                    kept[b].extend_from_slice(&old);
                }
            }
            if clamp_line(&old, &mut dv, limits.max_db_per_play, base) {
                clamped += 1;
            }
            for j in 0..m {
                d[j * lines + k] = dv[j];
            }
        }
        for b in 0..21 {
            if keep[b] {
                rule.best_drive[b] = std::mem::take(&mut kept[b]);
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
        Ok(TemperedStep {
            step: Step {
                drive: next,
                corrected_lines: corrected,
                clamped_lines: clamped,
                peak_scale,
                dropped_lines: dropped,
            },
            rule: RuleReport {
                step_back_bands: back.iter().filter(|b| **b).count(),
                mean_gain: if corrected > 0 {
                    gain_sum / corrected as f64
                } else {
                    0.0
                },
            },
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_tempered_bands_are_the_base_two_third_octaves_from_20_hz_to_2_khz() {
        let c = band_centres_hz();
        assert!((c[0] - 19.686).abs() < 1e-3, "{}", c[0]);
        assert!((c[17] - 1000.0).abs() < 1e-12);
        assert!((c[20] - 2000.0).abs() < 1e-9);
        let e = band_edges();
        for b in 0..20 {
            assert!((e[b].1 - e[b + 1].0).abs() < 1e-9 * e[b].1, "bands meet");
        }
        assert_eq!(band_of(1000.0, &e), Some(17));
        assert_eq!(band_of(e[17].0, &e), Some(17), "the lower edge is inside");
        assert_eq!(band_of(10.0, &e), None);
        assert_eq!(band_of(3000.0, &e), None);
    }
}
