//! The H1 estimate of one whole record, averaged over a width of frequency.

use hertzforge_dsp::frf::{h1_over_width, h_estimate_h1_with_coherence};

const FS: f64 = 1024.0;
const N: usize = 1 << 15;
const NFFT: usize = 4096;

fn noise(seed: u64, n: usize) -> Vec<f64> {
    let mut s = seed | 1;
    (0..n)
        .map(|_| {
            s ^= s << 13;
            s ^= s >> 7;
            s ^= s << 17;
            (s >> 11) as f64 / (1u64 << 53) as f64 - 0.5
        })
        .collect()
}

/// Noise from rest to rest with half a second of silence after it.
fn drive() -> Vec<f64> {
    let mut x = noise(0x51E5, N - 512);
    let n = x.len();
    for k in 0..256 {
        let w = k as f64 / 256.0;
        x[k] *= w;
        x[n - 1 - k] *= w;
    }
    x.resize(N, 0.0);
    x
}

/// A two-pole resonance's coefficients at `f_n`, Q `q`: peak gain `q`.
fn resonance(f_n: f64, q: f64) -> [f64; 3] {
    let w = std::f64::consts::TAU * f_n / FS;
    let al = w / (2.0 * q);
    let a0 = 1.0 + al;
    [q * al / a0, -2.0 * w.cos() / a0, (1.0 - al) / a0]
}

fn through(c: [f64; 3], x: &[f64]) -> Vec<f64> {
    let (mut z1, mut z2) = (0.0, 0.0);
    x.iter()
        .map(|&x| {
            let y = c[0] * x + z1;
            z1 = z2 - c[1] * y;
            z2 = -c[0] * x - c[2] * y;
            y
        })
        .collect()
}

/// `H(f)` of [`through`], real and imaginary.
fn exact(c: [f64; 3], f: f64) -> (f64, f64) {
    let w = std::f64::consts::TAU * f / FS;
    let (c1, s1, c2, s2) = (w.cos(), -w.sin(), (2.0 * w).cos(), -(2.0 * w).sin());
    let (nr, ni) = (c[0] * (1.0 - c2), -c[0] * s2);
    let (dr, di) = (1.0 + c[1] * c1 + c[2] * c2, c[1] * s1 + c[2] * s2);
    let m = dr * dr + di * di;
    ((nr * dr + ni * di) / m, (ni * dr - nr * di) / m)
}

/// The gain and phase of a plant come back, in the phase convention of the block estimator.
#[test]
fn it_reads_a_plants_gain_and_phase_as_the_block_estimator_does() {
    let c = resonance(100.0, 5.0);
    let x = drive();
    let y = through(c, &x);
    let est = h1_over_width(&x, &y, FS, NFFT, |_| 0.5);
    let (blocks, _) = h_estimate_h1_with_coherence(&x, &y, FS, NFFT);
    assert_eq!(est.h.len(), blocks.len());
    let coherence = est.coherence();
    for f in [60.0, 90.0, 100.0, 110.0, 200.0] {
        let k = (f / est.df_hz).round() as usize;
        let want = exact(c, k as f64 * est.df_hz);
        let size = want.0.hypot(want.1);
        let off = |h: (f64, f64)| (h.0 - want.0).hypot(h.1 - want.1) / size;
        assert!(off(est.h[k]) < 0.02, "{f} Hz: {:?} for {want:?}", est.h[k]);
        assert!(off(blocks[k]) < 0.05, "{f} Hz: {:?}", blocks[k]);
        assert!(coherence[k] > 0.99, "{f} Hz: {}", coherence[k]);
    }
}

/// Averaged over a third of a resonance's bandwidth its peak reads 0.3 dB low; over all of it,
/// 2.1 dB.
#[test]
fn the_peak_of_a_resonance_reads_low_by_the_width_it_is_averaged_over() {
    let c = resonance(200.0, 20.0);
    let x = drive();
    let y = through(c, &x);
    let k = (200.0 / (FS / NFFT as f64)).round() as usize;
    for (share, want_db) in [(1.0 / 3.0, -0.31), (1.0, -2.1)] {
        let h = h1_over_width(&x, &y, FS, NFFT, |f| share * f / 20.0).h[k];
        let db = 20.0 * (h.0.hypot(h.1) / 20.0).log10();
        assert!((db - want_db).abs() < 0.25, "{share}: {db:+.2} dB");
    }
}

/// Unrelated records read 0 at nearly every line, over few averages and over many.
#[test]
fn unrelated_noise_reads_no_coherence() {
    let (x, y) = (noise(3, N), noise(5, N));
    for averages in [4.0, 6.0, 64.0] {
        let est = h1_over_width(&x, &y, FS, NFFT, |_| averages * FS / N as f64);
        let c = est.coherence();
        let through = c[1..].iter().filter(|c| **c >= 0.5).count() as f64 / (c.len() - 1) as f64;
        assert!(through < 0.02, "{averages} averages: {through}");
        let mean = (1..c.len())
            .map(|k| est.coherence_less_chance(k))
            .sum::<f64>()
            / (c.len() - 1) as f64;
        assert!(mean.abs() < 0.05, "{averages} averages: {mean}");
    }
}

/// The response's energy density adds up to the record's energy.
#[test]
fn the_responses_energy_is_the_records() {
    let x = drive();
    let y: Vec<f64> = x.iter().map(|v| 3.0 * v).collect();
    let est = h1_over_width(&x, &y, FS, NFFT, |_| 0.25);
    let sum: f64 = est.response_esd.iter().sum::<f64>() * est.df_hz;
    let mean = y.iter().sum::<f64>() / N as f64;
    let want: f64 = y.iter().map(|v| (v - mean).powi(2)).sum::<f64>() / FS;
    assert!((sum / want - 1.0).abs() < 0.02, "{sum} for {want}");
}

/// A dead input, or a record of nothing, is no gain and no coherence, and not a number made up.
#[test]
fn a_dead_record_reads_nothing() {
    let x = drive();
    for (d, r) in [
        (x.clone(), vec![0.0; N]),
        (vec![0.0; N], x),
        (vec![], vec![]),
    ] {
        let est = h1_over_width(&d, &r, FS, NFFT, |_| 1.0);
        assert!(est.h.iter().all(|h| *h == (0.0, 0.0)));
        assert!(est.coherence().iter().all(|c| *c == 0.0));
    }
}
