//! The hardware station path, on an emulated station: a module played on this machine over
//! real sockets, opened as every other test opens one. The gate stays closed to it but for
//! [`Service::clear_emulated`], which only this crate's unit tests have. **No module's output
//! has been driven.**

use super::run::Around;
use super::run_tests::closed;
use super::{simulator_only, Cleared};
use crate::protocol::MethodError;
use crate::server::{Conn, Service, ServiceOptions};
use crate::station::NiScanner;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, DiscoveredDevice, HalError,
    InputRead,
};
use hertzforge_module_abi::StationClass;
use hertzforge_station::lanxi_emulator::{Emulator, EmulatorParams, Fault, GeneratorParams};
use hertzforge_station::{lock, LanxiAnswer, StationBuildError};
use serde_json::{json, Value};
use std::collections::VecDeque;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const FS: f64 = 16_384.0;
/// Input samples from the start of the emulated output to the first it plays.
const DELAY: usize = 40;
/// Samples of the end of a ramp that may be too small for the output to show.
const UNSEEN: usize = 64;
/// A tick that is late ends a run on an emulated station as on a real one, so one run at a
/// time, and [`until_on_time`].
static ONE: tokio::sync::Mutex<()> = tokio::sync::Mutex::const_new(());

struct LanxiOnly;

impl NiScanner for LanxiOnly {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        Err(StationBuildError::NiDriverUnavailable("none".into()))
    }
    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        hertzforge_station::scan_lanxi(addresses)
    }
}

/// What a test sees of the station, under everything the service puts around it.
#[derive(Default)]
struct Seen {
    /// One entry for each time the output was started.
    plays: Vec<Play>,
    /// The next read breaks down.
    panic: bool,
    /// Input frames read.
    read: u64,
    /// Frames by which every other start reads its inputs later than the ones between.
    later: usize,
}

#[derive(Default)]
struct Play {
    /// Drive frames the station accepted, and those of its own ramp after them.
    given: u64,
    /// What came out, in volts, up to the last that was not zero and one more.
    volts: Vec<f32>,
}

impl Seen {
    /// The starts that drove anything.
    fn driven(&self) -> Vec<&Play> {
        self.plays.iter().filter(|p| !p.volts.is_empty()).collect()
    }
}

struct Watched {
    inner: Box<dyn Backend>,
    seen: Arc<Mutex<Seen>>,
    module: Arc<Emulator>,
    on: bool,
    /// Drive frames written since it was last on.
    ahead: u64,
    /// Input samples kept back, see [`Seen::later`].
    kept: VecDeque<f32>,
}

impl Watched {
    /// Keep what the output played, now that it is over.
    fn keep(&mut self) {
        if !std::mem::take(&mut self.on) {
            return;
        }
        let out = self.module.output();
        if let Some(last) = out.iter().rposition(|v| *v != 0.0) {
            let volts = out[DELAY..=last + 1].to_vec();
            self.seen.lock().unwrap().plays.last_mut().unwrap().volts = volts;
        }
    }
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
        self.inner.start()?;
        // A segment that goes on from the one before starts nothing.
        if !std::mem::replace(&mut self.on, true) {
            let mut seen = self.seen.lock().unwrap();
            let given = std::mem::take(&mut self.ahead);
            let play = Play {
                given,
                ..Play::default()
            };
            seen.plays.push(play);
            let back = 2 * seen.later * (seen.plays.len() % 2);
            self.kept = std::iter::repeat_n(0.0, back).collect();
        }
        Ok(())
    }
    fn stop(&mut self) -> Result<(), HalError> {
        let done = self.inner.stop();
        self.keep();
        done
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        // The run's own thread is to break down. The one that feeds the output between two
        // segments reads too, and a panic there is a fault of the station.
        let feeds = std::thread::current().name() == Some("hertzforge-gap-feed");
        let broken = !feeds && std::mem::take(&mut self.seen.lock().unwrap().panic);
        assert!(!broken, "the test breaks the run down");
        let read = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = read {
            self.seen.lock().unwrap().read += n as u64;
            self.kept.extend(&out[..2 * n]);
            for (to, from) in out[..2 * n].iter_mut().zip(self.kept.drain(..2 * n)) {
                *to = from;
            }
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n = self.inner.write_drive(drive)?;
        match self.on {
            true => self.seen.lock().unwrap().plays.last_mut().unwrap().given += n as u64,
            // Written before the start.
            false => self.ahead += n as u64,
        }
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn reserve_frames(&self) -> usize {
        self.inner.reserve_frames()
    }
    fn output_step_v(&self) -> Option<f64> {
        self.inner.output_step_v()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.inner.take_warnings()
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.inner.pause()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        let done = self.inner.emergency_stop();
        self.keep();
        done
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        let ramp = self.inner.take_stop_drive();
        if let Some(p) = self.seen.lock().unwrap().plays.last_mut() {
            p.given += ramp.len() as u64;
        }
        ramp
    }
}

struct Desk {
    svc: Arc<Service>,
    person: Conn,
    dir: PathBuf,
    module: Arc<Emulator>,
    seen: Arc<Mutex<Seen>>,
}

impl Drop for Desk {
    fn drop(&mut self) {
        std::fs::remove_dir_all(&self.dir).ok();
    }
}

/// The control's reference, as an overall response in g.
const REFERENCE_G: f64 = 4.472;

fn configuration() -> Value {
    let freqs: Vec<f64> = (6..=30).map(|k| f64::from(k) * 16.0).collect();
    let n = freqs.len();
    json!({
        "title": "Bracket", "operator": "A. Operator", "article": "Bracket",
        "channels": {"controls": [{"channel": 1}],
                     "drives": [{"channel": 3, "ceiling_vrms": 2}],
                     "limits": [{"channel": 2, "ceiling": 5.0}]},
        "estimation": {"fs_hz": FS, "n_pts": 1024},
        "series": [{"name": "Qualification",
                    "reference": {"kind": "inline", "freqs_hz": freqs, "n": 1,
                                  "re": vec![0.05; n], "im": vec![0.0; n]}}],
        "levels": {"ladder_db": [-6, 0]},
        "identity": {"design": {"name": "Bracket", "part_number": "B-1"}},
    })
}

impl Desk {
    /// A person in control of an emulated module whose output 1 is on its inputs 1 and 2,
    /// with the run configured and the ceiling typed.
    async fn new(name: &str) -> Desk {
        let d = Desk::closed(name).await;
        d.svc.clear_emulated().await;
        d.ready().await;
        d
    }

    /// The same behind the gate as it is, with nothing configured.
    async fn closed(name: &str) -> Desk {
        let dir = std::env::temp_dir().join(format!("sds-finder-hw-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let module = Emulator::start(EmulatorParams {
            outputs: 2,
            generator: Some(GeneratorParams {
                resonance: Some((200.0, 0.05)),
                cross: 0.5,
                ..GeneratorParams::default()
            }),
            ..EmulatorParams::default()
        })
        .unwrap();
        let o = ServiceOptions {
            scanner: Arc::new(LanxiOnly),
            data_root: dir.clone(),
            sim_speed: 1.0,
            timeout: Duration::from_secs(600),
            heartbeat: Duration::from_secs(600),
            ..ServiceOptions::default()
        };
        let person = Conn {
            id: 1,
            peer: "test".into(),
            agent: None,
        };
        let d = Desk {
            svc: Service::with_options(o),
            person,
            dir,
            module: Arc::new(module),
            seen: Arc::default(),
        };
        d.ok("session.claim", json!({"name": "Shell"})).await;
        let at = d.module.addr().to_string();
        let to = json!({"kind": "lanxi", "devices": [at]});
        d.ok("station.select", to).await;
        let row = |index: u32, role: &str, node: u32, channel: &str| {
            let drive = role == "drive";
            json!({"index": index, "enabled": true, "description": role, "role": role,
                   "physical": {"device": at, "channel": channel},
                   "interface": "single_ended", "iepe_bias_v": null,
                   "units": if drive { "V" } else { "g" },
                   "channel_type": if drive { "voltage" } else { "acceleration" },
                   "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
                   "range_max": if drive { 4 } else { 100 }, "polarity": "positive",
                   "control_group": null,
                   "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null},
                   "node": node, "direction": if drive { "Z+" } else { "X+" }})
        };
        let rows = [
            row(1, "control", 1, "ai1"),
            row(2, "monitor", 2, "ai2"),
            row(3, "drive", 5, "ao1"),
        ];
        let rev = d.ok("channels.get", json!({})).await["revision"].clone();
        let set = d
            .ok("channels.set", json!({"revision": rev, "channels": rows}))
            .await;
        assert_eq!(set["report"]["errors"], json!([]), "{set}");
        d
    }

    async fn ready(&self) {
        self.configured().await;
        self.type_ceiling(50.0).await;
        self.watched().await;
    }

    async fn type_ceiling(&self, percent: f64) {
        let typed = json!({"ceiling_percent": percent, "operator": "A. Person",
                           "reason": "The ceiling for this article"});
        self.ok("model_finder.set_ceiling", typed).await;
    }

    async fn configured(&self) {
        let config = json!({"config": configuration()});
        self.ok("model_finder.configure", config).await;
    }

    /// See what the run that is configured now does with its station.
    async fn watched(&self) {
        let (seen, module) = (self.seen.clone(), self.module.clone());
        let around: Around = Box::new(move |inner| {
            Box::new(Watched {
                inner,
                seen,
                module,
                on: false,
                ahead: 0,
                kept: VecDeque::new(),
            })
        });
        *self.svc.finder_run().await.around.lock().unwrap() = Some(around);
    }

    async fn call(&self, method: &str, params: Value) -> Result<Value, MethodError> {
        let r = (self.svc)
            .call(&self.person, method, params.as_object().unwrap())
            .await;
        r.map(|(v, _)| v)
    }

    async fn ok(&self, method: &str, params: Value) -> Value {
        let r = self.call(method, params).await;
        r.unwrap_or_else(|e| panic!("{method}: {e:?}"))
    }

    async fn refused(&self, method: &str, params: Value) -> MethodError {
        match self.call(method, params).await {
            Ok(v) => panic!("{method} was not refused: {v}"),
            Err(e) => e,
        }
    }

    /// The outputs of the module were never set up.
    fn untouched(&self) -> bool {
        let said = self.module.commands();
        self.seen.lock().unwrap().plays.is_empty() && !said.iter().any(|c| c.contains("generator"))
    }

    /// The first survey is on, and has been for two seconds.
    async fn surveying(&self) {
        self.until(|v| v["part"] == "opening_survey_1").await;
        let read = || self.seen.lock().unwrap().read;
        let on = read();
        self.until(|_| read() > on + 2 * FS as u64).await;
    }

    async fn go(&self) {
        self.ok("model_finder.arm", json!({})).await;
        self.ok("model_finder.start", json!({})).await;
    }

    async fn status(&self) -> Value {
        self.ok("model_finder.status", json!({})).await
    }

    /// The state once `done` says so, or the run has finished before it did.
    async fn until(&self, done: impl Fn(&Value) -> bool) -> Value {
        let end = Instant::now() + Duration::from_secs(300);
        loop {
            let v = self.status().await;
            if done(&v) || v["state"] == "finished" {
                return v;
            }
            assert!(Instant::now() < end, "{v:#}");
            tokio::time::sleep(Duration::from_millis(5)).await;
        }
    }

    async fn finished(&self) -> Value {
        self.until(|_| false).await
    }

    /// The climb is on, with its drive.
    async fn climbing(&self) -> Value {
        self.until(|v| v["part"] == "climb").await
    }

    fn locked(&self) -> bool {
        lock::read_live(&self.dir).is_some()
    }

    async fn log(&self) -> String {
        let entries = self.svc.finder_run().await.shared.log_since(0).0;
        let all: Vec<String> = entries.iter().map(|e| e.to_json().to_string()).collect();
        all.join("\n")
    }
}

/// Run `once` until the build machine's scheduling did not end it.
async fn until_on_time<F>(name: &str, mut once: impl FnMut(Desk) -> F) -> (Desk, Value)
where
    F: std::future::Future<Output = (Desk, Value)>,
{
    let mut late = Vec::new();
    for k in 0..4 {
        let (d, end) = once(Desk::new(&format!("{name}-{k}")).await).await;
        assert_eq!(end["state"], "finished", "{end:#}");
        let why = end["end"]["message"]
            .as_str()
            .unwrap_or_default()
            .to_string();
        if !why.contains("cheduling fault") && !why.contains("PeriodJitter") {
            return (d, end);
        }
        assert!(!d.locked(), "{why}");
        late.push(why);
    }
    panic!("this machine did not tick the loop in time once in four runs: {late:?}");
}

fn read(path: &Path) -> Value {
    serde_json::from_slice(&std::fs::read(path).unwrap()).unwrap()
}

fn folder(end: &Value) -> PathBuf {
    closed(end);
    PathBuf::from(end["record"]["folder"].as_str().unwrap())
}

/// One stream of a run's folder, `width` samples to a frame.
fn stream(folder: &Path, name: &str) -> Vec<f32> {
    let file = folder.join("streams").join(name).join("telemetry.f32");
    let raw = std::fs::read(file).unwrap();
    let (four, _) = raw.as_chunks::<4>();
    four.iter().map(|b| f32::from_le_bytes(*b)).collect()
}

/// The largest overall response of the control over any second of `inputs`, in g.
fn loudest(inputs: &[f32]) -> f64 {
    let control: Vec<f64> = inputs.iter().step_by(2).map(|v| f64::from(*v)).collect();
    let rms = |x: &[f64]| (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt();
    control.chunks(FS as usize).map(rms).fold(0.0, f64::max)
}

/// The time the run says it drove for is what the station was given and its own ramp, and
/// that is what came out of the module, in each of `told` and in all.
fn told_as_played(d: &Desk, end: &Value, told: &[f64]) {
    let seen = d.seen.lock().unwrap();
    let driven = seen.driven();
    assert_eq!(driven.len(), told.len(), "{end:#}");
    for (play, told_s) in driven.iter().zip(told) {
        let frames = told_s * FS;
        assert!(
            (frames - play.given as f64).abs() < 0.01,
            "{frames} told, {} given",
            play.given
        );
        let unseen = play.given as i64 - play.volts.len() as i64;
        assert!(
            (0..UNSEEN as i64).contains(&unseen),
            "{} given, {} came out",
            play.given,
            play.volts.len()
        );
    }
    let all: u64 = driven.iter().map(|p| p.given).sum();
    let told = end["clock"]["driven_s"].as_f64().unwrap() * FS;
    assert!((told - all as f64).abs() < 0.01, "{told} told of {all}");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_whole_climb_runs_on_the_selected_station_and_never_on_the_simulator() {
    let _one = ONE.lock().await;
    // Of each burst, by its place: the highest response the control was predicted to have from
    // the drive that was then played.
    let ahead = Mutex::new([0.0; 2]);
    let (d, end) = until_on_time("whole", |d| async {
        *ahead.lock().unwrap() = [0.0; 2];
        d.ok("model_finder.arm", json!({})).await;
        assert!(d.locked(), "the lock is taken with the station");
        d.ok("model_finder.start", json!({})).await;
        let on = d.climbing().await;
        assert!(d.locked() || on["state"] == "finished");
        let end = d
            .until(|v| {
                let said = &v["playing"]["predicted"]["gauges"][0]["rms"];
                if let (Some(rms), Some(done)) = (said.as_f64(), v["bursts"].as_array()) {
                    let most = &mut ahead.lock().unwrap()[done.len()];
                    *most = rms.max(*most);
                }
                false
            })
            .await;
        (d, end)
    })
    .await;
    assert_eq!(end["end"]["outcome"], "completed", "{:#}", end["end"]);
    assert_eq!(end["station_class"], "lanxi_emulated");
    assert_eq!(end["closing"]["verdict"], "current", "{:#}", end["closing"]);
    assert!(!d.locked(), "the lock outlived the run");

    let f = folder(&end);
    let run = read(&f.join("run.json"));
    assert_eq!(run["station"]["class"], "lanxi_emulated");
    assert_eq!(run["sim"], Value::Null);
    assert!(run.get("simulated_structure").is_none_or(Value::is_null));

    // What it says it played is what came out, start by start.
    let list = |of: &str| end[of].as_array().unwrap().clone();
    let time = |v: &Value| v["time_s"].as_f64().unwrap();
    let (surveys, bursts) = (list("surveys"), list("bursts"));
    assert_eq!((surveys.len(), bursts.len()), (3, 2));
    let mut told: Vec<f64> = surveys[..2].iter().map(time).collect();
    told.extend(bursts.iter().map(time));
    told.push(time(&surveys[2]));
    told_as_played(&d, &end, &told);

    // The streams are frame for frame, and still are after each stop between two parts.
    let streams = &read(&f.join("end.json"))["streams"];
    let read_in = d.seen.lock().unwrap().read;
    for name in ["inputs", "drives"] {
        assert_eq!(streams[name]["frames"], read_in, "{name}: {streams}");
    }
    let (inputs, drives) = (stream(&f, "inputs"), stream(&f, "drives"));
    assert_eq!(inputs.len(), 2 * drives.len());
    let log = std::fs::read_to_string(f.join("log.jsonl")).unwrap();
    let entries: Vec<Value> = log
        .lines()
        .map(|l| serde_json::from_str(l).unwrap())
        .collect();
    let mut starts: Vec<usize> = entries
        .iter()
        .filter(|e| e["kind"] == "part" || e["kind"] == "burst")
        .filter(|e| e["text"] != "noise floor")
        .map(|e| e["frame"].as_u64().unwrap() as usize)
        .collect();
    starts.dedup();
    assert_eq!(starts.len(), 5, "{log}");
    for from in starts {
        let drive = drives[from..].iter().position(|v| *v != 0.0).unwrap();
        let control = inputs[2 * from..].iter().step_by(2);
        let heard = control.map(|v| v.abs()).position(|v| v > 1e-3).unwrap();
        // The module is a few milliseconds late, by another amount at each start: the time the
        // start command takes to reach it. This is a bound in real time, so the test is one of
        // `scripts/rust_timing_tests.txt`.
        assert!(
            heard > drive && heard - drive < 1000,
            "at {from}: driven from {drive}, heard from {heard}"
        );
    }

    // Nothing is asked for or predicted above the half of the reference that a person typed.
    // A gauge can read over it by what the model in hand is off, and comes nowhere near the
    // next ceiling up.
    // `predicted_rms` of a burst that has ended is of the drive as it was measured, which
    // scatters about the one that was asked for, so the prediction is looked at as the burst
    // plays.
    for (b, predicted) in bursts.iter().zip(*ahead.lock().unwrap()) {
        let asked = b["controls"][0]["asked_rms"].as_f64().unwrap();
        for (of, rms) in [("asked", asked), ("predicted", predicted)] {
            let share = rms / REFERENCE_G;
            assert!(
                share > 0.0 && share < 0.5001,
                "{of}: {share} of the reference"
            );
        }
    }
    let most = loudest(&inputs) / REFERENCE_G;
    assert!((0.4..0.65).contains(&most), "{most} of the reference");
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_lock_is_let_go_of_on_every_way_out() {
    let _one = ONE.lock().await;
    for (way, outcome) in [
        ("stop", "operator_stop"),
        ("abort", "aborted"),
        ("lost", "tripped"),
        ("panic", "failed"),
        ("overload", "operator_stop"),
    ] {
        let (d, end) = until_on_time(way, |d| async {
            d.go().await;
            assert!(d.locked());
            d.surveying().await;
            match way {
                "stop" => drop(d.ok("model_finder.stop", json!({})).await),
                "abort" => drop(d.ok("model_finder.abort", json!({})).await),
                "lost" => d.module.inject(Fault::DropStream(1)),
                "panic" => d.seen.lock().unwrap().panic = true,
                // The module says that input 1 was overloaded.
                _ => d.module.inject(Fault::Quality(1, 8)),
            }
            if way == "overload" {
                let v = d.until(|v| v["state"] == "held").await;
                if v["state"] == "held" {
                    assert!(d.locked(), "a run that is held keeps its station");
                    let why = v["hold"]["reasons"][0].as_str().unwrap();
                    assert!(why.contains("channel 1 overloaded"), "{why}");
                    d.ok("model_finder.stop", json!({})).await;
                }
            }
            let end = d.finished().await;
            (d, end)
        })
        .await;
        assert_eq!(end["end"]["outcome"], outcome, "{way}: {:#}", end["end"]);
        assert!(!d.locked(), "{way}: the lock outlived the run");
        let zero = d.module.output();
        assert_eq!(zero.last(), Some(&0.0), "{way}: the output is on");
        let log = d.log().await;
        let at = d.module.addr().to_string();
        match way {
            "stop" => {
                let left = &end["end"]["left_out"]["time_s"];
                assert_eq!(left, &end["clock"]["driven_s"]);
                let given = d.seen.lock().unwrap().driven()[0].given;
                let told = left.as_f64().unwrap() * FS;
                assert!((told - given as f64).abs() < 0.01, "{told} of {given}");
            }
            "abort" => {
                assert!(!log.contains("the station's fault"), "{log}");
                assert!(log.contains("aborted by Shell"), "{log}");
            }
            // By device and channel, as every other test names it.
            "lost" => {
                assert!(log.contains("the station's fault"), "{log}");
                let why = end["end"]["message"].as_str().unwrap();
                assert!(why.contains(&format!("{at}/ai1")), "{why}");
            }
            "overload" => {
                // The hold that was not released is on this module's channels, by name, and
                // the next run on them waits for a person with nothing driven.
                let register = d.dir.join("model_holds");
                let files = std::fs::read_dir(register).unwrap().flatten();
                let kept: String = files
                    .filter_map(|f| std::fs::read_to_string(f.path()).ok())
                    .collect();
                assert!(kept.contains(&format!("lanxi {at}/ai1")), "{kept}");
                d.ready().await;
                d.go().await;
                let v = d.until(|v| v["state"] == "held").await;
                assert_eq!(v["hold"]["what"], "earlier_hold", "{v:#}");
                assert_eq!(v["clock"]["driven_s"], 0.0);
                assert!(d.locked());
                d.ok("model_finder.stop", json!({})).await;
                d.finished().await;
                assert!(!d.locked(), "the lock outlived the held run");
            }
            _ => {}
        }
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_station_another_program_holds_is_not_opened() {
    let _one = ONE.lock().await;
    let d = Desk::new("busy").await;
    let other = lock::acquire(&d.dir, "127.0.0.1:1", "another test").unwrap();
    let e = d.refused("model_finder.arm", json!({})).await;
    assert_eq!(e.reason, Some("hardware_busy"), "{e:?}");
    assert!(d.untouched());
    assert!(d.locked(), "the other program's lock is its own");
    drop(other);
    assert!(!d.locked());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn behind_the_gate_a_hardware_station_is_neither_opened_nor_locked() {
    let _one = ONE.lock().await;
    // As the service is: nothing has cleared the emulated station.
    let d = Desk::closed("gate").await;
    d.ready().await;
    for (verb, params) in [
        ("model_finder.arm", json!({})),
        ("model_finder.start", json!({})),
        (
            "model_finder.release",
            json!({"action": "continue", "reason": "Go on", "operator": "A. Person"}),
        ),
        (
            "model_finder.survey_again",
            json!({"operator": "A. Person"}),
        ),
    ] {
        let e = d.refused(verb, params).await;
        assert_eq!(e.reason, Some("simulator_only"), "{verb}: {e:?}");
    }
    let dry = json!({"config": configuration(), "dry_run": true});
    let here = d.ok("model_finder.configure", dry).await["check"]["runs_here"].clone();
    assert_eq!(here["allowed"], false);
    assert_eq!(here["reason"], "simulator_only");
    assert!(d.untouched() && !d.locked());
}

/// The gate's word for the simulator opens the simulator and nothing else.
/// The word that no test can start from the model comes on a selected station as on the
/// simulator: with the configuration, and with that of the armed run before it drives.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_station_is_told_before_it_drives_that_no_test_can_start_from_the_model() {
    let _one = ONE.lock().await;
    let d = Desk::closed("no-place").await;
    let mut table = d.ok("channels.get", json!({})).await;
    let rows = table["channels"].take();
    let mut rows: Vec<Value> = serde_json::from_value(rows).unwrap();
    rows[1].as_object_mut().unwrap().remove("node");
    rows[1].as_object_mut().unwrap().remove("direction");
    let set = json!({"revision": table["revision"], "channels": rows});
    d.ok("channels.set", set).await;
    d.svc.clear_emulated().await;
    let said = |v: &Value| {
        let warnings = v["check"]["warnings"].to_string();
        warnings.contains("No test can start from the model") && warnings.contains("channel 2 (")
    };
    let config = json!({"config": configuration()});
    let v = d.ok("model_finder.configure", config).await;
    assert!(said(&v), "{v:#}");
    d.type_ceiling(50.0).await;
    d.ok("model_finder.arm", json!({})).await;
    assert_eq!(d.status().await["state"], "armed");
    let v = d.ok("model_finder.config", json!({})).await;
    assert!(said(&v), "{v:#}");
    d.ok("model_finder.abort", json!({})).await;
    d.finished().await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_station_the_gate_did_not_pass_is_not_armed() {
    let _one = ONE.lock().await;
    let d = Desk::closed("other-class").await;
    let sim = simulator_only(StationClass::HertzforgeSim).unwrap();
    d.svc.clear_with(sim).await;
    d.ready().await;
    let e = d.refused("model_finder.arm", json!({})).await;
    assert_eq!(e.reason, Some("arm_refused"), "{e:?}");
    assert!(e.message.contains("not the one that was selected"), "{e:?}");
    assert!(d.untouched() && !d.locked());
}

/// What the gate gives clears one class. A run whose station is of another is not opened, and
/// a test can not clear a station that is not emulated.
#[test]
fn a_station_is_cleared_by_its_class_alone() {
    let sim = simulator_only(StationClass::HertzforgeSim).unwrap();
    assert_eq!(sim.class(), StationClass::HertzforgeSim);
    let emulated = Cleared::emulated(StationClass::LanxiEmulated);
    assert_eq!(emulated.class(), StationClass::LanxiEmulated);
    for class in [
        StationClass::NiReal,
        StationClass::LanxiReal,
        StationClass::HertzforgeSim,
    ] {
        let made = std::panic::catch_unwind(|| Cleared::emulated(class));
        assert!(made.is_err(), "{class:?}");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn no_station_is_opened_without_a_typed_ceiling() {
    let _one = ONE.lock().await;
    let d = Desk::closed("untyped").await;
    d.svc.clear_emulated().await;
    d.configured().await;
    d.watched().await;
    let e = d.refused("model_finder.arm", json!({})).await;
    assert_eq!(e.reason, Some("ceiling_not_typed"), "{e:?}");
    assert!(d.untouched() && !d.locked());
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_ceiling_lowered_in_the_climb_holds_on_the_station() {
    let _one = ONE.lock().await;
    let (_d, end) = until_on_time("lowered", |d| async {
        d.go().await;
        d.climbing().await;
        // A loaded machine may end the run before the word reaches it. What ended it is then
        // for `until_on_time` to look at, and for the reason below.
        let lower = json!({"ceiling_percent": 20, "operator": "A. Person", "reason": "Lower"});
        if let Err(e) = d.call("model_finder.set_ceiling", lower).await {
            eprintln!("the run ended before its ceiling was lowered: {e:?}");
            let end = d.finished().await;
            return (d, end);
        }
        let up = json!({"ceiling_percent": 50, "operator": "A. Person", "reason": "Back up"});
        let e = d.refused("model_finder.set_ceiling", up).await;
        if d.status().await["state"] != "finished" {
            assert_eq!(e.reason, Some("ceiling_raise"), "{e:?}");
        }
        let end = d.finished().await;
        (d, end)
    })
    .await;
    assert_eq!(end["end"]["reason"], "ceiling_lowered", "{:#}", end["end"]);
    let most = loudest(&stream(&folder(&end), "inputs")) / REFERENCE_G;
    assert!(most < 0.26, "{most} of the reference");
}

/// A module starts its output another few milliseconds from its inputs each time. The survey
/// repeated reads as the first one did, and the climb begins.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn the_delay_of_a_station_is_found_again_at_each_start() {
    let _one = ONE.lock().await;
    let (_d, end) = until_on_time("delay", |d| async {
        d.seen.lock().unwrap().later = 400;
        d.go().await;
        d.until(|v| v["state"] == "held" || !v["bursts"][0].is_null())
            .await;
        d.call("model_finder.stop", json!({})).await.ok();
        let end = d.finished().await;
        (d, end)
    })
    .await;
    assert_eq!(end["end"]["outcome"], "operator_stop", "{:#}", end["end"]);
    assert_eq!(end["surveys"].as_array().unwrap().len(), 2);
    assert!(!end["bursts"][0].is_null(), "{:#}", end["end"]);
}

/// The stream of an input lost between two plays, as the climb begins, is the station's
/// fault, by name. Read on, the climb's first burst was played by a station that had begun
/// anew, and its response, read against the wrong part of the drive, held the run as a
/// change in the article.
///
/// RED-MUTATION: go on when a cold start is refused, in `run_segment`.
#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn a_stream_lost_as_the_climb_begins_is_no_change_in_the_article() {
    let _one = ONE.lock().await;
    let (d, end) = until_on_time("lost at a start", |d| async {
        d.go().await;
        d.climbing().await;
        d.module.inject(Fault::DropStream(1));
        let v = d
            .until(|v| v["state"] == "held" || v["state"] == "finished")
            .await;
        assert_ne!(v["state"], "held", "{:#}", v["hold"]);
        let end = d.finished().await;
        (d, end)
    })
    .await;
    // Lost before the climb's output is started, that output has played nothing at all.
    let last = d.module.output().last().copied();
    assert!(last.is_none_or(|v| v == 0.0), "the output is on: {last:?}");
    // Seen to be lost before the start, it is begun anew and its delay is found again.
    if end["end"]["outcome"] != "completed" {
        assert_eq!(end["end"]["outcome"], "tripped", "{:#}", end["end"]);
        let why = end["end"]["message"].as_str().unwrap();
        assert!(why.contains(&format!("{}/ai1", d.module.addr())), "{why}");
        assert!(end["model"].is_null(), "{:#}", end["model"]);
    }
}
