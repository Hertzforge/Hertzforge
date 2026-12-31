//! The Broyden congruence law's mathematics, piece by piece, and what it remembers between loops.
//! The law as a whole is tested in `tests/congruence.rs`.

// Index loops over lines and drives mirror the matrix algebra they check.
#![allow(clippy::needless_range_loop)]

#[path = "../tests/common/mod.rs"]
mod common;

use super::*;
use common::{closed_loop, congruence, cross, matmul, perturbed, random_psd, Rng, Synthetic};

fn random_h(rng: &mut Rng, nc: usize, nd: usize) -> Vec<C64> {
    (0..nc * nd).map(|_| rng.cnormal()).collect()
}

fn defaults(nc: usize, nd: usize) -> Rules {
    Rules::new(&BroydenConfig::default(), nc, nd, 512.0)
}

/// `|S_il|^2 / (S_ii S_ll)`.
fn coherence(s: &[C64], nd: usize, i: usize, l: usize) -> f64 {
    s[i * nd + l].norm_sqr() / (s[i * nd + i].re * s[l * nd + l].re)
}

fn close(a: f64, b: f64, tol: f64, what: &str) {
    assert!((a - b).abs() <= tol, "{what}: {a} against {b}");
}

// ---------------------------------------------------------------------------
// Sensitivities
// ---------------------------------------------------------------------------

#[test]
fn the_frequency_responses_sensitivities_are_the_derivatives_of_the_log_levels() {
    let mut rng = Rng::new(1);
    for (nc, nd) in [(3, 2), (6, 4), (2, 3)] {
        for _ in 0..20 {
            let h = random_h(&mut rng, nc, nd);
            let s = random_psd(&mut rng, nd, 1.0);
            let (level, part) = parts(&h, &s, nc, nd);
            let b = from_model(&level, &part, nd, 2 * nd);
            let mut turning = 0.0f64;
            for k in 0..nc {
                let row = &b[k * 2 * nd..(k + 1) * 2 * nd];
                close(row[..nd].iter().sum(), 2.0, 1e-12, "gains");
                close(row[nd..].iter().sum(), 0.0, 1e-12, "phases");
                turning = turning.max(row[nd..].iter().fold(0.0, |m, v| m.max(v.abs())));
                for u in 0..2 * nd {
                    let mut x = vec![0.0; 2 * nd];
                    let at = |v: f64, x: &mut Vec<f64>| {
                        x[u] = v;
                        parts(&h, &moved(&s, x, nd), nc, nd).0[k].ln()
                    };
                    let slope = (at(1e-5, &mut x) - at(-1e-5, &mut x)) / 2e-5;
                    close(row[u], slope, 1e-7 * (1.0 + slope.abs()), "slope");
                }
            }
            assert!(turning > 0.05, "the phase sensitivities are not all zero");
        }
    }
}

#[test]
fn a_correction_keeps_every_coherence_and_a_common_turn_does_nothing() {
    let mut rng = Rng::new(2);
    let nd = 4;
    for _ in 0..50 {
        let s = random_psd(&mut rng, nd, 1.0);
        let x: Vec<f64> = (0..2 * nd).map(|_| 0.4 * rng.normal()).collect();
        let t = moved(&s, &x, nd);
        for i in 0..nd {
            let gain = t[i * nd + i].re / s[i * nd + i].re;
            close(gain, (2.0 * x[i]).exp(), 1e-12 * gain, "gain");
            assert!((gain - 1.0).abs() > 1e-6, "the level moved");
            assert_eq!(t[i * nd + i].im, 0.0);
            for l in (i + 1)..nd {
                close(
                    coherence(&t, nd, i, l),
                    coherence(&s, nd, i, l),
                    1e-12,
                    "coherence",
                );
                let turned = (t[i * nd + l] / s[i * nd + l]).arg();
                let want = C64::from_polar(1.0, x[nd + i] - x[nd + l]).arg();
                close(turned, want, 1e-12, "phase");
                assert_eq!(t[i * nd + l], t[l * nd + i].conj());
            }
        }
        let same = moved(&s, &[0.0, 0.0, 0.0, 0.0, 0.7, 0.7, 0.7, 0.7], nd);
        for (a, b) in same.iter().zip(&s) {
            assert!((a - b).norm() < 1e-14, "all drives turned alike");
        }
    }
}

#[test]
fn learning_meets_what_was_measured_with_the_least_change() {
    // With all of it taken and no scatter, the revised matrix explains the change, and nothing
    // moves across the direction of the correction: the nearest such matrix.
    let mut rng = Rng::new(3);
    let (nc, unknowns) = (3, 4);
    for _ in 0..50 {
        let old: Vec<f64> = (0..nc * unknowns).map(|_| rng.normal()).collect();
        let step: Vec<f64> = (0..unknowns).map(|_| 0.2 * rng.normal()).collect();
        let mut change: Vec<f64> = (0..nc).map(|_| rng.normal()).collect();
        change[1] = f64::NAN;
        let mut b = old.clone();
        learn(&mut b, &step, &change, f64::INFINITY, 1.0);
        for k in 0..nc {
            let (row, was) = (
                &b[k * unknowns..][..unknowns],
                &old[k * unknowns..][..unknowns],
            );
            if k == 1 {
                assert_eq!(row, was, "a control with no reading learns nothing");
                continue;
            }
            let explained: f64 = row.iter().zip(&step).map(|(b, x)| b * x).sum();
            close(explained, change[k], 1e-12, "secant");
            let moved: Vec<f64> = row.iter().zip(was).map(|(a, b)| a - b).collect();
            for (i, j) in [(0, 1), (1, 2), (2, 3)] {
                close(moved[i] * step[j], moved[j] * step[i], 1e-12, "parallel");
            }
        }
    }
}

#[test]
fn a_control_is_believed_by_how_much_it_was_expected_to_move() {
    // By hand: b x = (0.4, 0.01), change (0.6, 0.2), 100 averages (scatter 0.02), rate 0.5,
    // x = (0.2, 0), x.x = 0.04. Shares 0.16/0.18 and 0.0001/0.0201.
    let mut b = vec![2.0, 0.0, 0.05, 0.0];
    learn(&mut b, &[0.2, 0.0], &[0.6, 0.2], 100.0, 0.5);
    close(
        b[0],
        2.0 + 0.5 * (0.16 / 0.18) * 0.2 * 0.2 / 0.04,
        1e-14,
        "loud",
    );
    close(
        b[2],
        0.05 + 0.5 * (0.0001 / 0.0201) * 0.19 * 0.2 / 0.04,
        1e-14,
        "still",
    );
    // No correction teaches nothing, and divides nothing by zero.
    let was = b.clone();
    learn(&mut b, &[0.0, 0.0], &[0.6, 0.2], 100.0, 0.5);
    assert_eq!(b, was);
}

#[test]
fn sensitivities_are_held_to_what_is_physical() {
    let mut rng = Rng::new(4);
    let nd = 3;
    let mut held = 0;
    for _ in 0..500 {
        let model: Vec<f64> = (0..2 * nd).map(|_| 3.0 * rng.normal()).collect();
        let mut b: Vec<f64> = (0..2 * nd).map(|_| 6.0 * rng.normal()).collect();
        let was = b.clone();
        hold_physical(&mut b, &model, &[true; 3], 2 * nd);
        let gains: f64 = b[..nd].iter().sum();
        assert!((-1e-12..=2.0 + 1e-12).contains(&gains), "{gains}");
        close(b[nd..].iter().sum(), 0.0, 1e-12, "phases");
        for part in 0..2 {
            let at = part * nd..(part + 1) * nd;
            let most: Vec<f64> = model[at.clone()]
                .iter()
                .map(|m| (2.0 * m.abs()).max(4.0))
                .collect();
            let bounded: Vec<f64> = was[at.clone()]
                .iter()
                .zip(&most)
                .map(|(v, m)| v.clamp(-m, *m))
                .collect();
            let sum: f64 = bounded.iter().sum();
            let wanted = if part == 0 { sum.clamp(0.0, 2.0) } else { 0.0 };
            // Values inside their bounds moved by one shift, those at a bound by no more than it.
            let moved: Vec<f64> = b[at.clone()]
                .iter()
                .zip(&bounded)
                .map(|(a, b)| a - b)
                .collect();
            let shift = moved
                .iter()
                .fold(0.0f64, |m, v| if v.abs() > m.abs() { *v } else { m });
            assert!(shift * (wanted - sum) >= 0.0);
            for ((v, moved), most) in b[at].iter().zip(&moved).zip(&most) {
                assert!(v.abs() <= *most, "{v} over {most}");
                if v.abs() < most * (1.0 - 1e-12) {
                    close(*moved, shift, 1e-12, "one shift for all");
                } else {
                    held += 1;
                }
            }
        }
    }
    assert!(held > 100, "the bound was reached: {held}");
    // A drive that is not live keeps its value.
    let mut b = vec![3.0, 0.0, 3.0, 1.0, 0.0, 0.0];
    hold_physical(&mut b, &[0.0; 6], &[true, false, true], 6);
    assert_eq!(b, vec![1.0, 0.0, 1.0, 0.5, 0.0, -0.5]);
}

// ---------------------------------------------------------------------------
// The fit
// ---------------------------------------------------------------------------

/// `x` with `a x = b` by Gauss's elimination with pivoting.
fn eliminate(mut a: Vec<Vec<f64>>, mut b: Vec<f64>) -> Vec<f64> {
    let n = b.len();
    for i in 0..n {
        let p = (i..n)
            .max_by(|&p, &q| a[p][i].abs().total_cmp(&a[q][i].abs()))
            .unwrap();
        a.swap(i, p);
        b.swap(i, p);
        for r in 0..n {
            if r != i {
                let f = a[r][i] / a[i][i];
                for c in i..n {
                    a[r][c] -= f * a[i][c];
                }
                b[r] -= f * b[i];
            }
        }
    }
    (0..n).map(|i| b[i] / a[i][i]).collect()
}

#[test]
fn the_fit_is_the_damped_weighted_least_squares_one() {
    let mut rng = Rng::new(5);
    let (nc, nd) = (5, 3);
    for apart in [true, false] {
        let mut rules = defaults(nc, nd);
        rules.level_apart = apart;
        rules.damping = 0.2;
        for _ in 0..50 {
            let b: Vec<f64> = (0..nc * 6).map(|_| rng.normal()).collect();
            let model: Vec<f64> = (0..nc * 6).map(|_| 1.2 * rng.normal()).collect();
            let e: Vec<f64> = (0..nc).map(|_| rng.normal()).collect();
            let mut w: Vec<f64> = (0..nc).map(|_| rng.uniform()).collect();
            w[2] = 0.0;
            let x = fit(&rules, &b, &model, &e, &w, &[true; 3], &[1.0; 3]).unwrap();

            let level = |k: usize| (0..nd).map(|i| b[k * 6 + i]).sum::<f64>();
            let common = if apart {
                (0..nc).map(|k| w[k] * level(k) * e[k]).sum::<f64>()
                    / (0..nc).map(|k| w[k] * level(k).powi(2)).sum::<f64>()
            } else {
                0.0
            };
            let size = |m: &[f64]| (0..nc * 6).map(|i| w[i / 6] * m[i] * m[i]).sum::<f64>();
            let penalty = 0.2 / 6.0 * size(&b).max(size(&model));
            let mut a = vec![vec![0.0; 6]; 6];
            let mut rhs = vec![0.0; 6];
            for i in 0..6 {
                a[i][i] = penalty;
                for k in 0..nc {
                    rhs[i] += w[k] * b[k * 6 + i] * (e[k] - common * level(k));
                    for j in 0..6 {
                        a[i][j] += w[k] * b[k * 6 + i] * b[k * 6 + j];
                    }
                }
            }
            let y = eliminate(a, rhs);
            let mean = (y[3] + y[4] + y[5]) / 3.0;
            for i in 0..3 {
                close(x[i], y[i] + common, 1e-12, "gain");
                close(x[3 + i], y[3 + i] - mean, 1e-12, "phase");
            }
            close(x[3] + x[4] + x[5], 0.0, 1e-15, "mean phase");
        }
    }
}

#[test]
fn an_error_of_level_alone_comes_out_as_one_common_gain() {
    let mut rng = Rng::new(6);
    let (nc, nd) = (4, 3);
    let h = random_h(&mut rng, nc, nd);
    let s = random_psd(&mut rng, nd, 1.0);
    let (level, part) = parts(&h, &s, nc, nd);
    let b = from_model(&level, &part, nd, 2 * nd);
    let off = [0.6; 4];
    let weights = [1.0, 0.4, 0.9, 0.2];
    let mut rules = defaults(nc, nd);
    let x = fit(&rules, &b, &b, &off, &weights, &[true; 3], &[1.0; 3]).unwrap();
    for i in 0..nd {
        close(x[i], 0.3, 1e-12, "gain");
        close(x[nd + i], 0.0, 1e-12, "phase");
    }
    // Together with the rest it is held back, and unevenly.
    rules.level_apart = false;
    rules.damping = 0.5;
    let x = fit(&rules, &b, &b, &off, &weights, &[true; 3], &[1.0; 3]).unwrap();
    assert!((x[0] - x[1]).abs() > 1e-3 && x[0] < 0.299, "{x:?}");
}

#[test]
fn no_usable_control_and_no_live_drive_give_no_correction() {
    let rules = defaults(2, 2);
    let b = [1.0, 1.0, 0.1, -0.1, 0.5, 1.5, 0.2, -0.2];
    assert!(fit(
        &rules,
        &b,
        &b,
        &[1.0, 1.0],
        &[0.0, 0.0],
        &[true; 2],
        &[1.0; 2]
    )
    .is_none());
    assert!(fit(
        &rules,
        &b,
        &b,
        &[1.0, 1.0],
        &[1.0, 1.0],
        &[false; 2],
        &[1.0; 2]
    )
    .is_none());
    let one = fit(
        &rules,
        &b,
        &b,
        &[1.0, 1.0],
        &[1.0, 1.0],
        &[true, false],
        &[1.0; 2],
    )
    .unwrap();
    assert!(one[0] != 0.0 && one[1] == 0.0 && one[3] == 0.0, "{one:?}");
}

// ---------------------------------------------------------------------------
// Limits
// ---------------------------------------------------------------------------

#[test]
fn a_common_rise_leaves_out_what_is_not_read_and_a_common_fall_does_not() {
    // The first two drives move the first two controls, the third drive only the third control.
    let rules = defaults(3, 3);
    let mut b = vec![0.0; 18];
    for (k, i, v) in [
        (0, 0, 1.4),
        (0, 1, 0.6),
        (1, 0, 0.5),
        (1, 1, 1.5),
        (2, 2, 2.0),
    ] {
        b[k * 6 + i] = v;
    }
    let gains = |e: f64, w: [f64; 3], seen: [f64; 3]| {
        let x = fit(&rules, &b, &b, &[e; 3], &w, &[true; 3], &seen).unwrap();
        [x[0], x[1], x[2]]
    };
    let blind = [1.0, 1.0, 0.0];
    for (got, want) in [
        (gains(0.6, [1.0; 3], [1.0; 3]), [0.3; 3]),
        (gains(0.6, blind, blind), [0.3, 0.3, 0.0]),
        (gains(-0.6, blind, blind), [-0.3; 3]),
        // Half of the second drive's effect is read, so it goes half as far as the first, and the
        // two together still make up the error of the one control read: 1.4 g + 0.6 g / 2 = 0.6.
        (
            gains(0.6, [1.0, 0.0, 0.0], [1.0, 0.5, 0.0]),
            [0.6 / 1.7, 0.3 / 1.7, 0.0],
        ),
    ] {
        for i in 0..3 {
            close(got[i], want[i], 1e-12, "gain");
        }
    }
}

#[test]
fn an_excess_correlation_is_shortened_at_its_own_phase() {
    let c = C64::from_polar(0.99 * 6.0f64.sqrt(), 0.7);
    let mut s = vec![C64::new(2.0, 0.0), c, c.conj(), C64::new(3.0, 0.0)];
    limit_correlation(&mut s, 2, 0.95);
    close(coherence(&s, 2, 0, 1).sqrt(), 0.95, 1e-14, "correlation");
    close(s[1].arg(), 0.7, 1e-14, "phase");
    assert_eq!((s[0].re, s[3].re), (2.0, 3.0));
    // One under the limit is left to the last bit.
    let was = s.clone();
    limit_correlation(&mut s, 2, 0.95);
    assert_eq!(s, was);
}

#[test]
fn a_matrix_the_shortening_spoils_is_replaced_by_the_nearest_that_is_not() {
    // Three drives of rank one with one pair in opposition: shortening leaves an eigenvalue below
    // zero.
    let mut rng = Rng::new(7);
    let nd = 4;
    let (mut repaired, mut over) = (0, 0.0f64);
    for _ in 0..200 {
        let v: Vec<C64> = (0..2 * nd).map(|_| rng.cnormal()).collect();
        let mut s = vec![ZERO; nd * nd];
        for i in 0..nd {
            for l in 0..nd {
                s[i * nd + l] = v[i] * v[l].conj() + v[nd + i] * v[nd + l].conj() * 0.05;
            }
        }
        let mut short = s.clone();
        for i in 0..nd {
            for l in 0..nd {
                let c = coherence(&s, nd, i, l).sqrt();
                if i != l && c > 0.9 {
                    short[i * nd + l] = s[i * nd + l] * (0.9 / c);
                }
            }
        }
        limit_correlation(&mut s, nd, 0.9);
        let (values, _) = eigh_jacobi(&s, nd);
        let top = values.iter().fold(0.0f64, |m, v| m.max(*v));
        assert!(values.iter().all(|v| *v >= -1e-14 * top), "{values:?}");
        // The distance to the shortened matrix is what the negative eigenvalues alone make it.
        let (values, _) = eigh_jacobi(&short, nd);
        let least: f64 = values
            .iter()
            .map(|v| v.min(0.0).powi(2))
            .sum::<f64>()
            .sqrt();
        let far: f64 = s
            .iter()
            .zip(&short)
            .map(|(a, b)| (a - b).norm_sqr())
            .sum::<f64>()
            .sqrt();
        close(far, least, 1e-12 * top, "distance");
        repaired += usize::from(least > 1e-6 * top);
        for i in 0..nd {
            for l in 0..i {
                over = over.max(coherence(&s, nd, i, l).sqrt() - 0.9);
            }
        }
    }
    assert!(repaired > 20, "{repaired} repaired");
    println!("{repaired} of 200 repaired, {over:.3e} over the limit at most");
}

#[test]
fn a_correction_is_shortened_until_every_change_is_inside_its_limit() {
    let mut rng = Rng::new(8);
    let (nc, nd) = (4, 3);
    let (mut whole, mut short, mut again) = (0, 0, 0);
    let mut tightest = 1.0f64;
    for (level_db, turn) in [(0.5, 2.0), (0.5, 30.0), (3.0, 2.0), (3.0, 30.0)] {
        let mut rules = defaults(nc, nd);
        rules.level_step = level_db / DB;
        rules.phase_step = f64::to_radians(turn);
        for n in 0..600 {
            let h = random_h(&mut rng, nc, nd);
            let s = random_psd(&mut rng, nd, 1.0);
            let (before, part) = parts(&h, &s, nc, nd);
            // A matrix that is wrong, so the prediction and the fit disagree.
            let b: Vec<f64> = from_model(&before, &part, nd, 2 * nd)
                .iter()
                .map(|v| v + 0.5 * rng.normal())
                .collect();
            let size = if n % 2 == 0 { 0.6 } else { 0.01 };
            let x: Vec<f64> = (0..2 * nd).map(|_| size * rng.normal()).collect();
            let expected: Vec<f64> = b
                .chunks(2 * nd)
                .map(|r| r.iter().zip(&x).map(|(b, x)| b * x).sum())
                .collect();
            let (kept, drive, after) =
                within_limits(&rules, &h, &s, &before, &[1.0; 4], &x, &expected).unwrap();
            let most = rules.level_step * (1.0 + 1e-9);
            assert!(x[..nd].iter().all(|g| 2.0 * (g * kept).abs() <= most));
            assert!(expected.iter().all(|e| (e * kept).abs() <= most));
            for (a, b) in after.iter().zip(&before) {
                assert!((a / b).ln().abs() <= most);
            }
            let turned = rules.phase_step * (1.0 + 1e-9);
            assert!(x[nd..].iter().all(|p| (p * kept).abs() <= turned));
            // It is the correction asked for, shorter, and no shorter than it must be.
            let want = moved(&s, &x.iter().map(|v| v * kept).collect::<Vec<_>>(), nd);
            assert_eq!(drive, want);
            if kept == 1.0 {
                whole += 1;
                continue;
            }
            short += 1;
            let at_limit = x[..nd]
                .iter()
                .map(|g| 2.0 * (g * kept).abs())
                .chain(expected.iter().map(|e| (e * kept).abs()))
                .chain(after.iter().zip(&before).map(|(a, b)| (a / b).ln().abs()))
                .fold(0.0f64, f64::max)
                / rules.level_step;
            let turning = x[nd..].iter().fold(0.0f64, |m, p| m.max((p * kept).abs()));
            let most = at_limit.max(turning / rules.phase_step);
            tightest = tightest.min(most);
            let linear = x[..nd]
                .iter()
                .all(|g| 2.0 * (g * kept).abs() < 0.999 * rules.level_step)
                && expected
                    .iter()
                    .all(|e| (e * kept).abs() < 0.999 * rules.level_step)
                && turning < 0.999 * rules.phase_step;
            again += usize::from(linear);
        }
    }
    assert!(
        whole > 100 && short > 300 && again > 30,
        "{whole} {short} {again}"
    );
}

#[test]
fn a_silent_line_comes_back_as_small_uncorrelated_drives() {
    let reaches = [true, false, true];
    let mut s = vec![ZERO; 9];
    assert!(raise_to_floor(&mut s, 0.5, &reaches));
    assert_eq!(s[0], C64::new(0.25, 0.0));
    assert_eq!(s[8], C64::new(0.25, 0.0));
    assert_eq!(s.iter().filter(|v| **v != ZERO).count(), 2);
    // A drive with some power keeps its shape, one above the floor is left, and no floor does
    // nothing.
    let mut s = vec![
        C64::new(0.1, 0.0),
        C64::new(0.0, 0.05),
        C64::new(0.0, -0.05),
        C64::new(0.1, 0.0),
    ];
    assert!(raise_to_floor(&mut s, 0.4, &[true; 2]));
    close(s[0].re, 0.2, 1e-15, "power");
    close(s[1].im, 0.1, 1e-15, "cross term");
    assert!(!raise_to_floor(&mut s, 0.4, &[true; 2]));
    assert!(!raise_to_floor(&mut [ZERO; 4], 0.0, &[true; 2]));
}

// ---------------------------------------------------------------------------
// Resonances
// ---------------------------------------------------------------------------

#[test]
fn the_running_median_is_the_sorted_one() {
    let mut rng = Rng::new(9);
    let n = 400;
    // Few distinct values, zeros among them, so equal ones are common.
    let v: Vec<f64> = (0..n)
        .map(|_| (6.0 * rng.uniform()).floor() * 0.1)
        .collect();
    let half: Vec<usize> = (0..n).map(|i| (i / 6).min(i).min(n - 1 - i)).collect();
    let fast = running_median(&v, &half);
    for i in 0..n {
        let mut w = v[i - half[i]..=i + half[i]].to_vec();
        w.sort_by(f64::total_cmp);
        assert_eq!(fast[i], w[half[i]], "line {i}");
    }
}

/// A setup of `nc` controls and two drives on `lines` lines, everything specified at 1, with
/// the controls' frequency responses of size `size(control, line)`.
fn sized(nc: usize, lines: usize, size: impl Fn(usize, usize) -> f64) -> (MimoSetup, MatrixStack) {
    let mut s = Synthetic::random(3, nc, 2, lines);
    let mut frf = MatrixStack::zeros(lines, nc, 2);
    for l in 0..lines {
        for c in 0..nc {
            s.setup.reference.set(l, c, c, C64::new(1.0, 0.0));
            frf.set(l, c, 0, C64::new(0.6 * size(c, l), 0.0));
            frf.set(l, c, 1, C64::new(0.0, 0.8 * size(c, l)));
        }
    }
    (s.setup, frf)
}

fn peaks_of(setup: &MimoSetup, frf: &MatrixStack, specified: Option<&[f64]>) -> Vec<f64> {
    let nb = setup.band.1 - setup.band.0;
    let all = vec![1.0; nb * setup.controls];
    peaks(setup, frf, specified.unwrap_or(&all), 1.0 / 6.0)
}

#[test]
fn a_line_that_stands_out_is_measured_against_its_neighbors() {
    let one = |c: usize, l: usize| if c == 1 && l == 150 { 10.0 } else { 1.0 };
    // Three lines from an end of the band is the nearest a line can be compared.
    let (mut setup, frf) = sized(3, 256, one);
    for (band, seen) in [
        ((147, 200), 10.0),
        ((148, 200), 1.0),
        ((100, 154), 10.0),
        ((100, 153), 1.0),
    ] {
        setup.band = band;
        assert_eq!(peaks_of(&setup, &frf, None)[150 - band.0], seen, "{band:?}");
    }
    let (setup, frf) = sized(3, 256, one);
    let lo = setup.band.0;
    let p = peaks_of(&setup, &frf, None);
    for (i, p) in p.iter().enumerate() {
        if i + lo == 150 {
            close(*p, 10.0, 1e-14, "peak");
        } else {
            assert_eq!(*p, 1.0, "line {}", i + lo);
        }
    }
    // Two controls stand out on one line: the larger counts, and the other when that one has
    // nothing specified.
    let nb = p.len();
    let (both, two) = sized(3, 256, |c, l| match (c, l) {
        (0, 150) => 4.0,
        (2, 150) => 7.0,
        _ => 1.0,
    });
    close(
        peaks_of(&both, &two, None)[150 - lo],
        7.0,
        1e-14,
        "the larger",
    );
    let first_two: Vec<f64> = (0..nb * 3).map(|i| f64::from(i % 3 != 2)).collect();
    close(
        peaks_of(&both, &two, Some(&first_two))[150 - lo],
        4.0,
        1e-14,
        "the larger of those specified",
    );
    // On a control with nothing specified it does not count.
    let mut specified = vec![1.0; nb * 3];
    specified
        .iter_mut()
        .skip(1)
        .step_by(3)
        .for_each(|t| *t = 0.0);
    assert!(peaks_of(&setup, &frf, Some(&specified))
        .iter()
        .all(|p| (p - 1.0).abs() < 1e-14));

    // The factor it gives, its least value, and off.
    let mut cfg = BroydenConfig {
        peak_slowing: 0.3,
        ..Default::default()
    };
    let law = BroydenCongruenceLaw::new(&setup, &cfg).unwrap();
    close(law.slowing(10.0), 1.0 / (1.0 + 9.0 * 0.3), 1e-15, "factor");
    assert_eq!(law.slowing(1.0), 1.0);
    assert_eq!(law.slowing(0.2), 1.0);
    assert_eq!(law.slowing(1e6), 0.25);
    cfg.peak_slowing = 0.0;
    assert_eq!(
        BroydenCongruenceLaw::new(&setup, &cfg)
            .unwrap()
            .slowing(10.0),
        1.0
    );
}

#[test]
fn a_peak_is_the_size_over_the_median_within_the_reach() {
    // Random sizes, equal ones and lines that answer nothing among them, on the whole grid.
    let mut rng = Rng::new(31);
    let (nc, lines) = (3, 400);
    let sizes: Vec<f64> = (0..nc * lines)
        .map(|_| (8.0 * rng.uniform()).floor() * 0.5)
        .collect();
    let (mut setup, frf) = sized(nc, lines, |c, l| sizes[l * nc + c]);
    for (band, reach) in [((0, 400), 1.0 / 6.0), ((30, 390), 0.5), ((100, 260), 0.05)] {
        setup.band = band;
        let nb = band.1 - band.0;
        let specified: Vec<f64> = (0..nb * nc).map(|i| f64::from(i % 7 != 0)).collect();
        let got = peaks(&setup, &frf, &specified, reach);
        let mut away = 0;
        for l in band.0..band.1 {
            // Lines below that are within the reach and in the band, and as many above.
            let mut beside = 0;
            while l > band.0 + beside
                && l + beside + 1 < band.1
                && (l as f64 / (l - beside - 1) as f64).log2() <= reach
            {
                beside += 1;
            }
            let mut want: Option<f64> = None;
            for c in (0..nc).filter(|c| specified[(l - band.0) * nc + c] > 0.0) {
                let mut around: Vec<f64> = (l - beside..=l + beside)
                    .map(|k| sizes[k * nc + c])
                    .collect();
                around.sort_by(f64::total_cmp);
                let quotient = if around[beside] > 0.0 {
                    sizes[l * nc + c] / around[beside]
                } else {
                    1.0
                };
                want = Some(want.map_or(quotient, |w| w.max(quotient)));
            }
            let want = if beside < 3 { 1.0 } else { want.unwrap_or(1.0) };
            close(got[l - band.0], want, 1e-14 * want.max(1.0), "peak");
            away += usize::from(want > 1.0);
        }
        assert!(away > 50, "{away} lines over their neighbors");
    }
}

#[test]
fn a_dip_and_a_steady_slope_are_not_peaks() {
    let slow = |setup: &MimoSetup, frf: &MatrixStack| -> Vec<f64> {
        let law = BroydenCongruenceLaw::new(setup, &BroydenConfig::default()).unwrap();
        peaks_of(setup, frf, None)
            .iter()
            .map(|p| law.slowing(*p))
            .collect()
    };
    let (setup, frf) = sized(2, 256, |_, l| if l == 150 { 0.01 } else { 1.0 });
    assert!(slow(&setup, &frf).iter().all(|f| *f == 1.0));
    for rule in [
        |l: f64| l.powi(2),
        |l: f64| l.powi(-2),
        |l: f64| (l / 20.0).exp(),
        |l: f64| (-l / 20.0).exp(),
    ] {
        // Equal on both controls, so that the line itself is the median to the last bit.
        let (setup, frf) = sized(2, 256, |_, l| rule(l as f64 + 1.0));
        let f = slow(&setup, &frf);
        assert!(f.iter().all(|f| *f == 1.0), "{f:?}");
    }
}

#[test]
fn too_few_neighbors_make_no_peak() {
    // A sixth of an octave under line 27 holds fewer than three lines.
    let (setup, frf) = sized(2, 256, |_, l| if l % 5 == 2 { 10.0 } else { 1.0 });
    let mut low = setup.clone();
    low.band = (2, 26);
    assert!(peaks_of(&low, &frf, None).iter().all(|p| *p == 1.0));
    low.band = (100, 101);
    assert_eq!(peaks_of(&low, &frf, None), vec![1.0]);
    assert!(peaks_of(&setup, &frf, None).iter().any(|p| *p > 5.0));
    // Nothing around it either: no size to compare with.
    let (setup, frf) = sized(2, 256, |_, l| if l == 150 { 1.0 } else { 0.0 });
    assert!(peaks_of(&setup, &frf, None).iter().all(|p| *p == 1.0));
}

// ---------------------------------------------------------------------------
// What the law remembers
// ---------------------------------------------------------------------------

fn step(
    law: &mut BroydenCongruenceLaw,
    s: &Synthetic,
    response: &HermitianStack,
    played: &HermitianStack,
    l: u64,
) -> MimoLoopOutputs {
    let csd = cross(&s.plant, played);
    let inputs = s.inputs(response, played, &csd, l, &NEEDS);
    if l == 0 {
        law.seed(&inputs)
    } else {
        law.iterate(&inputs)
    }
    .expect("a loop")
}

fn law_for(s: &Synthetic, cfg: BroydenConfig) -> BroydenCongruenceLaw {
    BroydenCongruenceLaw::new(&s.setup, &cfg).expect("the law")
}

fn imperfect(seed: u64, nc: usize, nd: usize) -> Synthetic {
    let mut s = Synthetic::random(seed, nc, nd, 64);
    s.frf = perturbed(&s.plant, seed, 0.1);
    s
}

fn report(out: &MimoLoopOutputs, key: &str) -> Vec<f64> {
    match &out
        .diagnostics
        .iter()
        .find(|d| d.key == key)
        .expect("declared")
        .data
    {
        DiagnosticData::PerLine(v) => v.clone(),
        DiagnosticData::Scalar(v) => vec![*v],
        other => panic!("{other:?}"),
    }
}

#[test]
fn with_nothing_learned_the_matrix_is_the_mixture_of_what_it_was_and_the_model() {
    for share in [1.0, 0.3] {
        let s = imperfect(11, 4, 3);
        let mut law = law_for(
            &s,
            BroydenConfig {
                learning_rate: 0.0,
                model_share: share,
                ..Default::default()
            },
        );
        let mut played = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
        let mut old: Vec<Sensitivities> = Vec::new();
        for l in 1..5 {
            let base: Vec<Vec<C64>> = law
                .state
                .as_ref()
                .unwrap()
                .lines
                .iter()
                .map(|x| x.command.clone())
                .collect();
            let y = s.respond(&played, l);
            let out = step(&mut law, &s, &y, &played, l);
            assert!(report(&out, "learned").iter().all(|v| *v == 0.0));
            let mut new = Vec::new();
            for (i, base) in base.iter().enumerate() {
                let line = &law.state.as_ref().unwrap().lines[i];
                let (level, part) = parts(s.frf.line(s.setup.band.0 + i), base, 4, 3);
                let model = from_model(&level, &part, 3, 6);
                let b = &line.past.as_ref().unwrap().b;
                for (u, (b, m)) in b.iter().zip(&model).enumerate() {
                    let was = old.get(i).map_or(*m, |o| o[u]);
                    if share == 1.0 {
                        assert_eq!(b, m, "the frequency response's own");
                    }
                    close(*b, (1.0 - share) * was + share * m, 1e-12, "mixture");
                }
                new.push(b.clone());
            }
            old = new;
            played = out.drive;
        }
    }
}

#[test]
fn the_drive_is_moved_by_the_solution_times_the_gain_the_slowing_and_the_shortening() {
    let (nc, nd) = (4, 3);
    let mut s = imperfect(18, nc, nd);
    for h in [&mut s.plant, &mut s.frf] {
        h.line_mut(30).iter_mut().for_each(|v| *v *= 10.0);
    }
    let cfg = BroydenConfig {
        convergence: 0.8,
        level_step_db: 1.5,
        phase_step_deg: 4.0,
        ceiling_db: 20.0,
        peak_slowing: 0.25,
        first_drive_cut_db: 0.0,
        ..Default::default()
    };
    let mut law = law_for(&s, cfg);
    let lo = s.setup.band.0;
    let mut played = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    let (mut shortened, mut whole, mut slowed, mut turned) = (0, 0, 0, 0.0f64);
    for l in 1..6 {
        let before: Vec<Vec<C64>> = law
            .state
            .as_ref()
            .unwrap()
            .lines
            .iter()
            .map(|x| x.command.clone())
            .collect();
        let y = s.respond(&played, l);
        let out = step(&mut law, &s, &y, &played, l);
        let (kept, slow) = (report(&out, "kept_step"), report(&out, "peak_step"));
        for (i, base) in before.iter().enumerate() {
            let line = &law.state.as_ref().unwrap().lines[i];
            let past = line.past.as_ref().unwrap();
            let k = lo + i;
            let errors: Vec<f64> = (0..nc)
                .map(|c| detmath::ln(s.setup.reference.get(k, c, c).re / y.get(k, c, c).re))
                .collect();
            let (level, part) = parts(s.frf.line(k), base, nc, nd);
            let model = from_model(&level, &part, nd, 2 * nd);
            let weights: Vec<f64> = s.coherence[k * nc..(k + 1) * nc].to_vec();
            let rules = defaults(nc, nd);
            let x = fit(
                &rules, &past.b, &model, &errors, &weights, &[true; 3], &[1.0; 3],
            )
            .unwrap();
            let x: Vec<f64> = x.iter().map(|v| v * 0.8 * slow[k] * kept[k]).collect();
            for d in 0..nd {
                close(past.phases[d], x[nd + d], 1e-15, "phase");
                turned = turned.max(x[nd + d].abs());
            }
            let want = moved(base, &x, nd);
            let size: f64 = (0..nd).map(|d| want[d * nd + d].re).sum();
            for (a, b) in line.command.iter().zip(&want) {
                assert!((a - b).norm() <= 1e-15 * size, "loop {l}, line {k}");
            }
            shortened += usize::from(kept[k] < 1.0);
            whole += usize::from(kept[k] == 1.0);
            slowed += usize::from(slow[k] < 0.5);
        }
        played = out.drive;
    }
    assert!(shortened > 20 && whole > 20 && slowed >= 5 && turned > 0.02);
}

#[test]
fn a_command_that_did_not_change_teaches_nothing() {
    let s = imperfect(12, 3, 2);
    let mut law = law_for(&s, BroydenConfig::default());
    let first = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    // Readings right on the reference: no correction.
    let same = step(&mut law, &s, &s.setup.reference, &first, 1);
    assert_eq!(report(&same, "correction_db"), vec![0.0]);
    let wild = s.respond(&first, 2);
    let out = step(&mut law, &s, &wild, &first, 2);
    assert!(report(&out, "learned").iter().all(|v| *v == 0.0));
    assert!(out.drive.is_finite());
    let out = step(&mut law, &s, &s.respond(&out.drive, 3), &out.drive, 3);
    assert!(report(&out, "learned")[s.setup.band.0..s.setup.band.1].contains(&1.0));
}

#[test]
fn no_line_learns_from_a_change_under_the_threshold() {
    let s = imperfect(13, 4, 3);
    let least = 0.4;
    let mut law = law_for(
        &s,
        BroydenConfig {
            least_change_db: least,
            ..Default::default()
        },
    );
    let mut played = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    let mut before: Option<HermitianStack> = None;
    let (mut learned, mut not) = (0, 0);
    for l in 1..12 {
        let y = s.respond(&played, l);
        let out = step(&mut law, &s, &y, &played, l);
        if let Some(before) = &before {
            for (line, was) in report(&out, "learned").iter().enumerate() {
                if line < s.setup.band.0 || line >= s.setup.band.1 {
                    assert_eq!(*was, 0.0);
                    continue;
                }
                let change = (0..3)
                    .map(|d| {
                        let r = played.get(line, d, d).re / before.get(line, d, d).re;
                        (10.0 * r.log10()).abs()
                    })
                    .fold(0.0f64, f64::max);
                if *was == 1.0 {
                    assert!(change > least - 1e-9, "line {line}: {change} dB");
                    learned += 1;
                } else {
                    assert!(change < least + 1e-9, "line {line}: {change} dB");
                    not += 1;
                }
            }
        }
        before = Some(played);
        played = out.drive;
    }
    assert!(learned > 20 && not > 20, "{learned} learned, {not} did not");
}

#[test]
fn readings_that_swing_wildly_leave_the_matrix_physical() {
    let mut s = imperfect(14, 4, 3);
    s.eps = 0.0;
    let mut law = law_for(
        &s,
        BroydenConfig {
            learning_rate: 1.0,
            model_share: 0.0,
            least_change_db: 0.0,
            ..Default::default()
        },
    );
    let mut played = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    let mut largest = 0.0f64;
    for l in 1..30 {
        // Every control 30 dB over or under, in a pattern of its own that turns over each loop.
        let mut y = s.setup.reference.clone();
        let by: Vec<f64> = (0..64 * 4)
            .map(|k| {
                if (l as usize + k % 4 / (1 + k / 4 % 3)).is_multiple_of(2) {
                    1e3
                } else {
                    1e-3
                }
            })
            .collect();
        y.diagonal_congruence(&by).unwrap();
        let old: Vec<Vec<C64>> = law
            .state
            .as_ref()
            .unwrap()
            .lines
            .iter()
            .map(|x| x.command.clone())
            .collect();
        let out = step(&mut law, &s, &y, &played, l);
        assert!(out.drive.is_finite());
        for (i, line) in law.state.as_ref().unwrap().lines.iter().enumerate() {
            let (level, part) = parts(s.frf.line(s.setup.band.0 + i), &old[i], 4, 3);
            let model = from_model(&level, &part, 3, 6);
            for (row, m) in line.past.as_ref().unwrap().b.chunks(6).zip(model.chunks(6)) {
                let sum: f64 = row[..3].iter().sum();
                assert!((-1e-12..=2.0 + 1e-12).contains(&sum), "{sum}");
                close(row[3..].iter().sum(), 0.0, 1e-12, "phases");
                for (v, m) in row.iter().zip(m) {
                    let most = (2.0 * m.abs()).max(4.0);
                    largest = largest.max(v.abs() / most);
                }
            }
        }
        played = out.drive;
    }
    println!("largest sensitivity over its bound: {largest}");
    assert!(largest > 0.9 && largest <= 1.0 + 1e-12, "{largest}");
}

/// One in-band line in four.
fn some(s: &Synthetic) -> Vec<bool> {
    (0..s.setup.band.1 - s.setup.band.0)
        .map(|i| i % 4 == 1)
        .collect()
}

fn same_lines(a: &HermitianStack, b: &HermitianStack, lines: impl Iterator<Item = usize>) {
    let mut n = 0;
    for l in lines {
        assert_eq!(a.line(l), b.line(l), "line {l}");
        n += 1;
    }
    assert!(n > 0);
}

#[test]
fn a_law_given_some_lines_corrects_them_as_the_whole_law_would() {
    let s = imperfect(15, 4, 3);
    let (lo, hi) = s.setup.band;
    let flags = some(&s);
    let flagged = |l: &usize| flags[l - lo];
    let mut all = law_for(&s, BroydenConfig::default());
    let mut part = law_for(&s, BroydenConfig::default());
    part.step_only(flags.clone());
    let first = step(&mut all, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    // A new first drive takes no notice of the flags.
    let (mut a, mut b) = (
        first.clone(),
        step(&mut part, &s, &s.sysid_response, &s.sysid_drive, 0).drive,
    );
    assert_eq!(a.data(), b.data());
    for l in 1..8 {
        // The other lines are played 20 dB away from what the law had.
        let mut played = b.clone();
        let by: Vec<f64> = (0..64)
            .map(|k| {
                if (lo..hi).contains(&k) && !flagged(&k) {
                    100.0
                } else {
                    1.0
                }
            })
            .collect();
        played.scale_lines(&by).unwrap();
        let ya = s.respond(&a, l);
        let yb = s.respond(&played, l);
        a = step(&mut all, &s, &ya, &a, l).drive;
        let out = step(&mut part, &s, &yb, &played, l);
        assert_eq!(report(&out, "lines_off_command"), vec![0.0]);
        assert_eq!(report(&out, "band_from_played"), vec![0.0]);
        b = out.drive;
        same_lines(&a, &b, (lo..hi).filter(flagged));
        same_lines(&first, &b, (lo..hi).filter(|k| !flagged(k)));
        assert_ne!(a.data(), first.data());
    }
    // A line that was left out has forgotten: its next correction is a first one.
    part.step_only(vec![true; hi - lo]);
    let forgotten = |law: &BroydenCongruenceLaw| -> Vec<bool> {
        let lines = &law.state.as_ref().unwrap().lines;
        lines.iter().map(|line| line.past.is_none()).collect()
    };
    let others: Vec<bool> = flags.iter().map(|f| !f).collect();
    assert_eq!(forgotten(&part), others);
    // So has one that had learned before it was left out.
    assert!(forgotten(&all).iter().all(|f| !f));
    all.step_only(flags.clone());
    let y = s.respond(&a, 8);
    step(&mut all, &s, &y, &a, 8);
    assert_eq!(forgotten(&all), others);
}

#[test]
fn a_line_handed_over_starts_from_that_drive_and_remembers_nothing() {
    let s = imperfect(16, 4, 3);
    let (lo, hi) = s.setup.band;
    let nb = hi - lo;
    let mut rng = Rng::new(17);
    let mut given = HermitianStack::zeros(nb, 3);
    let floor_of = |law: &BroydenCongruenceLaw| law.state.as_ref().unwrap().floors.clone();
    for i in 0..nb {
        let mut g = random_psd(&mut rng, 3, 0.01);
        // On some lines the first two drives are one source, which the law does not take.
        if i % 3 == 0 {
            let v = C64::new((g[0].re * g[4].re).sqrt(), 0.0);
            (g[1], g[3]) = (v, v);
            (g[2], g[5], g[6], g[7]) = (ZERO, ZERO, ZERO, ZERO);
        }
        for r in 0..3 {
            for c in r..3 {
                given.set(i, r, c, g[r * 3 + c]);
            }
        }
    }
    let mut law = law_for(&s, BroydenConfig::default());
    law.start_from(2, &given);
    assert!(law.state.is_none(), "nothing before the first drive");
    let mut played = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    for l in 1..4 {
        let y = s.respond(&played, l);
        played = step(&mut law, &s, &y, &played, l).drive;
    }
    let floors = floor_of(&law);
    // Twice, at another level: nothing of the first is left.
    let mut louder = given.clone();
    louder.scale_lines(&vec![4.0; nb]).unwrap();
    for drives in [&louder, &given] {
        for i in 0..nb {
            law.start_from(i, drives);
        }
        let state = law.state.as_ref().unwrap();
        for (i, line) in state.lines.iter().enumerate() {
            assert!(line.past.is_none());
            let mut want = full(drives, i);
            limit_correlation(&mut want, 3, 0.95);
            assert_eq!(line.command, want);
            if i % 3 == 0 {
                let (g, pair) = (&line.command, line.command[1].norm());
                close(
                    pair / (g[0].re * g[4].re).sqrt(),
                    0.95,
                    1e-12,
                    "correlation",
                );
            }
        }
    }
    law.start_from(nb + 5, &given);
    assert_eq!(floors, floor_of(&law));
    // The next correction is that of a law that never did anything else.
    let mut fresh = law_for(&s, BroydenConfig::default());
    step(&mut fresh, &s, &s.sysid_response, &s.sysid_drive, 0);
    for i in 0..nb {
        fresh.start_from(i, &given);
    }
    let on_band =
        |law: &BroydenCongruenceLaw| on_grid(&s.setup, &law.state.as_ref().unwrap().lines);
    let played = on_band(&law);
    let y = congruence(&s.plant, &played);
    let a = step(&mut law, &s, &y, &played, 4);
    let b = step(&mut fresh, &s, &y, &played, 1);
    assert_eq!(a.drive.data(), b.drive.data());
    assert!(report(&a, "learned").iter().all(|v| *v == 0.0));
}

#[test]
fn the_floor_is_a_share_of_what_a_truncated_inverse_would_drive() {
    let mut s = imperfect(18, 4, 4);
    // On one line a direction 300 times weaker than the strongest, which the truncation drops.
    let weak = common::plant_with_singular_values(18, 4, 4, 64, &[1.0, 0.5, 0.2, 1.0 / 300.0]);
    s.frf.line_mut(30).copy_from_slice(weak.line(30));
    let mut law = law_for(&s, BroydenConfig::default());
    step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0);
    let floors = law.state.as_ref().unwrap().floors.clone();
    let hp = hertzforge_sdm::linalg::pinv(&s.frf, Regularization::Truncated { rcond: 1e-2 })
        .unwrap()
        .0;
    let want = congruence(&hp, &s.setup.reference);
    for (i, f) in floors.iter().enumerate() {
        let w = 1e-6 * want.trace(s.setup.band.0 + i);
        close(*f, w, 1e-9 * w, "floor");
    }
    // Corrections leave it; a new first drive finds it again, a hundredth for ten times the FRF.
    let run = closed_loop(&mut law, &s, 5);
    assert_eq!(law.state.as_ref().unwrap().floors, floors);
    let mut ten = imperfect(18, 4, 4);
    ten.frf = s.frf.clone();
    ten.frf.data_mut().iter_mut().for_each(|h| *h *= 10.0);
    step(&mut law, &ten, &s.sysid_response, run.last(), 0);
    for (a, b) in law.state.as_ref().unwrap().floors.iter().zip(&floors) {
        close(*a, b / 100.0, 1e-9 * b / 100.0, "floor");
    }
}

#[test]
fn matrices_multiply_as_the_test_harness_does() {
    // `parts` against the plain product, complex and not square.
    let mut rng = Rng::new(19);
    let (nc, nd) = (3, 4);
    let h = random_h(&mut rng, nc, nd);
    let s = random_psd(&mut rng, nd, 1.0);
    let y = matmul(
        &matmul(&h, &s, nc, nd, nd),
        &common::ctrans(&h, nc, nd),
        nc,
        nd,
        nc,
    );
    for (k, level) in parts(&h, &s, nc, nd).0.iter().enumerate() {
        close(*level, y[k * nc + k].re, 1e-13, "level");
    }
}

#[test]
fn two_loops_on_a_line_worked_by_hand() {
    // H = [1 0; 0 1; 1 1], specified (1, 2, 3) and uncorrelated. H^T H = [2 1; 1 2], so
    // H^+ = [2 -1 1; -1 2 1] / 3 and the first drive is [9 -3; -3 12] / 9. Gains only.
    let mut s = Synthetic::random(1, 3, 2, 8);
    s.setup.band = (3, 4);
    s.setup.reference = HermitianStack::zeros(8, 3);
    let real = |v: f64| C64::new(v, 0.0);
    for (c, row) in [[1.0, 0.0], [0.0, 1.0], [1.0, 1.0]].iter().enumerate() {
        s.setup.reference.set(3, c, c, real(c as f64 + 1.0));
        for d in 0..2 {
            s.frf.set(3, c, d, real(row[d]));
        }
    }
    s.coherence = vec![1.0; 24];
    let mut law = law_for(
        &s,
        BroydenConfig {
            turn_phases: false,
            damping: 0.1,
            convergence: 1.0,
            model_share: 0.0,
            level_step_db: 6.0,
            ceiling_db: 20.0,
            learning_rate: 0.5,
            first_drive_cut_db: 0.0,
            ..Default::default()
        },
    );
    let first = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    let on = |g: &HermitianStack| [g.get(3, 0, 0).re, g.get(3, 0, 1).re, g.get(3, 1, 1).re];
    for (a, b) in on(&first).iter().zip([1.0, -1.0 / 3.0, 4.0 / 3.0]) {
        close(*a, b, 1e-14, "first drive");
    }
    let read = |v: [f64; 3]| {
        let mut y = HermitianStack::zeros(8, 3);
        (0..3).for_each(|c| y.set(3, c, c, real(v[c])));
        y
    };
    // The parts of each response are (1, 0), (0, 4/3) and (2/3, 1), so B = [2 0; 0 2; 0.8 1.2].
    // Read (2, 2, 2): errors (-0.693147, 0, 0.405465), common gain 2 (sum) / 12 = -0.047947,
    // what is left (-0.597253, 0.095894, 0.501359). Penalty 0.1 / 2 x 10.08 = 0.504, matrix
    // [5.144 0.96; 0.96 5.944], right side (-0.793419, 0.793419), so the rest is
    // (-0.184722, 0.163317) and the gains (-0.232669, 0.115370).
    let second = step(&mut law, &s, &read([2.0; 3]), &first, 1).drive;
    let gains = [-0.232669, 0.115370];
    let want = [
        (2.0f64 * gains[0]).exp(),
        -(gains[0] + gains[1]).exp() / 3.0,
        (2.0f64 * gains[1]).exp() * 4.0 / 3.0,
    ];
    for (a, b) in on(&second).iter().zip(want) {
        close(*a, b, 5e-6, "second drive");
    }
    // Expected log changes (-0.465338, 0.230740, -0.047691). The readings change by (-0.4, 0.3,
    // 0.1). With 64 averages the scatter is 0.03125, the shares 0.873890, 0.630128 and 0.067849,
    // the squared length 0.067445, and half is taken.
    let y = read([
        2.0 * (-0.4f64).exp(),
        2.0 * 0.3f64.exp(),
        2.0 * 0.1f64.exp(),
    ]);
    let out = step(&mut law, &s, &y, &second, 2);
    assert_eq!(report(&out, "learned")[3], 1.0);
    let b = &law.state.as_ref().unwrap().lines[0]
        .past
        .as_ref()
        .unwrap()
        .b;
    let by = [
        0.5 * 0.873890 * 0.065338 / 0.067445,
        0.5 * 0.630128 * 0.069260 / 0.067445,
        0.5 * 0.067849 * 0.147691 / 0.067445,
    ];
    for (k, model) in [[2.0, 0.0], [0.0, 2.0], [0.8, 1.2]].iter().enumerate() {
        for d in 0..2 {
            close(b[k * 2 + d], model[d] + by[k] * gains[d], 5e-6, "learned");
        }
    }
}

#[test]
fn a_drive_that_moves_nothing_read_keeps_what_was_learned_of_it_and_gains_nothing() {
    // Drive 3 alone moves controls 3 and 4, and moves no other. They fall silent for loops 4 and 5.
    let mut s = imperfect(71, 4, 3);
    for h in [&mut s.plant, &mut s.frf] {
        for l in 0..h.lines() {
            for (c, d) in [(0, 2), (1, 2), (2, 0), (2, 1), (3, 0), (3, 1)] {
                h.set(l, c, d, ZERO);
            }
        }
    }
    let mut law = law_for(&s, BroydenConfig::default());
    let mut played = step(&mut law, &s, &s.sysid_response, &s.sysid_drive, 0).drive;
    let mut kept = 0;
    for l in 1..=5 {
        let mut y = s.respond(&played, l);
        if l >= 4 {
            for k in 0..y.lines() {
                (2..4).for_each(|c| y.set(k, c, c, ZERO));
            }
        }
        played = step(&mut law, &s, &y, &played, l).drive;
        for line in &law.state.as_ref().unwrap().lines {
            let b = &line.past.as_ref().unwrap().b;
            if l >= 4 {
                for (c, d) in [(0, 2), (0, 5), (1, 2), (1, 5)] {
                    assert_eq!(b[c * 6 + d], 0.0, "loop {l}");
                }
                // The frequency response gives 2; what was learned is still there.
                for c in 2..4 {
                    assert!(b[c * 6 + 2] > 0.0, "loop {l}: {}", b[c * 6 + 2]);
                    kept += usize::from((b[c * 6 + 2] - 2.0).abs() > 0.01);
                }
            }
        }
    }
    assert!(kept > 50, "{kept} learned sensitivities kept");
}

#[test]
fn the_defaults_are_the_ones_fitted() {
    // Each is on the drive path: a change here is a change of what a test is driven with.
    let d = BroydenConfig::default();
    let numbers = [
        (d.regularization_amount, 0.001),
        (d.first_drive_cut_db, 9.0),
        (d.learning_rate, 0.6),
        (d.model_share, 0.05),
        (d.most_averages, 1000.0),
        (d.least_change_db, 0.1),
        (d.coherence_weighting, 1.0),
        (d.damping, 0.1),
        (d.convergence, 0.5),
        (d.level_step_db, 3.0),
        (d.phase_step_deg, 15.0),
        (d.peak_slowing, 1.0),
        (d.peak_reach_oct, 1.0 / 6.0),
        (d.peak_least, 0.25),
        (d.ceiling_db, 6.0),
        (d.most_correlation, 0.95),
        (d.played_tolerance_db, 1.0),
    ];
    for (i, (got, want)) in numbers.into_iter().enumerate() {
        assert_eq!(got, want, "setting {i}");
    }
    assert!(d.level_apart && d.turn_phases);
    assert_eq!(d.regularization, "truncated");
    assert_eq!(d.corrected_drive, "commanded");
}
