//! A calibration run: the procedure's session, the station and the meter, on a
//! thread of its own.
//!
//! The thread measures whenever the procedure has a measurement next, and
//! otherwise waits on a person (the acknowledgment, a connection, limits, a
//! review), with the station at zero and closed for the whole wait. A stop ramps
//! the station to zero and ends the run; an abort takes the station's emergency
//! stop at once. A calibration or a verification that reaches its end writes its
//! record; a quick check writes none.

use super::bench::Bench;
use super::meter::InstrumentMeter;
use super::station::{EngineStation, Flags};
use hertzforge_calibration::procedure::Mode;
use hertzforge_calibration::procedure::{RecordMeta, Session, StationIo, Waiting};
use hertzforge_calibration::record::{Reference, Station};
use hertzforge_calibration::{store, Date};
use serde_json::{json, Value};
use std::path::PathBuf;
use std::sync::atomic::Ordering;
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::Duration;

/// Log lines kept per run.
const LOG_KEEP: usize = 2000;
/// How often a waiting run looks at its flags.
const IDLE: Duration = Duration::from_millis(50);

/// Where a run is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    /// Configured; nothing opened.
    Configured,
    /// Started: measuring, or waiting on a person with the station at zero.
    Running,
    /// A measurement is under way.
    Measuring,
    Finished,
    Stopped,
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
            Phase::Stopped => "stopped",
            Phase::Aborted => "aborted",
            Phase::Failed => "failed",
        }
    }

    pub fn is_live(self) -> bool {
        matches!(self, Phase::Running | Phase::Measuring)
    }

    pub fn is_over(self) -> bool {
        matches!(
            self,
            Phase::Finished | Phase::Stopped | Phase::Aborted | Phase::Failed
        )
    }
}

/// What the record needs that the session does not know, before the day it is
/// written.
#[derive(Debug, Clone)]
pub struct RecordParts {
    pub operator: String,
    pub ambient_c: Option<f64>,
    pub warm_up_min: Option<f64>,
    pub software: String,
    pub station: Station,
    pub reference: Reference,
    pub interval_days: u32,
    /// The folder the record is written to.
    pub dir: PathBuf,
}

/// Everything a run is made from.
pub struct Prepared {
    pub id: String,
    pub session: Session,
    pub station: EngineStation,
    pub meter: InstrumentMeter,
    pub flags: Arc<Flags>,
    pub parts: RecordParts,
    /// The simulated bench, when the run is on it: a confirmed connection wires it.
    pub bench: Option<Bench>,
    /// How the station is described in the state: its kind and devices.
    pub station_json: Value,
    /// The plan's statements, and anything the preparation noted.
    pub notes: Vec<String>,
}

#[derive(Debug, Clone)]
pub struct LogLine {
    pub seq: u64,
    pub at: String,
    pub kind: &'static str,
    pub text: String,
}

struct Core {
    session: Option<Session>,
    station: Option<EngineStation>,
    meter: Option<InstrumentMeter>,
    phase: Phase,
    message: String,
    record: Option<Value>,
    log: Vec<LogLine>,
    seq: u64,
    version: u64,
}

/// A calibration run.
pub struct CalibrationRun {
    pub id: String,
    pub mode: Mode,
    core: Mutex<Core>,
    cv: Condvar,
    flags: Arc<Flags>,
    parts: RecordParts,
    bench: Option<Bench>,
    station_json: Value,
    meter_waiting: Arc<std::sync::atomic::AtomicBool>,
    notify: Arc<dyn Fn() + Send + Sync>,
    worker: Mutex<Option<JoinHandle<()>>>,
}

fn now() -> String {
    crate::mimo::law_check::now_rfc3339()
}

impl CalibrationRun {
    pub fn new(p: Prepared, notify: Arc<dyn Fn() + Send + Sync>) -> Arc<CalibrationRun> {
        let mode = p.session.mode();
        let meter_waiting = p.meter.waiting_flag();
        let run = Arc::new(CalibrationRun {
            id: p.id,
            mode,
            core: Mutex::new(Core {
                session: Some(p.session),
                station: Some(p.station),
                meter: Some(p.meter),
                phase: Phase::Configured,
                message: String::new(),
                record: None,
                log: Vec::new(),
                seq: 0,
                version: 0,
            }),
            cv: Condvar::new(),
            flags: p.flags,
            parts: p.parts,
            bench: p.bench,
            station_json: p.station_json,
            meter_waiting,
            notify,
            worker: Mutex::new(None),
        });
        {
            let mut g = run.core();
            Self::log_to(&mut g, "state", format!("configured: {}", mode.name()));
            for n in p.notes {
                Self::log_to(&mut g, "note", n);
            }
        }
        run
    }

    fn core(&self) -> MutexGuard<'_, Core> {
        self.core.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn log_to(g: &mut Core, kind: &'static str, text: String) {
        g.seq += 1;
        g.version += 1;
        g.log.push(LogLine {
            seq: g.seq,
            at: now(),
            kind,
            text,
        });
        if g.log.len() > LOG_KEEP {
            let drop = g.log.len() - LOG_KEEP;
            g.log.drain(..drop);
        }
    }

    /// A log line from outside the run's lock (the station's own lines).
    pub fn log(&self, kind: &'static str, text: String) {
        Self::log_to(&mut self.core(), kind, text);
        (self.notify)();
    }

    pub fn phase(&self) -> Phase {
        self.core().phase
    }

    /// The run's log from `since` (a line's `seq`).
    pub fn log_json(&self, since: u64) -> Value {
        let g = self.core();
        let lines: Vec<Value> = g
            .log
            .iter()
            .filter(|l| l.seq > since)
            .map(|l| json!({"seq": l.seq, "at": l.at, "kind": l.kind, "text": l.text}))
            .collect();
        json!({"run_id": self.id, "lines": lines, "last": g.seq})
    }

    /// A number that changes whenever the state does.
    pub fn version(&self) -> u64 {
        self.core().version
    }

    /// The run's state.
    pub fn state_json(&self) -> Value {
        let g = self.core();
        let (waiting, step, steps, points, proposals, plan, acknowledged) = match &g.session {
            Some(s) => (
                serde_json::to_value(s.waiting()).unwrap_or(Value::Null),
                s.cursor(),
                s.plan().steps.len(),
                serde_json::to_value(s.points()).unwrap_or(Value::Null),
                serde_json::to_value(s.proposals()).unwrap_or(Value::Null),
                json!({"steps": s.plan().steps.len(), "missing_specs": s.plan().missing_specs,
                       "notes": s.plan().notes}),
                s.acknowledged(),
            ),
            // Measuring: the session is with the thread.
            None => (
                json!({"kind": "nothing"}),
                0,
                0,
                Value::Null,
                Value::Null,
                Value::Null,
                true,
            ),
        };
        let waiting = if g.phase == Phase::Measuring {
            json!({"kind": "nothing"})
        } else {
            waiting
        };
        json!({
            "run_id": self.id,
            "mode": self.mode.name(),
            "state": g.phase.name(),
            "waiting": if g.phase.is_over() { Value::Null } else { waiting },
            "meter_waiting": self.meter_waiting.load(Ordering::Acquire),
            "acknowledged": acknowledged,
            "step": step,
            "steps": steps,
            "plan": plan,
            "points": points,
            "proposals": proposals,
            "record": g.record,
            "station": self.station_json,
            "message": g.message,
            "log_last": g.seq,
        })
    }

    /// Starts the run's thread.
    pub fn start(self: &Arc<Self>) -> Result<(), String> {
        {
            let mut g = self.core();
            if g.phase != Phase::Configured {
                return Err(format!("the run is {}, not configured", g.phase.name()));
            }
            g.phase = Phase::Running;
            Self::log_to(&mut g, "state", "started".into());
        }
        let me = self.clone();
        let h = std::thread::Builder::new()
            .name("calibrate-run".into())
            .spawn(move || me.work())
            .map_err(|e| format!("the run's thread did not start: {e}"))?;
        *self.worker.lock().unwrap_or_else(|p| p.into_inner()) = Some(h);
        (self.notify)();
        Ok(())
    }

    /// A person's or an agent's answer to what the session waits on, under the lock.
    fn answer<T>(
        &self,
        f: impl FnOnce(&mut Session, &mut Core) -> Result<T, String>,
    ) -> Result<T, String> {
        let r = {
            let mut g = self.core();
            if !g.phase.is_live() {
                return Err(format!("the run is {}", g.phase.name()));
            }
            let Some(mut s) = g.session.take() else {
                return Err("the procedure is measuring; wait for it to ask".into());
            };
            let r = f(&mut s, &mut g);
            g.session = Some(s);
            g.version += 1;
            r
        };
        self.cv.notify_all();
        (self.notify)();
        r
    }

    pub fn acknowledge(&self, by: &str, statements: &[String]) -> Result<(), String> {
        self.answer(|s, g| {
            s.acknowledge(by, &now(), statements)?;
            Self::log_to(
                g,
                "acknowledged",
                format!("{by} acknowledged: {}", statements.join(" ")),
            );
            Ok(())
        })
    }

    pub fn confirm(&self, by: &str) -> Result<(), String> {
        let bench = self.bench.clone();
        self.answer(|s, g| {
            let Waiting::Connection {
                text,
                outputs,
                inputs,
            } = s.waiting()
            else {
                return Err(format!(
                    "the procedure is not waiting on a connection; it waits on {}",
                    s.waiting_name()
                ));
            };
            s.confirm()?;
            if let Some(b) = &bench {
                b.wire(&outputs, &inputs);
            }
            Self::log_to(g, "connected", format!("{by} confirmed: {text}"));
            Ok(())
        })
    }

    pub fn enter_limits(
        &self,
        by: &str,
        product: &str,
        pct_reading: f64,
        pct_range: f64,
    ) -> Result<(), String> {
        self.answer(|s, g| {
            s.enter_limits(product, pct_reading, pct_range)?;
            Self::log_to(
                g,
                "limits",
                format!(
                    "{by} entered limits for {product}: ±{pct_reading} % of reading, \
                     ±{pct_range} % of range"
                ),
            );
            Ok(())
        })
    }

    pub fn review(&self, by: &str, accept: bool) -> Result<Value, String> {
        self.answer(|s, g| {
            let out = s.review(accept)?;
            Self::log_to(
                g,
                "review",
                format!(
                    "{by} {} the corrections proposed ({} channels)",
                    if accept { "accepted" } else { "declined" },
                    out.len()
                ),
            );
            Ok(serde_json::to_value(out).unwrap_or(Value::Null))
        })
    }

    /// A controlled stop: the station ramps to zero and the run ends.
    pub fn stop(&self, by: &str) {
        self.flags.stop.store(true, Ordering::Release);
        self.log("stop", format!("{by} stopped the run"));
        self.cv.notify_all();
    }

    /// An abort: the station's emergency stop, at once.
    pub fn abort(&self, by: &str) {
        self.flags.abort.store(true, Ordering::Release);
        self.log("abort", format!("{by} aborted the run"));
        self.cv.notify_all();
    }

    /// For a run that never started: ends it where it is.
    pub fn end_unstarted(&self, phase: Phase, why: &str) {
        let mut g = self.core();
        if g.phase == Phase::Configured {
            g.phase = phase;
            g.message = why.to_owned();
            Self::log_to(&mut g, "state", why.to_owned());
        }
    }

    /// Waits until the run's thread has ended, at most `patience`.
    pub fn join(&self, patience: Duration) -> bool {
        let t0 = std::time::Instant::now();
        while t0.elapsed() < patience {
            if self.phase().is_over() || self.phase() == Phase::Configured {
                if let Some(h) = self.worker.lock().unwrap_or_else(|p| p.into_inner()).take() {
                    let _ = h.join();
                }
                return true;
            }
            std::thread::sleep(Duration::from_millis(10));
        }
        false
    }

    fn end_as(&self, g: &mut Core, phase: Phase, message: String) {
        g.phase = phase;
        g.message = message.clone();
        Self::log_to(g, "state", message);
    }

    /// The station to zero and closed, out of the lock.
    fn zero_station<'a>(&'a self, mut g: MutexGuard<'a, Core>) -> MutexGuard<'a, Core> {
        let open = g.station.as_ref().is_some_and(EngineStation::is_open);
        if !open {
            return g;
        }
        let mut st = g.station.take().expect("the station is here when open");
        drop(g);
        let r = st.zero();
        let mut g = self.core();
        g.station = Some(st);
        if let Err(e) = r {
            Self::log_to(&mut g, "station", format!("the station's stop: {e}"));
        }
        g
    }

    fn work(self: Arc<Self>) {
        loop {
            let mut g = self.core();
            if g.phase.is_over() {
                break;
            }
            let stopping = self.flags.stopping();
            let waiting = g.session.as_ref().map(Session::waiting);
            match (stopping, waiting) {
                (Some(why), _) => {
                    let mut g = self.zero_station(g);
                    let phase = if why == "aborted" {
                        Phase::Aborted
                    } else {
                        Phase::Stopped
                    };
                    let text = if phase == Phase::Aborted {
                        "aborted: the station took its emergency stop; no record was written"
                    } else {
                        "stopped: the station went to zero; no record was written"
                    };
                    self.end_as(&mut g, phase, text.into());
                    drop(g);
                    (self.notify)();
                    break;
                }
                (None, Some(Waiting::Nothing)) => {
                    let mut session = g.session.take().expect("the session is here");
                    let mut station = g.station.take().expect("the station is here");
                    let mut meter = g.meter.take().expect("the meter is here");
                    g.phase = Phase::Measuring;
                    g.version += 1;
                    drop(g);
                    (self.notify)();
                    let r = session.run_next(&mut station, &mut meter);
                    let mut g = self.core();
                    g.session = Some(session);
                    g.station = Some(station);
                    g.meter = Some(meter);
                    g.phase = Phase::Running;
                    match r {
                        Ok(p) => Self::log_to(
                            &mut g,
                            "step",
                            format!("step {} of {} measured ({} points)", p.step, p.of, p.points),
                        ),
                        Err(e) if self.flags.stopping().is_some() => {
                            Self::log_to(&mut g, "step", format!("the step ended: {e}"))
                        }
                        Err(e) => Self::log_to(
                            &mut g,
                            "step_failed",
                            format!(
                                "the step failed: {e}. The drive is at zero; the procedure goes \
                                 back to the start of its group and waits on the \
                                 acknowledgment again."
                            ),
                        ),
                    }
                    drop(g);
                    (self.notify)();
                }
                (None, Some(Waiting::Finished)) => {
                    let mut g = self.zero_station(g);
                    match self.finish(&mut g) {
                        Ok(msg) => self.end_as(&mut g, Phase::Finished, msg),
                        Err(e) => self.end_as(
                            &mut g,
                            Phase::Failed,
                            format!("the procedure finished but its record was not written: {e}"),
                        ),
                    }
                    drop(g);
                    (self.notify)();
                    break;
                }
                (None, Some(_)) => {
                    // A person's turn: nothing driven while they act.
                    let g = self.zero_station(g);
                    let (_g, _) = self
                        .cv
                        .wait_timeout(g, IDLE)
                        .unwrap_or_else(|p| p.into_inner());
                }
                (None, None) => {
                    let (_g, _) = self
                        .cv
                        .wait_timeout(g, IDLE)
                        .unwrap_or_else(|p| p.into_inner());
                }
            }
        }
    }

    /// Writes the record of a calibration or a verification; a quick check writes
    /// none.
    fn finish(&self, g: &mut Core) -> Result<String, String> {
        let s = g.session.as_ref().ok_or("the session is not here")?;
        let pass = hertzforge_calibration::procedure::all_pass(s.points());
        if self.mode == Mode::QuickCheck {
            g.record = None;
            return Ok(format!(
                "finished: quick check, {} points, {}; no record (a quick check is an \
                 indication only)",
                s.points().len(),
                if pass {
                    "all within tolerance"
                } else {
                    "some outside tolerance"
                }
            ));
        }
        let written_at = now();
        let date = Date::parse(&written_at[..10])?;
        let prefix = if self.mode == Mode::Calibrate {
            "CAL"
        } else {
            "VER"
        };
        let record_id = format!(
            "{prefix}-{}-{}",
            written_at[..10].replace('-', ""),
            written_at[11..19].replace(':', "")
        );
        let p = &self.parts;
        let record = s.record(RecordMeta {
            record_id: record_id.clone(),
            date,
            written_at,
            operator: p.operator.clone(),
            ambient_c: p.ambient_c,
            warm_up_min: p.warm_up_min,
            software: p.software.clone(),
            station: p.station.clone(),
            reference: p.reference.clone(),
            interval_days: p.interval_days,
        })?;
        std::fs::create_dir_all(&p.dir)
            .map_err(|e| format!("the record's folder {}: {e}", p.dir.display()))?;
        let stored = store::write_new(&p.dir, &record)?;
        g.record = Some(json!({
            "record_id": record_id,
            "path": stored.path.display().to_string(),
            "sha256": stored.sha256,
            "passed": record.passed(),
            "due_on": record.due_on.map(|d| d.to_string()),
        }));
        Ok(format!(
            "finished: {} record {record_id} written ({})",
            if self.mode == Mode::Calibrate {
                "calibration"
            } else {
                "verification"
            },
            if record.passed() {
                "passed"
            } else {
                "did not pass"
            }
        ))
    }
}

impl Drop for CalibrationRun {
    fn drop(&mut self) {
        self.flags.stop.store(true, Ordering::Release);
    }
}
