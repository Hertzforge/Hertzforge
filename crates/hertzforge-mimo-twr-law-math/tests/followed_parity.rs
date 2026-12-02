//! `followed` against the research testbed's implementation of the same
//! mathematics at the testbed's defaults: the vectors in
//! `tests/data/mimo_twr_followed_parity.json` were written by the testbed's `gym/scripts/updating_parity_vectors.py`
//! (square 3 x 3, tall 6 x 3 with a reference of one direction over part of
//! the band, wide 2 x 4; a seed and four plays at -6, -6, 0 and 0 dB in
//! closed loop on a structure softer than its identification). The native
//! law is given the same inputs and must give every drive and the model it
//! holds after the last play within [`DRIVE_BOUND`] and [`MODEL_BOUND`] of
//! the testbed's, relative to the largest value of each, and the same counts
//! of lines.
//!
//! The testbed's trust floor is fixed at 0.8, so the native law is given
//! that floor as the setup's ([`TESTBED_TRUST_FLOOR`]), not left to its
//! default.

use hertzforge_mimo_twr_law_math::followed::{FollowedLaw, FollowedParams, Span};
use hertzforge_mimo_twr_law_math::{Context, Model, C64};
use serde_json::Value;

/// The largest difference in a drive, relative to its largest sample. Two
/// transforms, two SVDs and two eliminations differ in their last bits;
/// nothing else may differ (measured: 1.8e-14 on the square case's seed,
/// which is `matrix`'s own first drive, and at most 4.8e-15 on every play).
const DRIVE_BOUND: f64 = 5e-14;

/// The largest difference in the model held after the last play, relative
/// to its largest element. Looser than the drive's: the two-play estimate
/// divides by the drive change's weakest direction, which carries the last
/// bits of two spectra's difference into the model where the drive is weak
/// (measured: 1.6e-12, on a two-play line of the wide setup).
const MODEL_BOUND: f64 = 1e-11;

/// The coherence under which the testbed's one-play estimate leaves out a
/// control's row.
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
fn mimo_twr_followed_matches_the_testbed() {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/tests/data/mimo_twr_followed_parity.json"
    );
    let doc: Value = serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    let p = &doc["params"];
    let params = FollowedParams {
        gain: p["gain"].as_f64().unwrap(),
        floor: p["floor"].as_f64().unwrap(),
        update_ratio: p["update_ratio"].as_f64().unwrap(),
        condition_limit: p["condition_limit"].as_f64().unwrap(),
        noise_multiple: p["noise_multiple"].as_f64().unwrap(),
        noise_db: doc["noise_db"].as_f64().unwrap(),
        ..FollowedParams::default()
    };
    // The vectors are at the product's defaults.
    assert_eq!(params, FollowedParams::default());
    let mut worst = 0.0f64;
    let mut worst_model = 0.0f64;
    let mut two_play = 0;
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
        let r = floats(&c["reference"]);
        let mut law = FollowedLaw::new(&model, &ctx, params)
            .unwrap()
            .with_trust_floor(TESTBED_TRUST_FLOOR)
            .unwrap();
        assert_eq!(law.trust_floor(), TESTBED_TRUST_FLOOR);
        let seed = law.seed(&r, Span::WHOLE).unwrap();
        let mut drive = floats(&c["seed_drive"]);
        let d = rel(&seed.drive, &drive);
        println!("{name} seed: {d:e}");
        worst = worst.max(d);
        let sigma = c["noise_sigma"].as_f64().unwrap();
        let ds = (law.noise_sigma() - sigma).abs() / sigma;
        assert!(ds < 1e-14, "{name}: noise sigma {ds:e}");
        for (i, play) in c["plays"].as_array().unwrap().iter().enumerate() {
            let y = floats(&play["response"]);
            let rung = play["rung_db"].as_f64().unwrap();
            let out = law.iterate(&r, &y, &drive, rung, Span::WHOLE).unwrap();
            let want = floats(&play["out_drive"]);
            let d = rel(&out.step.drive, &want);
            let counts = (
                out.update.one_play_lines,
                out.update.two_play_lines,
                out.step.corrected_lines,
                out.step.clamped_lines,
            );
            let theirs = (
                play["one_play_lines"].as_u64().unwrap() as usize,
                play["two_play_lines"].as_u64().unwrap() as usize,
                play["corrected_lines"].as_u64().unwrap() as usize,
                play["clamped_lines"].as_u64().unwrap() as usize,
            );
            println!(
                "{name} play {} at {rung} dB: drive {d:e}; one-play, two-play, corrected and \
                 clamped lines {counts:?}",
                i + 1
            );
            assert_eq!(counts, theirs, "{name} play {}", i + 1);
            two_play += counts.1;
            worst = worst.max(d);
            drive = want;
        }
        // The model it moves is the band's grid lines; outside them neither
        // form changes it.
        let (g0, band) = law.band_model();
        let h: Vec<f64> = band.iter().flat_map(|v| [v.re, v.im]).collect();
        let fr = floats(&c["final_model_re"]);
        let fi = floats(&c["final_model_im"]);
        let size = n * m;
        let theirs: Vec<f64> = fr[g0 * size..g0 * size + band.len()]
            .iter()
            .zip(&fi[g0 * size..g0 * size + band.len()])
            .flat_map(|(a, b)| [*a, *b])
            .collect();
        let d = rel(&h, &theirs);
        let at = h
            .iter()
            .zip(&theirs)
            .enumerate()
            .max_by(|a, b| (a.1 .0 - a.1 .1).abs().total_cmp(&(b.1 .0 - b.1 .1).abs()))
            .map(|(i, _)| g0 + i / 2 / (n * m))
            .unwrap();
        println!("{name} model after the last play: {d:e}, largest on grid line {at}");
        worst_model = worst_model.max(d);
    }
    println!(
        "worst relative difference: drives {worst:e} (bound {DRIVE_BOUND:e}), model \
         {worst_model:e} (bound {MODEL_BOUND:e})"
    );
    assert!(two_play > 0, "the vectors use the two-play estimate");
    assert!(worst <= DRIVE_BOUND, "{worst:e}");
    assert!(worst_model <= MODEL_BOUND, "{worst_model:e}");
}
