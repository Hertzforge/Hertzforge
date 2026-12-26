//! A run on the simulator with a wrapper of the test's own around it, inside everything
//! the service puts there: what the wrapper sees read and driven is what the station sees.

use super::caller::{find_model, CallerStop, Found};
use super::config::{self, Overrides, WireFinder};
use super::run::{configured_view, ArmContext, Configured, FinderRun, Release, OPERATOR_STOP};
use super::{simulator_only, view};
use crate::mimo::holds::{channels_of, Holds};
use crate::protocol::MethodError;
use crate::pulse::rails::Shared;
use crate::record::RecordOptions;
use crate::station::{DriverScanner, Selection};
use crate::stored_model::Signed;
use hertzforge_article_model::holds::Held;
use hertzforge_article_model::ledger::Verdict;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_model_finder::Trip;
use hertzforge_module_abi::StationClass;
use serde_json::{json, Value};
use sha2::{Digest, Sha256};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// Samples of one engine block, the loop's own setting.
const BLOCK: usize = 256;
const N_PTS: usize = 1024;

/// One control, one limit gauge and one drive.
pub(super) fn table() -> ChannelTable {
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
pub(super) fn plant() -> Value {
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

pub(super) fn configuration() -> Value {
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
    /// The rms of the block the mark was set in, and of each one written after it.
    before: Mutex<f32>,
    after: Mutex<Vec<f32>>,
    /// The station's own stop breaks down.
    broken: AtomicBool,
    /// The station's next read fails.
    fault: AtomicBool,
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
        if self.seen.fault.swap(false, Ordering::SeqCst) {
            return Err(HalError::NotConnected);
        }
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
        let rms = ms.sqrt();
        let mut last = self.seen.drive.lock().unwrap();
        if self.seen.marked.lock().unwrap().is_some() {
            let mut after = self.seen.after.lock().unwrap();
            if after.is_empty() {
                *self.seen.before.lock().unwrap() = *last;
            }
            after.push(rms);
        }
        *last = rms;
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
        let broken = self.seen.broken.swap(false, Ordering::SeqCst);
        assert!(!broken, "the station's stop broke down");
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
            needs_ceiling: false,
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
        Bench { dir, run, seen }
    }

    fn started(name: &str, config: Value, act: impl FnOnce(&Arc<FinderRun>) -> Act) -> Bench {
        let b = Bench::new(name, config, act);
        b.run.arm(b.arm_context()).unwrap();
        b.run.start("Test".into()).unwrap();
        b
    }

    fn arm_context(&self) -> ArmContext {
        self.arm_context_on(&plant())
    }

    fn arm_context_on(&self, plant: &Value) -> ArmContext {
        let path = self.dir.0.join("plant.json");
        let bytes = plant.to_string();
        std::fs::write(&path, &bytes).unwrap();
        let sha: String = Sha256::digest(bytes.as_bytes())
            .iter()
            .map(|b| format!("{b:02x}"))
            .collect();
        let plant = crate::sim_plant::PlantFile::load(&path, &sha).unwrap();
        ArmContext {
            cleared: simulator_only(StationClass::HertzforgeSim).unwrap(),
            class: StationClass::HertzforgeSim,
            selection: Selection::Sim,
            scanner: Arc::new(DriverScanner),
            bind: "ws://127.0.0.1:0/".into(),
            table: self.run.table.clone(),
            plant: Some(Arc::new(plant)),
            data_root: self.dir.0.clone(),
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
            law_entry: None,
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
pub(super) fn closed(state: &Value) {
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
        let b = Bench::started(&format!("abort-{after}"), configuration(), |run| {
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
        // The burst it broke off: who ended it, how long it was, and the most that was read.
        let last = v["bursts"].as_array().unwrap().last().unwrap();
        assert_eq!(last["outcome"]["what"], "stopped", "{last}");
        let time_s = last["time_s"].as_f64().unwrap();
        let said = last["outcome"]["message"].as_str().unwrap();
        let who = format!("It was aborted by Test after {time_s:.1} s, before its level");
        assert!(time_s > 0.0 && said.starts_with(&who), "{said}");
        assert!(last["highest"]["over_db"].is_number(), "{last}");
        assert!(last["verdict"].is_null());
        // The end says it whole, for the screen and the report.
        let out = &v["end"]["left_out"];
        assert_eq!((&out["part"], &out["burst"]), (&json!("climb"), &last["n"]));
        assert_eq!(
            (&out["ended_by"], &out["by"]),
            (&json!("abort"), &json!("Test"))
        );
        assert_eq!(out["time_s"], last["time_s"]);
        assert_eq!(out["highest"], last["highest"]);
        let said = out["message"].as_str().unwrap();
        assert!(
            said.starts_with("Not finished, left out: the burst "),
            "{said}"
        );
        assert!(said.contains(" its limit at "), "{said}");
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
    let b = Bench::started("far-over", configuration(), once_climbed(1, louder));
    let held = b.until("held");
    assert_eq!(held["hold"]["what"], "far_over", "{}", held["hold"]);
    let reason = held["hold"]["reasons"][0].as_str().unwrap();
    assert!(reason.contains("over its limit"), "{reason}");
    let played = held["bursts"].as_array().unwrap().len();
    b.run
        .release(
            Release::Continue,
            "Take the closing survey".into(),
            person("A"),
        )
        .unwrap();
    let v = b.until("finished");
    assert_eq!(v["bursts"].as_array().unwrap().len(), played);
    assert_eq!(v["end"]["outcome"], "climb_ended", "{}", v["end"]);
    assert_eq!(v["end"]["reason"], "far_over");
    assert_eq!(v["end"]["by"], "A");
    let words = v["end"]["message"].as_str().unwrap();
    assert!(words.contains("far over a response limit"), "{words}");
    assert!(b.log().contains("A burst read far over"), "{}", b.log());
    let kept = b.record(&v);
    assert!(kept.contains("\"far_over\"") && kept.contains("Take the closing survey"));
}

/// `call` from eight threads at once: how many were taken, and what the others were told.
fn all_at_once(call: impl Fn() -> Result<(), MethodError> + Sync) -> (usize, Vec<String>) {
    let together = std::sync::Barrier::new(8);
    let one = || {
        together.wait();
        call()
    };
    let answers: Vec<_> = std::thread::scope(|s| {
        let all: Vec<_> = (0..8).map(|_| s.spawn(one)).collect();
        all.into_iter().map(|t| t.join().unwrap()).collect()
    });
    let told: Vec<String> = answers
        .iter()
        .filter_map(|r| r.as_ref().err().map(|e| e.message.clone()))
        .collect();
    (answers.len() - told.len(), told)
}

/// The ones beside the first waited unread through the climb. A start was then told that the run
/// was ending, and a release answered the next hold, which nobody had seen.
#[test]
fn a_start_and_a_release_sent_twice_are_taken_once_and_the_others_told_the_state() {
    let louder = |_: &Seen, x: &mut [f32]| x.iter_mut().for_each(|v| *v *= 60.0);
    let b = Bench::new("sent-twice", configuration(), once_climbed(1, louder));
    b.run.arm(b.arm_context()).unwrap();
    let not_now = |verb: &str, told: &[String]| {
        let said = format!("model_finder.{verb} does not apply while the run is running.");
        assert!(told.iter().all(|t| *t == said), "{told:?}");
    };
    let (taken, told) = all_at_once(|| b.run.start("Test".into()));
    assert_eq!(taken, 1);
    not_now("start", &told);
    b.until("held");
    let go_on = || {
        let why = "Take the closing survey".into();
        b.run.release(Release::Continue, why, person("A"))
    };
    let (taken, told) = all_at_once(go_on);
    assert_eq!(taken, 1);
    not_now("release", &told);
    b.until("finished");
}

/// A release whose caller gave up waiting stays in the queue. It answers the hold it was given
/// for, and never the next one, which nobody has looked at.
/// Mutation: take the guard on the hold's number out of `wait_at`.
#[test]
fn a_release_left_from_an_earlier_hold_does_not_answer_the_next() {
    let mut noise = noise();
    let scatter = move |_: &Seen, x: &mut [f32]| {
        let rms = (x.iter().map(|v| v * v).sum::<f32>() / x.len() as f32).sqrt();
        x.iter_mut().for_each(|v| *v += 3.0 * rms * noise());
    };
    let mut few = configuration();
    few["levels"]["burst_frames"] = json!(8);
    let b = Bench::started("late-release", few, move |_| Box::new(scatter));
    b.until("held");
    let first = b.run.hold_number();
    let go_on = |why: &str| b.run.release(Release::Continue, why.into(), person("A"));
    go_on("It was looked at").unwrap();
    (b.run).left_in_the_queue(first, "The one that came late", person("B"));
    let end = Instant::now() + Duration::from_secs(120);
    let ignored = || {
        b.log()
            .contains("by B at Bench was given for an earlier hold")
    };
    while !ignored() {
        let v = b.run.view();
        assert!(v.state != "finished", "{:#}", v.json["released"]);
        assert!(Instant::now() < end, "{:#}", v.json);
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!(b.run.hold_number() > first);
    let v = b.until("held");
    let released = v["released"].as_array().unwrap();
    assert_eq!(released.len(), 1, "{released:?}");
    // One that is given for this hold is taken.
    let done = b
        .run
        .release(Release::EndClimb, "Enough".into(), person("A"));
    done.unwrap();
    assert_eq!(b.until("finished")["end"]["reason"], "ended_at_hold");
}

/// It stood still through a survey while the time driven went up beside it.
#[test]
fn the_drive_still_to_come_counts_down_through_a_survey() {
    let read = Arc::new(Mutex::new(Vec::<(f64, f64)>::new()));
    let kept = read.clone();
    let b = Bench::started("left", configuration(), move |run| {
        let (run, began) = (run.clone(), Instant::now());
        Box::new(move |_, _| {
            let v = run.view();
            if v.json["part"] == "opening_survey_1" && began.elapsed() < Duration::from_secs(2) {
                std::thread::sleep(Duration::from_millis(20));
                let of = |k: &str| v.json["clock"][k].as_f64().unwrap();
                kept.lock().unwrap().push((of("driven_s"), of("left_s")));
            }
        })
    });
    b.until("finished");
    let mut read = read.lock().unwrap().clone();
    read.retain(|(driven, _)| *driven > 0.0);
    read.dedup();
    assert!(read.len() > 1, "{read:?}");
    for w in read.windows(2) {
        assert!(w[1].0 > w[0].0 && w[1].1 < w[0].1, "{read:?}");
    }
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
    let b = Bench::started("not-judged", few, move |_| Box::new(scatter));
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
            person("A"),
        )
        .unwrap();
    let v = b.until("finished");
    assert_eq!(v["end"]["outcome"], "climb_ended", "{}", v["end"]);
    assert_eq!(v["end"]["reason"], "ended_at_hold");
    assert_eq!(v["end"]["by"], "A");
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
    Bench::started(name, configuration(), move |_| {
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

#[test]
fn a_climb_that_ends_before_its_top_level_is_named() {
    let idle = || |_: &Arc<FinderRun>| -> Act { Box::new(|_, _| {}) };
    let (mut ceiling, mut budget) = (configuration(), configuration());
    ceiling["channels"]["drives"][0]["ceiling_vrms"] = json!(0.1);
    budget["levels"]["exposure_budget_s"] = json!(4);
    let cases = [
        ("refused_level", "drive_ceiling", ceiling),
        ("budget", "exposure_budget", budget),
    ];
    for (outcome, name, config) in cases {
        let b = Bench::started(name, config, idle());
        let v = b.until("finished");
        let end = &v["end"];
        assert_eq!(end["outcome"], outcome, "{name}: {end}");
        assert_eq!(end["reason"], name, "{end}");
        assert!(
            end["by"].is_null() && end["emergency_stop"] == false,
            "{end}"
        );
        assert!(!v["model"].is_null(), "what was measured is kept");
    }
}

/// A run stopped by its caller once the climb has read `after` samples.
fn stopped_at(after: usize, name: &str) -> (Bench, Found) {
    let stop = CallerStop::default();
    let asked = stop.clone();
    let b = Bench::new(name, configuration(), move |run| {
        let run = Arc::downgrade(run);
        let mut climbing = None;
        Box::new(move |seen, _| {
            let Some(run) = run.upgrade() else { return };
            let read = seen.read.load(Ordering::SeqCst);
            if climbing.is_none() && part(&run).as_deref() == Some("climb") {
                climbing = Some(read);
            }
            let due = climbing.is_some_and(|from| read >= from + after);
            if due && !asked.asked() {
                assert!(*seen.drive.lock().unwrap() > 0.0, "it is driving");
                *seen.marked.lock().unwrap() = Some((0, 0, 0.0));
                asked.stop("The Series");
            }
        })
    });
    let found = find_model(&b.run, b.arm_context(), "The Series", &stop);
    (b, found)
}

#[test]
fn a_callers_stop_ramps_the_drives_down_from_the_next_block() {
    for after in [N_PTS + 1, N_PTS + 300, N_PTS + 900] {
        let (b, found) = stopped_at(after, &format!("caller-{after}"));
        let Found::Stopped {
            by,
            aborted: false,
            stored: Some(stored),
            ..
        } = found
        else {
            panic!("{found:?}")
        };
        assert_eq!(by.as_deref(), Some("The Series"));
        assert!(stored.folder.join("model.json").is_file());
        let v = b.until("finished");
        assert_eq!(v["end"]["outcome"], "operator_stop", "{}", v["end"]);
        assert_eq!(v["end"]["emergency_stop"], false);
        assert_eq!(v["model"]["content_hash"], stored.content_hash.as_str());
        // One block at most as it was, then the ramp, then what is left of the frame at
        // its foot, 40 dB down, and nothing more.
        let ramp_s = b.run.ready.finder.burst.stop_ramp_s;
        let ramp = (ramp_s * b.run.ready.loop_cfg.fs_hz).ceil() as usize;
        let before = *b.seen.before.lock().unwrap();
        let blocks = b.seen.after.lock().unwrap();
        assert!(blocks[1] < 0.7 * before, "{before}: {blocks:?}");
        let foot = ramp.div_ceil(BLOCK) + 1;
        let low = blocks.iter().skip(foot).all(|rms| *rms < 0.05 * before);
        assert!(low, "{before}: {blocks:?}");
        assert!(blocks.len() * BLOCK <= foot * BLOCK + N_PTS, "{blocks:?}");
        assert_eq!(
            b.seen.marked.lock().unwrap().unwrap().1,
            blocks.len() * BLOCK
        );
    }
}

#[test]
fn a_stop_before_the_arm_drives_nothing() {
    let b = Bench::new("caller-early", configuration(), |_| Box::new(|_, _| {}));
    let stop = CallerStop::default();
    stop.stop("The Series");
    let found = find_model(&b.run, b.arm_context(), "The Series", &stop);
    assert!(
        matches!(&found, Found::Stopped { by: Some(by), stored: None, .. } if by == "The Series"),
        "{found:?}"
    );
    assert_eq!(b.run.view().state, "configured");
    assert_eq!(b.seen.read.load(Ordering::SeqCst), 0);
}

#[test]
fn a_step_that_is_not_stopped_gives_its_model() {
    let b = Bench::new("caller-model", configuration(), |_| Box::new(|_, _| {}));
    let found = find_model(
        &b.run,
        b.arm_context(),
        "The Series",
        &CallerStop::default(),
    );
    let Found::Model {
        stored,
        closing: Some(Verdict::Current),
        coming_back: false,
        short: None,
    } = found
    else {
        panic!("{found:?}")
    };
    let v = b.until("finished");
    assert_eq!(v["model"]["content_hash"], stored.content_hash.as_str());
}

#[test]
fn a_step_that_comes_to_a_hold_is_ended_there() {
    let louder = |_: &Seen, x: &mut [f32]| x.iter_mut().for_each(|v| *v *= 60.0);
    let b = Bench::new("caller-hold", configuration(), once_climbed(1, louder));
    let found = find_model(
        &b.run,
        b.arm_context(),
        "The Series",
        &CallerStop::default(),
    );
    let Found::Held {
        what: "far_over",
        why,
        stored: Some(_),
    } = found
    else {
        panic!("{found:?}")
    };
    assert!(!why.is_empty());
    assert_eq!(b.until("finished")["end"]["by"], "The Series");
}

/// The structure of [`plant`] with its first mode falling by up to `fraction` as it
/// responds, and coming back over some seconds. Half of it is there at `reference_rms`.
fn softening(fraction: f64, reference_rms: f64) -> Value {
    let mut p = plant();
    p["softening"] = json!({"modes": [0], "reference_rms": [reference_rms], "fraction": fraction});
    p
}

/// A mode that falls by 5 percent read "drifted" and by 10 percent "changed" right after the
/// top level, although every step was as predicted: the article needs some seconds.
#[test]
fn a_structure_that_softens_and_comes_back_is_not_called_changed() {
    for (fraction, again) in [(0.0, false), (0.05, true), (0.1, true)] {
        let b = Bench::new(&format!("softens-{fraction}"), configuration(), |_| {
            Box::new(|_, _| {})
        });
        // It comes back over more seconds than the entry levels of the closing survey take.
        let mut slow = softening(fraction, 1e-6);
        slow["softening"]["smoothing"] = json!(0.08);
        let ctx = b.arm_context_on(&slow);
        let found = find_model(&b.run, ctx, "Test", &CallerStop::default());
        assert!(
            matches!(
                found,
                Found::Model {
                    closing: Some(Verdict::Current),
                    ..
                }
            ),
            "{found:?}"
        );
        let v = b.until("finished");
        for burst in v["bursts"].as_array().unwrap() {
            assert_eq!(burst["verdict"]["what"], "as_predicted", "{burst}");
        }
        let closing = &v["closing"];
        assert_eq!(closing["verdict"], "current", "{fraction}: {closing}");
        assert_eq!(closing["surveys"].as_u64().unwrap() > 1, again, "{closing}");
    }
}

/// Half softened at a tenth of that amplitude, the structure reads 0.9 of its first
/// closing survey at the second, and the survey itself keeps it a little soft.
#[test]
fn a_structure_that_softens_early_is_waited_for_and_not_called_changed() {
    let mut most_left: f64 = 0.0;
    let mut one = 0.0;
    for fraction in [0.04, 0.05, 0.06, 0.08, 0.1] {
        let b = Bench::new(&format!("early-{fraction}"), configuration(), |_| {
            Box::new(|_, _| {})
        });
        b.run
            .arm(b.arm_context_on(&softening(fraction, 1e-7)))
            .unwrap();
        b.run.start("Test".into()).unwrap();
        let end = Instant::now() + Duration::from_secs(120);
        loop {
            assert!(Instant::now() < end);
            let v = b.run.view();
            if v.state == "finished" {
                break;
            }
            if v.json["part"] == "closing_survey" {
                most_left = most_left.max(v.json["clock"]["left_s"].as_f64().unwrap());
            }
            if v.state == "held" {
                drop(v);
                // It may have been released between the two looks.
                let _ = b
                    .run
                    .release(Release::Continue, "Go on".into(), person("A"));
            }
            std::thread::sleep(Duration::from_millis(5));
        }
        let v = b.until("finished");
        let closing = &v["closing"];
        let back = closing["verdict"] == "current";
        assert!(
            back || closing["verdict"] == "coming_back",
            "{fraction}: {closing}"
        );
        assert!(back || fraction > 0.06, "{fraction}: {closing}");
        assert!(closing["surveys"].as_u64().unwrap() > 2, "{closing}");
        let waited = closing["after_s"].as_f64().unwrap();
        assert!(waited < 300.0, "{closing}");
        let plan = &v["plan"];
        let last = plan["rows"].as_array().unwrap().last().unwrap();
        one = last["time_s"].as_f64().unwrap();
        let more = plan["longest_s"].as_f64().unwrap() - plan["time_s"].as_f64().unwrap();
        assert!(more > waited && more + one <= 300.0, "{more} {one}");
    }
    assert!(
        most_left > 10.0 * one,
        "the wait is on the clock: {most_left}"
    );
}

/// Gauge 2 reads what it should and a half more, in the parts of a run named in `parts`.
fn other_in(run: &Arc<FinderRun>, parts: &'static [&'static str]) -> Act {
    let run = Arc::downgrade(run);
    Box::new(move |_, x| {
        let Some(run) = run.upgrade() else { return };
        if part(&run).is_some_and(|p| parts.contains(&p.as_str())) {
            x.iter_mut().skip(1).step_by(2).for_each(|v| *v *= 1.5);
        }
    })
}

/// A run whose limit gauge reads another response in its closing surveys, over.
fn different_at_the_end(name: &str) -> (Bench, Value) {
    let b = Bench::started(name, configuration(), |run| {
        other_in(run, &["closing_survey"])
    });
    let v = b.until("finished");
    (b, v)
}

/// The simulator as the next survey opens it, wrapped to do `act`.
fn put_around(b: &Bench, act: Act) {
    let seen = b.seen.clone();
    *b.run.around.lock().unwrap() = Some(Box::new(move |inner| {
        Box::new(Watched {
            inner,
            seen,
            channels: 2,
            act,
        })
    }));
}

/// A person at the seat "Bench".
fn person(name: &str) -> Signed {
    Signed::now(name, "Bench".into())
}

fn survey_again(b: &Bench) -> Result<(), crate::protocol::MethodError> {
    b.run.mark_again();
    b.run.survey_again(b.arm_context(), person("Test"))
}

fn log_lines(v: &Value) -> Vec<Value> {
    let folder = Path::new(v["record"]["folder"].as_str().unwrap());
    let text = std::fs::read_to_string(folder.join("log.jsonl")).unwrap();
    text.lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect()
}

#[test]
fn a_survey_taken_again_is_added_to_the_record_and_moves_the_reading_when_it_matches() {
    let (b, v) = different_at_the_end("again");
    let was = v["closing"].clone();
    assert_eq!(was["verdict"], "different", "{was}");
    assert_eq!(was["may_survey_again"], true, "{was}");
    let model = Path::new(v["model"]["folder"].as_str().unwrap()).join("model.json");
    let stored = std::fs::read(&model).unwrap();
    assert!(String::from_utf8_lossy(&stored).contains("\"different\""));
    let entries = log_lines(&v).len();

    // Still as it was at the end.
    put_around(&b, other_in(&b.run, &["survey_again"]));
    survey_again(&b).unwrap();
    let v1 = b.until("finished");
    let c = &v1["closing"];
    let first = &c["again"][0];
    assert_eq!(first["verdict"], "different", "{first}");
    assert_eq!(first["by"], "Test");
    for k in ["verdict", "label", "message", "reading"] {
        assert_eq!(c[k], was[k], "{k}");
    }
    assert_eq!(c["may_survey_again"], true);

    // As it was at the start.
    survey_again(&b).unwrap();
    let v2 = b.until("finished");
    let c = &v2["closing"];
    assert_eq!(c["verdict"], "came_back", "{c}");
    assert_eq!(c["label"], "Came Back After 1 min");
    assert_eq!(c["original"]["verdict"], "different");
    assert_eq!(c["original"]["message"], was["message"]);
    assert_eq!(c["may_survey_again"], false);
    let again = c["again"].as_array().unwrap();
    assert_eq!(again.len(), 2);

    // What each of them drove is in the exposure, and nothing else of the run moved.
    let of = |v: &Value, k: &str| v["exposure"][k].as_f64().unwrap();
    for k in ["driven_s", "ceiling_s"] {
        let short = if k == "driven_s" { "time_s" } else { k };
        let added: f64 = again.iter().map(|a| a[short].as_f64().unwrap()).sum();
        assert!(added > 0.0);
        let total = of(&v, k) + added;
        assert!((of(&v2, k) - total).abs() < 1e-3 * total, "{k}");
    }
    for k in ["end", "model", "bursts", "record"] {
        assert_eq!(v2[k], v[k], "{k}");
    }
    assert_eq!(std::fs::read(&model).unwrap(), stored);
    let lines = log_lines(&v2);
    assert_eq!(lines.len(), entries + 2);
    for (line, said) in lines[entries..].iter().zip(again) {
        assert_eq!(line["kind"], "survey_again");
        // Read back from text both, since a file keeps a number to its last digit but one.
        let said: Value = serde_json::from_str(&said.to_string()).unwrap();
        assert_eq!(line["data"], said);
        assert!(line["data"]["since_run_s"].as_f64().unwrap() >= 0.0);
    }
    assert_eq!(lines.last().unwrap()["seq"], lines.len() - 1);
}

#[test]
fn a_survey_taken_again_can_be_stopped_and_aborted_and_is_counted() {
    let (b, v) = different_at_the_end("again-ended");
    for (n, outcome) in [OPERATOR_STOP, "aborted"].into_iter().enumerate() {
        let run = Arc::downgrade(&b.run);
        let mut read = 0;
        put_around(
            &b,
            Box::new(move |seen, x| {
                let Some(run) = run.upgrade() else { return };
                read += x.len() / 2;
                if read > 5 * N_PTS + 300 && seen.marked.lock().unwrap().is_none() {
                    *seen.marked.lock().unwrap() = Some((0, 0, 0.0));
                    run.end(outcome, "A");
                }
            }),
        );
        *b.seen.marked.lock().unwrap() = None;
        b.seen.after.lock().unwrap().clear();
        survey_again(&b).unwrap();
        let v1 = b.until("finished");
        let again = v1["closing"]["again"].as_array().unwrap();
        assert_eq!(again.len(), n + 1);
        let last = &again[n];
        assert_eq!(last["verdict"], "not_measured", "{last}");
        let words = if n == 0 {
            "stopped by A"
        } else {
            "aborted by A"
        };
        assert!(last["message"].as_str().unwrap().contains(words), "{last}");
        assert!(last["time_s"].as_f64().unwrap() > 0.0);
        assert_eq!(v1["closing"]["verdict"], "different");
        assert_eq!(v1["closing"]["may_survey_again"], true);
        assert_eq!(v1["end"], v["end"]);
        let (samples, written, _) = b.seen.marked.lock().unwrap().unwrap();
        if outcome == "aborted" {
            assert!(samples <= BLOCK, "{samples} read after the abort");
            assert_eq!(written, 0, "driven after the abort");
        } else {
            let before = *b.seen.before.lock().unwrap();
            let after = b.seen.after.lock().unwrap();
            assert!(
                after.last().unwrap() < &(0.05 * before),
                "{before} {after:?}"
            );
        }
    }
    // Neither kept it from being taken to its end.
    survey_again(&b).unwrap();
    assert_eq!(b.until("finished")["closing"]["verdict"], "came_back");
}

#[test]
fn a_survey_that_can_not_begin_leaves_the_run_finished_as_it_was() {
    let (b, v) = different_at_the_end("again-refused");
    b.run.mark_again();
    let mut ctx = b.arm_context();
    ctx.table.channels.truncate(1);
    let e = b.run.survey_again(ctx, person("Test")).unwrap_err();
    assert!(!e.message.is_empty());
    let now = b.run.view().json.clone();
    assert_eq!(now, v);
    assert!(b.run.may_survey_again());
    survey_again(&b).unwrap();
    assert_eq!(b.until("finished")["closing"]["verdict"], "came_back");
}

/// The state of a run over, however its record was left.
fn ended(run: &FinderRun) -> Value {
    let end = Instant::now() + Duration::from_secs(60);
    while run.view().state != "finished" {
        assert!(Instant::now() < end, "{:#}", run.view().json);
        std::thread::sleep(Duration::from_millis(5));
    }
    run.view().json.clone()
}

/// A station whose stop breaks down kept the record open and the run running for good.
#[test]
fn a_station_whose_stop_breaks_down_still_closes_the_record() {
    let b = Bench::started("broken-stop", configuration(), |_| {
        Box::new(|seen, _| {
            if seen.read.load(Ordering::SeqCst) > 40 * N_PTS {
                seen.broken.store(true, Ordering::SeqCst);
                panic!("a fault of the test's own");
            }
        })
    });
    let s = ended(&b.run);
    closed(&s);
    assert_eq!(s["end"]["outcome"], "failed", "{s:#}");
    let said = s["end"]["message"].as_str().unwrap();
    for words in ["a fault of the test's own", "the station's stop broke down"] {
        assert!(said.contains(words), "{said}");
    }
    assert!(
        s["exposure"]["driven_s"].as_f64().unwrap() > 0.0,
        "{:#}",
        s["exposure"]
    );
}

/// A run whose ending breaks down was left as running for good: no other run could be
/// armed until the service was restarted.
#[test]
fn a_run_whose_ending_breaks_down_still_ends() {
    let b = Bench::new("broken-end", configuration(), |_| Box::new(|_, _| {}));
    *b.run.ending.lock().unwrap() = Some(|| panic!("a fault of the test's own"));
    b.run.arm(b.arm_context()).unwrap();
    b.run.start("Test".into()).unwrap();
    let s = ended(&b.run);
    assert_eq!(s["end"]["outcome"], "failed", "{s:#}");
    let said = s["end"]["message"].as_str().unwrap();
    assert!(said.contains("its record is not complete"), "{said}");
    assert!(s["model"].is_null() && s["model_problem"].is_string());
    assert!(b.run.over().is_some());
}

/// One reading that is not a number made the run's exposure not a number for good: it
/// was not shown, the budget held nothing back and no model could be stored.
#[test]
fn a_reading_that_is_not_a_number_is_held_and_its_exposure_is_counted() {
    for (name, value) in [("nan", f32::NAN), ("inf", f32::INFINITY)] {
        let mut left = 1;
        let bad = move |_: &Seen, x: &mut [f32]| {
            if left > 0 {
                x[0] = value;
                left -= 1;
            }
        };
        let b = Bench::started(name, configuration(), once_climbed(1, bad));
        let held = b.until("held");
        assert_eq!(held["hold"]["what"], "overloaded", "{}", held["hold"]);
        let before = held["exposure"]["ceiling_s"].as_f64();
        assert!(before.is_some_and(|s| s > 0.0), "{}", held["exposure"]);
        b.run
            .release(
                Release::Continue,
                "The cable is back".into(),
                person("Test"),
            )
            .unwrap();
        let v = b.until("finished");
        assert_eq!(v["end"]["outcome"], "completed", "{}", v["end"]);
        assert!(v["exposure"]["ceiling_s"].as_f64() > before);
        assert!(v["model"].is_object(), "{}", v["model_problem"]);
    }
}

#[test]
fn a_gauge_that_gives_no_number_in_the_noise_is_named_for_it() {
    let b = Bench::started("noise-nan", configuration(), |_| {
        Box::new(|_, x| x[1] = f32::NAN)
    });
    let v = b.until("finished");
    let said = v["end"]["message"].as_str().unwrap();
    assert!(
        said.contains("Gauge 2 gives readings that are not numbers"),
        "{said}"
    );
}

/// The limit gauge times `by`.
fn limit_gauge(by: f32) -> impl Fn(&Seen, &mut [f32]) + Send + 'static {
    move |_, x| x.chunks_mut(2).for_each(|c| c[1] *= by)
}

/// A limit on a dead gauge never cuts a burst, so there is no climb on one.
#[test]
fn a_limit_gauge_dead_in_either_opening_survey_refuses_the_climb() {
    for at in ["opening_survey_1", "opening_survey_2"] {
        let b = Bench::started(&format!("dead-{at}"), configuration(), |run| {
            let run = Arc::downgrade(run);
            Box::new(move |seen, x| {
                let Some(run) = run.upgrade() else { return };
                if part(&run).as_deref() == Some(at) {
                    limit_gauge(0.0)(seen, x);
                }
            })
        });
        let v = b.until("finished");
        assert_eq!(v["end"]["outcome"], "failed", "{}", v["end"]);
        assert_eq!(v["end"]["reason"], "limit_gauge", "{}", v["end"]);
        let said = v["end"]["message"].as_str().unwrap();
        assert!(
            said.contains("Limit gauge 2 reads only its noise"),
            "{said}"
        );
        assert_eq!(v["bursts"], json!([]));
        assert!(v["exposure"]["driven_s"].as_f64().unwrap() > 0.0);
    }
}

#[test]
fn a_limit_gauge_that_dies_or_falls_during_the_climb_ends_it_at_the_level_reached() {
    // Dead, and 20 dB down; either way for the person to go on.
    for (by, release) in [(0.0, Release::Continue), (0.1, Release::EndClimb)] {
        let b = Bench::started(
            &format!("fell-{by}"),
            configuration(),
            once_climbed(1, limit_gauge(by)),
        );
        let held = b.until("held");
        assert_eq!(held["hold"]["what"], "limit_gauge", "{}", held["hold"]);
        let said = held["hold"]["reasons"][0].as_str().unwrap();
        assert!(said.starts_with("Limit gauge 2 read "), "{said}");
        assert_eq!(said.contains("noise floor"), by == 0.0, "{said}");
        assert_eq!(held["bursts"].as_array().unwrap().len(), 2);
        b.run
            .release(release, "The gauge came off".into(), person("A"))
            .unwrap();
        // The closing surveys are not what is looked at here.
        let end = Instant::now() + Duration::from_secs(60);
        while part(&b.run).as_deref() != Some("closing_survey") {
            assert!(Instant::now() < end && b.run.view().state != "held");
            std::thread::sleep(Duration::from_millis(1));
        }
        let v = b.until("finished");
        assert_eq!(
            v["bursts"].as_array().unwrap().len(),
            2,
            "no level after it"
        );
        assert_eq!(v["end"]["outcome"], "climb_ended", "{}", v["end"]);
        assert_eq!(v["end"]["reason"], "limit_gauge");
        assert_eq!(v["end"]["by"], "A");
        assert!(b.record(&v).contains("\"limit_gauge_drop_db\":10"));
    }
}

/// A gauge 6 dB down is inside the margin, unless the margin is set under that.
#[test]
fn the_margin_a_limit_gauge_may_fall_by_is_the_one_set() {
    for (margin, holds) in [(10.0, false), (4.0, true)] {
        let mut c = configuration();
        c["levels"]["limit_gauge_drop_db"] = json!(margin);
        let b = Bench::started(
            &format!("margin-{margin}"),
            c,
            once_climbed(1, limit_gauge(0.5)),
        );
        let v = b.until(if holds { "held" } else { "finished" });
        assert_eq!(v["hold"]["what"] == "limit_gauge", holds, "{}", v["hold"]);
        if holds {
            b.run.end("aborted", "Test");
            ended(&b.run);
        }
    }
}

#[test]
fn a_ceiling_under_the_noise_is_named_for_it() {
    let mut low = configuration();
    low["levels"]["ceiling_percent"] = json!(0.05);
    let b = Bench::started("low-ceiling", low, |_| Box::new(|_, _| {}));
    let v = b.until("finished");
    let said = v["end"]["message"].as_str().unwrap();
    assert!(said.contains("reads only its noise floor"), "{said}");
    assert!(!said.contains("a rise of -"), "{said}");
}

#[test]
fn a_station_fault_is_said_without_the_engines_own_diagnosis() {
    let fail = |seen: &Seen, _: &mut [f32]| seen.fault.store(true, Ordering::SeqCst);
    let b = Bench::started("station-fault", configuration(), once_climbed(1, fail));
    let v = b.until("finished");
    assert_eq!(v["end"]["outcome"], "tripped", "{}", v["end"]);
    assert_eq!(
        v["end"]["message"],
        "The station stopped the run: backend not connected."
    );
    assert!(b.log().contains("[boundary:"), "{}", b.log());
}

/// The record is closed after the state is finished: a failure there was in the log only.
#[test]
fn a_record_that_cannot_be_closed_is_said_in_the_state() {
    let b = Bench::started("unclosed", configuration(), |run| {
        let run = Arc::downgrade(run);
        Box::new(move |_, _| {
            let Some(run) = run.upgrade() else { return };
            let v = run.view();
            if let Some(folder) = v.json["record"]["folder"].as_str() {
                // A folder where the file goes: it cannot be written over.
                std::fs::create_dir_all(Path::new(folder).join("end.json/x")).unwrap();
            }
        })
    });
    // `until` waits for a record that closes, and this one does not.
    let until = Instant::now() + Duration::from_secs(30);
    loop {
        let v = b.run.view();
        if let Some(why) = v.json["record"]["problem"].as_str() {
            assert!(why.contains("end.json"), "{why}");
            assert_eq!(v.state, "finished");
            assert_eq!(v.json["end"]["outcome"], "completed");
            return;
        }
        assert!(Instant::now() < until, "{}", v.json["record"]);
        std::thread::sleep(Duration::from_millis(10));
    }
}

/// `change` from the end of `bursts` bursts to the end of the run, closing surveys too.
fn once_climbed_and_after(
    bursts: usize,
    mut change: impl FnMut(&mut [f32]) + Send + 'static,
) -> impl FnOnce(&Arc<FinderRun>) -> Act {
    move |run| {
        let run = Arc::downgrade(run);
        Box::new(move |_, x| {
            let Some(run) = run.upgrade() else { return };
            let v = run.view();
            if v.json["bursts"].as_array().map_or(0, Vec::len) >= bursts {
                change(x);
            }
        })
    }
}

/// A limit gauge 20 dB down, and one that is dead, from the second burst on: one closing
/// survey, and a finding on the gauge.
#[test]
fn closing_surveys_set_aside_a_gauge_that_fell_out() {
    for by in [0.1, 0.0] {
        let b = Bench::started(
            &format!("aside-{by}"),
            configuration(),
            once_climbed_and_after(1, move |x| x.chunks_mut(2).for_each(|c| c[1] *= by)),
        );
        b.until("held");
        b.run
            .release(Release::Continue, "The gauge came off".into(), person("A"))
            .unwrap();
        let v = b.until("finished");
        let c = &v["closing"];
        assert_eq!(c["surveys"], 1, "{c}");
        assert_eq!(c["verdict"], "not_judged_setup", "{c}");
        assert_eq!(c["set_aside"][0]["channel"], 2, "{c}");
        assert_eq!(c["set_aside"][0]["silent"], by == 0.0, "{c}");
        assert!(!c["message"].as_str().unwrap().contains("article"), "{c}");
        let model = Path::new(v["model"]["folder"].as_str().unwrap()).join("model.json");
        let stored: Value = serde_json::from_slice(&std::fs::read(model).unwrap()).unwrap();
        assert_eq!(stored["climb"]["closing_state"], "not_judged");
        let reading = &stored["surveys"]["closing_reading"];
        assert_eq!(reading["gauges_not_judged"], json!([2]), "{reading}");
    }
}

/// The other gauges are still judged, and are not said to match when they do not.
#[test]
fn a_gauge_set_aside_does_not_hide_a_change_at_the_others() {
    // The control's readings with an echo, and times a gain.
    for (echo, gain, verdict) in [(0.6, 1.0, "different"), (0.0, 1.5, "not_judged_setup")] {
        let b = Bench::started(&format!("aside-other-{echo}"), configuration(), |run| {
            let run = Arc::downgrade(run);
            let mut last = std::collections::VecDeque::from([0.0; 20]);
            Box::new(move |_, x| {
                let Some(run) = run.upgrade() else { return };
                if part(&run).as_deref() == Some("closing_survey") {
                    for c in x.chunks_mut(2) {
                        let now = c[0];
                        last.push_back(now);
                        c[0] = gain * now + echo * last.pop_front().unwrap();
                        c[1] *= 0.1;
                    }
                }
            })
        });
        let v = b.until("finished");
        let c = &v["closing"];
        assert_eq!(c["verdict"], verdict, "{c}");
        assert_eq!(c["set_aside"][0]["channel"], 2, "{c}");
        assert_eq!(c["set_aside"].as_array().unwrap().len(), 1, "{c}");
        let said = c["message"].as_str().unwrap();
        assert!(!said.contains("matches the opening one"), "{said}");
    }
}

/// A structure that falls far in one step: the run holds, and who let it go on, the level
/// it was at and the resonances that were not found are all in what it leaves.
#[test]
fn an_abrupt_step_that_was_released_stays_with_the_run_and_its_model() {
    let mut steep = configuration();
    steep["levels"]["ladder_db"] = json!([-18.0, -6.0, 0.0]);
    let b = Bench::new("abrupt", steep, |_| Box::new(|_, _| {}));
    b.run.arm(b.arm_context_on(&softening(0.45, 1e-7))).unwrap();
    b.run.start("Test".into()).unwrap();
    let mut held = 0;
    let end = Instant::now() + Duration::from_secs(60);
    while b.run.view().state != "finished" {
        assert!(Instant::now() < end);
        if b.run.view().state == "held"
            && b.run
                .release(Release::Continue, "It was looked at.".into(), person("A"))
                .is_ok()
        {
            held += 1;
        }
        std::thread::sleep(Duration::from_millis(5));
    }
    let v = b.until("finished");
    let released = v["released"].as_array().unwrap();
    assert!(held > 0 && released.len() == held, "{released:?}");
    // Such an article differs between the two opening surveys too, at no level.
    assert_eq!(released[0]["hold"], "not_repeatable", "{released:?}");
    assert_eq!(released[0]["asked_db"], Value::Null);
    let first = &released[1];
    assert_eq!(first["hold"], "abrupt", "{first}");
    let abrupt = v["bursts"].as_array().unwrap().iter();
    let mut abrupt = abrupt.filter(|b| b["verdict"]["what"] == "abrupt");
    assert_eq!(first["asked_db"], abrupt.next().unwrap()["asked_db"]);
    assert_eq!(
        (&first["by"], &first["action"]),
        (&json!("A"), &json!("continue"))
    );

    let model = &v["model"];
    let dir = PathBuf::from(model["folder"].as_str().unwrap());
    let text = std::fs::read_to_string(dir.join("model.json")).unwrap();
    let header: Value = serde_json::from_str(&text).unwrap();
    let notes = header["climb"]["notes"].to_string();
    assert!(
        notes.contains("It was looked at (by A at Bench)"),
        "{notes}"
    );
    // The asked level is not taken for the one reached.
    assert_eq!(
        model["reached_db"],
        header["validity"]["highest"]["overall_db"]
    );
    let (asked, reached) = (&model["highest_db"], &model["reached_db"]);
    assert!(
        asked.as_f64().unwrap() > reached.as_f64().unwrap() + 0.5,
        "{model}"
    );

    let levels = header["levels"].as_array().unwrap();
    let modes = |l: &Value| l["resonances"].as_array().unwrap().len();
    assert!(
        levels.iter().any(|l| modes(l) < modes(&levels[0])),
        "{levels:?}"
    );
    let band: Vec<f64> = serde_json::from_value(model["band_hz"].clone()).unwrap();
    for (n, level) in levels.iter().enumerate() {
        for r in level["resonances"].as_array().unwrap() {
            let hz = r["f_hz"].as_f64().unwrap();
            assert!(band[0] <= hz && hz <= band[1], "level {n}: {r}");
            // Two levels never read the same figure to the last digit.
            let before = levels[..n]
                .iter()
                .flat_map(|l| l["resonances"].as_array().unwrap());
            assert!(
                before.into_iter().all(|x| x["f_hz"] != r["f_hz"]),
                "level {n}: {r}"
            );
        }
    }
    let shown: usize = v["resonances"]
        .as_array()
        .unwrap()
        .iter()
        .map(|r| r["by_level"].as_array().unwrap().len())
        .sum();
    assert_eq!(shown, levels.iter().map(modes).sum::<usize>());
}

// ---- a hold that is decided stays ---------------------------------------------------------

/// The holds that are open on the bench's channels.
fn open_holds(b: &Bench) -> Vec<Held> {
    let channels = b.run.channels(&Selection::Sim, &b.run.table);
    Holds::on(&b.dir.0, channels).met(None).open
}

/// The next run on the same channels waits for a person before it drives.
fn next_run_waits(b: &Bench, name: &str) {
    let next = Bench::new(name, configuration(), |_| Box::new(|_, _| {}));
    let mut ctx = next.arm_context();
    ctx.data_root = b.dir.0.clone();
    next.run.arm(ctx).unwrap();
    next.run.start("Test".into()).unwrap();
    let v = next.until("held");
    assert_eq!(v["hold"]["what"], "earlier_hold", "{}", v["hold"]);
    assert_eq!(v["exposure"]["driven_s"].as_f64().unwrap_or(0.0), 0.0);
    next.run.end("aborted", "Test");
    ended(&next.run);
}

/// Raise the limit gauge once `at` says so, from a sample count into it, and run `then` in
/// a read while the drives come down for it.
fn cut_then(
    at: impl Fn(&Value) -> bool + Send + 'static,
    from: usize,
    then: impl Fn(&FinderRun) + Send + 'static,
) -> impl FnOnce(&Arc<FinderRun>) -> Act {
    move |run| {
        let run = Arc::downgrade(run);
        let (mut since, mut most, mut done) = (0, 0f32, false);
        Box::new(move |seen, x| {
            let Some(run) = run.upgrade() else { return };
            if done || !at(&run.view().json) {
                return;
            }
            let drive = *seen.drive.lock().unwrap();
            most = most.max(drive);
            since += x.len() / 2;
            if since < from {
                return;
            }
            x.chunks_mut(2).for_each(|c| c[1] *= 300.0);
            if most > 0.0 && drive < 0.3 * most {
                done = true;
                then(&run);
            }
        })
    }
}

/// Runs that are cut from each of several places in a frame length, with `then` as the drives
/// come down. Every one leaves its hold, and some of them end before a person was waited for.
fn cut_everywhere(
    name: &str,
    config: impl Fn() -> Value,
    at: impl Fn(&Value) -> bool + Copy + Send + 'static,
    then: impl Fn(&FinderRun) + Copy + Send + 'static,
    look: impl Fn(&Value),
) -> Option<Bench> {
    let mut before_a_person = None;
    for from in 8..14 {
        let name = format!("{name}-{from}");
        let act = cut_then(at, from * N_PTS / 2, then);
        let b = Bench::started(&name, config(), act);
        let due = Instant::now() + Duration::from_secs(60);
        while !matches!(b.run.view().state, "held" | "finished") {
            assert!(Instant::now() < due, "{name}");
            std::thread::sleep(Duration::from_millis(2));
        }
        // The hold came first.
        b.run.end("aborted", "Test");
        let v = ended(&b.run);
        assert_eq!(open_holds(&b).len(), 1, "{name}: {}", v["end"]);
        let said = v["end"]["message"].as_str().unwrap();
        assert!(said.contains("The hold stays open"), "{name}: {said}");
        assert_eq!(v["end"]["hold"]["recorded"], true, "{name}: {}", v["end"]);
        assert!(b.log().contains("\"kind\":\"hold\""), "{name}");
        if b.log().contains("held as the run ended") {
            assert!(said.contains("over its limit"), "{name}: {said}");
            // The end names the hold that its message tells of.
            let told = [
                ("A burst was cut on a response limit", "burst_over_limit"),
                ("A burst read far over a response limit", "far_over"),
                ("A survey ran into a response limit", "survey_over_limit"),
            ];
            let (_, what) = told.iter().find(|(t, _)| said.contains(t)).unwrap();
            assert_eq!(v["end"]["hold"]["what"], *what, "{name}: {}", v["end"]);
            look(&v);
            before_a_person = Some(b);
        }
    }
    before_a_person
}

/// A person who sees an over-test and presses Stop: the drives are down already, and the
/// hold was lost while the article rang down.
#[test]
fn a_stop_while_a_cut_survey_rings_down_leaves_its_hold() {
    let closing = |v: &Value| v["part"] == "closing_survey";
    let stop = |run: &FinderRun| run.end(OPERATOR_STOP, "Test");
    let abort = |run: &FinderRun| run.end("aborted", "Test");
    let of = |how: &'static str| move |v: &Value| assert_eq!(v["end"]["outcome"], how);
    let b = cut_everywhere(
        "ringing-stop",
        configuration,
        closing,
        stop,
        of(OPERATOR_STOP),
    );
    next_run_waits(&b.expect("one ended before its hold"), "ringing-stop-next");
    let b = cut_everywhere(
        "ringing-abort",
        configuration,
        closing,
        abort,
        of("aborted"),
    );
    next_run_waits(&b.expect("one ended before its hold"), "ringing-abort-next");
}

/// The same in a burst.
#[test]
fn a_stop_after_a_cut_burst_leaves_its_hold() {
    let climbing =
        |v: &Value| v["part"] == "climb" && v["bursts"].as_array().is_some_and(|b| b.len() == 1);
    let stop = |run: &FinderRun| run.end(OPERATOR_STOP, "Test");
    let abort = |run: &FinderRun| run.end("aborted", "Test");
    let cut = |v: &Value| {
        let last = &v["bursts"].as_array().unwrap().last().unwrap()["outcome"];
        assert_eq!(last["what"], "cut", "{last}");
    };
    cut_everywhere("cut-burst-stop", configuration, climbing, stop, cut);
    cut_everywhere("cut-burst-abort", configuration, climbing, abort, cut);
}

/// The record's failure ends the run, and it was looked at before the hold was.
#[test]
fn a_record_that_fails_with_the_hold_does_not_lose_it() {
    let climbing =
        |v: &Value| v["part"] == "climb" && v["bursts"].as_array().is_some_and(|b| b.len() == 1);
    let gone = |run: &FinderRun| {
        let folder = run.view().json["record"]["folder"].clone();
        let end = Instant::now() + Duration::from_secs(20);
        // The record's writer may put a file there while the folder is being taken away.
        while std::fs::remove_dir_all(folder.as_str().unwrap()).is_err() {
            assert!(Instant::now() < end, "the folder would not go");
        }
        // The step goes on once the run can know.
        while run.view().json["record"]["problem"].is_null() && Instant::now() < end {
            std::thread::sleep(Duration::from_millis(2));
        }
    };
    let b = cut_everywhere("lost-with-hold", configuration, climbing, gone, |v| {
        assert_eq!(v["end"]["outcome"], "failed", "{}", v["end"]);
        assert_eq!(v["end"]["reason"], "record_incomplete", "{}", v["end"]);
    });
    next_run_waits(
        &b.expect("one ended before its hold"),
        "lost-with-hold-next",
    );
}

/// A register that takes nothing: the run says so, and no run is armed until it can and a
/// person has answered.
#[test]
fn a_hold_the_register_can_not_take_refuses_every_run() {
    let closing = |v: &Value| v["part"] == "closing_survey";
    let of = format!("sds-finder-{}-no-register", std::process::id());
    let folder = std::env::temp_dir().join(of).join("model_holds");
    // It breaks while the run drives.
    let broken = folder.clone();
    let stop = move |run: &FinderRun| {
        let _ = std::fs::remove_dir_all(&broken);
        std::fs::write(&broken, "not a folder").unwrap();
        run.end(OPERATOR_STOP, "Test");
    };
    let act = cut_then(closing, 8 * N_PTS, stop);
    let b = Bench::started("no-register", configuration(), act);
    assert_eq!(b.dir.0.join("model_holds"), folder);
    let v = b.until("finished");
    let said = v["end"]["message"].as_str().unwrap();
    assert!(said.contains("could not be written"), "{said}");
    assert_eq!(v["end"]["hold"]["recorded"], false, "{}", v["end"]);
    let next = Bench::new("no-register-next", configuration(), |_| Box::new(|_, _| {}));
    let mut ctx = next.arm_context();
    ctx.data_root = b.dir.0.clone();
    let refused = next.run.arm(ctx).unwrap_err();
    assert_eq!(refused.reason, Some("model_hold_not_recorded"));
    std::fs::remove_file(&folder).unwrap();
    next_run_waits(&b, "no-register-after");
}

/// A survey taken again could raise a hold, so it needs the register as an arm does.
#[test]
fn a_survey_again_is_refused_while_the_register_can_not_be_written() {
    let (b, _) = different_at_the_end("again-no-register");
    let folder = b.dir.0.join("model_holds");
    let _ = std::fs::remove_dir_all(&folder);
    std::fs::write(&folder, "not a folder").unwrap();
    let refused = survey_again(&b).unwrap_err();
    assert_eq!(refused.reason, Some("model_hold_not_recorded"));
    assert_eq!(b.run.view().state, "finished");
    std::fs::remove_file(&folder).unwrap();
    survey_again(&b).unwrap();
    b.until("finished");
}

/// The register's files under the bench's data root.
fn registers(b: &Bench) -> usize {
    let files = std::fs::read_dir(b.dir.0.join("model_holds"));
    files.map_or(0, |all| {
        let names = all.map(|f| f.unwrap().file_name().to_string_lossy().into_owned());
        names.filter(|n| n.ends_with(".json")).count()
    })
}

/// A run whose hold the register could not take, a file being where its folder was.
fn not_kept(name: &str) -> (Bench, PathBuf) {
    let folder = std::env::temp_dir()
        .join(format!("sds-finder-{}-{name}", std::process::id()))
        .join("model_holds");
    let broken = folder.clone();
    let stop = move |run: &FinderRun| {
        let _ = std::fs::remove_dir_all(&broken);
        std::fs::write(&broken, "not a folder").unwrap();
        run.end(OPERATOR_STOP, "Test");
    };
    let act = cut_then(|v| v["part"] == "closing_survey", 8 * N_PTS, stop);
    let b = Bench::started(name, configuration(), act);
    let v = b.until("finished");
    let said = v["end"]["message"].as_str().unwrap();
    assert!(said.contains("could not be written"), "{said}");
    assert_eq!(open_holds(&b).len(), 1);
    (b, folder)
}

/// Nobody arms anything: the hold is written by itself once it can be.
#[test]
fn a_hold_that_could_not_be_written_is_tried_until_it_is() {
    let (b, folder) = not_kept("tried-again");
    // Through more than one try that fails.
    std::thread::sleep(Duration::from_secs(5));
    std::fs::remove_file(&folder).unwrap();
    let due = Instant::now() + Duration::from_secs(20);
    while registers(&b) == 0 {
        assert!(Instant::now() < due, "it was not tried again");
        std::thread::sleep(Duration::from_millis(20));
    }
    assert_eq!(open_holds(&b).len(), 1);
    next_run_waits(&b, "tried-again-next");
}

/// The end of the service is one more try, and what it could not write is said.
#[test]
fn a_shutdown_writes_a_hold_that_waits_or_says_that_it_is_lost() {
    let (b, folder) = not_kept("shut-down");
    let runtime = tokio::runtime::Runtime::new().unwrap();
    let shut_down = || {
        let service = crate::server::Service::with_options(crate::server::ServiceOptions {
            data_root: b.dir.0.clone(),
            simulate: true,
            ..Default::default()
        });
        runtime.block_on(service.shutdown())
    };
    let said = shut_down().unwrap();
    assert!(said.contains("is lost with the service"), "{said}");
    std::fs::remove_file(&folder).unwrap();
    assert_eq!(shut_down(), None);
    assert_eq!(registers(&b), 1);
}

/// The register is proved again before the first drive, however long ago the run was armed, and
/// before a survey that is taken again.
#[test]
fn nothing_is_driven_while_the_register_can_not_be_written() {
    let b = Bench::new("unproved", configuration(), |_| Box::new(|_, _| {}));
    b.run.arm(b.arm_context()).unwrap();
    let folder = b.dir.0.join("model_holds");
    let break_it = |folder: &Path| {
        let _ = std::fs::remove_dir_all(folder);
        std::fs::write(folder, "not a folder").unwrap();
    };
    break_it(&folder);
    let refused = b.run.start("Test".into()).unwrap_err();
    assert_eq!(refused.reason, Some("model_hold_not_recorded"));
    assert_eq!(b.run.view().state, "armed");
    assert_eq!(*b.seen.drive.lock().unwrap(), 0.0);
    std::fs::remove_file(&folder).unwrap();
    b.run.start("Test".into()).unwrap();
    b.run.end("aborted", "Test");
    ended(&b.run);

    let (b, _) = different_at_the_end("unproved-again");
    let folder = b.dir.0.join("model_holds");
    break_it(&folder);
    let refused = survey_again(&b).unwrap_err();
    assert_eq!(refused.reason, Some("model_hold_not_recorded"));
    std::fs::remove_file(&folder).unwrap();
}

/// A person aborts as a gauge rises far over its limit, a block or two into it, before the
/// drives have come down for it.
#[test]
fn an_abort_as_a_gauge_passes_its_limit_leaves_the_hold() {
    let b = Bench::started("abort-as-it-rises", configuration(), |run| {
        let run = Arc::downgrade(run);
        let mut since = 0;
        Box::new(move |_, x| {
            let Some(run) = run.upgrade() else { return };
            let v = run.view();
            let second = v.json["bursts"].as_array().is_some_and(|b| b.len() == 1);
            if v.json["part"] != "climb" || !second {
                return;
            }
            since += x.len() / 2;
            if since >= 9 * BLOCK {
                x.chunks_mut(2).for_each(|c| c[1] *= 300.0);
            }
            if since == 10 * BLOCK {
                run.end("aborted", "Test");
            }
        })
    });
    let v = b.until("finished");
    assert_eq!(v["end"]["outcome"], "aborted", "{}", v["end"]);
    let said = v["end"]["message"].as_str().unwrap();
    assert!(said.starts_with("Aborted by Test"), "{said}");
    let last = v["bursts"].as_array().unwrap().last().unwrap();
    assert_eq!(last["outcome"]["what"], "cut", "{last}");
    assert_eq!(v["end"]["left_out"]["highest"], last["highest"]);
    assert_eq!(v["end"]["left_out"]["ended_by"], "abort");
    assert!(said.contains("over its limit"), "{said}");
    assert_eq!(open_holds(&b).len(), 1, "{said}");
    assert!(
        last["highest"]["over_db"].as_f64().unwrap() > 10.0,
        "{last}"
    );
    next_run_waits(&b, "abort-as-it-rises-next");
}

/// A stop in the last frame length of a level or of a survey leaves no level and no closing
/// reading, and the record says what was broken off.
#[test]
fn a_stop_at_the_end_of_a_level_or_a_survey_says_what_was_left_out() {
    // Blocks from the start of the part to the end of a play of it, on a run that goes on.
    let blocks_of = |part: &'static str| {
        let count = Arc::new(AtomicUsize::new(0));
        let counted = count.clone();
        let b = Bench::started(&format!("whole-{part}"), configuration(), |run| {
            let run = Arc::downgrade(run);
            Box::new(move |_, _| {
                let Some(run) = run.upgrade() else { return };
                let v = run.view();
                let burst = v.json["bursts"].as_array().is_some_and(|b| !b.is_empty());
                if v.json["part"] == part && !(part == "climb" && burst) {
                    counted.fetch_add(1, Ordering::SeqCst);
                }
            })
        });
        b.until("finished");
        count.load(Ordering::SeqCst)
    };
    for part in ["climb", "closing_survey"] {
        let whole = blocks_of(part);
        let b = Bench::started(&format!("stopped-{part}"), configuration(), |run| {
            let run = Arc::downgrade(run);
            let mut n = 0;
            Box::new(move |_, _| {
                let Some(run) = run.upgrade() else { return };
                if run.view().json["part"] == part {
                    n += 1;
                    if n == whole - 5 {
                        run.end(OPERATOR_STOP, "Test");
                    }
                }
            })
        });
        let v = b.until("finished");
        assert_eq!(v["end"]["outcome"], OPERATOR_STOP, "{}", v["end"]);
        let said = v["end"]["message"].as_str().unwrap();
        if part == "climb" {
            let last = v["bursts"].as_array().unwrap().last().unwrap();
            assert_eq!(last["outcome"]["what"], "stopped", "{last}");
            let said = last["outcome"]["message"].as_str().unwrap();
            assert!(said.starts_with("It was stopped by Test after"), "{said}");
            assert!(said.contains("not in the model"), "{said}");
            assert_eq!(v["end"]["left_out"]["burst"], last["n"]);
        } else {
            assert!(
                said.contains("The closing survey was not finished"),
                "{said}"
            );
            assert!(v["closing"]["verdict"].is_null(), "{}", v["closing"]);
            assert_eq!(v["end"]["left_out"]["part"], "closing_survey");
        }
        // A reader of the stored model alone is told too.
        let out = &v["end"]["left_out"];
        assert_eq!(
            (&out["ended_by"], &out["by"]),
            (&json!("stop"), &json!("Test"))
        );
        let folder = Path::new(v["model"]["folder"].as_str().unwrap());
        let header = std::fs::read_to_string(folder.join("model.json")).unwrap();
        let header: Value = serde_json::from_str(&header).unwrap();
        let notes = header["climb"]["notes"].as_array().unwrap();
        assert!(notes.contains(&out["message"]), "{notes:?}");
    }
}

/// A run whose ending breaks down has kept its hold before.
#[test]
fn a_hold_is_kept_by_a_run_whose_ending_breaks_down() {
    let closing = |v: &Value| v["part"] == "closing_survey";
    let act = cut_then(closing, 8 * N_PTS, |run| run.end(OPERATOR_STOP, "Test"));
    let b = Bench::new("broken-with-hold", configuration(), act);
    *b.run.ending.lock().unwrap() = Some(|| panic!("a fault of the test's own"));
    b.run.arm(b.arm_context()).unwrap();
    b.run.start("Test".into()).unwrap();
    ended(&b.run);
    assert_eq!(open_holds(&b).len(), 1);
}

/// A survey taken again that is cut holds the next run as any other.
#[test]
fn a_survey_taken_again_that_is_cut_leaves_a_hold() {
    let (b, _) = different_at_the_end("again-cut");
    assert_eq!(open_holds(&b).len(), 0);
    put_around(
        &b,
        Box::new(|_, x| x.chunks_mut(2).for_each(|c| c[1] *= 300.0)),
    );
    survey_again(&b).unwrap();
    let v = b.until("finished");
    assert_eq!(open_holds(&b).len(), 1, "{}", v["closing"]);
    let said = v["closing"]["again"][0]["message"].as_str().unwrap();
    assert!(said.contains("The hold stays open"), "{said}");
}

// ---- a gauge that falls ---------------------------------------------------------------------

/// Gauge `k` times `by` once for each burst that has ended from the second on, or only once.
fn falling(k: usize, by: f32, every: bool) -> impl FnOnce(&Arc<FinderRun>) -> Act {
    move |run| {
        let run = Arc::downgrade(run);
        Box::new(move |_, x| {
            let Some(run) = run.upgrade() else { return };
            let v = run.view();
            let ended = v.json["bursts"].as_array().map_or(0, Vec::len);
            if ended >= 2 {
                let gain = if every { by.powi(ended as i32 - 1) } else { by };
                x.chunks_mut(2).for_each(|c| c[k] *= gain);
            }
        })
    }
}

fn long_climb(limit: bool) -> Value {
    let mut c = configuration();
    c["levels"]["ladder_db"] = json!([-18, -15, -12, -9, -6, -3, 0]);
    if !limit {
        c["channels"]["limits"] = json!([]);
    }
    c
}

/// Seconds at the ceiling the first `n` bursts were counted as.
fn counted(v: &Value, n: usize) -> f64 {
    let all = v["bursts"].as_array().unwrap();
    all[..n]
        .iter()
        .map(|b| b["ceiling_s"].as_f64().unwrap())
        .sum()
}

/// The climb went on with every burst driven harder to make up for the gauge, and counted
/// less exposure for it.
#[test]
fn a_control_gauge_that_falls_holds_before_a_higher_level() {
    let sound = Bench::started("control-sound", long_climb(true), |_| Box::new(|_, _| {}));
    let sound = sound.until("finished");
    assert_eq!(sound["bursts"].as_array().unwrap().len(), 7);
    for (by, every, bursts) in [(0.1, false, 3), (0.0, false, 3), (0.35, true, 4)] {
        for limit in [true, false] {
            let name = format!("control-{by}-{limit}");
            let b = Bench::started(&name, long_climb(limit), falling(0, by, every));
            let v = b.until("held");
            assert_eq!(v["hold"]["what"], "control_gauge", "{name}: {}", v["hold"]);
            let said = v["hold"]["reasons"][0].as_str().unwrap();
            assert!(said.starts_with("Control gauge 1 read "), "{said}");
            assert_eq!(
                said.contains("the opening survey predicts"),
                every,
                "{said}"
            );
            assert_eq!(v["bursts"].as_array().unwrap().len(), bursts, "{name}");
            let (now, was) = (counted(&v, bursts), counted(&sound, bursts));
            assert!(now > 0.9 * was, "{name}: {now} against {was}");
            assert!(v["bursts"][bursts - 1]["level"].is_null(), "{name}");
            b.run
                .release(Release::Continue, "The gauge came off".into(), person("A"))
                .unwrap();
            let v = b.until("finished");
            assert_eq!(v["bursts"].as_array().unwrap().len(), bursts);
            assert_eq!(v["end"]["outcome"], "climb_ended", "{}", v["end"]);
            assert_eq!(v["end"]["reason"], "control_gauge");
            assert!(v["end"]["hold"].is_null(), "{}", v["end"]);
            assert_eq!(
                v["closing"]["set_aside"][0]["channel"], 1,
                "{}",
                v["closing"]
            );
            assert!(b.log().contains("not counted from control gauge 1"));
        }
    }
}

/// Under the margin at every step, and far past it in all.
#[test]
fn a_limit_gauge_that_falls_a_little_at_every_burst_holds() {
    let b = Bench::started("creeping", long_climb(true), falling(1, 0.35, true));
    let v = b.until("held");
    assert_eq!(v["hold"]["what"], "limit_gauge", "{}", v["hold"]);
    assert_eq!(v["bursts"].as_array().unwrap().len(), 4);
    let said = v["hold"]["reasons"][0].as_str().unwrap();
    assert!(said.contains("the opening survey predicts"), "{said}");
    b.run.end("aborted", "Test");
    ended(&b.run);
}

/// When every gauge falls together it is the article, and no gauge is named for it.
#[test]
fn an_article_that_answers_less_is_not_called_a_gauge_fault() {
    let less = |_: &Seen, x: &mut [f32]| x.iter_mut().for_each(|v| *v *= 0.25);
    let b = Bench::started("all-fall", long_climb(false), once_climbed(2, less));
    let end = Instant::now() + Duration::from_secs(120);
    loop {
        let v = b.run.view();
        assert_ne!(
            v.json["hold"]["what"], "control_gauge",
            "{}",
            v.json["hold"]
        );
        match v.state {
            "held" => drop(
                b.run
                    .release(Release::Continue, "Go on".into(), person("A")),
            ),
            "finished" => break,
            _ => {}
        }
        assert!(Instant::now() < end);
        std::thread::sleep(Duration::from_millis(5));
    }
}

/// A burst stopped before its end shows a fallen gauge as well: the next run would take it
/// for sound.
#[test]
fn a_burst_stopped_on_a_fallen_gauge_holds_the_next_run() {
    let b = Bench::started("stopped-fallen", long_climb(true), |run| {
        let run = Arc::downgrade(run);
        let mut heard = 0;
        Box::new(move |_, x| {
            let Some(run) = run.upgrade() else { return };
            let v = run.view();
            if v.json["bursts"].as_array().map_or(0, Vec::len) >= 2 {
                x.chunks_mut(2).for_each(|c| c[0] *= 0.1);
                heard += x.len() / 2;
                if heard > 26 * N_PTS {
                    run.end(OPERATOR_STOP, "Test");
                }
            }
        })
    });
    let v = b.until("finished");
    assert_eq!(v["end"]["outcome"], OPERATOR_STOP, "{}", v["end"]);
    assert_eq!(v["bursts"][2]["outcome"]["what"], "stopped");
    assert_eq!(open_holds(&b).len(), 1, "{}", v["end"]);
}

/// The margin by its older name, and both names at once.
#[test]
fn the_margin_has_an_older_name() {
    let found = |levels: Value| {
        let mut c = configuration();
        for (k, v) in levels.as_object().unwrap() {
            c["levels"][k] = v.clone();
        }
        let (w, r) = config::parse(&c, &table(), "sim", &|_: &str| None).unwrap();
        (w.levels.gauge_drop_db, r.errors.len())
    };
    assert_eq!(found(json!({"limit_gauge_drop_db": 5})), (5.0, 0));
    assert_eq!(found(json!({"gauge_drop_db": 5})), (5.0, 0));
    assert_eq!(
        found(json!({"gauge_drop_db": 5, "limit_gauge_drop_db": 5})).1,
        0
    );
    assert_eq!(
        found(json!({"gauge_drop_db": 5, "limit_gauge_drop_db": 9})).1,
        1
    );
    assert_eq!(found(json!({"gauge_drop_db": 25})).1, 1);
}

/// A hold is on the terminal: numbering the table's rows anew led round it.
#[test]
fn a_hold_is_met_after_the_rows_are_numbered_anew() {
    let named = |table: &ChannelTable, by: u32| {
        let mut c = configuration();
        for list in ["controls", "drives", "limits"] {
            for row in c["channels"][list].as_array_mut().unwrap() {
                row["channel"] = json!(row["channel"].as_u64().unwrap() + u64::from(by));
            }
        }
        let (w, _) = config::parse(&c, table, "sim", &|_: &str| None).unwrap();
        let setup = w.first();
        let used = (setup.controls.iter().map(|c| c.channel))
            .chain(setup.limits.iter().map(|l| l.channel))
            .chain(setup.drives.iter().map(|d| d.channel));
        channels_of("sim", Vec::new(), used, table)
    };
    let was = table();
    let mut now = table();
    now.channels.iter_mut().for_each(|c| c.index += 10);
    let (was, now) = (named(&was, 0), named(&now, 10));
    for of in ["input 0", "input 1", "output 0"] {
        let name = format!("sim  {of}");
        assert!(
            was.contains(&name) && now.contains(&name),
            "{was:?} {now:?}"
        );
    }
}

#[test]
fn a_stop_or_an_abort_does_not_hide_a_trip() {
    // The station fails in the block a stop is asked for in.
    let b = Bench::started("stop-and-fault", configuration(), |run| {
        let run = Arc::downgrade(run);
        let mut asked = false;
        let mut climbing = 0;
        Box::new(move |seen: &Seen, _: &mut [f32]| {
            let Some(run) = run.upgrade() else { return };
            if part(&run).as_deref() == Some("climb") {
                climbing += 1;
            }
            if climbing > 40 && !asked {
                asked = true;
                run.end(OPERATOR_STOP, "Test");
                seen.fault.store(true, Ordering::SeqCst);
            }
        })
    });
    let v = b.until("finished");
    assert_eq!(v["end"]["outcome"], "tripped", "{}", v["end"]);
    // An abort reaches the engine as its station's fault. A protection's own trip is not one.
    let b = Bench::started("abort-and-trip", configuration(), |_| Box::new(|_, _| {}));
    b.run.end("aborted", "Test");
    ended(&b.run);
    let own = Trip::DriveRms {
        channel: 101,
        rms_v: 2.0,
        limit_v: 1.0,
    };
    assert_eq!(b.run.trip_end(&own).outcome, "tripped");
    let station = Trip::Station("emergency stop".into());
    assert_eq!(b.run.trip_end(&station).outcome, "aborted");
}

/// The log names an abort a person asked for as that, and a fault as the station's.
#[test]
fn a_requested_abort_is_not_called_the_stations_fault() {
    let refusal = || {
        Trip::Station(format!(
            "io error: {}",
            hertzforge_hal::RUN_ABORT_SIGNAL_REFUSAL
        ))
    };
    let said = |b: &Bench| {
        let all: Vec<String> = (b.run.shared.log_since(0).0.iter())
            .map(|e| e.to_json().to_string())
            .collect();
        all.join("\n")
    };
    let b = Bench::started("abort-words", configuration(), |_| Box::new(|_, _| {}));
    b.run.end("aborted", "Test");
    ended(&b.run);
    b.run.trip_end(&refusal());
    let log = said(&b);
    assert!(
        log.contains("the station stopped on the abort that Test asked for"),
        "{log}"
    );
    assert!(!log.contains("the station's fault"), "{log}");
    // Another fault is the station's, also when an abort was asked for.
    b.run.trip_end(&Trip::Station("device link lost".into()));
    let log = said(&b);
    assert!(
        log.contains("the station's fault: device link lost"),
        "{log}"
    );
    // The same words with nobody asking are the station's.
    let b = Bench::started("abort-unasked", configuration(), |_| Box::new(|_, _| {}));
    b.run.trip_end(&refusal());
    assert!(said(&b).contains("the station's fault"));
}

/// The run asks for itself, whoever arms it.
#[test]
fn a_run_opens_no_hardware_station_without_a_typed_ceiling() {
    let b = Bench::new("no-ceiling", configuration(), |_| Box::new(|_, _| {}));
    let mut ctx = b.arm_context();
    ctx.class = StationClass::NiReal;
    let e = b.run.arm(ctx).unwrap_err();
    assert_eq!(e.reason, Some("ceiling_not_typed"));
    assert_eq!(b.run.view().state, "configured");
}
