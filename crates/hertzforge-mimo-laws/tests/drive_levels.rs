//! The refinements of the independent and nearly independent drive laws: the fit relative to the
//! reference, the solve with no level below zero, the lines independent drives meet exactly, the
//! level match and the law with no feedback. `independent.rs` tests the published methods.
//!
//! The levels are checked against a second working ([`levels`]): the normal equations by
//! elimination, and for the bound every set of drives at zero tried in turn.

// Index loops over lines and channels mirror the matrix algebra they check.
#![allow(clippy::needless_range_loop)]

mod common;

use common::*;
use hertzforge_mimo_laws::{
    BuiltinMimoLaw, IndependentDrivesLaw, NearlyIndependentLaw, ParamVal, PseudoInverseLaw,
};
use hertzforge_sdm::law::{LawError, MimoControlLaw, MimoInput, MimoLoopOutputs};
use hertzforge_sdm::linalg::{pinv, Regularization};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

const LINES: usize = 64;
const BAND: (usize, usize) = (8, 56);
const NEEDS: [MimoInput; 1] = [MimoInput::LastDrive];
const ZERO: C64 = C64::new(0.0, 0.0);

type Params<'a> = Vec<(&'a str, ParamVal)>;

fn on(v: bool) -> ParamVal {
    ParamVal::Toggle(v)
}

fn num(v: f64) -> ParamVal {
    ParamVal::Number(v)
}

fn independent(s: &Synthetic, params: &Params) -> IndependentDrivesLaw {
    IndependentDrivesLaw::with_params(&s.setup, params).expect("the law")
}

fn nearly(s: &Synthetic, params: &Params) -> NearlyIndependentLaw {
    NearlyIndependentLaw::with_params(&s.setup, params).expect("the law")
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

fn try_call(
    law: &mut dyn MimoControlLaw,
    s: &Synthetic,
    response: &HermitianStack,
    played: &HermitianStack,
    l: u64,
) -> Result<MimoLoopOutputs, LawError> {
    let csd = cross(&s.plant, played);
    let inputs = s.inputs(response, played, &csd, l, &NEEDS);
    if l == 0 {
        law.seed(&inputs)
    } else {
        law.iterate(&inputs)
    }
}

fn call(
    law: &mut dyn MimoControlLaw,
    s: &Synthetic,
    response: &HermitianStack,
    played: &HermitianStack,
    l: u64,
) -> MimoLoopOutputs {
    try_call(law, s, response, played, l).unwrap_or_else(|e| panic!("loop {l}: {e}"))
}

fn first(law: &mut dyn MimoControlLaw, s: &Synthetic) -> MimoLoopOutputs {
    call(law, s, &s.sysid_response, &s.sysid_drive, 0)
}

fn db(ratio: f64) -> f64 {
    10.0 * ratio.log10()
}

/// Uncorrelated drives over the band, their powers spread evenly in decibels over 10 dB.
fn uncorrelated(rng: &mut Rng, nd: usize) -> HermitianStack {
    let mut g = HermitianStack::zeros(LINES, nd);
    for k in BAND.0 * nd..BAND.1 * nd {
        let power = 10f64.powf(rng.uniform() - 2.5);
        g.set(k / nd, k % nd, k % nd, C64::new(power, 0.0));
    }
    g
}

// ---------------------------------------------------------------------------
// A second working of the levels
// ---------------------------------------------------------------------------

/// `x` with `a x = b`, rows of `a` with their right sides at the end, by elimination.
fn eliminate(mut a: Vec<Vec<f64>>) -> Vec<f64> {
    let n = a.len();
    for i in 0..n {
        let p = (i..n)
            .max_by(|&p, &q| a[p][i].abs().total_cmp(&a[q][i].abs()))
            .unwrap();
        a.swap(i, p);
        for r in (0..n).filter(|r| *r != i) {
            let f = a[r][i] / a[i][i];
            for c in i..=n {
                a[r][c] -= f * a[i][c];
            }
        }
    }
    (0..n).map(|i| a[i][n] / a[i][i]).collect()
}

#[derive(Clone, Copy)]
struct How {
    damping: f64,
    relative: bool,
    constrained: bool,
}

/// The levels of one line: `from` plus the change that answers `change`, by `how`; and how many
/// were below zero without the bound.
fn levels(h: &[C64], t: &[f64], from: &[f64], change: &[f64], how: How) -> (Vec<f64>, usize) {
    let (nc, nd) = (t.len(), from.len());
    let rows: Vec<(Vec<f64>, f64)> = (0..nc)
        .filter(|&k| !how.relative || t[k] > 0.0)
        .map(|k| {
            let by = if how.relative { t[k] } else { 1.0 };
            let a = (0..nd).map(|d| h[k * nd + d].norm_sqr() / by).collect();
            (a, change[k] / by)
        })
        .collect();
    let own = |d: usize| rows.iter().map(|(a, _)| a[d] * a[d]).sum::<f64>();
    let most = (0..nd).map(own).fold(0.0f64, f64::max);
    let damping: Vec<f64> = (0..nd)
        .map(|d| how.damping * if how.relative { own(d) } else { most })
        .collect();
    // The change over the drives in `free`, the others going to a level of zero.
    let solve = |free: &[usize]| -> Vec<f64> {
        let mut x: Vec<f64> = from.iter().map(|g| -g).collect();
        let left: Vec<f64> = rows
            .iter()
            .map(|(a, b)| {
                let gone: f64 = (0..nd)
                    .filter(|d| !free.contains(d))
                    .map(|d| a[d] * x[d])
                    .sum();
                b - gone
            })
            .collect();
        let m = free
            .iter()
            .map(|&i| {
                let mut row: Vec<f64> = free
                    .iter()
                    .map(|&j| {
                        let v: f64 = rows.iter().map(|(a, _)| a[i] * a[j]).sum();
                        v + if i == j { damping[i] } else { 0.0 }
                    })
                    .collect();
                row.push(rows.iter().zip(&left).map(|((a, _), b)| a[i] * b).sum());
                row
            })
            .collect();
        for (&i, v) in free.iter().zip(eliminate(m)) {
            x[i] = v;
        }
        x
    };
    let level = |x: &[f64]| -> Vec<f64> { x.iter().zip(from).map(|(x, g)| x + g).collect() };
    let all: Vec<usize> = (0..nd).collect();
    let mut g = level(&solve(&all));
    let below = g.iter().filter(|v| **v < 0.0).count();
    if below > 0 && !how.constrained {
        g.iter_mut().for_each(|v| *v = v.max(0.0));
    } else if below > 0 {
        let mut best = f64::INFINITY;
        for set in 0..1usize << nd {
            let free: Vec<usize> = (0..nd).filter(|d| set >> d & 1 == 1).collect();
            let x = solve(&free);
            if free.iter().any(|&d| x[d] + from[d] < 0.0) {
                continue;
            }
            let miss: f64 = rows
                .iter()
                .map(|(a, b)| (a.iter().zip(&x).map(|(a, x)| a * x).sum::<f64>() - b).powi(2))
                .sum();
            let cost = miss + x.iter().zip(&damping).map(|(x, c)| c * x * x).sum::<f64>();
            if cost < best {
                best = cost;
                g = level(&x);
                for d in (0..nd).filter(|d| !free.contains(d)) {
                    g[d] = 0.0;
                }
            }
        }
    }
    (g, below)
}

/// The response of independent drives at `g` (drives per line on the band) through `h`, brought to
/// the autospectra of `reference`.
fn rescaled(h: &MatrixStack, g: &[f64], reference: &HermitianStack) -> HermitianStack {
    let nd = h.cols();
    let mut s = HermitianStack::zeros(LINES, nd);
    for (k, v) in g.iter().enumerate() {
        s.set(BAND.0 + k / nd, k % nd, k % nd, C64::new(*v, 0.0));
    }
    let mut t = congruence(h, &s);
    let nc = t.n();
    let by: Vec<f64> = (0..LINES * nc)
        .map(|k| {
            let (want, is) = (
                reference.get(k / nc, k % nc, k % nc).re,
                t.get(k / nc, k % nc, k % nc).re,
            );
            if is > 0.0 {
                want / is
            } else {
                0.0
            }
        })
        .collect();
    t.diagonal_congruence(&by).unwrap();
    t
}

/// A structure whose squared magnitudes are well apart from one another's columns, with
/// references random enough that some lines ask for a level below zero.
fn mixed(seed: u64, nc: usize, nd: usize) -> Synthetic {
    let mut s = Synthetic::random(seed, nc, nd, LINES);
    s.frf = perturbed(&s.plant, seed, 0.05);
    s
}

const WAYS: [(bool, bool); 4] = [(false, false), (true, false), (false, true), (true, true)];

#[test]
fn independent_drives_follow_the_equations_in_every_combination() {
    for (nc, nd) in [(5, 3), (3, 3), (6, 4), (3, 5)] {
        let mut s = mixed(1, nc, nd);
        s.eps = 0.05;
        for (relative, constrained) in WAYS {
            let how = How {
                damping: 0.01,
                relative,
                constrained,
            };
            let mut law = independent(
                &s,
                &vec![
                    ("relative_fit", on(relative)),
                    ("constrained_levels", on(constrained)),
                    ("convergence", num(0.7)),
                ],
            );
            let mut played = first(&mut law, &s).drive;
            let mut worst = 0.0f64;
            let (mut below, mut at_zero) = (0, 0);
            let none = vec![0.0; nd];
            let mut check = |got: &MimoLoopOutputs, l: usize, g: Vec<f64>, n: usize| {
                assert_eq!(per_line(got, "negative_levels")[l], n as f64, "line {l}");
                if constrained && n > 0 {
                    let zeros = g.iter().filter(|v| **v == 0.0).count();
                    assert_eq!(per_line(got, "levels_at_zero")[l], zeros as f64, "line {l}");
                    at_zero += zeros;
                }
                below += n;
                (g, l)
            };
            let mut apart = |got: &MimoLoopOutputs, l: usize, g: &[f64]| {
                let top = g.iter().copied().fold(1e-300, f64::max);
                for d in 0..nd {
                    worst = worst.max((got.drive.get(l, d, d).re - g[d]).abs() / top);
                }
            };
            let seed = {
                let mut again = independent(
                    &s,
                    &vec![
                        ("relative_fit", on(relative)),
                        ("constrained_levels", on(constrained)),
                    ],
                );
                first(&mut again, &s)
            };
            for l in BAND.0..BAND.1 {
                let t = s.setup.reference.diagonal(l);
                let (g, n) = levels(s.frf.line(l), &t, &none, &t, how);
                let (g, l) = check(&seed, l, g, n);
                apart(&seed, l, &g);
            }
            for loop_ in 1..8 {
                let y = s.respond(&played, loop_);
                let out = call(&mut law, &s, &y, &played, loop_);
                let mean: Vec<f64> = (0..nd)
                    .map(|d| {
                        let sum: f64 = (BAND.0..BAND.1).map(|l| played.get(l, d, d).re).sum();
                        sum / (BAND.1 - BAND.0) as f64
                    })
                    .collect();
                for l in BAND.0..BAND.1 {
                    let t = s.setup.reference.diagonal(l);
                    let last = played.diagonal(l);
                    let e: Vec<f64> = t
                        .iter()
                        .zip(y.diagonal(l))
                        .map(|(t, y)| 0.7 * (t - y))
                        .collect();
                    let how = How {
                        damping: 0.01,
                        ..how
                    };
                    let (g, n) = levels(s.frf.line(l), &t, &last, &e, how);
                    let (mut g, l) = check(&out, l, g, n);
                    for d in 0..nd {
                        let base = last[d].max(1e-6 * mean[d]);
                        g[d] = g[d].clamp(0.33 * last[d], 2.0 * base);
                    }
                    apart(&out, l, &g);
                }
                assert_eq!(scalar(&out, "unsolved_lines"), 0.0);
                played = out.drive;
            }
            println!(
                "{nc} x {nd}, relative {relative}, constrained {constrained}: {worst:.1e} apart, \
                 {below} levels below zero, {at_zero} at zero"
            );
            assert!(worst < 1e-12, "{worst:e}");
            assert!(below > 20 && (at_zero > 20) == constrained);
        }
    }
}

#[test]
fn nearly_independent_drives_follow_the_equations_in_every_combination() {
    for (nc, nd) in [(5, 3), (3, 3), (6, 4), (3, 5)] {
        let s = mixed(2, nc, nd);
        for (relative, constrained) in WAYS {
            let params = vec![
                ("relative_fit", on(relative)),
                ("constrained_levels", on(constrained)),
                ("met_tolerance", num(0.0)),
                ("match_level", on(false)),
            ];
            let how = How {
                damping: 0.01,
                relative,
                constrained,
            };
            let mut g = Vec::new();
            for l in BAND.0..BAND.1 {
                let t = s.setup.reference.diagonal(l);
                g.extend(levels(s.frf.line(l), &t, &vec![0.0; nd], &t, how).0);
            }
            // The reference, then the default law's closed loop on it.
            let mut other = mixed(2, nc, nd);
            other.setup.reference = rescaled(&s.frf, &g, &s.setup.reference);
            let mut default = PseudoInverseLaw::with_params(&other.setup, &[]).unwrap();
            let mut law = nearly(&s, &params);
            let mut worst = 0.0f64;
            let hp = pinv(&s.frf, Regularization::Truncated { rcond: 1e-3 })
                .unwrap()
                .0;
            let mut want = congruence(&hp, &other.setup.reference);
            let mut played = first(&mut law, &s).drive;
            first(&mut default, &other);
            for loop_ in 1..10 {
                for l in BAND.0..BAND.1 {
                    worst = worst.max(line_rel(&played, &want, l));
                }
                let y = s.respond(&played, loop_);
                want = call(&mut default, &other, &y, &played, loop_).drive;
                played = call(&mut law, &s, &y, &played, loop_).drive;
            }
            println!("{nc} x {nd}, relative {relative}, constrained {constrained}: {worst:.1e}");
            assert!(worst < 1e-12, "{worst:e}");
        }
    }
}

// ---------------------------------------------------------------------------
// The relative fit
// ---------------------------------------------------------------------------

/// Each drive reaches its own control, references `1` and `1/apart` in turn.
fn decoupled(apart: f64) -> Synthetic {
    let mut rng = Rng::new(3);
    let mut h = MatrixStack::zeros(LINES, 4, 4);
    let mut t = HermitianStack::zeros(LINES, 4);
    for l in 0..LINES {
        for d in 0..4 {
            h.set(l, d, d, rng.cnormal() + C64::new(1.5, 0.0));
            if (BAND.0..BAND.1).contains(&l) {
                let v = if d % 2 == 0 { 1.0 } else { 1.0 / apart };
                t.set(l, d, d, C64::new(v, 0.0));
            }
        }
    }
    run_on(3, h.clone(), h, t, BAND, 0.0)
}

#[test]
fn damping_leaves_every_relative_level_short_by_the_same_and_each_loop_takes_it_away() {
    let c = 0.01f64;
    let s = decoupled(1000.0);
    let params = vec![
        ("relative_fit", on(true)),
        ("limit_up_percent", num(1000.0)),
    ];
    let run = closed_loop(&mut independent(&s, &params), &s, 30);
    let short = |g: &HermitianStack| -> Vec<f64> {
        let y = congruence(&s.plant, g);
        (BAND.0..BAND.1)
            .flat_map(|l| (0..4).map(move |k| (l, k)))
            .map(|(l, k)| 1.0 - y.get(l, k, k).re / s.setup.reference.get(l, k, k).re)
            .collect()
    };
    for (l, g) in run.drives().enumerate() {
        let left = (c / (1.0 + c)).powi(l as i32 + 1);
        for v in short(g) {
            if l <= 3 {
                assert!(
                    (v / left - 1.0).abs() < if l == 0 { 1e-9 } else { 1e-6 },
                    "loop {l}: {v} against {left}"
                );
            }
            assert!(
                v.abs()
                    < if l >= 30 {
                        1e-12
                    } else if l >= 10 {
                        1e-9
                    } else {
                        0.01
                    }
            );
        }
    }
    // As published, the one damping leaves the drive of the smallest column far behind.
    let published = closed_loop(&mut independent(&s, &vec![]), &s, 0);
    let worst = short(published.last()).into_iter().fold(0.0f64, f64::max);
    assert!(worst > 2.0 * c, "{worst}");
}

#[test]
fn a_reference_out_of_reach_is_missed_from_below_by_the_relative_fit() {
    for (nc, nd) in [(6, 3), (12, 6)] {
        let plant = Synthetic::random(4, nc, nd, LINES).plant;
        let mut rng = Rng::new(40);
        let mut t = congruence(&plant, &uncorrelated(&mut rng, nd));
        let by: Vec<f64> = (0..LINES * nc)
            .map(|_| 10f64.powf(0.3 * (2.0 * rng.uniform() - 1.0)))
            .collect();
        t.diagonal_congruence(&by).unwrap();
        let s = run_on(4, plant.clone(), plant, t, BAND, 0.0);
        let spread = (BAND.0..BAND.1)
            .map(|l| {
                let t = s.setup.reference.diagonal(l);
                t.iter().copied().fold(0.0, f64::max) / t.iter().copied().fold(f64::MAX, f64::min)
            })
            .fold(0.0f64, f64::max);
        assert!(spread > 10.0, "{spread}");
        let mean = |relative: bool| {
            let mut law = independent(&s, &vec![("relative_fit", on(relative))]);
            let y = congruence(&s.plant, closed_loop(&mut law, &s, 30).last());
            let mut sum = 0.0;
            for l in BAND.0..BAND.1 {
                for c in 0..nc {
                    sum += db(y.get(l, c, c).re / s.setup.reference.get(l, c, c).re);
                }
            }
            sum / ((BAND.1 - BAND.0) * nc) as f64
        };
        let (relative, absolute) = (mean(true), mean(false));
        println!("{nc} x {nd}: mean error {relative:.3} dB relative, {absolute:.3} dB absolute");
        assert!(relative < -0.5 && absolute.abs() < 0.25);
    }
}

// ---------------------------------------------------------------------------
// The constrained solve
// ---------------------------------------------------------------------------

/// A setup of `nc` controls and `nd` drives, every line with the magnitudes `h` (at phases that
/// differ) and the reference autospectra `t`.
fn same_lines(h: &[&[f64]], t: &[f64]) -> Synthetic {
    let (nc, nd) = (h.len(), h[0].len());
    let mut plant = MatrixStack::zeros(LINES, nc, nd);
    let mut reference = HermitianStack::zeros(LINES, nc);
    for l in 0..LINES {
        for c in 0..nc {
            for d in 0..nd {
                let phase = 0.9 * (c * d) as f64 + 0.1 * (l * (c + 1)) as f64;
                plant.set(l, c, d, C64::from_polar(h[c][d], phase));
            }
            if (BAND.0..BAND.1).contains(&l) {
                reference.set(l, c, c, C64::new(t[c], 0.0));
            }
        }
    }
    run_on(5, plant.clone(), plant, reference, BAND, 0.0)
}

#[test]
fn a_level_held_at_zero_is_made_up_for_by_the_others() {
    // A = [4 1; 1 1; 1 4] and references (4, 0.5, 0.5), undamped. A^T A = [18 9; 9 18] and
    // A^T t = (17, 6.5), so without the bound the levels are ((17 x 18 - 9 x 6.5) / 243,
    // (18 x 6.5 - 9 x 17) / 243) = (1.0185, -0.1481). With the second at zero the first is
    // 17 / 18 = 0.9444.
    let s = same_lines(&[&[2.0, 1.0], &[1.0, 1.0], &[1.0, 2.0]], &[4.0, 0.5, 0.5]);
    let run = |constrained: bool| {
        let params = vec![
            ("regularization_constant", num(0.0)),
            ("constrained_levels", on(constrained)),
        ];
        first(&mut independent(&s, &params), &s)
    };
    let (bound, published) = (run(true), run(false));
    for l in BAND.0..BAND.1 {
        assert!((bound.drive.get(l, 0, 0).re - 17.0 / 18.0).abs() < 1e-12);
        assert!((published.drive.get(l, 0, 0).re - 247.5 / 243.0).abs() < 1e-12);
        for out in [&bound, &published] {
            assert_eq!(out.drive.get(l, 1, 1), ZERO);
            assert_eq!(per_line(out, "negative_levels")[l], 1.0);
        }
        assert_eq!(per_line(&bound, "levels_at_zero")[l], 1.0);
        assert_eq!(per_line(&published, "levels_at_zero")[l], 0.0);
    }
}

#[test]
fn a_line_with_no_level_below_zero_is_solved_as_published_to_the_last_bit() {
    for (nc, nd) in [(5, 3), (3, 3), (3, 5)] {
        for relative in [false, true] {
            let mut s = mixed(6, nc, nd);
            s.eps = 0.02;
            let build = |constrained: bool| {
                independent(
                    &s,
                    &vec![
                        ("relative_fit", on(relative)),
                        ("constrained_levels", on(constrained)),
                    ],
                )
            };
            let (mut one, mut two) = (build(true), build(false));
            let (mut a, mut b) = (first(&mut one, &s), first(&mut two, &s));
            let (mut same, mut other) = (0, 0);
            for loop_ in 1..10 {
                let below = per_line(&a, "negative_levels");
                assert_eq!(below, per_line(&b, "negative_levels"));
                for l in BAND.0..BAND.1 {
                    if below[l] == 0.0 {
                        assert_eq!(a.drive.line(l), b.drive.line(l));
                        same += 1;
                    } else {
                        other += usize::from(a.drive.line(l) != b.drive.line(l));
                    }
                }
                // Both correct the same drive.
                let played = a.drive;
                let y = s.respond(&played, loop_);
                a = call(&mut one, &s, &y, &played, loop_);
                b = call(&mut two, &s, &y, &played, loop_);
            }
            assert!(same > 50 && other > 20, "{nc} x {nd}: {same} {other}");
            // The first drive of the other law, by the same rule.
            let build = |constrained: bool| {
                let params = vec![
                    ("relative_fit", on(relative)),
                    ("constrained_levels", on(constrained)),
                ];
                first(&mut nearly(&s, &params), &s)
            };
            let (a, b) = (build(true), build(false));
            for l in BAND.0..BAND.1 {
                if per_line(&a, "negative_levels")[l] == 0.0 {
                    assert_eq!(a.drive.line(l), b.drive.line(l));
                }
            }
        }
    }
}

#[test]
fn every_refinement_shows_and_every_drive_can_be_played() {
    let s = same_lines(&[&[2.0, 1.0], &[1.0, 1.0], &[1.0, 2.0]], &[4.0, 0.1, 0.1]);
    let level = |relative: bool, constrained: bool| {
        let params = vec![
            ("relative_fit", on(relative)),
            ("constrained_levels", on(constrained)),
        ];
        first(&mut independent(&s, &params), &s)
            .drive
            .get(30, 0, 0)
            .re
    };
    let moved = |a: f64, b: f64| (a - b).abs();
    println!(
        "level {:.4}, relative {:.4}, constrained {:.4}, both {:.4}",
        level(false, false),
        level(true, false),
        level(false, true),
        level(true, true)
    );
    assert!(moved(level(false, false), level(true, false)) > 0.1);
    assert!(moved(level(false, false), level(false, true)) > 0.1);

    let s = mixed(7, 6, 4);
    let drive = |relative: bool, constrained: bool| {
        let params = vec![
            ("relative_fit", on(relative)),
            ("constrained_levels", on(constrained)),
        ];
        first(&mut nearly(&s, &params), &s).drive
    };
    let all = drive(true, true);
    for other in [drive(false, true), drive(true, false)] {
        let apart = (BAND.0..BAND.1)
            .map(|l| line_rel(&all, &other, l))
            .fold(0.0, f64::max);
        assert!(apart > 1e-3, "{apart}");
    }
    let mut one = independent(&s, &vec![]);
    let mut two = nearly(&s, &vec![]);
    for law in [&mut one as &mut dyn MimoControlLaw, &mut two] {
        let run = closed_loop(law, &s, 20);
        assert!(run.per_line(0, "levels_at_zero").iter().sum::<f64>() > 10.0);
        for (l, g) in run.drives().enumerate() {
            assert!(g.is_finite() && worst_eigen_ratio(g) > -1e-9);
            assert_eq!(run.scalar(l, "unsolved_lines"), 0.0);
        }
    }
}

// ---------------------------------------------------------------------------
// Exact lines
// ---------------------------------------------------------------------------

/// References that independent drives at known levels meet on every line; the levels too.
fn met(seed: u64, plant: MatrixStack) -> (Synthetic, HermitianStack) {
    let g = uncorrelated(&mut Rng::new(seed), plant.cols());
    let t = congruence(&plant, &g);
    (run_on(seed, plant.clone(), plant, t, BAND, 0.0), g)
}

#[test]
fn lines_that_independent_drives_meet_keep_them_whatever_the_damping() {
    let (s, g) = met(8, Synthetic::random(8, 5, 3, LINES).plant);
    let auto = |tolerance: f64, damping: f64| {
        let params = vec![
            ("met_tolerance", num(tolerance)),
            ("regularization_constant", num(damping)),
        ];
        first(&mut nearly(&s, &params), &s)
    };
    let mut damped = 0.0f64;
    for damping in [0.0, 0.01, 0.3] {
        let out = auto(1e-9, damping);
        let without = auto(0.0, damping);
        for l in BAND.0..BAND.1 {
            assert_eq!(per_line(&out, "lines_met")[l], 1.0);
            assert_eq!(per_line(&without, "lines_met")[l], 0.0);
            assert_eq!(per_line(&out, "total_gain")[l], 1.0);
            assert!(line_rel(&out.drive, &g, l) < 1e-12);
            for (r, c) in [(0, 1), (0, 2), (1, 2)] {
                assert_eq!(out.drive.get(l, r, c), ZERO);
            }
            if damping > 0.0 {
                damped = damped.max(line_rel(&without.drive, &g, l));
            }
        }
        assert_eq!(scalar(&out, "met_lines_replaced"), 0.0);
        assert_eq!(per_line(&out, "lines_met")[BAND.0 - 1], 0.0);
    }
    assert!(damped > 1e-4, "{damped}");
    // Off by a thousandth on one control the line is not one of them.
    let mut near = s.setup.reference.clone();
    near.set(30, 2, 2, near.get(30, 2, 2) * 1.001);
    let s = run_on(8, s.plant.clone(), s.frf.clone(), near, BAND, 0.0);
    let out = first(&mut nearly(&s, &vec![]), &s);
    let exact = per_line(&out, "lines_met");
    assert_eq!((exact[29], exact[30], exact[31]), (1.0, 0.0, 1.0));
    // Nor is one that needs a level below zero.
    let s = same_lines(&[&[2.0, 1.0], &[1.0, 2.0]], &[4.0, 0.7]);
    let out = first(&mut nearly(&s, &vec![]), &s);
    assert!(per_line(&out, "lines_met").iter().all(|v| *v == 0.0));
    // Nor one where they move a control nothing is specified for.
    let s = same_lines(&[&[2.0, 1.0], &[1.0, 2.0], &[1.0, 1.0]], &[4.0, 4.0, 0.0]);
    let out = first(&mut nearly(&s, &vec![]), &s);
    assert!(per_line(&out, "lines_met").iter().all(|v| *v == 0.0));
}

#[test]
fn an_exact_line_does_not_jump_when_the_loop_closes() {
    // Every fourth line of a square-ended structure has a direction the loop's inverse drops.
    let mut tall = well_conditioned(9, 4, 3, LINES);
    let weak = plant_with_singular_values(9, 4, 3, LINES, &[1.5, 0.6, 2e-4]);
    for l in (0..LINES).step_by(4) {
        tall.line_mut(l).copy_from_slice(weak.line(l));
    }
    let band = (BAND.1 - BAND.0) as f64;
    for (plant, unheld) in [
        (well_conditioned(10, 3, 5, LINES), 1.0),
        (well_conditioned(11, 2, 4, LINES), 1.0),
        (tall, 0.25),
    ] {
        let nd = plant.cols();
        let (s, _) = met(12, plant);
        let mut law = nearly(&s, &vec![]);
        let out = first(&mut law, &s);
        // With more drives than controls the smallest levels that meet a line can be below zero.
        let exact = per_line(&out, "lines_met");
        let n: f64 = exact.iter().sum();
        println!(
            "{n} exact lines of {band}, {} not held",
            scalar(&out, "met_lines_replaced")
        );
        assert!(n > 20.0 && (nd > s.setup.controls || n == band));
        assert_eq!(scalar(&out, "met_lines_replaced"), n * unheld);
        let y = congruence(&s.plant, &out.drive);
        let next = call(&mut law, &s, &y, &out.drive, 1);
        for l in (BAND.0..BAND.1).filter(|&l| exact[l] == 1.0) {
            assert!(line_rel(&next.drive, &out.drive, l) < 1e-12, "line {l}");
            for d in 0..nd {
                let change = db(next.drive.get(l, d, d).re / out.drive.get(l, d, d).re);
                assert!(change.abs() < 1e-9, "{change} dB");
            }
        }

        // With no feedback they are the drive on every one.
        let out = first(&mut nearly(&s, &vec![("closed_loop", on(false))]), &s);
        assert_eq!(scalar(&out, "met_lines_replaced"), 0.0);
        let y = congruence(&s.plant, &out.drive);
        for l in (BAND.0..BAND.1).filter(|&l| exact[l] == 1.0) {
            for r in 0..nd {
                for c in (r + 1)..nd {
                    assert_eq!(out.drive.get(l, r, c), ZERO);
                }
            }
            for c in 0..s.setup.controls {
                let t = s.setup.reference.get(l, c, c).re;
                assert!((y.get(l, c, c).re / t - 1.0).abs() < 1e-9);
            }
        }
    }
}

// ---------------------------------------------------------------------------
// The level match
// ---------------------------------------------------------------------------

#[test]
fn the_first_drive_is_predicted_to_give_the_specified_total() {
    for (nc, nd) in [(3, 2), (6, 4), (4, 4), (3, 5)] {
        let mut s = mixed(13, nc, nd);
        // One line independent drives meet.
        let (exact, _) = met(13, s.frf.clone());
        for r in 0..nc {
            for c in r..nc {
                s.setup
                    .reference
                    .set(20, r, c, exact.setup.reference.get(20, r, c));
            }
        }
        for closed in [true, false] {
            let run = |matched: bool| {
                let params = vec![("match_level", on(matched)), ("closed_loop", on(closed))];
                first(&mut nearly(&s, &params), &s)
            };
            let (with, without) = (run(true), run(false));
            let factor = per_line(&with, "total_gain");
            assert!(per_line(&without, "total_gain").iter().all(|v| *v == 1.0));
            assert_eq!(factor[20], 1.0);
            let y = congruence(&s.frf, &with.drive);
            let mut most = 0.0f64;
            for l in 0..LINES {
                if !(BAND.0..BAND.1).contains(&l) {
                    assert_eq!(factor[l], 1.0);
                    continue;
                }
                assert!((y.trace(l) / s.setup.reference.trace(l) - 1.0).abs() < 1e-12);
                for (a, b) in with.drive.line(l).iter().zip(without.drive.line(l)) {
                    assert!((a - b * factor[l]).norm() <= 1e-15 * with.drive.trace(l));
                }
                most = most.max((factor[l] - 1.0).abs());
            }
            if nc > nd {
                assert!(most > 0.05, "{most}");
            } else {
                assert!(
                    most < 1e-9,
                    "a square structure has its level already: {most}"
                );
            }
        }
    }
}

#[test]
fn the_level_match_only_changes_where_the_closed_loop_starts() {
    let mut s = mixed(14, 6, 4);
    s.frf = s.plant.clone();
    s.eps = 0.0;
    let run =
        |matched: bool| closed_loop(&mut nearly(&s, &vec![("match_level", on(matched))]), &s, 40);
    let (with, without) = (run(true), run(false));
    let apart = |l: usize| {
        (BAND.0..BAND.1)
            .map(|k| line_rel(&with.outputs[l].drive, &without.outputs[l].drive, k))
            .fold(0.0f64, f64::max)
    };
    println!(
        "{:.3} apart at the start, {:.1e} after 40 loops",
        apart(0),
        apart(40)
    );
    assert!(apart(0) > 1e-3 && apart(40) < 1e-9);

    // The loop goes on from the matched drive: a small correction leaves it near where it was.
    let params = vec![("convergence", num(0.1))];
    let run = closed_loop(&mut nearly(&s, &params), &s, 1);
    let factor = run.per_line(0, "total_gain");
    let mut n = 0;
    for l in (BAND.0..BAND.1).filter(|&l| factor[l] > 1.05) {
        let change = run.outputs[1].drive.trace(l) / run.outputs[0].drive.trace(l);
        let left = (change - 1.0).abs() / (factor[l] - 1.0);
        println!(
            "line {l}: factor {:.3}, then {change:.3}, {left:.2}",
            factor[l]
        );
        assert!(left < 0.3);
        n += 1;
    }
    assert!(n > 4, "{n}");
}

#[test]
fn the_closed_loop_reaches_the_part_of_its_reference_that_can_be_produced() {
    for (nc, nd, loops, bar) in [(4usize, 4usize, 60usize, 0.5), (6, 4, 30, 1.0)] {
        let plant = well_conditioned(19, nc, nd, LINES);
        let reference = reachable_reference(&plant, 19, BAND);
        let frf = perturbed(&plant, 19, 0.05);
        let s = run_on(19, plant, frf, reference, BAND, 0.01);
        // The drive the estimate alone gives, and what the estimate says of its response: the part
        // of the reference it can produce.
        let open = vec![("closed_loop", on(false)), ("match_level", on(false))];
        let alone = first(&mut nearly(&s, &open), &s).drive;
        let goal = congruence(&s.frf, &alone);
        let off = |g: &HermitianStack, goal: &HermitianStack| {
            let y = congruence(&s.plant, g);
            let mut worst = 0.0f64;
            for l in BAND.0..BAND.1 {
                for c in 0..nc {
                    worst = worst.max(db(y.get(l, c, c).re / goal.get(l, c, c).re).abs());
                }
            }
            worst
        };
        let run = closed_loop(&mut nearly(&s, &vec![]), &s, loops);
        let (part, whole) = (off(run.last(), &goal), off(run.last(), &s.setup.reference));
        let before = off(&alone, &s.setup.reference);
        println!(
            "{nc} x {nd}: {part:.3} dB from what it can reach, {whole:.3} dB from the \
                  reference, {before:.3} dB without feedback"
        );
        assert!(part < bar && whole <= before + 0.1);
    }
}

#[test]
fn no_drive_is_played_where_nothing_is_specified() {
    let mut s = mixed(15, 5, 3);
    s.eps = 0.05;
    for r in 0..5 {
        for c in r..5 {
            s.setup.reference.set(30, r, c, ZERO);
        }
    }
    let mut two = nearly(&s, &vec![]);
    let run = closed_loop(&mut two, &s, 5);
    assert_eq!(run.per_line(0, "total_gain")[30], 1.0);
    assert_eq!(run.scalar(0, "total_gain_skipped"), 1.0);
    for g in run.drives() {
        assert!(g.is_finite() && g.line(30).iter().all(|v| *v == ZERO));
    }
    // The sensors read noise there all the same.
    for constrained in [true, false] {
        let mut law = independent(&s, &vec![("constrained_levels", on(constrained))]);
        let mut played = first(&mut law, &s).drive;
        for l in 1..6 {
            let mut y = s.respond(&played, l);
            for c in 0..5 {
                y.set(
                    30,
                    c,
                    c,
                    C64::new(1e-3 * (1 + (c + l as usize) % 3) as f64, 0.0),
                );
            }
            played = call(&mut law, &s, &y, &played, l).drive;
            assert!(played.line(30).iter().all(|v| *v == ZERO), "loop {l}");
        }
    }
}

// ---------------------------------------------------------------------------
// No feedback
// ---------------------------------------------------------------------------

#[test]
fn with_no_feedback_only_the_frequency_response_moves_the_drive() {
    for (nc, nd) in [(6, 4), (4, 4), (3, 5)] {
        let s = mixed(16, nc, nd);
        let open: Params = vec![("closed_loop", on(false))];
        let mut law = nearly(&s, &open);
        let start = first(&mut law, &s);
        let mut closed = nearly(&s, &vec![]);
        let begun = first(&mut closed, &s);
        // The first drive of the closed loop, but for the exact lines that it cannot hold.
        let not_same = (0..LINES)
            .filter(|&l| start.drive.line(l) != begun.drive.line(l))
            .count();
        assert_eq!(not_same as f64, scalar(&begun, "met_lines_replaced"));
        assert_eq!(not_same > 0, nd > nc, "{nc} x {nd}");

        let mut y = s.respond(&start.drive, 1);
        y.scale_lines(&[10.0; LINES]).unwrap();
        for l in 1..4 {
            let out = call(&mut law, &s, &y, &start.drive, l);
            assert_eq!(out.drive.data(), start.drive.data());
            assert_eq!(scalar(&out, "correction_db"), 0.0);
            assert_eq!(per_line(&out, "total_gain"), per_line(&start, "total_gain"));
        }
        assert_ne!(
            call(&mut closed, &s, &y, &begun.drive, 1).drive.data(),
            begun.drive.data()
        );
        // Another frequency response: the drive a new law would start with, and its change.
        let mut other = mixed(16, nc, nd);
        other.frf = perturbed(&s.plant, 160, 0.1);
        let again = call(&mut law, &other, &y, &start.drive, 4);
        let new = first(&mut nearly(&other, &open), &other);
        assert_eq!(again.drive.data(), new.drive.data());
        assert!(scalar(&again, "correction_db") > 0.1);
        assert_eq!(
            scalar(
                &call(&mut law, &other, &y, &again.drive, 5),
                "correction_db"
            ),
            0.0
        );
        for g in [&start.drive, &begun.drive, &again.drive] {
            assert!(worst_eigen_ratio(g) > -1e-9);
        }
    }
}

// ---------------------------------------------------------------------------
// Noise, and calls that fail
// ---------------------------------------------------------------------------

#[test]
fn what_noise_does_to_the_drive_with_each_refinement_is_as_recorded() {
    // Three controls whose references need a level a little below zero, and 1 percent scatter in
    // the readings.
    let mut rng = Rng::new(17);
    let mut h = MatrixStack::zeros(LINES, 3, 3);
    let mut t = HermitianStack::zeros(LINES, 3);
    for l in 0..LINES {
        for r in 0..3 {
            for c in 0..3 {
                let size = if r == c {
                    1.0
                } else {
                    0.4 + 0.2 * rng.uniform()
                };
                h.set(
                    l,
                    r,
                    c,
                    C64::from_polar(size, std::f64::consts::TAU * rng.uniform()),
                );
            }
        }
        if (BAND.0..BAND.1).contains(&l) {
            let g = [1e-2, 1e-2, -4e-4 * rng.uniform()];
            for r in 0..3 {
                let v: f64 = (0..3).map(|d| h.get(l, r, d).norm_sqr() * g[d]).sum();
                t.set(l, r, r, C64::new(v, 0.0));
            }
        }
    }
    let s = run_on(17, h.clone(), h, t, BAND, 0.01);
    // The mean change of a drive in one loop, dB, over the last 20 of 30, and how far the worst
    // control's error wanders in them, dB.
    let run = |relative: bool, constrained: bool, step: f64| {
        let params = vec![
            ("relative_fit", on(relative)),
            ("constrained_levels", on(constrained)),
            ("convergence", num(step)),
        ];
        let run = closed_loop(&mut independent(&s, &params), &s, 30);
        let (mut sum, mut n) = (0.0, 0);
        let (mut low, mut high) = (f64::MAX, f64::MIN);
        for l in 11..=30 {
            let (a, b) = (&run.outputs[l].drive, &run.outputs[l - 1].drive);
            for k in BAND.0..BAND.1 {
                for d in 0..2 {
                    sum += db(a.get(k, d, d).re / b.get(k, d, d).re).abs();
                    n += 1;
                }
            }
            let worst = worst_db(&s, a);
            (low, high) = (low.min(worst), high.max(worst));
        }
        (sum / f64::from(n), high - low)
    };
    for (name, relative, constrained, step, moves, wanders) in [
        ("published", false, false, 1.0, 0.1346, 0.1605),
        ("relative", true, false, 1.0, 0.1334, 0.1604),
        ("constrained", false, true, 1.0, 0.1277, 0.1365),
        ("both", true, true, 1.0, 0.1216, 0.0717),
        ("both, half the step", true, true, 0.5, 0.0495, 0.0532),
    ] {
        let got = run(relative, constrained, step);
        println!("{name}: {got:.4?} dB");
        assert!((got.0 / moves - 1.0).abs() < 0.05, "{name}: {}", got.0);
        assert!((got.1 / wanders - 1.0).abs() < 0.05, "{name}: {}", got.1);
        assert!(got.1 < 0.5);
    }
}

/// A structure whose references need levels far below zero, where the two refinements together let
/// the worst error wander most. That is this structure's, not a rule: on others either one alone
/// wanders more. The change is that of all three drives, relative to their sum.
#[test]
fn what_noise_does_where_levels_far_below_zero_are_needed_is_as_recorded() {
    let mut s = Synthetic::random(2, 3, 3, LINES);
    s.frf = s.plant.clone();
    s.eps = 0.01;
    let run = |relative: bool, constrained: bool, step: f64| {
        let params = vec![
            ("relative_fit", on(relative)),
            ("constrained_levels", on(constrained)),
            ("convergence", num(step)),
        ];
        let run = closed_loop(&mut independent(&s, &params), &s, 30);
        let (mut sum, mut n) = (0.0, 0.0);
        let (mut low, mut high) = (f64::MAX, f64::MIN);
        let mut at_zero = Vec::new();
        for l in 11..=30 {
            let (a, b) = (&run.outputs[l].drive, &run.outputs[l - 1].drive);
            for k in BAND.0..BAND.1 {
                let change = |d: usize| (a.get(k, d, d).re - b.get(k, d, d).re).abs();
                sum += (0..3).map(change).sum::<f64>() / b.trace(k);
                n += 1.0;
            }
            let worst = worst_db(&s, a);
            (low, high) = (low.min(worst), high.max(worst));
            at_zero.push(run.per_line(l, "levels_at_zero").iter().sum::<f64>());
        }
        let varies = at_zero.iter().any(|n| *n != at_zero[0]);
        assert_eq!(varies, constrained, "{at_zero:?}");
        assert_eq!(at_zero.iter().all(|n| *n > 20.0), constrained);
        (sum / n, high - low)
    };
    let mut got = Vec::new();
    for (name, relative, constrained, step, moves, wanders) in [
        ("published", false, false, 1.0, 0.0289, 0.4537),
        ("relative", true, false, 1.0, 0.0367, 0.6075),
        ("constrained", false, true, 1.0, 0.0263, 0.2802),
        ("both", true, true, 1.0, 0.0352, 0.7823),
        ("both, half the step", true, true, 0.5, 0.0150, 0.4793),
    ] {
        let v = run(relative, constrained, step);
        println!("{name}: {:.4} of the drive, {:.4} dB", v.0, v.1);
        assert!((v.0 / moves - 1.0).abs() < 0.05, "{name}: {}", v.0);
        assert!((v.1 / wanders - 1.0).abs() < 0.05, "{name}: {}", v.1);
        got.push(v);
    }
    assert!(got[..3].iter().all(|v| v.1 < got[3].1));
    assert!(got[4].0 < got[3].0 && got[4].1 < got[3].1);
}

#[test]
fn a_value_that_is_not_a_number_is_refused_by_name_and_leaves_nothing_behind() {
    let s = mixed(18, 4, 3);
    let mut bad = mixed(18, 4, 3);
    bad.frf.set(BAND.1 - 1, 2, 1, C64::new(f64::NAN, 0.0));
    for kind in 0..3 {
        let build = || -> Box<dyn MimoControlLaw> {
            match kind {
                0 => Box::new(independent(&s, &vec![])),
                1 => Box::new(nearly(&s, &vec![])),
                _ => Box::new(nearly(&s, &vec![("closed_loop", on(false))])),
            }
        };
        let (mut one, mut two) = (build(), build());
        let mut g = first(one.as_mut(), &s).drive;
        first(two.as_mut(), &s);
        for l in 1..6 {
            let y = s.respond(&g, l);
            for value in [f64::NAN, f64::INFINITY] {
                let mut wrong = y.clone();
                wrong.set(BAND.1 - 1, 3, 3, C64::new(value, 0.0));
                let e = try_call(two.as_mut(), &s, &wrong, &g, l);
                if kind < 2 {
                    let e = e.expect_err("refused").0;
                    assert!(e.contains("control 4") && e.contains("line 55"), "{e}");
                }
            }
            for seed in [0, l] {
                let e = try_call(two.as_mut(), &bad, &y, &g, seed)
                    .expect_err("refused")
                    .0;
                assert!(e.contains("line 55"), "{e}");
            }
            let mut played = g.clone();
            // A power below zero counts as none.
            played.set(30, 1, 1, C64::new(if kind == 0 { -1.0 } else { 0.0 }, 0.0));
            let mut zero = played.clone();
            zero.set(30, 1, 1, ZERO);
            let a = call(one.as_mut(), &s, &y, &played, l);
            let b = call(two.as_mut(), &s, &y, &zero, l);
            assert_eq!(a.drive.data(), b.drive.data(), "kind {kind}, loop {l}");
            assert_eq!(
                format!("{:?}", a.diagnostics),
                format!("{:?}", b.diagnostics)
            );
            g = a.drive;
        }
    }
}
