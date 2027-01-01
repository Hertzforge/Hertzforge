//! The station's instrument list: `instruments.json` in the station's data folder,
//! read once when the control service starts. It never comes from the protocol: a
//! client can list, read and command the instruments it names, never add one.
//!
//! The file (`schema/instruments.schema.json`, the definition `instrumentList`):
//!
//! ```json
//! {"format": "hertzforge-instruments/1",
//!  "instruments": [
//!    {"name": "chamber", "driver": "simulated_chamber", "period_s": 1, "tau_s": 60,
//!     "limits": [{"reading": "temperature_c", "above": 80}],
//!     "bounds": {"set_temperature": {"c": {"min": -40, "max": 70}}}},
//!    {"name": "dmm", "driver": "scpi", "transport": {"tcp": "192.0.2.10:5025"},
//!     "timeout_s": 2, "readings": [{"name": "dc_v", "unit": "V", "query": "MEAS:VOLT:DC?"}],
//!     "commands": [{"name": "identify", "query": "*IDN?"}]}]}
//! ```
//!
//! Every entry has `name` (letters, digits, `_` and `-`: it names the instrument's
//! stream file), `driver`, and may have `title`, `period_s` (between samples, 1 s),
//! `timeout_s` (each I/O, 2 s), `limits`, `on_fault` (`stop`, the default, or
//! `warn`: what a limit does when its reading cannot be taken) and `bounds` (each
//! command's number arguments' `min` and `max` at this station). Names a Windows
//! file system reserves (`CON`, `NUL`, `COM1`, ...) and names that differ only by
//! case are refused. The rest are the driver's own
//! ([`crate::sim`], [`crate::scpi`], [`crate::meter`], [`crate::visa`]).
//!
//! A file that cannot be read or does not follow this form is not used at all, and
//! the service says why. An instrument whose driver cannot be made (VISA, or a limit
//! on a reading the driver does not give) is left out and listed with the reason;
//! when it has limits, [`crate::Bank::unenforced`] names it too, and the service
//! arms no run while any is.

use crate::meter::{
    ManualMeter, Reference, ScpiMeter, ScpiMeterSettings, SimMeterSettings, SimulatedMeter,
};
use crate::scpi::{Scpi, ScpiSettings};
use crate::sim::{ChamberSettings, SimulatedChamber};
use crate::{ArgType, CommandSpec, Error, Instrument, Limit, Side};
use serde_json::{Map, Value};
use std::path::{Path, PathBuf};
use std::time::Duration;

/// The list's file name in the data folder.
pub const FILE: &str = "instruments.json";
/// What the file says it is.
pub const FORMAT: &str = "hertzforge-instruments/1";

const COMMON: &[&str] = &[
    "name",
    "driver",
    "title",
    "period_s",
    "timeout_s",
    "limits",
    "on_fault",
    "bounds",
];

/// Names a Windows file system reserves, whatever their case: an instrument's name
/// names its stream file, so none of these.
const RESERVED: &[&str] = &[
    "CON", "PRN", "AUX", "NUL", "COM0", "COM1", "COM2", "COM3", "COM4", "COM5", "COM6", "COM7",
    "COM8", "COM9", "LPT0", "LPT1", "LPT2", "LPT3", "LPT4", "LPT5", "LPT6", "LPT7", "LPT8", "LPT9",
];

/// The station's bound on a command's number argument.
#[derive(Debug, Clone, PartialEq)]
pub struct Bound {
    pub command: String,
    pub arg: String,
    pub min: Option<f64>,
    pub max: Option<f64>,
}

/// Put `bounds` on `commands`: `Err` when one names a command the instrument does
/// not take or an argument of it that is not a number.
pub fn bound(commands: &mut [CommandSpec], bounds: &[Bound]) -> Result<(), String> {
    for b in bounds {
        let c = commands
            .iter_mut()
            .find(|c| c.name == b.command)
            .ok_or_else(|| format!("a bound is on \"{}\", which it has no command", b.command))?;
        match c.args.iter().find(|(n, _)| *n == b.arg) {
            Some((_, ArgType::Number | ArgType::Integer)) => {}
            _ => {
                return Err(format!(
                    "a bound is on \"{}\" of {}, which is no number argument of it",
                    b.arg, b.command
                ))
            }
        }
        c.bounds.push((b.arg.clone(), b.min, b.max));
    }
    Ok(())
}

/// What a limit nobody can read does: stop a run (the default), or only warn.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum OnFault {
    #[default]
    Stop,
    Warn,
}

impl OnFault {
    pub fn name(self) -> &'static str {
        match self {
            OnFault::Stop => "stop",
            OnFault::Warn => "warn",
        }
    }
}

/// One instrument of the list.
#[derive(Debug, Clone, PartialEq)]
pub struct Entry {
    pub name: String,
    pub driver: String,
    pub title: Option<String>,
    pub period_s: f64,
    pub timeout_s: f64,
    pub limits: Vec<Limit>,
    /// What a limit nobody can read does.
    pub on_fault: OnFault,
    /// The station's bounds on its commands' number arguments.
    pub bounds: Vec<Bound>,
    /// The entry as given, for the driver's own members.
    pub members: Map<String, Value>,
}

impl Entry {
    /// The entry's USB address, for an instrument on USB.
    pub fn usb(&self) -> Option<crate::usbtmc::UsbAddress> {
        let usb = self.members.get("transport")?.get("usb")?.as_str()?;
        crate::usbtmc::UsbAddress::parse(usb).ok()
    }
}

/// The list's path under `data_root`.
pub fn path(data_root: &Path) -> PathBuf {
    data_root.join(FILE)
}

/// Read the list: `Ok(None)` when the station has none, `Err` with the reason when
/// it has one that cannot be used.
pub fn read(data_root: &Path) -> Result<Option<Vec<Entry>>, String> {
    let p = path(data_root);
    let bytes = match std::fs::read(&p) {
        Ok(b) => b,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("{} could not be read: {e}", p.display())),
    };
    let v: Value =
        serde_json::from_slice(&bytes).map_err(|e| format!("{} is not JSON: {e}", p.display()))?;
    parse(&v)
        .map(Some)
        .map_err(|e| format!("{} is not used: {e}", p.display()))
}

fn good_name(s: &str) -> bool {
    !s.is_empty()
        && s.len() <= 64
        && s.chars()
            .all(|c| c.is_ascii_alphanumeric() || c == '_' || c == '-')
}

/// The list from the file's JSON.
pub fn parse(v: &Value) -> Result<Vec<Entry>, String> {
    let o = v.as_object().ok_or("the list is a JSON object")?;
    if let Some(k) = o
        .keys()
        .find(|k| !["format", "instruments", "note"].contains(&k.as_str()))
    {
        return Err(format!("the list has no member \"{k}\""));
    }
    if o.get("format").and_then(Value::as_str) != Some(FORMAT) {
        return Err(format!("\"format\" is \"{FORMAT}\""));
    }
    let list = o
        .get("instruments")
        .and_then(Value::as_array)
        .ok_or("\"instruments\" is a list")?;
    let mut out: Vec<Entry> = Vec::new();
    for (k, e) in list.iter().enumerate() {
        let e = e
            .as_object()
            .ok_or_else(|| format!("instrument {k} is an object"))?;
        let name = e
            .get("name")
            .and_then(Value::as_str)
            .filter(|s| good_name(s))
            .ok_or_else(|| {
                format!("instrument {k}'s \"name\" is 1 to 64 letters, digits, \"_\" or \"-\"")
            })?
            .to_owned();
        if RESERVED.iter().any(|r| r.eq_ignore_ascii_case(&name)) {
            return Err(format!(
                "instrument {k}'s \"name\" \"{name}\" is reserved by Windows for a device"
            ));
        }
        if let Some(x) = out.iter().find(|x| x.name.eq_ignore_ascii_case(&name)) {
            return Err(format!(
                "the instrument \"{name}\" is listed twice (\"{}\" differs only by case)",
                x.name
            ));
        }
        let at = |why: String| format!("instrument \"{name}\": {why}");
        let driver = e
            .get("driver")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned();
        let own: &[&str] = match driver.as_str() {
            crate::sim::DRIVER => &["start_c", "setpoint_c", "tau_s", "speed"],
            crate::scpi::DRIVER => &[
                "transport",
                "terminator",
                "check_errors",
                "readings",
                "commands",
            ],
            crate::visa::DRIVER => &["resource"],
            crate::meter::SCPI_DRIVER => &[
                "transport",
                "terminator",
                "check_errors",
                "identify",
                "before",
                "functions",
                "reference",
            ],
            crate::meter::SIM_DRIVER => &["gain", "offset", "noise", "value", "seed", "reference"],
            crate::meter::MANUAL_DRIVER => &["reference"],
            _ => {
                return Err(at(
                    "\"driver\" is simulated_chamber, scpi, visa, scpi_meter, \
                               simulated_meter or manual_meter"
                        .into(),
                ))
            }
        };
        if let Some(x) = e
            .keys()
            .find(|x| !COMMON.contains(&x.as_str()) && !own.contains(&x.as_str()))
        {
            return Err(at(format!("a {driver} instrument has no member \"{x}\"")));
        }
        let positive = |key: &str, d: f64| -> Result<f64, String> {
            match e.get(key) {
                None => Ok(d),
                Some(v) => v
                    .as_f64()
                    .filter(|x| x.is_finite() && *x > 0.0)
                    .ok_or_else(|| at(format!("\"{key}\" is a number of seconds above 0"))),
            }
        };
        let period_s = positive("period_s", 1.0)?;
        let timeout_s = positive("timeout_s", 2.0)?;
        let title = match e.get("title") {
            None => None,
            Some(Value::String(s)) => Some(s.clone()),
            Some(_) => return Err(at("\"title\" is text".into())),
        };
        let on_fault = match e.get("on_fault").map(Value::as_str) {
            None | Some(Some("stop")) => OnFault::Stop,
            Some(Some("warn")) => OnFault::Warn,
            Some(_) => return Err(at("\"on_fault\" is stop or warn".into())),
        };
        let mut bounds = Vec::new();
        if let Some(b) = e.get("bounds") {
            let bad = || {
                at(
                    "\"bounds\" is {command: {argument: {\"min\", \"max\"}}}, finite numbers, \
                    min not above max"
                        .into(),
                )
            };
            for (command, args) in b.as_object().ok_or_else(bad)? {
                for (arg, mm) in args.as_object().ok_or_else(bad)? {
                    let mm = mm.as_object().ok_or_else(bad)?;
                    if mm.is_empty() || mm.keys().any(|k| k != "min" && k != "max") {
                        return Err(bad());
                    }
                    let num = |k: &str| -> Result<Option<f64>, String> {
                        match mm.get(k) {
                            None => Ok(None),
                            Some(v) => v
                                .as_f64()
                                .filter(|x| x.is_finite())
                                .map(Some)
                                .ok_or_else(bad),
                        }
                    };
                    let (min, max) = (num("min")?, num("max")?);
                    if let (Some(a), Some(b)) = (min, max) {
                        if a > b {
                            return Err(bad());
                        }
                    }
                    bounds.push(Bound {
                        command: command.clone(),
                        arg: arg.clone(),
                        min,
                        max,
                    });
                }
            }
        }
        let mut limits = Vec::new();
        for (j, l) in e
            .get("limits")
            .map(|l| {
                l.as_array()
                    .ok_or_else(|| at("\"limits\" is a list".into()))
            })
            .transpose()?
            .map_or(&[][..], Vec::as_slice)
            .iter()
            .enumerate()
        {
            let bad = || {
                at(format!(
                    "limit {j} is {{\"reading\", \"above\"}} or {{\"reading\", \"below\"}}, \
                     with a finite number"
                ))
            };
            let l = l.as_object().ok_or_else(bad)?;
            let reading = l
                .get("reading")
                .and_then(Value::as_str)
                .filter(|s| !s.is_empty())
                .ok_or_else(bad)?;
            let (side, bound) = match (l.get("above"), l.get("below"), l.len()) {
                (Some(b), None, 2) => (Side::Above, b),
                (None, Some(b), 2) => (Side::Below, b),
                _ => return Err(bad()),
            };
            let bound = bound.as_f64().filter(|x| x.is_finite()).ok_or_else(bad)?;
            limits.push(Limit {
                reading: reading.to_owned(),
                side,
                bound,
            });
        }
        // The driver's own members are checked now, so a file that names a driver
        // wrongly is refused whole.
        match driver.as_str() {
            crate::sim::DRIVER => {
                ChamberSettings::from_entry(e).map_err(at)?;
            }
            crate::scpi::DRIVER => {
                ScpiSettings::from_entry(e, Duration::from_secs_f64(timeout_s)).map_err(at)?;
            }
            crate::meter::SCPI_DRIVER => {
                ScpiMeterSettings::from_entry(e, Duration::from_secs_f64(timeout_s)).map_err(at)?;
            }
            crate::meter::SIM_DRIVER => {
                SimMeterSettings::from_entry(e).map_err(at)?;
            }
            crate::meter::MANUAL_DRIVER => {
                Reference::from_entry(e).map_err(at)?;
            }
            _ => {
                e.get("resource")
                    .and_then(Value::as_str)
                    .filter(|s| !s.is_empty())
                    .ok_or_else(|| at("\"resource\" names the VISA resource".into()))?;
            }
        }
        out.push(Entry {
            name,
            driver,
            title,
            period_s,
            timeout_s,
            limits,
            on_fault,
            bounds,
            members: e.clone(),
        });
    }
    Ok(out)
}

/// The entry's driver, made (nothing is opened until the instrument is first used).
pub fn build(e: &Entry) -> Result<Box<dyn Instrument>, Error> {
    let inst: Box<dyn Instrument> = match e.driver.as_str() {
        crate::sim::DRIVER => Box::new(SimulatedChamber::new(
            ChamberSettings::from_entry(&e.members).map_err(Error::BadCommand)?,
        )),
        crate::scpi::DRIVER => Box::new(Scpi::new(
            ScpiSettings::from_entry(&e.members, Duration::from_secs_f64(e.timeout_s))
                .map_err(Error::BadCommand)?,
        )),
        crate::meter::SCPI_DRIVER => Box::new(ScpiMeter::new(
            ScpiMeterSettings::from_entry(&e.members, Duration::from_secs_f64(e.timeout_s))
                .map_err(Error::BadCommand)?,
        )),
        crate::meter::SIM_DRIVER => Box::new(SimulatedMeter::new(
            SimMeterSettings::from_entry(&e.members).map_err(Error::BadCommand)?,
        )),
        crate::meter::MANUAL_DRIVER => Box::new(ManualMeter::new(
            Reference::from_entry(&e.members).map_err(Error::BadCommand)?,
        )),
        crate::visa::DRIVER => {
            return crate::visa::open(
                e.members
                    .get("resource")
                    .and_then(Value::as_str)
                    .unwrap_or_default(),
            )
        }
        other => return Err(Error::NotAvailable(format!("no driver \"{other}\""))),
    };
    let mut commands = inst.commands();
    bound(&mut commands, &e.bounds).map_err(Error::BadCommand)?;
    let readings = inst.readings();
    if let Some(l) = e
        .limits
        .iter()
        .find(|l| !readings.iter().any(|r| r.name == l.reading))
    {
        return Err(Error::BadCommand(format!(
            "a limit is on \"{}\", which the instrument does not read, so it could never \
             act; the instrument is left out",
            l.reading
        )));
    }
    Ok(inst)
}

/// An entry with its driver made, or why it could not be.
pub type Built = (Entry, Result<Box<dyn Instrument>, Error>);

/// Every entry with its driver made, or why it could not be.
pub fn build_all(entries: Vec<Entry>) -> Vec<Built> {
    entries
        .into_iter()
        .map(|e| {
            let d = build(&e);
            (e, d)
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    fn list(instruments: Value) -> Value {
        json!({"format": FORMAT, "instruments": instruments})
    }

    #[test]
    fn a_good_list_reads_and_a_bad_one_is_refused_whole() {
        let ok = parse(&list(json!([
            {"name": "chamber", "driver": "simulated_chamber", "tau_s": 5,
             "limits": [{"reading": "temperature_c", "above": 80}]},
            {"name": "dmm", "driver": "scpi", "transport": {"tcp": "127.0.0.1:5025"},
             "readings": [{"name": "v", "unit": "V", "query": "MEAS?"}],
             "commands": [{"name": "set", "send": "R {r}", "args": {"r": "number"}}]},
            {"name": "gpib", "driver": "visa", "resource": "GPIB0::5::INSTR"}
        ])))
        .unwrap();
        assert_eq!(ok.len(), 3);
        assert_eq!(ok[0].limits[0].bound, 80.0);
        let built = build_all(ok);
        assert!(built[0].1.is_ok() && built[1].1.is_ok());
        assert_eq!(built[2].1.as_ref().err().unwrap().reason(), "not_available");
        for bad in [
            json!([{"name": "a b", "driver": "simulated_chamber"}]),
            json!([{"name": "a", "driver": "modbus"}]),
            json!([{"name": "a", "driver": "simulated_chamber", "transport": {}}]),
            json!([{"name": "a", "driver": "simulated_chamber"},
                   {"name": "a", "driver": "simulated_chamber"}]),
            json!([{"name": "a", "driver": "simulated_chamber",
                    "limits": [{"reading": "t", "above": 1, "below": 0}]}]),
            json!([{"name": "a", "driver": "scpi", "transport": {"tcp": "x:1"},
                    "commands": [{"name": "s", "send": "S {v}"}]}]),
            json!([{"name": "a", "driver": "simulated_chamber", "period_s": 0}]),
        ] {
            assert!(parse(&list(bad.clone())).is_err(), "{bad}");
        }
        assert!(parse(&json!({"format": "other", "instruments": []})).is_err());
    }

    #[test]
    fn a_limit_on_a_reading_the_driver_lacks_leaves_the_instrument_out() {
        let e = parse(&list(json!([{"name": "c", "driver": "simulated_chamber",
                                     "limits": [{"reading": "humidity", "above": 80}]}])))
        .unwrap();
        assert!(build(&e[0]).is_err());
    }

    #[test]
    fn no_file_is_no_list() {
        let dir = std::env::temp_dir().join(format!("sds-instruments-none-{}", std::process::id()));
        assert_eq!(read(&dir), Ok(None));
    }
}
