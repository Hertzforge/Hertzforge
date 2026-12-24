//! A run on the simulator with a wrapper of the test's own around it, inside everything
//! the service puts there: what the wrapper sees read and driven is what the station sees.

use super::config::{self, Overrides, WireFinder};
use super::run::{configured_view, ArmContext, Configured, FinderRun, Release};
use super::view;
use crate::pulse::rails::Shared;
use crate::record::RecordOptions;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Samples of one engine block, the loop's own setting.
const BLOCK: usize = 256;
const N_PTS: usize = 1024;

/// One control, one limit gauge and one drive.
fn table() -> ChannelTable {
    let row = |index: u32, role: &str, node: u32, direction: &str| {
        let drive = role == "drive";
        json!({"index": index, "enabled": true, "description": role, "role": role,
               "physical": null, "interface": "single_ended", "iepe_bias_v": null,
               "units": if drive { "V" } else { "g" },
               "channel_type": if drive { "voltage" } else { "acceleration" },
               "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
               "range_max": if drive { 10 } else { 100 }, "polarity": "positive",
               "control_group": null,
               "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null},
               "node": node, "direction": direction})
    };
    let rows = [
        row(1, "control", 1, "X+"),
        row(2, "monitor", 2, "X+"),
        row(3, "drive", 5, "Z+"),
    ];
    crate::table::parse_rows(&Value::from(rows.to_vec())).unwrap()
}

/// Two modes that do not change with level.
fn plant() -> Value {
    json!({
        "kind": "modal", "name": "Two Modes",
        "outputs": (1..=2).map(|k| json!({"dof": format!("{k}X+"), "quantity": "acceleration",
                                          "unit": "g"})).collect::<Vec<_>>(),
        "drives": [{"dof": "5Z+", "unit": "V"}],
        "modes": [{"f_hz": 95.0, "q": 9.0, "drive_shape": [1.0], "output_shape": [0.8, 0.5]},
                  {"f_hz": 150.0, "q": 10.0, "drive_shape": [1.0], "output_shape": [0.6, -0.7]}],
        "discretization": {"kind": "fitted", "band_hz": 400.0},
    })
}

fn configuration() -> Value {
    let freqs: Vec<f64> = (16..=44).map(|k| f64::from(k) * 4.0).collect();
    let n = freqs.len();
    json!({
        "title": "Bracket", "operator": "A. Operator", "article": "Bracket",
        "channels": {"controls": [{"channel": 1}],
                     "drives": [{"channel": 3, "ceiling_vrms": 5}],
                     "limits": [{"channel": 2, "ceiling": 0.05}]},
        "estimation": {"fs_hz": 4096, "n_pts": N_PTS},
        "series": [{"name": "Qualification",
                    "reference": {"kind": "inline", "freqs_hz": freqs, "n": 1,
                                  "re": vec![0.001; n], "im": vec![0.0; n]}}],
        "levels": {"ladder_db": [-12, -6, 0]},
        "identity": {"design": {"name": "Bracket", "part_number": "B-1"}},
    })
}

/// What the station has read and been driven with.
#[derive(Default)]
struct Seen {
    read: AtomicUsize,
    /// Samples read and written since the mark was set, and the largest one written.
    marked: Mutex<Option<(usize, usize, f32)>>,
    /// The rms of the newest drive written.
    drive: Mutex<f32>,
}

/// Looks at each read as it comes back, before the run does.
type Act = Box<dyn FnMut(&Seen, &mut [f32]) + Send>;

struct Watched {
    inner: Box<dyn Backend>,
    seen: Arc<Seen>,
    channels: usize,
    act: Act,
}

impl Backend for Watched {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let read = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = read {
            if let Some(m) = self.seen.marked.lock().unwrap().as_mut() {
                m.0 += n;
            }
            self.seen.read.fetch_add(n, Ordering::SeqCst);
            (self.act)(&self.seen, &mut out[..n * self.channels]);
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        if let Some(m) = self.seen.marked.lock().unwrap().as_mut() {
            m.1 += drive.len();
            m.2 = drive.iter().fold(m.2, |a, v| a.max(v.abs()));
        }
        let ms = drive.iter().map(|v| v * v).sum::<f32>() / drive.len().max(1) as f32;
        *self.seen.drive.lock().unwrap() = ms.sqrt();
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
}

/// A folder of a test's own, gone with it.
struct Dir(PathBuf);

impl Drop for Dir {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

struct Bench {
    dir: Dir,
    run: Arc<FinderRun>,
    seen: Arc<Seen>,
}

impl Bench {
    fn new(name: &str, config: Value, act: impl FnOnce(&Arc<FinderRun>) -> Act) -> Bench {
        let dir = std::env::temp_dir().join(format!("sds-finder-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let dir = Dir(dir);
        let table = table();
        let (wire, found) = config::parse(&config, &table, "sim", &|_: &str| None).unwrap();
        assert!(found.errors.is_empty(), "{:?}", found.errors);
        let overrides = Overrides::default();
        let ready = ready(&wire, &overrides, &table);
        let c = Configured {
            check: json!({"plan": view::plan_json(&wire, &ready, &table)}),
            wire,
            ready,
            overrides,
            table,
            source: "SIM",
            class: "simulator",
        };
        let first = configured_view("finder-test", &c);
        let (notify, _) = tokio::sync::mpsc::unbounded_channel();
        let run = FinderRun::new(
            "finder-test".into(),
            Arc::new(Shared::new(first, notify)),
            c,
        );
        let run = Arc::new(run);
        let seen = Arc::new(Seen::default());
        let (act, watched) = (act(&run), seen.clone());
        *run.around.lock().unwrap() = Some(Box::new(move |inner| {
            Box::new(Watched {
                inner,
                seen: watched,
                channels: 2,
                act,
            })
        }));
        let b = Bench { dir, run, seen };
        b.run.arm(b.arm_context()).unwrap();
        b.run.start("Test".into()).unwrap();
        b
    }

    fn arm_context(&self) -> ArmContext {
        let path = self.dir.0.join("plant.json");
        let bytes = plant().to_string();
        std::fs::write(&path, &bytes).unwrap();
        let sha: String = Sha256::digest(bytes.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        let plant = crate::sim_plant::PlantFile::load(&path, &sha).unwrap();
        ArmContext {
            table: self.run.table.clone(),
            plant: Some(Arc::new(plant)),
            records_root: self.dir.0.join("records"),
            revision: 1,
            devices: Vec::new(),
            record: RecordOptions {
                stream_buffer_s: 600.0,
                ..RecordOptions::default()
            },
            sim_speed: 0.0,
            factory: None,
            law: None,
            by: "Test".into(),
        }
    }

    fn until(&self, state: &str) -> Value {
        let end = Instant::now() + Duration::from_secs(120);
        loop {
            let v = self.run.view();
            if v.state == state {
                if state == "finished" {
                    closed(&v.json);
                }
                return v.json.clone();
            }
            assert!(
                v.state != "finished" && Instant::now() < end,
                "waiting for {state}: {:#}",
                v.json
            );
            std::thread::sleep(Duration::from_millis(5));
        }
    }

    fn log(&self) -> String {
        let entries = self.run.shared.log_since(0).0;
        let all: Vec<String> = entries.iter().map(|e| e.to_json().to_string()).collect();
        all.join("\n")
    }

    /// Every file of the run's folder that is text, as one.
    fn record(&self, state: &Value) -> String {
        let folder = PathBuf::from(state["record"]["folder"].as_str().unwrap());
        texts(&folder).replace("\": ", "\":")
    }
}

/// Wait for the record: it closes after the run has finished.
fn closed(state: &Value) {
    let manifest = Path::new(state["record"]["folder"].as_str().unwrap()).join("run.json");
    let end = Instant::now() + Duration::from_secs(60);
    while !std::fs::read_to_string(&manifest).is_ok_and(|t| t.contains("\"complete\": true")) {
        assert!(Instant::now() < end, "the record did not close");
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn texts(folder: &Path) -> String {
    let mut all = String::new();
    for e in std::fs::read_dir(folder).unwrap() {
        let p = e.unwrap().path();
        if p.is_dir() {
            all += &texts(&p);
        } else {
            all += &std::fs::read_to_string(&p).unwrap_or_default();
        }
    }
    all
}

fn ready(w: &WireFinder, o: &Overrides, t: &ChannelTable) -> config::Ready {
    config::ready(w, o, t, None).unwrap_or_else(|e| panic!("{e:?}"))
}

fn part(run: &FinderRun) -> Option<String> {
    run.view().json["part"].as_str().map(str::to_owned)
}

/// A repeatable stream of noise of unit variance or so.
fn noise() -> impl FnMut() -> f32 {
    let mut x = 0x9E37_79B9_7F4A_7C15u64;
    move || {
        let mut sum = 0.0;
        for _ in 0..12 {
            x ^= x << 13;
            x ^= x >> 7;
            x ^= x << 17;
            sum += (x >> 40) as f32 / (1u64 << 24) as f32;
        }
        sum - 6.0
    }
}

#[test]
fn an_abort_inside_a_frame_stops_within_a_block_and_nothing_is_driven_after_it() {
    // At several places in the frame, each of them inside a block of its own.
    for after in [N_PTS + 1, N_PTS + 300, N_PTS + 900] {
        let b = Bench::new(&format!("abort-{after}"), configuration(), |run| {
            let run = Arc::downgrade(run);
            let mut climbing = None;
            Box::new(move |seen, _| {
                let Some(run) = run.upgrade() else { return };
                let read = seen.read.load(Ordering::SeqCst);
                if climbing.is_none() && part(&run).as_deref() == Some("climb") {
                    climbing = Some(read);
                }
                let due = climbing.is_some_and(|from| read >= from + after);
                let mut marked = seen.marked.lock().unwrap();
                if due && marked.is_none() {
                    assert!(*seen.drive.lock().unwrap() > 0.0, "it is driving");
                    *marked = Some((0, 0, 0.0));
                    drop(marked);
                    run.end("aborted", "Test");
                }
            })
        });
        let v = b.until("finished");
        let end = &v["end"];
        assert_eq!(end["outcome"], "aborted", "{end}");
        assert_eq!(end["emergency_stop"], true);
        let at = &end["stopped_at"];
        let (samples, of) = (at["samples"].as_u64().unwrap(), at["of"].as_u64().unwrap());
        assert!(samples < of, "inside a frame: {at}");
        let (read, written, largest) = b.seen.marked.lock().unwrap().expect("the abort was asked");
        assert!(read <= BLOCK, "{read} samples were read after the abort");
        assert_eq!((written, largest), (0, 0.0), "driven after the abort");
        assert!(v["model"].is_null());
    }
}

/// Change what the gauges read once `bursts` bursts have ended.
fn once_climbed(
    bursts: usize,
    mut change: impl FnMut(&Seen, &mut [f32]) + Send + 'static,
) -> impl FnOnce(&Arc<FinderRun>) -> Act {
    move |run| {
        let run = Arc::downgrade(run);
        Box::new(move |seen, x| {
            let Some(run) = run.upgrade() else { return };
            let v = run.view();
            let ended = v.json["bursts"].as_array().map_or(0, Vec::len);
            if v.json["part"] == "climb" && ended >= bursts {
                change(seen, x);
            }
        })
    }
}

#[test]
fn a_burst_far_over_its_limit_holds_and_no_higher_level_is_played() {
    let louder = |_: &Seen, x: &mut [f32]| x.iter_mut().for_each(|v| *v *= 60.0);
    let b = Bench::new("far-over", configuration(), once_climbed(1, louder));
    let held = b.until("held");
    assert_eq!(held["hold"]["what"], "far_over", "{}", held["hold"]);
    let reason = held["hold"]["reasons"][0].as_str().unwrap();
    assert!(reason.contains("over its limit"), "{reason}");
    let played = held["bursts"].as_array().unwrap().len();
    b.run
        .release(
            Release::Continue,
            "Take the closing survey".into(),
            "A".into(),
        )
        .unwrap();
    let v = b.until("finished");
    assert_eq!(v["bursts"].as_array().unwrap().len(), played);
    assert_eq!(v["end"]["outcome"], "climb_ended", "{}", v["end"]);
    let words = v["end"]["message"].as_str().unwrap();
    assert!(words.contains("far over a response limit"), "{words}");
    assert!(b.log().contains("A burst read far over"), "{}", b.log());
    let kept = b.record(&v);
    assert!(kept.contains("\"far_over\"") && kept.contains("Take the closing survey"));
}

#[test]
fn a_step_that_can_not_be_judged_holds_the_climb_for_a_person() {
    let mut noise = noise();
    let scatter = move |_: &Seen, x: &mut [f32]| {
        let rms = (x.iter().map(|v| v * v).sum::<f32>() / x.len() as f32).sqrt();
        x.iter_mut().for_each(|v| *v += 3.0 * rms * noise());
    };
    let mut few = configuration();
    few["levels"]["burst_frames"] = json!(8);
    let b = Bench::new("not-judged", few, move |_| Box::new(scatter));
    let held = b.until("held");
    let hold = &held["hold"];
    assert_eq!(hold["what"], "not_judged", "{hold}");
    assert_eq!(hold["actions"], json!(["continue", "end_climb"]));
    let reason = hold["reasons"][0].as_str().unwrap();
    assert!(
        reason.contains("the averages at gauge 1 scatter by"),
        "{reason}"
    );
    let bursts = held["bursts"].as_array().unwrap();
    assert_eq!(bursts.last().unwrap()["verdict"]["what"], "not_judged");
    b.run
        .release(
            Release::EndClimb,
            "The noise is looked at first".into(),
            "A".into(),
        )
        .unwrap();
    let v = b.until("finished");
    assert_eq!(v["end"]["outcome"], "climb_ended", "{}", v["end"]);
    assert_eq!(v["end"]["message"], "The climb was ended at a hold.");
    assert!(b.log().contains("could not be judged"), "{}", b.log());
    let kept = b.record(&v);
    assert!(kept.contains("\"not_judged\""));
    // The engine keeps a person's reason in the model too.
    let model = b.run.view().json["model"]["folder"]
        .as_str()
        .unwrap()
        .to_owned();
    let model = texts(Path::new(&model));
    assert!(model.contains("The noise is looked at first"));
}

/// The end of a run whose gauges read what `change` makes of them from the start.
fn ended_by(name: &str, mut change: impl FnMut(&Seen, &mut [f32]) + Send + 'static) -> Bench {
    Bench::new(name, configuration(), move |_| {
        Box::new(move |seen, x| change(seen, x))
    })
}

#[test]
fn a_first_survey_that_can_not_be_used_ends_the_run_by_name() {
    let (mut n1, mut n2, mut n3) = (noise(), noise(), noise());
    let cases = [
        (
            "poor_coherence",
            ended_by("coherence", move |s, x| {
                let v = *s.drive.lock().unwrap();
                x.iter_mut().for_each(|y| *y = 0.5 * v * n1());
            }),
        ),
        (
            "limit_in_noise",
            ended_by("noise", move |_, x| {
                x.iter_mut().for_each(|y| *y += 0.5 * n2());
            }),
        ),
        (
            "control_gauge",
            ended_by("dead", move |_, x| {
                x.iter_mut().step_by(2).for_each(|y| *y = 1e-4 * n3());
                x.iter_mut()
                    .skip(1)
                    .step_by(2)
                    .for_each(|y| *y += 1e-4 * n3());
            }),
        ),
        (
            "survey_too_low",
            ended_by("low", |_, x| x.iter_mut().for_each(|y| *y *= 1e-3)),
        ),
    ];
    for (name, b) in cases {
        let v = b.until("finished");
        let end = &v["end"];
        assert_eq!(end["outcome"], "failed", "{end}");
        assert_eq!(end["reason"], name, "{end}");
        assert!(v["bursts"].as_array().unwrap().is_empty());
        assert!(
            b.record(&v).contains(&format!("\"reason\":\"{name}\"")),
            "{name}"
        );
    }
}
