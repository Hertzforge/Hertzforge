//! Stations (schema/PROTOCOL.md, "Stations"): the simulator, NI-DAQmx hardware, the
//! DT9837A and a LAN-XI module at an address the operator typed.
//!
//! Every station is built through `hertzforge-station`, the controller's one
//! construction point, and never falls back to the simulator: a missing, busy or
//! refused hardware selection is refused by name. Selecting opens nothing; the
//! station is built when a run arms ([`build`]).
//!
//! The hardware scans sit behind [`NiScanner`] so the selection and binding rules are
//! tested on a computer with no driver ([`FixedScanner`], [`FixedScans`]). The real
//! scanner is the station crate's own scans.

use crate::protocol::{ErrorCode, MethodError};
use crate::sim_plant::PlantFile;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{DeviceCapabilities, DiscoveredDevice};
use hertzforge_module_abi::StationClass;
use hertzforge_station::lock::{LockError, LockGuard};
use hertzforge_station::{
    BackendKind, Dt9837Selection, LanxiAnswer, LanxiSelection, LanxiSwitch, LanxiSync, NiSelection,
    SimPlant, SimPlantSpec, SimTwrStructure, StationBackend, StationBuildError, StationSpec,
};
use serde_json::{json, Map, Value};
use std::path::Path;
use std::sync::Arc;
use std::time::{Duration, Instant};

/// Inputs and outputs the simulator offers.
pub const SIM_INPUTS: u32 = 8;
pub const SIM_OUTPUTS: u32 = 1;

/// The rates offered on a station that takes any in its span.
const USUAL_RATES_HZ: [f64; 8] = [
    1_024.0, 2_048.0, 4_096.0, 8_192.0, 12_800.0, 16_384.0, 25_600.0, 51_200.0,
];
/// The highest rate a DT9837A runs its input and its output at.
const DT9837_TOP_RATE_HZ: f64 = 52_734.0;
/// The NI 9234 samples at 51.2 kHz over a whole number and at nothing between: a rate asked
/// of one is moved up to the next it has, 8192 Hz to 8533.33 Hz.
const NI_9234: &str = "9234";
const NI_9234_TOP_RATE_HZ: f64 = 51_200.0;
/// The largest whole number it divides by.
const NI_9234_TOP_DIVISOR: f64 = 31.0;
const NI_9234_DIVISORS: [f64; 12] = [
    25.0, 20.0, 16.0, 12.0, 10.0, 8.0, 6.0, 5.0, 4.0, 3.0, 2.0, 1.0,
];

/// The simulator's plant: two resonances, `(f_n, Q)`, on one shared sample clock. The
/// plant the controller's Random acceptance gates were validated against.
pub const SIM_RESONANCES: [(f64, f64); 2] = [(200.0, 2.5), (550.0, 2.5)];

/// The hardware scans: NI-DAQmx ([`NiScanner::scan`]), the DT9837A
/// ([`NiScanner::scan_dt9837`]) and the LAN-XI modules at the addresses given
/// ([`NiScanner::scan_lanxi`]).
pub trait NiScanner: Send + Sync {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError>;

    /// The DT9837A scan. A scanner that does not scan for the DT9837A answers that
    /// its driver is unavailable: a refusal, never an empty success that reads as
    /// "no device attached".
    fn scan_dt9837(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        Err(StationBuildError::Dt9837DriverUnavailable(
            "this scanner does not scan for the DT9837A".into(),
        ))
    }

    /// Ask each address for its LAN-XI module. A scanner that asks none answers that
    /// nothing is there.
    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        addresses
            .iter()
            .map(|address| LanxiAnswer {
                address: address.clone(),
                module: Err(StationBuildError::LanxiNoAnswer {
                    address: address.clone(),
                    why: "this scanner does not ask for LAN-XI modules".into(),
                }),
            })
            .collect()
    }

    /// Who hears what a station built from these scans waits on while it arms.
    fn arming_watch(&self) -> Option<crate::arming::ArmingWatch> {
        None
    }
}

/// The drivers' own scans, through the station crate.
pub struct DriverScanner;

impl NiScanner for DriverScanner {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        hertzforge_station::scan_ni()
    }

    fn scan_dt9837(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        hertzforge_station::scan_dt9837()
    }

    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        hertzforge_station::scan_lanxi(addresses)
    }
}

/// A fixed scan, for tests and demonstrations on a computer without NI hardware.
pub struct FixedScanner(pub Result<Vec<DiscoveredDevice>, StationBuildError>);

impl NiScanner for FixedScanner {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        self.0.clone()
    }
}

/// Fixed NI and DT9837A scans, for tests and demonstrations without either driver.
pub struct FixedScans {
    pub ni: Result<Vec<DiscoveredDevice>, StationBuildError>,
    pub dt9837: Result<Vec<DiscoveredDevice>, StationBuildError>,
}

impl NiScanner for FixedScans {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        self.ni.clone()
    }

    fn scan_dt9837(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        self.dt9837.clone()
    }
}

/// The kind of station selected.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Selection {
    Sim,
    Ni {
        devices: Vec<String>,
    },
    /// One DT9837A, and whether the operator acknowledged an experimental station
    /// (`acknowledge_experimental` at select).
    Dt9837 {
        device: String,
        acknowledged: bool,
    },
    /// LAN-XI modules by their addresses, how several keep time (the first gives it to
    /// the others), and whether the operator acknowledged that a physical module is an
    /// experimental station.
    Lanxi {
        addresses: Vec<String>,
        sync: LanxiSync,
        acknowledged: bool,
    },
}

impl Selection {
    /// The protocol's `kind`: `sim`, `ni`, `dt9837` or `lanxi`.
    pub fn kind(&self) -> &'static str {
        match self {
            Selection::Sim => "sim",
            Selection::Ni { .. } => "ni",
            Selection::Dt9837 { .. } => "dt9837",
            Selection::Lanxi { .. } => "lanxi",
        }
    }

    /// The device ids the selection binds; empty for the simulator.
    pub fn devices(&self) -> Vec<String> {
        match self {
            Selection::Sim => Vec::new(),
            Selection::Ni { devices } => devices.clone(),
            Selection::Dt9837 { device, .. } => vec![device.clone()],
            Selection::Lanxi { addresses, .. } => addresses.clone(),
        }
    }
}

/// The simulator's models for the multiple-drive modules, set with the station
/// (`station.select` with `simulator`) and read by MIMO Shock, MIMO Sine, MIMO
/// Mixed and MIMO TWR when they configure and when they arm. `None` is "sized to
/// the channel table": the module takes its standard model of the table's size.
///
/// `plant` is a plant given as a file ([`crate::sim_plant`]), which takes the place
/// of the named models: a test type that plays a given plant plays it on its table's
/// rows, and one that does not is refused at its arm ([`Stations::no_given_plant`]).
///
/// `speed` is how fast the simulator's clock runs against the wall clock, which only
/// a service in Simulate mode takes ([`Stations::simulate_only`]).
#[derive(Debug, Clone, Default, PartialEq)]
pub struct SimModels {
    /// A plant read from a file, when the station was selected with one.
    pub plant: Option<Arc<PlantFile>>,
    /// MIMO Shock's plant by name.
    pub shock_plant: Option<String>,
    /// MIMO Sine's and MIMO Mixed's sine structure by name.
    pub sine_structure: Option<String>,
    /// MIMO TWR's structure by name, one of [`TWR_STRUCTURES`]. Its own key:
    /// MIMO TWR's set of structures is not MIMO Shock's.
    pub twr_structure: Option<String>,
    /// Simulated seconds per second of the wall clock, 0 for a run that does not
    /// wait for the wall clock at all; `None` is the service's own speed.
    pub speed: Option<f64>,
}

/// The speeds `simulator.speed` takes: 0 is unpaced, 1 real time.
pub const SPEED_RANGE: (f64, f64) = crate::sim::SPEED_RANGE;

/// The simulator's MIMO TWR structures by name (`twr-linear-4x4`, ...), the
/// names `twr_structure` accepts.
pub fn twr_structure_names() -> Vec<&'static str> {
    SimTwrStructure::ALL.iter().map(|s| s.name()).collect()
}

impl SimModels {
    /// Read `simulator` from `station.select`'s params: absent or null members are
    /// "sized to the table"; a name the simulator does not have is refused.
    pub fn from_params(v: Option<&Value>) -> Result<SimModels, MethodError> {
        let m = match v {
            None | Some(Value::Null) => return Ok(SimModels::default()),
            Some(Value::Object(m)) => m,
            Some(_) => {
                return Err(MethodError::bad_params(
                    "simulator",
                    "\"simulator\" is an object of model names.",
                ))
            }
        };
        if let Some(k) = m.keys().find(|k| {
            !matches!(
                k.as_str(),
                "shock_plant" | "sine_structure" | "twr_structure" | "plant" | "speed"
            )
        }) {
            return Err(MethodError::bad_params(
                "simulator",
                format!("\"simulator\" has no member \"{k}\"."),
            ));
        }
        let name = |key: &str, known: &[&str]| -> Result<Option<String>, MethodError> {
            match m.get(key) {
                None | Some(Value::Null) => Ok(None),
                Some(Value::String(n)) if known.contains(&n.as_str()) => Ok(Some(n.clone())),
                Some(Value::String(n)) if known.is_empty() => Err(MethodError::bad_params(
                    &format!("simulator.{key}"),
                    format!("The simulator has no model \"{n}\"; it has none of this kind yet."),
                )),
                Some(Value::String(n)) => Err(MethodError::bad_params(
                    &format!("simulator.{key}"),
                    format!(
                        "The simulator has no model \"{n}\"; it has {}.",
                        known.join(", ")
                    ),
                )),
                Some(_) => Err(MethodError::bad_params(
                    &format!("simulator.{key}"),
                    "A model is named by its text, or null for the table's size.",
                )),
            }
        };
        let models = SimModels {
            plant: None,
            shock_plant: name("shock_plant", &crate::mimo_shock::config::PLANTS)?,
            sine_structure: name(
                "sine_structure",
                &crate::mimo_sine::config::structure_names(),
            )?,
            twr_structure: name("twr_structure", &twr_structure_names())?,
            speed: None,
        };
        let speed = match m.get("speed") {
            None | Some(Value::Null) => None,
            Some(v) => match v.as_f64() {
                Some(x) if (SPEED_RANGE.0..=SPEED_RANGE.1).contains(&x) => Some(x),
                _ => {
                    return Err(MethodError::bad_params(
                        "simulator.speed",
                        format!(
                            "The simulator's speed is a number from {} to {}: simulated \
                             seconds per second, and 0 for a run that does not wait for the \
                             clock; got {v}.",
                            SPEED_RANGE.0, SPEED_RANGE.1
                        ),
                    ))
                }
            },
        };
        let plant = match m.get("plant") {
            None | Some(Value::Null) => return Ok(SimModels { speed, ..models }),
            Some(v) => plant_from_params(v)?,
        };
        if models != SimModels::default() {
            return Err(MethodError::bad_params(
                "simulator.plant",
                "A structure from a file takes the place of the simulator's named models; give \
                 the structure or the names, not both.",
            ));
        }
        Ok(SimModels {
            plant: Some(Arc::new(plant)),
            speed,
            ..models
        })
    }

    /// MIMO TWR's structure, when the station names one.
    pub fn twr(&self) -> Option<SimTwrStructure> {
        self.twr_structure
            .as_deref()
            .and_then(SimTwrStructure::from_name)
    }

    /// The models as the protocol states them.
    /// `twr_structure`, `plant` and `speed` are named only when they are set.
    pub fn to_json(&self) -> Value {
        let mut v = json!({"shock_plant": self.shock_plant, "sine_structure": self.sine_structure});
        if let Some(t) = &self.twr_structure {
            v["twr_structure"] = json!(t);
        }
        if let Some(p) = &self.plant {
            v["plant"] = p.to_json();
        }
        if let Some(speed) = self.speed {
            v["speed"] = json!(speed);
        }
        v
    }
}

/// `simulator.plant` of `station.select`: `{"path", "sha256"}`, the plant file by its
/// full path on this computer and the SHA-256 of its bytes. The file is read here.
fn plant_from_params(v: &Value) -> Result<PlantFile, MethodError> {
    let bad = |message: String| MethodError::bad_params("simulator.plant", message);
    let text = |key: &str| {
        v.as_object()
            .filter(|o| o.keys().all(|k| k == "path" || k == "sha256"))
            .and_then(|o| o.get(key))
            .and_then(Value::as_str)
            .filter(|s| !s.is_empty())
    };
    let (Some(path), Some(sha256)) = (text("path"), text("sha256")) else {
        return Err(bad(
            "A test article is {\"path\", \"sha256\"}: its file and the SHA-256 of the file's bytes."
                .to_owned(),
        ));
    };
    let path = Path::new(path);
    if !path.is_absolute() {
        return Err(bad(format!(
            "The test article's file is named by its full path on the computer that runs the test, \
             not \"{}\".",
            path.display()
        )));
    }
    PlantFile::load(path, sha256).map_err(|e| bad(format!("The test article was not read: {e}.")))
}

/// Refuse an arm whose run was configured on other simulator models than the
/// station holds now: the run's checks, view and record name the configured one.
pub fn models_unchanged(configured: Option<&str>, now: Option<&str>) -> Result<(), MethodError> {
    if configured == now {
        return Ok(());
    }
    Err(MethodError::named(
        ErrorCode::Refused,
        "arm_refused",
        "The station's simulator models changed after this test was configured; apply the setup again.",
    )
    .with_detail(json!({"configured": configured, "station": now})))
}

/// One scan's outcome.
#[derive(Debug, Clone)]
pub struct Scan {
    pub at_unix: u64,
    pub result: Result<Vec<DiscoveredDevice>, ScanFailure>,
}

/// Why a hardware station is unavailable.
#[derive(Debug, Clone, PartialEq)]
pub struct ScanFailure {
    pub reason: &'static str,
    pub message: String,
}

impl ScanFailure {
    pub fn to_error(&self) -> MethodError {
        MethodError::named(ErrorCode::Refused, self.reason, self.message.clone())
    }
}

/// The station state the service holds: the scanner, the latest scan and the
/// selection.
pub struct Stations {
    scanner: Arc<dyn NiScanner>,
    last: Option<Scan>,
    /// The latest DT9837A scan.
    last_dt9837: Option<Scan>,
    selected: Selection,
    /// The simulator's models, kept while NI is selected so returning to the
    /// simulator states them again.
    sim_models: SimModels,
    /// The class of the NI selection, from the scan it was checked against.
    ni_class: StationClass,
    /// The class of the DT9837A selection, from the scan it was checked against.
    dt9837_class: StationClass,
    /// The addresses the operator gave for LAN-XI modules, and no others are asked.
    lanxi_addresses: Vec<String>,
    /// What each came to when last asked, and the devices of those that answered.
    last_lanxi: Option<LanxiScan>,
    lanxi_devices: Vec<DiscoveredDevice>,
    /// The class of the LAN-XI selection, from the answer it was checked against.
    lanxi_class: StationClass,
    /// The service is in Simulate mode: the simulator is its only station.
    simulate: bool,
    /// See [`crate::server::ServiceOptions::plant_file_in_mixed_and_twr`].
    files_in_mixed_and_twr: bool,
}

impl Stations {
    pub fn new(scanner: Arc<dyn NiScanner>) -> Stations {
        Stations {
            scanner,
            last: None,
            last_dt9837: None,
            selected: Selection::Sim,
            sim_models: SimModels::default(),
            ni_class: StationClass::NiSimulated,
            dt9837_class: StationClass::Dt9837Emulated,
            lanxi_addresses: Vec::new(),
            last_lanxi: None,
            lanxi_devices: Vec::new(),
            lanxi_class: StationClass::LanxiEmulated,
            simulate: false,
            files_in_mixed_and_twr: false,
        }
    }

    /// The stations of a service in Simulate mode: the simulator alone, never NI,
    /// at a speed the client sets and that starts at real time.
    pub fn simulate_only(mut self) -> Stations {
        self.simulate = true;
        self.sim_models.speed = Some(1.0);
        self
    }

    /// Whether the simulator is the only station ([`Stations::simulate_only`]).
    pub fn is_simulate_only(&self) -> bool {
        self.simulate
    }

    pub fn scanner(&self) -> Arc<dyn NiScanner> {
        self.scanner.clone()
    }

    pub fn selected(&self) -> &Selection {
        &self.selected
    }

    pub fn last_scan(&self) -> Option<&Scan> {
        self.last.as_ref()
    }

    /// The latest DT9837A scan.
    pub fn last_dt9837_scan(&self) -> Option<&Scan> {
        self.last_dt9837.as_ref()
    }

    /// The devices of the latest successful scan of the selected kind: the DT9837A
    /// scan when a DT9837A is selected, the modules that answered when a LAN-XI module
    /// is, the NI scan otherwise (empty when none).
    pub fn devices(&self) -> &[DiscoveredDevice] {
        let scan = match self.selected {
            Selection::Lanxi { .. } => return &self.lanxi_devices,
            Selection::Dt9837 { .. } => &self.last_dt9837,
            Selection::Sim | Selection::Ni { .. } => &self.last,
        };
        match scan {
            Some(Scan { result: Ok(d), .. }) => d,
            _ => &[],
        }
    }

    /// The selected devices with their serial numbers from the latest scan of their
    /// kind (an empty serial when the scan has none); empty for the simulator.
    pub fn device_serials(&self) -> Vec<(String, String)> {
        self.selected
            .devices()
            .into_iter()
            .map(|id| {
                let sn = self
                    .devices()
                    .iter()
                    .find(|d| d.id == id)
                    .map(|d| d.serial.clone())
                    .unwrap_or_default();
                (id, sn)
            })
            .collect()
    }

    /// Record a scan taken off the async runtime.
    pub fn record_scan(&mut self, scan: Scan) {
        self.last = Some(scan);
    }

    /// Record a DT9837A scan taken off the async runtime.
    pub fn record_dt9837_scan(&mut self, scan: Scan) {
        self.last_dt9837 = Some(scan);
    }

    /// The selected station's class.
    pub fn class(&self) -> StationClass {
        match self.selected {
            Selection::Sim => StationClass::HertzforgeSim,
            Selection::Ni { .. } => self.ni_class,
            Selection::Dt9837 { .. } => self.dt9837_class,
            Selection::Lanxi { .. } => self.lanxi_class,
        }
    }

    /// Select the simulator with its models. In Simulate mode a selection that
    /// names no speed runs at real time; in any other mode the speed is not the
    /// client's to set, and the caller has refused one.
    pub fn select_sim(&mut self, models: SimModels) {
        self.selected = Selection::Sim;
        self.sim_models = models;
        if self.simulate && self.sim_models.speed.is_none() {
            self.sim_models.speed = Some(1.0);
        }
    }

    /// The simulator's models (what a simulated MIMO run plays).
    pub fn sim_models(&self) -> &SimModels {
        &self.sim_models
    }

    /// The plant given as a file, when the simulator is selected with one.
    pub fn given_plant(&self) -> Option<&Arc<PlantFile>> {
        match self.selected {
            Selection::Sim => self.sim_models.plant.as_ref(),
            Selection::Ni { .. } | Selection::Dt9837 { .. } | Selection::Lanxi { .. } => None,
        }
    }

    /// The simulator a single-drive run arms on with `table` at `fs_hz`: the given
    /// plant on the table's rows when the station holds one, and the resonator bank
    /// when it holds none.
    pub fn sim_plan(&self, fs_hz: f64, table: &ChannelTable) -> Result<StationPlan, MethodError> {
        match &self.sim_models.plant {
            None => Ok(StationPlan::sim(fs_hz)),
            Some(plant) => Ok(StationPlan::Sim {
                fs_hz,
                plant: Some(given_plant_on(plant, fs_hz, table)?),
                outputs: None,
            }),
        }
    }

    /// What [`Stations::sim_plan`] plays ([`structure_name`]); `None` on hardware.
    pub fn single_drive_structure(&self) -> Option<String> {
        matches!(self.selected, Selection::Sim).then(|| match &self.sim_models.plant {
            None => structure_name(&SimPlant::Resonators),
            Some(_) => "structure_file".to_owned(),
        })
    }

    /// Refuse the arm of `module`, a test type that does not play a plant given as a
    /// file, while the simulator holds one. Such a type plays its own model, and a run
    /// on it would not be a run on the plant the station names.
    pub fn no_given_plant(&self, module: &str) -> Result<(), MethodError> {
        let Some(plant) = self.given_plant() else {
            return Ok(());
        };
        Err(MethodError::named(
            ErrorCode::Refused,
            "arm_refused",
            format!(
                "The simulator holds the structure \"{}\" from a file, and {module} does not play \
                 a structure from a file; select the simulator without it.",
                plant.name
            ),
        )
        .with_detail(json!({"plant": plant.name})))
    }

    /// The simulator Mixed Mode or TWR (`module`) arms on: the resonator bank, or the
    /// refusal of [`Stations::no_given_plant`]. A service made for a test plays the file
    /// ([`crate::server::ServiceOptions::plant_file_in_mixed_and_twr`]).
    pub fn sim_plan_or_refusal(
        &self,
        module: &str,
        fs_hz: f64,
        table: &ChannelTable,
    ) -> Result<StationPlan, MethodError> {
        if !self.files_in_mixed_and_twr {
            self.no_given_plant(module)?;
        }
        self.sim_plan(fs_hz, table)
    }

    pub(crate) fn play_files_in_mixed_and_twr(&mut self, on: bool) {
        self.files_in_mixed_and_twr = on;
    }

    /// Select NI devices, checked against `scan` (fresh) and the hardware lock.
    pub fn select_ni(
        &mut self,
        devices: Vec<String>,
        scan: Scan,
        busy: Option<String>,
    ) -> Result<(), MethodError> {
        if self.simulate {
            return Err(no_hardware());
        }
        self.last = Some(scan.clone());
        let found = scan.result.map_err(|f| f.to_error())?;
        let class = check_ni_selection(&devices, &found)?;
        if let Some(holder) = busy {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "hardware_busy",
                format!("Another program holds the station's hardware: {holder}"),
            )
            .with_detail(json!({ "holder": holder })));
        }
        self.selected = Selection::Ni { devices };
        self.ni_class = class;
        Ok(())
    }

    /// Select a DT9837A, checked against `scan` (fresh) and the hardware lock.
    pub fn select_dt9837(
        &mut self,
        device: String,
        acknowledged: bool,
        scan: Scan,
        busy: Option<String>,
    ) -> Result<(), MethodError> {
        if self.simulate {
            return Err(no_hardware());
        }
        self.last_dt9837 = Some(scan.clone());
        let found = scan.result.map_err(|f| f.to_error())?;
        let sel = Dt9837Selection {
            device: Some(device.clone()),
            derive_inputs: 1,
            derive_outputs: 0,
            acknowledge_experimental: acknowledged,
            ..Dt9837Selection::default()
        };
        let binding = hertzforge_station::resolve_dt9837(Ok(found), &sel).map_err(build_refusal)?;
        if let Some(holder) = busy {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "hardware_busy",
                format!("Another program holds the station's hardware: {holder}"),
            )
            .with_detail(json!({ "holder": holder })));
        }
        self.selected = Selection::Dt9837 {
            device,
            acknowledged,
        };
        self.dt9837_class = binding.station;
        Ok(())
    }

    /// The addresses to ask for LAN-XI modules.
    pub fn lanxi_addresses(&self) -> &[String] {
        &self.lanxi_addresses
    }

    pub fn last_lanxi_scan(&self) -> Option<&LanxiScan> {
        self.last_lanxi.as_ref()
    }

    /// Hold `addresses` for LAN-XI modules in place of the ones held. The selected
    /// modules' addresses stay until another station is selected.
    pub fn set_lanxi_addresses(&mut self, addresses: Vec<String>) -> Result<(), MethodError> {
        if self.simulate {
            return Err(no_hardware());
        }
        if let Selection::Lanxi { addresses: on, .. } = &self.selected {
            if let Some(address) = on.iter().find(|a| !addresses.contains(a)) {
                return Err(MethodError::bad_params(
                    "addresses",
                    format!(
                        "The module at {address} is in the selected station; select another \
                         before taking its address off the list."
                    ),
                ));
            }
        }
        self.lanxi_addresses = addresses;
        // What an address no longer held came to is not kept.
        if let Some(scan) = &mut self.last_lanxi {
            let held = &self.lanxi_addresses;
            scan.answers.retain(|a| held.contains(&a.address));
        }
        self.read_lanxi_devices();
        Ok(())
    }

    /// Record what the addresses came to, asked off the async runtime. One answer for an
    /// address takes the place of the last one for it.
    pub fn record_lanxi_scan(&mut self, scan: LanxiScan) {
        let mut answers = self.last_lanxi.take().map_or(Vec::new(), |s| s.answers);
        for a in scan.answers {
            match answers.iter_mut().find(|had| had.address == a.address) {
                Some(had) => *had = a,
                None => answers.push(a),
            }
        }
        self.last_lanxi = Some(LanxiScan {
            at_unix: scan.at_unix,
            answers,
        });
        self.read_lanxi_devices();
    }

    /// How many outputs the modules at `addresses` drive, together as they are.
    fn lanxi_outputs(&self, addresses: &[String]) -> usize {
        let answers = self.last_lanxi.iter().flat_map(|s| &s.answers);
        answers
            .filter_map(|a| a.module.as_ref().ok())
            .filter(|m| addresses.contains(&m.device.id))
            .filter(|m| addresses.len() == 1 || m.drives_in_set)
            .map(|m| m.device.outputs.len())
            .sum()
    }

    fn read_lanxi_devices(&mut self) {
        self.lanxi_devices = self
            .last_lanxi
            .iter()
            .flat_map(|s| &s.answers)
            .filter_map(|a| a.module.as_ref().ok().map(|m| m.device.clone()))
            .collect();
    }

    /// Select the LAN-XI modules at `addresses`, checked against `scan` (those addresses
    /// asked just now) and the hardware lock. The addresses are held from here on. A
    /// physical module is experimental and needs `acknowledged`; the emulator does not.
    pub fn select_lanxi(
        &mut self,
        addresses: Vec<String>,
        sync: LanxiSync,
        acknowledged: bool,
        scan: LanxiScan,
        busy: Option<String>,
    ) -> Result<(), MethodError> {
        if self.simulate {
            return Err(no_hardware());
        }
        let new: Vec<String> = addresses
            .iter()
            .filter(|a| !self.lanxi_addresses.contains(a))
            .cloned()
            .collect();
        if self.lanxi_addresses.len() + new.len() > LANXI_ADDRESSES_MAX {
            return Err(MethodError::bad_params(
                "devices",
                format!(
                    "The list holds {LANXI_ADDRESSES_MAX} LAN-XI addresses at most; take one off \
                     before selecting the module at {}.",
                    new.join(", ")
                ),
            ));
        }
        let answers = answers_for(&addresses, &scan.answers)?;
        self.record_lanxi_scan(scan);
        self.lanxi_addresses.extend(new);
        let sel = LanxiSelection {
            addresses: addresses.clone(),
            sync,
            derive_inputs: 1,
            acknowledge_experimental: acknowledged,
            ..LanxiSelection::default()
        };
        let binding = hertzforge_station::resolve_lanxi(answers, &sel).map_err(build_refusal)?;
        if let Some(holder) = busy {
            return Err(MethodError::named(
                ErrorCode::Refused,
                "hardware_busy",
                format!("Another program holds the station's hardware: {holder}"),
            )
            .with_detail(json!({ "holder": holder })));
        }
        self.selected = Selection::Lanxi {
            addresses,
            sync,
            acknowledged,
        };
        self.lanxi_class = binding.station;
        Ok(())
    }

    /// The `station.list` result.
    pub fn list(&self) -> Value {
        let stations = if self.simulate {
            vec![sim_station()]
        } else {
            vec![
                sim_station(),
                self.ni_station(),
                self.dt9837_station(),
                self.lanxi_station(),
            ]
        };
        json!({"stations": stations, "selected": self.selected_json()})
    }

    fn dt9837_station(&self) -> Value {
        let mut m = Map::new();
        m.insert("kind".into(), Value::from("dt9837"));
        m.insert("title".into(), Value::from("DT9837A"));
        m.insert("experimental".into(), Value::from(false));
        match &self.last_dt9837 {
            None => {
                m.insert("available".into(), Value::from(false));
                m.insert(
                    "unavailable".into(),
                    json!({"reason": "scan_failed",
                           "message": "The DT9837A has not been scanned for yet; rescan."}),
                );
                m.insert("scanned_unix".into(), Value::Null);
                m.insert("devices".into(), json!([]));
            }
            Some(scan) => match &scan.result {
                Ok(devices) => {
                    let mut listed = devices_json(devices);
                    for (entry, d) in listed.iter_mut().zip(devices) {
                        entry["experimental"] =
                            Value::from(hertzforge_station::is_experimental(dt9837_class_of(d)));
                    }
                    m.insert("available".into(), Value::from(true));
                    m.insert("unavailable".into(), Value::Null);
                    m.insert("scanned_unix".into(), Value::from(scan.at_unix));
                    m.insert("devices".into(), Value::Array(listed));
                }
                Err(f) => {
                    m.insert("available".into(), Value::from(false));
                    m.insert(
                        "unavailable".into(),
                        json!({"reason": f.reason, "message": f.message}),
                    );
                    m.insert("scanned_unix".into(), Value::from(scan.at_unix));
                    m.insert("devices".into(), json!([]));
                }
            },
        }
        Value::Object(m)
    }

    /// The LAN-XI entry: the addresses held, the modules that answered, and why each of
    /// the others did not.
    fn lanxi_station(&self) -> Value {
        let answers: &[LanxiAnswer] = self.last_lanxi.as_ref().map_or(&[], |s| &s.answers);
        let mut modules = Vec::new();
        let mut unanswered = Vec::new();
        for a in answers {
            match &a.module {
                Ok(m) => modules.push(m),
                Err(e) => unanswered.push(json!({"address": a.address, "message": e.to_string()})),
            }
        }
        let devices: Vec<DiscoveredDevice> = modules.iter().map(|m| m.device.clone()).collect();
        let mut listed = devices_json(&devices);
        for (entry, m) in listed.iter_mut().zip(&modules) {
            entry["experimental"] = Value::from(hertzforge_station::is_experimental(
                hertzforge_station::lanxi_class_of(m),
            ));
            entry["firmware"] = Value::from(m.firmware.as_str());
            entry["sample_rates_hz"] = json!(m.sample_rates);
            entry["in_use"] = json!(m.in_use);
        }
        let unavailable = if !modules.is_empty() {
            Value::Null
        } else if answers.is_empty() {
            json!({"reason": "no_lanxi_addresses",
                   "message": "No LAN-XI module has been added. A module is added by its \
                               address on the network."})
        } else {
            json!({"reason": "lanxi_no_answer",
                   "message": "No LAN-XI module answered at the addresses given."})
        };
        json!({
            "kind": "lanxi",
            "title": "LAN-XI",
            // The kind's physical class is experimental; each device says whether it is.
            "experimental": true,
            "available": unavailable.is_null(),
            "unavailable": unavailable,
            "scanned_unix": self.last_lanxi.as_ref().map(|s| s.at_unix),
            "addresses": self.lanxi_addresses,
            "devices": listed,
            "unanswered": unanswered,
        })
    }

    fn ni_station(&self) -> Value {
        let mut m = Map::new();
        m.insert("kind".into(), Value::from("ni"));
        m.insert("title".into(), Value::from("NI-DAQmx"));
        match &self.last {
            None => {
                m.insert("available".into(), Value::from(false));
                m.insert(
                    "unavailable".into(),
                    json!({"reason": "scan_failed",
                           "message": "The NI devices have not been scanned yet; rescan."}),
                );
                m.insert("scanned_unix".into(), Value::Null);
                m.insert("devices".into(), json!([]));
            }
            Some(scan) => match &scan.result {
                Ok(devices) => {
                    m.insert("available".into(), Value::from(true));
                    m.insert("unavailable".into(), Value::Null);
                    m.insert("scanned_unix".into(), Value::from(scan.at_unix));
                    m.insert("devices".into(), Value::Array(devices_json(devices)));
                }
                Err(f) => {
                    m.insert("available".into(), Value::from(false));
                    m.insert(
                        "unavailable".into(),
                        json!({"reason": f.reason, "message": f.message}),
                    );
                    m.insert("scanned_unix".into(), Value::from(scan.at_unix));
                    m.insert("devices".into(), json!([]));
                }
            },
        }
        Value::Object(m)
    }

    /// The rates to offer for the selected station, ascending, in Hz: what a setup's
    /// sample rate is chosen from. The one place that says so. A station still takes a
    /// rate that is not here, and runs at the nearest it can.
    pub fn sample_rates_hz(&self) -> Vec<f64> {
        let usual = |top: f64| {
            USUAL_RATES_HZ
                .iter()
                .copied()
                .filter(|r| *r <= top)
                .collect()
        };
        match &self.selected {
            Selection::Sim => usual(f64::INFINITY),
            Selection::Dt9837 { .. } => usual(DT9837_TOP_RATE_HZ),
            Selection::Ni { .. } => {
                if self.divides_one_clock() {
                    let rates = NI_9234_DIVISORS.iter();
                    rates.map(|n| NI_9234_TOP_RATE_HZ / n).collect()
                } else {
                    usual(f64::INFINITY)
                }
            }
            Selection::Lanxi { addresses, .. } => {
                // The modules run as one: a rate counts where every one of them has it.
                let answers: &[LanxiAnswer] = self.last_lanxi.as_ref().map_or(&[], |s| &s.answers);
                let mut each = answers
                    .iter()
                    .filter(|a| addresses.contains(&a.address))
                    .filter_map(|a| a.module.as_ref().ok())
                    .map(|m| {
                        m.sample_rates
                            .iter()
                            .map(|r| f64::from(*r))
                            .collect::<Vec<_>>()
                    });
                let mut rates = each.next().unwrap_or_default();
                for other in each {
                    rates.retain(|r| other.contains(r));
                }
                rates.sort_by(f64::total_cmp);
                rates
            }
        }
    }

    /// Whether an NI 9234 is in the selection. One clock runs the selection, so one such
    /// module sets the rates of all.
    fn divides_one_clock(&self) -> bool {
        let Selection::Ni { devices } = &self.selected else {
            return false;
        };
        self.devices()
            .iter()
            .any(|d| devices.contains(&d.id) && d.product.contains(NI_9234))
    }

    /// The rate the selected station runs at when `asked_hz` is asked of it, as far as it
    /// is known before the arm programs it: `asked_hz` itself where no rule is.
    pub fn runs_at_hz(&self, asked_hz: f64) -> f64 {
        if !(asked_hz > 0.0 && self.divides_one_clock()) {
            return asked_hz;
        }
        let n = (NI_9234_TOP_RATE_HZ / asked_hz + 1e-9).floor();
        NI_9234_TOP_RATE_HZ / n.clamp(1.0, NI_9234_TOP_DIVISOR)
    }

    /// The `selected` object.
    pub fn selected_json(&self) -> Value {
        let mut selected = self.selection_json();
        selected["sample_rates_hz"] = json!(self.sample_rates_hz());
        selected["capabilities"] = self.selected_capabilities();
        selected
    }

    /// What the selected hardware can do as one station. The simulator has no limits of
    /// its own, so every fact of it is null.
    fn selected_capabilities(&self) -> Value {
        let ids: &[String] = match &self.selected {
            Selection::Sim => &[],
            Selection::Ni { devices } => devices,
            Selection::Dt9837 { device, .. } => std::slice::from_ref(device),
            Selection::Lanxi { addresses, .. } => addresses,
        };
        let scan = self.devices().iter();
        let chosen: Vec<&DiscoveredDevice> = scan.filter(|d| ids.contains(&d.id)).collect();
        together(&chosen)
    }

    fn selection_json(&self) -> Value {
        match &self.selected {
            Selection::Sim => json!({
                "kind": "sim", "devices": [], "class": "sim", "source": "SIM",
                "inputs": SIM_INPUTS, "outputs": SIM_OUTPUTS, "timing_family": null,
                "simulator": self.sim_models.to_json(),
            }),
            Selection::Ni { devices } => {
                let scan = self.devices();
                let chosen: Vec<&DiscoveredDevice> =
                    scan.iter().filter(|d| devices.contains(&d.id)).collect();
                let families = hertzforge_station::timing_families(scan);
                let family = devices
                    .first()
                    .and_then(|id| families.iter().find(|(d, _)| d == id))
                    .map(|(_, f)| Value::from(f.clone()))
                    .unwrap_or(Value::Null);
                let class = self.ni_class;
                json!({
                    "kind": "ni",
                    "devices": devices,
                    "class": class_name(class),
                    "source": source_of(class),
                    "inputs": chosen.iter().map(|d| d.inputs.len()).sum::<usize>(),
                    "outputs": chosen.iter().map(|d| d.outputs.len()).sum::<usize>(),
                    "timing_family": family,
                })
            }
            Selection::Dt9837 {
                device,
                acknowledged,
            } => {
                let chosen = self.devices().iter().find(|d| &d.id == device);
                let class = self.dt9837_class;
                json!({
                    "kind": "dt9837",
                    "devices": [device],
                    "class": class_name(class),
                    "source": source_of(class),
                    "inputs": chosen.map_or(0, |d| d.inputs.len()),
                    "outputs": chosen.map_or(0, |d| d.outputs.len()),
                    "timing_family": null,
                    "experimental": hertzforge_station::is_experimental(class),
                    "acknowledged_experimental": acknowledged,
                })
            }
            Selection::Lanxi {
                addresses,
                sync,
                acknowledged,
            } => {
                let devices = self.devices().iter();
                let chosen: Vec<_> = devices.filter(|d| addresses.contains(&d.id)).collect();
                let class = self.lanxi_class;
                let mut selected = json!({
                    "kind": "lanxi",
                    "devices": addresses,
                    "class": class_name(class),
                    "source": source_of(class),
                    "inputs": chosen.iter().map(|d| d.inputs.len()).sum::<usize>(),
                    "outputs": self.lanxi_outputs(addresses),
                    "timing_family": null,
                    "experimental": hertzforge_station::is_experimental(class),
                    "acknowledged_experimental": acknowledged,
                });
                // One module keeps its own time.
                if addresses.len() > 1 {
                    selected["ptp"] = json!({
                        "master": addresses[0],
                        "domain": sync.domain,
                        "switch": sync.switch.name(),
                    });
                }
                selected
            }
        }
    }
}

/// The class a DT9837A scan gives a device: its `simulated` flag, never its name.
pub fn dt9837_class_of(d: &DiscoveredDevice) -> StationClass {
    if d.simulated {
        StationClass::Dt9837Emulated
    } else {
        StationClass::Dt9837Real
    }
}

/// The refusal of a hardware selection by a service in Simulate mode.
pub fn no_hardware() -> MethodError {
    MethodError::named(
        ErrorCode::Refused,
        "simulate_only",
        "This control service was started with --simulate: the simulator is its only \
         station. Hardware is selected on the control service started without it.",
    )
}

/// The simulator's station entry.
pub fn sim_station() -> Value {
    json!({"kind": "sim", "title": "Simulator", "available": true, "class": "sim",
           "inputs": SIM_INPUTS, "outputs": SIM_OUTPUTS, "clock": "shared",
           "models": sim_model_list()})
}

/// The simulator's models a station may name, each with the table size it plays:
/// `shock_plant` counts enabled control and monitor rows as inputs, `sine_structure`
/// every enabled row that is not a drive.
pub fn sim_model_list() -> Value {
    let shock: Vec<Value> = crate::mimo_shock::config::PLANTS
        .iter()
        .filter_map(|n| {
            hertzforge_station::SimShockPlant::from_name(n).map(|p| {
                let (i, d) = p.dims();
                json!({"name": n, "inputs": i, "drives": d})
            })
        })
        .collect();
    let sine: Vec<Value> = hertzforge_station::SimSineStructure::ALL
        .iter()
        .map(|s| {
            let (i, d) = s.dims();
            json!({"name": s.name(), "inputs": i, "drives": d})
        })
        .collect();
    let twr: Vec<Value> = SimTwrStructure::ALL
        .iter()
        .map(|s| {
            let (i, d) = s.dims();
            // it plays at its own rate alone, which a setup is checked against before Start
            json!({"name": s.name(), "inputs": i, "drives": d, "rate_hz": s.rate_hz()})
        })
        .collect();
    json!({"shock_plant": shock, "sine_structure": sine, "twr_structure": twr})
}

/// The protocol's station `kind` a class belongs to: `sim`, `ni`, `dt9837` or `lanxi`.
pub fn kind_of(class: StationClass) -> &'static str {
    match class {
        StationClass::HertzforgeSim => "sim",
        StationClass::NiSimulated | StationClass::NiReal => "ni",
        StationClass::Dt9837Emulated | StationClass::Dt9837Real => "dt9837",
        StationClass::LanxiEmulated | StationClass::LanxiReal => "lanxi",
    }
}

/// The protocol name of a station class.
pub fn class_name(class: StationClass) -> &'static str {
    match class {
        StationClass::NiReal => "ni_real",
        StationClass::NiSimulated => "ni_simulated",
        StationClass::Dt9837Real => "dt9837_real",
        StationClass::Dt9837Emulated => "dt9837_emulated",
        StationClass::LanxiReal => "lanxi_real",
        StationClass::LanxiEmulated => "lanxi_emulated",
        StationClass::HertzforgeSim => "sim",
    }
}

/// The station class a protocol name ([`class_name`]) names, `None` for a name no
/// class has. A run's view carries its class by name; its source is read back
/// through this and [`source_of`], so the label has the one rule.
pub fn class_from_name(name: &str) -> Option<StationClass> {
    match name {
        "ni_real" => Some(StationClass::NiReal),
        "ni_simulated" => Some(StationClass::NiSimulated),
        "dt9837_real" => Some(StationClass::Dt9837Real),
        "dt9837_emulated" => Some(StationClass::Dt9837Emulated),
        "lanxi_real" => Some(StationClass::LanxiReal),
        "lanxi_emulated" => Some(StationClass::LanxiEmulated),
        "sim" => Some(StationClass::HertzforgeSim),
        _ => None,
    }
}

/// The source a run's view states for its class by name: [`source_of`] the class.
/// A name no class has is stated as HARDWARE: class names come from
/// [`class_name`] alone, so it cannot happen, and if it did a data set that may be a
/// measurement must not be presented as the simulator's.
pub fn source_of_name(name: &str) -> &'static str {
    class_from_name(name).map_or("HARDWARE", source_of)
}

/// `source` follows the class: only physical devices (NI, DT9837A or LAN-XI) give
/// HARDWARE; driver-simulated NI devices and the DT9837A and LAN-XI emulators are SIM,
/// held to the hardware rules all the same.
///
/// No wildcard arm, here or in [`class_name`]: a station class added later does not
/// compile until it is given its own source, so its runs cannot be marked `SIM` by
/// default.
pub fn source_of(class: StationClass) -> &'static str {
    match class {
        StationClass::NiReal | StationClass::Dt9837Real | StationClass::LanxiReal => "HARDWARE",
        StationClass::NiSimulated
        | StationClass::Dt9837Emulated
        | StationClass::LanxiEmulated
        | StationClass::HertzforgeSim => "SIM",
    }
}

/// Whether `class` is physical hardware: a run's data is a measurement, and a
/// control law must have passed its check before it drives. [`source_of`] decides.
pub fn is_physical(class: StationClass) -> bool {
    source_of(class) == "HARDWARE"
}

/// Take a scan now (blocking: call it off the async runtime).
pub fn take_scan(scanner: &dyn NiScanner) -> Scan {
    let at_unix = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let result = match scanner.scan() {
        Ok(d) if d.is_empty() => Err(ScanFailure {
            reason: "no_ni_devices",
            message: "The NI-DAQmx scan found no devices. Check that the chassis is powered \
                      and connected, then rescan."
                .into(),
        }),
        Ok(d) => Ok(d),
        Err(StationBuildError::NiDriverUnavailable(_)) => Err(ScanFailure {
            reason: "ni_driver_unavailable",
            message: "The NI-DAQmx runtime is not installed on this computer, so no NI \
                      station can be used. Install NI-DAQmx, or run on the Simulator."
                .into(),
        }),
        Err(e) => Err(ScanFailure {
            reason: "scan_failed",
            message: format!("The NI-DAQmx driver refused the scan: {e}"),
        }),
    };
    Scan { at_unix, result }
}

/// Take a DT9837A scan now (blocking: call it off the async runtime).
pub fn take_dt9837_scan(scanner: &dyn NiScanner) -> Scan {
    let at_unix = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_secs())
        .unwrap_or(0);
    let result = match scanner.scan_dt9837() {
        Ok(d) if d.is_empty() => Err(ScanFailure {
            reason: "no_dt9837_devices",
            message: "The DT9837A scan found no device. Check that the module is connected \
                      by USB, then rescan."
                .into(),
        }),
        Ok(d) => Ok(d),
        Err(StationBuildError::Dt9837DriverUnavailable(_)) => Err(ScanFailure {
            reason: "dt9837_driver_unavailable",
            message: "The DT9837A driver library is not installed on this computer, so no \
                      DT9837A station can be used. Install it, or run on the Simulator."
                .into(),
        }),
        Err(e) => Err(ScanFailure {
            reason: "scan_failed",
            message: format!("The DT9837A driver refused the scan: {e}"),
        }),
    };
    Scan { at_unix, result }
}

/// What the LAN-XI addresses came to, when they were last asked.
#[derive(Debug, Clone)]
pub struct LanxiScan {
    pub at_unix: u64,
    pub answers: Vec<LanxiAnswer>,
}

/// Ask `addresses` for LAN-XI modules now (blocking: call it off the async runtime).
pub fn take_lanxi_scan(scanner: &dyn NiScanner, addresses: &[String]) -> LanxiScan {
    LanxiScan {
        at_unix: std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0),
        answers: scanner.scan_lanxi(addresses),
    }
}

/// The most LAN-XI addresses the list holds.
pub const LANXI_ADDRESSES_MAX: usize = 16;

/// What each of `addresses` came to, in their order.
fn answers_for(
    addresses: &[String],
    asked: &[LanxiAnswer],
) -> Result<Vec<LanxiAnswer>, MethodError> {
    let of = |address: &String| asked.iter().find(|a| &a.address == address).cloned();
    addresses
        .iter()
        .map(of)
        .collect::<Option<_>>()
        .ok_or_else(|| MethodError::internal("the module's address was not asked"))
}

/// `ptp` of `station.select`: the domain and the switch, each with a default.
pub fn lanxi_sync_from(v: Option<&Value>) -> Result<LanxiSync, MethodError> {
    let mut sync = LanxiSync::default();
    let ptp = match v {
        None | Some(Value::Null) => return Ok(sync),
        Some(Value::Object(ptp)) => ptp,
        Some(_) => return Err(MethodError::bad_params("ptp", "\"ptp\" is an object.")),
    };
    for (key, v) in ptp {
        match key.as_str() {
            "domain" => {
                sync.domain = v
                    .as_u64()
                    .and_then(|d| u8::try_from(d).ok())
                    .filter(|d| *d <= 127)
                    .ok_or_else(|| {
                        MethodError::bad_params(
                            "ptp.domain",
                            "The PTP domain is a whole number from 0 to 127.",
                        )
                    })?;
            }
            "switch" => {
                sync.switch = [LanxiSwitch::Ptp, LanxiSwitch::NonPtp]
                    .into_iter()
                    .find(|s| v.as_str() == Some(s.name()))
                    .ok_or_else(|| {
                        MethodError::bad_params(
                            "ptp.switch",
                            "\"switch\" is \"ptp\" or \"nonptp\".",
                        )
                    })?;
            }
            other => {
                return Err(MethodError::bad_params(
                    "ptp",
                    format!("\"ptp\" has no \"{other}\"; it takes \"domain\" and \"switch\"."),
                ))
            }
        }
    }
    Ok(sync)
}

/// `addresses` of `station.addresses`: each one IPv4 address in the one form the
/// service uses, none twice.
pub fn lanxi_addresses_from(v: Option<&Value>) -> Result<Vec<String>, MethodError> {
    let bad = |m: String| MethodError::bad_params("addresses", m);
    let Some(list) = v.and_then(Value::as_array) else {
        return Err(bad(
            "\"addresses\" is a list of the modules' addresses.".into()
        ));
    };
    if list.len() > LANXI_ADDRESSES_MAX {
        return Err(bad(format!(
            "The list holds {LANXI_ADDRESSES_MAX} LAN-XI addresses at most, not {}.",
            list.len()
        )));
    }
    let mut out: Vec<String> = Vec::new();
    for a in list {
        let text = a
            .as_str()
            .ok_or_else(|| bad("An address is text.".into()))?;
        let address = hertzforge_station::lanxi_address(text).map_err(|e| bad(format!("{e}.")))?;
        if out.contains(&address) {
            return Err(bad(format!("{address} is in the list twice.")));
        }
        out.push(address);
    }
    Ok(out)
}

/// The trailing segment of a discovered channel id: the backend names a channel
/// `<device>/<channel>`, and the protocol and the channel table carry the two halves
/// apart.
pub fn channel_id(device: &str, id: &str) -> String {
    id.strip_prefix(device)
        .and_then(|rest| rest.strip_prefix('/'))
        .unwrap_or(id)
        .to_owned()
}

/// What a device can do, each fact null where nobody has said.
fn capabilities_json(c: &DeviceCapabilities) -> Value {
    let list = |v: &[f64]| {
        if v.is_empty() {
            Value::Null
        } else {
            json!(v)
        }
    };
    json!({
        "input_ranges_v": list(&c.input_ranges_v),
        "output_ranges_v": list(&c.output_ranges_v),
        "iepe": c.iepe,
        "sample_rate_hz": {"min": c.min_rate_hz, "max": c.max_rate_hz},
    })
}

/// What `devices` can do together: every input measures `max_input_v` and every output
/// plays `max_output_v`, `iepe` holds on every input, and the rates are those all of
/// them run at. A fact one of the devices it is about did not give is null, so nothing
/// here promises more than the least of them.
fn together(devices: &[&DiscoveredDevice]) -> Value {
    let inputs = || devices.iter().filter(|d| !d.inputs.is_empty());
    let outputs = || devices.iter().filter(|d| !d.outputs.is_empty());
    let channels = || devices.iter().filter(|d| d.channel_count() > 0);
    fn least<'a>(facts: impl Iterator<Item = Option<f64>> + 'a) -> Option<f64> {
        facts
            .collect::<Option<Vec<f64>>>()?
            .into_iter()
            .reduce(f64::min)
    }
    let iepe: Option<Vec<bool>> = inputs().map(|d| d.capabilities.iepe).collect();
    let min_rate: Option<Vec<f64>> = channels().map(|d| d.capabilities.min_rate_hz).collect();
    json!({
        "max_input_v": least(inputs().map(|d| d.capabilities.max_input_v())),
        "max_output_v": least(outputs().map(|d| d.capabilities.max_output_v())),
        "iepe": iepe.filter(|v| !v.is_empty()).map(|v| v.iter().all(|b| *b)),
        "sample_rate_hz": {
            "min": min_rate.and_then(|v| v.into_iter().reduce(f64::max)),
            "max": least(channels().map(|d| d.capabilities.max_rate_hz)),
        },
    })
}

fn devices_json(devices: &[DiscoveredDevice]) -> Vec<Value> {
    let families = hertzforge_station::timing_families(devices);
    devices
        .iter()
        .map(|d| {
            let family = families
                .iter()
                .find(|(id, _)| id == &d.id)
                .map(|(_, f)| Value::from(f.clone()))
                .unwrap_or(Value::Null);
            let chans = |list: &[hertzforge_hal::DiscoveredChannel]| -> Value {
                Value::Array(
                    list.iter()
                        .map(|c| json!({"id": channel_id(&d.id, &c.id), "label": c.label}))
                        .collect(),
                )
            };
            json!({
                "id": d.id, "product": d.product, "serial": d.serial,
                "simulated": d.simulated, "parent": d.parent, "slot": d.slot,
                "timing_family": family,
                "inputs": chans(&d.inputs), "outputs": chans(&d.outputs),
                "capabilities": capabilities_json(&d.capabilities),
            })
        })
        .collect()
}

/// Check an NI device selection against a scan: every device present, all
/// driver-simulated or all physical, one timing family. Returns the class.
pub fn check_ni_selection(
    devices: &[String],
    scan: &[DiscoveredDevice],
) -> Result<StationClass, MethodError> {
    let found: Vec<String> = scan.iter().map(|d| d.id.clone()).collect();
    let missing: Vec<String> = devices
        .iter()
        .filter(|d| !found.contains(d))
        .cloned()
        .collect();
    if !missing.is_empty() {
        return Err(MethodError::named(
            ErrorCode::Refused,
            "devices_absent",
            format!(
                "Selected device not present: {}. The scan reports {}.",
                missing.join(", "),
                if found.is_empty() {
                    "no devices".to_owned()
                } else {
                    found.join(", ")
                }
            ),
        )
        .with_detail(json!({"missing": missing, "found": found})));
    }
    let chosen: Vec<&DiscoveredDevice> = scan.iter().filter(|d| devices.contains(&d.id)).collect();
    let simulated: Vec<String> = chosen
        .iter()
        .filter(|d| d.simulated)
        .map(|d| d.id.clone())
        .collect();
    let real: Vec<String> = chosen
        .iter()
        .filter(|d| !d.simulated)
        .map(|d| d.id.clone())
        .collect();
    if !simulated.is_empty() && !real.is_empty() {
        return Err(MethodError::named(
            ErrorCode::Refused,
            "mixed_simulated_and_real",
            format!(
                "The selection mixes driver-simulated devices ({}) with physical ones ({}); a \
                 run on both would be half a measurement. Select one kind.",
                simulated.join(", "),
                real.join(", ")
            ),
        )
        .with_detail(json!({"simulated": simulated, "real": real})));
    }
    let families_of = hertzforge_station::timing_families(scan);
    let mut families: Vec<String> = Vec::new();
    for id in devices {
        if let Some((_, f)) = families_of.iter().find(|(d, _)| d == id) {
            if !families.contains(f) {
                families.push(f.clone());
            }
        }
    }
    if families.len() > 1 {
        return Err(MethodError::named(
            ErrorCode::Refused,
            "mixed_timing_families",
            format!(
                "The selected devices cannot share one sample clock (timing families {}). \
                 Select devices in one chassis, or one standalone device.",
                families.join(", ")
            ),
        )
        .with_detail(json!({ "families": families })));
    }
    Ok(if real.is_empty() {
        StationClass::NiSimulated
    } else {
        StationClass::NiReal
    })
}

/// Who holds the NI hardware, if another live process does.
pub fn hardware_holder(data_root: &Path) -> Option<String> {
    let holder = hertzforge_station::lock::read_live(data_root)?;
    (holder.pid != std::process::id()).then(|| holder.advice())
}

/// How long a start waits for this service's own previous run to let the hardware go: past
/// the 5 s a finished run gives its station to close.
const OWN_RUN_RELEASE: Duration = Duration::from_secs(6);

/// Take the station's hardware lock for a run of any test type.
///
/// While this same service holds it, a run that has just finished is still letting it go:
/// some test types publish their end before their thread releases the lock. So wait for it,
/// up to [`OWN_RUN_RELEASE`], rather than refuse the start as if another program held the
/// hardware. Another program's lock is refused at once.
pub fn acquire_hardware(
    data_root: &Path,
    bind: &str,
    station: &str,
) -> Result<LockGuard, LockError> {
    let t0 = Instant::now();
    loop {
        match hertzforge_station::lock::acquire(data_root, bind, station) {
            Err(LockError::Held(h))
                if h.pid == std::process::id() && t0.elapsed() < OWN_RUN_RELEASE =>
            {
                std::thread::sleep(Duration::from_millis(50));
            }
            other => return other,
        }
    }
}

/// What a run arms on.
#[derive(Debug, Clone)]
pub enum StationPlan {
    /// The simulator. With `plant` and `outputs` both `None` it is the station every
    /// single-output run arms on: the [`SIM_RESONANCES`] bank, [`SIM_INPUTS`] inputs and
    /// [`SIM_OUTPUTS`] output. A sized `plant` (modal or FRF) sets the station's size to
    /// its own and refuses a table of any other size at `configure`; `outputs` raises
    /// the output count offered by the resonator bank (which plays the first drive row).
    Sim {
        fs_hz: f64,
        /// The plant, when not the resonator bank.
        plant: Option<SimPlant>,
        /// Outputs offered, when not [`SIM_OUTPUTS`].
        outputs: Option<u32>,
    },
    Ni {
        devices: Vec<String>,
        inputs: Vec<String>,
        outputs: Vec<String>,
        fs_hz: f64,
    },
    /// One DT9837A, with the channels the table binds and the operator's
    /// acknowledgment of an experimental station.
    Dt9837 {
        device: String,
        inputs: Vec<String>,
        outputs: Vec<String>,
        fs_hz: f64,
        acknowledged: bool,
    },
    /// LAN-XI modules, with the channels the table binds and the operator's
    /// acknowledgment of an experimental station. A plan that binds an output nobody has
    /// measured is refused when the station is built.
    Lanxi {
        addresses: Vec<String>,
        sync: LanxiSync,
        inputs: Vec<String>,
        outputs: Vec<String>,
        fs_hz: f64,
        acknowledged: bool,
    },
}

/// [`StationPlan::hardware`] for a selection the caller has matched as hardware; the
/// simulator here is a caller's mistake, refused rather than built.
pub fn hardware_plan(
    selection: &Selection,
    table: &ChannelTable,
    fs_hz: f64,
) -> Result<StationPlan, MethodError> {
    StationPlan::hardware(selection, table, fs_hz)
        .ok_or_else(|| MethodError::internal("the simulator has no hardware plan"))
}

impl StationPlan {
    /// The protocol's station `kind` of the plan: `sim`, `ni`, `dt9837` or `lanxi`.
    pub fn kind(&self) -> &'static str {
        match self {
            StationPlan::Sim { .. } => "sim",
            StationPlan::Ni { .. } => "ni",
            StationPlan::Dt9837 { .. } => "dt9837",
            StationPlan::Lanxi { .. } => "lanxi",
        }
    }

    /// What the simulator of the plan plays ([`structure_name`]); `None` on hardware.
    pub fn structure(&self) -> Option<String> {
        match self {
            StationPlan::Sim { plant, .. } => Some(structure_name(
                plant.as_ref().unwrap_or(&SimPlant::Resonators),
            )),
            StationPlan::Ni { .. } | StationPlan::Dt9837 { .. } | StationPlan::Lanxi { .. } => None,
        }
    }

    /// The device ids the plan binds, as [`Selection::devices`] gives them; empty for the
    /// simulator.
    pub fn devices(&self) -> Vec<String> {
        match self {
            StationPlan::Sim { .. } => Vec::new(),
            StationPlan::Ni { devices, .. } => devices.clone(),
            StationPlan::Dt9837 { device, .. } => vec![device.clone()],
            StationPlan::Lanxi { addresses, .. } => addresses.clone(),
        }
    }

    /// Whether the plan is a hardware station: anything but the simulator.
    pub fn is_hardware(&self) -> bool {
        match self {
            StationPlan::Sim { .. } => false,
            StationPlan::Ni { .. } | StationPlan::Dt9837 { .. } | StationPlan::Lanxi { .. } => true,
        }
    }

    /// The same plan with no output channels: a capture-only run opens none.
    pub fn without_outputs(self) -> StationPlan {
        match self {
            StationPlan::Sim { .. } => self,
            StationPlan::Ni {
                devices,
                inputs,
                fs_hz,
                ..
            } => StationPlan::Ni {
                devices,
                inputs,
                outputs: Vec::new(),
                fs_hz,
            },
            StationPlan::Dt9837 {
                device,
                inputs,
                fs_hz,
                acknowledged,
                ..
            } => StationPlan::Dt9837 {
                device,
                inputs,
                outputs: Vec::new(),
                fs_hz,
                acknowledged,
            },
            StationPlan::Lanxi {
                addresses,
                sync,
                inputs,
                fs_hz,
                acknowledged,
                ..
            } => StationPlan::Lanxi {
                addresses,
                sync,
                inputs,
                outputs: Vec::new(),
                fs_hz,
                acknowledged,
            },
        }
    }

    /// The hardware station `selection` arms on with `table` at `fs_hz`: its
    /// devices and the channels the table binds. `None` for the simulator, whose
    /// plan each test type states itself.
    pub fn hardware(
        selection: &Selection,
        table: &ChannelTable,
        fs_hz: f64,
    ) -> Option<StationPlan> {
        let (inputs, outputs) = hertzforge_station::physical_from_table(table);
        match selection {
            Selection::Sim => None,
            Selection::Ni { devices } => Some(StationPlan::Ni {
                devices: devices.clone(),
                inputs,
                outputs,
                fs_hz,
            }),
            Selection::Dt9837 {
                device,
                acknowledged,
            } => Some(StationPlan::Dt9837 {
                device: device.clone(),
                inputs,
                outputs,
                fs_hz,
                acknowledged: *acknowledged,
            }),
            Selection::Lanxi {
                addresses,
                sync,
                acknowledged,
            } => Some(StationPlan::Lanxi {
                addresses: addresses.clone(),
                sync: *sync,
                inputs,
                outputs,
                fs_hz,
                acknowledged: *acknowledged,
            }),
        }
    }

    /// The simulator every single-output run arms on: the resonator bank, one output.
    pub fn sim(fs_hz: f64) -> StationPlan {
        StationPlan::Sim {
            fs_hz,
            plant: None,
            outputs: None,
        }
    }

    /// The simulator MIMO TWR arms on for `structure`: the structure at its own
    /// rate, sized to its responses and drives.
    pub fn twr(structure: SimTwrStructure) -> StationPlan {
        StationPlan::Sim {
            fs_hz: structure.rate_hz(),
            plant: Some(SimPlant::TwrStructure(structure)),
            outputs: None,
        }
    }
}

/// What the rows of `table` the plant cannot place come to, as one sentence: the
/// first three, and how many more.
pub fn plant_rows_words(plant: &PlantFile, errors: &[String]) -> String {
    let more = match errors.len().saturating_sub(3) {
        0 => String::new(),
        n => format!("; and {n} more"),
    };
    format!(
        "The channel table does not go on the simulator's structure \"{}\": {}{more}.",
        plant.name,
        errors[..errors.len().min(3)].join("; ")
    )
}

/// `plant` on `table`'s rows for a run at `fs_hz`, or why it cannot be played: a row
/// the plant does not hold, or a plant that does not play at this rate.
pub fn given_plant_on(
    plant: &PlantFile,
    fs_hz: f64,
    table: &ChannelTable,
) -> Result<SimPlant, MethodError> {
    let given = plant.on_table(table).map_err(|errors| {
        MethodError::named(
            ErrorCode::Refused,
            "arm_refused",
            plant_rows_words(plant, &errors),
        )
        .with_detail(json!({"plant": plant.name, "rows": errors}))
    })?;
    given.model.validate(fs_hz).map_err(|e| {
        MethodError::named(
            ErrorCode::Refused,
            "arm_refused",
            format!(
                "The simulator's structure \"{}\" does not play at {fs_hz} Hz: {e}.",
                plant.name
            ),
        )
        .with_detail(json!({"plant": plant.name}))
    })?;
    Ok(SimPlant::Given(Arc::new(given)))
}

/// The output a MIMO TWR simulator station declares it keeps queued ahead of
/// the play, frames: the cover the engine's watched play needs.
pub const TWR_SIM_COVER_FRAMES: u32 = 4096;

/// The simulator a run arms on: the one place its plant, noise and seed are set.
pub fn sim_spec(fs_hz: f64, plant: Option<&SimPlant>, outputs: Option<u32>) -> SimPlantSpec {
    // A waveform replication structure states its own noise, seed and clock, and
    // the station offers exactly its responses and drives.
    if let Some(SimPlant::TwrStructure(structure)) = plant {
        let (n_out, n_d) = structure.dims();
        return SimPlantSpec {
            sample_rate_hz: fs_hz,
            max_input_channels: n_out as u32,
            max_output_channels: outputs.unwrap_or(n_d as u32),
            // The watched play is refused on a station that declares no output
            // it keeps queued ahead of the play.
            output_lookahead_frames: Some(TWR_SIM_COVER_FRAMES),
            ..SimPlantSpec::twr_structure(*structure)
        };
    }
    // A plant given as a file states its own noise and seed too, and the station
    // offers exactly the rows it was put on. The station sets the model's transport
    // delay from the spec's, so the spec carries the plant's own.
    if let Some(SimPlant::Given(given)) = plant {
        let (inputs, drives) = given
            .model
            .dims()
            .unwrap_or((SIM_INPUTS as usize, SIM_OUTPUTS as usize));
        return SimPlantSpec {
            sample_rate_hz: fs_hz,
            noise_level: given.noise_rms,
            seed: given.noise_seed,
            shared_clock: true,
            transport_delay_samples: given.model.transport_delay_samples(),
            max_input_channels: inputs as u32,
            max_output_channels: outputs.unwrap_or(drives as u32),
            plant: SimPlant::Given(given.clone()),
            ..SimPlantSpec::default()
        };
    }
    SimPlantSpec {
        sample_rate_hz: fs_hz,
        resonances: SIM_RESONANCES.to_vec(),
        noise_level: 2e-4,
        feedthrough: 0.35,
        // A software plant advances input and output on one sample index;
        // the arm gate requires the claim to be stated.
        shared_clock: true,
        seed: 0x5A5A_1234,
        max_input_channels: SIM_INPUTS,
        max_output_channels: outputs.unwrap_or(SIM_OUTPUTS),
        plant: plant.cloned().unwrap_or_default(),
        ..SimPlantSpec::default()
    }
}

/// The name of what a simulator plays, by which a stored model says which one it was
/// measured on: `resonator_bank`, a standard plant's own name, or `structure_file` for
/// any plant given as a file.
pub fn structure_name(plant: &SimPlant) -> String {
    match plant {
        SimPlant::Resonators => "resonator_bank".to_owned(),
        SimPlant::Modal(p) => p.name().to_owned(),
        SimPlant::Given(_) => "structure_file".to_owned(),
        SimPlant::SineStructure(_) => "sine_structure".to_owned(),
        SimPlant::TwrStructure(_) => "twr_structure".to_owned(),
        other => (format!("{other:?}").split(['(', ' ', '{']).next())
            .unwrap_or("plant")
            .to_ascii_lowercase(),
    }
}

/// What a simulated run's record says of its plant: the model, its parameters and
/// its seed. A sine or waveform replication structure's record also names the
/// structure (`structure`), which is what sets its modes, its level rules and its full
/// level.
pub fn sim_identity(spec: &SimPlantSpec) -> Value {
    let model = match &spec.plant {
        SimPlant::Resonators => "resonator_bank".to_owned(),
        SimPlant::SineStructure(_) => "sine_structure".to_owned(),
        SimPlant::TwrStructure(_) => "twr_structure".to_owned(),
        SimPlant::Given(_) => "plant_file".to_owned(),
        other => format!("{other:?}")
            .split(['(', ' ', '{'])
            .next()
            .unwrap_or("plant")
            .to_ascii_lowercase(),
    };
    let mut identity = json!({
        "model": model,
        "parameters": {
            "sample_rate_hz": spec.sample_rate_hz,
            "resonances": spec.resonances.iter().map(|(f, q)| json!({"f_hz": f, "q": q})).collect::<Vec<_>>(),
            "noise_level": spec.noise_level,
            "feedthrough": spec.feedthrough,
            "transport_delay_samples": spec.transport_delay_samples,
            "inputs": spec.max_input_channels,
            "outputs": spec.max_output_channels,
        },
        "seed": spec.seed,
    });
    if let SimPlant::SineStructure(structure) = &spec.plant {
        identity["structure"] = json!(structure.name());
    }
    if let SimPlant::Given(given) = &spec.plant {
        // A plant from a file plays its own modes or FRF, not the resonator bank's
        // resonances or feedthrough: the record names the file and states what of
        // the station applies to it.
        let (kind, size) = match &given.model {
            hertzforge_hal_sim::PlantModel::Frf(f) => {
                ("frf", json!({"lines": f.stack.lines(), "df_hz": f.df_hz}))
            }
            hertzforge_hal_sim::PlantModel::Modal(m) => (
                "modal",
                json!({"modes": m.modes.len(),
                       "softening_modes": m.softening.as_ref().map_or(0, |s| s.modes.len())}),
            ),
            _ => ("modal", json!({})),
        };
        identity["plant"] = json!({"name": given.name, "kind": kind, "sha256": given.sha256});
        identity["parameters"] = json!({
            "sample_rate_hz": spec.sample_rate_hz,
            "noise_level": spec.noise_level,
            "transport_delay_samples": spec.transport_delay_samples,
            "inputs": spec.max_input_channels,
            "outputs": spec.max_output_channels,
        });
        if let (Some(p), Some(s)) = (identity["parameters"].as_object_mut(), size.as_object()) {
            p.extend(s.clone());
        }
    }
    if let SimPlant::TwrStructure(structure) = &spec.plant {
        // A waveform replication structure plays its own modes, not the resonator
        // bank's resonances or feedthrough: its parameters are the ones it states,
        // and the station's own that apply to it.
        let (lo, hi) = structure.band_hz();
        identity["structure"] = json!(structure.name());
        identity["parameters"] = json!({
            "sample_rate_hz": spec.sample_rate_hz,
            "band_hz": [lo, hi],
            "full_level_g_rms": structure.full_level_g_rms(),
            "noise_level": spec.noise_level,
            "responses": spec.max_input_channels,
            "controls": structure.n_controls(),
            "drives": spec.max_output_channels,
            "level_design": structure.level_design().map(|d| json!({
                "drop_bandwidths": d.drop_bandwidths,
                "damping_factor": d.damping_factor,
            })),
            "transport_delay_samples": spec.transport_delay_samples,
        });
    }
    identity
}

/// Build the station a run arms on. The simulator through the factory; NI from a
/// fresh scan through the factory's own classification. Never a simulator for NI.
///
/// Every test type builds here, so an arm that waits for sensors is announced here
/// ([`crate::arming`]).
pub fn build(plan: &StationPlan, scanner: &dyn NiScanner) -> Result<StationBackend, MethodError> {
    let built = build_unwatched(plan, scanner)?;
    let Some(watch) = scanner.arming_watch() else {
        return Ok(built);
    };
    // The DT9837A looks for open and shorted cables first, before anything it says.
    let first = matches!(plan, StationPlan::Dt9837 { .. })
        .then_some(hertzforge_hal::arming::ArmStep::Checking);
    Ok(crate::arming::announced(built, first, watch))
}

fn build_unwatched(
    plan: &StationPlan,
    scanner: &dyn NiScanner,
) -> Result<StationBackend, MethodError> {
    match plan {
        StationPlan::Sim {
            fs_hz,
            plant,
            outputs,
        } => {
            if let Some(SimPlant::TwrStructure(structure)) = plant {
                if *fs_hz != structure.rate_hz() {
                    return Err(MethodError::named(
                        ErrorCode::Refused,
                        "arm_refused",
                        format!(
                            "The simulator's structure \"{}\" plays at {} Hz, not {fs_hz} Hz.",
                            structure.name(),
                            structure.rate_hz()
                        ),
                    )
                    .with_detail(json!({"structure": structure.name(),
                                        "rate_hz": structure.rate_hz()})));
                }
            }
            let spec = StationSpec {
                sim: sim_spec(*fs_hz, plant.as_ref(), *outputs),
                ..StationSpec::default()
            };
            hertzforge_station::try_build_station_backend(BackendKind::Sim, &spec)
                .map_err(build_refusal)
        }
        StationPlan::Ni {
            devices,
            inputs,
            outputs,
            fs_hz,
        } => {
            let scan = scanner.scan().map_err(build_refusal)?;
            let sel = NiSelection {
                inputs: inputs.clone(),
                outputs: outputs.clone(),
                derive_inputs: inputs.len().max(1),
                derive_outputs: outputs.len(),
                // IEPE is applied per row from the channel table at configure; the
                // task is built without it.
                iepe: false,
                restrict_devices: devices.clone(),
            };
            hertzforge_station::ni_station_from_scan(
                scan,
                &sel,
                hertzforge_hal::default_block_frames(*fs_hz),
            )
            .map_err(build_refusal)
        }
        StationPlan::Dt9837 {
            device,
            inputs,
            outputs,
            fs_hz,
            acknowledged,
        } => {
            let scan = scanner.scan_dt9837().map_err(build_refusal)?;
            let sel = Dt9837Selection {
                device: Some(device.clone()),
                inputs: inputs.clone(),
                outputs: outputs.clone(),
                derive_inputs: inputs.len().max(1),
                derive_outputs: outputs.len(),
                acknowledge_experimental: *acknowledged,
            };
            hertzforge_station::dt9837_station_from_scan(
                scan,
                &sel,
                hertzforge_hal::default_block_frames(*fs_hz),
            )
            .map_err(build_refusal)
        }
        StationPlan::Lanxi {
            addresses,
            sync,
            inputs,
            outputs,
            fs_hz,
            acknowledged,
        } => {
            let answers = answers_for(addresses, &scanner.scan_lanxi(addresses))?;
            let sel = LanxiSelection {
                addresses: addresses.clone(),
                sync: *sync,
                inputs: inputs.clone(),
                outputs: outputs.clone(),
                derive_inputs: inputs.len().max(1),
                rate_hz: *fs_hz,
                acknowledge_experimental: *acknowledged,
            };
            hertzforge_station::lanxi_station_from_answers(answers, &sel).map_err(build_refusal)
        }
    }
}

/// A station refusal by name.
pub fn build_refusal(e: StationBuildError) -> MethodError {
    let text = e.to_string();
    match e {
        StationBuildError::NiDriverUnavailable(_) => {
            MethodError::named(ErrorCode::Refused, "ni_driver_unavailable", text)
        }
        StationBuildError::NoNiDevices => {
            MethodError::named(ErrorCode::Refused, "no_ni_devices", text)
        }
        StationBuildError::NotEnoughNiChannels {
            want_inputs,
            want_outputs,
            have_inputs,
            have_outputs,
        } => MethodError::named(ErrorCode::Refused, "not_enough_channels", text).with_detail(
            json!({"want_inputs": want_inputs, "want_outputs": want_outputs,
                   "have_inputs": have_inputs, "have_outputs": have_outputs}),
        ),
        StationBuildError::MixedSimulatedAndReal { simulated, real } => {
            MethodError::named(ErrorCode::Refused, "mixed_simulated_and_real", text)
                .with_detail(json!({"simulated": simulated, "real": real}))
        }
        StationBuildError::SelectedDevicesAbsent { missing, found } => {
            MethodError::named(ErrorCode::Refused, "devices_absent", text)
                .with_detail(json!({"missing": missing, "found": found}))
        }
        StationBuildError::MixedTimingFamilies(_) => {
            MethodError::named(ErrorCode::Refused, "mixed_timing_families", text)
        }
        StationBuildError::Ni(_) => MethodError::named(ErrorCode::Refused, "arm_refused", text),
        StationBuildError::Calibration(_) => {
            MethodError::named(ErrorCode::Refused, "calibration_refused", text)
        }
        StationBuildError::Dt9837DriverUnavailable(_) => {
            MethodError::named(ErrorCode::Refused, "dt9837_driver_unavailable", text)
        }
        StationBuildError::NoDt9837Devices => {
            MethodError::named(ErrorCode::Refused, "no_dt9837_devices", text)
        }
        StationBuildError::Dt9837DeviceAbsent { missing, found } => {
            MethodError::named(ErrorCode::Refused, "devices_absent", text)
                .with_detail(json!({"missing": [missing], "found": found}))
        }
        StationBuildError::Dt9837DeviceNotChosen { found } => {
            MethodError::named(ErrorCode::Refused, "device_not_chosen", text)
                .with_detail(json!({"found": found}))
        }
        StationBuildError::Dt9837Channels(_) => {
            MethodError::named(ErrorCode::Refused, "not_enough_channels", text)
        }
        StationBuildError::UnsupportedDt9837Product { device, product } => {
            MethodError::named(ErrorCode::Refused, "unsupported_product", text)
                .with_detail(json!({"device": device, "product": product}))
        }
        StationBuildError::Dt9837NotAcknowledged { device } => {
            MethodError::named(ErrorCode::Refused, "experimental_not_acknowledged", text)
                .with_detail(json!({"device": device}))
        }
        StationBuildError::Dt9837(_) => MethodError::named(ErrorCode::Refused, "arm_refused", text),
        StationBuildError::LanxiAddress(_) | StationBuildError::LanxiSet(_) => {
            MethodError::named(ErrorCode::Refused, "arm_refused", text)
        }
        StationBuildError::LanxiNoAnswer { address, .. } => {
            MethodError::named(ErrorCode::Refused, "lanxi_no_answer", text)
                .with_detail(json!({"address": address}))
        }
        StationBuildError::LanxiInUse { state, .. } => {
            MethodError::named(ErrorCode::Refused, "hardware_busy", text)
                .with_detail(json!({"holder": format!("the module is in the state {state}")}))
        }
        StationBuildError::LanxiChannels(_) => {
            MethodError::named(ErrorCode::Refused, "not_enough_channels", text)
        }
        StationBuildError::LanxiInputsOnly { asked, .. } => {
            MethodError::named(ErrorCode::Refused, "arm_refused", text)
                .with_detail(json!({"outputs": asked}))
        }
        StationBuildError::LanxiNotAcknowledged { address } => {
            MethodError::named(ErrorCode::Refused, "experimental_not_acknowledged", text)
                .with_detail(json!({"device": address}))
        }
        StationBuildError::LanxiHardwareOff { address } => {
            MethodError::named(ErrorCode::Refused, "lanxi_hardware_off", text)
                .with_detail(json!({"device": address}))
        }
    }
}

#[cfg(test)]
pub(crate) mod fixtures {
    use super::*;
    use hertzforge_hal::DiscoveredChannel;

    /// The bench rig's shape: a chassis, a four-input module and a four-output module.
    pub fn rig(simulated: bool) -> Vec<DiscoveredDevice> {
        let dev = |id: &str, product: &str, n_in: usize, n_out: usize, slot: Option<u32>| {
            let mut d = DiscoveredDevice::new(id, product);
            d.serial = if simulated {
                String::new()
            } else {
                format!("SN-{id}")
            };
            d.simulated = simulated;
            if slot.is_some() {
                d.parent = Some("cDAQ2".into());
                d.slot = slot;
            }
            d.inputs = (0..n_in)
                .map(|k| DiscoveredChannel::new(format!("{id}/ai{k}"), format!("ai{k}")))
                .collect();
            d.outputs = (0..n_out)
                .map(|k| DiscoveredChannel::new(format!("{id}/ao{k}"), format!("ao{k}")))
                .collect();
            d
        };
        vec![
            dev("cDAQ2", "cDAQ-9178", 0, 0, None),
            dev("cDAQ2Mod1", "NI 9234", 4, 0, Some(1)),
            dev("cDAQ2Mod2", "NI 9263", 0, 4, Some(2)),
        ]
    }

    /// A standalone card: its own timing family.
    pub fn card(simulated: bool) -> DiscoveredDevice {
        let mut d = DiscoveredDevice::new("Dev1", "PCIe-6363");
        d.simulated = simulated;
        d.inputs = vec![DiscoveredChannel::new("Dev1/ai0", "ai0")];
        d.outputs = vec![DiscoveredChannel::new("Dev1/ao0", "ao0")];
        d
    }
}

#[cfg(test)]
mod tests {
    use super::fixtures::*;
    use super::*;

    fn scan_of(devices: Vec<DiscoveredDevice>) -> Scan {
        Scan {
            at_unix: 1,
            result: Ok(devices),
        }
    }

    /// Another service's run just finishing is this service's own: a start sent on its end is
    /// taken once the hardware is let go. A lock that is another program's is refused at once,
    /// and one this service goes on holding is refused after the wait.
    #[test]
    fn a_start_waits_for_this_services_own_run_to_free_the_hardware() {
        let dir = std::env::temp_dir().join(format!("hf_own_lock_{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        std::fs::create_dir_all(&dir).unwrap();
        let held = hertzforge_station::lock::acquire(&dir, "127.0.0.1:0", "station").unwrap();
        let t = std::thread::spawn(move || {
            std::thread::sleep(Duration::from_millis(300));
            drop(held);
        });
        let t0 = Instant::now();
        let got = acquire_hardware(&dir, "127.0.0.1:0", "station");
        let waited = t0.elapsed();
        t.join().unwrap();
        assert!(got.is_ok(), "refused while its own run let the hardware go");
        assert!(waited >= Duration::from_millis(250), "no wait: {waited:?}");

        let t0 = Instant::now();
        assert!(acquire_hardware(&dir, "127.0.0.1:0", "station").is_err());
        assert!(t0.elapsed() >= OWN_RUN_RELEASE, "{:?}", t0.elapsed());
        drop(got);
        let _ = std::fs::remove_dir_all(&dir);
    }

    /// Every test type takes the hardware through the one function that waits: a direct
    /// take would refuse a start sent on another test's end.
    #[test]
    fn no_test_type_takes_the_hardware_lock_past_the_shared_wait() {
        let mut dirs = vec![Path::new(env!("CARGO_MANIFEST_DIR")).join("src")];
        let (mut direct, mut shared) = (Vec::new(), 0);
        while let Some(d) = dirs.pop() {
            for e in std::fs::read_dir(d).unwrap() {
                let p = e.unwrap().path();
                if p.is_dir() {
                    dirs.push(p);
                    continue;
                }
                let Ok(text) = std::fs::read_to_string(&p) else {
                    continue;
                };
                let text = text.replace("\r\n", "\n");
                let code = text.split("#[cfg(test)]\nmod ").next().unwrap_or_default();
                shared += code.matches("station::acquire_hardware(").count();
                let test = p.to_string_lossy().ends_with("_tests.rs");
                if code.contains("lock::acquire(") && !test && !p.ends_with("station.rs") {
                    direct.push(p);
                }
            }
        }
        assert!(direct.is_empty(), "{direct:?}");
        assert!(shared >= 15, "only {shared} found");
    }

    /// What a setup's sample rate is chosen from follows the selected station.
    #[test]
    fn the_rates_offered_are_those_the_selected_station_runs_at() {
        let mut s = Stations::new(Arc::new(FixedScanner(Ok(rig(false)))));
        let usual = json!([1024.0, 2048.0, 4096.0, 8192.0, 12800.0, 16384.0, 25600.0, 51200.0]);
        assert_eq!(s.selected_json()["sample_rates_hz"], usual);
        s.selected = Selection::Dt9837 {
            device: "DT9837A-1".into(),
            acknowledged: false,
        };
        assert_eq!(s.selected_json()["sample_rates_hz"], usual);

        let mut scan = rig(false);
        let ids: Vec<String> = scan.iter().map(|d| d.id.clone()).collect();
        for d in &mut scan {
            d.product = "another module".into();
        }
        s.record_scan(scan_of(scan.clone()));
        s.selected = Selection::Ni {
            devices: ids.clone(),
        };
        assert_eq!(s.selected_json()["sample_rates_hz"], usual);
        scan.last_mut().unwrap().product = "NI 9234".into();
        s.record_scan(scan_of(scan));
        let rates = s.sample_rates_hz();
        assert!(!rates.contains(&8192.0), "a 9234 has no 8192 Hz: {rates:?}");
        assert!(rates.windows(2).all(|w| w[0] < w[1]), "{rates:?}");
        for r in &rates {
            let n = 51_200.0 / r;
            assert!((n - n.round()).abs() < 1e-9 && n <= 31.0, "{r}");
            assert_eq!(s.runs_at_hz(*r), *r, "a rate it has is the rate it runs at");
        }
        // A rate it has not is moved up to the next one it has.
        for (asked, n) in [
            (8192.0, 6.0),
            (7000.0, 7.0),
            (1000.0, 31.0),
            (60_000.0, 1.0),
        ] {
            assert_eq!(s.runs_at_hz(asked), 51_200.0 / n, "{asked}");
        }
        s.selected = Selection::Sim;
        assert_eq!(s.runs_at_hz(8192.0), 8192.0);
    }

    #[test]
    fn the_service_starts_on_the_simulator() {
        let s = Stations::new(Arc::new(FixedScanner(Ok(rig(false)))));
        assert_eq!(s.selected(), &Selection::Sim);
        let sel = s.selected_json();
        assert_eq!(sel["class"], "sim");
        assert_eq!(sel["source"], "SIM");
    }

    /// In Simulate mode no selection of NI devices is taken, whatever the scan
    /// found: the station stays the simulator.
    #[test]
    fn simulate_mode_takes_no_ni_selection() {
        let mut s = Stations::new(Arc::new(FixedScanner(Ok(rig(false))))).simulate_only();
        assert!(s.is_simulate_only());
        let devices = vec!["cDAQ2Mod1".to_owned(), "cDAQ2Mod2".to_owned()];
        let e = s
            .select_ni(devices.clone(), scan_of(rig(false)), None)
            .unwrap_err();
        assert_eq!(e.reason, Some("simulate_only"));
        assert_eq!(s.selected(), &Selection::Sim);
        assert_eq!(s.selected_json()["source"], "SIM");
        // The same selection is taken by a service that holds hardware.
        let mut s = Stations::new(Arc::new(FixedScanner(Ok(rig(false)))));
        assert!(!s.is_simulate_only());
        s.select_ni(devices, scan_of(rig(false)), None).unwrap();
        assert_eq!(s.selected_json()["source"], "HARDWARE");
    }

    #[test]
    fn physical_devices_are_hardware_and_driver_simulated_ones_are_not() {
        let mut s = Stations::new(Arc::new(FixedScanner(Ok(rig(false)))));
        let devices = vec!["cDAQ2Mod1".to_owned(), "cDAQ2Mod2".to_owned()];
        s.select_ni(devices.clone(), scan_of(rig(false)), None)
            .unwrap();
        let sel = s.selected_json();
        assert_eq!(sel["class"], "ni_real");
        assert_eq!(sel["source"], "HARDWARE");
        assert_eq!(sel["inputs"], 4);
        assert_eq!(sel["outputs"], 4);
        assert_eq!(sel["timing_family"], "cDAQ2");

        s.select_ni(devices, scan_of(rig(true)), None).unwrap();
        let sel = s.selected_json();
        assert_eq!(
            sel["class"], "ni_simulated",
            "driver-simulated NI is not hardware"
        );
        assert_eq!(sel["source"], "SIM");
    }

    /// A run that binds an output is refused when the LAN-XI station is built, by name and
    /// before the module is opened, and the same plan without its outputs builds. A plan's
    /// acknowledgment is the operator's, never assumed.
    #[test]
    fn a_lanxi_plan_with_an_output_is_refused_at_the_build() {
        use hertzforge_station::lanxi_emulator::{Emulator, EmulatorParams};
        let e = Emulator::start(EmulatorParams {
            type_number: "3050".into(),
            outputs: 2,
            ..EmulatorParams::default()
        })
        .unwrap();
        let at = e.addr().to_string();
        let plan = |acknowledged| StationPlan::Lanxi {
            addresses: vec![at.clone()],
            sync: LanxiSync::default(),
            inputs: vec![format!("{at}/ai1")],
            outputs: vec![format!("{at}/ao1")],
            fs_hz: 16_384.0,
            acknowledged,
        };
        assert!(plan(true).is_hardware());
        let refused = |p: &StationPlan| build(p, &DriverScanner).expect_err("refused");
        let e1 = refused(&plan(true));
        assert_eq!(e1.reason, Some("arm_refused"), "{}", e1.message);
        let why = "once its module's type has been measured";
        assert!(e1.message.contains(why), "{}", e1.message);
        assert_eq!(
            refused(&plan(false).without_outputs()).reason,
            Some("experimental_not_acknowledged")
        );
        let built = build(&plan(true).without_outputs(), &DriverScanner).expect("inputs only");
        assert_eq!(built.station, StationClass::LanxiReal);
        // Shock, SRS and both Mixed Modes ask a station for the rate it states before it
        // is configured. One of 0 was refused at the arm.
        assert_eq!(built.backend.caps().sample_rate_hz, 16_384.0);
        assert!(
            e.commands().iter().all(|c| c.starts_with("GET ")),
            "only read from: {:?}",
            e.commands()
        );
    }

    /// A view states its source from the class's protocol name: every class's name
    /// reads back to the class, and to the source the class gives. Only physical
    /// devices are HARDWARE.
    #[test]
    fn every_class_name_reads_back_to_its_class_and_source() {
        use StationClass as C;
        for class in [
            C::HertzforgeSim,
            C::NiSimulated,
            C::NiReal,
            C::Dt9837Emulated,
            C::Dt9837Real,
            C::LanxiEmulated,
            C::LanxiReal,
        ] {
            let name = class_name(class);
            assert_eq!(class_from_name(name), Some(class), "{name}");
            assert_eq!(source_of_name(name), source_of(class), "{name}");
            assert_eq!(source_of(class) == "HARDWARE", is_physical(class), "{name}");
        }
        assert_eq!(source_of(C::Dt9837Real), "HARDWARE");
        assert_eq!(source_of(C::Dt9837Emulated), "SIM");
        assert_eq!(source_of(C::LanxiReal), "HARDWARE");
        assert_eq!(source_of(C::LanxiEmulated), "SIM");
        assert_eq!(class_from_name("dt9837"), None, "a kind is not a class");
        assert_eq!(
            source_of_name("dt9837"),
            "HARDWARE",
            "an unknown name is not SIM"
        );
    }

    #[test]
    fn a_selection_is_refused_by_name_and_never_falls_back() {
        let mut s = Stations::new(Arc::new(FixedScanner(Ok(rig(false)))));
        let e = s
            .select_ni(vec!["cDAQ9Mod1".into()], scan_of(rig(false)), None)
            .unwrap_err();
        assert_eq!(e.reason, Some("devices_absent"));
        assert_eq!(e.detail.as_ref().unwrap()["missing"][0], "cDAQ9Mod1");
        assert_eq!(
            s.selected(),
            &Selection::Sim,
            "the selection did not change"
        );

        let mut mixed = rig(false);
        mixed[2].simulated = true;
        let e = s
            .select_ni(
                vec!["cDAQ2Mod1".into(), "cDAQ2Mod2".into()],
                scan_of(mixed),
                None,
            )
            .unwrap_err();
        assert_eq!(e.reason, Some("mixed_simulated_and_real"));

        let mut two = rig(false);
        two.push(card(false));
        let e = s
            .select_ni(vec!["cDAQ2Mod1".into(), "Dev1".into()], scan_of(two), None)
            .unwrap_err();
        assert_eq!(e.reason, Some("mixed_timing_families"));

        let no_driver = Scan {
            at_unix: 1,
            result: Err(ScanFailure {
                reason: "ni_driver_unavailable",
                message: "not installed".into(),
            }),
        };
        let e = s
            .select_ni(vec!["cDAQ2Mod1".into()], no_driver, None)
            .unwrap_err();
        assert_eq!(e.reason, Some("ni_driver_unavailable"));

        let e = s
            .select_ni(
                vec!["cDAQ2Mod1".into()],
                scan_of(rig(false)),
                Some("another process".into()),
            )
            .unwrap_err();
        assert_eq!(e.reason, Some("hardware_busy"));
        assert_eq!(s.selected(), &Selection::Sim);
    }

    #[test]
    fn the_scan_maps_to_the_named_unavailable_reasons() {
        let s = take_scan(&FixedScanner(Err(StationBuildError::NiDriverUnavailable(
            "tried nicaiu".into(),
        ))));
        assert_eq!(s.result.unwrap_err().reason, "ni_driver_unavailable");
        let s = take_scan(&FixedScanner(Ok(Vec::new())));
        assert_eq!(s.result.unwrap_err().reason, "no_ni_devices");
        let s = take_scan(&FixedScanner(Err(StationBuildError::Ni("-50103".into()))));
        assert_eq!(s.result.unwrap_err().reason, "scan_failed");
    }

    #[test]
    fn the_list_names_chassis_modules_and_channel_halves() {
        let mut s = Stations::new(Arc::new(FixedScanner(Ok(rig(false)))));
        s.record_scan(scan_of(rig(false)));
        let list = s.list();
        let ni = &list["stations"][1];
        assert_eq!(ni["available"], true);
        let devices = ni["devices"].as_array().unwrap();
        assert_eq!(devices[0]["id"], "cDAQ2");
        assert_eq!(devices[0]["parent"], Value::Null);
        assert_eq!(devices[1]["parent"], "cDAQ2");
        assert_eq!(devices[1]["slot"], 1);
        assert_eq!(devices[1]["timing_family"], "cDAQ2");
        assert_eq!(
            devices[1]["inputs"][0],
            json!({"id": "ai0", "label": "ai0"}),
            "the channel id is the trailing half, as the table binds it"
        );
        assert_eq!(devices[2]["outputs"][3]["id"], "ao3");
    }

    #[test]
    fn a_station_says_what_its_devices_can_do_and_what_they_can_do_together() {
        let mut a = DiscoveredDevice::new("A", "X");
        a.inputs = vec![hertzforge_hal::DiscoveredChannel::new("A/ai0", "ai0")];
        a.capabilities = DeviceCapabilities {
            input_ranges_v: vec![5.0],
            iepe: Some(true),
            min_rate_hz: Some(1651.6),
            max_rate_hz: Some(51_200.0),
            ..DeviceCapabilities::default()
        };
        let mut b = a.clone();
        b.capabilities.input_ranges_v = vec![1.0, 10.0];
        b.capabilities.iepe = Some(false);
        let mut out = DiscoveredDevice::new("B", "Y");
        out.outputs = vec![hertzforge_hal::DiscoveredChannel::new("B/ao0", "ao0")];
        out.capabilities = DeviceCapabilities {
            output_ranges_v: vec![10.0],
            min_rate_hz: Some(0.02),
            max_rate_hz: Some(40_000.0),
            ..DeviceCapabilities::default()
        };
        assert_eq!(
            capabilities_json(&b.capabilities),
            json!({"input_ranges_v": [1.0, 10.0], "output_ranges_v": null, "iepe": false,
                   "sample_rate_hz": {"min": 1651.6, "max": 51_200.0}})
        );
        // The least of each: the smaller input limit, no IEPE where one lacks it, and
        // the rates both the inputs and the output have.
        assert_eq!(
            together(&[&a, &b, &out]),
            json!({"max_input_v": 5.0, "max_output_v": 10.0, "iepe": false,
                   "sample_rate_hz": {"min": 1651.6, "max": 40_000.0}})
        );
        // One that did not say leaves the fact unknown for all.
        b.capabilities = DeviceCapabilities::default();
        assert_eq!(
            together(&[&a, &b, &out]),
            json!({"max_input_v": null, "max_output_v": 10.0, "iepe": null,
                   "sample_rate_hz": {"min": null, "max": null}})
        );
        // The simulator has no hardware and no limits.
        assert_eq!(
            together(&[]),
            json!({"max_input_v": null, "max_output_v": null, "iepe": null,
                   "sample_rate_hz": {"min": null, "max": null}})
        );
    }

    #[test]
    fn an_ni_run_is_built_from_the_scan_and_is_never_a_simulator() {
        let plan = StationPlan::Ni {
            devices: vec!["cDAQ2Mod1".into(), "cDAQ2Mod2".into()],
            inputs: vec!["cDAQ2Mod1/ai0".into()],
            outputs: vec!["cDAQ2Mod2/ao0".into()],
            fs_hz: 12_800.0,
        };
        let st = build(&plan, &FixedScanner(Ok(rig(false)))).unwrap();
        assert_eq!(st.station, StationClass::NiReal);
        assert_eq!(st.provenance.backend_kind, "hertzforge-hal-ni");
        let st = build(&plan, &FixedScanner(Ok(rig(true)))).unwrap();
        assert_eq!(st.station, StationClass::NiSimulated);

        let e = build(
            &plan,
            &FixedScanner(Err(StationBuildError::NiDriverUnavailable("x".into()))),
        )
        .unwrap_err();
        assert_eq!(e.reason, Some("ni_driver_unavailable"));
        let mut gone = rig(false);
        gone.remove(2);
        let e = build(&plan, &FixedScanner(Ok(gone))).unwrap_err();
        assert_eq!(e.reason, Some("devices_absent"));
    }

    #[test]
    fn the_sim_run_is_built_on_the_shared_clock_plant() {
        let st = build(&StationPlan::sim(8192.0), &DriverScanner).unwrap();
        assert_eq!(st.station, StationClass::HertzforgeSim);
        let caps = st.backend.caps();
        assert_eq!(caps.clock, hertzforge_hal::ClockDomain::Shared);
        assert_eq!(caps.max_input_channels, SIM_INPUTS);
    }

    /// `n_in` Control rows then `n_drive` Drive rows.
    fn mimo_shock_table(n_in: u32, n_drive: u32) -> hertzforge_channel_table::ChannelTable {
        use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
        let mut t = ChannelTable::new();
        for i in 0..n_in {
            let mut c = Channel::new(i);
            c.role = ChannelRole::Control;
            t.channels.push(c);
        }
        for d in 0..n_drive {
            let mut c = Channel::new(n_in + d);
            c.role = ChannelRole::Drive;
            c.units = Units::VoltageV;
            t.channels.push(c);
        }
        t
    }

    fn mimo_shock_arm(
        st: &mut StationBackend,
        t: &hertzforge_channel_table::ChannelTable,
    ) -> Result<(), hertzforge_hal::HalError> {
        st.backend.open()?;
        let acq = hertzforge_hal::AcquisitionConfig::new(st.backend.caps().sample_rate_hz, 256);
        st.backend.configure(t, &acq)?;
        st.backend.arm()?;
        st.backend.stop()
    }

    #[test]
    fn mimo_shock_the_default_sim_plan_is_the_single_output_station() {
        let plan = StationPlan::sim(8192.0);
        assert!(matches!(
            plan,
            StationPlan::Sim {
                plant: None,
                outputs: None,
                ..
            }
        ));
        let mut st = build(&plan, &DriverScanner).unwrap();
        let caps = st.backend.caps();
        assert_eq!(caps.max_input_channels, SIM_INPUTS);
        assert_eq!(caps.max_output_channels, SIM_OUTPUTS);
        assert_eq!(caps.sample_rate_hz, 8192.0);
        // One drive arms; a second drive row is refused by the station itself.
        mimo_shock_arm(&mut st, &mimo_shock_table(1, 1)).unwrap();
        let mut st = build(&plan, &DriverScanner).unwrap();
        let e = mimo_shock_arm(&mut st, &mimo_shock_table(1, 2)).unwrap_err();
        assert!(e.to_string().contains("exceeds max 1"), "{e}");
    }

    #[test]
    fn mimo_shock_a_modal_four_by_four_plant_arms_with_four_drive_rows() {
        let plant = hertzforge_station::SimStandardPlant::from_name("modal-4x4").unwrap();
        let plan = StationPlan::Sim {
            fs_hz: 8192.0,
            plant: Some(SimPlant::Modal(plant)),
            outputs: Some(4),
        };
        let mut st = build(&plan, &DriverScanner).unwrap();
        assert_eq!(st.station, StationClass::HertzforgeSim);
        assert_eq!(st.backend.caps().max_output_channels, 4);
        mimo_shock_arm(&mut st, &mimo_shock_table(4, 4)).unwrap();
        // The sized plant refuses a table of another size.
        let mut st = build(&plan, &DriverScanner).unwrap();
        assert!(mimo_shock_arm(&mut st, &mimo_shock_table(4, 3)).is_err());
    }

    /// A sine structure arms at its own size, refuses another, and its run's identity
    /// names it; the shock and modal identities are as before (no `structure`).
    #[test]
    fn mimo_sine_a_sine_structure_arms_by_name_and_is_recorded() {
        let s = hertzforge_station::SimSineStructure::from_name("sine-tall-6x3").unwrap();
        let plan = StationPlan::Sim {
            fs_hz: 16_384.0,
            plant: Some(SimPlant::SineStructure(s)),
            outputs: None,
        };
        let mut st = build(&plan, &DriverScanner).unwrap();
        assert_eq!(st.station, StationClass::HertzforgeSim);
        assert_eq!(st.backend.caps().max_output_channels, 3);
        mimo_shock_arm(&mut st, &mimo_shock_table(6, 3)).unwrap();
        let mut st = build(&plan, &DriverScanner).unwrap();
        assert!(mimo_shock_arm(&mut st, &mimo_shock_table(6, 4)).is_err());
        let mut st = build(&plan, &DriverScanner).unwrap();
        assert!(mimo_shock_arm(&mut st, &mimo_shock_table(4, 3)).is_err());

        let id = sim_identity(&sim_spec(16_384.0, Some(&SimPlant::SineStructure(s)), None));
        assert_eq!(id["model"], "sine_structure");
        assert_eq!(id["structure"], "sine-tall-6x3");
        assert_eq!(id["parameters"]["sample_rate_hz"], 16_384.0);
        let shock = hertzforge_station::SimShockPlant::from_name("shock-linear-4x4").unwrap();
        let id = sim_identity(&sim_spec(12_800.0, Some(&SimPlant::Shock(shock)), None));
        assert_eq!(id["model"], "shock");
        assert!(id.get("structure").is_none());
        let modal = hertzforge_station::SimStandardPlant::from_name("modal-4x4").unwrap();
        let id = sim_identity(&sim_spec(8192.0, Some(&SimPlant::Modal(modal)), None));
        assert_eq!(id["model"], "modal");
        assert!(id.get("structure").is_none());
    }

    #[test]
    fn mimo_shock_an_output_count_alone_widens_the_resonator_station() {
        let plan = StationPlan::Sim {
            fs_hz: 8192.0,
            plant: None,
            outputs: Some(2),
        };
        let mut st = build(&plan, &DriverScanner).unwrap();
        assert_eq!(st.backend.caps().max_output_channels, 2);
        mimo_shock_arm(&mut st, &mimo_shock_table(1, 2)).unwrap();
    }

    /// A table for [`crate::sim_plant::test_plant`]: a control at `2Z+`, a monitor at
    /// `1X+` and the drive at `5Z+`.
    fn plant_table() -> ChannelTable {
        let row = |index: u32, role: hertzforge_channel_table::ChannelRole, node: u32, d: &str| {
            let mut c = hertzforge_channel_table::Channel::new(index);
            c.enabled = true;
            c.role = role;
            c.units = if role == hertzforge_channel_table::ChannelRole::Drive {
                hertzforge_channel_table::Units::VoltageV
            } else {
                hertzforge_channel_table::Units::AccelG
            };
            c.analysis.node = Some(node);
            c.analysis.direction = d.to_owned();
            c
        };
        ChannelTable {
            channels: vec![
                row(1, hertzforge_channel_table::ChannelRole::Control, 2, "Z+"),
                row(2, hertzforge_channel_table::ChannelRole::Monitor, 1, "X+"),
                row(3, hertzforge_channel_table::ChannelRole::Drive, 5, "Z+"),
            ],
            ..ChannelTable::default()
        }
    }

    fn with_plant() -> Stations {
        let mut st = Stations::new(Arc::new(FixedScanner(Ok(Vec::new()))));
        st.select_sim(SimModels {
            plant: Some(Arc::new(crate::sim_plant::test_plant())),
            ..SimModels::default()
        });
        st
    }

    #[test]
    fn a_plant_from_a_file_is_the_station_a_single_drive_run_arms_on() {
        let st = with_plant();
        assert_eq!(st.given_plant().map(|p| p.name.as_str()), Some("bracket"));
        assert_eq!(st.selected_json()["simulator"]["plant"]["name"], "bracket");
        let plan = st.sim_plan(4096.0, &plant_table()).unwrap();
        let StationPlan::Sim {
            fs_hz,
            plant: Some(SimPlant::Given(given)),
            outputs,
        } = &plan
        else {
            panic!("{plan:?}")
        };
        assert_eq!(*fs_hz, 4096.0);
        // The plant on the table's rows, in the table's order: 2Z+ then 1X+.
        let hertzforge_hal_sim::PlantModel::Modal(m) = &given.model else {
            panic!("not modal")
        };
        assert_eq!(m.modes[0].output_shape, vec![-0.25, 0.5]);
        // The station is the plant's: its size, its noise, its seed and its delay.
        let spec = sim_spec(*fs_hz, Some(&SimPlant::Given(given.clone())), *outputs);
        assert_eq!((spec.max_input_channels, spec.max_output_channels), (2, 1));
        assert_eq!((spec.noise_level, spec.seed), (0.002, 11));
        assert_eq!(spec.transport_delay_samples, 3);
        assert!(spec.shared_clock);
        let built = build(&plan, &DriverScanner).unwrap();
        assert_eq!(built.station, StationClass::HertzforgeSim);
        let caps = built.backend.caps();
        assert_eq!((caps.max_input_channels, caps.max_output_channels), (2, 1));
        assert_eq!(caps.clock, hertzforge_hal::ClockDomain::Shared);
        // The record names the file, and none of the resonator bank's parameters.
        let id = sim_identity(&spec);
        assert_eq!(id["model"], "plant_file");
        assert_eq!(
            id["plant"],
            json!({"name": "bracket", "kind": "modal", "sha256": "ab".repeat(32)})
        );
        assert_eq!(
            id["parameters"],
            json!({"sample_rate_hz": 4096.0, "noise_level": 0.002, "transport_delay_samples": 3,
                   "inputs": 2, "outputs": 1, "modes": 2, "softening_modes": 0})
        );
        assert_eq!(id["seed"], 11);
        // With no plant held it is the resonator bank, as before.
        let plain = Stations::new(Arc::new(FixedScanner(Ok(Vec::new()))));
        assert!(matches!(
            plain.sim_plan(4096.0, &plant_table()).unwrap(),
            StationPlan::Sim {
                plant: None,
                outputs: None,
                ..
            }
        ));
    }

    #[test]
    fn a_plant_from_a_file_that_cannot_be_played_is_refused_with_the_reason() {
        let st = with_plant();
        // A row at a place the plant has no output.
        let mut table = plant_table();
        table.channels[1].analysis.node = Some(8);
        let e = st.sim_plan(4096.0, &table).unwrap_err();
        assert_eq!(e.reason, Some("arm_refused"));
        assert_eq!(
            e.message,
            "The channel table does not go on the simulator's structure \"bracket\": row 2 is at \
             8X+, and the structure has no output there."
        );
        let detail = e.detail.unwrap();
        assert_eq!(detail["plant"], "bracket");
        assert_eq!(detail["rows"].as_array().map(Vec::len), Some(1));
        // A rate the plant's 480 Hz mode does not fit under.
        let e = st.sim_plan(800.0, &plant_table()).unwrap_err();
        assert_eq!(e.reason, Some("arm_refused"));
        assert!(
            e.message.starts_with(
                "The simulator's structure \"bracket\" does not play at 800 Hz: mode 1 at 480 Hz"
            ),
            "{}",
            e.message
        );
        // More than three rows are counted, not listed.
        let plant = crate::sim_plant::test_plant();
        let rows: Vec<String> = (1..=5).map(|k| format!("row {k}")).collect();
        assert_eq!(
            plant_rows_words(&plant, &rows),
            "The channel table does not go on the simulator's structure \"bracket\": row 1; row 2; \
             row 3; and 2 more."
        );
    }

    #[test]
    fn a_test_type_that_plays_no_plant_file_refuses_while_the_station_holds_one() {
        let st = with_plant();
        let e = st.no_given_plant("Sine").unwrap_err();
        assert_eq!(e.reason, Some("arm_refused"));
        assert_eq!(
            e.message,
            "The simulator holds the structure \"bracket\" from a file, and Sine does not play a \
             structure from a file; select the simulator without it."
        );
        assert_eq!(e.detail.unwrap()["plant"], "bracket");
        // With none held there is nothing to refuse.
        let plain = Stations::new(Arc::new(FixedScanner(Ok(Vec::new()))));
        assert!(plain.no_given_plant("Sine").is_ok());
        assert!(plain.given_plant().is_none());
    }

    #[test]
    fn the_simulators_models_are_held_with_the_station_and_named_in_selected() {
        let mut st = Stations::new(Arc::new(FixedScanner(Ok(Vec::new()))));
        assert_eq!(
            st.selected_json()["simulator"],
            json!({"shock_plant": null, "sine_structure": null})
        );
        let models = SimModels::from_params(Some(&json!({
            "shock_plant": "shock-jointed-6x3", "sine_structure": "sine-weak-4x4"})))
        .unwrap();
        st.select_sim(models.clone());
        assert_eq!(st.sim_models(), &models);
        assert_eq!(
            st.selected_json()["simulator"],
            json!({"shock_plant": "shock-jointed-6x3", "sine_structure": "sine-weak-4x4"})
        );
        // The list names every model the station may take, with its size.
        let list = st.list();
        let shock = list["stations"][0]["models"]["shock_plant"]
            .as_array()
            .unwrap();
        assert_eq!(shock.len(), crate::mimo_shock::config::PLANTS.len());
        assert!(shock.contains(&json!({"name": "shock-jointed-6x3", "inputs": 6, "drives": 3})));
        let sine = list["stations"][0]["models"]["sine_structure"]
            .as_array()
            .unwrap();
        assert_eq!(
            sine.len(),
            crate::mimo_sine::config::structure_names().len()
        );
    }

    #[test]
    fn a_model_the_simulator_does_not_have_is_refused_by_its_param() {
        for (v, param) in [
            (json!({"shock_plant": "no-such"}), "simulator.shock_plant"),
            (
                json!({"sine_structure": "sine-none"}),
                "simulator.sine_structure",
            ),
            (json!({"sine_structure": 3}), "simulator.sine_structure"),
            (json!({"structure": "shock-linear-4x4"}), "simulator"),
            // A plant is its file and the file's checksum, not a name.
            (json!({"plant": "shock-linear-4x4"}), "simulator.plant"),
            (json!("sine-weak-4x4"), "simulator"),
        ] {
            let e = SimModels::from_params(Some(&v)).unwrap_err();
            assert_eq!(e.reason, Some("bad_params"), "{v}");
            assert_eq!(
                e.detail.as_deref().map(|d| d["param"].clone()),
                Some(json!(param)),
                "{v}"
            );
        }
        assert_eq!(SimModels::from_params(None).unwrap(), SimModels::default());
        assert_eq!(
            SimModels::from_params(Some(&json!({"shock_plant": null}))).unwrap(),
            SimModels::default()
        );
    }

    /// An unset `twr_structure` (absent or null) is today's station: the default
    /// models, the key not named in the selection or the station list, no structure
    /// for MIMO TWR, and the single-output simulator unchanged.
    #[test]
    fn mimo_twr_an_unset_structure_is_todays_station() {
        let before = Stations::new(Arc::new(FixedScanner(Ok(vec![]))));
        for v in [None, Some(json!({})), Some(json!({"twr_structure": null}))] {
            let m = SimModels::from_params(v.as_ref()).unwrap();
            assert_eq!(m, SimModels::default());
            assert!(m.twr().is_none());
            assert_eq!(
                m.to_json(),
                json!({"shock_plant": null, "sine_structure": null}),
                "an unset key is not named"
            );
            let mut st = Stations::new(Arc::new(FixedScanner(Ok(vec![]))));
            st.select_sim(m);
            assert_eq!(st.list(), before.list());
        }
        // MIMO TWR is offered: the station list names every structure.
        assert_eq!(
            sim_model_list()["twr_structure"].as_array().map(Vec::len),
            Some(SimTwrStructure::ALL.len())
        );
        let id = sim_identity(&sim_spec(8192.0, None, None));
        assert_eq!(id["model"], "resonator_bank");
        assert!(id.get("structure").is_none());
    }

    /// Every MIMO TWR structure name is accepted, stated back, and arms a simulator
    /// station with the structure's responses and drives, at its rate, noise and
    /// seed; a table of another size is refused; the run's identity names it.
    #[test]
    fn mimo_twr_every_structure_name_arms_a_station_at_its_size() {
        assert_eq!(twr_structure_names().len(), SimTwrStructure::ALL.len());
        for s in SimTwrStructure::ALL {
            let name = s.name();
            let m = SimModels::from_params(Some(&json!({"twr_structure": name}))).unwrap();
            assert_eq!(m.twr(), Some(s), "{name}");
            assert_eq!(m.to_json()["twr_structure"], name);
            let (n_out, n_d) = s.dims();
            let plan = StationPlan::twr(m.twr().unwrap());
            let mut st = build(&plan, &DriverScanner).unwrap();
            assert_eq!(st.station, StationClass::HertzforgeSim);
            let caps = st.backend.caps();
            assert_eq!(
                (caps.max_input_channels, caps.max_output_channels),
                (n_out as u32, n_d as u32),
                "{name}"
            );
            assert_eq!(caps.sample_rate_hz, s.rate_hz(), "{name}");
            mimo_shock_arm(&mut st, &mimo_shock_table(n_out as u32, n_d as u32)).unwrap();
            let mut st = build(&plan, &DriverScanner).unwrap();
            assert!(
                mimo_shock_arm(&mut st, &mimo_shock_table(n_out as u32, n_d as u32 + 1)).is_err(),
                "{name}"
            );
            let StationPlan::Sim {
                fs_hz,
                plant,
                outputs,
            } = &plan
            else {
                panic!("a simulator plan")
            };
            let id = sim_identity(&sim_spec(*fs_hz, plant.as_ref(), *outputs));
            assert_eq!(id["model"], "twr_structure");
            assert_eq!(id["structure"], name);
            assert_eq!(id["parameters"]["sample_rate_hz"], s.rate_hz());
            assert_eq!(id["parameters"]["noise_level"], s.noise_level());
            assert_eq!(id["seed"], s.noise_seed());
        }
    }

    /// A MIMO TWR run's record says what was simulated: the structure by its key and
    /// its parameters as the structure states them, and none of the resonator bank's
    /// resonances or feedthrough, which a structure does not play.
    #[test]
    fn mimo_twr_the_record_states_the_structure_and_not_the_resonator_bank() {
        for s in SimTwrStructure::ALL {
            let name = s.name();
            let id = sim_identity(&sim_spec(
                s.rate_hz(),
                Some(&SimPlant::TwrStructure(s)),
                None,
            ));
            let p = &id["parameters"];
            assert_eq!(id["model"], "twr_structure", "{name}");
            assert_eq!(id["structure"], name);
            assert_eq!(id["seed"], s.noise_seed(), "{name}");
            assert!(p.get("resonances").is_none(), "{name}: {p}");
            assert!(p.get("feedthrough").is_none(), "{name}: {p}");
            let (n_out, n_d) = s.dims();
            let (lo, hi) = s.band_hz();
            let level = s.level_design().map_or(Value::Null, |d| {
                json!({"drop_bandwidths": d.drop_bandwidths, "damping_factor": d.damping_factor})
            });
            assert_eq!(
                p,
                &json!({
                    "sample_rate_hz": s.rate_hz(),
                    "band_hz": [lo, hi],
                    "full_level_g_rms": s.full_level_g_rms(),
                    "noise_level": s.noise_level(),
                    "responses": n_out,
                    "controls": s.n_controls(),
                    "drives": n_d,
                    "level_design": level,
                    "transport_delay_samples": 0,
                }),
                "{name}"
            );
        }
    }

    /// A MIMO TWR structure the simulator does not have is refused by its name,
    /// `bad_params` on `simulator.twr_structure`, the message naming the ones it has;
    /// so is a value that is not a name.
    #[test]
    fn mimo_twr_an_unknown_structure_is_refused_by_name() {
        let e =
            SimModels::from_params(Some(&json!({"twr_structure": "twr-linear-5x5"}))).unwrap_err();
        assert_eq!(e.reason, Some("bad_params"));
        assert_eq!(
            e.detail.as_deref().map(|d| d["param"].clone()),
            Some(json!("simulator.twr_structure"))
        );
        assert!(e.message.contains("\"twr-linear-5x5\""), "{}", e.message);
        for s in SimTwrStructure::ALL {
            assert!(e.message.contains(s.name()), "{}", e.message);
        }
        let e = SimModels::from_params(Some(&json!({"twr_structure": 4}))).unwrap_err();
        assert_eq!(e.reason, Some("bad_params"));
        assert_eq!(
            e.detail.as_deref().map(|d| d["param"].clone()),
            Some(json!("simulator.twr_structure"))
        );
    }

    /// A structure is played only at the rate it is stated at.
    #[test]
    fn mimo_twr_a_structure_is_refused_at_another_rate() {
        let s = SimTwrStructure::from_name("twr-linear-4x4").unwrap();
        let plan = StationPlan::Sim {
            fs_hz: 16_384.0,
            plant: Some(SimPlant::TwrStructure(s)),
            outputs: None,
        };
        let e = build(&plan, &DriverScanner).unwrap_err();
        assert_eq!(e.reason, Some("arm_refused"));
        assert!(build(&StationPlan::twr(s), &DriverScanner).is_ok());
    }

    #[test]
    fn an_arm_is_refused_when_the_models_changed_since_configure() {
        assert!(models_unchanged(Some("sine-weak-4x4"), Some("sine-weak-4x4")).is_ok());
        assert!(models_unchanged(None, None).is_ok());
        assert!(models_unchanged(None, Some("sine-weak-4x4")).is_err());
        assert!(models_unchanged(Some("sine-weak-4x4"), None).is_err());
    }
}
