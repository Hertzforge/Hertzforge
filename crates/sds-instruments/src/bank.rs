//! The station's instruments at work: one thread per instrument, its stream kept
//! for conditions, its limits checked on every sample, and every call bounded.
//!
//! Each instrument's thread takes a sample every `period_s` (stamped with the
//! station's clock when it was taken) and carries out actions in the order they come.
//! A sample is kept in the instrument's history, handed to [`Hooks::on_sample`] (the
//! run folder's stream) and checked against the instrument's limits: a reading beyond
//! one is handed to [`Hooks::on_limit`] once, when it first crosses, and again only
//! after a reading back within it. The hooks run on the instrument's thread and must
//! not wait.
//!
//! A limit nobody can read is not a limit: when an instrument with limits gives no
//! value for one of them [`FAULTS_TO_TRIP`] samples in a row, or no sample at all
//! for [`Info::silent_s`], that too is handed to [`Hooks::on_limit`] (`unreadable`),
//! once, until every limited reading is read again; the entry's `on_fault` says
//! whether it stops a run (the default) or only warns.
//!
//! A caller never waits longer than the instrument's `timeout_s` (twice it for an
//! action, which may wait behind a sample): a driver that hangs times out its own
//! callers, and nothing else.

use crate::list::OnFault;
use crate::{station_now, CommandSpec, Condition, Error, Instrument, Limit, ReadingSpec};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, VecDeque};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, SyncSender, TrySendError};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// The most samples an instrument's history keeps.
const HISTORY: usize = 20_000;
/// The actions that may wait for an instrument's thread.
const QUEUE: usize = 8;
/// Samples in a row without a value for a limited reading before the limit is
/// called unreadable.
pub const FAULTS_TO_TRIP: u32 = 3;

/// One sample of an instrument's stream.
#[derive(Debug, Clone, PartialEq)]
pub struct Sample {
    /// When it was taken, on the station's clock (Unix seconds).
    pub at_unix: f64,
    pub readings: Vec<(String, f64)>,
    /// Why the instrument could not be read (no readings then).
    pub fault: Option<String>,
}

impl Sample {
    pub fn value(&self, name: &str) -> Option<f64> {
        self.readings
            .iter()
            .find(|(n, _)| n == name)
            .map(|(_, v)| *v)
    }

    /// The sample as a stream file's line: `{"at_unix", "readings"}` or
    /// `{"at_unix", "fault"}`.
    pub fn to_json(&self) -> Value {
        match &self.fault {
            Some(f) => json!({"at_unix": self.at_unix, "fault": f}),
            None => {
                let r: Map<String, Value> = self
                    .readings
                    .iter()
                    .map(|(n, v)| (n.clone(), json!(v)))
                    .collect();
                json!({"at_unix": self.at_unix, "readings": r})
            }
        }
    }
}

/// A reading beyond a limit, or a limit that cannot be read.
#[derive(Debug, Clone, PartialEq)]
pub struct LimitTrip {
    pub instrument: String,
    pub limit: Limit,
    /// The reading beyond the limit; `None` when it could not be read.
    pub value: Option<f64>,
    pub at_unix: f64,
    /// Why the limit could not be read; `None` for a reading beyond it.
    pub unreadable: Option<String>,
    /// Whether a run is to be stopped: always for a reading beyond a limit; for an
    /// unreadable one, as the entry's `on_fault` says.
    pub stop: bool,
}

impl LimitTrip {
    pub fn words(&self) -> String {
        match (&self.unreadable, self.value) {
            (Some(why), _) => format!(
                "{}: the limit on {} ({} {}) cannot be read: {why}",
                self.instrument,
                self.limit.reading,
                self.limit.side.name(),
                self.limit.bound
            ),
            (None, v) => format!(
                "{}: {} read {} ({} the limit {})",
                self.instrument,
                self.limit.reading,
                v.unwrap_or(f64::NAN),
                self.limit.side.name(),
                self.limit.bound
            ),
        }
    }

    pub fn to_json(&self) -> Value {
        json!({"instrument": self.instrument, "reading": self.limit.reading,
               "value": self.value, "side": self.limit.side.name(),
               "bound": self.limit.bound, "at_unix": self.at_unix,
               "unreadable": self.unreadable})
    }
}

type SampleHook = Arc<dyn Fn(&Info, &Sample) + Send + Sync>;
type LimitHook = Arc<dyn Fn(LimitTrip) + Send + Sync>;

/// What the bank tells its owner. Both run on the instrument's thread; neither may wait.
#[derive(Clone, Default)]
pub struct Hooks {
    pub on_sample: Option<SampleHook>,
    pub on_limit: Option<LimitHook>,
}

/// An instrument as the station has it.
#[derive(Debug, Clone, PartialEq)]
pub struct Info {
    pub name: String,
    pub driver: String,
    pub title: Option<String>,
    pub commands: Vec<CommandSpec>,
    pub readings: Vec<ReadingSpec>,
    pub limits: Vec<Limit>,
    pub period_s: f64,
    pub timeout_s: f64,
    pub on_fault: OnFault,
}

impl Info {
    pub fn to_json(&self) -> Value {
        json!({
            "name": self.name,
            "driver": self.driver,
            "title": self.title,
            "commands": self.commands.iter().map(CommandSpec::to_json).collect::<Vec<_>>(),
            "readings": self.readings.iter()
                .map(|r| json!({"name": r.name, "unit": r.unit})).collect::<Vec<_>>(),
            "limits": self.limits.iter().map(Limit::to_json).collect::<Vec<_>>(),
            "period_s": self.period_s,
            "timeout_s": self.timeout_s,
            "on_fault": self.on_fault.name(),
        })
    }

    /// How old the latest sample may be for a condition to be judged on it.
    pub fn stale_s(&self) -> f64 {
        (3.0 * self.period_s).max(self.timeout_s + self.period_s)
    }

    /// How long the instrument may give no sample at all before its limits are
    /// called unreadable: an action and a read may each take `timeout_s` between
    /// two samples.
    pub fn silent_s(&self) -> f64 {
        3.0 * self.period_s + 2.0 * self.timeout_s
    }
}

type Reply = mpsc::Sender<Result<Value, Error>>;

struct Job {
    command: String,
    args: Map<String, Value>,
    reply: Reply,
}

struct Unit {
    info: Info,
    jobs: SyncSender<Job>,
    history: Arc<Mutex<VecDeque<Sample>>>,
}

/// An instrument with limits as the watch sees it; `unreadable` is set while its
/// limits are called unreadable (shared with its thread, so either says so once).
struct Watched {
    info: Info,
    history: Arc<Mutex<VecDeque<Sample>>>,
    unreadable: Arc<AtomicBool>,
}

/// The station's instruments, each on its own thread.
pub struct Bank {
    units: BTreeMap<String, Unit>,
    /// Instruments of the list that could not be started: (name, why).
    problems: Vec<(String, String)>,
    /// Ends the watch over limited instruments.
    closed: Arc<AtomicBool>,
}

impl Drop for Bank {
    fn drop(&mut self) {
        self.closed.store(true, Ordering::Relaxed);
    }
}

impl Bank {
    /// Start every instrument: `built` are the station list's entries with their
    /// drivers, or why a driver could not be made (that instrument is left out and
    /// listed in [`Bank::problems`]).
    pub fn start(built: Vec<crate::list::Built>, hooks: Hooks) -> Bank {
        let mut units = BTreeMap::new();
        let mut problems = Vec::new();
        let mut watched = Vec::new();
        for (entry, driver) in built {
            let inst = match driver {
                Ok(i) => i,
                Err(e) => {
                    problems.push((entry.name.clone(), e.to_string()));
                    continue;
                }
            };
            let mut limits = inst.limits();
            limits.extend(entry.limits.iter().cloned());
            let info = Info {
                name: entry.name.clone(),
                driver: inst.driver().to_owned(),
                title: entry.title.clone(),
                commands: inst.commands(),
                readings: inst.readings(),
                limits,
                period_s: entry.period_s,
                timeout_s: entry.timeout_s,
                on_fault: entry.on_fault,
            };
            let unreadable = Arc::new(AtomicBool::new(false));
            let (jobs, rx) = mpsc::sync_channel::<Job>(QUEUE);
            let history = Arc::new(Mutex::new(VecDeque::new()));
            let worker = Worker {
                inst,
                info: info.clone(),
                history: history.clone(),
                hooks: hooks.clone(),
                tripped: vec![false; info.limits.len()],
                unreadable: unreadable.clone(),
                faults: 0,
            };
            let spawned = std::thread::Builder::new()
                .name(format!("instrument-{}", entry.name))
                .spawn(move || worker.run(rx));
            if let Err(e) = spawned {
                problems.push((
                    entry.name.clone(),
                    format!("its thread could not start: {e}"),
                ));
                continue;
            }
            if !info.limits.is_empty() {
                watched.push(Watched {
                    info: info.clone(),
                    history: history.clone(),
                    unreadable,
                });
            }
            units.insert(
                entry.name.clone(),
                Unit {
                    info,
                    jobs,
                    history,
                },
            );
        }
        let closed = Arc::new(AtomicBool::new(false));
        if let (false, Some(hook)) = (watched.is_empty(), hooks.on_limit.clone()) {
            let c = closed.clone();
            let spawned = std::thread::Builder::new()
                .name("instrument-watch".into())
                .spawn(move || watch(watched, hook, c));
            if let Err(e) = spawned {
                // Without its watch a silent instrument's limits would go unnoticed.
                problems.push((
                    String::new(),
                    format!("the watch over limited instruments could not start: {e}"),
                ));
            }
        }
        Bank {
            units,
            problems,
            closed,
        }
    }

    pub fn has(&self, name: &str) -> bool {
        self.units.contains_key(name)
    }

    pub fn info(&self, name: &str) -> Option<&Info> {
        self.units.get(name).map(|u| &u.info)
    }

    /// Every instrument, by name.
    pub fn list(&self) -> Vec<&Info> {
        self.units.values().map(|u| &u.info).collect()
    }

    pub fn problems(&self) -> &[(String, String)] {
        &self.problems
    }

    fn unit(&self, name: &str) -> Result<&Unit, Error> {
        self.units
            .get(name)
            .ok_or_else(|| Error::BadCommand(format!("The station has no instrument \"{name}\".")))
    }

    /// The latest sample, if one has been taken.
    pub fn latest(&self, name: &str) -> Result<Option<Sample>, Error> {
        let u = self.unit(name)?;
        let h = u.history.lock().unwrap_or_else(|p| p.into_inner());
        Ok(h.back().cloned())
    }

    /// Carry out `command` with `args` (checked against the command first). Waits
    /// for the instrument's thread at most twice its timeout.
    pub fn action(&self, name: &str, command: &str, args: &Value) -> Result<Value, Error> {
        let u = self.unit(name)?;
        let spec = u
            .info
            .commands
            .iter()
            .find(|c| c.name == command)
            .ok_or_else(|| Error::BadCommand(format!("{name} has no command \"{command}\".")))?;
        let args = spec.check(args)?;
        let (reply, answer) = mpsc::channel();
        let job = Job {
            command: command.to_owned(),
            args,
            reply,
        };
        match u.jobs.try_send(job) {
            Ok(()) => {}
            Err(TrySendError::Full(_)) => {
                return Err(Error::Busy(format!(
                    "{name} is still working through earlier commands."
                )))
            }
            Err(TrySendError::Disconnected(_)) => {
                return Err(Error::Io(format!("{name}'s thread has ended.")))
            }
        }
        let wait = Duration::from_secs_f64(2.0 * u.info.timeout_s);
        match answer.recv_timeout(wait) {
            Ok(r) => r,
            Err(RecvTimeoutError::Timeout) => Err(Error::Timeout(format!(
                "{name} did not answer {command} within {} s.",
                2.0 * u.info.timeout_s
            ))),
            Err(RecvTimeoutError::Disconnected) => Err(Error::Io(format!(
                "{name}'s thread ended during {command}."
            ))),
        }
    }

    /// Whether `condition` holds now, over the instrument's stream. Never waits for
    /// the instrument.
    pub fn holds(&self, name: &str, condition: &Condition) -> Result<bool, Error> {
        let u = self.unit(name)?;
        if !u.info.readings.iter().any(|r| r.name == condition.reading) {
            return Err(Error::BadCommand(format!(
                "{name} gives no reading \"{}\".",
                condition.reading
            )));
        }
        let h = u.history.lock().unwrap_or_else(|p| p.into_inner());
        condition.holds(h.iter(), station_now(), u.info.stale_s())
    }

    /// Wait until `condition` holds, checking every `poll`, at most `timeout`.
    pub fn wait(
        &self,
        name: &str,
        condition: &Condition,
        timeout: Duration,
        poll: Duration,
    ) -> Result<(), Error> {
        let until = Instant::now() + timeout;
        loop {
            // A reading not yet taken is not a failure while time remains.
            match self.holds(name, condition) {
                Ok(true) => return Ok(()),
                Ok(false) | Err(Error::Timeout(_)) => {}
                Err(e) => return Err(e),
            }
            if Instant::now() >= until {
                return Err(Error::Timeout(format!(
                    "{name}: the condition did not hold within {} s",
                    timeout.as_secs_f64()
                )));
            }
            std::thread::sleep(poll);
        }
    }
}

/// Every limited instrument that has given no sample for its `silent_s` has its
/// limits called unreadable, once: its thread may be stuck in a driver.
fn watch(watched: Vec<Watched>, hook: LimitHook, closed: Arc<AtomicBool>) {
    let started = station_now();
    let tick = watched
        .iter()
        .map(|w| w.info.period_s / 2.0)
        .fold(1.0_f64, f64::min)
        .max(0.05);
    while !closed.load(Ordering::Relaxed) {
        std::thread::sleep(Duration::from_secs_f64(tick));
        let now = station_now();
        for w in &watched {
            let last = {
                let h = w.history.lock().unwrap_or_else(|p| p.into_inner());
                h.back().map_or(started, |s| s.at_unix)
            };
            let silent = now - last;
            if silent > w.info.silent_s() && !w.unreadable.swap(true, Ordering::SeqCst) {
                hook(LimitTrip {
                    instrument: w.info.name.clone(),
                    limit: w.info.limits[0].clone(),
                    value: None,
                    at_unix: now,
                    unreadable: Some(format!("no sample for {silent:.1} s")),
                    stop: w.info.on_fault == OnFault::Stop,
                });
            }
        }
    }
}

struct Worker {
    inst: Box<dyn Instrument>,
    info: Info,
    history: Arc<Mutex<VecDeque<Sample>>>,
    hooks: Hooks,
    tripped: Vec<bool>,
    /// Set while the limits are called unreadable (shared with the watch).
    unreadable: Arc<AtomicBool>,
    /// Samples in a row without a value for some limited reading.
    faults: u32,
}

impl Worker {
    fn run(mut self, jobs: Receiver<Job>) {
        let period = Duration::from_secs_f64(self.info.period_s);
        let mut next = Instant::now();
        loop {
            // A sample that is due comes before the next action, so a queue of
            // actions never starves the stream (and the limits).
            if Instant::now() >= next {
                self.sample();
                next += period;
                let now = Instant::now();
                if next < now {
                    next = now + period;
                }
                continue;
            }
            let wait = next.saturating_duration_since(Instant::now());
            match jobs.recv_timeout(wait) {
                Ok(job) => {
                    let r = self.inst.action(&job.command, &job.args);
                    let _ = job.reply.send(r);
                }
                Err(RecvTimeoutError::Timeout) => {}
                Err(RecvTimeoutError::Disconnected) => return,
            }
        }
    }

    fn sample(&mut self) {
        let read = self.inst.read();
        let at_unix = station_now();
        let s = match read {
            Ok(readings) => Sample {
                at_unix,
                readings,
                fault: None,
            },
            Err(e) => Sample {
                at_unix,
                readings: Vec::new(),
                fault: Some(e.to_string()),
            },
        };
        {
            let mut h = self.history.lock().unwrap_or_else(|p| p.into_inner());
            if h.len() >= HISTORY {
                h.pop_front();
            }
            h.push_back(s.clone());
        }
        if let Some(f) = &self.hooks.on_sample {
            f(&self.info, &s);
        }
        let mut unread: Option<&Limit> = None;
        for (k, limit) in self.info.limits.iter().enumerate() {
            let Some(v) = s.value(&limit.reading) else {
                unread.get_or_insert(limit);
                continue;
            };
            let beyond = limit.breached_by(v);
            if beyond && !self.tripped[k] {
                if let Some(f) = &self.hooks.on_limit {
                    f(LimitTrip {
                        instrument: self.info.name.clone(),
                        limit: limit.clone(),
                        value: Some(v),
                        at_unix,
                        unreadable: None,
                        stop: true,
                    });
                }
            }
            self.tripped[k] = beyond;
        }
        match unread {
            None => {
                self.faults = 0;
                self.unreadable.store(false, Ordering::SeqCst);
            }
            Some(limit) => {
                self.faults += 1;
                if self.faults >= FAULTS_TO_TRIP && !self.unreadable.swap(true, Ordering::SeqCst) {
                    let why = match &s.fault {
                        Some(f) => format!("{} samples in a row failed: {f}", self.faults),
                        None => format!(
                            "{} samples in a row did not give {}",
                            self.faults, limit.reading
                        ),
                    };
                    if let Some(f) = &self.hooks.on_limit {
                        f(LimitTrip {
                            instrument: self.info.name.clone(),
                            limit: limit.clone(),
                            value: None,
                            at_unix,
                            unreadable: Some(why),
                            stop: self.info.on_fault == OnFault::Stop,
                        });
                    }
                }
            }
        }
    }
}
