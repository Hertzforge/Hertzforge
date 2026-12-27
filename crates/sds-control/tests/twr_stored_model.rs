//! A stored model in single-shaker time waveform replication over the protocol: the first
//! drive made from the model in place of the identification, against a run that identifies
//! from scratch; the same with the structure modified; what TWR's own lines ask of a model;
//! and every way a model, a check or an agent is refused.

mod support;

use hertzforge_hal_sim::plants::StandardPlant;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use support::record_log;
use support::stored_kinds::twr::*;
use support::stored_model::{
    self, identity, softening, start, start_and_check, structure_file, wait, Bench, Seated, BAND,
    FS, NPTS,
};

/// What a run came to: seconds of the station's clock from the start to the first play,
/// the peak of the drive it began on, V, and its plays.
struct Outcome {
    to_first_s: f64,
    seed_vpk: f64,
    plays: Vec<Value>,
    end: Value,
}

impl Outcome {
    /// The rms error of play `k`, %.
    fn pct(&self, k: usize) -> f64 {
        self.plays[k]["rms_error_pct"].as_f64().unwrap()
    }

    /// The first drive and the plays are those of a run that identified for itself. The
    /// first play's error is only gated: it takes in the lead before the record, where
    /// the structure still rings from the excitation, so it says more of that than of
    /// the drive.
    fn is_as_good_as(&self, scratch: &Outcome) {
        let ratio = self.seed_vpk / scratch.seed_vpk;
        assert!(
            (ratio - 1.0).abs() < 0.02,
            "the first drive is {ratio} of it"
        );
        assert_eq!(self.plays.len(), scratch.plays.len());
        for k in 1..self.plays.len() {
            assert!((self.pct(k) - scratch.pct(k)).abs() < 0.2, "play {k}");
        }
        assert!(self.plays.iter().all(|p| p["gated"] == true));
    }
}

async fn finish(c: &mut Seated) -> Outcome {
    let end = wait(c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let log = record_log(&end).await;
    let seeded = (log.iter())
        .find(|e| e["data"]["seeded"] == true)
        .expect("a first drive");
    let ready = (log.iter())
        .find(|e| e["data"]["to"] == "waiting")
        .expect("a run ready to play");
    let plays = c.done("plays", json!({})).await["plays"].clone();
    let plays = plays.as_array().unwrap().clone();
    Outcome {
        to_first_s: ready["frame"].as_f64().unwrap() / FS,
        seed_vpk: seeded["data"]["drive_vpk"].as_f64().unwrap(),
        plays,
        end,
    }
}

fn read(folder: &Path, file: &str) -> Value {
    serde_json::from_str(&std::fs::read_to_string(folder.join(file)).unwrap()).unwrap()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_unchanged_structure_goes_on_from_the_models_first_drive() {
    let b = Bench::new(&TWR, "same");
    let structure = b.original();
    let hash = b.store(&structure).await;

    // From scratch.
    let mut c = b.service(&structure).await;
    c.configure(at("auto")).await;
    c.done("start", json!({})).await;
    let scratch = finish(&mut c).await;
    assert!(scratch.end.get("model").is_none());
    drop(c);

    let mut c = b.service(&structure).await;
    c.configure(at("auto")).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    b.schema.assert_valid(&r, Some("mimoModelResult"));
    assert_eq!(r["model"]["identity"]["setup"], "same", "{r}");
    assert_eq!(r["model"]["held"], true);
    start(&mut c).await;
    // Neither of these gets past the hold.
    for (verb, params) in [("proceed", json!({})), ("level", json!({"delta_db": 6}))] {
        c.not_done(verb, params).await;
    }
    c.done("model.check", json!({})).await;
    let m = stored_model::reading(&mut c).await;
    let check = &m["checks"][0];
    assert_eq!(check["verdict"], "current", "{check}");
    assert!(check["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
    // A run that holds a model measured nothing to store.
    let to = json!({"path": b.dir.join("models/other"), "identity": identity("SN 1")});
    let e = c.not_done("model.store", to).await;
    assert_eq!(e["reason"], "model_held", "{e}");
    let step = finish(&mut c).await;
    let last = &step.end["model"];
    assert_eq!(last["mode_in_force"], "step", "{last}");
    assert_eq!(last["start_checks"], json!([]), "{last}");
    assert!(!c.sent("state").iter().any(|e| e.data()["phase"] == "sysid"));

    // The record of the run says the same, and names the burst's shots for what they are.
    let folder = PathBuf::from(step.end["record"]["folder"].as_str().unwrap());
    assert_eq!(
        read(&folder, "setup.json")["model"]["content_hash"],
        hash.as_str()
    );
    assert_eq!(read(&folder, "end.json")["model"]["checks"], last["checks"]);
    let side = read(&folder, "streams/inputs/stream.json");
    let shots = side["shots"].as_array().unwrap();
    let what: Vec<&str> = (shots.iter())
        .map(|s| s["what"].as_str().unwrap_or("none"))
        .collect();
    assert_eq!(
        what[..5],
        [
            "check_burst",
            "check_burst",
            "check_burst",
            "check_burst",
            "play"
        ]
    );
    let frf = read(&folder, "results/identification_frf.json");
    assert_eq!(frf["held_model"], hash.as_str(), "{frf}");
    b.assert_states(&c);

    for (name, run) in [("scratch", &scratch), ("step", &step)] {
        println!(
            "{name}: {:.2} s to the first play, its drive peaking at {} V",
            run.to_first_s, run.seed_vpk
        );
        for p in &run.plays {
            println!("  {} dB: {} %", p["level_db"], p["rms_error_pct"]);
        }
    }
    step.is_as_good_as(&scratch);
}

/// TWR's identification has lines of its own, which need not be the model's.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_is_read_onto_twrs_own_lines_or_refused() {
    let b = Bench::new(&TWR, "lines");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    let mut said = Vec::new();
    for (nfft, band) in [
        (NPTS, BAND),
        (2 * NPTS, BAND),
        (NPTS / 2, (BAND.0 + 8.0, BAND.1 - 8.0)),
        (NPTS / 2, BAND),
        (NPTS / 2, (BAND.0, BAND.1 + 8.0)),
    ] {
        c.configure(on_lines(nfft, band)).await;
        let ask = stored_model::preview_of(&b.load(&hash, "step"));
        let r = c.done("model.preview", ask).await;
        let step = r["preview"]["modes"]["step"].clone();
        println!("{nfft} points, {band:?} Hz: {step}");
        said.push(step);
    }
    // The model's own lines; lines between them, its resonances being wide enough; and
    // coarser ones, inside its band and to both ends of it.
    for step in &said[..4] {
        assert_eq!(step["allowed"], true, "{step}");
    }
    // Past the end of its band, the lines it lacks are named with what to change.
    let refused = &said[4]["refusal"];
    assert_eq!(refused["reason"], "model_incomplete_lines", "{refused}");
    let words = refused["message"].as_str().unwrap();
    assert!(words.contains("give the test a band"), "{words}");

    // Read between its lines, the model gives the first drive that identifying on those
    // lines gives.
    let mut runs = Vec::new();
    for load in [None, Some(b.load(&hash, "step"))] {
        let mut c = b.service(&structure).await;
        let mut cfg = on_lines(2 * NPTS, BAND);
        cfg["schedule"]["mode"] = json!("auto");
        c.configure(cfg).await;
        match load {
            None => {
                c.done("start", json!({})).await;
            }
            Some(load) => {
                c.done("model.load", load).await;
                let m = start_and_check(&mut c).await;
                assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
            }
        }
        let run = finish(&mut c).await;
        println!(
            "on half the line spacing: {:.2} % on the first play, {:.3} % on the second",
            run.pct(0),
            run.pct(1)
        );
        runs.push(run);
    }
    runs[1].is_as_good_as(&runs[0]);
}

/// A control that answers nothing: neither the burst nor its repeat can be read. Both are
/// written down, the run waits for a person, and a run that identifies for itself instead
/// finds no delay either and is held until a reset.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_that_cannot_be_read_is_written_down_and_waits_for_a_person() {
    let b = Bench::new(&TWR, "dead");
    let hash = b.store(&b.original()).await;
    let mut dead = softening(StandardPlant::Modal4x4.build(), 1.0);
    for m in &mut dead.modes {
        m.output_shape[0] = 0.0;
    }
    dead.residual.iter_mut().for_each(|r| *r = 0.0);
    dead.feedthrough = 0.0;
    let dead = structure_file(&b.dir, "dead", &dead);
    let mut c = b.service(&dead).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    c.done("model.check", json!({})).await;
    let held = wait(&mut c, "the second reading", |d| {
        d["state"] == "review" && d["model"]["checks"].as_array().unwrap().len() == 2
    })
    .await;
    let m = &held["model"];
    for check in m["checks"].as_array().unwrap() {
        assert_eq!(check["verdict"], "not_judged_burst", "{check}");
        assert!(check["exposure"]["seconds"].as_f64().unwrap() > 1.0);
        let words = check["message"].as_str().unwrap();
        assert!(words.contains("delay behind the drive"), "{words}");
    }
    assert_eq!(m["waiting"], "check", "{m}");
    assert_eq!(m["bursts"]["left"], 1, "{m}");
    assert_eq!(b.actions(), ["burst_repeated", "stopped_for_person"]);
    b.assert_states(&c);
    c.done("model.check", json!({})).await;
    let held = wait(&mut c, "the last reading", |d| {
        d["state"] == "review" && d["model"]["checks"].as_array().unwrap().len() == 3
    })
    .await;
    assert_eq!(held["model"]["waiting"], "identify", "{held}");
    let own = stored_model::signed("Let it identify");
    c.done("model.acknowledge", own).await;
    let held = wait(&mut c, "the test's own hold", |d| d["state"] == "held").await;
    assert_eq!(held["phase"], "coherence_hold", "{held}");
    let log = c.done("log", json!({})).await.to_string();
    assert!(log.contains("delay behind the drive is not known"), "{log}");
    drop(c);
    let mut c = b.service(&dead).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let last = &r["model"]["history"]["last"];
    assert_eq!(last["verdict"], "not_judged_burst", "{last}");
}

/// The test identifying on lines of its own.
fn on_lines(nfft: usize, band: (f64, f64)) -> Value {
    let mut c = config();
    c["identification"]["nfft"] = json!(nfft);
    c["identification"]["band_hz"] = json!([band.0, band.1]);
    c
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person() {
    stored_model::a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_changed_verdict_is_not_cleared_by_checking_again() {
    stored_model::a_changed_verdict_is_not_cleared_by_checking_again(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_burst_ends_the_run_and_uses_nothing() {
    stored_model::a_stop_during_the_check_burst_ends_the_run_and_uses_nothing(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_takes_its_own_time_on_the_simulator() {
    stored_model::a_burst_takes_its_own_time_on_the_simulator(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_is_refused_every_word_that_is_a_persons() {
    stored_model::an_agent_is_refused_every_word_that_is_a_persons(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_mode_identifies_and_uses_nothing_of_the_model() {
    stored_model::compare_mode_identifies_and_uses_nothing_of_the_model(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused() {
    stored_model::a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hardware_station_takes_no_model_in_place_of_an_identification() {
    stored_model::a_hardware_station_takes_no_model_in_place_of_an_identification(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_pays_for_one_check_between_two_runs() {
    stored_model::a_series_pays_for_one_check_between_two_runs(&TWR, auto).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_after_a_run_leaves_the_test_complete() {
    stored_model::a_stop_during_the_check_after_a_run_leaves_the_test_complete(&TWR, auto).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_person_may_let_a_run_with_no_bursts_left_identify() {
    stored_model::a_person_may_let_a_run_with_no_bursts_left_identify(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it() {
    stored_model::a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it(
        &TWR, auto,
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn many_small_drifts_add_up_to_a_change() {
    // Steps a little larger than the other modules': the check burst of this one is noisier, and
    // no refresh is made of a drift that leaves a band noise alone could make.
    stored_model::many_small_drifts_add_up_to_a_change(&TWR, auto, 0.997).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_load_that_names_no_mode_costs_no_time() {
    stored_model::a_load_that_names_no_mode_costs_no_time(&TWR, "compare").await;
}

/// A run without a model counts too: the session knows the station has driven.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_plain_run_between_two_tests_ends_what_a_check_said() {
    let b = Bench::new(&TWR, "between");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let load = stored_model::with_after(b.load(&hash, "step"), true);
    let mut c = b.service(&structure).await;
    for plain in [false, true] {
        c.configure(auto()).await;
        if !plain {
            c.done("model.load", load.clone()).await;
        }
        c.events.clear();
        if plain {
            c.done("start", json!({})).await;
        } else {
            start(&mut c).await;
            c.done("model.check", json!({})).await;
        }
        let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], "completed", "{end}");
    }
    c.configure(auto()).await;
    c.done("model.load", load).await;
    c.events.clear();
    start(&mut c).await;
    let e = c.not_done("model.check", json!({"recent": true})).await;
    assert_eq!(e["reason"], "no_recent_check", "{e}");
    assert!(e["message"].as_str().unwrap().contains("driven"), "{e}");
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}

/// A test far under the noise: its peak is a millionth of a g.
fn silent() -> Value {
    let mut c = config();
    c["schedule"]["levels_db"] = json!([-60]);
    c
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test() {
    stored_model::a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test(&TWR, config)
        .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_too_quiet_to_judge_is_not_raised() {
    stored_model::a_burst_too_quiet_to_judge_is_not_raised(&TWR, silent).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_open_hold_is_said_before_a_run_and_named_when_it_is_closed() {
    stored_model::every_open_hold_is_said_before_a_run_and_named_when_it_is_closed(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_says_how_far_it_is_while_it_plays() {
    stored_model::a_burst_says_how_far_it_is_while_it_plays(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_ended_early_holds_for_a_person_and_stays_open() {
    stored_model::a_burst_ended_early_holds_for_a_person_and_stays_open(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_reached_in_a_burst_cuts_it_and_holds() {
    let limited = |c: &mut Value| {
        c["limits"]["response_rms_limit"] = json!(0.1);
    };
    let words = "reached the test's response limit";
    stored_model::a_limit_reached_in_a_burst_cuts_it_and_holds(&TWR, limited, 30.0, words).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_protection_in_a_burst_holds_the_next_run() {
    stored_model::a_protection_in_a_burst_holds_the_next_run(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_monitor_that_changed_is_named_and_holds() {
    stored_model::a_monitor_that_changed_is_named_and_holds(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_monitor_the_model_does_not_hold_is_said_to_be_unchecked() {
    stored_model::a_monitor_the_model_does_not_hold_is_said_to_be_unchecked(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_word_without_a_typed_name_is_refused() {
    stored_model::a_word_without_a_typed_name_is_refused(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_gauge_is_named_only_when_it_stands_apart_from_the_others() {
    stored_model::a_gauge_is_named_only_when_it_stands_apart_from_the_others(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_late_answer_makes_the_burst_no_longer_than_was_said() {
    stored_model::a_late_answer_makes_the_burst_no_longer_than_was_said(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_holds_for_a_person_when_one_gauge_disagrees() {
    stored_model::compare_holds_for_a_person_when_one_gauge_disagrees(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_beside_a_decided_burst_leaves_its_hold() {
    stored_model::a_stop_beside_a_decided_burst_leaves_its_hold(&TWR, auto).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_is_answered_while_another_service_has_the_register() {
    stored_model::a_stop_is_answered_while_another_service_has_the_register(&TWR, auto).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_end_says_that_only_the_register_failed() {
    stored_model::the_end_says_that_only_the_register_failed(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_overload_cuts_a_burst_as_fast_as_the_tests_own_identification() {
    stored_model::a_protection_cuts_a_burst_as_fast_as_the_tests_own_identification(
        &TWR,
        1.0e4,
        |_| {},
    )
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_ends_a_rise_and_a_review() {
    stored_model::a_stop_ends_a_rise_and_a_review(&TWR).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_preview_says_that_the_table_changed_since() {
    stored_model::a_preview_says_that_the_table_changed_since(&TWR).await;
}
