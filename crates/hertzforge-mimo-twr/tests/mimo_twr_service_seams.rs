//! What the service needs of the engine beyond a run to its end: each play's
//! measured records handed over between plays, held to a bound; the
//! operator's moves on the ladder; the monitors' references.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    ChannelRole, ColumnAssignment, LadderMode, LevelRule, MimoTwrConfig, MimoTwrEngine, Outcome,
    Phase, ReferenceColumn, RunState, RungRule,
};
use std::sync::Arc;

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

fn refused(r: Result<(), hertzforge_mimo_twr::EngineError>) -> String {
    let e = r.expect_err("the move is refused");
    assert_eq!(e.reason(), "ladder_move", "{e}");
    e.to_string()
}

#[test]
fn mimo_twr_a_manual_ladder_goes_down_to_any_rung_and_up_only_as_the_automatic_step_does() {
    let s = TwrStructure::Linear4x4;
    let mut cfg = cfg_of(s);
    cfg.ladder.mode = LadderMode::Manual;
    let r = reference(s, SECTION, 11);
    let mut e = armed(s, cfg, r, builtin("matrix"));
    // No move before the run plays.
    assert_eq!(e.rung_down().unwrap_err().reason(), "wrong_state");
    e.identify().unwrap();
    assert_eq!(e.jump_to_rung(-12.0).unwrap_err().reason(), "wrong_state");
    // The first play passes the first rung: the manual ladder holds.
    let first = e.play().unwrap().clone();
    assert_eq!(first.rung_db, -12.0);
    assert_eq!(e.state().1, Phase::Holding, "{}", plays_line(&e));
    // Down from the lowest rung, to the rung in force, to no rung, and up
    // past the next rung: each refused, nothing moved.
    refused(e.rung_down());
    refused(e.jump_to_rung(-12.0));
    refused(e.jump_to_rung(-5.0));
    let why = refused(e.jump_to_rung(-6.0));
    assert!(why.contains("-9"), "{why}");
    assert_eq!(e.state().1, Phase::Holding);
    // Up to the next rung from the hold: the automatic step's move.
    e.jump_to_rung(-9.0).unwrap();
    assert_eq!(e.state().1, Phase::Iterating);
    assert_eq!(e.play().unwrap().rung_db, -9.0);
    // Down again to a named rung, then up from a rung not yet left.
    if e.state().1 == Phase::Holding {
        e.jump_to_rung(-12.0).unwrap();
    } else {
        e.rung_down().unwrap();
    }
    assert_eq!(e.state().1, Phase::Iterating);
    let why = refused(e.jump_to_rung(-9.0));
    assert!(why.contains("not been left"), "{why}");
    let again = e.play().unwrap().clone();
    assert_eq!(again.rung_db, -12.0);
    assert_eq!(again.plays_at_rung, 1, "the rung starts afresh");
}

#[test]
fn mimo_twr_an_automatic_ladder_takes_a_rung_down_between_plays() {
    let s = TwrStructure::Linear4x4;
    let cfg = cfg_of(s);
    let r = reference(s, SECTION, 11);
    let mut e = armed(s, cfg, r, builtin("matrix"));
    e.identify().unwrap();
    assert_eq!(e.play().unwrap().rung_db, -12.0);
    // The first rung passed and the automatic ladder stepped up.
    assert_eq!(e.state().1, Phase::Iterating);
    assert_eq!(e.next_rung_db(), -9.0);
    e.play().unwrap();
    let rungs = [-12.0, -9.0, -6.0, -3.0, 0.0];
    let at = e.next_rung_db();
    let i = rungs.iter().position(|r| *r == at).unwrap();
    assert!(i >= 1, "{}", plays_line(&e));
    e.rung_down().unwrap();
    assert_eq!(e.next_rung_db(), rungs[i - 1]);
    let p = e.play().unwrap().clone();
    assert_eq!((p.rung_db, p.plays_at_rung), (rungs[i - 1], 1));
    // An automatic ladder never holds, so an operator never jumps it up.
    assert_eq!(e.state(), (RunState::Running, Phase::Iterating));
    let up = e.next_rung_db() + 3.0;
    refused(e.jump_to_rung(up));
}

#[test]
fn mimo_twr_a_monitor_given_a_reference_has_it_conditioned_as_a_control_s_is() {
    let s = TwrStructure::BaseArticle5x4;
    let mut r = reference(s, SECTION, 11);
    // The article's response is a monitor here, given the first control's
    // column under its own name.
    let mut col: ReferenceColumn = r.columns[0].clone();
    col.name = "m".into();
    r.columns.push(col);
    let mut cfg = cfg_of(s);
    cfg.reference.sha256 = r.sha256.clone();
    let m = s.limit_outputs().start.to_string();
    for c in cfg.channels.iter_mut().filter(|c| c.channel == m) {
        c.role = ChannelRole::Monitor;
        c.limit = None;
    }
    let bare =
        MimoTwrEngine::new(cfg.clone(), Arc::new(r.clone()), builtin("matrix"), whole).unwrap();
    assert!(
        bare.monitor_references_full().is_empty(),
        "a monitor with no column has no reference"
    );
    cfg.reference.columns.push(ColumnAssignment {
        column: "m".into(),
        channel: Some(m.clone()),
    });
    let e = MimoTwrEngine::new(cfg, Arc::new(r), builtin("matrix"), whole).unwrap();
    let n = e.record().record_len;
    let got = e.monitor_references_full();
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].0, m);
    assert_eq!(got[0].1, &e.reference_full()[..n]);
}
