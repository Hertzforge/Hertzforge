//! Model Finder (schema/PROTOCOL.md, "Model Finder"; docs/model-finder-service.md): a
//! test that measures how a test article answers its drives at rising levels and stores
//! what it learned as an article model.
//!
//! - [`config`]: the configuration as sent, its checks, and the engine's setup;
//! - [`view`]: what the engine holds, as the protocol says it;
//! - [`run`]: the run and its thread, which steps the engine and writes the record;
//! - [`records`]: what a run leaves in its run folder;
//! - [`caller`]: a run as one step of a series, with a stop for the caller.
//!
//! The measurement is `hertzforge-model-finder`'s. Only [`config`], [`view`] and [`run`]
//! touch it.

pub mod caller;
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

/// Whether the Model Finder may drive the selected station: the one check behind every
/// verb that starts or resumes it (`arm`, `start` and `release`), and the configuration
/// check's `runs_here`. Only the simulator passes, whatever is configured or switched:
/// the experiment that shows a burst's worst line is bounded has not been repeated
/// independently yet. To allow another station, change this function and nothing else.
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

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_the_simulator_may_run_a_model_finder() {
        assert!(simulator_only(StationClass::HertzforgeSim).is_ok());
        for class in [
            StationClass::NiReal,
            StationClass::NiSimulated,
            StationClass::Dt9837Real,
            StationClass::Dt9837Emulated,
        ] {
            let e = simulator_only(class).unwrap_err();
            assert_eq!(e.reason, Some("simulator_only"), "{class:?}");
        }
    }
}
