//! Every refusal by name.

mod common;

use common::*;
use hertzforge_mimo_twr_law_math::clamp::GrowthLimits;
use hertzforge_mimo_twr_law_math::gradient::{GradientLaw, GradientParams};
use hertzforge_mimo_twr_law_math::inverse::Regularization;
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::paired::{PairedLaw, PairedParams};
use hertzforge_mimo_twr_law_math::predict::predict;
use hertzforge_mimo_twr_law_math::segment::{iterate_segmented, SegmentPlan};
use hertzforge_mimo_twr_law_math::spectrum::{irfft, rfft};
use hertzforge_mimo_twr_law_math::{Context, Model, RecordLaw, Refusal, C64};

const FS: f64 = 1024.0;

fn model(n: usize, m: usize) -> Model {
    Structure::seeded(1, n, m, 2, 60.0, 250.0, 0.001).model(FS / 64.0, 33)
}

fn ctx(n: usize) -> Context {
    Context {
        fs_hz: FS,
        band_hz: (20.0, 400.0),
        weights: vec![1.0; n],
    }
}

fn name<T>(r: Result<T, Refusal>) -> &'static str {
    match r {
        Ok(_) => "accepted",
        Err(e) => {
            assert!(!e.to_string().is_empty());
            e.name()
        }
    }
}

fn matrix(m: &Model, c: &Context, p: MatrixParams) -> &'static str {
    name(MatrixLaw::new(m, c, p))
}

#[test]
fn mimo_twr_refuses_parameters_by_name() {
    let (m, c) = (model(2, 2), ctx(2));
    let d = MatrixParams::default();
    assert_eq!(matrix(&m, &c, d), "accepted");
    for p in [
        MatrixParams { gain: 1.5, ..d },
        MatrixParams { gain: 0.0, ..d },
        MatrixParams {
            gain: f64::NAN,
            ..d
        },
        MatrixParams {
            start_scale_db: 3.0,
            ..d
        },
        MatrixParams {
            regularization: Regularization::Tikhonov { floor: 0.5 },
            ..d
        },
        MatrixParams {
            regularization: Regularization::Truncate {
                condition_limit: 5.0,
            },
            ..d
        },
        MatrixParams {
            limits: GrowthLimits {
                max_db_per_play: 121.0,
                ..GrowthLimits::default()
            },
            ..d
        },
        MatrixParams {
            limits: GrowthLimits {
                max_peak_db_per_play: 121.0,
                ..GrowthLimits::default()
            },
            ..d
        },
        MatrixParams {
            limits: GrowthLimits {
                max_peak_db_per_play: 0.5,
                ..GrowthLimits::default()
            },
            ..d
        },
    ] {
        assert_eq!(matrix(&m, &c, p), "parameter", "{p:?}");
    }
    let g = GradientParams {
        gain: 2.0,
        ..GradientParams::default()
    };
    assert_eq!(name(GradientLaw::new(&m, &c, g)), "parameter");
    let mut p = PairedParams::with_pairing(vec![0, 1]);
    p.floor = 0.001;
    assert_eq!(name(PairedLaw::new(&m, &c, p)), "parameter");
    match MatrixLaw::new(&m, &c, MatrixParams { gain: 1.5, ..d }) {
        Err(Refusal::Parameter { name, .. }) => assert_eq!(name, "gain"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn mimo_twr_refuses_weights_by_name() {
    let m = model(2, 2);
    for w in [
        vec![1.0],
        vec![1.0, -1.0],
        vec![1.0, f64::NAN],
        vec![0.0, 0.0],
    ] {
        let c = Context {
            weights: w.clone(),
            ..ctx(2)
        };
        assert_eq!(matrix(&m, &c, MatrixParams::default()), "weights", "{w:?}");
    }
}

#[test]
fn mimo_twr_refuses_records_by_name() {
    let (m, c) = (model(2, 2), ctx(2));
    let law = MatrixLaw::new(&m, &c, MatrixParams::default()).unwrap();
    let r = vec![0.0; 2 * 256];
    assert_eq!(name(law.seed(&r)), "accepted");
    assert_eq!(name(law.seed(&vec![0.0; 2 * 255])), "record_length");
    assert_eq!(name(law.seed(&vec![0.0; 2 * 256 + 1])), "record_length");
    assert_eq!(name(law.seed(&[0.0; 4])), "record_length");
    let d = vec![0.0; 2 * 256];
    assert_eq!(name(law.iterate(&r, &r, &d)), "accepted");
    assert_eq!(
        name(law.iterate(&r, &vec![0.0; 2 * 128], &d)),
        "record_length"
    );
    assert_eq!(
        name(law.iterate(&r, &r, &vec![0.0; 2 * 128])),
        "record_length"
    );
    assert_eq!(name(rfft(&[0.0; 3])), "record_length");
    assert_eq!(name(irfft(&[ZERO; 3], 8)), "record_length");
}

#[test]
fn mimo_twr_refuses_non_finite_values_by_name() {
    let (m, c) = (model(2, 2), ctx(2));
    let law = MatrixLaw::new(&m, &c, MatrixParams::default()).unwrap();
    let r = vec![0.0; 2 * 256];
    let mut bad = r.clone();
    bad[17] = f64::NAN;
    assert_eq!(name(law.seed(&bad)), "non_finite");
    assert_eq!(name(law.iterate(&r, &bad, &r)), "non_finite");
    let mut d = r.clone();
    d[3] = f64::INFINITY;
    assert_eq!(name(law.iterate(&r, &r, &d)), "non_finite");
    let mut mm = m.clone();
    mm.response[5] = C64::new(f64::NAN, 0.0);
    assert_eq!(matrix(&mm, &c, MatrixParams::default()), "non_finite");
}

#[test]
fn mimo_twr_refuses_models_by_name() {
    let c = ctx(2);
    let d = MatrixParams::default();
    let base = model(2, 2);
    let mut m = base.clone();
    m.df_hz = 0.0;
    assert_eq!(matrix(&m, &c, d), "model");
    let mut m = base.clone();
    m.lines = 1;
    assert_eq!(matrix(&m, &c, d), "model");
    let mut m = base.clone();
    m.response.pop();
    assert_eq!(matrix(&m, &c, d), "model");
    let mut m = base.clone();
    m.trusted.pop();
    assert_eq!(matrix(&m, &c, d), "model");
    // A grid that ends under the band.
    let short = Structure::seeded(1, 2, 2, 2, 60.0, 250.0, 0.001).model(FS / 64.0, 10);
    assert_eq!(matrix(&short, &c, d), "model");
    // No response inside the band.
    let mut m = base.clone();
    m.response.iter_mut().for_each(|v| *v = ZERO);
    assert_eq!(matrix(&m, &c, d), "model");
    // Weights for a different control count.
    assert_eq!(matrix(&base, &ctx(3), d), "weights");
    // A paired drive with no response at its control.
    let mut m = base.clone();
    for k in 0..m.lines {
        m.response[k * 4] = ZERO;
    }
    assert_eq!(
        name(PairedLaw::new(
            &m,
            &c,
            PairedParams::with_pairing(vec![0, 1])
        )),
        "model"
    );
}

#[test]
fn mimo_twr_refuses_bands_and_rates_by_name() {
    let m = model(2, 2);
    let d = MatrixParams::default();
    for band in [
        (400.0, 20.0),
        (-1.0, 100.0),
        (20.0, 600.0),
        (f64::NAN, 100.0),
    ] {
        let c = Context {
            band_hz: band,
            ..ctx(2)
        };
        assert_eq!(matrix(&m, &c, d), "band", "{band:?}");
    }
    for fs in [0.0, -1.0, f64::NAN] {
        let c = Context {
            fs_hz: fs,
            ..ctx(2)
        };
        assert_eq!(matrix(&m, &c, d), "rate", "{fs}");
    }
}

#[test]
fn mimo_twr_paired_refuses_a_wide_setup_and_bad_pairings_by_name() {
    let wide = model(3, 6);
    assert_eq!(
        name(PairedLaw::new(
            &wide,
            &ctx(3),
            PairedParams::with_pairing(vec![0, 1, 2, 0, 1, 2])
        )),
        "wide_setup"
    );
    match PairedLaw::new(&wide, &ctx(3), PairedParams::with_pairing(vec![])) {
        Err(Refusal::WideSetup { law }) => assert_eq!(law, "paired"),
        other => panic!("{other:?}"),
    }
    // The other two laws accept it.
    assert_eq!(matrix(&wide, &ctx(3), MatrixParams::default()), "accepted");
    assert_eq!(
        name(GradientLaw::new(&wide, &ctx(3), GradientParams::default())),
        "accepted"
    );
    let tall = model(6, 3);
    let c = ctx(6);
    assert_eq!(
        name(PairedLaw::new(
            &tall,
            &c,
            PairedParams::with_pairing(vec![0, 2, 4])
        )),
        "accepted"
    );
    for p in [vec![0, 2], vec![0, 2, 6], vec![0, 2, 2]] {
        assert_eq!(
            name(PairedLaw::new(
                &tall,
                &c,
                PairedParams::with_pairing(p.clone())
            )),
            "pairing",
            "{p:?}"
        );
    }
}

#[test]
fn mimo_twr_refuses_segments_by_name() {
    assert_eq!(name(SegmentPlan::new(1024, 256)), "accepted");
    assert_eq!(name(SegmentPlan::new(1024, 2048)), "segment");
    assert_eq!(name(SegmentPlan::new(1024, 300)), "segment");
    assert_eq!(name(SegmentPlan::new(1000, 250)), "segment");
    assert_eq!(name(SegmentPlan::for_cap(1024, 0, 100)), "segment");
    assert_eq!(name(SegmentPlan::for_cap(1024, 100, 100)), "segment");
    let plan = SegmentPlan::new(1024, 256).unwrap();
    let x = vec![0.0; 2 * 1024];
    assert_eq!(name(plan.split(&x, 2, 7)), "segment");
    assert_eq!(name(plan.split(&x, 2, 6)), "accepted");
    assert_eq!(name(plan.split(&x[..100], 2, 0)), "record_length");
    assert_eq!(name(plan.join(&[vec![0.0; 512]], 2)), "segment");
    let mut segs = vec![vec![0.0; 512]; 7];
    segs[3].pop();
    assert_eq!(name(plan.join(&segs, 2)), "segment");
    let law = MatrixLaw::new(&model(2, 2), &ctx(2), MatrixParams::default()).unwrap();
    assert_eq!(
        name(iterate_segmented(&law, &ctx(2), &plan, &x, &x, &x[..1024])),
        "record_length"
    );
}

#[test]
fn mimo_twr_prediction_refuses_as_the_law_does() {
    let (m, c) = (model(2, 2), ctx(2));
    let r = vec![0.0; 2 * 256];
    assert_eq!(
        name(predict(&m, &c, MatrixParams::default(), &r)),
        "accepted"
    );
    assert_eq!(
        name(predict(&m, &c, MatrixParams::default(), &r[..300])),
        "record_length"
    );
    assert_eq!(
        name(predict(
            &m,
            &c,
            MatrixParams {
                gain: 9.0,
                ..MatrixParams::default()
            },
            &r
        )),
        "parameter"
    );
}
