//! Model Finder (schema/PROTOCOL.md, "Model Finder"; docs/model-finder-service.md): a
//! test that measures how a test article answers its drives at rising levels and stores
//! what it learned as an article model.
//!
//! - [`ceiling`]: the ceiling a person types for an article, and the rule that asks for it;
//! - [`config`]: the configuration as sent, its checks, and the engine's setup;
//! - [`view`]: what the engine holds, as the protocol says it;
//! - [`run`]: the run and its thread, which steps the engine and writes the record;
//! - [`records`]: what a run leaves in its run folder;
//! - [`caller`]: a run as one step of a series, with a stop for the caller.
//!
//! The measurement is `hertzforge-model-finder`'s. Only [`config`], [`view`] and [`run`]
//! touch it.

pub mod caller;
pub mod ceiling;
#[cfg(test)]
mod ceiling_tests;
pub mod config;
#[cfg(debug_assertions)]
#[doc(hidden)]
pub mod fault_injection;
pub mod records;
pub mod run;
#[cfg(test)]
mod run_tests;
pub mod view;

use crate::protocol::{ErrorCode, MethodError};
use hertzforge_module_abi::StationClass;
use hertzforge_station::SimStandardPlant;

/// Whether the Model Finder may drive the selected station: the one check behind every
/// verb that starts or resumes it (`arm`, `start` and `release`), and the configuration
/// check's `runs_here`. Only the simulator passes, whatever is configured or switched:
/// the over-test experiment failed on structures with steep, lightly damped resonances.
/// `docs/model-finder.md` lists the four things that must be true before this changes;
/// meeting them is not itself leave to change it.
pub fn simulator_only(class: StationClass) -> Result<(), MethodError> {
    if class == StationClass::HertzforgeSim {
        return Ok(());
    }
    Err(MethodError::named(
        ErrorCode::Refused,
        "simulator_only",
        "The Model Finder runs only on the simulator. Select the simulator to run it.",
    ))
}

/// The structure the simulator plays a table of `inputs` gauges by `drives` drives on
/// when the station holds none of its own, or why it has none of that size.
pub fn sim_structure(inputs: usize, drives: usize) -> Result<SimStandardPlant, String> {
    let known = || {
        SimStandardPlant::SMALL
            .into_iter()
            .chain(SimStandardPlant::ALL)
    };
    if let Some(p) = known().find(|p| p.dims() == (inputs, drives)) {
        return Ok(p);
    }
    let count = |n: usize, one: &str| format!("{n} {one}{}", if n == 1 { "" } else { "s" });
    let mut sizes: Vec<String> = Vec::new();
    for (i, d) in known().map(SimStandardPlant::dims) {
        let words = format!("{i} by {d}");
        if !sizes.contains(&words) {
            sizes.push(words);
        }
    }
    let last = sizes.pop().unwrap_or_default();
    Err(format!(
        "The simulator has no test structure with {} and {}. It has {} or {last} (gauges by \
         drives): turn on that many rows in the channel table, or give the simulator a \
         structure of your own from a project.",
        count(inputs, "gauge"),
        count(drives, "drive"),
        sizes.join(", ")
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The one-drive table a first setup starts with has a structure to run on, and a
    /// size the simulator has none of is said with the sizes it has.
    #[test]
    fn a_small_table_has_a_structure_and_an_odd_one_is_told_the_sizes() {
        assert_eq!(sim_structure(1, 1), Ok(SimStandardPlant::Modal1x1));
        assert_eq!(sim_structure(2, 1), Ok(SimStandardPlant::Modal2x1));
        assert_eq!(sim_structure(4, 4), Ok(SimStandardPlant::Modal4x4));
        let words = sim_structure(3, 2).unwrap_err();
        assert!(words.contains("3 gauges and 2 drives"), "{words}");
        assert!(
            words.contains("1 by 1, 2 by 1, 4 by 4, 12 by 6, 24 by 24 or 72 by 24"),
            "{words}"
        );
    }

    #[test]
    fn only_the_simulator_may_run_a_model_finder() {
        assert!(simulator_only(StationClass::HertzforgeSim).is_ok());
        for class in [
            StationClass::NiReal,
            StationClass::NiSimulated,
            StationClass::Dt9837Real,
            StationClass::Dt9837Emulated,
            StationClass::LanxiReal,
            StationClass::LanxiEmulated,
        ] {
            let e = simulator_only(class).unwrap_err();
            assert_eq!(e.reason, Some("simulator_only"), "{class:?}");
        }
    }
}
