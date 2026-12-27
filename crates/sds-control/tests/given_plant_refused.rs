//! A plant given to the simulator as a file (`station.select` with
//! `simulator.plant`) is played by Random and MIMO Random only. Every other test
//! type refuses its arm, or its start where the start is what puts it on the
//! station, while the simulator holds one: a run on the type's own model would not
//! be a run on the plant the station names. The refusal names the plant and the test
//! type, and it is gone once the simulator is selected without the plant.

mod support;

use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_playback::file::write_folder;
use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::PathBuf;
use std::time::{Duration, Instant};
use support::{mmix, modal, msine, options, serve, Client};

/// The name of the plant `support::plant_file` writes.
const PLANT: &str = "Four by four";

fn opts() -> ServiceOptions {
    options(
        FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        ))),
        0.0,
        Duration::from_secs(60),
        Duration::from_secs(5),
    )
}

fn row(index: u32, role: &str, description: &str) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": description, "role": role,
        "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
        "range_max": if drive { 10 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

fn three() -> Vec<Value> {
    vec![
        row(1, "control", "Control"),
        row(2, "monitor", "Monitor"),
        row(3, "drive", "Drive"),
    ]
}

/// The simulator with no plant from a file.
fn plain() -> Value {
    json!({"kind": "sim"})
}

/// Claim control, select the simulator without a plant and set `rows`.
async fn controller(c: &mut Client, rows: Vec<Value>) {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", plain()).await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

/// The folder of `test`'s own that its plant file is written into.
fn scratch(test: &str) -> PathBuf {
    std::env::temp_dir().join(format!(
        "sds-control-given-plant-{}-{test}",
        std::process::id()
    ))
}

/// With the test type configured on the simulator: select the simulator holding a
/// plant from a file, and `verb` is refused for it, naming the plant and `module`;
/// select the simulator with `without` (no plant) and `verb` is taken. The answer to
/// the second call, which leaves the run armed or started for the caller to end.
async fn gate(c: &mut Client, test: &str, verb: &str, module: &str, without: Value) -> Value {
    let dir = scratch(test);
    let (path, sha256) = support::plant_file(&dir);
    let held = c
        .ok(
            "station.select",
            json!({"kind": "sim", "simulator": {"plant": {"path": path, "sha256": sha256}}}),
        )
        .await;
    assert_eq!(held["selected"]["simulator"]["plant"]["name"], PLANT);
    let e = c.refused(verb, json!({})).await;
    assert_eq!(e["code"], "refused", "{verb}: {e}");
    assert_eq!(e["reason"], "arm_refused", "{verb}: {e}");
    let words = e["message"].as_str().unwrap();
    assert!(
        words.contains(&format!("the structure \"{PLANT}\" from a file"))
            && words.contains(&format!(
                ", and {module} does not play a structure from a file"
            )),
        "{verb}: the refusal names the plant and the test type: {words}"
    );
    assert_eq!(e["detail"]["plant"], PLANT, "{verb}: {e}");
    let cleared = c.ok("station.select", without).await;
    assert!(
        cleared["selected"]["simulator"].get("plant").is_none(),
        "{cleared}"
    );
    let r = c.call(verb, json!({})).await;
    let _ = std::fs::remove_dir_all(&dir);
    assert!(
        r.get("error").is_none(),
        "{verb}: refused on the simulator without the plant: {}",
        r["error"]
    );
    r["result"].clone()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn sine_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, three()).await;
    c.ok(
        "sine.configure",
        json!({"config": {
            "title": "Gate",
            "profile": {"rows": [{"freq_hz": 250, "quantity": "accel_g", "value": 0.2},
                                 {"freq_hz": 350, "quantity": "accel_g", "value": 0.4}],
                        "alarm_db": [1.5, 1.5], "abort_db": [3, 3]},
            "test": {"kind": "sweep", "band_hz": [300, 320],
                     "rate": {"law": "log", "oct_per_min": 3}, "start_hz": 300,
                     "direction": "up", "end": {"sweeps": 2}},
            "acquisition": {"fs_hz": 4096, "tick_ms": 100},
            "schedule": {"mode": "auto", "levels_db": [-6, 0], "per_level": {"sweeps": 1},
                         "full_level": {"sweeps": 1}},
            "identification": {"review": false},
            "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
        }}),
    )
    .await;
    // Without the plant the run arms.
    gate(&mut c, "sine", "sine.arm", "Sine", plain()).await;
    c.ok("sine.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn classical_shock_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it(
) {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, three()).await;
    c.ok(
        "shock.configure",
        json!({"config": {
            "title": "Gate",
            "pulse": {"shape": "half_sine", "amplitude_g": 1, "duration_ms": 11},
            "acquisition": {"fs_hz": 2048,
                            "srs": {"f_lo_hz": 20, "f_hi_hz": 800, "bands_per_octave": 3,
                                    "band_tol_db": 3}},
            "schedule": {"mode": "auto", "levels_db": [-6, 0], "pulses": [1, 1],
                         "advance": "count"},
            "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
            "identification": {"duration_s": 0.5, "nfft": 512, "band_hz": [4, 800],
                               "review": false},
            "control": {"band_hz": [4, 800]},
            "limits": {"drive_vpk_ceiling": 2, "drive_vpk_abort": 3}
        }}),
    )
    .await;
    // Without the plant the run arms.
    gate(&mut c, "shock", "shock.arm", "Classical Shock", plain()).await;
    c.ok("shock.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn srs_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, three()).await;
    c.ok(
        "srs.configure",
        json!({"config": {
            "title": "Gate", "target": {"kind": "flat", "accel_g": 2},
            "bands": {"f_lo_hz": 200, "f_hi_hz": 800, "bands_per_octave": 3, "q": 10},
            "acquisition": {"fs_hz": 2048, "ring_out_s": 0.02},
            "schedule": {"mode": "auto", "levels_db": [-6, 0], "pulses": [1, 1],
                         "advance": "count"},
            "spacing": {"cooling_s": 0.05, "settling_s": 0, "compute_s": 0},
            "identification": {"nfft": 256, "review": false},
            "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
        }}),
    )
    .await;
    // Without the plant the run arms.
    gate(&mut c, "srs", "srs.arm", "SRS", plain()).await;
    c.ok("srs.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn twr_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, three()).await;
    let fs = 2048.0;
    let text: String = (0..160)
        .map(|i| {
            let t = i as f64 / fs;
            let v = 0.4 * (-t / 0.03f64).exp() * (2.0 * std::f64::consts::PI * 150.0 * t).sin();
            format!("{v}\n")
        })
        .collect();
    let sha = c
        .ok(
            "twr.reference.import",
            json!({"text": text, "fs_hz": fs, "name": "field"}),
        )
        .await["reference"]["sha256"]
        .clone();
    c.ok(
        "twr.configure",
        json!({"config": {
            "title": "Gate", "reference": {"sha256": sha}, "pads": {"pre": 32, "post": 64},
            "identification": {"drive_vrms": 0.1, "duration_s": 0.5, "nfft": 256,
                               "band_hz": [20, 800], "review": false},
            "schedule": {"mode": "auto", "levels_db": [-6, 0], "gate_pct": 5.5},
            "run": {"schedule": "once"},
            "limits": {"drive_vpk_ceiling": 5}
        }}),
    )
    .await;
    // Without the plant the run arms.
    gate(&mut c, "twr", "twr.arm", "TWR", plain()).await;
    c.ok("twr.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mixed_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    controller(&mut c, three()).await;
    c.ok(
        "mixed.configure",
        json!({"config": {
            "title": "Gate",
            "parts": [
                {"id": "floor", "kind": "floor",
                 "breakpoints": [{"freq_hz": 100, "psd_g2_hz": 0.0005},
                                 {"freq_hz": 500, "slope_db_oct": 0}],
                 "alarm_db": [3, 3], "abort_db": [6, 6]},
                {"id": "t1", "name": "Blade", "kind": "tone",
                 "schedule": {"kind": "fixed", "freq_hz": 200}, "amplitude_g": 0.5}
            ],
            "exclusion_hz": 32,
            "acquisition": {"fs_hz": 4096, "n_pts": 256, "n_avg": 8, "tick_ms": 100},
            "schedule": {"mode": "auto", "levels": [{"db": -6, "dwell_s": 1}, {"db": 0}],
                         "full_level_s": 1},
            "control": {"pretest": {"averages": 2}, "review_after_sysid": false},
            "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}
        }}),
    )
    .await;
    // Without the plant the run arms.
    gate(&mut c, "mixed", "mixed.arm", "Mixed Mode", plain()).await;
    c.ok("mixed.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn recorder_start_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let mut o = opts();
    o.sim_speed = 1.0;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(
        &mut c,
        vec![row(1, "control", "Markers"), row(2, "monitor", "Tone")],
    )
    .await;
    c.ok(
        "recorder.configure",
        json!({"config": {
            "title": "Gate", "acquisition": {"fs_hz": 1000},
            "trigger": {"mode": "manual"},
            "capture": {"run_name": "gate"}
        }}),
    )
    .await;
    // Without the plant the recorder starts; it is stopped here.
    gate(&mut c, "recorder", "recorder.start", "Recorder", plain()).await;
    c.ok("recorder.stop", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn explorer_start_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let mut o = opts();
    o.sim_speed = 1.0;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    controller(
        &mut c,
        vec![
            row(1, "control", "Control"),
            row(2, "drive", "Drive"),
            row(3, "monitor", "Fixture"),
        ],
    )
    .await;
    c.ok(
        "explorer.configure",
        json!({"config": {
            "title": "Gate", "acquisition": {"fs_hz": 2048.0},
            "band_hz": [20, 800], "start_hz": 200, "max_drive_vpk": 0.5,
            "slew": {"freq_oct_per_s": 1, "drive_db_per_s": 200},
            "display": {"nfft": 1024}
        }}),
    )
    .await;
    // Without the plant the explorer starts; it is aborted here.
    gate(&mut c, "explorer", "explorer.start", "Explorer", plain()).await;
    c.ok("explorer.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_shock_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    let mut rows: Vec<Value> = (1..=4).map(|i| row(i, "control", "Control")).collect();
    rows.extend((5..=8).map(|i| row(i, "drive", "Drive")));
    for r in rows.iter_mut().take(4) {
        r["sensitivity_mv_per_eu"] = json!(1000);
        r["range_max"] = json!(1000);
    }
    controller(&mut c, rows).await;
    c.ok(
        "mimo_shock.configure",
        json!({"config": {
            "title": "Gate",
            "channels": {
                "controls": [{"channel": 1}, {"channel": 2}, {"channel": 3}, {"channel": 4}],
                "drives": (5..=8).map(|i| json!({"channel": i, "ceiling_vpk": 6, "abort_vpk": 9}))
                    .collect::<Vec<_>>(),
            },
            "target": {"kind": "waveform", "pulses": (0..4).map(|_| json!({
                "shape": "half_sine", "amplitude_g": 20, "duration_ms": 11})).collect::<Vec<_>>()},
            "acquisition": {"fs_hz": 12800, "record_len": 8192},
            "schedule": {"mode": "manual", "levels_db": [-12, -6, 0]},
            "spacing": {"cooling_s": 0.5, "settling_s": 0, "compute_s": 0},
            "identification": {"drive_vrms": 1, "frames": 40, "review": true},
        }}),
    )
    .await;
    // Without the plant the run arms, on the model the station sizes to the table,
    // which is the one it was configured on.
    gate(
        &mut c,
        "mimo_shock",
        "mimo_shock.arm",
        "MIMO Shock",
        plain(),
    )
    .await;
    c.ok("mimo_shock.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_sine_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(msine::opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    msine::controller(&mut c, 4, 0, 4).await;
    let cfg = msine::config(
        "sine-linear-4x4",
        4,
        0,
        4,
        msine::dwell(80.0, 2.0),
        "matrix",
    );
    c.ok("mimo_sine.configure", json!({"config": cfg})).await;
    // Without the plant the run arms, on the structure the station sizes to the
    // table, which is the one it was configured on.
    gate(&mut c, "mimo_sine", "mimo_sine.arm", "MIMO Sine", plain()).await;
    c.ok("mimo_sine.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_mixed_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(mmix::opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    mmix::controller(&mut c).await;
    let cfg = mmix::manual(mmix::floor_tones_band(), -6.0);
    c.ok("mimo_mixed.configure", json!({"config": cfg})).await;
    // Without the plant the run arms, on the structure the station sizes to the
    // table, which is the one it was configured on.
    gate(
        &mut c,
        "mimo_mixed",
        "mimo_mixed.arm",
        "MIMO Mixed",
        plain(),
    )
    .await;
    c.ok("mimo_mixed.abort", json!({})).await;
}

/// Band-limited random over the structure's band at its full level, a sum of sines
/// at random phases, faded in and out so it starts and ends at rest, `section`
/// frames: a reference MIMO TWR's checks accept.
fn twr_random(s: TwrStructure, seed: u64, section: usize) -> Vec<f64> {
    let fs = s.rate_hz();
    let (lo, hi) = s.band_hz();
    let mut st = seed.max(1);
    let mut next = move || {
        st ^= st << 13;
        st ^= st >> 7;
        st ^= st << 17;
        (st >> 11) as f64 / (1u64 << 53) as f64
    };
    let tones: Vec<(f64, f64)> = (0..160)
        .map(|k| {
            (
                lo + (hi - lo) * (k as f64 + 0.5) / 160.0,
                std::f64::consts::TAU * next(),
            )
        })
        .collect();
    let mut x: Vec<f64> = (0..section)
        .map(|i| {
            let t = i as f64 / fs;
            tones
                .iter()
                .map(|(f, p)| (std::f64::consts::TAU * f * t + p).sin())
                .sum()
        })
        .collect();
    let fade = (0.05 * fs) as usize;
    for i in 0..fade {
        let w = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
        x[i] *= w;
        x[section - 1 - i] *= w;
    }
    x[0] = 0.0;
    x[section - 1] = 0.0;
    let m = x.iter().sum::<f64>() / section as f64;
    let r = (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / section as f64).sqrt();
    let rms = s.full_level_g_rms();
    x.iter().map(|v| (v - m) * rms / r).collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_arm_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let addr = serve(Service::with_options(opts())).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    // The run is configured on a structure the station names, so the simulator
    // without the plant is the simulator with that structure again: a plant from a
    // file takes the place of the named models, and the arm refuses a run whose
    // structure is not the station's.
    let named = json!({"kind": "sim", "simulator": {"twr_structure": s.name()}});
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", named.clone()).await;
    let (no, nd) = s.dims();
    let nc = s.n_controls();
    let table_row = |index: usize, role: &str| {
        let mut r = row(index as u32, role, role);
        r["sensitivity_mv_per_eu"] = json!(1000);
        if role != "drive" {
            r["range_max"] = json!(1000);
        }
        r
    };
    let rows: Vec<Value> = (0..no)
        .map(|i| table_row(i + 1, if i < nc { "control" } else { "monitor" }))
        .chain((0..nd).map(|d| table_row(no + d + 1, "drive")))
        .collect();
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    // The reference set, one column a control, 1.5 s at the structure's rate.
    let reference = scratch("mimo_twr_reference");
    let _ = std::fs::remove_dir_all(&reference);
    let cols: Vec<(String, Vec<f64>)> = (0..nc)
        .map(|k| (format!("c{k}"), twr_random(s, 11 + 7919 * k as u64, 12_288)))
        .collect();
    let refs: Vec<(&str, &str, &[f64])> = cols
        .iter()
        .map(|(n, v)| (n.as_str(), "g", v.as_slice()))
        .collect();
    sds_control::mimo_twr::reference::write(&reference, s.rate_hz(), &refs).unwrap();
    let sha = c
        .ok(
            "mimo_twr.reference.import",
            json!({"path": reference.display().to_string()}),
        )
        .await["reference"]["sha256"]
        .clone();
    let _ = std::fs::remove_dir_all(&reference);
    let mut channels: Vec<Value> = (0..nc)
        .map(|k| json!({"channel": (k + 1).to_string(), "role": "control"}))
        .collect();
    for l in s.limit_outputs() {
        channels.push(json!({"channel": (l + 1).to_string(), "role": "limit",
                             "limit": {"peak": 1000.0, "running_rms": null, "rms_window_s": 0.1}}));
    }
    for d in 0..nd {
        channels.push(json!({"channel": (no + d + 1).to_string(), "role": "drive",
                             "ceiling_vpk": 10}));
    }
    c.ok(
        "mimo_twr.configure",
        json!({"config": {
            "title": "Gate",
            "fs_hz": s.rate_hz(),
            "channels": channels,
            "reference": {"sha256": sha, "columns": (0..nc).map(|k| json!({
                "column": format!("c{k}"), "channel": (k + 1).to_string()})).collect::<Vec<_>>()},
            "conditioning": {"remove_mean": true, "highpass_hz": 5.0, "fix_ends": true,
                             "lead_in_s": 0.25, "lead_out_s": 0.25},
            "identification": {"max_drive_vrms": 2.0},
            "ladder": {"rungs_db": [-6, 0]},
            "limits": {"max_peak_rise_db": 6.0, "first_drive_ratio": 2.0},
            "band_hz": [s.band_hz().0, s.band_hz().1],
            "operator": "Test Operator",
            "notes": "wire test",
        }}),
    )
    .await;
    // With the structure back on the station the run arms.
    gate(&mut c, "mimo_twr", "mimo_twr.arm", "MIMO TWR", named).await;
    c.ok("mimo_twr.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn modal_test_start_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    let mut c = modal::rig(false, 8.0).await;
    c.ok(
        "modal_test.configure",
        json!({"config": modal::impact_config()}),
    )
    .await;
    // Without the plant the test starts and waits for its first hit; it is aborted
    // here.
    let s = gate(
        &mut c,
        "modal_test",
        "modal_test.start",
        "Modal Test",
        plain(),
    )
    .await;
    assert_eq!(s["state"], "idle", "{s}");
    c.ok("modal_test.abort", json!({})).await;
    modal::until(&mut c, Duration::from_secs(20), "the end", |s| {
        s["state"] == "finished"
    })
    .await;
}

/// Zero acceleration, velocity and displacement at both ends (the displacement
/// `sin²(πt/T) sin(2πft)` differentiated twice), scaled to `peak` volts: a drive
/// Playback's checks accept.
fn burst(fs: f64, seconds: f64, f_hz: f64, peak: f64) -> Vec<f64> {
    let n = (fs * seconds).round() as usize;
    let t_len = n as f64 / fs;
    let w = 2.0 * std::f64::consts::PI * (f_hz * t_len).round().max(1.0) / t_len;
    let p = std::f64::consts::PI / t_len;
    let a: Vec<f64> = (0..n)
        .map(|k| {
            let t = k as f64 / fs;
            let (s, c) = (w * t).sin_cos();
            2.0 * p * p * (2.0 * p * t).cos() * s + 2.0 * p * (2.0 * p * t).sin() * w * c
                - (p * t).sin().powi(2) * w * w * s
        })
        .collect();
    let m = a.iter().fold(0.0f64, |m, x| m.max(x.abs()));
    a.iter().map(|x| x * peak / m).collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn playback_start_refuses_a_plant_from_a_file_until_the_simulator_is_selected_without_it() {
    // Paced, and a file long enough that the run is still playing when it is aborted.
    let mut o = opts();
    o.sim_speed = 4.0;
    let svc = Service::with_options(o);
    svc.start_background();
    let addr = serve(svc).await;
    let mut c = Client::connect(addr).await;
    controller(
        &mut c,
        vec![row(1, "control", "Control"), row(2, "drive", "Drive")],
    )
    .await;
    let fs = 4096.0;
    let dir = scratch("playback_drive");
    let _ = std::fs::remove_dir_all(&dir);
    let folder = dir.join("drive");
    let mut extra = serde_json::Map::new();
    extra.insert(
        "source".into(),
        json!({"path": "made in the test", "format": "test"}),
    );
    extra.insert("tool".into(), json!("given_plant_refused"));
    let sha = write_folder(
        &folder,
        fs,
        &["drive 0"],
        &burst(fs, 20.0, 80.0, 0.5),
        extra,
    )
    .unwrap();
    c.ok(
        "playback.configure",
        json!({"config": {
            "title": "Gate",
            "drive": {"folder": folder.display().to_string(), "sha256": sha},
            "map": [2], "level_db": 0.0, "ceiling_v": 1.0,
            "pre_roll_s": 0.25, "post_roll_s": 0.5,
            "operator": "A. Operator", "article": "Bracket, SN 0042",
            "specification": {"document": "Test procedure", "clause": "4.2"},
        }}),
    )
    .await;
    // Without the plant the run starts playing; it is aborted here.
    gate(&mut c, "playback", "playback.start", "Playback", plain()).await;
    c.ok("playback.abort", json!({})).await;
    let t0 = Instant::now();
    loop {
        let s = c.ok("playback.state", json!({})).await;
        if s["state"] == "finished" {
            assert_eq!(s["end"]["outcome"], "aborted", "{s}");
            break;
        }
        assert!(t0.elapsed() < Duration::from_secs(30), "{s}");
        c.pump(Duration::from_millis(20)).await;
    }
    let _ = std::fs::remove_dir_all(&dir);
}
