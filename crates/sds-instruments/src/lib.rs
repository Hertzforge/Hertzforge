//! External instruments for a Hertzforge station: environmental chambers, secondary
//! data systems and other lab equipment a test series acts on or waits for
//! (schema/PROTOCOL.md, "Instruments").
//!
//! One plug-in interface, [`Instrument`], with four capabilities:
//!
//! - **Actions**: named commands with typed arguments ([`CommandSpec`],
//!   [`Instrument::action`]).
//! - **Streams**: readings ([`Instrument::read`]), sampled by the [`Bank`] on the
//!   instrument's own thread and stamped with the station's clock ([`Sample`]).
//! - **Conditions**: a reading within a band for a hold time ([`Condition`]), judged
//!   over the stream; the caller gives the timeout.
//! - **Limits**: a reading beyond a bound ([`Limit`], the driver's own from
//!   [`Instrument::limits`] and the station list's) asks for a safe stop through the
//!   bank's hook; the bank never stops anything itself.
//!
//! Instruments are never in the control loop. Each runs on a thread of its own, every
//! driver's I/O is bounded by a timeout, and every call into the bank is bounded too
//! (a driver that hangs makes its own calls time out, nothing else).
//!
//! Drivers: a simulated chamber ([`sim`]), SCPI over raw TCP, serial and USB
//! ([`scpi`], [`usbtmc`]), reference meters for station calibration ([`meter`]),
//! and VISA as a stub that says it is not available ([`visa`]). The station's
//! instrument list is a file in its data folder ([`list`]), read at the service's
//! start; it never comes from the protocol.

pub mod bank;
pub mod list;
pub mod meter;
pub mod scpi;
pub mod sim;
pub mod usbtmc;
pub mod visa;

pub use bank::{Bank, Hold, Hooks, Info, LimitTrip, Sample};

use serde_json::{Map, Value};
use std::fmt;

/// Why an instrument call failed.
#[derive(Debug, Clone, PartialEq)]
pub enum Error {
    /// No answer within the time allowed.
    Timeout(String),
    /// An answer that is not what was asked for.
    Malformed(String),
    /// The connection could not be made, or broke.
    Io(String),
    /// A command the instrument does not have, or arguments it does not take.
    BadCommand(String),
    /// The instrument says it failed.
    Failed(String),
    /// The driver cannot work on this station.
    NotAvailable(String),
    /// The instrument is still working through earlier calls.
    Busy(String),
}

impl Error {
    /// The error's reason, as the protocol names it.
    pub fn reason(&self) -> &'static str {
        match self {
            Error::Timeout(_) => "timeout",
            Error::Malformed(_) => "malformed_reply",
            Error::Io(_) => "io",
            Error::BadCommand(_) => "bad_command",
            Error::Failed(_) => "failed",
            Error::NotAvailable(_) => "not_available",
            Error::Busy(_) => "busy",
        }
    }

    pub fn message(&self) -> &str {
        match self {
            Error::Timeout(m)
            | Error::Malformed(m)
            | Error::Io(m)
            | Error::BadCommand(m)
            | Error::Failed(m)
            | Error::NotAvailable(m)
            | Error::Busy(m) => m,
        }
    }
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(self.message())
    }
}

impl std::error::Error for Error {}

/// The type of a command's argument.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ArgType {
    Number,
    Integer,
    Bool,
    Text,
}

impl ArgType {
    pub fn name(self) -> &'static str {
        match self {
            ArgType::Number => "number",
            ArgType::Integer => "integer",
            ArgType::Bool => "boolean",
            ArgType::Text => "string",
        }
    }

    pub fn from_name(s: &str) -> Option<ArgType> {
        [
            ArgType::Number,
            ArgType::Integer,
            ArgType::Bool,
            ArgType::Text,
        ]
        .into_iter()
        .find(|t| t.name() == s)
    }

    fn accepts(self, v: &Value) -> bool {
        match self {
            ArgType::Number => v.as_f64().is_some_and(f64::is_finite),
            ArgType::Integer => v.is_i64() || v.is_u64(),
            ArgType::Bool => v.is_boolean(),
            ArgType::Text => v.is_string(),
        }
    }
}

/// A command an instrument takes: its name and its arguments, each required, by type.
#[derive(Debug, Clone, PartialEq)]
pub struct CommandSpec {
    pub name: String,
    pub args: Vec<(String, ArgType)>,
    /// The bounds a number argument must keep, as the station list sets them:
    /// (argument, min, max).
    pub bounds: Vec<(String, Option<f64>, Option<f64>)>,
}

impl CommandSpec {
    pub fn new(name: &str, args: &[(&str, ArgType)]) -> CommandSpec {
        CommandSpec {
            name: name.to_owned(),
            args: args.iter().map(|(n, t)| ((*n).to_owned(), *t)).collect(),
            bounds: Vec::new(),
        }
    }

    /// `args` checked against the command: an object with every argument, each of
    /// its type, and nothing else (absent or null: no arguments).
    pub fn check(&self, args: &Value) -> Result<Map<String, Value>, Error> {
        let given = match args {
            Value::Null => Map::new(),
            Value::Object(m) => m.clone(),
            _ => {
                return Err(Error::BadCommand(format!(
                    "{}'s arguments are an object",
                    self.name
                )))
            }
        };
        for (name, ty) in &self.args {
            match given.get(name) {
                Some(v) if ty.accepts(v) => {}
                Some(v) => {
                    return Err(Error::BadCommand(format!(
                        "{}: \"{name}\" is a {}, not {v}",
                        self.name,
                        ty.name()
                    )))
                }
                None => {
                    return Err(Error::BadCommand(format!(
                        "{} needs \"{name}\" (a {})",
                        self.name,
                        ty.name()
                    )))
                }
            }
        }
        if let Some(extra) = given
            .keys()
            .find(|k| !self.args.iter().any(|(n, _)| n == *k))
        {
            return Err(Error::BadCommand(format!(
                "{} takes no argument \"{extra}\"",
                self.name
            )));
        }
        for (name, min, max) in &self.bounds {
            let Some(v) = given.get(name).and_then(Value::as_f64) else {
                continue;
            };
            let low = min.is_some_and(|m| v < m);
            let high = max.is_some_and(|m| v > m);
            if low || high {
                let range = match (min, max) {
                    (Some(a), Some(b)) => format!("{a} to {b}"),
                    (Some(a), None) => format!("at least {a}"),
                    (None, Some(b)) => format!("at most {b}"),
                    (None, None) => String::new(),
                };
                return Err(Error::BadCommand(format!(
                    "{}: \"{name}\" is {range} at this station, not {v}",
                    self.name
                )));
            }
        }
        Ok(given)
    }

    pub fn to_json(&self) -> Value {
        let args: Map<String, Value> = self
            .args
            .iter()
            .map(|(n, t)| (n.clone(), Value::from(t.name())))
            .collect();
        let bounds: Map<String, Value> = self
            .bounds
            .iter()
            .map(|(n, lo, hi)| (n.clone(), serde_json::json!({"min": lo, "max": hi})))
            .collect();
        serde_json::json!({"name": self.name, "args": args, "bounds": bounds})
    }
}

/// A reading an instrument gives: its name and unit.
#[derive(Debug, Clone, PartialEq)]
pub struct ReadingSpec {
    pub name: String,
    pub unit: String,
}

impl ReadingSpec {
    pub fn new(name: &str, unit: &str) -> ReadingSpec {
        ReadingSpec {
            name: name.to_owned(),
            unit: unit.to_owned(),
        }
    }
}

/// Which side of its bound a limit guards.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Side {
    Above,
    Below,
}

impl Side {
    pub fn name(self) -> &'static str {
        match self {
            Side::Above => "above",
            Side::Below => "below",
        }
    }
}

/// A reading beyond a bound: the instrument asks for a safe stop.
#[derive(Debug, Clone, PartialEq)]
pub struct Limit {
    pub reading: String,
    pub side: Side,
    pub bound: f64,
}

impl Limit {
    pub fn breached_by(&self, value: f64) -> bool {
        match self.side {
            Side::Above => value > self.bound,
            Side::Below => value < self.bound,
        }
    }

    pub fn to_json(&self) -> Value {
        serde_json::json!({"reading": self.reading, self.side.name(): self.bound})
    }
}

/// A reading within a band, held for a time: `{"reading", "target", "band",
/// "hold_s"}` (within `target` plus or minus `band`) or `{"reading", "min", "max",
/// "hold_s"}`. `hold_s` is 0 when absent: the latest reading alone decides.
#[derive(Debug, Clone, PartialEq)]
pub struct Condition {
    pub reading: String,
    pub low: f64,
    pub high: f64,
    pub hold_s: f64,
}

impl Condition {
    pub fn parse(v: &Value) -> Result<Condition, Error> {
        let bad = |why: &str| Error::BadCommand(format!("A condition {why}."));
        let o = v.as_object().ok_or_else(|| bad("is an object"))?;
        for k in o.keys() {
            if !["reading", "target", "band", "min", "max", "hold_s"].contains(&k.as_str()) {
                return Err(bad(&format!("has no member \"{k}\"")));
            }
        }
        let num = |k: &str| o.get(k).and_then(Value::as_f64).filter(|x| x.is_finite());
        let reading = o
            .get("reading")
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
            .ok_or_else(|| bad("names its \"reading\""))?
            .to_owned();
        let (low, high) = match (num("target"), num("band"), num("min"), num("max")) {
            (Some(t), Some(b), None, None) if b >= 0.0 => (t - b, t + b),
            (None, None, Some(lo), Some(hi)) if lo <= hi => (lo, hi),
            _ => {
                return Err(bad(
                    "gives \"target\" and \"band\" (0 or more), or \"min\" and \"max\" (min \
                     not above max)",
                ))
            }
        };
        let hold_s = match o.get("hold_s") {
            None => 0.0,
            Some(_) => num("hold_s")
                .filter(|h| *h >= 0.0)
                .ok_or_else(|| bad("holds for \"hold_s\" seconds, 0 or more"))?,
        };
        Ok(Condition {
            reading,
            low,
            high,
            hold_s,
        })
    }

    pub fn within(&self, value: f64) -> bool {
        value >= self.low && value <= self.high
    }

    /// Whether the condition holds at `now_unix` over `history` (oldest first): the
    /// latest sample is no older than `stale_s` and has the reading, and every
    /// sample of the last `hold_s` seconds has it within the band, back to one taken
    /// at least `hold_s` before the latest. `Err` when the latest sample is a fault,
    /// stale, or lacks the reading: the condition cannot be judged.
    pub fn holds<'a>(
        &self,
        history: impl DoubleEndedIterator<Item = &'a Sample>,
        now_unix: f64,
        stale_s: f64,
    ) -> Result<bool, Error> {
        let mut it = history.rev();
        let Some(latest) = it.next() else {
            return Err(Error::Timeout("no reading has been taken yet".into()));
        };
        if let Some(f) = &latest.fault {
            return Err(Error::Failed(f.clone()));
        }
        if now_unix - latest.at_unix > stale_s {
            return Err(Error::Timeout(format!(
                "the last reading is {:.1} s old",
                now_unix - latest.at_unix
            )));
        }
        let value = |s: &Sample| s.value(&self.reading);
        match value(latest) {
            None => {
                return Err(Error::BadCommand(format!(
                    "the instrument gives no reading \"{}\"",
                    self.reading
                )))
            }
            Some(v) if !self.within(v) => return Ok(false),
            Some(_) => {}
        }
        if self.hold_s <= 0.0 {
            return Ok(true);
        }
        for s in it {
            match value(s) {
                Some(v) if s.fault.is_none() && self.within(v) => {
                    if latest.at_unix - s.at_unix >= self.hold_s {
                        return Ok(true);
                    }
                }
                _ => return Ok(false),
            }
        }
        Ok(false)
    }
}

/// A driver: one instrument on the station.
///
/// Every method is called on the instrument's own thread, one at a time, never on
/// the control loop's. Each must return within the driver's I/O timeout.
pub trait Instrument: Send {
    /// The driver's name, as the station list gives it.
    fn driver(&self) -> &'static str;
    /// Actions: the commands it takes.
    fn commands(&self) -> Vec<CommandSpec>;
    /// Streams: the readings each [`Instrument::read`] gives.
    fn readings(&self) -> Vec<ReadingSpec>;
    /// Carry out `command` with `args`, already checked against its
    /// [`CommandSpec`]; its answer.
    fn action(&mut self, command: &str, args: &Map<String, Value>) -> Result<Value, Error>;
    /// Streams: every reading, now. Conditions are judged over these.
    fn read(&mut self) -> Result<Vec<(String, f64)>, Error>;
    /// Limits the driver itself declares (the station list may add more).
    fn limits(&self) -> Vec<Limit> {
        Vec::new()
    }
}

/// Seconds since the Unix epoch on the station's clock.
pub fn station_now() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn sample(at: f64, v: f64) -> Sample {
        Sample {
            at_unix: at,
            readings: vec![("t".into(), v)],
            fault: None,
        }
    }

    #[test]
    fn a_condition_holds_only_after_its_hold_time_in_band() {
        let c = Condition::parse(&json!({"reading": "t", "target": 25, "band": 0.5,
                                         "hold_s": 2}))
        .unwrap();
        let h: Vec<Sample> = (0..5).map(|i| sample(f64::from(i), 25.1)).collect();
        // 4 s in band at t=4
        assert_eq!(c.holds(h.iter(), 4.0, 1.0), Ok(true));
        // only 1 s in band: the sample at t=2 was out
        let mut h2 = h.clone();
        h2[2] = sample(2.0, 26.0);
        assert_eq!(c.holds(h2.iter(), 4.0, 1.0), Ok(false));
        // the latest out of band
        let mut h3 = h.clone();
        h3[4] = sample(4.0, 24.0);
        assert_eq!(c.holds(h3.iter(), 4.0, 1.0), Ok(false));
        // stale
        assert!(matches!(
            c.holds(h.iter(), 9.0, 1.0),
            Err(Error::Timeout(_))
        ));
        // a fault
        let mut h4 = h.clone();
        h4[4].fault = Some("gone".into());
        assert!(matches!(
            c.holds(h4.iter(), 4.0, 1.0),
            Err(Error::Failed(_))
        ));
        // too short a history
        assert_eq!(c.holds(h[3..].iter(), 4.0, 1.0), Ok(false));
    }

    #[test]
    fn a_condition_is_a_band_and_a_hold() {
        let c = Condition::parse(&json!({"reading": "t", "min": 1, "max": 2})).unwrap();
        assert_eq!((c.low, c.high, c.hold_s), (1.0, 2.0, 0.0));
        for bad in [
            json!({"reading": "t", "target": 1}),
            json!({"reading": "t", "min": 2, "max": 1}),
            json!({"reading": "t", "target": 1, "band": 1, "min": 0, "max": 2}),
            json!({"target": 1, "band": 1}),
            json!({"reading": "t", "target": 1, "band": 1, "hold_s": -1}),
            json!({"reading": "t", "target": 1, "band": 1, "stable": true}),
        ] {
            assert!(Condition::parse(&bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn arguments_are_checked_by_type() {
        let c = CommandSpec::new("set", &[("c", ArgType::Number), ("on", ArgType::Bool)]);
        assert!(c.check(&json!({"c": 25, "on": true})).is_ok());
        assert!(c.check(&json!({"c": "25", "on": true})).is_err());
        assert!(c.check(&json!({"c": 25})).is_err());
        assert!(c.check(&json!({"c": 25, "on": true, "x": 1})).is_err());
        assert!(CommandSpec::new("idn", &[]).check(&Value::Null).is_ok());
    }
}
