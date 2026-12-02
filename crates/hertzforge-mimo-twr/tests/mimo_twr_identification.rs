//! Identification on the simulator structures: its plan before it starts,
//! the level each rule sets, the lag it measures.

mod common;

use common::station::Station;
use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{ChannelRole, LagSource, LevelRule, MimoTwrEngine, Phase};
use hertzforge_module_abi::StationClass;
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
    // The plan's time is the most it can take; the record's, the time with
    // the check plays it took.
    let k = id.steps.len();
    assert!(k <= plan.max_steps, "{k} steps");
    let took = ((1 + k) * plan.probe_frames + plan.frames + 2 * plan.quiet_frames * (2 + k)) as f64
        / s.rate_hz();
    assert_eq!(id.seconds, took);
    assert!(id.seconds <= plan.seconds);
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
    for (name, set) in fields {
        let most = if name == "first_drive_ratio" {
            hertzforge_mimo_twr::limits::MAX_FIRST_DRIVE_RATIO
        } else {
            hertzforge_mimo_twr::limits::MAX_RISE_DB
        };
        for v in [most * 1.01, 1000.0] {
            let mut cfg = config(s, &r, "matrix");
            set(&mut cfg.limits, v);
            let m = refusal(cfg, r.clone());
            assert!(
                m.contains(name) && m.contains("at most"),
                "{name} = {v}: {m}"
            );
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

/// The bounds on the drive limits admit the defaults and every value the
/// engine tests, the bench driver and the law check use: rises of 0.01, 6,
/// 10, 60 and 120 dB, and ratios of 0.1, 1, 2 and 10.
#[test]
fn mimo_twr_the_drive_limits_bounds_admit_the_defaults_and_today_s_uses() {
    use hertzforge_mimo_twr::limits::{MAX_FIRST_DRIVE_RATIO, MAX_RISE_DB};
    assert_eq!((MAX_RISE_DB, MAX_FIRST_DRIVE_RATIO), (120.0, 10.0));
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    for rise in [0.01, 6.0, 10.0, 60.0, 120.0] {
        for ratio in [0.1, 1.0, 2.0, 10.0] {
            let mut cfg = config(s, &r, "matrix");
            cfg.limits.max_peak_rise_db = rise;
            cfg.limits.max_line_rise_db = rise;
            cfg.limits.first_drive_ratio = ratio;
            assert!(
                MimoTwrEngine::new(cfg, Arc::new(r.clone()), builtin("matrix"), whole).is_ok(),
                "{rise} dB, ratio {ratio}"
            );
        }
    }
}

/// A drive ceiling within a few times the identification's rms no longer
/// stops identification: each excitation is scaled on its own measured
/// peak, so under UnderReference on Linear 4x4 (which identifies at about
/// 0.0069 V rms) ceilings of 0.03, 0.02 and 0.01 V each identify, and no
/// start writes a sample over the ceiling.
#[test]
fn mimo_twr_a_drive_ceiling_near_the_identification_level_still_identifies_under_it() {
    let s = TwrStructure::Linear4x4;
    let r = reference(s, SECTION, 11);
    for ceiling in [0.03, 0.02, 0.01] {
        let mut cfg = config(s, &r, "matrix");
        cfg.identification.level_rule = LevelRule::UnderReference;
        for ch in cfg.channels.iter_mut() {
            if ch.role == ChannelRole::Drive {
                ch.ceiling_vpk = Some(ceiling);
            }
        }
        let st = Station::new(station(s));
        let mut e = MimoTwrEngine::new(cfg, Arc::new(r.clone()), builtin("matrix"), whole).unwrap();
        e.arm(Box::new(st.clone()), table(s), StationClass::HertzforgeSim)
            .unwrap();
        let got = e.identify().map(|_| ()).map_err(|x| x.to_string());
        let log = st.log.lock().unwrap();
        eprintln!("{ceiling} V: {got:?}, peaks {:?}", log.peak_written);
        assert!(got.is_ok(), "{ceiling} V: {got:?}");
        for (k, p) in log.peak_written.iter().enumerate() {
            assert!(
                (*p as f64) <= ceiling,
                "{ceiling} V, start {}: {p} V",
                k + 1
            );
        }
    }
}

/// Identification rises from the probe in steps of at most
/// `IDENTIFICATION_STEP_DB`, each a check play whose control levels are
/// measured, never in one jump: no drive in a check play or in the
/// identification is more than a step over the level before it, no check
/// play puts a control over the rule's aim, and on Linear 4x4 the first-rung
/// rule (about 19 dB over the probe) takes at least one check play.
#[test]
fn mimo_twr_identification_rises_from_the_probe_in_bounded_checked_steps() {
    use hertzforge_mimo_twr::limits::{IDENTIFICATION_MAX_STEPS, IDENTIFICATION_STEP_DB};
    let step = 10f64.powf(IDENTIFICATION_STEP_DB / 20.0) * (1.0 + 1e-9);
    for rule in [LevelRule::UnderReference, LevelRule::FirstRungDrive] {
        let e = identified(rule);
        let id = e.record().identification.unwrap();
        let aim = match rule {
            LevelRule::UnderReference => -20.0,
            LevelRule::FirstRungDrive => -12.0,
        };
        eprintln!(
            "{}: {} steps {:?}",
            rule.as_str(),
            id.steps.len(),
            id.steps
                .iter()
                .map(|s| (s.drive_vrms.clone(), s.control_level_db.clone()))
                .collect::<Vec<_>>()
        );
        assert!(id.steps.len() <= IDENTIFICATION_MAX_STEPS);
        let mut before = vec![id.probe_drive_vrms; id.drive_vrms.len()];
        for (k, s) in id.steps.iter().enumerate() {
            for (d, (v, b)) in s.drive_vrms.iter().zip(&before).enumerate() {
                assert!(v / b <= step, "{rule:?} step {k}, drive {d}: {v} after {b}");
            }
            for (c, l) in s.control_level_db.iter().enumerate() {
                assert!(
                    *l <= aim + 1.0,
                    "{rule:?} step {k}: control {c} at {l:.1} dB"
                );
            }
            before = s.drive_vrms.clone();
        }
        for (d, (v, b)) in id.drive_vrms.iter().zip(&before).enumerate() {
            assert!(
                v / b <= step,
                "{rule:?} identification, drive {d}: {v} after {b}"
            );
        }
        if rule == LevelRule::FirstRungDrive {
            assert!(
                !id.steps.is_empty(),
                "the first-rung rule took no check play"
            );
        }
    }
}

/// The count the tests share (`first_play`'s) survives a test that fails
/// while it holds the lock: that test still fails, and the next caller is
/// answered, where before every later caller failed on the poisoned lock.
#[test]
fn mimo_twr_a_test_that_fails_inside_the_shared_count_does_not_fail_the_others() {
    let key = "mimo_twr_a_count_whose_first_compute_fails".to_string();
    let failed = std::thread::spawn({
        let key = key.clone();
        move || once_per_key(key, || panic!("a dry identification ended late"))
    })
    .join();
    assert!(failed.is_err(), "the failure is not hidden");
    assert_eq!(once_per_key(key.clone(), || 7), 7);
    assert_eq!(once_per_key(key, || 8), 7);
}
