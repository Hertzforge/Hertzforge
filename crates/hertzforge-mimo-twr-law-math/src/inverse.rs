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

use crate::model::ModelGrid;
use crate::refusal::{in_range, Refusal};
use crate::C64;
use hertzforge_sdm::linalg::svd;
use hertzforge_sdm::MatrixStack;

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

/// The singular values of one weighted line, descending.
pub fn singular_values(h: &[C64], n: usize, m: usize, sqrt_w: &[f64]) -> Result<Vec<f64>, Refusal> {
    let a = weighted(h, n, m, sqrt_w);
    let stack = MatrixStack::from_vec(1, n, m, a).map_err(|e| Refusal::Model(e.to_string()))?;
    Ok(svd(&stack).map_err(|e| Refusal::Model(e.to_string()))?.s)
}

/// The regularized inverse of one line (`n x m`, row-major) with the square
/// roots of the control weights. `mu` is Tikhonov's absolute `mu` (ignored
/// by truncation and by Tikhonov per line, which takes its own).
pub fn line_inverse(
    h: &[C64],
    n: usize,
    m: usize,
    sqrt_w: &[f64],
    reg: Regularization,
    mu: f64,
) -> Result<LineInverse, Refusal> {
    let a = weighted(h, n, m, sqrt_w);
    let stack = MatrixStack::from_vec(1, n, m, a).map_err(|e| Refusal::Model(e.to_string()))?;
    let d = svd(&stack).map_err(|e| Refusal::Model(e.to_string()))?;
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
    Ok(LineInverse { z, s: d.s })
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
        let s = singular_values(&h, n, m, sqrt_w)?;
        smax = smax.max(s.first().copied().unwrap_or(0.0));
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
}
