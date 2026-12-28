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
const NOT_FORMED: C64 = C64::new(f64::NAN, f64::NAN);

/// How much of a unit vector may be missing from what a level knows before the
/// level does not know the whole of it.
const WHOLE: f64 = 1e-6;

/// The frequency response of a level: measured in the directions the level drove,
/// carried from earlier levels in the rest, and the record of which is which.
#[derive(Clone, Debug)]
pub struct LevelResponse {
    /// The level this is the response of.
    pub level: usize,
    /// Per line, gauges by drives, each gauge's unit per volt. It is formed on
    /// complete lines only, and is `NaN` on the others.
    pub frf: MatrixStack,
    /// Per line, the drive directions, one to a column, strongest first.
    pub directions: MatrixStack,
    /// Per line and direction, the level the response comes from: this level where
    /// it was measured here, an earlier one where it is carried, and -1 where no
    /// level knows it.
    pub source: Vec<i32>,
    /// Per line, whether the level knows its response in every direction. A caller
    /// refuses a line that is not or shows it as not covered, and puts nothing in
    /// its place.
    pub complete: Vec<bool>,
}

/// A level's response in the coordinates the test was controlled in.
#[derive(Clone, Debug)]
pub struct ControlledResponse {
    /// Per line, the controlled quantities by the virtual drives, or by the drives
    /// when there is no drive transformation. `NaN` on a line that is not covered.
    pub frf: MatrixStack,
    /// Per line, whether the level knows its response to every one of them.
    pub covered: Vec<bool>,
}

/// A level read on a grid whose lines are a whole multiple of the model's apart.
#[derive(Clone, Debug)]
pub struct LevelOnGrid {
    pub df_hz: f64,
    /// The number of the first line on the new grid: line `k` here is at
    /// `(first_line + k) * df_hz`.
    pub first_line: usize,
    /// Per line, whether every model line it is made from is inside the band of
    /// validity and complete. Everything below is `NaN` on a line that is not.
    pub covered: Vec<bool>,
    /// Per line, gauges by drives.
    pub frf: MatrixStack,
    /// Per gauge, as [`ArticleModel::autospectra`].
    pub autospectra: Vec<Option<Vec<f64>>>,
    /// Per gauge, as [`ArticleModel::multiple_coherence`].
    pub coherence: Vec<Option<Vec<f64>>>,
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
pub(crate) struct Directions {
    pub(crate) vectors: MatrixStack,
    pub(crate) source: Vec<i32>,
    power: Vec<f64>,
}

/// What a level knows, line by line: `K = sum of v v^H` over its directions whose
/// source is not -1.
#[derive(Clone)]
pub(crate) struct Known(MatrixStack);

impl Known {
    /// Of a level with no stored directions: what its drive matrix drove.
    pub(crate) fn driven(drive: &HermitianStack, level: usize) -> Result<Self, ModelError> {
        let of = driven(drive, level)?;
        Self::new(drive.n(), of.vectors.data(), &of.source)
    }

    /// From a level's directions, `lines * d * d`, and their sources.
    pub(crate) fn new(d: usize, vectors: &[C64], source: &[i32]) -> Result<Self, ModelError> {
        let mut k = MatrixStack::zeros(source.len() / d, d, d);
        for (at, _) in source.iter().enumerate().filter(|(_, &s)| s >= 0) {
            let (line, j) = (at / d, at % d);
            let v: Vec<C64> = (0..d).map(|r| vectors[(line * d + r) * d + j]).collect();
            add_outer(k.line_mut(line), &v, &v);
        }
        Ok(Known(k))
    }

    /// Whether the whole of the unit vector `v` is known on a line.
    pub(crate) fn whole(&self, line: usize, v: &[C64]) -> bool {
        let known = times(self.0.line(line), v);
        let missing: f64 = known.iter().zip(v).map(|(a, b)| (a - b).norm_sqr()).sum();
        missing.sqrt() <= WHOLE
    }
}

/// A level's response over the directions it knows, and nothing for the rest.
struct Formed {
    of: Directions,
    sum: MatrixStack,
    known: Known,
    complete: Vec<bool>,
}

fn linear(e: linalg::LinalgError) -> ModelError {
    ModelError::Unavailable(e.to_string())
}

/// The directions of a level that stored none: its drive matrix's eigenvectors, each measured at
/// that level when its eigenvalue is above `D * 2^-52` times the line's largest, and unknown when
/// not.
fn driven(drive: &HermitianStack, level: usize) -> Result<Directions, ModelError> {
    let (lines, d) = (drive.lines(), drive.n());
    let e = linalg::eigh(drive).map_err(linear)?;
    let mut out = Directions {
        vectors: MatrixStack::zeros(lines, d, d),
        source: vec![-1; lines * d],
        power: vec![0.0; lines * d],
    };
    for line in 0..lines {
        // Ascending from the solver, largest first here.
        let values = &e.values[line * d..(line + 1) * d];
        let floor = (d as f64 * f64::EPSILON * values[d - 1]).max(0.0);
        for j in 0..d {
            let from = d - 1 - j;
            for r in 0..d {
                let x = e.vectors.get(line, r, from);
                out.vectors.set(line, r, j, x);
            }
            if values[from] > floor {
                out.source[line * d + j] = level as i32;
                out.power[line * d + j] = values[from];
            }
        }
    }
    Ok(out)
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
    pub(crate) fn directions(&self, level: usize) -> Result<Directions, ModelError> {
        let m = &self.random(level)?.matrices;
        let drive = self.drive_matrix(level)?;
        if let (Some(v), Some(s)) = (&m.directions, &m.direction_source) {
            let (lines, d) = (drive.lines(), drive.n());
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
        driven(&drive, level)
    }

    /// The response of a random level.
    ///
    /// In a direction the level measured this is the H1 estimate from its own
    /// matrices, `(A v) v^H / p`; in a direction it carries it is the response formed
    /// at the level the model names, `(H_s v) v^H`. A level that measured every
    /// direction gives plain H1. No other estimate is a level's response.
    pub fn response(&self, level: usize) -> Result<LevelResponse, ModelError> {
        let Formed {
            of,
            mut sum,
            complete,
            ..
        } = self.formed(level)?;
        blank(&mut sum, &complete);
        Ok(LevelResponse {
            level,
            frf: sum,
            directions: of.vectors,
            source: of.source,
            complete,
        })
    }

    /// Form a level, and first the levels it draws on.
    fn formed(&self, level: usize) -> Result<Formed, ModelError> {
        self.random(level)?;
        // Sources are always earlier, so one pass down finds the levels and one
        // pass up forms them.
        let mut directions: Vec<Option<Directions>> = Vec::new();
        directions.resize_with(level + 1, || None);
        let mut needed = vec![false; level + 1];
        needed[level] = true;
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
        let mut formed: Vec<Option<Formed>> = Vec::new();
        for (l, of) in directions.into_iter().enumerate() {
            let one = of.map(|of| self.form(l, of, &formed)).transpose()?;
            formed.push(one);
        }
        formed
            .pop()
            .flatten()
            .ok_or_else(|| ModelError::Unavailable(format!("level {level} was not formed")))
    }

    /// One level, from the earlier ones.
    fn form(
        &self,
        level: usize,
        mut of: Directions,
        earlier: &[Option<Formed>],
    ) -> Result<Formed, ModelError> {
        let cross = self.aligned_cross(level)?;
        let (lines, g, d) = cross.dims();
        let mut sum = MatrixStack::zeros(lines, g, d);
        for line in 0..lines {
            for j in 0..d {
                let k = line * d + j;
                let Ok(source) = usize::try_from(of.source[k]) else {
                    continue;
                };
                let v: Vec<C64> = (0..d).map(|r| of.vectors.get(line, r, j)).collect();
                let part = if source == level {
                    let p = of.power[k];
                    let all = times(cross.line(line), &v).into_iter();
                    all.map(|x| x / p).collect()
                } else {
                    // The rules have the source know the whole of it.
                    match earlier.get(source).and_then(Option::as_ref) {
                        Some(from) if from.known.whole(line, &v) => times(from.sum.line(line), &v),
                        _ => {
                            of.source[k] = -1;
                            continue;
                        }
                    }
                };
                add_outer(sum.line_mut(line), &part, &v);
            }
        }
        Ok(Formed {
            known: Known::new(d, of.vectors.data(), &of.source)?,
            complete: of
                .source
                .chunks_exact(d)
                .map(|s| s.iter().all(|&s| s >= 0))
                .collect(),
            of,
            sum,
        })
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
        let explained = explained(&self.cross_matrix(level)?, &self.drive_matrix(level)?)?;
        Ok(shares(&explained, &auto))
    }

    /// Pairwise ordinary coherence: of a gauge with each drive alone, a value per
    /// line and drive (`lines * drives`), from this level's own matrices:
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

    /// The drive transformation with its rows in the drives' order: they are named by
    /// channel and need not be.
    fn virtual_drives(&self) -> Result<Option<MatrixStack>, ModelError> {
        let Some(t) = self.header().drive_transformation() else {
            return Ok(None);
        };
        let values = self.matrix(&t.values)?;
        let (lines, d, u) = values.dims();
        let mut ordered = MatrixStack::zeros(lines, d, u);
        for (to, row) in self.header().drives().iter().enumerate() {
            let Some(from) = t.rows.iter().position(|&c| c == row.channel) else {
                continue;
            };
            for k in 0..lines * u {
                ordered.set(k / u, to, k % u, values.get(k / u, from, k % u));
            }
        }
        Ok(Some(ordered))
    }

    /// The response of a random level in the coordinates the test was controlled in:
    /// the controlled quantities (`T_r H_c`, or the control rows) by the virtual
    /// drives (`H T_d`, or the drives).
    ///
    /// Drives held together by a transformation were never driven apart, so a line
    /// that is not complete is still covered here when the level knows its response
    /// to every virtual drive.
    pub fn controlled_response(&self, level: usize) -> Result<ControlledResponse, ModelError> {
        let formed = self.formed(level)?;
        let mut frf = self.controlled_rows(&formed.sum)?;
        let mut covered = formed.complete;
        if let Some(t) = self.virtual_drives()? {
            let (lines, d, u) = t.dims();
            for (line, covered) in covered.iter_mut().enumerate() {
                *covered = (0..u).all(|c| {
                    let column = (0..d).map(|r| t.get(line.min(lines - 1), r, c));
                    let column: Vec<C64> = column.collect();
                    let size = column.iter().map(C64::norm_sqr).sum::<f64>().sqrt();
                    let unit: Vec<C64> = column.iter().map(|x| x / size).collect();
                    size == 0.0 || formed.known.whole(line, &unit)
                });
            }
            let same = MatrixStack::identity(1, frf.rows());
            frf = linalg::frf_transform(&same, &frf, Some(&t)).map_err(linear)?;
        }
        blank(&mut frf, &covered);
        Ok(ControlledResponse { frf, covered })
    }

    /// A random level on a grid of spacing `df_hz`: the model's own, or a whole
    /// multiple of it. Any other is refused, since the model does not say what lies
    /// between its lines.
    ///
    /// Each new line averages the model's lines within half a new spacing of it, or at an
    /// end of the model's band those that are there on both sides alike ([`reach`]). The
    /// response is averaged with the drive power for a weight, a carried direction
    /// counting with the floor's power; the coherence and autospectra come from the
    /// stored matrices averaged. This is close to what a shorter frame would measure
    /// and not equal to it.
    pub fn on_grid(&self, level: usize, df_hz: f64) -> Result<LevelOnGrid, ModelError> {
        let grid = &self.header().grid;
        let m = (df_hz / grid.df_hz).round();
        if !(m >= 1.0 && (df_hz - m * grid.df_hz).abs() <= 1e-9 * df_hz) {
            return Err(ModelError::Unavailable(format!(
                "a line spacing of {df_hz} Hz is not a whole multiple of the model's {} Hz, and \
                 the model does not say what lies between its lines",
                grid.df_hz
            )));
        }
        let [lo, hi] = grid.band;
        let (first, end) = (lo as f64 / m, (hi - 1) as f64 / m);
        let (first, end) = (first.ceil() as usize, end.floor() as usize + 1);
        if first >= end {
            return Err(ModelError::Unavailable(format!(
                "no line of a grid of {df_hz} Hz is in the model's band"
            )));
        }
        let m = m as usize;
        let formed = self.formed(level)?;
        let weight = self.weight(level, &formed.of)?;
        let (drive, cross) = (self.drive_matrix(level)?, self.aligned_cross(level)?);
        let auto = self.autospectra(level)?;
        let (_, g, d) = cross.dims();
        let count = end - first;

        // Sums over the model's lines: H W, W, A, G_dd and the autospectra.
        let mut covered = vec![true; count];
        let mut hw = MatrixStack::zeros(count, g, d);
        let mut w = HermitianStack::zeros(count, d);
        let mut a = MatrixStack::zeros(count, g, d);
        let mut dd = HermitianStack::zeros(count, d);
        let mut rr: Vec<_> = auto
            .iter()
            .map(|x| x.as_ref().map(|_| vec![0.0; count]))
            .collect();
        let valid = self.header().validity.band;
        for (new, covered) in covered.iter_mut().enumerate() {
            let center = (first + new) * m;
            let used = reach(center, m, valid).map(|r| center - r..=center + r);
            let Some(used) = used.filter(|u| u.clone().all(|k| formed.complete[k - lo])) else {
                *covered = false;
                continue;
            };
            let share = |k: usize| match m.is_multiple_of(2) && k.abs_diff(center) == m / 2 {
                true => 0.5,
                false => 1.0,
            };
            let total: f64 = used.clone().map(share).sum();
            for k in used {
                let (b, share) = (k - lo, share(k) / total);
                for i in 0..g {
                    let h = (0..d).map(|c| formed.sum.get(b, i, c)).collect::<Vec<_>>();
                    for c in 0..d {
                        let x: C64 = (0..d).map(|r| h[r] * weight.get(b, r, c)).sum();
                        hw.set(new, i, c, hw.get(new, i, c) + x * share);
                        a.set(new, i, c, a.get(new, i, c) + cross.get(b, i, c) * share);
                    }
                    if let (Some(to), Some(from)) = (&mut rr[i], &auto[i]) {
                        to[new] += from[b] * share;
                    }
                }
                for r in 0..d {
                    for c in r..d {
                        w.set(new, r, c, w.get(new, r, c) + weight.get(b, r, c) * share);
                        let x = drive.get(b, r, c) * share;
                        dd.set(new, r, c, dd.get(new, r, c) + x);
                    }
                }
            }
        }

        // The model's own grid is read as it is.
        let mut frf = if m == 1 {
            let mut same = MatrixStack::zeros(count, g, d);
            for new in 0..count {
                let from = formed.sum.line(first + new - lo);
                same.line_mut(new).copy_from_slice(from);
            }
            same
        } else {
            over(&hw, &w)?
        };
        blank(&mut frf, &covered);
        let mut coherence = shares(&explained(&a, &dd)?, &rr);
        for values in rr.iter_mut().chain(&mut coherence).flatten() {
            let lines = values.iter_mut().zip(&covered);
            lines.for_each(|(x, &covered)| *x = if covered { *x } else { f64::NAN });
        }
        Ok(LevelOnGrid {
            df_hz,
            first_line: first,
            covered,
            frf,
            autospectra: rr,
            coherence,
        })
    }

    /// What each line's response is weighted by in an average: the drive matrix with
    /// no direction below the floor's power.
    fn weight(&self, level: usize, of: &Directions) -> Result<HermitianStack, ModelError> {
        let drive = self.drive_matrix(level)?;
        let Some(floor) = self.random(level)?.direction_floor else {
            return Ok(drive);
        };
        let d = drive.n();
        let mut weight = MatrixStack::zeros(drive.lines(), d, d);
        for line in 0..drive.lines() {
            let power = &of.power[line * d..(line + 1) * d];
            let most = power.iter().copied().fold(0.0, f64::max);
            for (j, p) in power.iter().enumerate() {
                let v: Vec<C64> = (0..d).map(|r| of.vectors.get(line, r, j)).collect();
                let scaled: Vec<C64> = v.iter().map(|x| x * p.max(floor * most)).collect();
                add_outer(weight.line_mut(line), &scaled, &v);
            }
        }
        let mut out = HermitianStack::zeros(drive.lines(), d);
        for line in 0..drive.lines() {
            for (r, c) in (0..d * d).map(|k| (k / d, k % d)).filter(|(r, c)| r <= c) {
                out.set(line, r, c, weight.get(line, r, c));
            }
        }
        Ok(out)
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
        let explained = explained(&rows, &self.drive_matrix(level)?)?;
        Ok(explained
            .iter()
            .zip(&auto)
            .map(|(e, a)| ratios(e, a))
            .collect())
    }
}

/// How many of the model's lines on either side of `center` a line `m` times as wide takes: half of
/// `m`, or at an end of the `valid` lines as many as there are on both sides, so that the average
/// stays about `center`. `None` when `center` itself is not a valid line.
pub(crate) fn reach(center: usize, m: usize, valid: [usize; 2]) -> Option<usize> {
    let below = center.checked_sub(valid[0])?;
    let above = valid[1].checked_sub(center + 1)?;
    Some((m / 2).min(below).min(above))
}

/// `NaN` on every line that is not `keep`.
fn blank(m: &mut MatrixStack, keep: &[bool]) {
    for (line, _) in keep.iter().enumerate().filter(|(_, &keep)| !keep) {
        m.line_mut(line).fill(NOT_FORMED);
    }
}

/// An eigenvalue and its eigenvector.
type Kept = (f64, Vec<C64>);

/// Each line's eigenvalues and eigenvectors of a drive matrix that its
/// pseudo-inverse keeps: those above `D * 2^-52` times the largest.
fn kept(g: &HermitianStack) -> Result<Vec<Vec<Kept>>, ModelError> {
    let e = linalg::eigh(g).map_err(linear)?;
    let d = g.n();
    let of = |line: usize| {
        let values = &e.values[line * d..(line + 1) * d];
        let floor = (d as f64 * f64::EPSILON * values[d - 1]).max(0.0);
        let kept = (0..d).filter(|&j| values[j] > floor);
        kept.map(|j| {
            (
                values[j],
                (0..d).map(|r| e.vectors.get(line, r, j)).collect(),
            )
        })
        .collect()
    };
    Ok((0..g.lines()).map(of).collect())
}

/// `S G^+` per line.
fn over(s: &MatrixStack, g: &HermitianStack) -> Result<MatrixStack, ModelError> {
    let (lines, rows, d) = s.dims();
    let mut out = MatrixStack::zeros(lines, rows, d);
    for (line, kept) in kept(g)?.into_iter().enumerate() {
        for (value, v) in kept {
            let part: Vec<C64> = times(s.line(line), &v).iter().map(|x| x / value).collect();
            add_outer(out.line_mut(line), &part, &v);
        }
    }
    Ok(out)
}

/// `(G_rd G_dd^+ G_rd^H)_ii` per row of a cross spectrum and line: the part of the
/// autospectrum the drives explain.
fn explained(cross: &MatrixStack, drive: &HermitianStack) -> Result<Vec<Vec<f64>>, ModelError> {
    let (lines, rows, _) = cross.dims();
    let mut out = vec![vec![0.0; lines]; rows];
    for (line, kept) in kept(drive)?.into_iter().enumerate() {
        for (value, v) in kept {
            for (row, x) in times(cross.line(line), &v).into_iter().enumerate() {
                out[row][line] += x.norm_sqr() / value;
            }
        }
    }
    Ok(out)
}

/// The share explained per gauge, `None` where there is no autospectrum.
fn shares(explained: &[Vec<f64>], auto: &[Option<Vec<f64>>]) -> Vec<Option<Vec<f64>>> {
    let gauges = explained.iter().zip(auto);
    gauges
        .map(|(e, auto)| auto.as_ref().map(|auto| ratios(e, auto)))
        .collect()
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
