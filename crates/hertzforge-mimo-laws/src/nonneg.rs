//! Least squares with no unknown below zero: the `x >= 0` that makes `|A x - b|` least.
//!
//! The active-set method of C. L. Lawson and R. J. Hanson, "Solving Least Squares Problems"
//! (1974), chapter 23. The unknowns are split into those held at zero and those left free. Each
//! step solves the ordinary least-squares problem of the free ones; a free unknown that would go
//! below zero is stopped at zero and held, and when none does, the held unknown whose rise lowers
//! the error fastest is freed. Every completed step lowers the error, so no split comes back and
//! the method ends at the minimum.
//!
//! Two choices of this implementation:
//!
//! - **The start.** The caller has already solved the problem without the bound. The unknowns that
//!   came out above zero start free, which is usually close to the answer and saves most of the
//!   steps. Any start is allowed, because all unknowns begin at the value zero.
//! - **The scale.** Each column is divided by its norm, and so is the right-hand side. The
//!   thresholds below are then plain numbers, whatever the units and however far apart the columns
//!   are.
//!
//! Everything here is plain arithmetic in a fixed order, so the native law and the law file take
//! the same steps.

/// How many ordinary least-squares problems one solve may take, for each unknown. Lawson and
/// Hanson give three as ample; a solve that needs more is reported and not waited for, because a
/// control loop is waiting.
const SOLVES_PER_UNKNOWN: usize = 3;

/// A column counts as a combination of the free ones when less than this is left of its unit
/// length after they are taken out. Rounding leaves a few times 1e-16 per operation, and at 1e-11
/// the coefficients still hold about five digits.
const INDEPENDENT: f64 = 1e-11;

/// A held unknown is worth freeing when the cosine between its column and what is left of the
/// right-hand side is above this, times the number of rows. Below it the sign is rounding.
const WORTH_FREEING: f64 = 4.0 * f64::EPSILON;

/// Why a problem has no answer here.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum NoAnswer {
    /// A value or a norm is not a finite number.
    NotFinite,
    /// The limit on ordinary least-squares problems was reached.
    TooManySolves,
}

/// The answer and what it took.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct Solution {
    pub x: Vec<f64>,
    /// Ordinary least-squares problems solved.
    pub solves: usize,
}

/// The norm of `v`, `None` when it is not a finite number.
fn norm(v: &[f64]) -> Option<f64> {
    let s: f64 = v.iter().map(|x| x * x).sum();
    s.is_finite().then(|| s.sqrt())
}

/// The least-squares solution of the columns `free` of `unit` (`rows` long each) for `rhs`, by
/// Householder reflections, into `z`. Returns the place in `free` of the first column that is a
/// combination of those before it, if there is one.
fn ordinary(
    unit: &[f64],
    rows: usize,
    free: &[usize],
    rhs: &[f64],
    z: &mut Vec<f64>,
) -> Option<usize> {
    let p = free.len();
    // The columns side by side, the right-hand side last.
    let mut w = Vec::with_capacity((p + 1) * rows);
    for &j in free {
        w.extend_from_slice(&unit[j * rows..(j + 1) * rows]);
    }
    w.extend_from_slice(rhs);
    let mut diagonal = vec![0.0; p];
    for j in 0..p {
        if j >= rows {
            return Some(j);
        }
        let (done, rest) = w.split_at_mut((j + 1) * rows);
        let v = &mut done[j * rows + j..];
        let length = v.iter().map(|x| x * x).sum::<f64>().sqrt();
        if length <= INDEPENDENT {
            return Some(j);
        }
        // Reflect the rest of the column onto its first axis, away from the side it is on.
        let to = if v[0] > 0.0 { -length } else { length };
        v[0] -= to;
        diagonal[j] = to;
        let half = -to * v[0];
        for column in rest.chunks_mut(rows) {
            let tail = &mut column[j..];
            let c = v.iter().zip(tail.iter()).map(|(a, b)| a * b).sum::<f64>() / half;
            for (t, a) in tail.iter_mut().zip(v.iter()) {
                *t -= c * a;
            }
        }
    }
    z.clear();
    z.resize(p, 0.0);
    for j in (0..p).rev() {
        let mut s = w[p * rows + j];
        for k in (j + 1)..p {
            s -= w[k * rows + j] * z[k];
        }
        z[j] = s / diagonal[j];
    }
    None
}

/// The `x >= 0` that makes `|a x - b|` least. `a` is stored by columns, `b.len()` long each;
/// `hint` is any vector of the unknowns' length, whose positive entries start free. A column of
/// zeros gets zero.
pub(crate) fn nonneg_least_squares(
    a: &[f64],
    b: &[f64],
    hint: &[f64],
) -> Result<Solution, NoAnswer> {
    let (rows, n) = (b.len(), hint.len());
    debug_assert_eq!(a.len(), rows * n);
    let mut unit = a.to_vec();
    let mut length = vec![0.0; n];
    for (column, l) in unit.chunks_mut(rows.max(1)).zip(&mut length) {
        *l = norm(column).ok_or(NoAnswer::NotFinite)?;
        if *l > 0.0 {
            column.iter_mut().for_each(|v| *v /= *l);
        }
    }
    let size = norm(b).ok_or(NoAnswer::NotFinite)?;
    let mut x = vec![0.0; n];
    if size == 0.0 {
        return Ok(Solution { x, solves: 0 });
    }
    let rhs: Vec<f64> = b.iter().map(|v| v / size).collect();
    let worth = WORTH_FREEING * rows as f64;
    let limit = SOLVES_PER_UNKNOWN * n;

    let mut free: Vec<usize> = (0..n)
        .filter(|&j| hint[j] > 0.0 && length[j] > 0.0)
        .collect();
    // Held unknowns not to be freed again until the answer has moved: their columns are
    // combinations of the free ones, or they went straight back to zero.
    let mut passed = vec![false; n];
    let mut z = Vec::with_capacity(n);
    let mut solves = 0;
    let mut freed: Option<usize> = None;
    loop {
        // The least-squares solution of the free unknowns, holding every one that would cross zero.
        while !free.is_empty() {
            if solves == limit {
                return Err(NoAnswer::TooManySolves);
            }
            solves += 1;
            if let Some(place) = ordinary(&unit, rows, &free, &rhs, &mut z) {
                let j = free.remove(place);
                // Its share is not lost: the columns it is made of are free. A share it already
                // holds is dropped with it and the next solve makes it up.
                x[j] = 0.0;
                passed[j] = true;
                freed = None;
                continue;
            }
            if z.iter().any(|v| !v.is_finite()) {
                return Err(NoAnswer::NotFinite);
            }
            if let Some(j) = freed.take() {
                let place = free.iter().position(|&f| f == j).expect("freed just now");
                if z[place] <= 0.0 {
                    // Its gain was rounding. Leave it held, and the others as they were.
                    free.remove(place);
                    passed[j] = true;
                    break;
                }
            }
            // As far toward the solution as every free unknown stays at or above zero.
            let mut share = 1.0f64;
            let mut first = usize::MAX;
            for (&j, &to) in free.iter().zip(&z) {
                if to <= 0.0 {
                    let s = x[j] / (x[j] - to).max(f64::MIN_POSITIVE);
                    if first == usize::MAX || s < share {
                        (share, first) = (s, j);
                    }
                }
            }
            let whole = z.iter().all(|&to| to > 0.0);
            for (&j, &to) in free.iter().zip(&z) {
                x[j] = if whole {
                    to
                } else {
                    x[j] + share * (to - x[j])
                };
            }
            if whole {
                passed.iter_mut().for_each(|p| *p = false);
                break;
            }
            // Those that reached zero are held. The one that set the share is among them by
            // definition, whatever rounding left of it.
            let kept: Vec<usize> = free
                .iter()
                .zip(&z)
                .filter(|(&j, &to)| to > 0.0 || (j != first && x[j] > 0.0))
                .map(|(&j, _)| j)
                .collect();
            for &j in &free {
                if !kept.contains(&j) {
                    x[j] = 0.0;
                }
            }
            free = kept;
        }

        // The held unknown whose rise lowers the error fastest.
        let mut left = rhs.clone();
        for &j in &free {
            for (l, u) in left.iter_mut().zip(&unit[j * rows..(j + 1) * rows]) {
                *l -= u * x[j];
            }
        }
        let mut best: Option<(usize, f64)> = None;
        for j in (0..n).filter(|&j| length[j] > 0.0 && !passed[j] && !free.contains(&j)) {
            let gain: f64 = unit[j * rows..(j + 1) * rows]
                .iter()
                .zip(&left)
                .map(|(u, l)| u * l)
                .sum();
            if gain > worth && best.is_none_or(|(_, g)| gain > g) {
                best = Some((j, gain));
            }
        }
        match best {
            None => break,
            Some((j, _)) => {
                free.push(j);
                freed = Some(j);
            }
        }
    }
    for (v, l) in x.iter_mut().zip(&length) {
        if *v > 0.0 {
            *v = *v / l * size;
            if !v.is_finite() {
                return Err(NoAnswer::NotFinite);
            }
        }
    }
    Ok(Solution { x, solves })
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A small generator of numbers in (0, 1), enough for test matrices.
    struct Numbers(u64);

    impl Numbers {
        fn next(&mut self) -> f64 {
            self.0 = self
                .0
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            ((self.0 >> 11) as f64 + 0.5) / (1u64 << 53) as f64
        }

        /// The squared magnitude of a complex number with normal parts: what `|H|^2` holds.
        fn power(&mut self) -> f64 {
            -2.0 * self.next().ln()
        }
    }

    /// The columns of a `rows` by `n` matrix of powers, with `damping` appended below as a
    /// diagonal, and a right-hand side.
    fn case(r: &mut Numbers, rows: usize, n: usize, damping: f64) -> (Vec<f64>, Vec<f64>) {
        let extra = if damping > 0.0 { n } else { 0 };
        let mut a = vec![0.0; (rows + extra) * n];
        for j in 0..n {
            for i in 0..rows {
                a[j * (rows + extra) + i] = r.power();
            }
            if extra > 0 {
                a[j * (rows + extra) + rows + j] = damping.sqrt();
            }
        }
        let mut b: Vec<f64> = (0..rows).map(|_| r.power()).collect();
        b.resize(rows + extra, 0.0);
        (a, b)
    }

    fn residual(a: &[f64], b: &[f64], x: &[f64]) -> Vec<f64> {
        let rows = b.len();
        let mut e = b.to_vec();
        for (column, v) in a.chunks(rows).zip(x) {
            for (l, c) in e.iter_mut().zip(column) {
                *l -= c * v;
            }
        }
        e
    }

    fn size(v: &[f64]) -> f64 {
        v.iter().map(|x| x * x).sum::<f64>().sqrt()
    }

    /// The Karush-Kuhn-Tucker conditions are sufficient for this convex problem, so an answer that
    /// meets them is the minimum, whatever steps led to it.
    #[test]
    fn random_problems_end_where_no_allowed_change_lowers_the_error() {
        let mut r = Numbers(11);
        let (mut bound, mut most) = (0, 0.0f64);
        for k in 0..1200 {
            let rows = 2 + k % 11;
            let n = [6, 3, 4][k % 3];
            let damping = [0.0, 0.03][(k / 3) % 2];
            let (a, b) = case(&mut r, rows, n, damping);
            let hint: Vec<f64> = (0..n).map(|_| r.next() - 0.5).collect();
            let s = nonneg_least_squares(&a, &b, &hint).expect("a finite problem");
            assert!(s.solves <= 3 * n, "{} solves for {n} unknowns", s.solves);
            most = most.max(s.solves as f64 / n as f64);
            let e = residual(&a, &b, &s.x);
            let norm_a = size(&a);
            for (column, &x) in a.chunks(b.len()).zip(&s.x) {
                assert!(x >= 0.0);
                let slope: f64 = column.iter().zip(&e).map(|(c, v)| c * v).sum();
                if x > 0.0 {
                    let scale = size(column) * size(&b);
                    assert!(slope.abs() <= 1e-10 * scale, "case {k}: slope {slope:e}");
                } else {
                    assert!(
                        slope <= 1e-12 * norm_a * size(&b),
                        "case {k}: slope {slope:e}"
                    );
                }
            }
            bound += usize::from(s.x.contains(&0.0));
        }
        assert!(bound > 100, "only {bound} problems with a level at zero");
        assert!(most > 0.0);
    }

    /// Two rows, two unknowns, by hand. Without the bound: x = (3, -1), since 1*3 + 1*(-1) = 2 and
    /// 1*3 + 3*(-1) = 0. With x2 = 0: x1 = (1*2 + 1*0) / (1 + 1) = 1, and the slope for x2 is
    /// 1*(2 - 1) + 3*(0 - 1) = -2, so raising x2 does not help.
    #[test]
    fn a_problem_worked_by_hand() {
        let a = [1.0, 1.0, 1.0, 3.0];
        let s = nonneg_least_squares(&a, &[2.0, 0.0], &[3.0, -1.0]).unwrap();
        assert!((s.x[0] - 1.0).abs() < 1e-15 && s.x[1] == 0.0, "{:?}", s.x);
    }

    #[test]
    fn a_solution_already_above_zero_is_found_whatever_the_start() {
        let mut r = Numbers(5);
        for k in 0..100 {
            let (rows, n) = (6 + k % 5, 5);
            let (a, _) = case(&mut r, rows, n, 0.0);
            let truth: Vec<f64> = (0..n).map(|_| 0.1 + r.next()).collect();
            let zero = vec![0.0; rows];
            let b: Vec<f64> = residual(&a, &zero, &truth).iter().map(|v| -v).collect();
            for hint in [vec![1.0; n], vec![-1.0; n]] {
                let s = nonneg_least_squares(&a, &b, &hint).unwrap();
                for (x, t) in s.x.iter().zip(&truth) {
                    assert!((x - t).abs() < 1e-10 * t, "case {k}: {x} for {t}");
                }
            }
        }
    }

    /// The same column twice, a column of zeros and a right-hand side of zeros all have answers.
    #[test]
    fn dependent_and_empty_columns_have_answers() {
        let a = [1.0, 2.0, 1.0, 2.0, 0.0, 0.0];
        for hint in [[1.0, 1.0, 1.0], [0.0; 3]] {
            let s = nonneg_least_squares(&a, &[1.0, 2.0], &hint).unwrap();
            assert!((s.x[0] + s.x[1] - 1.0).abs() < 1e-14, "{:?}", s.x);
            assert_eq!(s.x[2], 0.0);
        }
        // Along an axis nothing at all is left of the second column, not even rounding.
        let s = nonneg_least_squares(&[1.0, 0.0, 1.0, 0.0], &[1.0, 2.0], &[1.0; 2]).unwrap();
        assert!((s.x[0] + s.x[1] - 1.0).abs() < 1e-14, "{:?}", s.x);
        let none = nonneg_least_squares(&a, &[0.0, 0.0], &[1.0; 3]).unwrap();
        assert_eq!(none.x, vec![0.0; 3]);
    }

    /// Values it cannot work with are refused, never turned into a level.
    #[test]
    fn values_out_of_range_are_refused_or_answered_with_finite_levels() {
        for bad in [f64::NAN, f64::INFINITY, 1e200] {
            assert_eq!(
                nonneg_least_squares(&[1.0, bad], &[1.0, 1.0], &[1.0]),
                Err(NoAnswer::NotFinite)
            );
            assert_eq!(
                nonneg_least_squares(&[1.0, 1.0], &[bad, 1.0], &[1.0]),
                Err(NoAnswer::NotFinite)
            );
        }
        // The columns are scaled first, so no product overflows here and the answer is right.
        let s = nonneg_least_squares(&[1e153, 1e153], &[1e153, 1e153], &[1.0]).unwrap();
        assert!((s.x[0] - 1.0).abs() < 1e-14);
        // [1 -2; 3 1] (2, 1) = (0, 7), all of it times 1e153.
        let s = nonneg_least_squares(&[1e153, 3e153, -2e153, 1e153], &[0.0, 7e153], &[1.0; 2]);
        let x = s.unwrap().x;
        assert!(
            (x[0] - 2.0).abs() < 1e-14 && (x[1] - 1.0).abs() < 1e-14,
            "{x:?}"
        );
        // Finite norms whose quotient is not.
        assert_eq!(
            nonneg_least_squares(&[1e-160], &[1e150], &[1.0]),
            Err(NoAnswer::NotFinite)
        );
    }
}
