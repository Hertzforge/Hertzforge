//! Spectra of records in this crate's convention, the negative-exponent
//! one-sided transform, and readings about the mean.
//!
//! `hertzforge_dsp::fft` is the positive-exponent transform; for a real record
//! it is the conjugate of this one, so [`rfft`] conjugates its output and
//! [`irfft`] conjugates its input. A test pins the sign with a delayed
//! record (`mimo_twr_sign_*`).

use crate::refusal::Refusal;
use crate::C64;
use hertzforge_dsp::fft;

/// Whether `n` is a usable record length: a power of two of at least 4.
pub fn valid_len(n: usize) -> bool {
    n >= 4 && n.is_power_of_two()
}

/// The one-sided spectrum of a real record whose length is a power of two:
/// `x.len() / 2 + 1` lines.
pub fn rfft(x: &[f64]) -> Result<Vec<C64>, Refusal> {
    let n = x.len();
    if !valid_len(n) {
        return Err(Refusal::RecordLength {
            what: "transform",
            len: n,
        });
    }
    let mut buf: Vec<(f64, f64)> = x.iter().map(|&v| (v, 0.0)).collect();
    fft::fft_in_place(&mut buf);
    buf.truncate(n / 2 + 1);
    Ok(buf.into_iter().map(|c| C64::new(c.0, -c.1)).collect())
}

/// The real record of `n` samples whose one-sided spectrum is `half`. The
/// imaginary parts of the zero and Nyquist lines are dropped.
pub fn irfft(half: &[C64], n: usize) -> Result<Vec<f64>, Refusal> {
    if !valid_len(n) || half.len() != n / 2 + 1 {
        return Err(Refusal::RecordLength {
            what: "inverse transform",
            len: n,
        });
    }
    let mut spec = vec![(0.0f64, 0.0f64); n];
    spec[0] = (half[0].re, 0.0);
    spec[n / 2] = (half[n / 2].re, 0.0);
    for k in 1..n / 2 {
        spec[k] = (half[k].re, -half[k].im);
        spec[n - k] = (half[k].re, half[k].im);
    }
    Ok(fft::ifft(&spec).into_iter().map(|c| c.0).collect())
}

/// The spectra of every channel of a flat record set, one after another:
/// channel `c`, line `k` at `out[c * (n / 2 + 1) + k]`.
pub fn channels_rfft(data: &[f64], channels: usize, n: usize) -> Result<Vec<C64>, Refusal> {
    let lines = n / 2 + 1;
    let mut out = Vec::with_capacity(channels * lines);
    for c in 0..channels {
        out.extend(rfft(&data[c * n..(c + 1) * n])?);
    }
    Ok(out)
}

/// The flat record set of every channel's spectrum.
pub fn channels_irfft(spec: &[C64], channels: usize, n: usize) -> Result<Vec<f64>, Refusal> {
    let lines = n / 2 + 1;
    let mut out = Vec::with_capacity(channels * n);
    for c in 0..channels {
        out.extend(irfft(&spec[c * lines..(c + 1) * lines], n)?);
    }
    Ok(out)
}

/// The rms of a record about its mean.
pub fn rms_about_mean(x: &[f64]) -> f64 {
    if x.is_empty() {
        return 0.0;
    }
    let n = x.len() as f64;
    let mean = x.iter().sum::<f64>() / n;
    (x.iter().map(|v| (v - mean) * (v - mean)).sum::<f64>() / n).sqrt()
}

/// The largest absolute sample.
pub fn peak(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| m.max(v.abs()))
}
