//! MIMO TWR end to end on the simulator's waveform replication structures,
//! through the wire, on the MIMO TWR engine: the reference set imported, the
//! run configured and armed on the structure the station names, identification,
//! the prediction and its hold, the ladder to full level, repeats, every way a
//! run ends, and the run's record.

mod support;

use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_station::StationBuildError;
use sds_control::server::{Service, ServiceOptions};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::time::Duration;
use support::{options, serve, Client};

const LONG: Duration = Duration::from_secs(300);
/// The record's section, frames: 1.5 s at the structures' 8192 Hz.
const SECTION: usize = 12_288;

fn no_driver() -> FixedScanner {
    FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )))
}

fn opts(timeout: Duration) -> ServiceOptions {
    options(no_driver(), 0.0, timeout, Duration::from_secs(5))
}

fn row(index: usize, role: &str) -> Value {
    let units = if role == "drive" { "V" } else { "g" };
    json!({
        "index": index, "enabled": true, "description": role,
        "role": role, "physical": null, "interface": "single_ended", "iepe_bias_v": null,
        "units": units, "sensitivity_mv_per_eu": 1000,
        "range_max": if role == "drive" { 10 } else { 1000 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

/// Band-limited random over the structure's band at its full level, a sum of
/// sines at random phases, faded in and out so it starts and ends at rest,
/// `section` frames.
fn random(s: TwrStructure, seed: u64, section: usize) -> Vec<f64> {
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

/// Write a reference set for every control of `s` into a folder of its own.
fn reference_folder(s: TwrStructure, seed: u64, section: usize) -> PathBuf {
    static NEXT: std::sync::atomic::AtomicUsize = std::sync::atomic::AtomicUsize::new(0);
    let n = NEXT.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
    let dir = std::env::temp_dir().join(format!(
        "mimo_twr_ref_{}_{n}_{}_{seed}",
        std::process::id(),
        s.name()
    ));
    let _ = std::fs::remove_dir_all(&dir);
    let cols: Vec<(String, Vec<f64>)> = (0..s.n_controls())
        .map(|c| (format!("c{c}"), random(s, seed + 7919 * c as u64, section)))
        .collect();
    let refs: Vec<(&str, &str, &[f64])> = cols
        .iter()
        .map(|(n, v)| (n.as_str(), "g", v.as_slice()))
        .collect();
    sds_control::mimo_twr::reference::write(&dir, s.rate_hz(), &refs).unwrap();
    dir
}

/// Claim control, select the simulator with `s`, set its table (controls,
/// then its limit responses as monitor rows, then the drives, from 1) and
/// import a reference for it; the set's SHA-256.
async fn controller(c: &mut Client, s: TwrStructure, seed: u64) -> String {
    controller_of(c, s, seed, SECTION).await
}

/// [`controller`] with a reference of `section` frames.
async fn controller_of(c: &mut Client, s: TwrStructure, seed: u64, section: usize) -> String {
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok(
        "station.select",
        json!({"kind": "sim", "simulator": {"twr_structure": s.name()}}),
    )
    .await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let (no, nd) = s.dims();
    let rows: Vec<Value> = (0..no)
        .map(|i| {
            row(
                i + 1,
                if i < s.n_controls() {
                    "control"
                } else {
                    "monitor"
                },
            )
        })
        .chain((0..nd).map(|d| row(no + d + 1, "drive")))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    let dir = reference_folder(s, seed, section);
    let r = c
        .ok(
            "mimo_twr.reference.import",
            json!({"path": dir.display().to_string()}),
        )
        .await;
    let _ = std::fs::remove_dir_all(&dir);
    r["reference"]["sha256"].as_str().unwrap().to_owned()
}

/// A run of `s` on the reference `sha`, every setting at the protocol's
/// defaults but a quicker ladder.
fn config(s: TwrStructure, sha: &str) -> Value {
    let (no, nd) = s.dims();
    let nc = s.n_controls();
    let mut channels: Vec<Value> = (0..nc)
        .map(|c| json!({"channel": (c + 1).to_string(), "role": "control"}))
        .collect();
    for l in s.limit_outputs() {
        channels.push(json!({"channel": (l + 1).to_string(), "role": "limit",
                             "limit": {"peak": 1000.0, "running_rms": null, "rms_window_s": 0.1}}));
    }
    for d in 0..nd {
        channels.push(json!({"channel": (no + d + 1).to_string(), "role": "drive",
                             "ceiling_vpk": 10}));
    }
    json!({
        "title": format!("Replication on {}", s.name()),
        "fs_hz": s.rate_hz(),
        "channels": channels,
        "reference": {"sha256": sha, "columns": (0..nc).map(|c| json!({
            "column": format!("c{c}"), "channel": (c + 1).to_string()})).collect::<Vec<_>>()},
        "conditioning": {"remove_mean": true, "highpass_hz": 5.0, "fix_ends": true,
                         "lead_in_s": 0.25, "lead_out_s": 0.25},
        "identification": {"max_drive_vrms": 2.0},
        "ladder": {"rungs_db": [-6, 0]},
        "limits": {"max_peak_rise_db": 6.0, "first_drive_ratio": 2.0},
        "band_hz": [s.band_hz().0, s.band_hz().1],
        "operator": "Test Operator",
        "notes": "wire test",
    })
}

async fn configure(c: &mut Client, cfg: Value) -> Value {
    c.ok("mimo_twr.configure", json!({"config": cfg})).await["state"]["run_id"].clone()
}

/// The run's state once it is `state`. A finished run reaches no other state,
/// so one that ended first fails here with its end, not after the whole wait.
async fn wait_state(c: &mut Client, id: &Value, state: &str) -> Value {
    let i = c
        .wait_for(&format!("mimo_twr.state {state}"), LONG, |e| {
            e.topic() == "mimo_twr.state"
                && &e.data()["run_id"] == id
                && (e.data()["state"] == state || e.data()["state"] == "finished")
        })
        .await;
    let d = c.events[i].data().clone();
    assert_eq!(
        d["state"], state,
        "the run ended before it was {state}: {}",
        d["end"]
    );
    d
}

async fn plays(c: &mut Client) -> Vec<Value> {
    c.ok("mimo_twr.plays", json!({})).await["plays"]
        .as_array()
        .unwrap()
        .clone()
}

fn print_plays(rows: &[Value]) {
    for r in rows {
        eprintln!(
            "play {} {} at {} dB: passed {} global {} trip {}",
            r["index"],
            r["kind"],
            r["rung_db"],
            r["verdict"]["passed"],
            r["verdict"]["global_rms_error_pct"],
            r["trip"]
        );
    }
}

fn folder(end: &Value) -> PathBuf {
    PathBuf::from(end["record"]["folder"].as_str().expect("a record folder"))
}

fn read_json(p: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(p).unwrap_or_else(|e| panic!("{}: {e}", p.display())))
        .unwrap()
}

/// Wait until the record has finished writing (`run.json` says `complete`).
async fn complete(dir: &Path) -> Value {
    for _ in 0..200 {
        if let Ok(b) = std::fs::read(dir.join("run.json")) {
            if let Ok(v) = serde_json::from_slice::<Value>(&b) {
                if v["complete"] == true {
                    return v;
                }
            }
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
    panic!("the record at {} did not complete", dir.display());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_linear_4x4_run_reaches_a_full_level_pass_and_a_finished_record() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let id = configure(&mut c, config(s, &sha)).await;
    c.ok("mimo_twr.start", json!({})).await;
    let review = wait_state(&mut c, &id, "review").await;
    assert_eq!(review["phase"], "awaiting_review", "{review}");
    assert_eq!(review["identification"]["passed"], true, "{review}");
    assert_eq!(review["prediction"]["held"], false, "{review}");
    assert_eq!(review["source"], "SIM");
    assert_eq!(review["structure"], s.name());
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    let rows = plays(&mut c).await;
    print_plays(&rows);
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let last = rows.last().unwrap();
    assert_eq!(last["rung_db"], 0, "{last}");
    assert_eq!(last["verdict"]["passed"], true, "{last}");
    assert_eq!(end["plays"]["done"], rows.len());
    // The record: the setup as accepted, the source as the station states it,
    // every play, the identification, the prediction and the drives.
    let dir = folder(&end);
    let run = complete(&dir).await;
    assert_eq!(run["test"], "mimo_twr");
    assert_eq!(run["source"], "SIM");
    assert_eq!(run["sim"]["structure"], s.name(), "{run}");
    assert_eq!(run["operator"], "Test Operator");
    let setup = read_json(&dir.join("setup.json"));
    assert_eq!(setup["config"]["reference"]["sha256"], sha.as_str());
    assert_eq!(setup["config"]["ladder"]["rungs_db"], json!([-6, 0]));
    assert_eq!(setup["reference"]["sha256"], sha.as_str());
    assert_eq!(
        setup["derived"]["grid"]["record_len"],
        end["grid"]["record_len"]
    );
    for r in [
        "reference",
        "identification_frf",
        "identification_coherence",
        "identification",
        "prediction",
        "plays",
        "law_calls",
        "drives",
        "last_drive",
    ] {
        assert!(
            dir.join("results").join(format!("{r}.json")).is_file()
                || dir.join("results").join(format!("{r}.bin")).is_file(),
            "results/{r} in {}",
            dir.display()
        );
    }
    let ended = read_json(&dir.join("end.json"));
    assert_eq!(ended["end"]["outcome"], "completed", "{ended}");
    assert_eq!(
        ended["engine"]["plays"].as_array().unwrap().len(),
        rows.len()
    );
    // The elapsed time and the end's time are the time on the station, as
    // TWR's are: the frames it clocked over the rate, not the wall clock (the
    // simulator runs faster than real time). The wall time is kept apart.
    let fs = end["grid"]["fs_hz"].as_f64().unwrap();
    let station_s = ended["station_frames"].as_f64().unwrap() / fs;
    for (what, t) in [("t_s", &end["t_s"]), ("end.at_s", &end["end"]["at_s"])] {
        let t = t.as_f64().unwrap_or_else(|| panic!("{what}: {end}"));
        assert!(
            (t - station_s).abs() < 1e-3,
            "{what} {t} s against {station_s} s on the station"
        );
    }
    assert_eq!(ended["end"]["at_s"], end["end"]["at_s"]);
    assert!(ended["summary"]["elapsed_s"].as_f64().unwrap() < station_s);
    let _ = std::fs::remove_dir_all(dir);
}

/// The held controls of a prediction.
fn held(state: &Value) -> Vec<(String, f64)> {
    state["prediction"]["controls"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|c| c["held"] == true)
        .map(|c| {
            (
                c["channel"].as_str().unwrap().to_owned(),
                c["unreachable_pct"].as_f64().unwrap(),
            )
        })
        .collect()
}

/// The tall 6x3 cannot reach some of its controls: the prediction holds the
/// run before anything plays; a wrong answer is refused by name; either way
/// on then takes the run to its end.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_tall_6x3_is_held_then_runs_under_either_answer() {
    let s = TwrStructure::Tall6x3;
    for widen in [false, true] {
        let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
        let mut c = Client::connect(addr).await;
        let sha = controller(&mut c, s, 11).await;
        let id = configure(&mut c, config(s, &sha)).await;
        c.ok("mimo_twr.start", json!({})).await;
        let h = wait_state(&mut c, &id, "held").await;
        assert_eq!(h["phase"], "prediction_hold", "{h}");
        assert_eq!(h["prediction"]["held"], true, "{h}");
        assert_eq!(h["plays"]["done"], 0);
        let over = held(&h);
        assert!(!over.is_empty(), "{h}");
        // Nothing plays while held.
        let e = c.refused("mimo_twr.proceed", json!({})).await;
        assert_eq!(e["reason"], "wrong_state", "{e}");
        // A control that is not held, two answers for one, a held control
        // left out, and a gate under the unreachable part are each refused.
        let free = h["prediction"]["controls"]
            .as_array()
            .unwrap()
            .iter()
            .find(|c| c["held"] == false)
            .map(|c| c["channel"].as_str().unwrap().to_owned());
        if let Some(f) = free {
            let e = c
                .refused(
                    "mimo_twr.resolve_hold",
                    json!({"answers": [{"channel": f, "choice": "judge_reachable"}]}),
                )
                .await;
            assert_eq!(e["reason"], "bad_params", "{e}");
            assert_eq!(e["detail"]["param"], "answers[0].channel", "{e}");
        }
        let (ch, un) = over[0].clone();
        let e = c
            .refused(
                "mimo_twr.resolve_hold",
                json!({"answers": [{"channel": ch, "choice": "judge_reachable"},
                                   {"channel": ch, "choice": "judge_reachable"}]}),
            )
            .await;
        assert_eq!(e["detail"]["param"], "answers[1].channel", "{e}");
        if over.len() > 1 {
            let e = c
                .refused(
                    "mimo_twr.resolve_hold",
                    json!({"answers": [{"channel": ch, "choice": "judge_reachable"}]}),
                )
                .await;
            assert_eq!(e["detail"]["param"], "answers", "{e}");
        }
        let low: Vec<Value> = over
            .iter()
            .map(|(c, u)| json!({"channel": c, "choice": "widen_tolerance", "gate_pct": u - 1.0}))
            .collect();
        let e = c
            .refused("mimo_twr.resolve_hold", json!({"answers": low}))
            .await;
        assert_eq!(e["detail"]["param"], "answers", "{e}");
        assert!(un > 0.0);
        let answers: Vec<Value> = over
            .iter()
            .map(|(c, u)| {
                if widen {
                    json!({"channel": c, "choice": "widen_tolerance", "gate_pct": u + 10.0})
                } else {
                    json!({"channel": c, "choice": "judge_reachable"})
                }
            })
            .collect();
        c.ok("mimo_twr.resolve_hold", json!({"answers": answers}))
            .await;
        let r = wait_state(&mut c, &id, "review").await;
        assert_eq!(r["prediction"]["held"], false, "{r}");
        // Each answer is on the state, by its control; a control not held has none.
        for p in r["prediction"]["controls"].as_array().unwrap() {
            let answered = over.iter().any(|(c, _)| p["channel"] == c.as_str());
            let want = match (answered, widen) {
                (false, _) => Value::Null,
                (true, true) => json!("widen_tolerance"),
                (true, false) => json!("judge_reachable"),
            };
            assert_eq!(p["choice"], want, "{p}");
        }
        // The plots of the first held control, drawn from the last play.
        let first = over[0].0.clone();
        c.ok(
            "mimo_twr.subscribe",
            json!({"rate_hz": 2, "plots": [
                {"id": "resp", "quantity": "response", "channel": first, "points": 256},
                {"id": "env", "quantity": "envelope", "channel": first, "points": 256},
                {"id": "conv", "quantity": "error_by_play"},
            ]}),
        )
        .await;
        if widen {
            for (ch, u) in &over {
                let p = r["prediction"]["controls"]
                    .as_array()
                    .unwrap()
                    .iter()
                    .find(|c| c["channel"] == ch.as_str())
                    .unwrap();
                // The answer crosses the wire as decimal text: equal to the
                // gate asked for within the parse's last bit.
                let g = p["gate_pct"].as_f64().unwrap();
                assert!((g - (u + 10.0)).abs() <= 1e-9 * g.abs(), "{p}");
            }
        }
        c.ok("mimo_twr.proceed", json!({})).await;
        let end = wait_state(&mut c, &id, "finished").await;
        let rows = plays(&mut c).await;
        eprintln!("tall 6x3, widened {widen}: {}", end["end"]);
        print_plays(&rows);
        assert!(!rows.is_empty());
        let outcome = end["end"]["outcome"].as_str().unwrap();
        if widen {
            // A widened control is judged against its whole reference and its
            // envelope grows by its unreachable part only (design amendment
            // A-2), so the widened run ends at its gate with no trip.
            assert_eq!(outcome, "completed", "{end}");
            assert!(rows.iter().all(|r| r["trip"].is_null()), "{rows:?}");
        } else {
            // Judged against what the drives can reach, the watch follows it:
            // no trip.
            assert!(["completed", "not_converged"].contains(&outcome), "{end}");
            assert!(rows.iter().all(|r| r["trip"].is_null()), "{rows:?}");
        }
        let i = c
            .wait_for("mimo_twr.data when finished", LONG, |e| {
                e.topic() == "mimo_twr.data" && e.data()["state"] == "finished"
            })
            .await;
        let e = &c.events[i];
        // The response is drawn against what the control is judged on.
        let resp = views_of(&plot(e, "resp"))[0].clone();
        let names: Vec<&str> = resp["series"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["name"].as_str().unwrap())
            .collect();
        let judged_on = if widen {
            "Reference"
        } else {
            "Reachable reference"
        };
        assert!(names.contains(&judged_on), "{names:?}");
        // The envelope: a widened control's alarm band grows with its
        // unreachable part, so its width moves along the record; a control
        // judged on its reachable reference keeps the entered band.
        let env = views_of(&plot(e, "env"))[0].clone();
        let width: Vec<f64> = values(&env["series"][1]["y"])
            .iter()
            .zip(values(&env["series"][2]["y"]))
            .map(|(hi, lo)| hi - lo)
            .collect();
        let (wmin, wmax) = width
            .iter()
            .fold((f64::MAX, 0.0f64), |(a, b), w| (a.min(*w), b.max(*w)));
        if widen {
            assert!(wmax > 1.01 * wmin, "{wmin} to {wmax}");
        } else {
            assert!(wmax - wmin <= 1e-9 * wmax, "{wmin} to {wmax}");
        }
        // The convergence plot's gate for that control is its own.
        let conv = views_of(&plot(e, "conv"))[0].clone();
        let gate = conv["series"]
            .as_array()
            .unwrap()
            .iter()
            .find(|x| x["name"] == format!("Gate {first}"))
            .map(|x| values(&x["y"])[0])
            .unwrap();
        let want = if widen { over[0].1 + 10.0 } else { 10.0 };
        assert!((gate - want).abs() <= 1e-6 * want, "{gate} against {want}");
        let dir = folder(&end);
        complete(&dir).await;
        let ended = read_json(&dir.join("end.json"));
        // The record keeps each answer with the prediction it answered.
        let pred = read_json(&dir.join("results").join("prediction.json"));
        assert_eq!(
            pred["hold_answers"].as_array().map(Vec::len),
            Some(over.len()),
            "{pred}"
        );
        assert_eq!(
            ended["engine"]["hold_answers"].as_array().unwrap().len(),
            over.len(),
            "{}",
            ended["engine"]["hold_answers"]
        );
        let _ = std::fs::remove_dir_all(dir);
    }
}

/// An envelope narrower than the first play can hold aborts it mid-play and
/// names the control and the frame.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_an_envelope_abort_mid_play_names_its_control_and_frame() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["tolerances"] = json!({"envelope_alarm_frac": 0.001, "envelope_abort_frac": 0.002});
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    let rows = plays(&mut c).await;
    print_plays(&rows);
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    let t = &end["end"]["trip"];
    assert_eq!(t["kind"], "envelope", "{end}");
    let ch = t["channel"].as_str().expect("the trip names its control");
    assert!(["1", "2", "3", "4"].contains(&ch), "{t}");
    assert!(t["at_frame"].is_u64(), "{t}");
    assert!(
        t["value"].as_f64().unwrap() > t["bound"].as_f64().unwrap(),
        "{t}"
    );
    assert_eq!(rows.len(), 1, "{rows:?}");
    assert_eq!(rows[0]["trip"]["kind"], "envelope");
    let log = c.ok("mimo_twr.log", json!({})).await;
    assert!(
        log["entries"]
            .as_array()
            .unwrap()
            .iter()
            .any(|e| e["kind"] == "trip"),
        "{log}"
    );
    let dir = folder(&end);
    complete(&dir).await;
    let _ = std::fs::remove_dir_all(dir);
}

/// An envelope trip's worst excursion over the play reaches the state's end,
/// the play's row and the run folder's `end.json` and plays, beside the
/// sample that tripped; each play's drive rms at full level reaches its row
/// and the record; and the prediction's three numbers per control reach the
/// state and `results/prediction`.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_trip_s_worst_the_play_s_drive_and_the_prediction_s_three_numbers_reach_the_wire_and_the_record(
) {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["tolerances"] = json!({"envelope_alarm_frac": 0.001, "envelope_abort_frac": 0.002});
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    let review = wait_state(&mut c, &id, "review").await;
    let three = |p: &Value| {
        for k in p["controls"].as_array().expect("controls") {
            let (u, n, t) = (
                k["unreachable_pct"].as_f64().expect("unreachable_pct"),
                k["untrusted_pct"].as_f64().expect("untrusted_pct"),
                k["unreachable_total_pct"]
                    .as_f64()
                    .expect("unreachable_total_pct"),
            );
            assert!(
                (t - u.hypot(n)).abs() <= 1e-6 * t.max(1.0),
                "the total is the two together: {k}"
            );
        }
    };
    three(&review["prediction"]);
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    let rows = plays(&mut c).await;
    let t = &end["end"]["trip"];
    assert_eq!(t["kind"], "envelope", "{end}");
    let w = &t["worst"];
    let ratio = |x: &Value| x["value"].as_f64().unwrap() / x["bound"].as_f64().unwrap();
    assert!(w["channel"].is_string() && w["at_frame"].is_u64(), "{t}");
    assert!(
        ratio(w) >= ratio(t),
        "the worst is at least the sample that tripped: {t}"
    );
    assert_eq!(rows.len(), 1, "{rows:?}");
    assert_eq!(&rows[0]["trip"]["worst"], w);
    let d = rows[0]["full_level_drive_rms"]
        .as_f64()
        .expect("the play's drive at full level");
    assert!(d > 0.0, "{}", rows[0]);
    let dir = folder(&end);
    complete(&dir).await;
    let ej = read_json(&dir.join("end.json"));
    assert_eq!(&ej["end"]["trip"]["worst"], w, "{}", ej["end"]);
    let line: Value = serde_json::from_str(
        std::fs::read_to_string(dir.join("results/plays.jsonl"))
            .unwrap()
            .lines()
            .next()
            .expect("a play's line"),
    )
    .unwrap();
    assert_eq!(&line["row"]["trip"]["worst"], w);
    assert_eq!(line["row"]["full_level_drive_rms"].as_f64(), Some(d));
    let pj = read_json(&dir.join("results/prediction.json"));
    three(&pj["prediction"]);
    let _ = std::fs::remove_dir_all(dir);
}

/// The base article's limit response over its peak bound trips the run, which
/// names the limit channel.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_limit_channel_trips_the_run_and_names_itself() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::BaseArticle5x4;
    assert_eq!(s.limit_outputs(), 4..5);
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    let bound = s.full_level_g_rms();
    for ch in cfg["channels"].as_array_mut().unwrap() {
        if ch["role"] == "limit" {
            ch["limit"]["peak"] = json!(bound);
        }
    }
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    let end = c
        .wait_for("the trip", LONG, |e| {
            e.topic() == "mimo_twr.state"
                && e.data()["run_id"] == id
                && (e.data()["state"] == "finished" || e.data()["state"] == "review")
        })
        .await;
    let mut end = c.events[end].data().clone();
    if end["state"] == "review" {
        c.ok("mimo_twr.proceed", json!({})).await;
        end = wait_state(&mut c, &id, "finished").await;
    }
    eprintln!("limit: {}", end["end"]);
    assert_eq!(end["end"]["outcome"], "aborted", "{end}");
    let t = &end["end"]["trip"];
    assert_eq!(t["kind"], "limit_peak", "{end}");
    assert_eq!(t["channel"], "5", "{end}");
    assert_eq!(t["bound"].as_f64().unwrap(), bound, "{t}");
    assert!(t["at_frame"].is_u64(), "{t}");
    assert!(
        end["end"]["message"]
            .as_str()
            .unwrap()
            .starts_with("Limit peak on channel 5"),
        "{end}"
    );
    let dir = folder(&end);
    complete(&dir).await;
    let _ = std::fs::remove_dir_all(dir);
}

/// A manual run waits after each play; a stop or an abort then ends it under
/// its own outcome, and nothing plays after.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_stop_and_an_abort_end_the_run_under_their_own_outcomes() {
    let s = TwrStructure::Linear4x4;
    for (verb, outcome) in [
        ("mimo_twr.stop", "operator_stop"),
        ("mimo_twr.abort", "operator_abort"),
    ] {
        let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
        let mut c = Client::connect(addr).await;
        let sha = controller(&mut c, s, 11).await;
        let mut cfg = config(s, &sha);
        cfg["ladder"]["mode"] = json!("manual");
        let id = configure(&mut c, cfg).await;
        c.ok("mimo_twr.start", json!({})).await;
        wait_state(&mut c, &id, "review").await;
        c.ok("mimo_twr.proceed", json!({})).await;
        c.wait_for("the first play", LONG, |e| e.topic() == "mimo_twr.play")
            .await;
        c.ok(verb, json!({})).await;
        let end = wait_state(&mut c, &id, "finished").await;
        assert_eq!(end["end"]["outcome"], outcome, "{end}");
        assert_eq!(end["end"]["reason"], "operator", "{end}");
        let n = plays(&mut c).await.len();
        assert_eq!(n, 1, "{verb}");
        c.pump(Duration::from_millis(1500)).await;
        assert_eq!(plays(&mut c).await.len(), n, "a play after {verb}");
        let e = c.refused("mimo_twr.proceed", json!({})).await;
        assert_eq!(e["reason"], "wrong_state", "{e}");
        let dir = folder(&end);
        complete(&dir).await;
        assert_eq!(read_json(&dir.join("end.json"))["end"]["outcome"], outcome);
        // No text words the sender of the stop or the abort as the operator.
        let log: Vec<Value> = std::fs::read_to_string(dir.join("log.jsonl"))
            .unwrap()
            .lines()
            .map(|l| serde_json::from_str(l).unwrap())
            .collect();
        support::names_no_operator(&support::texts_of(&log, &end));
        let _ = std::fs::remove_dir_all(dir);
    }
}

/// The controller drops without a goodbye; nobody claims control within the
/// timeout; the run ends in its controlled stop.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_dropped_controller_ends_in_the_safe_stop() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(2)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["ladder"]["mode"] = json!("manual");
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    c.wait_for("the first play", LONG, |e| e.topic() == "mimo_twr.play")
        .await;
    // The watcher connects only now: a screen that reads nothing answers no
    // heartbeat, and the service lets it go after three (15 s), which a slow
    // host can spend reaching the first play.
    let mut watcher = Client::connect(addr).await;
    drop(c);
    let end = wait_state(&mut watcher, &id, "finished").await;
    assert_eq!(end["end"]["outcome"], "safe_stop", "{end}");
    assert_eq!(end["end"]["reason"], "orphan", "{end}");
}

/// The record's timeline entries.
fn log_lines(dir: &Path) -> Vec<Value> {
    std::fs::read_to_string(dir.join("log.jsonl"))
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

/// A panic on the run thread outside an engine call, injected as the first
/// play is recorded (a test-only hook, built only into debug builds and
/// honoured only on the simulator), ends the run as a fault that names the
/// run thread: the state leaves running, stop and abort answer with the end,
/// the engine's emergency stop is on the timeline, the record is closed with
/// the reason, and the next configure and run complete without a restart.
#[cfg(debug_assertions)]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_panic_on_the_run_thread_ends_the_run_by_name_and_the_next_run_completes() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["title"] = json!("a run whose thread panics");
    sds_control::mimo_twr::run::fault_injection::panic_in_record_play("a run whose thread panics");
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let i = c
        .wait_for("the run thread's end", Duration::from_secs(60), |e| {
            e.topic() == "mimo_twr.state"
                && e.data()["run_id"] == id
                && e.data()["state"] == "finished"
        })
        .await;
    let end = c.events[i].data().clone();
    assert_eq!(end["end"]["outcome"], "fault", "{end}");
    assert_eq!(end["end"]["reason"], "run_thread", "{end}");
    let message = end["end"]["message"].as_str().unwrap();
    assert!(message.contains("run thread"), "{message}");
    assert!(message.contains("injected"), "{message}");
    // Stop and abort say the run is over; nothing says it is stopping.
    for verb in ["mimo_twr.stop", "mimo_twr.abort"] {
        let r = c.ok(verb, json!({})).await;
        assert_eq!(r["state"], "finished", "{verb}: {r}");
        assert_eq!(r["end"]["reason"], "run_thread", "{verb}: {r}");
    }
    let now = c.ok("mimo_twr.state", json!({})).await;
    assert_eq!(now["state"], "finished", "{now}");
    // The record is closed with the reason, and the timeline has the
    // engine's emergency stop.
    let dir = folder(&end);
    let run = complete(&dir).await;
    assert_eq!(run["complete"], true);
    let ended = read_json(&dir.join("end.json"));
    assert_eq!(ended["end"]["outcome"], "fault", "{ended}");
    assert_eq!(ended["end"]["reason"], "run_thread", "{ended}");
    let trip = log_lines(&dir)
        .into_iter()
        .find(|l| l["kind"] == "trip" && l["data"]["reason"] == "run_thread")
        .expect("the run thread's fault on the timeline");
    assert_eq!(trip["data"]["emergency_stop"], "taken", "{trip}");
    let _ = std::fs::remove_dir_all(dir);
    // The service takes the next run without a restart.
    let next = configure(&mut c, config(s, &sha)).await;
    assert_ne!(next, id);
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &next, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &next, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let dir = folder(&end);
    complete(&dir).await;
    let _ = std::fs::remove_dir_all(dir);
}

/// Run `cfg`, titled `title`, to its end, after `hook` is given the title;
/// the end as published, and the end's timeline entry from the record, which
/// says how the outputs were let go.
async fn ends(
    c: &mut Client,
    mut cfg: Value,
    title: &str,
    hook: impl FnOnce(&str),
) -> (Value, Value) {
    cfg["title"] = json!(title);
    hook(title);
    let id = configure(c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(c, &id, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(c, &id, "finished").await;
    let dir = folder(&end);
    complete(&dir).await;
    let ended = log_lines(&dir)
        .into_iter()
        .find(|l| l["kind"] == "state" && l["text"].as_str().unwrap().starts_with("ended ("))
        .expect("the end on the timeline");
    assert_eq!(
        read_json(&dir.join("end.json"))["end"]["outcome"],
        end["end"]["outcome"]
    );
    let _ = std::fs::remove_dir_all(dir);
    (end, ended)
}

/// A law fault, a station fault mid-play and an error the engine returns each
/// end the run by name, with the outputs let go, and the next run completes.
/// The station fault and the engine error are injected by test-only hooks
/// (debug builds, the simulator only).
#[cfg(debug_assertions)]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_law_fault_a_station_fault_and_an_engine_error_each_end_the_run_by_name() {
    use sds_control::mimo_twr::run::fault_injection as inject;
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    // A law that refuses to be built ends the run as a law fault.
    let law = import_law(&mut c, "law_fixture_twr_mimo_misbehave").await;
    let mut cfg = config(s, &sha);
    cfg["law"] = json!({"id": law["id"], "params": {"mode": "new_error"}});
    let (end, ended) = ends(&mut c, cfg, "a law fault", |_| {}).await;
    assert_eq!(end["end"]["outcome"], "law_fault", "{end}");
    assert_eq!(end["end"]["reason"], "law_fault", "{end}");
    assert!(
        end["end"]["message"]
            .as_str()
            .unwrap()
            .contains("could not be built"),
        "{end}"
    );
    assert_eq!(ended["data"]["outputs"], "released", "{ended}");
    // The station's reads fail part way through the first play.
    let (end, ended) = ends(
        &mut c,
        config(s, &sha),
        "a station fault",
        inject::fail_station_reads_in_first_play,
    )
    .await;
    assert_eq!(end["end"]["outcome"], "fault", "{end}");
    assert_eq!(end["end"]["reason"], "station", "{end}");
    assert_eq!(end["end"]["trip"]["kind"], "station", "{end}");
    assert!(
        end["end"]["message"]
            .as_str()
            .unwrap()
            .contains("read failed"),
        "{end}"
    );
    assert_eq!(ended["data"]["outputs"], "released", "{ended}");
    // The engine returns an error from the first play.
    let (end, ended) = ends(
        &mut c,
        config(s, &sha),
        "an engine error",
        inject::engine_error_after_first_play,
    )
    .await;
    assert_eq!(end["end"]["outcome"], "fault", "{end}");
    assert_eq!(end["end"]["reason"], "config_invalid", "{end}");
    assert!(
        end["end"]["message"]
            .as_str()
            .unwrap()
            .starts_with("The run stopped in a play: "),
        "{end}"
    );
    assert_eq!(ended["data"]["outputs"], "released", "{ended}");
    // The service takes the next run.
    let (end, ended) = ends(&mut c, config(s, &sha), "the next run", |_| {}).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(ended["data"]["outputs"], "released", "{ended}");
}

/// Repeats at full level hold the passed drive and are counted as repeats.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_repeats_at_full_level_are_played_and_counted() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["ladder"]["repeats"] = json!({"kind": "count", "count": 3});
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    let rows = plays(&mut c).await;
    print_plays(&rows);
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let reps: Vec<&Value> = rows.iter().filter(|r| r["kind"] == "repeat").collect();
    assert_eq!(reps.len(), 3, "{rows:?}");
    assert!(reps.iter().all(|r| r["rung_db"] == 0), "{reps:?}");
    assert!(reps.iter().all(|r| r["law"].is_null()), "{reps:?}");
    assert_eq!(end["plays"]["repeats"], 3, "{end}");
    assert_eq!(end["plays"]["of_repeats"], 3, "{end}");
    let dir = folder(&end);
    complete(&dir).await;
    let _ = std::fs::remove_dir_all(dir);
}

/// The default simulator has no waveform replication structure: a run on it
/// is refused at arming, and says how to choose one.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_run_on_the_default_simulator_is_refused_until_a_structure_is_chosen() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    c.ok("station.select", json!({"kind": "sim"})).await;
    // the check says before Start what Start would refuse, and which structures would do
    let dry = c
        .ok(
            "mimo_twr.configure",
            json!({"config": config(s, &sha), "dry_run": true}),
        )
        .await;
    let said = dry["warnings"]
        .as_array()
        .unwrap()
        .iter()
        .find(|w| w["reason"] == "structure_not_chosen")
        .unwrap_or_else(|| panic!("nothing said before Start: {dry}"));
    let words = said["message"].as_str().unwrap();
    assert!(
        words.contains("this setup fits") && words.contains(s.name()),
        "{words}"
    );
    assert_eq!(
        dry["start_waits"],
        json!([{"reason": "structure_not_chosen", "message": words}])
    );
    let stations = c.ok("station.list", json!({})).await;
    let models = stations["stations"]
        .as_array()
        .unwrap()
        .iter()
        .find_map(|each| each["models"]["twr_structure"].as_array())
        .expect("the simulator lists its structures");
    assert!(models.iter().all(|m| m["rate_hz"] == 8192.0), "{models:?}");
    let r = c
        .call("mimo_twr.configure", json!({"config": config(s, &sha)}))
        .await;
    if r.get("error").is_none() {
        let e = c.refused("mimo_twr.arm", json!({})).await;
        assert_eq!(e["reason"], "structure_not_chosen", "{e}");
    } else {
        assert_eq!(r["error"]["reason"], "structure_not_chosen", "{r}");
    }
}

/// The plot of `id` in a `mimo_twr.data` frame, its arrays in place.
fn plot(e: &support::Event, id: &str) -> Value {
    let full = e.decoded.as_ref().expect("a binary frame").expanded();
    full["data"]["plots"]
        .as_array()
        .unwrap()
        .iter()
        .find(|p| p["id"] == id)
        .unwrap_or_else(|| panic!("no plot {id}"))
        .clone()
}

fn views_of(p: &Value) -> &Vec<Value> {
    p["views"].as_array().unwrap()
}

/// A series' numbers, as an array in place or a plain list.
fn values(v: &Value) -> Vec<f64> {
    v.get("values")
        .unwrap_or(v)
        .as_array()
        .unwrap_or_else(|| panic!("no numbers in {v}"))
        .iter()
        .map(|x| x.as_f64().unwrap_or(f64::NAN))
        .collect()
}

/// A subscribed screen gets `mimo_twr.data` in place of `mimo_twr.live`: once
/// when identification ends, after every play and when the run has finished,
/// each plot drawn from what the run keeps; and every play's row says what it
/// drove and where it started on the station's clock.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_subscribed_screen_gets_its_plots_in_place_of_the_live_frame() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 23).await;
    let id = configure(&mut c, config(s, &sha)).await;
    let sub = c
        .ok(
            "mimo_twr.subscribe",
            json!({"rate_hz": 2, "plots": [
                {"id": "ref", "quantity": "reference", "channel": "2", "points": 256},
                {"id": "drv", "quantity": "drive", "channel": "6", "points": 256},
                {"id": "frf", "quantity": "frf", "channel": "1"},
                {"id": "coh", "quantity": "coherence"},
                {"id": "cond", "quantity": "condition"},
                {"id": "pred", "quantity": "prediction"},
                {"id": "conv", "quantity": "error_by_play"},
                {"id": "law", "quantity": "law"},
                {"id": "num", "quantity": "readings"},
                {"id": "rows", "quantity": "plays"},
                {"id": "resp", "quantity": "response", "channel": "1"},
                {"id": "err", "quantity": "control_error"},
                {"id": "err2", "quantity": "control_error", "channel": "2"},
            ]}),
        )
        .await;
    assert_eq!(sub["default"], false, "{sub}");
    assert_eq!(sub["plots"][0]["channel"], "2", "{sub}");
    assert_eq!(sub["plots"][0]["points"], 256, "{sub}");
    assert_eq!(sub["quantities"].as_array().unwrap().len(), 16, "{sub}");
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    // Identification has ended: a frame with its figures and the prediction,
    // and nothing yet of a play.
    let i = c
        .wait_for("mimo_twr.data after identification", LONG, |e| {
            e.topic() == "mimo_twr.data" && e.data()["state"] == "review"
        })
        .await;
    let e = &c.events[i];
    assert_eq!(views_of(&plot(e, "frf")).len(), 2);
    let gain = views_of(&plot(e, "frf"))[0].clone();
    assert_eq!(gain["title"], "Identification Gain");
    assert_eq!(gain["series"].as_array().unwrap().len(), s.dims().1);
    assert_eq!(views_of(&plot(e, "coh")).len(), 1);
    assert_eq!(views_of(&plot(e, "cond")).len(), 1);
    let pred = views_of(&plot(e, "pred"))[0].clone();
    assert_eq!(pred["rows"].as_array().unwrap().len(), 4 + s.dims().1);
    let reference = views_of(&plot(e, "ref"))[0].clone();
    assert_eq!(reference["title"], "Reference");
    assert!(
        reference["series"][0]["y"]["shape"][0].as_u64().unwrap() <= 2 * 256,
        "{reference}"
    );
    assert!(views_of(&plot(e, "drv")).is_empty());
    assert!(views_of(&plot(e, "conv")).is_empty());
    assert!(views_of(&plot(e, "resp")).is_empty());
    assert!(views_of(&plot(e, "err")).is_empty());
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let rows = plays(&mut c).await;
    // The last frame is the finished run's.
    let i = c
        .wait_for("mimo_twr.data when finished", LONG, |e| {
            e.topic() == "mimo_twr.data" && e.data()["state"] == "finished"
        })
        .await;
    let e = &c.events[i];
    let table = views_of(&plot(e, "rows"))[0].clone();
    assert_eq!(table["rows"].as_array().unwrap().len(), rows.len());
    let drive = views_of(&plot(e, "drv"))[0].clone();
    assert_eq!(drive["title"], "Drive");
    assert_eq!(drive["series"][0]["role"], "drive");
    let conv = views_of(&plot(e, "conv"))[0].clone();
    assert_eq!(conv["series"].as_array().unwrap().len(), 2 * 4);
    assert!(!views_of(&plot(e, "law")).is_empty());
    // The last play's record draws the response.
    assert!(!views_of(&plot(e, "resp")).is_empty());
    // The control error is the last play's by third-octave band: each control's largest is the
    // spectral error its row was judged to, about a flat target, with no bounds to draw.
    let drawn = |id: &str| {
        let v = views_of(&plot(e, id))[0].clone();
        assert_eq!(v["title"], "Control Error");
        v["series"].as_array().unwrap().clone()
    };
    let names = |s: &[Value]| -> Vec<String> {
        s.iter()
            .map(|s| s["name"].as_str().unwrap().to_owned())
            .collect()
    };
    let all = drawn("err");
    assert_eq!(
        names(&all),
        ["Control 1", "Control 2", "Control 3", "Control 4", "Target"]
    );
    assert_eq!(names(&drawn("err2")), ["Control 2", "Target"]);
    let judged = rows.last().unwrap()["verdict"]["controls"]
        .as_array()
        .unwrap();
    for (s, row) in all.iter().zip(judged) {
        let y = values(&s["y"]);
        assert!(y.len() > 10, "{s}");
        let worst = y
            .iter()
            .fold(0.0f64, |w, e| if e.abs() > w.abs() { *e } else { w });
        let said = row["spectral_error_db"].as_f64().unwrap();
        println!("{} at worst {worst:.4} dB, its row {said}", s["name"]);
        assert!((worst - said).abs() < 1e-3, "{worst} against {said}");
    }
    assert!(values(&all[4]["y"]).iter().all(|y| *y == 0.0));
    // A frame after every play, and none of the live frames once subscribed.
    let data_states: Vec<&Value> = c
        .of_topic("mimo_twr.data")
        .into_iter()
        .map(|e| &e.data()["plays"]["done"])
        .collect();
    for k in 1..=rows.len() {
        assert!(
            data_states.iter().any(|d| d.as_u64() == Some(k as u64)),
            "no mimo_twr.data after play {k}: {data_states:?}"
        );
    }
    assert!(
        c.of_topic("mimo_twr.live").is_empty(),
        "a subscribed screen got mimo_twr.live"
    );
    // Each row says what it drove, from where on the station's clock, and how
    // long it was.
    let mut last_start = 0;
    for r in &rows {
        let vpk = r["drive_vpk"].as_array().unwrap();
        assert_eq!(vpk.len(), s.dims().1, "{r}");
        assert!(vpk.iter().all(|v| v.as_f64().unwrap() > 0.0), "{r}");
        assert!(
            vpk.iter().all(|v| v.as_f64().unwrap() <= 10.0),
            "a drive over its ceiling: {r}"
        );
        let start = r["start_frame"].as_u64().unwrap();
        assert!(start > last_start, "{r}");
        last_start = start;
        assert_eq!(r["frames"], end["grid"]["record_len"], "{r}");
        assert_eq!(
            r["at_s"].as_f64().unwrap(),
            start as f64 / s.rate_hz(),
            "{r}"
        );
        assert_eq!(r["law"]["segments"], 1, "{r}");
    }
    // The last drive drawn is the last row's: its peak on drive 6 (the second).
    let peak = drive["series"][0]["y"]["values"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_f64().unwrap().abs())
        .fold(0.0f64, f64::max);
    let want = rows.last().unwrap()["drive_vpk"][1].as_f64().unwrap();
    assert!(
        (peak - want).abs() <= 1e-9 * want.max(1.0),
        "{peak} drawn against {want} in the row"
    );
    let _ = std::fs::remove_dir_all(folder(&end));
}

/// Back on the default subscription, a screen gets `mimo_twr.live` again;
/// a plot naming a channel where its quantity takes none is refused.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_default_subscription_brings_the_live_frame_back() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 29).await;
    let id = configure(&mut c, config(s, &sha)).await;
    let e = c
        .refused(
            "mimo_twr.subscribe",
            json!({"plots": [{"id": "c", "quantity": "condition", "channel": "1"}]}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    c.ok("mimo_twr.subscribe", json!({"plots": []})).await;
    c.ok("mimo_twr.subscribe", json!({"default": true})).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    let i = c
        .wait_for("mimo_twr.live", LONG, |e| e.topic() == "mimo_twr.live")
        .await;
    let live = c.events[i].data().clone();
    assert_eq!(live["plays"]["of_rung"], 8, "{live}");
    assert!(live.get("views").is_some(), "{live}");
    c.ok("mimo_twr.abort", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    if let Some(f) = end["end"]["record"]["folder"].as_str() {
        let _ = std::fs::remove_dir_all(f);
    }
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

async fn import_law(c: &mut Client, name: &str) -> Value {
    c.ok(
        "laws.import",
        json!({"path": law_file(name).display().to_string()}),
    )
    .await["law"]
        .clone()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_law_file_runs_the_simulator_to_full_level_and_is_kept_in_the_record() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 13).await;
    let law = import_law(&mut c, "hertzforge_law_twr_mimo_matrix").await;
    assert_eq!(law["world"], "twr_mimo", "{law}");
    assert_eq!(law["builtin"], false, "{law}");
    let id = law["id"].as_str().unwrap().to_owned();
    let listed = c.ok("laws.list", json!({"world": "twr_mimo"})).await["laws"]
        .as_array()
        .unwrap()
        .iter()
        .find(|l| l["id"] == id.as_str())
        .cloned()
        .expect("the imported law is listed");
    assert_eq!(listed["check"]["hardware"], false, "{listed}");
    // The simulator takes a law file that has not been checked.
    let mut cfg = config(s, &sha);
    cfg["law"] = json!({"id": id, "params": {}});
    let run = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &run, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &run, "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    // The state names the law as armed: the file by its SHA-256.
    assert_eq!(end["law"]["id"], id.as_str(), "{}", end["law"]);
    assert_eq!(end["law"]["sha256"], id.as_str(), "{}", end["law"]);
    assert_eq!(end["law"]["name"], law["name"], "{}", end["law"]);
    assert_eq!(end["law"]["version"], law["version"], "{}", end["law"]);
    let rows = plays(&mut c).await;
    let last = rows.last().unwrap();
    assert_eq!(last["rung_db"], 0, "{last}");
    assert_eq!(last["verdict"]["passed"], true, "{last}");
    assert!(
        rows.iter().any(|r| r["law"].is_object()),
        "the file's law was called: {rows:?}"
    );
    let dir = folder(&end);
    complete(&dir).await;
    // The file was timed on this record when the run armed, once, well
    // within its budget, and the time is on the timeline.
    let timed: Vec<Value> = log_lines(&dir)
        .into_iter()
        .filter(|l| l["kind"] == "law" && l["data"]["timings_ms"].is_array())
        .collect();
    assert_eq!(timed.len(), 1, "{timed:?}");
    let d = &timed[0]["data"];
    assert_eq!(d["budget_ms"], 1000.0, "{d}");
    assert_eq!(d["limit_ms"], 1000.0, "{d}");
    assert_eq!(
        (&d["stopped"], &d["unanswered"]),
        (&json!(false), &Value::Null),
        "{d}"
    );
    assert_eq!(d["segments"], 1, "{d}");
    assert_eq!(d["timings_ms"].as_array().unwrap().len(), 1, "{d}");
    assert!(d["took_ms"].as_f64().unwrap() <= 1000.0, "{d}");
    let text = timed[0]["text"].as_str().unwrap();
    assert!(
        text.starts_with("the law file's iterate took ")
            && text.ends_with(" ms on this record, within its budget of 1000 ms"),
        "{text}"
    );
    let kept = read_json(&dir.join("law/law.json"));
    assert_eq!(kept["sha256"], id.as_str(), "{kept}");
    assert_eq!(kept["builtin"], false, "{kept}");
    let bytes = std::fs::read(law_file("hertzforge_law_twr_mimo_matrix")).unwrap();
    let copies: Vec<PathBuf> = std::fs::read_dir(dir.join("law"))
        .unwrap()
        .filter_map(|e| e.ok().map(|e| e.path()))
        .filter(|p| p.extension().is_some_and(|x| x == "wasm"))
        .collect();
    assert_eq!(copies.len(), 1, "{copies:?}");
    assert_eq!(std::fs::read(&copies[0]).unwrap(), bytes);
    let _ = std::fs::remove_dir_all(dir);
}

/// Every file under `dir`, with its size.
fn files_under(dir: &Path) -> Vec<(PathBuf, u64)> {
    let mut out = Vec::new();
    let mut todo = vec![dir.to_path_buf()];
    while let Some(d) = todo.pop() {
        for e in std::fs::read_dir(&d).into_iter().flatten().flatten() {
            let p = e.path();
            if p.is_dir() {
                todo.push(p);
            } else {
                out.push((p, e.metadata().map(|m| m.len()).unwrap_or(0)));
            }
        }
    }
    out.sort();
    out
}

/// The 24 x 12 on a record of 65 536 frames (three segments for a law
/// file): the `matrix` law file, whose iterate there takes about 3.4 s
/// against the 2 s budget of an 8 s record (measured 2026-12-02), is timed
/// when the run arms and refused `law_over_budget` before the station is
/// opened, by `arm` and by `start`, with the time, the budget and what to
/// do; the run stays configured, no station is named, and no file is
/// written. The built-in `matrix` on the same run is not timed and arms.
/// On the wall clock: the refusal is the law's time, not an injected one. A
/// machine with little to spare can hold the law's seed past its own budget
/// first (four iterates' worth): the law is refused by the same name, for the
/// call it did not answer. The engine's tests time both on a stopped clock.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_law_file_over_its_budget_on_the_record_is_refused_at_arm_and_a_built_in_arms() {
    let o = opts(Duration::from_secs(120));
    let root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear24x12;
    let section = 65_536 - (2.0 * 0.25 * s.rate_hz()) as usize;
    let sha = controller_of(&mut c, s, 5, section).await;
    let law = import_law(&mut c, "hertzforge_law_twr_mimo_matrix").await;
    let id = law["id"].as_str().unwrap().to_owned();
    let mut cfg = config(s, &sha);
    cfg["law"] = json!({"id": id, "params": {}});
    let run = configure(&mut c, cfg.clone()).await;
    let before = files_under(&root);
    for verb in ["mimo_twr.arm", "mimo_twr.start"] {
        let t0 = std::time::Instant::now();
        let e = c.refused(verb, json!({})).await;
        eprintln!(
            "{verb}: refused in {:.1} s: {e}",
            t0.elapsed().as_secs_f64()
        );
        assert_eq!(e["reason"], "law_over_budget", "{e}");
        let d = &e["detail"];
        assert_eq!(d["budget_ms"], 2000.0, "{d}");
        assert_eq!(d["record_len"], 65_536, "{d}");
        assert_eq!(d["segments"], 3, "{d}");
        assert_eq!(d["limit_ms"], 2000.0, "{d}");
        let took = d["took_ms"].as_f64().unwrap();
        assert!(took >= 2000.0, "{d}");
        // An iterate past the budget after its second segment is stopped
        // there, its third segment not called.
        let record = "on this record (65536 frames in 3 segments)";
        let why = if let Some(call) = d["unanswered"].as_str() {
            assert!(call.starts_with("its seed: "), "{d}");
            assert_eq!(d["timings_ms"], json!([]), "{d}");
            assert!(took > 8000.0, "the seed's budget: {d}");
            format!("did not answer {call}, {record}, so the run would miss it too")
        } else {
            // `took_ms` is rounded to 0.1 ms, and the message's figure to 1 ms from the time itself.
            let (said, _) = e["message"].as_str().unwrap().split_once(" ms ").unwrap();
            let said: f64 = said.rsplit(' ').next().unwrap().parse().unwrap();
            assert!((said - took).abs() <= 0.55 + 1e-9, "{said} for {took}: {e}");
            let took = if d["stopped"] == true {
                format!("was stopped after {said:.0} ms of")
            } else {
                format!("took {said:.0} ms for")
            };
            format!(
                "{took} one iterate {record}, over its budget of 2000 ms, so every call of the \
                 run would miss"
            )
        };
        assert_eq!(
            e["message"].as_str().unwrap(),
            format!(
                "The control law matrix {why}. Use a shorter record, a smaller setup (fewer \
                 controls, drives or limit channels), or a built-in law."
            ),
            "{e}"
        );
        let st = c.ok("mimo_twr.state", json!({})).await;
        assert_eq!(st["run_id"], run, "{st}");
        assert_eq!(st["state"], "configured", "{st}");
        assert!(st["source"].is_null(), "no station was opened: {st}");
    }
    assert_eq!(files_under(&root), before, "nothing was written");
    // The built-in on the same run is not timed: it arms.
    cfg["law"] = json!({"id": "matrix", "params": {}});
    let run = configure(&mut c, cfg).await;
    let st = c.ok("mimo_twr.arm", json!({})).await;
    assert_eq!(st["run_id"], run, "{st}");
    assert_eq!(st["state"], "armed", "{st}");
    c.ok("mimo_twr.stop", json!({})).await;
    let end = wait_state(&mut c, &run, "finished").await;
    let dir = folder(&end);
    complete(&dir).await;
    let timed: Vec<Value> = log_lines(&dir)
        .into_iter()
        .filter(|l| l["data"]["timings_ms"].is_array())
        .collect();
    assert!(timed.is_empty(), "{timed:?}");
    let _ = std::fs::remove_dir_all(dir);
}

/// A fictional NI station: one input module, one output module, no driver to open them.
fn test_station(n: usize) -> Vec<DiscoveredDevice> {
    let dev = |id: &str, product: &str, n_in: usize, n_out: usize, slot: Option<u32>| {
        let mut d = DiscoveredDevice::new(id, product);
        d.serial = format!("T-{id}");
        if slot.is_some() {
            d.parent = Some("TestStation9".into());
            d.slot = slot;
        }
        d.inputs = (0..n_in)
            .map(|k| DiscoveredChannel::new(format!("{id}/ai{k}"), format!("ai{k}")))
            .collect();
        d.outputs = (0..n_out)
            .map(|k| DiscoveredChannel::new(format!("{id}/ao{k}"), format!("ao{k}")))
            .collect();
        d
    };
    vec![
        dev("TestStation9", "test chassis", 0, 0, None),
        dev("TestStation9Mod1", "test input module", n, 0, Some(1)),
        dev("TestStation9Mod2", "test output module", 0, n, Some(2)),
    ]
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_an_unchecked_law_file_cannot_arm_on_hardware_and_a_built_in_meets_the_station() {
    let s = TwrStructure::Linear4x4;
    let (no, nd) = s.dims();
    let o = options(
        FixedScanner(Ok(test_station(no.max(nd)))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let data_root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    // The reference is imported on the simulator, then the station changes.
    let sha = controller(&mut c, s, 17).await;
    let law = import_law(&mut c, "hertzforge_law_twr_mimo_matrix").await;
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["TestStation9Mod1", "TestStation9Mod2"]}),
    )
    .await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let rows: Vec<Value> = (0..no)
        .map(|i| {
            let mut r = row(
                i + 1,
                if i < s.n_controls() {
                    "control"
                } else {
                    "monitor"
                },
            );
            r["physical"] = json!({"device": "TestStation9Mod1", "channel": format!("ai{i}")});
            r
        })
        .chain((0..nd).map(|d| {
            let mut r = row(no + d + 1, "drive");
            r["physical"] = json!({"device": "TestStation9Mod2", "channel": format!("ao{d}")});
            r
        }))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    let mut cfg = config(s, &sha);
    cfg["law"] = json!({"id": law["id"], "params": {}});
    configure(&mut c, cfg.clone()).await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(e["reason"], "law_not_checked", "{e}");
    // The refusal says what a passed check covers: the file at its default
    // parameters, not the values a setup gives.
    assert!(
        e["message"].as_str().is_some_and(|m| m.contains(
            "A passed check covers the file at its default parameters, as the check runs it; \
             the values a setup gives are not checked."
        )),
        "{e}"
    );
    assert_eq!(
        e["detail"]["check_version"],
        hertzforge_mimo_twr_laws::TWR_MIMO_CHECK_VERSION,
        "{e}"
    );
    assert_eq!(c.ok("mimo_twr.plays", json!({})).await["plays"], json!([]));
    c.ok("mimo_twr.clear", json!({})).await;
    // The built-in `matrix`, with no check record, passes the law gate to
    // the station's own refusal: the station's missing driver refuses the
    // arm before anything is driven.
    let id = hertzforge_mimo_twr_laws::default_law();
    assert_eq!(id, "matrix");
    cfg["law"] = json!({"id": id, "params": {}});
    configure(&mut c, cfg).await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    assert!(
        e["message"]
            .as_str()
            .is_some_and(|m| m.starts_with("The station could not be armed: ")),
        "{e}"
    );
    assert_eq!(c.ok("mimo_twr.plays", json!({})).await["plays"], json!([]));
    let _ = std::fs::remove_dir_all(&data_root);
}

/// On a hardware station a run with a drive that has no ceiling is refused
/// at arm by name, before the station is opened, naming each such drive
/// and its field; with every ceiling given the arm goes on to the station.
/// The simulator arms a drive with no ceiling, as it did.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_drive_with_no_ceiling_is_refused_at_arm_on_a_hardware_station_only() {
    let s = TwrStructure::Linear4x4;
    let (no, nd) = s.dims();
    let o = options(
        FixedScanner(Ok(test_station(no.max(nd)))),
        0.0,
        Duration::from_secs(30),
        Duration::from_secs(5),
    );
    let data_root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let sha = controller(&mut c, s, 17).await;
    // The simulator: no ceiling on any drive still arms.
    let mut cfg = config(s, &sha);
    cfg["title"] = json!("a run with no ceilings on the simulator");
    let drives: Vec<usize> = cfg["channels"]
        .as_array()
        .unwrap()
        .iter()
        .enumerate()
        .filter(|(_, ch)| ch["role"] == "drive")
        .map(|(i, _)| i)
        .collect();
    assert_eq!(drives.len(), nd);
    for &i in &drives {
        cfg["channels"][i]["ceiling_vpk"] = Value::Null;
    }
    let id = configure(&mut c, cfg).await;
    let armed = c.ok("mimo_twr.arm", json!({})).await;
    assert_eq!(armed["state"], "armed", "{armed}");
    c.ok("mimo_twr.stop", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    if let Some(f) = end["end"]["record"]["folder"].as_str() {
        let _ = std::fs::remove_dir_all(f);
    }
    c.ok("mimo_twr.clear", json!({})).await;
    // A hardware station.
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["TestStation9Mod1", "TestStation9Mod2"]}),
    )
    .await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let rows: Vec<Value> = (0..no)
        .map(|i| {
            let mut r = row(
                i + 1,
                if i < s.n_controls() {
                    "control"
                } else {
                    "monitor"
                },
            );
            r["physical"] = json!({"device": "TestStation9Mod1", "channel": format!("ai{i}")});
            r
        })
        .chain((0..nd).map(|d| {
            let mut r = row(no + d + 1, "drive");
            r["physical"] = json!({"device": "TestStation9Mod2", "channel": format!("ao{d}")});
            r
        }))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    let mut cfg = config(s, &sha);
    cfg["title"] = json!("a run with two drives with no ceiling on hardware");
    let (a, b) = (drives[1], drives[3]);
    let names = [
        cfg["channels"][a]["channel"].clone(),
        cfg["channels"][b]["channel"].clone(),
    ];
    cfg["channels"][a]["ceiling_vpk"] = Value::Null;
    cfg["channels"][b]["ceiling_vpk"] = Value::Null;
    configure(&mut c, cfg.clone()).await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(e["reason"], "ceiling_missing", "{e}");
    let m = e["message"].as_str().unwrap();
    assert!(
        m.contains("hardware station") && m.contains("ceiling"),
        "{e}"
    );
    for n in &names {
        assert!(m.contains(n.as_str().unwrap()), "{e}");
    }
    assert_eq!(e["detail"]["channels"], json!(names), "{e}");
    let fields: Vec<&str> = e["detail"]["errors"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["field"].as_str().unwrap())
        .collect();
    assert_eq!(
        fields,
        [
            format!("config.channels[{a}].ceiling_vpk"),
            format!("config.channels[{b}].ceiling_vpk"),
        ],
        "{e}"
    );
    assert_eq!(c.ok("mimo_twr.plays", json!({})).await["plays"], json!([]));
    c.ok("mimo_twr.clear", json!({})).await;
    // Every ceiling given: the refusal is the station's own (no driver).
    cfg["channels"][a]["ceiling_vpk"] = json!(10);
    cfg["channels"][b]["ceiling_vpk"] = json!(10);
    configure(&mut c, cfg).await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    let _ = std::fs::remove_dir_all(&data_root);
}

/// Every play leaves its measured record: the row says each drive's peak
/// (the seed play's too) and each limit channel's peak, the plots of the
/// last play's response, error, envelope and limit channel are drawn,
/// `mimo_twr.record` gives the play's records as views, and each play's shot
/// in the streams says its kind, level, outcome and lag, as TWR's do.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_every_play_leaves_its_record_in_the_rows_the_plots_and_the_record_views() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::BaseArticle5x4;
    let sha = controller(&mut c, s, 11).await;
    let id = configure(&mut c, config(s, &sha)).await;
    c.ok(
        "mimo_twr.subscribe",
        json!({"rate_hz": 2, "plots": [
            {"id": "resp", "quantity": "response", "channel": "1", "points": 256},
            {"id": "err", "quantity": "error", "channel": "1", "points": 256},
            {"id": "env", "quantity": "envelope", "channel": "2", "points": 256},
            {"id": "lim", "quantity": "limit", "points": 256},
            {"id": "drv", "quantity": "drive", "points": 256},
        ]}),
    )
    .await;
    c.ok("mimo_twr.start", json!({})).await;
    let r = wait_state(&mut c, &id, "review").await;
    assert_eq!(r["prediction"]["held"], false, "{r}");
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    let rows = plays(&mut c).await;
    print_plays(&rows);
    assert!(!rows.is_empty(), "{end}");
    let nd = s.dims().1;
    for r in &rows {
        let vpk = r["drive_vpk"].as_array().unwrap();
        assert_eq!(vpk.len(), nd, "the play's drive peaks: {r}");
        assert!(vpk.iter().all(|v| v.as_f64().unwrap() > 0.0), "{r}");
        let lp = r["limit_peak"].as_array().unwrap();
        assert_eq!(lp.len(), 1, "{r}");
        assert!(
            lp[0].as_f64().is_some_and(|x| x > 0.0),
            "the limit peak: {r}"
        );
    }
    assert_eq!(rows[0]["seed"], true);
    let i = c
        .wait_for("mimo_twr.data when finished", LONG, |e| {
            e.topic() == "mimo_twr.data" && e.data()["state"] == "finished"
        })
        .await;
    let e = &c.events[i];
    let resp = views_of(&plot(e, "resp")).clone();
    assert_eq!(resp.len(), 1, "{resp:?}");
    let roles: Vec<&str> = resp[0]["series"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["role"].as_str().unwrap())
        .collect();
    assert_eq!(roles, ["measured", "reference"]);
    assert_eq!(views_of(&plot(e, "err")).len(), 1);
    let env = views_of(&plot(e, "env")).clone();
    assert_eq!(env.len(), 1);
    let roles: Vec<&str> = env[0]["series"]
        .as_array()
        .unwrap()
        .iter()
        .map(|s| s["role"].as_str().unwrap())
        .collect();
    assert_eq!(
        roles,
        ["measured", "tolerance", "tolerance", "abort", "abort"]
    );
    let lim = views_of(&plot(e, "lim")).clone();
    assert_eq!(lim.len(), 1);
    assert_eq!(lim[0]["series"].as_array().unwrap().len(), 3, "{}", lim[0]);
    // The drive drawn is the last play's as played: its peak is the row's.
    let drv = views_of(&plot(e, "drv"))[0].clone();
    let peak = ["y", "y_min"]
        .iter()
        .flat_map(|k| drv["series"][0][*k]["values"].as_array().unwrap().clone())
        .map(|v| v.as_f64().unwrap().abs())
        .fold(0.0f64, f64::max);
    let want = rows.last().unwrap()["drive_vpk"][0].as_f64().unwrap();
    assert!(
        (peak - want).abs() <= 1e-6 * want.max(1.0),
        "{peak} against {want}"
    );
    // The last play's records as views: each control, the limit, each drive.
    let last = rows.last().unwrap()["index"].clone();
    let rec = c
        .ok("mimo_twr.record", json!({"index": last, "points": 128}))
        .await;
    assert_eq!(
        rec["views"].as_array().unwrap().len(),
        s.n_controls() + 1 + nd,
        "{}",
        rec["play"]
    );
    // Each play's shot in the streams: its kind, level, outcome and lag.
    let dir = folder(&end);
    complete(&dir).await;
    let st = read_json(&dir.join("streams").join("inputs").join("stream.json"));
    let shots: Vec<&Value> = st["shots"]
        .as_array()
        .unwrap()
        .iter()
        .filter(|s| s["what"] == "play")
        .collect();
    assert_eq!(shots.len(), rows.len(), "{st}");
    for (sh, r) in shots.iter().zip(&rows) {
        assert_eq!(sh["play"], r["index"], "{sh}");
        assert_eq!(sh["level_db"], r["rung_db"], "{sh}");
        assert_eq!(sh["lag_frames"], r["lag_frames"], "{sh}");
        assert_eq!(sh["outcome"], "judged", "{sh}");
        assert_eq!(sh["kind"], r["kind"], "{sh}");
    }
    let _ = std::fs::remove_dir_all(dir);
}

/// The state once play `done` has been judged and the run waits between
/// plays.
async fn between(c: &mut Client, id: &Value, done: u64) -> Value {
    let i = c
        .wait_for(&format!("between plays after {done}"), LONG, |e| {
            let d = e.data();
            e.topic() == "mimo_twr.state"
                && &d["run_id"] == id
                && (d["state"] == "finished"
                    || (d["state"] == "running"
                        && d["plays"]["done"] == done
                        && (d["phase"] == "waiting" || d["phase"] == "holding")))
        })
        .await;
    let d = c.events[i].data().clone();
    assert_eq!(d["state"], "running", "{d}");
    d
}

/// Iterate at the rung in force until a play passes; `done` the plays
/// judged so far. Returns the plays judged after.
async fn iterate_to_pass(c: &mut Client, id: &Value, mut done: u64) -> u64 {
    for _ in 0..8 {
        let rows = plays(c).await;
        if rows.last().is_some_and(|r| r["verdict"]["passed"] == true) {
            return done;
        }
        c.ok("mimo_twr.iterate", json!({})).await;
        done += 1;
        between(c, id, done).await;
    }
    panic!("no pass in 8 plays: {:?}", plays(c).await);
}

/// In the manual mode the operator moves the ladder: down to any lower rung,
/// up one rung once the rung has passed, never past either end; every move
/// is on the timeline, made by the operator, and the next play is at the rung
/// moved to.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_operator_steps_the_manual_ladder_down_up_and_to_a_rung() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["ladder"]["rungs_db"] = json!([-12, -6, 0]);
    cfg["ladder"]["mode"] = json!("manual");
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    wait_state(&mut c, &id, "review").await;
    c.ok("mimo_twr.proceed", json!({})).await;
    let mut done = 1;
    between(&mut c, &id, done).await;

    // Past either end, or not a rung: not_a_rung, naming the ladder.
    let e = c.refused("mimo_twr.level", json!({"delta_db": -1})).await;
    assert_eq!(e["reason"], "not_a_rung", "{e}");
    assert_eq!(e["detail"]["levels_db"], json!([-12, -6, 0]), "{e}");
    let e = c.refused("mimo_twr.level", json!({"rung": 3})).await;
    assert_eq!(e["reason"], "not_a_rung", "{e}");
    // Up more than one rung, or to the rung in force: not offered.
    let e = c.refused("mimo_twr.level", json!({"rung": 2})).await;
    assert_eq!(e["reason"], "level_not_available", "{e}");
    let e = c.refused("mimo_twr.level", json!({"rung": 0})).await;
    assert_eq!(e["reason"], "level_not_available", "{e}");

    done = iterate_to_pass(&mut c, &id, done).await;
    let r = c.ok("mimo_twr.level", json!({"delta_db": 1})).await;
    assert_eq!(r["level_db"], -6, "{r}");
    // A rung not yet passed is not left upward.
    let e = c.refused("mimo_twr.level", json!({"delta_db": 1})).await;
    assert_eq!(e["reason"], "level_not_available", "{e}");
    c.ok("mimo_twr.iterate", json!({})).await;
    done += 1;
    between(&mut c, &id, done).await;
    assert_eq!(plays(&mut c).await.last().unwrap()["rung_db"], -6);

    // Down, and the next play is there, its rung started afresh.
    let r = c.ok("mimo_twr.level", json!({"delta_db": -1})).await;
    assert_eq!(r["level_db"], -12, "{r}");
    let st = c.ok("mimo_twr.state", json!({})).await;
    assert_eq!(st["rung"], 0, "{st}");
    assert_eq!(st["plays"]["at_rung"], 0, "{st}");
    c.ok("mimo_twr.iterate", json!({})).await;
    done += 1;
    between(&mut c, &id, done).await;
    let last = plays(&mut c).await.last().unwrap().clone();
    assert_eq!(last["rung_db"], -12, "{last}");
    assert_eq!(last["plays_at_rung"], 1, "{last}");

    // To a rung: up one after a pass, then down by its place.
    done = iterate_to_pass(&mut c, &id, done).await;
    let r = c.ok("mimo_twr.level", json!({"rung": 1})).await;
    assert_eq!(r["level_db"], -6, "{r}");
    let r = c.ok("mimo_twr.level", json!({"rung": 0})).await;
    assert_eq!(r["level_db"], -12, "{r}");
    c.ok("mimo_twr.iterate", json!({})).await;
    done += 1;
    between(&mut c, &id, done).await;
    assert_eq!(plays(&mut c).await.last().unwrap()["rung_db"], -12);

    // Every move on the timeline, as the operator's.
    let log = c.ok("mimo_twr.log", json!({})).await["entries"]
        .as_array()
        .unwrap()
        .clone();
    let said: Vec<&str> = log
        .iter()
        .filter(|e| e["kind"] == "level")
        .filter_map(|e| e["text"].as_str())
        .filter(|t| t.starts_with("rung ") || t.starts_with("go to rung"))
        .collect();
    assert_eq!(
        said,
        vec![
            "rung up: from -12 dB to -6 dB; the next play is there",
            "rung down: from -6 dB to -12 dB; the next play is there",
            "go to rung: from -12 dB to -6 dB; the next play is there",
            "go to rung: from -6 dB to -12 dB; the next play is there",
        ],
        "{log:?}"
    );
    c.ok("mimo_twr.stop", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    let dir = folder(&end);
    complete(&dir).await;
    let moves: Vec<(String, i64, i64)> = std::fs::read_to_string(dir.join("log.jsonl"))
        .unwrap()
        .lines()
        .map(|l| serde_json::from_str::<Value>(l).unwrap())
        .filter(|e| {
            e["kind"] == "level"
                && e["data"]["by"] == "Test Operator at Shell (controller)"
                && e["data"]["action"]
                    .as_str()
                    .is_some_and(|a| a.starts_with("rung_"))
        })
        .map(|e| {
            (
                e["data"]["action"].as_str().unwrap().to_owned(),
                e["data"]["from_db"].as_i64().unwrap(),
                e["data"]["level_db"].as_i64().unwrap(),
            )
        })
        .collect();
    assert_eq!(
        moves,
        vec![
            ("rung_up".to_owned(), -12, -6),
            ("rung_down".to_owned(), -6, -12),
            ("rung_jump".to_owned(), -12, -6),
            ("rung_jump".to_owned(), -6, -12),
        ]
    );
    let _ = std::fs::remove_dir_all(dir);
}

/// A monitor with a column has its reference conditioned with the controls':
/// the record's reference holds it after the controls, and its Reference plot
/// is drawn.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_monitors_reference_is_recorded_after_the_controls() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let mut cfg = config(s, &sha);
    cfg["channels"][3]["role"] = json!("monitor");
    let id = configure(&mut c, cfg).await;
    c.ok(
        "mimo_twr.subscribe",
        json!({"rate_hz": 2, "plots": [
            {"id": "mon", "quantity": "reference", "channel": "4", "points": 256},
        ]}),
    )
    .await;
    c.ok("mimo_twr.start", json!({})).await;
    let r = wait_state(&mut c, &id, "review").await;
    assert_eq!(r["monitors"], 1, "{r}");
    let i = c
        .wait_for("mimo_twr.data in review", LONG, |e| {
            e.topic() == "mimo_twr.data" && e.data()["state"] == "review"
        })
        .await;
    let mon = views_of(&plot(&c.events[i], "mon"))[0].clone();
    assert!(
        values(&mon["series"][0]["y"]).iter().any(|v| v.abs() > 0.0),
        "{mon}"
    );
    c.ok("mimo_twr.stop", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    let dir = folder(&end);
    complete(&dir).await;
    let reference = read_json(&dir.join("results").join("reference.json"));
    assert_eq!(
        reference["channels"]["responses"],
        json!(["1", "2", "3", "4"]),
        "{reference}"
    );
    let n = r["grid"]["record_len"].as_u64().unwrap();
    assert_eq!(
        reference["arrays"][0]["shape"],
        json!([4, n]),
        "{reference}"
    );
    // The prediction held nothing, so it was written when it was made.
    let pred = read_json(&dir.join("results").join("prediction.json"));
    assert_eq!(pred["hold_answers"], json!([]), "{pred}");
    let _ = std::fs::remove_dir_all(dir);
}

/// The (reason, field) of every item of a `config_invalid` refusal.
fn items(e: &Value) -> Vec<(String, String)> {
    e["detail"]["errors"]
        .as_array()
        .unwrap_or_else(|| panic!("no items: {e}"))
        .iter()
        .map(|x| {
            (
                x["reason"].as_str().unwrap_or("").to_owned(),
                x["field"].as_str().unwrap_or("").to_owned(),
            )
        })
        .collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_envelopes_bounds_are_refused_by_name() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let refused = |t: Value| {
        let mut cfg = config(s, &sha);
        cfg["tolerances"] = t;
        cfg
    };
    let cases = [
        (
            json!({"envelope_alarm_frac": 0.5, "envelope_abort_frac": 1.5}),
            ("out_of_range", "tolerances.envelope_abort_frac"),
        ),
        (
            json!({"envelope_alarm_frac": 0.6, "envelope_abort_frac": 0.4}),
            ("alarm_wider_than_abort", "tolerances.envelope_alarm_frac"),
        ),
        (
            json!({"envelope_points_out": 65}),
            ("out_of_range", "tolerances.envelope_points_out"),
        ),
        (
            json!({"envelope_points_out": 0}),
            ("out_of_range", "tolerances.envelope_points_out"),
        ),
    ];
    for (t, (reason, field)) in cases {
        let e = c
            .refused("mimo_twr.configure", json!({"config": refused(t.clone())}))
            .await;
        assert_eq!(e["reason"], "config_invalid", "{t}: {e}");
        let got = items(&e);
        assert_eq!(got, vec![(reason.to_owned(), field.to_owned())], "{t}: {e}");
    }
    // The bounds themselves are accepted.
    let ok = json!({"envelope_alarm_frac": 1.0, "envelope_abort_frac": 1.0,
                    "envelope_points_out": 64});
    c.ok("mimo_twr.configure", json!({"config": refused(ok)}))
        .await;
}

/// The unseen drive's limits, raised and off, are kept in the run folder as
/// the run had them: the law's guards and the end's configuration. On a
/// hardware station a run with more drives than controls is refused at arm
/// with a stop off, naming the field; with both stops stated it goes on to
/// the station. The simulator arms with the stops off.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_unseen_drive_limits_are_recorded_and_a_wide_hardware_run_needs_both_stops() {
    let s = TwrStructure::Wide3x6;
    let (no, nd) = s.dims();
    let o = options(
        FixedScanner(Ok(test_station(no.max(nd)))),
        0.0,
        Duration::from_secs(60),
        Duration::from_secs(5),
    );
    let data_root = o.data_root.clone();
    let addr = serve(Service::with_options(o)).await;
    let mut c = Client::connect(addr).await;
    let sha = controller(&mut c, s, 17).await;
    // The simulator: the share's stop off, the peak's alarm raised.
    let limits = json!({"unseen_share_alarm_pct": null, "unseen_share_stop_pct": null,
                        "unseen_peak_alarm_pct": 15.0, "unseen_peak_stop_pct": 40.0});
    let mut cfg = config(s, &sha);
    cfg["title"] = json!("a wide run with the share's stop off");
    for (k, v) in limits.as_object().unwrap() {
        cfg["limits"][k] = v.clone();
    }
    let id = configure(&mut c, cfg).await;
    c.ok("mimo_twr.start", json!({})).await;
    let review = wait_state(&mut c, &id, "review").await;
    assert_eq!(review["prediction"]["held"], false, "{review}");
    c.ok("mimo_twr.proceed", json!({})).await;
    let end = wait_state(&mut c, &id, "finished").await;
    print_plays(&plays(&mut c).await);
    let dir = folder(&end);
    complete(&dir).await;
    let guards = read_json(&dir.join("law/law.json"))["guards"].clone();
    let kept = read_json(&dir.join("end.json"))["engine"]["config"]["limits"].clone();
    for (k, v) in limits.as_object().unwrap() {
        assert_eq!(&guards[k], v, "{k}: {guards}");
        assert_eq!(&kept[k], v, "{k}: {kept}");
    }
    let _ = std::fs::remove_dir_all(&dir);
    c.ok("mimo_twr.clear", json!({})).await;
    // A hardware station.
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["TestStation9Mod1", "TestStation9Mod2"]}),
    )
    .await;
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    let rows: Vec<Value> = (0..no)
        .map(|i| {
            let mut r = row(
                i + 1,
                if i < s.n_controls() {
                    "control"
                } else {
                    "monitor"
                },
            );
            r["physical"] = json!({"device": "TestStation9Mod1", "channel": format!("ai{i}")});
            r
        })
        .chain((0..nd).map(|d| {
            let mut r = row(no + d + 1, "drive");
            r["physical"] = json!({"device": "TestStation9Mod2", "channel": format!("ao{d}")});
            r
        }))
        .collect();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
    for (off, fields) in [
        (
            json!({"unseen_share_stop_pct": null}),
            vec!["unseen_share_stop_pct"],
        ),
        (
            json!({"unseen_peak_stop_pct": null}),
            vec!["unseen_peak_stop_pct"],
        ),
        (
            json!({"unseen_share_stop_pct": null, "unseen_peak_stop_pct": null}),
            vec!["unseen_share_stop_pct", "unseen_peak_stop_pct"],
        ),
        // A stop at 100 percent never stops a play: off in effect.
        (
            json!({"unseen_share_stop_pct": 100.0}),
            vec!["unseen_share_stop_pct"],
        ),
        (
            json!({"unseen_peak_stop_pct": 100.0}),
            vec!["unseen_peak_stop_pct"],
        ),
        (
            json!({"unseen_share_stop_pct": 100.0, "unseen_peak_stop_pct": null}),
            vec!["unseen_share_stop_pct", "unseen_peak_stop_pct"],
        ),
    ] {
        let mut cfg = config(s, &sha);
        for (k, v) in off.as_object().unwrap() {
            cfg["limits"][k] = v.clone();
        }
        configure(&mut c, cfg).await;
        let e = c.refused("mimo_twr.arm", json!({})).await;
        assert_eq!(e["reason"], "unseen_guard_off", "{e}");
        assert_eq!(e["detail"]["fields"], json!(fields), "{e}");
        let named: Vec<&str> = e["detail"]["errors"]
            .as_array()
            .unwrap()
            .iter()
            .map(|x| x["field"].as_str().unwrap())
            .collect();
        let want: Vec<String> = fields
            .iter()
            .map(|f| format!("config.limits.{f}"))
            .collect();
        assert_eq!(named, want, "{e}");
        assert_eq!(c.ok("mimo_twr.plays", json!({})).await["plays"], json!([]));
        c.ok("mimo_twr.clear", json!({})).await;
    }
    // Both stops stated, the alarms off and the stops raised: the refusal
    // is the station's own (the test station has no driver).
    let mut cfg = config(s, &sha);
    cfg["limits"]["unseen_share_alarm_pct"] = Value::Null;
    cfg["limits"]["unseen_peak_alarm_pct"] = Value::Null;
    cfg["limits"]["unseen_share_stop_pct"] = json!(60.0);
    cfg["limits"]["unseen_peak_stop_pct"] = json!(80.0);
    configure(&mut c, cfg).await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    c.ok("mimo_twr.clear", json!({})).await;
    // Just under 100 percent is a number the guard can reach.
    let mut cfg = config(s, &sha);
    cfg["limits"]["unseen_share_stop_pct"] = json!(99.9);
    cfg["limits"]["unseen_peak_stop_pct"] = json!(99.9);
    configure(&mut c, cfg).await;
    let e = c.refused("mimo_twr.arm", json!({})).await;
    assert_eq!(e["reason"], "arm_refused", "{e}");
    let _ = std::fs::remove_dir_all(&data_root);
}

/// On a hardware station a square or tall run (as many controls as drives
/// or more, where the guard judges the drive outside the band) is refused at
/// arm with either of the unseen drive's stops off or at 100 percent, as a
/// wide run is, naming the field; with both stated it goes on to the
/// station.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_a_square_or_tall_hardware_run_needs_both_unseen_drive_stops() {
    for s in [TwrStructure::Linear4x4, TwrStructure::Tall6x3] {
        let (no, nd) = s.dims();
        assert!(nd <= s.n_controls(), "{}", s.name());
        let o = options(
            FixedScanner(Ok(test_station(no.max(nd)))),
            0.0,
            Duration::from_secs(60),
            Duration::from_secs(5),
        );
        let data_root = o.data_root.clone();
        let addr = serve(Service::with_options(o)).await;
        let mut c = Client::connect(addr).await;
        let sha = controller(&mut c, s, 17).await;
        c.ok(
            "station.select",
            json!({"kind": "ni", "devices": ["TestStation9Mod1", "TestStation9Mod2"]}),
        )
        .await;
        let rev = c.ok("channels.get", json!({})).await["revision"].clone();
        let rows: Vec<Value> = (0..no)
            .map(|i| {
                let mut r = row(
                    i + 1,
                    if i < s.n_controls() {
                        "control"
                    } else {
                        "monitor"
                    },
                );
                r["physical"] = json!({"device": "TestStation9Mod1", "channel": format!("ai{i}")});
                r
            })
            .chain((0..nd).map(|d| {
                let mut r = row(no + d + 1, "drive");
                r["physical"] = json!({"device": "TestStation9Mod2", "channel": format!("ao{d}")});
                r
            }))
            .collect();
        c.ok("channels.set", json!({"revision": rev, "channels": rows}))
            .await;
        for (off, fields) in [
            (
                json!({"unseen_share_stop_pct": null}),
                vec!["unseen_share_stop_pct"],
            ),
            (
                json!({"unseen_peak_stop_pct": 100.0}),
                vec!["unseen_peak_stop_pct"],
            ),
            (
                json!({"unseen_share_stop_pct": 100.0, "unseen_peak_stop_pct": null}),
                vec!["unseen_share_stop_pct", "unseen_peak_stop_pct"],
            ),
        ] {
            let mut cfg = config(s, &sha);
            for (k, v) in off.as_object().unwrap() {
                cfg["limits"][k] = v.clone();
            }
            configure(&mut c, cfg).await;
            let e = c.refused("mimo_twr.arm", json!({})).await;
            assert_eq!(e["reason"], "unseen_guard_off", "{}: {e}", s.name());
            assert_eq!(e["detail"]["fields"], json!(fields), "{e}");
            let message = e["message"].as_str().unwrap_or("");
            assert!(message.contains("drive outside the band"), "{e}");
            assert_eq!(c.ok("mimo_twr.plays", json!({})).await["plays"], json!([]));
            c.ok("mimo_twr.clear", json!({})).await;
        }
        // Both stops stated: the refusal is the station's own (the test
        // station has no driver).
        configure(&mut c, config(s, &sha)).await;
        let e = c.refused("mimo_twr.arm", json!({})).await;
        assert_eq!(e["reason"], "arm_refused", "{}: {e}", s.name());
        let _ = std::fs::remove_dir_all(&data_root);
    }
}

/// The dry run refuses a member the controller does not read at its path,
/// refuses a negative weight, and locates the
/// engine's own refusals at their keys, not at `config` (found by the agent
/// sweep on the NI loopback).
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_the_dry_run_names_the_member_at_fault() {
    let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
    let mut c = Client::connect(addr).await;
    let s = TwrStructure::Linear4x4;
    let sha = controller(&mut c, s, 11).await;
    let base = config(s, &sha);
    let dry = |cfg: Value| json!({"config": cfg, "dry_run": true});
    for (path, value, at) in [
        ("/ladder/levels_db", json!([-6, 0]), "ladder.levels_db"),
        ("/identification/frames", json!(64), "identification.frames"),
        ("/limits/max_growth_db", json!(6), "limits.max_growth_db"),
        ("/channels/4/peak_V", json!(1), "channels[4].peak_V"),
        ("/reference/path", json!("x"), "reference.path"),
    ] {
        let mut cfg = base.clone();
        let (parent, key) = path.rsplit_once('/').unwrap();
        cfg.pointer_mut(parent).unwrap()[key] = value;
        let e = c.refused("mimo_twr.configure", dry(cfg)).await;
        assert_eq!(e["reason"], "bad_params", "{at}: {e}");
        assert_eq!(e["detail"]["param"], at, "{e}");
    }
    for (path, value, field) in [
        ("/channels/0/weight", json!(-1), "channels"),
        ("/ladder/rungs_db", json!([0, -6]), "ladder.rungs_db"),
        (
            "/ladder/max_plays_per_rung",
            json!(9),
            "ladder.max_plays_per_rung",
        ),
        ("/fs_hz", json!(2.0 * s.rate_hz()), "fs_hz"),
    ] {
        let mut cfg = base.clone();
        let (parent, key) = path.rsplit_once('/').unwrap();
        let o = if parent.is_empty() {
            &mut cfg
        } else {
            cfg.pointer_mut(parent).unwrap()
        };
        match key.parse::<usize>() {
            Ok(i) => o[i] = value,
            Err(_) => o[key] = value,
        }
        let r = c.ok("mimo_twr.configure", dry(cfg)).await;
        let fields: Vec<&str> = r["errors"]
            .as_array()
            .unwrap()
            .iter()
            .filter_map(|i| i["field"].as_str())
            .collect();
        assert!(fields.contains(&field), "{path}: {r}");
    }
}

/// The aborts off at a level leave the run to go on past a band it cannot hold there, and on at
/// the next level they end it. Mutation: judge the aborts at every level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn mimo_twr_aborts_off_at_the_first_level_leave_the_abort_to_the_next() {
    for (off, at) in [(json!([]), -6.0), (json!([-6]), 0.0)] {
        let addr = serve(Service::with_options(opts(Duration::from_secs(60)))).await;
        let mut c = Client::connect(addr).await;
        let s = TwrStructure::Linear4x4;
        let sha = controller(&mut c, s, 11).await;
        let mut cfg = config(s, &sha);
        cfg["tolerances"] = json!({"envelope_alarm_frac": 0.001, "envelope_abort_frac": 0.002});
        cfg["ladder"]["aborts_off_db"] = off;
        let id = configure(&mut c, cfg).await;
        c.ok("mimo_twr.start", json!({})).await;
        wait_state(&mut c, &id, "review").await;
        c.ok("mimo_twr.proceed", json!({})).await;
        let end = wait_state(&mut c, &id, "finished").await;
        assert_eq!(end["end"]["trip"]["kind"], "envelope", "{end}");
        assert_eq!(end["level_db"], at, "{}", end["end"]);
        let _ = std::fs::remove_dir_all(folder(&end));
    }
}
