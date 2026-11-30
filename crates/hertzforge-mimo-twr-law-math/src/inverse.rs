//! The per-line inverse by shape, through the singular values.
//!
//! For one line's `controls x drives` matrix `H` and control weights `w`,
//! the weighted matrix `Hw = diag(sqrt w) H` is decomposed, `Hw = U S V^H`
//! (the shared SVD of `hertzforge-sdm`; no second decomposition is written
//! here), and the inverse is
//!
//! ```text
//! Z = V diag(f) U^H diag(sqrt w)          drives x controls
//! ```
//!
//! which is the inverse of a square line, the weighted least-squares inverse
//! when there are more controls than drives and the least-norm inverse when
//! there are more drives. The filter factors `f`:
//!
//! - **Truncation:** `f = 1 / s` for `s > s_max / condition_limit` (the
//!   line's own largest singular value), 0 below.
//! - **Tikhonov:** `f = s / (s^2 + mu^2)`, `mu = floor x s_max(band)`, the
//!   largest weighted singular value over the band on the model grid, as
//!   single-output TWR sets its own (so `mu` is the same on every line).
//! - **Tikhonov per line:** the same filter with `mu = floor x` the line's
//!   own largest weighted singular value, so a weak line is regularized
//!   relative to itself.
//!
//! Every choice first drops singular values at or below the numerical-rank
//! floor `max(rows, cols) x eps x s_max`. The inverse is unchanged by the
//! sign or phase of a singular vector, so it needs no sign convention.
//!
//! # A line the decomposition does not take
//!
//! The shared decomposition can fail to converge on a finite, well-scaled
//! matrix: its iteration stops on a rounding detail, which a matrix whose
//! singular values repeat (seven of twelve equal, on the regular model of the
//! largest setup at 1317.75 Hz) can meet. When it does, the same matrix is
//! decomposed again in two exact rearrangements, each tried only if the one
//! before failed: halved (a power of two, so every entry is exact unless it
//! is subnormal; the singular values are doubled back) and with its rows in
//! reverse order (a permutation; the left vectors' rows are put back). Both
//! give the decomposition of the same matrix, so a line that converged on the
//! first try is decomposed exactly as before.
//!
//! A line whose matrix still gives no decomposition, because an entry is not
//! finite or no rearrangement converged, or whose weighted matrix is zero, is
//! [`Dropped`]: [`try_line_inverse`] and [`try_singular_values`] say so
//! instead of failing, and a law leaves that line as it leaves a line with no
//! trusted control and counts it ([`crate::Step::dropped_lines`]).
//! [`line_inverse`] and [`singular_values`] keep their refusal for such a
//! line (a zero matrix is not refused there).

use crate::model::ModelGrid;
use crate::refusal::{in_range, Refusal};
use crate::C64;
use hertzforge_sdm::linalg::{svd, LinalgError, Svd};
use hertzforge_sdm::MatrixStack;
use std::fmt;

const ZERO: C64 = C64::new(0.0, 0.0);

/// How small singular values are treated.
#[derive(Clone, Copy, Debug, PartialEq)]
pub enum Regularization {
    /// Drop singular values under `s_max / condition_limit` (10 to 10 000).
    Truncate {
        /// The largest condition number kept.
        condition_limit: f64,
    },
    /// `f = s / (s^2 + mu^2)`, `mu = floor x s_max(band)` (floor 0.01 to 0.3).
    Tikhonov {
        /// The floor as a fraction of the band's largest singular value.
        floor: f64,
    },
    /// `f = s / (s^2 + mu^2)`, `mu = floor x s_max(line)`, each line's own
    /// largest singular value (floor 0.01 to 0.3).
    TikhonovLine {
        /// The floor as a fraction of the line's largest singular value.
        floor: f64,
    },
}

impl Regularization {
    /// Refuse a value outside the declared range.
    pub fn check(self) -> Result<(), Refusal> {
        match self {
            Regularization::Truncate { condition_limit } => {
                in_range("condition_limit", condition_limit, 10.0, 10_000.0)
            }
            Regularization::Tikhonov { floor } | Regularization::TikhonovLine { floor } => {
                in_range("floor", floor, 0.01, 0.3)
            }
        }
    }
}

/// One line's singular values and, when asked for, its inverse.
#[derive(Clone, Debug)]
pub struct LineInverse {
    /// `drives x controls`, row-major (empty when only the values were asked
    /// for).
    pub z: Vec<C64>,
    /// Singular values of the weighted matrix, descending.
    pub s: Vec<f64>,
}

impl LineInverse {
    /// The largest singular value.
    pub fn s_max(&self) -> f64 {
        self.s.first().copied().unwrap_or(0.0)
    }

    /// Largest over smallest singular value (infinite when the smallest is
    /// zero).
    pub fn condition(&self) -> f64 {
        let smin = self.s.last().copied().unwrap_or(0.0);
        if smin > 0.0 {
            self.s_max() / smin
        } else {
            f64::INFINITY
        }
    }
}

/// Why a line gives no inverse. A law leaves the line as it leaves a line
/// with no trusted control (no correction there) and counts it.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Dropped {
    /// An entry of the line's matrix is not finite.
    NotFinite,
    /// The weighted matrix is zero: every singular value is zero.
    Zero,
    /// The decomposition did not converge on the matrix or on either of its
    /// exact rearrangements.
    NoConvergence,
}

impl Dropped {
    /// The reason's name.
    pub fn name(self) -> &'static str {
        match self {
            Dropped::NotFinite => "not finite",
            Dropped::Zero => "zero",
            Dropped::NoConvergence => "no convergence",
        }
    }
}

impl fmt::Display for Dropped {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Dropped::NotFinite => write!(f, "the line's matrix is not finite"),
            Dropped::Zero => write!(f, "the line's weighted matrix is zero"),
            Dropped::NoConvergence => write!(f, "the decomposition did not converge"),
        }
    }
}

/// The weighted matrix `diag(sqrt w) H`.
fn weighted(h: &[C64], n: usize, m: usize, sqrt_w: &[f64]) -> Vec<C64> {
    let mut a = h[..n * m].to_vec();
    for i in 0..n {
        for v in &mut a[i * m..(i + 1) * m] {
            *v *= sqrt_w[i];
        }
    }
    a
}

fn one_line(a: Vec<C64>, n: usize, m: usize) -> Result<MatrixStack, Refusal> {
    MatrixStack::from_vec(1, n, m, a).map_err(|e| Refusal::Model(e.to_string()))
}

/// The thin decomposition of one `n x m` line, tried again on the matrix
/// halved and then with its rows reversed when it does not converge (see the
/// module's notes). The inner error is the shared decomposition's own, from
/// the first try.
fn decompose(a: Vec<C64>, n: usize, m: usize) -> Result<Result<Svd, LinalgError>, Refusal> {
    decompose_with(a, n, m, &svd)
}

/// The decomposition with the shared routine passed in (a test passes one
/// that fails on chosen inputs).
type Decomposition<'a> = &'a dyn Fn(&MatrixStack) -> Result<Svd, LinalgError>;

fn decompose_with(
    a: Vec<C64>,
    n: usize,
    m: usize,
    svd: Decomposition<'_>,
) -> Result<Result<Svd, LinalgError>, Refusal> {
    let first = match svd(&one_line(a.clone(), n, m)?) {
        Err(e @ LinalgError::NoConvergence { .. }) => e,
        other => return Ok(other),
    };
    let half: Vec<C64> = a.iter().map(|v| v * 0.5).collect();
    if let Ok(mut d) = svd(&one_line(half, n, m)?) {
        for s in &mut d.s {
            *s *= 2.0;
        }
        return Ok(Ok(d));
    }
    let reversed: Vec<C64> = (0..n)
        .rev()
        .flat_map(|i| a[i * m..(i + 1) * m].iter().copied())
        .collect();
    if let Ok(mut d) = svd(&one_line(reversed, n, m)?) {
        // Row i of the reversed matrix is row n - 1 - i of the matrix, and so
        // is that row of U.
        let k = d.k();
        let u = d.u.line_mut(0);
        for i in 0..n / 2 {
            for l in 0..k {
                u.swap(i * k + l, (n - 1 - i) * k + l);
            }
        }
        return Ok(Ok(d));
    }
    Ok(Err(first))
}

/// A decomposition's outcome as a law takes it: the reasons it drops a line
/// are an entry not finite, no convergence and a zero matrix.
fn or_drop(r: Result<Svd, LinalgError>) -> Result<Result<Svd, Dropped>, Refusal> {
    match r {
        Ok(d) if d.s.first().copied().unwrap_or(0.0) <= 0.0 => Ok(Err(Dropped::Zero)),
        Ok(d) => Ok(Ok(d)),
        Err(LinalgError::NonFinite { .. }) => Ok(Err(Dropped::NotFinite)),
        Err(LinalgError::NoConvergence { .. }) => Ok(Err(Dropped::NoConvergence)),
        Err(e) => Err(Refusal::Model(e.to_string())),
    }
}

/// The singular values of one weighted line, descending. A line that gives
/// no decomposition is refused (a zero line is not: its values are zero).
pub fn singular_values(h: &[C64], n: usize, m: usize, sqrt_w: &[f64]) -> Result<Vec<f64>, Refusal> {
    let a = weighted(h, n, m, sqrt_w);
    Ok(decompose(a, n, m)?
        .map_err(|e| Refusal::Model(e.to_string()))?
        .s)
}

/// The singular values of one weighted line, descending, or why the line is
/// dropped (zero included). The outer error is a shape refusal only.
pub fn try_singular_values(
    h: &[C64],
    n: usize,
    m: usize,
    sqrt_w: &[f64],
) -> Result<Result<Vec<f64>, Dropped>, Refusal> {
    let a = weighted(h, n, m, sqrt_w);
    Ok(or_drop(decompose(a, n, m)?)?.map(|d| d.s))
}

/// The regularized inverse of one line (`n x m`, row-major) with the square
/// roots of the control weights. `mu` is Tikhonov's absolute `mu` (ignored
/// by truncation and by Tikhonov per line, which takes its own). A line that
/// gives no decomposition is refused (a zero line is not: its inverse is
/// zero).
pub fn line_inverse(
    h: &[C64],
    n: usize,
    m: usize,
    sqrt_w: &[f64],
    reg: Regularization,
    mu: f64,
) -> Result<LineInverse, Refusal> {
    let a = weighted(h, n, m, sqrt_w);
    let d = decompose(a, n, m)?.map_err(|e| Refusal::Model(e.to_string()))?;
    Ok(inverse_of(d, n, m, sqrt_w, reg, mu))
}

/// [`line_inverse`], or why the line is dropped (zero included). The outer
/// error is a shape refusal only.
pub fn try_line_inverse(
    h: &[C64],
    n: usize,
    m: usize,
    sqrt_w: &[f64],
    reg: Regularization,
    mu: f64,
) -> Result<Result<LineInverse, Dropped>, Refusal> {
    let a = weighted(h, n, m, sqrt_w);
    Ok(or_drop(decompose(a, n, m)?)?.map(|d| inverse_of(d, n, m, sqrt_w, reg, mu)))
}

/// The filtered inverse from a line's decomposition.
fn inverse_of(
    d: Svd,
    n: usize,
    m: usize,
    sqrt_w: &[f64],
    reg: Regularization,
    mu: f64,
) -> LineInverse {
    let k = d.k();
    let smax = d.s.first().copied().unwrap_or(0.0);
    let floor = n.max(m) as f64 * f64::EPSILON * smax;
    let mut f = vec![0.0; k];
    for (j, fj) in f.iter_mut().enumerate() {
        let s = d.s[j];
        if s <= floor {
            continue;
        }
        *fj = match reg {
            Regularization::Truncate { condition_limit } => {
                if s > smax / condition_limit {
                    1.0 / s
                } else {
                    0.0
                }
            }
            Regularization::Tikhonov { .. } => s / (s * s + mu * mu),
            Regularization::TikhonovLine { floor } => {
                let mu = floor * smax;
                s / (s * s + mu * mu)
            }
        };
    }
    let u = d.u.line(0); // n x k
    let v = d.v.line(0); // m x k
    let mut z = vec![ZERO; m * n];
    for r in 0..m {
        for c in 0..n {
            let mut acc = ZERO;
            for l in 0..k {
                if f[l] != 0.0 {
                    acc += v[r * k + l] * f[l] * u[c * k + l].conj();
                }
            }
            z[r * n + c] = acc * sqrt_w[c];
        }
    }
    LineInverse { z, s: d.s }
}

/// Tikhonov's `mu` for a model and weights: `floor x` the largest weighted
/// singular value over the grid lines inside the band. Zero for truncation
/// and for Tikhonov per line, whose `mu` is each line's own.
pub fn tikhonov_mu(
    grid: &ModelGrid,
    band_hz: (f64, f64),
    sqrt_w: &[f64],
    reg: Regularization,
) -> Result<f64, Refusal> {
    let Regularization::Tikhonov { floor } = reg else {
        return Ok(0.0);
    };
    let (n, m) = (grid.controls(), grid.drives());
    let mut h = vec![ZERO; n * m];
    let mut smax = 0.0f64;
    for k in 0..grid.lines() {
        let f = k as f64 * grid.df_hz();
        if f < band_hz.0 || f > band_hz.1 {
            continue;
        }
        grid.response_on_grid(k, &mut h);
        // A grid line that gives no decomposition takes no part.
        if let Ok(s) = try_singular_values(&h, n, m, sqrt_w)? {
            smax = smax.max(s.first().copied().unwrap_or(0.0));
        }
    }
    if smax <= 0.0 {
        return Err(Refusal::Model(
            "no response identified inside the band (every singular value is zero)".into(),
        ));
    }
    Ok(floor * smax)
}

/// `y = A x`, `A` `rows x cols` row-major.
pub fn mat_vec(a: &[C64], rows: usize, cols: usize, x: &[C64], y: &mut [C64]) {
    for (i, yi) in y.iter_mut().enumerate().take(rows) {
        *yi = a[i * cols..(i + 1) * cols]
            .iter()
            .zip(x)
            .fold(ZERO, |s, (aij, xj)| s + aij * xj);
    }
}

/// `y = A^H x`, `A` `rows x cols` row-major, `y` of length `cols`.
pub fn mat_h_vec(a: &[C64], rows: usize, cols: usize, x: &[C64], y: &mut [C64]) {
    y[..cols].fill(ZERO);
    for i in 0..rows {
        for (j, yj) in y.iter_mut().enumerate().take(cols) {
            *yj += a[i * cols + j].conj() * x[i];
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Tikhonov per line takes `mu` from the line's own largest singular
    /// value, whatever band `mu` is passed; the band's Tikhonov takes the
    /// one passed.
    #[test]
    fn mimo_twr_tikhonov_per_line_takes_mu_from_the_line_itself() {
        let c = |v: f64| C64::new(v, 0.0);
        // A diagonal line, singular values 10 and 1.
        let h = vec![c(10.0), c(0.0), c(0.0), c(1.0)];
        let ones = [1.0, 1.0];
        let line = line_inverse(
            &h,
            2,
            2,
            &ones,
            Regularization::TikhonovLine { floor: 0.1 },
            5.0,
        )
        .unwrap();
        // mu = 0.1 x 10 = 1: f = 10 / 101 and 1 / 2.
        assert!((line.z[0].re - 10.0 / 101.0).abs() < 1e-12, "{:?}", line.z);
        assert!((line.z[3].re - 0.5).abs() < 1e-12, "{:?}", line.z);
        let band = line_inverse(
            &h,
            2,
            2,
            &ones,
            Regularization::Tikhonov { floor: 0.1 },
            5.0,
        )
        .unwrap();
        // mu = 5 as passed: f = 10 / 125 and 1 / 26.
        assert!((band.z[0].re - 10.0 / 125.0).abs() < 1e-12, "{:?}", band.z);
        assert!((band.z[3].re - 1.0 / 26.0).abs() < 1e-12, "{:?}", band.z);
        assert!(Regularization::TikhonovLine { floor: 0.5 }.check().is_err());
    }

    /// A 4 x 3 line with distinct singular values.
    fn tall_line() -> Vec<C64> {
        (0..12)
            .map(|e| {
                let (i, j) = (e / 3, e % 3);
                C64::new(1.0 / (1 + i + j) as f64, 0.3 * (i as f64 - j as f64))
            })
            .collect()
    }

    /// `U diag(s) V^H` of a one-line decomposition, row-major.
    fn rebuilt(d: &Svd, n: usize, m: usize) -> Vec<C64> {
        let k = d.k();
        let (u, v) = (d.u.line(0), d.v.line(0));
        (0..n * m)
            .map(|e| {
                let (i, j) = (e / m, e % m);
                (0..k).fold(ZERO, |acc, l| {
                    acc + u[i * k + l] * d.s[l] * v[j * k + l].conj()
                })
            })
            .collect()
    }

    fn worst(a: &[C64], b: &[C64]) -> f64 {
        a.iter()
            .zip(b)
            .map(|(x, y)| (x - y).norm())
            .fold(0.0, f64::max)
    }

    /// The shared routine, made to fail on the inputs `fails` names.
    fn failing_on(fails: Vec<Vec<C64>>) -> impl Fn(&MatrixStack) -> Result<Svd, LinalgError> {
        move |h: &MatrixStack| {
            if fails.iter().any(|f| f.as_slice() == h.line(0)) {
                Err(LinalgError::NoConvergence {
                    what: "svd",
                    line: 0,
                })
            } else {
                svd(h)
            }
        }
    }

    /// When the shared decomposition does not converge on a line, the line
    /// halved is decomposed and its singular values doubled back; when that
    /// fails too, the line with its rows reversed, and its left vectors'
    /// rows put back. Each gives the same matrix back.
    #[test]
    fn mimo_twr_a_line_the_decomposition_does_not_take_is_tried_halved_then_reversed() {
        let a = tall_line();
        let (n, m) = (4, 3);
        let direct = svd(&one_line(a.clone(), n, m).unwrap()).unwrap();
        let half: Vec<C64> = a.iter().map(|v| v * 0.5).collect();
        let first = failing_on(vec![a.clone()]);
        let d = decompose_with(a.clone(), n, m, &first).unwrap().unwrap();
        assert!(worst(&rebuilt(&d, n, m), &a) < 1e-14);
        assert!(d
            .s
            .iter()
            .zip(&direct.s)
            .all(|(x, y)| (x - y).abs() < 1e-14));
        let both = failing_on(vec![a.clone(), half]);
        let d = decompose_with(a.clone(), n, m, &both).unwrap().unwrap();
        assert!(worst(&rebuilt(&d, n, m), &a) < 1e-14);
        assert!(d
            .s
            .iter()
            .zip(&direct.s)
            .all(|(x, y)| (x - y).abs() < 1e-14));
        // A line that converges first time is decomposed as before, bit for
        // bit.
        let none = failing_on(Vec::new());
        assert_eq!(decompose_with(a, n, m, &none).unwrap().unwrap(), direct);
    }

    /// A line that no try decomposes, a line with an entry not finite and a
    /// zero line are dropped by the law's forms, by name; the plain forms
    /// keep their refusal for the first two and give zeros for the third.
    #[test]
    fn mimo_twr_a_line_with_no_decomposition_is_dropped_by_name() {
        let (n, m) = (4, 3);
        let ones = [1.0; 4];
        let reg = Regularization::Tikhonov { floor: 0.05 };
        let never = |_: &MatrixStack| -> Result<Svd, LinalgError> {
            Err(LinalgError::NoConvergence {
                what: "svd",
                line: 0,
            })
        };
        let r = decompose_with(tall_line(), n, m, &never).unwrap();
        assert_eq!(or_drop(r).unwrap().unwrap_err(), Dropped::NoConvergence);

        let mut nan = tall_line();
        nan[5] = C64::new(f64::NAN, 0.0);
        let got = try_line_inverse(&nan, n, m, &ones, reg, 0.1).unwrap();
        assert_eq!(got.unwrap_err(), Dropped::NotFinite);
        assert_eq!(
            try_singular_values(&nan, n, m, &ones).unwrap().unwrap_err(),
            Dropped::NotFinite
        );
        assert!(line_inverse(&nan, n, m, &ones, reg, 0.1).is_err());

        let zero = vec![ZERO; n * m];
        let got = try_line_inverse(&zero, n, m, &ones, reg, 0.1).unwrap();
        assert_eq!(got.unwrap_err(), Dropped::Zero);
        // A line whose only non-zero row has no weight is zero as weighted.
        let mut one_row = vec![ZERO; n * m];
        one_row[0] = C64::new(1.0, 0.0);
        let w = [0.0, 1.0, 1.0, 1.0];
        assert_eq!(
            try_singular_values(&one_row, n, m, &w)
                .unwrap()
                .unwrap_err(),
            Dropped::Zero
        );
        assert_eq!(singular_values(&zero, n, m, &ones).unwrap(), vec![0.0; 3]);
        assert_eq!(Dropped::Zero.name(), "zero");
        assert_eq!(Dropped::NotFinite.name(), "not finite");
        assert_eq!(Dropped::NoConvergence.name(), "no convergence");
    }
}
