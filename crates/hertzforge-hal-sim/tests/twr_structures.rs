//! The waveform replication structures: names, sizes and stated figures; the
//! small-signal response a tone reads against the closed form; the full level played by
//! the small-signal inverse; the movement of each softening resonance at its reference
//! amplitude; how far the small-signal drive misses at full level on the softening ones;
//! the cross coupling of the 4 x 4 plate; the near-singular band; the article's limit
//! response; the delayed cross path; determinism and the noise; a long record at the
//! largest size.
//!
//! # The phase convention
//!
//! As in the sine structures' tests: a record `x[n]` at `f` Hz over a whole number of
//! cycles gives `X = (2 / N) sum_n x[n] exp(-j 2 pi f n / fs)`, so `x[n] = Re(X exp(j 2 pi
//! f n / fs))`, and a drive `D` makes responses `C = H D` with `H` from
//! `PlantModel::analytic_frf_at`.

mod common;

use common::{arg, cdiv, mag};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable};
use hertzforge_dsp::fft::{self, Cplx};
use hertzforge_hal::{AcquisitionConfig, Backend};
use hertzforge_hal_sim::plants::{
    Conditioning, TwrStructure, TWR_BAND_HZ, TWR_ENVELOPE_SIGMAS, TWR_NEAR_SINGULAR_BAND_HZ,
    TWR_NOISE_FRACTION, TWR_RATE_HZ,
};
use hertzforge_hal_sim::{JointedPlant, MatrixStack, SimBackend, SimConfig, C64};
use hertzforge_sdm::linalg;
use std::f64::consts::TAU;
use std::time::Instant;

const FS: f64 = TWR_RATE_HZ;

/// One second at the rate: every whole-hertz tone fits it in whole cycles.
const N: usize = 8192;

/// The table a structure runs on: its controls, then its limit responses as monitors,
/// then its drives.
fn table(s: TwrStructure) -> ChannelTable {
    let (n_out, n_d) = s.dims();
    let mut t = ChannelTable::new();
    for k in 0..n_out + n_d {
        let mut c = Channel::new(k as u32 + 1);
        c.role = if k < s.n_controls() {
            ChannelRole::Control
        } else if k < n_out {
            ChannelRole::Monitor
        } else {
            ChannelRole::Drive
        };
        c.range_max = 1e9;
        t.channels.push(c);
    }
    t
}

fn running(s: TwrStructure, noise: f64, seed: u64) -> SimBackend {
    let mut b = SimConfig::new()
        .sample_rate_hz(FS)
        .plant(s.build().model)
        .noise_level(noise)
        .seed(seed)
        .shared_clock(true)
        .build();
    b.open().unwrap();
    b.configure(&table(s), &AcquisitionConfig::new(FS, 256))
        .unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b
}

/// The complex amplitude of `x` at `f_hz` over its whole length.
fn demodulate(x: &[f64], f_hz: f64, first_sample: usize) -> C64 {
    let n = x.len() as f64;
    x.iter()
        .enumerate()
        .fold(C64::new(0.0, 0.0), |acc, (k, &v)| {
            let ph = TAU * f_hz * (first_sample + k) as f64 / FS;
            acc + C64::new(ph.cos(), -ph.sin()) * v
        })
        * (2.0 / n)
}

/// The complex amplitude of `x` at `f_hz` by a least-squares fit of a cosine and a sine.
fn fit(x: &[f64], f_hz: f64, first_sample: usize) -> C64 {
    let (mut cc, mut ss, mut cs, mut yc, mut ys) = (0.0, 0.0, 0.0, 0.0, 0.0);
    for (k, &v) in x.iter().enumerate() {
        let (s, c) = (TAU * f_hz * (first_sample + k) as f64 / FS).sin_cos();
        cc += c * c;
        ss += s * s;
        cs += c * s;
        yc += v * c;
        ys += v * s;
    }
    let det = cc * ss - cs * cs;
    let a = (yc * ss - ys * cs) / det;
    let b = (ys * cc - yc * cs) / det;
    C64::new(a, -b)
}

/// Log-spaced frequencies over the band.
fn band_grid(n: usize) -> Vec<f64> {
    let (lo, hi) = TWR_BAND_HZ;
    (0..n)
        .map(|k| lo * (hi / lo).powf(k as f64 / (n - 1) as f64))
        .collect()
}

/// The first `nc` rows of a stack.
fn rows(h: &MatrixStack, nc: usize) -> MatrixStack {
    let (lines, _, n_d) = h.dims();
    let mut out = MatrixStack::zeros(lines, nc, n_d);
    for k in 0..lines {
        for i in 0..nc {
            for j in 0..n_d {
                out.set(k, i, j, h.get(k, i, j));
            }
        }
    }
    out
}

/// The small-signal controlled response on `f`.
fn controlled_frf(p: &JointedPlant, nc: usize, f: &[f64]) -> MatrixStack {
    rows(&p.frf_at_envelope(f, FS, &vec![0.0; p.modes.len()]), nc)
}

/// Per line, the largest over paired controls `i` (control `i` with drive `i`) of
/// `max_{j != i} |H_ij| / |H_ii|`.
fn coupling(h: &MatrixStack) -> Vec<f64> {
    let (lines, nc, nd) = h.dims();
    (0..lines)
        .map(|k| {
            (0..nc.min(nd))
                .map(|i| {
                    let d = h.get(k, i, i).norm();
                    (0..nd)
                        .filter(|&j| j != i)
                        .map(|j| h.get(k, i, j).norm() / d)
                        .fold(0.0, f64::max)
                })
                .fold(0.0, f64::max)
        })
        .collect()
}

/// The spectral radius, by power iteration, of the error's map from one play to the
/// next under a law that corrects drive `j` from control `j` alone through that pair's
/// own path, at gain `g`: `I - g B diag(B)^-1`, `B` the square block of paired rows.
fn paired_radius(h: &MatrixStack, k: usize, g: f64) -> f64 {
    let (_, nc, nd) = h.dims();
    let n = nc.min(nd);
    let m: Vec<C64> = (0..n * n)
        .map(|e| {
            let (i, j) = (e / n, e % n);
            let id = if i == j { 1.0 } else { 0.0 };
            C64::new(id, 0.0) - h.get(k, i, j) / h.get(k, j, j) * g
        })
        .collect();
    let mut v: Vec<C64> = (0..n)
        .map(|i| C64::new(1.0 + 0.1 * i as f64, 0.3 - 0.2 * i as f64))
        .collect();
    let (warm, count) = (300, 300);
    let mut log_growth = 0.0;
    for it in 0..warm + count {
        let w: Vec<C64> = (0..n)
            .map(|i| (0..n).fold(C64::new(0.0, 0.0), |a, j| a + m[i * n + j] * v[j]))
            .collect();
        let norm = w.iter().map(|c| c.norm_sqr()).sum::<f64>().sqrt();
        if it >= warm {
            log_growth += norm.ln();
        }
        v = w.into_iter().map(|c| c / norm).collect();
    }
    (log_growth / count as f64).exp()
}

fn median(mut v: Vec<f64>) -> f64 {
    v.sort_by(f64::total_cmp);
    v[v.len() / 2]
}

/// Names, sizes, the stated rate, band, noise and seeds, the descriptions, and every
/// structure validating at its rate with a positive full level.
#[test]
fn mimo_twr_structures_by_name() {
    let names: Vec<&str> = TwrStructure::ALL.iter().map(|s| s.name()).collect();
    assert_eq!(
        names,
        [
            "twr-linear-4x4",
            "twr-softening-4x4-mild",
            "twr-softening-4x4-moderate",
            "twr-tall-6x3",
            "twr-wide-3x6",
            "twr-base-article-5x4",
            "twr-near-singular-4x4",
            "twr-linear-24x12",
        ]
    );
    let dims: Vec<(usize, usize, usize)> = TwrStructure::ALL
        .iter()
        .map(|s| (s.dims().0, s.dims().1, s.n_controls()))
        .collect();
    assert_eq!(
        dims,
        [
            (4, 4, 4),
            (4, 4, 4),
            (4, 4, 4),
            (6, 3, 6),
            (3, 6, 3),
            (5, 4, 4),
            (4, 4, 4),
            (24, 12, 24)
        ]
    );
    let mut seeds = Vec::new();
    for s in TwrStructure::ALL {
        assert_eq!(TwrStructure::from_name(s.name()), Some(s));
        assert_eq!(s.rate_hz(), 8192.0);
        assert_eq!(s.band_hz(), (10.0, 2000.0));
        assert!(!s.description().is_empty());
        assert!(s.full_level_g_rms() > 0.0);
        assert_eq!(s.noise_level(), TWR_NOISE_FRACTION * s.full_level_g_rms());
        seeds.push(s.noise_seed());
        let b = s.build();
        assert_eq!(b.name, s.name());
        let p = s.structure();
        p.validate(FS)
            .unwrap_or_else(|e| panic!("{}: {e}", s.name()));
        assert_eq!((p.n_inputs, p.n_drives), s.dims());
        assert_eq!(s.level_design().is_some(), p.is_level_dependent());
    }
    seeds.sort();
    seeds.dedup();
    assert_eq!(seeds.len(), TwrStructure::ALL.len(), "one noise seed each");
    assert_eq!(TwrStructure::from_name("twr-plate"), None);
    assert_eq!(TwrStructure::BaseArticle5x4.limit_outputs(), 4..5);
    assert!(TwrStructure::Linear4x4.limit_outputs().is_empty());
}

/// Every structure has a path from a drive to another drive's control whose delay is
/// not a whole number of samples, and the delays stated are the ones the response has:
/// the delayed path adds its gain through its delay to the closed form and nothing to
/// any other path.
#[test]
fn mimo_twr_every_structure_has_a_fractional_delay_on_a_cross_path() {
    for s in TwrStructure::ALL {
        let (n_out, n_d) = s.dims();
        let fractional = (0..n_out).any(|i| {
            (0..n_d).filter(|&j| j != i).any(|j| {
                let (m, d) = s.path_delay_s(i, j);
                let frac = |t: f64| ((t * FS) - (t * FS).round()).abs() > 0.05;
                frac(m) || d.is_some_and(frac)
            })
        });
        assert!(fractional, "{}", s.name());
    }
    // The 4 x 4 plate's delayed path: drive 2 reaches control 1 8 ms late beside the
    // modes' path, 2 + 0 + 65.536 samples in all.
    let s = TwrStructure::Linear4x4;
    let (modal, delayed) = s.path_delay_s(0, 1);
    assert!((modal * FS - 2.0).abs() < 1e-9);
    assert!((delayed.unwrap() * FS - 67.536).abs() < 1e-9);
    // Without the delayed path the response from drive 2 at control 1 changes by exactly
    // its gain through the delay: the closed form carries it.
    let p = s.linear_structure();
    let mut q = p.clone();
    q.delayed_paths.clear();
    let f = [100.0, 731.0, 1000.0];
    let (hp, hq) = (
        p.frf_at_envelope(&f, FS, &vec![0.0; p.modes.len()]),
        q.frf_at_envelope(&f, FS, &vec![0.0; q.modes.len()]),
    );
    let g = p.delayed_paths[0].gain;
    for (k, &fk) in f.iter().enumerate() {
        let d = hp.get(k, 0, 1) - hq.get(k, 0, 1);
        let ph = -TAU * fk * delayed.unwrap();
        let want = C64::new(ph.cos(), ph.sin()) * g;
        // The four-tap interpolator is exact at whole samples; at 0.536 of a sample it
        // is within a percent of the gain to 1 kHz (it droops toward the top of the
        // band, and the closed form carries the droop exactly).
        assert!(
            (d - want).norm() < 1e-2 * g,
            "at {fk} Hz the path adds {d}, its gain through its delay is {want}"
        );
        for (i, j) in [(0, 0), (1, 1), (2, 1), (0, 2)] {
            assert_eq!(hp.get(k, i, j), hq.get(k, i, j), "path {i} {j}");
        }
    }
}

/// A tone at ten nanovolts on each drive, played through the backend sample by sample,
/// reads the closed-form small-signal response on every output within 1e-4 in magnitude
/// and 1e-4 rad in phase.
#[test]
fn mimo_twr_low_level_tone_reads_the_small_signal_response() {
    const TONES: [f64; 12] = [
        10.0, 24.0, 58.0, 102.0, 176.0, 290.0, 420.0, 450.0, 700.0, 1100.0, 1600.0, 2000.0,
    ];
    // Seven seconds settle the 24 Hz mode (time constant 0.66 s) to well under 1e-4.
    let settle = 7 * N;
    let mut worst = (0.0f64, 0.0f64);
    for (si, s) in TwrStructure::ALL.into_iter().enumerate() {
        let (n_out, n_d) = s.dims();
        let model = s.build().model;
        // The largest structure on two drives, the rest on all.
        let drives: Vec<usize> = if n_d > 6 {
            vec![0, 7]
        } else {
            (0..n_d).collect()
        };
        for j in drives {
            for t in 0..2 {
                let f = TONES[(si + 3 * j + 5 * t) % TONES.len()];
                let truth = model.analytic_frf_at(&[f], FS);
                let amp = 1e-8;
                let mut frame = vec![0.0f32; n_d];
                let mut buf = vec![0.0f32; n_out];
                let mut drive = Vec::with_capacity(N);
                let mut resp = vec![Vec::with_capacity(N); n_out];
                let mut b = running(s, 0.0, 1);
                for k in 0..settle + N {
                    frame[j] = (amp * (TAU * f * k as f64 / FS).cos()) as f32;
                    b.write_drive(&frame).unwrap();
                    b.read_input(&mut buf).unwrap();
                    if k >= settle {
                        drive.push(frame[j] as f64);
                        for (r, &y) in resp.iter_mut().zip(&buf) {
                            r.push(y as f64);
                        }
                    }
                }
                let d = demodulate(&drive, f, settle);
                for (i, r) in resp.iter().enumerate() {
                    let h = cdiv(demodulate(r, f, settle), d);
                    let e = cdiv(h, truth.get(0, i, j));
                    let (em, ep) = ((mag(e) - 1.0).abs(), arg(e).abs());
                    worst = (worst.0.max(em), worst.1.max(ep));
                    assert!(
                        em < 1e-4 && ep < 1e-4,
                        "{} drive {j} response {i} at {f} Hz: read {h}, exact {}",
                        s.name(),
                        truth.get(0, i, j)
                    );
                }
            }
        }
    }
    println!(
        "largest magnitude error {:.2e}, phase error {:.2e} rad",
        worst.0, worst.1
    );
}

/// The workspace FFT's exponent sign: +1 when `fft` is `sum x exp(+j ...)`.
fn fft_sign() -> f64 {
    let x = fft::fft(&[(0.0, 0.0), (1.0, 0.0), (0.0, 0.0), (0.0, 0.0)]);
    if x[1].1 > 0.0 {
        1.0
    } else {
        -1.0
    }
}

/// The spectrum `sum x exp(-j ...)` of a real record.
fn spectrum(x: &[f64]) -> Vec<C64> {
    let conj = fft_sign() > 0.0;
    fft::fft(&x.iter().map(|&v| (v, 0.0)).collect::<Vec<Cplx>>())
        .into_iter()
        .map(|(re, im)| C64::new(re, if conj { -im } else { im }))
        .collect()
}

/// The real record whose spectrum (`exp(-j ...)`, lines `0..=n/2`) is `spec`.
fn record(spec: &[C64], n: usize) -> Vec<f64> {
    let mut full: Vec<C64> = vec![C64::new(0.0, 0.0); n];
    for (k, &v) in spec.iter().enumerate() {
        full[k] = v;
        if k > 0 && k < n / 2 {
            full[n - k] = v.conj();
        }
    }
    // x = (1/n) sum X exp(+j ...): the FFT of the conjugate, conjugated, over n, with
    // the workspace sign taken into account.
    let conj = fft_sign() < 0.0;
    let input: Vec<Cplx> = full
        .iter()
        .map(|c| (c.re, if conj { -c.im } else { c.im }))
        .collect();
    fft::fft(&input)
        .into_iter()
        .map(|(re, _)| re / n as f64)
        .collect()
}

/// What a full-level play of the small-signal inverse drive gives: per control the rms
/// error against the reference over its rms, percent; per drive its rms; per mode the
/// share of the play's samples whose envelope is above the reference amplitude.
struct FullPlay {
    error_pct: Vec<f64>,
    drive_rms: Vec<f64>,
    above: Vec<f64>,
}

/// Play the full level on `s`: a periodic record of `n` frames of flat random over the
/// band at the full level on every control, independent; the drives by the
/// pseudo-inverse of the small-signal controlled response on every line; two periods
/// played through the structure from rest, the second read.
fn full_level_play(s: TwrStructure, n: usize) -> FullPlay {
    let nc = s.n_controls();
    let (n_out, n_d) = s.dims();
    let p = s.structure();
    let lines = n / 2 + 1;
    let df = FS / n as f64;
    let freqs: Vec<f64> = (0..lines).map(|k| k as f64 * df).collect();
    let in_band = |k: usize| freqs[k] >= TWR_BAND_HZ.0 && freqs[k] <= TWR_BAND_HZ.1;
    let mut rng = common::Rng::new(0x7752_5F52_4546);
    let refs: Vec<Vec<f64>> = (0..nc)
        .map(|_| {
            let spec: Vec<C64> = (0..lines)
                .map(|k| {
                    if in_band(k) {
                        let ph = TAU * rng.unit();
                        C64::new(ph.cos(), ph.sin())
                    } else {
                        C64::new(0.0, 0.0)
                    }
                })
                .collect();
            let x = record(&spec, n);
            let rms = (x.iter().map(|v| v * v).sum::<f64>() / n as f64).sqrt();
            x.into_iter()
                .map(|v| v * s.full_level_g_rms() / rms)
                .collect()
        })
        .collect();
    let rs: Vec<Vec<C64>> = refs.iter().map(|r| spectrum(r)).collect();
    let band_lines: Vec<usize> = (0..lines).filter(|&k| in_band(k)).collect();
    let bf: Vec<f64> = band_lines.iter().map(|&k| freqs[k]).collect();
    let h = controlled_frf(&p.linear(), nc, &bf);
    let (inv, _) = linalg::pinv(&h, linalg::Regularization::None).unwrap();
    let mut ds: Vec<Vec<C64>> = vec![vec![C64::new(0.0, 0.0); lines]; n_d];
    for (b, &k) in band_lines.iter().enumerate() {
        for (j, d) in ds.iter_mut().enumerate() {
            d[k] = (0..nc).fold(C64::new(0.0, 0.0), |a, i| a + inv.get(b, j, i) * rs[i][k]);
        }
    }
    let drives: Vec<Vec<f64>> = ds.iter().map(|d| record(d, n)).collect();
    let mut st = p.stepper(FS).unwrap();
    let mut frame = vec![0.0; n_d];
    let mut out = vec![0.0; n_out];
    let mut got = vec![vec![0.0; n]; nc];
    let mut above = vec![0usize; p.modes.len()];
    for t in 0..2 * n {
        for (x, d) in frame.iter_mut().zip(&drives) {
            *x = d[t % n];
        }
        st.step(&frame, &mut out);
        if t >= n {
            for (g, &y) in got.iter_mut().zip(&out) {
                g[t - n] = y;
            }
            for ((a, e), m) in above.iter_mut().zip(st.envelope()).zip(&p.modes) {
                if e > m.reference_amplitude {
                    *a += 1;
                }
            }
        }
    }
    let rms = |x: &[f64]| (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt();
    FullPlay {
        error_pct: (0..nc)
            .map(|i| {
                let e: Vec<f64> = got[i].iter().zip(&refs[i]).map(|(a, b)| a - b).collect();
                100.0 * rms(&e) / rms(&refs[i])
            })
            .collect(),
        drive_rms: drives.iter().map(|d| rms(d)).collect(),
        above: above.iter().map(|&a| a as f64 / n as f64).collect(),
    }
}

/// On every linear structure the full level, played by the drives the small-signal
/// inverse computes, is what the controls play (within 0.1 percent rms: what is left
/// is the first period's transient); each drive's rms is the calibration's within 5
/// percent; and each mode's envelope is above its reference amplitude on 3 to 40
/// percent of the samples (`exp(-2)`, 13.5 percent, for a Rayleigh envelope at two
/// sigma: the calibration's meaning; an 8 s record holds about a dozen independent
/// stretches of the 24 Hz mode, so its share scatters most).
#[test]
fn mimo_twr_full_level_is_played_by_the_small_signal_inverse() {
    for s in [
        TwrStructure::Linear4x4,
        TwrStructure::Tall6x3,
        TwrStructure::Wide3x6,
        TwrStructure::BaseArticle5x4,
        TwrStructure::NearSingular4x4,
    ] {
        let play = full_level_play(s, 65_536);
        let stated = s.full_level_drive_rms();
        println!(
            "{}: error % {:?}, drive rms {:?} (stated {:?}), share above reference {:?}",
            s.name(),
            play.error_pct,
            play.drive_rms,
            stated,
            play.above
        );
        if s == TwrStructure::Tall6x3 {
            // Six controls by three drives cannot play six independent records: what
            // they play is the least-squares part, so the error is large and stated.
            assert!(
                play.error_pct.iter().all(|&e| e > 30.0),
                "{:?}",
                play.error_pct
            );
        } else {
            assert!(play.error_pct.iter().all(|&e| e < 0.1), "{}", s.name());
        }
        for (got, want) in play.drive_rms.iter().zip(&stated) {
            assert!((got / want - 1.0).abs() < 0.05, "{} {got} {want}", s.name());
        }
        for (m, a) in play.above.iter().enumerate() {
            assert!(
                (0.03..0.40).contains(a),
                "{} mode {m} above its reference {a}",
                s.name()
            );
        }
    }
    assert_eq!(TWR_ENVELOPE_SIGMAS, 2.0);
}

/// The softening structures at full level: the small-signal drive that plays the linear
/// plate within 0.1 percent misses on the softening plate, more on the moderate one
/// than on the mild one, because each resonance has moved down at full level.
#[test]
fn mimo_twr_softening_misses_at_full_level_and_more_on_the_moderate() {
    let mean = |v: &[f64]| v.iter().sum::<f64>() / v.len() as f64;
    let lin = full_level_play(TwrStructure::Linear4x4, 65_536);
    let mild = full_level_play(TwrStructure::SofteningMild4x4, 65_536);
    let moderate = full_level_play(TwrStructure::SofteningModerate4x4, 65_536);
    println!(
        "rms error at full level by the small-signal drive, percent: linear {:?}, mild {:?}, moderate {:?}",
        lin.error_pct, mild.error_pct, moderate.error_pct
    );
    assert!(mean(&lin.error_pct) < 0.1);
    assert!(mean(&mild.error_pct) > 1.0, "{:?}", mild.error_pct);
    assert!(
        mean(&moderate.error_pct) > 1.5 * mean(&mild.error_pct),
        "{:?} {:?}",
        moderate.error_pct,
        mild.error_pct
    );
}

/// What a stepped sine measures of one mode with its modal amplitude held.
#[derive(Debug, Clone, Copy)]
struct Resonance {
    f_hz: f64,
    zeta: f64,
}

/// Mode 0 of `one` (a single mode with unit shapes), driven by a sine at `f_hz` whose
/// modal amplitude is held at `amplitude` by correcting the drive every three decay
/// times. Returns output over drive.
fn held_response(one: &JointedPlant, f_hz: f64, amplitude: f64) -> C64 {
    let m = &one.modes[0];
    let (w, w0) = (TAU * f_hz, TAU * m.f_hz);
    let mut st = one.stepper(FS).expect("a structure");
    let mut u = amplitude * C64::new(w0 * w0 - w * w, 2.0 * m.zeta * w0 * w).norm();
    let cyc = ((3.0 / (m.zeta * w0)) * f_hz).ceil().max(4.0);
    let window = (cyc * FS / f_hz).round() as usize;
    let mut out = [0.0];
    let mut k = 0usize;
    let mut run = |st: &mut hertzforge_hal_sim::Stepper, k: &mut usize, len: usize, u: f64| {
        let first = *k;
        let mut y = Vec::with_capacity(len);
        for _ in 0..len {
            st.step(&[u * (w * *k as f64 / FS).cos()], &mut out);
            y.push(out[0]);
            *k += 1;
        }
        fit(&y, f_hz, first)
    };
    let (mut held, mut gain, mut last) = (0, 0.5, 0.0f64);
    for _ in 0..600 {
        let y = run(&mut st, &mut k, window, u);
        let err = amplitude / (mag(y) / (w * w));
        if (err - 1.0).abs() < 5e-4 {
            held += 1;
            if held >= 3 {
                break;
            }
        } else {
            held = 0;
        }
        if (err - 1.0) * last < 0.0 {
            gain = (gain * 0.5f64).max(0.02);
        }
        last = err - 1.0;
        u *= err.powf(gain);
    }
    assert!(held >= 3, "the amplitude did not hold at {f_hz} Hz: {last}");
    run(&mut st, &mut k, window, u) / u
}

/// A stepped sine of five steps a quarter to one and a quarter half-power bandwidths
/// above `centre_hz` (the stable side of a softening resonance), each with the modal
/// amplitude held: the equivalent-linear natural frequency and damping, their mean. The
/// steps agree within a tenth of a bandwidth and 5 percent of the damping: above 1 kHz
/// at this rate what the equalized step leaves of the sampling (about 0.1 dB) moves
/// the reading by a few hundredths of a bandwidth across the steps, the same at both
/// amplitudes, so it falls out of the movement.
fn stepped_resonance(one: &JointedPlant, centre_hz: f64, amplitude: f64) -> Resonance {
    let m = &one.modes[0];
    let bw = 2.0 * m.zeta * m.f_hz;
    let delay = one.step_delay_samples() as f64;
    let steps: Vec<Resonance> = (0..5)
        .map(|i| {
            let f = centre_hz + bw * (0.25 + 0.25 * i as f64);
            let w = TAU * f;
            let ph = w * delay / FS;
            let g = held_response(one, f, amplitude) * C64::new(ph.cos(), ph.sin());
            let dd = cdiv(C64::new(-w * w, 0.0), g);
            let wn = (dd.re + w * w).sqrt();
            Resonance {
                f_hz: wn / TAU,
                zeta: dd.im / (2.0 * wn * w),
            }
        })
        .collect();
    let mean = Resonance {
        f_hz: steps.iter().map(|r| r.f_hz).sum::<f64>() / 5.0,
        zeta: steps.iter().map(|r| r.zeta).sum::<f64>() / 5.0,
    };
    for r in &steps {
        assert!(
            (r.f_hz - mean.f_hz).abs() < 0.1 * bw && (r.zeta / mean.zeta - 1.0).abs() < 0.05,
            "the steps disagree: {steps:?}"
        );
    }
    mean
}

/// `(movement in half-power bandwidths, damping at the reference amplitude over damping
/// at a thousandth of it)` of mode `k` alone.
fn measured_movement(p: &JointedPlant, k: usize) -> (f64, f64) {
    let one = p.single_mode(k);
    let m = &one.modes[0];
    let r = m.reference_amplitude;
    let expect = m.level.map_or(1.0, |l| l.frequency_factor(1.0));
    let low = stepped_resonance(&one, m.f_hz, 1e-3 * r);
    let full = stepped_resonance(&one, m.f_hz * expect, r);
    let bw = 2.0 * m.zeta * m.f_hz;
    ((full.f_hz - low.f_hz) / bw, full.zeta / low.zeta)
}

/// The softening structures' stated amount and direction: a stepped sine beside each
/// resonance, its modal amplitude held at the reference amplitude and at a thousandth of
/// it, finds it moved down by the stated bandwidths (mild a quarter, moderate one) within
/// 0.02 of a bandwidth, and its damping up by the stated factor within 1 percent (3
/// percent above 1 kHz, where the stepped sine's reading at this rate is coarser). With
/// the level rules switched off nothing moves (under a twentieth of a bandwidth).
#[test]
fn mimo_twr_softening_moves_each_resonance_down_as_stated() {
    for s in [
        TwrStructure::SofteningMild4x4,
        TwrStructure::SofteningModerate4x4,
    ] {
        let d = s.level_design().expect("level dependent");
        let p = s.structure();
        for k in 0..p.modes.len() {
            let (moved, grown) = measured_movement(&p, k);
            println!(
                "{} mode {k} at {} Hz: moved {moved:+.3} bandwidths, damping x {grown:.3}",
                s.name(),
                p.modes[k].f_hz
            );
            assert!(moved < 0.0, "{} mode {k} moved up {moved}", s.name());
            assert!(
                (moved + d.drop_bandwidths).abs() < 0.02,
                "{} mode {k} moved {moved}, stated -{}",
                s.name(),
                d.drop_bandwidths
            );
            let tol = if p.modes[k].f_hz > 1000.0 { 0.03 } else { 0.01 };
            assert!(
                (grown / d.damping_factor - 1.0).abs() < tol,
                "{} mode {k} damping x {grown}, stated x {}",
                s.name(),
                d.damping_factor
            );
        }
        let (moved, grown) = measured_movement(&p.linear(), 0);
        assert!(
            moved.abs() < 0.05 && (grown - 1.0).abs() < 0.02,
            "{moved} {grown}"
        );
    }
}

/// The 4 x 4 plate's cross coupling is strong enough that a law correcting each drive
/// from its own control alone diverges: on a range of lines in the band the error's map
/// from play to play has a spectral radius over 1 at gains 0.1, 0.5 and 1. Each
/// control's largest cross path is over its own drive's path on more than a tenth of
/// the band and more than five times it at its worst. The same plate with every cross
/// path scaled to a twentieth contracts on every line at those gains, so the test
/// tells the two apart.
#[test]
fn mimo_twr_linear_4x4_coupling_defeats_one_control_per_drive() {
    let s = TwrStructure::Linear4x4;
    let f = band_grid(2000);
    let h = controlled_frf(&s.structure(), 4, &f);
    let r = coupling(&h);
    let over = r.iter().filter(|&&x| x > 1.0).count();
    let largest = r.iter().cloned().fold(0.0, f64::max);
    println!(
        "coupling: median {:.3}, largest {largest:.2}, over 1 on {over} of {} lines",
        median(r.clone()),
        r.len()
    );
    assert!(over > r.len() / 10, "{over}");
    assert!(largest > 5.0, "{largest}");
    let mut weak = h.clone();
    for k in 0..f.len() {
        for i in 0..4 {
            for j in 0..4 {
                if i != j {
                    weak.set(k, i, j, h.get(k, i, j) * 0.05);
                }
            }
        }
    }
    for g in [0.1, 0.5, 1.0] {
        let diverging: Vec<usize> = (0..f.len())
            .filter(|&k| paired_radius(&h, k, g) > 1.0)
            .collect();
        println!(
            "gain {g}: radius over 1 on {} lines, {:.1} to {:.1} Hz",
            diverging.len(),
            f[diverging[0]],
            f[*diverging.last().unwrap()]
        );
        assert!(diverging.len() > 50, "gain {g}: {}", diverging.len());
        let worst_weak = (0..f.len())
            .map(|k| paired_radius(&weak, k, g))
            .fold(0.0, f64::max);
        assert!(worst_weak < 1.0, "the weak copy at gain {g}: {worst_weak}");
    }
}

/// Every conditioning claim holds on the band: the stated largest condition number is
/// not passed, and the near-singular structure's is over its stated floor across
/// [`TWR_NEAR_SINGULAR_BAND_HZ`].
#[test]
fn mimo_twr_conditioning_claims_hold() {
    let f = band_grid(1500);
    for s in TwrStructure::ALL {
        let h = controlled_frf(&s.structure(), s.n_controls(), &f);
        let cond = linalg::condition_numbers(&h).unwrap();
        let largest = cond.iter().cloned().fold(0.0, f64::max);
        println!("{}: largest condition number {largest:.1}", s.name());
        match s.build().conditioning {
            Conditioning::Well { band_hz, max } => {
                assert_eq!(band_hz, TWR_BAND_HZ);
                assert!(largest < max, "{} {largest}", s.name());
            }
            Conditioning::Ill { band_hz, exceeds } => {
                assert_eq!(band_hz, TWR_NEAR_SINGULAR_BAND_HZ);
                let inside = band_grid(1500)
                    .into_iter()
                    .zip(&cond)
                    .filter(|(fk, _)| (band_hz.0..=band_hz.1).contains(fk))
                    .map(|(_, &c)| c)
                    .fold(f64::MAX, f64::min);
                assert!(inside > exceeds, "{} {inside}", s.name());
            }
        }
    }
}

/// The near-singular structure: across [`TWR_NEAR_SINGULAR_BAND_HZ`] drives 3 and 4 are
/// nearly the same at the controls (their columns differ by under 0.3 of their size,
/// and the smallest singular value is more than 30 dB under the largest), and
/// 40 Hz or more outside it the condition number stays under 100, the linear plate's
/// claim.
#[test]
fn mimo_twr_near_singular_band() {
    let s = TwrStructure::NearSingular4x4;
    let f = band_grid(3000);
    let h = controlled_frf(&s.structure(), 4, &f);
    let base = controlled_frf(&TwrStructure::Linear4x4.structure(), 4, &f);
    let cond = linalg::condition_numbers(&h).unwrap();
    let cond0 = linalg::condition_numbers(&base).unwrap();
    let (lo, hi) = TWR_NEAR_SINGULAR_BAND_HZ;
    let (mut worst_alike, mut worst_cond, mut outside) = (0.0f64, f64::MAX, 0.0f64);
    for (k, &fk) in f.iter().enumerate() {
        if (lo..=hi).contains(&fk) {
            let diff: f64 = (0..4)
                .map(|i| (h.get(k, i, 2) - h.get(k, i, 3)).norm_sqr())
                .sum::<f64>()
                .sqrt();
            let size: f64 = (0..4)
                .map(|i| h.get(k, i, 2).norm_sqr())
                .sum::<f64>()
                .sqrt();
            worst_alike = worst_alike.max(diff / size);
            worst_cond = worst_cond.min(cond[k]);
        } else if !(lo - 40.0..=hi + 40.0).contains(&fk) {
            assert!(
                cond[k] < 100.0,
                "at {fk} Hz: {} against the plate's {}",
                cond[k],
                cond0[k]
            );
            outside = outside.max(cond[k] / cond0[k]);
        }
    }
    println!(
        "in band: columns 3 and 4 differ by at most {worst_alike:.3} of their size; smallest condition number {worst_cond:.1} ({:.1} dB); outside, at most {outside:.2} times the plate's",
        20.0 * worst_cond.log10()
    );
    assert!(worst_alike < 0.3, "{worst_alike}");
    assert!(worst_cond > 31.6, "{worst_cond}");
}

/// The base and article: the article's limit response reads at least three times the
/// largest base control at its 230 Hz resonance, for every drive, and under the base
/// away from it (at 50 Hz and at 1 kHz it is under twice the largest base control).
#[test]
fn mimo_twr_article_limit_response_reads_several_times_the_base() {
    let s = TwrStructure::BaseArticle5x4;
    let p = s.structure();
    let h = p.frf_at_envelope(&[230.0, 50.0, 1000.0], FS, &vec![0.0; p.modes.len()]);
    let limit = s.limit_outputs().start;
    for j in 0..4 {
        let ratio = |k: usize| {
            let base = (0..limit)
                .map(|i| h.get(k, i, j).norm())
                .fold(0.0, f64::max);
            h.get(k, limit, j).norm() / base
        };
        println!(
            "drive {j}: article over base {:.2} at 230 Hz, {:.2} at 50 Hz, {:.2} at 1 kHz",
            ratio(0),
            ratio(1),
            ratio(2)
        );
        assert!(ratio(0) > 3.0, "drive {j} at 230 Hz: {}", ratio(0));
        assert!(ratio(1) < 2.0 && ratio(2) < 2.0, "drive {j}");
    }
}

/// The same seed gives the same samples through the backend, noise included, and
/// another seed gives other samples; with no drive the noise is at the stated level
/// (within 5 percent over 16 384 samples per response).
#[test]
fn mimo_twr_same_seed_same_samples_and_the_stated_noise() {
    let play = |s: TwrStructure, seed: u64, drive: bool| -> Vec<f32> {
        let (n_out, n_d) = s.dims();
        let mut b = running(s, s.noise_level(), seed);
        let mut state: u64 = 0x5EED_7752_0001;
        let mut frame = vec![0.0f32; n_d];
        let mut buf = vec![0.0f32; n_out];
        let mut all = Vec::new();
        for _ in 0..16_384 {
            if drive {
                for x in frame.iter_mut() {
                    state ^= state << 13;
                    state ^= state >> 7;
                    state ^= state << 17;
                    *x = 0.1 * ((state >> 11) as f64 / (1u64 << 53) as f64 * 2.0 - 1.0) as f32;
                }
            }
            b.write_drive(&frame).unwrap();
            b.read_input(&mut buf).unwrap();
            all.extend_from_slice(&buf);
        }
        all
    };
    let bits = |v: &[f32]| v.iter().map(|x| x.to_bits()).collect::<Vec<u32>>();
    for s in TwrStructure::ALL {
        assert_eq!(s.build(), s.build(), "{}", s.name());
        let a = play(s, s.noise_seed(), true);
        assert_eq!(
            bits(&a),
            bits(&play(s, s.noise_seed(), true)),
            "{}",
            s.name()
        );
        assert_ne!(
            bits(&a),
            bits(&play(s, s.noise_seed() + 1, true)),
            "{}",
            s.name()
        );
        let quiet = play(s, s.noise_seed(), false);
        let n_out = s.dims().0;
        for i in 0..n_out {
            let rms = (quiet
                .iter()
                .skip(i)
                .step_by(n_out)
                .map(|&v| (v as f64).powi(2))
                .sum::<f64>()
                / 16_384.0)
                .sqrt();
            assert!(
                (rms / s.noise_level() - 1.0).abs() < 0.05,
                "{} response {i}: noise {rms}, stated {}",
                s.name(),
                s.noise_level()
            );
        }
    }
}

/// A long record at the largest size: 131 072 frames (16 s at the rate) of 24 responses
/// by 12 drives through the jointed stepper stay finite and bounded, and replay to the
/// same samples. Prints the time per simulated second (not asserted: the time is the
/// machine's, and no verdict depends on it).
#[test]
fn mimo_twr_long_record_through_the_jointed_stepper() {
    let s = TwrStructure::Linear24x12;
    let p = s.structure();
    let (n_out, n_d) = s.dims();
    assert_eq!((n_out, n_d), (24, 12));
    let frames = 131_072usize;
    let mut rng = common::Rng::new(0x1046_7EC0);
    let drive: Vec<f64> = (0..frames * n_d)
        .map(|_| 0.2 * (rng.unit() - 0.5))
        .collect();
    let run = || {
        let mut st = p.stepper(FS).unwrap();
        let mut out = vec![0.0; frames * n_out];
        let t0 = Instant::now();
        for k in 0..frames {
            st.step(
                &drive[k * n_d..(k + 1) * n_d],
                &mut out[k * n_out..(k + 1) * n_out],
            );
        }
        (out, t0.elapsed().as_secs_f64())
    };
    let (a, el) = run();
    println!(
        "{frames} frames at {n_out} x {n_d}: {el:.3} s, {:.4} s per simulated second",
        el / (frames as f64 / FS)
    );
    assert!(a.iter().all(|v| v.is_finite() && v.abs() < 1e3));
    let (b, _) = run();
    assert_eq!(
        a.iter().map(|v| v.to_bits()).collect::<Vec<_>>(),
        b.iter().map(|v| v.to_bits()).collect::<Vec<_>>()
    );
}
