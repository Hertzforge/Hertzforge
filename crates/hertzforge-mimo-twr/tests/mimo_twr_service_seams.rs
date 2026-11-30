//! What the service needs of the engine beyond a run to its end: each play's
//! measured records handed over between plays, held to a bound.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{LevelRule, MimoTwrConfig, Outcome, RunState, RungRule};

fn cfg_of(s: TwrStructure) -> MimoTwrConfig {
    let r = reference(s, SECTION, 11);
    let mut c = config(s, &r, "matrix");
    c.ladder.rung_rule = RungRule::WhenSettled;
    c.identification.level_rule = LevelRule::UnderReference;
    c
}

fn about_mean(x: &[f64]) -> Vec<f64> {
    let m = x.iter().sum::<f64>() / x.len() as f64;
    x.iter().map(|v| v - m).collect()
}

fn rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt()
}

#[test]
fn mimo_twr_each_play_hands_over_its_responses_and_drives_and_the_engine_holds_one() {
    let s = TwrStructure::Linear4x4;
    let cfg = cfg_of(s);
    let r = reference(s, SECTION, 11);
    let mut e = armed(s, cfg, r, builtin("matrix"));
    e.identify().unwrap();
    let rec = e.record();
    let (n, a, len) = (rec.record_len, rec.section_start, rec.section_len);
    let nc = s.n_controls();
    let nd = s.dims().1;
    let mut taken = Vec::new();
    while e.state().0 != RunState::Finished {
        e.play().unwrap();
        let got = e.take_play_records();
        assert_eq!(got.len(), 1, "one record per judged play");
        let p = &got[0];
        let report = e.reports().last().unwrap();
        assert_eq!(p.play_index, report.play_index);
        assert_eq!(p.rung_db, report.rung_db);
        assert_eq!(p.kind, report.kind);
        assert_eq!(p.record_len, n);
        assert_eq!(p.lag_frames, report.lag_frames);
        assert_eq!(p.control_ids.len(), nc);
        assert_eq!(p.controls.len(), nc * n);
        assert_eq!(p.drives.len(), nd * n);
        assert_eq!(p.limits.len(), 0);
        // The responses are the ones the play was judged on.
        let sc = 10f64.powf(p.rung_db / 20.0);
        let full = e.reference_full();
        for c in 0..nc {
            let t: Vec<f64> = full[c * n + a..c * n + a + len]
                .iter()
                .map(|v| v * sc)
                .collect();
            let (t, y) = (
                about_mean(&t),
                about_mean(&p.controls[c * n + a..c * n + a + len]),
            );
            let d: Vec<f64> = y.iter().zip(&t).map(|(y, t)| y - t).collect();
            let pct = 100.0 * rms(&d) / rms(&t);
            let want = report.verdict.controls[c].rms_error_pct;
            assert!(
                (pct - want).abs() <= 1e-9 * want.max(1.0),
                "control {c}: {pct} against the report's {want}"
            );
        }
        taken.push(got.into_iter().next().unwrap());
    }
    let end = e.end().unwrap().clone();
    assert_eq!(end.outcome, Outcome::Completed, "{}", plays_line(&e));
    assert_eq!(e.play_records_dropped(), 0);
    assert!(e.take_play_records().is_empty(), "taken records are gone");
    // The drives are the ones played: each rung's passing drive at its rung,
    // and the last drive at full level.
    let rec = e.record();
    for rd in &rec.rung_drives {
        let p = taken
            .iter()
            .find(|p| p.play_index == rd.play_index)
            .unwrap();
        let sc = 10f64.powf(rd.rung_db / 20.0);
        for (got, want) in p.drives.iter().zip(&rd.drive) {
            assert!((got - want * sc).abs() <= 1e-12 * want.abs().max(1e-3));
        }
    }
    assert_eq!(
        taken.last().unwrap().drives,
        rec.last_drive.clone().unwrap()
    );
}

#[test]
fn mimo_twr_a_play_record_not_taken_is_dropped_and_counted_not_held() {
    let s = TwrStructure::Linear4x4;
    let cfg = cfg_of(s);
    let r = reference(s, SECTION, 11);
    let mut e = armed(s, cfg, r, builtin("matrix"));
    e.identify().unwrap();
    e.play().unwrap();
    e.play().unwrap();
    e.play().unwrap();
    let got = e.take_play_records();
    assert_eq!(got.len(), 1, "the engine holds one play");
    assert_eq!(got[0].play_index, 3, "the latest");
    assert_eq!(e.play_records_dropped(), 2);
}
