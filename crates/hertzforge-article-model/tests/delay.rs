//! The delay fit, on responses whose delay is known.

mod common;

use common::{golden, golden_partial};
use hertzforge_article_model::delay::{fit, limit_s};
use hertzforge_article_model::C64;
use std::f64::consts::PI;

const DF: f64 = 2.0;

/// One resonance at two gauges, and its lines.
fn synthetic() -> (Vec<f64>, Vec<C64>) {
    let freqs: Vec<f64> = (10..500).map(|k| f64::from(k) * DF).collect();
    let h = |f: f64| C64::new(-f * f, 0.0) / C64::new(9e4 - f * f, 2.0 * 0.02 * 300.0 * f);
    let both = freqs.iter().flat_map(|&f| [h(f), h(f) * -0.4 + 0.1]);
    let both = both.collect();
    (freqs, both)
}

fn late(freqs: &[f64], h: &[C64], by: f64) -> Vec<C64> {
    let turn = |k: usize| C64::from_polar(1.0, -2.0 * PI * freqs[k / 2] * by);
    h.iter().enumerate().map(|(k, x)| x * turn(k)).collect()
}

#[test]
fn a_known_delay_is_found_anywhere_it_is_sought() {
    let (freqs, h) = synthetic();
    assert_eq!(limit_s(DF), 0.125);
    for by in [0.0, 1.0 / 4096.0, -3.1e-3, 0.0801, -0.12499] {
        let d = fit(&freqs, DF, &h, &late(&freqs, &h, by), 2).unwrap();
        assert!((d.fitted_s - by).abs() < 1e-8, "{by}: {d:?}");
        assert!(d.strength > 1.0 - 1e-9 && d.strength <= 1.0, "{d:?}");
    }
    // Past a quarter turn a line nothing is sought.
    let d = fit(&freqs, DF, &h, &late(&freqs, &h, 0.13), 2).unwrap();
    assert!(d.fitted_s.abs() <= limit_s(DF) && d.strength < 0.999);
}

#[test]
fn lines_with_nothing_on_them_are_left_out() {
    let (freqs, h) = synthetic();
    let mut other = late(&freqs, &h, 2e-3);
    other[..40].fill(C64::new(0.0, 0.0));
    other[40] = C64::new(f64::NAN, 0.0);
    let d = fit(&freqs, DF, &h, &other, 2).unwrap();
    assert!((d.fitted_s - 2e-3).abs() < 1e-8);
    let none = vec![C64::new(0.0, 0.0); h.len()];
    assert_eq!(fit(&freqs, DF, &h, &none, 2), None);
    assert_eq!(fit(&freqs, DF, &h, &h[1..], 2), None);
}

/// The guide's formulas worked out apart from this crate for each kind of level. They are not the
/// delays the golden models state: those are figures of the example, and its levels also differ in
/// where their resonance is.
#[test]
fn every_kind_of_level_is_fitted_by_the_guides_formulas() {
    let whole = [(1, 2.077_428_8e-4, 0.998_119_15)];
    let partial = [
        (1, 4.773_658_8e-4, 0.999_697_21),
        (2, 6.333_665_6e-4, 0.998_583_60),
        (3, 4.383_415_0e-3, 0.990_914_27),
        (4, 1.132_092_1e-3, 0.991_825_27),
    ];
    for (m, levels) in [(golden(), &whole[..]), (golden_partial(), &partial[..])] {
        assert_eq!(m.fit_delay(m.header().storage.timing_level).unwrap(), None);
        for &(k, fitted_s, strength) in levels {
            let d = m.fit_delay(k).unwrap().unwrap();
            assert!((d.fitted_s - fitted_s).abs() < 1e-8, "{k}: {d:?}");
            assert!((d.strength - strength).abs() < 1e-7, "{k}: {d:?}");
        }
    }
}
