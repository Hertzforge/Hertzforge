//! A stored model in single-shaker Random over the protocol, on one drive of the
//! simulator's modal structure with modes that soften as they respond: stored from a
//! run's identification, then used in a later service in each of the three ways,
//! against a run that identifies from scratch; the same with the structure modified;
//! and every way a model, a check or an agent is refused.

mod support;

use serde_json::{json, Value};
use std::path::PathBuf;
use support::stored_model::{
    self, flat_limit, identity, rows_with_a_monitor, start_and_check, wait, Bench, Kind, Seated,
    BAND, FS, NPTS,
};
use support::{logged, record_log};

/// Five levels to full level, 8 s at each under it, and no other time that is not the
/// controller's own.
fn config() -> Value {
    json!({
        "title": "Bracket Random", "article": "Bracket",
        "profile": {"breakpoints": [{"freq_hz": BAND.0, "psd_g2_hz": 1e-3},
                                    {"freq_hz": BAND.1, "psd_g2_hz": 1e-3}],
                    "alarm_db": [3, 3], "abort_db": [9, 9]},
        "acquisition": {"fs_hz": FS, "n_pts": NPTS, "n_avg": 16},
        "schedule": {"mode": "auto", "full_level_s": 24,
                     "levels": [{"db": -12, "dwell_s": 8}, {"db": -9, "dwell_s": 8},
                                {"db": -6, "dwell_s": 8}, {"db": -3, "dwell_s": 8}, {"db": 0}]},
        "control": {"review_after_sysid": false, "level_ramp_s": 1, "shutdown_ramp_s": 1,
                    "max_lines_out": 60, "pretest": {"averages": 10, "level_db": -20}},
        "limits": [], "feasibility": null
    })
}

/// The same, from below the band that was measured.
fn wider() -> Value {
    let mut c = config();
    c["profile"]["breakpoints"][0]["freq_hz"] = json!(100);
    c
}

static RANDOM: Kind = Kind {
    module: "random",
    config,
    wider,
    rows: stored_model::rows,
    reference: None,
    at_a_level: "engaged",
    first_level_db: -12.0,
    under_way: &["sysid", "engaged", "full_level", "awaiting_review"],
    state: "randomState",
    starts_at_level: true,
};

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

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_unchanged_structure_goes_on_and_reaches_full_level_sooner() {
    let b = Bench::new(&RANDOM, "same");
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
    stored_model::many_small_drifts_add_up_to_a_change(&RANDOM, config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_load_that_names_no_mode_costs_no_time() {
    stored_model::a_load_that_names_no_mode_costs_no_time(&RANDOM, "step").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_ended_early_holds_for_a_person_and_stays_open() {
    stored_model::a_burst_ended_early_holds_for_a_person_and_stays_open(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_reached_in_a_burst_cuts_it_and_holds() {
    // Random reads its responses at the end of each segment, 8 s here.
    let limited = |c: &mut Value| c["limits"] = flat_limit(2, 1.0e-12);
    let words = "reached its limit at";
    stored_model::a_limit_reached_in_a_burst_cuts_it_and_holds(&LIMITED, limited, 8.5, words).await;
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
