//! Which channel-table row is on which input, and how the input is set for it.
//!
//! Enabled rows are taken in table order, and each takes the next physical input. An
//! input gets the module's smallest range that covers the row's volts. The row's
//! interface sets the front end and nothing else: `Iepe` is the current supply on with
//! the 0.7 Hz high-pass, `SingleEnded` is the supply off and DC. The module streams
//! volts, and the row's sensitivity is applied here, once.
//!
//! A row that cannot be done is refused by its number, never dropped or changed.

use crate::shown::{is_shown, Feature};
use hertzforge_channel_table::{ChannelRole, ChannelTable, Interface};
use hertzforge_hal::HalError;
use hertzforge_lanxi_proto::{InputChannel, ModuleInfo};

/// The high-pass of an IEPE input, the lowest there is above DC (page 29).
pub const IEPE_FILTER: &str = "0.7 Hz";

// A row at exactly a range's edge (1 V from 10 mV/g x 100 g) must not fall to the next
// range on rounding.
const RANGE_TOLERANCE: f64 = 1e-9;

/// One input row on one input.
#[derive(Debug, Clone, PartialEq)]
pub struct LanXiInput {
    /// `<device>/ai<n>`.
    pub physical: String,
    /// Which of the station's modules it is on, the first 0.
    pub module: usize,
    /// The channel-table row.
    pub row: u32,
    pub iepe: bool,
    /// Row sensitivity in mV per engineering unit. Never zero.
    pub sensitivity_mv_per_eu: f64,
    /// Full scale in the row's engineering unit.
    pub max_eu: f64,
    /// The module's range for the row, volts.
    pub range_v: f64,
    /// How the module is told to set it.
    pub setup: InputChannel,
}

impl LanXiInput {
    /// Volts to the row's engineering unit, written exactly as
    /// `hertzforge_dsp::eu::volts_to_eu` writes it.
    #[inline]
    pub fn to_eu(&self, volts: f64) -> f64 {
        volts * 1000.0 / self.sensitivity_mv_per_eu
    }

    /// The row's full scale in volts.
    pub fn full_scale_v(&self) -> f64 {
        self.max_eu * self.sensitivity_mv_per_eu / 1000.0
    }
}

/// The module and the input number in `<device>/ai<n>`. 1 is the first input, as the
/// module counts them.
fn input_number(modules: &[(&str, &ModuleInfo)], physical: &str) -> Result<(usize, u32), HalError> {
    let found = physical.rsplit_once('/').and_then(|(device, ch)| {
        let module = modules.iter().position(|(d, _)| *d == device)?;
        let n = ch.strip_prefix("ai")?.parse().ok().filter(|n| *n >= 1)?;
        Some((module, n))
    });
    found.ok_or_else(|| {
        let expected: Vec<String> = modules.iter().map(|(d, _)| format!("{d}/ai1")).collect();
        HalError::Config(format!(
            "physical channel {physical:?} is not an input of this LAN-XI station; expected {} \
             and up",
            expected.join(" or ")
        ))
    })
}

/// Put the table's enabled rows on `physicals`, inputs of `modules`, as each module says
/// it can do them.
pub fn plan_from_table(
    table: &ChannelTable,
    modules: &[(&str, &ModuleInfo)],
    physicals: &[String],
) -> Result<Vec<LanXiInput>, HalError> {
    let mut plan: Vec<LanXiInput> = Vec::new();
    for ch in table.channels.iter().filter(|c| c.enabled) {
        let refuse = |why: String| {
            Err(HalError::Config(format!(
                "channel-table row {}: {why}",
                ch.index
            )))
        };
        if ch.role == ChannelRole::Drive {
            return refuse("it is a drive row, and this LAN-XI backend has no outputs".into());
        }
        let Some(physical) = physicals.get(plan.len()) else {
            return refuse(format!(
                "it is enabled input row {} and {} input(s) were assigned",
                plan.len() + 1,
                physicals.len()
            ));
        };
        let (module, channel) = input_number(modules, physical)?;
        let info = modules[module].1;
        if channel > info.number_of_input_channels {
            return refuse(format!(
                "the module has no input {channel}; it has {}, counted from 1",
                info.number_of_input_channels
            ));
        }
        if let Some(other) = plan
            .iter()
            .find(|p| (p.module, p.setup.channel) == (module, channel))
        {
            return refuse(format!("{physical} is already on row {}", other.row));
        }
        if !(ch.sensitivity_mv_per_eu.is_finite() && ch.sensitivity_mv_per_eu > 0.0) {
            return refuse(format!(
                "its sensitivity is {} mV/EU; it must be above zero",
                ch.sensitivity_mv_per_eu
            ));
        }
        let volts = ch.range_max * ch.sensitivity_mv_per_eu / 1000.0;
        if !(volts.is_finite() && volts > 0.0) {
            return refuse(format!(
                "its full scale is {volts} V; it must be above zero"
            ));
        }
        let Some((range, range_v)) = info.range_for(volts * (1.0 - RANGE_TOLERANCE)) else {
            return refuse(format!(
                "it needs {volts} V full scale, and the module's ranges are {:?}",
                info.supported_ranges
            ));
        };
        let iepe = ch.interface == Interface::Iepe;
        let kind = &info.module.kind.number;
        if iepe && !is_shown(kind, &info.module.version.firmware, Feature::Ccld) {
            return refuse(format!(
                "it is an IEPE row, and the sensor current has not been shown to work on a \
                 type {kind} with firmware {}",
                info.module.version.firmware
            ));
        }
        let filter = if iepe { IEPE_FILTER } else { "DC" };
        if !info.supported_filters.iter().any(|f| f == filter) {
            return refuse(format!(
                "it needs the {filter:?} filter, and the module's are {:?}",
                info.supported_filters
            ));
        }
        plan.push(LanXiInput {
            physical: physical.clone(),
            module,
            row: ch.index,
            iepe,
            sensitivity_mv_per_eu: ch.sensitivity_mv_per_eu,
            max_eu: ch.range_max,
            range_v,
            setup: InputChannel {
                channel,
                range: range.to_string(),
                filter: filter.to_string(),
                ccld: iepe,
                floating: false,
            },
        });
    }
    if plan.is_empty() {
        return Err(HalError::Config("no input row is enabled".into()));
    }
    for (k, (device, _)) in modules.iter().enumerate() {
        if !plan.iter().any(|p| p.module == k) {
            return Err(HalError::Config(format!(
                "no enabled row is on the LAN-XI module at {device}; take it out of the station, \
                 or put a row on it"
            )));
        }
    }
    Ok(plan)
}
