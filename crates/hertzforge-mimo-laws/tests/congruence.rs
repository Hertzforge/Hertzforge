//! The Broyden congruence law on synthetic structures, its closed loop simulated here. Every
//! frequency response is complex, so a conjugation error is seen.
//!
//! - The first drive, and whole runs with and without learning and with and without phases,
//!   against a second, plain working of the same equations ([`Plain`]).
//! - What the law promises: the limits on a change, the ceiling, the floor, an admissible drive on
//!   every shape of structure, convergence, the units of the sensors.
//! - What it does with a sensor that reads nothing, a structure that has changed, a drive that was
//!   not played as commanded, and a call that fails.

// Index loops over lines and channels mirror the matrix algebra they check.
#![allow(clippy::needless_range_loop)]

mod common;

use common::*;
use hertzforge_mimo_laws::{
    BandAverageLaw, BroydenConfig, BroydenCongruenceLaw, BuiltinMimoLaw, PseudoInverseLaw,
};
use hertzforge_sdm::law::{DiagnosticData, MimoControlLaw, MimoInput, MimoLoopOutputs};
use hertzforge_sdm::linalg::{pinv, Regularization};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

const LINES: usize = 64;
const BAND: (usize, usize) = (8, 56);
const NEEDS: [MimoInput; 1] = [MimoInput::LastDrive];

fn law(s: &Synthetic, cfg: &BroydenConfig) -> BroydenCongruenceLaw {
    BroydenCongruenceLaw::new(&s.setup, cfg).expect("the law")
}

/// Settings that leave the plain equations alone: no limit is reached and nothing is slowed.
fn plain() -> BroydenConfig {
    BroydenConfig {
        level_step_db: 6.0,
        phase_step_deg: 90.0,
        ceiling_db: 20.0,
        peak_slowing: 0.0,
        first_drive_cut_db: 0.0,
        ..Default::default()
    }
}

/// The defaults with the first drive at the level the frequency response asks for.
fn full_level() -> BroydenConfig {
    BroydenConfig {
        first_drive_cut_db: 0.0,
        ..Default::default()
    }
}

/// `well_conditioned` structure, a reference it can reach, an estimate 5 percent off, 1 percent
/// scatter.
fn ordinary(seed: u64, nc: usize, nd: usize) -> Synthetic {
    let plant = well_conditioned(seed, nc, nd, LINES);
    let reference = reachable_reference(&plant, seed, BAND);
    let frf = perturbed(&plant, seed, 0.05);
    run_on(seed, plant, frf, reference, BAND, 0.01)
}

fn try_call(
    law: &mut BroydenCongruenceLaw,
    s: &Synthetic,
    response: &HermitianStack,
    played: &HermitianStack,
    l: u64,
) -> Result<MimoLoopOutputs, hertzforge_sdm::law::LawError> {
    let csd = cross(&s.plant, played);
    let inputs = s.inputs(response, played, &csd, l, &NEEDS);
    if l == 0 {
        law.seed(&inputs)
    } else {
        law.iterate(&inputs)
    }
}

fn call(
    law: &mut BroydenCongruenceLaw,
    s: &Synthetic,
    response: &HermitianStack,
    played: &HermitianStack,
    l: u64,
) -> MimoLoopOutputs {
    try_call(law, s, response, played, l).unwrap_or_else(|e| panic!("loop {l}: {e}"))
}

fn first(law: &mut BroydenCongruenceLaw, s: &Synthetic) -> HermitianStack {
    call(law, s, &s.sysid_response, &s.sysid_drive, 0).drive
}

fn per_line(out: &MimoLoopOutputs, key: &str) -> Vec<f64> {
    Run {
        outputs: vec![out.clone()],
    }
    .per_line(0, key)
}

fn scalar(out: &MimoLoopOutputs, key: &str) -> f64 {
    Run {
        outputs: vec![out.clone()],
    }
    .scalar(0, key)
}

fn db(ratio: f64) -> f64 {
    10.0 * ratio.log10()
}

/// The root mean square error in dB of the noiseless response to `drive`.
fn rms_db(s: &Synthetic, drive: &HermitianStack) -> f64 {
    let y = congruence(&s.plant, drive);
    let (mut sum, mut n) = (0.0, 0);
    for l in s.setup.band.0..s.setup.band.1 {
        for c in 0..s.setup.controls {
            let t = s.setup.reference.get(l, c, c).re;
            if t > 0.0 {
                sum += db(y.get(l, c, c).re / t).powi(2);
                n += 1;
            }
        }
    }
    (sum / n as f64).sqrt()
}

/// One autospectrum of `y` multiplied by `by`.
fn read_as(y: &mut HermitianStack, line: usize, c: usize, value: f64) {
    y.set(line, c, c, C64::new(value, 0.0));
}

// ---------------------------------------------------------------------------
// The first drive
// ---------------------------------------------------------------------------

#[test]
fn the_first_drive_is_the_inverse_of_the_whole_reference() {
    let mut worst = 0.0f64;
    for (nc, nd) in [(6, 4), (4, 4), (3, 5)] {
        let s = ordinary(1, nc, nd);
        for (kind, reg) in [
            ("truncated", Regularization::Truncated { rcond: 0.01 }),
            ("tikhonov", Regularization::Tikhonov { lambda_rel: 0.01 }),
        ] {
            let cfg = BroydenConfig {
                regularization: kind.into(),
                regularization_amount: 0.01,
                most_correlation: 1.0,
                first_drive_cut_db: 0.0,
                ..Default::default()
            };
            let g = first(&mut law(&s, &cfg), &s);
            let want = congruence(&pinv(&s.frf, reg).unwrap().0, &s.setup.reference);
            for l in BAND.0..BAND.1 {
                worst = worst.max(line_rel(&g, &want, l));
            }
            assert!(g.line(BAND.0 - 1).iter().all(|v| *v == C64::new(0.0, 0.0)));
        }
    }
    println!("first drive, worst relative difference {worst:e}");
    assert!(worst < 1e-15, "{worst:e}");
}

#[test]
fn a_reduced_first_drive_is_predicted_that_far_under_and_never_raised() {
    let predicted = |s: &Synthetic, g: &HermitianStack, l: usize| {
        db(congruence(&s.frf, g).trace(l) / s.setup.reference.trace(l))
    };
    // A square structure and equal, uncorrelated references: the prediction is the reference.
    let mut square = ordinary(2, 4, 4);
    // Out of reach: the inverse alone already falls short on some lines.
    let mut tall = Synthetic::random(2, 6, 2, LINES);
    tall.frf = perturbed(&tall.plant, 3, 0.05);
    for l in 0..LINES {
        for r in 0..4 {
            for c in r..4 {
                let v = if r == c { 0.01 } else { 0.0 };
                square.setup.reference.set(l, r, c, C64::new(v, 0.0));
            }
        }
    }
    for s in [&square, &tall] {
        let full = first(&mut law(s, &full_level()), s);
        for cut in [0.0, 3.0, 10.0] {
            let cfg = BroydenConfig {
                first_drive_cut_db: cut,
                ..Default::default()
            };
            let g = first(&mut law(s, &cfg), s);
            for l in s.setup.band.0..s.setup.band.1 {
                let alone = predicted(s, &full, l);
                let want = if cut > 0.0 { alone.min(-cut) } else { alone };
                let got = predicted(s, &g, l);
                // 4.3e-12 dB is a ratio of 1e-12.
                assert!((got - want).abs() < 4.3e-12, "{got} against {want} dB");
                assert!(g.trace(l) <= full.trace(l) * (1.0 + 1e-14));
                if std::ptr::eq(s, &square) {
                    assert!((alone).abs() < 4.3e-12, "{alone} dB");
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Against a plain working of the equations
// ---------------------------------------------------------------------------

/// One line of the law, worked with the standard library, whole matrices and Gauss's elimination,
/// for runs in which no limit is reached.
struct Plain {
    phases: bool,
    rate: f64,
    share: f64,
    damping: f64,
    step: f64,
    averages: f64,
    drive: Vec<C64>,
    before: Option<PlainPast>,
}

struct PlainPast {
    drive: Vec<C64>,
    turned: Vec<f64>,
    y: Vec<f64>,
    b: Vec<Vec<f64>>,
}

impl Plain {
    fn new(cfg: &BroydenConfig, dof: f64, h: &[C64], target: &[C64], nc: usize, nd: usize) -> Self {
        let m = MatrixStack::from_vec(1, nc, nd, h.to_vec()).unwrap();
        let hp = pinv(&m, Regularization::Truncated { rcond: 1e-3 })
            .unwrap()
            .0;
        let half = matmul(hp.line(0), target, nd, nc, nc);
        let mut drive = matmul(&half, &ctrans(hp.line(0), nd, nc), nd, nc, nd);
        if nd == 2 {
            let most = cfg.most_correlation * (drive[0].re * drive[3].re).sqrt();
            let c = drive[1];
            if c.norm() > most {
                drive[1] = c * (most / c.norm());
                drive[2] = drive[1].conj();
            }
        }
        Plain {
            phases: cfg.turn_phases,
            rate: cfg.learning_rate,
            share: cfg.model_share,
            damping: cfg.damping,
            step: cfg.convergence,
            averages: 0.5 * dof,
            drive,
            before: None,
        }
    }

    fn correct(&mut self, h: &[C64], t: &[f64], y: &[f64], weight: &[f64]) {
        let nc = t.len();
        let nd = h.len() / nc;
        let n = if self.phases { 2 * nd } else { nd };
        let sh = matmul(&self.drive, &ctrans(h, nc, nd), nd, nd, nc);
        let mut model = vec![vec![0.0; n]; nc];
        for k in 0..nc {
            let part: Vec<C64> = (0..nd).map(|i| h[k * nd + i] * sh[i * nc + k]).collect();
            let level: f64 = part.iter().map(|p| p.re).sum();
            for i in 0..nd {
                model[k][i] = 2.0 * part[i].re / level;
                if self.phases {
                    model[k][nd + i] = -2.0 * part[i].im / level;
                }
            }
        }
        let mut b = model.clone();
        if let Some(p) = &self.before {
            let mut x: Vec<f64> = (0..nd)
                .map(|i| 0.5 * (self.drive[i * nd + i].re / p.drive[i * nd + i].re).ln())
                .collect();
            let largest = x.iter().fold(0.0f64, |m, g| m.max(2.0 * g.abs()));
            if self.phases {
                x.extend(&p.turned);
            }
            let length2: f64 = x.iter().map(|v| v * v).sum();
            b = p.b.clone();
            for k in 0..nc {
                if db(largest.exp()) > 0.1 {
                    let q: f64 = b[k].iter().zip(&x).map(|(b, x)| b * x).sum();
                    let trust = q * q / (q * q + 2.0 / self.averages);
                    let r = (y[k] / p.y[k]).ln();
                    for u in 0..n {
                        b[k][u] += self.rate * trust * (r - q) * x[u] / length2;
                    }
                }
                for u in 0..n {
                    b[k][u] = (1.0 - self.share) * b[k][u] + self.share * model[k][u];
                }
                for (kind, (part, m)) in b[k].chunks_mut(nd).zip(model[k].chunks(nd)).enumerate() {
                    let held = |shift: f64, part: &[f64]| -> Vec<f64> {
                        part.iter()
                            .zip(m)
                            .map(|(v, m)| {
                                let most = (2.0 * m.abs()).max(4.0);
                                (v.clamp(-most, most) + shift).clamp(-most, most)
                            })
                            .collect()
                    };
                    let sum: f64 = held(0.0, part).iter().sum();
                    let want = if kind == 0 { sum.clamp(0.0, 2.0) } else { 0.0 };
                    // The one shift that puts the sum right, by bisection.
                    let (mut low, mut high) = (-100.0, 100.0);
                    for _ in 0..80 {
                        let mid = 0.5 * (low + high);
                        if held(mid, part).iter().sum::<f64>() < want {
                            low = mid;
                        } else {
                            high = mid;
                        }
                    }
                    let shift = if sum == want { 0.0 } else { 0.5 * (low + high) };
                    let new = held(shift, part);
                    part.copy_from_slice(&new);
                }
            }
        }
        let gain = |k: usize| b[k][..nd].iter().sum::<f64>();
        let e: Vec<f64> = (0..nc).map(|k| (t[k] / y[k]).ln()).collect();
        let common = (0..nc).map(|k| weight[k] * gain(k) * e[k]).sum::<f64>()
            / (0..nc).map(|k| weight[k] * gain(k).powi(2)).sum::<f64>();
        let size = |m: &[Vec<f64>]| -> f64 {
            (0..nc)
                .map(|k| weight[k] * m[k].iter().map(|v| v * v).sum::<f64>())
                .sum()
        };
        let penalty = self.damping / n as f64 * size(&b).max(size(&model));
        let mut a = vec![vec![0.0; n + 1]; n];
        for i in 0..n {
            a[i][i] = penalty;
            for k in 0..nc {
                for j in 0..n {
                    a[i][j] += weight[k] * b[k][i] * b[k][j];
                }
                a[i][n] += weight[k] * b[k][i] * (e[k] - common * gain(k));
            }
        }
        for i in 0..n {
            for r in (0..n).filter(|r| *r != i) {
                let f = a[r][i] / a[i][i];
                for c in i..=n {
                    a[r][c] -= f * a[i][c];
                }
            }
        }
        let mut x: Vec<f64> = (0..n).map(|i| a[i][n] / a[i][i]).collect();
        x[..nd].iter_mut().for_each(|v| *v += common);
        if self.phases {
            let mean = x[nd..].iter().sum::<f64>() / nd as f64;
            x[nd..].iter_mut().for_each(|v| *v -= mean);
        }
        x.iter_mut().for_each(|v| *v *= self.step);
        let turned = if self.phases {
            x[nd..].to_vec()
        } else {
            vec![0.0; nd]
        };
        let mut d = vec![C64::new(0.0, 0.0); nd * nd];
        for i in 0..nd {
            d[i * nd + i] = C64::from_polar(x[i].exp(), turned[i]);
        }
        let left = matmul(&d, &self.drive, nd, nd, nd);
        let new = matmul(&left, &ctrans(&d, nd, nd), nd, nd, nd);
        self.before = Some(PlainPast {
            drive: std::mem::replace(&mut self.drive, new),
            turned,
            y: y.to_vec(),
            b,
        });
    }
}

/// A line's readings from its number, its true response and the loop.
type Read = dyn Fn(usize, &[f64], u64) -> Vec<f64>;

/// Run the law and [`Plain`] side by side, each on the readings of its own drive. Returns the root mean square
/// error of the true response in dB after the first drive and after every loop, and the largest
/// relative difference of the two drives. A line whose correction the law shortened is compared no
/// further; most lines must be compared to the end.
fn beside(s: &Synthetic, cfg: &BroydenConfig, loops: u64, read: &Read) -> (Vec<f64>, f64) {
    let (nc, nd) = (s.setup.controls, s.setup.drives);
    let mut built = law(s, cfg);
    let mut drive = first(&mut built, s);
    let mut lines: Vec<Plain> = (BAND.0..BAND.1)
        .map(|l| {
            Plain::new(
                cfg,
                128.0,
                s.frf.line(l),
                &full(&s.setup.reference, l),
                nc,
                nd,
            )
        })
        .collect();
    let mut apart = 0.0f64;
    let mut whole = vec![true; lines.len()];
    let mut errors = Vec::new();
    for l in 0..=loops {
        let mut theirs = HermitianStack::zeros(LINES, nd);
        for (i, line) in lines.iter().enumerate() {
            for r in 0..nd {
                for c in r..nd {
                    let v = line.drive[r * nd + c];
                    let v = if r == c { C64::new(v.re, 0.0) } else { v };
                    theirs.set(BAND.0 + i, r, c, v);
                }
            }
            if whole[i] {
                apart = apart.max(line_rel(&drive, &theirs, BAND.0 + i));
            }
        }
        let (y, z) = (congruence(&s.plant, &drive), congruence(&s.plant, &theirs));
        errors.push(rms_db(s, &drive));
        if l == loops {
            break;
        }
        let mut measured = y.clone();
        for k in BAND.0..BAND.1 {
            for (c, v) in read(k, &y.diagonal(k), l).into_iter().enumerate() {
                read_as(&mut measured, k, c, v);
            }
            let theirs = read(k, &z.diagonal(k), l);
            lines[k - BAND.0].correct(
                s.frf.line(k),
                &s.setup.reference.diagonal(k),
                &theirs,
                &s.coherence[k * nc..(k + 1) * nc]
                    .iter()
                    .map(|c| c.powf(cfg.coherence_weighting))
                    .collect::<Vec<f64>>(),
            );
        }
        let out = call(&mut built, s, &measured, &drive, l + 1);
        let (kept, down) = (
            per_line(&out, "kept_step"),
            per_line(&out, "turned_down_db"),
        );
        for (i, w) in whole.iter_mut().enumerate() {
            *w &= kept[BAND.0 + i] == 1.0 && down[BAND.0 + i] == 0.0;
        }
        drive = out.drive;
    }
    let n = whole.iter().filter(|w| **w).count();
    assert!(4 * n > 3 * whole.len(), "{n} lines compared to the end");
    (errors, apart)
}

#[test]
fn learning_helps_where_the_estimate_is_wrong_and_both_ways_follow_the_equations() {
    // The first control answers 3 dB less than the estimate says, the second also reads noise a
    // quarter as strong as its reference, and every reading has the scatter of 64 averages.
    let mut s = ordinary(5, 3, 2);
    let estimate = s.frf.clone();
    for l in 0..LINES {
        for d in 0..2 {
            s.plant.set(l, 0, d, estimate.get(l, 0, d) * 0.5f64.sqrt());
        }
    }
    // The coherence says so.
    s.coherence
        .iter_mut()
        .skip(1)
        .step_by(3)
        .for_each(|c| *c = 0.8);
    let t = s.setup.reference.clone();
    let read = move |line: usize, y: &[f64], l: u64| -> Vec<f64> {
        let mut rng = Rng::new((line as u64) << 20 | l);
        y.iter()
            .enumerate()
            .map(|(c, y)| {
                let noise = if c == 1 {
                    0.25 * t.get(line, 1, 1).re
                } else {
                    0.0
                };
                (y + noise) * (1.0 + rng.normal() / 8.0).max(0.2)
            })
            .collect()
    };
    let mut early = Vec::new();
    for rate in [0.5, 0.0] {
        let cfg = BroydenConfig {
            learning_rate: rate,
            ..plain()
        };
        let (errors, apart) = beside(&s, &cfg, 12, &read);
        println!("learning {rate}: {errors:.3?} dB, {apart:.1e} apart");
        assert!(apart < 1e-10, "{apart:e}");
        early.push(errors[2..10].iter().sum::<f64>() / 8.0);
    }
    let squared = BroydenConfig {
        coherence_weighting: 2.0,
        ..plain()
    };
    assert!(beside(&s, &squared, 12, &read).1 < 1e-10);
    println!("loops 2 to 9: {:.3} against {:.3} dB", early[0], early[1]);
    assert!(early[0] < 0.95 * early[1], "{early:?}");
}

#[test]
fn with_phases_the_error_goes_to_nothing_and_with_gains_alone_it_does_not() {
    // Two drives and three controls. The specified autospectra are those of a drive whose gains
    // and phase are a little off the one the cross terms give, so two gains and a phase between
    // the drives can meet them and two gains cannot. The estimate and the readings are exact.
    let mut s = ordinary(6, 3, 2);
    s.frf = s.plant.clone();
    let mut rng = Rng::new(66);
    let (mut base, mut other) = (
        HermitianStack::zeros(LINES, 2),
        HermitianStack::zeros(LINES, 2),
    );
    for l in BAND.0..BAND.1 {
        let c = C64::from_polar(0.005, 6.0 * rng.uniform());
        let turn = C64::from_polar(1.0, 0.35 * rng.normal());
        let (a, b) = (1.0 + 0.1 * rng.normal(), 1.0 + 0.1 * rng.normal());
        for (g, a, b, c) in [
            (&mut base, 1.0, 1.0, c),
            (&mut other, a, b, c * a * b * turn),
        ] {
            g.set(l, 0, 0, C64::new(0.01 * a * a, 0.0));
            g.set(l, 1, 1, C64::new(0.01 * b * b, 0.0));
            g.set(l, 0, 1, c);
        }
    }
    let (mut t, want) = (congruence(&s.plant, &base), congruence(&s.plant, &other));
    let by: Vec<f64> = (0..LINES * 3)
        .map(|k| match t.get(k / 3, k % 3, k % 3).re {
            v if v > 0.0 => want.get(k / 3, k % 3, k % 3).re / v,
            _ => 0.0,
        })
        .collect();
    t.diagonal_congruence(&by).unwrap();
    s.setup.reference = t;
    let exact = |_: usize, y: &[f64], _: u64| y.to_vec();
    let mut runs = Vec::new();
    for phases in [true, false] {
        let cfg = BroydenConfig {
            turn_phases: phases,
            ..plain()
        };
        let (errors, apart) = beside(&s, &cfg, 60, &exact);
        println!("phases {phases}: {errors:.4?} dB, {apart:.1e} apart");
        assert!(apart < 1e-9, "{apart:e}");
        runs.push(errors);
    }
    let (with, without) = (&runs[0], &runs[1]);
    for l in (10..=60).step_by(10) {
        assert!(with[l] < with[l - 10], "still falling at loop {l}");
    }
    assert!(with[60] < 0.01, "{} dB", with[60]);
    assert!(
        without[60] > 0.1 && without[30] - without[60] < 1e-3,
        "settled"
    );
}

// ---------------------------------------------------------------------------
// Admissible drives and convergence
// ---------------------------------------------------------------------------

/// A 6 by 4 structure with singular values over five decades, 1.5 dB and 10 degrees off its
/// estimate, and a reference along what it does well.
fn badly_conditioned() -> Synthetic {
    let h = plant_with_singular_values(21, 6, 4, LINES, &[1.0, 0.3, 0.05, 1e-5]);
    let reference = reachable_reference(&h, 21, BAND);
    let estimate = scaled(&h, C64::from_polar(10f64.powf(0.075), 10f64.to_radians()));
    run_on(21, h, estimate, reference, BAND, 0.01)
}

fn most_coherent(g: &HermitianStack) -> f64 {
    let mut most = 0.0f64;
    for l in 0..g.lines() {
        for i in 0..g.n() {
            for k in 0..i {
                let p = g.get(l, i, i).re * g.get(l, k, k).re;
                if p > 0.0 {
                    most = most.max(g.get(l, i, k).norm() / p.sqrt());
                }
            }
        }
    }
    most
}

#[test]
fn every_drive_is_one_the_controller_can_play() {
    let mut cases = vec![badly_conditioned()];
    for (nc, nd) in [(3, 2), (6, 4), (4, 4), (12, 6), (24, 6), (3, 6)] {
        cases.push(ordinary(30 + nc as u64, nc, nd));
    }
    // References no drive meets.
    cases.push(Synthetic::random(31, 6, 4, LINES));
    cases.push(Synthetic::random(32, 24, 6, LINES));
    for s in &cases {
        for phases in [true, false] {
            let cfg = BroydenConfig {
                turn_phases: phases,
                ..Default::default()
            };
            let run = closed_loop(&mut law(s, &cfg), s, 20);
            let nd = s.setup.drives;
            for (l, g) in run.drives().enumerate() {
                assert!(g.is_finite());
                assert!(worst_eigen_ratio(g) > -1e-9, "loop {l}");
                for line in 0..LINES {
                    let inside = (s.setup.band.0..s.setup.band.1).contains(&line);
                    assert_eq!(g.trace(line) > 0.0, inside, "loop {l}, line {line}");
                    if !inside {
                        assert!(g.line(line).iter().all(|v| *v == C64::new(0.0, 0.0)));
                    }
                    for d in 0..nd {
                        assert_eq!(g.get(line, d, d).im, 0.0);
                    }
                }
                let over = most_coherent(g) - 0.95;
                assert!(
                    over < if nd == 2 { 1e-9 } else { 1e-3 },
                    "loop {l}: {over} over"
                );
            }
        }
    }
}

#[test]
fn every_control_comes_to_its_reference() {
    let mut cases = vec![badly_conditioned()];
    for (nc, nd) in [(3, 2), (6, 4), (12, 6)] {
        cases.push(ordinary(40 + nc as u64, nc, nd));
    }
    for s in &cases {
        for rate in [0.5, 0.0] {
            let cfg = BroydenConfig {
                learning_rate: rate,
                ..Default::default()
            };
            let run = closed_loop(&mut law(s, &cfg), s, 30);
            let (from, to) = (worst_db(s, &run.outputs[0].drive), worst_db(s, run.last()));
            println!(
                "{} x {}, learning {rate}: worst control {from:.2} dB, then {to:.3} dB",
                s.setup.controls, s.setup.drives
            );
            assert!(to < 0.5, "{to} dB");
        }
    }
}

/// A structure of four modes of damping `zeta` at 45 to 200 Hz, all times `at` (line spacing
/// 1 Hz).
fn modes(seed: u64, zeta: f64, (nc, nd): (usize, usize), at: f64) -> MatrixStack {
    let mut rng = Rng::new(seed);
    let shape: Vec<f64> = (0..4 * (nc + nd)).map(|_| rng.normal()).collect();
    let mut h = MatrixStack::zeros(256, nc, nd);
    for l in 0..256 {
        for c in 0..nc {
            for d in 0..nd {
                let mut v = C64::new(0.05, 0.02) * shape[c] * shape[2 * (nc + nd) + d];
                for (m, f) in [45.0, 90.0, 140.0, 200.0].iter().enumerate() {
                    let (r, k) = (l as f64 / (f * at), m * (nc + nd));
                    v += shape[k + c] * shape[k + nc + d] / C64::new(1.0 - r * r, 2.0 * zeta * r);
                }
                h.set(l, c, d, v);
            }
        }
    }
    h
}

#[test]
fn on_a_structure_of_modes_learning_costs_nothing_and_helps_out_of_reach() {
    let band = (20, 230);
    let mut cases = Vec::new();
    for zeta in [0.02, 0.005] {
        for reachable in [true, false] {
            for seed in 1..=4 {
                cases.push((zeta, reachable, seed, (6, 4), 0.0));
            }
            cases.push((zeta, reachable, 1, (12, 6), 0.0));
            cases.push((zeta, reachable, 1, (6, 4), 0.01));
            cases.push((zeta, reachable, 1, (12, 6), 0.01));
        }
    }
    for (zeta, reachable, seed, shape, eps) in cases {
        let mut s = Synthetic::with_plant(seed, modes(seed, zeta, shape, 1.0), band, eps);
        if reachable {
            s.setup.reference = reachable_reference(&s.plant, seed, band);
        }
        s.frf = perturbed(&s.plant, seed, 0.05);
        let run = |rate: f64| {
            let cfg = BroydenConfig {
                learning_rate: rate,
                ..Default::default()
            };
            rms_db(&s, closed_loop(&mut law(&s, &cfg), &s, 30).last())
        };
        let (with, without) = (run(0.5), run(0.0));
        println!(
            "damping {zeta}, structure {seed} {shape:?}, scatter {eps}, reachable \
                     {reachable}: {with:.4} dB with learning, {without:.4} dB without"
        );
        if reachable {
            assert!((with - without).abs() < 0.005, "{with} against {without}");
        } else {
            assert!(with < without - 0.5, "{with} against {without}");
        }
    }
}

#[test]
fn a_structure_that_softens_is_followed() {
    // The modes fall 4 percent, twice their half-power bandwidth, over loops 6 to 15 of 60. The
    // reference is what independent drives give on the structure as it was.
    let band = (20, 230);
    for size in [(4, 4), (6, 4)] {
        for eps in [0.0, 0.05] {
            let plant = modes(3, 0.02, size, 1.0);
            let reference = reachable_reference(&plant, 3, band);
            let frf = perturbed(&plant, 3, 0.05);
            let mut s = run_on(3, plant, frf, reference, band, eps);
            let mut run = |law: &mut dyn MimoControlLaw| -> [f64; 4] {
                let needs = law.needs().to_vec();
                s.plant = modes(3, 0.02, size, 1.0);
                let mut played = s.sysid_drive.clone();
                let mut y = s.sysid_response.clone();
                let mut errors = Vec::new();
                for l in 0..=60u64 {
                    let csd = cross(&s.plant, &played);
                    let inputs = s.inputs(&y, &played, &csd, l, &needs);
                    let out = if l == 0 {
                        law.seed(&inputs)
                    } else {
                        law.iterate(&inputs)
                    };
                    played = out.unwrap_or_else(|e| panic!("loop {l}: {e}")).drive;
                    let soft = 1.0 - 0.04 * (l.saturating_sub(5) as f64 / 10.0).min(1.0);
                    s.plant = modes(3, 0.02, size, soft);
                    errors.push(rms_db(&s, &played));
                    y = s.respond(&played, l + 1);
                }
                let worst = errors[6..].iter().copied().fold(0.0, f64::max);
                [errors[5], worst, errors[25], errors[60]]
            };
            println!("{size:?}, scatter {eps}: before, worst, loop 25, loop 60 (dB rms)");
            let setup = {
                let plant = modes(3, 0.02, size, 1.0);
                let reference = reachable_reference(&plant, 3, band);
                run_on(3, plant.clone(), plant, reference, band, 0.0).setup
            };
            let new = |rate: f64| {
                let cfg = BroydenConfig {
                    learning_rate: rate,
                    ..Default::default()
                };
                BroydenCongruenceLaw::new(&setup, &cfg).unwrap()
            };
            let learning = run(&mut new(0.5));
            let fixed = run(&mut new(0.0));
            let default = run(&mut PseudoInverseLaw::with_params(&setup, &[]).unwrap());
            let bands = run(&mut BandAverageLaw::with_params(&setup, &[]).unwrap());
            println!("  learning     {learning:.3?}\n  not learning {fixed:.3?}");
            println!("  default law  {default:.3?}\n  band average {bands:.3?}");
            // It gains while the structure moves and after, and ends nearest.
            for k in 1..4 {
                assert!(learning[k] < fixed[k]);
                assert!(learning[k] < default[k] && learning[k] < bands[k]);
            }
            assert!(learning[3] < learning[2] && learning[3] < 0.8);
        }
    }
}

// ---------------------------------------------------------------------------
// The limits
// ---------------------------------------------------------------------------

#[test]
fn no_correction_is_over_its_limits_and_the_reports_say_what_was_left() {
    let mut s = Synthetic::random(50, 5, 3, LINES);
    s.frf = perturbed(&s.plant, 50, 0.3);
    s.eps = 0.2;
    let (mut whole, mut short) = (0, 0);
    for (level, turn) in [(0.5, 2.0), (0.5, 30.0), (3.0, 2.0), (3.0, 30.0)] {
        let cfg = BroydenConfig {
            level_step_db: level,
            phase_step_deg: turn,
            ceiling_db: 20.0,
            ..Default::default()
        };
        let run = closed_loop(&mut law(&s, &cfg), &s, 10);
        for l in 1..run.outputs.len() {
            let (old, new) = (&run.outputs[l - 1].drive, &run.outputs[l].drive);
            let kept = run.per_line(l, "kept_step");
            assert!(run.per_line(l, "turned_down_db").iter().all(|v| *v == 0.0));
            let (before, after) = (congruence(&s.frf, old), congruence(&s.frf, new));
            for k in s.setup.band.0..s.setup.band.1 {
                let most = level * (1.0 + 1e-9);
                for d in 0..3 {
                    let change = db(new.get(k, d, d).re / old.get(k, d, d).re).abs();
                    assert!(change <= most, "{change} dB");
                }
                for c in 0..5 {
                    let change = db(after.get(k, c, c).re / before.get(k, c, c).re).abs();
                    assert!(change <= most, "{change} dB");
                }
                // Two drives turned against each other by at most the limit each.
                for (i, j) in [(0, 1), (0, 2), (1, 2)] {
                    let turned = (new.get(k, i, j) / old.get(k, i, j)).arg().abs();
                    assert!(turned <= 2.0 * f64::to_radians(turn) * (1.0 + 1e-9));
                }
                if kept[k] == 1.0 {
                    whole += 1;
                } else {
                    assert!(kept[k] > 0.0 && kept[k] < 1.0);
                    short += 1;
                }
            }
        }
    }
    println!("{whole} corrections whole, {short} shortened");
    assert!(whole > 100 && short > 100);
}

#[test]
fn a_correction_is_the_solution_times_every_factor_reported() {
    // One line stands ten times over the rest.
    let mut s = ordinary(51, 4, 3);
    for h in [&mut s.plant, &mut s.frf] {
        h.line_mut(40).iter_mut().for_each(|v| *v *= 10.0);
    }
    let gains = |cfg: &BroydenConfig| {
        let mut law = law(&s, cfg);
        let g = first(&mut law, &s);
        let mut y = congruence(&s.plant, &g);
        let mut rng = Rng::new(52);
        let by: Vec<f64> = (0..LINES * 4)
            .map(|_| 10f64.powf(0.2 * rng.normal()))
            .collect();
        y.diagonal_congruence(&by).unwrap();
        let out = call(&mut law, &s, &y, &g, 1);
        let mut x = Vec::new();
        for l in BAND.0..BAND.1 {
            for d in 0..3 {
                x.push(0.5 * (out.drive.get(l, d, d).re / g.get(l, d, d).re).ln());
            }
        }
        (x, per_line(&out, "kept_step"), per_line(&out, "peak_step"))
    };
    let (whole, kept, _) = gains(&BroydenConfig {
        convergence: 0.1,
        peak_slowing: 0.0,
        ..plain()
    });
    assert!(kept.iter().all(|v| *v == 1.0));
    let (x, kept, peak) = gains(&BroydenConfig {
        convergence: 0.8,
        level_step_db: 1.5,
        first_drive_cut_db: 0.0,
        ceiling_db: 20.0,
        ..Default::default()
    });
    assert!(peak[40] < 0.4, "{}", peak[40]);
    assert!(kept[BAND.0..BAND.1].iter().filter(|v| **v < 1.0).count() > 10);
    for (i, (x, whole)) in x.iter().zip(&whole).enumerate() {
        let l = BAND.0 + i / 3;
        let want = whole / 0.1 * 0.8 * peak[l] * kept[l];
        assert!((x - want).abs() < 1e-13, "line {l}: {x} against {want}");
    }
}

#[test]
fn a_line_far_over_is_at_the_ceiling_after_one_loop() {
    // The structure answers 20 dB more than the estimate says.
    let mut s = ordinary(53, 4, 3);
    s.eps = 0.0;
    s.frf = scaled(&s.plant, C64::new(0.1, 0.0));
    let cfg = BroydenConfig {
        ceiling_db: 6.0,
        first_drive_cut_db: 0.0,
        ..Default::default()
    };
    let free = BroydenConfig {
        ceiling_db: 20.0,
        ..cfg.clone()
    };
    let (mut held, mut other) = (law(&s, &cfg), law(&s, &free));
    let g = first(&mut held, &s);
    first(&mut other, &s);
    let y = congruence(&s.plant, &g);
    let (a, b) = (
        call(&mut held, &s, &y, &g, 1),
        call(&mut other, &s, &y, &g, 1),
    );
    let (down, less) = (
        per_line(&a, "turned_down_db"),
        per_line(&b, "turned_down_db"),
    );
    // An error of level alone is one gain for all, whose expected effect is exact.
    let expected = congruence(&s.plant, &a.drive);
    for l in BAND.0..BAND.1 {
        assert_eq!(less[l], 0.0);
        assert!(
            (down[l] - (20.0 - 3.0 - 6.0)).abs() < 1e-9,
            "{} dB",
            down[l]
        );
        let worst = (0..4)
            .map(|c| expected.get(l, c, c).re / s.setup.reference.get(l, c, c).re)
            .fold(0.0f64, f64::max);
        assert!((worst / 10f64.powf(0.6) - 1.0).abs() < 1e-12, "{worst}");
        for (p, q) in a.drive.line(l).iter().zip(b.drive.line(l)) {
            assert!((p - q * 10f64.powf(-0.1 * down[l])).norm() < 1e-15 * b.drive.trace(l));
        }
    }
    // The next loop corrects the reduced drive: again at most the limit away from it.
    let y = congruence(&s.plant, &a.drive);
    let c = call(&mut held, &s, &y, &a.drive, 2);
    let peak = per_line(&c, "peak_step");
    assert_eq!(scalar(&c, "lines_off_command"), 0.0);
    assert!(per_line(&c, "learned")[BAND.0..BAND.1]
        .iter()
        .all(|v| *v == 1.0));
    for l in BAND.0..BAND.1 {
        for d in 0..3 {
            // Half of the 6 dB that are left, slowed at a peak.
            let change = db(c.drive.get(l, d, d).re / a.drive.get(l, d, d).re);
            assert!((change + 3.0 * peak[l]).abs() < 4.3e-12, "{change} dB");
        }
    }
}

// ---------------------------------------------------------------------------
// Readings and structures that cannot be used
// ---------------------------------------------------------------------------

#[test]
fn a_control_with_no_reading_is_left_out_and_the_others_go_on() {
    let s = ordinary(60, 4, 2);
    let run = |value: f64, coherence: f64| {
        let mut s2 = ordinary(60, 4, 2);
        for l in 0..LINES {
            s2.coherence[l * 4 + 1] = coherence;
        }
        let mut law = law(&s2, &full_level());
        let mut g = first(&mut law, &s2);
        let mut drives = Vec::new();
        for l in 1..5 {
            let mut y = s2.respond(&g, l);
            for k in BAND.0..BAND.1 {
                read_as(&mut y, k, 1, value);
            }
            g = call(&mut law, &s2, &y, &g, l).drive;
            assert!(g.is_finite());
            drives.push(g.clone());
        }
        drives
    };
    let silent = run(0.0, 0.98);
    for other in [
        run(-1.0, 0.98),
        run(f64::NAN, 0.98),
        run(f64::INFINITY, 0.98),
    ] {
        for (a, b) in silent.iter().zip(&other) {
            assert_eq!(a.data(), b.data());
        }
    }
    // As a control that says nothing about the drives, reading right.
    let rest = |g: &HermitianStack| {
        let y = congruence(&s.plant, g);
        let mut worst = 0.0f64;
        for l in BAND.0..BAND.1 {
            for c in [0, 2, 3] {
                worst = worst.max(db(y.get(l, c, c).re / s.setup.reference.get(l, c, c).re).abs());
            }
        }
        worst
    };
    println!("the rest are at most {:.2} dB off", rest(&silent[3]));
    assert!(rest(&silent[3]) < 0.6);
    // An undefined coherence is no weight.
    let (a, b) = (run(0.01, f64::NAN), run(0.01, 0.0));
    assert_eq!(a[3].data(), b[3].data());
}

#[test]
fn a_dead_sensor_is_still_held_under_the_ceiling_by_the_frequency_response() {
    // Its reference is 60 dB under the others', so what they need is far too much for it.
    let mut s = ordinary(61, 3, 2);
    s.eps = 0.0;
    s.frf = s.plant.clone();
    let by: Vec<f64> = (0..LINES * 3)
        .map(|k| if k % 3 == 2 { 1e-6 } else { 1.0 })
        .collect();
    s.setup.reference.diagonal_congruence(&by).unwrap();
    let mut law = law(&s, &BroydenConfig::default());
    let mut g = first(&mut law, &s);
    let mut reached = 0;
    for l in 1..6 {
        let mut y = congruence(&s.plant, &g);
        for k in BAND.0..BAND.1 {
            read_as(&mut y, k, 2, f64::NAN);
        }
        let out = call(&mut law, &s, &y, &g, l);
        g = out.drive.clone();
        let z = congruence(&s.frf, &g);
        for k in BAND.0..BAND.1 {
            let over = db(z.get(k, 2, 2).re / s.setup.reference.get(k, 2, 2).re);
            // 4.3e-9 dB is a ratio of 1e-9.
            assert!(over < 12.0 + 4.3e-9, "line {k}: {over} dB");
            reached += usize::from(over > 12.0 - 4.3e-9);
        }
    }
    assert!(reached > 0);
}

#[test]
fn a_drive_no_sensor_answers_for_is_never_raised() {
    // Drive 3 moves only controls 3 and 4, and those read nothing. Controls 1 and 2 ask for 10 dB
    // more than the estimate gives them.
    let mut s = ordinary(66, 4, 3);
    for l in 0..LINES {
        for (c, d) in [(0, 2), (1, 2), (2, 0), (2, 1), (3, 0), (3, 1)] {
            s.frf.set(l, c, d, C64::new(0.0, 0.0));
        }
    }
    s.plant = s.frf.clone();
    s.plant
        .data_mut()
        .iter_mut()
        .for_each(|h| *h *= 0.1f64.sqrt());
    for value in [0.0, f64::NAN] {
        let mut law = law(&s, &BroydenConfig::default());
        let start = first(&mut law, &s);
        let mut g = start.clone();
        for l in 1..20 {
            let mut y = s.respond(&g, l);
            for k in BAND.0..BAND.1 {
                read_as(&mut y, k, 2, value);
                read_as(&mut y, k, 3, value);
            }
            g = call(&mut law, &s, &y, &g, l).drive;
        }
        for k in BAND.0..BAND.1 {
            let up = |d: usize| db(g.get(k, d, d).re / start.get(k, d, d).re);
            assert!(up(2) <= 1e-9, "line {k}: {} dB", up(2));
            assert!(up(0) + up(1) > 5.0, "line {k}: {} and {} dB", up(0), up(1));
        }
    }
}

#[test]
fn a_drive_hardly_read_hardly_rises_in_a_loop() {
    // Drive 3 moves controls 1 and 2, which are read, 20 dB less than controls 3 and 4, which are
    // not. All read 10 dB under their references.
    let mut s = ordinary(68, 4, 3);
    for l in 0..LINES {
        for c in 0..4 {
            for d in 0..3 {
                let near = (c < 2) == (d < 2);
                let phase = (l * (c + 1) + 2 * c * d) as f64;
                let size = if near {
                    1.0 + 0.2 * (c ^ d) as f64
                } else {
                    0.1
                };
                s.frf.set(l, c, d, C64::from_polar(size, phase));
            }
        }
    }
    let mut law = law(&s, &BroydenConfig::default());
    let start = first(&mut law, &s);
    let mut y = s.setup.reference.clone();
    y.scale_lines(&[0.1; LINES]).unwrap();
    for k in BAND.0..BAND.1 {
        read_as(&mut y, k, 2, 0.0);
        read_as(&mut y, k, 3, 0.0);
    }
    let out = call(&mut law, &s, &y, &start, 1);
    for k in BAND.0..BAND.1 {
        let up = |d: usize| db(out.drive.get(k, d, d).re / start.get(k, d, d).re);
        let (blind, others) = (up(2), up(0).max(up(1)));
        assert!(
            others > 1.0 && blind.abs() < 0.2 * others,
            "line {k}: {blind}, {others}"
        );
    }
}

#[test]
fn with_a_dead_sensor_among_others_the_drives_rise_together() {
    // The structure answers 10 dB less than the estimate says, everywhere alike. The common gain
    // puts that right for every control, the ones with a dead sensor included.
    for (nc, nd, dead) in [(4, 3, 1), (6, 4, 2), (4, 4, 1)] {
        let mut s = ordinary(67, nc, nd);
        s.eps = 0.0;
        s.plant = scaled(&s.frf, C64::new(0.1f64.sqrt(), 0.0));
        s.setup.reference = congruence(&s.frf, &{
            let hp = pinv(&s.frf, Regularization::Truncated { rcond: 1e-6 })
                .unwrap()
                .0;
            congruence(&hp, &s.setup.reference)
        });
        let mut law = law(&s, &full_level());
        let start = first(&mut law, &s);
        let mut g = start.clone();
        for l in 1..40 {
            let mut y = congruence(&s.plant, &g);
            for k in BAND.0..BAND.1 {
                for c in 0..dead {
                    read_as(&mut y, k, c, 0.0);
                }
            }
            g = call(&mut law, &s, &y, &g, l).drive;
        }
        let (mut held_back, mut worst) = (0, 0.0f64);
        let y = congruence(&s.plant, &g);
        for k in BAND.0..BAND.1 {
            let up: Vec<f64> = (0..nd)
                .map(|d| db(g.get(k, d, d).re / start.get(k, d, d).re))
                .collect();
            if up.iter().any(|v| (v - 10.0).abs() > 0.01) {
                // A drive that hardly moves the controls read.
                held_back += 1;
                continue;
            }
            for c in 0..nc {
                worst = worst.max(db(y.get(k, c, c).re / s.setup.reference.get(k, c, c).re).abs());
            }
        }
        println!("{nc} x {nd}, {dead} dead: {held_back} lines held back, {worst:.4} dB");
        assert!(held_back <= 5 && worst < 0.01, "{held_back} {worst}");
    }
}

#[test]
fn with_nothing_to_read_the_drive_stays() {
    let s = ordinary(62, 3, 2);
    let mut law = law(&s, &BroydenConfig::default());
    let mut g = first(&mut law, &s);
    for l in 1..4 {
        let mut y = s.respond(&g, l);
        for c in 0..3 {
            read_as(&mut y, 30, c, f64::NAN);
        }
        let new = call(&mut law, &s, &y, &g, l).drive;
        assert_eq!(new.line(30), g.line(30));
        assert_ne!(new.line(31), g.line(31));
        g = new;
    }
}

#[test]
fn an_unspecified_control_or_line_and_a_dead_row_or_column_are_defined() {
    let mut s = ordinary(63, 4, 3);
    let zero = C64::new(0.0, 0.0);
    for r in 0..4 {
        for c in r..4 {
            s.setup.reference.set(20, r, c, zero);
            if r == 1 || c == 1 {
                s.setup.reference.set(25, r, c, zero);
            }
        }
    }
    for h in [&mut s.plant, &mut s.frf] {
        for d in 0..3 {
            h.set(30, 2, d, zero);
        }
        for c in 0..4 {
            h.set(35, c, 1, zero);
        }
    }
    let run = closed_loop(&mut law(&s, &BroydenConfig::default()), &s, 20);
    for g in run.drives() {
        assert!(g.is_finite() && worst_eigen_ratio(g) > -1e-9);
        assert!(
            g.line(20).iter().all(|v| *v == zero),
            "nothing specified, nothing driven"
        );
        // The drive that moves nothing has no power but rounding, and never gets any.
        assert!(g.get(35, 1, 1).re < 1e-20 * g.trace(35));
    }
    let y = congruence(&s.plant, run.last());
    for (l, skip) in [(25, 1), (30, 2)] {
        for c in (0..4).filter(|c| *c != skip) {
            let off = db(y.get(l, c, c).re / s.setup.reference.get(l, c, c).re);
            assert!(off.abs() < 1.5, "line {l}, control {c}: {off} dB");
        }
    }
    // A drive that has power and moves nothing keeps its gain to the last bit, whether the line
    // has to rise or to fall.
    let cfg = BroydenConfig {
        ceiling_db: 20.0,
        ..Default::default()
    };
    for (level, rises) in [(0.4, true), (2.5, false)] {
        let mut law = law(&s, &cfg);
        let g = first(&mut law, &s);
        let mut played = g.clone();
        let own = g.get(35, 0, 0).re;
        played.set(35, 1, 1, C64::new(own, 0.0));
        played.set(35, 0, 1, C64::new(0.1 * own, 0.2 * own));
        let mut y = s.setup.reference.clone();
        let by: Vec<f64> = (0..LINES * 4)
            .map(|k| level * (1.0 + 0.1 * (k % 4) as f64))
            .collect();
        y.diagonal_congruence(&by).unwrap();
        let out = call(&mut law, &s, &y, &played, 1);
        assert_eq!(scalar(&out, "lines_off_command"), 1.0);
        assert_eq!(per_line(&out, "turned_down_db")[35], 0.0);
        assert_eq!(out.drive.get(35, 1, 1), played.get(35, 1, 1));
        let other = out.drive.get(35, 0, 0).re / played.get(35, 0, 0).re;
        assert_eq!(other > 1.0, rises, "{other}");
    }

    // A drive played on the line with nothing specified is not taken over from the controller.
    let cfg = BroydenConfig {
        corrected_drive: "played".into(),
        ..cfg
    };
    let mut law = self::law(&s, &cfg);
    let mut played = first(&mut law, &s);
    for d in 0..3 {
        played.set(20, d, d, C64::new(1.0, 0.0));
    }
    let y = s.respond(&played, 1);
    let out = call(&mut law, &s, &y, &played, 1);
    assert_eq!(scalar(&out, "band_from_played"), 1.0);
    assert!(out.drive.line(20).iter().all(|v| *v == zero));
}

// ---------------------------------------------------------------------------
// What was played
// ---------------------------------------------------------------------------

#[test]
fn a_drive_played_low_is_corrected_from_what_was_played() {
    let s = ordinary(70, 4, 3);
    for (tolerance, takes_played) in [(1.9, true), (2.1, false)] {
        let cfg = BroydenConfig {
            played_tolerance_db: tolerance,
            ..Default::default()
        };
        let mut law = law(&s, &cfg);
        let g = first(&mut law, &s);
        let mut played = g.clone();
        played.scale_lines(&[10f64.powf(-0.2); LINES]).unwrap();
        // Nothing can be read, so the drive returned is the one the correction started from.
        let mut y = s.respond(&played, 1);
        for l in BAND.0..BAND.1 {
            for c in 0..4 {
                read_as(&mut y, l, c, f64::NAN);
            }
        }
        let out = call(&mut law, &s, &y, &played, 1);
        let base = if takes_played { &played } else { &g };
        assert_eq!(out.drive.data(), base.data());
        let band = (BAND.1 - BAND.0) as f64;
        assert_eq!(scalar(&out, "band_from_played"), f64::from(takes_played));
        assert_eq!(
            scalar(&out, "lines_off_command"),
            if takes_played { band } else { 0.0 }
        );
    }
    // Or always, when it is asked for.
    let cfg = BroydenConfig {
        corrected_drive: "played".into(),
        ..Default::default()
    };
    let mut law = law(&s, &cfg);
    let mut played = first(&mut law, &s);
    played.scale_lines(&[0.99; LINES]).unwrap();
    let nothing = HermitianStack::zeros(LINES, 4);
    let out = call(&mut law, &s, &nothing, &played, 1);
    assert_eq!(out.drive.data(), played.data());
}

#[test]
fn lines_kept_low_by_the_controller_come_back_no_louder() {
    // On several structures: with a wider tolerance some of them pass by chance.
    for seed in [71, 901, 902, 903, 904, 905, 906, 907, 908, 909] {
        let s = ordinary(seed, 4, 3);
        let held = 30..35usize;
        let cfg = BroydenConfig::default();
        let run = |hold: bool| {
            let mut law = law(&s, &cfg);
            let mut command = first(&mut law, &s);
            let mut limit: Option<HermitianStack> = None;
            let mut out = Vec::new();
            for l in 1..=30u64 {
                // From loop 10 to 19 the controller plays five lines 10 dB under what they need.
                let mut played = command.clone();
                if hold && (10..20).contains(&l) {
                    let fixed = limit.get_or_insert_with(|| {
                        let mut g = command.clone();
                        g.scale_lines(&[0.1; LINES]).unwrap();
                        g
                    });
                    for k in held.clone() {
                        for r in 0..3 {
                            for c in r..3 {
                                played.set(k, r, c, fixed.get(k, r, c));
                            }
                        }
                    }
                }
                let step = call(&mut law, &s, &s.respond(&played, l), &played, l);
                let off = scalar(&step, "lines_off_command");
                assert_eq!(scalar(&step, "band_from_played"), 0.0);
                if hold && (10..20).contains(&l) {
                    assert_eq!(off, 5.0, "loop {l}");
                    for k in held.clone() {
                        let apart = db(step.drive.trace(k) / played.trace(k)).abs();
                        assert!(apart <= 1.0 + 3.0 + 1e-9, "loop {l}, line {k}: {apart} dB");
                    }
                } else {
                    assert_eq!(off, 0.0, "loop {l}");
                }
                command = step.drive;
                out.push(congruence(&s.plant, &played));
            }
            out
        };
        let (free, limited) = (run(false), run(true));
        let over = |y: &HermitianStack, k: usize| {
            (0..4)
                .map(|c| db(y.get(k, c, c).re / s.setup.reference.get(k, c, c).re))
                .fold(f64::MIN, f64::max)
        };
        let mut worst = f64::MIN;
        for k in BAND.0..BAND.1 {
            for (l, (a, b)) in free.iter().zip(&limited).enumerate() {
                if held.contains(&k) {
                    // Loops 20 and on are played as commanded again.
                    if l >= 19 {
                        worst = worst.max(over(b, k) - over(&limited[8], k));
                    }
                } else {
                    assert_eq!(a.line(k), b.line(k), "loop {l}, line {k}");
                }
            }
        }
        println!("released lines rise at most {worst:.2} dB over where they were");
        assert!(worst < 1.0, "{worst} dB");
    }
}

// ---------------------------------------------------------------------------
// The floor
// ---------------------------------------------------------------------------

#[test]
fn the_units_of_the_sensors_change_nothing() {
    let plain = ordinary(80, 4, 3);
    let base = closed_loop(&mut law(&plain, &BroydenConfig::default()), &plain, 12);
    for by in [1e-4, 1e-2, 1e2, 1e4] {
        let mut s = ordinary(80, 4, 3);
        for h in [&mut s.plant, &mut s.frf] {
            h.data_mut().iter_mut().for_each(|v| *v *= by);
        }
        let run = closed_loop(&mut law(&s, &BroydenConfig::default()), &s, 12);
        for (l, (a, b)) in run.drives().zip(base.drives()).enumerate() {
            assert!(run.per_line(l, "at_floor").iter().all(|v| *v == 0.0));
            let mut a = a.clone();
            a.scale_lines(&[by * by; LINES]).unwrap();
            let (y, z) = (congruence(&plain.plant, &a), congruence(&plain.plant, b));
            for k in BAND.0..BAND.1 {
                assert!(line_rel(&a, b, k) < 1e-9, "x {by}, loop {l}, line {k}");
                for c in 0..4 {
                    assert!(db(y.get(k, c, c).re / z.get(k, c, c).re).abs() < 1e-9);
                }
            }
        }
    }
}

/// The floor on each line's drive power: a millionth of the first drive through an inverse cut
/// off at a hundredth.
fn floors(s: &Synthetic) -> Vec<f64> {
    let hp = pinv(&s.frf, Regularization::Truncated { rcond: 1e-2 })
        .unwrap()
        .0;
    let g = congruence(&hp, &s.setup.reference);
    (0..LINES).map(|l| 1e-6 * g.trace(l)).collect()
}

#[test]
fn a_reading_that_never_comes_down_takes_its_line_to_the_floor_and_no_further() {
    let s = ordinary(81, 4, 3);
    let floor = floors(&s);
    let mut law = law(&s, &BroydenConfig::default());
    let mut g = first(&mut law, &s);
    for l in 1..60 {
        let mut y = s.respond(&g, l);
        let scatter = y.get(30, 2, 2).re / congruence(&s.plant, &g).get(30, 2, 2).re;
        read_as(
            &mut y,
            30,
            2,
            10.0 * scatter * s.setup.reference.get(30, 2, 2).re,
        );
        let out = call(&mut law, &s, &y, &g, l);
        g = out.drive.clone();
        assert!(g.trace(30) >= floor[30] * (1.0 - 1e-12), "loop {l}");
        if l > 40 {
            assert_eq!(per_line(&out, "at_floor")[30], 1.0);
            assert!((g.trace(30) / floor[30] - 1.0).abs() < 1e-9);
        }
        assert_eq!(
            per_line(&out, "at_floor").iter().sum::<f64>(),
            per_line(&out, "at_floor")[30]
        );
    }
}

#[test]
fn after_four_hundred_loops_at_the_floor_a_line_comes_back_at_the_limit() {
    let s = ordinary(82, 4, 3);
    let floor = floors(&s);
    let stuck = 25..28usize;
    let run = |fault: bool, loops: u64, cfg: &BroydenConfig| {
        let mut law = law(&s, cfg);
        let mut g = first(&mut law, &s);
        let mut out = vec![g.clone()];
        for l in 1..=loops {
            let mut y = s.respond(&g, l);
            if fault && l <= 400 {
                for k in stuck.clone() {
                    let y1 = y.get(k, 1, 1).re.max(s.setup.reference.get(k, 1, 1).re);
                    read_as(&mut y, k, 1, 1e4 * y1);
                }
            }
            let step = call(&mut law, &s, &y, &g, l);
            assert!(step.drive.is_finite());
            for d in &step.diagnostics {
                let finite = match &d.data {
                    DiagnosticData::Scalar(v) => v.is_finite(),
                    DiagnosticData::PerLine(v)
                    | DiagnosticData::PerControlLine(v)
                    | DiagnosticData::PerDriveLine(v) => v.iter().all(|v| v.is_finite()),
                };
                assert!(finite, "loop {l}: {}", d.key);
            }
            g = step.drive;
            out.push(g.clone());
        }
        out
    };
    // What was learned from the stuck reading fades by the share from the frequency response, so with
    // half the share the way back is longer.
    for (share, most) in [(0.1, 2.0), (0.05, 4.0)] {
        let cfg = BroydenConfig {
            model_share: share,
            ..Default::default()
        };
        // What the way up needs at 3 dB a loop, for the line that has to climb furthest.
        let (free, faulty) = (run(false, 480, &cfg), run(true, 480, &cfg));
        let climb = stuck
            .clone()
            .map(|k| db(free[480].trace(k) / floor[k]) / 3.0)
            .fold(0.0f64, f64::max);
        let mut back = 0;
        for l in 1..=480usize {
            for k in BAND.0..BAND.1 {
                let (g, was, free) = (&faulty[l], &faulty[l - 1], &free[l]);
                if !stuck.contains(&k) {
                    assert_eq!(g.line(k), free.line(k), "loop {l}, line {k}");
                } else if (380..=400).contains(&l) {
                    assert!((g.trace(k) / floor[k] - 1.0).abs() < 1e-9, "at the floor");
                } else if l > 400 {
                    let rise = db(g.trace(k) / was.trace(k));
                    assert!(rise < 3.0 + 1e-9, "loop {l}: {rise} dB");
                    let y = congruence(&s.plant, g);
                    let z = congruence(&s.plant, free);
                    let apart = (0..4)
                        .map(|c| db(y.get(k, c, c).re / z.get(k, c, c).re).abs())
                        .fold(0.0f64, f64::max);
                    if apart > 2.0 {
                        back = back.max(l - 400);
                    }
                }
            }
        }
        println!(
            "share {share}: back within 2 dB after {back} loops; the limit alone takes {climb:.1}"
        );
        assert!((back as f64) < most * climb, "{back} loops against {climb}");
    }
}

#[test]
fn a_badly_conditioned_structure_has_a_floor_that_does_not_matter() {
    // Singular values over six decades and references out of reach.
    let h = plant_with_singular_values(83, 5, 4, LINES, &[1.0, 1e-2, 1e-4, 1e-6]);
    let mut s = Synthetic::with_plant(83, h, BAND, 0.0);
    // An error of each sensor's gain and phase leaves the estimate its six decades; one of every
    // element would fill in the small singular values.
    let mut rng = Rng::new(84);
    for l in 0..LINES {
        for c in 0..5 {
            let by = C64::new(1.0, 0.0) + rng.cnormal() * 0.01;
            for d in 0..4 {
                let v = s.plant.get(l, c, d);
                s.frf.set(l, c, d, v * by);
            }
        }
    }
    let small = pinv(&s.frf, Regularization::Truncated { rcond: 1e-9 })
        .unwrap()
        .0;
    for l in BAND.0..BAND.1 {
        let size = small.line(l).iter().map(|v| v.norm_sqr()).sum::<f64>();
        assert!(size.sqrt() > 1e5, "line {l}: the smallest is not there");
    }
    let floor = floors(&s);
    for (kind, amount) in [
        ("truncated", 1e-3),
        ("tikhonov", 1e-6),
        ("tikhonov", 0.01),
        ("none", 1e-3),
    ] {
        let cfg = BroydenConfig {
            regularization: kind.into(),
            regularization_amount: amount,
            ..Default::default()
        };
        let run = closed_loop(&mut law(&s, &cfg), &s, 30);
        for l in 0..=30 {
            assert!(
                run.per_line(l, "at_floor").iter().all(|v| *v == 0.0),
                "{kind}, loop {l}"
            );
        }
        let g = &run.outputs[0].drive;
        let y = congruence(&s.frf, g);
        for k in BAND.0..BAND.1 {
            assert!(g.trace(k) >= floor[k]);
            // The most a drive of the floor's power can cause is along the strongest direction.
            let h: Vec<C64> = s.frf.line(k).to_vec();
            let size: f64 = h.iter().map(|v| v.norm_sqr()).sum();
            let most = floor[k] * size / s.setup.reference.trace(k);
            assert!(most <= 1e-2 * (1.0 + 1e-3) && db(most) < -10.0, "{most}");
            assert!(y.trace(k).is_finite());
        }
    }
}

#[test]
fn one_wild_estimate_raises_nothing_and_leaves_the_other_lines_alone() {
    let s = ordinary(84, 4, 3);
    for by in [1e-5, 1e-6] {
        for slowing in [0.25, 0.0] {
            let cfg = BroydenConfig {
                peak_slowing: slowing,
                ..Default::default()
            };
            let run = |fault: bool| {
                let mut law = law(&s, &cfg);
                let mut g = first(&mut law, &s);
                let mut wild = ordinary(84, 4, 3);
                for k in 30..35 {
                    wild.frf.line_mut(k).iter_mut().for_each(|v| *v *= by);
                }
                let mut out = Vec::new();
                for l in 1..6 {
                    let y = s.respond(&g, l);
                    let with = if fault && l == 3 { &wild } else { &s };
                    let step = call(&mut law, with, &y, &g, l);
                    assert!(per_line(&step, "at_floor").iter().all(|v| *v == 0.0));
                    g = step.drive.clone();
                    out.push(step.drive);
                }
                out
            };
            let (a, b) = (run(false), run(true));
            for k in BAND.0..BAND.1 {
                for l in 0..3 {
                    if (30..35).contains(&k) && slowing == 0.0 {
                        for d in 0..3 {
                            let apart = db(b[l].get(k, d, d).re / a[l].get(k, d, d).re);
                            assert!(apart.abs() < 1e-9, "loop {l}, line {k}: {apart} dB");
                        }
                    } else if slowing == 0.0 {
                        assert_eq!(a[l].line(k), b[l].line(k));
                    }
                }
            }
        }
    }
}

// ---------------------------------------------------------------------------
// Calls that fail
// ---------------------------------------------------------------------------

#[test]
fn what_cannot_be_worked_with_is_refused_by_name() {
    let s = ordinary(90, 3, 2);
    let refused = |r: Result<MimoLoopOutputs, hertzforge_sdm::law::LawError>, word: &str| {
        let e = r.err().unwrap_or_else(|| panic!("{word} was not refused"));
        assert!(e.0.contains(word), "{}", e.0);
    };
    let mut one = law(&s, &BroydenConfig::default());
    refused(
        try_call(&mut one, &s, &s.sysid_response, &s.sysid_drive, 1),
        "before seed",
    );
    let g = first(&mut one, &s);
    let y = s.respond(&g, 1);
    let csd = cross(&s.plant, &g);
    refused(one.iterate(&s.inputs(&y, &g, &csd, 1, &[])), "last drive");
    let mut bad = ordinary(90, 3, 2);
    bad.frf.set(40, 1, 1, C64::new(0.0, f64::INFINITY));
    refused(try_call(&mut one, &bad, &y, &g, 1), "line 40");
    refused(try_call(&mut one, &bad, &y, &g, 0), "line 40");
    // Outside the band it does not matter.
    let mut edge = ordinary(90, 3, 2);
    edge.frf.set(60, 1, 1, C64::new(f64::NAN, 0.0));
    try_call(&mut one, &edge, &y, &g, 1).unwrap();
    let mut played = g.clone();
    played.scale_lines(&[100.0; LINES]).unwrap();
    played.set(41, 0, 1, C64::new(f64::NAN, 0.0));
    refused(try_call(&mut one, &s, &y, &played, 2), "line 41");
    refused(try_call(&mut one, &s, &g, &g, 2), "response");
    refused(try_call(&mut one, &s, &y, &y, 2), "last drive");

    type Change = fn(&mut BroydenConfig);
    let wrong: [(&str, Change); 6] = [
        ("damping", |c| c.damping = 0.0),
        ("level_step_db", |c| c.level_step_db = f64::NAN),
        ("most_correlation", |c| c.most_correlation = 1.01),
        ("model_share", |c| c.model_share = -0.1),
        ("corrected_drive", |c| c.corrected_drive = "other".into()),
        ("regularization", |c| c.regularization = "other".into()),
    ];
    for (key, change) in wrong {
        let mut cfg = BroydenConfig::default();
        change(&mut cfg);
        let e = BroydenCongruenceLaw::new(&s.setup, &cfg).err().expect(key);
        assert!(e.0.contains(key), "{key}: {}", e.0);
    }
}

#[test]
fn after_a_refused_call_the_law_goes_on_as_if_it_had_not_been_made() {
    let s = ordinary(91, 4, 3);
    let mut bad = ordinary(91, 4, 3);
    bad.frf.set(BAND.1 - 1, 3, 2, C64::new(f64::NAN, 0.0));
    // Finite, but so large that the first drive is not on the last line.
    let mut huge = ordinary(91, 4, 3);
    huge.frf
        .line_mut(BAND.1 - 1)
        .iter_mut()
        .for_each(|v| *v *= 1e-200);
    let (mut one, mut two) = (
        law(&s, &BroydenConfig::default()),
        law(&s, &BroydenConfig::default()),
    );
    let mut g = first(&mut one, &s);
    first(&mut two, &s);
    for l in 1..8 {
        let y = s.respond(&g, l);
        let mut loud = g.clone();
        loud.scale_lines(&[100.0; LINES]).unwrap();
        for with in [&bad, &huge] {
            assert!(
                try_call(&mut two, with, &y, &loud, 0).is_err(),
                "a new first drive"
            );
        }
        assert!(try_call(&mut two, &bad, &y, &loud, l).is_err());
        let (a, b) = (call(&mut one, &s, &y, &g, l), call(&mut two, &s, &y, &g, l));
        assert_eq!(a.drive.data(), b.drive.data(), "loop {l}");
        assert_eq!(
            format!("{:?}", a.diagnostics),
            format!("{:?}", b.diagnostics)
        );
        g = a.drive;
    }
}
