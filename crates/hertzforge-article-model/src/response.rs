//! What is formed from the stored matrices: a level's frequency response, its
//! coherence, and the same in the coordinates the test was controlled in.
//!
//! All of it is per line in the convention `G = E[X X^H]`. The cross spectrum is
//! used with the level's applied delay taken out,
//! `A = G_rd e^(+j 2 pi f applied_s)`, so every level is in the timing level's
//! time. The pseudo-inverse of the drive matrix drops eigenvalues at or below
//! `D * 2^-52` times the largest.

use crate::{rules, ArticleModel, HermitianStack, MatrixStack, ModelError, C64};
use hertzforge_sdm::linalg;

const ZERO: C64 = C64::new(0.0, 0.0);

/// The share of a direction, as a length, that may be unknown before the line is
/// incomplete. A direction carried whole leaves rounding only.
const UNKNOWN_TOLERANCE: f64 = 1e-6;

/// The frequency response of a level, whole: measured in the directions the level
/// drove and carried from earlier levels in the rest, with the record of which is
/// which.
#[derive(Clone, Debug, PartialEq)]
pub struct LevelResponse {
    /// The level this is the response of.
    pub level: usize,
    /// Per line, gauges by drives, each gauge's unit per volt.
    pub frf: MatrixStack,
    /// Per line, the drive directions, one to a column, strongest first.
    pub directions: MatrixStack,
    /// Per line and direction, the level the response comes from: this level where
    /// it was measured here, an earlier one where it is carried, -1 where it was
    /// never measured.
    pub source: Vec<i32>,
    /// Per line, whether some part of the response is not known at any level. `frf`
    /// holds nothing for that part, so on such a line it is not the response of the
    /// structure, and a caller says so or leaves the line out.
    pub incomplete: Vec<bool>,
}

impl LevelResponse {
    /// Where each direction of a line comes from.
    pub fn line_source(&self, line: usize) -> &[i32] {
        let d = self.frf.cols();
        &self.source[line * d..(line + 1) * d]
    }

    /// Whether each direction of a line was measured at this level.
    pub fn measured(&self, line: usize) -> Vec<bool> {
        let own = |&s: &i32| usize::try_from(s) == Ok(self.level);
        self.line_source(line).iter().map(own).collect()
    }

    /// Whether this level measured every direction of a line itself.
    pub fn measured_every_direction(&self, line: usize) -> bool {
        self.measured(line).into_iter().all(|m| m)
    }
}

/// The directions of a level, with the power it put in each.
struct Directions {
    vectors: MatrixStack,
    source: Vec<i32>,
    power: Vec<f64>,
}

fn linear(e: linalg::LinalgError) -> ModelError {
    ModelError::Unavailable(e.to_string())
}

impl ArticleModel {
    /// The cross spectrum of a random level with its applied delay taken out.
    pub fn aligned_cross(&self, level: usize) -> Result<MatrixStack, ModelError> {
        let applied = self.random(level)?.delay.applied_s;
        let mut cross = self.cross_matrix(level)?;
        for (line, f) in self.header().grid.frequencies().into_iter().enumerate() {
            let turn = C64::from_polar(1.0, 2.0 * std::f64::consts::PI * f * applied);
            cross.line_mut(line).iter_mut().for_each(|x| *x *= turn);
        }
        Ok(cross)
    }

    /// The directions of a level: the stored ones, or, when none are stored, those
    /// of the drive matrix, each measured here if it was driven at all.
    fn directions(&self, level: usize) -> Result<Directions, ModelError> {
        let m = &self.random(level)?.matrices;
        let drive = self.drive_matrix(level)?;
        let (lines, d) = (drive.lines(), drive.n());
        if let (Some(v), Some(s)) = (&m.directions, &m.direction_source) {
            let vectors = self.matrix(v)?;
            let power = (0..lines * d)
                .map(|k| rules::quadratic(&drive, k / d, vectors.line(k / d), k % d, k % d).re)
                .collect();
            return Ok(Directions {
                vectors,
                source: self.i32s(s)?,
                power,
            });
        }
        let e = linalg::eigh(&drive).map_err(linear)?;
        let mut out = Directions {
            vectors: MatrixStack::zeros(lines, d, d),
            source: vec![-1; lines * d],
            power: vec![0.0; lines * d],
        };
        for line in 0..lines {
            // Ascending from the solver, largest first here.
            let values = &e.values[line * d..(line + 1) * d];
            let floor = d as f64 * f64::EPSILON * values[d - 1];
            for j in 0..d {
                let from = d - 1 - j;
                for r in 0..d {
                    let x = e.vectors.get(line, r, from);
                    out.vectors.set(line, r, j, x);
                }
                if values[from] > floor && values[from] > 0.0 {
                    out.source[line * d + j] = level as i32;
                    out.power[line * d + j] = values[from];
                }
            }
        }
        Ok(out)
    }

    /// The response of a random level, on every stored line.
    ///
    /// In a direction the level measured this is the H1 estimate from its own
    /// matrices, `(A v) v^H / p`; in a direction it did not, it is the response
    /// formed at the level the model names, `(H_s v) v^H`. A level that measured
    /// every direction gives plain H1.
    pub fn response(&self, level: usize) -> Result<LevelResponse, ModelError> {
        self.random(level)?;
        // The levels this one draws on, and what they draw on. Sources are always
        // earlier, so one pass down finds them and one pass up forms them.
        let mut needed = vec![false; level + 1];
        needed[level] = true;
        let mut directions: Vec<Option<Directions>> = Vec::new();
        directions.resize_with(level + 1, || None);
        for l in (0..=level).rev() {
            if needed[l] {
                let of = self.directions(l)?;
                for &s in &of.source {
                    if let Ok(s) = usize::try_from(s) {
                        needed[s] = true;
                    }
                }
                directions[l] = Some(of);
            }
        }
        // Beside each response, what is unknown of it: a drives by drives matrix
        // that takes a drive to the part of it no level measured.
        let mut formed: Vec<Option<(MatrixStack, MatrixStack)>> = vec![None; level + 1];
        for l in 0..=level {
            if let Some(of) = &directions[l] {
                formed[l] = Some(self.form(l, of, &formed)?);
            }
        }
        let missing = || ModelError::Unavailable(format!("level {level} was not formed"));
        let (frf, unknown) = formed.pop().flatten().ok_or_else(missing)?;
        let of = directions.pop().flatten().ok_or_else(missing)?;
        let incomplete = (0..unknown.lines())
            .map(|b| {
                let size: f64 = unknown.line(b).iter().map(|x| x.norm_sqr()).sum();
                size.sqrt() > UNKNOWN_TOLERANCE
            })
            .collect();
        Ok(LevelResponse {
            level,
            frf,
            directions: of.vectors,
            source: of.source,
            incomplete,
        })
    }

    /// One level's response and its unknown part, from the earlier levels' ones.
    fn form(
        &self,
        level: usize,
        of: &Directions,
        earlier: &[Option<(MatrixStack, MatrixStack)>],
    ) -> Result<(MatrixStack, MatrixStack), ModelError> {
        let cross = self.aligned_cross(level)?;
        let (lines, g, d) = cross.dims();
        let mut frf = MatrixStack::zeros(lines, g, d);
        let mut unknown = MatrixStack::zeros(lines, d, d);
        for line in 0..lines {
            for j in 0..d {
                let k = line * d + j;
                let v: Vec<C64> = (0..d).map(|r| of.vectors.get(line, r, j)).collect();
                let Ok(source) = usize::try_from(of.source[k]) else {
                    add_outer(unknown.line_mut(line), &v, &v);
                    continue;
                };
                if source == level {
                    let part: Vec<C64> = times(cross.line(line), &v)
                        .into_iter()
                        .map(|x| x / of.power[k])
                        .collect();
                    add_outer(frf.line_mut(line), &part, &v);
                } else if let Some((h, u)) = &earlier[source] {
                    add_outer(frf.line_mut(line), &times(h.line(line), &v), &v);
                    add_outer(unknown.line_mut(line), &times(u.line(line), &v), &v);
                }
            }
        }
        Ok((frf, unknown))
    }

    /// Multiple coherence of each gauge with all the drives, a value per line,
    /// from this level's own matrices. `None` for a gauge with no stored
    /// autospectrum, which is not a coherence of 0. With one drive it is the
    /// ordinary coherence.
    ///
    /// It describes what this level played: it says nothing of a direction whose
    /// response is carried.
    pub fn multiple_coherence(&self, level: usize) -> Result<Vec<Option<Vec<f64>>>, ModelError> {
        let auto = self.autospectra(level)?;
        let explained = self.explained(level, &self.cross_matrix(level)?)?;
        Ok(auto
            .into_iter()
            .zip(explained)
            .map(|(auto, explained)| auto.map(|auto| ratios(&explained, &auto)))
            .collect())
    }

    /// Ordinary coherence of a gauge with each drive alone, a value per line and
    /// drive (`lines * drives`), from this level's own matrices:
    /// `|G_rd|^2 / (G_rr G_dd)`, and 0 where either autospectrum is not positive.
    /// With partly coherent drives these overlap, so they do not add up to the
    /// multiple coherence.
    pub fn ordinary_coherence(&self, level: usize) -> Result<Vec<Option<Vec<f64>>>, ModelError> {
        let auto = self.autospectra(level)?;
        let (cross, drive) = (self.cross_matrix(level)?, self.drive_matrix(level)?);
        let d = drive.n();
        let of = |gauge: usize, auto: Vec<f64>| {
            (0..auto.len() * d)
                .map(|k| {
                    let (line, j) = (k / d, k % d);
                    let both = cross.get(line, gauge, j).norm_sqr();
                    ratio(both, auto[line] * drive.get(line, j, j).re)
                })
                .collect()
        };
        let gauges = auto.into_iter().enumerate();
        Ok(gauges.map(|(i, auto)| auto.map(|a| of(i, a))).collect())
    }

    /// `(G_rd G_dd^+ G_rd^H)_ii` per row of a cross spectrum and line: the part of
    /// the autospectrum the drives explain.
    fn explained(&self, level: usize, cross: &MatrixStack) -> Result<Vec<Vec<f64>>, ModelError> {
        let e = linalg::eigh(&self.drive_matrix(level)?).map_err(linear)?;
        let (lines, rows, d) = cross.dims();
        let mut out = vec![vec![0.0; lines]; rows];
        for line in 0..lines {
            let values = &e.values[line * d..(line + 1) * d];
            let floor = d as f64 * f64::EPSILON * values[d - 1];
            for j in (0..d).filter(|&j| values[j] > floor && values[j] > 0.0) {
                let v: Vec<C64> = (0..d).map(|r| e.vectors.get(line, r, j)).collect();
                for (row, x) in times(cross.line(line), &v).into_iter().enumerate() {
                    out[row][line] += x.norm_sqr() / values[j];
                }
            }
        }
        Ok(out)
    }

    /// The rows of a gauges-by-drives stack the test was controlled by: `T_r` times
    /// the control rows, or the control rows themselves.
    fn controlled_rows(&self, of: &MatrixStack) -> Result<MatrixStack, ModelError> {
        let gauges = self.header().gauges();
        let t = self.header().response_transformation();
        let channels: Vec<u32> = match t {
            Some(t) => t.columns.clone(),
            None => self.header().controls().iter().map(|r| r.channel).collect(),
        };
        let (lines, _, d) = of.dims();
        let mut rows = MatrixStack::zeros(lines, channels.len(), d);
        for (to, channel) in channels.iter().enumerate() {
            let Some(from) = gauges.iter().position(|r| r.channel == *channel) else {
                continue;
            };
            for k in 0..lines * d {
                rows.set(k / d, to, k % d, of.get(k / d, from, k % d));
            }
        }
        match t {
            Some(t) => linalg::frf_transform(&self.matrix(&t.values)?, &rows, None).map_err(linear),
            None => Ok(rows),
        }
    }

    /// A gauges-by-drives response in the coordinates the test was controlled in:
    /// the controlled quantities (`T_r H_c`, or the control rows) by the virtual
    /// drives (`H T_d`, or the drives).
    pub fn controlled_response(&self, frf: &MatrixStack) -> Result<MatrixStack, ModelError> {
        let g = self.header().gauges().len();
        let drives: Vec<u32> = self.header().drives().iter().map(|r| r.channel).collect();
        let b = self.header().grid.band[1] - self.header().grid.band[0];
        if frf.dims() != (b, g, drives.len()) {
            return Err(ModelError::Unavailable(format!(
                "the response is {:?} and the model's are {b} lines of {g} gauges by {} drives",
                frf.dims(),
                drives.len()
            )));
        }
        let rows = self.controlled_rows(frf)?;
        let Some(t) = self.header().drive_transformation() else {
            return Ok(rows);
        };
        // The transformation's rows are named by channel and need not be in the
        // drives' order.
        let values = self.matrix(&t.values)?;
        let (lines, d, u) = values.dims();
        let mut ordered = MatrixStack::zeros(lines, d, u);
        for (to, channel) in drives.iter().enumerate() {
            let Some(from) = t.rows.iter().position(|c| c == channel) else {
                continue;
            };
            for k in 0..lines * u {
                ordered.set(k / u, to, k % u, values.get(k / u, from, k % u));
            }
        }
        let same = MatrixStack::identity(1, rows.rows());
        linalg::frf_transform(&same, &rows, Some(&ordered)).map_err(linear)
    }

    /// The autospectrum of each controlled quantity at a random level, a value per
    /// line. Under a response transformation it is the diagonal of
    /// `T_r G_cc T_r^H`, which needs every control in `storage.full_gauges`.
    pub fn controlled_autospectra(&self, level: usize) -> Result<Vec<Vec<f64>>, ModelError> {
        let not_stored = |channel: u32, what: &str| {
            ModelError::Unavailable(format!(
                "the {what} of control channel {channel} are not in the model"
            ))
        };
        let header = self.header();
        let Some(t) = header.response_transformation() else {
            let auto = self.autospectra(level)?;
            let gauges = header.gauges().into_iter().zip(auto);
            return gauges
                .filter(|(row, _)| row.role == crate::header::Role::Control)
                .map(|(row, auto)| auto.ok_or_else(|| not_stored(row.channel, "autospectra")))
                .collect();
        };
        let full = self.response_matrix(level)?;
        let place = |&c: &u32| {
            let found = header.storage.full_gauges.iter().position(|&x| x == c);
            found.ok_or_else(|| not_stored(c, "cross spectra"))
        };
        let at = t.columns.iter().map(place).collect::<Result<Vec<_>, _>>()?;
        let mut controls = HermitianStack::zeros(full.lines(), at.len());
        for line in 0..full.lines() {
            for r in 0..at.len() {
                for c in r..at.len() {
                    controls.set(line, r, c, full.get(line, at[r], at[c]));
                }
            }
        }
        let g = linalg::congruence(&self.matrix(&t.values)?, &controls).map_err(linear)?;
        let of = |i: usize| (0..g.lines()).map(|line| g.get(line, i, i).re).collect();
        Ok((0..g.n()).map(of).collect())
    }

    /// Multiple coherence of each controlled quantity with all the drives, a value
    /// per line.
    pub fn controlled_coherence(&self, level: usize) -> Result<Vec<Vec<f64>>, ModelError> {
        let auto = self.controlled_autospectra(level)?;
        let rows = self.controlled_rows(&self.cross_matrix(level)?)?;
        let explained = self.explained(level, &rows)?;
        Ok(explained
            .iter()
            .zip(&auto)
            .map(|(e, a)| ratios(e, a))
            .collect())
    }
}

/// A share held to 0 to 1, and 0 where there is nothing to share.
fn ratio(part: f64, whole: f64) -> f64 {
    if whole > 0.0 {
        (part / whole).clamp(0.0, 1.0)
    } else {
        0.0
    }
}

fn ratios(part: &[f64], whole: &[f64]) -> Vec<f64> {
    part.iter().zip(whole).map(|(&p, &w)| ratio(p, w)).collect()
}

/// `M v`, `M` row by row.
fn times(m: &[C64], v: &[C64]) -> Vec<C64> {
    m.chunks_exact(v.len())
        .map(|row| row.iter().zip(v).fold(ZERO, |sum, (a, b)| sum + a * b))
        .collect()
}

/// Add `a v^H` to a matrix kept row by row.
fn add_outer(m: &mut [C64], a: &[C64], v: &[C64]) {
    for (row, x) in m.chunks_exact_mut(v.len()).zip(a) {
        for (out, y) in row.iter_mut().zip(v) {
            *out += x * y.conj();
        }
    }
}
