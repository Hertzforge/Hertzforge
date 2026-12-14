//! The reference as a run plays it: each assigned column conditioned as the
//! setup asks, placed between its quiet lead-in and lead-out and padded to a
//! power of two, at full level; and the velocity and displacement it asks
//! for.

use crate::engine::Conditioning;
use hertzforge_dsp::calculus::integrate;
use hertzforge_dsp::filter::{design_butterworth, filtfilt, FilterKind};

/// The high-pass's order.
pub const HIGHPASS_ORDER: usize = 4;

/// Fixing the ends fades the section's first and last this many seconds, so
/// the column itself starts and ends at rest.
pub const FIX_ENDS_FADE_S: f64 = 0.01;

/// Standard gravity, m/s^2: a reference in g is integrated in m/s and m.
pub const STANDARD_GRAVITY: f64 = 9.806_65;

/// The conditioned record.
#[derive(Debug, Clone, PartialEq)]
pub struct Conditioned {
    /// Frames in every record: a power of two.
    pub record_len: usize,
    /// The section's first frame and length.
    pub section_start: usize,
    pub section_len: usize,
    /// One record per column, in the order given, `columns * record_len`.
    pub samples: Vec<f64>,
}

/// Condition `columns` (each `frames` samples at `fs_hz`) by `c`.
pub fn condition(columns: &[&[f64]], fs_hz: f64, c: &Conditioning) -> Result<Conditioned, String> {
    let frames = columns.first().map(|x| x.len()).unwrap_or(0);
    if frames == 0 || columns.iter().any(|x| x.len() != frames) {
        return Err("the reference columns are empty or of different lengths".into());
    }
    for (name, s) in [("lead-in", c.lead_in_s), ("lead-out", c.lead_out_s)] {
        if !(s.is_finite() && s >= 0.0) {
            return Err(format!("the {name} is not 0 s or more"));
        }
    }
    let lead_in = (c.lead_in_s * fs_hz).round() as usize;
    let lead_out = (c.lead_out_s * fs_hz).round() as usize;
    let record_len = (lead_in + frames + lead_out).next_power_of_two().max(2);
    let hp = match c.highpass_hz {
        Some(fc) => Some(
            design_butterworth(FilterKind::Highpass, HIGHPASS_ORDER, fc, None, fs_hz)
                .map_err(|e| format!("the high-pass: {e}"))?,
        ),
        None => None,
    };
    let mut samples = vec![0.0; columns.len() * record_len];
    for (k, col) in columns.iter().enumerate() {
        let mut x = col.to_vec();
        if c.remove_mean {
            remove_mean(&mut x);
        }
        if let Some(sections) = &hp {
            x = filtfilt(sections, &x);
        }
        if c.fix_ends {
            fix_ends(&mut x, fs_hz);
        }
        samples[k * record_len + lead_in..k * record_len + lead_in + frames].copy_from_slice(&x);
    }
    Ok(Conditioned {
        record_len,
        section_start: lead_in,
        section_len: frames,
        samples,
    })
}

fn remove_mean(x: &mut [f64]) {
    let m = x.iter().sum::<f64>() / x.len().max(1) as f64;
    x.iter_mut().for_each(|v| *v -= m);
}

/// Fade both ends over [`FIX_ENDS_FADE_S`], then take off the least of a
/// Hann-shaped correction `a w + b w t` that leaves the integral and the
/// second integral at zero at the end: `sum x = 0` and `sum (N - 1 - n) x = 0`.
fn fix_ends(x: &mut [f64], fs_hz: f64) {
    let n = x.len();
    if n < 4 {
        x.iter_mut().for_each(|v| *v = 0.0);
        return;
    }
    let fade = ((FIX_ENDS_FADE_S * fs_hz) as usize).clamp(1, n / 4);
    for i in 0..fade {
        let g = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
        x[i] *= g;
        x[n - 1 - i] *= g;
    }
    let w: Vec<f64> = (0..n)
        .map(|i| 0.5 - 0.5 * (2.0 * std::f64::consts::PI * i as f64 / (n - 1) as f64).cos())
        .collect();
    let t: Vec<f64> = (0..n).map(|i| i as f64 / (n - 1) as f64).collect();
    let back = |i: usize| (n - 1 - i) as f64;
    // The two conditions on the corrected x: rows are sum(.) and sum(back .).
    let (mut a11, mut a12, mut a21, mut a22, mut b1, mut b2) = (0.0, 0.0, 0.0, 0.0, 0.0, 0.0);
    for i in 0..n {
        let (p, q) = (w[i], w[i] * t[i]);
        a11 += p;
        a12 += q;
        a21 += back(i) * p;
        a22 += back(i) * q;
        b1 += x[i];
        b2 += back(i) * x[i];
    }
    let det = a11 * a22 - a12 * a21;
    if det.abs() < f64::MIN_POSITIVE {
        return;
    }
    let a = (b1 * a22 - a12 * b2) / det;
    let b = (a11 * b2 - a21 * b1) / det;
    for i in 0..n {
        x[i] -= a * w[i] + b * w[i] * t[i];
    }
}

/// The peak velocity and the peak-to-peak displacement `x` asks for, in m/s
/// and m, integrated with the drift guard at `hp_hz`; `None` where `units`
/// are not an acceleration this knows (`g`, `m/s^2`).
pub fn kinematics(x: &[f64], units: &str, fs_hz: f64, hp_hz: f64) -> Option<(f64, f64)> {
    let scale = match units.trim() {
        "g" | "G" => STANDARD_GRAVITY,
        "m/s^2" | "m/s2" | "m/s²" => 1.0,
        _ => return None,
    };
    let a: Vec<f64> = x.iter().map(|v| v * scale).collect();
    let dt = 1.0 / fs_hz;
    let v = integrate(&a, dt, Some(hp_hz)).ok()?;
    let d = integrate(&v, dt, Some(hp_hz)).ok()?;
    let vpk = v.iter().fold(0.0f64, |m, s| m.max(s.abs()));
    let (lo, hi) = d
        .iter()
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(l, h), s| {
            (l.min(*s), h.max(*s))
        });
    Some((vpk, if hi >= lo { hi - lo } else { 0.0 }))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn mimo_twr_fixed_ends_leave_the_integral_and_its_integral_at_rest() {
        let fs = 1024.0;
        let x: Vec<f64> = (0..3000)
            .map(|i| 0.3 + (i as f64 * 0.05).sin() + 0.5 * (i as f64 * 0.013).cos())
            .collect();
        let c = Conditioning {
            remove_mean: true,
            highpass_hz: None,
            fix_ends: true,
            lead_in_s: 0.5,
            lead_out_s: 0.25,
        };
        let r = condition(&[&x], fs, &c).unwrap();
        assert_eq!(r.record_len, 4096);
        assert_eq!((r.section_start, r.section_len), (512, 3000));
        let s = &r.samples[r.section_start..r.section_start + r.section_len];
        let (mut v, mut d) = (0.0, 0.0);
        for a in s {
            v += a;
            d += v;
        }
        let scale = s.iter().map(|a| a.abs()).sum::<f64>();
        assert!(v.abs() < 1e-9 * scale, "velocity at the end {v}");
        assert!(
            d.abs() < 1e-9 * scale * 3000.0,
            "displacement at the end {d}"
        );
        assert!(s[0].abs() < 1e-12 && s[2999].abs() < 1e-3);
        assert!(r.samples[..512].iter().all(|v| *v == 0.0));
    }
}
