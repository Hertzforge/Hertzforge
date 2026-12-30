//! A stored model in a single-shaker module over the protocol: the structure, the bench
//! and the cases every module that takes one is held to. A module's test file gives a
//! [`Kind`] and names each case; what only that module does stays in its file.

use super::schema::Schema;
use super::{options, plant_row, serve, Client, Event};
use hertzforge_hal_sim::plants::{modal_4x4_moved, NamedPlant, StandardPlant, MOVED_MODE};
use hertzforge_hal_sim::{Discretization, ModalPlant, ModalSoftening, PlantModel};
use hertzforge_station::StationBuildError;
use sds_control::agent_client::{AgentClient, FixedCeiling};
use sds_control::seat::Level;
use sds_control::server::{self, Service};
use sds_control::station::FixedScanner;
use sds_control::stored_model::fault_injection::{self, At};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Duration;
use tokio::net::TcpListener;

/// What the cases need to know of a module.
pub struct Kind {
    /// The module, as its methods begin.
    pub module: &'static str,
    /// A test on [`BAND`] at [`FS`] whose first level is `first_level_db`.
    pub config: fn() -> Value,
    /// The same test, asking for lines below the band that was measured.
    pub wider: fn() -> Value,
    /// The channel table: the gauges, then the one shaker, row 3.
    pub rows: fn() -> Value,
    /// What `<module>.reference.import` takes, for a module whose configuration names a
    /// stored reference.
    pub reference: Option<fn() -> Value>,
    /// The phase of a run at a level under the full one.
    pub at_a_level: &'static str,
    pub first_level_db: f64,
    /// Every phase in which the test itself drives or waits to.
    pub under_way: &'static [&'static str],
    /// The state object in the schema.
    pub state: &'static str,
    /// Whether the module offers a start at level.
    pub starts_at_level: bool,
}

impl Kind {
    /// The mode that leaves out the most of what the module offers to leave out.
    fn shortest(&self) -> &'static str {
        if self.starts_at_level {
            "start_at_level"
        } else {
            "step"
        }
    }

    /// The refusal of a start at level that is refused for `reason` where it is offered.
    fn no_start(&self, reason: &'static str) -> &'static str {
        if self.starts_at_level {
            reason
        } else {
            "start_at_level_not_offered"
        }
    }
}

pub const LONG: Duration = Duration::from_secs(600);
pub const AGENT: &str = "Bench agent";
pub const FS: f64 = 4096.0;
pub const NPTS: usize = 2048;
pub const BAND: (f64, f64) = (160.0, 1500.0);
/// The softening modes' largest drop in frequency; at their reference amplitude they
/// lose half of it.
pub const SOFTENING: f64 = 0.01;
/// The drive the softening's reference amplitude is taken at, V rms.
pub const DRIVE_VRMS: f64 = 0.5;

pub fn modal(p: NamedPlant) -> ModalPlant {
    match p.model {
        PlantModel::Modal(m) => m,
        _ => panic!("a modal structure"),
    }
}

/// The structure with every mode in the band softening, and every output `gain` times
/// as sensitive.
pub fn softening(p: NamedPlant, gain: f64) -> ModalPlant {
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
pub fn structure_file(dir: &Path, name: &str, p: &ModalPlant) -> (String, String) {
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

/// Two controls and the one shaker.
pub fn rows() -> Value {
    let mut rows: Vec<Value> = (1..=2).map(|k| plant_row(k, "control", k, "X+")).collect();
    for r in &mut rows {
        r["channel_type"] = json!("acceleration");
    }
    rows.push(plant_row(3, "drive", 5, "Z+"));
    Value::from(rows)
}

pub fn identity(serial: &str) -> Value {
    json!({"design": {"name": "Bracket", "part_number": "B-1", "revision": "A"},
           "unit": {"serial": serial}, "fixture": {"name": "Plate"},
           "mounting": {"torque": "12 N m"}})
}

/// The name the person at the seat types.
pub const PERSON: &str = "Robin Person";

/// A person's word on a hold.
pub fn signed(reason: &str) -> Value {
    json!({"reason": reason, "operator": PERSON})
}

pub fn without_untouched(mut load: Value) -> Value {
    let l = load.as_object_mut().unwrap();
    l.remove("untouched");
    l.remove("operator");
    load
}

/// A load without the content hash and the mode: a preview's members.
pub fn preview_of(load: &Value) -> Value {
    let mut p = load.clone();
    let m = p.as_object_mut().unwrap();
    m.remove("content_hash");
    m.remove("mode");
    m.remove("operator");
    p
}

/// A client on the bench, asking of its module by the last words of a method's name.
pub struct Seated {
    pub kind: &'static Kind,
    pub client: Client,
}

impl std::ops::Deref for Seated {
    type Target = Client;
    fn deref(&self) -> &Client {
        &self.client
    }
}

impl std::ops::DerefMut for Seated {
    fn deref_mut(&mut self) -> &mut Client {
        &mut self.client
    }
}

impl Seated {
    pub fn name(&self, words: &str) -> String {
        format!("{}.{words}", self.kind.module)
    }

    pub async fn done(&mut self, words: &str, params: Value) -> Value {
        let method = self.name(words);
        self.client.ok(&method, params).await
    }

    pub async fn not_done(&mut self, words: &str, params: Value) -> Value {
        let method = self.name(words);
        self.client.refused(&method, params).await
    }

    /// Configure, with the module's reference named in `config` where it has one.
    pub async fn configure(&mut self, mut config: Value) {
        if let Some(reference) = self.kind.reference {
            let r = self.done("reference.import", reference()).await;
            config["reference"] = json!({"sha256": r["reference"]["sha256"]});
        }
        self.done("configure", json!({ "config": config })).await;
    }

    pub fn sent(&self, words: &str) -> Vec<&Event> {
        self.client.of_topic(&self.name(words))
    }
}

/// Fast enough for a test and slow enough for its live frames: they are sent five times a
/// second of the clock, and a simulator that is not held back is through a check burst, or
/// 24 s at full level, before the next one.
pub const PACED: f64 = 40.0;

/// A folder of this test's own.
pub struct Bench {
    pub kind: &'static Kind,
    pub dir: PathBuf,
    pub schema: Schema,
    /// Seconds of the simulated station in one of the clock's; 0 is as fast as it goes.
    pub speed: f64,
}

impl Bench {
    pub fn new(kind: &'static Kind, name: &str) -> Bench {
        let dir = std::env::temp_dir().join(format!(
            "{}-model-{name}-{}",
            kind.module,
            std::process::id()
        ));
        std::fs::remove_dir_all(&dir).ok();
        std::fs::create_dir_all(dir.join("models")).unwrap();
        Bench {
            kind,
            dir,
            schema: Schema::load(),
            speed: 0.0,
        }
    }

    pub fn seated(&self, client: Client) -> Seated {
        Seated {
            kind: self.kind,
            client,
        }
    }

    pub fn model(&self) -> PathBuf {
        self.dir.join("models").join("bracket")
    }

    pub fn structure(&self, name: &str, p: NamedPlant, gain: f64) -> (String, String) {
        structure_file(&self.dir, name, &softening(p, gain))
    }

    pub fn original(&self) -> (String, String) {
        self.structure("bracket", StandardPlant::Modal4x4.build(), 1.0)
    }

    pub async fn service(&self, structure: &(String, String)) -> Seated {
        self.service_and_agent(structure).await.0
    }

    /// A service of its own on `structure`, configured, with an agent client connected.
    pub async fn service_and_agent(&self, structure: &(String, String)) -> (Seated, Seated) {
        let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        )));
        let mut o = options(scanner, self.speed, LONG, Duration::from_secs(5));
        // Mixed Mode and TWR on the same structure as Random, and TWR on the controller's own engine.
        o.plant_file_in_mixed_and_twr = true;
        o.twr_engine = None;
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
        let a = self.seated(Client::connect(agents).await);
        let mut c = self.seated(Client::connect(serve(svc).await).await);
        c.ok("session.claim", json!({"name": "Shell"})).await;
        let plant = json!({"path": structure.0, "sha256": structure.1});
        let select = json!({"kind": "sim", "simulator": {"plant": plant}});
        c.ok("station.select", select).await;
        set_rows(&mut c, (self.kind.rows)()).await;
        c.configure((self.kind.config)()).await;
        (c, a)
    }

    /// Identify, store at the first level and stop. Answers the model's hash.
    pub async fn store(&self, structure: &(String, String)) -> String {
        let c = self.service(structure).await;
        self.store_from(c).await
    }

    /// The same from a service that is set up.
    async fn store_from(&self, mut c: Seated) -> String {
        let params = json!({"path": self.model(), "identity": identity("SN 1")});
        let e = c.not_done("model.store", params.clone()).await;
        assert_eq!(e["reason"], "wrong_state", "nothing is measured yet: {e}");
        c.done("start", json!({})).await;
        wait(&mut c, "a level", |d| d["phase"] == self.kind.at_a_level).await;
        let r = c.done("model.store", params.clone()).await;
        self.schema.assert_valid(&r, Some("mimoModelStoreResult"));
        assert_eq!(r["model"]["already_stored_at"], json!([]), "{r}");
        let e = c.not_done("model.store", params).await;
        assert_eq!(e["reason"], "model_exists", "{e}");
        let again = json!({"path": self.dir.join("models/again"), "identity": identity("SN 1")});
        let second = c.done("model.store", again).await;
        let at = &second["model"]["already_stored_at"];
        assert_eq!(at, &json!([self.model()]), "{second}");
        std::fs::remove_dir_all(self.dir.join("models/again")).unwrap();
        c.done("stop", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
        r["model"]["content_hash"].as_str().unwrap().to_owned()
    }

    pub fn load(&self, hash: &str, mode: &str) -> Value {
        json!({"path": self.model(), "content_hash": hash, "mode": mode,
               "identity": identity("SN 1"),
               "untouched": {"reason": "Nothing was moved since the survey"}, "operator": PERSON})
    }

    pub fn assert_states(&self, c: &Seated) {
        for topic in ["state", "model"] {
            for e in c.sent(topic) {
                self.schema.assert_valid(&e.msg, None);
            }
        }
        assert!(!c.sent("model").is_empty());
    }

    pub fn ledger(&self) -> Vec<Value> {
        let path = self.dir.join("models/bracket.ledger.json");
        let Ok(text) = std::fs::read_to_string(path) else {
            return Vec::new();
        };
        let v: Value = serde_json::from_str(&text).unwrap();
        v["entries"].as_array().unwrap().clone()
    }

    /// The holds in the service's register, whichever setup they are of.
    pub fn registered(&self) -> Vec<Value> {
        self.registered_in(&self.dir)
    }

    /// The same, of a service with its data under `root`.
    pub fn registered_in(&self, root: &Path) -> Vec<Value> {
        let Ok(all) = std::fs::read_dir(root.join("model_holds")) else {
            return Vec::new();
        };
        all.map(|f| f.unwrap().path())
            .filter(|p| p.extension().is_some_and(|e| e == "json"))
            .filter_map(|p| std::fs::read_to_string(p).ok())
            .filter_map(|t| serde_json::from_str::<Value>(&t).ok())
            .flat_map(|v| v["holds"].as_array().cloned().unwrap_or_default())
            .collect()
    }

    pub fn actions(&self) -> Vec<Value> {
        let of = |e: &Value| e["action"]["kind"].clone();
        self.ledger().iter().map(of).collect()
    }
}

impl Drop for Bench {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

pub async fn set_rows(c: &mut Client, rows: Value) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

pub async fn wait(c: &mut Seated, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let topic = c.name("state");
    let i = c
        .wait_for(what, LONG, |e| e.topic() == topic && pred(e.data()))
        .await;
    c.events[i].data().clone()
}

/// Start with a model loaded and hold for its check.
pub async fn start(c: &mut Seated) {
    c.done("start", json!({})).await;
    let held = wait(c, "the hold for the check", |d| d["phase"] == "model_check").await;
    assert_eq!(held["state"], "review", "{held}");
    assert_eq!(held["model"]["waiting"], "check", "{held}");
}

/// Start with a model loaded, and play the check once the run holds for it.
pub async fn start_and_check(c: &mut Seated) -> Value {
    start(c).await;
    c.done("model.check", json!({})).await;
    reading(c).await
}

pub async fn reading(c: &mut Seated) -> Value {
    let topic = c.name("model");
    let i = c
        .wait_for("the reading", LONG, |e| {
            let checks = &e.data()["model"]["checks"];
            e.topic() == topic && checks.as_array().is_some_and(|k| !k.is_empty())
        })
        .await;
    let m = c.events[i].data()["model"].clone();
    for check in m["checks"].as_array().unwrap() {
        assert_decided(check);
    }
    m
}

/// The number said beside a verdict is the one the verdict was decided on, so it is on the
/// verdict's side of the gates, or what else decided is said with it. Answers whether the
/// worst band of all the gauges together is on another side.
pub fn assert_decided(check: &Value) -> bool {
    let (d, read) = (&check["decided"], &check["reading"]);
    if read.is_null() {
        assert!(d.is_null(), "{check}");
        return false;
    }
    let of = |v: &Value| v["value"].as_f64().unwrap_or(0.0);
    let (whole, gauge) = (&read["worst_third_octave"], &read["worst_gauge"]);
    let worst = if of(gauge) > of(whole) { gauge } else { whole };
    assert_eq!(d["value"], worst["value"], "{check}");
    assert_eq!(d["center_hz"], worst["center_hz"], "{check}");
    assert_eq!(d["channel"], worst["channel"], "{check}");
    let gate = |at: &str| check["gates"][at].as_f64().unwrap();
    let side = |v: f64| match v {
        v if v > gate("changed_above") => "changed",
        v if v < gate("current_below") => "current",
        _ => "drifted",
    };
    let verdict = if check["verdict"] == "compared_only" {
        &check["would_read"]
    } else {
        &check["verdict"]
    };
    if !verdict
        .as_str()
        .is_some_and(|v| v.starts_with("not_judged"))
    {
        let expected = match d["by"].as_str().unwrap() {
            "value" => side(of(d)),
            "resonance" => "changed",
            "gauge_not_judged" => "drifted",
            by => panic!("decided by {by}: {check}"),
        };
        assert_eq!(verdict, expected, "{check}");
    }
    side(of(whole)) != side(of(d))
}

/// The run holds for a person, and nothing but the check burst was ever driven.
pub async fn assert_holds(c: &mut Seated, m: &Value) {
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    let e = c.not_done("proceed", json!({})).await;
    assert_eq!(e["reason"], "wrong_state", "{e}");
    c.pump(Duration::from_millis(300)).await;
    let now = c.done("state", json!({})).await;
    assert_eq!(now["state"], "review", "{now}");
    assert_eq!(now["phase"], "model_check", "{now}");
    assert_eq!(now["model"]["hold"], m["hold"]);
    let levels = c.kind.under_way;
    assert!(!c
        .sent("state")
        .iter()
        .any(|e| levels.contains(&e.data()["phase"].as_str().unwrap_or(""))));
}

pub async fn hand_over(p: &mut Client) {
    let hand_off = json!({"to": AGENT, "level": 3, "scope": "until_taken_back", "stop_on": []});
    p.ok_when_ready("seat.hand_off", hand_off, LONG).await;
}

/// An agent asks for a run and a person approves it.
pub async fn approved(p: &mut Seated, a: &mut Seated) {
    let ask = json!({"kind": "run", "module": p.kind.module});
    let r = a.ok("seat.request", ask).await;
    p.ok("seat.setup_ready", json!({})).await;
    p.ok("seat.approve", json!({"id": r["id"]})).await;
}

pub async fn a_moved_resonance_on_a_setup_nobody_vouched_for_holds_for_a_person(
    kind: &'static Kind,
) {
    let b = Bench::new(kind, "unsaid");
    let original = b.original();
    let hash = b.store(&original).await;
    let load = without_untouched(b.load(&hash, "step"));
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);

    let (mut p, mut a) = b.service_and_agent(&moved).await;
    hand_over(&mut p).await;
    a.done("model.load", load.clone()).await;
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
    let go_on = signed("Go on");
    let e = a.not_done("model.acknowledge", go_on).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    a.done("stop", json!({})).await;
    let end = wait(&mut a, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["model"]["acknowledged"], Value::Null);
    b.assert_states(&a);
    assert_eq!(b.actions(), ["stopped_for_person"]);

    // Nobody answered it, so the next run holds too, with nothing else to look at.
    let mut c = b.service(&original).await;
    let r = c.done("model.load", load.clone()).await;
    assert_eq!(r["model"]["history"]["open_hold"]["seq"], 1, "{r}");
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "compared_only", "{m}");
    assert_eq!(m["hold"]["because"], json!(["earlier_hold"]), "{m}");
    assert_holds(&mut c, &m).await;
    let mended = signed("The structure that was moved is off the table");
    c.done("model.acknowledge", mended).await;
    let s = wait(&mut c, "the first level", |d| d["phase"] == kind.at_a_level).await;
    assert_eq!(s["model"]["mode_in_force"], "step");
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    let answered = [
        "stopped_for_person",
        "stopped_for_person",
        "accepted_by_person",
    ];
    assert_eq!(b.actions(), answered);

    // Once answered, a run with nothing to look at goes on and nobody has to say so.
    let mut c = b.service(&original).await;
    c.done("model.load", load).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["hold"], Value::Null, "{m}");
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(b.actions().last().unwrap(), "ladder_run");
}

/// A load that names `mode` and asks for the check after the run, or for none.
pub fn with_after(mut load: Value, after: bool) -> Value {
    load["check_after"] = json!(after);
    load
}

/// The check after a run is compared with the one before it and written down, and the
/// next run takes it for its own. After a drive it is not taken.
pub async fn a_series_pays_for_one_check_between_two_runs(
    kind: &'static Kind,
    config: fn() -> Value,
) {
    let b = Bench::new(kind, "series");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let load = b.load(&hash, "step");
    let mut c = b.service(&structure).await;
    c.configure(config()).await;
    c.done("model.load", with_after(load.clone(), true)).await;
    start(&mut c).await;
    let recent = json!({"recent": true});
    let e = c.not_done("model.check", recent.clone()).await;
    assert_eq!(e["reason"], "no_recent_check", "{e}");
    c.done("model.check", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let checks = end["model"]["checks"].as_array().unwrap();
    assert_eq!(checks.len(), 2, "{end}");
    let after = &checks[1];
    assert_eq!(after["kind"], "after_test", "{after}");
    assert_eq!(after["verdict"], "current", "{after}");
    assert_eq!(after["against_before"]["verdict"], "current", "{after}");
    assert!(after["exposure"]["seconds"].as_f64().unwrap() >= 40.0);
    assert_eq!(end["model"]["bursts"], json!({"played": 2, "left": 1}));
    assert_eq!(b.actions(), ["model_used", "recorded"]);
    // The test was over before the check: its end says when.
    let entry = b.ledger()[1]["seq"].clone();
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    let kept = kept_end(&folder).await;
    assert_eq!(kept["model"]["checks"][1], *after);

    // Not for another unit. A run that only waited drove nothing.
    let mut other = with_after(load.clone(), false);
    other["identity"] = identity("SN 2");
    c.configure(config()).await;
    c.done("model.load", other).await;
    c.events.clear();
    start(&mut c).await;
    let e = c.not_done("model.check", recent.clone()).await;
    assert_eq!(e["reason"], "no_recent_check", "{e}");
    assert!(
        e["message"].as_str().unwrap().contains("another unit"),
        "{e}"
    );
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;

    // The next run in the series.
    c.configure(config()).await;
    c.done("model.load", with_after(load.clone(), false)).await;
    c.events.clear();
    start(&mut c).await;
    c.done("model.check", recent.clone()).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    let checks = end["model"]["checks"].as_array().unwrap();
    assert_eq!(checks.len(), 1, "{end}");
    assert_eq!(checks[0]["relied_on"]["seq"], entry, "{end}");
    assert_eq!(checks[0]["exposure"]["seconds"], 0.0, "{end}");
    assert_eq!(end["model"]["bursts"]["played"], 0, "{end}");
    let phases = c.sent("state");
    assert!(!phases.iter().any(|e| e.data()["phase"] == "check_burst"));
    let last = b.ledger().last().unwrap().clone();
    assert_eq!(last["action"]["kind"], "model_used", "{last}");
    let note = last["action"]["note"].as_str().unwrap().to_owned();
    assert!(note.contains(&format!("entry {entry}")), "{note}");

    // It has driven since, so the check no longer says how the article is.
    c.configure(config()).await;
    c.done("model.load", load).await;
    start(&mut c).await;
    let e = c.not_done("model.check", recent).await;
    assert_eq!(e["reason"], "no_recent_check", "{e}");
    assert!(e["message"].as_str().unwrap().contains("driven"), "{e}");
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
}

/// A load that names no mode takes the one that costs no time.
pub async fn a_load_that_names_no_mode_costs_no_time(kind: &'static Kind, mode: &str) {
    let b = Bench::new(kind, "default");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    let mut load = b.load(&hash, mode);
    load.as_object_mut().unwrap().remove("mode");
    let m = c.done("model.load", load).await["model"].take();
    assert_eq!(m["mode"], mode, "{m}");
    assert_eq!(m["check_after"], false, "only when it is asked for: {m}");
    let time = &m["time"];
    assert_eq!(time["default_mode"], mode, "{m}");
    let of = |key: &str| time[key].as_f64().unwrap();
    let longer = of("check_burst_s") > of("identification_s");
    assert_eq!(longer, mode == "compare", "{m}");
}

/// The last check of a run that ended in its burst says how long that drove and that nothing
/// was read, in the run and in the ledger, and it is no hold.
fn assert_cut_short(b: &Bench, end: &Value) -> f64 {
    let check = end["model"]["checks"].as_array().unwrap().last().unwrap();
    let cut = check["exposure"]["seconds"].as_f64().unwrap();
    assert!(cut > 0.0 && cut < 60.0, "{cut} s: {end}");
    assert_eq!(check["verdict"], "not_judged_burst", "{end}");
    let words = check["message"].as_str().unwrap();
    assert!(words.contains("before it was read"), "{words}");
    let entry = b.ledger().pop().unwrap();
    assert_eq!(entry["action"]["kind"], "recorded", "{entry}");
    assert_eq!(entry["time_at_level_s"], cut, "{entry}");
    let said = end["end"]["message"].as_str().unwrap();
    assert!(!said.contains("leaves a hold"), "{said}");
    cut
}

/// A stop during the check after a run ends the check, and the test stays complete.
pub async fn a_stop_during_the_check_after_a_run_leaves_the_test_complete(
    kind: &'static Kind,
    config: fn() -> Value,
) {
    let mut b = Bench::new(kind, "after");
    let structure = b.original();
    let hash = b.store(&structure).await;
    // The burst must still be playing when the word comes.
    b.speed = PACED;
    let mut entries = 0;
    for (verb, outcome) in [("stop", "completed"), ("abort", "operator_abort")] {
        let mut c = b.service(&structure).await;
        c.configure(config()).await;
        let load = with_after(b.load(&hash, "compare"), true);
        c.done("model.load", load).await;
        c.done("start", json!({})).await;
        wait(&mut c, "the check after", |d| d["phase"] == "check_burst").await;
        c.pump(Duration::from_millis(20)).await;
        c.done(verb, json!({})).await;
        let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], outcome, "{end}");
        let message = end["end"]["message"].as_str().unwrap();
        assert_eq!(
            message.starts_with("The test had completed"),
            verb == "abort",
            "{message}"
        );
        if kind.module == "twr" {
            // Its clock goes on through the burst, and says exactly what was driven, also when
            // the stop came before the first of it.
            let of = |v: &Value| v.as_f64().unwrap();
            let drove = of(&end["t_s"]) - of(&end["end"]["at_s"]);
            let counted = of(&end["model"]["check_seconds"]);
            assert!(
                (counted - drove).abs() < 2e-3,
                "{counted}, {drove} s: {end}"
            );
        }
        // The comparison with the run's own identification, and the burst that was ended if it
        // had driven anything.
        let checks = end["model"]["checks"].as_array().unwrap();
        if checks.len() == 2 {
            assert_cut_short(&b, &end);
            assert_eq!(checks[1]["kind"], "after_test", "{end}");
        } else {
            assert_eq!(checks.len(), 1, "{end}");
        }
        entries += checks.len();
        assert_eq!(b.actions().len(), entries);
        b.assert_states(&c);
    }
}

/// Bursts that cannot be judged leave a person two ways: the test identifies in its own
/// way, or it stops.
pub async fn a_person_may_let_a_run_with_no_bursts_left_identify(kind: &'static Kind) {
    let b = Bench::new(kind, "spent");
    let hash = b.store(&b.original()).await;
    // Every gauge reads five times what the model predicts.
    let loud = b.structure("loud", StandardPlant::Modal4x4.build(), 5.0);
    let (mut c, mut a) = b.service_and_agent(&loud).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    let go_on = signed("Let it identify");
    for left in [2, 1, 0] {
        c.done("model.check", json!({})).await;
        let s = wait(&mut c, "the hold", |d| {
            d["phase"] == "model_check" && d["model"]["bursts"]["left"] == left
        })
        .await;
        assert_eq!(
            s["model"]["checks"][2 - left]["verdict"],
            "not_judged_setup",
            "{s}"
        );
        // The burst was ended early, so a person looks at the setup before each other one.
        assert_eq!(s["model"]["waiting"], "acknowledge", "{s}");
        let because = &s["model"]["hold"]["because"];
        assert_eq!(because[0], "over_prediction", "{s}");
        let words = s["model"]["checks"][2 - left]["message"].as_str().unwrap();
        assert!(
            words.contains("g rms where the model predicts"),
            "the gauge's unit: {words}"
        );
        let e = c.not_done("model.check", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
        if left > 0 {
            let looked = signed("The cables were looked at");
            let s = c.done("model.acknowledge", looked).await;
            assert_eq!(s["model"]["waiting"], "check", "{s}");
        }
    }
    let e = a.not_done("model.acknowledge", go_on.clone()).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    c.done("model.acknowledge", go_on).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
    assert_eq!(s["model"]["mode_in_force"], "compare", "{s}");
    assert_eq!(s["model"]["held"], false, "{s}");
    let states = c.sent("state");
    assert!(states.iter().any(|e| e.data()["phase"] == "sysid"));
    // Its own identification is compared with the model, and can be stored.
    assert_eq!(s["model"]["checks"].as_array().unwrap().len(), 4, "{s}");
    let to = json!({"path": b.dir.join("models/own"), "identity": identity("SN 1")});
    c.done("model.store", to).await;
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
}

pub async fn a_changed_verdict_is_not_cleared_by_checking_again(kind: &'static Kind) {
    let b = Bench::new(kind, "changed");
    let hash = b.store(&b.original()).await;
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.done("model.load", b.load(&hash, kind.shortest())).await;
    start(&mut c).await;
    c.done("model.check", json!({})).await;
    // There is no reading to acknowledge while the burst plays.
    let go_on = signed("The mass was added on purpose");
    let e = c.not_done("model.acknowledge", go_on.clone()).await;
    assert_eq!(e["reason"], "check_playing", "{e}");
    let m = reading(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "changed", "{m}");
    for _ in 0..3 {
        let e = c.not_done("model.check", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
    }
    assert_holds(&mut c, &m).await;
    let s = c.done("state", json!({})).await;
    assert_eq!(s["model"]["bursts"], json!({"played": 1, "left": 2}));
    let e = c.not_done("model.acknowledge", signed(" ")).await;
    assert_eq!(e["reason"], "bad_params", "{e}");
    assert_eq!(b.actions(), ["stopped_for_person"]);

    c.done("model.acknowledge", go_on).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
    assert_eq!(s["model"]["mode_in_force"], "step", "{s}");
    assert_eq!(
        s["level_db"], kind.first_level_db,
        "the test's own schedule: {s}"
    );
    let said = &s["model"]["acknowledged"]["reason"];
    assert_eq!(*said, "The mass was added on purpose");
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
    assert_eq!(b.actions(), ["stopped_for_person", "accepted_by_person"]);
}

pub async fn a_stop_during_the_check_burst_ends_the_run_and_uses_nothing(kind: &'static Kind) {
    let mut b = Bench::new(kind, "stop");
    let structure = b.original();
    let hash = b.store(&structure).await;
    // The burst must still be playing when the word comes.
    b.speed = PACED;
    for (verb, outcome) in [("stop", "operator_stop"), ("abort", "operator_abort")] {
        let mut c = b.service(&structure).await;
        c.done("model.load", b.load(&hash, "step")).await;
        start(&mut c).await;
        c.done("model.check", json!({})).await;
        // Once some of it has driven: one that is ended before that is no check, and is written
        // nowhere.
        let drove = |d: &Value| d["model"]["playing"]["seconds"].as_f64() > Some(0.0);
        wait(&mut c, "a burst that drives", drove).await;
        c.done(verb, json!({})).await;
        let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(end["end"]["outcome"], outcome, "{end}");
        assert_eq!(end["model"]["checks"].as_array().unwrap().len(), 1, "{end}");
        let cut = assert_cut_short(&b, &end);
        assert_eq!(end["model"]["check_seconds"], cut, "counted once: {end}");
        // No more than the station drove, which the record counts in frames.
        let log = super::record_log(&end).await;
        let frames = log.last().and_then(|l| l["frame"].as_f64());
        let driven = frames.expect("the station's frames") / FS;
        assert!((cut - driven).abs() < 1e-9, "{cut} s written of {driven} s");
        let e = c.not_done("model.acknowledge", signed("Go on")).await;
        assert_eq!(e["reason"], "wrong_state", "{e}");
        b.assert_states(&c);
    }
    // The next run is told, and waits for nobody.
    assert_eq!(b.actions(), ["recorded", "recorded"]);
    let mut c = b.service(&structure).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let last = &r["model"]["history"]["last"];
    assert_eq!(last["verdict"], "not_judged_burst", "{last}");
    assert_eq!(r["model"]["history"]["open_holds"], json!([]), "{r}");
}

/// What a burst came to in the run that is held at its outcome.
struct Beside {
    what: &'static str,
    /// The article answers this many times what the model has, or one gauge does, or it moved.
    article: fn(&Bench) -> (String, String),
    mode: &'static str,
    at: At,
    /// The burst after the run.
    after: bool,
    because: &'static str,
}

/// One gauge of the structure a quarter up: its modes and its residual. No more than that,
/// for a louder gauge takes the drive down, and the other gauges' modes stiffen with it.
fn one_gauge_up(b: &Bench) -> (String, String) {
    let mut p = softening(StandardPlant::Modal4x4.build(), 1.0);
    for mode in &mut p.modes {
        mode.output_shape[0] *= 1.25;
    }
    let drives = p.modes[0].input_shape.len();
    p.residual.iter_mut().take(drives).for_each(|v| *v *= 1.25);
    structure_file(&b.dir, "one-gauge", &p)
}

const BESIDE: [Beside; 5] = [
    Beside {
        what: "changed",
        article: |b| b.structure("moved", modal_4x4_moved(), 1.0),
        mode: "step",
        at: At::Result,
        after: false,
        because: "\"changed\"",
    },
    Beside {
        what: "over",
        article: |b| b.structure("loud", StandardPlant::Modal4x4.build(), 5.0),
        mode: "step",
        at: At::Result,
        after: false,
        because: "over_prediction",
    },
    Beside {
        what: "tripped",
        article: |b| b.structure("far", StandardPlant::Modal4x4.build(), 1.0e4),
        mode: "step",
        at: At::Trip,
        after: false,
        because: "limit_reached",
    },
    Beside {
        what: "own",
        article: one_gauge_up,
        mode: "compare",
        at: At::Result,
        after: false,
        because: "one_gauge",
    },
    Beside {
        what: "after",
        article: |b| b.structure("moved", modal_4x4_moved(), 1.0),
        mode: "compare",
        at: At::Result,
        after: true,
        because: "\"changed\"",
    },
];

/// A stop or an abort that arrives once a burst has its result, or once a protection has
/// tripped in it, and before the run has done anything with that, takes nothing away: the hold
/// is in the ledger and in the register, the run's end says so and names the trip, and the
/// next run waits for a person. The run is held between the two on purpose.
pub async fn a_stop_beside_a_decided_burst_leaves_its_hold(
    kind: &'static Kind,
    config: fn() -> Value,
) {
    for case in &BESIDE {
        for verb in ["stop", "abort"] {
            let b = Bench::new(kind, &format!("beside-{}-{verb}", case.what));
            let hash = b.store(&b.original()).await;
            // Random reads a response this loud as one over the prediction: its trip is of a
            // line on the first gauge instead.
            let line = kind.module == "random" && case.at == At::Trip;
            let article = if line {
                b.original()
            } else {
                (case.article)(&b)
            };
            let mut c = b.service(&article).await;
            if line {
                let mut rows = (kind.rows)();
                rows[0]["abort"]["accel_g"] = json!(5e-6);
                set_rows(&mut c, rows).await;
            }
            let title = format!("{} {} beside a {verb}", kind.module, case.what);
            let mut config = config();
            config["title"] = json!(title);
            c.configure(config).await;
            let load = with_after(b.load(&hash, case.mode), case.after);
            c.done("model.load", load).await;
            let gate = fault_injection::hold(&title, case.at, case.after);
            if case.mode == "step" {
                start(&mut c).await;
                c.done("model.check", json!({})).await;
            } else {
                c.done("start", json!({})).await;
            }
            tokio::task::block_in_place(|| gate.reached());
            let method = c.name(verb);
            c.send(&method, json!({})).await;
            c.pump(Duration::from_millis(300)).await;
            drop(gate);
            let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;

            let what = format!("{title}: {s}");
            let outcome = match (case.at, verb) {
                (At::Trip, _) => "aborted",
                (_, "stop") if case.after => "completed",
                (_, "stop") => "operator_stop",
                _ => "operator_abort",
            };
            assert_eq!(s["end"]["outcome"], outcome, "{what}");
            assert_eq!(s["end"]["trip"].is_object(), case.at == At::Trip, "{what}");
            let said = s["end"]["message"].as_str().unwrap();
            assert!(said.contains("leaves a hold"), "{what}");
            let check = s["model"]["checks"].as_array().unwrap().last().unwrap();
            let read = check.to_string();
            assert!(read.contains(case.because), "{what}");
            b.assert_states(&c);
            let entry = b.ledger().pop().unwrap();
            assert_eq!(entry["action"]["kind"], "stopped_for_person", "{what}");
            drop(c);

            let mut c = b.service(&b.original()).await;
            let now = c.done("state", json!({})).await;
            assert_eq!(now["open_holds"].as_array().unwrap().len(), 1, "{now}");
            c.done("model.load", b.load(&hash, "step")).await;
            let m = start_and_check(&mut c).await;
            assert_eq!(because(&m), ["earlier_hold"], "{title}: {m}");
            c.done("stop", json!({})).await;
            wait(&mut c, "the end", |d| d["state"] == "finished").await;
        }
    }
}

/// The longest a stop or an abort is answered after a burst's result here. A run that waited
/// for the register would take five.
pub const SOON: Duration = Duration::from_secs(2);

/// The longest the hold then takes to be written; the service waits two seconds.
pub const WRITTEN: Duration = Duration::from_secs(30);

/// Another service has the register when a burst's result holds the run: a stop and an abort
/// are answered at once, the end says that only the ledger has the hold, and the hold is
/// written though the other service never lets go of the register.
pub async fn a_stop_is_answered_while_another_service_has_the_register(
    kind: &'static Kind,
    config: fn() -> Value,
) {
    for verb in ["stop", "abort"] {
        let b = Bench::new(kind, &format!("in-use-{verb}"));
        let hash = b.store(&b.original()).await;
        let mut c = b.service(&moved(&b, "moved", 0.95)).await;
        let title = format!("{} {verb} while the register is in use", kind.module);
        let mut config = config();
        config["title"] = json!(title);
        c.configure(config).await;
        c.done("model.load", b.load(&hash, "step")).await;
        start(&mut c).await;
        let gate = fault_injection::hold(&title, At::Result, false);
        c.done("model.check", json!({})).await;
        tokio::task::block_in_place(|| gate.reached());
        let other = std::fs::File::open(b.dir.join("model_holds/in-use.lock")).unwrap();
        other.lock().unwrap();
        let method = c.name(verb);
        let id = c.send(&method, json!({})).await;
        c.pump(Duration::from_millis(300)).await;
        let began = std::time::Instant::now();
        drop(gate);
        let answer = c.answer(id, LONG).await.unwrap();
        let took = began.elapsed();
        assert!(answer.get("error").is_none(), "{title}: {answer}");
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        let ended = began.elapsed();
        assert!(took < SOON && ended < SOON, "{title}: {took:?}, {ended:?}");
        only_the_ledger_has_it(&s, &title);

        while b.registered().is_empty() {
            assert!(began.elapsed() < WRITTEN, "{title}: never written");
            c.pump(Duration::from_millis(20)).await;
        }
        assert_eq!(b.registered()[0]["seq"], 1, "{title}");
        drop((other, c));
        let mut c = b.service(&b.original()).await;
        c.done("model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(because(&m), ["earlier_hold"], "{title}: {m}");
        c.done("stop", json!({})).await;
    }
}

/// What the end of a run says when its hold is in the ledger and not in the register.
pub fn only_the_ledger_has_it(state: &Value, title: &str) {
    let said = state["end"]["message"].as_str().unwrap();
    for words in [
        "leaves a hold",
        "Only the model's ledger has the hold",
        "register of holds could not be written",
        "nothing is driven on these channels",
    ] {
        assert!(said.contains(words), "{title}: {said}");
    }
}

/// The service's register alone cannot be written: the run's end says so, and not only the
/// refusal of the next start.
pub async fn the_end_says_that_only_the_register_failed(kind: &'static Kind) {
    let b = Bench::new(kind, "register-only");
    let hash = b.store(&b.original()).await;
    let mut c = b.service(&moved(&b, "moved", 0.95)).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    let (folder, away) = (b.dir.join("model_holds"), b.dir.join("holds-away"));
    std::fs::rename(&folder, &away).unwrap();
    std::fs::write(&folder, "in the way").unwrap();
    c.done("model.check", json!({})).await;
    let m = reading(&mut c).await;
    assert_eq!(m["checks"][0]["ledger_seq"], 1, "{m}");
    c.done("stop", json!({})).await;
    let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    only_the_ledger_has_it(&s, kind.module);
    c.done("reset", json!({})).await;
    let e = c.not_done("arm", json!({})).await;
    assert_eq!(e["reason"], "model_hold_not_recorded", "{e}");

    std::fs::remove_file(&folder).unwrap();
    std::fs::rename(&away, &folder).unwrap();
    c.done("arm", json!({})).await;
    assert_eq!(b.registered().len(), 1);
    c.done("abort", json!({})).await;
}

/// A person can follow a burst on the simulator, and stop it: it takes its own time of the
/// simulator's clock.
pub async fn a_burst_takes_its_own_time_on_the_simulator(kind: &'static Kind) {
    let mut b = Bench::new(kind, "time");
    let structure = b.original();
    let hash = b.store(&structure).await;
    b.speed = PACED;
    let mut c = b.service(&structure).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    let began = std::time::Instant::now();
    c.done("model.check", json!({})).await;
    let s = wait(&mut c, "the reading", |d| {
        d["model"]["checks"]
            .as_array()
            .is_some_and(|c| !c.is_empty())
    })
    .await;
    let took = began.elapsed().as_secs_f64() * PACED;
    let seconds = s["model"]["checks"][0]["exposure"]["seconds"]
        .as_f64()
        .unwrap();
    // Half: time the computer lost before the burst is made up in it, and is 40 times as long here.
    assert!(took > 0.5 * seconds, "{took} s for a burst of {seconds} s");
    c.done("abort", json!({})).await;
}

pub async fn an_agent_is_refused_every_word_that_is_a_persons(kind: &'static Kind) {
    let b = Bench::new(kind, "agent");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let (mut p, mut a) = b.service_and_agent(&structure).await;
    hand_over(&mut p).await;
    approved(&mut p, &mut a).await;

    let load = b.load(&hash, kind.shortest());
    for (verb, params) in [
        ("model.load", load.clone()),
        ("model.preview", preview_of(&load)),
    ] {
        let e = a.not_done(verb, params).await;
        assert_eq!(e["reason"], "person_only", "{verb}: {e}");
        assert_eq!(e["detail"]["param"], "untouched", "{verb}: {e}");
    }
    let e = a.not_done("model.acknowledge", signed("Go on")).await;
    assert_eq!(e["reason"], "person_only", "{e}");

    // The approval was for the run without the model.
    a.done("model.load", without_untouched(b.load(&hash, "step")))
        .await;
    let e = a.not_done("start", json!({})).await;
    assert_eq!(e["reason"], "not_approved", "{e}");
    let s = p.done("state", json!({})).await;
    assert_eq!(s["state"], "configured", "{s}");
}

pub async fn compare_mode_identifies_and_uses_nothing_of_the_model(kind: &'static Kind) {
    let b = Bench::new(kind, "compare");
    let hash = b.store(&b.original()).await;
    // A structure the model does not describe: nothing is held for it.
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.done("model.load", b.load(&hash, "compare")).await;
    c.done("start", json!({})).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
    let m = &s["model"];
    assert_eq!(m["held"], false, "{m}");
    assert_eq!(m["checks"][0]["verdict"], "changed", "{m}");
    assert_eq!(m["bursts"]["played"], 0, "{m}");
    assert_eq!(m["waiting"], Value::Null, "{m}");
    assert!(!c
        .sent("state")
        .iter()
        .any(|e| e.data()["phase"] == "model_check"));
    let e = c.not_done("model.check", json!({})).await;
    b.schema.assert_valid(&s, Some(kind.state));
    println!("a check in compare: {e}");
    // It measured its own identification, so that can be stored.
    let to = json!({"path": b.dir.join("models/own"), "identity": identity("SN 1")});
    c.done("model.store", to).await;
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}

pub async fn a_model_that_is_not_the_one_meant_or_not_this_setups_is_refused(kind: &'static Kind) {
    let b = Bench::new(kind, "refused");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    let none = c.not_done("model.check", json!({})).await;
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
            kind.no_start("start_at_level_refused"),
        ),
        (
            other_unit("start_at_level"),
            kind.no_start("start_at_level_refused"),
        ),
        (after, "refresh_not_built"),
    ] {
        let e = c.not_done("model.load", params).await;
        assert_eq!(e["reason"], reason, "{e}");
    }

    // A preview says the same and changes nothing.
    let ask = preview_of(&without_untouched(b.load(&hash, "step")));
    let r = c.done("model.preview", ask.clone()).await;
    b.schema.assert_valid(&r, Some("mimoModelPreviewResult"));
    let modes = &r["preview"]["modes"];
    assert_eq!(modes["step"]["allowed"], true, "{r}");
    assert_eq!(
        modes["start_at_level"]["refusal"]["reason"],
        kind.no_start("start_at_level_refused")
    );
    assert!(b.ledger().is_empty());

    // A test that asks for a wider band than was measured.
    c.configure((kind.wider)()).await;
    let e = c.not_done("model.load", b.load(&hash, "step")).await;
    assert_eq!(e["reason"], "model_incomplete_lines", "{e}");

    // A changed byte.
    c.configure((kind.config)()).await;
    let bin = b.model().join("model.bin");
    let mut bytes = std::fs::read(&bin).unwrap();
    bytes[100] ^= 1;
    std::fs::write(&bin, bytes).unwrap();
    for (verb, params) in [
        ("model.load", b.load(&hash, "step")),
        ("model.preview", ask),
    ] {
        let e = c.not_done(verb, params).await;
        assert_eq!(e["reason"], "model_damaged", "{verb}: {e}");
    }
    let s = c.done("state", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
}

/// A station of hardware nobody has: four inputs and four outputs.
pub fn bench_hardware() -> Vec<hertzforge_hal::DiscoveredDevice> {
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
pub fn as_measured(b: &Bench) -> (PathBuf, String) {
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

pub async fn a_hardware_station_takes_no_model_in_place_of_an_identification(kind: &'static Kind) {
    let b = Bench::new(kind, "hardware");
    let simulated = b.store(&b.original()).await;
    let (measured_dir, measured) = as_measured(&b);

    let o = options(
        FixedScanner(Ok(bench_hardware())),
        0.0,
        LONG,
        Duration::from_secs(5),
    );
    let mut c = b.seated(Client::connect(serve(Service::with_options(o)).await).await);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok(
        "station.select",
        json!({"kind": "ni", "devices": ["BenchIn", "BenchOut"]}),
    )
    .await;
    let mut table = (kind.rows)();
    for (k, r) in table.as_array_mut().unwrap().iter_mut().enumerate() {
        r["physical"] = if k < 2 {
            json!({"device": "BenchIn", "channel": format!("ai{k}")})
        } else {
            json!({"device": "BenchOut", "channel": "ao0"})
        };
    }
    set_rows(&mut c, table).await;
    c.configure((kind.config)()).await;
    for (dir, hash, reason) in [
        (b.model(), &simulated, "model_simulated"),
        (measured_dir, &measured, "model_hardware_off"),
    ] {
        let named = |mode: &str| {
            let mut load = b.load(hash, mode);
            load["path"] = json!(dir);
            load
        };
        let r = c.done("model.preview", preview_of(&named("step"))).await;
        for (mode, reason) in [("step", reason), ("start_at_level", kind.no_start(reason))] {
            let e = c.not_done("model.load", named(mode)).await;
            assert_eq!(e["reason"], reason, "{mode}: {e}");
            assert_eq!(r["preview"]["modes"][mode]["allowed"], false, "{r}");
        }
        // A burst after the run would be played from the model too.
        let e = c
            .not_done("model.load", with_after(named("compare"), true))
            .await;
        assert_eq!(e["reason"], "model_hardware_off", "{e}");
        assert_eq!(r["preview"]["time"]["default_mode"], "compare", "{r}");
        // Compared with, it stands in for nothing.
        assert_eq!(r["preview"]["modes"]["compare"]["allowed"], true, "{r}");
    }
    let s = c.done("state", json!({})).await;
    assert!(s.get("model").is_none(), "nothing is held: {s}");
}

/// The bench's structure after `steps` small ones: the resonances of its lower half and of
/// its upper half come down by a little in turn, by less than a change each time: to `step` of what they were.
fn walked(b: &Bench, steps: i32, step: f64) -> (String, String) {
    let mut p = softening(StandardPlant::Modal4x4.build(), 1.0);
    let half = p.modes.len() / 2;
    for (i, m) in p.modes.iter_mut().enumerate() {
        let mine = if i < half { (steps + 1) / 2 } else { steps / 2 };
        m.f_hz *= step.powi(mine);
    }
    structure_file(&b.dir, &format!("walk-{steps}"), &p)
}

/// The bench's structure with one resonance at `by` of its frequency.
pub fn moved(b: &Bench, name: &str, by: f64) -> (String, String) {
    let mut p = softening(StandardPlant::Modal4x4.build(), 1.0);
    p.modes[MOVED_MODE].f_hz *= by;
    structure_file(&b.dir, name, &p)
}

/// A whole run in compare with the check after it; answers its end.
async fn compared_run(b: &Bench, c: &mut Seated, hash: &str, config: Value) -> Value {
    c.configure(config).await;
    c.done("model.load", with_after(b.load(hash, "compare"), true))
        .await;
    c.done("start", json!({})).await;
    // A small change that one gauge shows the most of holds a run that compares.
    let d = wait(c, "the end, or a hold", |d| {
        d["state"] == "finished" || d["model"]["waiting"] == "acknowledge"
    })
    .await;
    if d["state"] == "finished" {
        return d;
    }
    c.done("model.acknowledge", signed("The gauge was looked at"))
        .await;
    wait(c, "the end", |d| d["state"] == "finished").await
}

/// A structure whose resonance is a little lower: the check after the run is kept beside
/// the model as its refresh. The next test of the model starts from the refresh, and is
/// still judged against the model.
pub async fn a_small_drift_is_kept_beside_the_model_and_the_next_test_starts_from_it(
    kind: &'static Kind,
    config: fn() -> Value,
) {
    let b = Bench::new(kind, "drift");
    let hash = b.store(&b.original()).await;
    let drifted = moved(&b, "drifted", 0.9925);
    let mut c = b.service(&drifted).await;
    let end = compared_run(&b, &mut c, &hash, config()).await;
    assert_eq!(end["end"]["outcome"], "completed", "{end}");
    assert_eq!(
        end["model"]["refresh"],
        json!({"used": null, "problem": null})
    );
    let checks = end["model"]["checks"].as_array().unwrap();
    let after = &checks[1];
    assert_eq!(after["verdict"], "drifted", "{after}");
    assert_eq!(after["against_before"]["verdict"], "current", "{after}");
    assert!(after.get("against_refresh").is_none(), "{after}");
    assert_eq!(b.actions(), ["recorded", "burst_refresh"]);
    let new = after["renewed"].clone();
    let last = b.ledger()[1]["action"].clone();
    assert_eq!(last["child_model"], new["content_hash"], "{last}");
    b.assert_states(&c);
    let path = PathBuf::from(new["path"].as_str().unwrap());
    let header = std::fs::read_to_string(path.join("model.json")).unwrap();
    let header: Value = serde_json::from_str(&header).unwrap();
    assert_eq!(header["provenance"]["parent_model"], hash.as_str());
    assert_eq!(header["provenance"]["made_by"], "refreshed");

    // By itself it is no model to load: the measurement would be out of sight.
    c.configure(config()).await;
    let mut load = b.load(new["content_hash"].as_str().unwrap(), "step");
    load["path"] = new["path"].clone();
    let e = c.not_done("model.load", load.clone()).await;
    assert_eq!(e["reason"], "model_is_refresh", "{e}");
    assert!(e["message"].as_str().unwrap().contains(&hash), "{e}");
    let r = c.done("model.preview", preview_of(&load)).await;
    let step = &r["preview"]["modes"]["step"];
    assert_eq!(step["refusal"]["reason"], "model_is_refresh", "{r}");

    // The model, with the refresh it now has.
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let used = &r["model"]["refresh"]["used"];
    assert_eq!(used["content_hash"], new["content_hash"], "{r}");
    assert_eq!(used["seq"], b.ledger()[1]["seq"], "{r}");
    c.events.clear();
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    assert_eq!(check["verdict"], "drifted", "{m}");
    assert_eq!(check["against_refresh"]["verdict"], "current", "{m}");
    assert_eq!(check["against_refresh"]["decides"], true, "{m}");
    assert_eq!(check["action"]["kind"], "model_used", "{m}");
    let note = check["action"]["note"].as_str().unwrap();
    assert!(note.contains("measured this reads Drifted"), "{note}");
    b.assert_states(&c);
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;

    // A refresh that is gone is said, and the model is used by itself.
    std::fs::remove_dir_all(&path).unwrap();
    c.configure(config()).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let refresh = &r["model"]["refresh"];
    assert_eq!(refresh["used"], Value::Null, "{r}");
    assert!(refresh["problem"].is_string(), "{r}");
}

/// Resonances that walk down a little from test to test. Every step is small against the
/// refresh before it, and the article still ends as changed from the one that was measured.
pub async fn many_small_drifts_add_up_to_a_change(
    kind: &'static Kind,
    config: fn() -> Value,
    step: f64,
) {
    let b = Bench::new(kind, "walk");
    let hash = b.store(&b.original()).await;
    let measured = std::fs::read(b.model().join("model.json")).unwrap();
    let mut tests = 0;
    let end = loop {
        tests += 1;
        assert!(tests <= 12, "it walked away without a word");
        let mut c = b.service(&walked(&b, tests, step)).await;
        let d = compared_run(&b, &mut c, &hash, config()).await;
        assert_eq!(d["end"]["outcome"], "completed", "{d}");
        let after = &d["model"]["checks"][1];
        let action = after["action"]["kind"].as_str().unwrap().to_owned();
        println!(
            "test {tests} {action}: {} at {}, against the refresh {} at {}",
            after["verdict"],
            after["reading"]["worst_third_octave"]["value"],
            after["against_refresh"]["verdict"],
            after["against_refresh"]["reading"]["worst_third_octave"]["value"]
        );
        b.assert_states(&c);
        if action == "stopped_for_person" {
            break d;
        }
    };
    let refreshes = b.actions().iter().filter(|a| *a == "burst_refresh").count();
    assert!(refreshes >= 1 && tests >= 3, "{refreshes} in {tests} tests");
    let check = &end["model"]["checks"][1];
    assert_eq!(check["verdict"], "changed", "{check}");
    let since = &check["against_refresh"];
    assert_ne!(
        since["verdict"], "changed",
        "the last step was small: {check}"
    );
    let why = check["action"]["note"].as_str().unwrap();
    assert!(why.contains("small changes have added up"), "{why}");
    let now = std::fs::read(b.model().join("model.json")).unwrap();
    assert_eq!(now, measured, "the measurement is never written again");

    // The next run that would use the model waits for a person.
    let mut c = b.service(&walked(&b, tests, step)).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    let because = m["hold"]["because"].as_array().unwrap();
    for reason in ["added_up", "earlier_hold"] {
        assert!(because.contains(&json!(reason)), "{reason}: {m}");
    }
    b.assert_states(&c);
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}

/// How loud the burst will be is said before it is played, beside the test; it is never
/// louder than the test, here one `quiet` enough for that to be what holds it down; and
/// what it came to, the peaks too, is in the record.
pub async fn a_burst_is_said_before_it_plays_and_is_never_louder_than_the_test(
    kind: &'static Kind,
    quiet: fn() -> Value,
) {
    let b = Bench::new(kind, "loudness");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    c.configure(quiet()).await;
    let load = b.load(&hash, "step");
    let seen = c.done("model.preview", preview_of(&load)).await;
    b.schema.assert_valid(&seen, Some("mimoModelPreviewResult"));
    let r = c.done("model.load", load).await;
    let said = r["model"]["burst"].clone();
    println!("{said:#}");
    assert_eq!(seen["preview"]["burst"], said, "a preview says the same");
    assert_eq!(said["capped_by"], "test", "{said}");
    let of = |v: &Value| v.as_f64().unwrap();
    for channel in said["channels"].as_array().unwrap() {
        let (burst, test) = (&channel["burst"], &channel["test"]);
        assert!(
            of(&burst["peak"]) <= of(&test["peak"]) * 1.000_001,
            "{channel}"
        );
        let db = 20.0 * (of(&burst["rms"]) / of(&test["rms"])).log10();
        assert!((db - of(&channel["rms_db"])).abs() < 1e-6, "{channel}");
    }
    let message = said["message"].as_str().unwrap();
    assert!(message.contains("rms") && message.contains("peak of"));
    // Where the module sets the level of its own identification for itself, that is said beside
    // the test too, and in words when it is above it.
    let own = &said["identification"];
    assert_eq!(own.is_object(), kind.module == "twr", "{said}");
    if own.is_object() {
        let over = of(&own["rms_db"]) > 0.0 || of(&own["peak_db"]) > 0.0;
        assert_eq!(own["above_test"], over, "{own}");
        let words = own["message"].as_str().unwrap();
        assert!(words.contains("V rms for about"), "{words}");
        assert!(over, "this test is quiet: {own}");
    }
    assert!(!message.contains("low"), "{message}");
    assert_eq!(
        message.contains("above the test's own"),
        said["above_test"] == true,
        "{message}"
    );

    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    let played = &check["exposure"];
    println!("{} {played}", check["verdict"]);
    let near = |played: &Value, said: &Value| (of(played) / of(said) - 1.0).abs() < 0.1;
    assert!(near(&played["drive_rms_v"][0], &said["drive_v"]["rms"]));
    let peak = of(&played["drive_peak_v"][0]);
    assert!(peak > 3.0 * of(&played["drive_rms_v"][0]));
    assert!(peak <= 1.02 * of(&said["drive_v"]["peak"]), "{peak}");
    assert!((of(&played["seconds"]) / of(&said["seconds"]) - 1.0).abs() < 0.1);
    for (played, said) in (played["response_rms"].as_array().unwrap().iter())
        .zip(said["channels"].as_array().unwrap())
    {
        assert!(near(&played["rms"], &said["burst"]["rms"]), "{played}");
        assert!(of(&played["peak"]) <= of(&said["test"]["peak"]), "{played}");
    }
    c.done("abort", json!({})).await;
    let end = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
    let folder = PathBuf::from(end["record"]["folder"].as_str().unwrap());
    let kept = kept_end(&folder).await;
    assert_eq!(kept["model"]["checks"][0]["exposure"], *played);
    assert_eq!(kept["model"]["burst"], said);
}

/// A test so quiet that a burst under it is lost in the noise: it is not played louder nor
/// played again, the reading says why, and a person has two ways on.
pub async fn a_burst_too_quiet_to_judge_is_not_raised(kind: &'static Kind, silent: fn() -> Value) {
    let b = Bench::new(kind, "silent");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    c.configure(silent()).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    assert_eq!(r["model"]["burst"]["capped_by"], "test", "{r}");
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    println!("{} {}", check["reading"], check["message"]);
    assert_eq!(check["verdict"], "not_judged_burst", "{check}");
    assert_eq!(m["bursts"], json!({"played": 1, "left": 2}), "no repeat");
    assert_eq!(m["waiting"], "identify", "{m}");
    assert_eq!(m["hold"]["because"], json!(["burst_not_judged"]), "{m}");
    let words = m["hold"]["message"].as_str().unwrap();
    for said in [
        "the check burst had to stay under the test's level and the response was too near the noise",
        "identify in its own way",
        "loaded in compare",
    ] {
        assert!(words.contains(said), "{words}");
    }
    // Nothing holds, so the count alone ends the checks.
    for played in 2..=3 {
        c.done("model.check", json!({})).await;
        let s = wait(&mut c, "the next reading", |d| {
            d["phase"] == "model_check" && d["model"]["bursts"]["played"] == played
        })
        .await;
        assert_eq!(s["model"]["waiting"], "identify", "{s}");
    }
    let e = c.not_done("model.check", json!({})).await;
    assert_eq!(e["reason"], "no_check_left", "{e}");
    let go_on = signed("Let it identify");
    c.done("model.acknowledge", go_on).await;
    wait(&mut c, "its own identification", |d| d["phase"] == "sysid").await;
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
}

/// Every hold that no person has answered is said before a run is started, the oldest
/// first, though the run uses no model at all; and one acknowledgment names every hold that
/// it closes.
pub async fn every_open_hold_is_said_before_a_run_and_named_when_it_is_closed(kind: &'static Kind) {
    let b = Bench::new(kind, "holds");
    let hash = b.store(&b.original()).await;
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);
    let load = b.load(&hash, "step");
    for _ in 0..2 {
        let mut c = b.service(&moved).await;
        c.done("model.load", load.clone()).await;
        let m = start_and_check(&mut c).await;
        assert_eq!(m["waiting"], "acknowledge", "{m}");
        assert_eq!(m["checks"][0].get("closes"), None, "a stop closes nothing");
        c.done("stop", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
    }
    assert_eq!(b.actions(), ["stopped_for_person"; 2]);
    let seqs = |v: &Value| -> Vec<u64> {
        let all = v.as_array().into_iter().flatten();
        all.map(|h| h["seq"].as_u64().unwrap()).collect()
    };

    // A run that identifies by itself, before anything is started.
    let mut c = b.service(&moved).await;
    let s = c.done("state", json!({})).await;
    assert_eq!(s["t_s"], Value::Null, "nothing has run: {s}");
    assert_eq!(seqs(&s["open_holds"]), [1, 2], "{s}");
    for h in s["open_holds"].as_array().unwrap() {
        assert!(h["folder"].as_str().unwrap().ends_with("bracket"), "{h}");
        assert!(h["why"].is_string() && h["run_uid"].is_string(), "{h}");
        assert!(h["at_unix"].as_f64().unwrap() > 0.0, "{h}");
    }

    // Loaded, the model says the same two, and the person's word closes both by name.
    let r = c.done("model.load", load.clone()).await;
    let history = &r["model"]["history"];
    assert_eq!(seqs(&history["open_holds"]), [1, 2], "{history}");
    assert_eq!(history["open_hold"]["seq"], 2, "{history}");
    let m = start_and_check(&mut c).await;
    let because = m["hold"]["because"].as_array().unwrap();
    assert!(because.contains(&json!("earlier_hold")), "{m}");
    let words = m["hold"]["message"].as_str().unwrap();
    let runs: Vec<&str> = (history["open_holds"].as_array().unwrap().iter())
        .map(|h| h["run_uid"].as_str().unwrap())
        .collect();
    let at: Vec<_> = runs.iter().map(|run| words.find(run)).collect();
    assert!(
        at[0].is_some() && at[0] < at[1],
        "the oldest first: {words}"
    );
    let meant = signed("The mass was added on purpose");
    c.done("model.acknowledge", meant).await;
    let s = wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
    let checks = s["model"]["checks"].as_array().unwrap();
    assert_eq!(checks[0].get("closes"), None, "the reading itself: {s}");
    let check = checks.last().unwrap();
    assert_eq!(seqs(&check["closes"]), [1, 2, 3], "{check}");
    assert_eq!(s["model"]["acknowledged"]["closes"], check["closes"], "{s}");
    let message = check["message"].as_str().unwrap();
    for (run, entry) in runs.iter().zip(1..) {
        let named = format!("run {run} (entry {entry} of the ledger of ");
        assert!(message.contains(&named), "{named}: {message}");
    }
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);

    // Nothing is left to say.
    let mut c = b.service(&moved).await;
    let s = c.done("state", json!({})).await;
    assert_eq!(s.get("open_holds"), None, "{s}");
    let r = c.done("model.load", load).await;
    assert_eq!(seqs(&r["model"]["history"]["open_holds"]), [0; 0], "{r}");
}

fn because(m: &Value) -> Vec<&str> {
    let names = m["hold"]["because"].as_array().expect("a hold");
    names.iter().map(|b| b.as_str().unwrap()).collect()
}

/// In compare a change of the article does not stop the run, and one gauge that disagrees
/// by itself does: the run's own identification was measured through it. Only a person's
/// word takes it on, not a proceed, and one that nobody answers holds the next run.
pub async fn compare_holds_for_a_person_when_one_gauge_disagrees(kind: &'static Kind) {
    let b = Bench::new(kind, "review");
    let hash = b.store(&b.original()).await;
    let one = one_gauge_up(&b);
    let (mut c, mut a) = b.service_and_agent(&one).await;
    let goes_on = signed("The gauge was looked at");
    for word in [false, true] {
        c.events.clear();
        c.configure((kind.config)()).await;
        c.done("model.load", b.load(&hash, "compare")).await;
        c.done("start", json!({})).await;
        let s = wait(&mut c, "the hold", |d| {
            d["model"]["waiting"] == "acknowledge" && d["state"] == "review"
                || d["phase"] == kind.at_a_level
        })
        .await;
        let m = &s["model"];
        assert_eq!(s["state"], "review", "{s}");
        assert_eq!(m["checks"][0]["verdict"], "changed", "{s}");
        assert!(because(m).contains(&"one_gauge"), "{m}");
        let e = c.not_done("proceed", json!({})).await;
        assert_eq!(e["reason"], "acknowledgment_awaited", "{e}");
        let e = a.not_done("model.acknowledge", goes_on.clone()).await;
        assert_eq!(e["reason"], "person_only", "{e}");
        if word {
            let s = c.done("model.acknowledge", goes_on.clone()).await;
            let by = &s["model"]["acknowledged"];
            assert_eq!(by["by"], PERSON, "{by}");
            assert_eq!(by["closes"].as_array().unwrap().len(), 2, "{by}");
            wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
        } else {
            let s = c.done("state", json!({})).await;
            assert_eq!(s["open_holds"], Value::Null, "its own is not earlier: {s}");
        }
        c.done("abort", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
    }
    b.assert_states(&c);
    let s = c.done("state", json!({})).await;
    assert_eq!(s.get("open_holds"), None, "both are answered: {s}");
}

/// While the check plays, the run says which part it is in, how long is left and what the
/// gauges read; and nothing of it stays once the check is over.
pub async fn a_burst_says_how_far_it_is_while_it_plays(kind: &'static Kind) {
    let b = Bench::new(kind, "playing");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    c.done("model.load", b.load(&hash, "step")).await;
    c.events.clear();
    let m = start_and_check(&mut c).await;
    assert_eq!(m["playing"], Value::Null, "{m}");
    let shown = c.sent("state");
    let shown: Vec<&Value> = (shown.iter().map(|e| &e.data()["model"]["playing"]))
        .filter(|p| p.is_object())
        .collect();
    let left: Vec<f64> = (shown.iter().map(|p| p["seconds_left"].as_f64().unwrap())).collect();
    assert!(left.len() >= 2, "{shown:?}");
    assert!(left.windows(2).all(|w| w[1] <= w[0]), "{left:?}");
    let last = shown.last().unwrap();
    assert_eq!(last["part"], last["parts"], "{last}");
    assert_eq!(last["after"], false, "{last}");
    let gauge = &last["gauges"][0];
    assert!(gauge["rms"].as_f64().unwrap() > 0.0, "{gauge}");
    assert_eq!(gauge["unit"], "g", "{gauge}");
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
}

/// A burst that a response far over the prediction ended holds for a person, plays no other
/// by itself, and holds the next run too, whatever that one reads, until a person answers.
pub async fn a_burst_ended_early_holds_for_a_person_and_stays_open(kind: &'static Kind) {
    let b = Bench::new(kind, "over");
    let hash = b.store(&b.original()).await;
    let loud = b.structure("loud", StandardPlant::Modal4x4.build(), 5.0);
    let (mut c, mut a) = b.service_and_agent(&loud).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    ended_early(&m, "over_prediction");
    assert_eq!(m["checks"][0]["sorting"][0]["gauges"][0]["channel"], 1);
    let go_on = signed("I looked at the cables");
    let e = a.not_done("model.acknowledge", go_on).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
    let first = b.ledger().remove(0);
    assert_eq!(first["sorting"][0]["pattern"], "over_prediction", "{first}");
    the_next_run_holds_for_it(&b, &hash).await;
}

/// The reading of a burst that was ended early for `why`: one entry with its exposure, one
/// burst, and a run that waits for a person.
fn ended_early(m: &Value, why: &str) {
    assert_eq!(m["hold"]["because"], json!([why]), "{m}");
    assert_eq!(m["waiting"], "acknowledge", "{m}");
    assert_eq!(m["bursts"], json!({"played": 1, "left": 2}), "{m}");
    let checks = m["checks"].as_array().unwrap();
    assert_eq!(checks.len(), 1, "{m}");
    assert_eq!(checks[0]["verdict"], "not_judged_setup", "{m}");
    assert_eq!(checks[0]["sorting"][0]["pattern"], why, "{m}");
}

/// The structure as it was measured reads as the model, and the hold an earlier run left
/// holds this one until a person answers it.
async fn the_next_run_holds_for_it(b: &Bench, hash: &str) {
    let mut c = b.service(&b.original()).await;
    let s = c.done("model.load", b.load(hash, "step")).await;
    let open = &s["model"]["history"]["open_hold"];
    assert_eq!(open["verdict"], "not_judged_setup", "{s}");
    let m = start_and_check(&mut c).await;
    assert_eq!(m["hold"]["because"], json!(["earlier_hold"]), "{m}");
    assert_holds(&mut c, &m).await;
    let go_on = signed("The cables were looked at");
    c.done("model.acknowledge", go_on).await;
    wait(&mut c, "a level", |d| d["phase"] == b.kind.at_a_level).await;
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
}

/// A response that reaches a limit of the test cuts the burst there and holds as a burst far
/// over the prediction does. `limited` puts a limit where it is what holds the burst down, so
/// the article as it was measured is not cut, and one that answers twice as much is.
/// `at_most_s` is a length no uncut burst has.
pub async fn a_limit_reached_in_a_burst_cuts_it_and_holds(
    kind: &'static Kind,
    limited: impl Fn(&mut Value),
    at_most_s: f64,
    words: &str,
) {
    let b = Bench::new(kind, &words.replace([' ', '\''], "-"));
    let hash = b.store(&b.original()).await;
    let mut config = (kind.config)();
    limited(&mut config);
    let mut c = b.service(&b.original()).await;
    c.configure(config.clone()).await;
    let s = c.done("model.load", b.load(&hash, "compare")).await;
    assert_eq!(s["model"]["burst"]["capped_by"], "test", "{s}");
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    assert_eq!(m["checks"][0]["verdict"], "current", "{m}");
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    drop(c);

    let twice = b.structure("twice", StandardPlant::Modal4x4.build(), 2.0);
    let (mut c, mut a) = b.service_and_agent(&twice).await;
    c.configure(config).await;
    c.done("model.load", b.load(&hash, "step")).await;
    let m = start_and_check(&mut c).await;
    ended_early(&m, "limit_reached");
    let said = m["hold"]["message"].as_str().unwrap();
    assert!(said.contains(words), "{said}");
    let check = &m["checks"][0];
    let seconds = check["exposure"]["seconds"].as_f64().unwrap();
    assert!(seconds > 0.0 && seconds < at_most_s, "{seconds} s: {check}");
    println!("{} cut after {seconds} s: {said}", kind.module);
    let peaks = &check["exposure"];
    assert!(peaks["drive_peak_v"][0].as_f64().unwrap() > 0.0, "{check}");
    assert!(
        peaks["response_rms"][0]["peak"].as_f64().unwrap() > 0.0,
        "{check}"
    );
    let go_on = signed("I looked at the limit");
    let e = a.not_done("model.acknowledge", go_on).await;
    assert_eq!(e["reason"], "person_only", "{e}");
    assert_holds(&mut c, &m).await;
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
    let first = b.ledger().pop().unwrap();
    assert_eq!(first["sorting"][0]["pattern"], "limit_reached", "{first}");
    assert_eq!(first["time_at_level_s"], seconds, "{first}");
    the_next_run_holds_for_it(&b, &hash).await;
}

/// A protection that ends the run while its burst plays leaves a hold for the next run.
pub async fn a_protection_in_a_burst_holds_the_next_run(kind: &'static Kind) {
    let b = Bench::new(kind, "trip");
    let hash = b.store(&b.original()).await;
    let far = b.structure("far", StandardPlant::Modal4x4.build(), 1.0e4);
    let mut c = b.service(&far).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start(&mut c).await;
    c.done("model.check", json!({})).await;
    let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
    assert_eq!(s["end"]["outcome"], "aborted", "{s}");
    let checks = s["model"]["checks"].as_array().unwrap();
    assert_eq!(checks.len(), 1, "{s}");
    assert!(checks[0]["exposure"]["seconds"].as_f64().unwrap() > 0.0);
    assert_eq!(
        s["model"]["check_seconds"], checks[0]["exposure"]["seconds"],
        "counted once: {s}"
    );
    b.assert_states(&c);
    let first = b.ledger().remove(0);
    assert_eq!(first["sorting"][0]["pattern"], "limit_reached", "{first}");
    the_next_run_holds_for_it(&b, &hash).await;
}

/// Two gauges as [`rows`] has them, the second a monitor.
pub fn rows_with_a_monitor() -> Value {
    let mut rows = rows();
    rows[1]["role"] = json!("monitor");
    rows
}

/// A limit on channel `channel`, flat over the band.
pub fn flat_limit(channel: u32, ceiling: f64) -> Value {
    json!([{"channel": channel, "kind": "response",
            "rows": [{"freq_hz": BAND.0, "ceiling": ceiling}, {"freq_hz": BAND.1, "ceiling": ceiling}]}])
}

/// The end of the run recorded in `folder`, once the recorder has written the whole of it.
async fn kept_end(folder: &Path) -> Value {
    super::msine::complete(folder).await;
    serde_json::from_str(&std::fs::read_to_string(folder.join("end.json")).unwrap()).unwrap()
}

/// The channel table changed after the test was configured: a preview says so, and one after the
/// test is configured again does not.
pub async fn a_preview_says_that_the_table_changed_since(kind: &'static Kind) {
    let b = Bench::new(kind, "table");
    let structure = b.original();
    let hash = b.store(&structure).await;
    let mut c = b.service(&structure).await;
    let ask = preview_of(&b.load(&hash, "compare"));
    let changed = |r: &Value| r["preview"]["comparison"]["table_changed"].clone();
    let r = c.done("model.preview", ask.clone()).await;
    assert!(r["preview"]["comparison"].is_object(), "{r}");
    assert_eq!(changed(&r), Value::Null, "{r}");
    let mut rows = rows();
    rows[1]["description"] = json!("Moved to the tip");
    set_rows(&mut c, rows).await;
    let r = c.done("model.preview", ask.clone()).await;
    assert_eq!(changed(&r), true, "{r}");
    c.configure((kind.config)()).await;
    let r = c.done("model.preview", ask).await;
    assert_eq!(changed(&r), Value::Null, "{r}");
}

/// Every resonance at `by` of its frequency, and what the second gauge answers times `k`.
fn drifted(b: &Bench, by: f64, k: f64) -> (String, String) {
    let mut p = softening(StandardPlant::Modal4x4.build(), 1.0);
    for m in &mut p.modes {
        m.f_hz *= by;
        m.output_shape[1] *= k;
    }
    structure_file(&b.dir, &format!("drifted-{by}-{k}"), &p)
}

/// An article that drifts takes one gauge over the gate before the others, and that gauge is
/// not blamed for it. A gauge whose own gain changed on the same drifted article is.
pub async fn a_gauge_is_named_only_when_it_stands_apart_from_the_others(kind: &'static Kind) {
    let b = Bench::new(kind, "apart");
    let hash = b.store(&b.original()).await;
    let (mut drifts, mut split) = (0, 0);
    for (step, k) in (0..=8).map(|n| (n, 1.0)).chain([(2, 1.3)]) {
        let mut c = b.service(&drifted(&b, 1.0 - 0.0005 * step as f64, k)).await;
        c.done("model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        split += usize::from(assert_decided(check));
        let sorted = check["sorting"].as_array().unwrap();
        let blamed = sorted.iter().find(|f| f["pattern"] == "one_gauge");
        let over = check["gauges"].as_array().unwrap().iter();
        let over = over.filter(|g| g["worst"]["value"].as_f64().is_some_and(|v| v > 0.05));
        println!(
            "{} step {step} gain {k}: {}, {} over the gate, {}",
            kind.module,
            check["verdict"],
            over.count(),
            blamed.is_some()
        );
        if k == 1.0 {
            assert!(blamed.is_none(), "step {step}: {check}");
            drifts += usize::from(check["verdict"] == "drifted");
        } else {
            let blamed = blamed.unwrap_or_else(|| panic!("not named: {check}"));
            assert_eq!(blamed["gauges"][0]["channel"], 2, "{blamed}");
            assert_eq!(m["waiting"], "acknowledge", "{m}");
        }
        b.assert_states(&c);
        c.done("abort", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
    }
    assert!(drifts > 0, "no step read as a drift");
    // The case that matters was met: one gauge decided, and all of them together read otherwise.
    assert!(
        split > 0,
        "no gauge was on another side of a gate than the whole"
    );
}

/// A station that answers late, by a fifth of a second: the burst takes as long as was said
/// before it played, and it is judged as on any other.
pub async fn a_late_answer_makes_the_burst_no_longer_than_was_said(kind: &'static Kind) {
    let b = Bench::new(kind, "late");
    let mut p = softening(StandardPlant::Modal4x4.build(), 1.0);
    p.transport_delay_samples = (0.2 * FS) as usize;
    let late = structure_file(&b.dir, "late", &p);
    let hash = b.store(&late).await;
    let mut c = b.service(&late).await;
    let r = c.done("model.load", b.load(&hash, "step")).await;
    let said = r["model"]["burst"]["seconds"].as_f64().unwrap();
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    let played = check["exposure"]["seconds"].as_f64().unwrap();
    println!("{}: said {said} s, played {played} s", kind.module);
    assert_eq!(check["verdict"], "current", "{check}");
    assert!(
        (played / said - 1.0).abs() < 0.02,
        "{played} against {said}"
    );
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
}

/// The structure with what the second gauge answers times `k`.
fn second_gauge(b: &Bench, name: &str, k: f64) -> (String, String) {
    let mut p = softening(StandardPlant::Modal4x4.build(), 1.0);
    p.residual.iter_mut().for_each(|r| *r = 0.0);
    p.feedthrough = 0.0;
    for m in &mut p.modes {
        m.output_shape[1] *= k;
    }
    structure_file(&b.dir, name, &p)
}

/// The check reads a monitor too: one that went dead, was turned round or reads far off is
/// named and holds the run, whatever the control reads. `kind` has the second gauge as a
/// monitor that nothing is controlled or limited on.
pub async fn a_monitor_that_changed_is_named_and_holds(kind: &'static Kind) {
    for (name, k, pattern) in [
        ("dead", 0.0, "coherence_lost"),
        ("turned", -1.0, "one_gauge"),
        ("half", 0.5, "one_gauge"),
    ] {
        let b = Bench::new(kind, &format!("monitor-{name}"));
        let hash = b.store(&second_gauge(&b, "whole", 1.0)).await;
        let mut c = b.service(&second_gauge(&b, name, k)).await;
        c.done("model.load", b.load(&hash, "step")).await;
        let m = start_and_check(&mut c).await;
        let check = &m["checks"][0];
        let sorted = check["sorting"].as_array().unwrap();
        let found = sorted.iter().find(|f| f["pattern"] == pattern);
        let found = found.unwrap_or_else(|| panic!("{name}: {} {}", m["hold"], m["checks"][0]));
        assert_eq!(found["gauges"][0]["channel"], 2, "{name}: {found}");
        assert_eq!(found["gauges"].as_array().unwrap().len(), 1, "{found}");
        assert_ne!(check["verdict"], "current", "{name}: {m}");
        // A gauge that could not be used is put right and checked again.
        let waits = if k == 0.0 { "check" } else { "acknowledge" };
        assert_eq!(m["waiting"], waits, "{name}: {m}");
        let said = m["hold"]["message"].as_str().unwrap();
        assert!(said.contains("channel 2"), "{name}: {said}");
        c.done("stop", json!({})).await;
        wait(&mut c, "the end", |d| d["state"] == "finished").await;
    }
}

/// A monitor that the model does not hold makes no other setup of the test, and the state,
/// the check and the ledger all say that it was not checked.
pub async fn a_monitor_the_model_does_not_hold_is_said_to_be_unchecked(kind: &'static Kind) {
    let b = Bench::new(kind, "unchecked");
    let mut without = (kind.rows)();
    without[1]["enabled"] = json!(false);
    let own = second_gauge(&b, "whole", 1.0);
    let mut c = b.service(&own).await;
    set_rows(&mut c, without).await;
    c.configure((kind.config)()).await;
    let hash = b.store_from(c).await;
    let mut c = b.service(&own).await;
    let s = c.done("model.load", b.load(&hash, "step")).await;
    let unchecked = &s["model"]["not_checked"];
    assert_eq!(unchecked[0]["channel"], 2, "{s}");
    assert_eq!(unchecked.as_array().unwrap().len(), 1, "{s}");
    let m = start_and_check(&mut c).await;
    let check = &m["checks"][0];
    assert_eq!(check["verdict"], "current", "{m}");
    assert_eq!(check["sorting"][0]["pattern"], "gauge_not_judged", "{m}");
    let said = check["message"].as_str().unwrap();
    assert!(
        said.contains("not checked, since the model does not hold it: channel 2"),
        "{said}"
    );
    wait(&mut c, "a level", |d| d["phase"] == b.kind.at_a_level).await;
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    let entry = b.ledger().remove(0);
    let note = entry["sorting"][0]["note"].as_str().unwrap();
    assert!(note.contains("channel 2"), "{entry}");
}

/// The seat's name does not sign for a person: a hold is answered, and a setup declared
/// untouched, by a name typed for it, and the record has it with the seat and the time.
pub async fn a_word_without_a_typed_name_is_refused(kind: &'static Kind) {
    let b = Bench::new(kind, "names");
    let hash = b.store(&b.original()).await;
    let loud = b.structure("loud", StandardPlant::Modal4x4.build(), 5.0);
    let mut c = b.service(&loud).await;
    let no_name = [
        json!(null),
        json!(""),
        json!("  \t "),
        json!("-"),
        json!("\u{200b}\u{200b}"),
        json!("Robin\u{202e}nosreP"),
    ];
    for name in &no_name {
        let mut load = b.load(&hash, "step");
        load["operator"] = name.clone();
        let e = c.not_done("model.load", load).await;
        assert_eq!(e["reason"], "no_name", "{name}: {e}");
    }
    let s = c.done("model.load", b.load(&hash, "step")).await;
    let declared = s["model"]["declared_by"]["by"].as_str().unwrap();
    assert!(declared.starts_with("Robin Person at "), "{declared}");
    let m = start_and_check(&mut c).await;
    ended_early(&m, "over_prediction");
    for name in &no_name {
        let mut word = signed("The cables were looked at");
        word["operator"] = name.clone();
        let e = c.not_done("model.acknowledge", word).await;
        assert_eq!(e["reason"], "no_name", "{name}: {e}");
    }
    let s = c.done("state", json!({})).await;
    assert_eq!(s["model"]["waiting"], "acknowledge", "{s}");
    assert_eq!(s["model"]["acknowledged"], Value::Null, "{s}");
    let s = c
        .done("model.acknowledge", signed("The cables were looked at"))
        .await;
    let word = &s["model"]["acknowledged"];
    assert_eq!(word["by"], PERSON, "{word}");
    assert_ne!(word["seat"].as_str().unwrap(), "", "{word}");
    assert!(word["at_unix"].as_f64().unwrap() > 1.7e9, "{word}");
    c.done("stop", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    // That word closed the hold in the service's register. The answer for a reading a run goes
    // on by is in the ledger too, under the name and the seat.
    let moved = b.structure("moved", modal_4x4_moved(), 1.0);
    let mut c = b.service(&moved).await;
    c.done("model.load", b.load(&hash, "step")).await;
    start_and_check(&mut c).await;
    c.done("model.acknowledge", signed("The cables were mended"))
        .await;
    wait(&mut c, "a level", |d| d["phase"] == b.kind.at_a_level).await;
    let entry = b.ledger().pop().unwrap();
    assert_eq!(entry["action"]["kind"], "accepted_by_person", "{entry}");
    for person in [&entry["action"]["person"], &entry["declared_by"]] {
        let person = person.as_str().unwrap();
        assert!(person.starts_with("Robin Person at "), "{entry}");
    }
    assert!(entry["time"]["unix"].as_f64().unwrap() > 1.7e9);
    c.done("abort", json!({})).await;
    wait(&mut c, "the end", |d| d["state"] == "finished").await;
    b.assert_states(&c);
}

/// A protection cuts a burst within a fraction of a second of its first drive, as it does the
/// test's own identification, on an article it trips on in both. `edit` puts the line on the
/// channel table.
pub async fn a_protection_cuts_a_burst_as_fast_as_the_tests_own_identification(
    kind: &'static Kind,
    gain: f64,
    edit: impl Fn(&mut Value),
) {
    let b = Bench::new(kind, "as-fast");
    let hash = b.store(&b.original()).await;
    let article = b.structure("as-fast", StandardPlant::Modal4x4.build(), gain);
    for model in [false, true] {
        let mut c = b.service(&article).await;
        let mut rows = (kind.rows)();
        edit(&mut rows);
        set_rows(&mut c, rows).await;
        c.configure((kind.config)()).await;
        if model {
            c.done("model.load", b.load(&hash, "step")).await;
            start(&mut c).await;
            c.done("model.check", json!({})).await;
        } else {
            c.done("start", json!({})).await;
        }
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(s["end"]["outcome"], "aborted", "{s}");
        assert!(s["end"]["trip"].is_object(), "{s}");
        let log = super::record_log(&s).await;
        let trip = log.iter().find(|l| l["kind"] == "trip").unwrap();
        let cut = trip["frame"].as_f64().unwrap() / FS;
        println!("{}, model {model}: cut {cut:.4} s in", kind.module);
        assert!(cut < 0.1, "{cut} s: {trip}");
        if model {
            let driven = s["model"]["check_seconds"].as_f64().unwrap();
            assert!((driven - cut).abs() < 0.02, "{driven} s driven, {cut} s");
        }
    }
}

/// A stop while the run rises on the model's drive, and one while its comparison waits for a
/// person, end it at once. The first leaves no hold, and the second leaves the one there was.
pub async fn a_stop_ends_a_rise_and_a_review(kind: &'static Kind) {
    let mut b = Bench::new(kind, "rise");
    let original = b.original();
    let hash = b.store(&original).await;
    b.speed = PACED;
    let mut took = Vec::new();
    for (mode, verb) in [
        (None, "stop"),
        (Some("step"), "stop"),
        (None, "abort"),
        (Some("step"), "abort"),
    ] {
        let mut c = b.service(&original).await;
        if let Some(mode) = mode {
            c.done("model.load", b.load(&hash, mode)).await;
            start_and_check(&mut c).await;
        } else {
            c.done("start", json!({})).await;
        }
        wait(&mut c, "a level", |d| d["phase"] == kind.at_a_level).await;
        let asked = std::time::Instant::now();
        c.done(verb, json!({})).await;
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        took.push(asked.elapsed().as_secs_f64());
        assert_eq!(s["end"]["outcome"], format!("operator_{verb}"), "{s}");
        let said = s["end"]["message"].as_str().unwrap();
        assert!(!said.contains("leaves a hold"), "{said}");
    }
    println!("{}: seconds from asking to the end seen, at {PACED} times: stop {:.3} without a model and {:.3} with, abort {:.3} and {:.3}", kind.module, took[0], took[1], took[2], took[3]);
    assert_eq!(b.actions(), ["model_used", "model_used"]);
    assert!(b.registered().is_empty());

    for (n, verb) in ["stop", "abort"].iter().enumerate() {
        let mut c = b.service(&one_gauge_up(&b)).await;
        c.done("model.load", b.load(&hash, "compare")).await;
        c.done("start", json!({})).await;
        wait(&mut c, "the hold", |d| {
            d["model"]["waiting"] == "acknowledge" && d["state"] == "review"
        })
        .await;
        c.done(verb, json!({})).await;
        let s = wait(&mut c, "the end", |d| d["state"] == "finished").await;
        assert_eq!(s["end"]["outcome"], format!("operator_{verb}"), "{s}");
        let said = s["end"]["message"].as_str().unwrap();
        assert!(said.contains("leaves a hold"), "{said}");
        assert_eq!(b.registered().len(), n + 1);
        b.assert_states(&c);
    }
}
