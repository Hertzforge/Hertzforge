//! A stored model in MIMO Random over the protocol, on the simulator's 4 by 4 modal
//! structure with modes that soften as they respond: stored from an identification,
//! checked in a later service and held through a run, against a run that identifies
//! from scratch; the same with the structure modified; and every way a model is
//! refused.

mod support;

use hertzforge_hal_sim::plants::{modal_4x4_moved, NamedPlant, StandardPlant, MOVED_MODE};
use hertzforge_hal_sim::{Discretization, ModalPlant, ModalSoftening, PlantModel};
use hertzforge_sdm::{HermitianStack, C64};
use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::seat::Level;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use sds_control::stored_model::fault_injection::{self, At};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;
use support::schema::Schema;
use support::stored_kinds::{mixed::MIXED, random::RANDOM, twr::TWR};
use support::stored_model::{self as one_drive, Kind};
use support::{assert_requested_end, logged, options, plant_row, record_log, serve, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(600);
const AGENT: &str = "Bench agent";
const FS: f64 = 4096.0;
const NPTS: usize = 2048;
const BAND: (f64, f64) = (160.0, 1500.0);
/// Each drive's rms at full level, V.
const DRIVE_VRMS: f64 = 0.5;
/// The softening modes' largest drop in frequency; at full level they lose half of it.
const SOFTENING: f64 = 0.01;

fn modal(p: NamedPlant) -> ModalPlant {
    match p.model {
        PlantModel::Modal(m) => m,
        _ => panic!("a modal structure"),
    }
}

/// The structure with every mode in the band softening, the reference amplitude of
/// each being what the drives bring it to at full level.
fn softening(p: NamedPlant) -> ModalPlant {
    let mut m = modal(p);
    m.discretization = Discretization::fitted(1600.0);
    let psd = DRIVE_VRMS * DRIVE_VRMS / (BAND.1 - BAND.0);
    let modes: Vec<usize> = (0..m.modes.len())
        .filter(|&k| m.modes[k].f_hz > BAND.0 && m.modes[k].f_hz < BAND.1)
        .collect();
    let reference_rms = modes
        .iter()
        .map(|&k| {
            let mode = &m.modes[k];
            let shape: f64 = mode.input_shape.iter().map(|s| s * s).sum();
            let w = 2.0 * std::f64::consts::PI;
            // White force through one resonance.
            (psd * shape * w * mode.q / (4.0 * (w * mode.f_hz).powi(3) * w * mode.f_hz) * mode.f_hz)
                .sqrt()
        })
        .collect();
    m.softening = Some(ModalSoftening {
        modes,
        reference_rms,
        fraction: SOFTENING,
        smoothing: 0.2,
        read_samples: 4096,
        log: None,
    });
    m
}

/// The structure as a plant file (`docs/plant-file.md`), outputs at `1X+` to `4X+` (a
/// fifth at `9X+`) and drives at `5Z+` to `8Z+`. Answers its path and SHA-256.
fn structure_file(dir: &Path, name: &str, p: &ModalPlant) -> (String, String) {
    let modes: Vec<Value> = p
        .modes
        .iter()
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
    let text = json!({
        "kind": "modal", "name": name,
        "outputs": ([1, 2, 3, 4, 9][..p.modes[0].output_shape.len()]).iter()
            .map(|k| json!({"dof": format!("{k}X+"), "quantity": "acceleration",
                                          "unit": "g"})).collect::<Vec<_>>(),
        "drives": (5..=8).map(|k| json!({"dof": format!("{k}Z+"), "unit": "V"}))
            .collect::<Vec<_>>(),
        "modes": modes,
        "feedthrough": p.feedthrough,
        "residual": p.residual,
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

/// What the structure answers to drives of `DRIVE_VRMS` at a coherence of 0.3 between
/// each two, on the lines of `band`.
fn reference(band: (f64, f64)) -> Value {
    let plant = StandardPlant::Modal4x4.build();
    let df = FS / NPTS as f64;
    let h = plant.model.analytic_frf(NPTS / 2 + 1, df, FS);
    let line = |f: f64| (f / df).round() as usize;
    let (lo, hi) = (line(band.0), line(band.1) + 1);
    let whole = line(BAND.1) + 1 - line(BAND.0);
    let psd = DRIVE_VRMS * DRIVE_VRMS / (whole as f64 * df);
    let x = |p: usize, q: usize| psd * if p == q { 1.0 } else { 0.3 };
    let (mut freqs, mut re, mut im) = (Vec::new(), Vec::new(), Vec::new());
    for line in lo..hi {
        freqs.push(line as f64 * df);
        for r in 0..4 {
            for c in r..4 {
                let mut acc = C64::new(0.0, 0.0);
                for p in 0..4 {
                    for q in 0..4 {
                        acc += h.get(line, r, p) * x(p, q) * h.get(line, c, q).conj();
                    }
                }
                re.push(acc.re);
                im.push(if r == c { 0.0 } else { acc.im });
            }
        }
    }
    assert_eq!(re.len(), freqs.len() * HermitianStack::packed_len(4));
    json!({"kind": "inline", "freqs_hz": freqs, "n": 4, "re": re, "im": im})
}

fn setup() -> Value {
    let mut s = json!({
        "title": "Bracket Random",
        "article": "Bracket",
        "channels": {
            "controls": (1..=4).map(|c| json!({"channel": c, "alarm_db": [3, 3], "abort_db": [6, 6]})).collect::<Vec<_>>(),
            "drives": (5..=8).map(|d| json!({"channel": d, "ceiling_vrms": 5, "abort_vrms": null})).collect::<Vec<_>>(),
        },
        "space": {"kind": "physical"},
        "reference": reference(BAND),
        "law": {"id": "pinv_closed", "params": {}},
        "estimation": {"fs_hz": FS, "n_pts": NPTS, "frames_per_loop": 16, "window": "hann",
                        "overlap": 0.5, "memory_loops": 4},
        "identification": {"level_db": -20, "frames": 160, "noise_frames": 16,
                           "coherence_floor": 0.5, "condition_limit": 1000, "review": false},
        // The setup asks for updates, which a held model does not get.
        "control": {"frf": "update", "level_ramp_s": 0, "shutdown_ramp_s": 1, "max_loops_out": 5},
        "schedule": {"mode": "auto", "full_level_s": 12,
                     "levels": [{"db": -12, "dwell_s": 8}, {"db": -9, "dwell_s": 8},
                                {"db": -6, "dwell_s": 8}, {"db": -3, "dwell_s": 8}, {"db": 0}]},
        "backend": {"kind": "sim"},
    });
    if cfg!(debug_assertions) {
        s["control"]["law_budget"] = json!(1.0);
    }
    s
}

fn rows() -> Value {
    let mut rows: Vec<Value> = (1..=4)
        .map(|k| {
            let mut r = plant_row(k, "control", k, "X+");
            r["range_max"] = json!(5000);
            r["channel_type"] = json!("acceleration");
            r
        })
        .collect();
    rows.extend((5..=8).map(|k| plant_row(k, "drive", k, "Z+")));
    Value::from(rows)
}

fn identity(serial: &str) -> Value {
    json!({"design": {"name": "Bracket", "part_number": "B-1", "revision": "A"},
           "unit": {"serial": serial}, "fixture": {"name": "Plate"},
           "mounting": {"torque": "12 N m"}})
}

/// A folder of this test's own.
struct Bench {
    dir: PathBuf,
    schema: Schema,
}

impl Bench {
    fn new(name: &str) -> Bench {
        let dir = std::env::temp_dir().join(format!("stored-model-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        std::fs::create_dir_all(&dir).unwrap();
        Bench {
            dir,
            schema: Schema::load(),
        }
    }

    fn model(&self) -> PathBuf {
        self.dir.join("models").join("bracket")
    }

    /// A service of its own, set up on `structure` with `rows`.
    async fn service(&self, structure: &(String, String), rows: Value) -> Client {
        self.service_and_agent(structure, rows).await.0
    }

    /// The same, with an agent client connected to it.
    async fn service_and_agent(
        &self,
        structure: &(String, String),
        rows: Value,
    ) -> (Client, Client) {
        self.service_with(structure, rows, setup()).await
    }

    async fn service_with(
        &self,
        structure: &(String, String),
        rows: Value,
        setup: Value,
    ) -> (Client, Client) {
        let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        )));
        let mut o = options(scanner, 0.0, LONG, Duration::from_secs(5));
        o.mimo_driver = None;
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
        c.ok(
            "station.select",
            json!({"kind": "sim", "simulator": {"plant": {"path": structure.0,
                                                           "sha256": structure.1}}}),
        )
        .await;
        set_rows(&mut c, rows).await;
        c.ok("mimo_random.setup", json!({"setup": setup})).await;
        (c, a)
    }

    /// Identify, store at the first level and stop. Answers the model's hash.
    async fn store(&self, structure: &(String, String)) -> String {
        self.store_with(structure, rows(), setup()).await
    }

    async fn store_with(&self, structure: &(String, String), rows: Value, setup: Value) -> String {
        std::fs::create_dir_all(self.dir.join("models")).unwrap();
        let (mut c, _) = self.service_with(structure, rows, setup).await;
        c.ok("mimo_random.start", json!({})).await;
        wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
        let params = json!({"path": self.model(), "identity": identity("SN 1")});
        let r = c.ok("mimo_random.model.store", params.clone()).await;
        self.schema.assert_valid(&r, Some("mimoModelStoreResult"));
        let e = c.refused("mimo_random.model.store", params).await;
        assert_eq!(e["reason"], "model_exists", "{e}");
        c.ok("mimo_random.stop", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        r["model"]["content_hash"].as_str().unwrap().to_owned()
    }

    fn load(&self, hash: &str, mode: &str) -> Value {
        json!({"path": self.model(), "content_hash": hash, "mode": mode,
               "identity": identity("SN 1"),
               "untouched": {"reason": "Nothing was moved since the survey"},
               "operator": "Bench operator"})
    }

    fn assert_statuses(&self, c: &Client) {
        for topic in ["mimo_random.status", "mimo_random.model"] {
            for e in c.of_topic(topic) {
                self.schema.assert_valid(&e.msg, None);
            }
        }
    }

    fn ledger(&self) -> Vec<Value> {
        let text = std::fs::read_to_string(self.dir.join("models/bracket.ledger.json")).unwrap();
        let v: Value = serde_json::from_str(&text).unwrap();
        v["entries"].as_array().unwrap().clone()
    }

    /// The service's registers of holds, one for each measurement.
    fn registers(&self) -> Vec<PathBuf> {
        let Ok(all) = std::fs::read_dir(self.dir.join("model_holds")) else {
            return Vec::new();
        };
        let files = all.map(|f| f.unwrap().path());
        let mut files: Vec<PathBuf> = files
            .filter(|p| p.extension().is_some_and(|e| e == "json"))
            .filter(|p| !p.display().to_string().contains(".unusable-"))
            .collect();
        files.sort();
        files
    }

    /// The register can be written, or a file is where its folder would be.
    fn register_writable(&self, yes: bool) {
        let (folder, away) = (self.dir.join("model_holds"), self.dir.join("holds-away"));
        if yes {
            std::fs::remove_file(&folder).unwrap();
            if away.exists() {
                std::fs::rename(&away, &folder).unwrap();
            }
        } else {
            if folder.exists() {
                std::fs::rename(&folder, &away).unwrap();
            }
            std::fs::write(&folder, "in the way").unwrap();
        }
    }

    /// The model's folder and the one it is in can be written, or not.
    #[cfg(unix)]
    fn writable(&self, dirs: &[PathBuf], yes: bool) {
        use std::os::unix::fs::PermissionsExt;
        for d in dirs {
            let mode = if yes { 0o755 } else { 0o555 };
            std::fs::set_permissions(d, std::fs::Permissions::from_mode(mode)).unwrap();
        }
    }

    /// The bench without its model: the next one stored is measured again.
    fn forget_model(&self) {
        std::fs::remove_dir_all(self.model()).unwrap();
        std::fs::remove_file(self.dir.join("models/bracket.ledger.json")).ok();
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
            e.topic() == "mimo_random.status" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

/// What a run came to: seconds of the station's clock from the arm to full level, and
/// the largest control error of its report, dB; and the level of the first loop it judged,
/// with the rms of its error over the controls' lines, dB.
struct Outcome {
    first: (f64, f64),
    to_full_s: f64,
    error_db: f64,
    end: Value,
}

async fn finish(c: &mut Client) -> Outcome {
    let end = wait(c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let log = record_log(&end).await;
    let full = logged(&log, "to", "full_level")["frame"].as_f64().unwrap();
    let to_full_s = full / FS;
    let error_db = c.ok("mimo_random.report", json!({})).await["report"]["controls"]
        .as_array()
        .unwrap()
        .iter()
        .map(|x| x["error_db"].as_f64().unwrap().abs())
        .fold(0.0, f64::max);
    Outcome {
        first: first_loop(&end),
        to_full_s,
        error_db,
        end,
    }
}

/// From the run's record.
fn first_loop(end: &Value) -> (f64, f64) {
    let results = Path::new(end["record"]["folder"].as_str().unwrap()).join("results");
    let read = |f: &str| std::fs::read(results.join(f)).unwrap();
    let about: Value = serde_json::from_slice(&read("control_spectra.json")).unwrap();
    let lines = String::from_utf8(read("control_spectra.jsonl")).unwrap();
    let line: Value = serde_json::from_str(lines.lines().next().unwrap()).unwrap();
    let errors = &about["arrays"][1];
    assert_eq!(errors["name"], "error_db", "{about}");
    let of = |v: &Value| v.as_u64().unwrap() as usize;
    let (from, count) = (
        of(&errors["offset"]),
        of(&errors["shape"][0]) * of(&errors["shape"][1]),
    );
    let bytes = read("control_spectra.bin");
    let squares: Vec<f64> = bytes[from..from + 8 * count]
        .as_chunks::<8>()
        .0
        .iter()
        .map(|b| f64::from_le_bytes(*b).powi(2))
        .filter(|e| e.is_finite())
        .collect();
    let mean = squares.iter().sum::<f64>() / squares.len() as f64;
    (line["level_db"].as_f64().unwrap(), mean.sqrt())
}

/// The run's record says its soft start went to `level`.
async fn assert_starts_at(end: &Value, level: &str) {
    let log = record_log(end).await;
    let words = format!("ramping to {level}");
    assert!(
        log.iter()
            .any(|e| e["text"].as_str().unwrap().contains(&words)),
        "{words}: {log:?}"
    );
}

/// Start with a model loaded, and play the check once the run holds for it.
async fn start_and_check(c: &mut Client) -> Value {
    start(c).await;
    check(c).await
}

async fn start(c: &mut Client) {
    c.ok("mimo_random.start", json!({})).await;
    let held = wait(c, "the hold for the check", |d| d["phase"] == "model_check").await;
    assert_eq!(held["state"], "review");
    assert_eq!(held["model"]["waiting"], "check");
}

/// Start on a loaded identification set, until the run holds for the setup or drives at level.
async fn start_on_a_set(c: &mut Client) -> Value {
    c.ok("mimo_random.start", json!({})).await;
    let there = ["earlier_hold", "awaiting_review", "engaged"];
    wait(c, "the hold or a level", |d| {
        there.contains(&d["phase"].as_str().unwrap())
    })
    .await
}

/// End the run by `verb`, and wait for that.
async fn end_by(c: &mut Client, verb: &str) {
    c.ok(&format!("mimo_random.{verb}"), json!({})).await;
    wait(c, "the end", |d| d["state"] == "finished").await;
}

/// A person goes on past the reading, and the run reaches its first level. Answers what the
/// status then has of it.
async fn acknowledge(c: &mut Client) -> Value {
    let why = json!({"operator": "Bench operator", "reason": "The bracket was looked at"});
    c.ok("mimo_random.model.acknowledge", why).await;
    let s = wait(c, "the first level", |d| d["phase"] == "engaged").await;
    s["model"]["acknowledged"].clone()
}

async fn check(c: &mut Client) -> Value {
    c.ok("mimo_random.model.check", json!({})).await;
    let i = c
        .wait_for("the reading", LONG, |e| {
            e.topic() == "mimo_random.model"
                && e.data()["model"]["checks"]
                    .as_array()
                    .is_some_and(|k| !k.is_empty())
        })
        .await;
    c.events[i].data()["model"].clone()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stored_model_runs_as_well_as_an_identification_and_reaches_full_level_sooner() {
    let b = Bench::new("same");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;

    // From scratch.
    let mut c = b.service(&structure, rows()).await;
    c.ok("mimo_random.start", json!({})).await;
    let scratch = finish(&mut c).await;
    drop(c);

    let mut stored = Vec::new();
    for mode in ["step", "start_at_level"] {
        let mut c = b.service(&structure, rows()).await;
        let mut params = b.load(&hash, mode);
        params["check_after"] = json!(true);
        let r = c.ok("mimo_random.model.load", params).await;
        b.schema.assert_valid(&r, Some("mimoModelResult"));
        assert_eq!(r["model"]["identity"]["setup"], "same", "{r}");
        assert_eq!(r["model"]["held"], true);
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], "current", "{check}");
        assert_eq!(check["kind"], "before_test");
        assert!(check["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
        let run = finish(&mut c).await;
        let last = &run.end["model"];
        assert_eq!(last["mode_in_force"], mode, "{last}");
        assert_eq!(last["checks"].as_array().unwrap().len(), 2, "{last}");
        assert_eq!(last["checks"][1]["kind"], "after_test");
        assert_eq!(last["checks"][1]["verdict"], "current", "{last}");
        let log = record_log(&run.end).await;
        let rungs = log.iter().filter(|e| e["data"]["auto"] == true).count();
        if mode == "start_at_level" {
            // Up to 6 dB below full level by the soft start, and no other rung.
            assert_starts_at(&run.end, "-6.0 dB").await;
            assert_eq!(rungs, 1);
            let starts = last["start_checks"].as_array().unwrap();
            assert_eq!(starts.len(), 2, "{last}");
            assert!(starts.iter().all(|s| s["passed"] == true), "{last}");
        } else {
            assert_starts_at(&run.end, "-12.0 dB").await;
            assert_eq!(rungs, 4);
        }
        // The record of the run says the same.
        let folder = PathBuf::from(run.end["record"]["folder"].as_str().unwrap());
        let read = |f: &str| -> Value {
            serde_json::from_str(&std::fs::read_to_string(folder.join(f)).unwrap()).unwrap()
        };
        assert_eq!(read("setup.json")["model"]["content_hash"], hash.as_str());
        assert_eq!(read("end.json")["model"]["checks"], last["checks"]);
        // The setup asks for updates; a held model hands the law no spectra to record.
        let calls = std::fs::read_to_string(folder.join("results/law_calls.jsonl")).unwrap();
        assert!(calls.lines().count() > 3 && !calls.contains("loop_frames"));
        b.assert_statuses(&c);
        stored.push(run);
    }
    println!("start checks: {}", stored[1].end["model"]["start_checks"]);
    println!(
        "scratch: {:.3} dB, {:.2} s; step: {:.3} dB, {:.2} s; start at level: {:.3} dB, {:.2} s",
        scratch.error_db,
        scratch.to_full_s,
        stored[0].error_db,
        stored[0].to_full_s,
        stored[1].error_db,
        stored[1].to_full_s
    );
    // Two estimates of a level this short differ by a few tenths of a dB.
    println!("first loop, scratch: {:?}", scratch.first);
    for run in &stored {
        println!("first loop, from the model: {:?}", run.first);
        assert!(run.first.1 <= scratch.first.1 + 0.5, "{:?}", run.first);
        assert!(run.error_db <= scratch.error_db + 0.5, "{}", run.error_db);
    }
    assert!(stored[1].to_full_s < scratch.to_full_s);
    let kinds: Vec<Value> = b.ledger().iter().map(|e| e["kind"].clone()).collect();
    assert_eq!(
        kinds,
        ["before_test", "after_test", "before_test", "after_test"]
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_changed_structure_blocks_the_run_until_a_person_acknowledges_it() {
    let b = Bench::new("changed");
    let original = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&original).await;
    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let mut c = b.service(&moved, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "start_at_level"))
        .await;
    let m = start_and_check(&mut c).await;
    println!("changed: {}", m["checks"][0]["reading"]);
    assert_eq!(m["checks"][0]["verdict"], "changed", "{}", m["checks"][0]);
    one_drive::assert_decided(&m["checks"][0]);
    assert_eq!(m["waiting"], "acknowledge");

    // Nothing but a person's acknowledgment goes on, and nothing is driven.
    let e = c.refused("mimo_random.proceed", json!({})).await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    c.pump(Duration::from_millis(300)).await;
    let now = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(now["phase"], "model_check", "{now}");
    assert!(!c
        .of_topic("mimo_random.status")
        .iter()
        .any(|e| matches!(e.data()["phase"].as_str(), Some("engaged" | "full_level"))));
    let e = c
        .refused(
            "mimo_random.model.acknowledge",
            json!({"operator": "Bench operator", "reason": " "}),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");

    c.ok(
        "mimo_random.model.acknowledge",
        json!({"operator": "Bench operator", "reason": "The mass was added on purpose"}),
    )
    .await;
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let s = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(s["model"]["mode_in_force"], "step", "{s}");
    assert_eq!(
        s["model"]["acknowledged"]["reason"],
        "The mass was added on purpose"
    );
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_statuses(&c);
    let entries = b.ledger();
    assert_eq!(entries.len(), 2);
    assert_eq!(entries[0]["action"]["kind"], "stopped_for_person");
    assert_eq!(entries[1]["action"]["kind"], "accepted_by_person");
}

/// The structure with every output `gain` times as sensitive.
fn louder(mut p: ModalPlant, gain: f64) -> ModalPlant {
    let shapes = p.modes.iter_mut().flat_map(|m| m.output_shape.iter_mut());
    for v in shapes.chain(p.residual.iter_mut()) {
        *v *= gain;
    }
    p.feedthrough *= gain;
    p
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_drift_keeps_the_schedule_and_a_fault_of_the_setup_holds_the_run() {
    let b = Bench::new("sorted");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;

    // A resonance three quarters of a percent lower lies between the gates.
    let mut drifted = plain();
    drifted.modes[MOVED_MODE].f_hz *= 0.9925;
    let drifted = structure_file(&b.dir, "drifted", &drifted);
    let mut c = b.service(&drifted, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "start_at_level"))
        .await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "drifted", "{}", m["checks"][0]);
    one_drive::assert_decided(&m["checks"][0]);
    assert_eq!(m["mode_in_force"], "step", "{m}");
    assert!(m["mode_reason"].is_string());
    wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    c.ok("mimo_random.abort", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_starts_at(&end, "-12.0 dB").await;
    b.assert_statuses(&c);

    // One gain on every gauge is the setup's: the run holds for another check, and no
    // acknowledgment goes past it.
    let structure = structure_file(&b.dir, "gain", &louder(plain(), 1.3));
    let mut c = b.service(&structure, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    assert_eq!(check["verdict"], "not_judged_setup", "{check}");
    assert_eq!(m["waiting"], "check");
    assert!(check["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
    let e = c
        .refused(
            "mimo_random.model.acknowledge",
            json!({"operator": "Bench operator", "reason": "Go on"}),
        )
        .await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    // No hold is open, so the count alone ends the checks.
    for played in 2..=3 {
        c.ok("mimo_random.model.check", json!({})).await;
        wait(&mut c, "the next reading", |d| {
            d["phase"] == "model_check" && d["model"]["bursts"]["played"] == played
        })
        .await;
    }
    let e = c.refused("mimo_random.model.check", json!({})).await;
    assert_eq!(e["reason"], "no_check_left", "{e}");
    c.ok("mimo_random.stop", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{end}");
    b.assert_statuses(&c);
}

/// A burst ended early because one gauge read far over the model gives no reading, and is
/// still a hold: only a person goes past it, in this run and in the next one on the setup.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_ended_far_over_the_prediction_holds_for_a_person_and_stays_open() {
    let b = Bench::new("over");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let same = structure_file(&b.dir, "bracket", &plain());
    let hash = b.store(&same).await;
    let loud = structure_file(&b.dir, "loud", &with_gauge_gain(plain(), 1, 4.0));

    let (mut c, mut a) = b.service_and_agent(&loud, rows()).await;
    let load = b.load(&hash, "step");
    agent_loads(&mut c, &mut a, &unsaid(&b, &b.model(), &hash)).await;
    let m = start_and_check(&mut a).await;
    let shown = &m["checks"][0];
    assert_eq!(shown["verdict"], "not_judged_setup", "{shown}");
    assert!(shown["exposure"]["seconds"].as_f64().unwrap() < 40.0);
    assert_eq!(because(&m), ["over_prediction"], "{m}");
    assert_eq!(shown["sorting"][0]["pattern"], "over_prediction", "{shown}");
    assert_eq!(shown["sorting"][0]["gauges"][0]["channel"], 2, "{shown}");
    let words = m["hold"]["message"].as_str().unwrap();
    assert!(words.contains("Look at that gauge first"), "{words}");
    assert_holds(&mut a, &m).await;
    for (verb, params, reason) in [
        ("model.check", json!({}), "acknowledgment_awaited"),
        (
            "model.acknowledge",
            json!({"operator": "Bench operator", "reason": "Go on"}),
            "person_only",
        ),
    ] {
        let e = a.refused(&format!("mimo_random.{verb}"), params).await;
        assert_eq!(e["reason"], reason, "{verb}: {e}");
    }
    end_by(&mut a, "stop").await;
    b.assert_statuses(&a);

    // The next run, on the structure as it was, still holds.
    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    let r = c.ok("mimo_random.model.load", load.clone()).await;
    let open = &r["model"]["history"]["open_hold"];
    assert_eq!(open["verdict"], "not_judged_setup", "{r}");
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    end_by(&mut c, "stop").await;

    // A person's word on the ended burst lets the check be played again, and closes the hold.
    let (mut c, _) = b.service_and_agent(&loud, rows()).await;
    c.ok("mimo_random.model.load", load.clone()).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(because(&m), ["over_prediction", "earlier_hold"], "{m}");
    let why = json!({"operator": "Bench operator", "reason": "The amplifier was set back"});
    let s = c.ok("mimo_random.model.acknowledge", why).await;
    let m = &s["model"];
    assert_eq!((&m["waiting"], &m["hold"]), (&json!("check"), &Value::Null));
    let kept = m["acknowledged"]["recorded_in"].as_array().unwrap();
    assert!(!kept.is_empty(), "{m}");
    end_by(&mut c, "stop").await;
    b.assert_statuses(&c);
    let entries = b.ledger();
    let accepted = |e: &&Value| e["action"]["kind"] == "accepted_by_person";
    assert_eq!(entries.iter().filter(accepted).count(), 0, "{entries:?}");

    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    c.ok("mimo_random.model.load", load).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["hold"], Value::Null, "{m}");
    end_by(&mut c, "abort").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_of_another_setup_is_compared_only_and_never_starts_at_level() {
    let b = Bench::new("remounted");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let mut other = rows();
    other[0]["sensitivity_mv_per_eu"] = json!(98.5);
    let mut c = b.service(&structure, other).await;
    // A sensitivity that differs is reported, and the model does not start at level.
    let e = c
        .refused("mimo_random.model.load", b.load(&hash, "start_at_level"))
        .await;
    assert_eq!(e["reason"], "start_at_level_refused", "{e}");
    let differs = e["detail"]["identity"]["differences"].as_array().unwrap();
    assert!(
        differs
            .iter()
            .any(|d| d["channel"] == 1 && d["name"].as_str().unwrap().contains("sensitivity")),
        "{e}"
    );
    b.schema
        .assert_valid(&json!({"type": "response", "id": 1, "error": e}), None);
    // Another unit, and a setup nobody vouches for, are refused it too.
    set_rows(&mut c, rows()).await;
    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let mut unit = b.load(&hash, "start_at_level");
    unit["identity"] = identity("SN 2");
    let e = c.refused("mimo_random.model.load", unit.clone()).await;
    assert_eq!(e["reason"], "start_at_level_refused", "{e}");
    let mut touched = b.load(&hash, "start_at_level");
    touched.as_object_mut().unwrap().remove("untouched");
    let e = c.refused("mimo_random.model.load", touched).await;
    assert_eq!(e["reason"], "start_at_level_refused", "{e}");

    // In step it is compared, not judged, and the setup's own schedule is kept.
    unit["mode"] = json!("step");
    let r = c.ok("mimo_random.model.load", unit).await;
    assert_eq!(r["model"]["identity"]["setup"], "other_unit", "{r}");
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "compared_only", "{m}");
    wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    c.ok("mimo_random.abort", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_starts_at(&end, "-12.0 dB").await;
    b.assert_statuses(&c);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn compare_mode_identifies_and_uses_nothing_of_the_model() {
    let b = Bench::new("compare");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure, rows()).await;
    let r = c
        .ok("mimo_random.model.load", b.load(&hash, "compare"))
        .await;
    assert_eq!(r["model"]["held"], false);
    c.ok("mimo_random.start", json!({})).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    assert!(c
        .of_topic("mimo_random.status")
        .iter()
        .any(|e| e.data()["phase"] == "sysid"));
    let check = &s["model"]["checks"][0];
    assert_eq!(check["verdict"], "current", "{check}");
    assert_eq!(check["action"]["kind"], "recorded");
    assert_eq!(check["exposure"]["seconds"], 0.0);
    let e = c.refused("mimo_random.model.check", json!({})).await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_statuses(&c);
}

/// A row that states the other polarity turns no sample, so the comparison turns it: a
/// change at one gauge, which the run's own identification was measured through.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_comparison_sees_a_reversed_polarity_and_holds_for_a_person() {
    let b = Bench::new("polarity");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let with_reversed = |which: &[usize]| {
        let mut table = rows();
        for k in which {
            table[*k]["polarity"] = json!("negative");
        }
        table
    };
    // One gauge, two gauges, and a drive.
    for (which, single) in [(&[1usize][..], true), (&[1, 2], false), (&[5], false)] {
        let (mut c, mut a) = b.service_and_agent(&structure, with_reversed(which)).await;
        let mut load = unsaid(&b, &b.model(), &hash);
        load["mode"] = json!("compare");
        agent_loads(&mut c, &mut a, &load).await;
        a.ok("mimo_random.start", json!({})).await;
        let s = wait(&mut a, "the comparison", |d| {
            let checks = d["model"]["checks"].as_array();
            checks.is_some_and(|k| !k.is_empty()) && d["state"] != "running"
                || d["phase"] == "engaged"
        })
        .await;
        let m = &s["model"];
        assert_holds(&mut a, m).await;
        assert_eq!(because(m).contains(&"one_gauge"), single, "{m}");
        assert!(because(m).contains(&"polarity"), "{m}");
        let words = m["hold"]["message"].as_str().unwrap();
        for k in which {
            let named = format!("channel {} (", k + 1);
            assert!(words.contains(&named), "{named}: {words}");
        }
        assert!(words.contains("is negative here and positive in the model"));
        let check = &m["checks"][0];
        for g in check["gauges"].as_array().unwrap() {
            let turned = which.iter().any(|k| g["channel"] == json!(k + 1));
            assert!(!single || g["changed"] == turned, "{check}");
        }
        let e = a.refused("mimo_random.proceed", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
        let word = json!({"operator": "Bench operator", "reason": "The row was put right"});
        let e = a
            .refused("mimo_random.model.acknowledge", word.clone())
            .await;
        assert_eq!(e["reason"], "person_only", "{e}");
        c.ok("seat.take_back", json!({})).await;
        c.ok("mimo_random.model.acknowledge", word).await;
        let s = wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
        assert_eq!(s["model"]["hold"], Value::Null, "{s}");
        assert_eq!(s["model"]["held"], false, "{s}");
        end_by(&mut c, "abort").await;
        b.assert_statuses(&c);
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_damaged_or_unintended_model_is_refused_and_nothing_is_held() {
    let b = Bench::new("refused");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure, rows()).await;
    let e = c
        .refused(
            "mimo_random.model.store",
            json!({"path": b.dir.join("early"), "identity": identity("SN 1")}),
        )
        .await;
    assert_eq!(e["reason"], "wrong_state", "{e}");

    let wrong = format!("sha256:{}", "0".repeat(64));
    let e = c
        .refused("mimo_random.model.load", b.load(&wrong, "step"))
        .await;
    assert_eq!(e["reason"], "model_hash_mismatch", "{e}");
    let mut refresh = b.load(&hash, "step");
    refresh["refresh"] = json!({"level_db": -10});
    let e = c.refused("mimo_random.model.load", refresh).await;
    assert_eq!(e["reason"], "refresh_not_built", "{e}");

    // One byte of the matrices changed.
    let bin = std::fs::read_dir(b.model())
        .unwrap()
        .map(|f| f.unwrap().path())
        .find(|p| p.extension().is_some_and(|x| x == "bin"))
        .expect("the model's matrices");
    let mut bytes = std::fs::read(&bin).unwrap();
    let at = bytes.len() / 2;
    bytes[at] ^= 1;
    std::fs::write(&bin, bytes).unwrap();
    let e = c
        .refused("mimo_random.model.load", b.load(&hash, "step"))
        .await;
    assert_eq!(e["reason"], "model_damaged", "{e}");
    let s = c.ok("mimo_random.status", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
    let e = c.refused("mimo_random.model.check", json!({})).await;
    assert_eq!(e["code"], "refused", "{e}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_loaded_model_voids_the_approvals_and_a_persons_words_are_not_an_agents() {
    let b = Bench::new("agent");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let (mut p, mut a) = b.service_and_agent(&structure, rows()).await;
    let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []});
    p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
    let ask = json!({"kind": "run", "module": "mimo_random"});
    let r = a.ok("seat.request", ask).await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;

    // Saying nobody touched the setup is a person's; so is going on with a change.
    let e = a
        .refused("mimo_random.model.load", b.load(&hash, "start_at_level"))
        .await;
    assert_eq!(e["reason"], "person_only", "{e}");
    assert_eq!(e["detail"]["param"], "untouched");
    let e = a
        .refused(
            "mimo_random.model.acknowledge",
            json!({"operator": "Bench operator", "reason": "Go on"}),
        )
        .await;
    assert_eq!(e["reason"], "person_only", "{e}");

    // The approval was for the run without the model.
    let mut load = b.load(&hash, "step");
    load.as_object_mut().unwrap().remove("untouched");
    a.ok("mimo_random.model.load", load).await;
    let e = a.refused("mimo_random.start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    let s = p.ok("mimo_random.status", json!({})).await;
    assert_eq!(s["state"], "configured", "{s}");
}

/// Every file under `dir` with its bytes.
fn files(dir: &Path) -> Vec<(PathBuf, Vec<u8>)> {
    let mut out = Vec::new();
    for f in std::fs::read_dir(dir).unwrap() {
        let p = f.unwrap().path();
        if p.is_dir() {
            out.extend(files(&p));
        } else {
            let bytes = std::fs::read(&p).unwrap();
            out.push((p, bytes));
        }
    }
    out.sort();
    out
}

/// Without the content hash and the mode, a load's members are a preview's.
fn preview_of(load: &Value) -> Value {
    let mut p = load.clone();
    let m = p.as_object_mut().unwrap();
    m.remove("content_hash");
    m.remove("mode");
    m.remove("operator");
    p
}

const MODES: [&str; 3] = ["compare", "step", "start_at_level"];

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_preview_changes_nothing_and_never_makes_start_at_level_available() {
    let b = Bench::new("preview");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let (mut c, mut a) = b.service_and_agent(&structure, rows()).await;
    let models = b.dir.join("models");
    let (kept, status) = (files(&models), c.ok("mimo_random.status", json!({})).await);

    // Nobody vouches for the setup.
    let mut untold = b.load(&hash, "step");
    untold.as_object_mut().unwrap().remove("untouched");
    let r = c.ok("mimo_random.model.preview", preview_of(&untold)).await;
    b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
    let p = &r["preview"];
    assert_eq!(p["content_hash"], hash.as_str());
    assert_eq!(p["unit"]["serial"], "SN 1");
    assert_eq!(p["setup"]["controls"], 4);
    assert_eq!(p["setup"]["declared"]["fixture"]["name"], "Plate");
    assert_eq!(p["made"]["by"], "stored_from_test");
    assert_eq!(p["made"]["source"], "SIM");
    assert_eq!(p["levels"].as_array().unwrap().len(), 1);
    assert_eq!(p["level"]["chosen"], "highest");
    assert_eq!(p["ledger"]["checks"], 0);
    assert_eq!(p["ledger"]["last_own"], Value::Null);
    assert_eq!(p["comparison"]["identity"]["setup"], "remounted");
    assert_eq!(p["modes"]["compare"]["allowed"], true);
    assert_eq!(p["modes"]["step"]["allowed"], true);
    let refusal = &p["modes"]["start_at_level"]["refusal"];
    assert_eq!(refusal["reason"], "start_at_level_refused", "{p}");
    // The load says the same, in the same words.
    let mut load = untold.clone();
    load["mode"] = json!("start_at_level");
    let e = c.refused("mimo_random.model.load", load.clone()).await;
    assert_eq!(e["message"], refusal["message"]);

    // Told it is untouched, the preview allows it and gives nothing: the same load as
    // before is refused as before.
    let said = preview_of(&b.load(&hash, "step"));
    let r = c.ok("mimo_random.model.preview", said.clone()).await;
    assert_eq!(r["preview"]["modes"]["start_at_level"]["allowed"], true);
    let e = c.refused("mimo_random.model.load", load).await;
    assert_eq!(e["reason"], "start_at_level_refused", "{e}");
    let e = c.refused("mimo_random.model.check", json!({})).await;
    assert_eq!(e["code"], "refused", "{e}");

    // An agent may look; that nothing was touched is a person's to say.
    let hand_off = json!({"to": AGENT, "level": 1, "scope": "until_taken_back", "stop_on": []});
    c.ok_when_ready("seat.hand_off", hand_off, LONG).await;
    a.ok("mimo_random.model.preview", preview_of(&untold)).await;
    let e = a.refused("mimo_random.model.preview", said.clone()).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    c.ok("seat.take_back", json!({})).await;

    assert_eq!(c.ok("mimo_random.status", json!({})).await, status);
    assert!(
        c.of_topic("mimo_random.model").is_empty(),
        "nothing is sent"
    );
    assert!(
        files(&models) == kept,
        "nothing is written, a ledger included"
    );

    // Every mode of another unit reads as its load answers.
    let mut unit = b.load(&hash, "step");
    unit["identity"] = identity("SN 2");
    let r = c.ok("mimo_random.model.preview", preview_of(&unit)).await;
    assert_eq!(
        r["preview"]["comparison"]["identity"]["setup"],
        "other_unit"
    );
    for mode in MODES {
        unit["mode"] = json!(mode);
        let now = &r["preview"]["modes"][mode];
        if now["allowed"] == true {
            let l = c.ok("mimo_random.model.load", unit.clone()).await;
            for part in ["lines", "outside", "identity"] {
                assert_eq!(l["model"][part], r["preview"]["comparison"][part], "{part}");
            }
            assert_eq!(l["model"]["level"], r["preview"]["level"]);
        } else {
            let e = c.refused("mimo_random.model.load", unit.clone()).await;
            assert_eq!(e["message"], now["refusal"]["message"], "{mode}");
        }
    }

    // A check leaves its verdict in the ledger, and a preview reads it in any state.
    c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    let r = c.ok("mimo_random.model.preview", said).await;
    b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
    let ledger = &r["preview"]["ledger"];
    assert_eq!(ledger["checks"], 1, "{ledger}");
    assert_eq!(ledger["last_own"]["verdict"], m["checks"][0]["verdict"]);
    for mode in MODES {
        let refusal = &r["preview"]["modes"][mode]["refusal"];
        assert_eq!(refusal["reason"], "wrong_state", "{mode}: {r}");
    }
    assert_eq!(b.ledger().len(), 1);
    c.ok("mimo_random.abort", json!({})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_folder_changed_after_its_preview_is_refused() {
    let b = Bench::new("swapped");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    // Two models of one identification, each of its own unit.
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure, rows()).await;
    c.ok("mimo_random.start", json!({})).await;
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let other = b.dir.join("models").join("other");
    let second = json!({"path": other, "identity": identity("SN 2")});
    c.ok("mimo_random.model.store", second).await;
    c.ok("mimo_random.stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;

    // A service with no setup still says what the model is.
    let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    let bare = Service::with_options(options(scanner, 0.0, LONG, Duration::from_secs(5)));
    let mut n = Client::connect(serve(bare).await).await;
    let r = n
        .ok("mimo_random.model.preview", json!({"path": b.model()}))
        .await;
    b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
    assert_eq!(r["preview"]["content_hash"], hash.as_str());
    assert_eq!(r["preview"]["comparison"], Value::Null);
    for mode in MODES {
        let refusal = &r["preview"]["modes"][mode]["refusal"];
        assert_eq!(refusal["reason"], "not_configured", "{mode}");
    }

    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let load = b.load(&hash, "step");
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    assert_eq!(r["preview"]["modes"]["step"]["allowed"], true);
    // Another whole model is put in the folder: the one previewed is not there.
    std::fs::rename(b.model(), b.dir.join("aside")).unwrap();
    std::fs::rename(&other, b.model()).unwrap();
    let e = c.refused("mimo_random.model.load", load.clone()).await;
    assert_eq!(e["reason"], "model_hash_mismatch", "{e}");
    let s = c.ok("mimo_random.status", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_tampered_model_previews_as_refused() {
    let b = Bench::new("tampered");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure, rows()).await;
    let bin = b.model().join("model.bin");
    let mut bytes = std::fs::read(&bin).unwrap();
    let at = bytes.len() / 2;
    bytes[at] ^= 1;
    std::fs::write(&bin, bytes).unwrap();
    let load = b.load(&hash, "step");
    let seen = c
        .refused("mimo_random.model.preview", preview_of(&load))
        .await;
    assert_eq!(seen["reason"], "model_damaged", "{seen}");
    let e = c.refused("mimo_random.model.load", load).await;
    assert_eq!(e["message"], seen["message"]);
}

/// The structure with output `at` answering `gain` times as much.
fn with_gauge_gain(mut p: ModalPlant, at: usize, gain: f64) -> ModalPlant {
    let drives = p.modes[0].input_shape.len();
    p.modes.iter_mut().for_each(|m| m.output_shape[at] *= gain);
    for v in &mut p.residual[at * drives..(at + 1) * drives] {
        *v *= gain;
    }
    p
}

fn copy_folder(from: &Path, to: &Path) {
    std::fs::create_dir(to).unwrap();
    for f in std::fs::read_dir(from).unwrap() {
        let f = f.unwrap();
        std::fs::copy(f.path(), to.join(f.file_name())).unwrap();
    }
}

/// The run holds for a person, and nothing but the check burst was ever driven.
async fn assert_holds(c: &mut Client, m: &Value) {
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    c.pump(Duration::from_millis(300)).await;
    let now = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(now["state"], "review", "{now}");
    assert_eq!(now["phase"], "model_check", "{now}");
    assert_eq!(now["model"]["hold"], m["hold"]);
    let levels = ["engaged", "full_level", "awaiting_review"];
    assert!(!c
        .of_topic("mimo_random.status")
        .iter()
        .any(|e| levels.contains(&e.data()["phase"].as_str().unwrap_or(""))));
}

/// Because of what the last check left the run holding.
fn because(m: &Value) -> Vec<&str> {
    let names = m["hold"]["because"].as_array().expect("a hold");
    names.iter().map(|b| b.as_str().unwrap()).collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_change_holds_the_run_for_a_person_whatever_the_setup_is_said_to_be() {
    let b = Bench::new("unsaid");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let original = structure_file(&b.dir, "bracket", &plain());
    let hash = b.store(&original).await;
    let mut load = b.load(&hash, "step");
    // Nobody says the setup was left alone.
    load.as_object_mut().unwrap().remove("untouched");

    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let reversed = structure_file(&b.dir, "reversed", &with_gauge_gain(plain(), 1, -1.0));
    let louder = structure_file(&b.dir, "louder", &louder(plain(), 1.3));
    for (name, structure, reason) in [
        ("moved", &moved, "over_upper_gate"),
        ("reversed", &reversed, "one_gauge"),
        ("louder", &louder, "common_gain"),
    ] {
        let (mut p, mut a) = b.service_and_agent(structure, rows()).await;
        let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back",
                              "stop_on": []});
        p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
        a.ok("mimo_random.model.load", load.clone()).await;
        let ask = json!({"kind": "run", "module": "mimo_random"});
        let r = a.ok("seat.request", ask).await;
        p.ok("seat.setup_ready", json!({})).await;
        p.ok("seat.approve", json!({"id": r["id"]})).await;

        let m = start_and_check(&mut a).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], "compared_only", "{name}: {check}");
        assert!(because(&m).contains(&reason), "{name}: {m}");
        assert!(because(&m).contains(&"over_upper_gate"), "{name}: {m}");
        assert_eq!(check["alarms"][reason], true, "{name}: {check}");
        assert_eq!(check["message"], m["hold"]["message"]);
        if name == "reversed" {
            assert!(check["message"].as_str().unwrap().contains("channel 2"));
            assert_eq!(check["reading"]["worst_gauge"]["channel"], 2, "{check}");
            let changed: Vec<&Value> = (check["gauges"].as_array().unwrap().iter())
                .filter(|g| g["changed"] == true)
                .map(|g| &g["channel"])
                .collect();
            assert_eq!(changed, [2]);
        }
        assert_holds(&mut a, &m).await;
        let go_on = json!({"operator": "Bench operator", "reason": "Go on"});
        let e = a.refused("mimo_random.model.acknowledge", go_on).await;
        assert_eq!(e["reason"], "person_only", "{e}");
        a.ok("mimo_random.stop", json!({})).await;
        wait(&mut a, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&a);
        // The ledger's entry says what was read and why the run held.
        let last = b.ledger().pop().unwrap();
        assert_eq!(last["verdict"], "compared_only", "{last}");
        assert_eq!(last["action"]["kind"], "stopped_for_person", "{last}");
        assert!(last["action"]["note"].is_string(), "{last}");
    }

    // A person's word answers all of them.
    let mut c = b.service(&original, rows()).await;
    c.ok("mimo_random.model.load", load).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    acknowledge(&mut c).await;
    end_by(&mut c, "abort").await;

    // With nothing to look at the run goes on in step, and nobody has to say so.
    b.forget_model();
    let hash = b.store(&original).await;
    let mut load = b.load(&hash, "step");
    load.as_object_mut().unwrap().remove("untouched");
    let mut c = b.service(&original, rows()).await;
    c.ok("mimo_random.model.load", load).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "compared_only", "{m}");
    assert_eq!(m["checks"][0]["action"]["kind"], "ladder_run");
    assert_eq!(m["hold"], Value::Null);
    let s = wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    assert_eq!(s["model"]["mode_in_force"], "step");
    assert_eq!(s["model"]["acknowledged"], Value::Null);
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_statuses(&c);
    let person = |e: &Value| e["action"]["kind"] == "accepted_by_person";
    assert!(!b.ledger().iter().any(person));
}

/// The structure with one resonance more, at `f_hz`, `size` as strong as the moved one.
fn with_a_new_resonance(f_hz: f64, size: f64) -> ModalPlant {
    let mut p = softening(StandardPlant::Modal4x4.build());
    let mut m = p.modes[MOVED_MODE].clone();
    (m.f_hz, m.q) = (f_hz, 300.0);
    m.output_shape.iter_mut().for_each(|v| *v *= size);
    p.modes.push(m);
    p
}

/// An agent holds the seat, loads with `load`, and a person approves its run.
async fn agent_loads(p: &mut Client, a: &mut Client, load: &Value) {
    let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []});
    p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
    a.ok("mimo_random.model.load", load.clone()).await;
    let ask = json!({"kind": "run", "module": "mimo_random"});
    let r = a.ok("seat.request", ask).await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_new_resonance_under_the_gate_holds_the_run_on_any_setup() {
    let b = Bench::new("new-resonance");
    let plain = softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain)).await;
    let mut unsaid = b.load(&hash, "step");
    unsaid.as_object_mut().unwrap().remove("untouched");
    for (f_hz, size) in [(1300.0, 0.03), (700.0, 0.03)] {
        let name = format!("new-{f_hz}");
        let structure = structure_file(&b.dir, &name, &with_a_new_resonance(f_hz, size));
        let (mut p, mut a) = b.service_and_agent(&structure, rows()).await;
        agent_loads(&mut p, &mut a, &unsaid).await;
        let m = start_and_check(&mut a).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], "compared_only", "{check}");
        assert_holds(&mut a, &m).await;
        assert_eq!(check["alarms"]["over_upper_gate"], false, "{check}");
        assert_eq!(check["alarms"]["resonance"], true, "{check}");
        assert_eq!(check["would_read"], "changed", "{check}");
        assert!(because(&m).contains(&"resonance"), "{m}");
        a.ok("mimo_random.stop", json!({})).await;
        wait(&mut a, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&a);
        let last = b.ledger().pop().unwrap();
        assert_eq!(last["action"]["kind"], "stopped_for_person", "{last}");
        let note = last["action"]["note"].as_str().unwrap();
        assert!(note.contains("would have read Changed"), "{note}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_second_check_takes_the_place_of_a_persons_word() {
    let b = Bench::new("again");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
    // So near the upper gate that some of its bursts read under it.
    let mut near = plain();
    near.modes[MOVED_MODE].f_hz *= 0.98885;
    let near = structure_file(&b.dir, "near", &near);
    let mut c = b.service(&near, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "start_at_level"))
        .await;
    c.ok("mimo_random.start", json!({})).await;
    wait(&mut c, "the hold for the check", |d| {
        d["phase"] == "model_check"
    })
    .await;
    c.ok("mimo_random.model.check", json!({})).await;
    // There is no reading to acknowledge while the burst plays.
    let go_on = json!({"operator": "Bench operator", "reason": "Go on"});
    let e = c
        .refused("mimo_random.model.acknowledge", go_on.clone())
        .await;
    assert_eq!(e["reason"], "check_playing", "{e}");
    let s = wait(&mut c, "the reading", |d| {
        d["model"]["checks"]
            .as_array()
            .is_some_and(|x| !x.is_empty())
    })
    .await;
    let m = &s["model"];
    println!("near the gate: {}", m["checks"][0]["reading"]);
    assert_eq!(m["checks"][0]["verdict"], "changed", "{m}");
    assert_eq!(m["bursts"], json!({"played": 1, "left": 2}));
    for _ in 0..3 {
        let e = c.refused("mimo_random.model.check", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
    }
    assert_holds(&mut c, m).await;
    let s = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(s["model"]["checks"].as_array().unwrap().len(), 1);
    assert_eq!(s["model"]["bursts"]["played"], 1);
    c.ok("mimo_random.stop", json!({})).await;
    let e = c.refused("mimo_random.model.acknowledge", go_on).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    b.assert_statuses(&c);
    // The run never used the model, and nothing says anybody accepted it.
    let entries = b.ledger();
    assert_eq!(entries.len(), 1);
    assert_eq!(entries[0]["action"]["kind"], "stopped_for_person");

    // Loaded again, the model says what its last check read.
    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let r = c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    b.schema.assert_valid(&r, Some("mimoModelResult"));
    let history = &r["model"]["history"];
    assert_eq!(history["checks"], 1, "{history}");
    assert_eq!(history["last_own"]["verdict"], "changed", "{history}");
    assert_eq!(history["last_own"]["seq"], entries[0]["seq"]);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_plays_three_check_bursts_and_no_fourth() {
    let b = Bench::new("three");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
    // Far over the model, so each burst ends at its first step.
    let loud = structure_file(&b.dir, "loud", &louder(plain(), 6.0));
    let (mut c, mut a) = b.service_and_agent(&loud, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    c.ok("mimo_random.start", json!({})).await;
    for played in 1..=3usize {
        wait(&mut c, "the hold for the check", |d| {
            d["phase"] == "model_check"
        })
        .await;
        c.ok("mimo_random.model.check", json!({})).await;
        let s = wait(&mut c, "the reading", |d| {
            d["model"]["checks"]
                .as_array()
                .is_some_and(|x| x.len() == played)
        })
        .await;
        let m = &s["model"];
        assert_eq!(m["waiting"], "acknowledge", "{m}");
        assert_eq!(because(m), ["over_prediction"]);
        assert_eq!(m["bursts"], json!({"played": played, "left": 3 - played}));
        let none_left = m["hold"]["message"].as_str().unwrap().contains("No check");
        assert_eq!(none_left, played == 3, "{m}");
        // After each a person has looked at the setup before another is played.
        if played < 3 {
            let looked =
                json!({"operator": "Bench operator", "reason": "The cables were looked at"});
            let s = c.ok("mimo_random.model.acknowledge", looked).await;
            assert_eq!(s["model"]["waiting"], "check", "{s}");
        }
    }
    let e = c.refused("mimo_random.model.check", json!({})).await;
    assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");

    // Besides stopping, a person may let the run identify in its own way.
    let go_on = json!({"operator": "Bench operator", "reason": "The amplifier was turned up"});
    let e = a
        .refused("mimo_random.model.acknowledge", go_on.clone())
        .await;
    assert_eq!(e["reason"], "person_only", "{e}");
    c.ok("mimo_random.model.acknowledge", go_on).await;
    let s = wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    let m = &s["model"];
    assert_eq!(
        (&m["mode"], &m["mode_in_force"]),
        (&json!("step"), &json!("compare"))
    );
    assert_eq!(m["held"], false, "{m}");
    assert_eq!((&m["waiting"], &m["hold"]), (&Value::Null, &Value::Null));
    assert_eq!(m["acknowledged"]["reason"], "The amplifier was turned up");
    assert_eq!(m["bursts"], json!({"played": 3, "left": 0}));
    // The run's own identification is what the model is then compared with, once.
    let checks = m["checks"].as_array().unwrap();
    assert_eq!(checks.len(), 4, "{m}");
    assert_eq!(checks[3]["action"]["kind"], "recorded", "{}", checks[3]);
    assert!(checks[3]["reading"].is_object(), "{}", checks[3]);
    c.ok("mimo_random.stop", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    logged(&record_log(&end).await, "action", "identify_instead");
    // The model was not used, so nothing says anybody accepted a reading of it.
    let entries = b.ledger();
    assert_eq!(entries.len(), 4);
    assert!(entries
        .iter()
        .all(|e| e["action"]["kind"] != "accepted_by_person"));
    b.assert_statuses(&c);
}

/// Near a gate one burst reads over it and the next under it, so a hold is not answered by
/// trying again: the next run holds too, until a person has acknowledged it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_nobody_answered_holds_the_next_run_whatever_its_check_reads() {
    let b = Bench::new("carried");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
    let mut near = plain();
    near.modes[MOVED_MODE].f_hz *= 0.9898;
    let near = structure_file(&b.dir, "near", &near);
    let mut load = b.load(&hash, "step");
    load.as_object_mut().unwrap().remove("untouched");
    let mut quieter = setup();
    quieter["identification"]["level_db"] = json!(-23);

    // The first run holds on what its check read, and the agent stops it.
    let (mut p, mut a) = b.service_and_agent(&near, rows()).await;
    agent_loads(&mut p, &mut a, &load).await;
    let m = start_and_check(&mut a).await;
    assert_eq!(because(&m), ["over_upper_gate"], "{m}");
    assert_eq!(m["history"]["open_hold"], Value::Null);
    a.ok("mimo_random.stop", json!({})).await;
    wait(&mut a, "the end", |d| d["state"] == "finished").await;

    let raised_on = b.ledger()[0]["run"]["run_uid"].as_str().unwrap().to_owned();

    // The second reads under the gate, and holds for the first; so do a third, which states
    // another serial number, and a fourth, which states none.
    let mut other = load.clone();
    other["identity"] = identity("SN 2");
    let mut unnamed = load.clone();
    unnamed["identity"].as_object_mut().unwrap().remove("unit");
    for (entries, load) in [(1, &load), (2, &other), (3, &unnamed)] {
        let (mut p, mut a) = b.service_with(&near, rows(), quieter.clone()).await;
        let r = p.ok("mimo_random.model.preview", preview_of(load)).await;
        b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
        let before = &r["preview"]["ledger"]["open_hold"];
        assert_eq!(before["seq"], 1, "{r}");
        assert_eq!(before["unit_serial"], "SN 1", "{r}");
        assert_eq!(before["run_uid"], raised_on, "{r}");
        assert!(
            before["why"].as_str().unwrap().contains("upper gate"),
            "{r}"
        );
        agent_loads(&mut p, &mut a, load).await;
        let m = start_and_check(&mut a).await;
        assert_eq!(&m["history"]["open_hold"], before, "{m}");
        let check = &m["checks"][0];
        println!("near the gate at -23 dB: {}", check["reading"]);
        assert_eq!(check["alarms"]["over_upper_gate"], false, "{check}");
        assert_eq!(because(&m), ["earlier_hold"], "{m}");
        let words = m["hold"]["message"].as_str().unwrap();
        assert!(words.contains("serial SN 1"), "{words}");
        // It is told as an earlier one that waits for a person, with what it was for.
        assert!(
            words.contains("an earlier hold still awaits a person's acknowledgment"),
            "{words}"
        );
        assert!(
            words.contains("because the reading is over the upper gate"),
            "{words}"
        );
        assert!(words.contains(&raised_on), "{words}");
        assert_holds(&mut a, &m).await;
        let e = a.refused("mimo_random.model.check", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
        a.ok("mimo_random.stop", json!({})).await;
        wait(&mut a, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&a);
        assert_eq!(b.ledger().len(), entries + 1);
    }

    // A person's word answers it, for this run and the next, on whichever unit it is given.
    let answered = |s: &Value| s["preview"]["ledger"]["open_hold"].is_null();
    let (mut c, _) = b.service_with(&near, rows(), quieter).await;
    c.ok("mimo_random.model.load", other.clone()).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    let go_on = json!({"operator": "Bench operator", "reason": "The bracket was looked at"});
    c.ok("mimo_random.model.acknowledge", go_on).await;
    wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    assert!(answered(&r), "{r}");
    b.assert_statuses(&c);
}

/// The structure with a fifth output between the others, which no control reads, of `gain`.
fn five_gauges(gain: f64) -> ModalPlant {
    let mut p = softening(StandardPlant::Modal4x4.build());
    for m in &mut p.modes {
        let between = 0.5 * (m.output_shape[0] - m.output_shape[2]);
        m.output_shape.push(between);
    }
    let drives = p.modes[0].input_shape.len();
    if !p.residual.is_empty() {
        p.residual.extend(vec![0.0; drives]);
    }
    with_gauge_gain(p, 4, gain)
}

/// The channel table and the setup with a limit channel on that output.
fn with_a_limit() -> (Value, Value) {
    let mut table = rows();
    let mut limit = table[0].clone();
    limit["index"] = json!(9);
    limit["role"] = json!("monitor");
    limit["node"] = json!(9);
    table.as_array_mut().unwrap().push(limit);
    let mut setup = setup();
    setup["channels"]["limits"] = json!([{"channel": 9, "ceiling": 4000, "abort_margin_db": 3}]);
    (table, setup)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_channel_beside_more_gauges_than_drives_is_checked_too() {
    let b = Bench::new("limit");
    let (table, setup) = with_a_limit();
    let original = structure_file(&b.dir, "bracket", &five_gauges(1.0));
    let hash = b.store_with(&original, table.clone(), setup.clone()).await;

    let turned = structure_file(&b.dir, "turned", &five_gauges(-1.0));
    for (structure, verdict) in [(&original, "current"), (&turned, "changed")] {
        let (mut c, _) = b
            .service_with(structure, table.clone(), setup.clone())
            .await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], verdict, "{check}");
        let gauges = check["gauges"].as_array().unwrap();
        let named: Vec<u64> = gauges
            .iter()
            .map(|g| g["channel"].as_u64().unwrap())
            .collect();
        assert_eq!(named, [1, 2, 3, 4, 9]);
        let changed = |g: &Value| g["changed"] == true;
        if verdict == "changed" {
            // No control compares a limit channel with anything: only the check sees it.
            assert!(gauges[..4].iter().all(|g| !changed(g)) && changed(&gauges[4]));
            assert_eq!(check["alarms"]["one_gauge"], true, "{check}");
            assert_eq!(check["reading"]["worst_gauge"]["channel"], 9);
            assert_holds(&mut c, &m).await;
        } else {
            assert!(!gauges.iter().any(changed), "{check}");
            wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
        }
        c.ok("mimo_random.abort", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&c);
    }
}

/// The structure with a limit channel that hardly moves, and `noise_rms` on every channel.
fn with_a_quiet_limit(dir: &Path, name: &str, noise_rms: f64) -> (String, String) {
    with_a_noisy_limit(dir, name, 0.01, noise_rms)
}

fn with_a_noisy_limit(dir: &Path, name: &str, gain: f64, noise_rms: f64) -> (String, String) {
    let (path, _) = structure_file(dir, name, &five_gauges(gain));
    let mut p: Value = serde_json::from_str(&std::fs::read_to_string(&path).unwrap()).unwrap();
    p["noise_rms"] = json!(noise_rms);
    let text = p.to_string();
    std::fs::write(&path, &text).unwrap();
    let digest = Sha256::digest(text.as_bytes());
    (path, digest.iter().map(|b| format!("{b:02x}")).collect())
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_channel_under_its_noise_ends_no_burst_on_an_unchanged_article() {
    let b = Bench::new("noisy-limit");
    let (table, setup) = with_a_limit();
    // Louder noise takes the channel's coherence, which is the setup's to put right; the
    // burst is still played to its end and not taken for a response far over the model.
    for (noise, verdict) in [(0.001, "drifted"), (0.004, "not_judged_setup")] {
        let structure = with_a_quiet_limit(&b.dir, "bracket", noise);
        std::fs::remove_dir_all(b.model()).ok();
        std::fs::remove_file(b.dir.join("models/bracket.ledger.json")).ok();
        let hash = b.store_with(&structure, table.clone(), setup.clone()).await;
        let (mut c, _) = b
            .service_with(&structure, table.clone(), setup.clone())
            .await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        assert_eq!(check["verdict"], verdict, "{noise}: {check}");
        assert!(check["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
        assert_eq!(m["bursts"], json!({"played": 1, "left": 2}));
        if verdict == "drifted" {
            assert_eq!(check["reading"]["gauges_not_judged"], json!([9]), "{check}");
            wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
        } else {
            assert_eq!(because(&m), ["setup_fault"]);
        }
        c.ok("mimo_random.abort", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&c);
    }
}

/// A prediction under a channel's own noise turns no protection off: the limit channel is
/// quiet in the model, and reads far over it now.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_channel_predicted_under_its_noise_that_reads_far_over_ends_the_burst() {
    let b = Bench::new("loud-limit");
    let (table, setup) = with_a_limit();
    let quiet = with_a_quiet_limit(&b.dir, "bracket", 0.004);
    let hash = b.store_with(&quiet, table.clone(), setup.clone()).await;
    // Each step of the burst takes 4.5 s.
    for (times, at_most_s) in [(100.0, 4.6), (30.0, 9.1)] {
        let loud = with_a_noisy_limit(&b.dir, "loud", 0.01 * times, 0.004);
        let (mut c, _) = b.service_with(&loud, table.clone(), setup.clone()).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        assert_eq!(because(&m), ["over_prediction"], "{times}: {check}");
        assert!(
            m["hold"]["message"].as_str().unwrap().contains("channel 9"),
            "{m}"
        );
        let seconds = check["exposure"]["seconds"].as_f64().unwrap();
        println!("{times} times over: ended after {seconds} s");
        assert!(seconds <= at_most_s, "{times}: {seconds}");
        let looked =
            json!({"operator": "Bench operator", "reason": "The limit channel was looked at"});
        c.ok("mimo_random.model.acknowledge", looked).await;
        end_by(&mut c, "stop").await;
    }
}

/// A stop or an abort that a person asks for in a check burst is not a fault of the station.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_requested_end_of_a_check_burst_is_logged_as_one() {
    let b = Bench::new("ended");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&structure).await;
    for verb in ["stop", "abort"] {
        let mut c = b.service(&structure, rows()).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        start(&mut c).await;
        c.ok("mimo_random.model.check", json!({})).await;
        wait(&mut c, "the burst", |d| d["phase"] == "check_burst").await;
        c.ok(&format!("mimo_random.{verb}"), json!({})).await;
        let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], format!("operator_{verb}"), "{end}");
        let log = record_log(&end).await;
        assert_requested_end(&log, verb);
        // What was driven of the segment that was cut, to the frame.
        let drives = logged(&log, "to", "sys_id")["frame"].as_f64().unwrap();
        let last = log.last().unwrap()["frame"].as_f64().unwrap();
        let driven = end["model"]["check_seconds"].as_f64().unwrap();
        let read = (last - drives) / FS;
        assert!(
            (driven - read).abs() < 1e-9,
            "{driven} s written of {read} s"
        );
        b.assert_statuses(&c);
    }
}

/// A ledger that cannot say whether a hold is open holds the run, whatever the check reads,
/// until a person has answered; the answer starts a new one and loses nothing of the old.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_ledger_that_cannot_be_used_holds_the_run_for_a_person() {
    let b = Bench::new("ledger");
    let same = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&same).await;
    let ledger = b.dir.join("models/bracket.ledger.json");
    let mut load = b.load(&hash, "step");

    // A model that was never checked has no ledger, and is not held for that.
    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    c.ok("mimo_random.model.load", load.clone()).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["hold"], Value::Null, "{m}");
    wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    let good = std::fs::read_to_string(&ledger).unwrap();

    let other = good.replace(&hash, &format!("sha256:{}", "0".repeat(64)));
    let mut short: Value = serde_json::from_str(&good).unwrap();
    short["entries"] = json!([]);
    let short = short.to_string();
    // The mark in the model's folder can be damaged or another model's as well, and is never
    // less than no mark then, whatever the ledger says.
    let mark = b.model().join("checked.json");
    let marked = std::fs::read_to_string(&mark).unwrap();
    let others = marked.replace(&hash, &format!("sha256:{}", "0".repeat(64)));
    let half = marked[..marked.len() / 2].to_owned();
    let cases = [
        (
            "damaged",
            Some(good[..good.len() / 2].to_owned()),
            None,
            "read",
        ),
        ("another model's", Some(other), None, "another model"),
        ("cut short", Some(short.clone()), None, "0 entries"),
        ("deleted", None, None, "not beside"),
        (
            "a damaged mark",
            Some(good.clone()),
            Some(&half),
            "how often is not known",
        ),
        (
            "another's mark",
            Some(good.clone()),
            Some(&others),
            "another model's",
        ),
        (
            "cut short, a damaged mark",
            Some(short),
            Some(&half),
            "how often is not known",
        ),
        (
            "deleted, another's mark",
            None,
            Some(&others),
            "another model's",
        ),
    ];
    let mut kept = 0;
    for (name, text, new_mark, word) in cases {
        match &text {
            Some(text) => std::fs::write(&ledger, text).unwrap(),
            None => std::fs::remove_file(&ledger).unwrap(),
        }
        if let Some(m) = new_mark {
            std::fs::write(&mark, m).unwrap();
        }
        let (mut p, mut a) = b.service_and_agent(&same, rows()).await;
        let r = p.ok("mimo_random.model.preview", preview_of(&load)).await;
        b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
        let problem = r["preview"]["ledger"]["problem"].as_str().expect(name);
        assert!(problem.contains(word), "{name}: {problem}");
        // An agent cannot say that the setup was left alone.
        let mut unsaid = load.clone();
        unsaid.as_object_mut().unwrap().remove("untouched");
        agent_loads(&mut p, &mut a, &unsaid).await;
        let m = start_and_check(&mut a).await;
        assert_eq!(m["checks"][0]["would_read"], "current", "{name}: {m}");
        assert_eq!(because(&m), ["ledger_unusable"], "{name}");
        assert_eq!(m["hold"]["recorded"], false, "{name}");
        let words = m["hold"]["message"].as_str().unwrap();
        assert!(words.contains(word), "{name}: {words}");
        assert_holds(&mut a, &m).await;
        // The agent cannot answer it, and nothing touched the ledger.
        let why = json!({"operator": "Bench operator", "reason": "The bracket was looked at"});
        let e = a
            .refused("mimo_random.model.acknowledge", why.clone())
            .await;
        assert_eq!(e["reason"], "person_only", "{e}");
        assert_eq!(std::fs::read_to_string(&ledger).ok(), text, "{name}");
        a.ok("mimo_random.stop", json!({})).await;
        wait(&mut a, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&a);

        // A person goes on: a new ledger says so, and the old one is kept.
        let (mut c, _) = b.service_and_agent(&same, rows()).await;
        c.ok("mimo_random.model.load", load.clone()).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["ledger_unusable"], "{name}");
        c.ok("mimo_random.model.acknowledge", why).await;
        wait(&mut c, "the first level", |d| d["phase"] == "engaged").await;
        c.ok("mimo_random.abort", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&c);
        let entries = b.ledger();
        let last = &entries.last().unwrap()["action"];
        assert_eq!(last["kind"], "accepted_by_person", "{name}");
        let note = last["note"].as_str().unwrap();
        assert!(note.starts_with("The bracket was looked at"), "{note}");
        assert!(note.contains("could not be read"), "{note}");
        assert!(note.contains(word), "{name}: {note}");
        if let Some(text) = text {
            kept += 1;
            let old = b
                .dir
                .join(format!("models/bracket.ledger.unusable-{kept}.json"));
            assert_eq!(std::fs::read_to_string(old).unwrap(), text, "{name}");
        }
        c.ok("mimo_random.setup", json!({"setup": setup()})).await;
        let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
        let now = &r["preview"]["ledger"];
        assert_eq!(now["problem"], Value::Null, "{name}: {now}");
        assert_eq!(now["open_hold"], Value::Null, "{name}: {now}");
    }

    // So is a register of holds that cannot be read: a person's word starts a new one.
    let register = b.registers().pop().unwrap();
    std::fs::write(&register, "{").unwrap();
    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    let problem = r["preview"]["ledger"]["problem"].as_str().unwrap();
    assert!(
        problem.contains("register of holds could not be read"),
        "{problem}"
    );
    c.ok("mimo_random.model.load", load.clone()).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(because(&m), ["ledger_unusable"], "{m}");
    acknowledge(&mut c).await;
    end_by(&mut c, "abort").await;
    let note = b.ledger().pop().unwrap()["action"]["note"].to_string();
    assert!(
        note.contains("register of holds could not be read"),
        "{note}"
    );
    assert_eq!(
        std::fs::read_to_string(register.with_extension("unusable-1.json")).unwrap(),
        "{"
    );
    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    assert_eq!(r["preview"]["ledger"]["problem"], Value::Null, "{r}");

    // A copy of the folder without its ledger is held; with it, it is not.
    let copy = b.dir.join("models/copy");
    std::fs::create_dir(&copy).unwrap();
    for f in std::fs::read_dir(b.model()).unwrap() {
        let f = f.unwrap();
        std::fs::copy(f.path(), copy.join(f.file_name())).unwrap();
    }
    load["path"] = json!(copy);
    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    let problem = r["preview"]["ledger"]["problem"].as_str().unwrap();
    assert!(problem.contains("not beside"), "{problem}");
    std::fs::copy(&ledger, b.dir.join("models/copy.ledger.json")).unwrap();
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    assert_eq!(r["preview"]["ledger"]["problem"], Value::Null, "{r}");
}

/// A hold that nothing can take is still a hold: the status says that it is not recorded, and
/// nothing starts from any stored model until it is.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_that_cannot_be_written_keeps_the_model_from_starting_anything() {
    // Built everywhere so that the list of timing tests names one test on every platform. What
    // it does needs a folder's write permission taken away, which only Unix has: elsewhere it
    // checks nothing and passes.
    #[cfg(unix)]
    {
        let b = Bench::new("unwritable");
        let plain = || softening(StandardPlant::Modal4x4.build());
        let same = structure_file(&b.dir, "bracket", &plain());
        // Another measurement, to start from meanwhile.
        let other_hash = b.store(&same).await;
        let other = b.dir.join("models/other");
        std::fs::rename(b.model(), &other).unwrap();
        let hash = b.store(&same).await;
        let mut moved = plain();
        moved.modes[MOVED_MODE].f_hz *= 0.95;
        let moved = structure_file(&b.dir, "moved", &moved);
        let models = [b.dir.join("models")];

        // Before any hold: the service would have nowhere to keep one, and says so by name.
        b.register_writable(false);
        let (mut c, _) = b.service_and_agent(&moved, rows()).await;
        let step = b.load(&hash, "step");
        let r = c.ok("mimo_random.model.preview", preview_of(&step)).await;
        let waits = r["preview"]["ledger"]["not_recorded"].as_str().unwrap();
        assert!(waits.contains("register of holds"), "{waits}");
        let e = c.refused("mimo_random.model.load", step.clone()).await;
        assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
        b.register_writable(true);

        c.ok("mimo_random.model.load", step.clone()).await;
        start(&mut c).await;
        b.writable(&models, false);
        b.register_writable(false);
        let m = check(&mut c).await;
        assert_holds(&mut c, &m).await;
        assert_eq!(m["hold"]["recorded"], false, "{m}");
        let words = m["hold"]["message"].as_str().unwrap();
        assert!(words.contains("could not be recorded"), "{words}");
        assert_eq!(m["checks"][0]["ledger_seq"], Value::Null);
        // A person's word is not taken either, since neither could be kept.
        let why = json!({"operator": "Bench operator", "reason": "The bracket was looked at"});
        let e = c.refused("mimo_random.model.acknowledge", why).await;
        assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
        assert_holds(&mut c, &m).await;
        end_by(&mut c, "stop").await;
        b.assert_statuses(&c);
        let s = c.ok("mimo_random.status", json!({})).await;
        let said = s["end"]["message"].as_str().unwrap();
        assert!(said.contains("nothing is driven on these channels"), "{s}");

        // Nothing at all drives these channels, a test without a model and another module included.
        let (mut c, _) = b.service_and_agent(&same, rows()).await;
        let single = one_drive::Bench {
            kind: &RANDOM,
            dir: b.dir.clone(),
            schema: Schema::load(),
            speed: 0.0,
        };
        let mut o = single.service(&single.original()).await;
        for e in [
            c.refused("mimo_random.start", json!({})).await,
            o.not_done("start", json!({})).await,
            o.not_done("arm", json!({})).await,
        ] {
            assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
            let words = e["message"].as_str().unwrap();
            assert!(words.contains("Nothing is driven"), "{words}");
        }
        let r = c.ok("mimo_random.model.preview", preview_of(&step)).await;
        b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
        let waits = r["preview"]["ledger"]["not_recorded"].as_str().unwrap();
        assert!(waits.contains("held its run"), "{waits}");
        // Its own reason only, and not what it carried because the register was out of reach.
        assert!(because(&m).contains(&"ledger_unusable"), "{m}");
        assert!(!waits.contains("cannot be used"), "{waits}");
        for mode in ["step", "start_at_level"] {
            for (dir, hash) in [(&b.model(), &hash), (&other, &other_hash)] {
                let load = load_from(&b, dir, hash, mode);
                let e = c.refused("mimo_random.model.load", load).await;
                assert_eq!(e["reason"], "model_hold_not_recorded", "{mode}: {e}");
                assert!(
                    e["message"].as_str().unwrap().contains("held its run"),
                    "{e}"
                );
            }
        }
        c.ok("mimo_random.model.load", b.load(&hash, "compare"))
            .await;

        // Once it can be written it is, and it is a hold like any other, though the model's folder
        // is still read-only. The other model has none.
        b.register_writable(true);
        o.done("start", json!({})).await;
        o.done("abort", json!({})).await;
        c.ok(
            "mimo_random.model.load",
            load_from(&b, &other, &other_hash, "step"),
        )
        .await;
        let r = c.ok("mimo_random.model.load", step).await;
        let history = &r["model"]["history"];
        assert_eq!(history["not_recorded"], Value::Null, "{history}");
        assert_eq!(history["open_hold"]["seq"], Value::Null, "{history}");
        assert!(history["open_hold"]["run_uid"].is_string(), "{history}");
        b.writable(&models, true);
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["earlier_hold"], "{m}");
        assert_eq!(m["hold"]["recorded"], true);
        acknowledge(&mut c).await;
        end_by(&mut c, "abort").await;
        b.assert_statuses(&c);
    }
}

/// With the model's folder read-only the service's register has the hold, and still has it for
/// a service started later; a person's word is kept there too, and the status says where.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_and_its_answer_are_kept_when_the_models_folder_is_read_only() {
    // Built everywhere so that the list of timing tests names one test on every platform. What
    // it does needs a folder's write permission taken away, which only Unix has: elsewhere it
    // checks nothing and passes.
    #[cfg(unix)]
    {
        let b = Bench::new("read-only");
        let plain = || softening(StandardPlant::Modal4x4.build());
        let same = structure_file(&b.dir, "bracket", &plain());
        let hash = b.store(&same).await;
        let mut moved = plain();
        moved.modes[MOVED_MODE].f_hz *= 0.95;
        let moved = structure_file(&b.dir, "moved", &moved);
        let link = b.dir.join("link");
        std::os::unix::fs::symlink(b.model(), &link).unwrap();
        let dirs = [b.dir.join("models"), b.model()];
        let real = std::fs::canonicalize(b.model()).unwrap();
        let beside = format!("{}.ledger.json", real.display());

        b.writable(&dirs, false);
        let (mut c, _) = b.service_and_agent(&moved, rows()).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        assert_holds(&mut c, &m).await;
        assert_eq!(m["hold"]["recorded"], true, "{m}");
        let words = m["hold"]["message"].as_str().unwrap();
        assert!(words.contains("register of holds keeps it"), "{words}");
        assert_eq!(m["checks"][0]["ledger_seq"], Value::Null);
        end_by(&mut c, "stop").await;
        b.assert_statuses(&c);
        assert!(!Path::new(&beside).exists());

        // Whichever way the folder is reached. The word is taken, and is in the register only.
        let (mut c, _) = b.service_and_agent(&same, rows()).await;
        let r = c
            .ok(
                "mimo_random.model.load",
                load_from(&b, &link, &hash, "step"),
            )
            .await;
        let history = &r["model"]["history"];
        assert_eq!(history["path"], beside, "{history}");
        assert_eq!(history["open_hold"]["folder"], json!(real), "{history}");
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["earlier_hold"], "{m}");
        let a = acknowledge(&mut c).await;
        assert_eq!(a["recorded_in"], json!(b.registers()), "{a}");
        end_by(&mut c, "abort").await;
        b.assert_statuses(&c);
        b.writable(&dirs, true);

        // Answered, so the next run is not held, and its check is in the ledger.
        let (mut c, _) = b.service_and_agent(&same, rows()).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(m["hold"], Value::Null, "{m}");
        end_by(&mut c, "abort").await;
        assert_eq!(b.ledger().len(), 1);

        // The folder itself read-only, and its ledger damaged: the word is refused while the
        // register cannot take it, and taken once it can. The ledger is left where it is, and the
        // next run holds for it again.
        let ledger = b.dir.join("models/bracket.ledger.json");
        std::fs::write(&ledger, "{").unwrap();
        b.writable(&dirs[1..], false);
        let (mut c, _) = b.service_and_agent(&same, rows()).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["ledger_unusable"], "{m}");
        b.register_writable(false);
        let why = json!({"operator": "Bench operator", "reason": "The bracket was looked at"});
        let e = c.refused("mimo_random.model.acknowledge", why).await;
        assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
        assert_holds(&mut c, &m).await;
        b.register_writable(true);
        let a = acknowledge(&mut c).await;
        assert_eq!(a["recorded_in"], json!(b.registers()), "{a}");
        end_by(&mut c, "abort").await;
        b.assert_statuses(&c);
        assert_eq!(std::fs::read_to_string(&ledger).unwrap(), "{");
        let (mut c, _) = b.service_and_agent(&same, rows()).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["ledger_unusable"], "{m}");
        b.writable(&dirs, true);
    }
}

/// The hold belongs to what was measured. An agent that stored one identification twice, or
/// with other words about the article, meets it in every folder, and so does a copy that was
/// made before the first check; a person's word in one answers it for all.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_met_in_every_folder_of_the_same_measurement() {
    // Built everywhere so that the list of timing tests names one test on every platform. What
    // it does needs a folder's write permission taken away, which only Unix has: elsewhere it
    // checks nothing and passes.
    #[cfg(unix)]
    {
        let b = Bench::new("folders");
        let plain = || softening(StandardPlant::Modal4x4.build());
        let same = structure_file(&b.dir, "bracket", &plain());
        let mut near = plain();
        near.modes[MOVED_MODE].f_hz *= 0.9898;
        let near = structure_file(&b.dir, "near", &near);
        let mut quieter = setup();
        quieter["identification"]["level_db"] = json!(-23);
        let models = b.dir.join("models");
        std::fs::create_dir_all(&models).unwrap();
        let at = |name: &str| models.join(name);

        // One run of the agent's, stored three times. Each says where it was stored already.
        let (mut p, mut a) = b.service_and_agent(&same, rows()).await;
        let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []});
        p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
        let ask = json!({"kind": "run", "module": "mimo_random"});
        let r = a.ok("seat.request", ask).await;
        p.ok("seat.setup_ready", json!({})).await;
        p.ok("seat.approve", json!({"id": r["id"]})).await;
        a.ok("mimo_random.start", json!({})).await;
        wait(&mut a, "a level", |d| d["phase"] == "engaged").await;
        let mut folders: Vec<(PathBuf, String)> = Vec::new();
        for (name, serial) in [("bracket", "SN 1"), ("spare", "SN 1"), ("reworded", "SN 2")] {
            let params = json!({"path": at(name), "identity": identity(serial)});
            let r = a.ok("mimo_random.model.store", params).await;
            b.schema.assert_valid(&r, Some("mimoModelStoreResult"));
            let before: Vec<&PathBuf> = folders.iter().map(|f| &f.0).collect();
            assert_eq!(r["model"]["already_stored_at"], json!(before), "{r}");
            let hash = r["model"]["content_hash"].as_str().unwrap().to_owned();
            folders.push((at(name), hash));
        }
        assert_eq!(folders[0].1, folders[1].1);
        assert_ne!(folders[0].1, folders[2].1, "other words, another hash");
        end_by(&mut a, "stop").await;
        let hash = folders[0].1.clone();
        copy_folder(&b.model(), &at("copy"));
        std::fs::create_dir(at("links")).unwrap();
        for f in std::fs::read_dir(b.model()).unwrap() {
            let f = f.unwrap();
            std::os::unix::fs::symlink(f.path(), at("links").join(f.file_name())).unwrap();
        }
        folders.extend(["copy", "links"].map(|name| (at(name), hash.clone())));

        // The first folder is held on what its check read, and the agent stops the run.
        let unsaid = |(dir, hash): &(PathBuf, String)| {
            let mut load = load_from(&b, dir, hash, "step");
            load.as_object_mut().unwrap().remove("untouched");
            load
        };
        let (mut p, mut a) = b.service_and_agent(&near, rows()).await;
        agent_loads(&mut p, &mut a, &unsaid(&folders[0])).await;
        let m = start_and_check(&mut a).await;
        assert_eq!(because(&m), ["over_upper_gate"], "{m}");
        end_by(&mut a, "stop").await;
        let raised_on = b.ledger()[0]["run"]["run_uid"].clone();
        let from = json!(std::fs::canonicalize(b.model()).unwrap());

        // Every other folder then holds too, though its own check reads under the gate.
        for folder in &folders[1..] {
            let load = unsaid(folder);
            let (mut p, mut a) = b.service_with(&near, rows(), quieter.clone()).await;
            let r = p.ok("mimo_random.model.preview", preview_of(&load)).await;
            b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
            let before = &r["preview"]["ledger"];
            assert_eq!(before["checks"], 0, "{before}");
            assert_eq!(before["open_hold"]["run_uid"], raised_on, "{before}");
            assert_eq!(before["open_hold"]["folder"], from, "{before}");
            agent_loads(&mut p, &mut a, &load).await;
            let m = start_and_check(&mut a).await;
            assert_eq!(because(&m), ["earlier_hold"], "{m}");
            let words = m["hold"]["message"].as_str().unwrap();
            assert!(words.contains(from.as_str().unwrap()), "{words}");
            assert!(words.contains(raised_on.as_str().unwrap()), "{words}");
            assert_holds(&mut a, &m).await;
            let go_on = json!({"operator": "Bench operator", "reason": "Go on"});
            let e = a.refused("mimo_random.model.acknowledge", go_on).await;
            assert_eq!(e["reason"], "person_only", "{e}");
            end_by(&mut a, "stop").await;
            b.assert_statuses(&a);
        }

        // A copy made now, with the ledger, has the hold in a ledger of its own.
        copy_folder(&b.model(), &at("later"));
        std::fs::copy(
            models.join("bracket.ledger.json"),
            models.join("later.ledger.json"),
        )
        .unwrap();
        folders.push((at("later"), hash.clone()));

        // A person's word on the spare is in its ledger and in the register, and answers all.
        let (mut c, _) = b.service_with(&near, rows(), quieter).await;
        c.ok("mimo_random.model.load", unsaid(&folders[1])).await;
        start_and_check(&mut c).await;
        let a = acknowledge(&mut c).await;
        let spare = std::fs::canonicalize(at("spare")).unwrap();
        let mut both = vec![PathBuf::from(format!("{}.ledger.json", spare.display()))];
        both.extend(b.registers());
        assert_eq!(both.len(), 2);
        assert_eq!(a["recorded_in"], json!(both), "{a}");
        end_by(&mut c, "abort").await;
        b.assert_statuses(&c);
        c.ok("mimo_random.setup", json!({"setup": setup()})).await;
        for folder in &folders {
            let load = preview_of(&unsaid(folder));
            let r = c.ok("mimo_random.model.preview", load).await;
            assert_eq!(r["preview"]["ledger"]["open_hold"], Value::Null, "{r}");
        }
    }
}

/// The bench's structure, with one resonance moved so far that a check reads it over the gate at
/// -20 dB and under it at -23 dB; and the setup that checks it there.
fn near_the_gate(b: &Bench) -> ((String, String), Value) {
    let mut near = softening(StandardPlant::Modal4x4.build());
    near.modes[MOVED_MODE].f_hz *= 0.9898;
    let mut quieter = setup();
    quieter["identification"]["level_db"] = json!(-23);
    (structure_file(&b.dir, "near", &near), quieter)
}

/// The model without a word that the setup was left alone.
fn unsaid(b: &Bench, dir: &Path, hash: &str) -> Value {
    let mut load = load_from(b, dir, hash, "step");
    load.as_object_mut().unwrap().remove("untouched");
    load
}

/// An agent's run from the model in `dir` holds on what its check read, and the agent stops it.
/// Answers the run that raised the hold.
async fn an_agent_is_held(b: &Bench, on: &(String, String), dir: &Path, hash: &str) -> Value {
    let (mut p, mut a) = b.service_and_agent(on, rows()).await;
    agent_loads(&mut p, &mut a, &unsaid(b, dir, hash)).await;
    let m = start_and_check(&mut a).await;
    assert_eq!(because(&m), ["over_upper_gate"], "{m}");
    end_by(&mut a, "stop").await;
    let r = p
        .ok(
            "mimo_random.model.preview",
            preview_of(&unsaid(b, dir, hash)),
        )
        .await;
    r["preview"]["ledger"]["open_hold"]["run_uid"].clone()
}

/// What changed is the article on its setup. An agent that starts from another measurement of
/// it, older or newer, or with other words in the channel table, meets the hold too; a run that
/// identifies says that it is open and goes on, and only a person's word closes it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_met_by_every_measurement_on_the_same_setup() {
    let b = Bench::new("setup-held");
    let same = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let (near, quieter) = near_the_gate(&b);
    let second = b.dir.join("models/second");
    let second_hash = b.store(&same).await;
    std::fs::rename(b.model(), &second).unwrap();
    let hash = b.store(&same).await;
    let raised_on = an_agent_is_held(&b, &near, &b.model(), &hash).await;
    assert!(raised_on.is_string());
    let open = |r: &Value| r["preview"]["ledger"]["open_hold"]["run_uid"].clone();

    // The second model has never been checked, and its own check reads under the gate.
    let mut reworded = rows();
    for r in reworded.as_array_mut().unwrap() {
        r["description"] = json!(format!("Another name {}", r["index"]));
    }
    let load = unsaid(&b, &second, &second_hash);
    for rows in [rows(), reworded] {
        let (mut p, mut a) = b.service_with(&near, rows, quieter.clone()).await;
        let r = p.ok("mimo_random.model.preview", preview_of(&load)).await;
        b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
        assert_eq!(open(&r), raised_on, "{r}");
        agent_loads(&mut p, &mut a, &load).await;
        let m = start_and_check(&mut a).await;
        assert_eq!(m["checks"][0]["alarms"]["over_upper_gate"], false, "{m}");
        assert_eq!(because(&m), ["earlier_hold"], "{m}");
        assert_holds(&mut a, &m).await;
        let go_on = json!({"operator": "Bench operator", "reason": "Go on"});
        let e = a.refused("mimo_random.model.acknowledge", go_on).await;
        assert_eq!(e["reason"], "person_only", "{e}");
        end_by(&mut a, "stop").await;
        b.assert_statuses(&a);
    }

    // A run that identifies measures the article as it is. It says that a hold is open, goes on,
    // and closes nothing.
    let (mut c, _) = b.service_with(&near, rows(), setup()).await;
    // Before the start too, and beside a model that is only compared with.
    let before = c.ok("mimo_random.status", json!({})).await;
    let mut compare = load.clone();
    compare["mode"] = json!("compare");
    c.ok("mimo_random.model.load", compare).await;
    let beside = c.ok("mimo_random.status", json!({})).await;
    for s in [&before, &beside] {
        assert_eq!(s["setup_hold"]["open_hold"]["run_uid"], raised_on, "{s}");
        assert_eq!(s["setup_hold"]["waiting"], false, "{s}");
    }
    c.ok("mimo_random.model.load", load.clone()).await;
    let s = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(s.get("setup_hold"), None, "{s}");
    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let s = c.ok("mimo_random.start", json!({})).await;
    let notice = &s["setup_hold"];
    assert_eq!(notice["open_hold"]["run_uid"], raised_on, "{s}");
    assert_eq!(notice["waiting"], false, "{s}");
    let words = notice["message"].as_str().unwrap();
    assert!(words.contains("so it is not held"), "{words}");
    assert!(words.contains("over the upper gate"), "{words}");
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let e = c
        .refused(
            "mimo_random.model.acknowledge",
            json!({"operator": "Bench operator", "reason": "Seen"}),
        )
        .await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    // A model measured since is on the same setup.
    let newer = b.dir.join("models/newer");
    let params = json!({"path": newer, "identity": identity("SN 3")});
    let r = c.ok("mimo_random.model.store", params).await;
    let newer_hash = r["model"]["content_hash"].as_str().unwrap().to_owned();
    end_by(&mut c, "abort").await;
    b.assert_statuses(&c);
    c.ok("mimo_random.setup", json!({"setup": quieter})).await;
    let newer = unsaid(&b, &newer, &newer_hash);
    let r = c.ok("mimo_random.model.preview", preview_of(&newer)).await;
    assert_eq!(open(&r), raised_on, "{r}");

    // A person's word on any of them closes it for the setup.
    c.ok("mimo_random.model.load", load.clone()).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    acknowledge(&mut c).await;
    end_by(&mut c, "abort").await;
    b.assert_statuses(&c);
    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    for load in [&load, &newer, &unsaid(&b, &b.model(), &hash)] {
        let r = c.ok("mimo_random.model.preview", preview_of(load)).await;
        assert_eq!(open(&r), Value::Null, "{r}");
    }
    let s = c.ok("mimo_random.start", json!({})).await;
    assert_eq!(s.get("setup_hold"), None, "{s}");
    end_by(&mut c, "abort").await;
}

/// A saved identification set skips the identification as a stored model does. With a hold open
/// on the setup a run that loads one waits for a person, and with none it goes on by itself.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_loaded_identification_set_does_not_go_past_an_open_hold() {
    let b = Bench::new("set-held");
    let same = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let (near, _) = near_the_gate(&b);
    let hash = b.store(&same).await;
    let set = json!({"path": b.dir.join("saved-set")});
    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    c.ok("mimo_random.start", json!({})).await;
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    c.ok("mimo_random.identification.save", set.clone()).await;
    end_by(&mut c, "stop").await;
    let goes_on = |c: Client, set: Value| async move {
        let mut c = c;
        c.ok("mimo_random.setup", json!({"setup": setup()})).await;
        c.ok("mimo_random.identification.load", set).await;
        let s = c.ok("mimo_random.start", json!({})).await;
        assert_eq!(s.get("setup_hold"), None, "{s}");
        wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
        end_by(&mut c, "stop").await;
    };
    goes_on(c, set.clone()).await;

    let raised_on = an_agent_is_held(&b, &near, &b.model(), &hash).await;
    let (mut p, mut a) = b.service_and_agent(&near, rows()).await;
    let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []});
    p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
    a.ok("mimo_random.identification.load", set.clone()).await;
    // Told before a person approves the run.
    let s = p.ok("mimo_random.status", json!({})).await;
    assert_eq!(s["setup_hold"]["open_hold"]["run_uid"], raised_on, "{s}");
    let ask = json!({"kind": "run", "module": "mimo_random"});
    let r = a.ok("seat.request", ask).await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
    let s = start_on_a_set(&mut a).await;
    assert_eq!(s["phase"], "earlier_hold", "{s}");
    assert_eq!(s["state"], "review", "{s}");
    assert_eq!(s["setup_hold"]["waiting"], true, "{s}");
    assert_eq!(s["setup_hold"]["because"], json!(["earlier_hold"]), "{s}");
    let e = a.refused("mimo_random.proceed", json!({})).await;
    assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
    let go_on = json!({"operator": "Bench operator", "reason": "Go on"});
    let e = a.refused("mimo_random.model.acknowledge", go_on).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    a.pump(Duration::from_millis(500)).await;
    let s = a.ok("mimo_random.status", json!({})).await;
    assert_eq!(s["phase"], "earlier_hold", "{s}");
    end_by(&mut a, "stop").await;
    b.assert_statuses(&a);

    // A person is not taken past it by going on either, but by a reason.
    let (mut c, _) = b.service_and_agent(&near, rows()).await;
    c.ok("mimo_random.identification.load", set.clone()).await;
    let s = start_on_a_set(&mut c).await;
    assert_eq!(s["phase"], "earlier_hold", "{s}");
    let e = c.refused("mimo_random.proceed", json!({})).await;
    assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
    let why = json!({"operator": "Bench operator", "reason": "The bracket was looked at"});
    c.ok("mimo_random.model.acknowledge", why).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let word = &s["setup_hold"]["acknowledged"];
    assert_eq!(word["by"], "Bench operator", "{s}");
    assert_eq!(word["reason"], "The bracket was looked at", "{s}");
    assert_eq!(word["recorded_in"], json!(b.registers()), "{s}");
    end_by(&mut c, "stop").await;
    b.assert_statuses(&c);
    goes_on(c, set).await;
}

/// The register could not be written when the hold was raised, so only the ledger beside the
/// one folder has it. A service started later finds it there, whichever model it loads first.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_only_the_ledger_took_is_met_after_a_restart() {
    // Built everywhere so that the list of timing tests names one test on every platform. What
    // it does needs a folder's write permission taken away, which only Unix has: elsewhere it
    // checks nothing and passes.
    #[cfg(unix)]
    {
        let b = Bench::new("restart");
        let same = structure_file(
            &b.dir,
            "bracket",
            &softening(StandardPlant::Modal4x4.build()),
        );
        let (near, quieter) = near_the_gate(&b);
        let second = b.dir.join("models/second");
        let second_hash = b.store(&same).await;
        std::fs::rename(b.model(), &second).unwrap();
        let hash = b.store(&same).await;
        let (mut c, _) = b.service_and_agent(&near, rows()).await;
        c.ok("mimo_random.model.load", unsaid(&b, &b.model(), &hash))
            .await;
        start(&mut c).await;
        b.register_writable(false);
        let m = check(&mut c).await;
        assert_holds(&mut c, &m).await;
        assert_eq!(m["checks"][0]["ledger_seq"], 1, "{m}");
        end_by(&mut c, "stop").await;
        let raised_on = b.ledger()[0]["run"]["run_uid"].clone();
        b.register_writable(true);

        // This process still remembers the hold for the data root it was raised under. A service
        // started later does not, which another name of the same folder shows.
        let again = Bench {
            dir: b.dir.with_extension("again"),
            schema: Schema::load(),
        };
        std::fs::remove_file(&again.dir).ok();
        std::os::unix::fs::symlink(&b.dir, &again.dir).unwrap();
        let (mut c, _) = again.service_with(&near, rows(), quieter).await;
        // While that ledger cannot be used, whether it has a hold is not known, and the setup is held.
        let ledger = b.dir.join("models/bracket.ledger.json");
        let whole = std::fs::read(&ledger).unwrap();
        std::fs::write(&ledger, &whole[..200]).unwrap();
        let look = preview_of(&unsaid(&again, &second, &second_hash));
        let r = c.ok("mimo_random.model.preview", look).await;
        let problem = r["preview"]["ledger"]["problem"].as_str().unwrap();
        assert!(problem.contains("could not be read"), "{problem}");
        std::fs::write(&ledger, &whole).unwrap();
        let r = c
            .ok(
                "mimo_random.model.load",
                unsaid(&again, &second, &second_hash),
            )
            .await;
        let open = &r["model"]["history"]["open_hold"];
        assert_eq!(open["run_uid"], raised_on, "{r}");
        // It is in the register from now on, though the ledger goes.
        std::fs::remove_file(&ledger).unwrap();
        std::fs::remove_dir_all(b.model()).unwrap();
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["earlier_hold"], "{m}");
        assert_holds(&mut c, &m).await;
        end_by(&mut c, "stop").await;
        again.assert_statuses(&c);
    }
}

/// A hold raised on a copy is the original's too, and stays when the copy is deleted until a
/// person has answered it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_raised_on_a_copy_outlives_the_copy() {
    let b = Bench::new("copy-gone");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let same = structure_file(&b.dir, "bracket", &plain());
    let hash = b.store(&same).await;
    let mut moved = plain();
    moved.modes[MOVED_MODE].f_hz *= 0.95;
    let moved = structure_file(&b.dir, "moved", &moved);
    let copy = b.dir.join("models/copy");
    copy_folder(&b.model(), &copy);
    let (mut c, _) = b.service_and_agent(&moved, rows()).await;
    c.ok(
        "mimo_random.model.load",
        load_from(&b, &copy, &hash, "step"),
    )
    .await;
    let m = start_and_check(&mut c).await;
    assert_holds(&mut c, &m).await;
    end_by(&mut c, "stop").await;
    let name = std::fs::canonicalize(&copy).unwrap().display().to_string();
    let name = name.trim_start_matches(r"\\?\").to_owned();
    std::fs::remove_dir_all(&copy).unwrap();
    std::fs::remove_file(b.dir.join("models/copy.ledger.json")).unwrap();

    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "start_at_level"))
        .await;
    let m = start_and_check(&mut c).await;
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    let words = m["hold"]["message"].as_str().unwrap();
    assert!(words.contains(&name), "{words}");
    acknowledge(&mut c).await;
    end_by(&mut c, "abort").await;
    b.assert_statuses(&c);

    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["hold"], Value::Null, "{m}");
    end_by(&mut c, "abort").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_gauge_that_could_not_be_judged_is_named_and_never_current() {
    let b = Bench::new("quiet");
    let (table, setup) = with_a_limit();
    let structure = with_a_quiet_limit(&b.dir, "bracket", 0.0005);
    let hash = b.store_with(&structure, table.clone(), setup.clone()).await;
    let (mut c, _) = b.service_with(&structure, table, setup).await;
    c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    assert_eq!(check["verdict"], "drifted", "{check}");
    assert_eq!(check["reading"]["gauges_not_judged"], json!([9]), "{check}");
    let words = check["message"].as_str().unwrap();
    assert!(words.contains("could be judged at channel 9 "), "{words}");
    // Nothing that was judged has drifted, and no words say that anything has.
    assert!(words.contains("reads as the model does"), "{words}");
    assert!(!words.contains("drifted"), "{words}");
    assert_eq!(m["mode_reason"], Value::Null, "{m}");
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_statuses(&c);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reading_on_under_half_of_the_band_is_no_verdict() {
    let b = Bench::new("narrow");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let mut narrow = setup();
    narrow["reference"] = reference((BAND.0, 700.0));
    let hash = b.store_with(&structure, rows(), narrow).await;
    let mut c = b.service(&structure, rows()).await;
    let r = c
        .ok("mimo_random.model.load", b.load(&hash, "compare"))
        .await;
    let known = r["model"]["lines"]["known"].as_u64().unwrap();
    let band = r["model"]["lines"]["band"].as_u64().unwrap();
    assert!(known > 0 && 2 * known < band, "{known} of {band}");
    c.ok("mimo_random.start", json!({})).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let check = &s["model"]["checks"][0];
    assert_eq!(check["verdict"], "not_judged_burst", "{check}");
    assert_eq!(check["reading"], Value::Null);
    let words = check["message"].as_str().unwrap();
    assert!(words.contains(&format!("only {known} of")), "{words}");
    c.ok("mimo_random.abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_statuses(&c);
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

/// A service on that station, with the bench's table and setup.
async fn on_hardware() -> Client {
    let mut o = options(
        FixedScanner(Ok(bench_hardware())),
        0.0,
        LONG,
        Duration::from_secs(5),
    );
    o.mimo_driver = None;
    let mut c = Client::connect(serve(Service::with_options(o)).await).await;
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["BenchIn", "BenchOut"]}),
    )
    .await;
    let mut table = rows();
    for (k, r) in table.as_array_mut().unwrap().iter_mut().enumerate() {
        r["physical"] = if k < 4 {
            json!({"device": "BenchIn", "channel": format!("ai{k}")})
        } else {
            json!({"device": "BenchOut", "channel": format!("ao{}", k - 4)})
        };
    }
    set_rows(&mut c, table).await;
    let mut hardware = setup();
    hardware["backend"] = json!({"kind": "ni"});
    c.ok("mimo_random.setup", json!({"setup": hardware})).await;
    c
}

/// A copy of the bench's stored model with its provenance edited, and its hash.
fn remade(b: &Bench, name: &str, edit: impl FnOnce(&mut Map<String, Value>)) -> (PathBuf, String) {
    let dir = b.dir.join("models").join(name);
    std::fs::create_dir_all(&dir).unwrap();
    for f in std::fs::read_dir(b.model()).unwrap() {
        let f = f.unwrap();
        std::fs::copy(f.path(), dir.join(f.file_name())).unwrap();
    }
    let header = dir.join("model.json");
    let mut h: Value = serde_json::from_str(&std::fs::read_to_string(&header).unwrap()).unwrap();
    edit(h["provenance"].as_object_mut().unwrap());
    h["content_hash"] = json!(hertzforge_article_model::content_hash(&h.to_string()).unwrap());
    std::fs::write(&header, h.to_string()).unwrap();
    let hash = h["content_hash"].as_str().unwrap().to_owned();
    (dir, hash)
}

fn load_from(b: &Bench, dir: &Path, hash: &str, mode: &str) -> Value {
    let mut load = b.load(hash, mode);
    load["path"] = json!(dir);
    load
}

/// Step and Start at Level are refused as `reason` by a load and by a preview; Compare is
/// taken, and nothing else was held.
async fn assert_only_compared(
    c: &mut Client,
    b: &Bench,
    (dir, hash): (&Path, &str),
    (reason, word): (&str, &str),
) {
    let load = load_from(b, dir, hash, "step");
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    for mode in ["step", "start_at_level"] {
        let e = c
            .refused("mimo_random.model.load", load_from(b, dir, hash, mode))
            .await;
        assert_eq!(e["reason"], reason, "{mode}: {e}");
        assert!(e["message"].as_str().unwrap().contains(word), "{e}");
        let answer = &r["preview"]["modes"][mode];
        if mode == "step" {
            assert_eq!(answer["refusal"]["reason"], reason, "{r}");
        }
        assert_eq!(answer["allowed"], false, "{r}");
    }
    // Compared with, it stands in for nothing.
    assert_eq!(r["preview"]["modes"]["compare"]["allowed"], true, "{r}");
    let s = c.ok("mimo_random.status", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_nobody_measured_is_refused_on_a_hardware_station() {
    let b = Bench::new("hardware");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let simulated = b.store(&structure).await;
    // The same model, said to be computed from the structure's file.
    let (computed_dir, computed) = remade(&b, "computed", |made| {
        made.insert("made_by".into(), json!("computed"));
        made.insert(
            "converted_from".into(),
            json!({"format": "hertzforge-plant", "sha256": format!("sha256:{}", structure.1)}),
        );
        made.remove("run");
    });
    let models = [
        (b.model(), simulated, "model_simulated", "simulator"),
        (computed_dir, computed, "model_computed", "computed"),
    ];
    let mut sim = b.service(&structure, rows()).await;
    let mut c = on_hardware().await;
    for (dir, hash, reason, word) in &models {
        // Taken on the simulator.
        sim.ok("mimo_random.model.load", load_from(&b, dir, hash, "step"))
            .await;
        assert_only_compared(&mut c, &b, (dir, hash), (reason, word)).await;
    }
}

/// Until a bench pass has been made, whoever made the model.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_run_starts_from_a_stored_model_on_a_hardware_station() {
    let b = Bench::new("hardware-off");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    b.store(&structure).await;
    // As a hardware station would have measured it.
    let (dir, hash) = remade(&b, "measured", |made| {
        made.insert("source".into(), json!("HARDWARE"));
    });
    let mut c = on_hardware().await;
    assert_only_compared(&mut c, &b, (&dir, &hash), ("model_hardware_off", "bench")).await;
    c.ok(
        "mimo_random.model.load",
        load_from(&b, &dir, &hash, "compare"),
    )
    .await;
}

/// Nothing made from a model is played on a hardware station: the check after the run is a
/// burst scaled by the model, so it is refused there with Compare too.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_check_burst_from_a_model_is_played_on_a_hardware_station() {
    let b = Bench::new("hardware-after");
    let structure = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let simulated = b.store(&structure).await;
    let (dir, measured) = remade(&b, "measured", |made| {
        made.insert("source".into(), json!("HARDWARE"));
    });
    let mut sim = b.service(&structure, rows()).await;
    let mut c = on_hardware().await;
    for (dir, hash) in [(b.model(), simulated), (dir, measured)] {
        let mut load = load_from(&b, &dir, &hash, "compare");
        load["check_after"] = json!(true);
        // The simulator has nothing to protect.
        sim.ok("mimo_random.model.load", load.clone()).await;
        let e = c.refused("mimo_random.model.load", load.clone()).await;
        assert_eq!(e["reason"], "model_hardware_off", "{e}");
        assert!(
            e["message"].as_str().unwrap().contains("check_after"),
            "{e}"
        );
        let s = c.ok("mimo_random.status", json!({})).await;
        assert!(s.get("model").is_none(), "nothing is held: {s}");
        load["check_after"] = json!(false);
        c.ok("mimo_random.model.load", load).await;
        // The setup sent again lets the model go.
        let mut hardware = setup();
        hardware["backend"] = json!({"kind": "ni"});
        c.ok("mimo_random.setup", json!({"setup": hardware})).await;
    }
}

/// The runs named by the holds in `v`, the oldest first.
fn raised_by(v: &Value) -> Vec<Value> {
    let all = v.as_array().into_iter().flatten();
    all.map(|h| h["run_uid"].clone()).collect()
}

/// One register for the whole service: a hold raised in MIMO Random holds a run of `kind` on
/// the same channels, whose own check reads as its model, and the word given there lets MIMO
/// Random go on; then the same the other way round.
async fn a_hold_is_met_from_the_other_module(kind: &'static Kind) {
    let b = Bench::new(&format!("across-{}", kind.module));
    let original = softening(StandardPlant::Modal4x4.build());
    let same = structure_file(&b.dir, "many", &original);
    let hash = b.store(&same).await;
    let model = b.dir.join("models/four-drives");
    std::fs::rename(b.model(), &model).unwrap();
    let load = load_from(&b, &model, &hash, "step");
    let single = one_drive::Bench {
        kind,
        dir: b.dir.clone(),
        schema: Schema::load(),
        speed: 0.0,
    };
    let original = single.original();
    let single_hash = single.store(&original).await;
    let single_load = single.load(&single_hash, "step");
    let moved = structure_file(&b.dir, "many-moved", &softening(modal_4x4_moved()));

    // Raised in MIMO Random.
    let (mut c, _) = b.service_and_agent(&moved, rows()).await;
    c.ok("mimo_random.model.load", load.clone()).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    end_by(&mut c, "stop").await;
    drop(c);

    // Said and met in the other module, which the person's word there closes.
    let mut o = single.service(&original).await;
    let s = o.done("state", json!({})).await;
    let raised = raised_by(&s["open_holds"]);
    assert_eq!(raised.len(), 1, "{s}");
    let r = o.done("model.load", single_load.clone()).await;
    assert_eq!(raised_by(&r["model"]["history"]["open_holds"]), raised);
    let m = one_drive::start_and_check(&mut o).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    one_drive::assert_holds(&mut o, &m).await;
    let looked = one_drive::signed("The bracket was looked at");
    o.done("model.acknowledge", looked).await;
    let at = kind.at_a_level;
    let s = one_drive::wait(&mut o, "a level", |d| d["phase"] == at).await;
    let closes = raised_by(&s["model"]["acknowledged"]["closes"]);
    assert!(closes.contains(&raised[0]), "{s}");
    o.done("abort", json!({})).await;
    one_drive::wait(&mut o, "the end", |d| d["state"] == "finished").await;
    drop(o);

    // Raised in the other module.
    let bent = single.structure("moved", modal_4x4_moved(), 1.0);
    let mut o = single.service(&bent).await;
    let r = o.done("model.load", single_load).await;
    assert_eq!(r["model"]["history"]["open_holds"], json!([]), "{r}");
    let m = one_drive::start_and_check(&mut o).await;
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    o.done("stop", json!({})).await;
    one_drive::wait(&mut o, "the end", |d| d["state"] == "finished").await;
    drop(o);

    // Met in MIMO Random.
    let (mut c, _) = b.service_and_agent(&same, rows()).await;
    let r = c.ok("mimo_random.model.load", load.clone()).await;
    let raised = raised_by(&r["model"]["history"]["open_holds"]);
    assert_eq!(raised.len(), 1, "{r}");
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    assert_holds(&mut c, &m).await;
    let word = acknowledge(&mut c).await;
    assert!(raised_by(&word["closes"]).contains(&raised[0]), "{word}");
    end_by(&mut c, "abort").await;
    let r = c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    assert_eq!(r["state"].get("setup_hold"), None, "{r}");
    let r = c.ok("mimo_random.model.load", load).await;
    assert_eq!(r["model"]["history"]["open_holds"], json!([]), "{r}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_met_across_mimo_random_and_random() {
    a_hold_is_met_from_the_other_module(&RANDOM).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_met_across_mimo_random_and_mixed_mode() {
    a_hold_is_met_from_the_other_module(&MIXED).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_hold_is_met_across_mimo_random_and_twr() {
    a_hold_is_met_from_the_other_module(&TWR).await;
}

/// A word that must be a person's is recorded under the name typed for it, never the seat's.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_word_without_a_typed_name_is_refused() {
    let b = Bench::new("names");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
    let loud = structure_file(&b.dir, "loud", &louder(plain(), 6.0));
    let (mut c, _) = b.service_and_agent(&loud, rows()).await;
    let no_name = [json!(null), json!("  \t "), json!("-"), json!("\u{200b}")];
    for name in &no_name {
        let mut load = b.load(&hash, "step");
        load["operator"] = name.clone();
        let e = c.refused("mimo_random.model.load", load).await;
        assert_eq!(e["reason"], "no_name", "{name}: {e}");
    }
    let s = c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    let declared = s["model"]["declared_by"]["by"].as_str().unwrap();
    assert!(declared.starts_with("Bench operator at "), "{declared}");
    let m = start_and_check(&mut c).await;
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    for name in &no_name {
        let word = json!({"operator": name, "reason": "The cables were looked at"});
        let e = c.refused("mimo_random.model.acknowledge", word).await;
        assert_eq!(e["reason"], "no_name", "{name}: {e}");
    }
    let s = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(s["model"]["waiting"], "acknowledge", "{s}");
    let word = json!({"operator": "Bench operator", "reason": "The cables were looked at"});
    let s = c.ok("mimo_random.model.acknowledge", word).await;
    let word = &s["model"]["acknowledged"];
    assert_eq!(word["by"], "Bench operator", "{word}");
    assert_ne!(word["seat"].as_str().unwrap(), "", "{word}");
    assert!(word["at_unix"].as_f64().unwrap() > 1.7e9, "{word}");
    end_by(&mut c, "stop").await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_models_folder_is_named_by_its_full_path() {
    let b = Bench::new("relative");
    let original = softening(StandardPlant::Modal4x4.build());
    let same = structure_file(&b.dir, "bracket", &original);
    let hash = b.store(&same).await;
    let mut c = b.service(&same, rows()).await;
    for path in ["a-model-by-half-a-name", "~/Models/Bracket", "../Bracket"] {
        let load = load_from(&b, Path::new(path), &hash, "step");
        for (verb, params) in [
            ("load", load.clone()),
            ("preview", preview_of(&load)),
            ("store", json!({"path": path, "identity": load["identity"]})),
        ] {
            let e = c
                .refused(&format!("mimo_random.model.{verb}"), params)
                .await;
            let words = e["message"].as_str().unwrap();
            assert_eq!(e["reason"], "bad_params", "{verb}: {e}");
            assert!(words.contains("by its full path"), "{verb}: {e}");
        }
    }
}

/// How long and how loud a burst is, is said before it plays, on a station that answers late
/// too, and it is never louder than the test at full level.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test() {
    let b = Bench::new("loudness");
    let mut late = softening(StandardPlant::Modal4x4.build());
    late.transport_delay_samples = (0.2 * FS) as usize;
    let late = structure_file(&b.dir, "late", &late);
    let hash = b.store(&late).await;
    // A test at the level the model was measured at, with an identification as loud as itself.
    let mut quiet = setup();
    for part in ["re", "im"] {
        for v in quiet["reference"][part].as_array_mut().unwrap() {
            *v = json!(v.as_f64().unwrap() * 0.01);
        }
    }
    quiet["identification"]["level_db"] = json!(0);
    let (mut c, _) = b.service_with(&late, rows(), quiet).await;
    let load = b.load(&hash, "step");
    let r = c.ok("mimo_random.model.preview", preview_of(&load)).await;
    let seen = r["preview"]["burst"].clone();
    let r = c.ok("mimo_random.model.load", load).await;
    let said = &r["model"]["burst"];
    assert_eq!(&seen, said, "a preview says the same");
    assert_eq!(said["capped_by"], "test", "{said}");
    let of = |v: &Value| v.as_f64().unwrap();
    for channel in said["channels"].as_array().unwrap() {
        let peaks = (&channel["burst"]["peak"], &channel["test"]["peak"]);
        assert!(of(peaks.0) <= of(peaks.1) * 1.000_001, "{channel}");
    }
    start(&mut c).await;
    c.events.clear();
    let m = check(&mut c).await;
    let played = &m["checks"][0]["exposure"];
    println!("said {} s, played {} s", said["seconds"], played["seconds"]);
    let ratio = of(&played["seconds"]) / of(&said["seconds"]);
    assert!((ratio - 1.0).abs() < 0.02, "{ratio}: {said}, {played}");
    for (k, d) in said["drives"].as_array().unwrap().iter().enumerate() {
        let rms = of(&played["drive_rms_v"][k]) / of(&d["rms"]);
        assert!((rms - 1.0).abs() < 0.1, "drive {k}: {d}, {played}");
        assert!(of(&played["drive_peak_v"][k]) <= 1.02 * of(&d["peak"]));
    }
    // The ledger has what was played, its peaks too.
    let entry = &b.ledger()[0];
    assert_eq!(entry["drive_peak_v"], played["drive_peak_v"], "{entry}");
    let gauges = played["response_rms"].as_array().unwrap();
    let kept = entry["gauge_peaks"].as_array().unwrap();
    assert_eq!(kept.len(), gauges.len(), "{entry}");
    for (k, g) in kept.iter().zip(gauges) {
        assert_eq!((&k["peak"], &k["unit"]), (&g["peak"], &g["unit"]), "{k}");
        assert!(of(&g["peak"]) > 2.0 * of(&g["rms"]), "{g}");
    }
    b.assert_statuses(&c);
}

/// The check after a run on a drifted article keeps its burst beside the model, and the next
/// run starts from that and is still judged by the first measurement too.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_refresh_is_kept_beside_the_model_and_the_next_run_starts_from_it() {
    let b = Bench::new("drift");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
    let mut drifted = plain();
    drifted.modes[MOVED_MODE].f_hz *= 0.9925;
    let drifted = structure_file(&b.dir, "drifted", &drifted);
    let mut c = b.service(&drifted, rows()).await;
    let mut load = b.load(&hash, "step");
    load["check_after"] = json!(true);
    c.ok("mimo_random.model.load", load.clone()).await;
    start_and_check(&mut c).await;
    let end = finish(&mut c).await.end;
    let after = &end["model"]["checks"][1];
    assert_eq!(after["verdict"], "drifted", "{after}");
    assert_eq!(after["against_before"]["verdict"], "current", "{after}");
    let new = &after["renewed"];
    let path = PathBuf::from(new["path"].as_str().expect("a refresh"));
    let header = std::fs::read_to_string(path.join("model.json")).unwrap();
    let header: Value = serde_json::from_str(&header).unwrap();
    assert_eq!(header["provenance"]["parent_model"], hash.as_str());
    assert_eq!(header["provenance"]["made_by"], "refreshed");
    b.assert_statuses(&c);

    c.ok("mimo_random.setup", json!({"setup": setup()})).await;
    let alone = load_from(&b, &path, new["content_hash"].as_str().unwrap(), "step");
    let e = c.refused("mimo_random.model.load", alone).await;
    assert_eq!(e["reason"], "model_is_refresh", "{e}");
    let r = c.ok("mimo_random.model.load", load).await;
    let used = &r["model"]["refresh"]["used"];
    assert_eq!(used["content_hash"], new["content_hash"], "{r}");
    c.events.clear();
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    assert_eq!(check["verdict"], "drifted", "{m}");
    assert_eq!(check["against_refresh"]["verdict"], "current", "{m}");
    assert_eq!(check["against_refresh"]["decides"], true, "{m}");
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    end_by(&mut c, "abort").await;
    b.assert_statuses(&c);
}

/// The rows, and a line of the first gauge that no burst passes under.
fn with_a_kinematic_line() -> Value {
    let mut rows = rows();
    rows[0]["abort"]["accel_g"] = json!(0.001);
    rows
}

/// A burst that a protection ended, or that has its result, leaves its hold whatever is asked
/// for beside it: the run is held between the two on purpose, and the word sent meanwhile. The
/// trip is in the run's end too, for a stop does not outrank it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_beside_a_decided_burst_leaves_its_hold() {
    let plain = || softening(StandardPlant::Modal4x4.build());
    for (what, verb) in [
        ("trip", None),
        ("trip", Some("stop")),
        ("trip", Some("abort")),
        ("result", Some("stop")),
        ("result", Some("abort")),
    ] {
        let title = format!("Many drives {what} beside {verb:?}");
        let b = Bench::new(&format!("beside-{what}-{}", verb.unwrap_or("nothing")));
        let same = structure_file(&b.dir, "bracket", &plain());
        let hash = b.store(&same).await;
        let trip = what == "trip";
        let (structure, table) = if trip {
            (same.clone(), with_a_kinematic_line())
        } else {
            let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
            (moved, rows())
        };
        let mut setup = setup();
        setup["title"] = json!(title);
        let (mut c, _) = b.service_with(&structure, table, setup).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        start(&mut c).await;
        let at = if trip { At::Trip } else { At::Result };
        let gate = verb.map(|_| fault_injection::hold(&title, at, false));
        c.ok("mimo_random.model.check", json!({})).await;
        if let (Some(gate), Some(verb)) = (gate, verb) {
            tokio::task::block_in_place(|| gate.reached());
            c.ok(&format!("mimo_random.{verb}"), json!({})).await;
            drop(gate);
        }
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        let end = &s["end"];
        if trip {
            assert_eq!(end["outcome"], "aborted", "{title}: {s}");
            assert_eq!(end["trip"]["kind"], "kinematic", "{title}: {s}");
        } else {
            let asked = format!("operator_{}", verb.unwrap());
            assert_eq!(end["outcome"], asked, "{title}: {s}");
        }
        let said = end["message"].as_str().unwrap();
        assert!(said.contains("leaves a hold"), "{title}: {s}");
        b.assert_statuses(&c);
        let entries = b.ledger();
        assert_eq!(entries.len(), 1, "{title}: {entries:?}");
        assert_eq!(entries[0]["action"]["kind"], "stopped_for_person");
        if trip {
            assert_eq!(entries[0]["sorting"][0]["pattern"], "limit_reached");
        }
        drop(c);

        let mut c = b.service(&same, rows()).await;
        let r = c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        let open = &r["model"]["history"]["open_holds"];
        assert_eq!(open.as_array().unwrap().len(), 1, "{title}: {r}");
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["earlier_hold"], "{title}: {m}");
        end_by(&mut c, "stop").await;
    }
}

/// Another service has the register when a burst's result holds the run: a stop and an abort
/// end it at once, the end says that only the ledger has the hold, and the hold is written
/// though the other service never lets go of the register.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_is_answered_while_another_service_has_the_register() {
    for verb in ["stop", "abort"] {
        let title = format!("Many drives {verb} while the register is in use");
        let b = Bench::new(&format!("in-use-{verb}"));
        let plain = || softening(StandardPlant::Modal4x4.build());
        let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
        let mut moved = plain();
        moved.modes[MOVED_MODE].f_hz *= 0.95;
        let moved = structure_file(&b.dir, "moved", &moved);
        let mut setup = setup();
        setup["title"] = json!(title);
        let (mut c, _) = b.service_with(&moved, rows(), setup).await;
        c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
        start(&mut c).await;
        let gate = fault_injection::hold(&title, At::Result, false);
        c.ok("mimo_random.model.check", json!({})).await;
        tokio::task::block_in_place(|| gate.reached());
        let other = std::fs::File::open(b.dir.join("model_holds/in-use.lock")).unwrap();
        other.lock().unwrap();
        c.ok(&format!("mimo_random.{verb}"), json!({})).await;
        let began = std::time::Instant::now();
        drop(gate);
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        let took = began.elapsed();
        assert!(took < one_drive::SOON, "{title}: {took:?}");
        one_drive::only_the_ledger_has_it(&s, &title);
        // The run's start is in the register already, and its hold is not.
        let holds = || {
            let text = std::fs::read_to_string(b.registers().pop().unwrap()).unwrap();
            let r: Value = serde_json::from_str(&text).unwrap();
            r["holds"].as_array().unwrap().clone()
        };
        while holds().is_empty() {
            assert!(
                began.elapsed() < one_drive::WRITTEN,
                "{title}: never written"
            );
            c.pump(Duration::from_millis(20)).await;
        }
        assert_eq!(holds()[0]["seq"], 1, "{title}");
        drop(other);
    }
}

/// The service's register alone cannot be written: the run's end says so, and not only the
/// refusal of the next start.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_end_says_that_only_the_register_failed() {
    let b = Bench::new("register-only");
    let plain = || softening(StandardPlant::Modal4x4.build());
    let hash = b.store(&structure_file(&b.dir, "bracket", &plain())).await;
    let mut moved = plain();
    moved.modes[MOVED_MODE].f_hz *= 0.95;
    let moved = structure_file(&b.dir, "moved", &moved);
    let mut c = b.service(&moved, rows()).await;
    c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    b.register_writable(false);
    let m = check(&mut c).await;
    assert_eq!(m["checks"][0]["ledger_seq"], 1, "{m}");
    end_by(&mut c, "stop").await;
    let s = c.ok("mimo_random.status", json!({})).await;
    one_drive::only_the_ledger_has_it(&s, "MIMO Random");
    drop(c);
    let mut c = b.service(&moved, rows()).await;
    let e = c.refused("mimo_random.start", json!({})).await;
    assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
    b.register_writable(true);
}

/// A channel's abort limit cuts a check burst no later into its drive than it cuts the test's
/// own identification.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_abort_limit_cuts_a_burst_as_fast_as_the_tests_own_identification() {
    let b = Bench::new("as-fast");
    let same = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let hash = b.store(&same).await;
    for model in [false, true] {
        let mut c = b.service(&same, with_a_kinematic_line()).await;
        if model {
            c.ok("mimo_random.model.load", b.load(&hash, "step")).await;
            start(&mut c).await;
            c.ok("mimo_random.model.check", json!({})).await;
        } else {
            c.ok("mimo_random.start", json!({})).await;
        }
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(s["end"]["trip"]["kind"], "kinematic", "{s}");
        let log = record_log(&s).await;
        let drives = logged(&log, "to", "sys_id")["frame"].as_f64().unwrap();
        let trip = log.iter().find(|l| l["kind"] == "trip").unwrap();
        let cut = (trip["frame"].as_f64().unwrap() - drives) / FS;
        println!("MIMO Random, model {model}: cut {cut:.4} s in");
        assert!(cut <= 0.25, "{cut} s: {trip}");
        if model {
            assert_eq!(s["model"]["check_seconds"], cut, "{s}");
        }
    }
}

/// A stop or an abort at the first level on the model's drive leaves no hold, and one while a
/// comparison waits for a person leaves the hold there was.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_ends_a_rise_and_a_review() {
    let b = Bench::new("rise");
    let original = softening(StandardPlant::Modal4x4.build());
    let same = structure_file(&b.dir, "bracket", &original);
    let hash = b.store(&same).await;
    let reversed = structure_file(&b.dir, "reversed", &with_gauge_gain(original, 1, -1.0));
    let mut seen = 0;
    for (mode, on, kept) in [("step", &same, false), ("compare", &reversed, true)] {
        for verb in ["stop", "abort"] {
            let mut c = b.service(on, rows()).await;
            c.ok("mimo_random.model.load", b.load(&hash, mode)).await;
            if kept {
                c.ok("mimo_random.start", json!({})).await;
                wait(&mut c, "the hold", |d| {
                    d["model"]["waiting"] == "acknowledge" && d["state"] == "review"
                })
                .await;
            } else {
                start_and_check(&mut c).await;
                wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
            }
            c.ok(&format!("mimo_random.{verb}"), json!({})).await;
            let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
            assert_eq!(end["end"]["outcome"], format!("operator_{verb}"), "{end}");
            let said = end["end"]["message"].as_str().unwrap();
            assert_eq!(said.contains("leaves a hold"), kept, "{said}");
            seen += 1;
            let written = b.ledger();
            assert_eq!(written.len(), seen, "{written:?}");
            let held = written[seen - 1]["action"]["kind"] == "stopped_for_person";
            assert_eq!(held, kept, "{written:?}");
            b.assert_statuses(&c);
        }
    }
}

/// The Model Finder's state that satisfies `pred`, as `c` heard it.
async fn finder_until(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    support::finder::until(c, what, pred).await
}

/// Configure Model Finder on the same channels, arm it and start it, by a person.
async fn finder_started(c: &mut Client) {
    let mut config = support::finder::config();
    // Unpaced, the station runs far ahead of the disk.
    config["record"] = json!({"streams": false});
    c.ok("model_finder.configure", json!({ "config": config }))
        .await;
    c.ok("model_finder.arm", json!({})).await;
    c.ok("model_finder.start", json!({})).await;
}

/// What a Model Finder run held for is on the article and its setup, so a start from a stored
/// model on the same channels meets it, in a later service too, until a person has answered it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_finder_hold_is_met_by_a_start_from_a_stored_model_on_the_same_channels() {
    let b = Bench::new("finder-held");
    let same = softening(StandardPlant::Modal4x4.build());
    let same = structure_file(&b.dir, "bracket", &same);
    let hash = b.store(&same).await;
    let abrupt = support::finder::softening(StandardPlant::Modal4x4.build(), 0.6);
    let abrupt = structure_file(&b.dir, "abrupt", &abrupt);

    let mut f = b.service(&abrupt, rows()).await;
    finder_started(&mut f).await;
    let held = finder_until(&mut f, "the hold", |s| s["state"] == "held").await;
    assert_eq!(held["hold"]["what"], "abrupt", "{}", held["hold"]);
    // It is in the register while the run still waits.
    assert_eq!(b.registers().len(), 1);
    f.ok("model_finder.stop", json!({})).await;
    let end = finder_until(&mut f, "the end", |s| s["state"] == "finished").await;
    let words = end["end"]["message"].as_str().unwrap();
    assert!(words.contains("The hold stays open"), "{words}");

    let load = unsaid(&b, &b.model(), &hash);
    let open = |r: &Value| r["preview"]["ledger"]["open_hold"].clone();
    let (mut p, mut a) = b.service_and_agent(&same, rows()).await;
    let r = p.ok("mimo_random.model.preview", preview_of(&load)).await;
    b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
    let hold = open(&r);
    assert_eq!(hold["test"], "model_finder", "{r}");
    assert_eq!(hold["unit_serial"], "SN 1");
    let why = hold["why"].as_str().unwrap();
    assert!(why.starts_with("the last step was abrupt"), "{why}");
    agent_loads(&mut p, &mut a, &load).await;
    let m = start_and_check(&mut a).await;
    assert_eq!(because(&m), ["earlier_hold"], "{m}");
    let words = m["hold"]["message"].as_str().unwrap();
    assert!(words.contains("the Model Finder run"), "{words}");
    assert_holds(&mut a, &m).await;
    end_by(&mut a, "stop").await;
    b.assert_statuses(&a);

    // A person's word closes it, on a service started since.
    drop((p, a));
    let mut p = b.service(&same, rows()).await;
    p.ok("mimo_random.setup", json!({"setup": setup()})).await;
    p.ok("mimo_random.model.load", load.clone()).await;
    start_and_check(&mut p).await;
    acknowledge(&mut p).await;
    end_by(&mut p, "abort").await;
    let r = p.ok("mimo_random.model.preview", preview_of(&load)).await;
    assert_eq!(open(&r), Value::Null, "{r}");
}

/// Another service that has the register keeps no Model Finder run waiting and takes no hold away:
/// an arm is refused, a hold stands at once and is written after it, a person's word is refused
/// and can be given again, and an abort is answered.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_finder_hold_is_kept_while_another_service_has_the_register() {
    let b = Bench::new("finder-busy");
    let abrupt = support::finder::softening(StandardPlant::Modal4x4.build(), 0.6);
    let abrupt = structure_file(&b.dir, "abrupt", &abrupt);
    let mut f = b.service(&abrupt, rows()).await;
    let taken = || {
        let folder = b.dir.join("model_holds");
        std::fs::create_dir_all(&folder).unwrap();
        let other = std::fs::File::create(folder.join("in-use.lock")).unwrap();
        other.lock().unwrap();
        other
    };
    let word = json!({"action": "continue", "reason": "The bracket was looked at",
                      "operator": "A. Person"});
    for verb in ["release", "abort"] {
        let other = taken();
        let config = json!({"config": support::finder::config()});
        f.ok("model_finder.configure", config).await;
        let e = f.refused("model_finder.arm", json!({})).await;
        assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
        assert!(e.to_string().contains("another service"), "{e}");
        drop(other);

        f.events.clear();
        finder_started(&mut f).await;
        let before = b.registers().len();
        let other = taken();
        let held = finder_until(&mut f, "the hold", |s| s["state"] == "held").await;
        assert_eq!(held["hold"]["what"], "abrupt", "{}", held["hold"]);
        // The run said so before the hold was written, so it did not wait for that.
        assert_eq!(b.registers().len(), before, "{verb}");
        if verb == "release" {
            let e = f.refused("model_finder.release", word.clone()).await;
            assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
            let s = f.ok("model_finder.status", json!({})).await;
            assert_eq!(s["state"], "held", "{s}");
            drop(other);
            f.ok("model_finder.release", word.clone()).await;
        } else {
            f.ok("model_finder.abort", json!({})).await;
            let end = finder_until(&mut f, "the end", |s| s["state"] == "finished").await;
            let words = end["end"]["message"].as_str().unwrap();
            assert!(words.contains("The hold stays open"), "{words}");
            // It is written though the other service never lets go of the register.
            let began = std::time::Instant::now();
            while b.registers().len() == before {
                assert!(began.elapsed() < Duration::from_secs(30), "never written");
                f.pump(Duration::from_millis(20)).await;
            }
            drop(other);
        }
        finder_until(&mut f, "the end", |s| s["state"] == "finished").await;
        f.ok("model_finder.reset", json!({})).await;
    }
    let left = |f: &PathBuf| std::fs::read_to_string(f).unwrap();
    let left: Vec<Value> = (b.registers().iter())
        .map(|f| serde_json::from_str(&left(f)).unwrap())
        .collect();
    let open = left.iter().filter(|r| r["holds"][0]["open"] == true);
    assert_eq!((left.len(), open.count()), (2, 1), "{left:?}");
}

/// The other way: a check of a stored model that held its run holds the next Model Finder run on
/// the same channels before anything is driven, and only a person lets it go on.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stored_models_hold_is_met_by_model_finder_before_it_drives() {
    let b = Bench::new("holds-finder");
    let same = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let hash = b.store(&same).await;
    let raised_on = an_agent_is_held(&b, &moved, &b.model(), &hash).await;

    let (mut p, mut a) = b.service_and_agent(&same, rows()).await;
    for released in [false, true] {
        finder_started(&mut p).await;
        let held = finder_until(&mut p, "the hold", |s| s["state"] == "held").await;
        b.schema.assert_valid(&held, Some("modelFinderStatus"));
        let hold = &held["hold"];
        assert_eq!(hold["what"], "earlier_hold", "{hold}");
        assert_eq!(hold["actions"], json!(["continue"]), "{hold}");
        let why = hold["reasons"][0].as_str().unwrap();
        assert!(why.contains(raised_on.as_str().unwrap()), "{why}");
        assert_eq!(held["exposure"]["driven_s"], 0.0, "{held}");
        if !released {
            p.ok("model_finder.stop", json!({})).await;
            let end = finder_until(&mut p, "the end", |s| s["state"] == "finished").await;
            assert_eq!(end["exposure"]["driven_s"], 0.0, "{end}");
            p.events.clear();
            continue;
        }
        let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back",
                              "stop_on": []});
        p.ok("seat.hand_off", hand_off).await;
        let word = json!({"action": "continue", "reason": "The bracket was looked at", "operator": "A. Person"});
        let e = a.refused("model_finder.release", word.clone()).await;
        assert_eq!(e["reason"], "person_only", "{e}");
        p.ok("seat.take_back", json!({})).await;
        let e = p
            .refused(
                "model_finder.release",
                json!({"action": "end_climb", "reason": "Enough", "operator": "A. Person"}),
            )
            .await;
        assert_eq!(e["reason"], "wrong_state", "{e}");
        // While the register cannot take a person's word the run stays where it is.
        b.register_writable(false);
        let e = p.refused("model_finder.release", word.clone()).await;
        assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
        b.register_writable(true);
        p.events.clear();
        p.ok("model_finder.release", word).await;
        let on = finder_until(&mut p, "the survey", |s| s["part"] == "opening_survey_1").await;
        b.schema.assert_valid(&on, Some("modelFinderStatus"));
        assert_eq!(on["released"][0]["hold"], "earlier_hold", "{on}");
        p.ok("model_finder.abort", json!({})).await;
        finder_until(&mut p, "the end", |s| s["state"] == "finished").await;
    }
    let load = unsaid(&b, &b.model(), &hash);
    let r = p.ok("mimo_random.model.preview", preview_of(&load)).await;
    let open = &r["preview"]["ledger"]["open_hold"];
    assert_eq!(*open, Value::Null, "{r}");
    // The register has the name the person typed, beside the seat's.
    let kept = b.registers();
    let kept = kept.iter().map(|f| std::fs::read_to_string(f).unwrap());
    let kept: String = kept.collect();
    assert!(kept.contains("A. Person at Shell"), "{kept}");

    // Without a place to keep a hold of its own, a run is not armed.
    b.register_writable(false);
    p.ok("model_finder.reset", json!({})).await;
    let e = p.refused("model_finder.arm", json!({})).await;
    assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
}

/// On the simulator with no structure given to it, Model Finder and MIMO Random play the same
/// one, so a model just stored reads Current; with a structure given after the load, the model
/// is refused before anything drives and no hold is raised.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_model_finder_model_of_the_plain_simulator_reads_current_in_mimo_random() {
    let b = Bench::new("finder-plain");
    let given = structure_file(
        &b.dir,
        "bracket",
        &softening(StandardPlant::Modal4x4.build()),
    );
    let select = |plant: Value| json!({"kind": "sim", "simulator": {"plant": plant}});
    let file = select(json!({"path": given.0, "sha256": given.1}));
    let mut c = b.service(&given, rows()).await;
    c.ok("station.select", select(Value::Null)).await;
    finder_started(&mut c).await;
    let end = finder_until(&mut c, "the end", |s| s["state"] == "finished").await;
    assert!(end["model"].is_object(), "{}", end["end"]);
    let of = |k: &str| end["model"][k].as_str().expect(k).to_owned();
    let mut load = b.load(&of("content_hash"), "step");
    load["path"] = json!(of("folder"));
    // The Model Finder setup says nothing of a fixture.
    load["identity"] = support::finder::config()["identity"].clone();

    let mut c = b.service(&given, rows()).await;
    let e = c.refused("mimo_random.model.load", load.clone()).await;
    assert_eq!(e["reason"], "model_other_structure", "{e}");
    assert_eq!(e["detail"]["measured_on"], "modal-4x4", "{e}");
    assert_eq!(e["detail"]["runs_on"], "structure_file", "{e}");
    c.ok("station.select", select(Value::Null)).await;
    c.ok("mimo_random.model.load", load.clone()).await;
    c.ok("station.select", file).await;
    let e = c.refused("mimo_random.start", json!({})).await;
    assert_eq!(e["reason"], "model_other_structure", "{e}");
    assert_eq!(b.registers(), Vec::<PathBuf>::new());

    let mut c = b.service(&given, rows()).await;
    c.ok("station.select", select(Value::Null)).await;
    c.ok("mimo_random.model.load", load).await;
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    let worst = &check["reading"]["worst_third_octave"];
    eprintln!("mimo_random {worst}");
    assert_eq!(check["verdict"], "current", "{check}");
    wait(&mut c, "a level", |d| d["phase"] == "engaged").await;
    end_by(&mut c, "stop").await;
    for register in b.registers() {
        let v: Value = serde_json::from_str(&std::fs::read_to_string(register).unwrap()).unwrap();
        assert_eq!(v["holds"], json!([]), "{v}");
    }
}

/// An article whose resonances fall with level, and that nobody touched, is not read as changed: a
/// check plays at a low level, and compares with the model's survey and not with the louder level
/// the run starts from. The same article with one resonance moved still reads Changed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_check_compares_with_the_survey_and_not_with_the_level_the_run_starts_from() {
    let b = Bench::new("finder-survey");
    let falls = |p: NamedPlant| support::finder::softening(p, 0.05);
    let given = structure_file(&b.dir, "bracket", &falls(StandardPlant::Modal4x4.build()));
    let moved = structure_file(&b.dir, "moved", &falls(modal_4x4_moved()));
    let mut c = b.service(&given, rows()).await;
    finder_started(&mut c).await;
    let over = |s: &Value| s["state"] == "finished" || s["state"] == "held";
    let end = finder_until(&mut c, "the end", over).await;
    assert!(end["model"].is_object(), "{} {}", end["end"], end["hold"]);
    let of = |k: &str| end["model"][k].as_str().expect(k).to_owned();
    // The run's screen and the model name one level by one number, and by one measured value.
    let header = std::fs::read(Path::new(&of("folder")).join("model.json")).unwrap();
    let header: Value = serde_json::from_slice(&header).unwrap();
    let mut named = 0;
    for burst in end["bursts"].as_array().unwrap() {
        let Some(level) = burst["level"].as_u64() else {
            continue;
        };
        let reached = &header["levels"][level as usize]["reached"]["overall_db"];
        let apart = burst["measured_db"].as_f64().unwrap() - reached.as_f64().unwrap();
        assert!(apart.abs() < 0.05, "level {level}: {burst} {reached}");
        named += 1;
    }
    assert_eq!(named + 1, header["levels"].as_array().unwrap().len());
    for (file, mode, is_changed) in [
        (&given, "compare", false),
        (&given, "step", false),
        (&moved, "step", true),
    ] {
        let mut load = b.load(&of("content_hash"), mode);
        load["path"] = json!(of("folder"));
        load["identity"] = support::finder::config()["identity"].clone();
        let mut c = b.service(file, rows()).await;
        c.ok("mimo_random.model.load", load).await;
        let held = c.ok("mimo_random.status", json!({})).await["model"].clone();
        let closing = &held["climb"]["closing"]["state"];
        assert_eq!(closing, &header["climb"]["closing_state"], "{held}");
        assert!(closing.is_string(), "{held}");
        let level = held["level"].clone();
        assert!(level["index"].as_u64() > Some(0), "{level}");
        assert_eq!(level["checked"], 0, "{level}");
        c.ok("mimo_random.start", json!({})).await;
        if mode != "compare" {
            check(&mut c).await;
        }
        let judged = |d: &Value| {
            d["model"]["checks"]
                .as_array()
                .is_some_and(|k| !k.is_empty())
        };
        let s = wait(&mut c, "the reading", judged).await;
        let check = &s["model"]["checks"][0];
        eprintln!("{mode} {is_changed}: {}", check["reading"]);
        let verdict = if is_changed { "changed" } else { "current" };
        assert_eq!(check["verdict"], verdict, "{mode}: {check}");
        c.ok("mimo_random.abort", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        b.assert_statuses(&c);
    }
}
