//! The MIMO TWR template (`template/twr-mimo`, the law `paired`), its law
//! compiled natively and run through the SDK's trait: it declares what the
//! built-in `paired` declares, refuses a wide setup, and gives the law math's
//! `paired` drive over several plays. The same source is the law file
//! `laws/twr-mimo-paired`, loaded by the law host's and the laws crate's
//! tests.

#[path = "../template/twr-mimo/src/law.rs"]
mod law;

use hertzforge_law_sdk::twr_mimo::builtin::{self, BuiltinFile};
use hertzforge_law_sdk::twr_mimo::math::paired::PairedLaw;
use hertzforge_law_sdk::twr_mimo::*;
use hertzforge_law_sdk::{ParamValue, Params, TwrMimoLaw};
use law::Paired;

const FS: f64 = 1024.0;
const N: usize = 256;

fn setup(controls: usize, drives: usize) -> Setup {
    let lines = 129;
    let df = FS / 256.0;
    let mut response = Vec::with_capacity(lines * controls * drives);
    for k in 0..lines {
        let f = k as f64 * df;
        for i in 0..controls {
            for j in 0..drives {
                let near = if i == j {
                    1.0
                } else {
                    0.3 / (1 + i + j) as f64
                };
                let ph = -2.0 * std::f64::consts::PI * f * 1e-3 * (1 + i) as f64;
                response.push(C64::from_polar(near * (1.0 + 0.002 * f), ph));
            }
        }
    }
    let mut trusted = vec![true; controls * lines];
    trusted[lines + 40] = false;
    Setup {
        controls,
        drives,
        limits: 0,
        fs_hz: FS,
        record_len: N,
        section_start: 0,
        section_len: N,
        shape: Shape::of(controls, drives),
        band_hz: (20.0, 400.0),
        drive_ceiling_v: vec![10.0; drives],
        model: Model {
            df_hz: df,
            lines,
            controls,
            drives,
            response,
            trusted,
        },
        limit_response: Vec::new(),
        coherence: vec![1.0; controls * lines],
        limit_coherence: Vec::new(),
        coherence_floor: Some(0.8),
        condition: vec![1.0; lines],
        identification_level_db: Some(-20.0),
        weights: vec![1.0; controls],
        limit_bounds: Vec::new(),
        gate_pct: vec![10.0; controls],
        envelope_alarm_frac: 0.2,
        envelope_abort_frac: 0.4,
        ladder_db: vec![-6.0, 0.0],
        segmenting: None,
    }
}

fn reference(controls: usize) -> Vec<f64> {
    (0..controls * N)
        .map(|x| {
            let (c, k) = (x / N, x % N);
            let t = k as f64 / FS;
            (2.0 * std::f64::consts::PI * (60.0 + 37.0 * c as f64) * t).sin()
                + 0.4 * (2.0 * std::f64::consts::PI * 210.0 * t + c as f64).cos()
        })
        .collect()
}

fn inputs(kind: PlayKind, play: u64, r: &[f64], y: &[f64], d: &[f64]) -> Inputs {
    Inputs {
        play_index: play,
        rung_db: -6.0,
        plays_at_rung: play as u32,
        kind,
        segment_index: 0,
        reference: r.to_vec(),
        response: y.to_vec(),
        limits: Vec::new(),
        drive_in_force: d.to_vec(),
        limited: false,
        verdict: None,
    }
}

/// A structure the template does not know exactly: the model's response
/// scaled by 0.8 and turned 10 degrees, with the cross terms doubled.
fn play(s: &Setup, d: &[f64]) -> Vec<f64> {
    use hertzforge_law_sdk::twr_mimo::math::spectrum::{channels_irfft, channels_rfft};
    let (n, m) = (s.controls, s.drives);
    let lines = N / 2 + 1;
    let ds = channels_rfft(d, m, N).unwrap();
    let grid = ModelGrid::new(&s.model).unwrap();
    let mut h = vec![C64::new(0.0, 0.0); n * m];
    let mut y = vec![C64::new(0.0, 0.0); n * lines];
    for k in 0..lines {
        grid.response_at(k as f64 * FS / N as f64, &mut h);
        for i in 0..n {
            for j in 0..m {
                let t = if i == j { 1.0 } else { 2.0 };
                y[i * lines + k] +=
                    h[i * m + j] * C64::from_polar(0.8 * t, 0.17) * ds[j * lines + k];
            }
        }
    }
    channels_irfft(&y, n, N).unwrap()
}

fn with(p: &mut Params, key: &str, v: ParamValue) {
    for x in p.0.iter_mut() {
        if x.key == key {
            x.value = v.clone();
        }
    }
}

#[test]
fn mimo_twr_the_template_declares_what_the_built_in_paired_declares() {
    let mut t = Paired::describe();
    let mut b = builtin::PAIRED.manifest();
    assert_eq!(manifest_shapes(&t), vec![Shape::Square, Shape::Tall]);
    assert!(t.segmented && !t.changes_model);
    t.law.summary.clear();
    b.law.summary.clear();
    assert_eq!(t, b);
    assert_eq!(
        Paired::describe().law.summary,
        builtin::PAIRED.summary,
        "the template's summary is the built-in's"
    );
}

#[test]
fn mimo_twr_the_template_refuses_a_wide_setup() {
    let err = Paired::new(setup(2, 3), builtin::defaults(&builtin::PAIRED))
        .err()
        .unwrap();
    assert!(err.contains("more drives than controls"), "{err}");
}

/// The template's drive against the law math's `paired`, seed and three
/// plays, square and tall, for both pairings and a changed gain, floor and
/// start scale. Returns the worst difference.
#[test]
fn mimo_twr_the_template_gives_the_law_maths_paired_drive() {
    let mut worst = 0.0f64;
    for (n, m) in [(2, 2), (4, 2)] {
        for pairing in ["in_order", "spread"] {
            for tuned in [false, true] {
                let s = setup(n, m);
                let mut p = builtin::defaults(&builtin::PAIRED);
                with(&mut p, "pairing", ParamValue::Choice(pairing.into()));
                if tuned {
                    with(&mut p, "gain", ParamValue::Number(0.8));
                    with(&mut p, "floor", ParamValue::Number(0.2));
                    with(&mut p, "start_scale_db", ParamValue::Number(-6.0));
                    with(&mut p, "max_db_per_play", ParamValue::Number(2.0));
                }
                let mut t = Paired::new(s.clone(), p.clone()).unwrap();
                let mut b = BuiltinFile::new(&builtin::PAIRED, &s, &p).unwrap();
                assert!(matches!(b.law(), builtin::BuiltLaw::Paired(_)));
                let _: &PairedLaw = match b.law() {
                    builtin::BuiltLaw::Paired(l) => l,
                    _ => unreachable!(),
                };
                let r = reference(n);
                let i0 = inputs(PlayKind::Seed, 0, &r, &[], &[]);
                let (dt, db) = (t.seed(&i0).unwrap(), b.seed(&i0).unwrap());
                worst = worst.max(diff(&dt.drive, &db.drive));
                assert_eq!(dt.values, db.values);
                let mut d = db.drive;
                for k in 1..=3 {
                    let y = play(&s, &d);
                    let ik = inputs(PlayKind::Play, k, &r, &y, &d);
                    let (dt, db) = (t.iterate(&ik).unwrap(), b.iterate(&ik).unwrap());
                    worst = worst.max(diff(&dt.drive, &db.drive));
                    assert_eq!(dt.values, db.values);
                    d = db.drive;
                }
                assert!(d.iter().any(|v| v.abs() > 1e-3));
            }
        }
    }
    println!("template against the law math's paired: worst difference {worst:e} V");
    assert!(worst <= 1e-12, "{worst:e}");
}

fn diff(a: &[f64], b: &[f64]) -> f64 {
    assert_eq!(a.len(), b.len());
    a.iter()
        .zip(b)
        .map(|(x, y)| (x - y).abs())
        .fold(0.0, f64::max)
}
