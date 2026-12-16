//! Reference meters: the instrument a station calibration measures against. One
//! command set, which the calibration procedure drives through the bank like any
//! instrument's commands, and three drivers that answer it:
//!
//! - `scpi_meter`: a SCPI meter on any SCPI transport (TCP, serial or USB). Its
//!   command lines are station data in the station list, never code, so no meter
//!   model is named here.
//! - `simulated_meter`: reads a value it is handed (a probe on a simulated station's
//!   output, or a set value), with a set gain error, offset and noise.
//! - `manual_meter`: the operator reads a meter and enters the value. `measure`
//!   answers only once a value has been entered, so an agent can wait on it.
//!
//! The command set:
//!
//! - `identify`: the meter's identity, as text.
//! - `configure {function, range, nplc, count, bandwidth_hz, autozero}`: `function`
//!   is `dc_voltage`, `ac_voltage`, `frequency` or `dc_current`; a `range`, `nplc` or
//!   `bandwidth_hz` of 0 or less leaves the meter's own choice (autorange for the
//!   range); `count` (1 or more) is the meter's averaging count.
//! - `measure`: one reading in the configured function's unit (V, V rms, Hz, A).
//! - `reference`: the meter's own calibration, as the station list gives it
//!   (`calibrated_on`, `due_on`, `certificate`, `spec`), or null.
//! - Manual entry only: `prompt` (what to read) and `enter {value}`.
//! - Simulated only: `set_value {value}` (the value read when no probe is attached).
//!
//! A meter streams no readings: it is read only when the procedure asks, so a sample
//! never changes its function between a `configure` and a `measure`.

use crate::scpi::{number, plain_text, Scpi, ScpiSettings};
use crate::{ArgType, CommandSpec, Error, Instrument, ReadingSpec};
use serde_json::{json, Map, Value};
use std::time::Duration;

pub const SCPI_DRIVER: &str = "scpi_meter";
pub const SIM_DRIVER: &str = "simulated_meter";
pub const MANUAL_DRIVER: &str = "manual_meter";

/// What a meter measures.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Function {
    DcVoltage,
    AcVoltage,
    Frequency,
    DcCurrent,
}

impl Function {
    pub const ALL: [Function; 4] = [
        Function::DcVoltage,
        Function::AcVoltage,
        Function::Frequency,
        Function::DcCurrent,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Function::DcVoltage => "dc_voltage",
            Function::AcVoltage => "ac_voltage",
            Function::Frequency => "frequency",
            Function::DcCurrent => "dc_current",
        }
    }

    pub fn from_name(s: &str) -> Option<Function> {
        Function::ALL.into_iter().find(|f| f.name() == s)
    }

    pub fn unit(self) -> &'static str {
        match self {
            Function::DcVoltage => "V",
            Function::AcVoltage => "V rms",
            Function::Frequency => "Hz",
            Function::DcCurrent => "A",
        }
    }

    fn words(self) -> &'static str {
        match self {
            Function::DcVoltage => "DC volts",
            Function::AcVoltage => "AC volts",
            Function::Frequency => "frequency",
            Function::DcCurrent => "DC current",
        }
    }
}

/// How the meter is set for the next readings.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Setup {
    pub function: Function,
    /// `None`: the meter's autorange.
    pub range: Option<f64>,
    /// `None`: the meter's own integration time.
    pub nplc: Option<f64>,
    /// The meter's averaging count, 1 or more.
    pub count: u32,
    /// `None`: the meter's own detector bandwidth (AC only).
    pub bandwidth_hz: Option<f64>,
    pub autozero: bool,
}

impl Setup {
    pub fn new(function: Function) -> Setup {
        Setup {
            function,
            range: None,
            nplc: None,
            count: 1,
            bandwidth_hz: None,
            autozero: true,
        }
    }

    /// The `configure` command's arguments.
    pub fn to_args(&self) -> Map<String, Value> {
        let or0 = |v: Option<f64>| v.unwrap_or(0.0);
        json!({
            "function": self.function.name(),
            "range": or0(self.range),
            "nplc": or0(self.nplc),
            "count": self.count,
            "bandwidth_hz": or0(self.bandwidth_hz),
            "autozero": self.autozero,
        })
        .as_object()
        .cloned()
        .unwrap_or_default()
    }

    /// The setup from `configure`'s arguments, already checked by type.
    pub fn from_args(a: &Map<String, Value>) -> Result<Setup, Error> {
        let bad = |why: String| Error::BadCommand(format!("configure: {why}"));
        let name = a.get("function").and_then(Value::as_str).unwrap_or("");
        let function = Function::from_name(name).ok_or_else(|| {
            bad(format!(
                "\"function\" is dc_voltage, ac_voltage, frequency or dc_current, not \"{name}\""
            ))
        })?;
        let opt = |k: &str| -> Result<Option<f64>, Error> {
            match a.get(k).and_then(Value::as_f64) {
                Some(v) if !v.is_finite() => Err(bad(format!("\"{k}\" is a finite number"))),
                Some(v) if v > 0.0 => Ok(Some(v)),
                _ => Ok(None),
            }
        };
        let count = a
            .get("count")
            .and_then(Value::as_u64)
            .filter(|c| (1..=1_000_000).contains(c))
            .ok_or_else(|| bad("\"count\" is a whole number from 1".into()))?
            as u32;
        Ok(Setup {
            function,
            range: opt("range")?,
            nplc: opt("nplc")?,
            count,
            bandwidth_hz: opt("bandwidth_hz")?,
            autozero: a.get("autozero").and_then(Value::as_bool).unwrap_or(true),
        })
    }

    fn words(&self) -> String {
        let range = match self.range {
            Some(r) => format!("the {r} {} range", self.function.unit()),
            None => "autorange".to_owned(),
        };
        format!("{} on {range}", self.function.words())
    }
}

/// The meter's own calibration, as the station list gives it.
#[derive(Debug, Clone, PartialEq)]
pub struct Reference {
    pub calibrated_on: String,
    pub due_on: String,
    pub certificate: Option<String>,
    /// The name of the meter's specification file in the station's data folder.
    pub spec: Option<String>,
}

/// A date as `YYYY-MM-DD`, a real day of the Gregorian calendar.
fn good_date(s: &str) -> bool {
    let b = s.as_bytes();
    if b.len() != 10 || b[4] != b'-' || b[7] != b'-' {
        return false;
    }
    let num = |r: std::ops::Range<usize>| -> Option<u32> {
        s.get(r)
            .filter(|t| t.bytes().all(|c| c.is_ascii_digit()))
            .and_then(|t| t.parse().ok())
    };
    let (Some(y), Some(m), Some(d)) = (num(0..4), num(5..7), num(8..10)) else {
        return false;
    };
    let leap = (y % 4 == 0 && y % 100 != 0) || y % 400 == 0;
    let days = match m {
        1 | 3 | 5 | 7 | 8 | 10 | 12 => 31,
        4 | 6 | 9 | 11 => 30,
        2 if leap => 29,
        2 => 28,
        _ => return false,
    };
    y >= 1900 && (1..=days).contains(&d)
}

impl Reference {
    /// The entry's `reference` member: `Ok(None)` when it has none.
    pub fn from_entry(o: &Map<String, Value>) -> Result<Option<Reference>, String> {
        let Some(r) = o.get("reference") else {
            return Ok(None);
        };
        let bad = || {
            "\"reference\" is {\"calibrated_on\": \"YYYY-MM-DD\", \"due_on\": \"YYYY-MM-DD\", \
             \"certificate\", \"spec\"}, due after calibrated"
                .to_owned()
        };
        let r = r.as_object().ok_or_else(bad)?;
        if r.keys()
            .any(|k| !["calibrated_on", "due_on", "certificate", "spec"].contains(&k.as_str()))
        {
            return Err(bad());
        }
        let date = |k: &str| {
            r.get(k)
                .and_then(Value::as_str)
                .filter(|s| good_date(s))
                .map(str::to_owned)
                .ok_or_else(bad)
        };
        let text = |k: &str| -> Result<Option<String>, String> {
            match r.get(k) {
                None => Ok(None),
                Some(Value::String(s)) if !s.is_empty() && plain_text(s) => Ok(Some(s.clone())),
                Some(_) => Err(bad()),
            }
        };
        let calibrated_on = date("calibrated_on")?;
        let due_on = date("due_on")?;
        // ISO dates order as text.
        if due_on <= calibrated_on {
            return Err(bad());
        }
        Ok(Some(Reference {
            calibrated_on,
            due_on,
            certificate: text("certificate")?,
            spec: text("spec")?,
        }))
    }

    pub fn to_json(&self) -> Value {
        json!({
            "calibrated_on": self.calibrated_on,
            "due_on": self.due_on,
            "certificate": self.certificate,
            "spec": self.spec,
        })
    }
}

fn reference_json(r: &Option<Reference>) -> Value {
    r.as_ref().map_or(Value::Null, Reference::to_json)
}

/// The meter command set: every meter's commands, then the driver's own.
pub fn commands(driver: &str) -> Vec<CommandSpec> {
    let mut c = vec![
        CommandSpec::new("identify", &[]),
        CommandSpec::new(
            "configure",
            &[
                ("function", ArgType::Text),
                ("range", ArgType::Number),
                ("nplc", ArgType::Number),
                ("count", ArgType::Integer),
                ("bandwidth_hz", ArgType::Number),
                ("autozero", ArgType::Bool),
            ],
        ),
        CommandSpec::new("measure", &[]),
        CommandSpec::new("reference", &[]),
    ];
    match driver {
        MANUAL_DRIVER => {
            c.push(CommandSpec::new("prompt", &[]));
            c.push(CommandSpec::new("enter", &[("value", ArgType::Number)]));
        }
        SIM_DRIVER => c.push(CommandSpec::new("set_value", &[("value", ArgType::Number)])),
        _ => {}
    }
    c
}

/// A `measure` answer as a number.
pub fn reading(v: &Value) -> Result<f64, Error> {
    v.as_f64()
        .filter(|x| x.is_finite())
        .ok_or_else(|| Error::Malformed(format!("a meter's measure answered {v}, not a number")))
}

fn not_configured() -> Error {
    Error::BadCommand("the meter is not configured yet: send configure first".into())
}

// ---------------------------------------------------------------------------------
// The SCPI meter.

/// The places a SCPI meter's command lines may hold.
const PLACES: &[&str] = &["range", "nplc", "count", "bandwidth_hz", "autozero"];

/// One function's command lines.
#[derive(Debug, Clone, PartialEq)]
pub struct FunctionLines {
    /// Sent in order by `configure`. A line holding `{range}`, `{nplc}` or
    /// `{bandwidth_hz}` is left out when that setting is the meter's own choice.
    pub setup: Vec<String>,
    /// Sent instead of the range lines when the range is the meter's own choice.
    pub autorange: Vec<String>,
    /// The query that answers one reading.
    pub read: String,
}

#[derive(Debug, Clone, PartialEq)]
pub struct ScpiMeterSettings {
    pub scpi: ScpiSettings,
    pub identify: String,
    /// Sent before each `configure`'s own lines (`*CLS`, for one).
    pub before: Vec<String>,
    pub functions: Vec<(Function, FunctionLines)>,
    pub reference: Option<Reference>,
}

fn places_in(line: &str) -> Vec<&str> {
    PLACES
        .iter()
        .copied()
        .filter(|p| line.contains(&format!("{{{p}}}")))
        .collect()
}

impl ScpiMeterSettings {
    pub fn from_entry(
        o: &Map<String, Value>,
        timeout: Duration,
    ) -> Result<ScpiMeterSettings, String> {
        let scpi = ScpiSettings::from_entry(o, timeout)?;
        let line = |v: &Value, what: &str| -> Result<String, String> {
            let s = v
                .as_str()
                .filter(|s| !s.is_empty() && plain_text(s))
                .ok_or_else(|| format!("{what} is a non-empty line of text with no \";\""))?;
            // Only the known places, and every brace part of one.
            let mut rest = s.to_owned();
            for p in PLACES {
                rest = rest.replace(&format!("{{{p}}}"), "");
            }
            if rest.contains('{') || rest.contains('}') {
                return Err(format!(
                    "{what} \"{s}\" holds a place other than {{range}}, {{nplc}}, {{count}}, \
                     {{bandwidth_hz}} and {{autozero}}"
                ));
            }
            Ok(s.to_owned())
        };
        let lines = |v: Option<&Value>, what: &str| -> Result<Vec<String>, String> {
            match v {
                None => Ok(Vec::new()),
                Some(Value::Array(a)) => a.iter().map(|l| line(l, what)).collect(),
                Some(_) => Err(format!("{what} is a list of lines")),
            }
        };
        let identify = match o.get("identify") {
            None => "*IDN?".to_owned(),
            Some(v) => line(v, "\"identify\"")?,
        };
        let before = lines(o.get("before"), "\"before\"")?;
        let fs = o
            .get("functions")
            .and_then(Value::as_object)
            .filter(|f| !f.is_empty())
            .ok_or("\"functions\" names the meter's functions and their command lines")?;
        let mut functions = Vec::new();
        for (name, f) in fs {
            let function = Function::from_name(name).ok_or_else(|| {
                format!(
                    "\"functions\" has \"{name}\"; the functions are dc_voltage, ac_voltage, \
                     frequency and dc_current"
                )
            })?;
            let f = f
                .as_object()
                .ok_or_else(|| format!("function \"{name}\" is an object"))?;
            if let Some(k) = f
                .keys()
                .find(|k| !["setup", "autorange", "read"].contains(&k.as_str()))
            {
                return Err(format!("function \"{name}\" has no member \"{k}\""));
            }
            let read = line(
                f.get("read").unwrap_or(&Value::Null),
                &format!("function \"{name}\"'s \"read\""),
            )?;
            if !places_in(&read).is_empty() {
                return Err(format!("function \"{name}\"'s \"read\" holds no place"));
            }
            functions.push((
                function,
                FunctionLines {
                    setup: lines(f.get("setup"), &format!("function \"{name}\"'s \"setup\""))?,
                    autorange: lines(
                        f.get("autorange"),
                        &format!("function \"{name}\"'s \"autorange\""),
                    )?,
                    read,
                },
            ));
        }
        Ok(ScpiMeterSettings {
            scpi,
            identify,
            before,
            functions,
            reference: Reference::from_entry(o)?,
        })
    }
}

/// `line` with the setup's values in its places, or `None` when it holds a setting
/// left to the meter.
pub fn fill_line(line: &str, s: &Setup) -> Option<String> {
    let mut out = line.to_owned();
    for p in places_in(line) {
        let v = match p {
            "range" => s.range?.to_string(),
            "nplc" => s.nplc?.to_string(),
            "bandwidth_hz" => s.bandwidth_hz?.to_string(),
            "count" => s.count.to_string(),
            _ => if s.autozero { "1" } else { "0" }.to_owned(),
        };
        out = out.replace(&format!("{{{p}}}"), &v);
    }
    Some(out)
}

/// A SCPI meter.
pub struct ScpiMeter {
    s: ScpiMeterSettings,
    io: Scpi,
    current: Option<Function>,
}

impl ScpiMeter {
    pub fn new(s: ScpiMeterSettings) -> ScpiMeter {
        let io = Scpi::new(s.scpi.clone());
        ScpiMeter {
            s,
            io,
            current: None,
        }
    }

    /// A meter on a link already open (a test's).
    pub fn with_link(s: ScpiMeterSettings, link: Box<dyn crate::scpi::Link>) -> ScpiMeter {
        let io = Scpi::with_link(s.scpi.clone(), link);
        ScpiMeter {
            s,
            io,
            current: None,
        }
    }

    fn configure(&mut self, setup: &Setup) -> Result<(), Error> {
        let lines = self
            .s
            .functions
            .iter()
            .find(|(f, _)| *f == setup.function)
            .map(|(_, l)| l.clone())
            .ok_or_else(|| {
                Error::BadCommand(format!(
                    "the station list gives this meter no {} function",
                    setup.function.name()
                ))
            })?;
        self.current = None;
        for l in &self.s.before.clone() {
            self.io.send_line(l)?;
        }
        for l in &lines.setup {
            if let Some(filled) = fill_line(l, setup) {
                self.io.send_line(&filled)?;
            }
        }
        if setup.range.is_none() {
            for l in &lines.autorange {
                self.io.send_line(l)?;
            }
        }
        self.current = Some(setup.function);
        Ok(())
    }
}

impl Instrument for ScpiMeter {
    fn driver(&self) -> &'static str {
        SCPI_DRIVER
    }

    fn commands(&self) -> Vec<CommandSpec> {
        commands(SCPI_DRIVER)
    }

    fn readings(&self) -> Vec<ReadingSpec> {
        Vec::new()
    }

    fn action(&mut self, command: &str, args: &Map<String, Value>) -> Result<Value, Error> {
        match command {
            "identify" => {
                let q = self.s.identify.clone();
                Ok(json!(self.io.ask_line(&q)?.trim()))
            }
            "configure" => {
                self.configure(&Setup::from_args(args)?)?;
                Ok(Value::Null)
            }
            "measure" => {
                let f = self.current.ok_or_else(not_configured)?;
                let q = self
                    .s
                    .functions
                    .iter()
                    .find(|(g, _)| *g == f)
                    .map(|(_, l)| l.read.clone())
                    .ok_or_else(not_configured)?;
                Ok(json!(number(&q, &self.io.ask_line(&q)?)?))
            }
            "reference" => Ok(reference_json(&self.s.reference)),
            _ => Err(Error::BadCommand(format!("no command \"{command}\""))),
        }
    }

    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        Ok(Vec::new())
    }
}

// ---------------------------------------------------------------------------------
// The simulated meter.

#[derive(Debug, Clone, PartialEq)]
pub struct SimMeterSettings {
    /// What the meter reads per unit of the true value.
    pub gain: f64,
    /// Added to every reading, in the function's unit.
    pub offset: f64,
    /// The standard deviation of the noise on each reading, in the function's unit.
    pub noise: f64,
    /// The true value read when no probe is attached.
    pub value: f64,
    pub seed: u64,
    pub reference: Option<Reference>,
}

impl Default for SimMeterSettings {
    fn default() -> Self {
        SimMeterSettings {
            gain: 1.0,
            offset: 0.0,
            noise: 0.0,
            value: 0.0,
            seed: 1,
            reference: None,
        }
    }
}

impl SimMeterSettings {
    pub fn from_entry(o: &Map<String, Value>) -> Result<SimMeterSettings, String> {
        let num = |k: &str, d: f64| -> Result<f64, String> {
            match o.get(k) {
                None => Ok(d),
                Some(v) => v
                    .as_f64()
                    .filter(|x| x.is_finite())
                    .ok_or_else(|| format!("\"{k}\" is a finite number")),
            }
        };
        let gain = num("gain", 1.0)?;
        if gain <= 0.0 {
            return Err("\"gain\" is a number above 0".into());
        }
        let noise = num("noise", 0.0)?;
        if noise < 0.0 {
            return Err("\"noise\" is 0 or more".into());
        }
        let seed = match o.get("seed") {
            None => 1,
            Some(v) => v.as_u64().ok_or("\"seed\" is a whole number")?,
        };
        Ok(SimMeterSettings {
            gain,
            offset: num("offset", 0.0)?,
            noise,
            value: num("value", 0.0)?,
            seed,
            reference: Reference::from_entry(o)?,
        })
    }
}

/// The true value at the meter's terminals for a function.
pub type Probe = Box<dyn FnMut(Function) -> f64 + Send>;

/// A simulated meter: each reading is `true × gain + offset + noise`.
pub struct SimulatedMeter {
    s: SimMeterSettings,
    probe: Option<Probe>,
    current: Option<Setup>,
    rng: u64,
    /// A second normal deviate kept from the last pair.
    spare: Option<f64>,
}

impl SimulatedMeter {
    pub fn new(s: SimMeterSettings) -> SimulatedMeter {
        let rng = s.seed.max(1);
        SimulatedMeter {
            s,
            probe: None,
            current: None,
            rng,
            spare: None,
        }
    }

    /// A meter whose terminals are on `probe` (a simulated station's output).
    pub fn with_probe(s: SimMeterSettings, probe: Probe) -> SimulatedMeter {
        let mut m = SimulatedMeter::new(s);
        m.probe = Some(probe);
        m
    }

    fn uniform(&mut self) -> f64 {
        // xorshift64*
        self.rng ^= self.rng >> 12;
        self.rng ^= self.rng << 25;
        self.rng ^= self.rng >> 27;
        let x = self.rng.wrapping_mul(0x2545_F491_4F6C_DD1D);
        ((x >> 11) as f64 + 0.5) / (1u64 << 53) as f64
    }

    fn normal(&mut self) -> f64 {
        if let Some(z) = self.spare.take() {
            return z;
        }
        let (u1, u2) = (self.uniform(), self.uniform());
        let r = (-2.0 * u1.ln()).sqrt();
        let t = std::f64::consts::TAU * u2;
        self.spare = Some(r * t.sin());
        r * t.cos()
    }
}

impl Instrument for SimulatedMeter {
    fn driver(&self) -> &'static str {
        SIM_DRIVER
    }

    fn commands(&self) -> Vec<CommandSpec> {
        commands(SIM_DRIVER)
    }

    fn readings(&self) -> Vec<ReadingSpec> {
        Vec::new()
    }

    fn action(&mut self, command: &str, args: &Map<String, Value>) -> Result<Value, Error> {
        match command {
            "identify" => Ok(json!("Hertzforge,simulated meter,0,1")),
            "configure" => {
                self.current = Some(Setup::from_args(args)?);
                Ok(Value::Null)
            }
            "measure" => {
                let setup = self.current.ok_or_else(not_configured)?;
                let truth = match &mut self.probe {
                    Some(p) => p(setup.function),
                    None => self.s.value,
                };
                // Averaging `count` readings divides the noise by its root.
                let noise = self.s.noise / f64::from(setup.count).sqrt();
                let v = truth * self.s.gain + self.s.offset + noise * self.normal();
                if let Some(r) = setup.range {
                    if v.abs() > 1.2 * r {
                        return Err(Error::Failed(format!(
                            "the reading is over range ({} on the {r} {} range)",
                            v,
                            setup.function.unit()
                        )));
                    }
                }
                Ok(json!(v))
            }
            "reference" => Ok(reference_json(&self.s.reference)),
            "set_value" => {
                self.s.value = args
                    .get("value")
                    .and_then(Value::as_f64)
                    .filter(|v| v.is_finite())
                    .ok_or_else(|| Error::BadCommand("\"value\" is a finite number".into()))?;
                Ok(Value::Null)
            }
            _ => Err(Error::BadCommand(format!("no command \"{command}\""))),
        }
    }

    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        Ok(Vec::new())
    }
}

// ---------------------------------------------------------------------------------
// Manual entry.

/// A meter the operator reads: `measure` answers the value last entered, once.
pub struct ManualMeter {
    reference: Option<Reference>,
    current: Option<Setup>,
    entered: Option<f64>,
}

impl ManualMeter {
    pub fn new(reference: Option<Reference>) -> ManualMeter {
        ManualMeter {
            reference,
            current: None,
            entered: None,
        }
    }
}

impl Instrument for ManualMeter {
    fn driver(&self) -> &'static str {
        MANUAL_DRIVER
    }

    fn commands(&self) -> Vec<CommandSpec> {
        commands(MANUAL_DRIVER)
    }

    fn readings(&self) -> Vec<ReadingSpec> {
        Vec::new()
    }

    fn action(&mut self, command: &str, args: &Map<String, Value>) -> Result<Value, Error> {
        match command {
            "identify" => Ok(json!("manual entry")),
            "configure" => {
                self.current = Some(Setup::from_args(args)?);
                self.entered = None;
                Ok(Value::Null)
            }
            "prompt" => {
                let s = self.current.ok_or_else(not_configured)?;
                Ok(json!(format!(
                    "Set the meter to {} and enter the reading in {}.",
                    s.words(),
                    s.function.unit()
                )))
            }
            "enter" => {
                let s = self.current.ok_or_else(not_configured)?;
                let v = args
                    .get("value")
                    .and_then(Value::as_f64)
                    .filter(|v| v.is_finite())
                    .ok_or_else(|| {
                        Error::BadCommand("the value entered is a finite number".into())
                    })?;
                if let Some(r) = s.range {
                    if v.abs() > 1.2 * r {
                        return Err(Error::BadCommand(format!(
                            "{v} is beyond the {r} {} range set for this reading",
                            s.function.unit()
                        )));
                    }
                }
                self.entered = Some(v);
                Ok(Value::Null)
            }
            "measure" => {
                let s = self.current.ok_or_else(not_configured)?;
                self.entered.take().map(|v| json!(v)).ok_or_else(|| {
                    Error::Timeout(format!("no reading has been entered yet for {}", s.words()))
                })
            }
            "reference" => Ok(reference_json(&self.reference)),
            _ => Err(Error::BadCommand(format!("no command \"{command}\""))),
        }
    }

    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        Ok(Vec::new())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn dates_are_real_days() {
        for good in ["2026-12-15", "2028-02-29", "2000-02-29"] {
            assert!(good_date(good), "{good}");
        }
        for bad in [
            "2026-13-01",
            "2027-02-29",
            "1900-02-29",
            "2026-1-01",
            "26-12-15",
            "2026/12/15",
            "2026-12-32",
        ] {
            assert!(!good_date(bad), "{bad}");
        }
    }

    #[test]
    fn a_line_leaves_out_a_setting_left_to_the_meter() {
        let mut s = Setup::new(Function::DcVoltage);
        assert_eq!(fill_line("VOLT:DC:RANG {range}", &s), None);
        assert_eq!(
            fill_line("AVER:COUN {count}", &s).as_deref(),
            Some("AVER:COUN 1")
        );
        assert_eq!(fill_line("AZER {autozero}", &s).as_deref(), Some("AZER 1"));
        s.range = Some(10.0);
        s.nplc = Some(0.5);
        assert_eq!(
            fill_line("VOLT:DC:RANG {range};NPLC {nplc}", &s).as_deref(),
            Some("VOLT:DC:RANG 10;NPLC 0.5")
        );
    }

    #[test]
    fn a_setup_goes_to_arguments_and_back() {
        let s = Setup {
            function: Function::AcVoltage,
            range: Some(1.0),
            nplc: None,
            count: 4,
            bandwidth_hz: Some(30.0),
            autozero: false,
        };
        let a = s.to_args();
        let spec = &commands(SCPI_DRIVER)[1];
        let checked = spec.check(&Value::Object(a)).unwrap();
        assert_eq!(Setup::from_args(&checked).unwrap(), s);
    }

    #[test]
    fn the_simulated_noise_has_its_set_spread() {
        let mut m = SimulatedMeter::new(SimMeterSettings {
            noise: 2.0,
            ..SimMeterSettings::default()
        });
        let n = 20_000;
        let xs: Vec<f64> = (0..n).map(|_| m.normal() * 2.0).collect();
        let mean = xs.iter().sum::<f64>() / f64::from(n);
        let sd = (xs.iter().map(|x| (x - mean).powi(2)).sum::<f64>() / f64::from(n - 1)).sqrt();
        assert!(mean.abs() < 0.05, "{mean}");
        assert!((sd - 2.0).abs() < 0.05, "{sd}");
    }
}
