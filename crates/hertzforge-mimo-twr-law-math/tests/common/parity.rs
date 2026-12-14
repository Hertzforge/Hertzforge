//! The parity vectors: seeded inputs and every law's outputs on them, sizes
//! 2 by 2, 6 by 3 and 3 by 6, and one 2 by 2 run through the segment split.
//! The example `mimo_twr_parity_vectors` writes them to
//! `tests/data/mimo_twr_parity.json`; the test `mimo_twr_parity_vectors_hold`
//! recomputes them and compares. The law files and the research testbed are
//! checked against the same file.

use super::{reference, Rng, Structure};
use hertzforge_mimo_twr_law_math::gradient::{GradientLaw, GradientParams};
use hertzforge_mimo_twr_law_math::inverse::Regularization;
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::paired::{PairedLaw, PairedParams};
use hertzforge_mimo_twr_law_math::predict::predict;
use hertzforge_mimo_twr_law_math::segment::{iterate_segmented, seed_segmented, SegmentPlan};
use hertzforge_mimo_twr_law_math::{Context, Model, RecordLaw, Refusal, Step};
use serde_json::{json, Value};

/// One parity case's inputs.
pub struct Case {
    pub name: &'static str,
    pub seed: u64,
    pub fs_hz: f64,
    pub ctx: Context,
    pub model: Model,
    pub reference: Vec<f64>,
    pub response: Vec<f64>,
    pub drive: Vec<f64>,
    pub record_len: usize,
    pub segment_len: Option<usize>,
    pub pairing: Vec<usize>,
}

fn build(
    name: &'static str,
    seed: u64,
    n: usize,
    m: usize,
    nr: usize,
    segment_len: Option<usize>,
) -> Case {
    let fs_hz = 1024.0;
    let s = Structure::seeded(seed, n, m, 3, 40.0, 300.0, 0.002);
    let mut model = s.model(fs_hz / 64.0, 33);
    let mut rng = Rng::new(seed ^ 0x5eed);
    // A few untrusted lines per control, to carry the mask.
    for t in model.trusted.iter_mut() {
        if rng.uniform() < 0.1 {
            *t = false;
        }
    }
    let weights: Vec<f64> = (0..n).map(|c| 1.0 + 0.25 * c as f64).collect();
    let ctx = Context {
        fs_hz,
        band_hz: (20.0, 400.0),
        weights,
    };
    let reference = reference(seed + 1, n, nr, fs_hz, (20.0, 400.0), 16, 16);
    let law = MatrixLaw::new(&model, &ctx, MatrixParams::default()).unwrap();
    let drive: Vec<f64> = law
        .seed(&reference)
        .unwrap()
        .drive
        .iter()
        .map(|v| 0.9 * v)
        .collect();
    let response: Vec<f64> = s
        .respond(fs_hz, &drive, nr)
        .into_iter()
        .map(|v| v + 0.01 * rng.normal())
        .collect();
    let pairing = if n >= m {
        (0..m).map(|j| j * n / m).collect()
    } else {
        Vec::new()
    };
    Case {
        name,
        seed,
        fs_hz,
        ctx,
        model,
        reference,
        response,
        drive,
        record_len: nr,
        segment_len,
        pairing,
    }
}

/// The four cases.
pub fn cases() -> Vec<Case> {
    vec![
        build("square_2x2", 11, 2, 2, 128, None),
        build("tall_6x3", 12, 6, 3, 128, None),
        build("wide_3x6", 13, 3, 6, 128, None),
        build("segmented_2x2", 14, 2, 2, 512, Some(128)),
    ]
}

fn num(v: f64) -> Value {
    if v.is_finite() {
        json!(v)
    } else {
        Value::Null
    }
}

fn nums(v: &[f64]) -> Value {
    Value::Array(v.iter().map(|x| num(*x)).collect())
}

fn step_json(s: &Step) -> Value {
    json!({
        "drive": nums(&s.drive),
        "corrected_lines": s.corrected_lines,
        "clamped_lines": s.clamped_lines,
        "peak_scale": nums(&s.peak_scale),
    })
}

fn law_json(case: &Case, law: Result<Box<dyn RecordLaw>, Refusal>) -> Value {
    let law = match law {
        Ok(l) => l,
        Err(r) => return json!({ "refused": r.name() }),
    };
    let (seed, step) = match case.segment_len {
        Some(l) => {
            let plan = SegmentPlan::new(case.record_len, l).unwrap();
            (
                seed_segmented(law.as_ref(), &case.ctx, &plan, &case.reference).unwrap(),
                iterate_segmented(
                    law.as_ref(),
                    &case.ctx,
                    &plan,
                    &case.reference,
                    &case.response,
                    &case.drive,
                )
                .unwrap(),
            )
        }
        None => (
            law.seed(&case.reference).unwrap(),
            law.iterate(&case.reference, &case.response, &case.drive)
                .unwrap(),
        ),
    };
    json!({ "seed": step_json(&seed), "iterate": step_json(&step) })
}

/// Every output on a case.
pub fn outputs(case: &Case) -> Value {
    let matrix = MatrixLaw::new(&case.model, &case.ctx, MatrixParams::default())
        .map(|l| Box::new(l) as Box<dyn RecordLaw>);
    // `matrix` with its Tikhonov floor relative to each line's own largest
    // singular value.
    let matrix_line = MatrixLaw::new(
        &case.model,
        &case.ctx,
        MatrixParams {
            regularization: Regularization::TikhonovLine { floor: 0.05 },
            ..MatrixParams::default()
        },
    )
    .map(|l| Box::new(l) as Box<dyn RecordLaw>);
    let gradient = GradientLaw::new(&case.model, &case.ctx, GradientParams::default())
        .map(|l| Box::new(l) as Box<dyn RecordLaw>);
    let paired = PairedLaw::new(
        &case.model,
        &case.ctx,
        PairedParams::with_pairing(case.pairing.clone()),
    )
    .map(|l| Box::new(l) as Box<dyn RecordLaw>);
    let p = predict(
        &case.model,
        &case.ctx,
        MatrixParams::default(),
        &case.reference,
    )
    .unwrap();
    json!({
        "matrix": law_json(case, matrix),
        "matrix_line": law_json(case, matrix_line),
        "gradient": law_json(case, gradient),
        "paired": law_json(case, paired),
        "prediction": {
            "first_drive": nums(&p.first_drive),
            "reachable": nums(&p.reachable),
            "unreachable_pct": nums(&p.unreachable_pct),
            "not_judged_pct": nums(&p.not_judged_pct),
            "unreachable_total_pct": nums(&p.unreachable_total_pct),
            "drive_peak": nums(&p.drive_peak),
            "drive_rms": nums(&p.drive_rms),
            "condition": nums(&p.condition),
        },
    })
}

/// A case's inputs and outputs as written to the file.
pub fn case_json(case: &Case) -> Value {
    let m = &case.model;
    json!({
        "name": case.name,
        "seed": case.seed,
        "controls": m.controls,
        "drives": m.drives,
        "fs_hz": case.fs_hz,
        "record_len": case.record_len,
        "segment_len": case.segment_len,
        "band_hz": [case.ctx.band_hz.0, case.ctx.band_hz.1],
        "weights": nums(&case.ctx.weights),
        "pairing": case.pairing,
        "params": {
            "matrix": {"gain": 0.5, "regularization": "tikhonov", "floor": 0.05,
                       "start_scale_db": 0.0, "max_db_per_play": 6.0,
                       "max_peak_db_per_play": 6.0, "floor_db": 40.0},
            "matrix_line": {"gain": 0.5, "regularization": "tikhonov", "floor": 0.05,
                            "floor_relative_to": "line", "start_scale_db": 0.0,
                            "max_db_per_play": 6.0, "max_peak_db_per_play": 6.0,
                            "floor_db": 40.0},
            "gradient": {"gain": 0.5, "start_scale_db": 0.0, "max_db_per_play": 6.0,
                         "max_peak_db_per_play": 6.0, "floor_db": 40.0},
            "paired": {"gain": 0.5, "floor": 0.05, "start_scale_db": 0.0,
                       "max_db_per_play": 6.0, "max_peak_db_per_play": 6.0,
                       "floor_db": 40.0},
        },
        "model": {
            "df_hz": m.df_hz,
            "lines": m.lines,
            "response": m.response.iter().map(|c| json!([c.re, c.im])).collect::<Vec<_>>(),
            "trusted": m.trusted,
        },
        "reference": nums(&case.reference),
        "response": nums(&case.response),
        "drive": nums(&case.drive),
        "outputs": outputs(case),
    })
}

/// The whole file.
pub fn file_json() -> Value {
    json!({
        "about": "MIMO TWR law math parity vectors. Records are flat, channel after channel; \
                  matrices row-major, controls by drives; spectra under the negative-exponent \
                  transform; everything at full level. Written by the example \
                  mimo_twr_parity_vectors.",
        "cases": cases().iter().map(case_json).collect::<Vec<_>>(),
    })
}

/// Compare two JSON trees: numbers inside an array within `rel` of that
/// array's largest magnitude, everything else equal. Returns the first
/// difference found.
pub fn compare(stored: &Value, fresh: &Value, rel: f64, path: &str) -> Result<(), String> {
    match (stored, fresh) {
        (Value::Object(a), Value::Object(b)) => {
            if a.len() != b.len() {
                return Err(format!("{path}: keys differ"));
            }
            for (k, v) in a {
                let w = b.get(k).ok_or_else(|| format!("{path}.{k}: missing"))?;
                compare(v, w, rel, &format!("{path}.{k}"))?;
            }
            Ok(())
        }
        (Value::Array(a), Value::Array(b)) => {
            if a.len() != b.len() {
                return Err(format!("{path}: lengths {} and {}", a.len(), b.len()));
            }
            let scale = a
                .iter()
                .filter_map(|v| v.as_f64())
                .fold(0.0f64, |m, v| m.max(v.abs()))
                .max(1e-300);
            for (i, (v, w)) in a.iter().zip(b).enumerate() {
                match (v.as_f64(), w.as_f64()) {
                    (Some(x), Some(y)) if !v.is_u64() || !w.is_u64() => {
                        if (x - y).abs() > rel * scale {
                            return Err(format!("{path}[{i}]: {x} against {y}"));
                        }
                    }
                    _ => compare(v, w, rel, &format!("{path}[{i}]"))?,
                }
            }
            Ok(())
        }
        (Value::Number(x), Value::Number(y)) => {
            let (x, y) = (x.as_f64().unwrap(), y.as_f64().unwrap());
            if (x - y).abs() > rel * x.abs().max(1.0) {
                Err(format!("{path}: {x} against {y}"))
            } else {
                Ok(())
            }
        }
        (a, b) if a == b => Ok(()),
        _ => Err(format!("{path}: {stored} against {fresh}")),
    }
}
