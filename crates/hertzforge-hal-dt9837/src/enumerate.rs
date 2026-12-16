//! Device enumeration: the driver's inventory -> `hertzforge_hal::discovery` types.

use crate::error::DtError;
use crate::DriverChoice;
use hertzforge_hal::DiscoveredDevice;

/// Every DT9837A-family module `choice` can see.
pub fn enumerate(choice: DriverChoice) -> Result<Vec<DiscoveredDevice>, DtError> {
    let _ = choice;
    todo!()
}
