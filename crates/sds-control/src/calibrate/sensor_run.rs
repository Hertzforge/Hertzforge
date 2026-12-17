//! A sensor calibration run (`calibrate.sensor.*`): the sensor procedure's
//! session and the station, and the run folder its data goes to.
//!
//! The run measures only when asked (`calibrate.sensor.run`), on a thread of its
//! own, and puts the station at zero and closes it when the measuring is done, so
//! nothing is driven while a person acts or while nobody has asked. An
//! interrupt ends the measurement under way with the ramp to zero, and the
//! procedure asks for the acknowledgment again; an abort takes the station's
//! emergency stop and ends the run.
//!
//! The run folder is claimed before the first drive, and a run whose folder
//! cannot be made does not drive. It holds the timeline (the run's log and the
//! procedure's events), every point with its per-block tones, and the mismatch
//! the swap observed, and names the record. The record goes to
//! `calibration/sensors/` in the data folder, `calibration/sensors/simulated/`
//! on the simulator, written once.

use super::sensor::{SensorStation, SimStack};
use super::station::Flags;
use crate::record::{ArrayValues, Begin, RecordOptions, ResultArray, RunRecord};
use hertzforge_calibration::sensor::procedure::{
    ComparisonStation, Seat, SensorMode, SensorRecordMeta, SensorSession, SensorWaiting,
};
use hertzforge_calibration::{store, Date};
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::Duration;

/// Log lines kept per run.
const LOG_KEEP: usize = 2000;

/// Where a run is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    /// Configured: nothing opened, the acknowledgment not given.
    Configured,
    /// Acknowledged at least once: waiting on a person or on a call to measure,
    /// with the station at zero and closed.
    Running,
    /// A measurement is under way.
    Measuring,
    Finished,
    Aborted,
    /// The record could not be written, or the run could not go on.
    Failed,
}

impl Phase {
    pub fn name(self) -> &'static str {
        match self {
            Phase::Configured => "configured",
            Phase::Running => "running",
            Phase::Measuring => "measuring",
            Phase::Finished => "finished",
            Phase::Aborted => "aborted",
            Phase::Failed => "failed",
        }
    }

    pub fn is_live(self) -> bool {
        matches!(self, Phase::Running | Phase::Measuring)
    }

    pub fn is_over(self) -> bool {
        matches!(self, Phase::Finished | Phase::Aborted | Phase::Failed)
    }
}

/// What the record needs that the session does not know.
#[derive(Debug, Clone)]
pub struct RecordParts {
    pub operator: String,
    pub ambient_c: Option<f64>,
    pub software: String,
    pub shaker: String,
    /// The folder the record is written to.
    pub dir: PathBuf,
}

/// What the run folder is opened with.
pub struct FolderParts {
    /// Where run folders go.
    pub root: PathBuf,
    pub options: RecordOptions,
    /// `run.json` without `streams`, `complete` and the times, which the run and
    /// the writer add.
    pub manifest: Map<String, Value>,
    pub table: Value,
    pub setup: Value,
}

/// Everything a run is made from.
pub struct Prepared {
    pub id: String,
    pub mode: SensorMode,
    pub session: SensorSession,
    pub station: SensorStation,
    pub flags: Arc<Flags>,
    /// The simulated stack, when the run is on it: a confirmed swap exchanges its
    /// channels.
    pub stack: Option<SimStack>,
    pub parts: RecordParts,
    pub folder: FolderParts,
    pub station_json: Value,
    pub notes: Vec<String>,
    /// The serial of the sensor compared, the key of its sensor library entry.
    pub serial: String,
}

#[derive(Debug, Clone)]
pub struct LogLine {
    pub seq: u64,
    pub at: String,
    pub at_unix: f64,
    pub kind: &'static str,
    pub text: String,
    pub data: Option<Value>,
}

/// What the state shows of the session, kept while the session is with the
/// measuring thread.
#[derive(Default)]
struct Snapshot {
    waiting: Value,
    acknowledged: bool,
    step: usize,
    steps: usize,
    plan: Value,
    results: Value,
}

struct Core {
    session: Option<SensorSession>,
    station: Option<SensorStation>,
    snap: Snapshot,
    phase: Phase,
    message: String,
    record: Option<Value>,
    progress: Option<Value>,
    log: Vec<LogLine>,
    seq: u64,
    version: u64,
    folder: Option<RunRecord>,
    folder_path: Option<String>,
    folder_parts: Option<FolderParts>,
    sent_events: usize,
    sent_points: usize,
    started_unix: Option<f64>,
    /// What an acceptance changed beyond the record: the sensor library entry
    /// and the channel table rows bound to the sensor. Null until then.
    applied: Value,
}

/// A sensor calibration run.
pub struct SensorRun {
    pub id: String,
    pub mode: SensorMode,
    /// The serial of the sensor compared.
    pub serial: String,
    core: Mutex<Core>,
    flags: Arc<Flags>,
    stack: Option<SimStack>,
    parts: RecordParts,
    station_json: Value,
    drive_limit_v: f64,
    notify: Arc<dyn Fn() + Send + Sync>,
    worker: Mutex<Option<JoinHandle<()>>>,
}

fn now() -> String {
    crate::mimo::law_check::now_rfc3339()
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

pub fn mode_name(m: SensorMode) -> &'static str {
    match m {
        SensorMode::SensorCheck => "sensor_check",
        SensorMode::Comparison => "comparison",
        SensorMode::Linearity => "linearity",
    }
}

fn snapshot(s: &SensorSession) -> Snapshot {
    Snapshot {
        waiting: serde_json::to_value(s.waiting()).unwrap_or(Value::Null),
        acknowledged: s.acknowledged(),
        step: s.cursor(),
        steps: s.plan().steps.len(),
        plan: serde_json::to_value(s.plan()).unwrap_or(Value::Null),
        results: serde_json::to_value(s.results()).unwrap_or(Value::Null),
    }
}

impl SensorRun {
    pub fn new(p: Prepared, notify: Arc<dyn Fn() + Send + Sync>) -> Arc<SensorRun> {
        let drive_limit_v = p.station.limit_v();
        let snap = snapshot(&p.session);
        let run = Arc::new(SensorRun {
            id: p.id,
            mode: p.mode,
            serial: p.serial,
            core: Mutex::new(Core {
                session: Some(p.session),
                station: Some(p.station),
                snap,
                phase: Phase::Configured,
                message: String::new(),
                record: None,
                progress: None,
                log: Vec::new(),
                seq: 0,
                version: 0,
                folder: None,
                folder_path: None,
                folder_parts: Some(p.folder),
                sent_events: 0,
                sent_points: 0,
                started_unix: None,
                applied: Value::Null,
            }),
            flags: p.flags,
            stack: p.stack,
            parts: p.parts,
            station_json: p.station_json,
            drive_limit_v,
            notify,
            worker: Mutex::new(None),
        });
        {
            let mut g = run.core();
            Self::log_to(
                &mut g,
                "state",
                format!("configured: {}", mode_name(p.mode)),
                None,
            );
            for n in p.notes {
                Self::log_to(&mut g, "note", n, None);
            }
        }
        run
    }

    fn core(&self) -> MutexGuard<'_, Core> {
        self.core.lock().unwrap_or_else(|p| p.into_inner())
    }

    /// A log line, kept for the state and sent to the run folder when it is open.
    fn log_to(g: &mut Core, kind: &'static str, text: String, data: Option<Value>) {
        g.seq += 1;
        g.version += 1;
        let line = LogLine {
            seq: g.seq,
            at: now(),
            at_unix: now_unix(),
            kind,
            text,
            data,
        };
        if let Some(f) = &g.folder {
            f.log().append(folder_entry(&line));
        }
        g.log.push(line);
        if g.log.len() > LOG_KEEP {
            let drop = g.log.len() - LOG_KEEP;
            g.log.drain(..drop);
        }
    }

    /// A log line from outside the run's lock (the station's own lines).
    pub fn log(&self, kind: &'static str, text: String) {
        Self::log_to(&mut self.core(), kind, text, None);
        (self.notify)();
    }

    pub fn phase(&self) -> Phase {
        self.core().phase
    }

    /// A number that changes whenever the state does.
    pub fn version(&self) -> u64 {
        self.core().version
    }

    /// The run's state.
    pub fn state_json(&self) -> Value {
        let g = self.core();
        let waiting = match g.phase {
            p if p.is_over() => Value::Null,
            Phase::Measuring => json!({"kind": "nothing"}),
            _ => g.snap.waiting.clone(),
        };
        json!({
            "run_id": self.id,
            "mode": mode_name(self.mode),
            "state": g.phase.name(),
            "waiting": waiting,
            "acknowledged": g.snap.acknowledged,
            "step": g.snap.step,
            "steps": g.snap.steps,
            "plan": g.snap.plan,
            "progress": g.progress,
            "results": g.snap.results,
            "record": g.record,
            "run_folder": g.folder_path,
            "station": self.station_json,
            "drive_limit_v": self.drive_limit_v,
            "message": g.message,
            "log_last": g.seq,
            "applied": g.applied,
        })
    }

    /// The record's file and the SHA-256 of its bytes, once it is written.
    pub fn record_file(&self) -> Option<(PathBuf, String)> {
        let g = self.core();
        let r = g.record.as_ref()?;
        Some((
            PathBuf::from(r["path"].as_str()?),
            r["sha256"].as_str()?.to_owned(),
        ))
    }

    /// What an acceptance changed beyond the record, with its line in the log.
    pub fn set_applied(&self, applied: Value, line: String) {
        {
            let mut g = self.core();
            Self::log_to(&mut g, "applied", line, Some(applied.clone()));
            g.applied = applied;
        }
        (self.notify)();
    }

    /// The results, the run's data and the record, for `calibrate.sensor.results`.
    pub fn results_json(&self) -> Value {
        let g = self.core();
        let run_data = g
            .session
            .as_ref()
            .map(|s| serde_json::to_value(s.run_data()).unwrap_or(Value::Null))
            .unwrap_or(Value::Null);
        let log: Vec<Value> = g
            .log
            .iter()
            .map(|l| json!({"seq": l.seq, "at": l.at, "kind": l.kind, "text": l.text}))
            .collect();
        json!({
            "run_id": self.id,
            "state": g.phase.name(),
            "results": g.snap.results,
            "run_data": run_data,
            "record": g.record,
            "run_folder": g.folder_path,
            "log": log,
        })
    }

    /// The simulated stack, when the run is on it.
    pub fn stack(&self) -> Option<&SimStack> {
        self.stack.as_ref()
    }

    /// A person's or an agent's answer to what the session waits on, under the lock.
    fn answer<T>(
        &self,
        f: impl FnOnce(&mut SensorSession, &mut Core) -> Result<T, String>,
    ) -> Result<T, String> {
        let r = {
            let mut g = self.core();
            if g.phase.is_over() {
                return Err(format!("the run is {}", g.phase.name()));
            }
            let Some(mut s) = g.session.take() else {
                return Err("the procedure is measuring; wait for it to finish".into());
            };
            let r = f(&mut s, &mut g);
            g.snap = snapshot(&s);
            g.session = Some(s);
            self.send_new(&mut g);
            g.version += 1;
            if r.is_ok() && g.snap.waiting["kind"] == "finished" {
                self.finish(&mut g);
            }
            r
        };
        (self.notify)();
        r
    }

    /// A person confirms the acknowledgment's statements.
    pub fn acknowledge(&self, seat: Seat, by: &str, statements: &[String]) -> Result<(), String> {
        self.answer(|s, g| {
            s.acknowledge(seat, by, &now(), statements)?;
            if g.phase == Phase::Configured {
                g.phase = Phase::Running;
            }
            Self::log_to(
                g,
                "acknowledged",
                format!("{by} acknowledged: {}", statements.join(" ")),
                Some(json!({"by": by, "statements": statements})),
            );
            Ok(())
        })
    }

    /// The connection, the channel swap or the remount the step asks for is made.
    /// On the simulator a confirmed swap exchanges the stack's channels.
    pub fn confirm(&self, by: &str) -> Result<(), String> {
        let stack = self.stack.clone();
        self.answer(|s, g| {
            let waiting = s.waiting();
            let swap = matches!(waiting, SensorWaiting::Swap { .. });
            let text = match &waiting {
                SensorWaiting::Connection { text, .. }
                | SensorWaiting::Swap { text }
                | SensorWaiting::Remount { text, .. } => text.clone(),
                _ => {
                    return Err(format!(
                        "the procedure is not waiting on a connection, a swap or a remount; it \
                         is at {}",
                        s.waiting_name()
                    ))
                }
            };
            if swap {
                if let Some(st) = &stack {
                    st.swap_channels()?;
                }
            }
            if let Err(e) = s.confirm(&now()) {
                if let (true, Some(st)) = (swap, &stack) {
                    let _ = st.swap_channels();
                }
                return Err(e);
            }
            Self::log_to(
                g,
                "confirmed",
                format!("{by} confirmed: {text}"),
                Some(json!({"by": by})),
            );
            Ok(())
        })
    }

    /// A person accepts the sensitivity found, or does not.
    pub fn review(&self, seat: Seat, by: &str, accept: bool) -> Result<(), String> {
        self.answer(|s, g| {
            s.review(seat, by, &now(), accept)?;
            Self::log_to(
                g,
                "review",
                format!(
                    "{by} {} the sensitivity found",
                    if accept { "accepted" } else { "declined" }
                ),
                Some(json!({"by": by, "accepted": accept})),
            );
            Ok(())
        })
    }

    /// Measures the next step, or every step up to the next a person takes when
    /// `all`, on the run's own thread. Refused unless a measurement is next and
    /// the acknowledgment stands; refused, with nothing driven, when the run
    /// folder cannot be made.
    pub fn run(self: &Arc<Self>, by: &str, all: bool) -> Result<(), String> {
        let (session, station) = {
            let mut g = self.core();
            if !g.phase.is_live() {
                return Err(format!(
                    "the run is {}; a measurement follows the acknowledgment",
                    g.phase.name()
                ));
            }
            let Some(s) = g.session.as_ref() else {
                return Err("a measurement is under way".into());
            };
            if !s.acknowledged() {
                return Err("nothing is driven before the acknowledgment".into());
            }
            if !matches!(s.waiting(), SensorWaiting::Nothing) {
                return Err(format!(
                    "the procedure waits on {}, not on a measurement",
                    s.waiting_name()
                ));
            }
            self.open_folder(&mut g)?;
            let session = g.session.take().expect("the session is here");
            let station = g.station.take().expect("the station is here");
            g.phase = Phase::Measuring;
            Self::log_to(
                &mut g,
                "run",
                format!(
                    "{by} ran {}",
                    if all {
                        "the measurements up to the next person's step"
                    } else {
                        "the next measurement"
                    }
                ),
                Some(json!({"by": by, "all": all})),
            );
            (session, station)
        };
        if let Some(h) = self.worker.lock().unwrap_or_else(|p| p.into_inner()).take() {
            let _ = h.join();
        }
        let me = self.clone();
        let h = std::thread::Builder::new()
            .name("calibrate-sensor".into())
            .spawn(move || me.measure(session, station, all))
            .map_err(|e| format!("the run's thread did not start: {e}"))?;
        *self.worker.lock().unwrap_or_else(|p| p.into_inner()) = Some(h);
        (self.notify)();
        Ok(())
    }

    fn measure(self: Arc<Self>, mut session: SensorSession, mut station: SensorStation, all: bool) {
        loop {
            if self.flags.stopping().is_some() {
                break;
            }
            let r = session.run_next(&mut station);
            let failed = r.is_err();
            {
                let mut g = self.core();
                match r {
                    Ok(p) => {
                        let text = format!(
                            "step {} of {} measured at {} Hz: ratio {:.6} at {:.3} degrees, \
                             coherence {:.6}",
                            p.step, p.of, p.hz, p.ratio.magnitude, p.ratio.phase_deg, p.coherence
                        );
                        let progress = serde_json::to_value(&p).ok();
                        g.progress = progress.clone();
                        Self::log_to(&mut g, "step", text, progress);
                    }
                    Err(e) => Self::log_to(
                        &mut g,
                        "step_failed",
                        format!(
                            "the step ended: {e}. The drive is at zero; the procedure waits on \
                             the acknowledgment again."
                        ),
                        None,
                    ),
                }
                g.snap = snapshot(&session);
                self.send_points(&mut g, &session);
                g.version += 1;
            }
            (self.notify)();
            if failed || !all || !matches!(session.waiting(), SensorWaiting::Nothing) {
                break;
            }
        }
        // Nothing is driven while nobody measures.
        let zeroed = station.zero();
        let aborted = self.flags.abort.load(Ordering::Acquire);
        let mut g = self.core();
        if let Err(e) = zeroed {
            Self::log_to(&mut g, "station", format!("the station's stop: {e}"), None);
        }
        if !aborted && self.flags.stop.swap(false, Ordering::AcqRel) {
            // An interrupt that came between two steps: the next waits on the
            // acknowledgment again, as one during a step does.
            if session.acknowledged() {
                let _ = session.interrupt(&mut station, "interrupted between two steps");
            }
        }
        g.snap = snapshot(&session);
        g.session = Some(session);
        g.station = Some(station);
        self.send_new(&mut g);
        if aborted {
            self.end_aborted(&mut g);
        } else if g.snap.waiting["kind"] == "finished" {
            self.finish(&mut g);
        } else {
            g.phase = Phase::Running;
        }
        g.version += 1;
        drop(g);
        (self.notify)();
    }

    /// An interrupt: the measurement under way ends with the ramp to zero, and
    /// the procedure waits on the acknowledgment again. With none under way the
    /// drive is already at zero; the procedure still asks the acknowledgment again.
    pub fn interrupt(&self, by: &str) {
        let mut g = self.core();
        match g.phase {
            Phase::Measuring => {
                self.flags.stop.store(true, Ordering::Release);
                Self::log_to(
                    &mut g,
                    "interrupt",
                    format!("{by} interrupted the measurement"),
                    Some(json!({"by": by})),
                );
            }
            Phase::Running => {
                let reason = format!("{by} interrupted the run");
                let core = &mut *g;
                if let (Some(s), Some(st)) = (core.session.as_mut(), core.station.as_mut()) {
                    let _ = s.interrupt(st, &reason);
                }
                if let Some(s) = g.session.as_ref() {
                    g.snap = snapshot(s);
                }
                self.send_new(&mut g);
                Self::log_to(&mut g, "interrupt", reason, Some(json!({"by": by})));
            }
            _ => {}
        }
        g.version += 1;
        drop(g);
        (self.notify)();
    }

    /// An abort: the station's emergency stop at once, and the run ends.
    pub fn abort(&self, by: &str) {
        self.flags.abort.store(true, Ordering::Release);
        let mut g = self.core();
        if g.phase.is_over() {
            return;
        }
        Self::log_to(
            &mut g,
            "abort",
            format!("{by} aborted the run"),
            Some(json!({"by": by})),
        );
        if g.phase != Phase::Measuring {
            if let Some(st) = g.station.as_mut() {
                let _ = st.zero();
            }
            self.end_aborted(&mut g);
        }
        g.version += 1;
        drop(g);
        (self.notify)();
    }

    /// Waits until no measurement is under way, at most `patience`.
    pub fn join(&self, patience: Duration) -> bool {
        let t0 = std::time::Instant::now();
        while t0.elapsed() < patience {
            if self.phase() != Phase::Measuring {
                if let Some(h) = self.worker.lock().unwrap_or_else(|p| p.into_inner()).take() {
                    let _ = h.join();
                }
                return true;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        false
    }

    // ---- the run folder ------------------------------------------------------------

    /// Claims the run folder and writes what it holds before the first drive.
    fn open_folder(&self, g: &mut Core) -> Result<(), String> {
        if g.folder.is_some() {
            return Ok(());
        }
        let Some(parts) = g.folder_parts.take() else {
            return Err("the run folder was closed; configure a new run".into());
        };
        let unix = now_unix();
        let offset = crate::random::record::utc_offset_s();
        let mut manifest = parts.manifest.clone();
        manifest.insert(
            "run_uid".into(),
            Value::from(crate::random::record::run_uid(unix, &self.id)),
        );
        manifest.insert(
            "armed".into(),
            json!({"unix": unix, "utc_offset_s": offset}),
        );
        manifest.insert(
            "start".into(),
            crate::random::record::start_json(unix, offset, 0),
        );
        let log: Vec<Value> = g.log.iter().map(folder_entry).collect();
        let begin = Begin {
            root: parts.root.clone(),
            name: format!(
                "{}_calibrate_sensor_{}",
                crate::random::record::utc_stamp(unix),
                self.id
            ),
            manifest,
            table: parts.table.clone(),
            setup: parts.setup.clone(),
            law: None,
            log,
            streams: Vec::new(),
        };
        let problem: crate::record::ProblemFn = Box::new(|words: String, _facts: Value| {
            eprintln!("sensor calibration run folder: {words}");
        });
        match RunRecord::open(begin, &parts.options, problem) {
            Ok(r) => {
                g.folder_path = Some(r.folder().display().to_string());
                g.folder = Some(r);
                g.started_unix = Some(unix);
                let path = g.folder_path.clone().unwrap_or_default();
                Self::log_to(g, "record", format!("the run folder is {path}"), None);
                Ok(())
            }
            Err(e) => {
                g.folder_parts = Some(parts);
                Err(format!(
                    "the run folder could not be made ({e}); nothing was driven"
                ))
            }
        }
    }

    /// Sends the procedure's new events and points to the run folder.
    fn send_new(&self, g: &mut Core) {
        let Some(s) = g.session.take() else { return };
        self.send_points(g, &s);
        g.session = Some(s);
    }

    /// The procedure's new events go to the run's log (and so to the folder's),
    /// and its new points to the folder.
    fn send_points(&self, g: &mut Core, s: &SensorSession) {
        let data = s.run_data();
        for e in data.events.iter().skip(g.sent_events) {
            let ev = serde_json::to_value(e).unwrap_or(Value::Null);
            let text = format!(
                "the procedure at step {}: {}",
                e.step,
                ev["kind"].as_str().unwrap_or("")
            );
            Self::log_to(g, "sensor_event", text, Some(ev));
        }
        g.sent_events = g.sent_events.max(data.events.len());
        let Some(folder) = &g.folder else { return };
        for p in data.points.iter().skip(g.sent_points) {
            let mut line = serde_json::to_value(p).unwrap_or(Value::Null);
            if let Value::Object(m) = &mut line {
                m.remove("blocks");
            }
            let tones: Vec<(f64, f64)> = p
                .blocks
                .iter()
                .flat_map(|b| b.iter().map(|t| (t.re, t.im)))
                .collect();
            let mut d = Map::new();
            d.insert("kind".into(), Value::from("sensor_points"));
            d.insert("abscissa".into(), json!({"name": "block", "unit": ""}));
            d.insert("channels".into(), json!(["reference", "test"]));
            d.insert(
                "words".into(),
                Value::from(
                    "Each point as measured, before any correction: per block, the reference's \
                     tone then the test sensor's, complex amplitude in volts peak against the \
                     drive's phase. The line holds the point, the inputs, the level asked, the \
                     drive, the ratio and the coherence.",
                ),
            );
            folder.put_result(
                "points",
                d,
                vec![ResultArray {
                    name: "tones".into(),
                    shape: vec![p.blocks.len(), 2],
                    unit: "V".into(),
                    values: ArrayValues::C128(tones),
                }],
                Some(line),
            );
        }
        g.sent_points = g.sent_points.max(data.points.len());
    }

    /// Ends the run folder with `outcome`; nothing when it was never opened.
    fn close_folder(&self, g: &mut Core, outcome: &str, reason: &str, by: Option<&str>) {
        if g.folder.is_none() {
            return;
        }
        let message = g.message.clone();
        // The entry that ends the run, with its outcome and who sent the end.
        Self::log_to(
            g,
            "end",
            format!("the run ended ({outcome}): {message}"),
            Some(json!({"outcome": outcome, "by": by})),
        );
        let Some(folder) = g.folder.take() else {
            return;
        };
        if let Some(s) = g.session.as_ref() {
            let swaps = s.run_data().swap_points;
            let mut d = Map::new();
            d.insert("kind".into(), Value::from("sensor_swap_points"));
            d.insert(
                "swap_points".into(),
                serde_json::to_value(&swaps).unwrap_or(Value::Null),
            );
            folder.put_result("swap_points", d, Vec::new(), None);
        }
        let mut patch = Map::new();
        patch.insert(
            "sensor_record".into(),
            g.record.clone().unwrap_or(Value::Null),
        );
        folder.patch_manifest(patch);
        let at = now_unix();
        let all_within = g
            .record
            .as_ref()
            .and_then(|r| r.get("passed"))
            .cloned()
            .unwrap_or(Value::Null);
        let mut end = Map::new();
        end.insert(
            "end".into(),
            json!({"outcome": outcome, "message": message}),
        );
        end.insert("at_unix".into(), Value::from(at));
        end.insert(
            "outcome".into(),
            json!({
                "module": "calibrate_sensor",
                "reason": reason,
                "outcome": outcome,
                "message": message,
                "protection": Value::Null,
                "by": by,
                "duration_s": g.started_unix.map(|t| at - t),
                "full_level_s": Value::Null,
                "all_within": all_within,
                "judged_on": "the sensor record's points, under the decision rule it states",
                "judged": [],
                "spectra": Value::Null,
                "detail": {"record": g.record.clone()},
            }),
        );
        folder.finish(end);
    }

    fn end_aborted(&self, g: &mut Core) {
        g.phase = Phase::Aborted;
        g.message =
            "aborted: the station took its emergency stop; no record was written".to_owned();
        let m = g.message.clone();
        Self::log_to(g, "state", m, None);
        let by = g
            .log
            .iter()
            .rev()
            .find(|l| l.kind == "abort")
            .and_then(|l| l.data.as_ref())
            .and_then(|d| d["by"].as_str())
            .map(str::to_owned);
        self.close_folder(g, "aborted", "abort", by.as_deref());
    }

    /// For a run replaced or ended by the service before it finished: its folder
    /// is ended, marked not completed.
    pub fn close(&self, why: &str) {
        let mut g = self.core();
        if g.phase.is_over() || g.folder.is_none() {
            return;
        }
        g.message = why.to_owned();
        Self::log_to(&mut g, "state", why.to_owned(), None);
        self.close_folder(&mut g, "not_completed", "other", None);
    }

    /// Writes the record once the procedure has finished.
    fn finish(&self, g: &mut Core) {
        match self.write_record(g) {
            Ok(msg) => {
                g.phase = Phase::Finished;
                g.message = msg;
            }
            Err(e) => {
                g.phase = Phase::Failed;
                g.message = format!("the procedure finished but its record was not written: {e}");
            }
        }
        let m = g.message.clone();
        Self::log_to(g, "state", m, None);
        let (outcome, reason) = if g.phase == Phase::Finished {
            ("completed", "completed")
        } else {
            ("failed", "fault")
        };
        self.close_folder(g, outcome, reason, None);
    }

    fn write_record(&self, g: &mut Core) -> Result<String, String> {
        let s = g.session.as_ref().ok_or("the session is not here")?;
        let written_at = now();
        let date = Date::parse(&written_at[..10])?;
        let record_id = format!(
            "SEN-{}-{}-{}",
            written_at[..10].replace('-', ""),
            written_at[11..19].replace(':', ""),
            self.id.rsplit('-').next().unwrap_or("0")
        );
        let p = &self.parts;
        let record = s.record(SensorRecordMeta {
            record_id: record_id.clone(),
            date,
            written_at,
            operator: p.operator.clone(),
            ambient_c: p.ambient_c,
            software: p.software.clone(),
            shaker: p.shaker.clone(),
        })?;
        let (path, sha256) = store::write_new_sensor(&p.dir, &record)?;
        let rp = &record.results.reference_point;
        g.record = Some(json!({
            "record_id": record_id,
            "path": path.display().to_string(),
            "sha256": sha256,
            "kind": record.kind,
            "passed": record.passed(),
            "sensitivity_mv_per_g": rp.sensitivity_mv_per_g,
            "accepted": record.acceptance.is_some(),
        }));
        Ok(format!(
            "finished: sensor record {record_id} written ({}; {:.4} mV/g at {} Hz{})",
            if record.passed() {
                "passed"
            } else {
                "did not pass"
            },
            rp.sensitivity_mv_per_g,
            rp.hz,
            if record.acceptance.is_some() {
                ", accepted"
            } else {
                ""
            }
        ))
    }
}

/// A log line as `log.jsonl` holds it.
fn folder_entry(l: &LogLine) -> Value {
    let mut e = json!({
        "seq": l.seq, "at_unix": l.at_unix, "frame": Value::Null,
        "kind": l.kind, "text": l.text,
    });
    if let Some(d) = &l.data {
        e["data"] = d.clone();
    }
    e
}

impl Drop for SensorRun {
    fn drop(&mut self) {
        self.flags.stop.store(true, Ordering::Release);
    }
}
