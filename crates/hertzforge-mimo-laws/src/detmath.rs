//! `ln`, `exp`, `sin` and `cos` by arithmetic only.
//!
//! The native laws and the law files compile the same code for two targets, and a
//! library logarithm may differ between them in the last bit. These functions use
//! only IEEE operations, which round the same way everywhere. Each is accurate to a
//! few units in the last place, which the tests measure against the standard library.

// The split constants by their bits, so no decimal rounding stands
// between them and the values the algorithms need.
/// `ln 2`, high part, 6.93147180369123816490e-01.
const LN2_HI: f64 = f64::from_bits(0x3fe6_2e42_fee0_0000);
/// `ln 2`, low part, 1.90821492927058770002e-10.
const LN2_LO: f64 = f64::from_bits(0x3dea_39ef_3579_3c76);
const INV_LN2: f64 = std::f64::consts::LOG2_E;
const SQRT2: f64 = std::f64::consts::SQRT_2;
/// `ln 10`.
pub const LN10: f64 = std::f64::consts::LN_10;

/// `2^k` for `k` in the normal range.
fn pow2(k: i64) -> f64 {
    f64::from_bits(((k + 1023) as u64) << 52)
}

/// `e^x`.
pub fn exp(x: f64) -> f64 {
    if x.is_nan() {
        return x;
    }
    if x > 709.782_712_893_384 {
        return f64::INFINITY;
    }
    if x < -745.2 {
        return 0.0;
    }
    // x = k ln 2 + r, |r| <= ln 2 / 2, with ln 2 in two parts so r is exact
    // to the rounding of one product.
    let k = (x * INV_LN2 + 0.5).floor();
    let r = (x - k * LN2_HI) - k * LN2_LO;
    // Taylor series to r^16/16!: below 1e-19 at |r| = 0.35.
    let mut p = 1.0 / 20_922_789_888_000.0;
    for d in [
        1_307_674_368_000.0,
        87_178_291_200.0,
        6_227_020_800.0,
        479_001_600.0,
        39_916_800.0,
        3_628_800.0,
        362_880.0,
        40_320.0,
        5_040.0,
        720.0,
        120.0,
        24.0,
        6.0,
        2.0,
        1.0,
        1.0,
    ] {
        p = p * r + 1.0 / d;
    }
    let k = k as i64;
    // Two factors keep each power of two normal, down to the subnormals.
    let (a, b) = if k < -1000 {
        (k + 600, -600)
    } else if k > 1000 {
        (k - 100, 100)
    } else {
        (k, 0)
    };
    p * pow2(a) * pow2(b)
}

/// `ln x`: not a number below zero, minus infinity at zero.
pub fn ln(x: f64) -> f64 {
    if x.is_nan() || x < 0.0 {
        return f64::NAN;
    }
    if x == 0.0 {
        return f64::NEG_INFINITY;
    }
    if x.is_infinite() {
        return x;
    }
    let (mut x, mut e) = (x, 0i64);
    if x < f64::MIN_POSITIVE {
        x *= pow2(54);
        e = -54;
    }
    let bits = x.to_bits();
    e += ((bits >> 52) & 0x7ff) as i64 - 1023;
    let mut m = f64::from_bits((bits & 0x000f_ffff_ffff_ffff) | (1023u64 << 52));
    if m > SQRT2 {
        m *= 0.5;
        e += 1;
    }
    // ln m = 2 atanh(s), s = (m - 1)/(m + 1), |s| <= 0.1716.
    let s = (m - 1.0) / (m + 1.0);
    let s2 = s * s;
    let mut p = 0.0;
    for k in (0..12).rev() {
        p = p * s2 + 1.0 / (2 * k + 1) as f64;
    }
    let e = e as f64;
    e * LN2_HI + (2.0 * s * p + e * LN2_LO)
}

/// `pi / 2` in two parts, the first of 33 bits, so that its product with a small whole number is
/// exact.
const HALF_PI_HI: f64 = f64::from_bits(0x3ff9_21fb_5440_0000);
const HALF_PI_LO: f64 = f64::from_bits(0x3dd0_b461_1a62_6331);

/// `(sin x, cos x)`, for angles of a few turns (up to 20 radians).
pub fn sin_cos(x: f64) -> (f64, f64) {
    let quarter = (x * std::f64::consts::FRAC_2_PI + 0.5).floor();
    let r = (x - quarter * HALF_PI_HI) - quarter * HALF_PI_LO;
    // |r| <= pi / 4: the first term left out of either series is below 1e-18.
    let r2 = r * r;
    let (mut s, mut c) = (1.0, 1.0);
    for k in (1..=9).rev() {
        let n = 2.0 * f64::from(k);
        s = 1.0 - s * r2 / (n * (n + 1.0));
        c = 1.0 - c * r2 / ((n - 1.0) * n);
    }
    s *= r;
    match (quarter as i64).rem_euclid(4) {
        0 => (s, c),
        1 => (c, -s),
        2 => (-s, -c),
        _ => (-c, s),
    }
}

#[cfg(test)]
mod tests {
    use super::{exp, ln, sin_cos};

    #[test]
    fn sine_and_cosine_agree_with_the_library() {
        let mut x = -20.0f64;
        while x <= 20.0 {
            let (s, c) = sin_cos(x);
            assert!((s - x.sin()).abs() <= 4e-16, "sin {x}");
            assert!((c - x.cos()).abs() <= 4e-16, "cos {x}");
            x += 0.001_7;
        }
        assert_eq!(sin_cos(0.0), (0.0, 1.0));
    }

    fn rel(a: f64, b: f64) -> f64 {
        if a == b {
            0.0
        } else {
            (a - b).abs() / a.abs().max(b.abs())
        }
    }

    #[test]
    fn the_elementary_functions_agree_with_the_library_to_a_few_ulps() {
        let mut worst: [f64; 2] = [0.0; 2];
        let mut x = 1e-300f64;
        while x < 1e300 {
            worst[0] = worst[0].max(rel(ln(x), x.ln()));
            x *= 1.37;
        }
        let mut x = -700.0f64;
        while x < 700.0 {
            worst[1] = worst[1].max(rel(exp(x), x.exp()));
            x += 0.0731;
        }
        assert!(worst[0] < 4e-16, "ln {}", worst[0]);
        assert!(worst[1] < 4e-16 * 700.0, "exp {}", worst[1]);
        // Edges.
        assert_eq!(ln(1.0), 0.0);
        assert_eq!(exp(0.0), 1.0);
        assert!(ln(-1.0).is_nan());
        assert_eq!(ln(0.0), f64::NEG_INFINITY);
        assert_eq!(exp(-1000.0), 0.0);
        assert_eq!(exp(1000.0), f64::INFINITY);
        assert!(rel(ln(5e-320), 5e-320f64.ln()) < 1e-15);
        assert!(rel(exp(-740.0), (-740.0f64).exp()) < 1e-3);
    }
}
