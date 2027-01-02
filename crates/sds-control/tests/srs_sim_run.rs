//! SRS shock end to end on the simulator, through the wire, on the controller's own
//! SRS shock service: the sds-control Sim station (200 and 550 Hz at Q 2.5), unpaced,
//! through a WebSocket client.
//!
//! Every run here is the closed loop (identification in volts, the seed, the law
//! and its caps and guards). The law files are the ones scripts/build_laws.sh
//! builds; the template's law is built from the SDK template's own source as the
//! law host's `srs-template` fixture.

mod support;

use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::{Duration, Instant};
use support::schema::Schema;
use support::{assert_sent_by, logged, options, record_log, serve, sim_config, Client};

const LONG: Duration = Duration::from_secs(120);

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

/// The service on the controller's own SRS shock service.
fn real(timeout: Duration) -> ServiceOptions {
    let mut o = options(no_driver(), 0.0, timeout, Duration::from_secs(5));
    o.srs_engine = None;
    o.mimo_driver = None;
    o
}

fn row(index: u32, role: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": 1000,
        "range_max": 10, "polarity": "positive", "control_group": null,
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

/// A flat 2 g target, 100 to 2000 Hz at 1/3 octave, Q 10, wavelets, at 20480 Hz;
/// the ladder -12, -6, 0 dB with 2, 2 and 3 pulses advancing on a pass; unpaced
/// spacing; the default law. Identification in 0.2 s blocks (4096 points), as the
/// law check's: the default 1024 points at this rate is shorter than the burst and
/// its ring-out, and on this station it identifies the top bands with coherence
/// near zero (0.05 at 2016 Hz), so the seed's first pulse sits 13 dB low there,
/// past the abort band.
fn config(mode: &str) -> Value {
    json!({
        "title": "Simulated SRS",
        "target": {"kind": "flat", "accel_g": 2},
        "bands": {"f_lo_hz": 100, "f_hi_hz": 2000, "bands_per_octave": 3, "q": 10},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": mode, "levels_db": [-12, -6, 0], "pulses": [2, 2, 3],
                     "advance": "on_pass", "max_pulses_per_level": 5},
        "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
        "identification": {"nfft": 4096, "review": false},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
    })
}

/// A limit channel under what the target asks of it: the control error plot shows that channel's
/// prediction at its limit in the control's place on the bands its notch cut, at every level of the
/// ladder, and the SRS plot shows the control under the target there.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_control_error_follows_an_active_limit_channel() {
    let schema = support::schema::Schema::load();
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let t = c.ok("channels.get", json!({})).await;
    let mut rows = t["channels"].as_array().unwrap().clone();
    rows.push(row(3, "monitor"));
    c.ok(
        "channels.set",
        json!({"revision": t["revision"], "channels": rows}),
    )
    .await;
    c.ok(
        "srs.subscribe",
        json!({"rate_hz": 10, "plots": [{"id": "err", "quantity": "control_error"},
                                        {"id": "srs", "quantity": "srs"}]}),
    )
    .await;
    let mut cfg = config("auto");
    // bounded 2 dB under the target from 400 to 1000 Hz, open elsewhere; the alarm band is wide
    // enough that the bands beside it pass
    let bands: Vec<f64> = (0..14)
        .map(|k| 100.0 * 2f64.powf(f64::from(k) / 3.0))
        .collect();
    let bounds: Vec<Value> = bands
        .iter()
        .map(|f| {
            if (390.0..1010.0).contains(f) {
                json!(1.6)
            } else {
                Value::Null
            }
        })
        .collect();
    cfg["limit_channels"] = json!({"headroom_db": 0, "channels": [
        {"channel": 3, "bound": {"kind": "per_band", "bounds_g": bounds}, "frf": null}]});
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "completed", "{}", end["end"]);
    let data = c.of_topic("srs.data");
    let mut drawn = 0;
    for e in &data {
        let Some(view) = e.data()["plots"][0]["views"].get(0) else {
            continue;
        };
        schema.assert_valid(e.data(), Some("srsData"));
        let dec = e.decoded.as_ref().unwrap();
        let curve = |plot: usize, name: &str| -> Vec<f64> {
            let v = &e.data()["plots"][plot]["views"][0];
            let all = v["series"].as_array().unwrap();
            let s = all
                .iter()
                .find(|s| s["name"].as_str().unwrap().starts_with(name));
            let s = s.unwrap_or_else(|| panic!("no {name}: {all:?}"));
            dec.array(&s["y"]).unwrap().to_f64()
        };
        let held = curve(0, "Active limit: Channel 3, monitor");
        let control = curve(0, "Control");
        let (measured, target) = (curve(1, "Measured"), curve(1, "Target"));
        let (mut low, mut nearest) = (false, f64::NEG_INFINITY);
        for k in 0..held.len() {
            assert!(
                held[k].is_nan() != control[k].is_nan(),
                "band {k}: one curve a band"
            );
            if !held[k].is_nan() {
                assert!(
                    (390.0..1010.0).contains(&bands[k]),
                    "band {k} is clear of the limit"
                );
                nearest = nearest.max(held[k]);
                low |= measured[k] < target[k];
            }
        }
        // the channel comes up to its limit on the worst of them and is over it on none
        assert!(nearest.abs() < 0.5, "at its limit: {held:?}");
        assert!(
            low,
            "the SRS plot shows the control under the target: {measured:?}"
        );
        let labels: Vec<&str> = view["regions"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|r| r["label"].as_str())
            .collect();
        assert!(labels.contains(&"Ch 3 Limit Active"), "{labels:?}");
        drawn += 1;
    }
    assert!(drawn > 0);
}

async fn run_id(c: &mut Client, cfg: Value) -> Value {
    c.ok("srs.configure", json!({"config": cfg})).await["state"]["run_id"].clone()
}

async fn wait_end(c: &mut Client, id: &Value) -> Value {
    let i = c
        .wait_for("the run's end", LONG, |e| {
            e.topic() == "srs.state" && &e.data()["run_id"] == id && e.data()["state"] == "finished"
        })
        .await;
    c.events[i].data().clone()
}

async fn rows(c: &mut Client) -> Vec<Value> {
    c.ok("srs.pulses", json!({})).await["pulses"]
        .as_array()
        .unwrap()
        .clone()
}

/// The law file `<name>.wasm` built by scripts/build_laws.sh.
fn law_file(name: &str) -> PathBuf {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().unwrap();
    exe.ancestors()
        .skip(1)
        .map(|d| d.join("wasm32-wasip2").join("release").join(&file))
        .find(|p| p.is_file())
        .unwrap_or_else(|| panic!("{file} is not built; run scripts/build_laws.sh"))
}

async fn import(c: &mut Client, name: &str) -> String {
    let r = c
        .ok(
            "laws.import",
            json!({"path": law_file(name).display().to_string()}),
        )
        .await;
    r["law"]["id"].as_str().unwrap().to_owned()
}

/// Every band of a pulse within `db` of the target at its level.
fn within(r: &Value, db: f64) -> bool {
    r["worst_err_db"].as_f64().is_some_and(|w| w.abs() <= db)
}

/// srs-1: AUTO with the default law completes; every band within ±3 dB at full
/// level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn auto_with_the_default_law_completes_inside_the_band() {
    let schema = Schema::load();
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let id = run_id(&mut c, config("auto")).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    schema.assert_valid(&end, Some("srsState"));
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(end["identification"]["passed"], true, "{end}");
    assert!(end["prediction"]["drive_vpk"].as_f64().unwrap() > 0.0);
    let rows = rows(&mut c).await;
    for r in &rows {
        schema.assert_valid(r, Some("srsRow"));
        assert!(r["drive_vpk"].as_f64().unwrap() > 0.0, "{r}");
        assert_eq!(r["law"]["used"], true, "{r}");
    }
    for r in rows.iter().filter(|r| r["scheduled_db"] == 0) {
        assert!(within(r, 3.0), "{r}");
    }
}

/// An arm over a shaker's ratings, acknowledged, logs the acknowledgement before
/// the run folder opens; the folder's log keeps who acknowledged and what.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_acknowledged_arm_keeps_its_sender_in_the_run_folder() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["feasibility"] = json!({
        "shaker": {"name": "Bench shaker", "manufacturer": "", "model": "", "notes": "",
                   "force_random": null, "force_sine": null, "force_shock": {"value": 4000, "basis": "Peak"},
                   "max_velocity_ips": {"value": 70, "basis": "Peak"},
                   "max_displacement_in_pp": {"value": 1e-6, "basis": "Peak"},
                   "max_accel_bare_g": {"value": 100, "basis": "Peak"},
                   "armature_mass_lb": 45, "overturning_moment_limit_lbf_in": null, "custom": []},
        "moving_mass_lb": {"armature": 45, "slip_table": 0, "drive_adapter": 0, "fixturing": 0,
                           "test_article": 5}
    });
    let id = run_id(&mut c, cfg).await;
    assert_eq!(
        c.refused("srs.arm", json!({})).await["reason"],
        "feasibility_exceeded"
    );
    c.ok(
        "srs.arm",
        json!({"override_ack": "displacement checked on the bench"}),
    )
    .await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    let log = record_log(&end).await;
    let ack = logged(&log, "what", "feasibility_exceeded");
    assert_eq!(ack["kind"], "override", "{ack}");
    assert_eq!(ack["data"]["by"], "Shell (controller)", "{ack}");
}

/// A service built as the program builds it (a data root and no records root)
/// records every run in its run folder under its data root, at the station's
/// rate, a shot for each step to the identification's level, one for the identification and one for every pulse. (Before the run
/// record, this was the module's own capture, switched on in the setup.)
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_srs_run_records_under_the_data_root_at_the_station_rate() {
    let mut o = real(Duration::from_secs(30));
    o.capture_root = None;
    // With no clock the identification's steps come faster than the disk.
    o.record.stream_buffer_s = 120.0;
    let root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let id = run_id(&mut c, config("auto")).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let n = rows(&mut c).await.len();
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    assert_eq!(
        folder.parent(),
        Some(root.as_path()),
        "{}",
        folder.display()
    );
    let t0 = Instant::now();
    while !folder.join("end.json").is_file() {
        assert!(
            t0.elapsed() < Duration::from_secs(60),
            "the record did not end"
        );
        std::thread::sleep(Duration::from_millis(20));
    }
    let side: Value = serde_json::from_slice(
        &std::fs::read(folder.join("streams/inputs/stream.json")).expect("a stream"),
    )
    .unwrap();
    assert_eq!(side["fs_hz"], 20480.0, "{side}");
    let shots = side["shots"].as_array().unwrap();
    let steps = shots
        .iter()
        .take_while(|s| s["what"] == "identification_level")
        .count();
    assert_eq!(shots.len(), steps + n + 1, "{side}");
    assert_eq!(shots[steps]["what"], "identification");
    let frames = side["frames"].as_u64().unwrap();
    let width = side["channels"].as_array().unwrap().len() as u64;
    let bytes = std::fs::metadata(folder.join("streams/inputs/telemetry.f32"))
        .unwrap()
        .len();
    assert_eq!(bytes, frames * width * 4);
    assert!(folder.join("law/law.json").exists());
    let _ = std::fs::remove_dir_all(&root);
}

/// The identification's level is of the control's response: whatever the article's gain, its
/// peak comes out the asked number of dB under the full-level synthesis.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_identification_brings_the_control_to_its_level() {
    for level_db in [-20.0, -12.0] {
        let mut o = real(Duration::from_secs(30));
        o.record.stream_buffer_s = 120.0;
        let addr = serve(Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let mut cfg = config("auto");
        cfg["identification"]["level_db"] = json!(level_db);
        let id = run_id(&mut c, cfg).await;
        c.ok("srs.start", json!({})).await;
        let end = wait_end(&mut c, &id).await;
        let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
        let t0 = Instant::now();
        while !folder.join("end.json").is_file() {
            assert!(t0.elapsed() < LONG, "the record did not end");
            std::thread::sleep(Duration::from_millis(20));
        }
        let read = |name: &str| std::fs::read(folder.join(name)).unwrap();
        let setup: Value = serde_json::from_slice(&read("setup.json")).unwrap();
        let full = setup["resolved"]["synthesis"]["pulse"]["peak_g"]
            .as_f64()
            .unwrap();
        let side: Value = serde_json::from_slice(&read("streams/inputs/stream.json")).unwrap();
        let shot = side["shots"]
            .as_array()
            .unwrap()
            .iter()
            .find(|s| s["what"] == "identification")
            .unwrap();
        let (at, n) = (
            shot["first_frame"].as_u64().unwrap() as usize,
            shot["frames"].as_u64().unwrap() as usize,
        );
        let peak = read("streams/inputs/telemetry.f32")
            .as_chunks::<4>()
            .0
            .iter()
            .skip(at)
            .take(n)
            .map(|b| f32::from_le_bytes(*b).abs())
            .fold(0.0, f32::max);
        let off = 20.0 * (f64::from(peak) / full).log10() - level_db;
        assert!(off.abs() < 2.0, "{level_db} dB: {off:.2} dB off it");
    }
}

/// Out of reach of the drive ceiling nothing is identified, and the run says why; the
/// operator's own cap under what the level needs identifies at the cap and says so.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_identification_short_of_its_level_says_so() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["limits"] = json!({"drive_vpk_ceiling": 0.02, "drive_vpk_abort": 0.03});
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "held", "{end}");
    let said = end["end"]["message"].as_str().unwrap();
    assert!(
        said.contains("At the drive ceiling") || said.contains("at the drive ceiling"),
        "{said}"
    );

    let mut cfg = config("auto");
    cfg["identification"]["max_vpk"] = json!(0.02);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    let played = end["identification"]["drive_vpk"].as_f64().unwrap();
    assert!((played - 0.02).abs() < 1e-9, "{end}");
    let log = record_log(&end).await;
    assert!(
        log.iter().any(|e| e["text"]
            .as_str()
            .is_some_and(|t| t.contains("held at its 0.0200 V pk cap"))),
        "{log:?}"
    );
}

/// The identification is drawn while it plays, with either burst: the gain and the
/// coherence are estimated from what has been heard so far, as the identification itself
/// estimates them, and the inputs' own samples are shown as they come.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_identification_is_drawn_while_it_plays() {
    for excitation in ["shaped", "standard_pulse"] {
        let schema = Schema::load();
        let mut o = real(Duration::from_secs(30));
        o.sim_speed = 1.0;
        let addr = serve(Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let plots = json!({"rate_hz": 10, "plots": [
            {"id": "f", "quantity": "frf"}, {"id": "c", "quantity": "coherence"},
            {"id": "t", "quantity": "time", "channels": "control", "window_s": 2},
            {"id": "s", "quantity": "spectrogram"}]});
        schema.assert_valid(&plots, Some("srsSubscribeParams"));
        let r = c.ok("srs.subscribe", plots).await;
        schema.assert_valid(&r, Some("srsSubscribeResult"));
        assert_eq!(r["plots"][2]["window_s"], 2);
        let mut cfg = config("auto");
        cfg["identification"]["excitation"] = json!(excitation);
        cfg["identification"]["review"] = json!(true);
        cfg["identification"]["nfft"] = json!(8192);
        let id = run_id(&mut c, cfg).await;
        c.ok("srs.start", json!({})).await;
        let drawn = |e: &support::Event, id: &str| {
            let plots = e.data()["plots"].as_array().unwrap();
            let plot = plots.iter().find(|p| p["id"] == id).unwrap();
            let some = plot["views"][0]["series"]
                .as_array()
                .is_some_and(|s| !s.is_empty());
            if some {
                support::first_series(e, id).1
            } else {
                Vec::new()
            }
        };
        let i = c
            .wait_for("the gain before the end", LONG, |e| {
                e.topic() == "srs.data" && e.data()["phase"] == "sysid" && drawn(e, "f").len() > 100
            })
            .await;
        let e = &c.events[i];
        schema.assert_valid(e.data(), Some("srsData"));
        assert!(
            drawn(e, "c").len() > 100,
            "the coherence comes with the gain"
        );
        assert!(drawn(e, "t").len() > 100, "the samples are drawn");
        assert_eq!(e.data()["plots"][3]["channels"], json!([1]));
        assert_eq!(e.data()["plots"][3]["views"][0]["view"], "spectrogram");
        // The last estimate is the identification's own, sent once it has ended. What was
        // heard on the way there was of the same article.
        let j = c
            .wait_for("the gain at the hold", LONG, |e| {
                e.topic() == "srs.data"
                    && e.data()["state"] == "review"
                    && drawn(e, "f").len() > 100
            })
            .await;
        let before = (i..j)
            .rev()
            .map(|k| &c.events[k])
            .find(|e| {
                // The floor is the finished identification's.
                e.topic() == "srs.data"
                    && drawn(e, "f").len() > 100
                    && e.data()["plots"][0]["views"][0]["series"]
                        .as_array()
                        .is_some_and(|s| s.len() == 1)
            })
            .unwrap();
        let (a, b) = (drawn(before, "f"), drawn(&c.events[j], "f"));
        assert_eq!(a.len(), b.len());
        let mut off: Vec<f64> = a
            .iter()
            .zip(&b)
            .filter(|(a, b)| **a > 0.0 && **b > 0.0)
            .map(|(a, b)| (20.0 * (a / b).log10()).abs())
            .collect();
        off.sort_by(f64::total_cmp);
        let middle = off[off.len() / 2];
        assert!(middle < 1.0, "{excitation}: {middle} dB apart");
        c.ok("srs.abort", json!({})).await;
        wait_end(&mut c, &id).await;
    }
}

/// The review after the identification: the drive and the control's peak it predicts are
/// those the run then has, every limited channel says whether its limit will be active, a
/// channel with no limit has no line about one, and the run log keeps it whole.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_review_predicts_the_run_and_says_which_limits_will_be_active() {
    let schema = Schema::load();
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let named = |index: u32| {
        let mut r = row(index, "monitor");
        r["description"] = json!(format!("gauge {index}"));
        r
    };
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [
            row(1, "control"), row(2, "drive"), named(3), named(4), named(5), named(6)]}),
    )
    .await;
    let mut cfg = config("auto");
    cfg["identification"]["review"] = json!(true);
    cfg["limit_channels"] = json!({"headroom_db": 0, "channels": [
        {"channel": 3, "bound": {"kind": "flat", "accel_g": 1}},
        {"channel": 4, "bound": {"kind": "flat", "accel_g": 50}}]});
    cfg["limits"]["monitors"] = json!([
        {"channel": 5, "unit": "g", "peak_ceiling": 9.9, "kind": "between_pulse"}]);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let i = c
        .wait_for("the review", LONG, |e| {
            e.topic() == "srs.state" && e.data()["state"] == "review"
        })
        .await;
    let state = c.events[i].data().clone();
    schema.assert_valid(&state, Some("srsState"));
    let review = state["review"].clone();
    println!("{review:#}");
    assert_eq!(review["level_db"], 0);
    let line = |channel: u32| {
        let r = review["rows"]
            .as_array()
            .unwrap()
            .iter()
            .find(|r| r["channel"] == channel)
            .unwrap();
        (
            r["mark"].as_str().unwrap().to_owned(),
            r["flags"].to_string(),
        )
    };
    assert_eq!(line(1).1, "[]", "{review}");
    assert_eq!(line(3).0, "limiting", "{review}");
    assert!(line(3).1.contains("Limit will be active from "), "{review}");
    assert!(line(4).1.contains("Limit will not be active: "), "{review}");
    assert!(line(5).1.contains("Limit will not be active: "), "{review}");
    assert!(!line(6).1.contains("imit"), "{review}");
    assert_eq!(review["controls"][0], 3, "the problem first: {review}");
    c.ok("srs.proceed", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["review"], review, "the finished run keeps it");
    assert!(end["notch"]["notched_bands"].as_u64().unwrap() > 0, "{end}");
    // The notch the review read is the one the run then planned.
    let log = record_log(&end).await;
    let seeded = log.iter().find(|e| e["data"]["seeded"] == true).unwrap();
    let asked = seeded["data"]["drive_vpk"].as_f64().unwrap();
    let said = review["drive"]["peak_v"].as_f64().unwrap();
    assert!((said / asked - 1.0).abs() < 1e-3, "{said} against {asked}");

    // With no limit holding it, the run does what the review said it would.
    let mut cfg = config("auto");
    cfg["identification"]["review"] = json!(true);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    c.wait_for("the second review", LONG, |e| {
        e.topic() == "srs.state" && e.data()["run_id"] == id && e.data()["state"] == "review"
    })
    .await;
    c.ok("srs.proceed", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let rows = rows(&mut c).await;
    let last = rows.last().unwrap();
    let r = &end["review"];
    println!("{r:#} {last:#} {:#}", rows[0]);
    let near = |a: &Value, b: &Value, share: f64| {
        let (a, b) = (a.as_f64().unwrap(), b.as_f64().unwrap());
        assert!((a - b).abs() <= share * b, "{a} against {b}: {r} {last}");
    };
    near(&r["drive"]["peak_v"], &last["drive_vpk"], 0.25);
    near(&r["rows"][0]["peak"], &last["peak_g"], 0.25);
}

/// A schedule above full level has its notch planned for its top: a limit the pulse meets
/// only there is active before the first pulse, not after one has passed it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_met_only_above_full_level_is_planned_for() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok(
        "channels.set",
        json!({"revision": rev, "channels": [
            row(1, "control"), row(2, "drive"), row(3, "monitor")]}),
    )
    .await;
    for (levels, active) in [(json!([-6, 0]), false), (json!([0, 6]), true)] {
        let mut cfg = config("auto");
        cfg["schedule"] = json!({"mode": "auto", "levels_db": levels, "pulses": [1, 1],
                                 "advance": "count"});
        cfg["limit_channels"] = json!({"headroom_db": 0, "channels": [
            {"channel": 3, "bound": {"kind": "flat", "accel_g": 3.5}}]});
        let id = run_id(&mut c, cfg).await;
        c.ok("srs.arm", json!({"above_spec_confirmed": true})).await;
        c.ok("srs.start", json!({})).await;
        let end = wait_end(&mut c, &id).await;
        let notched = end["notch"]["notched_bands"].as_u64().unwrap() > 0;
        assert_eq!(notched, active, "{end}");
        let review = end["review"]["rows"][1]["flags"][0].as_str().unwrap();
        assert_eq!(review.contains("Limit will be active"), active, "{review}");
    }
}

/// Every command the seat holder sends a manual run is logged with its sender:
/// the arm, the start, a fire and a level step.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn every_logged_command_names_its_sender() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let id = run_id(&mut c, config("manual")).await;
    c.ok("srs.arm", json!({})).await;
    c.ok("srs.start", json!({})).await;
    c.wait_for("waiting", LONG, |e| {
        e.topic() == "srs.state"
            && e.data()["phase"] == "waiting"
            && e.data()["prediction"].is_object()
    })
    .await;
    c.ok_when_ready("srs.fire", json!({}), LONG).await;
    c.ok_when_ready("srs.level", json!({"delta_db": 1}), LONG)
        .await;
    c.ok("srs.stop", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    let log = record_log(&end).await;
    assert_sent_by(
        &log,
        &[
            ("kind", "station"),
            ("action", "start"),
            ("action", "fire"),
            ("kind", "level"),
        ],
        "Shell (controller)",
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn manual_moves_and_an_early_fire_then_the_stop() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("manual");
    cfg["spacing"]["cooling_s"] = json!(0.5);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    c.wait_for("waiting", LONG, |e| {
        e.topic() == "srs.state"
            && e.data()["phase"] == "waiting"
            && e.data()["prediction"].is_object()
    })
    .await;
    c.ok("srs.fire", json!({})).await;
    assert_eq!(c.refused("srs.fire", json!({})).await["reason"], "not_yet");
    assert_eq!(
        c.ok("srs.level", json!({"delta_db": 1})).await["level_db"],
        -11
    );
    assert_eq!(
        c.ok("srs.level", json!({"delta_db": -1})).await["level_db"],
        -12
    );
    assert_eq!(c.ok("srs.level", json!({"rung": 2})).await["level_db"], 0);
    tokio::time::sleep(Duration::from_millis(600)).await;
    c.ok("srs.fire", json!({})).await;
    c.wait_for("two pulses", LONG, |e| {
        e.topic() == "srs.state" && e.data()["pulses"]["fired"] == 2
    })
    .await;
    c.ok("srs.stop", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    c.pump(Duration::from_millis(500)).await;
    let rows = rows(&mut c).await;
    assert_eq!(rows.len(), 2, "nothing fired after the stop");
    assert_eq!(rows[1]["scheduled_db"], 0);
    let events = c.of_topic("srs.pulse");
    assert_eq!(events.len(), 2, "one pulse event per row");
    for (e, r) in events.iter().zip(&rows) {
        assert_eq!(&e.data()["pulse"], r);
    }
}

/// srs-3: an observer's abort in the wait ends the run within a poll; nothing
/// after.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_observer_abort_in_the_wait() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    let mut obs = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["spacing"]["cooling_s"] = json!(5);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    c.wait_for("the first pulse", LONG, |e| {
        e.topic() == "srs.state"
            && e.data()["pulses"]["fired"] == 1
            && e.data()["phase"] == "waiting"
    })
    .await;
    let t0 = Instant::now();
    obs.ok("srs.abort", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert!(
        t0.elapsed() < Duration::from_millis(500),
        "{:?}",
        t0.elapsed()
    );
    assert_eq!(end["end"]["outcome"], "operator_abort");
    assert_eq!(end["pulses"]["fired"], 1);
}

/// srs-4: a displacement ceiling under the full-level prediction aborts at the
/// first full-level pulse, predicted. The law moves the table between pulses, so
/// the value is the prediction for the table in force then, which the state
/// carries: the full-level prediction is the table in force's, not the seed's.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_displacement_ceiling_under_the_prediction_aborts_predicted() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    // The full-level prediction, from a run held at review.
    let mut probe = config("auto");
    probe["identification"]["review"] = json!(true);
    let id = run_id(&mut c, probe).await;
    c.ok("srs.start", json!({})).await;
    c.wait_for("review", LONG, |e| {
        e.topic() == "srs.state" && e.data()["run_id"] == id && e.data()["state"] == "review"
    })
    .await;
    c.ok("srs.proceed", json!({})).await;
    let i = c
        .wait_for("the prediction", LONG, |e| {
            e.topic() == "srs.state"
                && e.data()["run_id"] == id
                && e.data()["prediction"].is_object()
        })
        .await;
    let x0 = c.events[i].data()["prediction"]["displacement_pk_pk_in"]
        .as_f64()
        .unwrap();
    c.ok("srs.abort", json!({})).await;
    wait_end(&mut c, &id).await;
    let mut cfg = config("auto");
    cfg["limits"]["kinematic"] = json!({"disp_pp_in": 0.9 * x0});
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    let trip = &end["end"]["trip"];
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    assert_eq!(trip["kind"], "kinematic");
    assert_eq!(trip["axis"], "displacement");
    assert_eq!(trip["predicted"], true);
    assert_eq!(trip["at_level_db"], 0);
    // The state's prediction is the one the trip was judged on.
    let predicted = end["prediction"]["displacement_pk_pk_in"].as_f64().unwrap();
    assert!(
        (trip["value"].as_f64().unwrap() / predicted - 1.0).abs() < 0.005,
        "{trip} against the state's {predicted}"
    );
    assert!(trip["value"].as_f64().unwrap() > 0.9 * x0, "{trip}");
    let rows = rows(&mut c).await;
    assert!(
        rows.iter().all(|r| r["scheduled_db"] != 0),
        "nothing fired at full level"
    );
}

/// srs-5: the controlling socket closed holds firing and safe-stops at the grace;
/// separately, the service's shutdown safe-stops the run.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_controller_lost_and_the_shutdown_safe_stop() {
    let timeout = Duration::from_millis(1500);
    let svc = Service::with_options(real(timeout));
    let addr = serve(svc.clone()).await;
    let mut obs = Client::connect(addr).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["spacing"]["cooling_s"] = json!(0.3);
    let id = run_id(&mut c, cfg.clone()).await;
    c.ok("srs.start", json!({})).await;
    obs.wait_for("a pulse", LONG, |e| {
        e.topic() == "srs.state" && e.data()["pulses"]["fired"] == 1
    })
    .await;
    drop(c);
    let end = wait_end(&mut obs, &id).await;
    assert_eq!(end["end"]["outcome"], "safe_stop");
    assert!(end["pulses"]["fired"].as_u64().unwrap() <= 2);

    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    c.wait_for("a pulse", LONG, |e| {
        e.topic() == "srs.state" && e.data()["run_id"] == id && e.data()["pulses"]["fired"] == 1
    })
    .await;
    svc.shutdown().await;
    let s = c.ok("srs.state", json!({})).await;
    assert_eq!(s["end"]["outcome"], "safe_stop");
}

/// srs-6: an imported law whose later calls run past their budget: three misses
/// in a row end the run (`law_fault`, `over_budget`, 3).
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_slow_law_ends_the_run_after_three_misses() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let law = import(&mut c, "law_fixture_srs_misbehave").await;
    let mut cfg = config("auto");
    cfg["control"] = json!({"law": {"id": law, "params": {"mode": "sleep_after"}}});
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "law_fault", "{end}");
    assert_eq!(end["end"]["trip"]["reason"], "over_budget");
    assert_eq!(end["end"]["trip"]["consecutive"], 3);
    assert_eq!(end["law"]["misses"], 3, "{end}");
    let rows = rows(&mut c).await;
    assert!(
        rows.iter().skip(2).all(|r| r["law"]["used"] == false),
        "{rows:?}"
    );
}

/// srs-7: the imported template meets srs-1's criteria; the built-in law and the
/// imported `shock-srs-ratio` drive alike: the same outcome, pulse count and rows.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_template_meets_the_default_and_the_built_in_law_matches_its_file() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let template = import(&mut c, "law_fixture_srs_template").await;
    let mut cfg = config("auto");
    cfg["control"] = json!({"law": {"id": template}});
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    for r in rows(&mut c).await.iter().filter(|r| r["scheduled_db"] == 0) {
        assert!(within(r, 3.0), "{r}");
    }

    let file = import(&mut c, "hertzforge_law_shock_srs_ratio").await;
    let mut runs = Vec::new();
    for law in ["srs_ratio".to_owned(), file] {
        let mut cfg = config("auto");
        cfg["control"] = json!({"law": {"id": law}});
        let id = run_id(&mut c, cfg).await;
        c.ok("srs.start", json!({})).await;
        let end = wait_end(&mut c, &id).await;
        let rows: Vec<Value> = rows(&mut c)
            .await
            .into_iter()
            .map(|mut r| {
                // The time and the call's length are the run's own.
                r["at_s"] = Value::Null;
                r["law"]["call_ms"] = Value::Null;
                r
            })
            .collect();
        runs.push((
            end["end"]["outcome"].clone(),
            end["pulses"]["fired"].clone(),
            rows,
        ));
    }
    assert_eq!(runs[0], runs[1]);
}

/// srs-8: exclusion against Random and classical shock both ways on the real
/// services, and the drive verbs refused once shutdown begins.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn exclusion_and_shutting_down() {
    let svc = Service::with_options(real(Duration::from_secs(30)));
    let addr = serve(svc.clone()).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    run_id(&mut c, config("manual")).await;
    c.ok("srs.arm", json!({})).await;
    let random = sim_config("auto", json!([{"db": 0, "dwell_s": null}]), 2.0);
    assert_eq!(
        c.refused("random.configure", json!({"config": random}))
            .await["reason"],
        "run_active"
    );
    c.ok("srs.stop", json!({})).await;
    c.ok("random.configure", json!({"config": random})).await;
    c.ok("random.arm", json!({})).await;
    assert_eq!(
        c.refused("srs.configure", json!({"config": config("manual")}))
            .await["reason"],
        "run_active"
    );
    c.ok("random.stop", json!({})).await;
    svc.shutdown().await;
    for m in ["srs.arm", "srs.start", "srs.fire", "srs.proceed"] {
        assert_eq!(c.refused(m, json!({})).await["reason"], "shutting_down");
    }
}

/// srs-9: the template law with its correction off and its seed 4 dB low cannot
/// bring the bands in: `not_converged` at the iteration limit.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_law_that_does_not_correct_ends_not_converged() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let law = import(&mut c, "law_fixture_srs_template").await;
    let mut cfg = config("auto");
    cfg["envelope"] = json!({"alarm_db": [3, 3], "abort_db": [9, 6]});
    cfg["control"] = json!({"law": {"id": law, "params": {"correct": false, "seed_error_db": -4}}});
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "not_converged", "{end}");
    assert_eq!(end["end"]["trip"]["limit"], "per_level");
    assert_eq!(end["end"]["pulse"], 4);
    assert_eq!(end["end"]["level_db"], -12);
    for r in rows(&mut c).await {
        assert_eq!(r["passed"], false, "{r}");
        assert_eq!(r["abort_bands"], 0, "the bands alarm but do not abort: {r}");
    }
}

/// srs-10: a drive abort under the identified full-level drive ends the run before
/// any pulse, predicted.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_drive_abort_under_the_prediction_ends_the_run_before_a_pulse() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["limits"] = json!({"drive_vpk_ceiling": 0.05, "drive_vpk_abort": 0.06});
    cfg["identification"]["max_vpk"] = json!(0.005);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    assert_eq!(end["end"]["trip"]["kind"], "drive_vpk");
    assert_eq!(end["end"]["trip"]["predicted"], true);
    assert_eq!(end["end"]["trip"]["pulse"], 0);
    assert_eq!(end["end"]["trip"]["abort_vpk"], 0.06);
    assert!(end["end"]["trip"]["vpk"].as_f64().unwrap() > 0.06, "{end}");
    assert!(
        end["end"]["message"]
            .as_str()
            .unwrap()
            .contains("at full level; the drive abort is 0.06 V pk"),
        "{end}"
    );
    assert_eq!(end["pulses"]["fired"], 0);
}

/// srs-11: AUTO pulse starts never closer than the time between pulses.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn auto_pulses_are_spaced_at_the_time_between_pulses() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["spacing"]["cooling_s"] = json!(0.4);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let starts: Vec<f64> = rows(&mut c)
        .await
        .iter()
        .map(|r| r["at_s"].as_f64().unwrap())
        .collect();
    assert!(starts.len() >= 7);
    for w in starts.windows(2) {
        assert!(w[1] - w[0] >= 0.4 - 0.005, "pulses {} s apart", w[1] - w[0]);
    }
}

/// A between-pulse monitor on the control row, under the pulse's peak, holds the next
/// pulses under the level: the control row is measured like any other input (it was
/// not), and the finished run says a limit held its full-level pulses.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_monitor_on_the_control_row_holds_the_next_pulse_and_the_end_says_so() {
    let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c).await;
    let mut cfg = config("auto");
    cfg["schedule"] = json!({"mode": "auto", "levels_db": [0], "pulses": [3],
                             "advance": "count", "max_pulses_per_level": 3});
    cfg["limits"]["monitors"] =
        json!([{"channel": 1, "unit": "g", "peak_ceiling": 0.5, "kind": "between_pulse"}]);
    let id = run_id(&mut c, cfg).await;
    c.ok("srs.start", json!({})).await;
    let end = wait_end(&mut c, &id).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let words = end["end"]["message"].as_str().unwrap();
    assert!(words.contains("held"), "{words}");
    let rows = rows(&mut c).await;
    assert!(
        rows[1..]
            .iter()
            .all(|r| r["limit_scale"].as_f64().unwrap() < 1.0),
        "{rows:?}"
    );
}

/// An overloaded input ends the run as that, naming the channel, while it identifies
/// (before any pulse) and on a pulse.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_input_overload_ends_the_run_and_names_the_channel() {
    for (range_g, pulses_before) in [(0.001, false), (0.5, true)] {
        let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let mut control = row(1, "control");
        control["range_max"] = json!(range_g);
        let rev = c.ok("channels.get", json!({})).await["revision"].clone();
        let table = json!({"revision": rev, "channels": [control, row(2, "drive")]});
        c.ok("channels.set", table).await;
        let id = run_id(&mut c, config("auto")).await;
        c.ok("srs.start", json!({})).await;
        let end = wait_end(&mut c, &id).await;
        Schema::load().assert_valid(&end, Some("srsState"));
        assert_eq!(end["end"]["outcome"], "aborted", "{range_g} g: {end}");
        let message = end["end"]["message"].as_str().unwrap();
        assert!(
            message.contains("nput overload on channel 1"),
            "{range_g} g: {message}"
        );
        let trip = &end["end"]["trip"];
        assert_eq!(trip["kind"], "input_overload", "{end}");
        assert_eq!(trip["channel"], 1, "{end}");
        assert!(trip["value"].as_f64() >= trip["limit"].as_f64(), "{end}");
        let pulses = rows(&mut c).await.len();
        assert_eq!(pulses > 0, pulses_before, "{range_g} g: {pulses} pulses");
    }
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there, and on at
/// the next level they end it. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn aborts_off_at_the_first_level_leave_the_abort_to_the_next() {
    for (off, at) in [(json!([]), -12.0), (json!([-12]), -6.0)] {
        let addr = serve(Service::with_options(real(Duration::from_secs(30)))).await;
        let mut c = Client::connect(addr).await;
        controller(&mut c).await;
        let mut cfg = config("auto");
        cfg["envelope"] = json!({"alarm_db": [0.005, 0.005], "abort_db": [0.01, 0.01]});
        cfg["schedule"]["advance"] = json!("count");
        cfg["schedule"]["aborts_off_db"] = off;
        let id = run_id(&mut c, cfg).await;
        c.ok("srs.start", json!({})).await;
        let end = wait_end(&mut c, &id).await;
        assert_eq!(support::ended_by_a_band(&end), at, "{}", end["end"]);
    }
}
