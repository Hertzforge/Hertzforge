//! The LAN-XI station: one module's inputs, at an address the operator typed.
//!
//! A module is on a network, so there is no driver to ask what is attached. The station
//! asks the addresses it is given and no others ([`scan_lanxi`]), and an address with no
//! module at it says why. The backend has no outputs, so a run that drives is refused
//! here by name, before anything on the module is changed.

use crate::{
    calibration, core_build, is_experimental, ProvenanceBasis, StationBackend, StationBuildError,
};
use hertzforge_hal_lanxi::{look, parse_address, LanXiBackend, LanXiModule, LOOK_TIMEOUTS};
use hertzforge_module_abi::StationClass;
use std::sync::OnceLock;

pub use hertzforge_hal_lanxi::emulator as lanxi_emulator;
/// A module that answered.
pub use hertzforge_hal_lanxi::LanXiModule as LanxiModule;

/// The environment variable that switches the LAN-XI emulator on: `1` starts one module
/// on this machine and lists it. Off by default, so an operator never sees a pretend
/// module; for development and tests.
pub const LANXI_EMULATOR_ENV: &str = "HERTZFORGE_LANXI_EMULATOR";

/// Which module a station binds to, and which of its inputs.
#[derive(Debug, Clone, Default)]
pub struct LanxiSelection {
    /// The module's address, as [`lanxi_address`] writes it.
    pub address: String,
    /// The inputs the channel table binds, `<address>/ai<n>`. Empty = the first
    /// `derive_inputs`.
    pub inputs: Vec<String>,
    /// The outputs the channel table binds. The station has none, so any is a refusal.
    pub outputs: Vec<String>,
    pub derive_inputs: usize,
    /// The operator acknowledged that a physical module is an experimental station.
    pub acknowledge_experimental: bool,
}

/// What one address came to.
#[derive(Debug, Clone, PartialEq)]
pub struct LanxiAnswer {
    pub address: String,
    pub module: Result<LanXiModule, StationBuildError>,
}

/// An address in the one form the station uses, or why it is not one.
pub fn lanxi_address(text: &str) -> Result<String, StationBuildError> {
    parse_address(text)
        .map(hertzforge_hal_lanxi::device_id)
        .map_err(StationBuildError::LanxiAddress)
}

/// Ask every address in `addresses` what is there, all at once, and the emulator when
/// [`LANXI_EMULATOR_ENV`] is `1`. In the order given.
pub fn scan_lanxi(addresses: &[String]) -> Vec<LanxiAnswer> {
    let mut all: Vec<&str> = addresses.iter().map(String::as_str).collect();
    let emulated = std::env::var(LANXI_EMULATOR_ENV)
        .is_ok_and(|v| v.trim() == "1")
        .then(development_emulator)
        .flatten();
    if let Some(address) = emulated.filter(|a| !all.contains(a)) {
        all.push(address);
    }
    std::thread::scope(|s| {
        let asked: Vec<_> = all
            .into_iter()
            .map(|address| {
                let ask = s.spawn(move || ask(address));
                (address, ask)
            })
            .collect();
        asked
            .into_iter()
            .map(|(address, ask)| LanxiAnswer {
                address: address.to_owned(),
                module: ask.join().unwrap_or_else(|_| {
                    Err(StationBuildError::LanxiNoAnswer {
                        address: address.to_owned(),
                        why: "asking it failed".into(),
                    })
                }),
            })
            .collect()
    })
}

fn ask(address: &str) -> Result<LanXiModule, StationBuildError> {
    let addr = parse_address(address).map_err(StationBuildError::LanxiAddress)?;
    look(addr, LOOK_TIMEOUTS).map_err(|why| StationBuildError::LanxiNoAnswer {
        address: address.to_owned(),
        why,
    })
}

/// The address of this process's one emulated module, started on first use and kept.
/// Each input is a tone of its own, 50 Hz and up, so the channels can be told apart.
fn development_emulator() -> Option<&'static str> {
    static ONE: OnceLock<Option<(lanxi_emulator::Emulator, String)>> = OnceLock::new();
    ONE.get_or_init(|| {
        let params = lanxi_emulator::EmulatorParams {
            signal: std::sync::Arc::new(|input, sample, rate| {
                let f = 50.0 * f64::from(input);
                0.1 * (std::f64::consts::TAU * f * sample as f64 / rate).sin()
            }),
            ..Default::default()
        };
        let emulator = lanxi_emulator::Emulator::start(params).ok()?;
        let address = hertzforge_hal_lanxi::device_id(emulator.addr());
        Some((emulator, address))
    })
    .as_ref()
    .map(|(_, address)| address.as_str())
}

/// What a selection comes to against the module that answered, before anything on it is
/// changed.
#[derive(Debug, Clone, PartialEq)]
pub struct LanxiBinding {
    pub module: LanXiModule,
    pub station: StationClass,
    pub inputs: Vec<String>,
}

/// The class a module gives its station: its own word for whether it is emulated, never
/// its address.
pub fn lanxi_class_of(module: &LanXiModule) -> StationClass {
    if module.device.simulated {
        StationClass::LanxiEmulated
    } else {
        StationClass::LanxiReal
    }
}

/// Resolve a selection against the module at its address. Every refusal is typed and none
/// falls back: no answer, a module another client has, an output asked for, an input that
/// is not on the module or is bound twice, more inputs than it has, and a physical module
/// whose experimental status was not acknowledged.
pub fn resolve_lanxi(
    answer: Result<LanXiModule, StationBuildError>,
    sel: &LanxiSelection,
) -> Result<LanxiBinding, StationBuildError> {
    let module = answer?;
    let address = module.device.id.clone();
    if let Some(state) = &module.in_use {
        return Err(StationBuildError::LanxiInUse {
            address,
            state: state.clone(),
        });
    }
    if !sel.outputs.is_empty() {
        return Err(StationBuildError::LanxiInputsOnly {
            address,
            asked: sel.outputs.clone(),
        });
    }
    let has: Vec<&str> = module.device.inputs.iter().map(|c| c.id.as_str()).collect();
    let refuse = |m: String| Err(StationBuildError::LanxiChannels(m));
    let inputs = if sel.inputs.is_empty() {
        let want = sel.derive_inputs.max(1);
        if want > has.len() {
            return refuse(format!(
                "the module at {address} has {} inputs; this station needs {want}.",
                has.len()
            ));
        }
        has[..want].iter().map(|c| c.to_string()).collect()
    } else {
        if let Some(stray) = sel.inputs.iter().find(|b| !has.contains(&b.as_str())) {
            return refuse(format!(
                "{stray} is not an input of the module at {address}; it has {}.",
                if has.is_empty() {
                    "none".to_owned()
                } else {
                    has.join(", ")
                }
            ));
        }
        let mut unique = sel.inputs.clone();
        unique.sort();
        unique.dedup();
        if unique.len() != sel.inputs.len() {
            return refuse(format!(
                "an input of the module at {address} is bound to more than one row; channels \
                 are never shared."
            ));
        }
        sel.inputs.clone()
    };
    let station = lanxi_class_of(&module);
    if is_experimental(station) && !sel.acknowledge_experimental {
        return Err(StationBuildError::LanxiNotAcknowledged { address });
    }
    Ok(LanxiBinding {
        module,
        station,
        inputs,
    })
}

/// The LAN-XI station on the module a caller has already asked: [`resolve_lanxi`], then
/// the backend at that address. Nothing on the module is changed until `open`.
pub fn lanxi_station_from_answer(
    answer: Result<LanXiModule, StationBuildError>,
    sel: &LanxiSelection,
) -> Result<StationBackend, StationBuildError> {
    let LanxiBinding {
        module,
        station,
        inputs,
    } = resolve_lanxi(answer, sel)?;
    let device = &module.device;
    let addr = parse_address(&device.id).map_err(StationBuildError::LanxiAddress)?;
    let cal_devices = [hertzforge_calibration::record::Device {
        device_id: device.id.clone(),
        product: device.product.clone(),
        serial: device.serial.clone(),
    }];
    let cal = calibration::resolve(&cal_devices, &inputs, &[])?;
    Ok(StationBackend {
        backend: calibration::wrap(Box::new(LanXiBackend::new(addr, inputs)), cal.plan),
        station,
        provenance: ProvenanceBasis {
            station_label: station.to_string(),
            backend_kind: "hertzforge-hal-lanxi",
            device_ids: vec![device.id.clone()],
            serials: vec![device.serial.clone()],
            firmware: vec![module.firmware.clone()],
            driver_simulated: Some(device.simulated),
            core_build: core_build(),
            calibration: cal.stamp,
            experimental_acknowledged: is_experimental(station).then_some(true),
        },
    })
}

/// The station for a selection, its address asked now.
pub(crate) fn build_lanxi(sel: &LanxiSelection) -> Result<StationBackend, StationBuildError> {
    lanxi_station_from_answer(ask(&sel.address), sel)
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_hal_lanxi::{Emulator, EmulatorParams};
    use hertzforge_module_abi::{arm_gate, Resolution, UnsupportedReason};

    /// A module of type `kind`, played on this machine.
    fn module(kind: &str) -> (Emulator, String) {
        let e = Emulator::start(EmulatorParams {
            type_number: kind.into(),
            firmware: "2.10.0.344".into(),
            outputs: 2,
            ..EmulatorParams::default()
        })
        .unwrap();
        let address = hertzforge_hal_lanxi::device_id(e.addr());
        (e, address)
    }

    fn sel(address: &str) -> LanxiSelection {
        LanxiSelection {
            address: address.into(),
            derive_inputs: 1,
            acknowledge_experimental: true,
            ..LanxiSelection::default()
        }
    }

    fn refusal(sel: &LanxiSelection) -> StationBuildError {
        build_lanxi(sel).expect_err("refused")
    }

    /// RED-MUTATION: class every module `LanxiReal` (or `LanxiEmulated`) and a half reds.
    #[test]
    fn a_lanxi_class_is_what_the_module_says_it_is() {
        let ((_a, emulated), (_b, real)) = (module("EMULATED"), module("3050"));
        let answers = scan_lanxi(&[emulated.clone(), real.clone()]);
        let class = |k: usize| lanxi_class_of(answers[k].module.as_ref().unwrap());
        // Both are on this machine: where a module is says nothing of what it is.
        assert_eq!(class(0), StationClass::LanxiEmulated);
        assert_eq!(class(1), StationClass::LanxiReal);

        let built = build_lanxi(&sel(&real)).unwrap();
        assert_eq!(built.station, StationClass::LanxiReal);
        let p = built.provenance;
        assert_eq!(p.backend_kind, "hertzforge-hal-lanxi");
        assert_eq!(p.device_ids, [real]);
        assert_eq!(p.firmware, ["2.10.0.344"]);
        assert_eq!(p.driver_simulated, Some(false));
        assert_eq!(p.experimental_acknowledged, Some(true));
        let built = build_lanxi(&LanxiSelection {
            acknowledge_experimental: false,
            ..sel(&emulated)
        })
        .expect("the emulator needs no acknowledgment");
        assert_eq!(built.station, StationClass::LanxiEmulated);
        assert_eq!(built.provenance.driver_simulated, Some(true));
        assert_eq!(built.provenance.experimental_acknowledged, None);
    }

    #[test]
    fn a_lanxi_scan_answers_for_every_address_in_order() {
        let (_e, here) = module("EMULATED");
        // A port nothing listens on, which this machine refuses at once.
        let gone = {
            let l = std::net::TcpListener::bind("127.0.0.1:0").unwrap();
            l.local_addr().unwrap().to_string()
        };
        let answers = scan_lanxi(&[gone.clone(), here.clone()]);
        assert_eq!(answers.len(), 2);
        assert_eq!(answers[0].address, gone);
        match &answers[0].module {
            Err(StationBuildError::LanxiNoAnswer { address, why }) => {
                assert_eq!(address, &gone);
                assert!(why.contains(&gone), "{why}");
            }
            other => panic!("{other:?}"),
        }
        let m = answers[1].module.as_ref().unwrap();
        assert_eq!(m.device.id, here);
        assert_eq!(m.device.inputs.len(), 4);
        assert_eq!(m.device.inputs[0].id, format!("{here}/ai1"));
        assert!(m.device.outputs.is_empty(), "no output is listed");
        assert_eq!(m.in_use, None);
    }

    #[test]
    fn every_lanxi_refusal_is_typed() {
        let (_e, at) = module("3050");
        let ai = |n: u32| format!("{at}/ai{n}");
        assert!(matches!(
            refusal(&sel("module.local")),
            StationBuildError::LanxiAddress(_)
        ));
        assert_eq!(
            refusal(&LanxiSelection {
                acknowledge_experimental: false,
                ..sel(&at)
            }),
            StationBuildError::LanxiNotAcknowledged {
                address: at.clone()
            }
        );
        assert_eq!(
            refusal(&LanxiSelection {
                outputs: vec![format!("{at}/ao1")],
                ..sel(&at)
            }),
            StationBuildError::LanxiInputsOnly {
                address: at.clone(),
                asked: vec![format!("{at}/ao1")],
            }
        );
        for (inputs, derive_inputs) in [
            (vec![ai(5)], 1),
            (vec![ai(1), ai(1)], 1),
            (vec!["192.0.2.1/ai1".to_owned()], 1),
            (vec![], 5),
        ] {
            let e = refusal(&LanxiSelection {
                inputs: inputs.clone(),
                derive_inputs,
                ..sel(&at)
            });
            assert!(
                matches!(e, StationBuildError::LanxiChannels(_)),
                "{inputs:?}: {e:?}"
            );
        }
    }

    /// RED-MUTATION: drop the `in_use` check in `resolve_lanxi` and the second station
    /// is built on a module the first is running.
    #[test]
    fn a_lanxi_module_another_client_has_is_refused() {
        let (_e, at) = module("EMULATED");
        let mut first = build_lanxi(&sel(&at)).unwrap();
        first.backend.open().unwrap();
        match refusal(&sel(&at)) {
            StationBuildError::LanxiInUse { address, state } => {
                assert_eq!(address, at);
                assert_eq!(state, "RecorderOpened");
            }
            other => panic!("{other:?}"),
        }
        first.backend.close().unwrap();
        assert!(build_lanxi(&sel(&at)).is_ok(), "free once it is closed");
    }

    /// The backend claims no abort latency and no shared clock, so the arm gate refuses
    /// every run that drives, on a module and on the emulator, and arms the Recorder.
    ///
    /// RED-MUTATION: give `LanxiReal` `is_hardware() == false`, or the backend an
    /// abort-latency bound, and the open-loop refusal goes red.
    #[test]
    fn a_lanxi_station_refuses_every_driven_run_and_allows_capture() {
        for kind in ["3050", "EMULATED"] {
            let (_e, at) = module(kind);
            let built = build_lanxi(&sel(&at)).unwrap();
            let caps = built.backend.caps();
            assert_eq!(caps.abort_latency_bound, None);
            let gate = |r| arm_gate(&caps, built.station, r, None, 16_384.0);
            assert!(gate(Resolution::host_closed_loop()).is_err(), "{kind}");
            assert_eq!(
                gate(Resolution::host_open_loop()),
                Err(UnsupportedReason::NoAbortLatencyBound {
                    station: built.station
                }),
                "{kind}"
            );
            assert_eq!(
                gate(Resolution::capture_only()),
                Ok(Resolution::capture_only()),
                "{kind}: the Recorder is not refused"
            );
        }
    }
}
