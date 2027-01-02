//! MIMO Sine end to end on the simulator's sine structures, through the wire, on
//! the MIMO Sine engine: a sweep, a dwell and a stepped sine on the linear 4 by
//! 4 with `matrix`, a limit channel notching on the base and article, hold,
//! resume, manual frequency, stop and abort, and a law refused a test type it
//! does not accept.

mod support;

use sds_control::server::Service;
use serde_json::{json, Value};
use std::time::Duration;
use support::msine::{self, config, controller, dwell, opts, stepped, sweep};
use support::{assert_sent_by, logged, record_log, serve, Client};

async fn client() -> Client {
    let svc = Service::with_options(opts(Duration::from_secs(600)));
    let addr = serve(svc).await;
    Client::connect(addr).await
}

/// A service whose simulator runs at `speed` times real time, for the tests
/// that act on a run while it drives.
async fn paced_client(speed: f64) -> Client {
    let svc = Service::with_options(msine::paced(speed, Duration::from_secs(600)));
    let addr = serve(svc).await;
    Client::connect(addr).await
}

/// The worst |error| over the live frames judged outside the first second.
fn worst_live_error(c: &Client) -> f64 {
    c.of_topic("mimo_sine.live")
        .iter()
        .filter(|e| e.data()["t_s"].as_f64().unwrap_or(0.0) > 1.0)
        .flat_map(|e| {
            e.data()["controls"]
                .as_array()
                .cloned()
                .unwrap_or_default()
                .into_iter()
                .filter_map(|c| c["error_db"].as_f64())
        })
        .map(f64::abs)
        .fold(0.0, f64::max)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_dwell_on_the_linear_four_by_four_completes_under_matrix() {
    let mut c = client().await;
    controller(&mut c, 4, 0, 4).await;
    let end = msine::run_to_end(
        &mut c,
        config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 4.0), "matrix"),
    )
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    assert_eq!(end["source"], "SIM");
    assert_eq!(end["station"]["structure"], "sine-linear-4x4");
    let id = &end["identification"];
    assert_eq!(id["passed"], true);
    assert!(id["line_spacing_hz"].as_f64().unwrap() <= 1.0);
    let worst = worst_live_error(&c);
    assert!(worst < 1.5, "the worst live error was {worst} dB");
    let report = c.ok("mimo_sine.report", json!({})).await["report"].clone();
    assert_eq!(report["controls"].as_array().map(Vec::len), Some(4));
    assert_eq!(report["drives"].as_array().map(Vec::len), Some(4));
    assert!(report["drives"][0]["vpk_max"].as_f64().unwrap() > 0.0);
}

/// The service's law deadline reaches the run: one no call can meet stops the
/// run at its first call, the engage. Every other test here runs on the relaxed
/// deadline the harness gives, which this shows is the one the run keeps.
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_the_service_law_deadline_is_the_one_a_simulated_run_keeps() {
    let mut o = opts(Duration::from_secs(600));
    o.mimo_sine_law_budget = Some(Duration::from_nanos(1));
    let mut c = Client::connect(serve(Service::with_options(o)).await).await;
    controller(&mut c, 4, 0, 4).await;
    let end = msine::run_to_end(
        &mut c,
        config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 1.0), "matrix"),
    )
    .await;
    let trip = &end["end"]["trip"];
    assert_eq!(end["end"]["outcome"], "law_fault", "{}", end["end"]);
    assert_eq!(trip["reason"], "over_budget", "{trip}");
    assert_eq!(trip["at_tick"], 0, "{trip}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_sweep_on_the_linear_four_by_four_completes_with_its_pass_frame() {
    let mut c = client().await;
    controller(&mut c, 4, 0, 4).await;
    let end = msine::run_to_end(
        &mut c,
        config("sine-linear-4x4", 4, 0, 4, sweep(30.0, 60.0, 4.0), "matrix"),
    )
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    assert_eq!(end["test"], "sweep");
    let worst = worst_live_error(&c);
    assert!(worst < 3.0, "the worst live error was {worst} dB");
    c.wait_for("mimo_sine.sweep", msine::LONG, |e| {
        e.topic() == "mimo_sine.sweep"
    })
    .await;
    let sweep = c.of_topic("mimo_sine.sweep")[0].data().clone();
    assert_eq!(sweep["pass"], 1);
    assert_eq!(sweep["direction"], "up");
    let titles: Vec<&str> = sweep["views"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|v| v["title"].as_str())
        .collect();
    assert!(
        titles.contains(&"Control 1") && titles.contains(&"Drives"),
        "{titles:?}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_stepped_sine_on_the_linear_four_by_four_plays_every_step() {
    let mut c = client().await;
    controller(&mut c, 4, 0, 4).await;
    let end = msine::run_to_end(
        &mut c,
        config(
            "sine-linear-4x4",
            4,
            0,
            4,
            stepped(&[50.0, 70.0, 90.0], 1.5),
            "matrix",
        ),
    )
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    assert_eq!(end["steps"], json!({"done": 3, "of": 3}));
    c.wait_for("mimo_sine.sweep", msine::LONG, |e| {
        e.topic() == "mimo_sine.sweep"
    })
    .await;
    let pass = c.of_topic("mimo_sine.sweep")[0].data().clone();
    assert_eq!(pass["pass"], 1);
    assert!(pass["direction"].is_null());
}

fn base_article() -> Value {
    // The article reads about four times the base at its 230 Hz resonance, so
    // a 2 g bound binds there at full level.
    let mut cfg = config(
        "sine-base-article-6x4",
        4,
        2,
        4,
        sweep(150.0, 350.0, 2.0),
        "matrix",
    );
    cfg["identification"] = json!({"resolution_hz": 0.25, "frames": 8, "review": false});
    cfg["limits"] = json!({"channels": [
        {"channel": 5, "profile": msine::flat(2.0, 1.5, 3.0)},
        {"channel": 6, "profile": msine::flat(2.0, 1.5, 3.0)},
    ]});
    cfg
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_limit_channel_notches_the_drive_on_the_base_and_article() {
    let mut c = client().await;
    controller(&mut c, 4, 2, 4).await;
    let mut cfg = base_article();
    // The controls' abort band wide: the run is judged on the notch here.
    for k in 0..4 {
        cfg["channels"]["controls"][k]["profile"] = msine::flat(1.0, 1.5, 12.0);
    }
    // `error` is what a screen saved before asks for
    c.ok(
        "mimo_sine.subscribe",
        json!({"rate_hz": 10, "plots": [{"id": "e", "quantity": "control_error"},
                                        {"id": "l", "quantity": "limit"},
                                        {"id": "old", "quantity": "error", "channels": [2]}]}),
    )
    .await;
    let end = msine::run_to_end(&mut c, cfg).await;
    assert!(
        matches!(end["end"]["outcome"].as_str(), Some("completed")),
        "{}",
        end["end"]
    );
    // The review after identification said which limit would act, and over what band.
    let said = end["review"]["limits"].clone();
    let words = |i: usize| said[i]["words"].as_str().unwrap().to_owned();
    assert!(words(0).starts_with("Limit will be active from "), "{said}");
    assert_eq!(said[0]["mark"], "limiting");
    let log = c.ok("mimo_sine.log", json!({})).await;
    let notch_in = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .any(|e| e["kind"] == "notch");
    assert!(notch_in, "the log has no notch entry");
    let report = c.ok("mimo_sine.report", json!({})).await["report"].clone();
    assert!(
        report["limits"][0]["notched_s"].as_f64().unwrap() > 0.0,
        "{report}"
    );
    // The limit channel's error stands in every control's place where it held the drives down, and
    // is its reading against its bound.
    let schema = support::schema::Schema::load();
    let mut held_points = 0;
    let mut held_hz = (f64::INFINITY, 0.0f64);
    for (i, e) in c.events.iter().enumerate() {
        if e.topic() != "mimo_sine.data" || e.data()["plots"][0]["views"][0].is_null() {
            continue;
        }
        schema.assert_valid(e.data(), Some("mimoSineData"));
        let plots = &e.data()["plots"];
        let view = &plots[0]["views"][0];
        assert_eq!(view["title"], "Control Error");
        let names = |view: &Value| -> Vec<String> {
            let all = view["series"].as_array().unwrap().iter();
            all.map(|s| s["name"].as_str().unwrap().to_owned())
                .collect()
        };
        assert!(series_y(&c, i, view, "Target").iter().all(|y| *y == 0.0));
        let old = &plots[2]["views"][0];
        assert_eq!(plots[2]["quantity"], "control_error");
        let drawn = names(old);
        assert!(drawn.contains(&"Control 2".into()) && !drawn.contains(&"Control 1".into()));
        for name in names(view)
            .iter()
            .filter(|n| n.starts_with("Active limit: Channel "))
        {
            let held = series_y(&c, i, view, name);
            for k in 1..=4 {
                let control = series_y(&c, i, view, &format!("Control {k}"));
                for (h, y) in held.iter().zip(&control) {
                    assert!(h.is_nan() || y.is_nan(), "one curve where {name} holds");
                }
            }
            let series = view["series"].as_array().unwrap().iter();
            let x = &series.clone().find(|s| s["name"] == **name).unwrap()["x"];
            let x = e.decoded.as_ref().unwrap().array(x).unwrap().to_f64();
            let at = x.iter().zip(&held).filter(|(_, h)| !h.is_nan());
            held_hz = at.fold(held_hz, |(a, b), (f, _)| (a.min(*f), b.max(*f)));
            let on: Vec<f64> = held.into_iter().filter(|h| !h.is_nan()).collect();
            assert!(on.iter().all(|h| *h > -6.0 && *h < 3.0), "{name}: {on:?}");
            held_points += on.len();
            let channel = &name["Active limit: Channel ".len()..][..1];
            let label = json!(format!("Ch {channel} Limit Active"));
            let regions = view["regions"].as_array().unwrap();
            assert!(regions.iter().any(|r| r["label"] == label), "{regions:?}");
        }
    }
    assert!(held_points > 0, "no limit channel held the drives down");
    // Where it held is where the review said it would.
    let hz: Vec<f64> = (words(0).split(' ').filter_map(|w| w.parse().ok())).collect();
    assert!(
        (held_hz.0 - hz[0]).abs() < 15.0 && (held_hz.1 - hz[1]).abs() < 15.0,
        "held {held_hz:?} Hz: {said}"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_hold_resume_and_a_manual_frequency_act_on_a_sweep() {
    let mut c = paced_client(10.0).await;
    controller(&mut c, 4, 0, 4).await;
    let cfg = config(
        "sine-linear-4x4",
        4,
        0,
        4,
        sweep(30.0, 200.0, 1.0),
        "matrix",
    );
    c.ok("mimo_sine.configure", json!({"config": cfg})).await;
    c.ok("mimo_sine.start", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    c.pump(Duration::from_millis(300)).await;
    let now = c.ok("mimo_sine.state", json!({})).await;
    assert_eq!(now["state"], "running", "{}", now["end"]);
    // The last samples read, on a time plot.
    c.ok(
        "mimo_sine.subscribe",
        json!({"rate_hz": 10, "plots": [{"id": "t", "quantity": "time", "channels": [1], "points": 256}]}),
    )
    .await;
    let i = c
        .wait_for("a time plot with samples", msine::LONG, |e| {
            e.topic() == "mimo_sine.data"
                && e.data()["plots"][0]["views"]
                    .as_array()
                    .is_some_and(|v| v.len() == 1)
        })
        .await;
    let d = c.events[i].decoded.as_ref().unwrap();
    let y = d
        .array(&c.events[i].data()["plots"][0]["views"][0]["series"][0]["y"])
        .unwrap();
    assert_eq!(y.to_f64().len(), 256);
    assert!(
        y.to_f64().iter().any(|v| v.abs() > 1e-3),
        "the samples are silent"
    );
    let held = c.ok("mimo_sine.hold", json!({})).await;
    assert_eq!(held["held"], true);
    c.pump(Duration::from_millis(500)).await;
    let a = c.ok("mimo_sine.state", json!({})).await["frequency_hz"]
        .as_f64()
        .unwrap();
    c.pump(Duration::from_millis(500)).await;
    let b = c.ok("mimo_sine.state", json!({})).await["frequency_hz"]
        .as_f64()
        .unwrap();
    assert!(
        (a - b).abs() < 1e-6,
        "the frequency moved while held: {a} to {b}"
    );
    let to = c.ok("mimo_sine.goto", json!({"hz": 120})).await;
    assert_eq!(to["frequency_hz"], 120);
    c.pump(Duration::from_millis(500)).await;
    let f = c.ok("mimo_sine.state", json!({})).await["frequency_hz"]
        .as_f64()
        .unwrap();
    assert!((f - 120.0).abs() < 1.0, "the tone is at {f} Hz");
    let jog = c.ok("mimo_sine.jog", json!({"delta_hz": 5})).await;
    assert_eq!(jog["frequency_hz"], 125);
    let resumed = c.ok("mimo_sine.resume", json!({})).await;
    assert_eq!(resumed["held"], false);
    let e = c.refused("mimo_sine.goto", json!({"hz": 500})).await;
    assert_eq!(e["reason"], "out_of_band");
    let e = c.refused("mimo_sine.reverse", json!({})).await;
    assert_eq!(e["reason"], "reverse_not_available");
    let e = c.refused("mimo_sine.level", json!({"delta_db": -3})).await;
    assert_eq!(e["reason"], "manual_mode_required");
    c.ok("mimo_sine.stop", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    let log = c.ok("mimo_sine.log", json!({})).await;
    let kinds: Vec<&str> = log["entries"]
        .as_array()
        .unwrap()
        .iter()
        .filter_map(|e| e["kind"].as_str())
        .collect();
    assert!(kinds.contains(&"hold"), "{kinds:?}");
    // Every command logged names the seat holder that sent it: the go to and
    // the jog are the controller's manual frequency events.
    assert_sent_by(
        &record_log(&end).await,
        &[
            ("action", "arm"),
            ("action", "start"),
            ("event", "held"),
            ("event", "resumed"),
            ("event", "manual_frequency"),
        ],
        "A. Operator at Shell (controller)",
    );
}

/// The proceed past the review hold and the stop name the seat holder that sent
/// them.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_sine_the_proceed_and_the_stop_name_the_seat_holder() {
    let mut c = client().await;
    controller(&mut c, 4, 0, 4).await;
    let mut cfg = config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 600.0), "matrix");
    cfg["identification"]["review"] = json!(true);
    c.ok("mimo_sine.configure", json!({"config": cfg})).await;
    c.ok("mimo_sine.mode", json!({"mode": "manual"})).await;
    c.ok("mimo_sine.mode", json!({"mode": "auto"})).await;
    c.ok("mimo_sine.start", json!({})).await;
    msine::state(&mut c, "review").await;
    c.ok("mimo_sine.proceed", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    c.ok("mimo_sine.stop", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    // The proceed and the stop name the seat holder who sent them.
    let log = record_log(&end).await;
    let proceed = logged(&log, "action", "proceed");
    assert_eq!(
        proceed["text"],
        "A. Operator at Shell (controller) reviewed the identification and proceeded",
        "{proceed}"
    );
    assert_eq!(
        proceed["data"]["by"], "A. Operator at Shell (controller)",
        "{proceed}"
    );
    let last = logged(&log, "outcome", "operator_stop");
    assert_eq!(
        last["data"]["by"], "A. Operator at Shell (controller)",
        "{last}"
    );
    // The mode changes before the arm are logged before the run folder opens,
    // and keep their sender in it.
    assert_sent_by(
        &log,
        &[("action", "mode")],
        "A. Operator at Shell (controller)",
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_stop_ramps_every_drive_down_and_an_abort_ends_at_once() {
    let mut c = paced_client(10.0).await;
    controller(&mut c, 4, 0, 4).await;
    let cfg = config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 60.0), "matrix");
    c.ok("mimo_sine.configure", json!({"config": cfg.clone()}))
        .await;
    c.ok("mimo_sine.start", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    c.pump(Duration::from_millis(500)).await;
    c.ok("mimo_sine.stop", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    let ramp = end["end"]["ramp_s"].as_f64().expect("a stop ramps");
    assert!(ramp > 0.5 && ramp < 3.0, "the ramp took {ramp} s");
    let i = c
        .wait_for("the last live frame", msine::LONG, |e| {
            e.topic() == "mimo_sine.live" && e.data()["state"] == "finished"
        })
        .await;
    let last = c.events[i].data().clone();
    for d in last["drives"].as_array().unwrap() {
        assert!(d["vpk"].as_f64().unwrap() < 1e-3, "a drive is still at {d}");
    }

    c.ok("mimo_sine.reset", json!({})).await;
    c.events.clear();
    c.ok("mimo_sine.start", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    c.pump(Duration::from_millis(500)).await;
    c.ok("mimo_sine.abort", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_abort", "{}", end["end"]);
    assert!(end["end"]["ramp_s"].is_null());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_law_is_refused_a_test_type_it_does_not_accept() {
    let mut c = client().await;
    controller(&mut c, 4, 0, 4).await;
    for (law, test) in [
        ("secant", sweep(30.0, 60.0, 1.0)),
        ("ratio", sweep(30.0, 60.0, 1.0)),
        ("steepest_descent", stepped(&[50.0], 1.0)),
    ] {
        let cfg = config("sine-linear-4x4", 4, 0, 4, test, law);
        let e = c
            .refused("mimo_sine.configure", json!({"config": cfg}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{e}");
        let items = e["detail"]["errors"].as_array().unwrap();
        assert!(
            items
                .iter()
                .any(|i| i["reason"] == "law_test_type_not_accepted"),
            "{law}: {items:?}"
        );
    }
    let mut cfg = config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 1.0), "secant");
    cfg["phase_specified"] = json!(false);
    let e = c
        .refused("mimo_sine.configure", json!({"config": cfg}))
        .await;
    let items = e["detail"]["errors"].as_array().unwrap();
    assert!(
        items
            .iter()
            .any(|i| i["reason"] == "law_amplitude_only_not_accepted"),
        "{items:?}"
    );
}

/// The same sweep with the controls' abort band at 6 dB completes: the
/// notch's depth is what the controls are judged against and what every
/// built-in law aims for, so the notch no longer holds the drive further down
/// than the controls are judged (it ended on a low control abort near 218 Hz
/// before the notch kept a depth).
#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_the_base_and_article_sweep_completes_with_a_six_db_abort_band() {
    let mut c = client().await;
    controller(&mut c, 4, 2, 4).await;
    let end = msine::run_to_end(&mut c, base_article()).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
}

/// The `name` series of `view`, decoded, from the event at `i`.
fn series_y(c: &Client, i: usize, view: &Value, name: &str) -> Vec<f64> {
    let s = view["series"]
        .as_array()
        .unwrap()
        .iter()
        .find(|s| s["name"] == name)
        .unwrap_or_else(|| panic!("no {name} series in {}", view["title"]));
    c.events[i]
        .decoded
        .as_ref()
        .unwrap()
        .array(&s["y"])
        .unwrap()
        .to_f64()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_finished_one_sweep_run_counts_its_sweep_and_draws_its_bands() {
    let mut c = client().await;
    controller(&mut c, 4, 0, 4).await;
    let end = msine::run_to_end(
        &mut c,
        config("sine-linear-4x4", 4, 0, 4, sweep(30.0, 60.0, 4.0), "matrix"),
    )
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    // The one sweep ran to the band's edge: it is counted.
    assert_eq!(end["sweeps"], json!({"done": 1, "of": 1}));
    let state = c.ok("mimo_sine.state", json!({})).await;
    assert_eq!(state["sweeps"], json!({"done": 1, "of": 1}));
    // The pass frame: each control's amplitude against its reference with its
    // alarm (1.5 dB) and abort (6 dB) bands around it, and the same bands on
    // its error in dB.
    let i = c
        .wait_for("mimo_sine.sweep", msine::LONG, |e| {
            e.topic() == "mimo_sine.sweep"
        })
        .await;
    let views = c.events[i].data()["views"].as_array().unwrap().clone();
    let view = |t: &str| views.iter().find(|v| v["title"] == t).unwrap().clone();
    let amp = view("Control 1");
    let reference = series_y(&c, i, &amp, "Reference");
    for (name, db) in [
        ("Alarm high", 1.5),
        ("Alarm low", -1.5),
        ("Abort high", 6.0),
        ("Abort low", -6.0),
    ] {
        let band = series_y(&c, i, &amp, name);
        assert_eq!(band.len(), reference.len(), "{name}");
        let k = reference.iter().position(|r| r.is_finite()).unwrap();
        let ratio = 20.0 * (band[k] / reference[k]).log10();
        assert!(
            (ratio - db).abs() < 1e-6,
            "{name} sits {ratio} dB off the reference"
        );
        let err = series_y(&c, i, &view("Error 1"), name);
        assert!(
            err.iter().all(|y| (y - db).abs() < 1e-9),
            "{name} on the error view"
        );
    }
    // The identification's gain is in the control's unit per drive volt; the
    // Error plot carries the band lines once, every control sharing them.
    c.ok(
        "mimo_sine.subscribe",
        json!({"rate_hz": 10, "plots": [{"id": "i", "quantity": "identification", "channels": "all"},
                                        {"id": "e", "quantity": "error"}]}),
    )
    .await;
    let i = c
        .wait_for("an identification plot", msine::LONG, |e| {
            e.topic() == "mimo_sine.data"
                && e.data()["plots"][0]["views"]
                    .as_array()
                    .is_some_and(|v| !v.is_empty())
        })
        .await;
    let gain = &c.events[i].data()["plots"][0]["views"][0];
    assert_eq!(gain["title"], "Identification Gain 1");
    assert_eq!(gain["y"]["unit"], "g/V");
    let error = c.events[i].data()["plots"][1]["views"][0].clone();
    for (name, db) in [("Alarm high", 1.5), ("Abort low", -6.0)] {
        let y = series_y(&c, i, &error, name);
        assert!(
            !y.is_empty() && y.iter().all(|v| (v - db).abs() < 1e-9),
            "{name}"
        );
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_a_sweep_stopped_part_way_counts_no_sweep_done() {
    let mut c = paced_client(10.0).await;
    controller(&mut c, 4, 0, 4).await;
    let cfg = config(
        "sine-linear-4x4",
        4,
        0,
        4,
        sweep(30.0, 200.0, 1.0),
        "matrix",
    );
    c.ok("mimo_sine.configure", json!({"config": cfg})).await;
    c.ok("mimo_sine.start", json!({})).await;
    msine::phase(&mut c, "engaged").await;
    c.pump(Duration::from_millis(300)).await;
    c.ok("mimo_sine.stop", json!({})).await;
    let end = msine::state(&mut c, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{}", end["end"]);
    assert_eq!(end["sweeps"], json!({"done": 0, "of": 1}));
}

/// A run on the four by four whose second control can read no more than `range` g: its end.
async fn ended_in_range(range: f64) -> (Client, Value) {
    let mut c = client().await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let mut rows = msine::rows(4, 0, 4);
    rows[1]["range_max"] = json!(range);
    let set = json!({"revision": rev, "channels": rows});
    c.ok("channels.set", set).await;
    let test = dwell(80.0, 4.0);
    let cfg = config("sine-linear-4x4", 4, 0, 4, test, "matrix");
    let end = msine::run_to_end(&mut c, cfg).await;
    (c, end)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn mimo_sine_an_input_overload_ends_the_run_as_a_trip() {
    // In range at the identification's level, and not at the test's.
    let (c, state) = ended_in_range(0.95).await;
    let end = &state["end"];
    assert_eq!(end["outcome"], "aborted", "{end}");
    assert_eq!(state["phase"], "aborted");
    let trip = &end["trip"];
    assert_eq!(trip["kind"], "input_overload", "{end}");
    assert_eq!(trip["channel"], 2);
    assert_eq!(trip["limit"], 0.931);
    assert!(trip["value"].as_f64().unwrap() >= 0.931, "{end}");
    assert_eq!(end["ramp_s"], Value::Null, "the station stopped at once");
    let words = end["message"].as_str().unwrap();
    assert!(words.contains("channel 2"), "{words}");
    assert!(state["identification"]["passed"] == true, "{state}");
    drop(c);

    // The identification reads the same ranges.
    let (_c, state) = ended_in_range(0.001).await;
    let end = &state["end"];
    assert_eq!(end["outcome"], "aborted", "{end}");
    assert_eq!(end["trip"]["kind"], "input_overload", "{end}");
    assert_eq!(state["identification"], Value::Null);
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there. The engine's
/// own test has them end it at the next level. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_sine_aborts_off_at_the_first_level_leave_the_run_to_go_on() {
    for (off, past_first) in [(json!([]), false), (json!([-6]), true)] {
        let mut c = client().await;
        controller(&mut c, 4, 0, 4).await;
        let mut cfg = config("sine-linear-4x4", 4, 0, 4, dwell(80.0, 8.0), "matrix");
        for k in cfg["channels"]["controls"].as_array_mut().unwrap() {
            k["profile"]["alarm_db"] = json!([0.0005, 0.0005]);
            k["profile"]["abort_db"] = json!([0.001, 0.001]);
        }
        cfg["schedule"] = json!({"mode": "auto", "levels_db": [-6, 0], "start_db": -6,
                                 "per_level": {"seconds": 3}, "aborts_off_db": off});
        let end = msine::run_to_end(&mut c, cfg).await;
        if !past_first {
            support::ended_by_a_band(&end);
        }
        let at = end["end"]["level_db"].as_f64().unwrap();
        assert_eq!(at > -5.9, past_first, "ended at {at} dB: {}", end["end"]);
    }
}
