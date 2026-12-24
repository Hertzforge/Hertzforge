//! Which channel-table row is on which input, and how the input is set for it.
//!
//! Enabled rows are taken in table order, and each takes the next physical input. An
//! input gets the module's smallest range that covers the row's volts. The row's
//! interface sets the front end and nothing else: `Iepe` is the current supply on with
//! the 0.7 Hz high-pass, `SingleEnded` is the supply off and DC. The module streams
//! volts, and the row's sensitivity is applied here, once.
//!
//! A drive row goes to an output, and only where that output has been measured
//! ([`crate::shown`]).
//!
//! A row that cannot be done is refused by its number, never dropped or changed.

use crate::shown::{is_shown, shown_output, Feature, ShownOutput};
use hertzforge_channel_table::{ChannelRole, ChannelTable, Interface};
use hertzforge_hal::HalError;
use hertzforge_lanxi_proto::{InputChannel, ModuleInfo};
use std::time::Duration;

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

/// A drive row on an output.
#[derive(Debug, Clone, PartialEq)]
pub struct LanXiOutput {
    /// `<device>/ao<n>`.
    pub physical: String,
    /// Which of the station's modules it is on.
    pub module: usize,
    pub row: u32,
    /// 1 is the first.
    pub number: u32,
    /// The most the row allows, volts. What is written past it is held to it.
    pub ceiling_v: f64,
    pub shown: &'static ShownOutput,
    /// The longest from the command that starts the outputs to its first sample.
    pub start_within: Duration,
}

/// The module and the number in `<device>/ai<n>` or `<device>/ao<n>`, `kind` saying which.
/// 1 is the first, as the module counts them.
fn channel_number(
    modules: &[(&str, &ModuleInfo)],
    physical: &str,
    kind: &str,
) -> Result<(usize, u32), HalError> {
    let found = physical.rsplit_once('/').and_then(|(device, ch)| {
        let module = modules.iter().position(|(d, _)| *d == device)?;
        let n = ch.strip_prefix(kind)?.parse().ok().filter(|n| *n >= 1)?;
        Some((module, n))
    });
    found.ok_or_else(|| {
        let expected: Vec<String> = modules
            .iter()
            .map(|(d, _)| format!("{d}/{kind}1"))
            .collect();
        HalError::Config(format!(
            "physical channel {physical:?} is not an {} of this LAN-XI station; expected {} \
             and up",
            if kind == "ai" { "input" } else { "output" },
            expected.join(" or ")
        ))
    })
}

/// Put the table's enabled drive rows on `outputs`, in the order of the rows.
pub fn plan_outputs(
    table: &ChannelTable,
    modules: &[(&str, &ModuleInfo)],
    outputs: &[String],
) -> Result<Vec<LanXiOutput>, HalError> {
    let drives = |c: &&hertzforge_channel_table::Channel| c.enabled && c.role == ChannelRole::Drive;
    let mut plan: Vec<LanXiOutput> = Vec::new();
    for ch in table.channels.iter().filter(drives) {
        let refuse = |why: String| {
            Err(HalError::Config(format!(
                "channel-table row {}: {why}",
                ch.index
            )))
        };
        let Some(physical) = outputs.get(plan.len()) else {
            return refuse("it is a drive row, and no LAN-XI output was assigned".into());
        };
        let (module, number) = channel_number(modules, physical, "ao")?;
        let info = modules[module].1;
        if number > info.number_of_output_channels {
            return refuse(format!(
                "the module has no output {number}; it has {}",
                info.number_of_output_channels
            ));
        }
        let same = |p: &&LanXiOutput| (p.module, p.number) == (module, number);
        if let Some(other) = plan.iter().find(same) {
            return refuse(format!("{physical} is already on row {}", other.row));
        }
        let (kind, firmware) = (&info.module.kind.number, &info.module.version.firmware);
        let shown = shown_output(kind, firmware).filter(|s| number <= s.outputs);
        let Some(shown) = shown else {
            return refuse(format!(
                "it is a drive row, and output {number} of a type {kind} with firmware \
                 {firmware} has not been measured: how many volts it gives, how soon it stops, \
                 and that it goes to zero by itself when the network is lost. Until then nothing \
                 drives it"
            ));
        };
        let start_within = if modules.len() == 1 {
            shown.start_within
        } else if let Some(within) = shown.start_together_within {
            within
        } else {
            return refuse(format!(
                "it is a drive row, and whether the outputs of a type {kind} with firmware \
                 {firmware} start together with those of other modules has not been measured. It \
                 drives by itself only"
            ));
        };
        let ceiling_v = ch.range_max * ch.sensitivity_mv_per_eu / 1000.0;
        if !(ceiling_v > 0.0 && ceiling_v <= shown.full_scale_v) {
            return refuse(format!(
                "its limit is {ceiling_v} V; the output gives up to {} V, and the limit must be \
                 above zero",
                shown.full_scale_v
            ));
        }
        plan.push(LanXiOutput {
            physical: physical.clone(),
            module,
            row: ch.index,
            number,
            ceiling_v,
            shown,
            start_within,
        });
    }
    Ok(plan)
}

/// Put the table's enabled input rows on `physicals`, inputs of `modules`, as each module says
/// it can do them.
pub fn plan_from_table(
    table: &ChannelTable,
    modules: &[(&str, &ModuleInfo)],
    physicals: &[String],
) -> Result<Vec<LanXiInput>, HalError> {
    let mut plan: Vec<LanXiInput> = Vec::new();
    let inputs = |c: &&hertzforge_channel_table::Channel| c.enabled && c.role != ChannelRole::Drive;
    for ch in table.channels.iter().filter(inputs) {
        let refuse = |why: String| {
            Err(HalError::Config(format!(
                "channel-table row {}: {why}",
                ch.index
            )))
        };
        let Some(physical) = physicals.get(plan.len()) else {
            return refuse(format!(
                "it is enabled input row {} and {} input(s) were assigned",
                plan.len() + 1,
                physicals.len()
            ));
        };
        let (module, channel) = channel_number(modules, physical, "ai")?;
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
                "no enabled input row is on the LAN-XI module at {device}; take it out of the \
                 station, or put one on it. A module that drives needs one as well"
            )));
        }
    }
    Ok(plan)
}
