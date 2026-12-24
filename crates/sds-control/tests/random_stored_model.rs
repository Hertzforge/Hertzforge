//! A stored model in single-shaker Random over the protocol, on one drive of the
//! simulator's modal structure with modes that soften as they respond: stored from a
//! run's identification, then used in a later service in each of the three ways,
//! against a run that identifies from scratch; the same with the structure modified;
//! and every way a model, a check or an agent is refused.

mod support;

use hertzforge_hal_sim::plants::{modal_4x4_moved, NamedPlant, StandardPlant};
use hertzforge_hal_sim::{Discretization, ModalPlant, ModalSoftening, PlantModel};
use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::seat::Level;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;
use support::schema::Schema;
use support::{logged, options, plant_row, record_log, serve, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(600);
const AGENT: &str = "Bench agent";
const FS: f64 = 4096.0;
const NPTS: usize = 2048;
const BAND: (f64, f64) = (160.0, 1500.0);
/// The softening modes' largest drop in frequency; at their reference amplitude they
/// lose half of it.
const SOFTENING: f64 = 0.01;
/// The drive the softening's reference amplitude is taken at, V rms.
const DRIVE_VRMS: f64 = 0.5;

fn modal(p: NamedPlant) -> ModalPlant {
    match p.model {
        PlantModel::Modal(m) => m,
        _ => panic!("a modal structure"),
    }
}

/// The structure with every mode in the band softening, and every output `gain` times
/// as sensitive.
fn softening(p: NamedPlant, gain: f64) -> ModalPlant {
    let mut m = modal(p);
    m.discretization = Discretization::fitted(1600.0);
    let psd = DRIVE_VRMS * DRIVE_VRMS / (BAND.1 - BAND.0);
    let modes: Vec<usize> = (0..m.modes.len())
        .filter(|&k| m.modes[k].f_hz > BAND.0 && m.modes[k].f_hz < BAND.1)
        .collect();
    let w = 2.0 * std::f64::consts::PI;
    let reference_rms = (modes.iter().map(|&k| &m.modes[k]))
        .map(|mode| {
            let shape = mode.input_shape[0] * mode.input_shape[0];
            // White force through one resonance.
            (psd * shape * w * mode.q / (4.0 * (w * mode.f_hz).powi(3) * w)).sqrt()
        })
        .map(|r: f64| r.max(1e-12))
        .collect();
    m.softening = Some(ModalSoftening {
        modes,
        reference_rms,
        fraction: SOFTENING,
        smoothing: 0.2,
        read_samples: 4096,
        log: None,
    });
    for m in &mut m.modes {
        m.output_shape.iter_mut().for_each(|v| *v *= gain);
    }
    m.residual.iter_mut().for_each(|v| *v *= gain);
    m.feedthrough *= gain;
    m
}

/// The structure as a plant file (`docs/plant-file.md`), its outputs at `1X+` to `4X+`
/// and its drives at `5Z+` to `8Z+`. Answers its path and SHA-256.
fn structure_file(dir: &Path, name: &str, p: &ModalPlant) -> (String, String) {
    let modes: Vec<Value> = (p.modes.iter())
        .map(|m| {
            json!({"f_hz": m.f_hz, "q": m.q, "drive_shape": m.input_shape,
                   "output_shape": m.output_shape, "response": "bandpass"})
        })
        .collect();
    let Discretization::Fitted {
        taps,
        delay,
        band_hz,
    } = p.discretization
    else {
        panic!("a fitted structure");
    };
    let s = p.softening.as_ref().unwrap();
    let outputs = (1..=4)
        .map(|k| json!({"dof": format!("{k}X+"), "quantity": "acceleration", "unit": "g"}))
        .collect::<Vec<_>>();
    let drives = (5..=8)
        .map(|k| json!({"dof": format!("{k}Z+"), "unit": "V"}))
        .collect::<Vec<_>>();
    let text = json!({
        "kind": "modal", "name": name, "outputs": outputs, "drives": drives, "modes": modes,
        "feedthrough": p.feedthrough, "residual": p.residual,
        "transport_delay_samples": p.transport_delay_samples,
        "discretization": {"kind": "fitted", "band_hz": band_hz, "taps": taps, "delay": delay},
        "softening": {"modes": s.modes, "reference_rms": s.reference_rms,
                      "fraction": s.fraction, "smoothing": s.smoothing,
                      "read_samples": s.read_samples},
    })
    .to_string();
    std::fs::create_dir_all(dir).unwrap();
    let path = dir.join(format!("{name}.json"));
    std::fs::write(&path, &text).unwrap();
    let digest = Sha256::digest(text.as_bytes());
    let hex = digest.iter().map(|b| format!("{b:02x}")).collect();
    (path.display().to_string(), hex)
}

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

/// Two controls and the one shaker.
fn rows() -> Value {
    let mut rows: Vec<Value> = (1..=2).map(|k| plant_row(k, "control", k, "X+")).collect();
    for r in &mut rows {
        r["channel_type"] = json!("acceleration");
    }
    rows.push(plant_row(3, "drive", 5, "Z+"));
    Value::from(rows)
}

fn identity(serial: &str) -> Value {
    json!({"design": {"name": "Bracket", "part_number": "B-1", "revision": "A"},
           "unit": {"serial": serial}, "fixture": {"name": "Plate"},
           "mounting": {"torque": "12 N m"}})
}

fn without_untouched(mut load: Value) -> Value {
    load.as_object_mut().unwrap().remove("untouched");
    load
}

/// A load without the content hash and the mode: a preview's members.
fn preview_of(load: &Value) -> Value {
    let mut p = load.clone();
    let m = p.as_object_mut().unwrap();
    m.remove("content_hash");
    m.remove("mode");
    p
}

/// A folder of this test's own.
struct Bench {
    dir: PathBuf,
    schema: Schema,
}

impl Bench {
    fn new(name: &str) -> Bench {
        let dir = std::env::temp_dir().join(format!("random-model-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        std::fs::create_dir_all(dir.join("models")).unwrap();
        Bench {
            dir,
            schema: Schema::load(),
        }
    }

    fn model(&self) -> PathBuf {
        self.dir.join("models").join("bracket")
    }

    fn structure(&self, name: &str, p: NamedPlant, gain: f64) -> (String, String) {
        structure_file(&self.dir, name, &softening(p, gain))
    }

    fn original(&self) -> (String, String) {
        self.structure("bracket", StandardPlant::Modal4x4.build(), 1.0)
    }

    async fn service(&self, structure: &(String, String)) -> Client {
        self.service_and_agent(structure).await.0
    }

    /// A service of its own on `structure`, configured, with an agent client connected.
    async fn service_and_agent(&self, structure: &(String, String)) -> (Client, Client) {
        let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        )));
        let mut o = options(scanner, 0.0, LONG, Duration::from_secs(5));
        // An agent reads only under the data root.
        o.data_root = self.dir.clone();
        let svc = Service::with_options(o);
        svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let agents = listener.local_addr().unwrap();
        tokio::spawn(server::serve_as_agent(
            listener,
            svc.clone(),
            AgentClient::for_tests(AGENT, Level::Run),
        ));
        let a = Client::connect(agents).await;
        let mut c = Client::connect(serve(svc).await).await;
        c.ok("session.claim", json!({"name": "Shell"})).await;
        let plant = json!({"path": structure.0, "sha256": structure.1});
        let select = json!({"kind": "sim", "simulator": {"plant": plant}});
        c.ok("station.select", select).await;
        set_rows(&mut c, rows()).await;
        c.ok("random.configure", json!({"config": config()})).await;
        (c, a)
    }

    /// Identify, store at the first level and stop. Answers the model's hash.
    async fn store(&self, structure: &(String, String)) -> String {
        let mut c = self.service(structure).await;
        let params = json!({"path": self.model(), "identity": identity("SN 1")});
        let e = c.refused("random.model.store", params.clone()).await;
        assert_eq!(e["reason"], "wrong_state", "nothing is measured yet: {e}");
        c.ok("random.start", json!({})).await;
        wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
        let r = c.ok("random.model.store", params.clone()).await;
        self.schema.assert_valid(&r, Some("mimoModelStoreResult"));
        let e = c.refused("random.model.store", params).await;
        assert_eq!(e["reason"], "model_exists", "{e}");
        c.ok("random.stop", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        r["model"]["content_hash"].as_str().unwrap().to_owned()
    }

    fn load(&self, hash: &str, mode: &str) -> Value {
        json!({"path": self.model(), "content_hash": hash, "mode": mode,
               "identity": identity("SN 1"),
               "untouched": {"reason": "Nothing was moved since the survey"}})
    }

    fn assert_states(&self, c: &Client) {
        for topic in ["random.state", "random.model"] {
            for e in c.of_topic(topic) {
                self.schema.assert_valid(&e.msg, None);
            }
        }
        assert!(!c.of_topic("random.model").is_empty());
    }

    fn ledger(&self) -> Vec<Value> {
        let path = self.dir.join("models/bracket.ledger.json");
        let Ok(text) = std::fs::read_to_string(path) else {
            return Vec::new();
        };
        let v: Value = serde_json::from_str(&text).unwrap();
        v["entries"].as_array().unwrap().clone()
    }

    fn actions(&self) -> Vec<Value> {
        let of = |e: &Value| e["action"]["kind"].clone();
        self.ledger().iter().map(of).collect()
    }
}

impl Drop for Bench {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

async fn set_rows(c: &mut Client, rows: Value) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

async fn wait(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| {
            e.topic() == "random.state" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

/// Start with a model loaded and hold for its check.
async fn start(c: &mut Client) {
    c.ok("random.start", json!({})).await;
    let held = wait(c, "the hold for the check", |d| d["phase"] == "model_check").await;
    assert_eq!(held["state"], "review", "{held}");
    assert_eq!(held["model"]["waiting"], "check", "{held}");
}

/// Start with a model loaded, and play the check once the run holds for it.
async fn start_and_check(c: &mut Client) -> Value {
    start(c).await;
    c.ok("random.model.check", json!({})).await;
    reading(c).await
}

async fn reading(c: &mut Client) -> Value {
    let i = c
        .wait_for("the reading", LONG, |e| {
            let checks = &e.data()["model"]["checks"];
            e.topic() == "random.model" && checks.as_array().is_some_and(|k| !k.is_empty())
        })
        .await;
    c.events[i].data()["model"].clone()
}

/// The run holds for a person, and nothing but the check burst was ever driven.
async fn assert_holds(c: &mut Client, m: &Value) {
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    let e = c.refused("random.proceed", json!({})).await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    c.pump(Duration::from_millis(300)).await;
    let now = c.ok("random.state", json!({})).await;
    assert_eq!(now["state"], "review", "{now}");
    assert_eq!(now["phase"], "model_check", "{now}");
    assert_eq!(now["model"]["hold"], m["hold"]);
    let levels = ["sysid", "engaged", "full_level", "awaiting_review"];
    assert!(!c
        .of_topic("random.state")
        .iter()
        .any(|e| levels.contains(&e.data()["phase"].as_str().unwrap_or(""))));
}

/// What a run came to: seconds of the station's clock from the start to full level, and
/// how far its last live frame at full level is from the reference, dB: overall, and
/// the rms over the band's lines.
struct Outcome {
    to_full_s: f64,
    overall_db: f64,
    lines_db: f64,
    end: Value,
}

async fn finish(c: &mut Client) -> Outcome {
    let end = wait(c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let log = record_log(&end).await;
    let live = c.of_topic("random.live");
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
    let b = Bench::new("same");
    let structure = b.original();
    let hash = b.store(&structure).await;

    // From scratch.
    let mut c = b.service(&structure).await;
    c.ok("random.start", json!({})).await;
    let scratch = finish(&mut c).await;
    assert!(scratch.end.get("model").is_none());
    drop(c);

    let mut stored = Vec::new();
    for mode in ["step", "start_at_level"] {
        let mut c = b.service(&structure).await;
        let r = c.ok("random.model.load", b.load(&hash, mode)).await;
        b.schema.assert_valid(&r, Some("mimoModelResult"));
        assert_eq!(r["model"]["identity"]["setup"], "same", "{r}");
        assert_eq!(r["model"]["held"], true);
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], "current", "{check}");
        assert!(check["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
        // A run that holds a model measured nothing to store.
        let to = json!({"path": b.dir.join("models/other"), "identity": identity("SN 1")});
        let e = c.refused("random.model.store", to).await;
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

async fn hand_over(p: &mut Client) {
    let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []});
    p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
}

/// An agent asks for a run and a person approves it.
async fn approved(p: &mut Client, a: &mut Client) {
    let ask = json!({"kind": "run", "module": "random"});
    let r = a.ok("seat.request", ask).await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person() {
    let b = Bench::new("unsaid");
    let original = b.original();
    let hash = b.store(&original).await;
    let load = without_untouched(b.load(&hash, "step"));
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);

    let (mut p, mut a) = b.service_and_agent(&moved).await;
    hand_over(&mut p).await;
    a.ok("random.model.load", load.clone()).await;
    approved(&mut p, &mut a).await;
    let m = start_and_check(&mut a).await;
    let check = &m["checks"][0];
    println!("moved: {}", check["reading"]);
    // The verdict stays what a setup that is not the model's own can be given, and the
    // run holds all the same.
    assert_eq!(check["verdict"], "compared_only", "{check}");
    let because = m["hold"]["because"].as_array().expect("a hold");
    assert!(because.contains(&json!("over_upper_gate")), "{m}");
    assert_holds(&mut a, &m).await;
    let go_on = json!({"reason": "Go on"});
    let e = a.refused("random.model.acknowledge", go_on).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    a.ok("random.stop", json!({})).await;
    let end = wait(&mut a, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["model"]["acknowledged"], Value::Null);
    b.assert_states(&a);
    assert_eq!(b.actions(), ["stopped_for_person"]);

    // With nothing to look at the run goes on in step, and nobody has to say so.
    let mut c = b.service(&original).await;
    c.ok("random.model.load", load).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "compared_only", "{m}");
    assert_eq!(m["hold"], Value::Null, "{m}");
    let s = wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    assert_eq!(s["model"]["mode_in_force"], "step");
    c.ok("random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(b.actions(), ["stopped_for_person", "ladder_run"]);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_changed_verdict_is_not_cleared_by_checking_again() {
    let b = Bench::new("changed");
    let hash = b.store(&b.original()).await;
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.ok("random.model.load", b.load(&hash, "start_at_level"))
        .await;
    start(&mut c).await;
    c.ok("random.model.check", json!({})).await;
    // There is no reading to acknowledge while the burst plays.
    let go_on = json!({"reason": "The mass was added on purpose"});
    let e = c.refused("random.model.acknowledge", go_on.clone()).await;
    assert_eq!(e["reason"], "check_playing", "{e}");
    let m = reading(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "changed", "{m}");
    for _ in 0..3 {
        let e = c.refused("random.model.check", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
    }
    assert_holds(&mut c, &m).await;
    let s = c.ok("random.state", json!({})).await;
    assert_eq!(s["model"]["bursts"], json!({"played": 1, "left": 2}));
    let e = c
        .refused("random.model.acknowledge", json!({"reason": " "}))
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    assert_eq!(b.actions(), ["stopped_for_person"]);

    c.ok("random.model.acknowledge", go_on).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    assert_eq!(s["model"]["mode_in_force"], "step", "{s}");
    assert_eq!(s["level_db"], -12.0, "the test's own schedule: {s}");
    let said = &s["model"]["acknowledged"]["reason"];
    assert_eq!(*said, "The mass was added on purpose");
    c.ok("random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
    assert_eq!(b.actions(), ["stopped_for_person", "accepted_by_person"]);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_during_the_check_burst_ends_the_run_and_uses_nothing() {
    let b = Bench::new("stop");
    let structure = b.original();
    let hash = b.store(&structure).await;
    for (verb, outcome) in [
        ("random.stop", "operator_stop"),
        ("random.abort", "operator_abort"),
    ] {
        let mut c = b.service(&structure).await;
        c.ok("random.model.load", b.load(&hash, "step")).await;
        start(&mut c).await;
        c.ok("random.model.check", json!({})).await;
        c.ok(verb, json!({})).await;
        let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], outcome, "{end}");
        assert_eq!(end["model"]["checks"], json!([]), "{end}");
        let e = c
            .refused("random.model.acknowledge", json!({"reason": "Go on"}))
            .await;
        assert_eq!(e["reason"], "wrong_state", "{e}");
        b.assert_states(&c);
    }
    assert!(b.ledger().is_empty());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_is_refused_every_word_that_is_a_persons() {
    let b = Bench::new("agent");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let (mut p, mut a) = b.service_and_agent(&structure).await;
    hand_over(&mut p).await;
    approved(&mut p, &mut a).await;

    let load = b.load(&hash, "start_at_level");
    for (verb, params) in [
        ("random.model.load", load.clone()),
        ("random.model.preview", preview_of(&load)),
    ] {
        let e = a.refused(verb, params).await;
        assert_eq!(e["reason"], "person_only", "{verb}: {e}");
        assert_eq!(e["detail"]["param"], "untouched", "{verb}: {e}");
    }
    let e = a
        .refused("random.model.acknowledge", json!({"reason": "Go on"}))
        .await;
    assert_eq!(e["reason"], "person_only", "{e}");

    // The approval was for the run without the model.
    a.ok(
        "random.model.load",
        without_untouched(b.load(&hash, "step")),
    )
    .await;
    let e = a.refused("random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    let s = p.ok("random.state", json!({})).await;
    assert_eq!(s["state"], "configured", "{s}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_mode_identifies_and_uses_nothing_of_the_model() {
    let b = Bench::new("compare");
    let hash = b.store(&b.original()).await;
    // A structure the model does not describe: nothing is held for it.
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.ok("random.model.load", b.load(&hash, "compare")).await;
    c.ok("random.start", json!({})).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let m = &s["model"];
    assert_eq!(m["held"], false, "{m}");
    assert_eq!(m["checks"][0]["verdict"], "changed", "{m}");
    assert_eq!(m["bursts"]["played"], 0, "{m}");
    assert_eq!(m["waiting"], Value::Null, "{m}");
    assert!(!c
        .of_topic("random.state")
        .iter()
        .any(|e| e.data()["phase"] == "model_check"));
    let e = c.refused("random.model.check", json!({})).await;
    b.schema.assert_valid(&s, Some("randomState"));
    println!("a check in compare: {e}");
    // It measured its own identification, so that can be stored.
    let to = json!({"path": b.dir.join("models/own"), "identity": identity("SN 1")});
    c.ok("random.model.store", to).await;
    c.ok("random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused() {
    let b = Bench::new("refused");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    let none = c.refused("random.model.check", json!({})).await;
    assert_eq!(none["reason"], "no_model", "{none}");
    let other_hash = format!("sha256:{}", "0".repeat(64));
    let other_unit = |mode: &str| {
        let mut l = b.load(&hash, mode);
        l["identity"] = identity("SN 2");
        l
    };
    let mut after = b.load(&hash, "step");
    after["refresh"] = json!(true);
    for (params, reason) in [
        (b.load(&other_hash, "step"), "model_hash_mismatch"),
        (
            without_untouched(b.load(&hash, "start_at_level")),
            "start_at_level_refused",
        ),
        (other_unit("start_at_level"), "start_at_level_refused"),
        (after, "refresh_not_built"),
    ] {
        let e = c.refused("random.model.load", params).await;
        assert_eq!(e["reason"], reason, "{e}");
    }

    // A preview says the same and changes nothing.
    let ask = preview_of(&without_untouched(b.load(&hash, "step")));
    let r = c.ok("random.model.preview", ask.clone()).await;
    b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
    let modes = &r["preview"]["modes"];
    assert_eq!(modes["step"]["allowed"], true, "{r}");
    assert_eq!(
        modes["start_at_level"]["refusal"]["reason"],
        "start_at_level_refused"
    );
    assert!(b.ledger().is_empty());

    // A test that asks for a wider band than was measured.
    let mut wide = config();
    wide["profile"]["breakpoints"][0]["freq_hz"] = json!(100);
    c.ok("random.configure", json!({"config": wide})).await;
    let e = c.refused("random.model.load", b.load(&hash, "step")).await;
    assert_eq!(e["reason"], "model_incomplete_lines", "{e}");

    // A changed byte.
    c.ok("random.configure", json!({"config": config()})).await;
    let bin = b.model().join("model.bin");
    let mut bytes = std::fs::read(&bin).unwrap();
    bytes[100] ^= 1;
    std::fs::write(&bin, bytes).unwrap();
    for (verb, params) in [
        ("random.model.load", b.load(&hash, "step")),
        ("random.model.preview", ask),
    ] {
        let e = c.refused(verb, params).await;
        assert_eq!(e["reason"], "model_damaged", "{verb}: {e}");
    }
    let s = c.ok("random.state", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
}

/// A station of hardware nobody has: four inputs and four outputs.
fn bench_hardware() -> Vec<hertzforge_hal::DiscoveredDevice> {
    use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
    let dev = |id: &str, n_in: usize, n_out: usize, slot: Option<u32>| {
        let mut d = DiscoveredDevice::new(id, "test module");
        d.serial = format!("T-{id}");
        d.parent = slot.map(|_| "Bench".into());
        d.slot = slot;
        let ch = |k: usize, kind: &str| {
            DiscoveredChannel::new(format!("{id}/{kind}{k}"), format!("{kind}{k}"))
        };
        d.inputs = (0..n_in).map(|k| ch(k, "ai")).collect();
        d.outputs = (0..n_out).map(|k| ch(k, "ao")).collect();
        d
    };
    vec![
        dev("Bench", 0, 0, None),
        dev("BenchIn", 4, 0, Some(1)),
        dev("BenchOut", 0, 4, Some(2)),
    ]
}

/// The stored model said to have been measured on hardware.
fn as_measured(b: &Bench) -> (PathBuf, String) {
    let dir = b.dir.join("models").join("measured");
    std::fs::create_dir_all(&dir).unwrap();
    for f in std::fs::read_dir(b.model()).unwrap() {
        let f = f.unwrap();
        std::fs::copy(f.path(), dir.join(f.file_name())).unwrap();
    }
    let header = dir.join("model.json");
    let mut h: Value = serde_json::from_str(&std::fs::read_to_string(&header).unwrap()).unwrap();
    h["provenance"]["source"] = json!("HARDWARE");
    h["identity"]["setup"]["station"] = json!({"kind": "ni", "devices": [
        {"id": "BenchIn", "model": "test module", "serial": "T-BenchIn"},
        {"id": "BenchOut", "model": "test module", "serial": "T-BenchOut"},
    ]});
    h["content_hash"] = json!(hertzforge_article_model::content_hash(&h.to_string()).unwrap());
    std::fs::write(&header, h.to_string()).unwrap();
    (dir, h["content_hash"].as_str().unwrap().to_owned())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hardware_station_takes_no_model_in_place_of_an_identification() {
    let b = Bench::new("hardware");
    let simulated = b.store(&b.original()).await;
    let (measured_dir, measured) = as_measured(&b);

    let o = options(
        FixedScanner(Ok(bench_hardware())),
        0.0,
        LONG,
        Duration::from_secs(5),
    );
    let mut c = Client::connect(serve(Service::with_options(o)).await).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["BenchIn", "BenchOut"]}),
    )
    .await;
    let mut table = rows();
    for (k, r) in table.as_array_mut().unwrap().iter_mut().enumerate() {
        r["physical"] = if k < 2 {
            json!({"device": "BenchIn", "channel": format!("ai{k}")})
        } else {
            json!({"device": "BenchOut", "channel": "ao0"})
        };
    }
    set_rows(&mut c, table).await;
    c.ok("random.configure", json!({"config": config()})).await;
    for (dir, hash, reason) in [
        (b.model(), &simulated, "model_simulated"),
        (measured_dir, &measured, "model_hardware_off"),
    ] {
        let named = |mode: &str| {
            let mut load = b.load(hash, mode);
            load["path"] = json!(dir);
            load
        };
        let r = c
            .ok("random.model.preview", preview_of(&named("step")))
            .await;
        for mode in ["step", "start_at_level"] {
            let e = c.refused("random.model.load", named(mode)).await;
            assert_eq!(e["reason"], reason, "{mode}: {e}");
            assert_eq!(r["preview"]["modes"][mode]["allowed"], false, "{r}");
        }
        // Compared with, it stands in for nothing.
        assert_eq!(r["preview"]["modes"]["compare"]["allowed"], true, "{r}");
    }
    let s = c.ok("random.state", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
}
