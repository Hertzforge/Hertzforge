//! Running a signed test series by rules (docs/series.md): the state machine that
//! says which step comes next, the rule for every outcome, the two signatures, and
//! the record of every decision. It decides and carries nothing out: the caller asks
//! [`Runner::begin`] for the next [`Act`], carries it out and gives the [`Outcome`]
//! to [`Runner::answer`].
//!
//! It lives beside [`crate::sequence`] because it is built on it: the signed tests
//! are a sequence read by [`crate::sequence::parse`], setups are named by
//! [`crate::approvals::digest`], what a setup may not change is
//! [`crate::seat_protected`]'s list, and a run's recipes are judged by
//! [`crate::sequence::judge_recipe_verdict`]. The check is an entry of the article
//! model's ledger, with its own verdicts and alarms.
//!
//! Pure, as [`crate::sequence`] and [`crate::approvals`] are: no clock, no file, no
//! socket, no thread and no control service (`tests/series_rules.rs` holds it to that).

mod ending;
pub mod given;
pub mod reading;
pub mod rules;
pub mod runner;
pub mod sheet;
pub mod signing;
pub mod table;
pub mod tailored;

pub use ending::TestEnd;
pub use given::Given;
pub use rules::{Choice, Rule};
pub use runner::{
    drive, Act, Decision, Next, Outcome, Runner, State, Station, Stop, StopAnswer, When,
};
pub use signing::{Actor, Phase, Refused, Signature, Signer};
pub use tailored::{Change, Curve, Prediction, Tailored};
