//! The drive the FRF update needs to measure an FRF.
//!
//! A loop measures the FRF only in the combinations of drives its drive excites
//! (`H1 = G_cd G_dd^-1`). A law's drive is often nearly coherent, or leaves one
//! shaker almost silent on some lines, and the FRF of the missing combinations
//! then comes from noise or stays as it was identified, whichever level the
//! structure was at. [`keep_measurable`] holds two floors under a law's drive
//! while the FRF is updated:
//!
//! - every drive has at least `min_drive` of the line's mean drive power;
//! - at most `max_correlation` of any drive's power can be predicted from the
//!   other drives (its multiple coherence with them), so each can be told apart.
//!
//! What is missing is added as power uncorrelated with everything else, or the
//! cross terms are scaled down, and a line that meets both floors is not changed.
//! A changed line whose predicted response would rise is then scaled down as a
//! whole until it does not, so the floors do not add to the test level the law
//! chose. That scaling uses the FRF the law used; the controller's ceilings and
//! limits hold whatever it gives.

use crate::support::{band_hermitian, over_line_chunks};
use crate::FrfUpdateSettings;
use hertzforge_sdm::linalg::{self, LinalgError};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};

/// The predicted response power on one line, each control's over its reference's,
/// so controls in different units count alike. Controls with no reference on the
/// line are left out.
fn response_power(g: &[C64], n: usize, h: &MatrixStack, reference: &[f64], line: usize) -> f64 {
    let (_, n_r, _) = h.dims();
    let mut sum = 0.0;
    for i in 0..n_r {
        let r = reference[line * n_r + i];
        if r <= 0.0 {
            continue;
        }
        let mut p = 0.0;
        for a in 0..n {
            let ha = h.get(line, i, a);
            p += ha.norm_sqr() * g[HermitianStack::packed_index(n, a, a)].re;
            for b in a + 1..n {
                let v = g[HermitianStack::packed_index(n, a, b)];
                p += 2.0 * (ha * v * h.get(line, i, b).conj()).re;
            }
        }
        sum += p / r;
    }
    sum
}

/// Hold the floors of `floors` under the drive `g` on the band's lines. `h` is the
/// FRF the law used and `reference` the reference's autospectra (line-major), both in
/// the law's space. Returns the lines changed.
pub fn keep_measurable(
    g: &mut HermitianStack,
    h: &MatrixStack,
    reference: &[f64],
    band: (usize, usize),
    floors: &FrfUpdateSettings,
) -> Result<usize, LinalgError> {
    let n = g.n();
    if n < 2 || !floors.holds_a_floor() {
        return Ok(0);
    }
    let per = HermitianStack::packed_len(n);
    let at = |a: usize, b: usize| HermitianStack::packed_index(n, a, b);
    let (first, nb) = (band.0, band.1 - band.0);
    let mut band_data = band_hermitian(g, band).data().to_vec();
    let done = over_line_chunks(&mut band_data, per, nb, |at_line, data| {
        let lines = data.len() / per;
        let mut unit = data.to_vec();
        let mut raised = vec![false; lines];
        for (k, x) in data.chunks_mut(per).enumerate() {
            let mean = (0..n).map(|a| x[at(a, a)].re.max(0.0)).sum::<f64>() / n as f64;
            let least = floors.min_drive * mean;
            for a in 0..n {
                if x[at(a, a)].re < least {
                    x[at(a, a)] = C64::new(least, 0.0);
                    raised[k] = true;
                }
            }
            let u = &mut unit[k * per..(k + 1) * per];
            for a in 0..n {
                for b in a..n {
                    let p = (x[at(a, a)].re * x[at(b, b)].re).max(0.0).sqrt();
                    u[at(a, b)] = if a == b {
                        C64::new(1.0, 0.0)
                    } else if p > 0.0 {
                        x[at(a, b)] / p
                    } else {
                        C64::new(0.0, 0.0)
                    };
                }
            }
        }
        // The smallest eigenvalue of the unit-diagonal matrix is a lower bound on the part
        // of every drive the others do not predict, and scaling the cross terms by `keep`
        // moves it to `1 - keep (1 - smallest)`.
        let unit = HermitianStack::from_packed(lines, n, unit).expect("same shape");
        let e = linalg::eigh(&unit)?;
        let own = 1.0 - floors.max_correlation;
        let mut changed = 0;
        for k in 0..lines {
            let line = first + at_line + k;
            let x = &mut data[k * per..(k + 1) * per];
            let smallest = e.values[k * n].max(0.0);
            let recorrelated = smallest < own;
            if recorrelated {
                let keep = floors.max_correlation / (1.0 - smallest);
                for a in 0..n {
                    for b in a + 1..n {
                        x[at(a, b)] *= keep;
                    }
                }
            }
            if !(raised[k] || recorrelated) {
                continue;
            }
            changed += 1;
            let was = response_power(g.line(line), n, h, reference, line);
            let is = response_power(x, n, h, reference, line);
            if was > 0.0 && is > was {
                for v in x.iter_mut() {
                    *v *= was / is;
                }
            }
        }
        Ok::<usize, LinalgError>(changed)
    });
    let mut changed = 0;
    for part in done {
        changed += part?;
    }
    if changed > 0 {
        let mut out = g.data().to_vec();
        out[first * per..band.1 * per].copy_from_slice(&band_data);
        *g = HermitianStack::from_packed(g.lines(), n, out).expect("same shape");
    }
    Ok(changed)
}

#[cfg(test)]
mod tests {
    use super::*;

    const N: usize = 4;
    const BAND: (usize, usize) = (1, 5);
    const LINES: usize = 6;

    fn floors(min_drive: f64, max_correlation: f64) -> FrfUpdateSettings {
        FrfUpdateSettings {
            updates: 4,
            min_drive,
            max_correlation,
        }
    }

    /// A complex FRF of `N + 1` controls that differs from line to line.
    fn frf() -> MatrixStack {
        let mut h = MatrixStack::zeros(LINES, N + 1, N);
        for l in 0..LINES {
            for i in 0..N + 1 {
                for j in 0..N {
                    let t = (1 + l + 3 * i + 7 * j) as f64;
                    h.set(
                        l,
                        i,
                        j,
                        C64::from_polar(1.0 + (t * 1.3).sin().abs(), t * 0.9),
                    );
                }
            }
        }
        h
    }

    /// One fully coherent direction whose last drive is `weak` times the others.
    fn coherent(weak: f64) -> HermitianStack {
        let mut g = HermitianStack::zeros(LINES, N);
        for l in BAND.0..BAND.1 {
            let v: Vec<C64> = (0..N)
                .map(|a| {
                    let size = if a == N - 1 { weak } else { 1.0 + a as f64 };
                    C64::from_polar(size, 0.7 * (a * (l + 1)) as f64)
                })
                .collect();
            for a in 0..N {
                for b in a..N {
                    g.set(l, a, b, v[a] * v[b].conj());
                }
            }
        }
        g
    }

    fn reference() -> Vec<f64> {
        (0..LINES * (N + 1)).map(|k| 0.5 + k as f64).collect()
    }

    /// Each drive's multiple coherence with the others, from the inverse of the
    /// two-sided matrix: `1 - 1 / (G_ii (G^-1)_ii)`.
    fn predicted_by_the_others(g: &HermitianStack, line: usize) -> Vec<f64> {
        let one = HermitianStack::from_packed(1, N, g.line(line).to_vec()).unwrap();
        let e = linalg::eigh(&one).unwrap();
        (0..N)
            .map(|i| {
                let inv: f64 = (0..N)
                    .map(|j| e.vectors.get(0, i, j).norm_sqr() / e.values[j].max(1e-300))
                    .sum();
                1.0 - 1.0 / (g.get(line, i, i).re * inv)
            })
            .collect()
    }

    #[test]
    fn a_coherent_drive_with_a_silent_shaker_is_left_with_both_floors() {
        let (h, r) = (frf(), reference());
        let mut g = coherent(0.0);
        let before = g.clone();
        let changed = keep_measurable(&mut g, &h, &r, BAND, &floors(0.02, 0.9)).unwrap();
        assert_eq!(changed, BAND.1 - BAND.0);
        for l in BAND.0..BAND.1 {
            let mean = (0..N).map(|a| g.get(l, a, a).re).sum::<f64>() / N as f64;
            let least = (0..N).map(|a| g.get(l, a, a).re).fold(f64::MAX, f64::min);
            // The mean is taken before the silent drive is raised, so the floor stands a
            // little under its fraction of the mean after.
            assert!(
                least > 0.0199 * mean,
                "line {l}: {least} of a mean of {mean}"
            );
            for (i, c) in predicted_by_the_others(&g, l).into_iter().enumerate() {
                assert!(c <= 0.9 + 1e-9, "line {l} drive {i}: {c}");
            }
            let (was, is) = (
                response_power(before.line(l), N, &h, &r, l),
                response_power(g.line(l), N, &h, &r, l),
            );
            assert!(
                is <= was * (1.0 + 1e-9),
                "line {l}: response {is} from {was}"
            );
        }
        for l in [0, 5] {
            assert!(
                g.line(l).iter().all(|v| v.norm() == 0.0),
                "line {l} is out of band"
            );
        }
    }

    #[test]
    fn a_drive_that_meets_both_floors_is_returned_bit_for_bit() {
        let mut g = HermitianStack::zeros(LINES, N);
        for l in BAND.0..BAND.1 {
            for a in 0..N {
                g.set(l, a, a, C64::new(1.0 + a as f64, 0.0));
            }
            g.set(l, 0, 1, C64::new(0.3, 0.4));
        }
        let before = g.clone();
        let n = keep_measurable(&mut g, &frf(), &reference(), BAND, &floors(0.02, 0.9)).unwrap();
        assert_eq!(n, 0);
        assert_eq!(g, before);
    }

    #[test]
    fn with_both_floors_off_a_coherent_drive_is_not_touched() {
        let mut g = coherent(0.0);
        let before = g.clone();
        let n = keep_measurable(&mut g, &frf(), &reference(), BAND, &floors(0.0, 1.0)).unwrap();
        assert_eq!(n, 0);
        assert_eq!(g, before);
    }

    #[test]
    fn a_line_with_no_drive_stays_at_zero_and_one_drive_is_left_alone() {
        let mut g = HermitianStack::zeros(LINES, N);
        keep_measurable(&mut g, &frf(), &reference(), BAND, &floors(0.02, 0.9)).unwrap();
        assert!(g.data().iter().all(|v| v.norm() == 0.0));
        let mut one = HermitianStack::zeros(LINES, 1);
        one.set(2, 0, 0, C64::new(3.0, 0.0));
        let h = MatrixStack::zeros(LINES, 2, 1);
        let n = keep_measurable(&mut one, &h, &[1.0; 2 * LINES], BAND, &floors(0.02, 0.9));
        assert_eq!(n.unwrap(), 0);
        assert_eq!(one.get(2, 0, 0).re, 3.0);
    }

    #[test]
    fn the_inversion_keeps_every_direction_the_floors_hold() {
        let f = floors(0.01, 0.99);
        assert!(f.rcond(12) < 0.01 * 0.01 / 12.0);
        assert_eq!(floors(0.0, 0.99).rcond(12), 1e-3);
        assert_eq!(floors(0.01, 1.0).rcond(12), 1e-3);
    }
}
