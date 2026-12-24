//! The cross-term solve that looks only at drives the shakers can play: each band's
//! drive is `P = X X^H`, so it is positive semi-definite at every step.
//!
//! For each band it minimizes
//!
//! ```text
//! sum_p (r_p/t_p - 1)^2 + w sum_pq |c_pq/sqrt(t_p t_q) - x_pq|^2
//!                       + drive_price N (drive energy of the band)/E_ref
//! ```
//!
//! with `r` and `c` the predicted band levels and cross terms, `t` the level targets,
//! `x` the target coherence and phase, and `w` the cross weight. `N` is
//! the number of level targets over all bands and `E_ref` the energy of equal,
//! uncorrelated drives at the mean level, so `drive_price` is the mean square level
//! error that `E_ref` is worth, on a test of any size.
//! The problem is convex in `P`, so the previous solve's `X` is a safe start: the drive
//! found is the same to the tolerance the steps stop at. `X` starts with few columns and
//! gains one where the convex problem's own optimality condition says it needs it. The
//! columns that end up with no power are dropped from the next start.

use crate::fit::{gradients, outer, response};
use crate::linalg::hermitian_eig;
use hertzforge_sdm::C64;

/// Columns `X` starts with: a band's drive is seldom of higher rank than this.
const FIRST_COLUMNS: usize = 6;

/// A dot product summed in lanes, which the compiler vectorizes. The order of the sums
/// is fixed, so every target returns the same bits.
fn dot(a: &[f64], b: &[f64]) -> f64 {
    const LANES: usize = 8;
    let (a_whole, a_rest) = a.as_chunks::<LANES>();
    let (b_whole, b_rest) = b.as_chunks::<LANES>();
    let mut sums = [0.0; LANES];
    for (a, b) in a_whole.iter().zip(b_whole) {
        for k in 0..LANES {
            sums[k] += a[k] * b[k];
        }
    }
    let rest: f64 = a_rest.iter().zip(b_rest).map(|(a, b)| a * b).sum();
    sums.iter().sum::<f64>() + rest
}

/// One band's rows, each divided by its target level and scaled so equal, uncorrelated
/// unit drives give a mean level of one.
pub(crate) struct DirectBand {
    /// The rows after `reduction`: Hermitian `n` by `n` matrices, one after another.
    rows: Vec<C64>,
    reduction: Option<Reflectors>,
    /// The control channels and the cross-term pairs with a target in this band.
    pub(crate) levels: Vec<usize>,
    pairs: Vec<usize>,
    /// Each pair's target coherence and phase, times the root of the cross weight.
    cross: Vec<C64>,
    /// Every row's response to a unit load on each drive.
    load: Vec<f64>,
    /// The mean level equal, uncorrelated unit drives give, over the targets.
    pub(crate) size: f64,
}

/// Householder reflectors, `vectors` holding each column's below its row, that turn
/// the rows into as many as a drive has real parameters.
struct Reflectors {
    vectors: Vec<f64>,
    betas: Vec<f64>,
    height: usize,
}

impl Reflectors {
    /// Factors the matrix stored by columns, `height` long each, no fewer than there are
    /// columns. Returns the reflectors and the upper triangle, by columns of `width`.
    fn new(mut a: Vec<f64>, height: usize) -> (Self, Vec<f64>) {
        let width = a.len() / height;
        let mut betas = vec![0.0; width];
        let mut r = vec![0.0; width * width];
        for k in 0..width {
            let (head, tail) = a.split_at_mut((k + 1) * height);
            let v = &mut head[k * height + k..];
            let norm = dot(v, v).sqrt();
            r[k * width..k * width + k].copy_from_slice(&head[k * height..k * height + k]);
            if norm == 0.0 {
                continue;
            }
            let v = &mut head[k * height + k..];
            let diagonal = if v[0] > 0.0 { -norm } else { norm };
            r[k * width + k] = diagonal;
            v[0] -= diagonal;
            betas[k] = 2.0 / dot(v, v);
            for column in tail.chunks_exact_mut(height) {
                reflect(v, betas[k], &mut column[k..]);
            }
        }
        let q = Reflectors {
            vectors: a,
            betas,
            height,
        };
        (q, r)
    }

    /// `y` in the reduced rows.
    fn apply(&self, mut y: Vec<f64>) -> Vec<f64> {
        for (k, &beta) in self.betas.iter().enumerate() {
            let v = &self.vectors[k * self.height + k..(k + 1) * self.height];
            reflect(v, beta, &mut y[k..]);
        }
        y.truncate(self.betas.len());
        y
    }
}

fn reflect(v: &[f64], beta: f64, y: &mut [f64]) {
    let s = beta * dot(v, y);
    for (y, v) in y.iter_mut().zip(v) {
        *y -= s * v;
    }
}

/// A Hermitian matrix's `n * n` real coordinates in an orthonormal basis.
fn coordinates(c: &[C64], n: usize) -> impl Iterator<Item = f64> + '_ {
    let root = std::f64::consts::SQRT_2;
    (0..n).flat_map(move |i| {
        (i..n).flat_map(move |j| {
            let x = c[i * n + j];
            let off = (i != j).then_some(root * x.im);
            std::iter::once(if i == j { x.re } else { root * x.re }).chain(off)
        })
    })
}

/// The Hermitian matrix with these coordinates.
fn from_coordinates(v: impl Iterator<Item = f64>, n: usize, out: &mut [C64]) {
    let mut v = v;
    let mut next = || v.next().expect("n * n coordinates");
    for i in 0..n {
        out[i * n + i] = C64::new(next(), 0.0);
        for j in (i + 1)..n {
            let x = C64::new(next(), next()).scale(std::f64::consts::FRAC_1_SQRT_2);
            out[i * n + j] = x;
            out[j * n + i] = x.conj();
        }
    }
}

/// What a band's direct solve gives: its factor, for the next start, its drive, and
/// whether the conditioning load hit its cap.
pub(crate) struct DirectDrive {
    pub(crate) x: Vec<C64>,
    pub(crate) p: Vec<C64>,
    pub(crate) capped: bool,
}

impl DirectBand {
    /// The band's rows from its sensitivity `a` (the levels, then the pairs), its level
    /// targets and its cross-term targets.
    pub(crate) fn new(
        a: &[C64],
        n: usize,
        spec: &[f64],
        pairs: &[(usize, usize)],
        cross: &[C64],
        weight: f64,
    ) -> Self {
        let n2 = n * n;
        let trace = |row: &[C64]| (0..n).map(|i| row[i * n + i].re).sum::<f64>();
        let levels: Vec<usize> = (0..spec.len()).filter(|&p| spec[p] > 0.0).collect();
        let size = levels
            .iter()
            .map(|&p| trace(&a[p * n2..(p + 1) * n2]) / spec[p])
            .sum::<f64>()
            / levels.len() as f64;
        let mut rows = Vec::new();
        for &p in &levels {
            let scale = 1.0 / (spec[p] * size);
            rows.extend(a[p * n2..(p + 1) * n2].iter().map(|x| x.scale(scale)));
        }
        let kept: Vec<usize> = (0..pairs.len())
            .filter(|&i| spec[pairs[i].0] > 0.0 && spec[pairs[i].1] > 0.0)
            .collect();
        let mut targets = Vec::with_capacity(kept.len());
        // The Hermitian matrix whose response is the real part of `z` times the pair's.
        for z in [C64::ONE, C64::new(0.0, -1.0)] {
            for &i in &kept {
                let norm = (spec[pairs[i].0] * spec[pairs[i].1]).sqrt();
                let m = &a[(spec.len() + i) * n2..(spec.len() + i + 1) * n2];
                let half = z.scale(0.5 * weight.sqrt() / (norm * size));
                for r in 0..n {
                    for c in 0..n {
                        rows.push(half * m[r * n + c] + (half * m[c * n + r]).conj());
                    }
                }
                if z == C64::ONE {
                    targets.push(cross[i].scale(weight.sqrt() / norm));
                }
            }
        }
        let load = rows.chunks_exact(n2).map(trace).collect();
        let height = rows.len() / n2;
        let mut reduction = None;
        if height > n2 {
            let mut by_column = vec![0.0; height * n2];
            for (r, row) in rows.chunks_exact(n2).enumerate() {
                for (k, v) in coordinates(row, n).enumerate() {
                    by_column[k * height + r] = v;
                }
            }
            let (reflectors, r) = Reflectors::new(by_column, height);
            rows = vec![C64::ZERO; n2 * n2];
            for (i, out) in rows.chunks_exact_mut(n2).enumerate() {
                from_coordinates((0..n2).map(|k| r[k * n2 + i]), n, out);
            }
            reduction = Some(reflectors);
        }
        DirectBand {
            rows,
            reduction,
            levels,
            pairs: kept,
            cross: targets,
            load,
            size,
        }
    }

    /// The band's drive at this price. `gain` multiplies the level targets, and a pair's
    /// target by the root of its two channels', which keeps its coherence and phase.
    /// `conditioning` gives the load a drive's largest eigenvalue and trace ask for: the
    /// load's response is taken out of the targets, and it is sized again from the drive
    /// until it stops growing.
    pub(crate) fn solve(
        &self,
        n: usize,
        gain: Option<&[f64]>,
        pairs: &[(usize, usize)],
        price: f64,
        start: Option<&[C64]>,
        conditioning: Option<impl Fn(&[C64]) -> (f64, bool)>,
    ) -> Option<DirectDrive> {
        let g = |p: usize| gain.map_or(1.0, |g| g[p]);
        let cross: Vec<C64> = self
            .pairs
            .iter()
            .zip(&self.cross)
            .map(|(&i, x)| x.scale((g(pairs[i].0) * g(pairs[i].1)).sqrt()))
            .collect();
        let target: Vec<f64> = self
            .levels
            .iter()
            .map(|&p| g(p))
            .chain(cross.iter().map(|x| x.re))
            .chain(cross.iter().map(|x| x.im))
            .collect();
        let mut x = start.map_or_else(|| first_start(n, FIRST_COLUMNS.min(n)), <[C64]>::to_vec);
        let (mut load, mut capped) = (0.0, false);
        for pass in 0.. {
            let y: Vec<f64> = target
                .iter()
                .zip(&self.load)
                .map(|(t, l)| t - load * l)
                .collect();
            let y = match &self.reduction {
                Some(q) => q.apply(y),
                None => y,
            };
            x = minimize(&self.rows, &y, price, n, x)?;
            let Some(size_load) = &conditioning else {
                break;
            };
            let physical: Vec<C64> = outer(&x, n, x.len() / n)
                .iter()
                .map(|v| v.scale(1.0 / self.size))
                .collect();
            let (next, at_cap) = size_load(&physical);
            capped = at_cap;
            if next * self.size <= load * 1.02 || pass == 9 {
                break;
            }
            load = next * self.size;
        }
        let mut p = outer(&x, n, x.len() / n);
        for i in 0..n {
            p[i * n + i].re += load;
        }
        for v in &mut p {
            *v = v.scale(1.0 / self.size);
        }
        Some(DirectDrive {
            x: trimmed(x, n),
            p,
            capped,
        })
    }
}

/// `x` without the columns that carry no power, down to the columns it starts with: the
/// same drive to a millionth of its power.
fn trimmed(x: Vec<C64>, n: usize) -> Vec<C64> {
    let r = x.len() / n;
    if r <= FIRST_COLUMNS {
        return x;
    }
    let eig = hermitian_eig(&outer(&x, n, r), n);
    let floor = 1e-6 * eig.values.iter().sum::<f64>();
    let kept = eig.values.iter().filter(|&&v| v > floor).count();
    let columns = kept.max(FIRST_COLUMNS);
    (0..n * columns)
        .map(|k| {
            let (i, c) = (k / columns, k % columns);
            eig.vectors[i * n + c].scale(eig.values[c].max(0.0).sqrt())
        })
        .collect()
}

/// A start with every drive at unit autopower and full rank: the drive found does not
/// depend on it.
fn first_start(n: usize, r: usize) -> Vec<C64> {
    let golden = 0.5 * (5f64.sqrt() - 1.0);
    let size = 1.0 / (r as f64).sqrt();
    (0..n * r)
        .map(|k| {
            let turns = ((k / r + 1) * (k % r + 1)) as f64 * golden;
            C64::cis(std::f64::consts::TAU * turns.fract()).scale(size)
        })
        .collect()
}

/// The gradient of the cost with respect to the drive `P`, at the rows' errors `e`.
fn drive_gradient(rows: &[C64], e: &[f64], price: f64, n: usize) -> Vec<C64> {
    let mut s = vec![C64::ZERO; n * n];
    for (row, e) in rows.chunks_exact(n * n).zip(e) {
        for (s, c) in s.iter_mut().zip(row) {
            s.re += 2.0 * e * c.re;
            s.im -= 2.0 * e * c.im;
        }
    }
    for i in 0..n {
        s[i * n + i].re += price;
    }
    s
}

/// The least cost over every positive semi-definite drive. At the minimum the gradient
/// with respect to `P` has no negative eigenvalue; where it has one, adding that
/// direction to the drive lowers the cost, so `X` gains it as a column and is solved again.
fn minimize(rows: &[C64], y: &[f64], price: f64, n: usize, mut x: Vec<C64>) -> Option<Vec<C64>> {
    loop {
        let r = x.len() / n;
        x = newton(rows, y, price, n, r, x)?;
        if r == n {
            return Some(x);
        }
        let mut e = response(rows, y.len(), n, r, &x);
        for (e, y) in e.iter_mut().zip(y) {
            *e -= y;
        }
        let eig = hermitian_eig(&drive_gradient(rows, &e, price, n), n);
        let slope = eig.values[n - 1];
        if slope.is_nan() || slope >= -0.1 * price {
            return Some(x);
        }
        let v: Vec<C64> = (0..n).map(|i| eig.vectors[i * n + n - 1]).collect();
        let along = response(rows, y.len(), n, 1, &v);
        let size = (-slope / (2.0 * dot(&along, &along))).sqrt();
        x = (0..n)
            .flat_map(|i| {
                x[i * r..(i + 1) * r]
                    .iter()
                    .copied()
                    .chain([v[i].scale(size)])
                    .collect::<Vec<_>>()
            })
            .collect();
    }
}

/// Minimizes `|response(X X^H) - y|^2 + price |X|^2` from `x`, by Newton steps with a
/// damping term that shrinks as the steps succeed. A step is taken only if it lowers the
/// cost. `None` where the cost is not finite.
fn newton(
    rows: &[C64],
    y: &[f64],
    price: f64,
    n: usize,
    r: usize,
    mut x: Vec<C64>,
) -> Option<Vec<C64>> {
    const MAX_ITER: usize = 60;
    const TOL: f64 = 1e-4;
    let (height, half) = (y.len(), n * r);
    let size = 2 * half;
    let cost = |x: &[C64]| {
        let mut e = response(rows, height, n, r, x);
        for (e, y) in e.iter_mut().zip(y) {
            *e -= y;
        }
        let f = dot(&e, &e) + price * x.iter().map(|v| v.norm_sqr()).sum::<f64>();
        (e, f)
    };
    let (mut e, mut f) = cost(&x);
    if !f.is_finite() {
        return None;
    }
    let mut mu = 1e-3;
    let mut g = vec![0.0; height * size];
    let mut j = vec![0.0; height * size];
    let mut hess = vec![0.0; size * size];
    for _ in 0..MAX_ITER {
        // The rows' derivatives, by columns: the reals of `X`, then its imaginaries.
        gradients(rows, n, r, &x, &mut g);
        for (row, g) in g.chunks_exact(size).enumerate() {
            for (c, v) in g.iter().enumerate() {
                j[c * height + row] = if c < half { 2.0 * v } else { -2.0 * v };
            }
        }
        let s = drive_gradient(rows, &e, price, n);
        // Only the lower triangle is formed and read.
        let mut squares = 0.0;
        for a in 0..size {
            let column = &j[a * height..(a + 1) * height];
            for b in 0..=a {
                hess[a * size + b] = 2.0 * dot(column, &j[b * height..(b + 1) * height]);
            }
            squares += hess[a * size + a];
        }
        for a in 0..n {
            for b in 0..n {
                let v = s[a * n + b];
                for k in 0..r {
                    let (row, col) = (a * r + k, b * r + k);
                    if b <= a {
                        hess[row * size + col] += 2.0 * v.re;
                        hess[(half + row) * size + half + col] += 2.0 * v.re;
                    }
                    hess[(half + row) * size + col] += 2.0 * v.im;
                }
            }
        }
        let slope: Vec<f64> = (0..size)
            .map(|c| {
                let v = x[c % half];
                let own = if c < half { v.re } else { v.im };
                2.0 * (dot(&j[c * height..(c + 1) * height], &e) + price * own)
            })
            .collect();
        let scale = squares / size as f64;
        let (xn, en, fn_) = loop {
            let mut damped = hess.clone();
            for a in 0..size {
                damped[a * size + a] += mu * scale;
            }
            let mut step = slope.clone();
            if cholesky_solve(&mut damped, &mut step, size) {
                let (re, im) = step.split_at(half);
                let xn: Vec<C64> = x
                    .iter()
                    .zip(re.iter().zip(im))
                    .map(|(x, (re, im))| *x - C64::new(*re, *im))
                    .collect();
                let (en, fn_) = cost(&xn);
                if fn_ <= f {
                    break (xn, en, fn_);
                }
            }
            mu *= 5.0;
            if mu > 1e8 {
                return Some(x); // no descent left
            }
        };
        let gain = f - fn_;
        (x, e, f) = (xn, en, fn_);
        mu = (mu / 5.0).max(1e-10);
        if gain < TOL * (f + 1e-9) && mu < 1e-2 {
            break;
        }
    }
    Some(x)
}

/// Solves `a x = b` in place for a symmetric positive definite `a`, of which only the
/// lower triangle is read. False where it is not positive definite.
fn cholesky_solve(a: &mut [f64], b: &mut [f64], n: usize) -> bool {
    for i in 0..n {
        let (above, rest) = a.split_at_mut(i * n);
        let row = &mut rest[..=i];
        for k in 0..i {
            let other = &above[k * n..=k * n + k];
            row[k] = (row[k] - dot(&row[..k], &other[..k])) / other[k];
        }
        let pivot = row[i] - dot(&row[..i], &row[..i]);
        if pivot.is_nan() || pivot <= 0.0 {
            return false;
        }
        row[i] = pivot.sqrt();
        b[i] = (b[i] - dot(&row[..i], &b[..i])) / row[i];
    }
    for i in (0..n).rev() {
        b[i] /= a[i * n + i];
        let x = b[i];
        for (b, l) in b[..i].iter_mut().zip(&a[i * n..i * n + i]) {
            *b -= x * l;
        }
    }
    true
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Columns with no power are dropped, whatever basis they are spread over, and a
    /// factor that needs all of its columns keeps them.
    #[test]
    fn trimming_keeps_the_drive_and_drops_what_it_does_not_use() {
        let (n, r) = (8, 8);
        let full = first_start(n, r);
        let mixed: Vec<C64> = {
            // Three directions of drive spread over eight columns.
            let left = first_start(n, 3);
            let right = first_start(3, r);
            (0..n * r)
                .map(|k| {
                    (0..3).fold(C64::ZERO, |s, i| {
                        s + left[k / r * 3 + i] * right[i * r + k % r]
                    })
                })
                .collect()
        };
        for (x, columns) in [(mixed, FIRST_COLUMNS), (full, r)] {
            let kept = trimmed(x.clone(), n);
            assert_eq!(kept.len(), n * columns);
            for (a, b) in outer(&kept, n, columns).iter().zip(outer(&x, n, r)) {
                assert!((*a - b).norm_sqr() < 1e-10, "{a:?} against {b:?}");
            }
        }
    }
}
