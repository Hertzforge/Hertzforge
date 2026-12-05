//! The golden MIMO TWR run folder, `schema/golden/runs/mimo_twr/`, against
//! today's code: a short automatic run on the simulator's linear 4 by 4
//! structure, on a short reference set and a coarse identification grid, gives
//! the golden folder once its wall times, build fields and each law call's
//! measured duration are normalized, and each shot of its streams cut to its
//! first [`CUT_FRAMES`] frames, its `stream.json` and the end's counts saying
//! so (`cut_from_frames`), and each result along time (the reference and the
//! drives) cut alike, saying so on its description. The analysis side converts the same folder in
//! `tests/test_run_folder_golden_mimo_twr.py`.
//!
//! `scripts/make_golden_runs.sh` rewrites the folder (this test with
//! `HERTZFORGE_WRITE_GOLDEN_RUNS=1`); otherwise the test only compares, within
//! the tolerances the other golden runs use.
//!
//! The run is SIMULATED; nothing here is evidence about hardware.

mod support;

use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_station::StationBuildError;
use sds_control::server::Service;
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::collections::BTreeMap;
use std::path::{Path, PathBuf};
use std::time::{Duration, Instant};
use support::golden_runs::{compare, files, pretty, read_json, set, write_golden};
use support::{options, serve, Client};

/// The most the golden folder may hold, bytes: over the 64 KiB of the other
/// golden runs, for the 4 by 4 identification's transfer function matrix on
/// 128 lines (16 KiB, and no fewer lines identifies the structure) and the
/// engine's whole record in `end.json`; 112 KiB since the outcome summary in
/// `end.json` took the folder from about 98 KiB to about 102 KiB.
const MOST_BYTES: usize = 112 * 1024;

/// The frames each shot keeps in the golden folder: 48, not 64, so the
/// folder stays under [`MOST_BYTES`] with the trip's worst excursion, the
/// prediction's three numbers and each play's full-level drive in it.
const CUT_FRAMES: u64 = 48;

/// The wall time every normalized folder starts at.
const START_UNIX: f64 = 1_794_240_000.25;
const UTC_OFFSET_S: i64 = -25_200;

/// The reference's frames: a quarter second at the structure's 8192 Hz.
const SECTION: usize = 2048;

fn golden_dir() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/runs/mimo_twr")
}

fn row(index: usize, role: &str, description: &str) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": description, "role": role,
        "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": 1000,
        "range_max": if drive { 10 } else { 1000 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// The table: four controls, then four drives.
fn golden_rows() -> Vec<Value> {
    (1..=4)
        .map(|i| row(i, "control", &format!("Control {i}")))
        .chain((5..=8).map(|i| row(i, "drive", &format!("Drive {}", i - 4))))
        .collect()
}

/// The sine of `x` from additions, multiplications, divisions and a rounding
/// alone, which IEEE 754 makes the same on every platform. The reference set's
/// sha256 is over its samples' bytes, and the platform's maths library
/// (`f64::sin`) may differ in a last bit between macOS and Linux, which changes
/// that sha. `x` is brought into [-pi, pi], then the Taylor series is summed to
/// its 29th power, within 1e-15 of the true sine there.
fn sine(x: f64) -> f64 {
    let tau = std::f64::consts::TAU;
    let r = x - (x / tau).round() * tau;
    let r2 = r * r;
    let mut p = 0.0;
    for n in (0..15u32).rev() {
        let mut c = 1.0;
        for k in 1..=(2 * n + 1) {
            c /= f64::from(k);
        }
        let c = if n % 2 == 0 { c } else { -c };
        p = c + r2 * p;
    }
    r * p
}

/// Control `c`'s reference: five tones across the structure's band, at its
/// full level, faded in and out, made with [`sine`] so that its bytes, and so
/// its sha256 in the golden folder, are the same on every platform.
fn column(s: TwrStructure, c: usize) -> Vec<f64> {
    let fs = s.rate_hz();
    let (lo, hi) = s.band_hz();
    let mut x: Vec<f64> = (0..SECTION)
        .map(|i| {
            let t = i as f64 / fs;
            (0..5)
                .map(|k| {
                    let f = lo + (hi - lo) * (k as f64 + 0.5) / 5.0;
                    sine(std::f64::consts::TAU * f * t + 0.7 * (k + c) as f64)
                })
                .sum()
        })
        .collect();
    let fade = SECTION / 8;
    for i in 0..fade {
        // 0.5 - 0.5 cos(pi i / fade), written as the square of a sine
        let h = sine(std::f64::consts::PI * i as f64 / (2 * fade) as f64);
        let w = h * h;
        x[i] *= w;
        x[SECTION - 1 - i] *= w;
    }
    let r = (x.iter().map(|v| v * v).sum::<f64>() / SECTION as f64).sqrt();
    x.iter().map(|v| v * s.full_level_g_rms() / r).collect()
}

/// A short run: the four controls on their references, a coarse grid, two
/// rungs and the default law.
fn golden_config(sha: &str) -> Value {
    let s = TwrStructure::Linear4x4;
    let mut channels: Vec<Value> = (1..=4)
        .map(|i| json!({"channel": i.to_string(), "role": "control"}))
        .collect();
    channels.extend((5..=8).map(|i| {
        json!({"channel": i.to_string(), "role": "drive",
                                            "ceiling_vpk": 10})
    }));
    json!({
        "title": "Golden MIMO TWR",
        "operator": "Operator",
        "article": "Bracket",
        "notes": "the golden run folder",
        "specification": {"document": "Example procedure", "clause": "4.2"},
        "fs_hz": s.rate_hz(),
        "channels": channels,
        "reference": {"sha256": sha, "columns": (0..4).map(|c| json!({
            "column": format!("c{c}"), "channel": (c + 1).to_string()})).collect::<Vec<_>>()},
        "conditioning": {"highpass_hz": 5.0, "lead_in_s": 0.05, "lead_out_s": 0.05},
        "identification": {"grid_points": 128, "coherence_floor": 0.1, "max_drive_vrms": 2.0},
        "ladder": {"rungs_db": [0], "max_plays_per_rung": 3},
        "limits": {"first_drive_ratio": 2.0},
        "tolerances": {"gate_pct": 25.0},
        "band_hz": [s.band_hz().0, s.band_hz().1],
    })
}

/// Run the golden run on a fresh service and return its folder once complete.
async fn golden_run() -> PathBuf {
    let s = TwrStructure::Linear4x4;
    let scan = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    let mut o = options(scan, 0.0, Duration::from_secs(60), Duration::from_secs(5));
    o.mimo_driver = None;
    // Unpaced, the simulator outruns any disk: buffers for the whole run, so no
    // frame is dropped and the run is the same every time.
    o.record.stream_buffer_s = 120.0;
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"twr_structure": s.name()}}),
    )
    .await;
    c.ok(
        "channels.set",
        json!({"revision": 1, "channels": golden_rows()}),
    )
    .await;
    static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
    let dir = std::env::temp_dir().join(format!(
        "mimo_twr_golden_ref_{}_{}",
        std::process::id(),
        NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed)
    ));
    let _ = std::fs::remove_dir_all(&dir);
    let cols: Vec<(String, Vec<f64>)> = (0..4).map(|k| (format!("c{k}"), column(s, k))).collect();
    let refs: Vec<(&str, &str, &[f64])> = cols
        .iter()
        .map(|(n, v)| (n.as_str(), "g", v.as_slice()))
        .collect();
    sds_control::mimo_twr::reference::write(&dir, s.rate_hz(), &refs).unwrap();
    let r = c
        .ok(
            "mimo_twr.reference.import",
            json!({"path": dir.display().to_string()}),
        )
        .await;
    let _ = std::fs::remove_dir_all(&dir);
    let sha = r["reference"]["sha256"].as_str().unwrap().to_owned();
    c.ok("mimo_twr.configure", json!({"config": golden_config(&sha)}))
        .await;
    c.ok("mimo_twr.start", json!({})).await;
    let i = c
        .wait_for("the review", Duration::from_secs(120), |e| {
            e.topic() == "mimo_twr.state"
                && (e.data()["state"] == "review" || e.data()["state"] == "held")
        })
        .await;
    assert_eq!(
        c.events[i].data()["state"],
        "review",
        "{}",
        c.events[i].data()
    );
    c.ok("mimo_twr.proceed", json!({})).await;
    let i = c
        .wait_for("the run's end", Duration::from_secs(120), |e| {
            e.topic() == "mimo_twr.state" && e.data()["state"] == "finished"
        })
        .await;
    let end = c.events[i].data().clone();
    if end["end"]["outcome"] != "completed" {
        let rows = c.ok("mimo_twr.plays", json!({})).await;
        panic!("{}\n{}", end["end"], rows["plays"]);
    }
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    let t0 = Instant::now();
    while !(folder.join("end.json").is_file()
        && read_json(&folder.join("run.json"))["complete"] == true)
    {
        assert!(
            t0.elapsed() < Duration::from_secs(60),
            "the record did not complete"
        );
        std::thread::sleep(Duration::from_millis(20));
    }
    folder
}

/// Each line of a JSON-lines file with its wall times fixed: `at_unix` to
/// `start + line`, and the times a run measures from the wall clock (a law
/// call's duration, the end's time).
fn lines_fixed(bytes: Vec<u8>) -> Vec<u8> {
    let mut text = Vec::new();
    for (k, line) in String::from_utf8(bytes).unwrap().lines().enumerate() {
        let mut v: Value = serde_json::from_str(line).unwrap();
        set(&mut v, &["at_unix"], json!(START_UNIX + k as f64));
        set(&mut v, &["at_s"], json!(k as f64));
        set(&mut v, &["call_ms"], json!(0.0));
        set(&mut v, &["law", "call_ms"], json!(0.0));
        set(&mut v, &["call", "took_s"], json!(0.0));
        set(&mut v, &["row", "law", "call_ms"], json!(0.0));
        set(&mut v, &["data", "end", "at_s"], json!(30.0));
        text.extend(serde_json::to_vec(&v).unwrap());
        text.push(b'\n');
    }
    text
}

/// The engine's record with its measured law call durations fixed.
fn engine_fixed(v: &mut Value) {
    if let Some(plays) = v["engine"]["plays"].as_array_mut() {
        for p in plays {
            if p["law_call"].is_object() {
                p["law_call"]["took_s"] = json!(0.0);
            }
        }
    }
    if let Some(calls) = v["engine"]["law_calls"].as_array_mut() {
        for c in calls {
            c["took_s"] = json!(0.0);
        }
    }
}

/// A time result's description cut to its first [`CUT_FRAMES`] samples, and
/// its arrays' bytes cut alike; `None` for a result that is not along time or
/// is cut already.
fn cut_result(desc: &Value, bin: &[u8]) -> Option<(Value, Vec<u8>)> {
    if desc["abscissa"]["kind"] != "time" || desc.get("cut_from_frames").is_some() {
        return None;
    }
    let mut d = desc.clone();
    let mut out = Vec::new();
    let mut from = None;
    for a in d["arrays"].as_array_mut()? {
        let width = match a["dtype"].as_str()? {
            "f8" => 8,
            "f4" => 4,
            "c16" => 16,
            _ => return None,
        };
        let shape: Vec<usize> = a["shape"]
            .as_array()?
            .iter()
            .map(|v| v.as_u64().unwrap() as usize)
            .collect();
        let n = *shape.last()?;
        let rows: usize = shape[..shape.len() - 1].iter().product();
        let at = a["offset"].as_u64()? as usize;
        let keep = n.min(CUT_FRAMES as usize);
        let start = out.len();
        for r in 0..rows {
            let s = at + r * n * width;
            out.extend_from_slice(&bin[s..s + keep * width]);
        }
        from = Some(n);
        let last = shape.len() - 1;
        a["shape"][last] = json!(keep);
        a["offset"] = json!(start);
    }
    d["cut_from_frames"] = json!(from?);
    Some((d, out))
}

/// A folder's files with what depends on the wall clock, the host and the build
/// replaced by fixed values, and each shot cut to its first [`CUT_FRAMES`] frames.
fn normalized(folder: &Path) -> BTreeMap<String, Vec<u8>> {
    let mut out = BTreeMap::new();
    for rel in files(folder) {
        let name = rel.to_string_lossy().replace('\\', "/");
        let bytes = std::fs::read(folder.join(&rel)).unwrap();
        let fixed = match name.as_str() {
            "run.json" => {
                let mut v: Value = serde_json::from_slice(&bytes).unwrap();
                set(&mut v, &["run_uid"], json!("golden-mimo-twr"));
                set(&mut v, &["armed", "unix"], json!(START_UNIX));
                set(&mut v, &["armed", "utc_offset_s"], json!(UTC_OFFSET_S));
                set(&mut v, &["start", "unix"], json!(START_UNIX));
                set(&mut v, &["start", "utc_offset_s"], json!(UTC_OFFSET_S));
                set(
                    &mut v,
                    &["build"],
                    json!({"version": "0.0.0", "commit": "0".repeat(40), "dirty": false}),
                );
                pretty(&v)
            }
            "end.json" => {
                let mut v: Value = serde_json::from_slice(&bytes).unwrap();
                set(&mut v, &["run_uid"], json!("golden-mimo-twr"));
                set(&mut v, &["at_unix"], json!(START_UNIX + 60.0));
                set(&mut v, &["end", "at_s"], json!(30.0));
                set(&mut v, &["outcome", "duration_s"], json!(30.0));
                set(&mut v, &["summary", "elapsed_s"], json!(30.0));
                engine_fixed(&mut v);
                for s in ["inputs", "drives"] {
                    if let Some(f) = v["streams"][s]["frames"].as_u64() {
                        if v["streams"][s].get("cut_from_frames").is_none() {
                            let side = read_json(&folder.join(format!("streams/{s}/stream.json")));
                            let kept: u64 = side["shots"]
                                .as_array()
                                .unwrap()
                                .iter()
                                .map(|shot| shot["frames"].as_u64().unwrap().min(CUT_FRAMES))
                                .sum();
                            v["streams"][s]["frames"] = json!(kept);
                            v["streams"][s]["cut_from_frames"] = json!(f);
                        }
                    }
                }
                pretty(&v)
            }
            "setup.json" => {
                // The reference set's store is under the host's data folder:
                // kept from the store's own folder on.
                let mut v: Value = serde_json::from_slice(&bytes).unwrap();
                if let Some(p) = v["reference"]["path"].as_str() {
                    let p = p.replace('\\', "/");
                    let at = p.find("mimo_twr/references/").unwrap_or(0);
                    v["reference"]["path"] = json!(p[at..]);
                }
                pretty(&v)
            }
            n if n.ends_with(".jsonl") => lines_fixed(bytes),
            n if n.starts_with("results/") && n.ends_with(".json") => {
                let v: Value = serde_json::from_slice(&bytes).unwrap();
                let bin =
                    std::fs::read(folder.join(n.replace(".json", ".bin"))).unwrap_or_default();
                match cut_result(&v, &bin) {
                    Some((d, _)) => pretty(&d),
                    None => bytes,
                }
            }
            n if n.starts_with("results/") && n.ends_with(".bin") => {
                let v = read_json(&folder.join(n.replace(".bin", ".json")));
                match cut_result(&v, &bytes) {
                    Some((_, b)) => b,
                    None => bytes,
                }
            }
            "streams/inputs/telemetry.f32" | "streams/drives/telemetry.f32" => {
                let side = read_json(&folder.join(name.replace("telemetry.f32", "stream.json")));
                if side.get("cut_from_frames").is_some() {
                    bytes
                } else {
                    let width = side["channels"].as_array().map_or(1, Vec::len) * 4;
                    let mut out = Vec::new();
                    for shot in side["shots"].as_array().unwrap() {
                        let at = shot["first_frame"].as_u64().unwrap() as usize * width;
                        let n = shot["frames"].as_u64().unwrap().min(CUT_FRAMES) as usize * width;
                        out.extend_from_slice(
                            &bytes[at.min(bytes.len())..(at + n).min(bytes.len())],
                        );
                    }
                    out
                }
            }
            "streams/inputs/stream.json" | "streams/drives/stream.json" => {
                let mut v: Value = serde_json::from_slice(&bytes).unwrap();
                if v.get("cut_from_frames").is_none() {
                    let frames = v["frames"].as_u64().unwrap();
                    let mut at = 0;
                    for shot in v["shots"].as_array_mut().unwrap() {
                        let n = shot["frames"].as_u64().unwrap();
                        shot["cut_from_frames"] = json!(n);
                        shot["frames"] = json!(n.min(CUT_FRAMES));
                        shot["first_frame"] = json!(at);
                        at += n.min(CUT_FRAMES);
                    }
                    v["frames"] = json!(at);
                    v["cut_from_frames"] = json!(frames);
                }
                pretty(&v)
            }
            _ => bytes,
        };
        out.insert(name, fixed);
    }
    out
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_todays_code_writes_the_golden_run_folder() {
    let folder = golden_run().await;
    // Control 1's correction play 2 is over its gate and play 3, the last at full
    // level, is within it: the outcome judges the play the test ended with and
    // reports the one before it.
    let outcome = &read_json(&folder.join("end.json"))["outcome"];
    assert_eq!(outcome["all_within"], true, "{outcome}");
    assert_eq!(outcome["judged"][0]["judged"], 1, "{outcome}");
    assert_eq!(outcome["judged"][0]["worst"][0]["play"], 3, "{outcome}");
    let earlier = &outcome["detail"]["earlier_plays"];
    assert_eq!(earlier["plays"], 1, "{outcome}");
    assert_eq!(earlier["listed"][0]["play"], 2, "{outcome}");
    assert_eq!(earlier["listed"][0]["passed"][0], false, "{outcome}");
    let got = normalized(&folder);
    let total: usize = got.values().map(Vec::len).sum();
    assert!(
        total <= MOST_BYTES,
        "the golden folder holds {total} bytes, over {MOST_BYTES}: {:?}",
        got.iter().map(|(k, v)| (k, v.len())).collect::<Vec<_>>()
    );
    if std::env::var_os("HERTZFORGE_WRITE_GOLDEN_RUNS").is_some() {
        write_golden(&golden_dir(), &got);
        println!("wrote {} ({total} bytes)", golden_dir().display());
        return;
    }
    let want = normalized(&golden_dir());
    compare(&got, &want);
}

/// The run is the same run every time: two runs of the golden setup give the
/// same folder, so the golden folder is a fact about the code, not about one
/// run.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_golden_run_repeats_exactly() {
    let a = normalized(&golden_run().await);
    let b = normalized(&golden_run().await);
    for (name, bytes) in &a {
        assert_eq!(Some(bytes), b.get(name), "{name} differs between two runs");
    }
    assert_eq!(a.len(), b.len());
}
