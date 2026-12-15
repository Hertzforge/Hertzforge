//! The station's external instruments (schema/PROTOCOL.md, "Instruments";
//! `sds-instruments`): read from the instrument list in the data folder when the
//! service starts, never from the protocol.
//!
//! - `instrument.list` and `instrument.read` (read) show the instruments and each
//!   one's latest sample; `instrument.action` (run) sends one a command: an agent
//!   needs the seat at Run level (the seat's gate), a person must hold the seat.
//! - A sequence's `wait_for` and `action` steps and its instrument hooks are carried
//!   out by the same instruments ([`BankProvider`]).
//! - Every sample goes into each open run record's folder
//!   (`instruments/<name>.jsonl`, `crate::record::InstrumentStreams`).
//! - A reading beyond a limit asks for the service's safe stop of every live run,
//!   the stop the orphan clock takes, sent by [`crate::session::LIMIT_BY`]. So does a
//!   limit that cannot be read (its instrument faulting or silent), unless the
//!   station list says `on_fault: "warn"`: a limit nobody can read is not a limit.
//!
//! - No run is armed or started while a limit stands tripped or unreadable, a
//!   limited instrument has not been read yet, or a limit the station list declares
//!   is not live (its instrument could not start, or the list itself cannot be
//!   used): `instrument_limit` and `instrument_limits_not_live`. Should a run be
//!   live while a trip stands all the same, the same safe stop ends it.
//!
//! Instruments are never in the control loop: each runs on a thread of its own, its
//! I/O bounded by its timeout; a call here waits for one on a blocking thread, never
//! on the service's lock, and a limit's stop is a task of its own.

use super::seat_methods::{agent_name, note_live};
use super::{Conn, Service};
use crate::protocol::{ErrorCode, MethodError};
use crate::sequence::{Answer, InstrumentProvider};
use sds_instruments::{list, Bank, Condition, Hold, Hooks, LimitTrip};
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Weak};
use std::time::Duration;

/// How often a standing trip is checked against the live runs.
const ENFORCE_EVERY: Duration = Duration::from_millis(200);

/// Whether `method` arms or starts a run, which the instruments' gate holds.
pub(crate) fn arms_a_run(method: &str) -> bool {
    method.ends_with(".arm") || method.ends_with(".start") || method.ends_with(".drive_start")
}

fn refused(reason: &'static str, message: String, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

/// The instruments the service started with.
pub(crate) struct Station {
    file: PathBuf,
    bank: Option<Arc<Bank>>,
    /// Why the list, or an instrument on it, is not in use: `{"instrument", "message"}`.
    problems: Vec<Value>,
    /// Of those, the ones that leave a limit not live, so no run is armed:
    /// `{"instrument", "message"}` (`instrument` null for the list as a whole).
    unenforced: Vec<Value>,
    /// Set once the limit's safe stop has been asked of the live runs; cleared when
    /// none is live.
    stop_sent: AtomicBool,
}

/// A sequence's instrument steps, carried out by the station's instruments.
pub struct BankProvider(pub Arc<Bank>);

impl InstrumentProvider for BankProvider {
    fn knows(&self, name: &str) -> bool {
        self.0.has(name)
    }

    fn action<'a>(
        &'a self,
        instrument: &'a str,
        command: &'a str,
        args: &'a Value,
    ) -> Answer<'a, Value> {
        let (bank, i, c, a) = (
            self.0.clone(),
            instrument.to_owned(),
            command.to_owned(),
            args.clone(),
        );
        Box::pin(async move {
            tokio::task::spawn_blocking(move || bank.action(&i, &c, &a))
                .await
                .map_err(|e| e.to_string())?
                .map_err(|e| e.to_string())
        })
    }

    /// A reading not yet taken, or too old to judge, is "not yet": the step's own
    /// timeout decides. A failed instrument or a reading it does not give fails it.
    fn condition<'a>(&'a self, instrument: &'a str, condition: &'a Value) -> Answer<'a, bool> {
        let r = Condition::parse(condition).and_then(|c| self.0.holds(instrument, &c));
        Box::pin(async move {
            match r {
                Ok(b) => Ok(b),
                Err(sds_instruments::Error::Timeout(_)) => Ok(false),
                Err(e) => Err(e.to_string()),
            }
        })
    }

    /// The condition's form, and a reading the instrument gives.
    fn check_condition(&self, instrument: &str, condition: &Value) -> Result<(), String> {
        let c = Condition::parse(condition).map_err(|e| e.to_string())?;
        let info = self
            .0
            .info(instrument)
            .ok_or("the station has no such instrument")?;
        if !info.readings.iter().any(|r| r.name == c.reading) {
            return Err(format!(
                "{instrument} gives no reading \"{}\" (it gives {})",
                c.reading,
                info.readings
                    .iter()
                    .map(|r| r.name.as_str())
                    .collect::<Vec<_>>()
                    .join(", ")
            ));
        }
        Ok(())
    }

    /// The command, and its arguments as the instrument would check them when sent.
    fn check_action(&self, instrument: &str, command: &str, args: &Value) -> Result<(), String> {
        let info = self
            .0
            .info(instrument)
            .ok_or("the station has no such instrument")?;
        let spec = info
            .commands
            .iter()
            .find(|c| c.name == command)
            .ok_or_else(|| {
                format!(
                    "{instrument} has no command \"{command}\" (it has {})",
                    info.commands
                        .iter()
                        .map(|c| c.name.as_str())
                        .collect::<Vec<_>>()
                        .join(", ")
                )
            })?;
        spec.check(args).map(|_| ()).map_err(|e| e.to_string())
    }
}

impl Service {
    /// Read the station's instrument list (`instruments.json` in the data folder) and
    /// start its instruments, once; the sequence runner then has them as its
    /// instrument provider. `Ok` with how many started (0 when the station has no
    /// list); `Err` with why the list is not used, which `instrument.list` also says.
    /// The service's binary calls this as it starts; a test calls it after writing a
    /// list into its data folder.
    pub fn start_instruments(self: &Arc<Self>) -> Result<usize, String> {
        let file = list::path(&self.opts.data_root);
        let mut station = Station {
            file: file.clone(),
            bank: None,
            problems: Vec::new(),
            unenforced: Vec::new(),
            stop_sent: AtomicBool::new(false),
        };
        let r = self.make_bank(&mut station);
        if self.instruments.set(station).is_err() {
            return Err("the instruments have already been started".into());
        }
        r
    }

    fn make_bank(self: &Arc<Self>, station: &mut Station) -> Result<usize, String> {
        let entries = match list::read(&self.opts.data_root) {
            Ok(None) => return Ok(0),
            Ok(Some(e)) => e,
            Err(why) => {
                // Whatever limits it declares cannot be known: fail closed.
                let p = json!({"instrument": Value::Null, "message": why});
                station.problems.push(p.clone());
                station.unenforced.push(p);
                return Err(why);
            }
        };
        let limited = entries.iter().any(|e| !e.limits.is_empty());
        let runtime = tokio::runtime::Handle::try_current().ok();
        if limited && runtime.is_none() {
            let why = "the instruments have limits and the service has no runtime to stop a \
                       run with; none is started"
                .to_owned();
            let p = json!({"instrument": Value::Null, "message": why});
            station.problems.push(p.clone());
            station.unenforced.push(p);
            return Err(why);
        }
        let streams = self.opts.record.instruments.clone();
        let weak: Weak<Service> = Arc::downgrade(self);
        let enforcer = (weak.clone(), runtime.clone());
        let hooks = Hooks {
            on_sample: Some(Arc::new(move |info, sample| {
                if streams.open_records() > 0 {
                    let d = Arc::new(json!({
                        "driver": info.driver,
                        "title": info.title,
                        "readings": info.readings.iter()
                            .map(|r| json!({"name": r.name, "unit": r.unit}))
                            .collect::<Vec<_>>(),
                        "period_s": info.period_s,
                    }));
                    streams.sample(&info.name, &d, &sample.to_json());
                }
            })),
            on_limit: runtime.map(|rt| {
                Arc::new(move |trip: LimitTrip| {
                    let weak = weak.clone();
                    rt.spawn(async move {
                        if let Some(svc) = weak.upgrade() {
                            svc.instrument_limit(trip).await;
                        }
                    });
                }) as Arc<dyn Fn(LimitTrip) + Send + Sync>
            }),
        };
        let bank = Arc::new(Bank::start(list::build_all(entries), hooks));
        for (name, why) in bank.problems() {
            let name = Some(name).filter(|n| !n.is_empty());
            station
                .problems
                .push(json!({"instrument": name, "message": why}));
        }
        for (name, why) in bank.unenforced() {
            let name = Some(name).filter(|n| !n.is_empty());
            station
                .unenforced
                .push(json!({"instrument": name, "message": why}));
        }
        // A trip that stands stops a run that becomes live after its edge.
        if let (true, (weak, Some(rt))) = (limited, enforcer) {
            rt.spawn(async move {
                loop {
                    tokio::time::sleep(ENFORCE_EVERY).await;
                    let Some(svc) = weak.upgrade() else { return };
                    svc.enforce_standing_trip().await;
                }
            });
        }
        let n = bank.list().len();
        {
            let mut p = match self.sequence_providers.write() {
                Ok(p) => p,
                Err(p) => p.into_inner(),
            };
            p.instruments = Some(Arc::new(BankProvider(bank.clone())));
        }
        station.bank = Some(bank);
        Ok(n)
    }

    /// Refuse to arm or start a run while the instruments' limits do not allow it.
    pub(super) fn instrument_gate(&self) -> Result<(), MethodError> {
        let Some(station) = self.instruments.get() else {
            return Ok(());
        };
        if self.instrument_gate_off.load(Ordering::SeqCst) {
            return Ok(());
        }
        let mut not_live = station.unenforced.clone();
        let mut tripped = Vec::new();
        for h in station
            .bank
            .as_ref()
            .map(|b| b.holds_runs())
            .unwrap_or_default()
        {
            match h {
                Hold::Tripped(t) => tripped.push(t),
                Hold::NotYetRead(n) => not_live.push(json!({"instrument": n,
                    "message": "it has not been read yet, so its limits are not live"})),
            }
        }
        if let Some(t) = tripped.first() {
            return Err(refused(
                "instrument_limit",
                format!(
                    "No run is armed or started while an instrument limit stands: {}.",
                    t.words()
                ),
                json!({"limits": tripped.iter().map(LimitTrip::to_json).collect::<Vec<_>>()}),
            ));
        }
        if let Some(p) = not_live.first() {
            let who = p["instrument"]
                .as_str()
                .map_or("the station's instrument list".to_owned(), str::to_owned);
            return Err(refused(
                "instrument_limits_not_live",
                format!(
                    "No run is armed or started while a limit the station lists is not live: \
                     {who}: {}",
                    p["message"].as_str().unwrap_or("")
                ),
                json!({"problems": not_live}),
            ));
        }
        Ok(())
    }

    /// A test of what stands behind the arm gate turns it off.
    #[doc(hidden)]
    pub fn set_instrument_gate_for_tests(&self, on: bool) {
        self.instrument_gate_off.store(!on, Ordering::SeqCst);
    }

    /// A trip that stands while a run is live, and whose stop has not been asked of
    /// it, stops it.
    async fn enforce_standing_trip(&self) {
        let Some(station) = self.instruments.get() else {
            return;
        };
        let Some(bank) = station.bank.as_ref() else {
            return;
        };
        let live = self.inner.lock().await.any_live();
        if !live {
            station.stop_sent.store(false, Ordering::SeqCst);
            return;
        }
        if station.stop_sent.load(Ordering::SeqCst) {
            return;
        }
        let standing = bank.holds_runs().into_iter().find_map(|h| match h {
            Hold::Tripped(t) if t.stop => Some(t),
            _ => None,
        });
        if let Some(t) = standing {
            self.instrument_limit(t).await;
        }
    }

    pub(super) fn bank(&self) -> Option<Arc<Bank>> {
        self.instruments.get().and_then(|s| s.bank.clone())
    }

    /// A reading crossed a limit, or a limit cannot be read: say so, note it in every
    /// live run's log, and (unless the instrument only warns of an unreadable limit)
    /// stop every live run with the safe stop.
    async fn instrument_limit(&self, trip: LimitTrip) {
        let by = crate::session::LIMIT_BY;
        let inner = self.inner.lock().await;
        let live = inner.any_live();
        let stopping = live && trip.stop;
        let mut event = trip.to_json();
        event["stopping"] = json!(stopping);
        self.emit("instrument.limit", event);
        if !live {
            return;
        }
        let mut data = trip.to_json();
        data["action"] = json!("instrument_limit");
        data["stopping"] = json!(stopping);
        data["by"] = json!(by);
        let then = if stopping {
            "the run is stopped"
        } else {
            "a warning only (on_fault warn)"
        };
        note_live(
            &inner,
            format!("instrument limit: {}; {then}", trip.words()),
            data,
        );
        if stopping {
            if let Some(s) = self.instruments.get() {
                s.stop_sent.store(true, Ordering::SeqCst);
            }
            self.safe_stop_all(inner, by).await;
        }
    }

    /// `instrument.list {}`.
    pub(super) fn instrument_list(&self) -> Value {
        let file = list::path(&self.opts.data_root);
        let Some(station) = self.instruments.get() else {
            return json!({"file": file.display().to_string(), "instruments": [],
                          "problems": []});
        };
        let instruments: Vec<Value> = station
            .bank
            .as_ref()
            .map(|b| {
                b.list()
                    .into_iter()
                    .map(|i| {
                        let mut v = i.to_json();
                        v["latest"] = latest_json(b, &i.name);
                        v
                    })
                    .collect()
            })
            .unwrap_or_default();
        json!({"file": station.file.display().to_string(), "instruments": instruments,
               "problems": station.problems})
    }

    fn known(&self, params: &Map<String, Value>) -> Result<(Arc<Bank>, String), MethodError> {
        let name = params
            .get("instrument")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| MethodError::bad_params("instrument", "an instrument's name"))?;
        match self.bank() {
            Some(b) if b.has(name) => Ok((b, name.to_owned())),
            _ => Err(refused(
                "unknown_instrument",
                format!("The station has no instrument \"{name}\" (instrument.list)."),
                json!({"instrument": name}),
            )),
        }
    }

    /// `instrument.read {instrument}`: its latest sample, never a new read.
    pub(super) fn instrument_read(
        &self,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let (bank, name) = self.known(params)?;
        let mut v = latest_json(&bank, &name);
        if v.is_null() {
            v = json!({"at_unix": Value::Null, "age_s": Value::Null, "readings": Value::Null,
                       "fault": Value::Null});
        }
        v["instrument"] = json!(name);
        Ok(v)
    }

    /// `instrument.action {instrument, command, args}`.
    pub(super) async fn instrument_action(
        &self,
        conn: &Conn,
        params: &Map<String, Value>,
    ) -> Result<Value, MethodError> {
        let (bank, name) = self.known(params)?;
        let command = params
            .get("command")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| MethodError::bad_params("command", "the instrument's command"))?
            .to_owned();
        let args = params.get("args").cloned().unwrap_or(Value::Null);
        let by = {
            let inner = self.inner.lock().await;
            match &conn.agent {
                // The seat's gate let it through: it holds the seat at Run level.
                Some(c) => agent_name(c),
                None if inner.session.is_controller(conn.id) => {
                    inner.session.client_name(conn.id, &conn.peer)
                }
                None => {
                    return Err(refused(
                        "not_controller",
                        "A person commands an instrument while holding the seat.".into(),
                        json!({}),
                    ))
                }
            }
        };
        let (i, c, a) = (name.clone(), command.clone(), args.clone());
        let r = tokio::task::spawn_blocking(move || bank.action(&i, &c, &a))
            .await
            .map_err(|e| MethodError::internal(e.to_string()))?;
        let at_unix = sds_instruments::station_now();
        let answer = match r {
            Ok(a) => a,
            Err(e) => {
                let reason = match e {
                    sds_instruments::Error::BadCommand(_) => "bad_command",
                    _ => "instrument_failed",
                };
                return Err(refused(
                    reason,
                    format!("{name}: {command}: {e}"),
                    json!({"instrument": name, "command": command, "why": e.reason()}),
                ));
            }
        };
        {
            let inner = self.inner.lock().await;
            note_live(
                &inner,
                format!("{by}: {name} {command} answered {answer}"),
                json!({"action": "instrument_action", "instrument": name, "command": command,
                       "args": args, "answer": answer, "by": by}),
            );
        }
        Ok(
            json!({"instrument": name, "command": command, "answer": answer,
                  "at_unix": at_unix, "by": by}),
        )
    }
}

/// The latest sample in the protocol's form, or null.
fn latest_json(bank: &Bank, name: &str) -> Value {
    match bank.latest(name) {
        Ok(Some(s)) => {
            let mut v = s.to_json();
            v["age_s"] = json!((sds_instruments::station_now() - s.at_unix).max(0.0));
            if v.get("readings").is_none() {
                v["readings"] = Value::Null;
            }
            if v.get("fault").is_none() {
                v["fault"] = Value::Null;
            }
            v
        }
        _ => Value::Null,
    }
}
