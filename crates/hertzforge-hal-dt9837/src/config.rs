//! The DT9837A channel plan: which channel-table row is on which physical channel,
//! with which range, coupling and IEPE setting.
//!
//! The module has four inputs (`<device>/ai0` to `<device>/ai3`) and one output
//! (`<device>/ao0`). An input row gets the smaller of the card's two ranges that
//! covers its volts (`range_max` times `sensitivity_mv_per_eu`, as the NI backend
//! computes it); a row needing more than 10 V is refused by name, because the
//! card would clip it. The row's interface picks the front end and nothing else:
//! `Iepe` turns the current on and couples AC, `SingleEnded` turns it off and
//! couples DC. Scaling is the row's sensitivity alone, whichever front end.

use crate::driver::{Coupling, InputRange, InputSetup};
use crate::error::DtError;
use hertzforge_channel_table::{ChannelRole, ChannelTable, Interface};

/// Inputs on one module.
pub const MAX_INPUTS: usize = 4;
/// Outputs on one module.
pub const MAX_OUTPUTS: usize = 1;
/// The output's full scale, volts.
pub const OUTPUT_RANGE_V: f64 = 10.0;
/// Drive blocks queued ahead of the output's committed lead, by default.
pub const DEFAULT_LOOKAHEAD_BLOCKS: usize = 2;

// A row computed at exactly a range's edge (1 V from 10 mV/g x 100 g) must not
// fall to the bigger range on rounding.
const RANGE_TOLERANCE: f64 = 1e-9;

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

impl DtInput {
    /// Volts to the row's engineering unit: `v * 1000 / sensitivity`, written
    /// exactly as `hertzforge_dsp::eu::volts_to_eu` writes it.
    #[inline]
    pub fn to_eu(&self, volts: f64) -> f64 {
        volts * 1000.0 / self.sensitivity_mv_per_eu
    }

    /// The row's full scale in volts.
    pub fn range_volts(&self) -> f64 {
        self.max_eu * self.sensitivity_mv_per_eu / 1000.0
    }

    /// The front end the card is set to for this row.
    pub fn setup(&self) -> InputSetup {
        match self.interface {
            DtInterface::Iepe => InputSetup {
                range: self.range,
                coupling: Coupling::Ac,
                iepe: true,
            },
            DtInterface::SingleEnded => InputSetup {
                range: self.range,
                coupling: Coupling::Dc,
                iepe: false,
            },
        }
    }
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
        let mut ins = Vec::new();
        for p in inputs {
            ins.push(DtInput {
                physical: p.clone(),
                channel: 0,
                interface: DtInterface::SingleEnded,
                range: InputRange::Bip10V,
                sensitivity_mv_per_eu: 1000.0,
                max_eu: OUTPUT_RANGE_V,
                table_index: None,
            });
        }
        let output = match outputs {
            [] => None,
            [p] => Some(DtOutput {
                physical: p.clone(),
                table_index: None,
                ceiling_v: OUTPUT_RANGE_V,
            }),
            _ => return Err(too_many_outputs(outputs.len())),
        };
        finish(ins, output)
    }

    /// The physical input ids, in plan order.
    pub fn input_physicals(&self) -> Vec<String> {
        self.inputs.iter().map(|i| i.physical.clone()).collect()
    }

    /// The physical output ids, in plan order.
    pub fn output_physicals(&self) -> Vec<String> {
        self.output.iter().map(|o| o.physical.clone()).collect()
    }

    /// Input columns the engine sees (the readback is not one of them).
    pub fn n_inputs(&self) -> usize {
        self.inputs.len()
    }

    /// Output columns the engine writes: 0 or 1.
    pub fn n_outputs(&self) -> usize {
        usize::from(self.output.is_some())
    }

    /// Check what a plan must hold whoever built it.
    pub fn validate(&self) -> Result<(), DtError> {
        if self.inputs.is_empty() {
            return Err(DtError::config(
                "no input channels assigned: the module is clocked by its input scan, so a plan \
                 needs at least one input",
            ));
        }
        if self.inputs.len() > MAX_INPUTS {
            return Err(DtError::config(format!(
                "{} input channels assigned; the DT9837A has {MAX_INPUTS}",
                self.inputs.len()
            )));
        }
        if self.output.is_some() && self.lookahead_blocks == 0 {
            return Err(DtError::config(
                "lookahead_blocks must be at least 1 when the output is configured",
            ));
        }
        let mut seen: Vec<u32> = Vec::new();
        for i in &self.inputs {
            let (dev, ch) = parse_physical(&i.physical, "ai")?;
            if dev != self.device {
                return Err(two_devices(&self.device, &i.physical));
            }
            if ch != i.channel {
                return Err(DtError::config(format!(
                    "input {} is planned as channel {}",
                    i.physical, i.channel
                )));
            }
            if seen.contains(&ch) {
                return Err(DtError::config(format!(
                    "input {} is assigned twice",
                    i.physical
                )));
            }
            seen.push(ch);
            if !(i.sensitivity_mv_per_eu.is_finite() && i.sensitivity_mv_per_eu != 0.0) {
                return Err(DtError::config(format!(
                    "input {} has sensitivity {} mV/EU; the EU conversion divides by it",
                    i.physical, i.sensitivity_mv_per_eu
                )));
            }
            if !(i.max_eu.is_finite() && i.max_eu > 0.0) {
                return Err(DtError::config(format!(
                    "input {} has non-positive full-scale range {}",
                    i.physical, i.max_eu
                )));
            }
        }
        if let Some(o) = &self.output {
            let (dev, _) = parse_physical(&o.physical, "ao")?;
            if dev != self.device {
                return Err(two_devices(&self.device, &o.physical));
            }
            if !(o.ceiling_v.is_finite() && o.ceiling_v > 0.0) {
                return Err(DtError::config(format!(
                    "output {} has a drive ceiling of {} V; it must be above zero",
                    o.physical, o.ceiling_v
                )));
            }
            if o.ceiling_v > OUTPUT_RANGE_V * (1.0 + RANGE_TOLERANCE) {
                return Err(DtError::config(format!(
                    "output {} asks for a {} V drive ceiling; the DT9837A output is +/-10 V",
                    o.physical, o.ceiling_v
                )));
            }
        }
        Ok(())
    }
}

/// The smaller of the card's ranges that covers `volts`, or a refusal naming
/// the row.
pub fn range_for(physical: &str, volts: f64) -> Result<InputRange, DtError> {
    if !(volts.is_finite() && volts > 0.0) {
        return Err(DtError::config(format!(
            "input {physical} has a full scale of {volts} V; it must be above zero"
        )));
    }
    if volts <= InputRange::Bip1V.volts() * (1.0 + RANGE_TOLERANCE) {
        Ok(InputRange::Bip1V)
    } else if volts <= InputRange::Bip10V.volts() * (1.0 + RANGE_TOLERANCE) {
        Ok(InputRange::Bip10V)
    } else {
        Err(DtError::config(format!(
            "input {physical} needs {volts} V full scale; the DT9837A's largest range is \
             +/-10 V, and a row past it would clip at the card"
        )))
    }
}

/// Split `<device>/<kind><n>` into the device and the number, checking the
/// number is one this module has.
pub fn parse_physical(physical: &str, kind: &str) -> Result<(String, u32), DtError> {
    let bad = || {
        let want = if kind == "ai" {
            "<device>/ai0 to <device>/ai3"
        } else {
            "<device>/ao0"
        };
        DtError::config(format!(
            "physical channel {physical:?} is not a DT9837A channel; expected {want}"
        ))
    };
    let (dev, ch) = physical.rsplit_once('/').ok_or_else(bad)?;
    if dev.trim().is_empty() {
        return Err(bad());
    }
    let n: u32 = ch
        .strip_prefix(kind)
        .and_then(|n| n.parse().ok())
        .ok_or_else(bad)?;
    let max = if kind == "ai" {
        MAX_INPUTS as u32
    } else {
        MAX_OUTPUTS as u32
    };
    if n >= max {
        return Err(bad());
    }
    Ok((dev.to_string(), n))
}

fn too_many_outputs(n: usize) -> DtError {
    DtError::config(format!("{n} output channels assigned; the DT9837A has one"))
}

fn two_devices(device: &str, physical: &str) -> DtError {
    DtError::config(format!(
        "{physical} is not on {device}: one backend drives one module, and two modules have \
         no common clock this backend can state"
    ))
}

// Fill in channel numbers and the device from the physical ids, then validate.
fn finish(mut inputs: Vec<DtInput>, output: Option<DtOutput>) -> Result<DtConfig, DtError> {
    let first = inputs
        .first()
        .map(|i| i.physical.clone())
        .or_else(|| output.as_ref().map(|o| o.physical.clone()));
    let device = match first {
        Some(p) => match p.rsplit_once('/') {
            Some((d, _)) => d.to_string(),
            None => parse_physical(&p, "ai").map(|(d, _)| d)?,
        },
        None => String::new(),
    };
    for i in &mut inputs {
        i.channel = parse_physical(&i.physical, "ai")?.1;
    }
    let cfg = DtConfig {
        device,
        inputs,
        output,
        lookahead_blocks: DEFAULT_LOOKAHEAD_BLOCKS,
    };
    cfg.validate()?;
    Ok(cfg)
}

/// Build a plan from a channel table plus explicit physical-channel lists.
///
/// Enabled rows are taken in table order: each input row (control, monitor,
/// reference) takes the next physical input, the drive row takes the output.
/// A row with no physical channel left is refused, never dropped.
pub fn plan_from_table(
    table: &ChannelTable,
    inputs: &[String],
    outputs: &[String],
) -> Result<DtConfig, DtError> {
    let mut ins = Vec::new();
    let mut output: Option<DtOutput> = None;
    for ch in table.channels.iter().filter(|c| c.enabled) {
        match ch.role {
            ChannelRole::Drive => {
                if output.is_some() {
                    return Err(DtError::config(format!(
                        "channel-table row {} is a second enabled drive row; the DT9837A has one \
                         output",
                        ch.index
                    )));
                }
                let physical = outputs.first().ok_or_else(|| {
                    DtError::config(format!(
                        "channel-table row {} is a drive row but no output channel was supplied",
                        ch.index
                    ))
                })?;
                let ceiling_v = ch.range_max * ch.sensitivity_mv_per_eu / 1000.0;
                output = Some(DtOutput {
                    physical: physical.clone(),
                    table_index: Some(ch.index),
                    ceiling_v,
                });
            }
            ChannelRole::Control | ChannelRole::Monitor | ChannelRole::Reference => {
                if ins.len() >= MAX_INPUTS {
                    return Err(DtError::config(format!(
                        "channel-table row {} is the {}th enabled input row; the DT9837A has \
                         {MAX_INPUTS} inputs",
                        ch.index,
                        ins.len() + 1
                    )));
                }
                let physical = inputs.get(ins.len()).ok_or_else(|| {
                    DtError::config(format!(
                        "channel-table row {} is enabled input row {} but only {} input \
                         channel(s) were supplied; assign one physical channel per input row \
                         (rows are never silently dropped)",
                        ch.index,
                        ins.len() + 1,
                        inputs.len()
                    ))
                })?;
                let volts = ch.range_max * ch.sensitivity_mv_per_eu / 1000.0;
                let range = range_for(physical, volts)
                    .map_err(|e| DtError::config(format!("channel-table row {}: {e}", ch.index)))?;
                ins.push(DtInput {
                    physical: physical.clone(),
                    channel: 0,
                    interface: match ch.interface {
                        Interface::Iepe => DtInterface::Iepe,
                        Interface::SingleEnded => DtInterface::SingleEnded,
                    },
                    range,
                    sensitivity_mv_per_eu: ch.sensitivity_mv_per_eu,
                    max_eu: ch.range_max,
                    table_index: Some(ch.index),
                });
            }
        }
    }
    finish(ins, output)
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_channel_table::{Channel, Units};

    fn ins(n: usize) -> Vec<String> {
        (0..n)
            .map(|i| format!("emulated:DT9837A-0/ai{i}"))
            .collect()
    }
    fn outs() -> Vec<String> {
        vec!["emulated:DT9837A-0/ao0".to_string()]
    }
    fn row(index: u32, role: ChannelRole, sens: f64, range: f64) -> Channel {
        let mut c = Channel::new(index);
        c.role = role;
        c.sensitivity_mv_per_eu = sens;
        c.range_max = range;
        c
    }
    fn iepe(index: u32, sens: f64, range: f64) -> Channel {
        let mut c = row(index, ChannelRole::Control, sens, range);
        c.interface = Interface::Iepe;
        c.units = Units::AccelG;
        c
    }
    fn drive(index: u32, volts: f64) -> Channel {
        let mut c = row(index, ChannelRole::Drive, 1000.0, volts);
        c.units = Units::VoltageV;
        c
    }
    fn table(rows: Vec<Channel>) -> ChannelTable {
        ChannelTable {
            channels: rows,
            ..ChannelTable::default()
        }
    }

    #[test]
    fn an_iepe_row_turns_the_current_on_and_couples_ac() {
        let cfg = plan_from_table(&table(vec![iepe(1, 100.0, 50.0)]), &ins(4), &[]).unwrap();
        let i = &cfg.inputs[0];
        assert_eq!(i.physical, "emulated:DT9837A-0/ai0");
        assert_eq!(i.channel, 0);
        assert_eq!(i.table_index, Some(1));
        assert_eq!(
            i.setup(),
            InputSetup {
                range: InputRange::Bip10V,
                coupling: Coupling::Ac,
                iepe: true
            }
        );
        assert_eq!(cfg.device, "emulated:DT9837A-0");
    }

    #[test]
    fn a_single_ended_row_turns_the_current_off_and_couples_dc() {
        let cfg = plan_from_table(
            &table(vec![row(1, ChannelRole::Monitor, 100.0, 5.0)]),
            &ins(4),
            &[],
        )
        .unwrap();
        let s = cfg.inputs[0].setup();
        assert_eq!(s.coupling, Coupling::Dc);
        assert!(!s.iepe);
    }

    #[test]
    fn the_range_is_the_smallest_that_covers_the_row() {
        // 100 mV/g x 10 g = 1 V exactly: the 1 V range, not the 10 V one.
        let c = plan_from_table(&table(vec![iepe(1, 100.0, 10.0)]), &ins(1), &[]).unwrap();
        assert_eq!(c.inputs[0].range, InputRange::Bip1V);
        // Just over 1 V: the 10 V range.
        let c = plan_from_table(&table(vec![iepe(1, 100.0, 10.5)]), &ins(1), &[]).unwrap();
        assert_eq!(c.inputs[0].range, InputRange::Bip10V);
        // 10 mV/g x 1000 g = 10 V exactly: still allowed.
        let c = plan_from_table(&table(vec![iepe(1, 10.0, 1000.0)]), &ins(1), &[]).unwrap();
        assert_eq!(c.inputs[0].range, InputRange::Bip10V);
    }

    #[test]
    fn a_row_needing_more_than_ten_volts_is_refused_by_name() {
        let e = plan_from_table(&table(vec![iepe(7, 100.0, 200.0)]), &ins(1), &[]).unwrap_err();
        let text = e.to_string();
        assert!(text.contains("row 7"), "{text}");
        assert!(text.contains("ai0"), "{text}");
        assert!(text.contains("20 V"), "{text}");
    }

    #[test]
    fn a_fifth_input_row_and_a_second_drive_row_are_refused() {
        let rows: Vec<Channel> = (1..=5)
            .map(|i| row(i, ChannelRole::Monitor, 100.0, 10.0))
            .collect();
        let e = plan_from_table(&table(rows.clone()), &ins(4), &[]).unwrap_err();
        assert!(e.to_string().contains("row 5"), "{e}");
        // With a fifth channel named, the count itself refuses the row.
        let mut five = ins(4);
        five.push("emulated:DT9837A-0/ai4".to_string());
        let e = plan_from_table(&table(rows), &five, &[]).unwrap_err();
        assert!(
            e.to_string().contains("row 5 is the 5th enabled input row"),
            "{e}"
        );
        let e = plan_from_table(
            &table(vec![iepe(1, 100.0, 10.0), drive(2, 5.0), drive(3, 5.0)]),
            &ins(1),
            &outs(),
        )
        .unwrap_err();
        assert!(e.to_string().contains("second enabled drive row"), "{e}");
    }

    #[test]
    fn a_row_with_no_physical_channel_left_is_refused_not_dropped() {
        let e = plan_from_table(
            &table(vec![iepe(1, 100.0, 10.0), iepe(2, 100.0, 10.0)]),
            &ins(1),
            &[],
        )
        .unwrap_err();
        assert!(e.to_string().contains("row 2"), "{e}");
        let e = plan_from_table(
            &table(vec![iepe(1, 100.0, 10.0), drive(2, 5.0)]),
            &ins(1),
            &[],
        )
        .unwrap_err();
        assert!(e.to_string().contains("no output channel"), "{e}");
    }

    #[test]
    fn the_drive_ceiling_is_the_rows_volts_and_never_past_ten() {
        let c = plan_from_table(
            &table(vec![iepe(1, 100.0, 10.0), drive(2, 2.5)]),
            &ins(1),
            &outs(),
        )
        .unwrap();
        let o = c.output.unwrap();
        assert_eq!(o.ceiling_v, 2.5);
        assert_eq!(o.table_index, Some(2));
        let e = plan_from_table(
            &table(vec![iepe(1, 100.0, 10.0), drive(2, 12.0)]),
            &ins(1),
            &outs(),
        )
        .unwrap_err();
        assert!(e.to_string().contains("12 V drive ceiling"), "{e}");
    }

    #[test]
    fn channels_on_two_modules_or_off_the_module_are_refused() {
        let e =
            DtConfig::from_physical(&["a/ai0".to_string(), "b/ai1".to_string()], &[]).unwrap_err();
        assert!(e.to_string().contains("not on a"), "{e}");
        for bad in ["a/ai4", "a/ao0", "ai0", "/ai0", "a/aix"] {
            assert!(
                DtConfig::from_physical(&[bad.to_string()], &[]).is_err(),
                "{bad} accepted"
            );
        }
        assert!(DtConfig::from_physical(&["a/ai0".into()], &["a/ao1".into()]).is_err());
        assert!(
            DtConfig::from_physical(&["a/ai0".into(), "a/ai0".into()], &[]).is_err(),
            "a duplicate input was accepted"
        );
    }

    #[test]
    fn from_physical_plans_volts_on_the_ten_volt_range() {
        let c = DtConfig::from_physical(&ins(2), &outs()).unwrap();
        assert_eq!(c.inputs.len(), 2);
        assert_eq!(c.inputs[1].channel, 1);
        assert_eq!(c.inputs[1].range, InputRange::Bip10V);
        assert_eq!(c.inputs[1].to_eu(1.25), 1.25);
        assert_eq!(c.output.unwrap().ceiling_v, 10.0);
    }

    #[test]
    fn the_front_end_does_not_change_the_scaling() {
        let a = plan_from_table(&table(vec![iepe(1, 50.0, 4.0)]), &ins(1), &[]).unwrap();
        let mut se = iepe(1, 50.0, 4.0);
        se.interface = Interface::SingleEnded;
        let b = plan_from_table(&table(vec![se]), &ins(1), &[]).unwrap();
        for v in [-1.0, 0.0, 0.123_456_789, 0.2] {
            assert_eq!(a.inputs[0].to_eu(v), b.inputs[0].to_eu(v));
        }
    }

    #[test]
    fn eu_conversion_is_bit_identical_to_the_systems_one_owner() {
        let c = plan_from_table(&table(vec![iepe(1, 10.2, 40.0)]), &ins(1), &[]).unwrap();
        let i = &c.inputs[0];
        for v in [-0.4, -1e-7, 0.0, 0.123_456_789, 0.39999] {
            assert_eq!(
                i.to_eu(v).to_bits(),
                hertzforge_dsp::eu::volts_to_eu(v, i.sensitivity_mv_per_eu).to_bits(),
                "volts {v}"
            );
        }
    }
}
