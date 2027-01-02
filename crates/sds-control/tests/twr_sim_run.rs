//! TWR end to end through the wire on the controller's own service: the real
//! `TwrService`, unpaced, on the control service's simulated station, through a
//! loopback WebSocket client (the plan's sim-1 to sim-7 and sim-9; sim-8, the
//! exclusion, is `twr_protocol.rs`'s). Judged on the service's own stamps (`t_s`,
//! `start_frame`, `end.at_s`), never on when a frame arrived.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::Duration;
use support::schema::Schema;
use support::{assert_sent_by, logged, options, record_log, serve, Client};

const LONG: Duration = Duration::from_secs(120);

fn opts(speed: f64, timeout: Duration) -> ServiceOptions {
    let mut o = options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        speed,
        timeout,
        Duration::from_secs(5),
    );
    // The controller's own TWR service, not the simulated engine.
    o.twr_engine = None;
    o
}

fn row(index: u32, role: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": role,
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
        json!({"revision": rev, "channels": [row(1, "control"), row(2, "drive")]}),
    )
    .await;
}

/// A field-like reference: three decaying tones over a low floor, 1 s at 12800 Hz.
async fn import(c: &mut Client) -> Value {
    let fs = 12_800.0;
    let mut text = String::new();
    for i in 0..12_800 {
        let t = i as f64 / fs;
        let tone = |f: f64, tau: f64, a: f64| {
            a * (-t / tau).exp() * (2.0 * std::f64::consts::PI * f * t).sin()
        };
        let v = tone(150.0, 0.3, 0.4) + tone(420.0, 0.2, 0.3) + tone(900.0, 0.1, 0.2);
        text.push_str(&format!("{v}\n"));
    }
    c.ok(
        "twr.reference.import",
        json!({"text": text, "fs_hz": fs, "name": "field"}),
    )
    .await["reference"]["sha256"]
        .clone()
}

fn config(sha: &Value, mode: &str) -> Value {
    json!({
        "title": "Wire TWR",
        "reference": {"sha256": sha},
        "identification": {"drive_vrms": 0.1, "duration_s": 2, "review": false},
        "schedule": {"mode": mode, "levels_db": [-12, -6, 0]},
        "run": {"schedule": "loop", "count": 2},
        "limits": {"drive_vpk_ceiling": 5}
    })
}

async fn wait_twr(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| e.topic() == "twr.state" && pred(e.data()))
        .await;
    c.events[i].data().clone()
}

/// A record that reads a hair over a station rate (rounded time stamps) runs at that
/// rate with its samples as they are, and the log says so; one further off keeps its own.
/// Asked 2048.00524 Hz, a station picks its next rate up and the arm is refused.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reference_a_hair_over_a_station_rate_runs_at_the_station_rate() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let text: String = (0..4096)
        .map(|k| format!("{}\n", (k as f64 * 0.3).sin() * (-(k as f64) / 800.0).exp()))
        .collect();
    for (fs, runs_at) in [(2048.00524, 2048.0), (2050.0, 2050.0)] {
        let reference = c
            .ok("twr.reference.import", json!({"text": text, "fs_hz": fs}))
            .await["reference"]
            .clone();
        let mut cfg = config(&reference["sha256"], "manual");
        cfg["identification"]["band_hz"] = json!([20, 800]);
        for given in [Value::Null, json!(2048)] {
            if !given.is_null() && fs != 2048.00524 {
                continue;
            }
            cfg["acquisition"] = json!({"fs_hz": given});
            let done = c.ok("twr.configure", json!({"config": cfg})).await;
            assert_eq!(
                done["derived"]["grid"]["fs_hz"].as_f64(),
                Some(runs_at),
                "{done}"
            );
            let resampled = (done["warnings"].as_array().unwrap().iter())
                .any(|w| w["reason"] == "reference_resampled");
            assert!(!resampled, "{done}");
            let log = c.ok("twr.log", json!({})).await.to_string();
            let said = log.contains("the reference reads 2048.00524 Hz; it is taken at");
            assert_eq!(said, runs_at == 2048.0, "{log}");
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_1_an_auto_run_completes_with_every_level_gated() {
    let schema = Schema::load();
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    c.ok("twr.configure", json!({"config": config(&sha, "auto")}))
        .await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    schema.assert_valid(&end, Some("twrState"));
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    c.ok(
        "twr.subscribe",
        json!({"plots": [{"id": "e", "quantity": "control_error"}, {"id": "s", "quantity": "spectra"}, {"id": "m", "quantity": "mask"}]}),
    )
    .await;
    let i = c
        .wait_for("the last play's error", LONG, |e| e.topic() == "twr.data")
        .await;
    let e = &c.events[i];
    schema.assert_valid(e.data(), Some("twrData"));
    let dec = e.decoded.as_ref().unwrap();
    let curve = |plot: usize, name: &str| -> Option<(Vec<f64>, Vec<f64>)> {
        let view = &e.data()["plots"][plot]["views"][0];
        let s = view["series"]
            .as_array()
            .unwrap()
            .iter()
            .find(|s| s["name"] == name)?;
        let of = |v: &Value| dec.array(v).unwrap().to_f64();
        Some((of(&s["x"]), of(&s["y"])))
    };
    let (f, error) = curve(0, "Control").expect("the control's error");
    let (target, response) = (
        curve(1, "Target").unwrap().1,
        curve(1, "Response").unwrap().1,
    );
    let (mf, trusted) = curve(2, "Trusted").unwrap();
    assert!(curve(0, "Target").unwrap().1.iter().all(|y| *y == 0.0));
    assert!(
        curve(0, "Alarm high").is_none(),
        "a TWR has no bounds by frequency"
    );
    assert!(error.iter().filter(|e| !e.is_nan()).count() > 100);
    for (k, f) in f.iter().enumerate() {
        let on = mf
            .iter()
            .zip(&trusted)
            .any(|(m, t)| (m - f).abs() < 1e-3 && *t > 0.0);
        assert_eq!(!error[k].is_nan(), on, "{f} Hz");
        if on {
            let db = 20.0 * (response[k] / target[k]).log10();
            assert!((error[k] - db).abs() < 1e-3, "{f} Hz: {} {db}", error[k]);
        }
    }
    let plays = c.ok("twr.plays", json!({})).await;
    let rows = plays["plays"].as_array().unwrap();
    for level in [-12.0, -6.0, 0.0] {
        assert!(
            rows.iter()
                .any(|r| r["level_db"] == level && r["gated"] == true && r["kind"] == "iteration"),
            "{level} dB gated"
        );
    }
    let playback: Vec<&Value> = rows.iter().filter(|r| r["kind"] == "playback").collect();
    assert_eq!(playback.len(), 2);
    assert!(playback
        .iter()
        .all(|r| r["rms_error_pct"].as_f64().unwrap() <= 10.0));
    // Station time: each play starts where the last ended, and t_s is that clock.
    assert!(rows
        .windows(2)
        .all(|w| w[1]["start_frame"].as_u64().unwrap()
            == w[0]["start_frame"].as_u64().unwrap() + w[0]["frames"].as_u64().unwrap()));
    let last = rows.last().unwrap();
    let frames = last["start_frame"].as_u64().unwrap() + last["frames"].as_u64().unwrap();
    assert!((end["t_s"].as_f64().unwrap() - frames as f64 / 12_800.0).abs() < 1e-3);
    assert_eq!(end["last_play"], *last);
}

/// An arm over the shaker's limits, acknowledged, logs the acknowledgement before
/// the run folder opens; the folder's log keeps who acknowledged and what.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_acknowledged_arm_keeps_its_sender_in_the_run_folder() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    let mut cfg = config(&sha, "auto");
    cfg["feasibility"] = json!({"disp_pkpk_in": 1e-9});
    c.ok("twr.configure", json!({ "config": cfg })).await;
    assert_eq!(
        c.refused("twr.arm", json!({})).await["reason"],
        "feasibility_exceeded"
    );
    c.ok(
        "twr.arm",
        json!({"override_ack": "travel checked on the bench"}),
    )
    .await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    let log = record_log(&end).await;
    let ack = logged(&log, "what", "feasibility_exceeded");
    assert_eq!(ack["kind"], "override", "{ack}");
    assert_eq!(ack["data"]["by"], "Shell (controller)", "{ack}");
}

/// A setup over a feasibility ceiling may be acknowledged at its first arm: the
/// start's refusal says "arm with an acknowledgement", and an arm that carries
/// one before any refusal is not told that nothing blocks. A setup within its
/// ceilings is still refused an acknowledgement it does not need.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_acknowledgement_is_taken_at_the_first_arm_when_the_setup_needs_one() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    c.ok("twr.configure", json!({"config": config(&sha, "auto")}))
        .await;
    assert_eq!(
        c.refused("twr.arm", json!({"override_ack": "not needed"}))
            .await["reason"],
        "override_not_needed"
    );
    let mut cfg = config(&sha, "auto");
    cfg["feasibility"] = json!({"disp_pkpk_in": 1e-9});
    c.ok("twr.configure", json!({ "config": cfg })).await;
    c.ok(
        "twr.arm",
        json!({"override_ack": "travel checked on the bench"}),
    )
    .await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    let log = record_log(&end).await;
    let ack = logged(&log, "what", "feasibility_exceeded");
    assert_eq!(ack["kind"], "override", "{ack}");
}

/// A drive clip under the drive the response needs ends the run (the law's
/// larger asks refused, or the level never gating), and the end says the clip
/// held the drive. The first clipped drive becomes the drive in force, so the
/// plays after it clip nothing: the words come from the run's worst clip.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_end_a_low_drive_clip_brought_names_the_clip() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    let mut cfg = config(&sha, "auto");
    cfg["identification"]["drive_vrms"] = json!(0.005);
    cfg["limits"]["drive_clip_vpk"] = json!(0.05);
    c.ok("twr.configure", json!({ "config": cfg })).await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    let outcome = end["end"]["outcome"].as_str().unwrap();
    assert!(["law_fault", "not_converged"].contains(&outcome), "{end}");
    let words = end["end"]["message"].as_str().unwrap();
    assert!(words.contains(". The drive clip held up to"), "{words}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_2_manual_verbs_then_a_stop_inside_a_play() {
    let addr = serve(Service::with_options(opts(1.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    c.ok("twr.configure", json!({"config": config(&sha, "manual")}))
        .await;
    c.ok("twr.start", json!({})).await;
    wait_twr(&mut c, "waiting", |d| d["phase"] == "waiting").await;
    for n in 1..=2 {
        c.ok("twr.iterate", json!({})).await;
        wait_twr(&mut c, "a play", |d| {
            d["plays"]["done"] == n && d["phase"] == "waiting"
        })
        .await;
    }
    for want in [-11, -10, -9] {
        assert_eq!(
            c.ok("twr.level", json!({"delta_db": 1})).await["level_db"],
            want
        );
    }
    assert_eq!(c.ok("twr.level", json!({"rung": 2})).await["level_db"], 0);
    assert_eq!(
        c.refused("twr.play", json!({})).await["reason"],
        "not_converged"
    );
    let mut n = 3;
    loop {
        c.ok("twr.iterate", json!({})).await;
        let s = wait_twr(&mut c, "a play", |d| {
            d["plays"]["done"] == n && d["phase"] == "waiting"
        })
        .await;
        if s["last_play"]["gated"] == true {
            break;
        }
        n += 1;
        assert!(n < 12, "0 dB did not gate");
    }
    c.ok("twr.play", json!({})).await;
    c.ok("twr.freeze", json!({"frozen": true})).await;
    c.wait_for("into a playback play", LONG, |e| {
        e.topic() == "twr.live"
            && e.data()["play"]["kind"] == "playback"
            && e.data()["play"]["frames_done"].as_u64().unwrap_or(0) > 2000
    })
    .await;
    c.ok("twr.stop", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    assert!(end["end"]["frames_done"].as_u64().unwrap() > 2000);
    let rows = c.ok("twr.plays", json!({})).await["next"].as_u64().unwrap();
    assert_eq!(end["end"]["play"], rows, "the cancelled play has no row");
    // Every command logged names the seat holder that sent it.
    let log = record_log(&end).await;
    assert_sent_by(
        &log,
        &[
            ("kind", "station"),
            ("action", "start"),
            ("action", "level"),
            ("action", "play"),
            ("action", "iterate"),
            // Sent during the play, taken when it ended, before the stop.
            ("action", "freeze"),
        ],
        "Shell (controller)",
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_3_an_observer_aborts_inside_a_play_within_a_block() {
    let addr = serve(Service::with_options(opts(1.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    c.ok("twr.configure", json!({"config": config(&sha, "auto")}))
        .await;
    c.ok("twr.start", json!({})).await;
    obs.wait_for("into a play", LONG, |e| {
        e.topic() == "twr.live" && e.data()["play"]["frames_done"].as_u64().unwrap_or(0) > 2000
    })
    .await;
    obs.ok("twr.abort", json!({})).await;
    let end = wait_twr(&mut obs, "finished", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_abort", "{end}");
    // No text words the sender of the stop or the abort as the operator.
    support::names_no_operator(&support::texts_of(&record_log(&end).await, &end));
    assert!(end["end"]["frames_done"].as_u64().is_some());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_4_a_ceiling_under_the_full_level_drive_ends_auto_and_refuses_manual() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    let mut cfg = config(&sha, "auto");
    cfg["limits"]["drive_vpk_ceiling"] = json!(0.3);
    cfg["identification"]["drive_vrms"] = json!(0.05);
    c.ok("twr.configure", json!({"config": cfg.clone()})).await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    assert_eq!(end["end"]["trip"]["kind"], "drive_vpk");
    assert_eq!(end["end"]["trip"]["predicted"], true);
    assert_eq!(
        c.ok("twr.plays", json!({})).await["next"],
        0,
        "no play after identification"
    );
    cfg["schedule"]["mode"] = json!("manual");
    c.ok("twr.configure", json!({"config": cfg})).await;
    c.ok("twr.start", json!({})).await;
    wait_twr(&mut c, "waiting", |d| {
        d["phase"] == "waiting" && d["plays"]["done"] == 0
    })
    .await;
    let e = c.refused("twr.level", json!({"rung": 2})).await;
    assert_eq!(e["reason"], "drive_ceiling", "{e}");
    assert!(e["detail"]["vpk"].as_f64().unwrap() > 0.3);
    assert_eq!(e["detail"]["ceiling_vpk"], 0.3);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_5_a_closed_controller_and_a_shutdown_each_end_in_the_safe_stop() {
    let svc = Service::with_options(opts(1.0, Duration::from_millis(2000)));
    let addr = serve(svc.clone()).await;
    let mut obs = Client::connect(addr).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    c.ok("twr.configure", json!({"config": config(&sha, "auto")}))
        .await;
    c.ok("twr.start", json!({})).await;
    obs.wait_for("a play", LONG, |e| {
        e.topic() == "twr.state" && e.data()["plays"]["done"] == 1
    })
    .await;
    drop(c);
    let end = wait_twr(&mut obs, "finished", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "safe_stop", "{end}");

    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    c.ok("twr.configure", json!({"config": config(&sha, "auto")}))
        .await;
    c.ok("twr.start", json!({})).await;
    c.wait_for("a play of the second run", LONG, |e| {
        e.topic() == "twr.state" && e.data()["plays"]["done"] == 1
    })
    .await;
    let said = svc.shutdown().await;
    assert!(said.is_some_and(|s| s.contains("safe_stop")));
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_9_a_drive_too_low_for_the_coherence_holds_until_reset() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    let mut cfg = config(&sha, "auto");
    // Low enough that the coherence falls under its floor, high enough that the
    // lag is still found (lower, the hold is the lag's, with no coherence measured).
    cfg["identification"]["drive_vrms"] = json!(0.00005);
    c.ok("twr.configure", json!({"config": cfg})).await;
    c.ok("twr.start", json!({})).await;
    let held = wait_twr(&mut c, "held", |d| d["state"] == "held").await;
    assert_eq!(held["phase"], "coherence_hold");
    // The coherence the identification measured, against its floor.
    let mean = held["identification"]["coherence_mean"].as_f64();
    assert!(mean.is_some_and(|m| m < 0.8), "{held}");
    let e = c.refused("twr.proceed", json!({})).await;
    assert_eq!(e["reason"], "coherence_hold");
    assert_eq!(e["detail"]["coherence_mean"].as_f64(), mean, "{e}");
    assert_eq!(c.ok("twr.reset", json!({})).await["state"], "configured");
}

/// The law file `<name>.wasm` built by scripts/build_laws.sh.
fn law_file(name: &str) -> String {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().unwrap();
    let p: PathBuf = exe
        .ancestors()
        .skip(1)
        .map(|d| d.join("wasm32-wasip2").join("release").join(&file))
        .find(|p| p.is_file())
        .unwrap_or_else(|| panic!("{file} is not built; run scripts/build_laws.sh"));
    p.display().to_string()
}

/// An AUTO run of `cfg` to its end: the end and the plays.
async fn run_to_end(c: &mut Client, cfg: Value) -> (Value, Vec<Value>) {
    c.ok("twr.configure", json!({"config": cfg})).await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(c, "finished", |d| d["state"] == "finished").await;
    let rows = c.ok("twr.plays", json!({})).await["plays"]
        .as_array()
        .unwrap()
        .clone();
    c.ok("twr.clear", json!({})).await;
    c.events.clear();
    (end, rows)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_6_a_law_past_its_budget_misses_three_times_then_the_run_ends() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    let law = c
        .ok(
            "laws.import",
            json!({"path": law_file("law_fixture_twr_misbehave")}),
        )
        .await["law"]["id"]
        .clone();
    // No play can gate, so the law is called after every play: its first
    // correction answers, every later one runs past the budget.
    let mut cfg = config(&sha, "auto");
    cfg["control"] = json!({"law": {"id": law, "params": {"mode": "sleep_after"}},
                            "law_budget": 0.05, "law_misses": 3});
    cfg["schedule"]["gate_pct"] = json!(0.001);
    let (end, rows) = run_to_end(&mut c, cfg).await;
    assert_eq!(end["end"]["outcome"], "law_fault", "{end}");
    let trip = &end["end"]["trip"];
    assert_eq!(
        (trip["kind"].as_str(), trip["reason"].as_str()),
        (Some("law_fault"), Some("over_budget")),
        "{trip}"
    );
    assert_eq!(trip["consecutive"], 3, "{trip}");
    // The seed's play, the answered correction's, then the drive in force
    // replayed through the misses that left a play behind them.
    let missed: Vec<&Value> = rows.iter().filter(|r| r["law"]["used"] == false).collect();
    assert!(!missed.is_empty(), "{rows:?}");
    for r in &missed {
        assert_eq!(r["law"]["miss"], "over_budget", "{r}");
        let i = r["index"].as_u64().unwrap() as usize;
        let before = rows[i - 1]["drive_vpk"].as_f64().unwrap();
        let now = r["drive_vpk"].as_f64().unwrap();
        assert!(
            (now - before).abs() <= 1e-9 * before,
            "play {i} replays the drive in force: {before} then {now}"
        );
    }
    assert!(rows.iter().all(|r| r["level_db"] == -12), "{rows:?}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sim_7_the_template_replicates_and_the_built_in_matches_its_law_file() {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let sha = import(&mut c).await;
    let template = c
        .ok(
            "laws.import",
            json!({"path": law_file("law_fixture_twr_template")}),
        )
        .await["law"]["id"]
        .clone();
    let mut cfg = config(&sha, "auto");
    cfg["control"] = json!({"law": {"id": template}});
    let (end, rows) = run_to_end(&mut c, cfg).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    for level in [-12.0, -6.0, 0.0] {
        assert!(
            rows.iter()
                .any(|r| r["level_db"] == level && r["gated"] == true && r["kind"] == "iteration"),
            "{level} dB gated by the template"
        );
    }
    assert!(rows
        .iter()
        .filter(|r| r["kind"] == "playback")
        .all(|r| r["rms_error_pct"].as_f64().unwrap() <= 10.0));

    // The built-in against the same law built as a file: one door, one outcome.
    let file = c
        .ok(
            "laws.import",
            json!({"path": law_file("hertzforge_law_twr_correct")}),
        )
        .await["law"]["id"]
        .clone();
    let params = json!({"beta": 0.5, "max_db_per_iter": 6, "initial_backoff_db": 6});
    let mut native = config(&sha, "auto");
    native["control"] = json!({"law": {"id": "twr_correct", "params": params}});
    let mut wasm = native.clone();
    wasm["control"]["law"]["id"] = file;
    let (a_end, a) = run_to_end(&mut c, native).await;
    let (b_end, b) = run_to_end(&mut c, wasm).await;
    assert_eq!(a_end["end"]["outcome"], b_end["end"]["outcome"]);
    assert_eq!(a.len(), b.len(), "the same play count");
    assert!(
        a.iter().any(|r| r["law"]["used"] == true),
        "the backoff makes the law correct: {a:?}"
    );
    for (x, y) in a.iter().zip(&b) {
        for key in ["drive_vpk", "rms_error_pct", "response_peak"] {
            let (p, q) = (x[key].as_f64().unwrap(), y[key].as_f64().unwrap());
            assert!(
                (p - q).abs() <= 1e-9 * p.abs().max(1e-12),
                "play {}: {key} {p} against {q}",
                x["index"]
            );
        }
    }
}

/// The run's end with the control input's range at `range_g`, and its plays.
async fn end_with_range(range_g: f64) -> (Value, usize) {
    let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut control = row(1, "control");
    control["range_max"] = json!(range_g);
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let table = json!({"revision": rev, "channels": [control, row(2, "drive")]});
    c.ok("channels.set", table).await;
    let sha = import(&mut c).await;
    let mut cfg = config(&sha, "auto");
    // Quieter than the plays, so a range can hold it and not them.
    cfg["identification"]["drive_vrms"] = json!(0.02);
    c.ok("twr.configure", json!({ "config": cfg })).await;
    c.ok("twr.start", json!({})).await;
    let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
    Schema::load().assert_valid(&end, Some("twrState"));
    let plays = c.ok("twr.plays", json!({})).await;
    (end["end"].clone(), plays["plays"].as_array().unwrap().len())
}

/// An overloaded input ends the run as that, naming the channel, while it identifies
/// and during a play.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_input_overload_ends_the_run_and_names_the_channel() {
    for (range_g, plays_before) in [(1e-4, false), (0.7, true)] {
        let (end, plays) = end_with_range(range_g).await;
        assert_eq!(end["outcome"], "aborted", "{range_g} g: {end}");
        let message = end["message"].as_str().unwrap();
        assert!(
            message.contains("nput overload on channel 1"),
            "{range_g} g: {message}"
        );
        let trip = &end["trip"];
        assert_eq!(trip["kind"], "input_overload", "{end}");
        assert_eq!(trip["channel"], 1, "{end}");
        let (value, limit) = (trip["value"].as_f64().unwrap(), trip["limit"].as_f64());
        assert!((limit.unwrap() / range_g - 0.98).abs() < 1e-6, "{end}");
        assert!(value >= limit.unwrap(), "{end}");
        assert_eq!(plays > 0, plays_before, "{range_g} g: {plays} plays");
    }
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there, and on at
/// the next level they end it. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn aborts_off_at_the_first_level_leave_the_abort_to_the_next() {
    for (off, at) in [(json!([]), -12.0), (json!([-12]), -6.0)] {
        let addr = serve(Service::with_options(opts(0.0, Duration::from_secs(30)))).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let sha = import(&mut c).await;
        let mut cfg = config(&sha, "auto");
        cfg["limits"]["envelope_alarm_frac"] = json!(0.001);
        cfg["limits"]["envelope_abort_frac"] = json!(0.002);
        cfg["schedule"]["aborts_off_db"] = off;
        c.ok("twr.configure", json!({ "config": cfg })).await;
        c.ok("twr.start", json!({})).await;
        let end = wait_twr(&mut c, "finished", |d| d["state"] == "finished").await;
        assert_eq!(support::ended_by_a_band(&end), at, "{}", end["end"]);
    }
}
