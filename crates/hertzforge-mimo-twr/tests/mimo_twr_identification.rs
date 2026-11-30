//! Identification on the simulator structures: its plan before it starts,
//! the level each rule sets, the lag it measures.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{LagSource, LevelRule, MimoTwrEngine, Phase};
use std::sync::Arc;

fn identified(rule: LevelRule) -> MimoTwrEngine {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let mut cfg = config(s, &r, "matrix");
    cfg.identification.level_rule = rule;
    let mut e = armed(s, cfg, r, builtin("matrix"));
    e.identify().unwrap();
    e
}

#[test]
fn mimo_twr_neither_level_rule_plays_the_structure_over_the_first_rung_before_the_run() {
    for rule in [LevelRule::UnderReference, LevelRule::FirstRungDrive] {
        let e = identified(rule);
        let id = e.record().identification.unwrap();
        let first = -12.0;
        for (c, l) in id.probe_control_level_db.iter().enumerate() {
            assert!(
                *l <= first,
                "{rule:?}: the probe put control {c} at {l:.1} dB"
            );
        }
        for (c, l) in id.control_level_db.iter().enumerate() {
            assert!(
                *l <= first + 1.0,
                "{rule:?}: identification put control {c} at {l:.1} dB"
            );
        }
        match rule {
            LevelRule::UnderReference => {
                let worst = id.control_level_db.iter().cloned().fold(f64::MIN, f64::max);
                assert!((worst - -20.0).abs() < 1.0, "{worst}");
            }
            LevelRule::FirstRungDrive => {
                let worst = id.control_level_db.iter().cloned().fold(f64::MIN, f64::max);
                assert!((worst - first).abs() < 3.0, "{worst}");
            }
        }
        eprintln!(
            "{}: probe {:.4} V at {:.1?} dB; identification {:.4?} V at {:.1?} dB",
            rule.as_str(),
            id.probe_drive_vrms,
            id.probe_control_level_db,
            id.drive_vrms,
            id.control_level_db
        );
    }
}

#[test]
fn mimo_twr_the_time_identification_takes_is_known_before_it_starts_and_the_lag_is_measured() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "matrix");
    let before = MimoTwrEngine::new(cfg.clone(), Arc::new(r.clone()), builtin("matrix"), whole)
        .unwrap()
        .identification_plan()
        .unwrap();
    let mut e = armed(s, cfg, r, builtin("matrix"));
    let plan = e.identification_plan().unwrap();
    // The grid: the first power of two at 1 Hz or finer at 8192 Hz.
    assert_eq!(plan.grid_points, 8192);
    assert_eq!(plan.grid_points, before.grid_points);
    assert!(plan.seconds > 0.0 && plan.seconds.is_finite());
    e.identify().unwrap();
    assert_eq!(e.state().1, Phase::AwaitingReview);
    let rec = e.record();
    let id = rec.identification.unwrap();
    assert_eq!(
        (id.probe_frames, id.frames),
        (plan.probe_frames, plan.frames)
    );
    assert_eq!(id.seconds, plan.seconds);
    // The owner's default.
    assert_eq!(id.level_rule, LevelRule::FirstRungDrive);
    // The structure's step is two samples late and the first output has no
    // delay of its own: the lag the probe finds.
    assert_eq!(rec.lag_source, LagSource::Measured);
    assert_eq!(rec.lag_frames, 2);
    assert!(
        id.trusted_pct.iter().all(|t| *t > 90.0),
        "{:?}",
        id.trusted_pct
    );
}

fn refusal(
    cfg: hertzforge_mimo_twr::MimoTwrConfig,
    r: hertzforge_mimo_twr::ReferenceSet,
) -> String {
    match MimoTwrEngine::new(cfg, Arc::new(r), builtin("matrix"), whole) {
        Err(e) => {
            assert_eq!(e.reason(), "config_invalid", "{e}");
            e.to_string()
        }
        Ok(_) => "taken".into(),
    }
}

/// The identification level is bounded by the first rung: the reviewer's
/// 0 dB setting, which identified Linear 4x4 at full level, and a -6 dB
/// setting over the first rung of -12 dB are refused by name before
/// anything plays; the first rung itself is taken.
#[test]
fn mimo_twr_an_identification_level_over_the_first_rung_is_refused_by_name() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    for level in [0.0, -6.0, -11.9] {
        let mut cfg = config(s, &r, "matrix");
        cfg.identification.level_rule = LevelRule::UnderReference;
        cfg.identification.level_db = level;
        let m = refusal(cfg, r.clone());
        assert!(m.contains("level_db"), "{level} dB: {m}");
    }
    let mut cfg = config(s, &r, "matrix");
    cfg.identification.level_db = -12.0;
    assert!(MimoTwrEngine::new(cfg, Arc::new(r), builtin("matrix"), whole).is_ok());
}

/// Every drive limit not finite, or not above 0, is refused by its name: a
/// NaN or a negative there would make the answer guard's comparisons false
/// and turn the guard off.
#[test]
fn mimo_twr_a_drive_limit_not_finite_or_not_positive_is_refused_by_name() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    type Set = fn(&mut hertzforge_mimo_twr::DriveLimits, f64);
    let fields: [(&str, Set); 3] = [
        ("max_peak_rise_db", |l, v| l.max_peak_rise_db = v),
        ("max_line_rise_db", |l, v| l.max_line_rise_db = v),
        ("first_drive_ratio", |l, v| l.first_drive_ratio = v),
    ];
    for (name, set) in fields {
        for v in [f64::NAN, f64::INFINITY, 0.0, -1.0] {
            let mut cfg = config(s, &r, "matrix");
            set(&mut cfg.limits, v);
            let m = refusal(cfg, r.clone());
            assert!(m.contains(name), "{name} = {v}: {m}");
        }
    }
    for (name, n) in [("divergence_plays", 0u32), ("law_misses", 0)] {
        let mut cfg = config(s, &r, "matrix");
        match name {
            "divergence_plays" => cfg.limits.divergence_plays = n,
            _ => cfg.limits.law_misses = n,
        }
        let m = refusal(cfg, r.clone());
        assert!(m.contains(name), "{name} = {n}: {m}");
    }
}
