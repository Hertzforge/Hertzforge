//! `hertzforge-calibration` - station calibration records and the arithmetic
//! behind them.
//!
//! A station is calibrated against a reference meter: its drive outputs first,
//! measured by the meter, then its inputs, fed by a drive output while the
//! meter reads the same node, so each input is compared with the meter and the
//! drive's own error drops out. This crate holds everything about that which is
//! not hardware:
//!
//! - [`record`]: the calibration record (`schema/calibration.schema.json`), one
//!   file per calibration or verification, never edited;
//! - [`spec`]: published accuracy specifications as data, one file per hardware
//!   model, so nothing here knows a particular device or meter;
//! - [`uncertainty`]: a point's uncertainty budget, its test uncertainty ratio,
//!   and the decision rule that turns an error into a pass, a fail or a
//!   conditional result;
//! - [`correction`]: the gain and offset a channel is corrected by, in volts,
//!   and the fit that finds them;
//! - [`status`]: which record applies to the hardware bound now, and whether it
//!   is in date;
//! - [`store`]: the station's records on disk;
//! - [`procedure`]: the plan of steps and the session that walks it, over a
//!   station and a meter it is handed, through to the record;
//! - [`date`]: calendar dates;
//! - [`sensor`]: accelerometers calibrated or checked by comparison with a
//!   reference accelerometer, and their records
//!   (`schema/sensor-calibration.schema.json`).
//!
//! Corrections are applied, and the status is acted on, by the station; the
//! control service runs the procedure against the real station and meter. A record states
//! that it is traceable through the reference instruments it names. It is not
//! an accredited certificate unless the laboratory that issues it is accredited
//! for the work.

pub mod correction;
pub mod date;
pub mod procedure;
pub mod record;
pub mod sensor;
pub mod spec;
pub mod status;
pub mod store;
pub mod uncertainty;

pub use correction::{Bounds, Correction};
pub use date::Date;
pub use record::{ChannelRef, Direction, Kind, Record};
pub use spec::{Coupling, Function, Spec};
pub use status::{assess, Assessment, MatchBy, Policy, State};
pub use uncertainty::{DecisionRule, Term, Tolerance, Verdict};
