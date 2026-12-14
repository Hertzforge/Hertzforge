//! Both forms of each built-in law against the law math's parity vectors
//! (`crates/hertzforge-mimo-twr-law-math/tests/data/mimo_twr_parity.json`):
//! each case's setup and records, run natively and as a law file through the
//! whole-record call (the segmented case split as the vectors split it),
//! give the stored seed and iterate drives and counts. `paired` is refused
//! the wide case by both forms, as the vectors record.

mod common;

use common::*;
use hertzforge_law_host::Param;
use hertzforge_mimo_twr::{
    LimitBound, MimoTwrLawFactory, Model, PlayInputs, PlayKind, Segmenting, Setup, Tolerance,
};
use hertzforge_mimo_twr_laws::choice::builtin_factory;
use hertzforge_mimo_twr_laws::wasm::WasmTwrMimoLawFactory;
use hertzforge_mimo_twr_laws::{call_whole, WholeAnswer};
use hertzforge_sdm::{MatrixStack, C64};
use serde_json::Value;
use std::time::Duration;

/// As the law math's own test: rounding only, relative to each array's
/// largest magnitude (the shared SVD's last bits can differ by platform).
const ROUNDING: f64 = 1e-9;

fn vectors() -> Value {
    let path = concat!(
        env!("CARGO_MANIFEST_DIR"),
        "/../hertzforge-mimo-twr-law-math/tests/data/mimo_twr_parity.json"
    );
    serde_json::from_str(&std::fs::read_to_string(path).expect("the parity vectors")).unwrap()
}

fn nums(v: &Value) -> Vec<f64> {
    v.as_array()
        .unwrap()
        .iter()
        .map(|x| x.as_f64().unwrap_or(f64::NAN))
        .collect()
}

fn case_setup(c: &Value) -> Setup {
    let n = c["controls"].as_u64().unwrap() as usize;
    let m = c["drives"].as_u64().unwrap() as usize;
    let nr = c["record_len"].as_u64().unwrap() as usize;
    let model = &c["model"];
    let lines = model["lines"].as_u64().unwrap() as usize;
    let response: Vec<C64> = model["response"]
        .as_array()
        .unwrap()
        .iter()
        .map(|z| C64::new(z[0].as_f64().unwrap(), z[1].as_f64().unwrap()))
        .collect();
    let trusted: Vec<bool> = model["trusted"]
        .as_array()
        .unwrap()
        .iter()
        .map(|t| t.as_bool().unwrap())
        .collect();
    let band = nums(&c["band_hz"]);
    Setup {
        controls: n,
        drives: m,
        limits: 0,
        fs_hz: c["fs_hz"].as_f64().unwrap(),
        record_len: nr,
        section_start: 0,
        section_len: nr,
        shape: shape(n, m),
        band_lo_hz: band[0],
        band_hi_hz: band[1],
        drive_ceiling_v: vec![10.0; m],
        model: Model {
            grid_df_hz: model["df_hz"].as_f64().unwrap(),
            response: MatrixStack::from_vec(lines, n, m, response).unwrap(),
            limit_response: MatrixStack::zeros(lines, 0, m),
            coherence: vec![1.0; n * lines],
            limit_coherence: Vec::new(),
            trusted,
            coherence_floor: Some(0.8),
            condition: vec![1.0; lines],
        },
        identification_level_db: Some(-20.0),
        weights: nums(&c["weights"]),
        limit_bounds: Vec::<LimitBound>::new(),
        tolerance: Tolerance {
            gate_pct: vec![10.0; n],
            envelope_alarm_frac: 0.2,
            envelope_abort_frac: 0.4,
        },
        ladder_db: vec![0.0],
        segmenting: c["segment_len"].as_u64().map(|l| Segmenting {
            segment_len: l as usize,
            overlap: l as usize / 2,
            count: 2 * nr / l as usize - 1,
        }),
    }
}

/// The relative difference of `got` from `want`, over `want`'s largest
/// magnitude.
fn rel(got: &[f64], want: &[f64]) -> f64 {
    let scale = want.iter().fold(0.0f64, |a, v| a.max(v.abs())).max(1e-300);
    diff(got, want) / scale
}

fn counts(a: &WholeAnswer, key: &str) -> f64 {
    a.segments
        .iter()
        .map(|o| o.values.iter().find(|v| v.key == key).unwrap().value)
        .sum()
}

/// Seed and iterate of `f` on case `c`, against the stored outputs `want`:
/// the worst relative drive difference.
fn against(f: &dyn MimoTwrLawFactory, c: &Value, want: &Value, what: &str) -> f64 {
    let s = case_setup(c);
    let (r, y, d) = (
        nums(&c["reference"]),
        nums(&c["response"]),
        nums(&c["drive"]),
    );
    let mut law = f.build(&s).unwrap();
    let keys = f.manifest().values;
    let seed = PlayInputs {
        play_index: 0,
        rung_db: 0.0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        segment_index: 0,
        reference: &r,
        response: &[],
        limits: &[],
        drive_in_force: &[],
        limited: false,
        verdict: None,
    };
    let v = verdict(s.controls);
    let play = PlayInputs {
        play_index: 1,
        plays_at_rung: 1,
        kind: PlayKind::Play,
        response: &y,
        drive_in_force: &d,
        verdict: Some(&v),
        ..seed
    };
    let mut worst = 0.0f64;
    for (inputs, key) in [(&seed, "seed"), (&play, "iterate")] {
        let a = call_whole(law.as_mut(), &s, &keys, inputs).unwrap();
        let w = &want[key];
        let e = rel(&a.drive, &nums(&w["drive"]));
        assert!(e <= ROUNDING, "{what} {key}: {e:e}");
        assert_eq!(
            counts(&a, "corrected_lines"),
            w["corrected_lines"].as_f64().unwrap(),
            "{what} {key}"
        );
        assert_eq!(
            counts(&a, "clamped_lines"),
            w["clamped_lines"].as_f64().unwrap(),
            "{what} {key}"
        );
        worst = worst.max(e);
    }
    worst
}

#[test]
fn mimo_twr_both_forms_of_each_law_give_the_law_maths_parity_vectors() {
    let v = vectors();
    let cases = v["cases"].as_array().unwrap();
    assert_eq!(cases.len(), 4);
    let mut worst = 0.0f64;
    let mut checked = 0;
    for c in cases {
        let name = c["name"].as_str().unwrap();
        for key in ["matrix", "matrix_line", "gradient", "paired"] {
            let want = &c["outputs"][key];
            // The vectors pair drive j with control j x controls / drives:
            // `spread`, the default.
            // The vectors are the law math's at its own defaults; `matrix`'s
            // declared defaults (gain 0.25, Tikhonov 0.01, growth limits of
            // 120 and 120 dB) differ, so its gain, floor and growth limits
            // are stated. `matrix_line` is `matrix` with the floor relative
            // to each line's own largest singular value.
            let math = [
                number("gain", 0.5),
                number("floor", 0.05),
                number("max_db_per_play", 6.0),
                number("max_peak_db_per_play", 6.0),
            ];
            let (id, params): (&str, Vec<Param>) = match key {
                "matrix" => ("matrix", math.to_vec()),
                "matrix_line" => (
                    "matrix",
                    [math.to_vec(), vec![choice("floor_relative_to", "line")]].concat(),
                ),
                _ => (key, Vec::new()),
            };
            let native = builtin_factory(id, &params).unwrap();
            let file = WasmTwrMimoLawFactory::new(load(id), params, Duration::from_secs(30));
            if let Some(refused) = want["refused"].as_str() {
                assert_eq!((id, refused), ("paired", "wide_setup"));
                let s = case_setup(c);
                assert!(native.build(&s).is_err() && file.build(&s).is_err());
                continue;
            }
            let a = against(&native, c, want, &format!("{name} {key} native"));
            let b = against(&file, c, want, &format!("{name} {key} law file"));
            println!("{name} {key}: native {a:e}, law file {b:e} of the largest sample");
            worst = worst.max(a).max(b);
            checked += 1;
        }
    }
    println!("{checked} law and case pairs, both forms: worst {worst:e} of the largest sample");
    assert_eq!(checked, 15);
}
