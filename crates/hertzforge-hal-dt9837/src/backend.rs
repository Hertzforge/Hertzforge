//! [`Dt9837Backend`]: `hertzforge_hal::Backend` over a DT9837A.

use crate::config::DtConfig;
use crate::DriverChoice;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};

/// What the driver says about the open module.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct DeviceIdentity {
    pub product: String,
    pub serial: String,
    pub firmware: String,
    /// True for the emulator: no hardware stands behind it.
    pub emulated: bool,
}

/// An `hertzforge_hal::Backend` over a DT9837A.
pub struct Dt9837Backend {
    choice: DriverChoice,
    cfg: DtConfig,
    acq: AcquisitionConfig,
    identity: Option<DeviceIdentity>,
}

impl Dt9837Backend {
    /// A backend for `cfg` at `acq` on `choice`'s driver. Nothing touches the
    /// driver until [`Backend::open`].
    pub fn new(choice: DriverChoice, cfg: DtConfig, acq: AcquisitionConfig) -> Self {
        Dt9837Backend {
            choice,
            cfg,
            acq,
            identity: None,
        }
    }

    /// The open module's identity, once opened.
    pub fn identity(&self) -> Option<&DeviceIdentity> {
        self.identity.as_ref()
    }
}

impl Backend for Dt9837Backend {
    fn caps(&self) -> Caps {
        todo!()
    }
    fn open(&mut self) -> Result<(), HalError> {
        todo!()
    }
    fn close(&mut self) -> Result<(), HalError> {
        todo!()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        todo!()
    }
    fn configure(
        &mut self,
        _table: &ChannelTable,
        _acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        todo!()
    }
    fn arm(&mut self) -> Result<(), HalError> {
        todo!()
    }
    fn start(&mut self) -> Result<(), HalError> {
        todo!()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        todo!()
    }
    fn read_input(&mut self, _out: &mut [f32]) -> Result<InputRead, HalError> {
        todo!()
    }
    fn write_drive(&mut self, _drive: &[f32]) -> Result<usize, HalError> {
        todo!()
    }
    fn output_space(&mut self) -> Option<usize> {
        todo!()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        todo!()
    }
    fn poll_status(&mut self) -> BackendStatus {
        todo!()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        todo!()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        todo!()
    }
    fn output_step_v(&self) -> Option<f64> {
        todo!()
    }
}
