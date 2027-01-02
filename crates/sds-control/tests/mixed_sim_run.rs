//! Mixed Mode end to end on the simulator, through the protocol: a sine-on-random
//! run from start to completed with the floor first, a stop, an abort, a level
//! step by hand, a part switched off and on live, hold and resume, and a dropped
//! controller ending in the safe stop. Random-on-random and the combined test wait
//! on the core's narrowbands closed loop and are marked so.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::time::Duration;
use support::{assert_sent_by, logged, options, record_log, serve, Client};

const LONG: Duration = Duration::from_secs(240);

fn row(index: u32, role: &str, description: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": description,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": if units == "V" { 1000 } else { 100 },
        "range_max": if units == "V" { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn controller(c: &mut Client) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"),
                                             row(2, "drive", "Shaker")]}),
    )
    .await;
}

fn service(timeout: Duration) -> std::sync::Arc<Service> {
    paced(timeout, 0.0)
}

/// A service whose simulator runs `speed` times faster than the wall (0: unpaced).
fn paced(timeout: Duration, speed: f64) -> std::sync::Arc<Service> {
    Service::with_options(options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        speed,
        timeout,
        Duration::from_secs(5),
    ))
}

fn floor() -> Value {
    json!({"id": "floor", "kind": "floor",
           "breakpoints": [{"freq_hz": 20, "psd_g2_hz": 0.0005}, {"freq_hz": 1000, "slope_db_oct": 0}]})
}

fn tone(id: &str, hz: f64, g: f64) -> Value {
    json!({"id": id, "kind": "tone", "schedule": {"kind": "fixed", "freq_hz": hz}, "amplitude_g": g})
}

fn band(id: &str, schedule: Value) -> Value {
    json!({"id": id, "kind": "narrowband", "schedule": schedule, "level_g2_hz": 0.002, "width_hz": 20})
}

fn config(parts: Vec<Value>, schedule: Value) -> Value {
    json!({
        "title": "Simulated Mixed Mode",
        "parts": parts,
        "acquisition": {"fs_hz": 4096, "n_pts": 8192, "n_avg": 2, "tick_ms": 10},
        "schedule": schedule,
        "control": {"pretest": {"averages": 2}, "floor_settle_s": 10, "part_ramp_s": 1,
                    "level_ramp_s": 1, "shutdown_ramp_s": 1},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    })
}

fn auto(full_s: f64) -> Value {
    json!({"mode": "auto", "levels": [{"db": -6, "dwell_s": 2}, {"db": 0}], "full_level_s": full_s})
}

fn manual() -> Value {
    json!({"mode": "manual", "levels": [{"db": -6, "dwell_s": 0}, {"db": 0}], "full_level_s": 0})
}

/// Configure, start, proceed at the review hold; returns at the review's end.
async fn run_to_engaged(c: &mut Client, cfg: Value) {
    let r = c.ok("mixed.configure", json!({"config": cfg})).await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    c.ok("mixed.start", json!({})).await;
    wait_state(c, "review").await;
    c.ok("mixed.proceed", json!({})).await;
    wait_phase(c, "engaged").await;
}

async fn wait_state(c: &mut Client, state: &str) -> Value {
    let i = c
        .wait_for(&format!("mixed.state {state}"), LONG, |e| {
            e.topic() == "mixed.state" && e.data()["state"] == state
        })
        .await;
    c.events[i].data().clone()
}

async fn wait_phase(c: &mut Client, phase: &str) -> Value {
    let i = c
        .wait_for(&format!("mixed.state phase {phase}"), LONG, |e| {
            e.topic() == "mixed.state" && e.data()["phase"] == phase
        })
        .await;
    c.events[i].data().clone()
}

fn phases_seen(c: &Client) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    for e in c.of_topic("mixed.state") {
        let p = e.data()["phase"].as_str().unwrap_or("").to_owned();
        if out.last() != Some(&p) {
            out.push(p);
        }
    }
    out
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sine_on_random_runs_floor_first_to_completed() {
    // Paced, so the five-a-second live frames sample the run at full level.
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    // A second screen, on plots of its own.
    let mut o = Client::connect(addr).await;
    o.ok(
        "mixed.subscribe",
        json!({"plots": [
            {"id": "g", "quantity": "spectrogram", "channels": "control", "window_s": 10},
            {"id": "t", "quantity": "time", "channels": "control", "window_s": 2}]}),
    )
    .await;
    // Both read all the while, as screens do: a connection that answers no heartbeat is closed.
    tokio::join!(
        run_to_engaged(
            &mut c,
            config(vec![floor(), tone("t1", 160.0, 0.5)], auto(20.0)),
        ),
        wait_phase(&mut o, "engaged")
    );
    let (end, _) = tokio::join!(
        wait_state(&mut c, "finished"),
        wait_state(&mut o, "finished")
    );
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    // The ramp down the finished schedule starts takes the shutdown ramp (1 s
    // here), not the last chunk before the end.
    assert!(
        end["end"]["ramp_s"].as_f64().is_some_and(|r| r >= 0.9),
        "{end}"
    );
    // The end says the level the test ran at, not where the ramp down left it.
    assert_eq!(end["end"]["level_db"], 0, "{end}");
    let seen = phases_seen(&c);
    let at = |p: &str| seen.iter().position(|s| s == p);
    assert!(
        at("floor_only").is_some() && at("floor_only") < at("engaged"),
        "the floor comes first: {seen:?}"
    );
    // Every live frame is this run's; the tone is tracked at full level.
    let lives = c.of_topic("mixed.live");
    assert!(!lives.is_empty());
    assert!(lives.iter().all(|e| e.data()["run_id"] == "mixed-0001"));
    let at_full: Vec<f64> = lives
        .iter()
        .filter(|e| matches!(e.data()["phase"].as_str(), Some("engaged" | "full_level")))
        .filter_map(|e| {
            let p = e.data()["parts"]
                .as_array()?
                .iter()
                .find(|p| p["id"] == "t1")?;
            if p["settled"] == true {
                p["error_db"].as_f64()
            } else {
                None
            }
        })
        .collect();
    let last = (
        phases_seen(&c),
        lives
            .iter()
            .map(|e| {
                (
                    e.data()["parts_s"].clone(),
                    e.data()["level_db"].clone(),
                    e.data()["phase"].clone(),
                )
            })
            .collect::<Vec<_>>(),
    );
    assert!(!at_full.is_empty(), "no settled tone reading: {last:?}");
    let worst = at_full.iter().fold(0.0f64, |a, b| a.max(b.abs()));
    assert!(
        worst <= 1.5,
        "the settled tone within 1.5 dB: worst {worst}"
    );
    // The other screen's spectrogram stands highest at the tone, and its time plot covers the
    // seconds asked for.
    let data = o.of_topic("mixed.data");
    let e = data
        .iter()
        .rev()
        .find(|e| e.data()["phase"] == "full_level")
        .expect("a frame at full level");
    let g = support::Gram::of(e, "g");
    let (_, lo, hi) = g.peak(g.times.len() - 1);
    assert!(
        (lo - 2.0..=hi + 2.0).contains(&160.0),
        "the tone is at {lo} to {hi} Hz"
    );
    // the tone's 0.5 g peak over the floor's few hundredths of a g squared
    let ms = g.mean_square(g.times.len() - 1, 150.0, 170.0);
    assert!((0.09..0.18).contains(&ms), "{ms} g squared around the tone");
    assert_eq!(g.view["value"]["label"], "PSD");
    let (t, _) = support::first_series(e, "t");
    let long = t.last().unwrap() - t[0];
    assert!((1.98..=2.0).contains(&long), "{long} s of time");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_auto_ladder_reaches_full_level() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(vec![floor(), tone("t1", 160.0, 0.5)], auto(10.0)),
    )
    .await;
    let full = wait_phase(&mut c, "full_level").await;
    assert_eq!(full["level_db"], 0, "{full}");
    // The time at full level counts up and what is left counts down, while the
    // run is at full level.
    let i = c
        .wait_for("time at full level", LONG, |e| {
            e.topic() == "mixed.state"
                && e.data()["phase"] == "full_level"
                && e.data()["at_level_s"].as_f64().is_some_and(|t| t >= 2.0)
        })
        .await;
    let at = c.events[i].data().clone();
    let (done, left) = (
        at["at_level_s"].as_f64().unwrap(),
        at["remaining_at_level_s"]
            .as_f64()
            .expect("what is left at full level"),
    );
    assert!(
        (done + left - 10.0).abs() < 1e-6,
        "{done} s done and {left} s left of 10 s"
    );
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_ramps_every_part_down_and_ends_operator_stop() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(vec![floor(), tone("t1", 160.0, 0.5)], auto(60.0)),
    )
    .await;
    c.ok("mixed.stop", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    assert!(end["end"]["ramp_s"].as_f64().is_some(), "{end}");
    // The proceed and the stop name the seat holder who sent them.
    let log = record_log(&end).await;
    let proceed = logged(&log, "action", "proceed");
    assert_eq!(
        proceed["text"], "Shell (controller) reviewed the identification and proceeded",
        "{proceed}"
    );
    assert_eq!(proceed["data"]["by"], "Shell (controller)", "{proceed}");
    let last = logged(&log, "outcome", "operator_stop");
    assert_eq!(last["data"]["by"], "Shell (controller)", "{last}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_abort_ends_operator_abort_without_the_ramp() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(vec![floor(), tone("t1", 160.0, 0.5)], auto(60.0)),
    )
    .await;
    // Any screen may abort.
    obs.ok("mixed.abort", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_abort", "{end}");
    assert!(end["end"]["ramp_s"].is_null(), "{end}");
}

/// Start a run whose control channel is `control`, and give its end: it never reaches
/// the review.
async fn end_while_identifying(control: Value) -> Value {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [control, row(2, "drive", "Shaker")]}),
    )
    .await;
    let cfg = config(vec![floor(), tone("t1", 160.0, 0.5)], auto(5.0));
    c.ok("mixed.configure", json!({"config": cfg})).await;
    c.ok("mixed.start", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    end["end"].clone()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_kinematic_stop_while_identifying_names_its_trip() {
    let mut control = row(1, "control", "Control");
    control["abort"]["velocity_ips"] = json!(0.001);
    let end = end_while_identifying(control).await;
    assert_eq!(end["trip"]["kind"], "kinematic", "{end}");
    assert_eq!(end["trip"]["channel"], 1, "{end}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_input_overload_while_identifying_ends_as_the_overload() {
    let mut control = row(1, "control", "Control");
    control["range_max"] = json!(0.02);
    let end = end_while_identifying(control).await;
    assert_eq!(end["trip"]["kind"], "overload", "{end}");
    assert_eq!(end["trip"]["channel"], 1, "{end}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_level_hold_and_a_part_switched_live_reach_the_core() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(
            vec![floor(), tone("t1", 160.0, 0.5), tone("t2", 320.0, 0.25)],
            manual(),
        ),
    )
    .await;
    let r = c.ok("mixed.level", json!({"to_db": 0})).await;
    assert_eq!(r["level_db"], 0);
    assert_eq!(
        c.refused("mixed.level", json!({"to_db": -3})).await["reason"],
        "not_a_rung"
    );
    let s = c.ok("mixed.hold", json!({})).await;
    assert_eq!(s["held"], true, "{s}");
    // Asking for the hold the run is in answers with it, unchanged.
    let s = c.ok("mixed.hold", json!({})).await;
    assert_eq!(s["held"], true, "{s}");
    let s = c.ok("mixed.resume", json!({})).await;
    assert_eq!(s["held"], false, "{s}");
    let s = c.ok("mixed.resume", json!({})).await;
    assert_eq!(s["held"], false, "{s}");
    let r = c.ok("mixed.part", json!({"id": "t2", "on": false})).await;
    assert_eq!(r, json!({"id": "t2", "on": false}));
    let i = c
        .wait_for("t2 off", LONG, |e| {
            e.topic() == "mixed.state"
                && e.data()["parts"]
                    .as_array()
                    .and_then(|ps| ps.iter().find(|p| p["id"] == "t2"))
                    .is_some_and(|p| p["on"] == false)
        })
        .await;
    assert!(i > 0);
    // Asking for the state a part is in answers with it, unchanged.
    let r = c.ok("mixed.part", json!({"id": "t2", "on": false})).await;
    assert_eq!(r["on"], false);
    c.ok("mixed.part", json!({"id": "t2", "on": true})).await;
    let e = c
        .refused("mixed.adjust", json!({"key": "kp", "value": 0.4}))
        .await;
    assert_eq!(e["detail"]["why"], "not_live");
    let r = c
        .ok("mixed.adjust", json!({"key": "blend_w", "value": 0.6}))
        .await;
    assert_eq!(r["value"], 0.6);
    c.ok("mixed.mode", json!({"mode": "manual"})).await;
    c.ok("mixed.stop", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    let log = c.ok("mixed.log", json!({})).await;
    let parts: Vec<&str> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["kind"] == "part")
        .filter_map(|e| e["text"].as_str())
        .collect();
    assert!(
        parts.iter().any(|t| t.contains("t2") && t.contains("off")),
        "{parts:?}"
    );
    // One hold and one resume happened, and the log says so once each: the
    // second hold and the second resume changed nothing.
    let holds: Vec<&str> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|e| e["kind"] == "hold")
        .filter_map(|e| e["text"].as_str())
        .filter(|t| t.starts_with("progress "))
        .collect();
    assert_eq!(holds, ["progress held", "progress resumed"]);
    // Every command logged names the seat holder that sent it.
    let log = record_log(&end).await;
    assert_sent_by(
        &log,
        &[
            ("kind", "station"),
            ("action", "start"),
            ("action", "level"),
            ("action", "hold"),
            ("action", "resume"),
            ("action", "part"),
            ("action", "adjust"),
            ("action", "mode"),
        ],
        "Shell (controller)",
    );
}

/// Band `b1`'s row in a `mixed.state` event.
fn b1_row(e: &support::Event) -> Option<&Value> {
    if e.topic() != "mixed.state" {
        return None;
    }
    e.data()["parts"]
        .as_array()
        .and_then(|ps| ps.iter().find(|p| p["id"] == "b1"))
}

/// Whether the row shows the band switched on and playing, or switched off
/// and ramped out.
fn b1_is(row: &Value, on: bool) -> bool {
    let scale = row["scale"].as_f64().unwrap_or(f64::NAN);
    row["enabled"] == on && row["on"] == on && if on { scale > 0.0 } else { scale == 0.0 }
}

/// A floor and one fixed band, engaged, with the band playing.
async fn band_playing(c: &mut Client) {
    controller(c).await;
    run_to_engaged(
        c,
        config(
            vec![
                floor(),
                band("b1", json!({"kind": "fixed", "freq_hz": 300})),
            ],
            manual(),
        ),
    )
    .await;
    // The band comes in a second of station time after the loop engages.
    c.wait_for("b1 playing", LONG, |e| {
        b1_row(e).is_some_and(|r| b1_is(r, true))
    })
    .await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_band_switched_off_live_ramps_out_and_back() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    band_playing(&mut c).await;
    let r = c.ok("mixed.part", json!({"id": "b1", "on": false})).await;
    assert_eq!(r["on"], false);
    // Off: the row shows the switch and the band ramped all the way out. (A
    // row that shows the switch off cannot be from before the command.)
    let i = c
        .wait_for("b1 off and ramped out", LONG, |e| {
            b1_row(e).is_some_and(|r| b1_is(r, false))
        })
        .await;
    let off_at = c.events[i].at;
    let r = c.ok("mixed.part", json!({"id": "b1", "on": true})).await;
    assert_eq!(r["on"], true);
    // On again: an event read after the one that showed it off.
    c.wait_for("b1 on again", LONG, move |e| {
        e.at > off_at && b1_row(e).is_some_and(|r| b1_is(r, true))
    })
    .await;
    c.ok("mixed.stop", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
}

/// A part switched off and straight back on, the "on" reaching the run before
/// it has run a chunk on the "off".
///
/// The run takes up every command waiting for it before its next chunk, and the
/// status it shows is as new as its last chunk. So the "on" here is judged
/// while the status still shows the part on. Judged on that status it was
/// taken for nothing to do, the "off" then went through alone, and the part
/// stayed off with the client told it was on (the fault this test is for; it
/// showed on a loaded runner, where the run's thread is slow to its next
/// chunk). To hold the run's thread there, each "off" is followed by a train of
/// commands that change nothing (`mixed.mode` to the mode in force), on a
/// simulator paced so the train is waiting when the thread looks.
///
/// Mutation: in `part_cmd`, decide on the status row's `enabled` in place of
/// the core's `part_switch`.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_part_switched_off_and_straight_back_on_stays_on() {
    const TRAIN: usize = 800;
    let addr = serve(paced(Duration::from_secs(30), 4.0)).await;
    let mut c = Client::connect(addr).await;
    band_playing(&mut c).await;
    for cycle in 0..4 {
        let off = c.send("mixed.part", json!({"id": "b1", "on": false})).await;
        for _ in 0..TRAIN {
            c.send("mixed.mode", json!({"mode": "manual"})).await;
        }
        let r = c
            .answer(off, Duration::from_secs(60))
            .await
            .expect("the switch-off is answered");
        assert_eq!(r["result"]["on"], false, "{r}");
        // Strictly after the "off" was answered.
        let r = c.ok("mixed.part", json!({"id": "b1", "on": true})).await;
        assert_eq!(r["on"], true);
        // Three seconds of station time on (the part ramp is one), the band is
        // on and at its level.
        let t0 = c.ok("mixed.state", json!({})).await["t_s"]
            .as_f64()
            .expect("station time");
        let row = loop {
            let s = c.ok("mixed.state", json!({})).await;
            assert_eq!(s["state"], "running", "cycle {cycle}: {s}");
            if s["t_s"].as_f64().is_some_and(|t| t >= t0 + 3.0) {
                let parts = s["parts"].as_array().expect("parts").clone();
                break parts.into_iter().find(|p| p["id"] == "b1").expect("b1");
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
        };
        assert!(
            row["enabled"] == true && row["on"] == true && row["scale"].as_f64() == Some(1.0),
            "cycle {cycle}: switched off and straight back on, the band is left enabled {} on {} \
             at scale {}",
            row["enabled"],
            row["on"],
            row["scale"]
        );
    }
    c.ok("mixed.stop", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_random_parts_rms_abort_trips_and_names_no_part() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config(vec![floor(), tone("t1", 160.0, 0.5)], auto(20.0));
    cfg["control"]["drive_ceiling_vrms"] = json!(0.02);
    cfg["control"]["drive_abort_vrms"] = json!(0.02);
    run_to_engaged_or_end(&mut c, cfg).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    assert_eq!(end["end"]["trip"]["kind"], "random_vrms", "{end}");
    assert!(end["end"]["trip"]["part"].is_null(), "{end}");
}

/// As [`run_to_engaged`], but the run may end before it engages.
async fn run_to_engaged_or_end(c: &mut Client, cfg: Value) {
    let r = c.ok("mixed.configure", json!({"config": cfg})).await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    c.ok("mixed.start", json!({})).await;
    wait_state(c, "review").await;
    c.ok("mixed.proceed", json!({})).await;
}

/// The run folder is the one record: the state names it from arm on, and the
/// controller's own capture is never started, so no run leaves a recording of the
/// old kind (its `law_ticks.bin`, written on the pump thread). Red if the run thread
/// still started it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_mixed_run_records_to_its_run_folder_and_not_to_the_old_capture() {
    let opts = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let root = opts.records_root();
    let addr = serve(Service::with_options(opts)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(vec![floor(), tone("t1", 160.0, 0.5)], auto(4.0)),
    )
    .await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let folder = std::path::PathBuf::from(end["record"]["folder"].as_str().unwrap());
    assert!(folder.starts_with(&root), "{folder:?} under {root:?}");
    assert!(folder.join("run.json").is_file(), "{folder:?}");
    let log = c.ok("mixed.log", json!({})).await;
    assert!(
        !log["entries"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e["text"].as_str().unwrap_or("").starts_with("recording to")),
        "{log}"
    );
    fn any_law_ticks(dir: &std::path::Path) -> bool {
        std::fs::read_dir(dir)
            .into_iter()
            .flatten()
            .flatten()
            .any(|e| {
                let p = e.path();
                p.file_name().is_some_and(|n| n == "law_ticks.bin")
                    || (p.is_dir() && any_law_ticks(&p))
            })
    }
    assert!(
        !any_law_ticks(&root),
        "a recording of the old kind under {root:?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_dropped_controller_ends_in_the_safe_stop() {
    let addr = serve(service(Duration::from_secs(2))).await;
    let mut obs = Client::connect(addr).await;
    {
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        run_to_engaged(
            &mut c,
            config(vec![floor(), tone("t1", 160.0, 0.5)], manual()),
        )
        .await;
    }
    let i = obs
        .wait_for("the safe stop", LONG, |e| {
            e.topic() == "mixed.state" && e.data()["state"] == "finished"
        })
        .await;
    assert_eq!(obs.events[i].data()["end"]["outcome"], "safe_stop");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn random_on_random_runs_to_completed() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(
            vec![
                floor(),
                band("b1", json!({"kind": "fixed", "freq_hz": 300})),
            ],
            auto(6.0),
        ),
    )
    .await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_combined_test_runs_to_completed() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(
            vec![
                floor(),
                tone("t1", 160.0, 0.5),
                band(
                    "b1",
                    json!({"kind": "sweep", "band_hz": [400, 600],
                           "rate": {"law": "linear", "hz_per_s": 10}, "end": null}),
                ),
            ],
            auto(6.0),
        ),
    )
    .await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
}

/// At a level below full, the composite's reference is the reference at that
/// level (the level the Control view's reference is drawn at), and every
/// enabled input, a monitor too, has an rms in the live frame.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_total_reference_is_at_the_level_and_every_input_has_its_rms() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"),
                                             row(2, "drive", "Shaker"),
                                             row(3, "monitor", "Fixture")]}),
    )
    .await;
    let r = c
        .ok(
            "mixed.configure",
            json!({"config": config(vec![floor(), tone("t1", 160.0, 0.5)], manual())}),
        )
        .await;
    let full = r["state"]["total"]["reference_rms_g"]
        .as_f64()
        .expect("full-level reference");
    c.ok("mixed.start", json!({})).await;
    wait_state(&mut c, "review").await;
    c.ok("mixed.proceed", json!({})).await;
    wait_phase(&mut c, "engaged").await;
    c.pump(Duration::from_secs(3)).await;
    let lives = c.of_topic("mixed.live");
    let last = lives
        .iter()
        .rev()
        .map(|e| e.data())
        .find(|d| d["phase"] == "engaged" && d["level_db"] == -6)
        .expect("a live frame at -6 dB");
    let at = last["total"]["reference_rms_g"].as_f64().unwrap();
    let want = full * 10f64.powf(-6.0 / 20.0);
    assert!(
        (at / want - 1.0).abs() < 2e-3,
        "reference {at} at -6 dB, want {want} (full {full})"
    );
    let chans = last["channels"].as_array().unwrap();
    assert_eq!(chans.len(), 2, "{chans:?}");
    for ch in chans {
        assert!(ch["rms"].as_f64().is_some_and(|x| x > 0.0), "no rms: {ch}");
    }
    c.ok("mixed.abort", json!({})).await;
}

/// The flow's sine-on-random test, a standing tone and a tone sweeping up
/// from where the plant's gain climbs, with the shell's acquisition, ramps and
/// tone law settings, through the ladder to completed. Before the tone held
/// its feed-forward until its reading was usable, the sweep carried the drive
/// 0.7 dB off it by the handoff and the servo ramped through that at its rate
/// cap into the tone's abort.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_swept_tone_on_the_floor_runs_to_completed() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let tones = json!({"alarm_db": [1.5, 1.5], "abort_db": [3, 3]});
    let mut fixed = tone("t1", 120.0, 0.3);
    let mut swept = json!({"id": "t2", "kind": "tone", "amplitude_g": 0.3,
           "schedule": {"kind": "sweep", "band_hz": [400, 600],
                        "rate": {"law": "log", "oct_per_min": 1}, "end": null}});
    for t in [&mut fixed, &mut swept] {
        t["alarm_db"] = tones["alarm_db"].clone();
        t["abort_db"] = tones["abort_db"].clone();
    }
    let mut cfg = config(
        vec![
            json!({"id": "floor", "kind": "floor",
                   "breakpoints": [{"freq_hz": 20, "psd_g2_hz": 1e-4}, {"freq_hz": 2000, "psd_g2_hz": 1e-4}]}),
            fixed,
            swept,
        ],
        json!({"mode": "auto", "levels": [{"db": -12, "dwell_s": 5}, {"db": -6, "dwell_s": 5}, {"db": 0}],
               "full_level_s": 15}),
    );
    cfg["acquisition"] = json!({"fs_hz": 8192, "n_pts": 16384, "n_avg": 4, "tick_ms": 10});
    cfg["control"]["part_ramp_s"] = json!(3);
    cfg["control"]["floor_settle_s"] = json!(30);
    cfg["control"]["law"] = json!({"tones": {"id": "servo_blend", "params": {
        "blend_w": 0.5, "compression": "custom", "ki": 0.5, "max_rate_db_per_s": 20, "kp": 0.3}}});
    run_to_engaged(&mut c, cfg).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
}

/// Every spectrum of a live frame carries the floor's band's lines only, as
/// Random's frames do: the floor here is 20 to 1000 Hz on 0.5 Hz lines, so the
/// views' lines run from 20 Hz to 1000 Hz, not over the whole 2048 Hz grid.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_live_spectra_carry_the_floor_bands_lines_only() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_to_engaged(
        &mut c,
        config(vec![floor(), tone("t1", 160.0, 0.5)], manual()),
    )
    .await;
    c.pump(Duration::from_secs(2)).await;
    let live = c
        .of_topic("mixed.live")
        .into_iter()
        .rev()
        .find(|e| e.data()["phase"] == "engaged")
        .expect("a live frame engaged");
    let decoded = live.decoded.as_ref().expect("a binary frame");
    let mut spectra = 0;
    for view in live.data()["views"].as_array().unwrap() {
        if view["view"] != "spectrum" {
            continue;
        }
        for s in view["series"].as_array().unwrap() {
            let x = decoded.array(&s["x"]).unwrap().to_f64();
            let edges = decoded.array(&s["edges"]).unwrap().to_f64();
            assert_eq!(edges.len(), x.len() + 1);
            assert!(
                (x[0] - 20.0).abs() < 1e-9 && (x[x.len() - 1] - 1000.0).abs() < 1e-9,
                "{} {}: {} to {} Hz over {} lines",
                view["title"],
                s["name"],
                x[0],
                x[x.len() - 1],
                x.len()
            );
            spectra += 1;
        }
    }
    assert!(spectra >= 3, "{spectra} series");
    c.ok("mixed.abort", json!({})).await;
}

/// What a moving part's row says while the run is engaged: a follower names the
/// part it follows and its ratio, moves in its leader's direction, and states its
/// own rate in its leader's law (a linear leader's Hz/s times the ratio; a log
/// leader's octaves per minute unchanged), the other rate null; a band sweeping
/// with its width a share of its center states its rate in its own law's field;
/// a band's drive is null (the core reports none for it), not 0.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_moving_rows_name_their_leader_and_their_own_rate() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut lin = json!({"id": "t1", "kind": "tone", "amplitude_g": 0.3,
        "schedule": {"kind": "sweep", "band_hz": [100, 140],
                     "rate": {"law": "linear", "hz_per_s": 2}, "end": null}});
    lin["name"] = json!("Lead");
    let follow = |id: &str, of: &str, ratio: f64| {
        json!({"id": id, "kind": "tone", "amplitude_g": 0.1,
               "schedule": {"kind": "follow", "of": of, "ratio": ratio}})
    };
    let share = json!({"id": "b1", "kind": "narrowband", "level_g2_hz": 0.002, "width_share": 0.05,
        "schedule": {"kind": "sweep", "band_hz": [500, 800],
                     "rate": {"law": "log", "oct_per_min": 1}, "end": null}});
    run_to_engaged(
        &mut c,
        config(
            vec![
                floor(),
                lin,
                follow("t2", "t1", 2.0),
                share,
                follow("t3", "b1", 1.2),
            ],
            manual(),
        ),
    )
    .await;
    c.pump(Duration::from_millis(600)).await;
    let frame = c
        .of_topic("mixed.live")
        .into_iter()
        .rev()
        .map(|e| e.data().clone())
        .find(|d| d["phase"] == "engaged")
        .expect("an engaged live frame");
    let row = |id: &str| {
        frame["parts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["id"] == id)
            .unwrap()
            .clone()
    };
    let (t1, t2, b1, t3) = (row("t1"), row("t2"), row("b1"), row("t3"));
    assert_eq!(t1["follows"], Value::Null);
    assert_eq!(t1["direction"], "up", "{t1}");
    assert_eq!(t1["rate_hz_per_s"], 2.0, "{t1}");
    assert_eq!(t1["rate_oct_per_min"], Value::Null);
    assert_eq!(t2["follows"], json!({"of": "t1", "ratio": 2}), "{t2}");
    assert_eq!(t2["direction"], "up", "{t2}");
    assert_eq!(t2["rate_hz_per_s"], 4.0, "{t2}");
    assert_eq!(t2["rate_oct_per_min"], Value::Null, "{t2}");
    assert_eq!(b1["direction"], "up", "{b1}");
    assert_eq!(b1["rate_oct_per_min"], 1.0, "{b1}");
    assert_eq!(b1["rate_hz_per_s"], Value::Null, "{b1}");
    assert_eq!(b1["drive_vrms"], Value::Null, "{b1}");
    assert_eq!(t3["follows"], json!({"of": "b1", "ratio": 1.2}), "{t3}");
    assert_eq!(t3["direction"], "up", "{t3}");
    assert_eq!(t3["rate_oct_per_min"], 1.0, "{t3}");
    assert_eq!(t3["rate_hz_per_s"], Value::Null, "{t3}");
    c.ok("mixed.abort", json!({})).await;
}

/// A tone's abort states what the tone measured and the limit it crossed, not
/// only its error: a swept tone with an abort band far tighter than the servo
/// holds trips, and the end's trip carries `measured_g` and `limit_g` that agree
/// with its judged `error_db` and its judged (widened) abort band.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_tone_trip_states_its_measured_value_and_its_limit() {
    let addr = serve(service(Duration::from_secs(30))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let tight = json!({"id": "t1", "kind": "tone", "amplitude_g": 0.3,
        "alarm_db": [0.05, 0.05], "abort_db": [0.1, 0.1],
        "schedule": {"kind": "sweep", "band_hz": [100, 400],
                     "rate": {"law": "log", "oct_per_min": 2}, "end": null}});
    run_to_engaged(&mut c, config(vec![floor(), tight], manual())).await;
    let end = wait_state(&mut c, "finished").await;
    let trip = &end["end"]["trip"];
    assert_eq!(trip["kind"], "abort_band", "{end}");
    let e = trip["error_db"].as_f64().unwrap();
    let m = trip["measured_g"].as_f64().expect("measured_g");
    let l = trip["limit_g"].as_f64().expect("limit_g");
    // The limit is the tone's judged abort band on that side (its own 0.1 dB,
    // or widened to its reading's scatter), as the row states it; measured over
    // limit is the judged error beyond it.
    let row = end["parts"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == "t1")
        .unwrap()
        .clone();
    let band = row["judged_abort_db"].as_array().expect("judged band");
    let side = if e >= 0.0 {
        band[1].as_f64().unwrap()
    } else {
        band[0].as_f64().unwrap()
    };
    assert!(side >= 0.1, "{row}");
    let beyond = 20.0 * (m / l).log10();
    assert!(
        (beyond - (e - side.copysign(e))).abs() < 0.02,
        "{trip}: {beyond} dB beyond the limit, band {side}"
    );
}

/// A limit profile on the control channel is accepted, as Random accepts it
/// (Mixed Mode's limit rows are Random's), the run with it engages and the
/// channel's response view draws its Limit; a
/// subscription made before the run starts is accepted and its data flows once
/// the run streams.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_takes_a_limit_on_the_control_channel_and_an_early_subscription() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sub = c
        .ok(
            "mixed.subscribe",
            json!({"rate_hz": 2, "plots": [{"id": "ctl", "quantity": "control"},
                                            {"id": "lim", "quantity": "response", "channels": "limited"}]}),
        )
        .await;
    assert_eq!(sub["default"], false, "{sub}");
    let mut cfg = config(vec![floor(), tone("t1", 160.0, 0.5)], manual());
    cfg["limits"]["channels"] = json!([{"channel": 1, "kind": "response",
        "rows": [{"freq_hz": 20, "ceiling": 1.0}, {"freq_hz": 1000, "ceiling": 1.0}]}]);
    let r = c.ok("mixed.configure", json!({"config": cfg})).await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    assert!(
        !r["warnings"]
            .as_array()
            .unwrap()
            .iter()
            .any(|w| w["reason"] == "limit_on_control_channel"),
        "{r}"
    );
    c.ok("mixed.start", json!({})).await;
    wait_state(&mut c, "review").await;
    c.ok("mixed.proceed", json!({})).await;
    wait_phase(&mut c, "engaged").await;
    // The limited control channel's response view carries its Limit, the
    // ceiling stepped on the band's lines its rows cover.
    let i = c
        .wait_for("mixed.data with a response", LONG, |e| {
            e.topic() == "mixed.data"
                && e.data()["plots"][1]["views"][0]["series"]
                    .as_array()
                    .is_some_and(|v| !v.is_empty())
        })
        .await;
    let e = &c.events[i];
    let plot = &e.data()["plots"][1];
    assert_eq!(plot["channels"], json!([1]), "{plot}");
    let view = &plot["views"][0];
    let limit = view["series"]
        .as_array()
        .unwrap()
        .iter()
        .find(|s| s["name"] == "Limit")
        .unwrap_or_else(|| panic!("no Limit series: {view}"));
    assert_eq!(limit["role"], "limit");
    let d = e.decoded.as_ref().unwrap();
    let x = d.array(&limit["x"]).unwrap().to_f64();
    let y = d.array(&limit["y"]).unwrap().to_f64();
    let edges = d.array(&limit["edges"]).unwrap().to_f64();
    assert_eq!(edges.len(), x.len() + 1);
    assert!((x[0] - 20.0).abs() < 1e-9 && (x[x.len() - 1] - 1000.0).abs() < 1e-9);
    // Flat, and drawn at the level the run is at: 1.0 at full level.
    assert!(y.iter().all(|c| (c / y[0] - 1.0).abs() < 1e-9));
    assert!(
        y[0] > 0.0 && y[0] <= 1.0 + 1e-9,
        "the limit drawn: {}",
        y[0]
    );
    c.ok("mixed.abort", json!({})).await;
}

/// While the floor plays alone a tone is not playing: its row reads `on` false
/// with its ramp scale 0, and in the Run reading it has no row; once the parts
/// come in it reads `on` true.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_a_part_waiting_for_the_floor_reads_off() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let r = c
        .ok(
            "mixed.configure",
            json!({"config": config(vec![floor(), tone("t1", 160.0, 0.5)], manual())}),
        )
        .await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    c.ok("mixed.start", json!({})).await;
    wait_state(&mut c, "review").await;
    c.ok("mixed.proceed", json!({})).await;
    let alone = wait_phase(&mut c, "floor_only").await;
    let row = |d: &Value, id: &str| {
        d["parts"]
            .as_array()
            .unwrap()
            .iter()
            .find(|p| p["id"] == id)
            .unwrap()
            .clone()
    };
    let t1 = row(&alone, "t1");
    assert_eq!(t1["scale"], 0, "{t1}");
    assert_eq!(t1["on"], false, "{t1}");
    assert_eq!(row(&alone, "floor")["on"], true, "{alone}");
    let engaged = wait_phase(&mut c, "engaged").await;
    c.pump(Duration::from_secs(2)).await;
    let live = c
        .of_topic("mixed.live")
        .into_iter()
        .rev()
        .map(|e| e.data().clone())
        .find(|d| d["phase"] == "engaged")
        .unwrap_or(engaged);
    let t1 = row(&live, "t1");
    assert_eq!(t1["on"], true, "{t1}");
    c.ok("mixed.abort", json!({})).await;
}

/// The `identification` and `coherence` views of one `mixed.data` frame, each
/// series' x and y, decoded.
fn identification_curves(e: &support::Event) -> Vec<(String, Vec<f64>, Vec<f64>)> {
    let d = e.decoded.as_ref().expect("a binary frame");
    let mut out = Vec::new();
    for plot in e.data()["plots"].as_array().unwrap() {
        for view in plot["views"].as_array().unwrap() {
            for s in view["series"].as_array().unwrap() {
                let x = d.array(&s["x"]).unwrap().to_f64();
                let y = d.array(&s["y"]).unwrap().to_f64();
                out.push((format!("{} {}", view["title"], s["name"]), x, y));
            }
        }
    }
    out
}

/// Once the identification is done its gain and coherence are drawn: at the
/// review hold, before the floor's loop engages, and after the run has ended,
/// each view carries its curve, an x for every y on the floor band's lines.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_identification_views_carry_their_curves_at_the_hold_and_after_the_run() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok(
        "mixed.subscribe",
        json!({"rate_hz": 4, "plots": [{"id": "id", "quantity": "identification"},
                                        {"id": "coh", "quantity": "coherence"}]}),
    )
    .await;
    let r = c
        .ok(
            "mixed.configure",
            json!({"config": config(vec![floor(), tone("t1", 160.0, 0.5)], auto(2.0))}),
        )
        .await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    c.ok("mixed.start", json!({})).await;
    wait_state(&mut c, "review").await;
    let drawn = |e: &support::Event| {
        e.topic() == "mixed.data"
            && e.data()["plots"]
                .as_array()
                .is_some_and(|p| p.iter().all(|p| !p["views"].as_array().unwrap().is_empty()))
    };
    let check = |stage: &str, curves: Vec<(String, Vec<f64>, Vec<f64>)>| {
        assert!(curves.len() >= 2, "{stage}: {} series", curves.len());
        for (name, x, y) in curves {
            assert!(
                !y.is_empty() && x.len() == y.len(),
                "{stage}: {name} draws no curve: {} x for {} y",
                x.len(),
                y.len()
            );
            assert!(
                (x[0] - 20.0).abs() < 1e-9 && (x[x.len() - 1] - 1000.0).abs() < 1e-9,
                "{stage}: {name} from {} to {} Hz",
                x[0],
                x[x.len() - 1]
            );
        }
    };
    let i = c
        .wait_for("identification views at the hold", LONG, |e| drawn(e))
        .await;
    check("at the hold", identification_curves(&c.events[i]));
    c.ok("mixed.proceed", json!({})).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    c.pump(Duration::from_secs(1)).await;
    let last = c
        .of_topic("mixed.data")
        .into_iter()
        .rev()
        .find(|e| drawn(e))
        .expect("identification views after the run");
    check("after the run", identification_curves(last));
}

/// The pre-run checks at the review hold include the summed drive's headroom:
/// the identification's prediction of the drive peak at full level against the
/// drive ceiling and the abort. Under a ceiling with room it is information; under
/// one the floor alone needs more than, a warning that names the abort, so the
/// person (or agent) at the review hold can stop before the run aborts itself.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_review_hold_states_the_summed_drives_headroom() {
    for (ceiling, abort, severity, says) in [
        (5.0, 8.0, "info", "under the drive ceiling"),
        (0.01, 0.02, "warning", "drive abort"),
    ] {
        let addr = serve(service(Duration::from_secs(30))).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let mut cfg = config(vec![floor(), tone("t1", 160.0, 0.5)], auto(2.0));
        cfg["limits"] = json!({"drive_vpk_ceiling": ceiling, "drive_vpk_abort": abort});
        c.ok("mixed.configure", json!({"config": cfg})).await;
        c.ok("mixed.start", json!({})).await;
        let st = wait_state(&mut c, "review").await;
        let checks = st["feasibility"]["checks"]
            .as_array()
            .cloned()
            .unwrap_or_default();
        let h = checks
            .iter()
            .find(|k| k["code"] == "drive_headroom")
            .unwrap_or_else(|| panic!("no drive_headroom at the review: {checks:?}"));
        assert_eq!(h["severity"], severity, "{h}");
        assert!(h["message"].as_str().unwrap().contains(says), "{h}");
        assert!(h["values"]["predicted"].as_f64().unwrap() > 0.0, "{h}");
        c.ok("mixed.stop", json!({})).await;
        wait_state(&mut c, "finished").await;
    }
}

/// A run whose only tone ends while the levels are still being climbed ends then, and
/// says it never reached full level. While the tone goes out its reading is empty: the
/// tracker's lag over a ramp going to nothing is no measurement.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_that_ends_before_full_level_says_so() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut t = tone("t1", 120.0, 0.5);
    t["schedule"]["end"] = json!({"seconds": 5});
    let mut schedule = auto(2.0);
    schedule["levels"][0]["dwell_s"] = json!(10);
    run_to_engaged(&mut c, config(vec![floor(), t], schedule)).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let words = end["end"]["message"].as_str().unwrap();
    assert!(words.contains("at -6 dB, before full level"), "{words}");
    assert!(!phases_seen(&c).contains(&"full_level".to_owned()));
    let mut read = 0;
    for e in c.events.iter().filter(|e| e.topic() == "mixed.live") {
        for p in e.data()["parts"].as_array().into_iter().flatten() {
            if p["id"] != "t1" {
                continue;
            }
            if let (Some(m), Some(r)) = (p["measured"].as_f64(), p["target"].as_f64()) {
                read += 1;
                assert!(m < 2.0 * r, "{m} g read where {r} g is asked: {p}");
            }
        }
    }
    assert!(read > 0, "the tone was read while it played");
}

/// A limit channel that holds part of the floor down: the control error plot shows that channel at
/// its limit in the floor's place, the floor about 0 dB on the rest, and each tone and narrowband
/// by its own error at its frequency.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_control_error_follows_an_active_limit_on_the_floor() {
    let schema = support::schema::Schema::load();
    let addr = serve(paced(Duration::from_secs(30), 20.0)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let t = c.ok("channels.get", json!({})).await;
    let mut rows = t["channels"].as_array().unwrap().clone();
    rows.push(row(3, "monitor", "Fixture"));
    c.ok(
        "channels.set",
        json!({"revision": t["revision"], "channels": rows}),
    )
    .await;
    c.ok(
        "mixed.subscribe",
        json!({"rate_hz": 2, "plots": [{"id": "err", "quantity": "control_error"}]}),
    )
    .await;
    let mut cfg = config(
        vec![
            floor(),
            tone("t1", 160.0, 0.5),
            band("n1", json!({"kind": "fixed", "freq_hz": 700})),
        ],
        auto(30.0),
    );
    cfg["limits"]["channels"] = json!([{"channel": 3, "kind": "response",
        "rows": [{"freq_hz": 300, "ceiling": 0.00025}, {"freq_hz": 400, "ceiling": 0.00025}]}]);
    run_to_engaged(&mut c, cfg).await;
    let end = wait_state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    // The identification said so beforehand.
    let said = &end["identification"]["limits"][0];
    assert_eq!(
        (&said["channel"], &said["description"]),
        (&json!(3), &json!("Fixture"))
    );
    assert_eq!(said["mark"], "limiting");
    let words = said["words"].as_str().unwrap();
    assert!(
        words.starts_with("Limit will be active from 300 to 400 Hz: "),
        "{words}"
    );
    schema.assert_valid(&end, Some("mixedState"));
    let data = c.of_topic("mixed.data");
    // The last frame with the limit active and both parts still playing: the parts end before
    // the floor does.
    let e = data
        .iter()
        .rfind(|e| {
            let view = &e.data()["plots"][0]["views"][0];
            let parts = view["series"]
                .as_array()
                .map_or(0, |all| all.iter().filter(|s| s["role"] == "other").count());
            view["regions"].is_array() && parts == 2
        })
        .expect("a frame with a limit active and both parts playing");
    schema.assert_valid(e.data(), Some("mixedData"));
    let dec = e.decoded.as_ref().unwrap();
    let view = &e.data()["plots"][0]["views"][0];
    let curve = |name: &str| -> (Vec<f64>, Vec<f64>) {
        let s = view["series"]
            .as_array()
            .unwrap()
            .iter()
            .find(|s| s["name"] == name)
            .unwrap_or_else(|| panic!("no {name}: {view}"));
        let of = |k: &str| dec.array(&s[k]).unwrap().to_f64();
        (of("x"), of("y"))
    };
    let (f, held) = curve("Active limit: Channel 3, Fixture");
    let (_, floor) = curve("Floor");
    let on: Vec<f64> = held.iter().copied().filter(|e| !e.is_nan()).collect();
    assert!(on.len() > 150, "{} lines", on.len());
    let mean = on.iter().sum::<f64>() / on.len() as f64;
    assert!(
        mean.abs() < 1.0,
        "the limit channel at its limit: {mean} dB"
    );
    for k in 0..f.len() {
        assert!(held[k].is_nan() || floor[k].is_nan(), "{} Hz", f[k]);
        assert!(
            held[k].is_nan() || (299.0..=401.0).contains(&f[k]),
            "{} Hz is clear of the limit",
            f[k]
        );
        if (690.0..=710.0).contains(&f[k]) || (f[k] - 160.0).abs() < 1.0 {
            assert!(
                floor[k].is_nan(),
                "{} Hz is a part's, not the floor's",
                f[k]
            );
        }
    }
    let clear: Vec<f64> = (0..f.len())
        .filter(|k| (450.0..650.0).contains(&f[*k]))
        .map(|k| floor[k])
        .collect();
    let mean = clear.iter().sum::<f64>() / clear.len() as f64;
    assert!(mean.abs() < 1.0, "the floor on target: {mean} dB");
    for (at, name) in [(160.0, "tone"), (700.0, "narrowband")] {
        let all = view["series"].as_array().unwrap();
        let (x, y) = all
            .iter()
            .filter(|s| s["role"] == "other")
            .map(|s| curve(s["name"].as_str().unwrap()))
            .find(|(x, _)| x == &[at])
            .unwrap_or_else(|| panic!("no bar for the {name}: {all:?}"));
        assert!(y[0].abs() < 2.0, "the {name} at {x:?}: {y:?}");
    }
    let labels: Vec<&str> = view["regions"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|r| r["label"].as_str())
        .collect();
    assert!(labels.contains(&"Ch 3 Limit Active"), "{labels:?}");
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there, and on at
/// the next level they end it. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn aborts_off_at_the_first_level_leave_the_abort_to_the_next() {
    for (off, past_first) in [(json!([]), false), (json!([-6]), true)] {
        let addr = serve(service(Duration::from_secs(30))).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let mut parts = vec![floor(), tone("t1", 200.0, 0.3)];
        parts[0]["alarm_db"] = json!([0.01, 0.01]);
        parts[0]["abort_db"] = json!([0.02, 0.02]);
        let mut schedule = auto(20.0);
        schedule["levels"][0]["dwell_s"] = json!(20);
        schedule["aborts_off_db"] = off;
        c.ok(
            "mixed.configure",
            json!({"config": config(parts, schedule)}),
        )
        .await;
        c.ok("mixed.start", json!({})).await;
        wait_state(&mut c, "review").await;
        c.ok("mixed.proceed", json!({})).await;
        let end = wait_state(&mut c, "finished").await;
        let at = support::ended_by_a_band(&end);
        assert_eq!(at > -5.9, past_first, "ended at {at} dB: {}", end["end"]);
    }
}

/// The identification's review, before the test drives, against what the run then does: with a
/// tone, a narrowband and the floor playing, each input's rms at full level is the one
/// predicted from all three together. The time history and the spectrogram are drawn while the
/// identification plays, and go on into the run.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_review_predicts_the_floor_the_band_and_the_tone_together() {
    let addr = serve(paced(Duration::from_secs(30), 8.0)).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let mut fixture = row(3, "monitor", "Fixture");
    fixture["abort"]["displacement_mil"] = json!(3.0);
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"),
                                             row(2, "drive", "Shaker"), fixture]}),
    )
    .await;
    // A second screen, on the System ID page's plots.
    let mut o = Client::connect(addr).await;
    o.ok(
        "mixed.subscribe",
        json!({"rate_hz": 5, "plots": [
            {"id": "g", "quantity": "spectrogram", "channels": "control", "window_s": 30},
            {"id": "t", "quantity": "time", "channels": "control", "window_s": 2}]}),
    )
    .await;
    let mut cfg = config(
        vec![
            floor(),
            tone("t1", 160.0, 0.5),
            band("b1", json!({"kind": "fixed", "freq_hz": 400})),
        ],
        auto(20.0),
    );
    // The displacement limit is there to be predicted, not to end the run.
    cfg["limits"]["kinematic_monitor"] = json!(true);
    cfg["limits"]["channels"] = json!([{"channel": 1, "kind": "response",
        "rows": [{"freq_hz": 20, "ceiling": 1.0}, {"freq_hz": 1000, "ceiling": 1.0}]}]);
    let r = c.ok("mixed.configure", json!({"config": cfg})).await;
    assert_eq!(r["state"]["state"], "configured", "{r}");
    c.ok("mixed.start", json!({})).await;
    let (st, _) = tokio::join!(wait_state(&mut c, "review"), wait_state(&mut o, "review"));

    let drawn = |e: &support::Event| {
        let plots = e.data()["plots"].as_array().unwrap();
        plots.iter().all(|p| {
            let views = p["views"].as_array().unwrap();
            views.iter().any(|v| v["series"] != json!([]))
        })
    };
    let during: Vec<_> = (o.of_topic("mixed.data").into_iter())
        .filter(|e| e.data()["phase"] == "sysid" && drawn(e))
        .collect();
    assert!(
        during.len() > 3,
        "{} frames drew the identification as it played",
        during.len()
    );
    let (_, y) = support::first_series(during.last().unwrap(), "t");
    assert!(y.iter().any(|v| *v != 0.0), "the samples are the article's");

    let review = &st["review"];
    let of = |channel: u64| {
        let rows = review["rows"].as_array().unwrap();
        (rows.iter().find(|r| r["channel"] == channel))
            .unwrap_or_else(|| panic!("no row {channel}: {review}"))
            .clone()
    };
    let said = |row: &Value| row["flags"].to_string();
    let (control, fixture) = (of(1), of(3));
    assert_eq!(review["level_db"], 0, "{review}");
    assert!(
        said(&control).contains("Limit will not be active"),
        "{review}"
    );
    assert!(said(&control).contains("never a tone"), "{review}");
    assert!(control["snr_db"].as_f64().unwrap() > 10.0, "{review}");
    assert_eq!(fixture["mark"], "abort", "{review}");
    assert!(said(&fixture).contains("3 mil abort limit"), "{review}");
    // The floor to 1000 Hz, the band over it and the tone: 0.49, 0.04 and 0.125 g squared.
    let rms = control["rms"].as_f64().unwrap();
    let asked = (0.0005 * 980.0 + 0.002 * 20.0 + 0.5f64.powi(2) / 2.0).sqrt();
    assert!((rms / asked - 1.0).abs() < 0.06, "{rms} g for {asked}");
    let drive = &review["drive"];
    assert!(drive["peak_v"].as_f64().unwrap() > 0.0, "{review}");
    c.ok("mixed.abort", json!({})).await;
    wait_state(&mut c, "finished").await;

    // The same test with nothing to end it, read at full level.
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [row(1, "control", "Control"),
                                             row(2, "drive", "Shaker"),
                                             row(3, "monitor", "Fixture")]}),
    )
    .await;
    c.events.clear();
    o.events.clear();
    tokio::join!(run_to_engaged(&mut c, cfg), wait_phase(&mut o, "engaged"));
    let st = c.ok("mixed.state", json!({})).await;
    let predicted = st["review"]["rows"].as_array().unwrap().clone();
    wait_phase(&mut c, "full_level").await;
    tokio::join!(
        c.pump(Duration::from_millis(2500)),
        o.pump(Duration::from_millis(2500))
    );
    let lives = c.of_topic("mixed.live");
    let full: Vec<_> = (lives.iter().map(|e| e.data()))
        .filter(|d| d["phase"] == "full_level")
        .collect();
    assert!(full.len() > 3, "{} frames at full level", full.len());
    // Once the last ramp is through.
    let full = &full[full.len() / 2..];
    for p in &predicted {
        let read: Vec<f64> = (full.iter())
            .filter_map(|d| {
                let all = d["channels"].as_array()?;
                let c = all.iter().find(|c| c["index"] == p["channel"])?;
                c["rms"].as_f64()
            })
            .collect();
        let mean = (read.iter().map(|x| x * x).sum::<f64>() / read.len() as f64).sqrt();
        let rms = p["rms"].as_f64().unwrap();
        println!("channel {}: {rms} g predicted, {mean} g read", p["channel"]);
        assert!((rms / mean - 1.0).abs() < 0.1, "{p}: {mean} g read");
    }
    // The history goes on from the identification's into the run's.
    let data = o.of_topic("mixed.data");
    let (ident, _) = (data.iter().rev())
        .find(|e| e.data()["phase"] == "sysid")
        .map(|e| support::first_series(e, "t"))
        .expect("the identification's history");
    let (t, _) = support::first_series(data.last().unwrap(), "t");
    assert!(t[0] > ident[0], "{} s after {} s", t[0], ident[0]);
    c.ok("mixed.abort", json!({})).await;
}
