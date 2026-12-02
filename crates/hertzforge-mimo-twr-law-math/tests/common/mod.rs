//! Shared test helpers: a seeded generator, a simulated modal structure with
//! transport delays, references and readings.
#![allow(dead_code)]

use hertzforge_mimo_twr_law_math::model::ModelGrid;
use hertzforge_mimo_twr_law_math::spectrum::{
    channels_irfft, channels_rfft, irfft, rfft, rms_about_mean,
};
use hertzforge_mimo_twr_law_math::{Model, C64};
use std::f64::consts::{PI, TAU};

pub mod parity;

pub const ZERO: C64 = C64::new(0.0, 0.0);

/// A small seeded generator (splitmix64).
pub struct Rng(u64);

impl Rng {
    pub fn new(seed: u64) -> Self {
        Rng(seed)
    }

    pub fn next_u64(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }

    /// Uniform in [0, 1).
    pub fn uniform(&mut self) -> f64 {
        (self.next_u64() >> 11) as f64 / (1u64 << 53) as f64
    }

    /// Standard normal (Box-Muller).
    pub fn normal(&mut self) -> f64 {
        let u1 = self.uniform().max(1e-300);
        let u2 = self.uniform();
        (-2.0 * u1.ln()).sqrt() * (TAU * u2).cos()
    }

    pub fn complex(&mut self) -> C64 {
        C64::new(self.normal(), self.normal())
    }
}

/// One mode: natural frequency, damping ratio, its shape at the controls and
/// at the drives.
#[derive(Clone, Debug)]
pub struct Mode {
    pub f_hz: f64,
    pub zeta: f64,
    pub out: Vec<f64>,
    pub inp: Vec<f64>,
}

/// A linear modal structure with a transport delay per path:
/// `H_ij(f) = (direct_ij + sum_r out_ir inp_jr w_r^2 / (w_r^2 - w^2 + 2 j zeta w_r w))
/// exp(-j w tau_ij)`.
#[derive(Clone, Debug)]
pub struct Structure {
    pub controls: usize,
    pub drives: usize,
    pub modes: Vec<Mode>,
    pub direct: Vec<f64>,
    pub delay_s: Vec<f64>,
}

impl Structure {
    /// A seeded structure: `modes` modes between `f_lo` and `f_hi`, damping
    /// 2 to 4 percent, a direct term, `delay_s` on every path.
    pub fn seeded(
        seed: u64,
        controls: usize,
        drives: usize,
        modes: usize,
        f_lo: f64,
        f_hi: f64,
        delay_s: f64,
    ) -> Self {
        let mut rng = Rng::new(seed);
        let modes = (0..modes)
            .map(|r| {
                let t = (r as f64 + 0.5 + 0.3 * (rng.uniform() - 0.5)) / modes as f64;
                Mode {
                    f_hz: f_lo * (f_hi / f_lo).powf(t),
                    zeta: 0.02 + 0.02 * rng.uniform(),
                    out: (0..controls).map(|_| rng.normal()).collect(),
                    inp: (0..drives).map(|_| rng.normal()).collect(),
                }
            })
            .collect();
        let mut direct = vec![0.0; controls * drives];
        for i in 0..controls {
            for j in 0..drives {
                direct[i * drives + j] = if i == j { 1.0 } else { 0.3 * rng.normal() };
            }
        }
        Structure {
            controls,
            drives,
            modes,
            direct,
            delay_s: vec![delay_s; controls * drives],
        }
    }

    /// The structure's matrix at `f_hz`.
    pub fn h_at(&self, f_hz: f64) -> Vec<C64> {
        let (n, m) = (self.controls, self.drives);
        let w = TAU * f_hz;
        let mut h = vec![ZERO; n * m];
        for i in 0..n {
            for j in 0..m {
                let mut v = C64::new(self.direct[i * m + j], 0.0);
                for md in &self.modes {
                    let wr = TAU * md.f_hz;
                    let den = C64::new(wr * wr - w * w, 2.0 * md.zeta * wr * w);
                    v += md.out[i] * md.inp[j] * wr * wr / den;
                }
                h[i * m + j] = v * C64::from_polar(1.0, -w * self.delay_s[i * m + j]);
            }
        }
        h
    }

    /// The model on a grid of `lines` lines at `df_hz`, every control trusted.
    pub fn model(&self, df_hz: f64, lines: usize) -> Model {
        let mut response = Vec::with_capacity(lines * self.controls * self.drives);
        for k in 0..lines {
            response.extend(self.h_at(k as f64 * df_hz));
        }
        Model {
            df_hz,
            lines,
            controls: self.controls,
            drives: self.drives,
            response,
            trusted: vec![true; lines * self.controls],
        }
    }

    /// The linear response to a drive record set (`drives x nr`): the drive
    /// is zero-padded to `2 nr` so the response is a linear convolution, and
    /// the first `nr` frames are kept.
    pub fn respond(&self, fs_hz: f64, drive: &[f64], nr: usize) -> Vec<f64> {
        let (n, m) = (self.controls, self.drives);
        let n2 = 2 * nr;
        let lines = n2 / 2 + 1;
        let mut padded = vec![0.0; m * n2];
        for j in 0..m {
            padded[j * n2..j * n2 + nr].copy_from_slice(&drive[j * nr..(j + 1) * nr]);
        }
        let d = channels_rfft(&padded, m, n2).unwrap();
        let mut y = vec![ZERO; n * lines];
        for k in 0..lines {
            let h = self.h_at(k as f64 * fs_hz / n2 as f64);
            for i in 0..n {
                let mut acc = ZERO;
                for j in 0..m {
                    acc += h[i * m + j] * d[j * lines + k];
                }
                y[i * lines + k] = acc;
            }
        }
        let full = channels_irfft(&y, n, n2).unwrap();
        let mut out = Vec::with_capacity(n * nr);
        for i in 0..n {
            out.extend_from_slice(&full[i * n2..i * n2 + nr]);
        }
        out
    }
}

/// The circular response `Y = H D` on the record's own lines, with `H` the
/// model's interpolation: a structure exactly equal to the law's model,
/// times `factor` on every line.
pub fn respond_as_model(
    model: &Model,
    fs_hz: f64,
    drive: &[f64],
    nr: usize,
    factor: C64,
) -> Vec<f64> {
    let grid = ModelGrid::new(model).unwrap();
    let (n, m) = (model.controls, model.drives);
    let lines = nr / 2 + 1;
    let d = channels_rfft(drive, m, nr).unwrap();
    let mut h = vec![ZERO; n * m];
    let mut y = vec![ZERO; n * lines];
    for k in 0..lines {
        grid.response_at(k as f64 * fs_hz / nr as f64, &mut h);
        for i in 0..n {
            let mut acc = ZERO;
            for j in 0..m {
                acc += h[i * m + j] * d[j * lines + k];
            }
            y[i * lines + k] = acc * factor;
        }
    }
    channels_irfft(&y, n, nr).unwrap()
}

/// A band-limited random reference, `channels x nr`: random spectrum on the
/// record lines in `band`, then faded in and out over `ramp` frames and zero
/// for `pad` frames at each end (the padded grid's rest).
pub fn reference(
    seed: u64,
    channels: usize,
    nr: usize,
    fs_hz: f64,
    band: (f64, f64),
    pad: usize,
    ramp: usize,
) -> Vec<f64> {
    let mut rng = Rng::new(seed);
    let lines = nr / 2 + 1;
    let mut out = Vec::with_capacity(channels * nr);
    for _ in 0..channels {
        let spec: Vec<C64> = (0..lines)
            .map(|k| {
                let f = k as f64 * fs_hz / nr as f64;
                if f >= band.0 && f <= band.1 {
                    rng.complex()
                } else {
                    ZERO
                }
            })
            .collect();
        let mut x = irfft(&spec, nr).unwrap();
        for (i, v) in x.iter_mut().enumerate() {
            let from_end = nr - 1 - i;
            let e = i.min(from_end);
            *v *= if e < pad {
                0.0
            } else if e < pad + ramp {
                let t = (e - pad) as f64 / ramp as f64;
                (0.5 * PI * t).sin().powi(2)
            } else {
                1.0
            };
        }
        let s = rms_about_mean(&x);
        out.extend(x.into_iter().map(|v| v / s));
    }
    out
}

/// A reference whose spectrum is exactly zero outside `band` (no fade).
pub fn reference_in_band(
    seed: u64,
    channels: usize,
    nr: usize,
    fs_hz: f64,
    band: (f64, f64),
) -> Vec<f64> {
    reference(seed, channels, nr, fs_hz, band, 0, 0)
}

/// Each control's rms error about the mean, percent of its reference's rms.
pub fn error_pct(reference: &[f64], response: &[f64], channels: usize) -> Vec<f64> {
    let nr = reference.len() / channels;
    (0..channels)
        .map(|c| {
            let r = &reference[c * nr..(c + 1) * nr];
            let y = &response[c * nr..(c + 1) * nr];
            let d: Vec<f64> = r.iter().zip(y).map(|(a, b)| a - b).collect();
            100.0 * rms_about_mean(&d) / rms_about_mean(r)
        })
        .collect()
}

/// rms over a whole flat buffer.
pub fn rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt()
}

/// rms of `a - b`.
pub fn rms_diff(a: &[f64], b: &[f64]) -> f64 {
    (a.iter().zip(b).map(|(x, y)| (x - y) * (x - y)).sum::<f64>() / a.len() as f64).sqrt()
}

/// Spectrum of one record (re-exported for tests).
pub fn spectrum(x: &[f64]) -> Vec<C64> {
    rfft(x).unwrap()
}
