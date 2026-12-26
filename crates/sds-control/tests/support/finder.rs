//! The Model Finder tests' bench: the simulator's 4 by 4 modal structure with modes that
//! soften as they respond, given as a plant file, and a service set up on it.

use super::{options, plant_row, serve, Client};
use hertzforge_hal_sim::plants::{NamedPlant, StandardPlant};
use hertzforge_hal_sim::{Discretization, ModalPlant, ModalSoftening, PlantModel};
use hertzforge_sdm::{HermitianStack, C64};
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
use tokio::net::TcpListener;

pub const LONG: Duration = Duration::from_secs(600);
pub const AGENT: &str = "Bench agent";
/// The person in control, as the service names them.
pub const SHELL: &str = "Shell (controller)";
pub const FS: f64 = 4096.0;
pub const NPTS: usize = 2048;
const BAND: (f64, f64) = (160.0, 1500.0);
/// Each drive's rms at the highest test, V.
const DRIVE_VRMS: f64 = 0.5;

fn modal(p: NamedPlant) -> ModalPlant {
    match p.model {
        PlantModel::Modal(m) => m,
        _ => panic!("a modal structure"),
    }
}

/// The structure with every mode in the band softening, the reference amplitude of
/// each being what the drives bring it to at full level.
pub fn softening(p: NamedPlant, fraction: f64) -> ModalPlant {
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
        fraction,
        smoothing: 0.2,
        read_samples: 4096,
        log: None,
    });
    m
}

/// The structure as a plant file (`docs/plant-file.md`), outputs at `1X+` to `4X+` and
/// drives at `5Z+` to `8Z+`.
fn structure(p: &ModalPlant) -> Value {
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
    json!({
        "kind": "modal", "name": "Bracket",
        "outputs": (1..=4).map(|k| json!({"dof": format!("{k}X+"), "quantity": "acceleration",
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
}

/// The plant file written in `dir`. Answers its path and SHA-256.
fn structure_file(dir: &Path, plant: &Value) -> (String, String) {
    let text = plant.to_string();
    std::fs::create_dir_all(dir).unwrap();
    let path = dir.join("structure.json");
    std::fs::write(&path, &text).unwrap();
    let digest = Sha256::digest(text.as_bytes());
    let hex = digest.iter().map(|b| format!("{b:02x}")).collect();
    (path.display().to_string(), hex)
}

/// What the structure answers to drives of `DRIVE_VRMS` at a coherence of 0.3 between
/// each two, on the band's lines.
pub fn reference() -> Value {
    let plant = StandardPlant::Modal4x4.build();
    let df = FS / NPTS as f64;
    let h = plant.model.analytic_frf(NPTS / 2 + 1, df, FS);
    let lo = (BAND.0 / df).round() as usize;
    let hi = (BAND.1 / df).round() as usize + 1;
    let psd = DRIVE_VRMS * DRIVE_VRMS / ((hi - lo) as f64 * df);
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

/// A configuration of four controls and four drives, two tests in its series.
pub fn config() -> Value {
    let high = reference();
    // 6 dB under the other by power.
    let mut low = high.clone();
    for part in ["re", "im"] {
        for x in low[part].as_array_mut().unwrap() {
            *x = json!(x.as_f64().unwrap() / 4.0);
        }
    }
    json!({
        "title": "Bracket Model", "operator": "A. Operator", "article": "Bracket",
        "channels": {
            "controls": (1..=4).map(|c| json!({"channel": c})).collect::<Vec<_>>(),
            "drives": (5..=8).map(|d| json!({"channel": d, "ceiling_vrms": 5})).collect::<Vec<_>>(),
        },
        "estimation": {"fs_hz": FS, "n_pts": NPTS},
        "series": [{"name": "Acceptance", "reference": low},
                   {"name": "Qualification", "reference": high}],
        "identity": {"design": {"name": "Bracket", "part_number": "B-1", "revision": "A"},
                     "unit": {"serial": "SN 1"}},
    })
}

pub fn rows() -> Value {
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

/// One drive, one control and one limit gauge on two modes that soften a little: the
/// plant file, the channel table and a configuration of few lines and three levels.
pub fn two_modes() -> (Value, Value, Value) {
    let plant = json!({
        "kind": "modal", "name": "Two Modes",
        "outputs": (1..=2).map(|k| json!({"dof": format!("{k}X+"), "quantity": "acceleration",
                                          "unit": "g"})).collect::<Vec<_>>(),
        "drives": [{"dof": "5Z+", "unit": "V"}],
        "modes": [{"f_hz": 95.0, "q": 9.0, "drive_shape": [1.0], "output_shape": [0.8, 0.5]},
                  {"f_hz": 150.0, "q": 10.0, "drive_shape": [1.0], "output_shape": [0.6, -0.7]}],
        "discretization": {"kind": "fitted", "band_hz": 400.0},
        "softening": {"modes": [0], "reference_rms": [8.0e-6], "fraction": 0.02},
    });
    let mut rows = vec![
        plant_row(1, "control", 1, "X+"),
        plant_row(2, "monitor", 2, "X+"),
    ];
    for r in &mut rows {
        r["channel_type"] = json!("acceleration");
    }
    rows.push(plant_row(3, "drive", 5, "Z+"));
    let freqs: Vec<f64> = (16..=43).map(|k| f64::from(k) * 4.0).collect();
    let flat = |g2: f64| {
        json!({"kind": "inline", "freqs_hz": freqs, "n": 1, "re": vec![g2; freqs.len()],
               "im": vec![0.0; freqs.len()]})
    };
    let config = json!({
        "title": "Golden Bracket Model", "operator": "A. Operator", "article": "Bracket, SN 0007",
        "specification": {"document": "Test procedure", "clause": "5.1"},
        "channels": {"controls": [{"channel": 1}],
                     "drives": [{"channel": 3, "ceiling_vrms": 5}],
                     "limits": [{"channel": 2, "ceiling": 0.05}]},
        "estimation": {"fs_hz": 4096, "n_pts": 1024},
        "series": [{"name": "Acceptance", "reference": flat(0.0005)},
                   {"name": "Qualification", "reference": flat(0.001)}],
        "levels": {"ladder_db": [-12, -6, 0]},
        "identity": {"design": {"name": "Bracket", "part_number": "B-1", "revision": "A"},
                     "unit": {"serial": "SN 0007"}},
    });
    (plant, Value::from(rows), config)
}

/// A service on a structure of this test's own, with a person in control and an agent
/// connected.
pub struct Bench {
    pub dir: PathBuf,
    pub person: Client,
    pub agent: Client,
    pub service: Arc<Service>,
    people: std::net::SocketAddr,
}

impl Drop for Bench {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

impl Bench {
    /// `fraction` is how far each mode softens at most; `speed` 0 runs unpaced.
    pub async fn new(name: &str, fraction: f64, speed: f64) -> Bench {
        let plant = softening(StandardPlant::Modal4x4.build(), fraction);
        Bench::on(name, &structure(&plant), rows(), speed, LONG).await
    }

    /// [`Bench::new`], unpaced, with a structure that is still coming back when the closing
    /// surveys end.
    pub async fn slow(name: &str, fraction: f64) -> Bench {
        Bench::remembering(name, fraction, 0.004).await
    }

    /// [`Bench::new`], unpaced, with `smoothing` for the weight of the newest second in what
    /// the structure remembers: the smaller, the longer it takes to come back.
    pub async fn remembering(name: &str, fraction: f64, smoothing: f64) -> Bench {
        let mut plant = softening(StandardPlant::Modal4x4.build(), fraction);
        plant.softening.as_mut().unwrap().smoothing = smoothing;
        Bench::on(name, &structure(&plant), rows(), 0.0, LONG).await
    }

    /// On the structure of the plant file `plant`, with the table `rows`; a run nobody
    /// controls goes on for `grace`.
    pub async fn on(name: &str, plant: &Value, rows: Value, speed: f64, grace: Duration) -> Bench {
        let dir = std::env::temp_dir().join(format!("model-finder-{name}-{}", std::process::id()));
        std::fs::remove_dir_all(&dir).ok();
        let (path, sha256) = structure_file(&dir, plant);
        let scanner = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "not installed on this test host".into(),
        )));
        // A client that reads nothing is let go after three heartbeats, and the agent reads
        // nothing while the person waits for a run.
        let mut o = options(scanner, speed, grace, Duration::from_secs(60));
        o.data_root = dir.clone();
        o.capture_root = Some(dir.join("runs"));
        // Unpaced, the station runs far ahead of the disk.
        o.record.stream_buffer_s = 600.0;
        let svc = Service::with_options(o);
        svc.set_site_ceiling(Arc::new(FixedCeiling(Level::Run)));
        let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
        let agents = listener.local_addr().unwrap();
        tokio::spawn(server::serve_as_agent(
            listener,
            svc.clone(),
            AgentClient::for_tests(AGENT, Level::Run),
        ));
        let agent = Client::connect(agents).await;
        let people = serve(svc.clone()).await;
        let mut person = Client::connect(people).await;
        person.ok("session.claim", json!({"name": "Shell"})).await;
        person
            .ok(
                "station.select",
                json!({"kind": "sim", "simulator": {"plant": {"path": path, "sha256": sha256}}}),
            )
            .await;
        let rev = person.ok("channels.get", json!({})).await["revision"].clone();
        person
            .ok("channels.set", json!({"revision": rev, "channels": rows}))
            .await;
        Bench {
            dir,
            person,
            agent,
            service: svc,
            people,
        }
    }

    /// Another person's screen, which holds no control.
    pub async fn another(&self) -> Client {
        Client::connect(self.people).await
    }

    pub async fn configured(name: &str, fraction: f64, speed: f64) -> Bench {
        Bench::configured_for(name, fraction, speed, LONG).await
    }

    /// Configured, on a service that stops a run nobody controls after `grace`.
    pub async fn configured_for(name: &str, fraction: f64, speed: f64, grace: Duration) -> Bench {
        let plant = structure(&softening(StandardPlant::Modal4x4.build(), fraction));
        let mut b = Bench::on(name, &plant, rows(), speed, grace).await;
        b.person
            .ok("model_finder.configure", json!({"config": config()}))
            .await;
        b
    }

    /// Arm and start, by the person.
    pub async fn started(&mut self) {
        let s = self.person.ok("model_finder.arm", json!({})).await;
        assert_eq!(s["state"], "armed", "{s}");
        self.person.ok("model_finder.start", json!({})).await;
    }

    pub async fn until(&mut self, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
        until(&mut self.person, what, pred).await
    }
}

/// The first `model_finder.status` that satisfies `pred`, as the person's client heard it.
pub async fn until(c: &mut Client, what: &str, pred: impl Fn(&Value) -> bool) -> Value {
    let i = c
        .wait_for(what, LONG, |e| {
            e.topic() == "model_finder.status" && pred(e.data())
        })
        .await;
    c.events[i].data().clone()
}

pub fn folder(state: &Value) -> PathBuf {
    Path::new(state["record"]["folder"].as_str().unwrap()).to_path_buf()
}
