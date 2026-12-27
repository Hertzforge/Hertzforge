//! A stored level on a test module's own frequency grid: what every module that
//! starts from a model reads.
//!
//! A module states its line spacing and the lines it controls, and gets the
//! response there with the coherence and the record of which directions were
//! measured. A spacing that is a whole multiple of the model's is
//! [`ArticleModel::on_grid`]. Any other is read between the model's lines, and only
//! where the model's lines are close enough together to hold every resonance it
//! shows (`docs/article-model.md`, "Reading on Another Grid"). The delay is already
//! out: every response here is in the timing level's time.

use crate::response::reach;
use crate::{ArticleModel, MatrixStack, ModelError, C64};
use std::fmt;

/// The fewest model lines across a resonance's half-power bandwidth for the
/// response between them to be read.
pub const LINES_PER_BANDWIDTH: f64 = 3.0;
/// A peak this far under the highest of the same gauge and drive is not judged, dB.
pub const PEAK_RANGE_DB: f64 = 40.0;

const NOT_KNOWN: C64 = C64::new(f64::NAN, f64::NAN);

/// Which stored level is read.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum WantedLevel {
    /// The random level with the highest response.
    Highest,
    /// The random level nearest this overall response, dB.
    Nearest(f64),
    /// This level, by its number in the model.
    Number(usize),
}

/// A module's lines: `line * df_hz` for each line of `band`, the end left out.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct ModuleGrid {
    pub df_hz: f64,
    pub band: (usize, usize),
}

/// How the module's lines were read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Reading {
    /// The module's lines are the model's.
    Own,
    /// Each is an average of the model's lines about it.
    Averaged,
    /// Each is between two of the model's lines.
    Between,
}

/// A level on a module's lines. Line `k` here is the module's line `band.0 + k`.
#[derive(Clone, Debug)]
pub struct Adapted {
    /// The number of the level read.
    pub level: usize,
    /// The overall response it reached, dB.
    pub overall_db: Option<f64>,
    pub grid: ModuleGrid,
    pub reading: Reading,
    /// Per line, whether the model knows the response in every direction. Where it
    /// does not, everything below is `NaN` or -1 and nothing is put in its place.
    pub covered: Vec<bool>,
    /// Per line, gauges by drives, each gauge's unit per volt.
    pub frf: MatrixStack,
    /// Per gauge, the coherence with all the drives; `None` for a gauge whose
    /// autospectrum is not stored.
    pub coherence: Vec<Option<Vec<f64>>>,
    /// Per line and direction (`lines * drives`), strongest first: the level the
    /// response comes from. A line made of several of the model's has the earliest.
    pub source: Vec<i32>,
}

/// One gauge's response to the only drive: the form a single-shaker module takes.
#[derive(Clone, Debug, PartialEq)]
pub struct SingleDrive {
    /// Per line of the module's band; `NaN` where the model does not know it.
    pub h: Vec<C64>,
    /// `None` when the gauge's autospectrum is not stored.
    pub coherence: Option<Vec<f64>>,
    /// Per line, whether the level read measured it itself.
    pub measured: Vec<bool>,
}

/// Why a model cannot be read as a module needs it.
#[derive(Clone, Debug, PartialEq)]
pub enum AdaptError {
    /// The level asked for is not in the model, or holds no random response.
    Level(String),
    /// The model does not know the response over the module's band.
    Band {
        /// The module's band, Hz.
        asked: (f64, f64),
        /// The model's, Hz.
        measured: (f64, f64),
        /// The module's lines the model does not know, Hz, in runs from the first to the last
        /// of lines side by side; how many they are, and all of the module's.
        missing: Vec<(f64, f64)>,
        unknown: usize,
        lines: usize,
    },
    /// The model's lines are too far apart to be read between.
    Resolution {
        /// The module's line spacing, Hz.
        asked_df_hz: f64,
        /// The model's, Hz.
        df_hz: f64,
        /// The resonance that is not held, and its half-power bandwidth as stored, Hz.
        f_hz: f64,
        bandwidth_hz: f64,
    },
    /// The model has another number of drives than the module's form.
    Drives(usize),
    /// No gauge of the model has this channel number.
    Gauge(u32),
    /// The module's own grid is not a grid.
    Grid(String),
    Model(ModelError),
}

impl AdaptError {
    /// The refusal's name.
    pub fn name(&self) -> &'static str {
        match self {
            AdaptError::Level(_) => "model_level",
            AdaptError::Band { .. } => "model_incomplete_lines",
            AdaptError::Resolution { .. } => "model_resolution",
            AdaptError::Drives(_) | AdaptError::Gauge(_) => "model_mismatch",
            AdaptError::Grid(_) => "model_grid",
            AdaptError::Model(_) => "model_unreadable",
        }
    }
}

impl fmt::Display for AdaptError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            AdaptError::Level(s) | AdaptError::Grid(s) => f.write_str(s),
            AdaptError::Band {
                asked,
                measured,
                missing,
                unknown,
                lines,
            } => {
                write!(
                    f,
                    "the model does not know the response on {unknown} of the test's {lines} \
                     lines: {}",
                    runs_words(missing)
                )?;
                let (low, high) = (hz_words(measured.0), hz_words(measured.1));
                // The test's end lines may themselves be the ones past the model's band.
                if asked.0 < measured.0 || measured.1 < asked.1 {
                    write!(
                        f,
                        ". The model was measured from {low} to {high} Hz: give the test a band \
                         with every line in that, or measure a model over the test's band"
                    )
                } else {
                    f.write_str(
                        ". Those lines are inside the model's band, and this level of it did not \
                         measure them: load another level, or measure the model again",
                    )
                }
            }
            AdaptError::Resolution {
                asked_df_hz,
                df_hz,
                f_hz,
                bandwidth_hz,
            } => write!(
                f,
                "the test's lines are {asked_df_hz} Hz apart and fall between the model's, which \
                 are {df_hz} Hz apart: too far to hold the resonance at {f_hz:.1} Hz, whose \
                 half-power bandwidth is {bandwidth_hz:.2} Hz and needs {LINES_PER_BANDWIDTH} lines. \
                 Give the test lines {df_hz} Hz apart or a whole multiple of that, by its sample \
                 rate and frame, or measure the model with lines closer together"
            ),
            AdaptError::Drives(n) => write!(
                f,
                "the model was measured with {n} drives and a single-shaker test has one"
            ),
            AdaptError::Gauge(c) => write!(f, "the model has no gauge on channel {c}"),
            AdaptError::Model(e) => write!(f, "{e}"),
        }
    }
}

impl std::error::Error for AdaptError {}

impl From<ModelError> for AdaptError {
    fn from(e: ModelError) -> Self {
        AdaptError::Model(e)
    }
}

impl Adapted {
    /// The same, or the refusal when a line of the module's band is not known: what a
    /// module asks before the model stands in for its own identification.
    pub fn whole(self, model: &ArticleModel) -> Result<Self, AdaptError> {
        if self.covered.iter().all(|c| *c) {
            return Ok(self);
        }
        Err(band_error(model, self.grid, &self.covered))
    }

    /// Where each direction of a line comes from, strongest first.
    pub fn line_source(&self, line: usize) -> &[i32] {
        let d = self.frf.cols();
        &self.source[line * d..(line + 1) * d]
    }

    /// Whether the level read measured every direction of a line itself.
    pub fn measured(&self, line: usize) -> bool {
        self.line_source(line)
            .iter()
            .all(|&s| usize::try_from(s) == Ok(self.level))
    }

    /// The response of the gauge on the model's channel `channel` to the model's one
    /// drive. A model of several drives is refused.
    pub fn single_drive(
        &self,
        model: &ArticleModel,
        channel: u32,
    ) -> Result<SingleDrive, AdaptError> {
        if self.frf.cols() != 1 {
            return Err(AdaptError::Drives(self.frf.cols()));
        }
        let gauges = model.header().gauges();
        let at = gauges
            .iter()
            .position(|r| r.channel == channel)
            .ok_or(AdaptError::Gauge(channel))?;
        let lines = 0..self.covered.len();
        Ok(SingleDrive {
            h: lines.clone().map(|k| self.frf.get(k, at, 0)).collect(),
            coherence: self.coherence[at].clone(),
            measured: lines.map(|k| self.measured(k)).collect(),
        })
    }
}

/// The refusal of a grid whose lines are known where `covered` says.
fn band_error(model: &ArticleModel, grid: ModuleGrid, covered: &[bool]) -> AdaptError {
    let (lo, hi) = grid.band;
    let hz = |k: usize| (lo + k) as f64 * grid.df_hz;
    let mut missing: Vec<(f64, f64)> = Vec::new();
    for k in (0..covered.len()).filter(|&k| !covered[k]) {
        match missing.last_mut().filter(|_| k > 0 && !covered[k - 1]) {
            Some(run) => run.1 = hz(k),
            None => missing.push((hz(k), hz(k))),
        }
    }
    AdaptError::Band {
        asked: (hz(0), hz(hi - lo - 1)),
        measured: model.valid_band_hz(),
        missing,
        unknown: covered.iter().filter(|c| !**c).count(),
        lines: hi - lo,
    }
}

/// The most runs of lines a refusal names one by one.
const RUNS_NAMED: usize = 3;

/// Runs of lines in words: `at 20.31 Hz and from 980 to 1000 Hz`.
fn runs_words(runs: &[(f64, f64)]) -> String {
    let one = |&(a, b): &(f64, f64)| match a == b {
        true => format!("at {} Hz", hz_words(a)),
        false => format!("from {} to {} Hz", hz_words(a), hz_words(b)),
    };
    let mut said: Vec<String> = runs.iter().take(RUNS_NAMED).map(one).collect();
    if let Some(more) = runs.len().checked_sub(RUNS_NAMED).filter(|n| *n > 0) {
        said.push(format!("in {more} more places"));
    }
    match said.split_last() {
        Some((last, before)) if !before.is_empty() => format!("{} and {last}", before.join(", ")),
        _ => said.concat(),
    }
}

/// A frequency to a hundredth of a hertz, with no zeros after it.
fn hz_words(f: f64) -> String {
    let said = format!("{f:.2}");
    said.trim_end_matches('0').trim_end_matches('.').to_owned()
}

impl ArticleModel {
    /// The number of the level wanted, when the model stores it.
    pub fn level_wanted(&self, wanted: WantedLevel) -> Result<usize, AdaptError> {
        let none = |e: ModelError| AdaptError::Level(e.to_string());
        match wanted {
            WantedLevel::Highest => self.highest_level().map_err(none),
            WantedLevel::Nearest(db) => self.nearest_level(db).map_err(none),
            WantedLevel::Number(k) => {
                let levels = &self.header().levels;
                match levels.get(k) {
                    None => Err(AdaptError::Level(format!(
                        "level {k} is not stored; the model has {}, numbered from 0",
                        levels.len()
                    ))),
                    Some(_) => self
                        .random(k)
                        .map(|_| k)
                        .map_err(|e| AdaptError::Level(e.to_string())),
                }
            }
        }
    }

    /// The level `wanted` on a module's lines. Lines the model does not know are said
    /// to be so ([`Adapted::whole`] refuses them); a module's band with no line the
    /// model knows, and a model too coarse to be read between its lines, are refused.
    pub fn adapted(&self, wanted: WantedLevel, grid: ModuleGrid) -> Result<Adapted, AdaptError> {
        let level = self.level_wanted(wanted)?;
        let (lo, hi) = grid.band;
        if !(grid.df_hz.is_finite() && grid.df_hz > 0.0 && lo < hi) {
            return Err(AdaptError::Grid(format!(
                "lines {lo} to {hi} of {} Hz are not a band",
                grid.df_hz
            )));
        }
        let own = self.header().grid.df_hz;
        let m = (grid.df_hz / own).round();
        let multiple = m >= 1.0 && (grid.df_hz - m * own).abs() <= 1e-9 * grid.df_hz;
        let mut out = if multiple {
            self.averaged(level, grid, m as usize)?
        } else {
            self.between(level, grid)?
        };
        out.overall_db = self.header().levels[level].reached.overall_db;
        if out.covered.iter().any(|c| *c) {
            Ok(out)
        } else {
            Err(band_error(self, grid, &out.covered))
        }
    }

    fn blank(&self, level: usize, grid: ModuleGrid, reading: Reading) -> Adapted {
        let h = self.header();
        let (n, g, d) = (
            grid.band.1 - grid.band.0,
            h.gauges().len(),
            h.drives().len(),
        );
        let mut frf = MatrixStack::zeros(n, g, d);
        frf.data_mut().fill(NOT_KNOWN);
        Adapted {
            level,
            overall_db: None,
            grid,
            reading,
            covered: vec![false; n],
            frf,
            coherence: vec![None; g],
            source: vec![-1; n * d],
        }
    }

    /// Every `m`th line, by the guide's average.
    fn averaged(&self, level: usize, grid: ModuleGrid, m: usize) -> Result<Adapted, AdaptError> {
        let reading = if m == 1 {
            Reading::Own
        } else {
            Reading::Averaged
        };
        let mut out = self.blank(level, grid, reading);
        let first = self.header().grid.band[0];
        let end = self.header().grid.band[1];
        // No line of the module's spacing in the model's band at all.
        if first.div_ceil(m) > (end - 1) / m {
            return Ok(out);
        }
        let valid = self.header().validity.band;
        let on = self.on_grid(level, grid.df_hz)?;
        let source = self.response(level)?.source;
        let d = out.frf.cols();
        let lines = out.covered.len();
        for (c, from) in out.coherence.iter_mut().zip(&on.coherence) {
            *c = from.as_ref().map(|_| vec![f64::NAN; lines]);
        }
        for k in 0..lines {
            let line = grid.band.0 + k;
            let Some(at) = line.checked_sub(on.first_line) else {
                continue;
            };
            if !on.covered.get(at).copied().unwrap_or(false) {
                continue;
            }
            out.covered[k] = true;
            out.frf.line_mut(k).copy_from_slice(on.frf.line(at));
            for (c, from) in out.coherence.iter_mut().zip(&on.coherence) {
                if let (Some(c), Some(from)) = (c, from) {
                    c[k] = from[at];
                }
            }
            let r = reach(line * m, m, valid).unwrap_or(0);
            let used = line * m - r - first..=line * m + r - first;
            for j in 0..d {
                let of = used.clone().map(|b| source[b * d + j]);
                out.source[k * d + j] = of.min().unwrap_or(-1);
            }
        }
        Ok(out)
    }

    /// Lines between the model's ([`part_way`]).
    fn between(&self, level: usize, grid: ModuleGrid) -> Result<Adapted, AdaptError> {
        let mut out = self.blank(level, grid, Reading::Between);
        let own = &self.header().grid;
        let [first, _] = own.band;
        let valid = self.header().validity.band;
        let from = self.response(level)?;
        let coherence = self.multiple_coherence(level)?;
        let (lines, d) = (out.covered.len(), out.frf.cols());
        for (c, stored) in out.coherence.iter_mut().zip(&coherence) {
            *c = stored.as_ref().map(|_| vec![f64::NAN; lines]);
        }
        let known =
            |line: usize| (valid[0]..valid[1]).contains(&line) && from.complete[line - first];
        // The model's lines the module's rest on, to judge their spacing.
        let mut used: Option<(usize, usize)> = None;
        for k in 0..lines {
            let at = (grid.band.0 + k) as f64 * grid.df_hz / own.df_hz;
            let on_line = (at - at.round()).abs() <= 1e-9 * at.max(1.0);
            let (below, above, share) = if on_line {
                (at.round() as usize, at.round() as usize, 0.0)
            } else {
                (at.floor() as usize, at.floor() as usize + 1, at.fract())
            };
            if !(known(below) && known(above)) {
                continue;
            }
            used = Some(used.map_or((below, above), |(a, b)| (a.min(below), b.max(above))));
            out.covered[k] = true;
            let (a, b) = (below - first, above - first);
            let ends = from.frf.line(a).iter().zip(from.frf.line(b));
            for (to, (x, y)) in out.frf.line_mut(k).iter_mut().zip(ends) {
                *to = part_way(*x, *y, share);
            }
            // The lower of the two: neither line vouches for what is between them.
            for (c, stored) in out.coherence.iter_mut().zip(&coherence) {
                if let (Some(c), Some(stored)) = (c, stored) {
                    c[k] = stored[a].min(stored[b]);
                }
            }
            for j in 0..d {
                out.source[k * d + j] = from.source[a * d + j].min(from.source[b * d + j]);
            }
        }
        if let Some((a, b)) = used {
            if let Some((f_hz, bandwidth_hz)) = self.not_held(level, &from.frf, (a, b)) {
                return Err(AdaptError::Resolution {
                    asked_df_hz: grid.df_hz,
                    df_hz: own.df_hz,
                    f_hz,
                    bandwidth_hz,
                });
            }
        }
        Ok(out)
    }

    /// The narrowest resonance on the model's lines `a` to `b` with fewer than
    /// [`LINES_PER_BANDWIDTH`] lines across it, and its bandwidth, Hz: from the level's
    /// resonance table, and from every peak of the stored response, since a model
    /// stored from a test has no table.
    fn not_held(
        &self,
        level: usize,
        frf: &MatrixStack,
        (a, b): (usize, usize),
    ) -> Option<(f64, f64)> {
        let grid = &self.header().grid;
        let df = grid.df_hz;
        let mut narrowest: Option<(f64, f64)> = None;
        let mut take = |f: f64, width: f64| {
            if width < LINES_PER_BANDWIDTH * df && narrowest.is_none_or(|(_, w)| width < w) {
                narrowest = Some((f, width));
            }
        };
        let band = a as f64 * df..=b as f64 * df;
        let table = self.header().levels[level].resonances.iter().flatten();
        for r in table.filter(|r| band.contains(&r.f_hz)) {
            take(r.f_hz, 2.0 * r.damping_ratio * r.f_hz);
        }
        let (lines, g, d) = frf.dims();
        for (i, j) in (0..g * d).map(|k| (k / d, k % d)) {
            let power: Vec<f64> = (0..lines).map(|l| frf.get(l, i, j).norm_sqr()).collect();
            for (peak, lines_wide) in peaks(&power) {
                let line = grid.band[0] + peak;
                if (a..=b).contains(&line) {
                    take(line as f64 * df, lines_wide * df);
                }
            }
        }
        narrowest
    }
}

/// `share` of the way from one line's response to the next one's: the phase of the
/// straight line between them, and a magnitude that goes evenly from the one to the
/// other. The straight line's own magnitude sags where the phase turns, which would
/// leave a peak standing on either side of the sag that nobody measured.
fn part_way(x: C64, y: C64, share: f64) -> C64 {
    let chord = x * (1.0 - share) + y * share;
    let magnitude = x.norm() * (1.0 - share) + y.norm() * share;
    let length = chord.norm();
    if length > 0.0 {
        chord * (magnitude / length)
    } else {
        chord
    }
}

/// Each peak of a power response and its half-power width in lines. A peak that comes
/// down to half on one side only is twice as wide as that side; one that comes down on
/// neither before a higher one stands beside it, or that is more than
/// [`PEAK_RANGE_DB`] under the highest, is left out.
fn peaks(power: &[f64]) -> Vec<(usize, f64)> {
    let highest = power.iter().copied().filter(|p| p.is_finite());
    let floor = highest.fold(0.0, f64::max) * 10f64.powf(-PEAK_RANGE_DB / 10.0);
    let side = |peak: usize, step: isize| -> Option<f64> {
        let half = power[peak] / 2.0;
        let mut before = power[peak];
        for n in 1.. {
            let at = peak.checked_add_signed(step * n)?;
            let p = *power.get(at)?;
            if p.is_nan() || p > power[peak] {
                return None;
            }
            if p <= half {
                return Some(n as f64 - 1.0 + (before - half) / (before - p));
            }
            before = p;
        }
        None
    };
    let mut out = Vec::new();
    for k in 0..power.len() {
        let p = power[k];
        let below = k.checked_sub(1).map_or(0.0, |b| power[b]);
        let above = power.get(k + 1).copied().unwrap_or(0.0);
        // The first line of a flat top stands for it.
        if !(p > floor && p > 0.0 && p > below && p >= above) {
            continue;
        }
        // A band edge is not a peak: what is past it is not known.
        if k == 0 || k + 1 == power.len() {
            continue;
        }
        match (side(k, -1), side(k, 1)) {
            (Some(l), Some(r)) => out.push((k, l + r)),
            (Some(s), None) | (None, Some(s)) => out.push((k, 2.0 * s)),
            (None, None) => {}
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_peaks_width_is_its_half_power_bandwidth_in_lines() {
        // |1 / (1 + j 2 x / B)|^2 about line 100, B lines wide.
        let mode = |b: f64| -> Vec<f64> {
            (0..200)
                .map(|k| 1.0 / (1.0 + (2.0 * (f64::from(k) - 100.0) / b).powi(2)))
                .collect()
        };
        for b in [6.0, 12.0, 30.0] {
            let found = peaks(&mode(b));
            assert_eq!(found.len(), 1);
            assert_eq!(found[0].0, 100);
            assert!((found[0].1 / b - 1.0).abs() < 0.03, "{b}: {found:?}");
        }
        // Under three lines it reads under three, wherever it falls between lines.
        for off in [0.0, 0.25, 0.5] {
            let p: Vec<f64> = (0..200)
                .map(|k| 1.0 / (1.0 + (f64::from(k) - 100.0 - off).powi(2)))
                .collect();
            let found = peaks(&p);
            assert!(found[0].1 < LINES_PER_BANDWIDTH, "{off}: {found:?}");
        }
    }

    #[test]
    fn an_edge_and_a_small_ripple_are_not_peaks() {
        let falling: Vec<f64> = (1..50).map(|k| 1.0 / f64::from(k)).collect();
        assert!(peaks(&falling).is_empty());
        let mut far_down = vec![1.0; 50];
        far_down[20] = 1e6;
        far_down[40] = 3.0;
        assert_eq!(peaks(&far_down).len(), 1);
    }
}
