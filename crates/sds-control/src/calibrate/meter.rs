//! The reference meter as the calibration procedure reads it: an instrument of the
//! station's list (a SCPI meter, a simulated one, or one the operator reads and
//! enters), or the simulated bench's own meter.

use super::station::Flags;
use hertzforge_calibration::procedure::MeterIo;
use hertzforge_calibration::spec::Function;
use sds_instruments::meter::{self, SimMeterSettings, SimulatedMeter};
use sds_instruments::{Error, Instrument};
use serde_json::{json, Map, Value};
use std::sync::atomic::Ordering;
use std::sync::Arc;
use std::time::Duration;

/// How often a manual meter is asked again for the value the operator enters.
const MANUAL_POLL: Duration = Duration::from_millis(100);

/// One command to the meter and its answer.
pub type Call = Box<dyn FnMut(&str, Value) -> Result<Value, Error> + Send>;

/// A meter, through its commands.
pub struct InstrumentMeter {
    call: Call,
    /// A meter the operator reads: `measure` waits on the value entered.
    manual: bool,
    flags: Arc<Flags>,
    /// Set while the meter waits on the operator, so the run can say so.
    waiting: Arc<std::sync::atomic::AtomicBool>,
}

impl InstrumentMeter {
    pub fn new(call: Call, manual: bool, flags: Arc<Flags>) -> InstrumentMeter {
        InstrumentMeter {
            call,
            manual,
            flags,
            waiting: Arc::new(std::sync::atomic::AtomicBool::new(false)),
        }
    }

    /// Whether the meter waits on the operator's value now.
    pub fn waiting_flag(&self) -> Arc<std::sync::atomic::AtomicBool> {
        self.waiting.clone()
    }

    /// A command outside the procedure's two (identify, reference).
    pub fn ask(&mut self, command: &str) -> Result<Value, String> {
        (self.call)(command, json!({})).map_err(|e| e.to_string())
    }
}

impl MeterIo for InstrumentMeter {
    fn configure(&mut self, function: Function, range: Option<f64>) -> Result<(), String> {
        let name = function_name(function);
        (self.call)(
            "configure",
            // DC over ten power-line cycles; every other choice the meter's own.
            // The procedure takes its several readings itself.
            json!({
                "function": name,
                "range": range.unwrap_or(0.0),
                "nplc": if function == Function::DcVoltage { 10.0 } else { 0.0 },
                "count": 1,
                "bandwidth_hz": 0.0,
                "autozero": true,
            }),
        )
        .map(|_| ())
        .map_err(|e| format!("the meter refused its setup: {e}"))
    }

    fn read(&mut self) -> Result<f64, String> {
        loop {
            match (self.call)("measure", json!({})) {
                Ok(v) => {
                    self.waiting.store(false, Ordering::Release);
                    return meter::reading(&v).map_err(|e| e.to_string());
                }
                Err(Error::Timeout(_)) if self.manual => {
                    self.waiting.store(true, Ordering::Release);
                    if let Some(why) = self.flags.stopping() {
                        self.waiting.store(false, Ordering::Release);
                        return Err(format!("the meter's reading: {why}"));
                    }
                    std::thread::sleep(MANUAL_POLL);
                }
                Err(e) => {
                    self.waiting.store(false, Ordering::Release);
                    return Err(format!("the meter did not read: {e}"));
                }
            }
        }
    }
}

fn function_name(f: Function) -> &'static str {
    match f {
        Function::DcVoltage => "dc_voltage",
        Function::AcVoltage => "ac_voltage",
        Function::Frequency => "frequency",
        Function::DcCurrent => "dc_current",
    }
}

/// A call into an instrument the run owns: the arguments checked against the
/// command's own description first, as the bank checks them.
pub fn owned(mut inst: Box<dyn Instrument>) -> Call {
    Box::new(move |command: &str, args: Value| {
        let spec = inst
            .commands()
            .into_iter()
            .find(|c| c.name == command)
            .ok_or_else(|| Error::BadCommand(format!("no command \"{command}\"")))?;
        let checked: Map<String, Value> = spec.check(&args)?;
        inst.action(command, &checked)
    })
}

/// The simulated bench's meter: the simulated meter's driver, its terminals on
/// the bench's node, with a small error and noise of its own.
pub fn bench_meter(bench: super::bench::Bench) -> Box<dyn Instrument> {
    let s = SimMeterSettings {
        gain: 1.000_005,
        offset: 2e-6,
        noise: 5e-6,
        value: 0.0,
        seed: 7,
        reference: Some(
            meter::Reference::from_entry(
                json!({"reference": {
                    "calibrated_on": "2026-06-01",
                    "due_on": "2027-06-01",
                    "certificate": "simulated",
                    "spec": super::bench::METER_MODEL,
                }})
                .as_object()
                .expect("an object"),
            )
            .ok()
            .flatten()
            .expect("the bench meter's reference is valid"),
        ),
    };
    let probe = Box::new(move |f: meter::Function| {
        let f = match f {
            meter::Function::AcVoltage => Function::AcVoltage,
            _ => Function::DcVoltage,
        };
        bench.at_meter(f)
    });
    Box::new(SimulatedMeter::with_probe(s, probe))
}
