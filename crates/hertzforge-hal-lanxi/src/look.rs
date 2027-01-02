//! What answers at an address an operator typed, for a station's list.
//!
//! One request, `module/info` (pages 23 to 25), which changes nothing on the module.
//! Nothing else is looked for: no host name, no scan of a network, no other address.

use crate::backend::{device_id, ALONE};
use crate::shown::{shown_output, EMULATED_TYPE};
use hertzforge_hal::{DeviceCapabilities, DiscoveredChannel, DiscoveredDevice};
use hertzforge_lanxi_proto::{http, Client, ModuleInfo, ModuleState, Recorder, Timeouts};
use std::net::{Ipv4Addr, SocketAddrV4};
use std::time::Duration;

/// How long a look waits. Shorter than a run's own limits, because a person is waiting
/// for the list and an address with nothing at it costs all of it.
pub const LOOK_TIMEOUTS: Timeouts = Timeouts {
    connect: Duration::from_secs(2),
    answer: Duration::from_secs(4),
};

/// A module that answered.
#[derive(Debug, Clone, PartialEq)]
pub struct LanXiModule {
    /// Its address is its id. `simulated` is the emulator's own word for itself.
    pub device: DiscoveredDevice,
    pub firmware: String,
    /// The rates it lists, Hz, and there are no others.
    pub sample_rates: Vec<u32>,
    /// The state it is in when another client has it, or a run ended badly.
    pub in_use: Option<String>,
    /// It is a type that cannot be kept in step with others (page 3).
    pub works_alone: bool,
    /// Its outputs have been shown to start together with those of others.
    pub drives_in_set: bool,
}

/// Read an address: `a.b.c.d`, or `a.b.c.d:port` for one that is not on the module's own
/// port. A host name is refused, because nothing here looks one up.
pub fn parse_address(text: &str) -> Result<SocketAddrV4, String> {
    let text = text.trim();
    let addr = text
        .parse::<SocketAddrV4>()
        .or_else(|_| {
            text.parse::<Ipv4Addr>()
                .map(|ip| SocketAddrV4::new(ip, http::PORT))
        })
        .map_err(|_| {
            format!(
                "{text:?} is not an address; give the module's IPv4 address, such as 192.168.1.20"
            )
        })?;
    let ip = addr.ip();
    if ip.is_unspecified() || ip.is_broadcast() || ip.is_multicast() || addr.port() == 0 {
        return Err(format!("{text} is not the address of one module"));
    }
    Ok(addr)
}

/// Ask the module at `addr` what it is.
pub fn look(addr: SocketAddrV4, timeouts: Timeouts) -> Result<LanXiModule, String> {
    Recorder::new(Client::new(addr, timeouts))
        .info()
        .map(|info| describe(addr, &info))
        .map_err(|e| format!("no LAN-XI module answers at {}: {e}", device_id(addr)))
}

fn describe(addr: SocketAddrV4, info: &ModuleInfo) -> LanXiModule {
    let id = device_id(addr);
    let kind = &info.module.kind;
    let product = [&kind.number, &kind.model, &kind.variant]
        .into_iter()
        .filter(|part| !part.is_empty())
        .map(String::as_str)
        .collect::<Vec<_>>()
        .join("-");
    let mut device = DiscoveredDevice::new(id.as_str(), product);
    device.serial = info.module.serial.to_string();
    device.simulated = kind.number == EMULATED_TYPE;
    device.inputs = (1..=info.number_of_input_channels)
        .map(|n| DiscoveredChannel::new(format!("{id}/ai{n}"), format!("ai{n}")))
        .collect();
    // An output nobody has measured is not driven and so not listed: a channel in the list
    // is one a table can bind.
    let shown = shown_output(&kind.number, &info.module.version.firmware);
    if let Some(shown) = shown {
        device.outputs = (1..=info.number_of_output_channels.min(shown.outputs))
            .map(|n| DiscoveredChannel::new(format!("{id}/ao{n}"), format!("ao{n}")))
            .collect();
    }
    let rates = || info.supported_sample_rates.iter().map(|r| f64::from(*r));
    device.capabilities = DeviceCapabilities {
        input_ranges_v: info.ranges_v(),
        output_ranges_v: shown.map(|s| s.full_scale_v).into_iter().collect(),
        // The module does not say whether an input supplies CCLD.
        iepe: None,
        min_rate_hz: rates().reduce(f64::min),
        max_rate_hz: rates().reduce(f64::max),
    };
    LanXiModule {
        device,
        firmware: info.module.version.firmware.clone(),
        sample_rates: info.supported_sample_rates.clone(),
        in_use: (info.module_state != ModuleState::Idle)
            .then(|| format!("{:?}", info.module_state)),
        works_alone: ALONE.contains(&kind.number.as_str()),
        drives_in_set: shown.is_some_and(|s| s.start_together_within.is_some()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn an_address_is_an_ipv4_address_and_nothing_else() {
        let port = |t: &str| parse_address(t).map(|a| (a.ip().to_string(), a.port()));
        assert_eq!(port("192.168.1.20"), Ok(("192.168.1.20".into(), 80)));
        assert_eq!(
            port(" 10.0.0.5:8080 "),
            Ok(("10.0.0.5".into(), 8080)),
            "a port is taken, and so is a space around it"
        );
        for bad in [
            "",
            "module.local",
            "localhost",
            "192.168.1",
            "192.168.1.256",
            "::1",
            "http://192.168.1.20",
            "0.0.0.0",
            "255.255.255.255",
            "224.0.0.1",
            "192.168.1.20:0",
        ] {
            assert!(parse_address(bad).is_err(), "{bad:?} was taken");
        }
    }
}
