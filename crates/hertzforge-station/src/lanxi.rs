//! The LAN-XI station: one module, or the inputs of several kept in step, at addresses the
//! operator typed.
//!
//! A module is on a network, so there is no driver to ask what is attached. The station
//! asks the addresses it is given and no others ([`scan_lanxi`]), and an address with no
//! module at it says why. An output is listed only for a type and firmware whose output has
//! been measured, and none has but the emulator's. A run that drives any other module is
//! refused here by name, before anything on it is changed.

use crate::{
    calibration, core_build, is_experimental, ProvenanceBasis, StationBackend, StationBuildError,
    SyncStamp,
};
use hertzforge_hal_lanxi::{
    look, parse_address, LanXiBackend, LanXiModule, Limits, LOOK_TIMEOUTS, PTP_DOMAIN_MAX,
};
use hertzforge_module_abi::StationClass;
use std::sync::OnceLock;

pub use hertzforge_hal_lanxi::emulator as lanxi_emulator;
/// The drive a run on the station writes ahead, frames, for a block size.
pub use hertzforge_hal_lanxi::lookahead_frames as lanxi_lookahead_frames;
pub use hertzforge_hal_lanxi::reserve_frames as lanxi_reserve_frames;
/// A module that answered.
pub use hertzforge_hal_lanxi::LanXiModule as LanxiModule;
/// How several modules keep time, and the switch between them.
pub use hertzforge_hal_lanxi::{PtpSwitch as LanxiSwitch, Sync as LanxiSync};

/// The environment variable that switches the LAN-XI emulator on: how many modules to
/// start on this machine and list, 1 to 4, all on one wire so that they can be kept in
/// step. Off by default, so an operator never sees a pretend module; for development and
/// tests.
pub const LANXI_EMULATOR_ENV: &str = "HERTZFORGE_LANXI_EMULATOR";

/// Whether this build runs on a physical module. No run on one has been measured, so a
/// release refuses it by name and runs on the emulator alone; a build made to try the
/// backend on a module turns on the `lanxi-hardware` feature. It is a property of the
/// build and not a setting, so no variable, argument or message opens it in a release.
pub const LANXI_HARDWARE: bool = cfg!(feature = "lanxi-hardware");

/// Which modules a station binds to, and which of their inputs.
#[derive(Debug, Clone, Default)]
pub struct LanxiSelection {
    /// The modules' addresses, as [`lanxi_address`] writes them. The first of several
    /// gives the others the time.
    pub addresses: Vec<String>,
    /// How several keep time. One module does not use it.
    pub sync: LanxiSync,
    /// The inputs the channel table binds, `<address>/ai<n>`. Empty = the first
    /// `derive_inputs`.
    pub inputs: Vec<String>,
    /// The outputs the channel table binds, `<address>/ao<n>`. One, on a module by itself.
    pub outputs: Vec<String>,
    pub derive_inputs: usize,
    /// The rate the run is going to ask for, Hz, which the station states until it is
    /// configured. 0 = not known yet.
    pub rate_hz: f64,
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

/// Ask every address in `addresses` what is there, all at once, and the emulators
/// [`LANXI_EMULATOR_ENV`] asks for. In the order given.
pub fn scan_lanxi(addresses: &[String]) -> Vec<LanxiAnswer> {
    let mut all: Vec<&str> = addresses.iter().map(String::as_str).collect();
    let asked = std::env::var(LANXI_EMULATOR_ENV).ok();
    let count = asked.and_then(|v| v.trim().parse().ok()).unwrap_or(0);
    for address in development_emulators(count) {
        if !all.contains(&address) {
            all.push(address);
        }
    }
    ask_all(all.into_iter())
}

fn ask_all<'a>(addresses: impl Iterator<Item = &'a str>) -> Vec<LanxiAnswer> {
    std::thread::scope(|s| {
        let asked: Vec<_> = addresses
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

/// The addresses of the first `count` of this process's emulated modules, all started on
/// first use and kept. Each input is a tone of its own, 50 Hz and up, so the channels can
/// be told apart, and all of them are on one wire. Each has two outputs, which its inputs 1
/// and 2 hear as well: each its own, and a fifth of the other.
fn development_emulators(count: usize) -> impl Iterator<Item = &'static str> {
    const MOST: usize = 4;
    static ALL: OnceLock<Vec<(lanxi_emulator::Emulator, String)>> = OnceLock::new();
    let started: &'static [_] = if count == 0 {
        &[]
    } else {
        ALL.get_or_init(|| {
            let wire = lanxi_emulator::Wire::default();
            let one = |k: usize| {
                let params = lanxi_emulator::EmulatorParams {
                    wire: wire.clone(),
                    outputs: 2,
                    generator: Some(lanxi_emulator::GeneratorParams {
                        cross: 0.2,
                        ..Default::default()
                    }),
                    signal: std::sync::Arc::new(move |input, sample, rate| {
                        let f = 50.0 * f64::from(4 * k as u32 + input);
                        0.1 * (std::f64::consts::TAU * f * sample as f64 / rate).sin()
                    }),
                    ..Default::default()
                };
                let emulator = lanxi_emulator::Emulator::start(params).ok()?;
                let address = hertzforge_hal_lanxi::device_id(emulator.addr());
                Some((emulator, address))
            };
            (0..MOST).filter_map(one).collect()
        })
    };
    started.iter().take(count).map(|(_, a)| a.as_str())
}

/// What a selection comes to against the modules that answered, before anything on them
/// is changed.
#[derive(Debug, Clone, PartialEq)]
pub struct LanxiBinding {
    /// In the order selected. The first gives the others the time.
    pub modules: Vec<LanXiModule>,
    pub station: StationClass,
    pub inputs: Vec<String>,
    pub outputs: Vec<String>,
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

/// Resolve a selection against what its addresses came to. Every refusal is typed and none
/// falls back: no answer, a module another client has, an output no module lists, one of a
/// set's module that has been measured by itself only, an input that is on no module, an input
/// or an output bound twice, more inputs than there are, modules that cannot sample as one, a
/// physical module in a build that runs on none ([`LANXI_HARDWARE`]), and one whose
/// experimental status was not acknowledged.
pub fn resolve_lanxi(
    answers: Vec<LanxiAnswer>,
    sel: &LanxiSelection,
) -> Result<LanxiBinding, StationBuildError> {
    resolve_in_build(answers, sel, LANXI_HARDWARE)
}

/// [`resolve_lanxi`] in a build that runs on a physical module, or in one that does not.
fn resolve_in_build(
    answers: Vec<LanxiAnswer>,
    sel: &LanxiSelection,
    hardware: bool,
) -> Result<LanxiBinding, StationBuildError> {
    let modules = answers
        .into_iter()
        .map(|a| a.module)
        .collect::<Result<Vec<_>, _>>()?;
    let ids: Vec<&str> = modules.iter().map(|m| m.device.id.as_str()).collect();
    if ids != sel.addresses {
        return Err(StationBuildError::LanxiSet(
            "the modules asked are not the modules selected".into(),
        ));
    }
    let station = one_class(&modules)?;
    if station != StationClass::LanxiEmulated && !hardware {
        return Err(StationBuildError::LanxiHardwareOff {
            address: ids.join(", "),
        });
    }
    for m in &modules {
        if let Some(state) = &m.in_use {
            return Err(StationBuildError::LanxiInUse {
                address: m.device.id.clone(),
                state: state.clone(),
            });
        }
    }
    let at = ids.join(", ");
    let drives = |o: &String| {
        let alone = modules.len() == 1;
        let mut can = modules.iter().filter(|m| alone || m.drives_in_set);
        can.any(|m| m.device.outputs.iter().any(|c| c.id == *o))
    };
    if !sel.outputs.iter().all(drives) {
        return Err(StationBuildError::LanxiInputsOnly {
            address: at,
            asked: sel.outputs.clone(),
        });
    }
    let refuse = |m: String| Err(StationBuildError::LanxiChannels(m));
    let twice = |bound: &[String]| {
        let mut seen = std::collections::HashSet::new();
        !bound.iter().all(|b| seen.insert(b.clone()))
    };
    if twice(&sel.outputs) {
        return refuse(format!(
            "a LAN-XI output of {at} is bound to more than one row; channels are never shared."
        ));
    }
    if modules.len() > 1 {
        can_sample_as_one(&modules, sel.sync)?;
    }
    let has: Vec<&str> = modules
        .iter()
        .flat_map(|m| &m.device.inputs)
        .map(|c| c.id.as_str())
        .collect();
    let inputs = if sel.inputs.is_empty() {
        let want = sel.derive_inputs.max(1);
        if want > has.len() {
            return refuse(format!(
                "{at} has {} LAN-XI inputs; this station needs {want}.",
                has.len()
            ));
        }
        has[..want].iter().map(|c| c.to_string()).collect()
    } else {
        if let Some(stray) = sel.inputs.iter().find(|b| !has.contains(&b.as_str())) {
            return refuse(format!(
                "{stray} is not a LAN-XI input of {at}; the inputs are {}.",
                if has.is_empty() {
                    "none".to_owned()
                } else {
                    has.join(", ")
                }
            ));
        }
        if twice(&sel.inputs) {
            return refuse(format!(
                "a LAN-XI input of {at} is bound to more than one row; channels are never \
                 shared."
            ));
        }
        sel.inputs.clone()
    };
    if is_experimental(station) && !sel.acknowledge_experimental {
        return Err(StationBuildError::LanxiNotAcknowledged { address: at });
    }
    Ok(LanxiBinding {
        modules,
        station,
        inputs,
        outputs: sel.outputs.clone(),
    })
}

/// The one class of the modules. A run on a real module and an emulated one would be
/// neither a measurement nor a simulation.
fn one_class(modules: &[LanXiModule]) -> Result<StationClass, StationBuildError> {
    let ids = |emulated: bool| -> Vec<String> {
        let of = modules.iter().filter(|m| m.device.simulated == emulated);
        of.map(|m| m.device.id.clone()).collect()
    };
    let (simulated, real) = (ids(true), ids(false));
    if !simulated.is_empty() && !real.is_empty() {
        return Err(StationBuildError::MixedSimulatedAndReal { simulated, real });
    }
    modules
        .first()
        .map(lanxi_class_of)
        .ok_or_else(|| StationBuildError::LanxiSet("no LAN-XI module is selected".into()))
}

/// Refuse what can be seen from the modules' answers: a type that works alone, no sample
/// rate they all have, and a domain there is not.
fn can_sample_as_one(modules: &[LanXiModule], sync: LanxiSync) -> Result<(), StationBuildError> {
    let refuse = |m: String| Err(StationBuildError::LanxiSet(m));
    if let Some(m) = modules.iter().find(|m| m.works_alone) {
        return refuse(format!(
            "the LAN-XI module at {} is a type {}, which works alone and cannot be kept in step \
             with others.",
            m.device.id, m.device.product
        ));
    }
    let shared = |r: &u32| modules.iter().all(|m| m.sample_rates.contains(r));
    if !modules[0].sample_rates.iter().any(shared) {
        return refuse("the LAN-XI modules selected have no sample rate in common.".into());
    }
    if sync.domain > PTP_DOMAIN_MAX {
        return refuse(format!(
            "a PTP domain is 0 to {PTP_DOMAIN_MAX}, not {}.",
            sync.domain
        ));
    }
    Ok(())
}

/// The LAN-XI station on modules a caller has already asked: [`resolve_lanxi`], then the
/// backend at those addresses. Nothing on a module is changed until `open`.
pub fn lanxi_station_from_answers(
    answers: Vec<LanxiAnswer>,
    sel: &LanxiSelection,
) -> Result<StationBackend, StationBuildError> {
    let LanxiBinding {
        modules,
        station,
        inputs,
        outputs,
    } = resolve_lanxi(answers, sel)?;
    let addrs = modules
        .iter()
        .map(|m| parse_address(&m.device.id).map_err(StationBuildError::LanxiAddress))
        .collect::<Result<Vec<_>, _>>()?;
    let of = |f: fn(&LanXiModule) -> &String| -> Vec<String> {
        modules.iter().map(|m| f(m).clone()).collect()
    };
    let cal_devices: Vec<_> = modules
        .iter()
        .map(|m| hertzforge_calibration::record::Device {
            device_id: m.device.id.clone(),
            product: m.device.product.clone(),
            serial: m.device.serial.clone(),
        })
        .collect();
    let cal = calibration::resolve(&cal_devices, &inputs, &outputs)?;
    let backend = LanXiBackend::for_set(addrs, inputs, sel.sync, Limits::default())
        .with_outputs(outputs)
        .with_rate(sel.rate_hz);
    Ok(StationBackend {
        backend: calibration::wrap(Box::new(backend), cal.plan),
        station,
        provenance: ProvenanceBasis {
            station_label: station.to_string(),
            backend_kind: "hertzforge-hal-lanxi",
            device_ids: of(|m| &m.device.id),
            serials: of(|m| &m.device.serial),
            firmware: of(|m| &m.firmware),
            driver_simulated: Some(station == StationClass::LanxiEmulated),
            core_build: core_build(),
            calibration: cal.stamp,
            experimental_acknowledged: is_experimental(station).then_some(true),
            sync: (modules.len() > 1).then(|| SyncStamp {
                mode: "ptp",
                master: modules[0].device.id.clone(),
                domain: sel.sync.domain,
                switch: sel.sync.switch.name(),
            }),
        },
    })
}

/// The station for a selection, its addresses asked now.
pub(crate) fn build_lanxi(sel: &LanxiSelection) -> Result<StationBackend, StationBuildError> {
    lanxi_station_from_answers(ask_all(sel.addresses.iter().map(String::as_str)), sel)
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
            addresses: vec![address.into()],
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

    /// A release runs on no physical module, whatever was acknowledged, and nothing but a
    /// read is sent to one. The emulator runs in every build.
    ///
    /// RED-MUTATION: drop the check on the build and the first half reds.
    #[test]
    fn a_build_without_lanxi_hardware_refuses_a_physical_module() {
        let ((emulator, emulated), (module, real)) = (module("EMULATED"), module("3050"));
        let resolve = |at: &String, hardware| {
            resolve_in_build(scan_lanxi(std::slice::from_ref(at)), &sel(at), hardware)
        };
        assert_eq!(
            resolve(&real, false),
            Err(StationBuildError::LanxiHardwareOff {
                address: real.clone()
            })
        );
        assert_eq!(
            resolve(&real, true).unwrap().station,
            StationClass::LanxiReal
        );
        for hardware in [false, true] {
            assert_eq!(
                resolve(&emulated, hardware).unwrap().station,
                StationClass::LanxiEmulated
            );
        }
        for e in [emulator, module] {
            assert!(e.commands().iter().all(|c| c.starts_with("GET ")));
        }
    }

    /// The feature is off unless a build asks for it, and nothing that makes a release does.
    #[test]
    fn no_release_is_built_with_lanxi_hardware() {
        let root = concat!(env!("CARGO_MANIFEST_DIR"), "/../../");
        let read = |p: &str| std::fs::read_to_string(format!("{root}{p}")).expect(p);
        for manifest in [
            "crates/hertzforge-station/Cargo.toml",
            "crates/sds-control/Cargo.toml",
        ] {
            let text = read(manifest);
            assert!(text.contains("\nlanxi-hardware = ["), "{manifest}");
            assert!(!text.contains("\ndefault = "), "{manifest}");
        }
        // The loopback test's own switch is not the station's, and neither turns the other on.
        let backend = read("crates/hertzforge-hal-lanxi/Cargo.toml");
        assert!(backend.contains("\nlanxi-hardware = []"));
        assert!(!backend.contains("\ndefault = "));
        for made_by in [
            "desktop/packaging/build.sh",
            "desktop/packaging/bundle_windows.sh",
            "desktop/Cargo.toml",
            "desktop/build.rs",
            ".github/workflows/desktop.yml",
            ".github/workflows/release.yml",
            "scripts/release.sh",
        ] {
            let text = read(made_by);
            assert!(!text.contains("lanxi-hardware"), "{made_by}");
            assert!(!text.contains("--all-features"), "{made_by}");
        }
        assert!(read("desktop/packaging/build.sh")
            .contains("cargo build --release --locked -p sds-control)"));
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
        assert!(m.device.outputs.is_empty(), "not measured on this firmware");
        let e = Emulator::start(EmulatorParams {
            outputs: 2,
            ..EmulatorParams::default()
        })
        .unwrap();
        let at = hertzforge_hal_lanxi::device_id(e.addr());
        let measured = scan_lanxi(std::slice::from_ref(&at)).remove(0);
        let listed = measured.module.unwrap().device.outputs;
        assert_eq!(listed[0].id, format!("{at}/ao1"));
        assert_eq!(listed.len(), 2);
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

    fn both(a: &str, b: &str) -> LanxiSelection {
        LanxiSelection {
            addresses: vec![a.into(), b.into()],
            ..sel(a)
        }
    }

    /// RED-MUTATION: drop `one_class` for the first module's class, or `can_sample_as_one`.
    #[test]
    fn lanxi_modules_that_cannot_be_one_station_are_refused() {
        let ((_a, one), (_b, emulated)) = (module("3050"), module("EMULATED"));
        for (a, b) in [(&one, &emulated), (&emulated, &one)] {
            assert_eq!(
                refusal(&both(a, b)),
                StationBuildError::MixedSimulatedAndReal {
                    simulated: vec![emulated.clone()],
                    real: vec![one.clone()],
                }
            );
        }
        let slow = Emulator::start(EmulatorParams {
            type_number: "3050".into(),
            sample_rates: vec![1000],
            ..EmulatorParams::default()
        })
        .unwrap();
        let slow = hertzforge_hal_lanxi::device_id(slow.addr());
        let (_d, light) = module("3676");
        let (_e, two) = module("3050");
        let mut far = both(&one, &two);
        far.sync.domain = 128;
        for (sel, says) in [
            (both(&one, &slow), "no sample rate in common"),
            (both(&one, &light), light.as_str()),
            (far, "0 to 127, not 128"),
        ] {
            match refusal(&sel) {
                StationBuildError::LanxiSet(m) => assert!(m.contains(says), "{m}"),
                other => panic!("{says}: {other:?}"),
            }
        }
        // Each is a station alone, and the domain says nothing of one module.
        for at in [&one, &light] {
            let mut alone = sel(at);
            alone.sync.domain = 128;
            assert!(build_lanxi(&alone).is_ok(), "{at}");
        }
    }

    /// A drive reaches the outputs that were measured and no other, and its caps are what the
    /// gate asks for: a bound on the abort and one clock.
    ///
    /// RED-MUTATION: list a real module's outputs in `look`, or drop `drives_in_set` in
    /// `resolve_in_build`.
    #[test]
    fn only_measured_lanxi_outputs_are_driven_by_one_module_and_by_a_set() {
        use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
        let wire = lanxi_emulator::Wire::default();
        let two = |firmware: &str| {
            let e = Emulator::start(EmulatorParams {
                wire: wire.clone(),
                outputs: 2,
                firmware: firmware.into(),
                generator: Some(lanxi_emulator::GeneratorParams::default()),
                ..EmulatorParams::default()
            })
            .unwrap();
            let at = hertzforge_hal_lanxi::device_id(e.addr());
            (e, at)
        };
        let ((_a, real), (_b, other)) = (module("3160"), module("EMULATED"));
        let ((_c, one), (_d, next)) = (two("emulated"), two("emulated"));
        let (_e, alone) = two("emulated, alone");
        let driving = |sel: LanxiSelection, on: &[(&str, u32)]| LanxiSelection {
            outputs: on.iter().map(|(at, n)| format!("{at}/ao{n}")).collect(),
            ..sel
        };
        for refused in [
            driving(sel(&real), &[(&real, 1)]),
            driving(sel(&one), &[(&other, 1)]),
            driving(sel(&one), &[(&one, 3)]),
            // The one that was not measured, after one that was.
            driving(both(&one, &other), &[(&one, 1), (&other, 1)]),
            driving(both(&one, &alone), &[(&one, 1), (&alone, 1)]),
            driving(sel(&alone), &[(&alone, 2)]),
        ] {
            let e = refusal(&refused);
            assert!(
                matches!(e, StationBuildError::LanxiInputsOnly { .. }),
                "{e:?}"
            );
        }
        match refusal(&driving(sel(&one), &[(&one, 1), (&one, 1)])) {
            StationBuildError::LanxiChannels(m) => assert!(m.contains("more than one row"), "{m}"),
            other => panic!("{other:?}"),
        }
        assert!(build_lanxi(&driving(sel(&alone), &[(&alone, 1)])).is_ok());
        let mut set = both(&one, &next);
        set.inputs = vec![format!("{one}/ai1"), format!("{next}/ai1")];
        let mut single = sel(&one);
        single.inputs = vec![format!("{one}/ai1"), format!("{one}/ai2")];
        for asked in [
            driving(single, &[(&one, 2), (&one, 1)]),
            driving(set, &[(&next, 1), (&one, 2)]),
        ] {
            let mut built = build_lanxi(&asked).unwrap();
            let row = |index, role| {
                let mut c = Channel::new(index);
                c.role = role;
                c.units = Units::VoltageV;
                c.interface = hertzforge_channel_table::Interface::SingleEnded;
                c.sensitivity_mv_per_eu = 1000.0;
                c.range_max = 1.0;
                c
            };
            let table = ChannelTable {
                channels: vec![
                    row(1, ChannelRole::Control),
                    row(2, ChannelRole::Control),
                    row(3, ChannelRole::Drive),
                    row(4, ChannelRole::Drive),
                ],
                ..ChannelTable::default()
            };
            let acq = hertzforge_hal::AcquisitionConfig::new(65_536.0, 512);
            built.backend.open().unwrap();
            built.backend.configure(&table, &acq).unwrap();
            let caps = built.backend.caps();
            assert_eq!(caps.max_output_channels, 2);
            assert!(caps.abort_latency_bound.is_some());
            let gate = arm_gate(
                &caps,
                built.station,
                Resolution::host_closed_loop(),
                None,
                65_536.0,
            );
            assert!(gate.is_ok(), "{gate:?}");
            built.backend.close().unwrap();
        }
    }

    #[test]
    fn a_lanxi_set_says_who_gave_the_time() {
        let ((_a, one), (_b, two)) = (module("3050"), module("3050"));
        let mut set = both(&two, &one);
        set.inputs = vec![format!("{one}/ai2"), format!("{two}/ai1")];
        set.sync.switch = LanxiSwitch::NonPtp;
        set.sync.domain = 7;
        let built = build_lanxi(&set).unwrap();
        let p = &built.provenance;
        assert_eq!(p.device_ids, [two.clone(), one.clone()]);
        assert_eq!((p.serials.len(), p.firmware.len()), (2, 2));
        let sync = p.sync.as_ref().unwrap();
        assert_eq!((sync.mode, sync.domain, sync.switch), ("ptp", 7, "nonptp"));
        assert_eq!(sync.master, two);
        assert_eq!(built.backend.caps().abort_latency_bound, None);
        assert_eq!(build_lanxi(&sel(&one)).unwrap().provenance.sync, None);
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

    /// The backend claims no abort latency and no shared clock with no output, so the arm
    /// gate refuses every run that drives, and arms the Recorder.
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
