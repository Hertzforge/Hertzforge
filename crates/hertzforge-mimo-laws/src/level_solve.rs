//! The drive whose response autospectra fit the specified ones by least squares, on one line,
//! with the correlation between any two drives held under a limit. The optimal diagonal law
//! (`optimal_diagonal.rs`) solves it on every line of every loop.
//!
//! # The problem
//!
//! With the rows `h_k` of the frequency response (one for each control), the specified
//! autospectra `a_k` and `r_k = h_k S h_k^H`, the drive's spectral density matrix `S` minimizes
//!
//! ```text
//! F(S) = q sum_k ((r_k - a_k) / a)^2 + price tr(S) / P
//! subject to  S >= 0  and  |S_ij| <= c sqrt(S_ii S_jj)  for every pair of drives.
//! ```
//!
//! `a` is the root mean square of the line's `a_k`, one number for all its controls, so a loud
//! control counts for more than a quiet one. `P` is the total power of equal, uncorrelated drives
//! at the level that gives the controls their right mean in decibels, and `q = (10 / ln 10)^2`
//! makes a small error of a control at the line's own level count as its square in decibels. The
//! price is then a number without units: what the drive of those equal drives costs, against
//! errors in decibels squared.
//!
//! # The method
//!
//! Both limits are convex: the second says that the 2 x 2 matrix of `c S_ii`, `c S_jj` and
//! `S_ij` is positive semi-definite. A logarithm of each determinant keeps `S` inside them,
//!
//! ```text
//! F(S) - mu [ ln det S + sum_{i<j} ln(c^2 S_ii S_jj - |S_ij|^2) ],
//! ```
//!
//! and Newton's method follows the minimum as `mu` is lowered to a last value (S. Boyd and
//! L. Vandenberghe, "Convex Optimization", Cambridge University Press, 2004, chapter 11). With
//! that value fixed, the answer is a smooth function of the frequency response and the last
//! loop's answer is a good start for the next.
//!
//! Every drive the method passes through is strictly inside both limits, so it can be stopped
//! after any step and still give a drive that may be played.
//!
//! The unknowns are the `n^2` real numbers of a Hermitian matrix of `n` drives: its diagonal,
//! then the real and the imaginary parts of the terms above it times the square root of 2.
//!
//! Only additions, products, quotients, square roots and [`detmath::ln`] are used, so the native
//! law and the law file take the same steps.

// Index loops over drives and controls mirror the matrix algebra.
#![allow(clippy::needless_range_loop)]

use crate::broyden::detmath;
use crate::support::ZERO;
use hertzforge_sdm::C64;

/// `(10 / ln 10)^2`: a small relative error squared, as decibels squared.
const Q: f64 = (10.0 / detmath::LN10) * (10.0 / detmath::LN10);
const SQRT2: f64 = std::f64::consts::SQRT_2;
/// The last `mu` leaves the cost within `TOLERANCE q K` of its least value, for `K` controls.
pub(crate) const TOLERANCE: f64 = 1e-3;
/// A control that needs this much more drive than the line's median control (a dead channel) has
/// no part in the mean level the price is measured by.
const REACH: f64 = 1e6;
/// A drive whose smallest pivot is below this fraction of its diagonal counts as singular.
const SMALLEST_PIVOT: f64 = 1e-14;
/// How far a drive is moved toward equal, uncorrelated ones before it starts a solve: enough to
/// be strictly inside the limits.
const INWARD: f64 = 1e-3;
/// The most times a step is halved.
const HALVINGS: usize = 40;

/// How a line is solved.
#[derive(Clone, Copy, Debug)]
pub(crate) struct Options {
    /// What the drive of equal, uncorrelated drives costs.
    pub price: f64,
    /// The most correlation of two drives; 1 leaves the pairs free.
    pub most: f64,
    /// The most Newton steps.
    pub steps: usize,
}

/// How a line's solve ended.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub(crate) struct Ended {
    /// Newton steps taken.
    pub steps: usize,
    /// The minimum for the last `mu` was reached, to far less than `mu` itself leaves: solving
    /// again with the same frequency response would change nothing that matters.
    pub settled: bool,
    /// The caller stopped it before it had taken its steps.
    pub stopped: bool,
}

/// `dst += c_0 r_0 + ... + c_3 r_3`, on equal lengths.
#[inline]
fn add4(dst: &mut [f64], r: [&[f64]; 4], c: [f64; 4]) {
    let n = dst.len();
    let (r0, r1, r2, r3) = (&r[0][..n], &r[1][..n], &r[2][..n], &r[3][..n]);
    for i in 0..n {
        dst[i] += c[0] * r0[i] + c[1] * r1[i] + c[2] * r2[i] + c[3] * r3[i];
    }
}

#[inline]
fn add1(dst: &mut [f64], r: &[f64], c: f64) {
    for (d, x) in dst.iter_mut().zip(r) {
        *d += c * x;
    }
}

#[inline]
fn dot(a: &[f64], b: &[f64]) -> f64 {
    let n = a.len().min(b.len());
    let (a, b) = (&a[..n], &b[..n]);
    // Eight sums side by side, so the compiler can use vector registers.
    let mut lanes = [0.0; 8];
    let ((a8, a), (b8, b)) = (a.as_chunks::<8>(), b.as_chunks::<8>());
    for (x, y) in a8.iter().zip(b8) {
        for i in 0..8 {
            lanes[i] += x[i] * y[i];
        }
    }
    let mut sum: f64 = lanes.iter().sum();
    for (x, y) in a.iter().zip(b) {
        sum += x * y;
    }
    sum
}

/// `a = U^T U` in the upper triangle of `a` (`p` by `p`, row-major), four rows at a time.
/// `false` when `a` is not positive definite.
fn factor(a: &mut [f64], p: usize) -> bool {
    let mut k = 0;
    while k < p {
        let end = (k + 4).min(p);
        for i in k..end {
            let (above, row) = a.split_at_mut(i * p);
            let row = &mut row[i..p];
            for t in k..i {
                let u = &above[t * p + i..t * p + p];
                add1(row, u, -u[0]);
            }
            if !(row[0] > 0.0 && row[0].is_finite()) {
                return false;
            }
            let s = 1.0 / row[0].sqrt();
            for v in row.iter_mut() {
                *v *= s;
            }
        }
        if end - k == 4 {
            let (above, below) = a.split_at_mut(end * p);
            for i in end..p {
                let u = |t: usize| &above[(k + t) * p + i..(k + t) * p + p];
                let r = [u(0), u(1), u(2), u(3)];
                let c = [-r[0][0], -r[1][0], -r[2][0], -r[3][0]];
                add4(&mut below[(i - end) * p + i..(i - end) * p + p], r, c);
            }
        }
        k = end;
    }
    true
}

/// Solve `U^T U z = b` in place.
fn back(u: &[f64], p: usize, z: &mut [f64]) {
    for i in 0..p {
        let (head, tail) = z.split_at_mut(i + 1);
        head[i] /= u[i * p + i];
        add1(tail, &u[i * p + i + 1..i * p + p], -head[i]);
    }
    for i in (0..p).rev() {
        let s = dot(&u[i * p + i + 1..i * p + p], &z[i + 1..p]);
        z[i] = (z[i] - s) / u[i * p + i];
    }
}

/// Everything one line's solve works in, kept from line to line so nothing is allocated.
pub(crate) struct Workspace {
    nc: usize,
    nd: usize,
    /// The pairs of drives `i < j`, in the order of the unknowns.
    pairs: Vec<(usize, usize)>,
    /// The scaled frequency response, controls by drives.
    g: Vec<C64>,
    /// The levels over their root mean square.
    b: Vec<f64>,
    /// The response of every control to every unknown, controls by unknowns.
    rows: Vec<f64>,
    /// The curvature of the squared error.
    fixed: Vec<f64>,
    hess: Vec<f64>,
    grad: Vec<f64>,
    step: Vec<f64>,
    scale: Vec<f64>,
    x: Vec<f64>,
    trial: Vec<f64>,
    r: Vec<f64>,
    /// A Cholesky factor of `S`, drives by drives, and `S^-1`.
    lower: Vec<C64>,
    inverse: Vec<C64>,
    /// `S^-1` gathered by pair: row `d`, the columns `i` and the columns `j` of the pairs, real
    /// and imaginary parts apart.
    gathered: [Vec<f64>; 4],
    needs: Vec<f64>,
}

/// The unknowns of the Hermitian matrix `s` over `per`.
fn to_vector(s: &[C64], n: usize, pairs: &[(usize, usize)], per: f64, x: &mut [f64]) {
    let m = pairs.len();
    for d in 0..n {
        x[d] = s[d * n + d].re / per;
    }
    for (p, &(i, j)) in pairs.iter().enumerate() {
        x[n + p] = SQRT2 * s[i * n + j].re / per;
        x[n + m + p] = SQRT2 * s[i * n + j].im / per;
    }
}

/// The Hermitian matrix of the unknowns `x`, times `per`.
fn to_matrix(x: &[f64], n: usize, pairs: &[(usize, usize)], per: f64, s: &mut [C64]) {
    let m = pairs.len();
    for d in 0..n {
        s[d * n + d] = C64::new(x[d] * per, 0.0);
    }
    let half = 0.5 * SQRT2 * per;
    for (p, &(i, j)) in pairs.iter().enumerate() {
        let v = C64::new(x[n + p] * half, x[n + m + p] * half);
        s[i * n + j] = v;
        s[j * n + i] = v.conj();
    }
}

/// The Cholesky factor `L` of `s = L L^H`, in place of `s`, and `ln det s`. `None` when `s` is
/// singular or not positive definite.
fn cholesky(s: &mut [C64], n: usize) -> Option<f64> {
    let mut logs = 0.0;
    for j in 0..n {
        let whole = s[j * n + j].re;
        let mut d = whole;
        for t in 0..j {
            d -= s[j * n + t].norm_sqr();
        }
        if !(d > SMALLEST_PIVOT * whole && d.is_finite()) {
            return None;
        }
        logs += detmath::ln(d);
        let root = d.sqrt();
        s[j * n + j] = C64::new(root, 0.0);
        for i in (j + 1)..n {
            let mut v = s[i * n + j];
            for t in 0..j {
                v -= s[i * n + t] * s[j * n + t].conj();
            }
            s[i * n + j] = v / root;
        }
    }
    Some(logs)
}

/// The inverse of `L L^H`.
fn invert(l: &[C64], n: usize, out: &mut [C64]) {
    for c in 0..n {
        // L y = e_c, then L^H z = y, in column c of `out`.
        for i in 0..n {
            let mut v = if i == c { C64::new(1.0, 0.0) } else { ZERO };
            for t in c..i {
                v -= l[i * n + t] * out[t * n + c];
            }
            out[i * n + c] = if i < c { ZERO } else { v / l[i * n + i].re };
        }
        for i in (0..n).rev() {
            let mut v = out[i * n + c];
            for t in (i + 1)..n {
                v -= l[t * n + i].conj() * out[t * n + c];
            }
            out[i * n + c] = v / l[i * n + i].re;
        }
    }
    for i in 0..n {
        out[i * n + i].im = 0.0;
        for j in (i + 1)..n {
            let v = (out[i * n + j] + out[j * n + i].conj()) * 0.5;
            out[i * n + j] = v;
            out[j * n + i] = v.conj();
        }
    }
}

impl Workspace {
    pub fn new(nc: usize, nd: usize) -> Self {
        let pairs: Vec<(usize, usize)> = (0..nd)
            .flat_map(|i| ((i + 1)..nd).map(move |j| (i, j)))
            .collect();
        let p = nd * nd;
        let m = nd * pairs.len();
        Workspace {
            nc,
            nd,
            g: vec![ZERO; nc * nd],
            b: vec![0.0; nc],
            rows: vec![0.0; nc * p],
            fixed: vec![0.0; p * p],
            hess: vec![0.0; p * p],
            grad: vec![0.0; p],
            step: vec![0.0; p],
            scale: vec![0.0; p],
            x: vec![0.0; p],
            trial: vec![0.0; p],
            r: vec![0.0; nc],
            lower: vec![ZERO; p],
            inverse: vec![ZERO; p],
            gathered: std::array::from_fn(|_| vec![0.0; m]),
            needs: Vec::with_capacity(nc),
            pairs,
        }
    }

    /// The power of each of the equal, uncorrelated drives that give the levels their mean in
    /// decibels, over the controls that can be reached; `None` with no such control.
    fn even_power(&mut self, h: &[C64], levels: &[f64]) -> Option<f64> {
        let (nc, nd) = (self.nc, self.nd);
        self.needs.clear();
        for k in 0..nc {
            let size: f64 = h[k * nd..(k + 1) * nd].iter().map(|v| v.norm_sqr()).sum();
            if levels[k] > 0.0 && levels[k].is_finite() && size > 0.0 && size.is_finite() {
                self.needs.push(levels[k] / size);
            }
        }
        let n = self.needs.len();
        if n == 0 {
            return None;
        }
        self.needs.sort_by(f64::total_cmp);
        let middle = 0.5 * (self.needs[(n - 1) / 2] + self.needs[n / 2]);
        let mut sum = 0.0;
        let mut count = 0.0;
        for &v in self.needs.iter().filter(|&&v| v <= REACH * middle) {
            sum += detmath::ln(v);
            count += 1.0;
        }
        let per = detmath::exp(sum / count);
        (per > 0.0 && per.is_finite()).then_some(per)
    }

    /// The scaled problem of one line; the number of its controls that have a level.
    fn set(&mut self, h: &[C64], levels: &[f64], per: f64) -> f64 {
        let (nc, nd, p) = (self.nc, self.nd, self.nd * self.nd);
        let given = |v: f64| v > 0.0 && v.is_finite();
        let (mut sum, mut count) = (0.0, 0.0);
        for &a in levels.iter().filter(|&&a| given(a)) {
            sum += a * a;
            count += 1.0;
        }
        let mean = (sum / count).sqrt();
        let k = (per / mean).sqrt();
        for c in 0..nc {
            let on = given(levels[c]);
            self.b[c] = if on { levels[c] / mean } else { 0.0 };
            for d in 0..nd {
                self.g[c * nd + d] = if on { h[c * nd + d] * k } else { ZERO };
            }
        }
        // The rows of r = A x: dr = Re tr(g^H g dS), with g a control's row.
        let m = self.pairs.len();
        for c in 0..nc {
            let g = &self.g[c * nd..(c + 1) * nd];
            let row = &mut self.rows[c * p..(c + 1) * p];
            for d in 0..nd {
                row[d] = g[d].norm_sqr();
            }
            for (q, &(i, j)) in self.pairs.iter().enumerate() {
                let v = g[i].conj() * g[j];
                row[nd + q] = SQRT2 * v.re;
                row[nd + m + q] = SQRT2 * v.im;
            }
        }
        // 2 q A^T A, its upper triangle, four controls at a time.
        self.fixed.fill(0.0);
        for i in 0..p {
            let out = &mut self.fixed[i * p + i..i * p + p];
            let row = |c: usize| &self.rows[c * p + i..c * p + p];
            let mut c = 0;
            while c + 4 <= nc {
                let r = [row(c), row(c + 1), row(c + 2), row(c + 3)];
                add4(out, r, r.map(|r| 2.0 * Q * r[0]));
                c += 4;
            }
            for c in c..nc {
                add1(out, row(c), 2.0 * Q * row(c)[0]);
            }
        }
        count
    }

    /// The cost without the barrier.
    fn cost(rows: &[f64], b: &[f64], x: &[f64], price: f64, nd: usize) -> f64 {
        let p = nd * nd;
        let mut sum = 0.0;
        for (c, &b) in b.iter().enumerate() {
            let e = dot(&rows[c * p..(c + 1) * p], x) - b;
            sum += e * e;
        }
        Q * sum + price * x[..nd].iter().sum::<f64>()
    }

    /// Whether `x` is strictly inside the limits, and the sum of the logarithms there. Leaves the
    /// Cholesky factor of its matrix in `lower`.
    fn inside(
        x: &[f64],
        nd: usize,
        pairs: &[(usize, usize)],
        most: f64,
        lower: &mut [C64],
    ) -> Option<f64> {
        to_matrix(x, nd, pairs, 1.0, lower);
        let mut logs = cholesky(lower, nd)?;
        if most < 1.0 {
            let m = pairs.len();
            for (q, &(i, j)) in pairs.iter().enumerate() {
                let (re, im) = (x[nd + q], x[nd + m + q]);
                let e = most * most * x[i] * x[j] - 0.5 * (re * re + im * im);
                if !(e > 0.0 && e.is_finite()) {
                    return None;
                }
                logs += detmath::ln(e);
            }
        }
        Some(logs)
    }

    /// The gradient of the barrier in `grad` and its curvature in the upper triangle of `hess`,
    /// at `x`, whose Cholesky factor is in `lower`.
    fn barrier(&mut self, most: f64) {
        let (n, m, p) = (self.nd, self.pairs.len(), self.nd * self.nd);
        invert(&self.lower, n, &mut self.inverse);
        let t = &self.inverse;
        to_vector(t, n, &self.pairs, -1.0, &mut self.grad);
        // The curvature of -ln det S is tr(T E_p T E_q) with T = S^-1 and E the unit matrix of
        // each unknown.
        let [ire, iim, jre, jim] = &mut self.gathered;
        for d in 0..n {
            for (q, &(i, j)) in self.pairs.iter().enumerate() {
                let (a, b) = (t[d * n + i], t[d * n + j]);
                ire[d * m + q] = a.re;
                iim[d * m + q] = a.im;
                jre[d * m + q] = b.re;
                jim[d * m + q] = b.im;
            }
        }
        for d in 0..n {
            let row = &mut self.hess[d * p..(d + 1) * p];
            for e in d..n {
                row[e] = t[d * n + e].norm_sqr();
            }
            let (ar, ai) = (&ire[d * m..(d + 1) * m], &iim[d * m..(d + 1) * m]);
            let (br, bi) = (&jre[d * m..(d + 1) * m], &jim[d * m..(d + 1) * m]);
            let (re, im) = row[n..].split_at_mut(m);
            for q in 0..m {
                // T_di T_jd
                re[q] = SQRT2 * (ar[q] * br[q] + ai[q] * bi[q]);
                im[q] = SQRT2 * (ar[q] * bi[q] - ai[q] * br[q]);
            }
        }
        for (o, &(i, j)) in self.pairs.iter().enumerate() {
            // For the pairs (i, j) and (k, l): one = T_jk T_li, two = T_jl T_ki.
            let (of_i, of_j) = (i * m..(i + 1) * m, j * m..(j + 1) * m);
            let (jkr, jki) = (&ire[of_j.clone()], &iim[of_j.clone()]);
            let (ilr, ili) = (&jre[of_i.clone()], &jim[of_i.clone()]);
            let (jlr, jli) = (&jre[of_j.clone()], &jim[of_j]);
            let (ikr, iki) = (&ire[of_i.clone()], &iim[of_i]);
            let (first, second) = self.hess.split_at_mut((n + m) * p);
            let row = &mut first[(n + o) * p + n..(n + o) * p + p];
            let (rr, ri) = row.split_at_mut(m);
            let ii = &mut second[o * p + n + m..o * p + p];
            for q in 0..m {
                let one_re = jkr[q] * ilr[q] + jki[q] * ili[q];
                let one_im = jki[q] * ilr[q] - jkr[q] * ili[q];
                let two_re = jlr[q] * ikr[q] + jli[q] * iki[q];
                let two_im = jli[q] * ikr[q] - jlr[q] * iki[q];
                rr[q] = one_re + two_re;
                ri[q] = two_im - one_im;
                ii[q] = two_re - one_re;
            }
        }
        if most >= 1.0 {
            return;
        }
        // -ln e of each pair, e = c^2 x_i x_j - (re^2 + im^2) / 2: its gradient is -de / e and its
        // curvature de de^T / e^2 - d2e / e.
        let c2 = most * most;
        for (q, &(i, j)) in self.pairs.iter().enumerate() {
            let x = &self.x;
            let (re, im) = (x[n + q], x[n + m + q]);
            let e = c2 * x[i] * x[j] - 0.5 * (re * re + im * im);
            let at = [i, j, n + q, n + m + q];
            let de = [c2 * x[j] / e, c2 * x[i] / e, -re / e, -im / e];
            for a in 0..4 {
                self.grad[at[a]] -= de[a];
                for b in a..4 {
                    let mut v = de[a] * de[b];
                    if a == b && a > 1 {
                        v += 1.0 / e;
                    }
                    if (a, b) == (0, 1) {
                        v -= c2 / e;
                    }
                    self.hess[at[a] * p + at[b]] += v;
                }
            }
        }
    }

    /// Solve one line. `h` is the frequency response, controls by drives, `levels` the specified
    /// autospectra (a control with none has 0 or a value that is not finite), and `drive` the
    /// drive the solve starts from (`warm`) and the one it ends with. A line with no control that
    /// can be reached gets no drive. `stop` is asked before every Newton step.
    pub fn solve(
        &mut self,
        h: &[C64],
        levels: &[f64],
        o: &Options,
        warm: bool,
        drive: &mut [C64],
        stop: &dyn Fn() -> bool,
    ) -> Ended {
        let (nd, p) = (self.nd, self.nd * self.nd);
        // Stopped before it began, a line that has a drive keeps it.
        if warm && stop() {
            return Ended {
                stopped: true,
                ..Ended::default()
            };
        }
        let finite = h.iter().all(|v| v.re.is_finite() && v.im.is_finite());
        let Some(per) = finite.then(|| self.even_power(h, levels)).flatten() else {
            drive.fill(ZERO);
            return Ended {
                settled: true,
                ..Ended::default()
            };
        };
        let count = self.set(h, levels, per);
        let price = o.price / nd as f64;
        let pairs = o.most < 1.0 && nd > 1;
        // The barrier's parameter: F at the minimum for mu is within nu mu of its least value.
        let nu = if pairs { p as f64 } else { nd as f64 };
        let last = TOLERANCE * Q * count / nu;

        let even = |x: &mut [f64]| {
            x.fill(0.0);
            x[..nd].fill(1.0);
        };
        even(&mut self.trial);
        let even_cost = Self::cost(&self.rows, &self.b, &self.trial, price, nd);
        let mut mu = last;
        let mut logs = None;
        if warm {
            to_vector(drive, nd, &self.pairs, per, &mut self.x);
            for (x, e) in self.x.iter_mut().zip(&self.trial) {
                *x = (1.0 - INWARD) * *x + INWARD * e;
            }
            // Worse than equal drives, it is no start.
            if Self::cost(&self.rows, &self.b, &self.x, price, nd) <= even_cost {
                logs = Self::inside(&self.x, nd, &self.pairs, o.most, &mut self.lower);
            }
        }
        let mut logs = logs.unwrap_or_else(|| {
            even(&mut self.x);
            mu = (even_cost / nu).max(last);
            Self::inside(&self.x, nd, &self.pairs, o.most, &mut self.lower).unwrap_or(0.0)
        });

        let mut ended = Ended::default();
        while ended.steps < o.steps {
            if stop() {
                ended.stopped = true;
                break;
            }
            self.barrier(o.most);
            for c in 0..self.nc {
                self.r[c] = dot(&self.rows[c * p..(c + 1) * p], &self.x) - self.b[c];
            }
            for g in self.grad.iter_mut() {
                *g *= mu;
            }
            for c in 0..self.nc {
                let k = 2.0 * Q * self.r[c];
                add1(&mut self.grad, &self.rows[c * p..(c + 1) * p], k);
            }
            for g in &mut self.grad[..nd] {
                *g += price;
            }
            for i in 0..p {
                self.scale[i] = 1.0 / (mu * self.hess[i * p + i] + self.fixed[i * p + i]).sqrt();
            }
            for i in 0..p {
                let s = self.scale[i];
                let (row, fixed) = (
                    &mut self.hess[i * p + i..i * p + p],
                    &self.fixed[i * p + i..i * p + p],
                );
                for ((v, f), t) in row.iter_mut().zip(fixed).zip(&self.scale[i..]) {
                    *v = (mu * *v + f) * s * t;
                }
                self.step[i] = -s * self.grad[i];
            }
            if !factor(&mut self.hess, p) {
                break;
            }
            back(&self.hess, p, &mut self.step);
            for (v, s) in self.step.iter_mut().zip(&self.scale) {
                *v *= s;
            }
            let slope = dot(&self.grad, &self.step);
            // The Newton decrement: how far the minimum for this mu is.
            let far = ((-slope).max(0.0) / mu).sqrt();
            let now = Self::cost(&self.rows, &self.b, &self.x, price, nd) - mu * logs;
            let mut length = 1.0;
            let mut moved = false;
            for _ in 0..HALVINGS {
                for i in 0..p {
                    self.trial[i] = self.x[i] + length * self.step[i];
                }
                if let Some(l) = Self::inside(&self.trial, nd, &self.pairs, o.most, &mut self.lower)
                {
                    let then = Self::cost(&self.rows, &self.b, &self.trial, price, nd) - mu * l;
                    if then <= now + 0.1 * length * slope + 1e-9 * now.abs() || far < 1e-3 {
                        std::mem::swap(&mut self.x, &mut self.trial);
                        logs = l;
                        moved = true;
                        break;
                    }
                }
                length *= 0.5;
            }
            ended.steps += 1;
            if !moved {
                break;
            }
            if far < 0.5 && length == 1.0 {
                if mu <= last {
                    ended.settled = true;
                    break;
                }
                mu = (0.1 * mu).max(last);
            }
        }
        to_matrix(&self.x, nd, &self.pairs, per, drive);
        ended
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NEVER: &dyn Fn() -> bool = &|| false;
    const SHIPS: Options = Options {
        price: 1.0,
        most: 0.95,
        steps: 80,
    };

    struct Rng(u64);

    impl Rng {
        fn next(&mut self) -> f64 {
            self.0 = self
                .0
                .wrapping_mul(6364136223846793005)
                .wrapping_add(1442695040888963407);
            ((self.0 >> 11) as f64 / (1u64 << 53) as f64) * 2.0 - 1.0
        }
        fn stack(&mut self, n: usize) -> Vec<C64> {
            (0..n).map(|_| C64::new(self.next(), self.next())).collect()
        }
    }

    fn response(h: &[C64], s: &[C64], nc: usize, nd: usize) -> Vec<f64> {
        (0..nc)
            .map(|k| {
                let h = &h[k * nd..(k + 1) * nd];
                let mut r = 0.0;
                for i in 0..nd {
                    for j in 0..nd {
                        r += (h[i] * s[i * nd + j] * h[j].conj()).re;
                    }
                }
                r
            })
            .collect()
    }

    /// F as the module's text states it.
    fn cost(h: &[C64], a: &[f64], s: &[C64], price: f64, nc: usize, nd: usize) -> f64 {
        let mean = (a.iter().map(|a| a * a).sum::<f64>() / nc as f64).sqrt();
        let per = (0..nc)
            .map(|k| {
                let size: f64 = h[k * nd..(k + 1) * nd].iter().map(|v| v.norm_sqr()).sum();
                (a[k] / size).ln()
            })
            .sum::<f64>()
            / nc as f64;
        let trace: f64 = (0..nd).map(|d| s[d * nd + d].re).sum();
        let r = response(h, s, nc, nd);
        let e: f64 = r.iter().zip(a).map(|(r, a)| ((r - a) / mean).powi(2)).sum();
        (10.0 / 10f64.ln()).powi(2) * e + price * trace / (nd as f64 * per.exp())
    }

    fn case(seed: u64, nc: usize, nd: usize) -> (Vec<C64>, Vec<f64>) {
        let mut rng = Rng(seed);
        let h = rng.stack(nc * nd);
        let a = (0..nc).map(|_| 10f64.powf(rng.next())).collect();
        (h, a)
    }

    /// The largest correlation of two drives, and whether the drive is positive definite.
    fn limits(s: &[C64], nd: usize) -> (f64, bool) {
        let mut worst = 0.0f64;
        for i in 0..nd {
            for j in 0..nd {
                if i != j {
                    let k = (s[i * nd + i].re * s[j * nd + j].re).sqrt();
                    worst = worst.max(s[i * nd + j].norm() / k);
                }
            }
        }
        (worst, cholesky(&mut s.to_vec(), nd).is_some())
    }

    #[test]
    fn the_factor_solves_a_system_of_every_size() {
        for p in 1..=14 {
            let mut rng = Rng(p as u64);
            let b: Vec<f64> = (0..p * p).map(|_| rng.next()).collect();
            let mut a = vec![0.0; p * p];
            for i in 0..p {
                for j in 0..p {
                    a[i * p + j] = (0..p).map(|k| b[k * p + i] * b[k * p + j]).sum::<f64>()
                        + if i == j { 1.0 } else { 0.0 };
                }
            }
            let want: Vec<f64> = (0..p).map(|_| rng.next()).collect();
            let mut z: Vec<f64> = (0..p).map(|i| dot(&a[i * p..(i + 1) * p], &want)).collect();
            assert!(factor(&mut a, p));
            back(&a, p, &mut z);
            for (z, w) in z.iter().zip(&want) {
                assert!((z - w).abs() < 1e-10, "{p}: {z} against {w}");
            }
        }
        assert!(
            !factor(&mut [1.0, 2.0, 2.0, 1.0], 2),
            "not positive definite"
        );
    }

    #[test]
    fn the_curvature_of_the_barrier_is_that_of_its_gradient() {
        let (nc, nd) = (5, 4);
        let p = nd * nd;
        let (h, a) = case(3, nc, nd);
        let mut w = Workspace::new(nc, nd);
        let mut s = vec![ZERO; p];
        // A drive well inside the limits.
        w.solve(&h, &a, &Options { steps: 4, ..SHIPS }, false, &mut s, NEVER);
        let x = w.x.clone();
        let at = |w: &mut Workspace, x: &[f64]| {
            w.x.copy_from_slice(x);
            let l = Workspace::inside(x, nd, &w.pairs, 0.95, &mut w.lower).expect("inside");
            w.barrier(0.95);
            (-l, w.grad.clone(), w.hess.clone())
        };
        let (_, grad, hess) = at(&mut w, &x);
        for q in 0..p {
            let e = 1e-6 * x[..nd].iter().fold(1.0f64, |m, v| m.min(*v));
            let (mut up, mut down) = (x.clone(), x.clone());
            up[q] += e;
            down[q] -= e;
            let (fu, gu, _) = at(&mut w, &up);
            let (fd, gd, _) = at(&mut w, &down);
            let slope = (fu - fd) / (2.0 * e);
            assert!(
                (slope - grad[q]).abs() < 1e-5 * (1.0 + grad[q].abs()),
                "slope {q}"
            );
            for k in 0..=q {
                let bend = (gu[k] - gd[k]) / (2.0 * e);
                let size = (hess[k * p + k] * hess[q * p + q]).sqrt();
                let got = hess[k * p + q];
                assert!((bend - got).abs() < 1e-5 * size, "{k} {q}: {bend} {got}");
            }
        }
    }

    #[test]
    fn no_drive_inside_the_limits_costs_less() {
        for (seed, nc, nd) in [(1, 8, 3), (2, 4, 4), (3, 3, 5), (4, 6, 1), (5, 12, 2)] {
            let (h, a) = case(seed, nc, nd);
            let mut w = Workspace::new(nc, nd);
            let mut s = vec![ZERO; nd * nd];
            let ended = w.solve(&h, &a, &SHIPS, false, &mut s, NEVER);
            assert!(ended.settled, "{nc} x {nd}: {ended:?}");
            let (worst, definite) = limits(&s, nd);
            assert!(worst <= 0.95 && definite, "{nc} x {nd}: {worst}");
            let best = cost(&h, &a, &s, 1.0, nc, nd);
            // The problem is convex, so a lower cost anywhere would show on a short step toward it.
            let bound = TOLERANCE * Q * nc as f64;
            let mut rng = Rng(77 + seed);
            for _ in 0..3000 {
                let b = rng.stack(nd * nd);
                let size = 10f64.powf(rng.next());
                let k = 10f64.powf(2.0 * rng.next() - 2.0);
                let mut other = vec![ZERO; nd * nd];
                for i in 0..nd {
                    for j in 0..nd {
                        let v: C64 = (0..nd).map(|t| b[i * nd + t] * b[j * nd + t].conj()).sum();
                        let v = if i == j { v } else { v * 0.9 };
                        other[i * nd + j] = v * size;
                    }
                }
                if limits(&other, nd).0 > 0.95 {
                    continue;
                }
                let near: Vec<C64> = s
                    .iter()
                    .zip(&other)
                    .map(|(s, o)| s * (1.0 - k) + o * k)
                    .collect();
                let c = cost(&h, &a, &near, 1.0, nc, nd);
                assert!(c >= best - bound, "{nc} x {nd}: {c} is below {best}");
            }
        }
    }

    #[test]
    fn a_reachable_specification_is_met_and_the_price_lowers_the_drive() {
        let (nc, nd) = (10, 3);
        let (h, _) = case(9, nc, nd);
        let mut rng = Rng(10);
        let b = rng.stack(nd * nd);
        let mut truth = vec![ZERO; nd * nd];
        for i in 0..nd {
            for j in 0..nd {
                truth[i * nd + j] = (0..nd).map(|t| b[i * nd + t] * b[j * nd + t].conj()).sum();
                if i == j {
                    truth[i * nd + j] += 1.0;
                }
            }
        }
        let a = response(&h, &truth, nc, nd);
        let mut w = Workspace::new(nc, nd);
        let mut power = Vec::new();
        for price in [1e-6, 1.0, 100.0] {
            let mut s = vec![ZERO; nd * nd];
            w.solve(&h, &a, &Options { price, ..SHIPS }, false, &mut s, NEVER);
            power.push((0..nd).map(|d| s[d * nd + d].re).sum::<f64>());
            if price < 1e-3 {
                for (r, a) in response(&h, &s, nc, nd).iter().zip(&a) {
                    assert!((10.0 * (r / a).log10()).abs() < 0.1, "{r} against {a}");
                }
            }
        }
        assert!(power[2] < 0.9 * power[1], "{power:?}");
    }

    #[test]
    fn a_solve_stopped_after_any_step_leaves_a_drive_inside_the_limits() {
        let (nc, nd) = (8, 4);
        let (h, a) = case(21, nc, nd);
        let mut w = Workspace::new(nc, nd);
        for asked in 0..12 {
            let left = std::cell::Cell::new(asked);
            let stop = || {
                let n = left.get();
                left.set(n - 1);
                n == 0
            };
            let mut s = vec![ZERO; nd * nd];
            let ended = w.solve(&h, &a, &SHIPS, false, &mut s, &stop);
            assert_eq!(
                (ended.steps, ended.stopped, ended.settled),
                (asked as usize, true, false)
            );
            let (worst, definite) = limits(&s, nd);
            assert!(worst <= 0.95 && definite, "after {asked} steps: {worst}");
        }
        // A line that has a drive and is stopped before it begins keeps it to the bit.
        let mut s = vec![ZERO; nd * nd];
        w.solve(&h, &a, &SHIPS, false, &mut s, NEVER);
        let before = s.clone();
        let other = case(22, nc, nd).0;
        assert!(w.solve(&other, &a, &SHIPS, true, &mut s, &|| true).stopped);
        assert_eq!(s, before);
    }

    #[test]
    fn a_warm_start_ends_where_a_cold_one_does_and_sooner() {
        let (nc, nd) = (12, 4);
        let (h, a) = case(31, nc, nd);
        let mut rng = Rng(32);
        let moved: Vec<C64> = h
            .iter()
            .map(|v| v * (C64::new(1.0, 0.0) + rng.stack(1)[0] * 0.01))
            .collect();
        let mut w = Workspace::new(nc, nd);
        let mut warm = vec![ZERO; nd * nd];
        w.solve(&h, &a, &SHIPS, false, &mut warm, NEVER);
        let mut cold = warm.clone();
        let sooner = w.solve(&moved, &a, &SHIPS, true, &mut warm, NEVER);
        let later = w.solve(&moved, &a, &SHIPS, false, &mut cold, NEVER);
        assert!(sooner.settled && later.settled && 2 * sooner.steps < later.steps);
        let (r, q) = (
            response(&moved, &warm, nc, nd),
            response(&moved, &cold, nc, nd),
        );
        for (r, q) in r.iter().zip(&q) {
            assert!((r / q - 1.0).abs() < 1e-3, "{r} against {q}");
        }
        // A start far worse than equal drives is dropped.
        let mut far: Vec<C64> = warm.iter().map(|v| v * 1e4).collect();
        let again = w.solve(&moved, &a, &SHIPS, true, &mut far, NEVER);
        assert_eq!((again.steps, &far), (later.steps, &cold));
    }

    #[test]
    fn dead_controls_and_empty_lines_do_not_move_the_answer() {
        let (nc, nd) = (6, 3);
        let (h, a) = case(41, nc, nd);
        let mut w = Workspace::new(nc, nd);
        let mut want = vec![ZERO; nd * nd];
        w.solve(&h, &a, &SHIPS, false, &mut want, NEVER);
        // The same line with a control that has no specification: solved as if it were not there.
        for none in [0.0, f64::NAN, -1.0] {
            let more: Vec<C64> = h.iter().copied().chain(Rng(5).stack(nd)).collect();
            let levels: Vec<f64> = a.iter().copied().chain([none]).collect();
            let mut got = vec![ZERO; nd * nd];
            Workspace::new(nc + 1, nd).solve(&more, &levels, &SHIPS, false, &mut got, NEVER);
            for (g, s) in got.iter().zip(&want) {
                assert!((g - s).norm() < 1e-9 * want[0].re, "{none}");
            }
        }
        // A dead control costs its level and no drive is raised for it.
        let mut dead = h.clone();
        for v in &mut dead[..nd] {
            *v *= 1e-9;
        }
        let mut got = vec![ZERO; nd * nd];
        assert!(w.solve(&dead, &a, &SHIPS, false, &mut got, NEVER).settled);
        let trace = |s: &[C64]| (0..nd).map(|d| s[d * nd + d].re).sum::<f64>();
        assert!(trace(&got) < 3.0 * trace(&want));
        // No level, no response, or a response that is not a number: no drive.
        let zero = vec![ZERO; nc * nd];
        let mut bad = h.clone();
        bad[1].im = f64::NAN;
        for (h, a) in [(&h, &vec![0.0; nc]), (&zero, &a), (&bad, &a)] {
            let mut s = want.clone();
            w.solve(h, a, &SHIPS, true, &mut s, NEVER);
            assert!(s.iter().all(|v| *v == ZERO));
        }
    }

    #[test]
    fn the_units_of_the_response_and_of_the_levels_change_nothing_but_the_scale() {
        let (nc, nd) = (7, 3);
        let (h, a) = case(51, nc, nd);
        let mut w = Workspace::new(nc, nd);
        let mut want = vec![ZERO; nd * nd];
        w.solve(&h, &a, &SHIPS, false, &mut want, NEVER);
        for (kh, ka) in [(1e4, 1.0), (1.0, 1e-9), (1e-3, 1e6)] {
            let h: Vec<C64> = h.iter().map(|v| v * kh).collect();
            let a: Vec<f64> = a.iter().map(|v| v * ka).collect();
            let mut got = vec![ZERO; nd * nd];
            w.solve(&h, &a, &SHIPS, false, &mut got, NEVER);
            let k = kh * kh / ka;
            for (g, s) in got.iter().zip(&want) {
                assert!((g * k - s).norm() < 1e-6 * want[0].re);
            }
        }
    }
}
