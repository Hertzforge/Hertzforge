//! A stored model in single-shaker Mixed Mode over the protocol: the random part's
//! identification held from the model, in each of the three ways, against a run that
//! identifies from scratch, with a tone on it; the same with the structure modified; and
//! every way a model, a check or an agent is refused.

mod support;

use serde_json::{json, Value};
use std::path::PathBuf;
use support::stored_model::{
    self, identity, rows, start_and_check, wait, Bench, Kind, Seated, BAND, FS, NPTS,
};
use support::{logged, record_log};

const TONE_HZ: f64 = 500.0;
const TONE_G: f64 = 1.0;

/// Random's own test with one tone on it: five levels to full level, 8 s at each under
/// it, and no other time that is not the controller's own.
fn config() -> Value {
    let window = json!({"on_s": 0, "off_s": null});
    json!({
        "title": "Bracket Mixed Mode", "article": "Bracket",
        "parts": [
            {"id": "floor", "name": "Floor", "kind": "floor", "enabled": true, "window": window,
             "breakpoints": [{"freq_hz": BAND.0, "psd_g2_hz": 1e-3},
                             {"freq_hz": BAND.1, "psd_g2_hz": 1e-3}],
             "alarm_db": [3, 3], "abort_db": [9, 9]},
            {"id": "t1", "name": "Tone", "kind": "tone", "enabled": true, "window": window,
             "schedule": {"kind": "fixed", "freq_hz": TONE_HZ, "end": null},
             "amplitude_g": TONE_G, "alarm_db": [3, 3], "abort_db": [9, 9]}
        ],
        "acquisition": {"fs_hz": FS, "n_pts": NPTS, "n_avg": 16},
        "schedule": {"mode": "auto", "full_level_s": 24,
                     "levels": [{"db": -12, "dwell_s": 8}, {"db": -9, "dwell_s": 8},
                                {"db": -6, "dwell_s": 8}, {"db": -3, "dwell_s": 8}, {"db": 0}]},
        "control": {"review_after_sysid": false, "level_ramp_s": 1, "shutdown_ramp_s": 1,
                    "max_lines_out": 60, "pretest": {"averages": 10, "level_db": -20}},
        "limits": {"drive_vpk_ceiling": 8, "drive_vpk_abort": 10}, "feasibility": null,
        "exclusion_hz": 16
    })
}

/// The same, from below the band that was measured.
fn wider() -> Value {
    let mut c = config();
    c["parts"][0]["breakpoints"][0]["freq_hz"] = json!(100);
    c
}

static MIXED: Kind = Kind {
    module: "mixed",
    config,
    wider,
    rows,
    reference: None,
    at_a_level: "engaged",
    first_level_db: -12.0,
    under_way: &[
        "sysid",
        "floor_only",
        "engaged",
        "full_level",
        "awaiting_review",
    ],
    state: "mixedState",
    starts_at_level: true,
};

/// What a run came to: seconds of the station's clock from the start to full level, and
/// how far its last live frame at full level is from the reference, dB: the floor
/// overall, the rms over its lines, and the tone.
struct Outcome {
    to_full_s: f64,
    overall_db: f64,
    lines_db: f64,
    tone_db: f64,
    end: Value,
}

/// Fast enough for a test and slow enough for its live frames: they are sent five times a
/// second of the clock, and a simulator that is not held back is through its 24 s at full
/// level before the next one.
const PACED: f64 = 40.0;

async fn finish(c: &mut Seated) -> Outcome {
    let end = wait(c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let log = record_log(&end).await;
    let live = c.sent("live");
    let last = (live.iter().rev())
        .find(|e| e.data()["phase"] == "full_level")
        .expect("a live frame at full level");
    let series = last.data()["views"][1]["series"].as_array().unwrap();
    let psd = |role: &str| -> Vec<f64> {
        let of = series.iter().find(|s| s["role"] == role).unwrap();
        let read = last.decoded.as_ref().unwrap().array(&of["y"]);
        read.unwrap().to_f64()
    };
    let pairs = psd("measured").into_iter().zip(psd("reference"));
    // The lines about the tone are no part of the floor's reading.
    let errors: Vec<f64> = pairs
        .map(|(m, r)| 10.0 * (m / r).log10())
        .filter(|e| e.is_finite())
        .collect();
    let of = |k: usize| last.data()["parts"][k]["error_db"].as_f64().unwrap();
    let mean = errors.iter().map(|e| e * e).sum::<f64>() / errors.len() as f64;
    Outcome {
        to_full_s: logged(&log, "to", "full_level")["frame"].as_f64().unwrap() / FS,
        overall_db: of(0),
        lines_db: mean.sqrt(),
        tone_db: of(1),
        end,
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_unchanged_structure_goes_on_to_full_level_from_the_model() {
    let mut b = Bench::new(&MIXED, "same");
    b.speed = PACED;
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
            "{name}: {:.2} s to full level, {:.3} dB overall, {:.3} dB rms over the lines, tone {:.3} dB",
            run.to_full_s, run.overall_db, run.lines_db, run.tone_db
        );
        println!("  start checks {}", run.end["model"]["start_checks"]);
        // Two estimates of a level this short differ by a few tenths of a dB.
        assert!(run.overall_db.abs() <= 0.5);
        assert!(run.lines_db <= scratch.lines_db + 0.5);
        assert!(run.tone_db.abs() <= 1.0);
    }
    // Not sooner than from scratch: the check burst records for longer than Mixed Mode's
    // own identification does. What a start at level saves is the schedule.
    assert!(stored[1].to_full_s < stored[0].to_full_s);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person() {
    stored_model::a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_changed_verdict_is_not_cleared_by_checking_again() {
    stored_model::a_changed_verdict_is_not_cleared_by_checking_again(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_burst_ends_the_run_and_uses_nothing() {
    stored_model::a_stop_during_the_check_burst_ends_the_run_and_uses_nothing(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_is_refused_every_word_that_is_a_persons() {
    stored_model::an_agent_is_refused_every_word_that_is_a_persons(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_mode_identifies_and_uses_nothing_of_the_model() {
    stored_model::compare_mode_identifies_and_uses_nothing_of_the_model(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused() {
    stored_model::a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hardware_station_takes_no_model_in_place_of_an_identification() {
    stored_model::a_hardware_station_takes_no_model_in_place_of_an_identification(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_pays_for_one_check_between_two_runs() {
    stored_model::a_series_pays_for_one_check_between_two_runs(&MIXED, config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_after_a_run_leaves_the_test_complete() {
    stored_model::a_stop_during_the_check_after_a_run_leaves_the_test_complete(&MIXED, config)
        .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_may_let_a_run_with_no_bursts_left_identify() {
    stored_model::a_person_may_let_a_run_with_no_bursts_left_identify(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it() {
    stored_model::a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it(
        &MIXED, config,
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn many_small_drifts_add_up_to_a_change() {
    stored_model::many_small_drifts_add_up_to_a_change(&MIXED, config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_load_that_names_no_mode_costs_no_time() {
    stored_model::a_load_that_names_no_mode_costs_no_time(&MIXED, "compare").await;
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
        c["parts"][0]["breakpoints"][k]["psd_g2_hz"] = json!(1e-7);
    }
    c["schedule"]["levels"] = json!([{"db": -60}]);
    c
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test() {
    stored_model::a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test(&MIXED, quiet)
        .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_too_quiet_to_judge_is_not_raised() {
    stored_model::a_burst_too_quiet_to_judge_is_not_raised(&MIXED, silent).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_open_hold_is_said_before_a_run_and_named_when_it_is_closed() {
    stored_model::every_open_hold_is_said_before_a_run_and_named_when_it_is_closed(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_stops_for_a_review_when_one_gauge_disagrees() {
    stored_model::compare_stops_for_a_review_when_one_gauge_disagrees(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_says_how_far_it_is_while_it_plays() {
    stored_model::a_burst_says_how_far_it_is_while_it_plays(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_ended_early_holds_for_a_person_and_stays_open() {
    stored_model::a_burst_ended_early_holds_for_a_person_and_stays_open(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_reached_in_a_burst_cuts_it_and_holds() {
    let limited = |c: &mut Value| c["limits"]["channels"] = stored_model::flat_limit(1, 1.0e-6);
    let words = "reached its limit at";
    stored_model::a_limit_reached_in_a_burst_cuts_it_and_holds(&MIXED, limited, 30.0, words).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_protection_in_a_burst_holds_the_next_run() {
    stored_model::a_protection_in_a_burst_holds_the_next_run(&MIXED).await;
}

/// Its own identification level put at full level on a tenth of the reference, a burst of the
/// model's drive has resonances over the test's abort line.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_abort_line_reached_in_a_burst_cuts_it_and_holds() {
    let limited = |c: &mut Value| {
        for k in 0..2 {
            c["parts"][0]["breakpoints"][k]["psd_g2_hz"] = json!(1e-5);
        }
        c["parts"][1]["amplitude_g"] = json!(0.01);
        c["control"]["max_lines_out"] = json!(1);
        c["control"]["pretest"]["level_db"] = json!(0);
    };
    let words = "reached the test's abort line";
    stored_model::a_limit_reached_in_a_burst_cuts_it_and_holds(&MIXED, limited, 60.0, words).await;
}

/// The same, with the second gauge a monitor.
static MONITORED: Kind = Kind {
    rows: stored_model::rows_with_a_monitor,
    ..MIXED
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
    stored_model::a_word_without_a_typed_name_is_refused(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_gauge_is_named_only_when_it_stands_apart_from_the_others() {
    stored_model::a_gauge_is_named_only_when_it_stands_apart_from_the_others(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_late_answer_makes_the_burst_no_longer_than_was_said() {
    stored_model::a_late_answer_makes_the_burst_no_longer_than_was_said(&MIXED).await;
}
