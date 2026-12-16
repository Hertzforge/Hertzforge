//! The DT9837A channel plan: which channel-table row is on which physical channel,
//! with which range, coupling and IEPE setting.

use crate::driver::InputRange;
use crate::error::DtError;
use hertzforge_channel_table::ChannelTable;

/// Which front end an input row asks for.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum DtInterface {
    /// IEPE current on, AC coupled.
    Iepe,
    /// IEPE current off, DC coupled.
    SingleEnded,
}

/// One input row bound to one physical input.
#[derive(Debug, Clone, PartialEq)]
pub struct DtInput {
    /// `<device>/ai<n>`.
    pub physical: String,
    /// The input number, 0 to 3.
    pub channel: u32,
    pub interface: DtInterface,
    /// The card's range for this row.
    pub range: InputRange,
    /// Row sensitivity in mV per engineering unit. Never zero.
    pub sensitivity_mv_per_eu: f64,
    /// Full scale in the row's engineering unit.
    pub max_eu: f64,
    /// The channel-table row, when there is one.
    pub table_index: Option<u32>,
}

/// The drive row bound to the output.
#[derive(Debug, Clone, PartialEq)]
pub struct DtOutput {
    /// `<device>/ao0`.
    pub physical: String,
    /// The channel-table row, when there is one.
    pub table_index: Option<u32>,
    /// The row's volts ceiling, at most 10 V.
    pub ceiling_v: f64,
}

/// The plan a [`crate::Dt9837Backend`] runs: one module, up to four inputs, at
/// most one output. The rate is not here; it rides the acquisition request.
#[derive(Debug, Clone, PartialEq)]
pub struct DtConfig {
    /// The device id every physical channel names.
    pub device: String,
    pub inputs: Vec<DtInput>,
    pub output: Option<DtOutput>,
    /// Drive queued ahead of the output's committed lead, in blocks.
    pub lookahead_blocks: usize,
}

impl DtConfig {
    /// A plan straight from physical channel ids: every input single-ended on
    /// the +/-10 V range in volts (1000 mV per unit), the output with a 10 V
    /// ceiling.
    pub fn from_physical(inputs: &[String], outputs: &[String]) -> Result<DtConfig, DtError> {
        let _ = (inputs, outputs);
        todo!()
    }
}

/// Build a plan from a channel table plus explicit physical-channel lists.
pub fn plan_from_table(
    table: &ChannelTable,
    inputs: &[String],
    outputs: &[String],
) -> Result<DtConfig, DtError> {
    let _ = (table, inputs, outputs);
    todo!()
}
