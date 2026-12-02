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

use hertzforge_mimo_twr::law_math::spectrum::{irfft, rfft};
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

/// One probed line: its record line, its angular step per frame and the
/// null vector there, unit length, drive 0's part real and positive.
struct Line {
    k: usize,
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
        if !self.add_by_spectrum(drive) {
            self.add_direct(drive);
        }
    }

    /// [`Self::add_direct`] on the drives' spectra, which it equals to
    /// round-off: each line's part along its null vector read from the
    /// spectrum and set to the probe's amplitude there. Many lines cost one
    /// transform each way. `false`, and the drive untouched, when the record
    /// cannot be transformed.
    fn add_by_spectrum(&self, drive: &mut [f64]) -> bool {
        let n = self.record_len;
        let Ok(mut spec) = drive.chunks(n).map(rfft).collect::<Result<Vec<_>, _>>() else {
            return false;
        };
        let t0 = (n / 2) as f64;
        for line in &self.lines {
            if line.k > n / 2 {
                continue;
            }
            // The record's middle as the phase reference.
            let rot = C64::from_polar(1.0, line.w * t0);
            let mut c = C64::new(0.0, 0.0);
            for (d, vd) in line.v.iter().enumerate() {
                c += vd.conj() * spec[d][line.k] * rot * (2.0 / n as f64);
            }
            let delta = C64::new(self.amp, 0.0) - c;
            for (d, vd) in line.v.iter().enumerate() {
                let k = delta * *vd * rot.conj();
                let x = &mut spec[d][line.k];
                if line.k == 0 || 2 * line.k == n {
                    *x += C64::new(n as f64 * k.re, 0.0);
                } else {
                    *x += k * (n as f64 / 2.0);
                }
            }
        }
        let mut out = Vec::with_capacity(drive.len());
        for s in &spec {
            match irfft(s, n) {
                Ok(x) => out.extend(x),
                Err(_) => return false,
            }
        }
        drive.copy_from_slice(&out);
        true
    }

    /// Each line's part along its null vector, read by a direct sum over the
    /// record and set to the probe's amplitude.
    fn add_direct(&self, drive: &mut [f64]) {
        let n = self.record_len;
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
                k: (f / df).round() as usize,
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

    #[test]
    fn mimo_twr_the_probe_by_spectrum_equals_the_probe_by_direct_sum() {
        let (n, nd) = (256usize, 3usize);
        let h = vec![vec![
            C64::new(1.0, 0.5),
            C64::new(0.2, -0.1),
            C64::new(0.0, 1.0),
        ]];
        let v = null_vector(&h, nd).unwrap();
        // DC, three lines in the record, and the last line.
        let lines: Vec<Line> = [0usize, 7, 8, 40, n / 2]
            .into_iter()
            .map(|k| Line {
                k,
                w: 2.0 * PI * k as f64 / n as f64,
                v: v.clone(),
            })
            .collect();
        let law = UnseenProbeLaw {
            inner: Box::new(Quiet),
            lines,
            drives: nd,
            record_len: n,
            amp: 0.3,
            growth: 1.0,
        };
        let base: Vec<f64> = (0..nd * n)
            .map(|i| ((i * 37 % 101) as f64 / 101.0 - 0.5) * 0.2)
            .collect();
        let mut by_spectrum = base.clone();
        assert!(law.add_by_spectrum(&mut by_spectrum));
        let mut direct = base.clone();
        law.add_direct(&mut direct);
        let worst = by_spectrum
            .iter()
            .zip(&direct)
            .fold(0.0f64, |m, (a, b)| m.max((a - b).abs()));
        assert!(worst < 1e-12, "{worst}");
        assert!(by_spectrum
            .iter()
            .zip(&base)
            .any(|(a, b)| (a - b).abs() > 1e-3));
    }

    /// A law that is never called: the probe's own tests need a body only.
    struct Quiet;
    impl MimoTwrLaw for Quiet {
        fn name(&self) -> &str {
            "quiet"
        }
        fn seed(&mut self, _: &PlayInputs<'_>, _: &mut PlayOutputs) -> Result<(), LawFault> {
            Ok(())
        }
        fn iterate(&mut self, _: &PlayInputs<'_>, _: &mut PlayOutputs) -> Result<(), LawFault> {
            Ok(())
        }
    }
}
