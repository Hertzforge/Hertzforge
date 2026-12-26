//! Which gauge a change is blamed on: two gauges and one drive, with the noise of a burst.

use hertzforge_article_model::apart::check;
use hertzforge_article_model::check::{self, CheckInput, Extent, Uncertainty};
use hertzforge_article_model::header::Gates;
use hertzforge_article_model::ledger::{Pattern, SetupState, Verdict};
use num_complex::Complex64;

const AVERAGES: f64 = 100.0;
const COHERENCE: f64 = 0.9999;

/// Two resonances at `scale` of their frequencies, each gauge's response times its gain.
fn response(scale: f64, gains: [f64; 2], seed: u64) -> Vec<Complex64> {
    let mut state = seed;
    let mut noise = || {
        state = state
            .wrapping_mul(6364136223846793005)
            .wrapping_add(1442695040888963407);
        ((state >> 33) as f64 / (1u64 << 31) as f64 - 0.5) * 3.4
    };
    let size = ((1.0 - COHERENCE) / COHERENCE / AVERAGES / 2.0).sqrt();
    let mut h = Vec::new();
    for f in freqs() {
        for (gain, shapes) in gains.iter().zip([[1.0, 0.8], [0.7, -0.5]]) {
            let of = |(f0, shape): (f64, f64)| {
                let r = f / (f0 * scale);
                Complex64::from(-r * r * shape) / Complex64::new(1.0 - r * r, 0.1 * r)
            };
            let sum: Complex64 = [120.0, 700.0].into_iter().zip(shapes).map(of).sum();
            let x = Complex64::new(noise(), noise()) * size * sum.norm();
            h.push((sum + x) * gain);
        }
    }
    h
}

fn freqs() -> Vec<f64> {
    (0..990).map(|k| 20.0 + 2.0 * k as f64).collect()
}

fn read(measured: &[Complex64]) -> [check::Check; 2] {
    let (freqs, stored) = (freqs(), response(1.0, [1.0, 1.0], 1));
    let coherence = vec![COHERENCE; stored.len()];
    let sure = Uncertainty {
        coherence: &coherence,
        averages: AVERAGES,
    };
    let input = CheckInput {
        gauges: 2,
        drives: 1,
        freqs_hz: &freqs,
        stored: &stored,
        measured,
        burst: sure,
        stored_uncertainty: Some(sure),
        directions: None,
        conditions: None,
        resonances: &[],
        gates: Gates::default(),
        setup: SetupState::Same,
        sample_s: 1.0 / 4096.0,
    };
    [check::check(&input).unwrap(), check(&input).unwrap()]
}

#[test]
fn a_gauge_that_only_passed_the_gate_first_is_not_named() {
    let mut first = 0;
    for k in 0..60 {
        let [plain, c] = read(&response(1.0 - 0.0005 * k as f64, [1.0, 1.0], 7));
        assert!(!c.alarms.one_gauge, "at {k}: {:?}", c.sorting);
        assert_eq!((c.verdict, c.if_same), (plain.verdict, plain.if_same));
        if plain.alarms.one_gauge {
            first += 1;
            assert_eq!(c.verdict, Verdict::Drifted);
            assert!(!matches!(c.extent, Extent::OneGauge { .. }));
            assert!(!c.sorting.is_empty());
        }
    }
    assert!(first > 0, "no step where one gauge was over the gate alone");
}

#[test]
fn a_gauge_that_changed_by_itself_is_named() {
    for (gain, drift) in [(1.06, 1.0), (0.94, 1.0), (-1.0, 1.0), (1.2, 0.997)] {
        let [_, c] = read(&response(drift, [1.0, gain], 7));
        assert!(c.alarms.one_gauge, "{gain}: {:?}", c.gauges);
        let f = c.sorting.iter().find(|f| f.pattern == Pattern::OneGauge);
        assert_eq!(f.unwrap().gauges, [1], "{gain}");
    }
}

#[test]
fn a_gain_the_gauges_share_is_a_fault_of_the_setup() {
    let [plain, c] = read(&response(1.0, [1.052, 1.048], 7));
    assert!(plain.alarms.one_gauge, "{:?}", plain.gauges);
    assert_eq!(c.verdict, Verdict::NotJudgedSetup, "{:?}", c.sorting);
    assert!(c.alarms.common_gain && !c.alarms.one_gauge);
}
