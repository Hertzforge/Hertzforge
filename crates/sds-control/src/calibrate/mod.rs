//! Station calibration in the control service (docs/calibration-record.md, "The
//! Procedure"): the procedure of `hertzforge-calibration` run against the
//! station and a reference meter.
//!
//! - [`bench`]: the simulated calibration bench, the station a calibration runs on
//!   when the simulator is selected.
//! - [`station`]: the station as the procedure drives it, through the engine.
//! - [`meter`]: the reference meter, through its commands.
//! - [`run`]: a run, on a thread of its own.
//! - [`sensor`]: the station as the sensor procedure drives it, a closed loop on
//!   the reference's input, and the simulated calibration stack.
//! - [`sensor_run`]: a sensor calibration run (`calibrate.sensor.*`).

pub mod bench;
pub mod meter;
pub mod run;
pub mod sensor;
pub mod sensor_run;
pub mod station;
