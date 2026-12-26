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
#[cfg(test)]
mod hardware_tests;
pub mod records;
pub mod run;
#[cfg(test)]
mod run_tests;
pub mod view;

use crate::mimo::adapter::{sim_plant_for, sim_size, sim_sizes_words};
use crate::protocol::{ErrorCode, MethodError};
use crate::sim_plant::PlantFile;
use crate::station::{sim_spec, SIM_INPUTS, SIM_OUTPUTS};
use hertzforge_channel_table::ChannelTable;
use hertzforge_module_abi::StationClass;
use hertzforge_station::SimPlantSpec;

/// Whether the Model Finder may drive the selected station: the one check behind every
/// verb that starts or resumes it (`arm`, `start` and `release`), and the configuration
/// check's `runs_here`. Only the simulator passes, whatever is configured or switched:
/// the over-test experiment failed on structures with steep, lightly damped resonances.
/// `docs/model-finder.md` lists the four things that must be true before this changes;
/// meeting them is not itself leave to change it.
///
/// It is the one place this is decided. A run opens its station with the [`Cleared`] given
/// here and with nothing else, so a station that did not pass cannot be opened.
pub fn simulator_only(class: StationClass) -> Result<Cleared, MethodError> {
    if class == StationClass::HertzforgeSim {
        return Ok(Cleared { class });
    }
    Err(MethodError::named(
        ErrorCode::Refused,
        "simulator_only",
        "The Model Finder runs only on the simulator. Select the simulator to run it.",
    ))
}

/// The word of [`simulator_only`] that a station of this class may be driven. Nothing else
/// in a build of the service makes one.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Cleared {
    class: StationClass,
}

impl Cleared {
    /// The class it was given for: a station of another is not opened with it.
    pub fn class(self) -> StationClass {
        self.class
    }

    /// Clear an emulated station, for this crate's own unit tests of the hardware path. The
    /// compiler leaves it out of every library and every program, debug or release.
    #[cfg(test)]
    pub(crate) fn emulated(class: StationClass) -> Cleared {
        assert!(
            class.is_hardware() && !crate::station::is_physical(class),
            "a test drives no hardware: {class:?}"
        );
        Cleared { class }
    }
}

/// The simulator a run plays: with several drives what a test with several drives plays,
/// and with one what the single-drive tests play, so a stored model and the test that
/// starts from it meet the same structure. Otherwise why it has none of the table's size.
pub fn sim_station(
    given: Option<&PlantFile>,
    fs_hz: f64,
    table: &ChannelTable,
) -> Result<SimPlantSpec, MethodError> {
    let (gauges, drives) = sim_size(table);
    let bank = drives == SIM_OUTPUTS as usize && gauges <= SIM_INPUTS as usize;
    if given.is_none() && bank {
        return Ok(sim_spec(fs_hz, None, None));
    }
    if given.is_some() || sim_plant_for(gauges, drives).is_some() {
        return crate::mimo::adapter::sim_station(given, fs_hz, table);
    }
    let count = |n: usize, one: &str| format!("{n} {one}{}", if n == 1 { "" } else { "s" });
    Err(MethodError::named(
        ErrorCode::Refused,
        "arm_refused",
        format!(
            "The simulator has no test structure with {} and {}. With 1 drive it takes 1 to \
             {SIM_INPUTS} gauges, and with more it has {} (gauges by drives): turn on that many \
             rows in the channel table, or give the simulator a structure of your own from a \
             project.",
            count(gauges, "gauge"),
            count(drives, "drive"),
            sim_sizes_words()
        ),
    ))
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_channel_table::ChannelRole;
    use hertzforge_station::{SimPlant, SimStandardPlant};

    /// A table with one drive plays what the single-drive tests play, one with several what
    /// a test with several drives plays, and a size the simulator has none of is said with
    /// the sizes it has.
    #[test]
    fn a_table_plays_what_the_tests_play_and_an_odd_one_is_told_the_sizes() {
        let table = |gauges: u32, drives: u32| {
            let channels = (1..=gauges + drives).map(|i| {
                let mut c = hertzforge_channel_table::Channel::new(i);
                c.enabled = true;
                c.role = if i > gauges {
                    ChannelRole::Drive
                } else {
                    ChannelRole::Control
                };
                c
            });
            ChannelTable {
                channels: channels.collect(),
                ..ChannelTable::default()
            }
        };
        let on = |g, d| sim_station(None, 4096.0, &table(g, d));
        for gauges in [1, 2, 3, 8] {
            assert_eq!(on(gauges, 1).unwrap().plant, SimPlant::Resonators);
        }
        let (own, tests) = (on(4, 4).unwrap(), table(4, 4));
        let tests = crate::mimo::adapter::sim_station(None, 4096.0, &tests).unwrap();
        assert_eq!(own.plant, SimPlant::Modal(SimStandardPlant::Modal4x4));
        assert_eq!((own.plant, own.seed), (tests.plant, tests.seed));
        let words = on(3, 2).unwrap_err().message;
        assert!(words.contains("3 gauges and 2 drives"), "{words}");
        assert!(
            words.contains("With 1 drive it takes 1 to 8 gauges"),
            "{words}"
        );
        assert!(
            words.contains("4 by 4, 12 by 6, 24 by 24 or 72 by 24"),
            "{words}"
        );
        assert!(on(9, 1)
            .unwrap_err()
            .message
            .contains("9 gauges and 1 drive"));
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
