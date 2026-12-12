//! A simulated environmental chamber: its temperature settles toward the setpoint
//! with a first-order time constant, on the wall clock (times `speed`). It can be
//! told to fail (every reading and command fails until it recovers) or to stall (the
//! temperature stops moving).
//!
//! Station list entry (`driver` `simulated_chamber`): `start_c` (20), `setpoint_c`
//! (the start), `tau_s` (60), `speed` (1, simulated seconds per wall second).
//!
//! Commands: `set_temperature {c}`, `fail`, `stall`, `recover`. Readings:
//! `temperature_c` and `setpoint_c`, in degrees Celsius.

use crate::{ArgType, CommandSpec, Error, Instrument, ReadingSpec};
use serde_json::{json, Map, Value};
use std::time::Instant;

/// The driver's name in the station list.
pub const DRIVER: &str = "simulated_chamber";

#[derive(Debug, Clone, Copy, PartialEq)]
pub struct ChamberSettings {
    pub start_c: f64,
    pub setpoint_c: f64,
    pub tau_s: f64,
    pub speed: f64,
}

impl Default for ChamberSettings {
    fn default() -> Self {
        ChamberSettings {
            start_c: 20.0,
            setpoint_c: 20.0,
            tau_s: 60.0,
            speed: 1.0,
        }
    }
}

impl ChamberSettings {
    /// The settings from a station list entry's members.
    pub fn from_entry(o: &Map<String, Value>) -> Result<ChamberSettings, String> {
        let num = |k: &str, d: f64, positive: bool| -> Result<f64, String> {
            match o.get(k) {
                None => Ok(d),
                Some(v) => v
                    .as_f64()
                    .filter(|x| x.is_finite() && (!positive || *x > 0.0))
                    .ok_or_else(|| {
                        format!(
                            "\"{k}\" is a number{}",
                            if positive { " above 0" } else { "" }
                        )
                    }),
            }
        };
        let start_c = num("start_c", 20.0, false)?;
        Ok(ChamberSettings {
            start_c,
            setpoint_c: num("setpoint_c", start_c, false)?,
            tau_s: num("tau_s", 60.0, true)?,
            speed: num("speed", 1.0, true)?,
        })
    }
}

/// The simulated chamber.
pub struct SimulatedChamber {
    s: ChamberSettings,
    temperature_c: f64,
    setpoint_c: f64,
    at: Instant,
    failed: bool,
    stalled: bool,
}

impl SimulatedChamber {
    pub fn new(s: ChamberSettings) -> SimulatedChamber {
        SimulatedChamber {
            s,
            temperature_c: s.start_c,
            setpoint_c: s.setpoint_c,
            at: Instant::now(),
            failed: false,
            stalled: false,
        }
    }

    /// Bring the temperature up to now.
    fn advance(&mut self) {
        let now = Instant::now();
        let dt = now.duration_since(self.at).as_secs_f64() * self.s.speed;
        self.at = now;
        if !self.stalled {
            let k = (-dt / self.s.tau_s).exp();
            self.temperature_c = self.setpoint_c + (self.temperature_c - self.setpoint_c) * k;
        }
    }
}

impl Instrument for SimulatedChamber {
    fn driver(&self) -> &'static str {
        DRIVER
    }

    fn commands(&self) -> Vec<CommandSpec> {
        vec![
            CommandSpec::new("set_temperature", &[("c", ArgType::Number)]),
            CommandSpec::new("fail", &[]),
            CommandSpec::new("stall", &[]),
            CommandSpec::new("recover", &[]),
        ]
    }

    fn readings(&self) -> Vec<ReadingSpec> {
        vec![
            ReadingSpec::new("temperature_c", "degC"),
            ReadingSpec::new("setpoint_c", "degC"),
        ]
    }

    fn action(&mut self, command: &str, args: &Map<String, Value>) -> Result<Value, Error> {
        self.advance();
        match command {
            "recover" => {
                self.failed = false;
                self.stalled = false;
                return Ok(json!("recovered"));
            }
            _ if self.failed => {
                return Err(Error::Failed(
                    "the simulated chamber was told to fail".into(),
                ))
            }
            _ => {}
        }
        match command {
            "set_temperature" => {
                let c = args
                    .get("c")
                    .and_then(Value::as_f64)
                    .unwrap_or(self.setpoint_c);
                self.setpoint_c = c;
                Ok(json!({"setpoint_c": c}))
            }
            "fail" => {
                self.failed = true;
                Ok(json!("failing"))
            }
            "stall" => {
                self.stalled = true;
                Ok(json!("stalled"))
            }
            other => Err(Error::BadCommand(format!(
                "the simulated chamber has no command \"{other}\""
            ))),
        }
    }

    fn read(&mut self) -> Result<Vec<(String, f64)>, Error> {
        self.advance();
        if self.failed {
            return Err(Error::Failed(
                "the simulated chamber was told to fail".into(),
            ));
        }
        Ok(vec![
            ("temperature_c".into(), self.temperature_c),
            ("setpoint_c".into(), self.setpoint_c),
        ])
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn it_settles_toward_the_setpoint_and_stalls_and_fails_when_told() {
        let mut c = SimulatedChamber::new(ChamberSettings {
            tau_s: 1.0,
            speed: 100.0,
            ..ChamberSettings::default()
        });
        let mut args = Map::new();
        args.insert("c".into(), json!(30.0));
        c.action("set_temperature", &args).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(100));
        let t = c.read().unwrap()[0].1;
        assert!(
            (t - 30.0).abs() < 0.01,
            "settled after 10 time constants: {t}"
        );
        c.action("stall", &Map::new()).unwrap();
        let t = c.read().unwrap()[0].1;
        args.insert("c".into(), json!(10.0));
        c.action("set_temperature", &args).unwrap();
        std::thread::sleep(std::time::Duration::from_millis(50));
        let stalled = c.read().unwrap()[0].1;
        assert_eq!(stalled, t, "stalled");
        c.action("fail", &Map::new()).unwrap();
        assert!(matches!(c.read(), Err(Error::Failed(_))));
        assert!(c.action("set_temperature", &args).is_err());
        c.action("recover", &Map::new()).unwrap();
        assert!(c.read().is_ok());
    }
}
