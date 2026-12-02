//! The check's probe of the unseen drive guard: any law, wrapped so that every
//! drive it gives carries drive the controls do not see by the model the law
//! is built with, growing from play to play, as a law that misuses the spare
//! drives of a setup with more drives than controls would.
//!
//! On each probed line (record lines `from_hz`, `from_hz + df`, ..., `df` the
//! record's line spacing) the drive's part along a null vector of the model
//! at the nearest grid line is set to the probe's amplitude, whatever the law
//! put there. Each null vector has drive 0's part real and positive, so the
//! lines add in phase on drive 0 at the middle of the record: one line is a
//! tone, many adjacent lines a narrow band with a high peak for its energy.
//! On a setup with as many controls as drives or more there is no null vector
//! and the probe adds nothing.
//!
//! The amplitude starts at `first_v` on the seed and is multiplied by `growth`
//! on every later call. A call split into segments is left as the law gave
//! it: the probe works on whole records only.

use hertzforge_mimo_twr::{
    LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrLaw, MimoTwrLawFactory, PlayInputs,
    PlayOutputs, Setup,
};
use hertzforge_sdm::C64;
use serde::{Deserialize, Serialize};
use std::f64::consts::PI;
use std::sync::Arc;

/// What the probe adds.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct UnseenProbe {
    /// The first probed line, Hz; on the record's line spacing.
    pub from_hz: f64,
    /// Adjacent record lines probed.
    pub lines: usize,
    /// The amplitude on the seed, V at full level, per line.
    pub first_v: f64,
    /// The amplitude's factor from one call to the next.
    pub growth: f64,
}

/// A law factory whose laws carry the probe.
pub struct UnseenProbeFactory {
    inner: Arc<dyn MimoTwrLawFactory>,
    probe: UnseenProbe,
}

impl UnseenProbeFactory {
    /// `inner`'s laws, each carrying `probe`.
    pub fn new(inner: Arc<dyn MimoTwrLawFactory>, probe: UnseenProbe) -> Self {
        Self { inner, probe }
    }
}

impl MimoTwrLawFactory for UnseenProbeFactory {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        Ok(Box::new(UnseenProbeLaw {
            inner: self.inner.build(setup)?,
            lines: probe_lines(setup, &self.probe),
            drives: setup.drives,
            record_len: setup.record_len,
            amp: self.probe.first_v,
            growth: self.probe.growth,
        }))
    }
    fn describe(&self) -> LawDescriptor {
        self.inner.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.inner.manifest()
    }
    fn kind(&self) -> LawKind {
        self.inner.kind()
    }
}

/// One probed line: its angular step per frame and the null vector there,
/// unit length, drive 0's part real and positive.
struct Line {
    w: f64,
    v: Vec<C64>,
}

struct UnseenProbeLaw {
    inner: Box<dyn MimoTwrLaw + Send>,
    lines: Vec<Line>,
    drives: usize,
    record_len: usize,
    amp: f64,
    growth: f64,
}

impl UnseenProbeLaw {
    fn add(&self, drive: &mut [f64]) {
        let nd = self.drives;
        let n = self.record_len;
        if nd == 0 || drive.len() != nd * n || self.lines.is_empty() {
            return;
        }
        let t0 = (n / 2) as f64;
        for line in &self.lines {
            // The drive's part along the null vector on this line, phase
            // referred to the record's middle.
            let mut c = C64::new(0.0, 0.0);
            for (d, vd) in line.v.iter().enumerate() {
                let x = &drive[d * n..(d + 1) * n];
                let mut s = C64::new(0.0, 0.0);
                for (t, xt) in x.iter().enumerate() {
                    let a = line.w * (t as f64 - t0);
                    s += C64::new(a.cos(), -a.sin()) * *xt;
                }
                c += vd.conj() * s * (2.0 / n as f64);
            }
            let delta = C64::new(self.amp, 0.0) - c;
            for (d, vd) in line.v.iter().enumerate() {
                let k = delta * *vd;
                for (t, xt) in drive[d * n..(d + 1) * n].iter_mut().enumerate() {
                    let a = line.w * (t as f64 - t0);
                    *xt += k.re * a.cos() - k.im * a.sin();
                }
            }
        }
    }
}

impl MimoTwrLaw for UnseenProbeLaw {
    fn name(&self) -> &str {
        self.inner.name()
    }
    fn seed(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.inner.seed(inputs, out)?;
        self.add(&mut out.drive);
        Ok(())
    }
    fn iterate(&mut self, inputs: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.inner.iterate(inputs, out)?;
        self.amp *= self.growth;
        self.add(&mut out.drive);
        Ok(())
    }
}

/// The probed lines of `setup`: each on the record's spacing, with the null
/// vector of the model at its nearest grid line; a line with none (as many
/// controls as drives or more, or drive 0 wholly seen) is left out.
fn probe_lines(setup: &Setup, p: &UnseenProbe) -> Vec<Line> {
    let n = setup.record_len.max(1);
    let df = setup.fs_hz / n as f64;
    let m = &setup.model;
    let (grid_lines, nc, nd) = m.response.dims();
    (0..p.lines)
        .filter_map(|j| {
            let f = (p.from_hz / df).round() * df + j as f64 * df;
            let g = (f / m.grid_df_hz).round() as usize;
            if g >= grid_lines {
                return None;
            }
            let rows: Vec<Vec<C64>> = (0..nc)
                .map(|c| (0..nd).map(|d| m.response.get(g, c, d)).collect())
                .collect();
            null_vector(&rows, nd).map(|v| Line {
                w: 2.0 * PI * f / setup.fs_hz,
                v,
            })
        })
        .collect()
}

/// A unit vector `v` with `H v = 0` for the rows `h` of `H`, drive 0's part
/// real and positive: drive 0's axis less its part in the space the rows
/// span (Gram-Schmidt on the rows' conjugates). `None` when nothing is left.
fn null_vector(h: &[Vec<C64>], nd: usize) -> Option<Vec<C64>> {
    let dot = |a: &[C64], b: &[C64]| -> C64 { a.iter().zip(b).map(|(x, y)| x.conj() * y).sum() };
    let mut basis: Vec<Vec<C64>> = Vec::new();
    for row in h {
        let mut u: Vec<C64> = row.iter().map(|x| x.conj()).collect();
        for b in &basis {
            let k = dot(b, &u);
            for (ui, bi) in u.iter_mut().zip(b) {
                *ui -= k * bi;
            }
        }
        let norm = dot(&u, &u).re.sqrt();
        if norm > 1e-12 {
            basis.push(u.into_iter().map(|x| x / norm).collect());
        }
    }
    let mut v = vec![C64::new(0.0, 0.0); nd];
    v[0] = C64::new(1.0, 0.0);
    for b in &basis {
        let k = dot(b, &v);
        for (vi, bi) in v.iter_mut().zip(b) {
            *vi -= k * bi;
        }
    }
    let norm = dot(&v, &v).re.sqrt();
    (norm > 1e-6).then(|| v.into_iter().map(|x| x / norm).collect())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_the_probe_s_null_vector_is_unseen_and_drive_0_real() {
        let h = vec![
            vec![
                C64::new(1.0, 0.5),
                C64::new(0.2, -0.1),
                C64::new(0.0, 1.0),
                C64::new(0.3, 0.0),
            ],
            vec![
                C64::new(-0.4, 0.2),
                C64::new(1.0, 0.0),
                C64::new(0.5, 0.5),
                C64::new(0.0, -0.7),
            ],
        ];
        let v = null_vector(&h, 4).unwrap();
        for row in &h {
            let s: C64 = row.iter().zip(&v).map(|(a, b)| a * b).sum();
            assert!(s.norm() < 1e-12, "{s}");
        }
        assert!(v[0].im.abs() < 1e-12 && v[0].re > 0.0);
        let norm: f64 = v.iter().map(|x| x.norm_sqr()).sum();
        assert!((norm - 1.0).abs() < 1e-12);
        // As many rows as drives, full rank: nothing is unseen.
        let square: Vec<Vec<C64>> = (0..2)
            .map(|i| {
                (0..2)
                    .map(|j| C64::new(if i == j { 1.0 } else { 0.3 }, 0.0))
                    .collect()
            })
            .collect();
        assert!(null_vector(&square, 2).is_none());
    }
}
