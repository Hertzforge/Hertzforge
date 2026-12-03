//! `tempered` against the research testbed's implementation of the same
//! mathematics at the testbed's defaults: the vectors in
//! `tests/data/mimo_twr_tempered_parity.json` were written by the testbed's
//! `gym/scripts/tempered_parity_vectors.py` (square 3 x 3, tall 6 x 3 with
//! control weights, wide 2 x 4; the identification's coherence given, under
//! full margin on some grid lines and under the trust floor on two; a seed
//! and seven plays at -6, -6, -6, 0, 0, 0 and 0 dB in closed loop on a
//! structure whose modes sit 12 percent under its identification, so the
//! error grows on some lines and some bands step back). The native law is
//! given the same inputs and must give every drive within [`DRIVE_BOUND`] of
//! the testbed's, relative to its largest sample, the same counts of lines
//! and of bands stepped back, and the mean gain within [`GAIN_BOUND`].
//!
//! The testbed's trust floor is fixed at 0.8, so the native law is given
//! that floor as the setup's ([`TESTBED_TRUST_FLOOR`]), not left to its
//! default.
//!
//! The rule's decisions are comparisons of error powers. The generating
//! script prints how close each came to its line: the closest was 1e-4
//! decades (a factor of 2.3e-4), far from where two transforms' last bits
//! could turn one.

use hertzforge_mimo_twr_law_math::followed::Span;
use hertzforge_mimo_twr_law_math::tempered::{TemperedLaw, TemperedParams};
use hertzforge_mimo_twr_law_math::{Context, Model, C64};
use serde_json::Value;

/// The largest difference in a drive, relative to its largest sample: two
/// transforms and two SVDs differ in their last bits; nothing else may.
const DRIVE_BOUND: f64 = 5e-14;

/// The largest difference in the mean gain, relative.
const GAIN_BOUND: f64 = 1e-12;

/// The coherence at which the testbed's margin is zero.
const TESTBED_TRUST_FLOOR: f64 = 0.8;

fn floats(v: &Value) -> Vec<f64> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_f64().unwrap())
        .collect()
}

fn rel(ours: &[f64], theirs: &[f64]) -> f64 {
    assert_eq!(ours.len(), theirs.len());
    let scale = theirs.iter().fold(0.0f64, |m, v| m.max(v.abs()));
    let d = ours
        .iter()
        .zip(theirs)
        .fold(0.0f64, |m, (a, b)| m.max((a - b).abs()));
    if scale > 0.0 {
        d / scale
    } else {
        d
    }
}

#[test]
fn mimo_twr_tempered_matches_the_testbed() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/mimo_twr_tempered_parity.json"
    );
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let p = &doc["params"];
    assert_eq!(p["name"], "tempered");
    let params = TemperedParams {
        gain: p["gain"].as_f64().unwrap(),
        floor: p["floor"].as_f64().unwrap(),
        margin_full: p["margin_full"].as_f64().unwrap(),
        step_back_db: p["step_back_db"].as_f64().unwrap(),
        ..TemperedParams::default()
    };
    // The vectors are at the product's defaults, growth limits included.
    assert_eq!(params, TemperedParams::default());
    assert_eq!(floats(&doc["limits"]), [6.0, 6.0, 40.0]);
    let mut worst = 0.0f64;
    let mut worst_gain = 0.0f64;
    let mut stepped_back = 0;
    let mut tempered_lines = false;
    for c in doc["cases"].as_array().unwrap() {
        let name = c["name"].as_str().unwrap();
        let (n, m) = (
            c["controls"].as_u64().unwrap() as usize,
            c["drives"].as_u64().unwrap() as usize,
        );
        let re = floats(&c["model_re"]);
        let im = floats(&c["model_im"]);
        let model = Model {
            df_hz: c["df_hz"].as_f64().unwrap(),
            lines: c["lines"].as_u64().unwrap() as usize,
            controls: n,
            drives: m,
            response: re.iter().zip(&im).map(|(a, b)| C64::new(*a, *b)).collect(),
            trusted: c["trusted"]
                .as_array()
                .unwrap()
                .iter()
                .map(|t| t.as_bool().unwrap())
                .collect(),
        };
        let band = floats(&c["band_hz"]);
        let ctx = Context {
            fs_hz: c["fs_hz"].as_f64().unwrap(),
            band_hz: (band[0], band[1]),
            weights: floats(&c["weights"]),
        };
        let coherence = floats(&c["coherence"]);
        let r = floats(&c["reference"]);
        let mut law = TemperedLaw::new(&model, &ctx, Some(&coherence), params)
            .unwrap()
            .with_trust_floor(TESTBED_TRUST_FLOOR)
            .unwrap();
        assert_eq!(law.trust_floor(), TESTBED_TRUST_FLOOR);
        let seed = law.seed(&r, Span::WHOLE).unwrap();
        let mut drive = floats(&c["seed_drive"]);
        let d = rel(&seed.drive, &drive);
        println!("{name} seed: {d:e}");
        worst = worst.max(d);
        for (i, play) in c["plays"].as_array().unwrap().iter().enumerate() {
            let y = floats(&play["response"]);
            let rung = play["rung_db"].as_f64().unwrap();
            let out = law.iterate(&r, &y, &drive, rung, Span::WHOLE).unwrap();
            let want = floats(&play["out_drive"]);
            let d = rel(&out.step.drive, &want);
            let counts = (
                out.rule.step_back_bands,
                out.step.corrected_lines,
                out.step.clamped_lines,
            );
            let theirs = (
                play["step_back_bands"].as_u64().unwrap() as usize,
                play["corrected_lines"].as_u64().unwrap() as usize,
                play["clamped_lines"].as_u64().unwrap() as usize,
            );
            let g = play["mean_gain"].as_f64().unwrap();
            let dg = (out.rule.mean_gain - g).abs() / g;
            let peak = out
                .step
                .peak_scale
                .iter()
                .copied()
                .fold(f64::INFINITY, f64::min);
            let dp = (peak - play["peak_scale_min"].as_f64().unwrap()).abs();
            println!(
                "{name} play {} at {rung} dB: drive {d:e}; bands stepped back, corrected and \
                 clamped lines {counts:?}; mean gain {:.6} ({dg:e}); peak scale {peak:.6} ({dp:e})",
                i + 1,
                out.rule.mean_gain
            );
            assert_eq!(counts, theirs, "{name} play {}", i + 1);
            assert!(dp <= 1e-9, "{name} play {}: peak scale {dp:e}", i + 1);
            stepped_back += counts.0;
            tempered_lines |= g < 0.25 * (1.0 - 1e-9);
            worst = worst.max(d);
            worst_gain = worst_gain.max(dg);
            drive = want;
        }
    }
    println!(
        "worst relative difference: drives {worst:e} (bound {DRIVE_BOUND:e}), mean gain \
         {worst_gain:e} (bound {GAIN_BOUND:e}); {stepped_back} band step-backs in all"
    );
    assert!(stepped_back > 0, "the vectors step back");
    assert!(tempered_lines, "the vectors temper the gain");
    assert!(worst <= DRIVE_BOUND, "{worst:e}");
    assert!(worst_gain <= GAIN_BOUND, "{worst_gain:e}");
}
