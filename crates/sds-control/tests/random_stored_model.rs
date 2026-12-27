//! A stored model in single-shaker Random over the protocol, on one drive of the
//! simulator's modal structure with modes that soften as they respond: stored from a
//! run's identification, then used in a later service in each of the three ways,
//! against a run that identifies from scratch; the same with the structure modified;
//! and every way a model, a check or an agent is refused.

mod support;

use serde_json::{json, Value};
use std::path::PathBuf;
use support::stored_kinds::random::*;
use support::stored_model::{
    self, flat_limit, identity, rows_with_a_monitor, start, start_and_check, wait, Bench, Kind,
    Seated, FS,
};
use support::{logged, record_log};

/// The same, with the second gauge a monitor that a limit nothing reaches is on.
fn limited() -> Value {
    let mut c = config();
    c["limits"] = flat_limit(2, 1.0e6);
    c
}

static LIMITED: Kind = Kind {
    config: limited,
    rows: rows_with_a_monitor,
    ..RANDOM
};

/// What a run came to: seconds of the station's clock from the start to full level, and
/// how far its last live frame at full level is from the reference, dB: overall, and
/// the rms over the band's lines.
struct Outcome {
    to_full_s: f64,
    overall_db: f64,
    lines_db: f64,
    end: Value,
}

async fn finish(c: &mut Seated) -> Outcome {
    let end = wait(c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let log = record_log(&end).await;
    let live = c.sent("live");
    let last = (live.iter().rev())
        .find(|e| e.data()["phase"] == "full_level")
        .expect("a live frame at full level");
    let series = last.data()["views"][0]["series"].as_array().unwrap();
    let psd = |role: &str| -> Vec<f64> {
        let of = series.iter().find(|s| s["role"] == role).unwrap();
        let read = last.decoded.as_ref().unwrap().array(&of["y"]);
        read.unwrap().to_f64()
    };
    let pairs = psd("measured").into_iter().zip(psd("reference"));
    let errors: Vec<f64> = pairs.map(|(m, r)| 10.0 * (m / r).log10()).collect();
    let mean = errors.iter().map(|e| e * e).sum::<f64>() / errors.len() as f64;
    Outcome {
        to_full_s: logged(&log, "to", "full_level")["frame"].as_f64().unwrap() / FS,
        overall_db: last.data()["control_error_db"].as_f64().unwrap(),
        lines_db: mean.sqrt(),
        end,
    }
}

/// The schedule a person's answer starts is the setup's: each level has its time, by the
/// station's own clock in the record, however long the answer took.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn after_a_persons_answer_every_level_has_its_time() {
    let mut b = Bench::new(&RANDOM, "dwell");
    b.speed = stored_model::PACED;
    let hash = b.store(&b.original()).await;
    let moved = b.structure("moved", hertzforge_hal_sim::plants::modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    let meant = stored_model::signed("The mass was added on purpose");
    c.done("model.acknowledge", meant).await;
    let run = finish(&mut c).await;
    let log = record_log(&run.end).await;
    let begun = logged(&log, "to", "engaged")["frame"].as_f64().unwrap();
    let raised = (log.iter()).filter(|e| e["kind"] == "level").map(|e| {
        (
            e["data"]["level_db"].as_f64().unwrap(),
            e["frame"].as_f64().unwrap(),
        )
    });
    let levels: Vec<(f64, f64)> = std::iter::once((-12.0, begun)).chain(raised).collect();
    let db: Vec<f64> = levels.iter().map(|l| l.0).collect();
    assert_eq!(db, [-12.0, -9.0, -6.0, -3.0, 0.0]);
    for w in levels.windows(2) {
        assert!((w[1].1 - w[0].1) / FS >= 8.0, "{levels:?}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_unchanged_structure_goes_on_and_reaches_full_level_sooner() {
    let mut b = Bench::new(&RANDOM, "same");
    b.speed = stored_model::PACED;
    let structure = b.original();
    let hash = b.store(&structure).await;

    // From scratch.
    let mut c = b.service(&structure).await;
    c.done("start", json!({})).await;
    let scratch = finish(&mut c).await;
    assert!(scratch.end.get("model").is_none());
    drop(c);

    let mut stored = Vec::new();
    for mode in ["step", "start_at_level"] {
        let mut c = b.service(&structure).await;
        let r = c.done("model.load", b.load(&hash, mode)).await;
        b.schema.assert_valid(&r, Some("mimoModelResult"));
        assert_eq!(r["model"]["identity"]["setup"], "same", "{r}");
        assert_eq!(r["model"]["held"], true);
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], "current", "{check}");
        assert!(check["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
        // A run that holds a model measured nothing to store.
        let to = json!({"path": b.dir.join("models/other"), "identity": identity("SN 1")});
        let e = c.not_done("model.store", to).await;
        assert_eq!(e["reason"], "model_held", "{e}");
        let run = finish(&mut c).await;
        let last = &run.end["model"];
        assert_eq!(last["mode_in_force"], mode, "{last}");
        let starts = last["start_checks"].as_array().unwrap();
        assert_eq!(starts.len(), if mode == "step" { 0 } else { 2 }, "{last}");
        assert!(starts.iter().all(|s| s["passed"] == true), "{last}");
        // The record of the run says the same.
        let folder = PathBuf::from(run.end["record"]["folder"].as_str().unwrap());
        let read = |f: &str| -> Value {
            serde_json::from_str(&std::fs::read_to_string(folder.join(f)).unwrap()).unwrap()
        };
        assert_eq!(read("setup.json")["model"]["content_hash"], hash.as_str());
        assert_eq!(read("end.json")["model"]["checks"], last["checks"]);
        b.assert_states(&c);
        stored.push(run);
    }
    for (name, run) in ["scratch", "step", "start at level"]
        .iter()
        .zip([&scratch, &stored[0], &stored[1]])
    {
        println!(
            "{name}: {:.2} s to full level, {:.3} dB overall, {:.3} dB rms over the lines",
            run.to_full_s, run.overall_db, run.lines_db
        );
        println!("  start checks {}", run.end["model"]["start_checks"]);
        // Two estimates of a level this short differ by a few tenths of a dB.
        assert!(run.overall_db.abs() <= 0.5);
        assert!(run.lines_db <= scratch.lines_db + 0.5);
    }
    assert!(stored[1].to_full_s < stored[0].to_full_s);
    assert!(stored[1].to_full_s < scratch.to_full_s);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person() {
    stored_model::a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_changed_verdict_is_not_cleared_by_checking_again() {
    stored_model::a_changed_verdict_is_not_cleared_by_checking_again(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_burst_ends_the_run_and_uses_nothing() {
    stored_model::a_stop_during_the_check_burst_ends_the_run_and_uses_nothing(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_takes_its_own_time_on_the_simulator() {
    stored_model::a_burst_takes_its_own_time_on_the_simulator(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_is_refused_every_word_that_is_a_persons() {
    stored_model::an_agent_is_refused_every_word_that_is_a_persons(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_mode_identifies_and_uses_nothing_of_the_model() {
    stored_model::compare_mode_identifies_and_uses_nothing_of_the_model(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused() {
    stored_model::a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hardware_station_takes_no_model_in_place_of_an_identification() {
    stored_model::a_hardware_station_takes_no_model_in_place_of_an_identification(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_pays_for_one_check_between_two_runs() {
    stored_model::a_series_pays_for_one_check_between_two_runs(&RANDOM, config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_after_a_run_leaves_the_test_complete() {
    stored_model::a_stop_during_the_check_after_a_run_leaves_the_test_complete(&RANDOM, config)
        .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_may_let_a_run_with_no_bursts_left_identify() {
    stored_model::a_person_may_let_a_run_with_no_bursts_left_identify(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it() {
    stored_model::a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it(
        &RANDOM, config,
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn many_small_drifts_add_up_to_a_change() {
    stored_model::many_small_drifts_add_up_to_a_change(&RANDOM, config, 0.998).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_load_that_names_no_mode_costs_no_time() {
    stored_model::a_load_that_names_no_mode_costs_no_time(&RANDOM, "step").await;
}

/// A test that ends 30 dB under its reference, and so under the identification's level.
fn quiet() -> Value {
    let mut c = config();
    c["schedule"]["levels"] = json!([{"db": -36, "dwell_s": 8}, {"db": -30}]);
    c
}

/// The same far under the noise.
fn silent() -> Value {
    let mut c = config();
    for k in 0..2 {
        c["profile"]["breakpoints"][k]["psd_g2_hz"] = json!(1e-7);
    }
    c["schedule"]["levels"] = json!([{"db": -60}]);
    c
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test() {
    stored_model::a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test(&RANDOM, quiet)
        .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_too_quiet_to_judge_is_not_raised() {
    stored_model::a_burst_too_quiet_to_judge_is_not_raised(&RANDOM, silent).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_open_hold_is_said_before_a_run_and_named_when_it_is_closed() {
    stored_model::every_open_hold_is_said_before_a_run_and_named_when_it_is_closed(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_holds_for_a_person_when_one_gauge_disagrees() {
    stored_model::compare_holds_for_a_person_when_one_gauge_disagrees(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_says_how_far_it_is_while_it_plays() {
    stored_model::a_burst_says_how_far_it_is_while_it_plays(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_ended_early_holds_for_a_person_and_stays_open() {
    stored_model::a_burst_ended_early_holds_for_a_person_and_stays_open(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_reached_in_a_burst_cuts_it_and_holds() {
    // Random reads its responses at the end of each segment, 8 s here.
    let limited = |c: &mut Value| c["limits"] = flat_limit(2, 1.0e-6);
    let words = "reached its limit at";
    stored_model::a_limit_reached_in_a_burst_cuts_it_and_holds(&LIMITED, limited, 24.5, words)
        .await;
}

/// Its own identification level put at full level on a tenth of the reference, a burst of the
/// model's drive has resonances over the test's abort line.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_abort_line_reached_in_a_burst_cuts_it_and_holds() {
    let limited = |c: &mut Value| {
        for k in 0..2 {
            c["profile"]["breakpoints"][k]["psd_g2_hz"] = json!(1e-5);
        }
        c["control"]["max_lines_out"] = json!(1);
        c["control"]["pretest"]["level_db"] = json!(0);
    };
    let words = "reached the test's abort line";
    stored_model::a_limit_reached_in_a_burst_cuts_it_and_holds(&RANDOM, limited, 60.0, words).await;
}

/// The same, with the second gauge a monitor.
static MONITORED: Kind = Kind {
    rows: stored_model::rows_with_a_monitor,
    ..RANDOM
};

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_monitor_that_changed_is_named_and_holds() {
    stored_model::a_monitor_that_changed_is_named_and_holds(&MONITORED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_monitor_the_model_does_not_hold_is_said_to_be_unchecked() {
    stored_model::a_monitor_the_model_does_not_hold_is_said_to_be_unchecked(&MONITORED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_word_without_a_typed_name_is_refused() {
    stored_model::a_word_without_a_typed_name_is_refused(&RANDOM).await;
}

/// A channel's abort limit cuts a burst by the same two watches as the run's own
/// identification, and as fast: the station's, on every sample while the segment of 8 s plays,
/// for a response that stays over the limit, and the monitor at the segment's end for a peak
/// that passed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_abort_limit_cuts_a_burst_as_fast_as_the_runs_own_identification() {
    let b = Bench::new(&RANDOM, "peak");
    let hash = b.store(&b.original()).await;
    let segment = 8.0 * FS;
    for (limit, passes) in [(0.3, true), (5e-6, false)] {
        for model in [true, false] {
            let mut c = b.service(&b.original()).await;
            let mut rows = (RANDOM.rows)();
            rows[0]["abort"]["accel_g"] = json!(limit);
            stored_model::set_rows(&mut c, rows).await;
            c.configure((RANDOM.config)()).await;
            if model {
                c.done("model.load", b.load(&hash, "step")).await;
            }
            c.done("start", json!({})).await;
            if model {
                wait(&mut c, "the hold", |d| d["phase"] == "model_check").await;
                c.done("model.check", json!({})).await;
            }
            let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
            assert_eq!(s["end"]["outcome"], "aborted", "{s}");
            assert_eq!(s["end"]["trip"]["kind"], "kinematic", "{s}");
            let log = record_log(&s).await;
            let at = log.iter().find(|l| l["kind"] == "trip").unwrap()["frame"].clone();
            let at = at.as_f64().unwrap();
            println!("limit {limit} g, model {model}: cut {:.3} s in", at / FS);
            if passes {
                assert!(at % segment == 0.0, "{at}");
            } else {
                assert!(at < 0.2 * FS, "{at}");
            }
            if model {
                let driven = s["model"]["check_seconds"].as_f64().unwrap();
                assert!((driven - at / FS).abs() < 0.01, "{driven} s driven, {at}");
            }
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_gauge_is_named_only_when_it_stands_apart_from_the_others() {
    stored_model::a_gauge_is_named_only_when_it_stands_apart_from_the_others(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_late_answer_makes_the_burst_no_longer_than_was_said() {
    stored_model::a_late_answer_makes_the_burst_no_longer_than_was_said(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_beside_a_decided_burst_leaves_its_hold() {
    stored_model::a_stop_beside_a_decided_burst_leaves_its_hold(&RANDOM, config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_is_answered_while_another_service_has_the_register() {
    stored_model::a_stop_is_answered_while_another_service_has_the_register(&RANDOM, config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_end_says_that_only_the_register_failed() {
    stored_model::the_end_says_that_only_the_register_failed(&RANDOM).await;
}

/// A hold is in the service's register before the ledger is written, and does not wait for it:
/// here another service is writing the ledger when the burst ends.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_registered_before_the_ledger_is_written() {
    let b = Bench::new(&RANDOM, "first");
    let hash = b.store(&b.original()).await;
    let mut c = b.service(&stored_model::moved(&b, "moved", 0.95)).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    let kept = std::fs::File::create(b.dir.join("models/bracket.ledger.lock")).unwrap();
    kept.lock().unwrap();
    c.done("model.check", json!({})).await;
    let began = std::time::Instant::now();
    while b.registered().is_empty() {
        assert!(began.elapsed().as_secs() < 60, "no hold");
        c.pump(std::time::Duration::from_millis(20)).await;
    }
    assert_eq!(b.registered()[0]["seq"], Value::Null);
    assert!(b.ledger().is_empty());
    drop(kept);
    let m = stored_model::reading(&mut c).await;
    assert_eq!(m["checks"][0]["ledger_seq"], 1, "{m}");
    assert_eq!(b.registered()[0]["seq"], 1);
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_ends_a_rise_and_a_review() {
    stored_model::a_stop_ends_a_rise_and_a_review(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_preview_says_that_the_table_changed_since() {
    stored_model::a_preview_says_that_the_table_changed_since(&RANDOM).await;
}
