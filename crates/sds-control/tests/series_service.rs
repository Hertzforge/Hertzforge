//! A test series run by rules, over the protocol on the simulator: a stored model, two
//! signatures and the tests between them, to the end or to the stop that a structure
//! changed between two tests makes; what an agent may ask of it; and what it leaves on
//! disk, through a restart of the service and an edit of its files.

mod support;

use hertzforge_hal_sim::plants::{modal_4x4_moved, NamedPlant, StandardPlant};
use hertzforge_hal_sim::{Discretization, ModalPlant, ModalSoftening, PlantModel};
use hertzforge_sdm::{HermitianStack, C64};
use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::mimo::adapter::{self, AdapterOptions};
use sds_control::seat::Level;
use sds_control::sequence::{Answer, ConfirmProvider, ConfirmStep, Verdict};
use sds_control::series::given::{policy_sha256, Start};
use sds_control::series::{Actor, Runner};
use sds_control::series_record::{held_for_a_test, Opened, SeriesRecord, IN_USE};
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use sds_control::stored_model::fault_injection::{self, At};
use serde_json::{json, Map, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::Duration;
use support::schema::Schema;
use support::{options, plant_row, serve, Client};
use tokio::net::TcpListener;

const LONG: Duration = Duration::from_secs(600);
const AGENT: &str = "Bench agent";
/// Who signs and releases, at the seat claimed as "R. Person".
const PERSON: &str = "Robin Person";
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

/// The setup's reference lowered by `db` from 400 to 430 Hz, at every gauge alike.
fn notched(mut setup: Value, db: f64) -> Value {
    let r = &mut setup["reference"];
    let freqs: Vec<f64> = serde_json::from_value(r["freqs_hz"].clone()).unwrap();
    let packed = HermitianStack::packed_len(4);
    for part in ["re", "im"] {
        for (i, v) in r[part].as_array_mut().unwrap().iter_mut().enumerate() {
            if (400.0..=430.0).contains(&freqs[i / packed]) {
                *v = json!(v.as_f64().unwrap() * 10f64.powf(-db / 10.0));
            }
        }
    }
    setup
}

/// The reference of `setup` at each gauge.
fn issued(setup: &Value) -> Value {
    let r = &setup["reference"];
    let packed = HermitianStack::packed_len(4);
    let re = r["re"].as_array().unwrap();
    let diagonal = |g: usize| (0..g).map(|k| 4 - k).sum::<usize>();
    (0..4)
        .map(|g| {
            json!({"gauge": format!("{}X+", g + 1), "frequency_hz": r["freqs_hz"],
                   "psd": re.iter().skip(diagonal(g)).step_by(packed).collect::<Vec<_>>()})
        })
        .collect()
}

fn policy() -> Value {
    json!({
        "format": "hertzforge-tailoring-policy/2", "by": "A. Engineer", "at": "2026-12-23",
        "basis": "notch agreement 4", "two_people": "not_required",
        "classes": {
            "feasibility": {"state": "not_allowed", "gauges": [],
                            "response_share": 0.7, "drive_share": 0.8},
            "notches": {"state": "without_person", "most": 1, "never": [],
                        "bands": [{"low": 300.0, "high": 600.0, "owner": "A. Engineer",
                                   "limit_channel": null, "deepest_db": 3.0,
                                   "widest_octaves": 0.5, "basis": "agreed"}]},
            "reference": {"state": "not_allowed", "bands": []},
            "reshape": {"state": "not_allowed", "gauges": [], "bands": []},
        },
    })
}

/// The structure with a fifth gauge at `9X+` that reads twice the first.
fn five_gauges() -> ModalPlant {
    let mut p = softening(StandardPlant::Modal4x4.build());
    for m in &mut p.modes {
        m.output_shape.push(2.0 * m.output_shape[0]);
    }
    let drives = p.modes[0].input_shape.len();
    let first: Vec<f64> = p.residual.iter().take(drives).map(|v| 2.0 * v).collect();
    p.residual.extend(first);
    p
}

const RECIPE: &str = "random.within_tolerance";

/// What judges a run: the runs it is asked about fail from `fails` on.
struct Judge {
    asked: AtomicUsize,
    fails: usize,
    /// It is not there, as an analysis service that has not started is not.
    away: Arc<AtomicBool>,
}

impl ConfirmProvider for Judge {
    fn check<'a>(&'a self, step: &'a ConfirmStep) -> Answer<'a, Vec<(&'static str, String)>> {
        Box::pin(async move {
            Ok(if self.away.load(Ordering::SeqCst) {
                vec![(
                    "confirm_provider_unreachable",
                    "The analysis service does not answer.".to_owned(),
                )]
            } else if step.run.is_none() {
                // What a sequence is told of a recipe with no run named: a series' is to come.
                vec![("no_run_to_confirm", "It names no run.".to_owned())]
            } else {
                Vec::new()
            })
        })
    }
    fn knows(&self, name: &str) -> bool {
        name == RECIPE
    }
    fn confirm<'a>(
        &'a self,
        step: &'a ConfirmStep,
        run: Option<&'a str>,
        _: &'a Map<String, Value>,
    ) -> Answer<'a, Verdict> {
        Box::pin(async move {
            assert!(Path::new(run.unwrap()).join("end.json").is_file());
            let passed = self.asked.fetch_add(1, Ordering::SeqCst) < self.fails;
            Ok(Verdict {
                passed,
                summary: String::new(),
                evidence: json!({
                    "seal": "sealed", "verdict": if passed { "pass" } else { "fail" },
                    "limits": "as_recipe", "departures": [],
                    "recipe": {"id": step.name, "version": step.version, "digest": "d"},
                    "counts": {"passed": 1, "failed": 0, "not_judged": 0},
                    "reasons": [], "checks": []}),
            })
        })
    }
}

/// A folder of this test's own.
struct Bench {
    dir: PathBuf,
    schema: Schema,
    structure: (String, String),
    /// The ceiling of a limit channel at a fifth gauge.
    ceiling: Option<f64>,
    /// Seconds of samples a run may be ahead of its record's writer, and that writer's
    /// pause before each write. The simulator here does not wait for the wall clock: it
    /// makes a minute of samples in a second or two, so with the station's own few seconds
    /// whether a sample is lost is the disk's luck. This holds more than a whole run.
    buffer_s: f64,
    write_delay: Duration,
    /// Raised, the simulator's next read of a MIMO Random run fails. With it a run takes a
    /// quarter of its own time.
    fault: Option<Arc<AtomicBool>>,
    /// Nobody answers for the recipes.
    away: Arc<AtomicBool>,
    /// The first gauge's acceleration abort line on the channel table.
    line: Option<f64>,
    /// The highest start the service lets a run go on in, when not the one the rules allow.
    start_limit: Option<Start>,
    /// How long a check may take, when not the service's own time.
    check_limit: Option<Duration>,
    /// The last service, which this does not keep alive.
    svc: std::sync::Mutex<std::sync::Weak<Service>>,
    /// Where the last service listens for a person.
    at: std::sync::Mutex<Option<std::net::SocketAddr>>,
}

impl Bench {
    /// With the prepared folder of a series of `starts.len()` tests.
    async fn new(name: &str, starts: &[&str]) -> Bench {
        let plant = softening(StandardPlant::Modal4x4.build());
        Bench::on(name, starts, &plant, None).await
    }

    async fn on(name: &str, starts: &[&str], plant: &ModalPlant, ceiling: Option<f64>) -> Bench {
        let dir = std::env::temp_dir().join(format!("series-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        std::fs::create_dir_all(&dir).unwrap();
        let structure = structure_file(&dir, "bracket", plant);
        let b = Bench {
            dir,
            schema: Schema::load(),
            structure,
            ceiling,
            buffer_s: 600.0,
            write_delay: Duration::ZERO,
            fault: None,
            away: Arc::default(),
            line: None,
            start_limit: None,
            check_limit: None,
            svc: std::sync::Mutex::default(),
            at: std::sync::Mutex::new(None),
        };
        let hash = b.store().await;
        b.prepare(starts, &hash);
        b
    }

    fn rows(&self) -> Value {
        let mut table = rows();
        table[0]["abort"]["accel_g"] = json!(self.line);
        if self.ceiling.is_some() {
            let mut limit = table[0].clone();
            limit["index"] = json!(9);
            limit["role"] = json!("monitor");
            limit["node"] = json!(9);
            table.as_array_mut().unwrap().push(limit);
        }
        table
    }

    /// The setup of a test: with `review` it rests at its review hold, as a series needs.
    fn setup(&self, review: bool) -> Value {
        let mut s = setup();
        s["identification"]["review"] = json!(review);
        if let Some(c) = self.ceiling {
            s["channels"]["limits"] = json!([{"channel": 9, "ceiling": c, "abort_margin_db": 3}]);
        }
        s
    }

    fn prepared(&self) -> PathBuf {
        self.dir.join("prepared")
    }

    fn write(&self, name: &str, v: &Value) {
        let path = self.prepared().join(name);
        std::fs::create_dir_all(path.parent().unwrap()).unwrap();
        std::fs::write(path, v.to_string()).unwrap();
    }

    fn given(&self) -> Value {
        serde_json::from_str(&std::fs::read_to_string(self.prepared().join("series.json")).unwrap())
            .unwrap()
    }

    /// Give the limit gauge this abort margin, in every setup and the revision made from it.
    /// 3 dB is so near at these frames that a series of it is not signed.
    fn margin(&self, db: f64) {
        let to = |v: &mut Value| v["channels"]["limits"][0]["abort_margin_db"] = json!(db);
        let mut series = self.given();
        for (i, t) in series["tests"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .enumerate()
        {
            to(&mut t["setup"]);
            let name = format!("revisions/{}.json", i + 1);
            let text = std::fs::read_to_string(self.prepared().join(&name)).unwrap();
            let mut revision: Value = serde_json::from_str(&text).unwrap();
            to(&mut revision["setup"]);
            self.write(&name, &revision);
        }
        self.write("series.json", &series);
    }

    /// Give every setup and the revision made from it a title of this test's own, by which a
    /// run is held.
    fn titled(&self, title: &str) {
        let mut series = self.given();
        for (i, t) in series["tests"]
            .as_array_mut()
            .unwrap()
            .iter_mut()
            .enumerate()
        {
            t["setup"]["title"] = json!(title);
            let name = format!("revisions/{}.json", i + 1);
            let text = std::fs::read_to_string(self.prepared().join(&name)).unwrap();
            let mut revision: Value = serde_json::from_str(&text).unwrap();
            revision["setup"]["title"] = json!(title);
            self.write(&name, &revision);
        }
        self.write("series.json", &series);
    }

    /// Every hold in the register, answered or not.
    fn holds(&self) -> Vec<Value> {
        let Ok(files) = std::fs::read_dir(self.dir.join("model_holds")) else {
            return Vec::new();
        };
        files
            .map(|f| f.unwrap().path())
            .filter(|p| p.extension().is_some_and(|e| e == "json"))
            .flat_map(|p| {
                let v: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
                v["holds"].as_array().unwrap().clone()
            })
            .collect()
    }

    /// Who closed holds, as the register keeps them.
    fn answers(&self) -> Vec<Value> {
        let files = std::fs::read_dir(self.dir.join("model_holds")).unwrap();
        files
            .map(|f| f.unwrap().path())
            .filter(|p| p.extension().is_some_and(|e| e == "json"))
            .flat_map(|p| {
                let v: Value = serde_json::from_str(&std::fs::read_to_string(p).unwrap()).unwrap();
                v["answers"].as_array().cloned().unwrap_or_default()
            })
            .collect()
    }

    fn prepare(&self, starts: &[&str], hash: &str) {
        let names: Vec<String> = (1..=starts.len()).map(|n| format!("Life {n}")).collect();
        let setup = self.setup(true);
        self.write(
            "series.json",
            &json!({
                "format": "hertzforge-series-run/1", "name": "Bracket, vertical",
                "series": {
                    "format": "hertzforge-test-series/1", "title": "", "notes": "",
                    "environment": "Life",
                    "policy": {"name": "Agreement 4", "sha256": policy_sha256(&policy())},
                    "tests": names.iter().map(|n| json!({
                        "name": n, "control_law": "each control by itself",
                        "pass_conditions": ["within 3 dB"],
                        "levels": [{"db": 0.0, "duration_s": 12.0}],
                        "specification": {"name": n, "object": n, "revision": "B",
                                          "sha256": format!("{n} B")},
                    })).collect::<Vec<_>>(),
                },
                "policy": policy(), "source": "SIM", "design": "Bracket", "unit": "SN 1",
                "identity": identity("SN 1"), "model": {"stored": {"content_hash": hash}},
                "on_drifted": "step", "on_compared": "person",
                "tests": names.iter().zip(starts).map(|(n, start)| json!({
                    "name": n, "module": "mimo_random", "setup": setup, "start_mode": start,
                    "issued": issued(&setup), "recipes": [{"name": RECIPE, "version": 1}],
                })).collect::<Vec<_>>(),
            }),
        );
        for (i, n) in names.iter().enumerate() {
            self.write(
                &format!("revisions/{}.json", i + 1),
                &json!({
                    "revision": "B-t1", "issued_sha256": format!("{n} B"),
                    "specification_sha256": format!("{n} B-t1"),
                    "derivation_sha256": "derived", "model_hash": hash, "level": 0,
                    "controls": ["1X+", "2X+", "3X+", "4X+"],
                    "control_law": "each control by itself",
                    "changes": [{"class": "notches", "start_hz": 399.0, "stop_hz": 431.0,
                                 "depth_db": 2.0}],
                    "outside": [], "setup": notched(setup.clone(), 2.0),
                }),
            );
        }
    }

    /// A service on the structure, a person at its seat, and an agent beside them.
    async fn service(&self, fails: usize) -> (Client, Client) {
        let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        )));
        // A heartbeat no computer that is held up lasts out: these tests are of a series.
        let mut o = options(scanner, 0.0, LONG, Duration::from_secs(60));
        o.mimo_driver = None;
        o.data_root = self.dir.clone();
        o.record.stream_buffer_s = self.buffer_s;
        o.record.write_delay = self.write_delay;
        if self.fault.is_some() {
            let mut a = AdapterOptions::local(&o.data_root, o.scanner.clone());
            a.capture_root = o.capture_root.clone();
            a.record = o.record.clone();
            a.sim_speed = 4.0;
            a.sim_fault = self.fault.clone();
            o.mimo_driver = Some(adapter::factory(a));
        }
        let svc = Service::with_options(o);
        svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
        svc.set_confirm_provider(Arc::new(Judge {
            asked: AtomicUsize::new(0),
            fails,
            away: self.away.clone(),
        }));
        if let Some(most) = self.check_limit {
            svc.set_series_check_limit(most);
        }
        if let Some(most) = self.start_limit {
            svc.set_series_start_limit(most);
        }
        *self.svc.lock().unwrap() = Arc::downgrade(&svc);
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let agents = listener.local_addr().unwrap();
        tokio::spawn(server::serve_as_agent(
            listener,
            svc.clone(),
            AgentClient::for_tests(AGENT, Level::Run),
        ));
        let a = Client::connect(agents).await;
        let at = serve(svc).await;
        *self.at.lock().unwrap() = Some(at);
        let mut c = Client::connect(at).await;
        c.ok("session.claim", json!({"name": "R. Person"})).await;
        select(&mut c, &self.structure).await;
        let rev = c.ok("channels.get", json!({})).await["revision"].clone();
        c.ok(
            "channels.set",
            json!({"revision": rev, "channels": self.rows()}),
        )
        .await;
        (c, a)
    }

    /// A service that also has a hardware station nobody has.
    async fn hardware(&self) -> Client {
        use hertzforge_hal::{DiscoveredChannel, DiscoveredDevice};
        let device = |id: &str, slot, inputs: usize, outputs: usize| {
            let mut d = DiscoveredDevice::new(id, "test module");
            d.serial = format!("T-{id}");
            d.parent = (slot > 0).then(|| "Bench".into());
            d.slot = (slot > 0).then_some(slot);
            let channel = |k: usize, kind: &str| {
                DiscoveredChannel::new(format!("{id}/{kind}{k}"), format!("{kind}{k}"))
            };
            d.inputs = (0..inputs).map(|k| channel(k, "ai")).collect();
            d.outputs = (0..outputs).map(|k| channel(k, "ao")).collect();
            d
        };
        let scanner = FixedScanner(Ok(vec![
            device("Bench", 0, 0, 0),
            device("BenchIn", 1, 4, 0),
            device("BenchOut", 2, 0, 4),
        ]));
        let mut o = options(scanner, 0.0, LONG, Duration::from_secs(5));
        o.data_root = self.dir.clone();
        let mut c = Client::connect(serve(Service::with_options(o)).await).await;
        c.ok("session.claim", json!({"name": "R. Person"})).await;
        select(&mut c, &self.structure).await;
        let rev = c.ok("channels.get", json!({})).await["revision"].clone();
        let table = json!({"revision": rev, "channels": self.rows()});
        c.ok("channels.set", table).await;
        c
    }

    /// Identify, store the model at the first level and stop. Answers its hash.
    async fn store(&self) -> String {
        std::fs::create_dir_all(self.prepared()).unwrap();
        let (mut c, _) = self.service(0).await;
        c.ok("mimo_random.setup", json!({"setup": self.setup(false)}))
            .await;
        c.ok("mimo_random.start", json!({})).await;
        run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
        let r = c
            .ok(
                "mimo_random.model.store",
                json!({"path": self.prepared().join("model"), "identity": identity("SN 1")}),
            )
            .await;
        c.ok("mimo_random.stop", json!({})).await;
        run_until(&mut c, "the end", |d| d["state"] == "finished").await;
        r["model"]["content_hash"].as_str().unwrap().to_owned()
    }

    async fn load(&self, c: &mut Client) -> Value {
        let s = c.ok("series.load", json!({"path": self.prepared()})).await;
        self.schema.assert_valid(&s, Some("seriesStatus"));
        s
    }

    fn folder(&self, status: &Value) -> PathBuf {
        self.dir
            .join("series")
            .join(status["folder"].as_str().unwrap())
    }

    fn ledger(&self) -> Vec<Value> {
        let text = std::fs::read_to_string(self.prepared().join("model.ledger.json")).unwrap();
        let v: Value = serde_json::from_str(&text).unwrap();
        v["entries"].as_array().unwrap().clone()
    }

    fn assert_events(&self, c: &Client) {
        let all = c.of_topic("series.changed");
        assert!(!all.is_empty());
        for e in all {
            self.schema.assert_valid(&e.msg, None);
        }
    }
}

impl Drop for Bench {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

async fn select(c: &mut Client, structure: &(String, String)) {
    let to = json!({"kind": "sim", "simulator": {"plant": {"path": structure.0,
                                                            "sha256": structure.1}}});
    once_free(c, "station.select", to).await;
}

async fn set_rows(c: &mut Client, rows: Value) {
    let table = c.ok("channels.get", json!({})).await;
    let to = json!({"revision": table["revision"], "channels": rows});
    once_free(c, "channels.set", to).await;
}

async fn once_free(c: &mut Client, method: &str, to: Value) {
    // A series that has just stopped keeps the station until what it did has wound up. How long
    // that is belongs to the computer: only a service that never lets go fails here.
    let start = std::time::Instant::now();
    loop {
        let r = c.call(method, to.clone()).await;
        let Some(e) = r.get("error") else { return };
        let winding_up = e["reason"] == "series_running" && start.elapsed() < LONG;
        assert!(winding_up, "{method} failed: {e}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

async fn run_until(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| {
            e.topic() == "mimo_random.status" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

/// The series' status once nothing of it is under way.
async fn rests(c: &mut Client) -> Value {
    loop {
        let s = c.ok("series.status", json!({})).await;
        if s["state"] != "running" {
            return s;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
}

/// The run waits for a person to do `what`. Asked for: the events of a run before it say so too.
async fn run_waits(c: &mut Client, what: &str) {
    for _ in 0..600 {
        let s = c.ok("mimo_random.status", json!({})).await;
        if s["model"]["waiting"] == what {
            return;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    panic!("the run never waited to {what}");
}

async fn sign(c: &mut Client, status: &Value, more: Value) {
    let mut p = json!({"digest": status["to_sign"]["digest"], "operator": PERSON});
    if let Some(m) = more.as_object() {
        p.as_object_mut().unwrap().extend(m.clone());
    }
    c.ok("series.sign", p).await;
}

/// Signed with nothing said of the setup.
async fn sign_only(c: &mut Client, status: &Value) {
    let p = json!({"digest": status["to_sign"]["digest"], "operator": PERSON});
    c.ok("series.sign", p).await;
}

/// Loaded, signed and tailored, and the exact tests signed: it runs.
async fn under_way(b: &Bench, c: &mut Client) {
    let s = b.load(c).await;
    sign(c, &s, json!({})).await;
    c.ok("series.start", json!({})).await;
    let s = rests(c).await;
    assert_eq!(s["state"], "waiting_for_signature", "{s}");
    let untouched = json!({"untouched": {"reason": "Nothing was moved since the survey"}});
    sign(c, &s, untouched).await;
}

/// A series' folder once the service has written the last of it. The status says that a series
/// rests a moment before that, and takes no word to put it down until then.
async fn written(c: &mut Client, folder: &Path) -> Opened {
    let until = std::time::Instant::now() + Duration::from_secs(60);
    loop {
        let s = c.ok("series.status", json!({})).await;
        if s["takes"].as_array().unwrap().iter().any(|t| t == "unload") {
            return SeriesRecord::look(folder).unwrap_or_else(|e| panic!("{e:?}"));
        }
        assert!(std::time::Instant::now() < until, "{s}");
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

async fn entries(c: &mut Client) -> Vec<Value> {
    c.ok("series.record", json!({})).await["entries"]
        .as_array()
        .unwrap()
        .clone()
}

fn kinds(ledger: &[Value]) -> Vec<(&str, &str)> {
    ledger
        .iter()
        .map(|e| (e["kind"].as_str().unwrap(), e["verdict"].as_str().unwrap()))
        .collect()
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn two_signed_tests_run_to_the_end_with_no_person_after_the_second_signature() {
    let b = Bench::new("whole", &["at_level", "step"]).await;
    let (mut c, mut a) = b.service(9).await;
    under_way(&b, &mut c).await;

    // Nobody else drives the station meanwhile, and anybody may read.
    run_until(&mut c, "the first run", |d| d["state"] == "running").await;
    for method in [
        "mimo_random.start",
        "mimo_random.setup",
        "random.configure",
        "channels.set",
        "station.select",
        "sequence.load",
    ] {
        let e = c.refused(method, json!({})).await;
        assert_eq!(e["reason"], "series_running", "{method}: {e}");
        let said = e["message"].as_str().unwrap();
        assert!(said.contains("a test series has the station"), "{said}");
        assert!(!said.contains(method), "{said}");
    }
    let e = c
        .refused("series.load", json!({"path": b.prepared()}))
        .await;
    assert_eq!(e["reason"], "series_running", "{e}");
    let seen = a.ok("series.status", json!({})).await;
    assert_eq!(seen["runs"]["of"], 2);
    // What a screen needs to say how long is left.
    let levels = seen["tests"][0]["levels"].as_array().unwrap();
    assert_eq!(levels.last().unwrap()[0], 0.0, "{seen}");
    assert!(levels.iter().all(|l| l[1].as_f64().unwrap() > 0.0));
    assert!(seen["check_s"].as_f64().unwrap() > 1.0);

    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    assert_eq!(s["runs"], json!({"done": 2, "of": 2}));
    assert_eq!(s["stops"], 0);
    b.schema.assert_valid(&s, Some("seriesStatus"));
    b.assert_events(&c);
    assert_eq!(
        kinds(&b.ledger()),
        [
            ("before_test", "current"),
            ("after_test", "current"),
            ("before_test", "current"),
            ("after_test", "current")
        ]
    );

    // Every decision is told with its rule, and a person made four of them.
    let record = entries(&mut c).await;
    let people = record.iter().filter(|e| e["by"] != "rules").count();
    assert_eq!(
        people, 4,
        "two signatures, a start and a word of the setup: {record:?}"
    );
    assert!(record.iter().all(|e| e["rule"].is_string()));

    // The prediction gives the drives the run itself worked out from the same model, and
    // each control 6 dB under its abort line.
    let kept = record.iter().find(|e| e["rule"] == "tailored_inside");
    let predicted = &kept.unwrap()["saw"]["prediction"];
    let shares = |what: &str| -> Vec<f64> {
        let rows = predicted[what].as_array().unwrap();
        rows.iter().map(|r| r["share"].as_f64().unwrap()).collect()
    };
    let run = c.ok("mimo_random.status", json!({})).await;
    let own = run["prediction"]["drive_rms_v"].as_array().unwrap().clone();
    assert_eq!(shares("drives").len(), own.len(), "{kept:?}");
    for (share, own) in shares("drives").iter().zip(own) {
        assert!(
            (share * 5.0 - own.as_f64().unwrap()).abs() < 1e-3,
            "{share} {own}"
        );
    }
    assert_eq!(shares("responses").len(), 4);
    for share in shares("responses") {
        assert!((share - 10f64.powf(-0.3)).abs() < 1e-6, "{share}");
    }

    // The first started at level from the model and the second at its first step.
    let runs: Vec<&Value> = record
        .iter()
        .filter(|e| e["saw"]["folder"].is_string())
        .collect();
    assert_eq!(runs.len(), 2, "{record:?}");
    for (run, start) in runs.iter().zip(["-6.0 dB", "-12.0 dB"]) {
        let folder = Path::new(run["saw"]["folder"].as_str().unwrap());
        let log = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
        assert!(log.contains(&format!("ramping to {start}")), "{log}");
        assert!(log.contains("series Bracket, vertical"), "{log}");
    }

    // The same is in its folder, and the folder reads back whole.
    let folder = b.folder(&s);
    let opened = written(&mut c, &folder).await;
    assert_eq!(opened.prepared, b.prepared());
    let text = std::fs::read_to_string(folder.join("record.jsonl")).unwrap();
    let lines: Vec<Value> = text
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    assert_eq!(lines[0]["data"]["source"], "SIM");
    let told: Vec<Value> = lines
        .iter()
        .filter_map(|l| l["data"]["decisions"].as_array())
        .flatten()
        .cloned()
        .collect();
    assert_eq!(told, record);
    let states = std::fs::read_dir(&folder)
        .unwrap()
        .filter(|f| {
            let name = f.as_ref().unwrap().file_name();
            name.to_string_lossy().starts_with("state-")
        })
        .count();
    assert_eq!(states, 1);
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_structure_changed_between_the_tests_stops_the_series_at_the_check() {
    let b = Bench::new("moved", &["step", "step"]).await;
    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let (mut c, _a) = b.service(0).await;
    under_way(&b, &mut c).await;
    // The first test's recipe fails it, so a person comes to the article.
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "stopped", "{s}");
    assert_eq!(s["stop"]["rule"], "run_recipe", "{s}");
    select(&mut c, &moved).await;
    c.ok(
        "series.release",
        json!({"choice": "go_on", "reason": "The gauge was read again", "operator": PERSON,
               "untouched": {"reason": "Nothing was moved"}}),
    )
    .await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "stopped", "{s}");
    assert_eq!(s["stop"]["rule"], "before_changed", "{s}");
    assert_eq!(s["stop"]["test"], "Life 2");
    let why = s["stop"]["why"][0].as_str().unwrap();
    assert!(
        why.starts_with("The check read Changed: the response differs from the model's by "),
        "{why}"
    );
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(
        run["model"]["waiting"], "acknowledge",
        "the run is held: {run}"
    );

    // Accepting it has one form in a series, and the run is told by the service.
    let e = c
        .refused("mimo_random.model.acknowledge", json!({"reason": "x"}))
        .await;
    assert_eq!(e["reason"], "series_running", "{e}");
    let go = json!({"choice": "go_on", "reason": "The mode moved as expected",
                    "operator": PERSON});
    c.ok("series.release", go).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "run_recipe", "{s}");
    let ledger = b.ledger();
    assert_eq!(
        kinds(&ledger),
        [
            ("before_test", "current"),
            ("after_test", "current"),
            ("before_test", "changed"),
            ("before_test", "changed"),
            ("after_test", "changed")
        ]
    );
    let accepted = &ledger[3]["action"];
    assert_eq!(accepted["kind"], "accepted_by_person", "{accepted}");
    b.schema.assert_valid(&s, Some("seriesStatus"));
    b.assert_events(&c);
}

/// The channel table protects the article and is signed. Changed while the series is stopped, it
/// takes both signatures back, and putting it back does not bring them back.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_channel_table_changed_after_the_signatures_takes_them_back() {
    let mut b = Bench::new("table", &["step", "step"]).await;
    b.line = Some(400.0);
    let (mut c, _a) = b.service(0).await;
    let s = b.load(&mut c).await;
    let shown = s["to_sign"]["sheet"]["table"].to_string();
    assert!(
        shown.contains("1X+ (channel 1): ends a run over acceleration 400 g")
            && shown.contains("2X+ (channel 2): no abort line"),
        "{shown}"
    );
    let first = s["to_sign"]["digest"].clone();
    let table = |line: Option<f64>, over: bool| {
        let mut r = rows();
        r[0]["abort"]["accel_g"] = json!(line);
        if over {
            (r[0]["node"], r[1]["node"]) = (json!(2), json!(1));
        }
        r
    };
    // Before the first signature another table is another digest.
    set_rows(&mut c, table(Some(500.0), false)).await;
    let old = json!({"digest": first, "operator": PERSON});
    let e = c.refused("series.sign", old).await;
    assert_eq!(e["reason"], "not_what_is_signed", "{e}");
    set_rows(&mut c, table(Some(400.0), false)).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "run_recipe", "{s}");
    let ran = c.ok("mimo_random.status", json!({})).await["run_id"].clone();

    // The line is taken off, then another gauge is changed over with it off, then all is as signed.
    set_rows(&mut c, table(None, false)).await;
    let s = c.ok("series.status", json!({})).await;
    b.schema.assert_valid(&s, Some("seriesStatus"));
    let void = |s: &Value| {
        let all = s["signatures"].as_array().unwrap().iter();
        all.map(|s| s["void"].as_bool().unwrap())
            .collect::<Vec<_>>()
    };
    assert_eq!(void(&s), [true, true], "{s}");
    let why = s["stop"]["why"].to_string();
    assert!(
        why.contains("its acceleration abort line was 400 g and is none"),
        "{why}"
    );
    set_rows(&mut c, table(Some(400.0), false)).await;
    let record = entries(&mut c).await;
    let said: Vec<&str> = record
        .iter()
        .filter(|e| e["rule"] == "table_changed")
        .map(|e| e["did"].as_str().unwrap())
        .collect();
    assert_eq!(said.len(), 1, "{said:?}");
    let go = json!({"choice": "go_on", "reason": "The gauge was read again", "operator": PERSON});
    c.ok("series.release", go).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "unsigned", "{s}");
    let now = c.ok("mimo_random.status", json!({})).await["run_id"].clone();
    assert_eq!(ran, now, "nothing is driven before it is signed again");

    // With two gauges changed over the test would drive each level at the other's place.
    set_rows(&mut c, table(Some(400.0), true)).await;
    let s = c.ok("series.status", json!({})).await;
    let ahead = s["to_sign"]["would_stop"].to_string();
    assert!(ahead.contains("issued_not_the_reference"), "{ahead}");
    set_rows(&mut c, table(Some(400.0), false)).await;
    let s = c.ok("series.status", json!({})).await;
    sign_only(&mut c, &s).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "waiting_for_signature", "{s}");
    let again = c.ok("mimo_random.status", json!({})).await["run_id"].clone();
    assert_eq!(ran, again);
    sign_only(&mut c, &s).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["test"], "Life 2", "{s}");
    let last = c.ok("mimo_random.status", json!({})).await["run_id"].clone();
    assert_ne!(ran, last, "signed again, Life 2 ran");
    b.assert_events(&c);
}

/// A trip in the check burst of a series leaves its hold, whoever asked for a stop beside it, and
/// the next series on that setup cannot be signed until a person has answered it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_trip_in_a_series_check_burst_leaves_a_hold_the_next_series_meets() {
    let mut b = Bench::new("burst-trip", &["step"]).await;
    b.line = Some(0.001);
    b.titled("Series trip in the burst");
    let (mut c, mut a) = b.service(9).await;
    let gate = fault_injection::hold("Series trip in the burst", At::Trip, false);
    under_way(&b, &mut c).await;
    tokio::task::block_in_place(|| gate.reached());
    a.ok("series.stop", json!({})).await;
    drop(gate);
    let s = rests(&mut c).await;
    b.schema.assert_valid(&s, Some("seriesStatus"));
    assert_eq!(s["stop"]["rule"], "before_setup_fault", "{s}");
    let why = s["stop"]["why"].to_string();
    assert!(
        why.contains("Kinematic abort") && why.contains("also asked for a stop"),
        "{s}"
    );
    assert_eq!(s["stop"]["asked_by"], Value::Null, "{s}");
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["end"]["outcome"], "aborted", "{run}");
    let holds = b.holds();
    assert!(holds.len() == 1 && holds[0]["open"] == true, "{holds:?}");
    assert_eq!(
        b.ledger().last().unwrap()["action"]["kind"],
        "stopped_for_person"
    );
    let end = json!({"choice": "end", "reason": "The gauge is looked at", "operator": PERSON});
    let s = c.ok("series.release", end).await;
    let outcome = s["outcome"].as_str().unwrap();
    assert!(
        outcome.contains("A protection of the article ended"),
        "{outcome}"
    );

    // On a table without the line: the hold is of the setup, not of what tripped.
    set_rows(&mut c, rows()).await;
    let s = b.load(&mut c).await;
    let ahead = &s["to_sign"]["would_stop"];
    assert_eq!(ahead[0]["reason"], "open_hold", "{ahead}");
    // Compare is the mode the screen comes up in, and it answers no hold.
    let words = ahead[0]["message"].as_str().unwrap();
    assert!(words.contains("in the mode Step"), "{words}");
    let sign = json!({"digest": s["to_sign"]["digest"], "operator": PERSON});
    let e = c.refused("series.sign", sign).await;
    assert_eq!(e["reason"], "would_stop", "{e}");
}

/// A test that changed the article leaves a hold, found by the check after it, and the next series
/// on that setup waits for a person who answers it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_article_its_own_test_changed_is_held_for_a_person() {
    let b = Bench::new("worn", &["step"]).await;
    // It softens under the test and stays soft for longer than the check after it takes.
    let mut worn = softening(StandardPlant::Modal4x4.build());
    let s = worn.softening.as_mut().unwrap();
    (s.fraction, s.smoothing) = (0.1, 0.02);
    let worn = structure_file(&b.dir, "worn", &worn);
    let (mut c, _a) = b.service(9).await;
    select(&mut c, &worn).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "after_changed_during", "{s}");
    let last = b.ledger().last().unwrap().clone();
    assert_eq!(
        (&last["kind"], &last["verdict"]),
        (&json!("after_test"), &json!("changed"))
    );
    let holds = b.holds();
    assert!(holds.len() == 1 && holds[0]["open"] == true, "{holds:?}");
    // Going on takes the series to its end, and leaves the hold to whoever tests next.
    let go_on = json!({"choice": "go_on", "reason": "It is looked at", "operator": PERSON});
    c.ok("series.release", go_on).await;
    let s = b.load(&mut c).await;
    let ahead = &s["to_sign"]["would_stop"];
    assert_eq!(ahead[0]["reason"], "open_hold", "{ahead}");
}

/// A reading that holds is what the series stops for, also when somebody stops it as it is read.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_as_the_check_is_read_does_not_hide_the_reading() {
    for method in ["series.stop", "mimo_random.stop"] {
        let title = format!("Series read beside {method}");
        let b = Bench::new(&format!("read-{}", method.len()), &["step"]).await;
        b.titled(&title);
        let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
        let (mut c, mut a) = b.service(9).await;
        select(&mut c, &moved).await;
        let gate = fault_injection::hold(&title, At::Result, false);
        under_way(&b, &mut c).await;
        tokio::task::block_in_place(|| gate.reached());
        // Anybody may stop the series. The run's own stop is for whoever is in control.
        let who = if method == "series.stop" {
            &mut a
        } else {
            &mut c
        };
        who.ok(method, json!({})).await;
        drop(gate);
        let s = rests(&mut c).await;
        assert_eq!(s["stop"]["rule"], "before_changed", "{method}: {s}");
        assert_eq!(
            s["stop"]["saw"]["entry"]["verdict"], "changed",
            "{method}: {s}"
        );
        assert_eq!(b.holds().len(), 1, "{method}");
    }
}

/// A release writes down what it is about to do before it does it: with a record that cannot be
/// written nothing is done to the held run, and a release that fails later says what was done.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_release_refused_did_nothing_or_says_what_it_did() {
    let (b, mut c, _a) = held_at_a_change("order").await;
    let s = c.ok("series.status", json!({})).await;
    // The folder's files, and so the state that a save writes first. The record itself is open.
    let record = b.folder(&s);
    let run = c.ok("mimo_random.status", json!({})).await;
    let had = entries(&mut c).await.len();
    let go = json!({"choice": "go_on", "reason": "The bolt is the new one", "operator": PERSON});
    let end = json!({"choice": "end", "reason": "Not today", "operator": PERSON});
    for release in [go.clone(), again(), end] {
        held_for_a_test::hold(&record, u32::MAX);
        let e = c.refused("series.release", release.clone()).await;
        held_for_a_test::hold(&record, 0);
        assert_eq!(e["reason"], "record_not_written", "{release}: {e}");
        let now = c.ok("mimo_random.status", json!({})).await;
        assert_eq!(
            (&now["run_id"], &now["state"], &now["model"]["waiting"]),
            (&run["run_id"], &json!("review"), &json!("acknowledge")),
            "{release}: {now}"
        );
        assert_eq!(b.holds()[0]["open"], true, "{release}");
        assert_eq!(entries(&mut c).await.len(), had, "{release}");
    }
    // Carried out, it is a person's typed name that closes the hold, with the seat beside it.
    c.ok("series.release", go).await;
    rests(&mut c).await;
    let hold = &b.holds()[0];
    assert_eq!(hold["open"], false, "{hold}");
    let by = b.answers()[0]["by"].as_str().unwrap().to_owned();
    assert!(by.contains(PERSON) && by.contains("R. Person"), "{by}");
    let record = entries(&mut c).await;
    let given = record
        .iter()
        .position(|e| e["rule"] == "release_given")
        .unwrap();
    let done = record.iter().position(|e| e["rule"] == "released").unwrap();
    assert!(given < done, "{record:?}");
    assert_eq!(record[done]["by"], json!({"person": PERSON}));
    assert_eq!(record[done]["seat"], "R. Person");
    let ledger = b.ledger();
    let accepted = ledger
        .iter()
        .find(|e| e["action"]["kind"] == "accepted_by_person")
        .unwrap();
    assert!(accepted.to_string().contains(PERSON), "{accepted}");
}

/// While another service has the register of holds, a stop still ends the held run at once, its
/// hold is not lost and the next series meets it, and a release that would answer a hold is
/// refused with nothing done, to be given again.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_register_in_use_loses_no_hold_and_keeps_no_stop_waiting() {
    let in_use = |b: &Bench| {
        let other = std::fs::File::open(b.dir.join("model_holds/in-use.lock")).unwrap();
        other.lock().unwrap();
        other
    };
    let title = "Series beside a register in use";
    let b = Bench::new("in-use-stop", &["step"]).await;
    b.titled(title);
    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let (mut c, mut a) = b.service(9).await;
    select(&mut c, &moved).await;
    let gate = fault_injection::hold(title, At::Result, false);
    under_way(&b, &mut c).await;
    tokio::task::block_in_place(|| gate.reached());
    let other = in_use(&b);
    let from = std::time::Instant::now();
    a.ok("series.stop", json!({})).await;
    let answered = from.elapsed();
    drop(gate);
    let from = std::time::Instant::now();
    run_until(&mut c, "the end", |d| d["state"] == "finished").await;
    let ended = from.elapsed();
    println!("answered {answered:?}, ended {ended:?}");
    assert!(answered < Duration::from_millis(250), "{answered:?}");
    // The hold's own thread waits two seconds for the register.
    assert!(ended < Duration::from_millis(1500), "{ended:?}");
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "before_changed", "{s}");
    let end = json!({"choice": "end", "reason": "Not today", "operator": PERSON});
    c.ok("series.release", end).await;
    let s = b.load(&mut c).await;
    let ahead = &s["to_sign"]["would_stop"];
    assert_eq!(ahead[0]["reason"], "open_hold", "{ahead}");
    drop(other);
    let from = std::time::Instant::now();
    while b.holds().is_empty() {
        assert!(from.elapsed() < Duration::from_secs(30), "never written");
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    assert_eq!(b.holds()[0]["open"], true);

    let (b, mut c, _a) = held_at_a_change("in-use-release").await;
    let go = json!({"choice": "go_on", "reason": "The bolt is the new one", "operator": PERSON});
    let other = in_use(&b);
    let e = c.refused("series.release", go.clone()).await;
    assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");
    let said = e["message"].as_str().unwrap();
    assert!(
        said.contains("another service is using it") && said.contains("Nothing was done"),
        "{said}"
    );
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["model"]["waiting"], "acknowledge", "{run}");
    assert_eq!(b.holds()[0]["open"], true);
    drop(other);
    c.ok("series.release", go).await;
    rests(&mut c).await;
    assert_eq!(b.holds()[0]["open"], false);
}

/// One live service has a series. One that has put it down or died does not keep it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_another_live_service_has_loaded_is_not_taken_up() {
    let b = Bench::new("two-services", &["step"]).await;
    let (mut c, _a) = b.service(9).await;
    let s = b.load(&mut c).await;
    let resume = json!({"resume": s["folder"]});
    let record = std::fs::read_to_string(b.folder(&s).join("record.jsonl")).unwrap();
    let (mut other, _b) = b.service(9).await;
    let e = other.refused("series.load", resume.clone()).await;
    assert_eq!(e["reason"], "series_in_use", "{e}");
    let now = std::fs::read_to_string(b.folder(&s).join("record.jsonl")).unwrap();
    assert_eq!(record, now, "nothing was written by the one refused");
    // The same service may take its own up again.
    c.ok("series.load", resume.clone()).await;
    let down = json!({"operator": PERSON, "reason": "It goes on at the other one"});
    c.ok("series.unload", down).await;
    other.ok("series.load", resume.clone()).await;
    let e = c.refused("series.load", resume).await;
    assert_eq!(e["reason"], "series_in_use", "{e}");
}

/// Every file of the series' folder, held as a copy made by the system holds it on Windows.
#[cfg(windows)]
fn held_files(folder: &Path) -> Vec<std::fs::File> {
    use std::os::windows::fs::OpenOptionsExt;
    const FILE_SHARE_READ: u32 = 1;
    let files = std::fs::read_dir(folder)
        .unwrap()
        .map(|e| e.unwrap().path());
    let files = files.filter(|p| p.extension().is_some_and(|e| e == "json" || e == "jsonl"));
    files
        .filter_map(|p| {
            let mut o = std::fs::OpenOptions::new();
            o.read(true).share_mode(FILE_SHARE_READ).open(p).ok()
        })
        .collect()
}

/// Time from a stop to a run whose drive is at zero, with every file of the series' folder held
/// by another program or free.
async fn stop_to_zero(held: bool) -> (Duration, Duration) {
    let mut b = Bench::new(if held { "stop-held" } else { "stop-free" }, &["step"]).await;
    b.fault = Some(Arc::default());
    let (mut c, mut a) = b.service(9).await;
    under_way(&b, &mut c).await;
    run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let folder = b.folder(&c.ok("series.status", json!({})).await);
    if held {
        held_for_a_test::hold(&folder, u32::MAX);
    }
    #[cfg(windows)]
    let really = if held {
        held_files(&folder)
    } else {
        Vec::new()
    };
    let from = std::time::Instant::now();
    a.ok("series.stop", json!({})).await;
    let answered = from.elapsed();
    // Read, not waited for: a seat claimed and the status are answered meanwhile too.
    loop {
        let st = c.ok("mimo_random.status", json!({})).await;
        if st["state"] == "finished" {
            break;
        }
        tokio::time::sleep(Duration::from_millis(5)).await;
    }
    let zero = from.elapsed();
    held_for_a_test::hold(&folder, 0);
    #[cfg(windows)]
    drop(really);
    rests(&mut c).await;
    (answered, zero)
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_reaches_the_run_whatever_holds_the_record() {
    let (free, free_zero) = stop_to_zero(false).await;
    let (held, held_zero) = stop_to_zero(true).await;
    println!(
        "answered {free:?} free, {held:?} held; at zero {free_zero:?} free, {held_zero:?} held"
    );
    assert!(held < Duration::from_millis(250), "{held:?}");
    assert!(
        held_zero < free_zero + Duration::from_millis(300),
        "{free_zero:?} {held_zero:?}"
    );
}

/// A check whose reading does not come ends its run in a time that is known.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_check_that_is_not_read_in_its_time_is_ended() {
    let mut b = Bench::new("slow", &["step"]).await;
    b.fault = Some(Arc::default());
    b.check_limit = Some(Duration::from_secs(1));
    let (mut c, _a) = b.service(9).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "before_failed", "{s}");
    let why = s["stop"]["why"][0].as_str().unwrap();
    assert!(why.contains("not read in the time it has"), "{why}");
    println!("{why}");
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["state"], "finished", "{run}");
}

/// A burst that is ended before it is read is no reading: the series says why there is none and
/// repeats nothing, as when the run ends before its burst.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_check_ended_in_its_burst_is_not_a_check_that_read_nothing() {
    for (name, says) in [
        ("late", "not read in the time it has"),
        ("stopped", "before the check was read"),
    ] {
        let mut b = Bench::new(&format!("cut-{name}"), &["step"]).await;
        b.fault = Some(Arc::default());
        let (mut c, _a) = b.service(9).await;
        under_way(&b, &mut c).await;
        // Once some of it has driven: one that is ended before that is no check, and is written
        // nowhere.
        let drove = |d: &Value| d["model"]["playing"]["seconds"].as_f64() > Some(0.0);
        run_until(&mut c, "a burst that drives", drove).await;
        if name == "late" {
            let svc = b.svc.lock().unwrap().upgrade().unwrap();
            svc.set_series_check_limit(Duration::ZERO);
        } else {
            c.ok("mimo_random.stop", json!({})).await;
        }
        let s = rests(&mut c).await;
        let last = b.ledger().last().unwrap().clone();
        assert_eq!(last["verdict"], "not_judged_burst", "it was cut: {last}");
        assert_eq!(s["stop"]["rule"], "before_failed", "{name}: {s}");
        assert!(s["stop"]["why"].to_string().contains(says), "{name}: {s}");
        let made = entries(&mut c).await;
        let again = made.iter().any(|e| e["rule"] == "before_burst_again");
        assert!(!again, "{name}: {made:?}");
    }
}

/// A run that would start higher than the checks allow is ended where it holds, before it leaves
/// its identification.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_that_would_start_higher_than_allowed_never_leaves_its_hold() {
    let mut b = Bench::new("too-high", &["step"]).await;
    b.start_limit = Some(Start::Compare);
    let (mut c, _a) = b.service(9).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "run_not_started", "{s}");
    let why = s["stop"]["why"].to_string();
    assert!(why.contains("the rules allow"), "{why}");
    assert_eq!(s["runs"]["done"], 0, "{s}");
    let played = c
        .of_topic("mimo_random.status")
        .iter()
        .any(|e| e.data()["phase"] == "engaged");
    assert!(!played, "the test was driven");
}

/// Every act in every state, against what the status says is taken: the board offers the acts of
/// `takes` and no others, and a refusal does nothing.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn each_act_is_refused_in_each_state_that_does_not_take_it() {
    async fn held_to(b: &Bench, c: &mut Client, wanted: &str) -> Value {
        let s = c.ok("series.status", json!({})).await;
        b.schema.assert_valid(&s, Some("seriesStatus"));
        let golden: Value =
            serde_json::from_str(include_str!("../../../schema/golden/series_takes.json")).unwrap();
        let row = golden.as_array().unwrap().iter();
        let row = row.clone().find(|r| r["state"] == wanted).unwrap();
        let mut s = s;
        // The status says a series rests a moment before its last step is written.
        for _ in 0..100 {
            if s["takes"] == row["takes"] {
                break;
            }
            tokio::time::sleep(Duration::from_millis(50)).await;
            s = c.ok("series.status", json!({})).await;
        }
        assert_eq!(s["takes"], row["takes"], "{wanted}: {s}");
        assert!(
            wanted.starts_with(s["state"].as_str().unwrap()),
            "{wanted}: {s}"
        );
        let digest = s["to_sign"]["digest"].as_str().unwrap_or("0").to_owned();
        let name = json!({"operator": PERSON, "reason": "x"});
        for (act, params) in [
            ("load", json!({"path": b.prepared()})),
            ("sign", json!({"digest": digest, "operator": PERSON})),
            ("decline", name.clone()),
            ("unload", name),
            ("start", json!({})),
            ("stop", json!({})),
            (
                "release",
                json!({"choice": "end", "reason": "x", "operator": PERSON}),
            ),
            (
                "put_aside",
                json!({"proposal": 1, "reason": "x", "operator": PERSON}),
            ),
        ] {
            if s["takes"].as_array().unwrap().iter().any(|t| t == act) {
                continue;
            }
            let e = c.refused(&format!("series.{act}"), params).await;
            assert!(e["reason"].is_string(), "{wanted}: {act}: {e}");
            let now = c.ok("series.status", json!({})).await;
            assert_eq!(
                (&now["state"], &now["takes"], &now["stops"]),
                (&s["state"], &s["takes"], &s["stops"]),
                "{wanted}: {act} was refused and did something"
            );
        }
        s
    }
    let b = Bench::new("acts", &["step"]).await;
    b.titled("Series acts");
    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let (mut c, mut a) = b.service(9).await;
    select(&mut c, &moved).await;
    held_to(&b, &mut c, "none").await;
    b.load(&mut c).await;
    let s = held_to(&b, &mut c, "unsigned").await;
    sign_only(&mut c, &s).await;
    held_to(&b, &mut c, "ready").await;
    c.ok("series.start", json!({})).await;
    rests(&mut c).await;
    let s = held_to(&b, &mut c, "waiting_for_signature").await;
    // Held as its check is read, so that it runs for as long as this looks at it.
    let gate = fault_injection::hold("Series acts", At::Result, false);
    let untouched = json!({"untouched": {"reason": "Nothing was moved since the survey"}});
    sign(&mut c, &s, untouched).await;
    tokio::task::block_in_place(|| gate.reached());
    held_to(&b, &mut c, "running").await;
    drop(gate);
    rests(&mut c).await;
    held_to(&b, &mut c, "stopped_held").await;
    let end = json!({"choice": "end", "reason": "It changed"});
    a.ok("series.propose", end).await;
    let s = held_to(&b, &mut c, "stopped_proposal").await;
    let made = &s["stop"]["proposals"][0]["seq"];
    c.ok(
        "series.put_aside",
        json!({"proposal": made, "operator": PERSON}),
    )
    .await;
    held_to(&b, &mut c, "stopped_held").await;
    let end = json!({"choice": "end", "reason": "x", "operator": PERSON});
    c.ok("series.release", end).await;
    held_to(&b, &mut c, "ended").await;
    c.ok("series.unload", json!({"operator": PERSON})).await;
    held_to(&b, &mut c, "none").await;
    b.assert_events(&c);
}

/// No article has a test nobody could judge.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_recipe_nobody_can_judge_by_refuses_the_signature() {
    let b = Bench::new("no-judge", &["step"]).await;
    let (mut c, _a) = b.service(9).await;
    b.away.store(true, Ordering::SeqCst);
    let s = b.load(&mut c).await;
    let ahead = &s["to_sign"]["would_stop"];
    assert_eq!(
        ahead[0]["reason"], "confirm_provider_unreachable",
        "{ahead}"
    );
    assert!(
        ahead[0]["message"].as_str().unwrap().contains(RECIPE),
        "{ahead}"
    );
    let sign = json!({"digest": s["to_sign"]["digest"], "operator": PERSON});
    let e = c.refused("series.sign", sign.clone()).await;
    assert_eq!(e["reason"], "would_stop", "{e}");
    // Back, it is seen without anybody asking.
    b.away.store(false, Ordering::SeqCst);
    let back = |e: &support::Event| {
        e.topic() == "series.changed" && e.data()["to_sign"]["would_stop"] == json!([])
    };
    c.wait_for("the service to see it", Duration::from_secs(30), back)
        .await;
    c.ok("series.sign", sign).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_agent_may_read_and_stop_and_a_restart_leaves_the_rest_to_a_person() {
    let b = Bench::new("agent", &["step"]).await;
    let (mut c, mut a) = b.service(9).await;
    let e = a.refused("series.stop", json!({})).await;
    assert_eq!(e["reason"], "no_series", "{e}");
    let s = b.load(&mut c).await;
    let digest = &s["to_sign"]["digest"];
    let persons = [
        ("series.load", json!({"path": b.prepared()})),
        ("series.sign", json!({"digest": digest, "operator": PERSON})),
        ("series.start", json!({})),
        (
            "series.release",
            json!({"choice": "go_on", "reason": "It looks right", "operator": PERSON}),
        ),
        (
            "series.put_aside",
            json!({"proposal": 1, "operator": PERSON}),
        ),
    ];
    for (method, params) in persons {
        let e = a.refused(method, params).await;
        assert_eq!(e["reason"], "person_only", "{method}: {e}");
    }
    let e = c.refused("series.start", json!({})).await;
    assert_eq!(e["reason"], "not_signed", "{e}");
    // A signature without the person's own name is none.
    for name in [json!({}), json!({"operator": "  "})] {
        let mut p = json!({"digest": digest});
        p.as_object_mut()
            .unwrap()
            .extend(name.as_object().unwrap().clone());
        let e = c.refused("series.sign", p).await;
        assert_eq!(e["reason"], "no_name", "{name}: {e}");
    }
    // Everything there is to read is read by an agent too.
    let whole = a.ok("series.read", json!({})).await;
    b.schema.assert_valid(&whole, Some("seriesWhole"));
    assert_eq!(whole["given"], b.given());
    assert_eq!(whole["signatures"], json!([]));
    let e = a.refused("series.read", json!({"test": "Life 9"})).await;
    assert_eq!(e["reason"], "no_such_test", "{e}");
    let propose = json!({"choice": "again", "reason": "Only the stop itself ended it"});
    let e = a.refused("series.propose", propose.clone()).await;
    assert_eq!(e["reason"], "not_stopped", "{e}");
    let e = a.refused("series.stop", json!({})).await;
    assert_eq!(e["reason"], "not_running", "{e}");

    under_way(&b, &mut c).await;
    run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
    // The folder as a service that died here would have left it.
    let folder = b.folder(&c.ok("series.status", json!({})).await);
    let died = b.dir.join("series").join("died");
    copy(&folder, &died);
    a.ok("series.stop", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "run_ended", "{s}");
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["end"]["outcome"], "operator_stop", "{run}");
    assert_eq!(s["stop"]["saw"]["folder"], run["record"]["folder"], "{s}");
    // At the stop an agent proposes, and that is all it does there.
    let e = c.refused("series.propose", propose.clone()).await;
    assert_eq!(e["reason"], "agent_only", "{e}");
    let e = a
        .refused(
            "series.propose",
            json!({"choice": "leave_out", "reason": "x"}),
        )
        .await;
    assert_eq!(e["reason"], "not_offered", "{e}");
    let hasty = json!({"choice": "go_on", "reason": "Close enough"});
    let s = a.ok("series.propose", hasty).await;
    b.schema.assert_valid(&s, Some("seriesStatus"));
    assert_eq!(s["state"], "stopped", "a proposal releases nothing: {s}");
    let first = s["stop"]["proposals"][0].clone();
    assert_eq!(first["by"], AGENT, "{s}");
    for (method, params) in [
        (
            "series.release",
            json!({"choice": "go_on", "reason": "x", "operator": PERSON,
                   "proposal": first["seq"]}),
        ),
        (
            "series.put_aside",
            json!({"proposal": first["seq"], "operator": PERSON}),
        ),
    ] {
        let e = a.refused(method, params).await;
        assert_eq!(e["reason"], "person_only", "{method}: {e}");
    }
    let no = json!({"proposal": first["seq"], "operator": PERSON});
    let s = c.ok("series.put_aside", no.clone()).await;
    assert_eq!(s["stop"]["proposals"], json!([]), "{s}");
    let e = c.refused("series.put_aside", no).await;
    assert_eq!(e["reason"], "not_proposed", "{e}");
    let s = a.ok("series.propose", propose).await;
    let proposed = s["stop"]["proposals"][0]["seq"].clone();
    // The curves, issued and as the service read them out of the tailored setup.
    let curves = a.ok("series.read", json!({"test": "Life 1"})).await;
    b.schema.assert_valid(&curves, Some("seriesCurves"));
    let g = &curves["gauges"][0];
    for (k, f) in g["frequency_hz"].as_array().unwrap().iter().enumerate() {
        let (f, of) = (f.as_f64().unwrap(), |n: &str| g[n][k].as_f64().unwrap());
        let db = 10.0 * (of("tailored") / of("issued")).log10();
        let asked = if (400.0..=430.0).contains(&f) {
            -2.0
        } else {
            0.0
        };
        assert!((db - asked).abs() < 1e-6, "{f} Hz: {db} dB");
    }
    let asked = entries(&mut a).await;
    let asked = asked.iter().find(|e| e["rule"] == "stop_asked").unwrap();
    assert_eq!(asked["by"], json!({"agent": AGENT}));
    drop((c, a));

    // Another service on the same folder.
    let (mut c, mut a) = b.service(9).await;
    let s = a.ok("series.status", json!({})).await;
    b.schema.assert_valid(&s, Some("seriesStatus"));
    let l = a.ok("series.list", json!({})).await;
    b.schema.assert_valid(&l, Some("seriesListResult"));
    let name = folder.file_name().unwrap().to_str().unwrap();
    // Loaded twice, so saved twice; neither took the other's folder.
    let saved = l["saved"].as_array().unwrap();
    assert_eq!(saved.len(), 3, "{l}");
    let one = saved.iter().find(|s| s["folder"] == name).unwrap();
    assert!(one["name"].is_string() && one["at_unix"].is_number(), "{l}");
    assert_eq!(
        (&one["state"], &one["put_down"]),
        (&json!("stopped"), &json!(false)),
        "{l}"
    );
    let prepared = l["prepared"].as_array().unwrap();
    let mine = prepared.iter().find(|p| p["path"] == "prepared").unwrap();
    assert!(mine["problem"].is_null() && !mine["tests"].as_array().unwrap().is_empty());
    let e = c.refused("series.load", json!({"path": "nowhere"})).await;
    let said = e["message"].as_str().unwrap();
    assert!(said.contains("no folder \"nowhere\""), "{said}");
    assert!(!said.contains("os error"), "{said}");

    // One edited is not taken up, whichever of its files was edited.
    let edited = b.dir.join("series").join("edited");
    let state = |dir: &Path| {
        std::fs::read_dir(dir)
            .unwrap()
            .map(|f| f.unwrap().path())
            .find(|p| p.display().to_string().contains("state-"))
            .unwrap()
    };
    for (file, from, to) in [
        ("record", "Nothing was moved", "Nothing was heard"),
        (
            "state",
            "\"start_mode\":\"step\"",
            "\"start_mode\":\"at_level\"",
        ),
    ] {
        copy(&folder, &edited);
        let path = if file == "state" {
            state(&edited)
        } else {
            edited.join("record.jsonl")
        };
        let text = std::fs::read_to_string(&path).unwrap();
        assert!(text.contains(from), "{file}: {text}");
        std::fs::write(&path, text.replacen(from, to, 1)).unwrap();
        let e = c.refused("series.load", json!({"resume": "edited"})).await;
        assert_eq!(e["reason"], "record_altered", "{file}: {e}");
        std::fs::remove_dir_all(&edited).unwrap();
    }

    // The one that died in its test does not know how it ended.
    let s = c.ok("series.load", json!({"resume": "died"})).await;
    assert_eq!(s["stop"]["rule"], "run_ended", "{s}");
    assert_eq!(s["signatures"].as_array().unwrap().len(), 2);

    // One whose service ended between two steps does not go on by itself.
    let person = Actor::Person("R. Person".into());
    let mut r = Runner::new(&b.given()).unwrap();
    let digest = r.status()["to_sign"]["digest"].as_str().unwrap().to_owned();
    r.sign(&person, &digest, 1.0).unwrap();
    r.start(&person, 2.0).unwrap();
    assert_eq!(r.status()["state"], "running");
    let record = SeriesRecord::create(&b.dir.join("series"), &r, &b.prepared(), 3.0).unwrap();
    let between = record.folder().to_owned();
    // The service ended.
    drop(record);
    let between = between.file_name().unwrap().to_str().unwrap();
    let s = c.ok("series.load", json!({"resume": between})).await;
    assert_eq!(s["state"], "stopped", "{s}");
    let why = s["stop"]["why"][0].as_str().unwrap();
    assert!(why.contains("restarted between two steps"), "{why}");

    // And the one that was stopped goes on where a person says, to its end.
    // The service it was stopped in still has it here, so this takes up its copy.
    let e = c.refused("series.load", json!({"resume": name})).await;
    assert_eq!(e["reason"], "series_in_use", "{e}");
    let folder = {
        let ended = b.dir.join("series").join("ended");
        copy(&folder, &ended);
        ended
    };
    let s = c.ok("series.load", json!({"resume": "ended"})).await;
    assert_eq!(s["stop"]["rule"], "run_ended", "{s}");
    // What was proposed still stands, and is taken only as it was proposed.
    assert_eq!(s["stop"]["proposals"][0]["seq"], proposed, "{s}");
    let other = json!({"choice": "end", "reason": "x", "operator": PERSON, "proposal": proposed});
    let e = c.refused("series.release", other).await;
    assert_eq!(e["reason"], "not_proposed", "{e}");
    let e = c
        .refused(
            "series.release",
            json!({"choice": "again", "reason": "No name"}),
        )
        .await;
    assert_eq!(e["reason"], "no_name", "{e}");
    let again = json!({"choice": "again", "reason": "An agent stopped it", "operator": PERSON,
                       "proposal": proposed,
                       "untouched": {"reason": "Nobody was at the article"}});
    c.ok("series.release", again).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    let whole = a.ok("series.read", json!({})).await;
    b.schema.assert_valid(&whole, Some("seriesWhole"));
    assert_eq!(whole["path"], json!(folder), "{whole}");
    for signed in whole["signatures"].as_array().unwrap() {
        assert_eq!(
            (&signed["by"], &signed["seat"]),
            (&json!(PERSON), &json!("R. Person"))
        );
    }
    let stop = &whole["stops"][0];
    assert_eq!(stop["proposals"][0]["put_aside_by"], PERSON, "{stop}");
    assert_eq!(stop["release"]["proposal"], proposed, "{stop}");
    assert_eq!(stop["release"]["by"], PERSON, "{stop}");
    let text = std::fs::read_to_string(folder.join("record.jsonl")).unwrap();
    assert_eq!(text.matches("\"kind\":\"resumed\"").count(), 1);
    written(&mut c, &folder).await;
}

/// A series stopped with its first run held at a check that read Changed. A release that stops
/// that run takes a moment, and the world goes on meanwhile.
async fn held_at_a_change(name: &str) -> (Bench, Client, Client) {
    let b = Bench::new(name, &["step"]).await;
    let moved = structure_file(&b.dir, "moved", &softening(modal_4x4_moved()));
    let (mut c, a) = b.service(9).await;
    select(&mut c, &moved).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "before_changed", "{s}");
    (b, c, a)
}

/// The held run is being stopped by the release just sent.
async fn stopping_the_run(c: &mut Client) {
    run_until(c, "the held run's stop", |d| {
        d["state"] != "review"
            && d["model"]["checks"]
                .as_array()
                .is_some_and(|c| !c.is_empty())
    })
    .await;
}

fn again() -> Value {
    json!({"choice": "again", "reason": "The bolt was tightened", "operator": PERSON})
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_release_does_not_go_on_for_a_person_who_lost_the_seat_while_it_waited() {
    // The seat has a tenth of a second to go while the held run stops. On a computer held up
    // the release is over first: only that is tried again.
    for _ in 0..6 {
        if lost_the_seat_while_it_waited().await {
            return;
        }
    }
    panic!("the release was over before the seat went, every time");
}

async fn lost_the_seat_while_it_waited() -> bool {
    let (b, mut c, _a) = held_at_a_change("seat").await;
    let lease = c.ok("session.claim", json!({"name": "R. Person"})).await["lease"].clone();
    let at = b.at.lock().unwrap().unwrap();
    let mut other = Client::connect(at).await;
    let id = c.send("series.release", again()).await;
    stopping_the_run(&mut other).await;
    let claim = json!({"name": "S. Other", "lease": lease});
    other.ok("session.claim", claim).await;
    let r = c.answer(id, LONG).await.unwrap();
    if r["result"].is_object() {
        return false;
    }
    assert_eq!(r["error"]["reason"], "not_controller", "{r}");
    let s = other.ok("series.status", json!({})).await;
    assert_eq!(s["state"], "stopped", "{s}");
    assert_eq!(s["stop"]["rule"], "before_changed", "{s}");
    let record = entries(&mut other).await;
    assert!(record.iter().all(|e| e["rule"] != "released"), "{record:?}");
    true
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stop_asked_while_a_release_is_carried_out_wins() {
    // On a computer held up the release can be over before the stop is asked. The stop must win
    // then too, and only that is tried again.
    for _ in 0..6 {
        if stopped_while_it_was_released().await {
            return;
        }
    }
    panic!("the release was over before the stop, every time");
}

async fn stopped_while_it_was_released() -> bool {
    let (b, mut c, mut a) = held_at_a_change("race").await;
    let id = c.send("series.release", again()).await;
    stopping_the_run(&mut a).await;
    let s = a.ok("series.stop", json!({})).await;
    b.schema.assert_valid(&s, Some("seriesStatus"));
    let r = c.answer(id, LONG).await.unwrap();
    if r["result"].is_object() {
        let s = rests(&mut c).await;
        assert_eq!(s["state"], "stopped", "{s}");
        assert_eq!(s["stop"]["asked_by"], json!({"agent": AGENT}), "{s}");
        return false;
    }
    assert_eq!(r["error"]["reason"], "stopped_meanwhile", "{r}");
    let s = c.ok("series.status", json!({})).await;
    assert_eq!(s["state"], "stopped", "{s}");
    let record = entries(&mut c).await;
    let last = record.last().unwrap();
    assert_eq!(last["rule"], "stop_asked", "{last}");
    assert_eq!(last["by"], json!({"agent": AGENT}));
    // Released again, it goes on: the stop was of that release and of nothing after it.
    c.ok("series.release", again()).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["step"], 3, "{s}");
    let e = a.refused("series.stop", json!({})).await;
    assert_eq!(e["reason"], "not_running", "{e}");
    true
}

/// Stopping a held run does not answer its hold, and a series the service knows it would stop
/// for it is not signed. A person answers it with their name, and the series is seen to be free.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn an_earlier_hold_nobody_answered_refuses_the_signature_until_a_person_answers_it() {
    let (b, mut c, mut a) = held_at_a_change("earlier").await;
    let end =
        json!({"choice": "end", "reason": "The article is put right first", "operator": PERSON});
    c.ok("series.release", end).await;
    assert_eq!(b.holds()[0]["open"], true);
    select(&mut c, &b.structure).await;
    let s = b.load(&mut c).await;
    let ahead = &s["to_sign"]["would_stop"];
    assert_eq!(ahead[0]["reason"], "open_hold", "{ahead}");
    assert_eq!(ahead[0]["test"], "Life 1", "{ahead}");
    let said = ahead[0]["message"].as_str().unwrap();
    assert!(
        said.contains(". Answer it") && !said.contains(".."),
        "{said}"
    );
    let signed = json!({"digest": s["to_sign"]["digest"], "operator": PERSON});
    let e = c.refused("series.sign", signed.clone()).await;
    assert_eq!(e["reason"], "would_stop", "{e}");

    // Where it is answered: at a check of the model, by a name.
    c.ok("mimo_random.setup", json!({"setup": b.setup(true)}))
        .await;
    let model = json!({"path": b.prepared().join("model"), "mode": "step",
                       "identity": identity("SN 1"),
                       "content_hash": b.given()["model"]["stored"]["content_hash"]});
    c.ok("mimo_random.model.load", model).await;
    c.ok("mimo_random.start", json!({})).await;
    run_waits(&mut c, "check").await;
    c.ok("mimo_random.model.check", json!({})).await;
    run_waits(&mut c, "acknowledge").await;
    let answer = json!({"reason": "The bolt was tightened, and it reads as before",
                        "operator": PERSON});
    a.refused("mimo_random.model.acknowledge", answer.clone())
        .await;
    c.ok("mimo_random.model.acknowledge", answer).await;
    c.ok("mimo_random.stop", json!({})).await;
    run_until(&mut c, "the end", |d| d["state"] == "finished").await;
    loop {
        let s = c.ok("series.status", json!({})).await;
        if s["to_sign"]["would_stop"] == json!([]) {
            break;
        }
        tokio::time::sleep(Duration::from_millis(100)).await;
    }
    c.ok("series.sign", signed).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    let untouched = json!({"untouched": {"reason": "Nothing was moved since the survey"}});
    sign(&mut c, &s, untouched).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    b.schema.assert_valid(&s, Some("seriesStatus"));
}

/// The refusal sent a person to `series.stop`, which a series already stopped refuses.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_load_refused_by_a_series_stopped_with_a_run_held_says_what_ends_it() {
    let (b, mut c, _a) = held_at_a_change("held").await;
    let load = json!({"path": b.prepared()});
    let e = c.refused("series.load", load.clone()).await;
    assert_eq!(e["reason"], "series_running", "{e}");
    let said = e["message"].as_str().unwrap();
    assert!(
        said.contains("Release the stop first") && !said.contains("Stop the Series"),
        "{said}"
    );
    let end = json!({"choice": "end", "reason": "Not today", "operator": PERSON});
    c.ok("series.release", end).await;
    c.ok("series.load", load).await;
}

/// Read and written, not `std::fs::copy`: on Windows that keeps every writer out of the file
/// while it copies, and the service under test is one.
fn copy_file(from: &Path, to: &Path) -> std::io::Result<()> {
    std::fs::write(to, std::fs::read(from)?)
}

fn copy(from: &Path, to: &Path) {
    std::fs::create_dir_all(to).unwrap();
    for f in std::fs::read_dir(from).unwrap() {
        let f = f.unwrap();
        if f.file_name() == IN_USE {
            continue;
        }
        copy_file(&f.path(), &to.join(f.file_name())).unwrap();
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_the_service_cannot_vouch_for_is_refused_by_name() {
    let b = Bench::new("refused", &["step"]).await;
    let (mut c, _a) = b.service(9).await;
    let sound = b.given();
    let edits: [(&str, Value, &str); 5] = [
        // The reference said to be issued is not the setup's.
        (
            "/tests/0/issued/0/psd/9",
            json!(1.0),
            "issued_not_the_reference",
        ),
        (
            "/tests/0/issued/3/gauge",
            json!("4X-"),
            "issued_not_the_reference",
        ),
        ("/tests/0/module", json!("random"), "module_not_carried_out"),
        (
            "/tests/0/setup/estimation/n_pts",
            json!("many"),
            "setup_not_read",
        ),
        ("/policy/basis", json!("another"), "other_policy"),
    ];
    for (path, value, reason) in edits {
        let mut v = sound.clone();
        *v.pointer_mut(path).unwrap() = value;
        b.write("series.json", &v);
        let e = c
            .refused("series.load", json!({"path": b.prepared()}))
            .await;
        assert_eq!(e["reason"], "bad_series", "{path}: {e}");
        let problems = e["detail"]["problems"].as_array().unwrap();
        assert!(
            problems.iter().any(|p| p["reason"] == reason),
            "{path}: {e}"
        );
    }
    b.write("series.json", &sound);
    for params in [
        json!({}),
        json!({"path": "/"}),
        json!({"path": "../elsewhere"}),
        json!({"resume": "../prepared"}),
        json!({"path": b.prepared(), "resume": "x"}),
    ] {
        let e = c.refused("series.load", params.clone()).await;
        assert_eq!(e["reason"], "bad_params", "{params}: {e}");
    }
    let e = c.refused("series.load", json!({"resume": "none"})).await;
    assert_eq!(e["reason"], "record_unreadable", "{e}");
    assert!(!b.dir.join("series").exists(), "nothing is saved of these");

    // The tailored revision is held to the policy on the service's own prediction.
    let mut deeper: Value = serde_json::from_str(
        &std::fs::read_to_string(b.prepared().join("revisions/1.json")).unwrap(),
    )
    .unwrap();
    deeper["setup"] = notched(b.setup(true), 2.5);
    b.write("revisions/1.json", &deeper);
    let s = b.load(&mut c).await;
    sign(&mut c, &s, json!({})).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "tailored_refused", "{s}");

    // Only who holds the seat acts, and a word of the setup has one shape.
    let bad = json!({"choice": "again", "reason": "x", "operator": PERSON, "untouched": "yes"});
    let e = c.refused("series.release", bad).await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    let at = b.at.lock().unwrap().unwrap();
    let mut other = Client::connect(at).await;
    let end = json!({"choice": "end", "reason": "x", "operator": PERSON});
    let e = other.refused("series.release", end).await;
    assert_eq!(e["reason"], "not_controller", "{e}");
    c.ok("session.release", json!({})).await;
    let e = c
        .refused(
            "series.release",
            json!({"choice": "end", "reason": "x", "operator": PERSON}),
        )
        .await;
    assert_eq!(e["reason"], "not_controller", "{e}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_does_not_go_on_for_a_person_who_left_the_seat() {
    let b = Bench::new("left", &["step", "step"]).await;
    let (mut c, _a) = b.service(9).await;
    under_way(&b, &mut c).await;
    run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
    c.ok("session.release", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "stopped", "{s}");
    assert_eq!(s["stop"]["rule"], "seat_lost", "{s}");
    assert_eq!(s["stop"]["choices"], json!(["end", "resume"]));
    let why = s["stop"]["why"][0].as_str().unwrap();
    assert!(
        why.starts_with("Nobody is in control") && why.contains("Nothing is being driven"),
        "{why}"
    );
    assert!(
        why.contains("take control") && !why.contains("not_controller") && !why.contains("mimo"),
        "{why}"
    );
    // Whoever takes control now decides, and the series goes on for them.
    c.ok("session.claim", json!({"name": "S. Other"})).await;
    // Going on needs no name, but the word that nothing was touched is somebody's.
    let mut go = json!({"choice": "resume", "untouched": {"reason": "Nothing was moved"}});
    let e = c.refused("series.release", go.clone()).await;
    assert_eq!(e["reason"], "no_name", "{e}");
    go["operator"] = json!(PERSON);
    c.ok("series.release", go).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    assert_eq!(s["runs"]["done"], 2);
}

/// A page that is reloaded says goodbye and comes back on a new connection with its lease.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_goes_on_for_a_page_that_was_reloaded_and_took_control_back() {
    let b = Bench::new("reloaded", &["step", "step"]).await;
    let (mut c, _a) = b.service(9).await;
    let lease = c.ok("session.claim", json!({"name": "R. Person"})).await["lease"].clone();
    under_way(&b, &mut c).await;
    run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let at = b.at.lock().unwrap().unwrap();
    c.ws.close(None).await.unwrap();
    let mut back = Client::connect(at).await;
    let claim = json!({"name": "R. Person", "lease": lease});
    back.ok("session.claim", claim).await;
    let s = rests(&mut back).await;
    assert_eq!(s["state"], "completed", "{s}");
    assert_eq!(s["stops"], 0, "{s}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_does_not_go_on_for_another_person_who_took_control() {
    let b = Bench::new("other", &["step", "step"]).await;
    let (mut c, _a) = b.service(9).await;
    under_way(&b, &mut c).await;
    run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let at = b.at.lock().unwrap().unwrap();
    let mut other = Client::connect(at).await;
    c.ok("session.release", json!({})).await;
    other.ok("session.claim", json!({"name": "S. Other"})).await;
    let s = rests(&mut other).await;
    assert_eq!(s["stop"]["rule"], "seat_lost", "{s}");
    let why = s["stop"]["why"][0].as_str().unwrap();
    assert!(why.starts_with("S. Other is in control now"), "{why}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn two_releases_at_once_are_one_release() {
    let (b, mut c, _a) = held_at_a_change("twice").await;
    let first = c.send("series.release", again()).await;
    let end = json!({"choice": "end", "reason": "Not today", "operator": PERSON});
    let second = c.send("series.release", end).await;
    // Whichever is taken first, the other finds no stop.
    let mut said = Vec::new();
    while said.len() < 2 {
        let r = c.read(LONG).await.expect("both are answered");
        if r["id"] == first || r["id"] == second {
            said.push(r);
        }
    }
    drop(b);
    let refused: Vec<_> = said.iter().filter(|r| r["error"].is_object()).collect();
    assert_eq!(refused.len(), 1, "{said:?}");
    assert_eq!(refused[0]["error"]["reason"], "not_stopped", "{said:?}");
    let record = entries(&mut c).await;
    let releases = record.iter().filter(|e| e["rule"] == "released").count();
    assert_eq!(releases, 1, "{record:?}");
}

/// The series' folder as it was after each entry of its record, as a service killed there
/// leaves it.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_service_killed_at_any_stage_leaves_a_series_that_drives_nothing_until_a_person_says() {
    let b = Bench::new("killed", &["step"]).await;
    let (mut c, _a) = b.service(9).await;
    let s = b.load(&mut c).await;
    let folder = b.folder(&s);
    let kept = b.dir.join("kept");
    let (watched, to) = (folder.clone(), kept.clone());
    copy(&folder, &b.dir.join("series").join("first"));
    let done = Arc::new(AtomicUsize::new(0));
    let over = done.clone();
    let copies = std::thread::spawn(move || {
        let mut taken: Vec<String> = Vec::new();
        loop {
            let last = over.load(Ordering::SeqCst) == 1;
            let at = to.join(format!("at-{}", taken.len()));
            std::fs::remove_dir_all(&at).ok();
            std::fs::create_dir_all(&at).unwrap();
            let files = std::fs::read_dir(&watched).unwrap_or_else(|e| {
                panic!("the series' folder went while it was copied, as it does when the test itself has failed: {}: {e}", watched.display())
            });
            for f in files.flatten() {
                // One gone since the folder was listed is no state a kill leaves either.
                copy_file(&f.path(), &at.join(f.file_name())).ok();
            }
            // A copy made while the service was writing is no state a kill leaves.
            if let Ok(o) = SeriesRecord::look(&at) {
                let state = o.state.to_string();
                if taken.last() != Some(&state) {
                    taken.push(state);
                }
            }
            if last {
                return taken.len();
            }
            std::thread::sleep(Duration::from_millis(2));
        }
    });
    sign(&mut c, &s, json!({})).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    let untouched = json!({"untouched": {"reason": "Nothing was moved"}});
    sign(&mut c, &s, untouched).await;
    run_until(&mut c, "a level", |d| d["phase"] == "engaged").await;
    let in_test = b.dir.join("series").join("in-test");
    copy(&folder, &in_test);
    SeriesRecord::look(&in_test).unwrap_or_else(|e| panic!("{e:?}"));
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    written(&mut c, &folder).await;
    done.store(1, Ordering::SeqCst);
    let taken = copies.join().unwrap();
    assert!(taken >= 8, "{taken} stages");
    for n in 0..taken {
        copy(
            &kept.join(format!("at-{n}")),
            &b.dir.join("series").join(format!("at-{n}")),
        );
    }

    let (mut c, _a) = b.service(9).await;
    let mut states = std::collections::BTreeSet::new();
    let mut in_a_test = None;
    let mut seen = Vec::new();
    let known = ["first", "in-test"].map(str::to_owned).into_iter();
    for name in known.chain((0..taken).map(|n| format!("at-{n}"))) {
        let s = c.ok("series.load", json!({"resume": name})).await;
        let state = s["state"].as_str().unwrap().to_owned();
        assert_ne!(state, "running", "{s}");
        if state == "stopped" {
            seen.push((
                name.clone(),
                s["stop"]["step"].clone(),
                s["stop"]["why"].clone(),
            ));
            let choices = s["stop"]["choices"].as_array().unwrap();
            assert_eq!(choices[0], "end", "{s}");
            assert!(s["stop"]["why"][0].as_str().unwrap().contains("restart"));
            let at = s["stop"]["step"].as_u64().unwrap() as usize;
            if s["steps"][at]["step"] == "run" && choices.contains(&json!("again")) {
                in_a_test = Some(name);
            }
        }
        states.insert(state);
    }
    for w in ["completed", "stopped", "unsigned", "waiting_for_signature"] {
        assert!(states.contains(w), "{w}: {states:?}");
    }
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["run_id"], Value::Null, "nothing was driven: {run}");

    // Killed in the test itself: released, the check is made again before it.
    let name = in_a_test.unwrap_or_else(|| panic!("no stage in the test: {seen:?}"));
    c.ok("series.load", json!({"resume": name})).await;
    let go = json!({"choice": "again", "reason": "The computer restarted", "operator": PERSON,
                    "untouched": {"reason": "Nothing was moved"}});
    let checks = b.ledger().len();
    c.ok("series.release", go).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    assert_eq!(kinds(&b.ledger())[checks].0, "before_test");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_limit_gauge_predicted_over_the_policys_share_is_a_persons() {
    // The fifth gauge reads four times the first one's density, so 0.8 of its limit.
    let highest = issued(&notched(setup(), 2.0))[0]["psd"]
        .as_array()
        .unwrap()
        .iter()
        .map(|v| v.as_f64().unwrap())
        .fold(0.0, f64::max);
    let ceiling = 4.0 * highest / 0.64;
    let b = Bench::on("limit", &["step"], &five_gauges(), Some(ceiling)).await;
    b.margin(4.5);
    let (mut c, _a) = b.service(9).await;
    let s = b.load(&mut c).await;
    sign(&mut c, &s, json!({})).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "tailored_for_person", "{s}");
    let shares = s["stop"]["saw"]["prediction"]["responses"].clone();
    assert_eq!(shares[4]["name"], "9X+", "{shares}");
    let share = shares[4]["share"].as_f64().unwrap();
    assert!((share - 0.8).abs() < 0.02, "{share}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_series_is_never_carried_out_on_a_hardware_station() {
    let b = Bench::new("hardware", &["compare"]).await;
    let mut c = b.hardware().await;
    let s = b.load(&mut c).await;
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["BenchIn", "BenchOut"]}),
    )
    .await;
    for (method, params) in [
        ("series.load", json!({"path": b.prepared()})),
        (
            "series.sign",
            json!({"digest": s["to_sign"]["digest"], "operator": PERSON}),
        ),
        ("series.start", json!({})),
        (
            "series.build",
            json!({"plan": plan(&b, &b.given()["model"]["content_hash"])}),
        ),
    ] {
        let e = c.refused(method, params).await;
        assert_eq!(e["reason"], "series_simulator_only", "{method}: {e}");
    }
    let made = std::fs::read_dir(b.prepared()).unwrap().flatten();
    let made: Vec<_> = made
        .filter(|e| e.path().join("series.json").exists())
        .collect();
    assert!(made.is_empty(), "a build that was refused left {made:?}");
    // Nor is a stop released into one, whatever is chosen but to end it.
    let sim = json!({"kind": "sim", "simulator": {"plant": {"path": b.structure.0,
                                                            "sha256": b.structure.1}}});
    c.ok("station.select", sim).await;
    let person = Actor::Person("R. Person".into());
    let mut r = Runner::new(&b.given()).unwrap();
    let digest = r.status()["to_sign"]["digest"].as_str().unwrap().to_owned();
    r.sign(&person, &digest, 1.0).unwrap();
    r.start(&person, 2.0).unwrap();
    let saved = SeriesRecord::create(&b.dir.join("series"), &r, &b.prepared(), 3.0).unwrap();
    let name = saved
        .folder()
        .file_name()
        .unwrap()
        .to_str()
        .unwrap()
        .to_owned();
    drop(saved);
    let s = c.ok("series.load", json!({"resume": name})).await;
    assert_eq!(s["state"], "stopped", "{s}");
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["BenchIn", "BenchOut"]}),
    )
    .await;
    for choice in ["leave_out", "tailor_again", "again", "resume", "go_on"] {
        let release = json!({"choice": choice, "reason": "x", "operator": PERSON});
        let e = c.refused("series.release", release).await;
        assert_eq!(e["reason"], "series_simulator_only", "{choice}: {e}");
    }
    let end = json!({"choice": "end", "reason": "Not on this station", "operator": PERSON});
    let s = c.ok("series.release", end).await;
    assert_eq!(s["state"], "ended", "{s}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_setup_whose_pre_run_checks_warn_starts_nothing() {
    // Signed with nothing to warn of, and the channel table edited between two tests.
    let b = Bench::new("warns", &["step", "step"]).await;
    let (mut c, _a) = b.service(0).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "run_recipe", "{s}");
    set_rows(&mut c, warned()).await;
    let go = json!({"choice": "go_on", "reason": "It was looked at", "operator": PERSON});
    c.ok("series.release", go).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "before_failed", "{s}");
    assert_eq!(s["stop"]["test"], "Life 2");
    let why = s["stop"]["why"][0].as_str().unwrap();
    assert!(why.contains("bias"), "{why}");
    // What is no check, such as a row being a drive, is not among the reasons.
    assert!(!why.contains("is a drive output"), "{why}");
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["state"], "configured", "nothing started: {run}");
}

/// The table with something to warn of that moves no channel.
fn warned() -> Value {
    let mut r = rows();
    r[0]["iepe_bias_v"] = json!(10);
    r
}

/// Nobody is asked to sign a series the service already knows it will stop: what it is, and
/// in which test, is said with the sheet, and neither signature is taken until it is put right.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn what_would_stop_a_series_is_said_and_refuses_each_signature_until_it_is_put_right() {
    let b = Bench::on("ahead", &["step", "step"], &five_gauges(), Some(50.0)).await;
    // A limit margin so near that its measured check trips by scatter alone, in one test.
    let mut series = b.given();
    series["tests"][1]["setup"]["channels"]["limits"][0]["abort_margin_db"] = json!(4.5);
    b.write("series.json", &series);
    let (mut c, _a) = b.service(9).await;
    let s = b.load(&mut c).await;
    let ahead = s["to_sign"]["would_stop"].as_array().unwrap();
    assert_eq!(ahead.len(), 1, "{ahead:?}");
    assert_eq!(ahead[0]["test"], "Life 1");
    let said = ahead[0]["message"].as_str().unwrap();
    assert!(said.contains("scatter"), "{said}");
    assert!(s["to_sign"]["sheet"]["later"][0].is_string(), "{s}");
    let sign_it = |s: &Value| json!({"digest": s["to_sign"]["digest"], "operator": PERSON});
    let e = c.refused("series.sign", sign_it(&s)).await;
    assert_eq!(e["reason"], "would_stop", "{e}");
    let words = e["message"].as_str().unwrap();
    assert!(
        words.contains("Life 1: ") && words.contains(said),
        "{words}"
    );
    let s = c.ok("series.status", json!({})).await;
    assert_eq!(
        (&s["state"], &s["signatures"]),
        (&json!("unsigned"), &json!([]))
    );

    // Put right in the setup and the revision made from it, it is signed.
    b.margin(4.5);
    let s = b.load(&mut c).await;
    assert_eq!(s["to_sign"]["would_stop"], json!([]), "{s}");
    sign_only(&mut c, &s).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "waiting_for_signature", "{s}");
    assert_eq!(s["to_sign"]["would_stop"], json!([]), "{s}");

    // The channel table now warns of a gauge both tests use. A table edited is judged again
    // at once, so a person sees it put right before they sign.
    let edited = |of: fn() -> Value| {
        let mut r = of();
        r.as_array_mut().unwrap().push(b.rows()[8].clone());
        r
    };
    set_rows(&mut c, edited(warned)).await;
    let s = c.ok("series.status", json!({})).await;
    let tests: Vec<&Value> = s["to_sign"]["would_stop"]
        .as_array()
        .unwrap()
        .iter()
        .map(|w| &w["test"])
        .collect();
    assert_eq!(tests, ["Life 1", "Life 2"], "{s}");
    let e = c.refused("series.sign", sign_it(&s)).await;
    assert_eq!(e["reason"], "would_stop", "{e}");
    set_rows(&mut c, edited(rows)).await;
    let s = c.ok("series.status", json!({})).await;
    assert_eq!(s["to_sign"]["would_stop"], json!([]), "{s}");
    sign_only(&mut c, &s).await;
    c.ok("series.stop", json!({})).await;
    b.assert_events(&c);
}

/// The computer does not go to sleep between two steps of a series, where no run is live.
#[cfg(target_os = "macos")]
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_computer_stays_awake_from_a_series_first_step_to_its_last() {
    let b = Bench::new("awake", &["step"]).await;
    let (mut c, _a) = b.service(9).await;
    let svc = b.svc.lock().unwrap().upgrade().unwrap();
    let s = b.load(&mut c).await;
    sign(&mut c, &s, json!({})).await;
    assert!(!svc.keeps_awake().await, "nothing has begun");
    c.ok("series.start", json!({})).await;
    let mut between = 0;
    let mut signed = false;
    loop {
        let run = c.ok("mimo_random.status", json!({})).await["state"].clone();
        let awake = svc.keeps_awake().await;
        let s = c.ok("series.status", json!({})).await;
        match s["state"].as_str().unwrap() {
            // It was under way before `awake` was asked for, and it still is.
            "running" => {
                assert!(awake, "the run is {run}: {s}");
                between += usize::from(run != "running");
            }
            "waiting_for_signature" if !signed => {
                signed = true;
                let untouched = json!({"untouched": {"reason": "Nothing was moved"}});
                sign(&mut c, &s, untouched).await;
            }
            end => {
                assert_eq!(end, "completed", "{s}");
                break;
            }
        }
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    assert!(between > 0, "a step with no run live was seen");
    while svc.keeps_awake().await {
        tokio::time::sleep(Duration::from_millis(50)).await;
    }
}

/// A stored model that cannot stand in for a test is known before anything is signed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stored_model_the_tests_cannot_start_from_is_said_before_the_first_signature() {
    let b = Bench::new("ahead-model", &["step"]).await;
    let (mut c, _a) = b.service(9).await;
    // A gauge reads the other way round than when the model was measured.
    let mut turned = rows();
    turned[0]["polarity"] = json!("negative");
    set_rows(&mut c, turned).await;
    let s = b.load(&mut c).await;
    let ahead = &s["to_sign"]["would_stop"];
    assert_eq!(ahead[0]["reason"], "model_mismatch", "{ahead}");
    assert_eq!(ahead[0]["test"], "Life 1", "{ahead}");
    let e = c
        .refused(
            "series.sign",
            json!({"digest": s["to_sign"]["digest"], "operator": PERSON}),
        )
        .await;
    assert_eq!(e["reason"], "would_stop", "{e}");
    set_rows(&mut c, rows()).await;
    let s = c.ok("series.status", json!({})).await;
    assert_eq!(s["to_sign"]["would_stop"], json!([]), "{s}");
}

/// Every module's own judgment of a run, in a series and out of one.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_is_judged_by_the_pass_conditions_the_series_was_signed_with() {
    let b = Bench::new("judged", &["step"]).await;
    let mut series = b.given();
    let asked = json!({"lines_percent": 90, "alarms": "recorded"});
    series["tests"][0]["recipes"] =
        json!([{"name": "run.pass_conditions", "version": 1, "parameters": asked}]);
    b.write("series.json", &series);
    // The other judge fails every run it is asked about, and is not asked.
    let (mut c, mut a) = b.service(0).await;
    let e = a
        .refused("run.judge", json!({"module": "mimo_random"}))
        .await;
    assert_eq!(e["reason"], "no_run", "{e}");
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    let record = entries(&mut c).await;
    let ran = record
        .iter()
        .find(|e| e["rule"] == "run_completed")
        .unwrap();
    let verdict = &ran["saw"]["verdicts"][0];
    assert_eq!(verdict["verdict"], "pass", "{verdict}");
    assert_eq!(verdict["judged_by"], "control service", "{verdict}");
    let folder = ran["saw"]["folder"].clone();

    // The same run again, by anybody who may read, by its folder and by its module.
    for which in [json!({"folder": folder}), json!({"module": "mimo_random"})] {
        let mut p = which.clone();
        p["parameters"] = asked.clone();
        let v = a.ok("run.judge", p).await;
        b.schema.assert_valid(&v, Some("runJudgeResult"));
        assert_eq!(v["seal"], verdict["seal"], "{which}: {v}");
        let longer = json!({"full_level_s": 1000});
        let mut p = which;
        p["parameters"] = longer;
        let v = a.ok("run.judge", p).await;
        assert_eq!(v["verdict"], "fail", "{v}");
    }
    for p in [
        json!({}),
        json!({"folder": folder, "module": "mimo_random"}),
        json!({"folder": folder, "parameters": {"lines_percent": 0}}),
        json!({"folder": folder, "parameters": {"within_db": 3}}),
    ] {
        let e = a.refused("run.judge", p.clone()).await;
        assert_eq!(e["reason"], "bad_params", "{p}: {e}");
    }
    let e = a.refused("run.judge", json!({"module": "random"})).await;
    assert_eq!(e["reason"], "no_run", "{e}");
    // A folder that is no run's, and for an agent one outside the data folder.
    let e = c.refused("run.judge", json!({"folder": "/"})).await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    let e = a.refused("run.judge", json!({"folder": "/"})).await;
    assert_eq!(e["reason"], "path_outside_data_root", "{e}");
}

/// A judged limit gauge is read from the run's recorded inputs, so a series that asks for it
/// records them, though the prepared setup and its tailored revision both had it off. The
/// writer is slow, far behind the run, and the record is whole all the same.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_judged_limit_gauge_is_recorded_though_the_setups_had_the_recording_off() {
    let (mut c, s) = judged_with_the_recording_off("recorded", 600.0).await;
    assert_eq!(s["state"], "completed", "{s}");
    let record = entries(&mut c).await;
    let ran = record
        .iter()
        .find(|e| e["rule"] == "run_completed")
        .unwrap();
    let checks = ran["saw"]["verdicts"][0]["checks"].as_array().unwrap();
    let limit = checks
        .iter()
        .find(|k| k["criterion"] == "limit gauge inside its limit")
        .unwrap_or_else(|| panic!("{checks:?}"));
    assert_eq!(limit["result"], "pass", "{limit}");
}

/// A writer so far behind that samples were lost leaves a limit gauge that cannot be read
/// through: the run is not a pass, and the series waits for a person with the reason.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_run_whose_recording_lost_samples_is_not_judged_and_the_series_stops() {
    let (_c, s) = judged_with_the_recording_off("lost", 0.0).await;
    assert_ne!(s["state"], "completed", "{s}");
    assert_eq!(s["stop"]["rule"], "run_not_judged", "{s}");
    let why = s["stop"]["why"].to_string();
    assert!(why.contains("the recorded inputs have a gap"), "{why}");
}

/// One test of it on a slow disk, with room for `buffer_s` seconds of samples: the client
/// and where the series rests.
async fn judged_with_the_recording_off(name: &str, buffer_s: f64) -> (Client, Value) {
    // A limit far above what the gauge reads.
    let mut b = Bench::on(name, &["step"], &five_gauges(), Some(1000.0)).await;
    b.buffer_s = buffer_s;
    b.write_delay = Duration::from_millis(3);
    let off = json!({"streams": false});
    // With 16 frames a loop the pre-run checks warn of a 3 dB margin, and nothing that warns
    // is started.
    let quiet = |setup: &mut Value| {
        setup["record"] = off.clone();
        setup["channels"]["limits"][0]["abort_margin_db"] = json!(4.5);
    };
    let mut series = b.given();
    series["tests"][0]["recipes"] = json!([{"name": "run.pass_conditions", "version": 1,
                "parameters": {"lines_percent": 90, "alarms": "recorded"}}]);
    quiet(&mut series["tests"][0]["setup"]);
    b.write("series.json", &series);
    let path = b.prepared().join("revisions/1.json");
    let mut revision: Value =
        serde_json::from_str(&std::fs::read_to_string(path).unwrap()).unwrap();
    quiet(&mut revision["setup"]);
    b.write("revisions/1.json", &revision);

    let (mut c, _a) = b.service(0).await;
    under_way(&b, &mut c).await;
    let s = rests(&mut c).await;
    (c, s)
}

/// The status once what waits to be signed can be read.
async fn shown(c: &mut Client) -> Value {
    loop {
        let s = rests(c).await;
        let sign = &s["to_sign"];
        if sign.is_null() || !sign["sheet"].is_null() || !sign["not_shown"].is_null() {
            return s;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
}

/// The words of a sheet's row.
fn said(status: &Value, test: usize, row: &str) -> String {
    let rows = &status["to_sign"]["sheet"]["tests"][test]["rows"];
    let found = rows.as_array().unwrap().iter().find(|r| r["name"] == row);
    found.unwrap_or_else(|| panic!("{row}: {rows}"))["words"].to_string()
}

/// A person signs what they are shown, so a test is shown whole and in its own numbers.
#[tokio::test(flavor = "multi_thread")]
async fn what_a_test_will_play_is_shown_in_engineering_units_before_the_first_signature() {
    let b = Bench::on("shown", &["step", "step"], &five_gauges(), Some(50.0)).await;
    let mut given = b.given();
    // The second test is 3 dB up.
    let up = |v: &mut Value| *v = json!(v.as_f64().unwrap() * 10f64.powf(0.3));
    for part in ["re", "im"] {
        let r = &mut given["tests"][1]["setup"]["reference"][part];
        r.as_array_mut().unwrap().iter_mut().for_each(up);
    }
    given["tests"][1]["issued"] = issued(&given["tests"][1]["setup"]);
    given["series"]["tests"][0]["note"] = json!("Handle with care");
    b.write("series.json", &given);
    let (mut c, _a) = b.service(9).await;
    let s = b.load(&mut c).await;
    assert_eq!(s["to_sign"]["not_shown"], Value::Null);

    let level = |i: usize| -> f64 {
        let w = said(&s, i, "Full Level");
        assert!(w.contains(" g rms"), "{w}");
        let at = w.find(" g rms").unwrap();
        w[..at].rsplit(' ').next().unwrap().parse().unwrap()
    };
    let db = 20.0 * (level(1) / level(0)).log10();
    assert!((db - 3.0).abs() < 0.1, "{db} dB apart");
    let first = said(&s, 0, "Levels, in Order");
    assert!(
        first.contains("Full level") && first.contains("12 s"),
        "{first}"
    );
    for (row, words) in [
        ("Specification", "Life 1, revision B"),
        ("Plays", "Hz, on 4 drives"),
        ("Alarm Lines", "dB"),
        ("Abort Lines", "ramps down in"),
        ("Limit Gauges", "held under 50 g²/Hz"),
        ("Drives", "V rms"),
        (
            "Exposes the Article To",
            "two low-level checks, each about 40 s at its level",
        ),
        ("Passes If", RECIPE),
        ("Starts", "Start From the Model"),
    ] {
        let w = said(&s, 0, row);
        assert!(w.contains(words), "{row}: {w}");
    }
    let sheet = &s["to_sign"]["sheet"];
    let notes = sheet["tests"][0]["notes"].to_string();
    assert!(
        notes.contains("Handle with care") && notes.contains("within 3 dB"),
        "{notes}"
    );
    assert!(sheet["notes_are"]
        .as_str()
        .unwrap()
        .contains("Not part of what is signed"));
    let rows = sheet["tests"][0]["rows"].to_string();
    assert!(
        !rows.contains("within 3 dB"),
        "an author's words among what is signed: {rows}"
    );

    // The example of a sheet the clients are tested with.
    let golden =
        Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/series_sheet.json");
    if std::env::var_os("HERTZFORGE_WRITE_SERIES_GOLDEN").is_some() {
        let text = serde_json::to_string_pretty(sheet).unwrap() + "\n";
        std::fs::write(&golden, text).unwrap();
    }
    let mut held: Value = serde_json::from_str(&std::fs::read_to_string(&golden).unwrap()).unwrap();
    held["model"] = sheet["model"].clone();
    assert_eq!(&held, sheet, "the golden sheet is not the service's");

    // Every value of the setup that says what is played or what stops it is in the words.
    let rows = |s: &Value| s["to_sign"]["sheet"]["tests"][0]["rows"].clone();
    let was = rows(&s);
    for (at, value) in [
        ("/channels/controls/0/abort_db", json!([5, 6])),
        ("/channels/controls/0/alarm_db", json!([2, 3])),
        ("/channels/drives/0/ceiling_vrms", json!(1.234)),
        ("/channels/limits/0/ceiling", json!(49)),
        ("/channels/limits/0/abort_margin_db", json!(2.5)),
        (
            "/schedule/levels",
            json!([{"db": -9, "dwell_s": 7}, {"db": 0}]),
        ),
        ("/control/shutdown_ramp_s", json!(1.25)),
        ("/control/max_loops_out", json!(7)),
    ] {
        let mut given = given.clone();
        let (parent, key) = at.rsplit_once('/').unwrap();
        let setup = &mut given["tests"][0]["setup"];
        if setup.pointer(parent).is_none() {
            setup[parent.trim_start_matches('/')] = json!({});
        }
        setup.pointer_mut(parent).unwrap()[key] = value;
        b.write("series.json", &given);
        let s = b.load(&mut c).await;
        assert_ne!(rows(&s), was, "{at} changed and no word did");
    }

    // What was shown has changed with the channel table: it is read again before it is signed.
    b.write("series.json", &given);
    let s = b.load(&mut c).await;
    let mut table = b.rows();
    table[4]["description"] = json!("Another shaker");
    let set = |r: &Value, t: &Value| json!({"revision": r["revision"], "channels": t});
    let r = c.ok("channels.get", json!({})).await;
    c.ok("channels.set", set(&r, &table)).await;
    let sign = json!({"digest": s["to_sign"]["digest"], "operator": PERSON});
    let e = c.refused("series.sign", sign.clone()).await;
    assert_eq!(e["reason"], "not_what_is_signed", "{e}");
    let s = c.ok("series.status", json!({})).await;
    let drives = said(&s, 0, "Drives");
    assert!(drives.contains("Another shaker"), "{drives}");

    // A gauge its table no longer has: the test cannot be shown, so it is not signed.
    table.as_array_mut().unwrap().remove(0);
    let r = c.ok("channels.get", json!({})).await;
    c.ok("channels.set", set(&r, &table)).await;
    c.refused("series.sign", sign.clone()).await;
    let e = c.refused("series.sign", sign).await;
    assert_eq!(e["reason"], "not_shown", "{e}");
    let s = c.ok("series.status", json!({})).await;
    assert_eq!(s["state"], "unsigned");
    assert_eq!(s["to_sign"]["sheet"], Value::Null, "{s}");
}

/// Two neighbors in the last digit are two references, each signed as its own; what a restart reads
/// back is the one that was signed.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_reference_is_signed_and_read_back_to_its_last_digit() {
    let b = Bench::new("neighbors", &["step"]).await;
    let mut series = b.given();
    let text = std::fs::read_to_string(b.prepared().join("revisions/1.json")).unwrap();
    let mut revision: Value = serde_json::from_str(&text).unwrap();
    // Between two gauges, at the first line. The files hold the digits themselves.
    let mark = json!("the number");
    series["tests"][0]["setup"]["reference"]["im"][1] = mark.clone();
    revision["setup"]["reference"]["im"][1] = mark.clone();
    let hold = |number: &str| {
        for (name, v) in [("series.json", &series), ("revisions/1.json", &revision)] {
            let text = v.to_string().replace(&mark.to_string(), number);
            assert!(text.contains(number), "{name}");
            std::fs::write(b.prepared().join(name), text).unwrap();
        }
    };
    let (mut c, a) = b.service(9).await;
    hold("-2.391738419532595e-9");
    let other = b.load(&mut c).await;
    hold("-2.3917384195325952e-9");
    let one = b.load(&mut c).await;
    assert_ne!(
        other["digest"], one["digest"],
        "two numbers, two references"
    );
    let s = b.load(&mut c).await;
    assert!(one["digest"].is_string(), "{one}");
    assert_eq!(s["digest"], one["digest"]);
    assert_eq!(s["to_sign"]["digest"], one["to_sign"]["digest"]);
    sign(&mut c, &s, json!({})).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "waiting_for_signature", "{s}");
    let second = s["to_sign"]["digest"].clone();
    assert!(
        second.is_string() && second != one["to_sign"]["digest"],
        "{s}"
    );
    let folder = b.folder(&s);
    written(&mut c, &folder).await;
    copy(&folder, &b.dir.join("series/restarted"));
    drop((c, a));

    let (mut c, _a) = b.service(9).await;
    let s = c.ok("series.load", json!({"resume": "restarted"})).await;
    assert_eq!(s["digest"], one["digest"], "{s}");
    assert_eq!(s["to_sign"]["digest"], second, "{s}");
    let untouched = json!({"untouched": {"reason": "Nothing was moved since the survey"}});
    sign(&mut c, &s, untouched).await;
}

/// The station faults with a test at full level: the drive is let go, the series says what
/// happened and waits, and nothing plays until a person has let it check the article again.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_station_fault_during_a_test_stops_the_series_for_a_person() {
    let mut b = Bench::new("fault", &["step"]).await;
    let fault = Arc::new(AtomicBool::new(false));
    b.fault = Some(fault.clone());
    let (mut c, _a) = b.service(9).await;
    under_way(&b, &mut c).await;
    loop {
        let st = c.ok("mimo_random.status", json!({})).await;
        let s = c.ok("series.status", json!({})).await;
        assert_eq!(s["state"], "running", "{s}");
        if st["phase"] == "full_level" {
            break;
        }
        tokio::time::sleep(Duration::from_millis(20)).await;
    }
    fault.store(true, Ordering::SeqCst);
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "stopped", "{s}");
    assert_eq!(s["stop"]["rule"], "run_ended", "{s}");
    let why = s["stop"]["why"].to_string();
    assert!(
        why.contains("station faulted") && why.contains("taken to zero"),
        "{why}"
    );
    let ended = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(ended["end"]["outcome"], "fault", "{ended}");
    let go = json!({"choice": "again", "reason": "The module is back", "operator": PERSON,
                    "untouched": {"reason": "Nobody went near it"}});
    tokio::time::sleep(Duration::from_millis(500)).await;
    let st = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(
        st["run_id"], ended["run_id"],
        "nothing plays while it waits"
    );

    // Released, the article is checked first; then the test runs to its end.
    c.ok("series.release", go).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
}

/// Not signing is an act of its own: it drives nothing and says so.
#[tokio::test(flavor = "multi_thread")]
async fn a_signature_can_be_declined_and_a_series_put_down() {
    let b = Bench::new("declined", &["step", "step"]).await;
    let (mut c, mut a) = b.service(9).await;
    b.load(&mut c).await;
    for m in ["series.decline", "series.unload"] {
        let e = a.refused(m, json!({"operator": PERSON})).await;
        assert_eq!(e["reason"], "person_only", "{m}: {e}");
        let e = c.refused(m, json!({"operator": " "})).await;
        assert_eq!(e["reason"], "no_name", "{m}: {e}");
    }
    // Nor does a second person, whose hands are not on the seat.
    let at = b.at.lock().unwrap().unwrap();
    let mut other = Client::connect(at).await;
    for m in ["series.decline", "series.unload"] {
        let e = other.refused(m, json!({"operator": "Sam Person"})).await;
        assert_eq!(e["reason"], "not_controller", "{m}: {e}");
    }
    let no = json!({"operator": PERSON, "reason": "The level is too high"});
    let s = c.ok("series.decline", no.clone()).await;
    assert_eq!(s["state"], "ended");
    assert_eq!(
        s["outcome"],
        "Ended: Robin Person did not sign the series. Nothing was driven."
    );
    let record = entries(&mut c).await;
    let d = record.iter().find(|d| d["rule"] == "declined").unwrap();
    assert_eq!(d["reason"], "The level is too high");

    // Put down unsigned, and once signed; it can be taken up again.
    for signed in [false, true] {
        let s = b.load(&mut c).await;
        let folder = s["folder"].as_str().unwrap().to_owned();
        if signed {
            sign_only(&mut c, &s).await;
        }
        let s = c
            .ok(
                "series.unload",
                json!({"operator": PERSON, "reason": "Not today"}),
            )
            .await;
        assert_eq!(s["state"], "none", "{s}");
        let e = c.refused("series.start", json!({})).await;
        assert_eq!(e["reason"], "no_series");
        let l = c.ok("series.list", json!({})).await;
        let kept = l["saved"].as_array().unwrap();
        let kept = kept.iter().find(|k| k["folder"] == folder).unwrap();
        assert_eq!(kept["put_down"], true, "{l}");
        let s = c.ok("series.load", json!({"resume": folder})).await;
        assert_eq!(s["state"], if signed { "ready" } else { "unsigned" });
        let record = entries(&mut c).await;
        let d = record.iter().find(|d| d["rule"] == "put_down").unwrap();
        assert_eq!(
            (&d["did"], &d["reason"]),
            (
                &json!("Puts the series down. Nothing was driven"),
                &json!("Not today")
            )
        );
    }

    // At the second signature one test is not signed: it stops there, and nothing plays.
    c.ok("series.start", json!({})).await;
    let s = shown(&mut c).await;
    assert_eq!(s["state"], "waiting_for_signature");
    assert_eq!(s["to_sign"]["sheet"]["tests"].as_array().unwrap().len(), 2);
    // What a report draws and says is kept: each gauge's unit, and the terms that were signed.
    let record = entries(&mut c).await;
    let predicted = record.iter().find_map(|d| d["saw"].get("prediction"));
    assert_eq!(predicted.unwrap()["gauges"][0]["unit"], "g");
    let folder = b.dir.join("series").join(s["folder"].as_str().unwrap());
    let kept = std::fs::read_dir(folder).unwrap().filter_map(Result::ok);
    let kept = kept.map(|f| f.path()).filter(|f| {
        let name = f.file_name().unwrap().to_string_lossy();
        name.starts_with("state-")
    });
    let held: Value = serde_json::from_slice(&std::fs::read(kept.max().unwrap()).unwrap()).unwrap();
    let terms = &held["memory"]["signatures"][0]["sheet"]["terms"];
    assert!(terms.as_array().is_some_and(|t| !t.is_empty()), "{terms}");
    let w = said(&s, 1, "Specification");
    assert!(
        w.contains("Tailored: revision B-t1") && w.contains("Notch, 399 to 431 Hz"),
        "{w}"
    );
    let mut one = no;
    one["test"] = json!("Life 2");
    c.ok("series.decline", one).await;
    let s = rests(&mut c).await;
    assert_eq!(s["stop"]["rule"], "revision_declined", "{s}");
    assert_eq!(s["stop"]["test"], "Life 2");
    let run = c.ok("mimo_random.status", json!({})).await;
    assert_eq!(run["run_id"], Value::Null, "nothing was driven: {run}");
    let left = json!({"choice": "leave_out", "reason": "Not wanted", "operator": PERSON});
    c.ok("series.release", left).await;
    let s = shown(&mut c).await;
    assert_eq!(s["state"], "waiting_for_signature");
    assert_eq!(s["to_sign"]["sheet"]["tests"].as_array().unwrap().len(), 1);
    b.assert_events(&c);
}

/// A plan as the board's builder writes it, every term left at its cautious value.
fn plan(b: &Bench, hash: &Value) -> Value {
    let tests = ["Life 1", "Life 2", "Life 3"].map(|n| {
        json!({"name": n, "module": "mimo_random",
               "specification": {"name": "Bracket Life", "revision": "B"},
               "setup": b.setup(false), "start_mode": "step",
               "conditions": {"lines_percent": 90, "alarms": "recorded"}})
    });
    json!({"format": "hertzforge-series-plan/1", "name": "Bracket, by hand",
           "model": {"path": "prepared/model", "content_hash": hash},
           "policy": {"by": "A. Engineer", "two_people": "not_required"},
           "tests": tests})
}

/// An agent proposes the series and its loading, and the person's approvals do both. Signing it
/// stays the person's, with the seat in their hand; what was made is then put away again.
async fn proposed_and_loaded(b: &Bench, c: &mut Client, a: &mut Client, plan: &Value) {
    let to = json!({"to": AGENT, "level": 2, "scope": "until_taken_back", "stop_on": []});
    c.ok("seat.hand_off", to).await;
    let build = json!({"kind": "act", "method": "series.build", "params": {"plan": plan}});
    let q = a.ok("seat.request", build).await;
    let done = c.ok("seat.approve", json!({"id": q["id"]})).await;
    let path = done["request"]["act"]["result"]["path"].clone();
    assert_eq!(path, "prepared/bracket-by-hand", "{done}");
    let load =
        |path: &Value| json!({"kind": "act", "method": "series.load", "params": {"path": path}});
    // A series' folder is named as the listing names it, and never outside the data folder.
    for out in ["../elsewhere", "/etc"] {
        let e = a.refused("seat.request", load(&json!(out))).await;
        assert_eq!(e["reason"], "path_outside_data_root", "{out}: {e}");
    }
    let load = load(&path);
    let q = a.ok("seat.request", load).await;
    let done = c.ok("seat.approve", json!({"id": q["id"]})).await;
    let state = &done["request"]["act"]["result"]["state"];
    assert_eq!(*state, "unsigned", "{done}");
    c.ok("seat.take_back", json!({})).await;
    c.ok("series.unload", json!({"operator": PERSON})).await;
    std::fs::remove_dir_all(b.prepared().join("bracket-by-hand")).unwrap();
}

/// A person makes, signs and runs three tests with no file written by hand.
#[tokio::test(flavor = "multi_thread")]
async fn a_series_built_from_a_plan_is_signed_and_run() {
    let b = Bench::new("built", &["step"]).await;
    let (mut c, mut a) = b.service(9).await;
    let l = c.ok("series.list", json!({})).await;
    b.schema.assert_valid(&l, Some("seriesListResult"));
    let model = &l["models"][0];
    assert_eq!(model["path"], "prepared/model", "{l}");
    assert_eq!(
        (&model["design"], &model["unit"]),
        (&json!("Bracket"), &json!("SN 1"))
    );
    let mut good = plan(&b, &model["content_hash"]);
    // A long measurement of the noise: the check is asked for once the run holds for it.
    good["tests"][0]["setup"]["identification"]["noise_frames"] = json!(400);

    let e = a.refused("series.build", json!({"plan": good})).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    proposed_and_loaded(&b, &mut c, &mut a, &good).await;
    let with = |f: &dyn Fn(&mut Value)| {
        let mut p = good.clone();
        f(&mut p);
        json!({ "plan": p })
    };
    for (bad, says) in [
        (with(&|p| p["on_comparred"] = json!("step")), "on_comparred"),
        (with(&|p| p["policy"]["by"] = json!(" ")), "Nobody is named"),
        (
            with(&|p| p["tests"][1]["specification"]["revision"] = json!("")),
            "Life 2 does not say which revision",
        ),
        (
            with(&|p| p["tests"][2]["name"] = json!("Life 1")),
            "one name",
        ),
        (with(&|p| p["tests"] = json!([])), "at least one test"),
        (
            with(&|p| p["tests"][0]["setup"]["schedule"]["full_level_s"] = json!(0)),
            "Life 1",
        ),
        (
            // The pre-run check would stop the series before Life 3, so it is not built.
            with(&|p| {
                p["tests"][2]["setup"]["channels"]["controls"][0]["alarm_db"] = json!([7, 7]);
            }),
            "Life 3: Channel 1's alarm band is wider",
        ),
        (
            with(&|p| p["tests"][0]["conditions"]["lines"] = json!(90)),
            "lines",
        ),
        (
            with(&|p| p["policy"]["drive_percent"] = json!(140)),
            "at most 100 percent",
        ),
        (
            with(&|p| p["model"]["content_hash"] = json!("another")),
            "not the one that was chosen",
        ),
        (
            // Four controls on two drives: run by hand it only warns.
            with(&|p| {
                let drives = &mut p["tests"][1]["setup"]["channels"]["drives"];
                *drives = json!([drives[0], drives[1]]);
            }),
            "Life 2: its reference asks for more than its drives can give at once (4 controls, 2 \
             drives)",
        ),
        (
            with(&|p| {
                let s = &mut p["tests"][1]["setup"];
                s["space"] = json!({"kind": "virtual", "dofs": ["X"],
                    "response_transform": {"rows": 1, "cols": 4, "values": [0.25, 0.25, 0.25, 0.25]}});
                let held = &s["reference"];
                let f = held["freqs_hz"].clone();
                let lines = f.as_array().unwrap().len();
                s["reference"] = json!({"kind": "inline", "freqs_hz": f, "n": 1,
                    "re": vec![1e-3; lines], "im": vec![0.0; lines]});
            }),
            "Life 2: this setup cannot be used: it controls motions worked out from several gauges",
        ),
    ] {
        let e = c.refused("series.build", bad).await;
        assert_eq!(e["reason"], "bad_plan", "{e}");
        let said = e["message"].as_str().unwrap();
        assert!(said.contains(says), "{says}: {said}");
    }
    let e = c
        .refused(
            "series.build",
            with(&|p| p["model"]["path"] = json!("../elsewhere")),
        )
        .await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    // A plan nobody has finished: what its setups come to is said with the rest, so a screen can
    // ask while it is filled, and with no name nothing is ever built.
    let unfinished = with(&|p| {
        p["name"] = json!("");
        p["model"] = json!({"path": "", "content_hash": ""});
        p["tests"][2]["setup"]["channels"]["controls"][0]["alarm_db"] = json!([7, 7]);
    });
    let e = c.refused("series.build", unfinished).await;
    let found = e["detail"]["problems"]
        .as_array()
        .or(e["problems"].as_array());
    let found: Vec<&str> = (found.unwrap().iter())
        .map(|p| p["reason"].as_str().unwrap())
        .collect();
    assert_eq!(found, ["no_name", "model_not_read", "would_stop"], "{e}");
    // One that wants nothing but its name says only that, and still writes nothing.
    let nameless = with(&|p| p["name"] = json!(""));
    let e = c.refused("series.build", nameless).await;
    let found = e["detail"]["problems"]
        .as_array()
        .or(e["problems"].as_array())
        .unwrap();
    assert_eq!(found.len(), 1, "{e}");
    assert_eq!(found[0]["reason"], "no_name", "{e}");
    let kept = || {
        let all = std::fs::read_dir(b.prepared()).unwrap().flatten();
        all.filter(|f| f.path().join("series.json").exists())
            .count()
    };
    assert_eq!(kept(), 0, "a refused plan leaves nothing");

    let built = c.ok("series.build", json!({"plan": good})).await;
    assert_eq!(built["path"], "prepared/bracket-by-hand");
    // Built again, it is another folder: the first is not written over. A path from a system
    // that writes backslashes is taken, and kept as every listing names it.
    let mut far = good.clone();
    far["model"]["path"] = json!("prepared\\model");
    let again = c.ok("series.build", json!({"plan": far})).await;
    assert_eq!(again["path"], "prepared/bracket-by-hand-2");
    assert_eq!(kept(), 2);
    let plan = std::fs::read(b.prepared().join("bracket-by-hand-2/plan.json")).unwrap();
    let plan: Value = serde_json::from_slice(&plan).unwrap();
    assert_eq!(plan["model"]["path"], "prepared/model");
    let l = c.ok("series.list", json!({})).await;
    let mut paths = Vec::new();
    for list in ["prepared", "models"] {
        paths.extend(
            l[list]
                .as_array()
                .unwrap()
                .iter()
                .map(|p| p["path"].clone()),
        );
    }
    assert!(paths.contains(&json!("prepared/model")), "{l}");
    assert!(!json!(paths).to_string().contains('\\'), "{l}");

    let s = c
        .ok("series.load", json!({"path": "prepared\\bracket-by-hand"}))
        .await;
    b.schema.assert_valid(&s, Some("seriesStatus"));
    assert_eq!(s["runs"], json!({"done": 0, "of": 3}));
    let terms = s["given"].to_string();
    for share in ["70 percent", "80 percent"] {
        assert!(terms.contains(share), "{terms}");
    }
    sign(&mut c, &s, json!({})).await;
    c.ok("series.start", json!({})).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "waiting_for_signature", "{s}");
    let untouched = json!({"untouched": {"reason": "Nothing was moved since the survey"}});
    sign(&mut c, &s, untouched).await;
    let s = rests(&mut c).await;
    assert_eq!(s["state"], "completed", "{s}");
    assert_eq!(s["runs"], json!({"done": 3, "of": 3}));
}

/// The report said it after the series had run; the person decides at the signature.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_first_signature_says_when_the_models_own_closing_check_was_not_current() {
    let b = Bench::new("closing", &["step"]).await;
    let (mut c, _) = b.service(0).await;
    let model = |s: &Value| s["to_sign"]["sheet"]["model"].as_array().unwrap().clone();
    assert_eq!(model(&b.load(&mut c).await).len(), 1);
    let leave = json!({"operator": PERSON, "reason": "Another model"});
    c.ok("series.unload", leave).await;
    // The same measurement, with a closing check in which the article had changed.
    let at = b.prepared().join("model").join("model.json");
    let mut h: Value = serde_json::from_str(&std::fs::read_to_string(&at).unwrap()).unwrap();
    h["surveys"]["closing"] = json!({"started": {"unix": 1.8e9}, "time_at_level_s": 2.0});
    h["surveys"]["closing_reading"] = json!({
        "method": "example/1", "whole_band_median": 0.4,
        "worst_third_octave": {"center_hz": 500, "value": 0.6}, "resonance_shifts": [],
        "resonances_appeared": [], "resonances_gone": [], "significant_line_fraction": 0.9});
    let hash = hertzforge_article_model::content_hash(&h.to_string()).unwrap();
    h["content_hash"] = json!(hash);
    std::fs::write(&at, h.to_string()).unwrap();
    b.prepare(&["step"], &hash);
    let s = b.load(&mut c).await;
    let said = model(&s);
    let words = said[1].as_str().unwrap();
    assert!(
        words.contains("read Changed") && words.contains("decide here"),
        "{words}"
    );
}
