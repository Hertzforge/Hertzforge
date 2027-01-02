//! Listing the DT9837A modules a driver can see.

use crate::config::{MAX_INPUTS, MAX_OUTPUTS, OUTPUT_RANGE_V};
use crate::driver::{DeviceDescriptor, DtDriver, InputRange};
use crate::emulator::{Emulator, EmulatorParams, INPUT_MAX_HZ, INPUT_MIN_HZ};
use crate::error::DtError;
use crate::DriverChoice;
use hertzforge_hal::{DeviceCapabilities, DiscoveredChannel, DiscoveredDevice};

/// Every module `choice`'s driver can see. A driver that cannot load answers
/// its `DriverNotAvailable`; one that loads and sees nothing answers an empty
/// list. Modules of another product (the B and C variants) are listed with no
/// channels, so nothing can be assigned to them.
pub fn enumerate(choice: DriverChoice) -> Result<Vec<DiscoveredDevice>, DtError> {
    let mut drv: Box<dyn DtDriver> = match choice {
        DriverChoice::Emulator => Box::new(Emulator::new(EmulatorParams::default())),
        DriverChoice::Native => crate::uldaq::native_driver()?,
    };
    let list = drv.list_devices()?;
    Ok(list.iter().map(discovered).collect())
}

/// What the module does, which its driver does not report: the two input ranges,
/// the output's one range, IEPE on every input, and the rates of its input clock.
/// A run that drives below the output's own lowest rate runs the module at a
/// multiple ([`crate::multirate`]), so the input's span is the station's.
fn capabilities() -> DeviceCapabilities {
    DeviceCapabilities {
        input_ranges_v: vec![InputRange::Bip1V.volts(), InputRange::Bip10V.volts()],
        output_ranges_v: vec![OUTPUT_RANGE_V],
        iepe: Some(true),
        min_rate_hz: Some(INPUT_MIN_HZ),
        max_rate_hz: Some(INPUT_MAX_HZ),
    }
}

pub(crate) fn discovered(d: &DeviceDescriptor) -> DiscoveredDevice {
    let mut out = DiscoveredDevice::new(d.id.clone(), d.product.clone());
    out.serial = d.serial.clone();
    out.simulated = d.simulated;
    if d.product.trim() == crate::PRODUCT {
        out.ai_max_mv = Some(10_000);
        out.capabilities = capabilities();
        out.inputs = (0..MAX_INPUTS)
            .map(|n| DiscoveredChannel::new(format!("{}/ai{n}", d.id), format!("AI {n}")))
            .collect();
        out.outputs = (0..MAX_OUTPUTS)
            .map(|n| DiscoveredChannel::new(format!("{}/ao{n}", d.id), format!("AO {n}")))
            .collect();
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_emulator_lists_one_simulated_module_with_its_channels() {
        let d = enumerate(DriverChoice::Emulator).unwrap();
        assert_eq!(d.len(), 1);
        assert!(d[0].simulated);
        assert_eq!(d[0].inputs.len(), 4);
        assert_eq!(d[0].outputs.len(), 1);
        assert_eq!(d[0].inputs[3].id, format!("{}/ai3", d[0].id));
        assert!(d[0].id.starts_with(crate::emulator::EMULATED_PREFIX));
        let c = &d[0].capabilities;
        assert_eq!(c.input_ranges_v, [1.0, 10.0]);
        assert_eq!(c.max_output_v(), Some(10.0));
        assert_eq!(c.iepe, Some(true));
        assert_eq!(c.max_rate_hz, Some(52_734.0));
    }

    #[test]
    fn another_variant_is_listed_without_channels() {
        let d = discovered(&DeviceDescriptor {
            id: "uldaq:X".into(),
            product: "DT9837B".into(),
            serial: "X".into(),
            simulated: false,
        });
        assert_eq!(d.product, "DT9837B");
        assert_eq!(d.channel_count(), 0);
        assert_eq!(d.capabilities, DeviceCapabilities::default());
    }
}
