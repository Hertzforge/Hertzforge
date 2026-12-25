//! The controller's MIMO Random service behind the wire's driver trait.
//!
//! [`ServiceDriver`] implements [`MimoRunDriver`] on
//! [`hertzforge_mimo_random::MimoRandomService`]. The service is a synchronous state
//! machine whose identification and control loops are blocking calls of many engine
//! blocks, so it lives on its own run thread, as single-output Random's does
//! (`crate::random::run`):
//!
//! - The driver's methods return promptly. They answer from what the run thread last
//!   published (the status, an owned snapshot of the display quantities, the report)
//!   and hand commands to the thread over a channel.
//! - The operator's stop and abort reach the station directly, without waiting for a
//!   blocking call to end: a stop while the loop drives starts the drive ramp-down at
//!   the next output block (the service's own ramp, shared); a stop or an abort at any
//!   other time sets the station signal ([`crate::random::backend::Interruptible`]),
//!   which takes the drive down with the station's own stop at the next engine block.
//! - Any failure on the run thread ends in the station's emergency stop: every call
//!   into the service is contained, and the station is wrapped so that dropping it
//!   (after a panic, at the end of the run, or when the service drops the run) takes
//!   the drive to zero.
//!
//! The setup's reference is put on the run's line grid here: an inline reference is
//! interpolated onto the grid's lines inside its own band, and a reference file is
//! read with `hertzforge-reference` after its SHA-256 is checked against the one the
//! setup names.

use super::check::Validation;
use super::driver::{
    Curve, DriveVerdict, Fault, Gates, IdentificationInfo, LawRef, MimoReport, MimoRunDriver,
    MimoRunHandle, MimoStatus, OverrideAck, OverrideReason, PackedBlock, Prediction,
    QuantitySelector, Series, StartContext, StartWait, StopOutcome, LIMITS_DIFFER, OVER_OWN_ABORT,
    UNDER_OWN_ABORT,
};
use super::holds::{channels_of, Holds};
use super::limits;
use super::model::{self, Judged, LoadRequest, LoadedModel, Measured, Mode, SetupHold};
use super::record::{self as mrec, Names};
use super::setup::{ControlSpace, MimoSetup, RealMatrix, Reference};
use crate::protocol::{ErrorCode, MethodError};
use crate::random::backend::{Interruptible, ABORT, STOP};
use crate::random::record as rrec;
use crate::random::view::{End, RecordRef, State};
use crate::record::tap::{self, Recording};
use crate::record::{LogHandle, ProblemFn, RecordOptions, RecordStatus, RunRecord};
use crate::sim_plant::PlantFile;
use crate::station::{self, NiScanner};
use crate::table::{Item, Report};
use crate::views::Role;
use hertzforge_article_model::ledger::{Action, ActionKind, CheckKind, Verdict};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_law_host::{Breakpoint, Param, ParamKind, ParamSpec, ParamValue};
use hertzforge_mimo_random::config::{Caps as DriveCaps, EstimationWindow, LimitSpec};
use hertzforge_mimo_random::guards::OutputFault;
use hertzforge_mimo_random::quantities::QuantitySnapshot;
use hertzforge_mimo_random::{
    BurstEnd, CheckBurst, DriveSpec, FrfMode, MimoConfig, MimoError, MimoFaultReason, MimoQuantity,
    MimoRandomService, MimoState, MimoTripKind, MimoTripRecord, ReferenceSpec,
};
use hertzforge_random::service::config::LevelSchedule;
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_random::LoopConfig;
use hertzforge_random_laws::{
    builtin_mimo_manifest, may_arm_on_hardware, BuiltinMimo, CatalogEntry, LawCatalog, LawChoice,
    MimoLawFactory,
};
use hertzforge_sdm::law::Tolerances;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use hertzforge_shaker_db::{MovingMass, ShakerRecord};
use hertzforge_station::{BackendKind, SimPlant, SimPlantSpec, SimStandardPlant, StationSpec};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicU64, AtomicU8, Ordering};
use std::sync::mpsc::{self, Receiver, RecvTimeoutError, Sender, TryRecvError};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// How long a driver call waits for the run thread to answer a command.
pub const ANSWER_WAIT: Duration = Duration::from_secs(60);

/// The law catalog the control service keeps, shared with the driver so a law file
/// chosen in the setup is resolved through the law host.
pub type SharedCatalog = Arc<Mutex<Option<LawCatalog>>>;

/// What the driver needs from the service that makes it.
#[derive(Clone)]
pub struct AdapterOptions {
    /// The local data directory: the NI hardware lock and the law catalog live here.
    pub data_root: PathBuf,
    /// Where the run's records go (`None`: the controller's local default).
    pub capture_root: Option<PathBuf>,
    /// Simulated seconds per wall second on the simulator; 0 runs unpaced.
    pub sim_speed: f64,
    pub scanner: Arc<dyn NiScanner>,
    /// What the hardware lock names as this service's address.
    pub bind: String,
    /// The service's law catalog, for a law file the setup names.
    pub catalog: Option<SharedCatalog>,
    /// A law to run in place of the one the catalog resolves (a law built
    /// elsewhere, such as a law file resolved by the caller). `None` in service.
    pub law_factory: Option<Arc<dyn MimoLawFactory>>,
    /// How the run's record is written (`docs/run-folder.md`).
    pub record: RecordOptions,
    /// How long a driver call waits for the run thread to answer. [`ANSWER_WAIT`] in
    /// service; a test of a start that is not answered in time sets a shorter one.
    pub answer_wait: Duration,
    /// Called on the run thread once the station is built, before it is locked or
    /// armed. Tests stand in for a slow hardware build with it; `None` in service.
    pub station_built: Option<Arc<dyn Fn() + Send + Sync>>,
    /// Called on the run thread once the run service has armed the station (its
    /// tasks made and reserved), before the record opens or any block runs. On NI
    /// hardware this arm is the slow part of a start. Tests stand in for a slow arm
    /// with it; `None` in service.
    pub station_armed: Option<Arc<dyn Fn() + Send + Sync>>,
}

impl AdapterOptions {
    /// Options with no catalog, run unpaced, records under `root`.
    pub fn local(root: &Path, scanner: Arc<dyn NiScanner>) -> AdapterOptions {
        AdapterOptions {
            data_root: root.to_path_buf(),
            capture_root: Some(root.to_path_buf()),
            sim_speed: 0.0,
            scanner,
            bind: "ws://127.0.0.1:0/".into(),
            catalog: None,
            law_factory: None,
            record: RecordOptions::default(),
            answer_wait: ANSWER_WAIT,
            station_built: None,
            station_armed: None,
        }
    }
}

/// A driver factory that runs every MIMO setup on the controller's service.
pub fn factory(opts: AdapterOptions) -> super::driver::DriverFactory {
    Arc::new(move |ctx: &StartContext| Box::new(ServiceDriver::new(opts.clone()).on_station(ctx)))
}

// ---- the reference on the run's grid ------------------------------------------------

/// The reference as the run uses it: on the grid's lines, in the control space,
/// with tolerances and band.
#[derive(Debug, Clone)]
pub struct GridReference {
    pub spec: ReferenceSpec,
    /// Where it came from, in words, for the run's log.
    pub source: String,
}

/// The run's line grid: `nfft / 2 + 1` lines at `fs / nfft`.
fn grid_of(setup: &MimoSetup) -> (usize, f64) {
    (setup.estimation.n_pts / 2 + 1, setup.df_hz())
}

fn tolerances_about(sdm: &HermitianStack, band: (usize, usize), setup: &MimoSetup) -> Tolerances {
    let n = sdm.n();
    let mut t = Tolerances::none(sdm.lines(), n);
    for i in 0..n {
        let (alarm, abort) = setup.band_of(i);
        for line in band.0..band.1 {
            let p = sdm.get(line, i, i).re;
            let k = line * n + i;
            t.alarm_upper[k] = p * 10f64.powf(alarm[1] / 10.0);
            t.alarm_lower[k] = p * 10f64.powf(-alarm[0] / 10.0);
            t.abort_upper[k] = p * 10f64.powf(abort[1] / 10.0);
            t.abort_lower[k] = p * 10f64.powf(-abort[0] / 10.0);
        }
    }
    t
}

/// An inline reference on the run's grid: every grid line inside the reference's
/// first and last frequency, each packed element interpolated linearly between the
/// two reference lines around it (a convex combination of two positive
/// semi-definite matrices is one too). Lines outside are zero.
pub fn inline_on_grid(
    setup: &MimoSetup,
    freqs: &[f64],
    n: usize,
    re: &[f64],
    im: &[f64],
) -> Result<GridReference, String> {
    let (lines, df) = grid_of(setup);
    let per = HermitianStack::packed_len(n);
    if freqs.len() < 2 || re.len() != freqs.len() * per || im.len() != re.len() {
        return Err("the inline reference's shape does not match its line count".into());
    }
    let (f0, f1) = (freqs[0], freqs[freqs.len() - 1]);
    let eps = 1e-9 * df;
    let lo = ((f0 - eps) / df).ceil().max(1.0) as usize;
    let hi = (((f1 + eps) / df).floor() as usize + 1).min(lines);
    if hi <= lo + 1 {
        return Err(format!(
            "the reference spans {f0} to {f1} Hz, fewer than two lines of the {df} Hz grid; \
             widen the reference or use more points per frame"
        ));
    }
    let mut sdm = HermitianStack::zeros(lines, n);
    let mut k = 0usize;
    for line in lo..hi {
        let f = line as f64 * df;
        while k + 2 < freqs.len() && freqs[k + 1] < f {
            k += 1;
        }
        let (fa, fb) = (freqs[k], freqs[k + 1]);
        let w = if fb > fa {
            ((f - fa) / (fb - fa)).clamp(0.0, 1.0)
        } else {
            0.0
        };
        for r in 0..n {
            for c in r..n {
                let p = HermitianStack::packed_index(n, r, c);
                let a = C64::new(re[k * per + p], im[k * per + p]);
                let b = C64::new(re[(k + 1) * per + p], im[(k + 1) * per + p]);
                sdm.set(line, r, c, a * (1.0 - w) + b * w);
            }
        }
    }
    let band = (lo, hi);
    let tolerances = tolerances_about(&sdm, band, setup);
    Ok(GridReference {
        spec: ReferenceSpec {
            sdm,
            tolerances,
            band,
            df_hz: df,
        },
        source: format!(
            "inline, {} points from {f0} to {f1} Hz, on {} grid lines",
            freqs.len(),
            hi - lo
        ),
    })
}

/// The folder of a reference path: the folder itself, or the folder holding a
/// `reference.bin` or `reference.json` the path names.
pub(super) fn reference_dir(path: &str) -> PathBuf {
    let p = PathBuf::from(path);
    if p.is_file() {
        p.parent().map(Path::to_path_buf).unwrap_or(p)
    } else {
        p
    }
}

/// A reference file on the run's grid, its content hash checked against the
/// setup's first.
pub fn file_on_grid(setup: &MimoSetup, path: &str, sha256: &str) -> Result<GridReference, String> {
    let dir = reference_dir(path);
    let (bin, _) = hertzforge_reference::native::paths(&dir);
    let bytes = std::fs::read(&bin).map_err(|e| {
        format!(
            "{} could not be read ({e}); choose the folder that holds the reference file",
            bin.display()
        )
    })?;
    let hash = hertzforge_reference::native::content_hash(&bytes);
    let want = format!("sha256:{}", sha256.to_ascii_lowercase());
    if hash != want {
        return Err(format!(
            "the reference file's SHA-256 is {} but the setup names {}; the file changed \
             after it was chosen, so choose it again",
            hash.trim_start_matches("sha256:"),
            sha256
        ));
    }
    let r = hertzforge_reference::native::read(&dir).map_err(|e| e.to_string())?;
    Ok(GridReference {
        spec: file_reference_on_frame(
            r,
            setup.estimation.fs_hz,
            setup.estimation.n_pts,
            setup.controlled(),
        )?,
        source: format!("file {} ({})", dir.display(), hash),
    })
}

/// A reference read from a file, on the lines of a run whose frame is `n_pts` points
/// at `fs_hz` and which controls `controlled` quantities.
///
/// The run's grid goes up to half the sample rate. A reference is built on the lines
/// up to the analysis bandwidth, `fs / 2.56`, the lines a setup's reference may use,
/// so the file the service itself writes for a large reference stops below the top of
/// the grid. A file on the grid's spacing that stops short is taken as it stands: the
/// lines it holds keep their values, their alarm and abort lines and the band, and
/// the lines above it hold nothing, as the lines outside an inline reference do. A
/// file on another spacing, or one that goes on past the grid, is refused.
pub fn file_reference_on_frame(
    r: hertzforge_reference::Reference,
    fs_hz: f64,
    n_pts: usize,
    controlled: usize,
) -> Result<ReferenceSpec, String> {
    let (lines, df) = (n_pts / 2 + 1, fs_hz / n_pts as f64);
    if (r.df_hz - df).abs() > 1e-9 * df || r.lines() > lines {
        return Err(format!(
            "the reference file has {} lines of {} Hz and the setup's grid has {lines} lines of \
             {df} Hz; build the reference on the setup's grid (sample rate {fs_hz} Hz, {n_pts} \
             points)",
            r.lines(),
            r.df_hz,
        ));
    }
    if r.n() != controlled {
        return Err(format!(
            "the reference file is {} by {} and the setup controls {controlled} quantities; \
             choose a reference written for these controls",
            r.n(),
            r.n(),
        ));
    }
    let n = r.n();
    let (mut sdm, mut tolerances) = (r.sdm, r.tolerances);
    if sdm.lines() < lines {
        let mut data = sdm.data().to_vec();
        data.resize(lines * HermitianStack::packed_len(n), C64::new(0.0, 0.0));
        sdm = HermitianStack::from_packed(lines, n, data).map_err(|e| e.0)?;
        for limit in [
            &mut tolerances.alarm_upper,
            &mut tolerances.alarm_lower,
            &mut tolerances.abort_upper,
            &mut tolerances.abort_lower,
        ] {
            limit.resize(lines * n, f64::NAN);
        }
    }
    Ok(ReferenceSpec {
        sdm,
        tolerances,
        band: r.band,
        df_hz: df,
    })
}

/// The setup's reference on the run's grid.
pub fn reference_on_grid(setup: &MimoSetup) -> Result<GridReference, String> {
    match &setup.reference {
        Reference::Inline {
            freqs_hz,
            n,
            re,
            im,
        } => inline_on_grid(setup, freqs_hz, *n, re, im),
        Reference::File { path, sha256 } => file_on_grid(setup, path, sha256),
    }
}

// ---- the configuration ---------------------------------------------------------------

fn matrix(m: &RealMatrix) -> Result<MatrixStack, String> {
    MatrixStack::from_vec(
        1,
        m.rows,
        m.cols,
        m.values.iter().map(|v| C64::new(*v, 0.0)).collect(),
    )
    .map_err(|e| e.0)
}

/// The law's parameter values from the setup's JSON, by the kinds its manifest
/// declares. Keys the manifest does not declare were refused by the setup's check.
pub fn params_of(specs: &[ParamSpec], given: &Map<String, Value>) -> Vec<Param> {
    let mut out = Vec::new();
    for s in specs {
        let Some(v) = given.get(&s.key) else { continue };
        let value = match &s.kind {
            ParamKind::Number(_) => v.as_f64().map(ParamValue::Number),
            ParamKind::Integer(_) => v.as_i64().map(ParamValue::Integer),
            ParamKind::Toggle(_) => v.as_bool().map(ParamValue::Toggle),
            ParamKind::Choice(_) => v.as_str().map(|x| ParamValue::Choice(x.to_owned())),
            ParamKind::PerChannel(_) => v
                .as_array()
                .map(|a| ParamValue::PerChannel(a.iter().filter_map(Value::as_f64).collect())),
            ParamKind::Curve(_) => v.as_array().map(|a| {
                ParamValue::Curve(
                    a.iter()
                        .filter_map(|p| match p {
                            Value::Array(xy) if xy.len() == 2 => Some(Breakpoint {
                                frequency_hz: xy[0].as_f64()?,
                                value: xy[1].as_f64()?,
                            }),
                            Value::Object(o) => Some(Breakpoint {
                                frequency_hz: o.get("frequency_hz")?.as_f64()?,
                                value: o.get("value")?.as_f64()?,
                            }),
                            _ => None,
                        })
                        .collect(),
                )
            }),
        };
        if let Some(value) = value {
            out.push(Param::new(s.key.clone(), value));
        }
    }
    out
}

/// The law a setup (or a new choice in the review hold) names: the choice and, for
/// a law file, the factory the catalog resolves.
fn resolve_law(
    id: &str,
    params: &Map<String, Value>,
    controls: usize,
    opts: &AdapterOptions,
) -> Result<ResolvedLaw, String> {
    if let Some(b) = BuiltinMimo::from_id(id) {
        let specs = builtin_mimo_manifest(b).law.params;
        return Ok((LawChoice::new(id, params_of(&specs, params)), None, None));
    }
    let Some(cell) = opts.catalog.as_ref() else {
        return Err(format!(
            "the law `{id}` is not built in and no law catalog is open; import the law file \
             and choose it from the catalog"
        ));
    };
    let mut guard = match cell.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    if guard.is_none() {
        *guard = Some(LawCatalog::open(&opts.data_root).map_err(|e| e.to_string())?);
    }
    let cat = guard.as_ref().ok_or("the law catalog did not open")?;
    let entry = cat
        .entry(id)
        .ok_or_else(|| format!("the law `{id}` is not in the catalog; import it first"))?;
    let choice = LawChoice::new(id, params_of(&entry.manifest.params, params));
    let f = cat
        .resolve_mimo(&choice, controls)
        .map_err(|e| e.to_string())?;
    let file = cat.laws_dir().join(format!("{id}.wasm"));
    Ok((choice, Some(f), file.is_file().then_some(file)))
}

/// The hardware arming gate for control laws: the simulator runs any
/// law; a run on a hardware station arms only with a built-in law or a law file
/// whose check on the simulator passed for that exact file.
pub fn hardware_law_gate(
    kind: &str,
    law_id: &str,
    entry: Option<&CatalogEntry>,
) -> Result<(), MethodError> {
    if kind == "sim" || BuiltinMimo::from_id(law_id).is_some() {
        return Ok(());
    }
    let Some(entry) = entry else {
        return Err(refused(
            "law_not_checked",
            format!(
                "This run is on hardware and the law `{law_id}` is not in the law catalog; import \
                 it, run its check on the simulator, then start again."
            ),
        ));
    };
    may_arm_on_hardware(entry).map_err(|why| {
        refused(
            "law_not_checked",
            format!(
                "This run is on hardware and {why}. Run the law's check on the simulator \
                 and start again, or choose a built-in law."
            ),
        )
    })
}

/// The catalog's entry for `id`, opening the catalog if it is not open yet.
fn catalog_entry(id: &str, opts: &AdapterOptions) -> Option<CatalogEntry> {
    let cell = opts.catalog.as_ref()?;
    let mut guard = match cell.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    };
    if guard.is_none() {
        *guard = LawCatalog::open(&opts.data_root).ok();
    }
    guard.as_ref()?.entry(id)
}

/// A law as a run takes it: the choice, the factory for a law file (none for a
/// built-in) and the law file's place in the catalog.
type ResolvedLaw = (LawChoice, Option<Arc<dyn MimoLawFactory>>, Option<PathBuf>);

/// The controller's configuration of `setup` on `table`.
pub fn config_of(
    setup: &MimoSetup,
    reference: &GridReference,
    law: LawChoice,
) -> Result<(MimoConfig, LoopConfig), String> {
    let mut drives = Vec::with_capacity(setup.drives.len());
    for d in &setup.drives {
        let mut s = DriveSpec::new(d.channel, d.ceiling_vrms);
        s.abort_vrms = d.abort_vrms;
        s.peak_v = d.peak_v;
        s.shaker = d
            .shaker
            .as_ref()
            .map(|v| serde_json::from_value::<ShakerRecord>(v.clone()))
            .transpose()
            .map_err(|e| {
                format!(
                    "the shaker record of channel {} does not parse ({e}); give it in the shaker \
                     database's form or leave it out",
                    d.channel
                )
            })?;
        // The setup carries the shaker's own moving mass as one figure.
        s.moving_mass = MovingMass {
            armature_lb: d.moving_mass_lb,
            ..MovingMass::default()
        };
        drives.push(s);
    }
    let controls = setup.controls.iter().map(|c| c.channel).collect();
    let mut cfg = MimoConfig::new(controls, drives, reference.spec.clone());
    cfg.limits = setup
        .limits
        .iter()
        .map(|l| LimitSpec {
            channel_index: l.channel,
            ceiling_psd: vec![l.ceiling],
            abort_margin_db: l.abort_margin_db,
        })
        .collect();
    cfg.virtual_limits = limits::on_grid(setup, reference)?
        .iter()
        .map(limits::GridLimit::core)
        .collect::<Result<_, _>>()?;
    cfg.article_mass_lb = setup.article_mass_lb;
    cfg.caps = DriveCaps {
        up_db: setup.control.cap_up_db,
        down_db: setup.control.cap_down_db,
    };
    cfg.soft_start_db = setup.control.soft_start_db;
    cfg.law_guards.budget_fraction = setup.control.law_budget;
    cfg.law_guards.max_misses = setup.control.law_misses;
    if let ControlSpace::Virtual {
        response, drive, ..
    } = &setup.space
    {
        cfg.control_space = hertzforge_mimo_random::ControlSpace::Virtual {
            response: matrix(response)?,
        };
        cfg.drive_transform = drive.as_ref().map(matrix).transpose()?;
    }
    cfg.law = law;
    cfg.frf_mode = if setup.control.frf_update {
        FrfMode::Update
    } else {
        FrfMode::Hold
    };
    cfg.estimation.frames_per_loop = setup.estimation.frames_per_loop;
    cfg.estimation.memory_loops = setup.estimation.memory_loops.max(1) as f64;
    cfg.estimation.overlap = setup.estimation.overlap;
    cfg.estimation.window = match setup.estimation.window.as_str() {
        "rectangular" => EstimationWindow::Rectangular,
        _ => EstimationWindow::Hann,
    };
    let n_d = setup.drives.len();
    cfg.identification.below_reference_db = -setup.identification.level_db;
    cfg.identification.frames = setup.identification.frames.max(2 * n_d);
    cfg.identification.noise_frames = setup.identification.noise_frames.max(1);
    cfg.identification.start_vrms = setup.identification.start_vrms;
    cfg.gates.coherence_threshold = setup.identification.coherence_floor;
    cfg.gates.condition_threshold = setup.identification.condition_limit;
    let levels: Vec<f64> = setup.schedule.levels.iter().map(|l| l.0).collect();
    cfg.schedule = LevelSchedule {
        mode: setup.schedule.mode,
        start_db: levels.first().copied().unwrap_or(0.0),
        table_db: levels,
        dwell_s: setup
            .schedule
            .levels
            .iter()
            .map(|l| l.1.unwrap_or(0.0))
            .collect(),
    };
    cfg.level_ramp_s = setup.control.level_ramp_s;
    cfg.shutdown_ramp_s = setup.control.shutdown_ramp_s;
    cfg.full_level_duration_s =
        (setup.schedule.full_level_s > 0.0).then_some(setup.schedule.full_level_s);
    cfg.protections.divergence_loops = setup.control.max_loops_out.max(1);
    if let Some(n) = setup.control.max_lines_out {
        cfg.protections.envelope_abort_lines = n.max(1) as usize;
    }
    cfg.protections.envelope_abort_percent = setup.control.max_lines_out_percent;
    cfg.protections.envelope_bands = crate::mimo::setup::abort_bands(setup).map(|n| n as usize);
    let mut lc = LoopConfig::demo_default();
    lc.fs_hz = setup.estimation.fs_hz;
    lc.nfft = setup.estimation.n_pts;
    let (lo, hi) = reference.spec.band;
    lc.band_lo_hz = (lo as f64 * reference.spec.df_hz).max(lc.df());
    lc.band_hi_hz = (hi.saturating_sub(1)) as f64 * reference.spec.df_hz;
    Ok((cfg, lc))
}

// ---- the station the run drives --------------------------------------------------------

/// The simulator's plant for a test of `inputs` measurement rows and `drives` drive
/// rows: the first standard cross-coupled modal plant of that size.
pub fn sim_plant_for(inputs: usize, drives: usize) -> Option<SimStandardPlant> {
    SimStandardPlant::ALL
        .into_iter()
        .find(|p| p.dims() == (inputs, drives))
}

/// The size a table asks of the simulator, `(inputs, drives)`: its enabled input
/// rows (every role but drive) and its enabled drive rows.
pub fn sim_size(table: &ChannelTable) -> (usize, usize) {
    let enabled = |drive: bool| {
        table
            .channels
            .iter()
            .filter(|c| c.enabled && (c.role == ChannelRole::Drive) == drive)
            .count()
    };
    (enabled(false), enabled(true))
}

/// The sizes the simulator plays, inputs by drives: "4 by 4, 12 by 6, ... or 72 by 24".
pub fn sim_sizes_words() -> String {
    let mut dims: Vec<(usize, usize)> = Vec::new();
    for p in SimStandardPlant::ALL {
        if !dims.contains(&p.dims()) {
            dims.push(p.dims());
        }
    }
    let words: Vec<String> = dims.iter().map(|(i, d)| format!("{i} by {d}")).collect();
    match words.split_last() {
        Some((last, [])) => last.clone(),
        Some((last, rest)) => format!("{} or {last}", rest.join(", ")),
        None => String::new(),
    }
}

/// Why the simulator cannot play a table of `inputs` by `drives`, naming the sizes it plays.
pub fn sim_size_words(inputs: usize, drives: usize) -> String {
    format!(
        "The simulator plays a standard plant of {} (inputs by drives), and this table has \
         {inputs} inputs and {drives} drives; enable that many rows to run on the simulator.",
        sim_sizes_words()
    )
}

/// The station wrapper the run drives through: paced on the simulator, and the
/// drive to zero when it is dropped (the end of a run, a panic on the run thread, or
/// the service dropping the run). Every call is forwarded explicitly.
struct RunStation {
    inner: Box<dyn Backend>,
    /// `(fs_hz, speed, started, frames)` when the simulator is paced.
    pace: Option<(f64, f64, Instant, Arc<AtomicU64>)>,
    zeroed: bool,
}

impl RunStation {
    fn wrap(inner: Box<dyn Backend>, pace: Option<(f64, f64)>) -> Box<dyn Backend> {
        Box::new(RunStation {
            inner,
            pace: pace.map(|(fs, s)| (fs, s, Instant::now(), Arc::new(AtomicU64::new(0)))),
            zeroed: false,
        })
    }
}

impl Drop for RunStation {
    fn drop(&mut self) {
        if !self.zeroed {
            self.zeroed = true;
            let _ = self.inner.emergency_stop();
        }
    }
}

impl Backend for RunStation {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.inner.take_warnings()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn reserve_frames(&self) -> usize {
        self.inner.reserve_frames()
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.inner.pause()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let r = self.inner.read_input(out);
        if let (Ok(InputRead::Frames(n)), Some((fs, speed, t0, frames))) = (&r, &self.pace) {
            let total = frames.fetch_add(*n as u64, Ordering::Relaxed) + *n as u64;
            if *speed > 0.0 {
                let ahead = total as f64 / fs / speed - t0.elapsed().as_secs_f64();
                if ahead > 0.005 {
                    std::thread::sleep(Duration::from_secs_f64(ahead.min(0.25)));
                }
            }
        }
        r
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.zeroed = true;
        self.inner.emergency_stop()
    }
}

fn refused(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

fn wrong_state(verb: &str, phase: &str) -> MethodError {
    refused(
        "wrong_state",
        format!(
            "{verb} does not apply while the run is {}.",
            phase.replace('_', " ")
        ),
    )
}

// ---- what the thread publishes -------------------------------------------------------------

/// The run thread's published state.
#[derive(Clone)]
struct Published {
    status: MimoStatus,
    snapshot: Option<Arc<QuantitySnapshot>>,
    /// The setup's control positions the run controls (after any excluded at the
    /// gate); `None`: every one.
    kept: Option<Vec<usize>>,
    report: Option<MimoReport>,
    /// The run's identification set, once measured or loaded, for saving.
    ident: Option<Arc<hertzforge_mimo_random::IdentificationSet>>,
    /// Whether this run measured `ident` itself, with every control in it.
    ident_own: bool,
}

/// How the operator asked the run to end (the first ask wins).
#[derive(Debug, Clone)]
struct EndRequest {
    outcome: &'static str,
    by: String,
    level_db: Option<f64>,
}

struct Shared {
    published: Mutex<Published>,
    signal: Arc<AtomicU8>,
    ramp: Mutex<Option<Arc<DriveRamp>>>,
    started: Mutex<Option<Instant>>,
    end_request: Mutex<Option<EndRequest>>,
    log: Mutex<Vec<String>>,
    /// The run's record from arm on: every log entry is appended to it as it is made.
    record_log: Mutex<Option<LogHandle>>,
    /// The record's folder and status, for the run state.
    record: Mutex<Option<(RecordRef, Arc<RecordStatus>)>>,
    /// The record's log entries so far.
    record_seq: AtomicU64,
    /// Input frames the station has read since it started (the station frame).
    station_frame: Arc<AtomicU64>,
    /// Where the start stands ([`START_PENDING`] and the rest): decided once between
    /// the run thread, going on to arm, and the start's caller, giving up on it.
    start_gate: AtomicU8,
    /// The run as it was armed, for a model stored from it.
    armed: Mutex<Option<model::ArmedRun>>,
}

/// No start asked yet.
const START_NONE: u8 = 0;
/// The start is handed to the run thread, which is building the station.
const START_PENDING: u8 = 1;
/// The station is built and armed and the run thread goes on to run: the answer
/// follows.
const START_COMMITTED: u8 = 2;
/// Nobody waits for the start any more (its answer timed out): the run thread ends
/// the run without arming.
const START_WITHDRAWN: u8 = 3;

impl Shared {
    /// The run thread, with the station built and armed and nothing run: go on,
    /// unless the start was withdrawn meanwhile.
    fn commit_start(&self) -> bool {
        match self.start_gate.compare_exchange(
            START_PENDING,
            START_COMMITTED,
            Ordering::SeqCst,
            Ordering::SeqCst,
        ) {
            Ok(_) => true,
            Err(now) => now != START_WITHDRAWN,
        }
    }

    fn start_pending(&self) -> bool {
        self.start_gate.load(Ordering::SeqCst) == START_PENDING
    }

    fn start_withdrawn(&self) -> bool {
        self.start_gate.load(Ordering::SeqCst) == START_WITHDRAWN
    }

    /// One line of the run's operator log, also appended to the record as `kind`.
    fn log_line(&self, kind: &str, text: String) {
        self.log_line_data(kind, text, None);
    }

    /// [`Shared::log_line`], with the entry's facts for the record.
    fn log_line_data(&self, kind: &str, text: String, data: Option<Value>) {
        self.record_entry(kind, text.clone(), data);
        lock(&self.log).push(text);
    }

    /// An entry of the record's log, made now: its order, the wall time, the station
    /// frame, its kind, its words and its facts.
    fn record_entry(&self, kind: &str, text: String, data: Option<Value>) {
        let handle = lock(&self.record_log).clone();
        if let Some(h) = handle {
            h.append(self.entry_json(kind, text, data));
        }
    }

    fn entry_json(&self, kind: &str, text: String, data: Option<Value>) -> Value {
        let seq = self.record_seq.fetch_add(1, Ordering::SeqCst);
        let frame = self.station_frame.load(Ordering::Relaxed);
        let mut e = json!({"seq": seq, "at_unix": now_unix(), "frame": frame,
                           "kind": kind, "text": text});
        if let Some(d) = data.filter(|d| !d.is_null()) {
            e["data"] = d;
        }
        e
    }
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

fn lock<T>(m: &Mutex<T>) -> std::sync::MutexGuard<'_, T> {
    match m.lock() {
        Ok(g) => g,
        Err(p) => p.into_inner(),
    }
}

type Reply<T> = mpsc::Sender<Result<T, MethodError>>;

enum Cmd {
    Start {
        ctx: Box<StartContext>,
        reply: Reply<()>,
    },
    Proceed {
        by: String,
        reply: Reply<()>,
    },
    Override {
        ack: String,
        by: String,
        reason: Option<OverrideReason>,
        reply: Reply<()>,
    },
    Iterate {
        law: Option<(LawRef, Map<String, Value>)>,
        by: String,
        reply: Reply<Prediction>,
    },
    Exclude {
        positions: Vec<usize>,
        ack: String,
        by: String,
        reply: Reply<()>,
    },
    CheckModel {
        by: String,
        reply: Reply<()>,
    },
    AcknowledgeModel {
        reason: String,
        by: String,
        reply: Reply<()>,
    },
    Stop,
    Abort {
        by: String,
    },
}

/// [`MimoRunDriver`] on the controller's MIMO Random service.
pub struct ServiceDriver {
    opts: AdapterOptions,
    setup: Option<Arc<MimoSetup>>,
    law: LawRef,
    shared: Arc<Shared>,
    /// The run thread's channel (set when the run starts) and the published state.
    handle: Arc<Handle>,
    /// An identification set to load when the run starts.
    pending_ident: Option<PathBuf>,
    /// A stored model to give the run when it starts.
    pending_model: Option<Arc<LoadedModel>>,
    /// Each model stored so far: what was measured, and the folder.
    stored: Vec<(Holds, PathBuf)>,
    /// On the simulator, the plant given as a file (when the station holds one) and
    /// the channel table, for the setup's check; `None` on hardware.
    sim: Option<(Option<Arc<PlantFile>>, ChannelTable)>,
}

/// The run's [`MimoRunHandle`]: the published state and a sender on the run thread's
/// channel, with no lock on the driver. A stop or an abort sets the end request and
/// the station signal and queues its command, so it reaches a run whose start is
/// still waiting on the station.
struct Handle {
    shared: Arc<Shared>,
    tx: Mutex<Option<Sender<Cmd>>>,
}

impl Handle {
    fn sender(&self) -> Option<Sender<Cmd>> {
        lock(&self.tx).clone()
    }

    fn request_end(&self, outcome: &'static str, by: &str) {
        let level = {
            let p = lock(&self.shared.published);
            p.status.level_db
        };
        let mut r = lock(&self.shared.end_request);
        if r.is_none() {
            *r = Some(EndRequest {
                outcome,
                by: by.to_owned(),
                level_db: level,
            });
        }
    }
}

impl MimoRunHandle for Handle {
    fn status(&self) -> MimoStatus {
        let mut s = lock(&self.shared.published).status.clone();
        if let Some(t0) = *lock(&self.shared.started) {
            if s.end.is_none() {
                s.elapsed_s = Some(t0.elapsed().as_secs_f64());
            }
        }
        if let Some((r, status)) = lock(&self.shared.record).as_ref() {
            let mut r = r.clone();
            r.problem = status.problem();
            s.record = Some(r);
        }
        let asked = lock(&self.shared.end_request).is_some();
        if s.state.is_live() && asked && matches!(s.phase, "engaged" | "full_level") {
            s.state = State::Stopping;
            s.phase = "ramping_down";
        }
        if matches!(s.phase, "engaged" | "full_level" | "ramping_down") {
            if let Some(r) = lock(&self.shared.ramp).as_ref() {
                let now = r.level_db();
                if now.is_finite() {
                    s.level_db = Some(now.max(-60.0));
                }
            }
        }
        s
    }

    fn state(&self) -> State {
        lock(&self.shared.published).status.state
    }

    fn stop(&self, outcome: StopOutcome, by: &str) {
        self.request_end(outcome.name(), by);
        self.shared.log_line_data(
            "operator",
            match outcome {
                StopOutcome::OperatorStop => format!("stop requested by {by}"),
                _ => format!("{} by {by}", outcome.name()),
            },
            Some(json!({"action": "stop", "outcome": outcome.name(), "by": by})),
        );
        let phase = lock(&self.shared.published).status.phase;
        let ramp = lock(&self.shared.ramp).clone();
        let ramped = matches!(phase, "engaged" | "full_level" | "ramping_down")
            && ramp.is_some_and(|r| r.request_stop().is_some());
        if !ramped
            && matches!(
                phase,
                "sysid_noise" | "sysid" | "check_burst" | "engaged" | "full_level"
            )
        {
            // Inside a blocking call: end it at the next engine block with the
            // station's controlled stop.
            let _ = self.shared.signal.fetch_max(STOP, Ordering::SeqCst);
        }
        if let Some(tx) = self.sender() {
            let _ = tx.send(Cmd::Stop);
        }
    }

    fn abort(&self, by: &str) {
        self.request_end("operator_abort", by);
        self.shared.log_line_data(
            "operator",
            format!("abort requested by {by}"),
            Some(json!({"action": "abort", "by": by})),
        );
        if let Some(tx) = self.sender() {
            let _ = self.shared.signal.fetch_max(ABORT, Ordering::SeqCst);
            let _ = tx.send(Cmd::Abort { by: by.to_owned() });
        }
    }

    fn controller_lost(&self, name: &str) {
        self.shared
            .log_line("operator", format!("controller lost: {name}"));
    }

    fn controller_back(&self, name: &str) {
        self.shared
            .log_line("operator", format!("controller back: {name}"));
    }

    fn note(&self, text: &str, data: &Value) {
        self.shared
            .log_line_data("note", text.to_owned(), Some(data.clone()));
    }

    fn note_as(&self, kind: &'static str, text: &str, data: &Value) {
        self.shared
            .log_line_data(kind, text.to_owned(), Some(data.clone()));
    }
}

/// Wait up to `wait` for the run thread's answer to the start. When it does not
/// come in time the start is withdrawn, so the run never arms with nobody behind
/// it: the run thread ends the run as soon as the station is built. If the thread
/// has already gone on to arm, its answer is moments away and is waited for.
fn wait_for_start(
    shared: &Shared,
    answer: &Receiver<Result<(), MethodError>>,
    wait: Duration,
) -> Result<(), MethodError> {
    let ended = || MethodError::internal("the MIMO run ended before it answered");
    match answer.recv_timeout(wait) {
        Ok(r) => r,
        Err(RecvTimeoutError::Timeout) => {
            let withdrawn = shared
                .start_gate
                .compare_exchange(
                    START_PENDING,
                    START_WITHDRAWN,
                    Ordering::SeqCst,
                    Ordering::SeqCst,
                )
                .is_ok();
            if !withdrawn {
                return answer.recv().unwrap_or_else(|_| Err(ended()));
            }
            shared.log_line(
                "operator",
                format!(
                    "start withdrawn: the station was not ready within {} s",
                    wait.as_secs()
                ),
            );
            Err(refused(
                "start_withdrawn",
                format!(
                    "The station was not ready within {} s, so the start was withdrawn and \
                     nothing was driven. The run ends once the station is released; send the \
                     setup again to run.",
                    wait.as_secs()
                ),
            ))
        }
        Err(RecvTimeoutError::Disconnected) => Err(ended()),
    }
}

fn idle_status(law: LawRef) -> MimoStatus {
    MimoStatus {
        state: State::Configured,
        phase: "idle",
        elapsed_s: None,
        level_db: None,
        at_level_s: None,
        remaining_at_level_s: None,
        loop_index: 0,
        alarm: false,
        control_error_db: Vec::new(),
        gates: None,
        caps: Vec::new(),
        drive_rms_v: Vec::new(),
        law,
        faults: Vec::new(),
        override_ack: Vec::new(),
        prediction: None,
        excluded: Vec::new(),
        end: None,
        streaming: false,
        record: None,
        model: None,
        setup_hold: None,
    }
}

impl ServiceDriver {
    pub fn new(opts: AdapterOptions) -> ServiceDriver {
        let law = LawRef {
            id: String::new(),
            name: String::new(),
            version: String::new(),
            sha256: String::new(),
        };
        let shared = Arc::new(Shared {
            published: Mutex::new(Published {
                status: idle_status(law.clone()),
                snapshot: None,
                kept: None,
                report: None,
                ident: None,
                ident_own: false,
            }),
            signal: Arc::new(AtomicU8::new(0)),
            ramp: Mutex::new(None),
            started: Mutex::new(None),
            end_request: Mutex::new(None),
            log: Mutex::new(Vec::new()),
            record_log: Mutex::new(None),
            record: Mutex::new(None),
            record_seq: AtomicU64::new(0),
            station_frame: Arc::new(AtomicU64::new(0)),
            start_gate: AtomicU8::new(START_NONE),
            armed: Mutex::new(None),
        });
        ServiceDriver {
            opts,
            setup: None,
            handle: Arc::new(Handle {
                shared: shared.clone(),
                tx: Mutex::new(None),
            }),
            shared,
            law,
            pending_ident: None,
            pending_model: None,
            stored: Vec::new(),
            sim: None,
        }
    }

    /// The driver for a run on the station `ctx` names: on the simulator its
    /// setup's check says when the table is not one the simulator plays.
    pub fn on_station(mut self, ctx: &StartContext) -> ServiceDriver {
        self.sim = (ctx.kind == "sim")
            .then(|| ctx.table.clone().map(|table| (ctx.plant.clone(), table)))
            .flatten();
        self
    }

    /// The run's log of operator events (who stopped it, a lost controller), oldest
    /// first.
    pub fn log(&self) -> Vec<String> {
        lock(&self.shared.log).clone()
    }

    /// The run's identification set, once identification has been measured or loaded.
    pub fn identification(&self) -> Option<Arc<hertzforge_mimo_random::IdentificationSet>> {
        lock(&self.shared.published).ident.clone()
    }

    fn ask<T>(&self, make: impl FnOnce(Reply<T>) -> Cmd, verb: &str) -> Result<T, MethodError> {
        // While the station is built the run thread answers nothing else, and a
        // request queued behind the start would hold the lock on the driver.
        let tx = self
            .handle
            .sender()
            .filter(|_| !self.shared.start_pending());
        let Some(tx) = tx else {
            let phase = lock(&self.shared.published).status.phase;
            return Err(wrong_state(verb, phase));
        };
        let (rtx, rrx) = mpsc::channel();
        tx.send(make(rtx))
            .map_err(|_| MethodError::internal("the MIMO run thread has ended"))?;
        match rrx.recv_timeout(self.opts.answer_wait) {
            Ok(r) => r,
            Err(RecvTimeoutError::Timeout) => Err(MethodError::internal(format!(
                "the MIMO run did not answer within {} s; the request stands",
                self.opts.answer_wait.as_secs()
            ))),
            Err(RecvTimeoutError::Disconnected) => Err(MethodError::internal(
                "the MIMO run ended before it answered",
            )),
        }
    }
}

impl MimoRunDriver for ServiceDriver {
    fn configure(
        &mut self,
        setup: Arc<MimoSetup>,
        law: Option<LawRef>,
        items: Report,
    ) -> Validation {
        let mut v = super::check::numeric(&setup, items, law.clone());
        // The simulator plays the plant its station holds on the rows the plant has,
        // and with none held a standard plant of the table's size: a table it cannot
        // play is said now, as the arm would refuse it. Hardware is not affected.
        if let Some((plant, table)) = &self.sim {
            let refusal = match plant {
                Some(p) => station::given_plant_on(p, setup.estimation.fs_hz, table)
                    .err()
                    .map(|e| e.message),
                None => {
                    let (inputs, drives) = sim_size(table);
                    sim_plant_for(inputs, drives)
                        .is_none()
                        .then(|| sim_size_words(inputs, drives))
                }
            };
            if let Some(words) = refusal {
                v.report
                    .errors
                    .push(Item::field("plant_unknown", "setup.channels", words));
            }
        }
        // A reference file is read and its hash checked now, so a wrong file is
        // refused with the setup rather than when the run starts.
        if matches!(setup.reference, Reference::File { .. }) {
            v.report
                .warnings
                .retain(|i| i.reason != "reference_file_unread");
            if let Err(e) = reference_on_grid(&setup) {
                v.report.errors.push(Item::field(
                    "reference_file_unread",
                    "setup.reference",
                    format!("The reference file was not used: {e}."),
                ));
            }
        }
        // The virtual limits as the run would hold them, the ones read beside the
        // reference file included, so the operator sees each before arming.
        if v.report.errors.is_empty()
            && !(setup.virtual_limits.is_empty() && setup.reference_limits.is_none())
        {
            let resolved = reference_on_grid(&setup).and_then(|r| {
                limits::on_grid(&setup, &r).map(|l| {
                    let said = limits::headroom_warnings(&setup, &l);
                    let shown = l.iter().map(|l| l.describe(&setup, r.spec.band));
                    (shown.collect(), said)
                })
            });
            match resolved {
                Ok((shown, said)) => {
                    v.virtual_limits = shown;
                    v.report.warnings.extend(said);
                }
                Err(e) => v.report.errors.push(Item::field(
                    "virtual_limit_refused",
                    if setup.reference_limits.is_some() {
                        "setup.channels.reference_limits"
                    } else {
                        "setup.channels.virtual_limits"
                    },
                    format!("The virtual limits were not used: {e}."),
                )),
            }
        }
        if v.report.errors.is_empty() {
            v.limits = limits::channels(&setup);
        }
        // The limited motions a reference folder carries and the setup leaves alone are
        // named, so a reference that relies on them is not run without a word.
        if v.report.errors.is_empty() {
            let held = setup.reference_limits.is_some();
            let field = "setup.channels.reference_limits";
            match limits::carried(&setup) {
                Ok(Some(c)) => {
                    if !held {
                        v.report.warnings.push(Item::field(
                            "reference_motions_not_held",
                            field,
                            format!(
                                "Limited motions carried by the reference, not held in this \
                                 run: {}. Their ceilings are in {} beside the reference; hold \
                                 them, or accept that nothing limits these motions.",
                                c.motions.join(", "),
                                limits::TABLE_FILE
                            ),
                        ));
                    }
                    v.carried = Some((c, held));
                }
                Ok(None) => {}
                Err(e) => v.report.warnings.push(Item::field(
                    "reference_motions_unread",
                    field,
                    format!(
                        "Limited motions beside the reference, if it has any, are not held in \
                         this run: {e}."
                    ),
                )),
            }
        }
        if let Some(l) = law {
            self.law = l;
        }
        lock(&self.shared.published).status.law = self.law.clone();
        self.setup = Some(setup);
        v
    }

    fn start(&mut self, ctx: &StartContext) -> Result<(), MethodError> {
        self.begin_start(ctx)?()
    }

    fn begin_start(&mut self, ctx: &StartContext) -> Result<StartWait, MethodError> {
        let Some(setup) = self.setup.clone() else {
            return Err(refused(
                "not_configured",
                "MIMO Random is not set up; send a setup first.",
            ));
        };
        if self.handle.sender().is_some() {
            let phase = lock(&self.shared.published).status.phase;
            return Err(wrong_state("Starting", phase));
        }
        let (tx, rx) = mpsc::channel();
        let actor = Actor {
            opts: self.opts.clone(),
            setup,
            law: self.law.clone(),
            shared: self.shared.clone(),
            svc: None,
            lock: None,
            review: true,
            ended: false,
            override_ack: Vec::new(),
            min_cap: Vec::new(),
            faults: Vec::new(),
            report: None,
            pending_ident: self.pending_ident.clone(),
            pending_model: self.pending_model.clone(),
            model: None,
            setup_hold: None,
            kept: None,
            keep: None,
        };
        std::thread::Builder::new()
            .name("mimo-random".into())
            .spawn(move || actor.run(rx))
            .map_err(|e| {
                MethodError::internal(format!("the MIMO run thread did not start: {e}"))
            })?;
        // Starting until the run thread publishes what the start came to: the
        // station is being built, which can take a minute on NI hardware.
        self.shared
            .start_gate
            .store(START_PENDING, Ordering::SeqCst);
        {
            let mut p = lock(&self.shared.published);
            p.status.state = State::Armed;
            p.status.phase = "starting";
        }
        let (reply, answer) = mpsc::channel();
        let ctx = Box::new(ctx.clone());
        tx.send(Cmd::Start { ctx, reply })
            .map_err(|_| MethodError::internal("the MIMO run thread has ended"))?;
        *lock(&self.handle.tx) = Some(tx);
        let shared = self.shared.clone();
        let wait = self.opts.answer_wait;
        Ok(Box::new(move || wait_for_start(&shared, &answer, wait)))
    }

    fn handle(&self) -> Option<Arc<dyn MimoRunHandle>> {
        Some(self.handle.clone())
    }

    fn proceed(&mut self, by: &str) -> Result<(), MethodError> {
        let by = by.to_owned();
        self.ask(|reply| Cmd::Proceed { by, reply }, "Proceeding")
    }

    fn override_gate(
        &mut self,
        ack: &str,
        by: &str,
        reason: Option<OverrideReason>,
    ) -> Result<(), MethodError> {
        let (ack, by) = (ack.to_owned(), by.to_owned());
        self.ask(
            |reply| Cmd::Override {
                ack,
                by,
                reason,
                reply,
            },
            "Overriding",
        )
    }

    fn exclude_controls(
        &mut self,
        positions: &[usize],
        ack: &str,
        by: &str,
    ) -> Result<(), MethodError> {
        let (positions, ack, by) = (positions.to_vec(), ack.to_owned(), by.to_owned());
        self.ask(
            |reply| Cmd::Exclude {
                positions,
                ack,
                by,
                reply,
            },
            "Excluding a control",
        )
    }

    fn iterate_prediction(
        &mut self,
        law: Option<(LawRef, Map<String, Value>)>,
        by: &str,
    ) -> Result<Prediction, MethodError> {
        let by = by.to_owned();
        let p = self.ask(|reply| Cmd::Iterate { law, by, reply }, "A new prediction")?;
        self.law = p.law.clone();
        Ok(p)
    }

    fn stop(&mut self, outcome: StopOutcome, by: &str) {
        self.handle.stop(outcome, by);
    }

    fn abort(&mut self, by: &str) {
        self.handle.abort(by);
    }

    fn status(&mut self) -> MimoStatus {
        self.handle.status()
    }

    fn state(&mut self) -> State {
        self.handle.state()
    }

    fn quantity(&mut self, q: &QuantitySelector) -> Option<Series> {
        let (snap, kept) = {
            let p = lock(&self.shared.published);
            (p.snapshot.clone()?, p.kept.clone())
        };
        let setup = self.setup.as_ref()?;
        match kept {
            None => quantity_of(&snap, setup, q),
            Some(kept) => quantity_kept(&snap, setup, q, &kept),
        }
    }

    fn report(&mut self) -> Option<MimoReport> {
        lock(&self.shared.published).report.clone()
    }

    fn controller_lost(&mut self, name: &str) {
        self.handle.controller_lost(name);
    }

    fn controller_back(&mut self, name: &str) {
        self.handle.controller_back(name);
    }

    fn note(&mut self, text: &str, data: &Value) {
        self.handle.note(text, data);
    }

    fn note_as(&mut self, kind: &'static str, text: &str, data: &Value) {
        self.handle.note_as(kind, text, data);
    }

    fn load_identification(
        &mut self,
        path: &Path,
        ctx: &StartContext,
    ) -> Result<IdentificationInfo, MethodError> {
        let Some(setup) = self.setup.clone() else {
            return Err(refused(
                "not_configured",
                "MIMO Random is not set up; send a setup first.",
            ));
        };
        if self.handle.sender().is_some() {
            let phase = lock(&self.shared.published).status.phase;
            return Err(wrong_state(
                "Loading an identification set (it is loaded before the run starts)",
                phase,
            ));
        }
        let table = ctx.table.as_ref().ok_or_else(|| {
            MethodError::internal("no channel table to load an identification set onto")
        })?;
        let set = hertzforge_mimo_random::records::read_identification(path).map_err(|e| {
            MethodError::bad_params(
                "path",
                format!("{e}; choose a folder that holds an identification set"),
            )
        })?;
        let reference = reference_on_grid(&setup).map_err(|e| {
            refused(
                "setup_invalid",
                format!("The reference could not be used: {e}."),
            )
        })?;
        let (cfg, lc) = config_of(
            &setup,
            &reference,
            LawChoice::new(setup.law.id.clone(), Vec::new()),
        )
        .map_err(|e| {
            refused(
                "setup_invalid",
                format!("The setup could not be used: {e}."),
            )
        })?;
        let want = hertzforge_mimo_random::setup_hash_of(&cfg, table, lc.nbins(), lc.df());
        if set.setup_hash != want {
            return Err(refused(
                "identification_mismatch",
                format!(
                    "The identification set in {} was measured on another setup (hash {}, this \
                     setup {want}): the channels, their sensitivities, the transformations or \
                     the grid differ. Run the identification again, or restore the setup it was \
                     measured on.",
                    path.display(),
                    set.setup_hash
                ),
            )
            .with_detail(json!({"setup_hash": want, "identification_hash": set.setup_hash})));
        }
        self.pending_ident = Some(path.to_path_buf());
        self.pending_model = None;
        let hold = setup_hold(&self.opts, &setup, table, ctx, Some(path));
        {
            let mut p = lock(&self.shared.published);
            p.status.model = None;
            p.status.setup_hold = hold.map(|h| h.json());
        }
        self.shared.log_line_data(
            "operator",
            format!("identification to load from {}", path.display()),
            Some(json!({"action": "load_identification", "by": ctx.by})),
        );
        Ok(info_of(path, &set))
    }

    fn save_identification(&mut self, path: &Path) -> Result<IdentificationInfo, MethodError> {
        let Some(set) = self.identification() else {
            let phase = lock(&self.shared.published).status.phase;
            return Err(wrong_state(
                "Saving the identification set (none has been measured in this run yet)",
                phase,
            ));
        };
        if lock(&self.shared.published)
            .status
            .model
            .as_ref()
            .is_some_and(|m| m["held"] == true)
        {
            return Err(held_not_saved());
        }
        // The set the run holds in memory, written in the identification set's own
        // form; the run's record keeps the same numbers as results.
        std::fs::create_dir_all(path)
            .map_err(|e| e.to_string())
            .and_then(|()| hertzforge_mimo_random::records::write_identification(path, &set))
            .map_err(|e| MethodError::bad_params("path", format!("The set was not saved: {e}.")))?;
        let set = hertzforge_mimo_random::records::read_identification(path)
            .map_err(|e| MethodError::internal(format!("the saved set does not read back: {e}")))?;
        Ok(info_of(path, &set))
    }

    fn store_model(
        &mut self,
        path: &Path,
        params: &Map<String, Value>,
        by: &str,
    ) -> Result<Value, MethodError> {
        let setup = self.setup.clone().ok_or_else(not_configured)?;
        let (set, own, held, phase) = {
            let p = lock(&self.shared.published);
            let held = p.status.model.as_ref().is_some_and(|m| m["held"] == true);
            (p.ident.clone(), p.ident_own, held, p.status.phase)
        };
        let Some(set) = set else {
            return Err(wrong_state(
                "Storing a model (no identification has been measured in this run yet)",
                phase,
            ));
        };
        if held {
            return Err(held_not_saved());
        }
        let run = lock(&self.shared.armed).clone().filter(|_| own);
        let Some(run) = run else {
            return Err(refused(
                "model_incomplete",
                "The model was not stored: this run did not measure its identification with every \
                 control of the setup, so the service does not hold what a model must state of \
                 where it was measured. Identify in this run, then store.",
            ));
        };
        let stated = model::Stated::parse(params, &setup.record.article)?;
        let reference = reference_on_grid(&setup).map_err(|e| {
            refused(
                "model_incomplete",
                format!("The model was not stored: {e}."),
            )
        })?;
        let m = model::store(path, &setup, &run, &set, &reference.spec, &stated)?;
        self.shared.log_line_data(
            "model",
            format!("model stored by {by} in {}", path.display()),
            Some(
                json!({"action": "store_model", "by": by, "path": path.display().to_string(),
                        "content_hash": m.content_hash()}),
            ),
        );
        let measured = Holds::of(&self.opts.data_root, &m, Vec::new());
        let same = self
            .stored
            .iter()
            .filter(|(h, p)| h.same_measurement(&measured) && p.is_dir());
        let before: Vec<PathBuf> = same.map(|(_, p)| p.clone()).collect();
        self.stored.push((measured, path.to_owned()));
        Ok(model::stored_json(path, &m, &before))
    }

    fn load_model(
        &mut self,
        params: &Map<String, Value>,
        ctx: &StartContext,
    ) -> Result<Value, MethodError> {
        let (setup, not_now) = self.model_target()?;
        if let Some(e) = not_now {
            return Err(e);
        }
        let request = LoadRequest::parse(params, &setup.record.article, &ctx.by)?;
        let front = in_front(setup, ctx, &request.stated)?;
        let loaded = Arc::new(model::load(request, &front, &self.opts.data_root)?);
        let shown = ModelRun::new(loaded.clone()).json();
        self.pending_ident = None;
        self.shared.log_line_data(
            "model",
            format!(
                "model {} loaded by {} from {}, mode {}",
                loaded.content_hash,
                ctx.by,
                loaded.request.path.display(),
                loaded.request.mode.name()
            ),
            Some(json!({"action": "load_model", "by": ctx.by, "model": shown})),
        );
        self.pending_model = Some(loaded);
        let mut p = lock(&self.shared.published);
        p.status.model = Some(shown.clone());
        p.status.setup_hold = None;
        drop(p);
        Ok(shown)
    }

    fn model_target(&self) -> Result<(Arc<MimoSetup>, Option<MethodError>), MethodError> {
        let setup = self.setup.clone().ok_or_else(not_configured)?;
        let not_now = self.handle.sender().map(|_| {
            let phase = lock(&self.shared.published).status.phase;
            wrong_state(
                "Loading a model (it is loaded before the run starts)",
                phase,
            )
        });
        Ok((setup, not_now))
    }

    fn check_model(&mut self, by: &str) -> Result<(), MethodError> {
        let by = by.to_owned();
        self.ask(|reply| Cmd::CheckModel { by, reply }, "Checking a model")
    }

    fn acknowledge_model(&mut self, reason: &str, by: &str) -> Result<(), MethodError> {
        let (reason, by) = (reason.to_owned(), by.to_owned());
        self.ask(
            |reply| Cmd::AcknowledgeModel { reason, by, reply },
            "Acknowledging a check",
        )
    }
}

/// The test a model is loaded onto: the setup, its reference on the run's grid, and the
/// identity of what is on the station. Nothing is opened.
fn in_front(
    setup: Arc<MimoSetup>,
    ctx: &StartContext,
    stated: &model::Stated,
) -> Result<model::InFront, MethodError> {
    let invalid = |e: String| {
        refused(
            "setup_invalid",
            format!("The setup could not be used: {e}."),
        )
    };
    let reference = reference_on_grid(&setup).map_err(invalid)?.spec;
    let table = ctx
        .table
        .as_ref()
        .ok_or_else(|| MethodError::internal("no channel table to load a model onto"))?;
    // The station's calibration is known once the station is built, so it is
    // compared again as the run arms.
    let station = station_before_arm(ctx).map_err(invalid)?;
    let mut blocks = hertzforge_article_model::Blocks::new();
    let test = model::identity_of(&setup, table, station, stated, &mut blocks).map_err(invalid)?;
    Ok(model::InFront {
        channels: channels_of(&setup, table, ctx),
        run_id: ctx.run_id.clone(),
        setup,
        reference,
        test,
    })
}

/// What is held on the setup of a run that uses no stored model; `set` is the folder of the
/// identification set it was given, when it was.
fn setup_hold(
    opts: &AdapterOptions,
    setup: &MimoSetup,
    table: &ChannelTable,
    ctx: &StartContext,
    set: Option<&Path>,
) -> Option<SetupHold> {
    let on = Holds::on(&opts.data_root, channels_of(setup, table, ctx));
    SetupHold::met(on, set.map(Path::to_owned))
}

/// What a stored model says of itself, and what loading it onto `target` (a driver's
/// [`MimoRunDriver::model_target`]) would answer. It takes no driver, so a long read
/// never keeps a run waiting, and it has nothing to change. `root` is the service's data root.
pub fn preview_model(
    root: &Path,
    params: &Map<String, Value>,
    ctx: &StartContext,
    target: Result<(Arc<MimoSetup>, Option<MethodError>), MethodError>,
) -> Result<Value, MethodError> {
    let article = target
        .as_ref()
        .map_or("", |(s, _)| s.record.article.as_str());
    let seen = model::Previewed::open(params, article, &ctx.by, root)?;
    let (not_now, front) = match target {
        Ok((setup, not_now)) => {
            let front = seen.stated().and_then(|s| in_front(setup, ctx, s));
            (not_now, front)
        }
        Err(e) => (Some(e.clone()), Err(e)),
    };
    seen.json(not_now, front)
}

pub(crate) fn not_configured() -> MethodError {
    refused(
        "not_configured",
        "MIMO Random is not set up; send a setup first.",
    )
}

fn held_not_saved() -> MethodError {
    refused(
        "model_held",
        "This run holds a stored model and measured no identification of its own, so there is \
         nothing new to save.",
    )
}

/// The station as it is selected, for a comparison made before it is built.
fn station_before_arm(
    ctx: &StartContext,
) -> Result<hertzforge_article_model::header::Station, String> {
    let experimental =
        station::class_from_name(ctx.class).is_some_and(hertzforge_station::is_experimental);
    let devices: Vec<Value> = ctx
        .selection
        .devices()
        .into_iter()
        .map(|id| {
            let d = ctx.devices.iter().find(|d| d.id == id);
            json!({"id": id, "model": d.map(|d| d.product.clone()),
                   "serial": d.map(|d| d.serial.clone())})
        })
        .collect();
    model::station_of(&json!({"kind": ctx.kind, "devices": devices, "experimental": experimental}))
}

fn info_of(path: &Path, set: &hertzforge_mimo_random::IdentificationSet) -> IdentificationInfo {
    IdentificationInfo {
        path: path.display().to_string(),
        setup_hash: set.setup_hash.clone(),
        frames: set.frames,
        level_db: set.level_db,
        drive_vrms: set.drive_vrms.clone(),
    }
}

impl Drop for ServiceDriver {
    fn drop(&mut self) {
        // The service dropped the run: anything still driving goes to zero at the
        // next engine block, and the thread ends when the channel closes (the
        // handle's sender is let go here, so it closes).
        if lock(&self.handle.tx).take().is_some()
            && !matches!(
                lock(&self.shared.published).status.state,
                State::Finished | State::Configured
            )
        {
            let _ = self.shared.signal.fetch_max(ABORT, Ordering::SeqCst);
        }
    }
}

// ---- the quantities --------------------------------------------------------------------------

fn lines_of(s: hertzforge_mimo_random::Series, names: &[(&str, &str, Role)]) -> Series {
    let freqs = Arc::new(s.x);
    let curves = s
        .traces
        .into_iter()
        .map(|t| {
            let (name, role) = names
                .iter()
                .find(|(from, _, _)| *from == t.label)
                .map(|(_, to, r)| ((*to).to_owned(), *r))
                .unwrap_or((t.label, Role::Measured));
            Curve { name, role, y: t.y }
        })
        .collect();
    Series::Lines { freqs, curves }
}

/// [`lines_of`] for a quantity whose values are each flat across a bin of its own.
fn steps_of(s: hertzforge_mimo_random::Series, names: &[(&str, &str, Role)]) -> Series {
    let edges = Arc::new(s.edges.clone());
    match lines_of(s, names) {
        Series::Lines { freqs, curves } => Series::Steps {
            x: freqs,
            edges,
            curves,
        },
        other => other,
    }
}

fn rows_of(s: hertzforge_mimo_random::Series, rows: &[usize]) -> Option<Series> {
    let all = s.traces;
    let picked = rows
        .iter()
        .map(|i| all.get(*i).map(|t| t.y.clone()))
        .collect::<Option<Vec<_>>>()?;
    Some(Series::Rows {
        freqs: Arc::new(s.x),
        rows: picked,
    })
}

const PAIR_NAMES: &[(&str, &str, Role)] = &[
    ("measured", "Measured", Role::Measured),
    ("reference", "Reference", Role::Reference),
];

/// One wire quantity from a snapshot of the service's.
pub fn quantity_of(
    snap: &QuantitySnapshot,
    setup: &MimoSetup,
    q: &QuantitySelector,
) -> Option<Series> {
    let get = |m: MimoQuantity| snap.quantity(&m);
    match q {
        QuantitySelector::Psd(i) => {
            let reference = get(MimoQuantity::Ref(*i))?;
            let mut out = Vec::new();
            if let Some(m) = get(MimoQuantity::Psd(*i)) {
                out.extend(m.traces.into_iter().map(|t| Curve {
                    name: "Control".into(),
                    role: Role::Measured,
                    y: t.y,
                }));
            }
            if let Some(n) = get(MimoQuantity::Noise(*i)) {
                out.extend(n.traces.into_iter().map(|t| Curve {
                    name: "Noise floor".into(),
                    role: Role::Other,
                    y: t.y,
                }));
            }
            let names = [
                ("reference", "Reference", Role::Reference),
                ("alarm upper", "Alarm high", Role::Tolerance),
                ("alarm lower", "Alarm low", Role::Tolerance),
                ("abort upper", "Abort high", Role::Abort),
                ("abort lower", "Abort low", Role::Abort),
            ];
            let Series::Lines { freqs, curves } = lines_of(reference, &names) else {
                return None;
            };
            out.extend(curves);
            Some(Series::Lines { freqs, curves: out })
        }
        QuantitySelector::Coh(i, j) => Some(lines_of(get(MimoQuantity::Coh(*i, *j))?, PAIR_NAMES)),
        QuantitySelector::Phase(i, j) => {
            Some(lines_of(get(MimoQuantity::Phase(*i, *j))?, PAIR_NAMES))
        }
        QuantitySelector::CsdMag(i, j) => {
            Some(lines_of(get(MimoQuantity::CsdMag(*i, *j))?, PAIR_NAMES))
        }
        QuantitySelector::ErrorDb(rows) => rows_of(get(MimoQuantity::ErrorDb)?, rows),
        QuantitySelector::CohError(rows) => rows_of(get(MimoQuantity::CohError)?, rows),
        QuantitySelector::DrivePsd(k) => Some(lines_of(
            get(MimoQuantity::DrivePsd(*k))?,
            &[("drive", "Drive", Role::Drive)],
        )),
        QuantitySelector::DriveCoh(k, l) => Some(lines_of(
            get(MimoQuantity::DriveCoh(*k, *l))?,
            &[("drive", "Coherence", Role::Measured)],
        )),
        QuantitySelector::Frf(i, k) => Some(lines_of(
            get(MimoQuantity::Frf(*i, *k))?,
            &[
                ("magnitude", "Magnitude", Role::Measured),
                ("phase", "Phase", Role::Measured),
            ],
        )),
        QuantitySelector::Sv => {
            let s = get(MimoQuantity::Sv)?;
            let freqs = Arc::new(s.x);
            let curves = s
                .traces
                .into_iter()
                .enumerate()
                .map(|(j, t)| Curve {
                    name: format!("Singular value {}", j + 1),
                    role: Role::Measured,
                    y: t.y,
                })
                .collect();
            Some(Series::Lines { freqs, curves })
        }
        QuantitySelector::Cond => {
            let s = get(MimoQuantity::Cond)?;
            let n = s.x.len();
            let Series::Lines { freqs, mut curves } =
                lines_of(s, &[("condition", "Condition number", Role::Measured)])
            else {
                return None;
            };
            curves.push(Curve {
                name: "Gate".into(),
                role: Role::Limit,
                y: vec![setup.identification.condition_limit; n],
            });
            Some(Series::Lines { freqs, curves })
        }
        QuantitySelector::Mcoh(i) => Some(lines_of(
            get(MimoQuantity::Mcoh(*i))?,
            &[("multiple coherence", "Multiple coherence", Role::Measured)],
        )),
        QuantitySelector::Trace => Some(lines_of(
            get(MimoQuantity::Trace)?,
            &[
                ("measured", "Control", Role::Measured),
                ("reference", "Reference", Role::Reference),
            ],
        )),
        QuantitySelector::PredErrorDb(i) => {
            let s = get(MimoQuantity::PredErrorDb(*i))?;
            let e = s.traces.first()?.y.first().copied()?;
            // The prediction is one rms error per control; it is drawn flat across
            // the band.
            let r = get(MimoQuantity::Ref(*i))?;
            let n = r.x.len();
            Some(Series::Lines {
                freqs: Arc::new(r.x),
                curves: vec![Curve {
                    name: "Predicted rms error".into(),
                    role: Role::Measured,
                    y: vec![e; n],
                }],
            })
        }
        QuantitySelector::LawDiag(key, index) => {
            let s = get(MimoQuantity::LawDiagnostic {
                key: key.clone(),
                index: *index,
            })?;
            if s.edges.is_empty() {
                return Some(Series::Scalar(*s.traces.first()?.y.first()?));
            }
            Some(lines_of(s, &[]))
        }
        QuantitySelector::SdmBlock(idx) => sdm_block(snap, idx),
        QuantitySelector::PredSdmBlock(idx) => achievable_block(snap, idx),
        QuantitySelector::ErrorSpread => Some(steps_of(
            get(MimoQuantity::ErrorSpread)?,
            &[
                ("lowest", "Lowest control", Role::Other),
                ("median", "Median", Role::Measured),
                ("highest", "Highest control", Role::Other),
                ("alarm upper", "Alarm high", Role::Tolerance),
                ("alarm lower", "Alarm low", Role::Tolerance),
                ("abort upper", "Abort high", Role::Abort),
                ("abort lower", "Abort low", Role::Abort),
                ("over own abort", OVER_OWN_ABORT, Role::Other),
                ("under own abort", UNDER_OWN_ABORT, Role::Other),
                ("limits differ", LIMITS_DIFFER, Role::Other),
            ],
        )),
        QuantitySelector::OutOfTolerance => Some(lines_of(
            get(MimoQuantity::OutOfTolerance)?,
            &[
                (
                    "outside alarm",
                    "Outside alarm, all controls",
                    Role::Measured,
                ),
                (
                    "outside abort",
                    "Outside abort, all controls",
                    Role::Reference,
                ),
                (
                    "worst outside abort",
                    "Outside abort, worst control",
                    Role::Other,
                ),
                ("trip", "Abort trips, upper", Role::Abort),
            ],
        )),
    }
}

/// A quantity on the setup's positions after controls were excluded at the gate:
/// each position is mapped to the run's; an excluded control has no curve of its
/// own (nothing is shown), and its heatmap row is empty (NaN).
fn quantity_kept(
    snap: &QuantitySnapshot,
    setup: &MimoSetup,
    q: &QuantitySelector,
    kept: &[usize],
) -> Option<Series> {
    use QuantitySelector as Q;
    let p = |i: &usize| kept.iter().position(|k| k == i);
    let all = |b: &[usize]| b.iter().map(p).collect::<Option<Vec<_>>>();
    let rows = |rows: &[usize], make: fn(Vec<usize>) -> Q| -> Option<Series> {
        let mapped: Vec<Option<usize>> = rows.iter().map(p).collect();
        let present: Vec<usize> = mapped.iter().flatten().copied().collect();
        let Series::Rows { freqs, rows: got } = quantity_of(snap, setup, &make(present))? else {
            return None;
        };
        let width = freqs.len();
        let mut it = got.into_iter();
        let out = mapped
            .iter()
            .map(|m| match m {
                Some(_) => it.next().unwrap_or_else(|| vec![f64::NAN; width]),
                None => vec![f64::NAN; width],
            })
            .collect();
        Some(Series::Rows { freqs, rows: out })
    };
    let mapped = match q {
        Q::Psd(i) => Q::Psd(p(i)?),
        Q::Coh(i, j) => Q::Coh(p(i)?, p(j)?),
        Q::Phase(i, j) => Q::Phase(p(i)?, p(j)?),
        Q::CsdMag(i, j) => Q::CsdMag(p(i)?, p(j)?),
        Q::Frf(i, k) => Q::Frf(p(i)?, *k),
        Q::Mcoh(i) => Q::Mcoh(p(i)?),
        Q::PredErrorDb(i) => Q::PredErrorDb(p(i)?),
        Q::SdmBlock(b) => Q::SdmBlock(all(b)?),
        Q::PredSdmBlock(b) => Q::PredSdmBlock(all(b)?),
        Q::ErrorDb(r) => return rows(r, Q::ErrorDb),
        Q::CohError(r) => return rows(r, Q::CohError),
        other => other.clone(),
    };
    quantity_of(snap, setup, &mapped)
}

/// A feasibility verdict as the wire names it.
fn verdict_name(v: &str) -> &'static str {
    match v {
        "Pass" => "pass",
        "Advisory" => "advisory",
        "Exceeded" => "exceeded",
        _ => "not_evaluated",
    }
}

/// The packed block `idx` of `g`, on the band's lines, scaled by `p`.
fn packed_of(g: &HermitianStack, idx: &[usize], band: (usize, usize), p: f64) -> PackedBlock {
    let m = idx.len();
    let per = HermitianStack::packed_len(m);
    let (lo, hi) = band;
    let mut b = PackedBlock {
        n: m,
        re: Vec::with_capacity((hi - lo) * per),
        im: Vec::with_capacity((hi - lo) * per),
    };
    for line in lo..hi {
        for (r, i) in idx.iter().enumerate() {
            for j in &idx[r..] {
                let v = g.get(line, *i, *j) * p;
                b.re.push(v.re);
                b.im.push(v.im);
            }
        }
    }
    b
}

/// The achievable reference's block `idx` at full level, with the reference's:
/// what the drives can reach of the reference when controls outnumber them.
fn achievable_block(snap: &QuantitySnapshot, idx: &[usize]) -> Option<Series> {
    let ach = snap.achievable()?;
    let reference = snap.reference();
    if idx.is_empty() || idx.iter().any(|i| *i >= reference.n()) {
        return None;
    }
    let band = snap.band();
    Some(Series::Packed {
        freqs: Arc::new((band.0..band.1).map(|l| l as f64 * snap.df_hz()).collect()),
        measured: packed_of(ach, idx, band, 1.0),
        reference: Some(packed_of(reference, idx, band, 1.0)),
    })
}

fn sdm_block(snap: &QuantitySnapshot, idx: &[usize]) -> Option<Series> {
    let reference = snap.reference();
    let n = reference.n();
    if idx.is_empty() || idx.iter().any(|i| *i >= n) {
        return None;
    }
    let (lo, hi) = snap.band();
    let p = if snap.level_db().is_finite() {
        10f64.powf(snap.level_db() / 10.0)
    } else {
        1.0
    };
    let m = idx.len();
    let per = HermitianStack::packed_len(m);
    let block = |g: &HermitianStack| {
        let mut b = PackedBlock {
            n: m,
            re: Vec::with_capacity((hi - lo) * per),
            im: Vec::with_capacity((hi - lo) * per),
        };
        for line in lo..hi {
            for (r, i) in idx.iter().enumerate() {
                for j in &idx[r..] {
                    let v = g.get(line, *i, *j) * p;
                    b.re.push(v.re);
                    b.im.push(v.im);
                }
            }
        }
        b
    };
    let measured = snap.response_full().map(block).unwrap_or(PackedBlock {
        n: m,
        re: Vec::new(),
        im: Vec::new(),
    });
    Some(Series::Packed {
        freqs: Arc::new((lo..hi).map(|l| l as f64 * snap.df_hz()).collect()),
        measured,
        reference: Some(block(reference)),
    })
}

// ---- the run thread --------------------------------------------------------------------------

struct Actor {
    opts: AdapterOptions,
    setup: Arc<MimoSetup>,
    law: LawRef,
    shared: Arc<Shared>,
    svc: Option<MimoRandomService>,
    lock: Option<hertzforge_station::lock::LockGuard>,
    /// Hold for the operator after identification (the setup's `review`).
    review: bool,
    ended: bool,
    override_ack: Vec<OverrideAck>,
    /// Per drive, the smallest cap factor of the run.
    min_cap: Vec<f64>,
    faults: Vec<Fault>,
    report: Option<MimoReport>,
    /// An identification set to load once armed.
    pending_ident: Option<PathBuf>,
    /// A stored model to give the run once armed, and the run's use of it.
    pending_model: Option<Arc<LoadedModel>>,
    model: Option<ModelRun>,
    /// A hold that is open on the setup of a run that uses no stored model.
    setup_hold: Option<SetupHold>,
    /// The setup's control positions the run still controls, after some were
    /// excluded at the gate (`None`: every one).
    kept: Option<Vec<usize>>,
    /// The run's record, from arm until the run ends.
    keep: Option<Keeping>,
}

/// What the record is kept with while the run goes. Everything here only copies and
/// sends to the record's writer: no file is opened, written or synced on this thread.
struct Keeping {
    record: RunRecord,
    status: Arc<RecordStatus>,
    run_uid: String,
    table: ChannelTable,
    band: (usize, usize),
    df: f64,
    /// The controller's events already in the record's log.
    events_sent: usize,
    ident_sent: bool,
    law_seq: u64,
    /// Whether `law_calls` holds the response-to-drive cross spectrum (decided by the
    /// first call).
    with_csd: Option<bool>,
    loops: u64,
    snapshots: Vec<u64>,
    snapshot_every_s: f64,
    since_snapshot_s: f64,
    first_full_written: bool,
    /// The virtual limits in force, for their result at the run's end.
    virtual_limits: Vec<limits::GridLimit>,
    last_full: Option<(u64, HermitianStack, HermitianStack)>,
    /// For the outcome: the reference and tolerances in force, and the time held
    /// at full level.
    judge_ref: Option<(HermitianStack, hertzforge_sdm::law::Tolerances)>,
    full_level_s: Option<f64>,
    /// The loop's rate: the station's frames over it are the test time, the
    /// clock `full_level_s` is on.
    loop_fs_hz: f64,
}

/// A burst that was asked for.
#[derive(Clone, Copy)]
struct BurstAsk {
    /// The check after the run.
    after: bool,
    /// The one repeat of a burst that could not be judged.
    repeat: bool,
}

/// The most check bursts one run plays, the repeats and the check after the run among
/// them: each drives the test article again.
const MOST_BURSTS: u32 = 3;

/// The run's use of a stored model.
struct ModelRun {
    loaded: Arc<LoadedModel>,
    /// The mode in force: the one asked for, or `step` with the reason.
    in_force: Mode,
    why: Option<String>,
    /// What the run holds for before it goes on: `check`, `acknowledge`, or `identify`
    /// once its bursts are spent without a reading that could be judged.
    waiting: Option<&'static str>,
    /// Why the last check left the run holding, in words, and whether the ledger has it.
    hold: Option<(Vec<&'static str>, String, bool)>,
    burst: Option<BurstAsk>,
    /// Check bursts begun.
    bursts: u32,
    checks: Vec<Value>,
    /// The run's own identification was compared with the model.
    compared: bool,
    last: Option<model::CheckResult>,
    /// The burst a person's acknowledgment is awaited on.
    changed: Option<Box<CheckBurst>>,
    acknowledged: Option<Value>,
    /// The comparisons of a start at level.
    starts: Vec<Value>,
    /// The check after the run was begun.
    after: bool,
}

impl ModelRun {
    fn new(loaded: Arc<LoadedModel>) -> ModelRun {
        let mode = loaded.request.mode;
        ModelRun {
            in_force: mode,
            why: None,
            waiting: (mode != Mode::Compare).then_some("check"),
            hold: None,
            burst: None,
            bursts: 0,
            checks: Vec::new(),
            compared: false,
            last: None,
            changed: None,
            acknowledged: None,
            starts: Vec::new(),
            after: false,
            loaded,
        }
    }

    /// Whether the state after the noise floor has something to play: the test's own
    /// identification, or a burst that was asked for.
    fn plays(&self) -> bool {
        self.waiting.is_none() || self.burst.is_some()
    }

    fn bursts_left(&self) -> u32 {
        MOST_BURSTS.saturating_sub(self.bursts)
    }

    fn force(&mut self, mode: Mode, why: &str) {
        if self.in_force != mode {
            self.in_force = mode;
            self.why = Some(why.to_owned());
        }
    }

    fn json(&self) -> Value {
        let mut v = self.loaded.json();
        let seconds = self
            .checks
            .iter()
            .filter_map(|c| c["exposure"]["seconds"].as_f64())
            .sum::<f64>();
        v["mode_in_force"] = Value::from(self.in_force.name());
        v["held"] = json!(self.in_force != Mode::Compare);
        v["mode_reason"] = json!(self.why);
        v["waiting"] = json!(self.waiting);
        v["hold"] = json!(self.hold.as_ref().map(|(because, message, recorded)| {
            json!({"because": because, "message": message, "recorded": recorded})
        }));
        v["bursts"] = json!({"played": self.bursts, "left": self.bursts_left()});
        v["checks"] = Value::from(self.checks.clone());
        v["check_seconds"] = json!(seconds);
        v["acknowledged"] = json!(self.acknowledged);
        v["start_checks"] = Value::from(self.starts.clone());
        v
    }
}

/// A service call that panicked: the run ends with the drive at zero.
struct Panicked;

impl Actor {
    fn run(mut self, rx: Receiver<Cmd>) {
        loop {
            if self.has_work() {
                loop {
                    match rx.try_recv() {
                        Ok(cmd) => {
                            self.handle(cmd);
                            self.record_tick();
                        }
                        Err(TryRecvError::Empty) => break,
                        Err(TryRecvError::Disconnected) => return self.abandon(),
                    }
                }
                if self.has_work() {
                    self.step();
                    self.record_tick();
                    self.publish();
                }
            } else {
                match rx.recv() {
                    Ok(cmd) => {
                        self.handle(cmd);
                        self.record_tick();
                    }
                    Err(_) => return self.abandon(),
                }
            }
        }
    }

    /// The service dropped this run: the drive to zero, everything released.
    fn abandon(&mut self) {
        if self.svc.is_some() {
            self.shared.signal.store(ABORT, Ordering::SeqCst);
        }
        self.svc = None;
        self.lock = None;
    }

    /// Call the service, contained. A panic ends the run: the station signal goes to
    /// abort, the service (and with it the station, whose wrapper takes the drive to
    /// zero) is dropped.
    fn call<T>(
        &mut self,
        f: impl FnOnce(&mut MimoRandomService) -> T,
    ) -> Result<Option<T>, Panicked> {
        let Some(svc) = self.svc.as_mut() else {
            return Ok(None);
        };
        match std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| f(svc))) {
            Ok(v) => Ok(Some(v)),
            Err(_) => {
                self.shared.signal.store(ABORT, Ordering::SeqCst);
                let svc = self.svc.take();
                let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(move || drop(svc)));
                self.lock = None;
                self.finish_now(
                    "fault",
                    "The run failed while computing; the drive was taken to zero.".into(),
                    None,
                );
                Err(Panicked)
            }
        }
    }

    fn svc_state(&self) -> Option<MimoState> {
        self.svc.as_ref().map(|s| s.state())
    }

    fn has_work(&self) -> bool {
        if self.ended {
            return false;
        }
        let Some(svc) = self.svc.as_ref() else {
            return false;
        };
        match svc.state() {
            // A run given a model plays nothing here until its check is asked for.
            MimoState::SysId => self.model.as_ref().is_none_or(ModelRun::plays),
            MimoState::NoiseFloor
            | MimoState::Engaged
            | MimoState::FullLevel
            | MimoState::Stopped
            | MimoState::Aborted => true,
            MimoState::Gate | MimoState::Predict if self.past_holds().is_err() => false,
            MimoState::Gate => svc.gate().is_some_and(|g| g.passed),
            MimoState::Predict => !self.review && !self.prediction_breach(),
            MimoState::Idle | MimoState::Feasibility => false,
        }
    }

    /// Whether the run holds for a person, by a hold that is open on its setup.
    fn setup_waits(&self) -> bool {
        self.setup_hold.as_ref().is_some_and(|h| h.waiting)
    }

    /// Whether the run holds for a person by how its own identification compared with the model.
    fn comparison_waits(&self) -> bool {
        let waits = |m: &ModelRun| m.compared && m.waiting == Some("acknowledge");
        self.model.as_ref().is_some_and(waits)
    }

    /// Nothing but a person's acknowledgment takes a run past one of these holds.
    fn past_holds(&self) -> Result<(), MethodError> {
        if self.comparison_waits() {
            return Err(refused(
                "acknowledgment_awaited",
                "The comparison with the stored model waits for a person's acknowledgment; \
                 acknowledge it with a reason, or stop the run.",
            ));
        }
        if !self.setup_waits() {
            return Ok(());
        }
        Err(refused(
            "acknowledgment_awaited",
            "An earlier hold is open on this setup, so the run waits for a person's \
             acknowledgment before the loaded identification set is used; acknowledge it with a \
             reason, or stop the run.",
        ))
    }

    fn prediction_breach(&self) -> bool {
        self.svc
            .as_ref()
            .and_then(|s| s.prediction())
            .is_none_or(|p| !p.breaches.is_empty())
    }

    fn interrupted(&self) -> bool {
        self.shared.signal.load(Ordering::SeqCst) != 0
    }

    /// One step of the run in its present state.
    fn step(&mut self) {
        let Some(state) = self.svc_state() else {
            return;
        };
        let r: Result<Option<Result<(), MimoError>>, Panicked> = match state {
            // One segment a step, so the plots fill in and a stop is answered as the
            // noise floor and the identification are measured.
            MimoState::NoiseFloor => self.call(|s| s.noise_floor_step()),
            MimoState::SysId if self.model.as_ref().is_some_and(|m| m.burst.is_some()) => {
                return self.burst_step();
            }
            MimoState::SysId => {
                let r = self.call(|s| s.identification_step());
                self.compare_identification();
                r
            }
            MimoState::Gate | MimoState::Predict => self.call(|s| s.proceed()),
            MimoState::Engaged | MimoState::FullLevel => self.call(|s| s.loop_tick().map(|_| ())),
            MimoState::Stopped if self.checks_after() => return self.burst_step(),
            MimoState::Stopped | MimoState::Aborted => {
                self.finish_from_service();
                return;
            }
            _ => return,
        };
        let Ok(Some(r)) = r else { return };
        if let Err(e) = r {
            self.after_error(e);
        }
        if self.svc_state().is_some_and(|s| s.is_terminal())
            && !(self.svc_state() == Some(MimoState::Stopped) && self.checks_after())
        {
            self.finish_from_service();
        }
    }

    /// A service call failed: the operator's stop or abort reached the station, or
    /// the run cannot go on. Either way it ends now, the drive taken down.
    fn after_error(&mut self, e: MimoError) {
        let requested = self.interrupted() || lock(&self.shared.end_request).is_some();
        let words = e.to_string();
        let _ = self.call(|s| {
            if !s.state().is_terminal() {
                s.abort_now(&words);
            }
        });
        if requested {
            return; // finish_from_service reports the operator's request
        }
        match e {
            MimoError::IdentUnreachable(m) => self.finish_now(
                "sysid_level_unreachable",
                format!("Identification could not reach its level: {m}."),
                None,
            ),
            other => self.finish_now("fault", format!("The run stopped: {other}."), None),
        }
    }

    fn handle(&mut self, cmd: Cmd) {
        match cmd {
            Cmd::Start { ctx, reply } => {
                let r = self.start(&ctx);
                if self.shared.start_withdrawn() && !self.ended {
                    // Nobody waits for this start any more: whatever it came to, the
                    // run ends here, the station released and nothing driven.
                    self.finish_now(
                        "start_withdrawn",
                        format!(
                            "The station was not ready within {} s, so the start was \
                             withdrawn; the run ended without driving and the station was \
                             released.",
                            self.opts.answer_wait.as_secs()
                        ),
                        None,
                    );
                }
                self.publish();
                if self.svc.is_none() && !self.ended {
                    // Refused: set up as before, no longer starting.
                    let mut p = lock(&self.shared.published);
                    p.status.state = State::Configured;
                    p.status.phase = "idle";
                }
                let _ = reply.send(r);
            }
            Cmd::Proceed { by, reply } => {
                let r = self.proceed_cmd();
                if r.is_ok() {
                    self.shared.log_line_data(
                        "operator",
                        format!("proceed asked by {by}"),
                        Some(json!({"action": "proceed", "by": by})),
                    );
                }
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Override {
                ack,
                by,
                reason,
                reply,
            } => {
                let r = self.override_cmd(&ack, &by, reason);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Exclude {
                positions,
                ack,
                by,
                reply,
            } => {
                let r = self.exclude_cmd(&positions, &ack, &by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Iterate { law, by, reply } => {
                let r = self.iterate_cmd(law);
                if let Ok(p) = &r {
                    self.shared.log_line_data(
                        "operator",
                        format!("a new prediction asked by {by} (law {})", p.law.id),
                        Some(json!({"action": "iterate_prediction", "law": p.law.id,
                                    "iteration": p.iteration, "by": by})),
                    );
                }
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::CheckModel { by, reply } => {
                let r = self.check_cmd(&by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::AcknowledgeModel { reason, by, reply } => {
                let r = self.acknowledge_cmd(&reason, &by);
                self.publish();
                let _ = reply.send(r);
            }
            Cmd::Stop => {
                let st = self.svc_state();
                match st {
                    Some(MimoState::Engaged | MimoState::FullLevel) => {
                        let _ = self.call(|s| s.request_stop());
                    }
                    Some(s) if !s.is_terminal() => {
                        let _ = self.call(|s| s.stop());
                    }
                    _ => {}
                }
                if self.svc_state().is_some_and(|s| s.is_terminal()) {
                    self.finish_from_service();
                }
                self.publish();
            }
            Cmd::Abort { by } => {
                let _ = self.call(|s| {
                    if !s.state().is_terminal() {
                        s.abort_now(&format!("aborted by {by}"));
                    }
                });
                if self.svc.is_some() {
                    self.finish_from_service();
                }
                self.publish();
            }
        }
    }

    fn start(&mut self, ctx: &StartContext) -> Result<(), MethodError> {
        if self.svc.is_some() || self.ended {
            return Err(wrong_state("Starting", "running"));
        }
        let setup = self.setup.clone();
        let reference = reference_on_grid(&setup).map_err(|e| {
            refused(
                "arm_refused",
                format!("The reference could not be used: {e}."),
            )
        })?;
        let (choice, factory, law_file) = resolve_law(
            &setup.law.id,
            &setup.law.params,
            setup.controlled(),
            &self.opts,
        )
        .map_err(|e| refused("arm_refused", format!("The law could not be used: {e}.")))?;
        // Nothing opens on hardware with a law that has not passed its check.
        let entry = if ctx.kind == "sim" {
            None
        } else {
            catalog_entry(&setup.law.id, &self.opts)
        };
        hardware_law_gate(ctx.kind, &setup.law.id, entry.as_ref())?;
        let (mut cfg, loop_cfg) = config_of(&setup, &reference, choice)
            .map_err(|e| refused("arm_refused", format!("The setup could not be used: {e}.")))?;
        let virtual_limits = limits::on_grid(&setup, &reference)
            .map_err(|e| refused("arm_refused", format!("The setup could not be used: {e}.")))?;
        // The run is recorded in its run folder through the record's own writer
        // (`docs/run-folder.md`); the controller's own records stay off.
        cfg.records.enabled = false;
        let table = ctx.table.clone().ok_or_else(|| {
            MethodError::internal("the MIMO run was started without the channel table")
        })?;
        // The station.
        let (inputs, drives) = sim_size(&table);
        let fs = setup.estimation.fs_hz;
        let mut sim_identity = None;
        let built = if ctx.kind == "sim" {
            // The plant the station holds, on this table's rows; with none held, the
            // standard plant of the table's size.
            let sim =
                match &ctx.plant {
                    Some(p) => {
                        station::sim_spec(fs, Some(&station::given_plant_on(p, fs, &table)?), None)
                    }
                    None => SimPlantSpec {
                        sample_rate_hz: fs,
                        noise_level: 1e-4,
                        shared_clock: true,
                        seed: 0x4D49_4D4F,
                        max_input_channels: inputs as u32,
                        max_output_channels: drives as u32,
                        plant: SimPlant::Modal(sim_plant_for(inputs, drives).ok_or_else(|| {
                            refused("arm_refused", sim_size_words(inputs, drives))
                        })?),
                        ..SimPlantSpec::default()
                    },
                };
            let spec = StationSpec {
                sim,
                ..StationSpec::default()
            };
            sim_identity = Some(station::sim_identity(&spec.sim));
            hertzforge_station::try_build_station_backend(BackendKind::Sim, &spec)
                .map_err(station::build_refusal)?
        } else {
            let plan = station::hardware_plan(&ctx.selection, &table, fs)?;
            station::build(&plan, &*self.opts.scanner)?
        };
        if let Some(f) = &self.opts.station_built {
            f();
        }
        let hardware = built.station.is_hardware();
        if hardware {
            self.lock = Some(
                hertzforge_station::lock::acquire(
                    &self.opts.data_root,
                    &self.opts.bind,
                    &built.provenance.station_label,
                )
                .map_err(|e| match e {
                    hertzforge_station::lock::LockError::Held(h) => refused(
                        "hardware_busy",
                        format!(
                            "Another program holds the station's hardware: {}",
                            h.advice()
                        ),
                    ),
                    hertzforge_station::lock::LockError::Io(m) => {
                        refused("arm_refused", format!("The station refused to arm: {m}"))
                    }
                })?,
            );
        }
        // The station is built and locked, and nothing is armed. A start withdrawn
        // while it was built (its answer timed out), or a stop or an abort asked
        // meanwhile, ends the run here: the station released, nothing driven. The
        // start is not committed yet: the service still arms the station, and on NI
        // that is the slow part (see the check after the arm).
        if self.shared.start_withdrawn() {
            self.lock = None;
            return Err(refused(
                "start_withdrawn",
                "The start was withdrawn while the station was built.",
            ));
        }
        let request = lock(&self.shared.end_request).clone();
        if let Some(r) = request {
            drop(built);
            self.lock = None;
            self.finish_now(r.outcome, request_words(&r), None);
            return Ok(());
        }
        let pace = (!hardware && self.opts.sim_speed > 0.0).then_some((fs, self.opts.sim_speed));
        // The streams are taken where the station's blocks pass (record::tap): every
        // enabled input as read and every drive as the device accepted it, the noise
        // floor and the identification included. Their buffers are made here, before
        // anything runs.
        let caps = built.backend.caps();
        let buffers = if setup.record.streams {
            rrec::tap_buffers(fs, self.opts.record.stream_buffer_s)
        } else {
            1
        };
        let (inputs_tap, inputs_link) =
            tap::pair(mrec::input_width(&table), rrec::TAP_BLOCK_FRAMES, buffers);
        let (drives_tap, drives_link) =
            tap::pair(mrec::drive_width(&table), rrec::TAP_BLOCK_FRAMES, buffers);
        self.shared.station_frame.store(0, Ordering::SeqCst);
        let recorded = Recording::wrap(
            built.backend,
            inputs_tap,
            drives_tap,
            self.shared.station_frame.clone(),
        );
        let backend = RunStation::wrap(
            Interruptible::wrap(recorded, self.shared.signal.clone()),
            pace,
        );
        let class = built.station;
        let provenance = built.provenance.clone();
        let table_armed = table.clone();
        let mut loop_cfg = loop_cfg;
        if !hardware {
            loop_cfg.block_frames = 256;
        }
        let records = self
            .opts
            .capture_root
            .clone()
            .unwrap_or_else(hertzforge_capture::default_data_root);
        let mut svc = MimoRandomService::new(cfg, table, loop_cfg, backend, built.station, records)
            .map_err(|e| {
                self.lock = None;
                refused("arm_refused", format!("The run could not be built: {e}"))
            })?;
        if let Some(f) = self.opts.law_factory.clone().or(factory) {
            svc = svc.with_law_factory(f);
        }
        let law_file_kept = if self.opts.law_factory.is_none() {
            law_file.clone()
        } else {
            None
        };
        if self.opts.law_factory.is_none() {
            svc.set_law_file(law_file);
        }
        // Each loop and law call is kept for the record, taken between calls.
        svc.keep_for_record(true);
        self.review = setup.identification.review;
        *lock(&self.shared.ramp) = Some(svc.drive_ramp());
        *lock(&self.shared.started) = Some(Instant::now());
        self.svc = Some(svc);
        let pending = self.pending_ident.clone();
        match self.call(|s| s.start()) {
            Ok(Some(Ok(()))) => {
                if let Some(f) = &self.opts.station_armed {
                    f();
                }
                // The station is armed (its tasks made and reserved) and nothing has
                // run: no block read or written, no record opened. The start commits
                // here, once: a start withdrawn while the station was built or armed,
                // or a stop or an abort asked meanwhile, ends the run now, the station
                // released, nothing run and no run folder.
                let committed = self.shared.commit_start();
                let request = lock(&self.shared.end_request).clone();
                if !committed || request.is_some() {
                    let _ = self.call(|s| s.stop());
                    self.svc = None;
                    self.lock = None;
                    *lock(&self.shared.started) = None;
                    *lock(&self.shared.ramp) = None;
                    if !committed {
                        return Err(refused(
                            "start_withdrawn",
                            "The start was withdrawn while the station was armed.",
                        ));
                    }
                    if let Some(r) = request {
                        self.finish_now(r.outcome, request_words(&r), None);
                    }
                    return Ok(());
                }
                // The run's record, before any sample is driven: refused here, the arm
                // is refused and the station released.
                let arm = ArmContext {
                    ctx,
                    table: &table_armed,
                    class,
                    sim: sim_identity,
                    provenance: &provenance,
                    caps: &caps,
                    reference_source: &reference.source,
                    virtual_limits,
                    links: (inputs_link, drives_link),
                    law_file: law_file_kept,
                };
                let opened = self
                    .arm_model(&arm)
                    .and_then(|station| self.open_record(arm, station));
                if let Err(e) = opened {
                    let _ = self.call(|s| s.stop());
                    self.svc = None;
                    self.lock = None;
                    *lock(&self.shared.started) = None;
                    *lock(&self.shared.ramp) = None;
                    return Err(e);
                }
                self.shared.log_line_data(
                    "operator",
                    format!("started: {}", reference.source),
                    Some(json!({"action": "start", "by": ctx.by})),
                );
                // A run that measures the article anew goes on and says that a hold is open; one
                // that would skip that waits for a person.
                if self
                    .model
                    .as_ref()
                    .is_none_or(|m| m.in_force == Mode::Compare)
                {
                    let set = pending.as_deref();
                    self.setup_hold = setup_hold(&self.opts, &setup, &table_armed, ctx, set);
                }
                if let Some(h) = self.setup_hold.as_mut() {
                    h.waiting = pending.is_some();
                    self.shared
                        .log_line_data("model", h.message(), Some(h.json()));
                }
                if let Some(dir) = pending {
                    let waits = self.setup_waits();
                    let loaded = self.load_cmd(&dir).and_then(|()| {
                        if waits {
                            return Ok(());
                        }
                        // Straight on to the prediction when the loaded set passes
                        // its gates, so the start answers at the review hold.
                        let passed = self
                            .svc
                            .as_ref()
                            .and_then(|s| s.gate())
                            .is_some_and(|g| g.passed);
                        match self.call(|s| if passed { s.proceed() } else { Ok(()) }) {
                            Ok(Some(Ok(()))) => Ok(()),
                            Ok(Some(Err(e))) => Err(refused(
                                "arm_refused",
                                format!("The law could not be seeded on the loaded set: {e}."),
                            )),
                            _ => Err(MethodError::internal("the run failed while predicting")),
                        }
                    });
                    if let Err(e) = loaded {
                        let _ = self.call(|s| s.stop());
                        self.record_tick();
                        self.svc = None;
                        self.finish_record(
                            json!({"outcome": "not_started",
                                   "message": format!("The run did not start: {}", e.message)}),
                            None,
                        );
                        self.lock = None;
                        *lock(&self.shared.started) = None;
                        *lock(&self.shared.ramp) = None;
                        return Err(e);
                    }
                }
                Ok(())
            }
            Ok(Some(Err(e))) => {
                let words = e.to_string();
                let blocked = matches!(e, MimoError::Blocked(_));
                let rows = self
                    .svc
                    .as_ref()
                    .map(|s| s.feasibility_rows_now())
                    .unwrap_or_default();
                let _ = self.call(|s| s.abort_now("not armed"));
                self.svc = None;
                self.lock = None;
                *lock(&self.shared.started) = None;
                if blocked {
                    let which: Vec<String> = rows
                        .iter()
                        .filter(|r| r.verdict == "Exceeded")
                        .map(|r| format!("channel {} ({})", r.channel_index, r.detail))
                        .collect();
                    return Err(refused(
                        "feasibility_exceeded",
                        format!(
                            "The reference would exceed the shaker on {}; lower the reference, \
                             correct the shaker record, the moving mass or the article mass, or \
                             remove the shaker record to run without the check.",
                            which.join(", ")
                        ),
                    ));
                }
                Err(refused(
                    "arm_refused",
                    format!("The station refused to arm: {words}"),
                ))
            }
            _ => Err(MethodError::internal("the run failed while arming")),
        }
    }

    // ---- the record ---------------------------------------------------------------

    /// Open the run's record: the manifest, the table and the setup, the law, the
    /// log so far and the streams. `record_unwritable` when it cannot be written.
    fn open_record(
        &mut self,
        a: ArmContext<'_>,
        station: Result<hertzforge_article_model::header::Station, String>,
    ) -> Result<(), MethodError> {
        let Some(svc) = self.svc.as_ref() else {
            return Err(MethodError::internal("the run has no service to record"));
        };
        let setup = self.setup.clone();
        let armed_unix = now_unix();
        let utc_offset_s = rrec::utc_offset_s();
        let run_id = if a.ctx.run_id.is_empty() {
            "m-0000"
        } else {
            a.ctx.run_id.as_str()
        };
        let run_uid = rrec::run_uid(armed_unix, run_id);
        let root = self
            .opts
            .capture_root
            .clone()
            .unwrap_or_else(hertzforge_capture::default_data_root);
        let streams_off = if !setup.record.streams {
            Some("switched off in the setup".to_owned())
        } else {
            match hertzforge_capture::free_space_bytes_for(&root) {
                Ok(free) if free < self.opts.record.free_space_floor_bytes => Some(format!(
                    "the disk had {} MB free, under the {} MB kept free",
                    free / 1_000_000,
                    self.opts.record.free_space_floor_bytes / 1_000_000
                )),
                _ => None,
            }
        };
        let lc = svc.loop_config();
        let law = json!({
            "id": self.law.id, "name": self.law.name,
            "version": if self.law.version.is_empty() { Value::Null } else { Value::from(self.law.version.as_str()) },
            "sha256": if self.law.sha256.is_empty() { Value::Null } else { Value::from(self.law.sha256.as_str()) },
            "builtin": self.law.sha256.is_empty(),
            "params": setup.law.params,
            "values": law_values(svc),
            "guards": {"budget_fraction": svc.config().law_guards.budget_fraction,
                       "max_misses": svc.config().law_guards.max_misses},
        });
        let facts = mrec::ArmFacts {
            run_id,
            run_uid: &run_uid,
            setup: &setup,
            table: a.table,
            revision: a.ctx.revision,
            class: a.class,
            sim: a.sim,
            provenance: a.provenance,
            devices: &a.ctx.devices,
            caps: a.caps,
            reference: svc.reference(),
            tolerances: &svc.config().reference.tolerances,
            band: svc.band(),
            df_hz: svc.df_hz(),
            reference_source: a.reference_source,
            virtual_limits: &a.virtual_limits,
            controller: svc.config_json(),
            setup_hash: svc.setup_hash(),
            seed: svc.config().seed,
            fs_hz: lc.fs_hz,
            n_pts: lc.nfft,
            segment_s: lc.segment_seconds(),
            block_frames: lc.block_frames,
            law,
            armed_unix,
            utc_offset_s,
            streams_off: streams_off.clone(),
            model: self.model.as_ref().map(ModelRun::json),
        };
        // The entries made before the record opened (an identification to load).
        let early: Vec<Value> = lock(&self.shared.log)
            .iter()
            .map(|t| self.shared.entry_json("operator", t.clone(), None))
            .collect();
        let mut begin = mrec::begin(&facts, root, a.links, early);
        // A law that is a file: its bytes beside its record, read now, before anything
        // is driven.
        if let (Some(path), Some((law_json, file))) = (a.law_file.as_ref(), begin.law.as_mut()) {
            let bytes = std::fs::read(path).map_err(|e| {
                refused(
                    "record_unwritable",
                    format!(
                        "The law file {} could not be read for the run's record, so the run did \
                         not arm: {e}.",
                        path.display()
                    ),
                )
            })?;
            let name = path
                .file_name()
                .map_or_else(|| "law.wasm".into(), |n| n.to_string_lossy().into_owned());
            law_json["file"] = Value::from(name.as_str());
            *file = Some((name, bytes));
        }
        let shared = self.shared.clone();
        let problem: ProblemFn = Box::new(move |words: String, data: Value| {
            shared.record_entry("record", words, Some(data));
        });
        let record = RunRecord::open(begin, &self.opts.record, problem).map_err(|e| {
            refused(
                "record_unwritable",
                format!(
                    "The run's record could not be written, so the run did not arm: {} ({}).                      Choose a data folder that can be written.",
                    e.path.display(),
                    e.reason
                ),
            )
            .with_detail(json!({"path": e.path.display().to_string(), "reason": e.reason}))
        })?;
        *lock(&self.shared.record_log) = Some(record.log());
        let build = rrec::build_value(a.provenance.core_build);
        let build_word = |k: &str| build[k].as_str().map(str::to_owned);
        *lock(&self.shared.armed) = Some(model::ArmedRun {
            run_uid: run_uid.clone(),
            folder: record
                .folder()
                .file_name()
                .map(|n| n.to_string_lossy().into_owned()),
            armed_unix,
            utc_offset_s,
            source: if station::source_of(a.class) == "SIM" {
                hertzforge_article_model::header::Source::Sim
            } else {
                hertzforge_article_model::header::Source::Hardware
            },
            station,
            software: hertzforge_article_model::header::Software {
                version: build_word("version").unwrap_or_default(),
                commit: build_word("commit").filter(|c| !c.is_empty()),
                dirty: build["dirty"].as_bool(),
            },
            table: a.table.clone(),
        });
        // The station's agent seat setting at the start, and each change while the
        // record is open (docs/agent-seat.md).
        if let Some((words, facts)) = self.opts.record.seat_entry() {
            self.shared.record_entry("seat", words, Some(facts));
        }
        let seat_log = self.shared.clone();
        record.on_seat_change(move |words, facts| {
            seat_log.record_entry("seat", words, Some(facts));
        });
        if let Some(why) = &streams_off {
            self.shared.record_entry(
                "record",
                format!("the run's streams are not recorded: {why}"),
                Some(json!({"stream": null, "failed": why})),
            );
        }
        let names = Names::of(&setup, a.table, None);
        let (name, d, arrays) = mrec::reference_result(
            svc.reference(),
            &svc.config().reference.tolerances,
            svc.band(),
            svc.df_hz(),
            &names,
            a.reference_source,
        );
        record.put_result(&name, d, arrays, None);
        let status = record.status();
        *lock(&self.shared.record) = Some((
            RecordRef {
                folder: record.folder().display().to_string(),
                streams: streams_off.is_none(),
                problem: None,
            },
            status.clone(),
        ));
        self.keep = Some(Keeping {
            record,
            status,
            run_uid,
            table: a.table.clone(),
            band: svc.band(),
            df: svc.df_hz(),
            events_sent: 0,
            ident_sent: false,
            law_seq: 0,
            with_csd: None,
            loops: 0,
            snapshots: Vec::new(),
            snapshot_every_s: svc.config().records.snapshot_every_s,
            since_snapshot_s: 0.0,
            first_full_written: false,
            last_full: None,
            judge_ref: Some((
                svc.reference().clone(),
                svc.config().reference.tolerances.clone(),
            )),
            full_level_s: None,
            loop_fs_hz: svc.loop_config().fs_hz,
            virtual_limits: a.virtual_limits,
        });
        Ok(())
    }

    /// Hand the record what the run has made since the last call: the controller's
    /// new events, the identification once there is one, each loop and each law call.
    /// Only copies and sends.
    fn record_tick(&mut self) {
        let (Some(k), Some(svc)) = (self.keep.as_mut(), self.svc.as_mut()) else {
            return;
        };
        let events = svc.log().events();
        for e in events.iter().skip(k.events_sent) {
            let (kind, text, data) = mrec::event_entry(e);
            self.shared.record_entry(kind, text, Some(data));
        }
        k.events_sent = events.len();
        let names = Names::of(&self.setup, &k.table, self.kept.as_deref());
        if !k.ident_sent {
            if let Some(set) = svc.identification() {
                k.ident_sent = true;
                for (name, d, arrays) in mrec::identification_results(
                    set,
                    svc.identification_loaded(),
                    self.model
                        .as_ref()
                        .filter(|_| svc.model_held())
                        .map(|m| m.loaded.content_hash.as_str()),
                    k.band,
                    k.df,
                    &names,
                ) {
                    k.record.put_result(&name, d, arrays, None);
                }
            }
        }
        let kept = svc.take_kept();
        for c in &kept.law_calls {
            let with = *k.with_csd.get_or_insert(c.response_drive_csd.is_some());
            let spectra = self.setup.control.frf_update && !svc.model_held();
            let law = c
                .seed
                .then(|| json!({"id": svc.law_choice().id, "values": law_values(svc)}));
            let ((name, d, arrays), line) =
                mrec::law_call_result(k.law_seq, c, k.band, k.df, &names, (with, spectra), law);
            k.law_seq += 1;
            k.record.put_result(&name, d, arrays, Some(line));
        }
        for l in &kept.loops {
            for ((name, d, arrays), line) in mrec::loop_results(l, k.band, k.df, &names) {
                k.record.put_result(&name, d, arrays, Some(line));
            }
            k.loops += 1;
            // The full matrices: the first loop at full level, the cadence, and the
            // last loop at full level (at the end).
            let Some(resp) = l.response_full.as_ref() else {
                continue;
            };
            k.since_snapshot_s += l.segment_s;
            if l.at_full_level {
                k.full_level_s = Some(k.full_level_s.unwrap_or(0.0) + l.segment_s);
            }
            let idx = l.summary.loop_index;
            let why = if l.at_full_level && !k.first_full_written {
                k.first_full_written = true;
                Some("first loop at full level")
            } else if k.since_snapshot_s >= k.snapshot_every_s {
                Some("cadence")
            } else {
                None
            };
            if let Some(why) = why {
                k.since_snapshot_s = 0.0;
                k.snapshots.push(idx);
                for ((name, d, arrays), line) in
                    mrec::snapshot_results(idx, why, resp, &l.drive_full, k.band, k.df, &names)
                {
                    k.record.put_result(&name, d, arrays, Some(line));
                }
            }
            if l.at_full_level {
                k.last_full = Some((idx, resp.clone(), l.drive_full.clone()));
            }
        }
    }

    /// The reference as the run holds it after controls were taken out of control.
    fn record_reduced_reference(&mut self) {
        let (Some(k), Some(svc)) = (self.keep.as_mut(), self.svc.as_ref()) else {
            return;
        };
        k.judge_ref = Some((
            svc.reference().clone(),
            svc.config().reference.tolerances.clone(),
        ));
        let names = Names::of(&self.setup, &k.table, self.kept.as_deref());
        let (_, mut d, arrays) = mrec::reference_result(
            svc.reference(),
            &svc.config().reference.tolerances,
            k.band,
            k.df,
            &names,
            "the reference reduced to the controls kept at the gate",
        );
        d.insert(
            "description".into(),
            Value::from(
                "the reference spectral density matrix after controls were taken out of                  control at the gate: the controls kept, at full level, with their alarm and                  abort lines",
            ),
        );
        k.record
            .put_result("reference_after_exclusion", d, arrays, None);
    }

    /// End the record: the last loop at full level if not yet taken, then `end.json`
    /// with how the run ended and what it recorded. Called once the station is
    /// released, so the streams hold every block.
    fn finish_record(&mut self, end: Value, report: Option<&MimoReport>) {
        let Some(mut k) = self.keep.take() else {
            return;
        };
        *lock(&self.shared.record_log) = None;
        let last_full = k.last_full.take();
        if let Some((idx, resp, drive)) = last_full.as_ref().map(|(i, r, d)| (*i, r, d)) {
            if !k.snapshots.contains(&idx) {
                let names = Names::of(&self.setup, &k.table, self.kept.as_deref());
                k.snapshots.push(idx);
                for ((name, d, arrays), line) in mrec::snapshot_results(
                    idx,
                    "last loop at full level",
                    resp,
                    drive,
                    k.band,
                    k.df,
                    &names,
                ) {
                    k.record.put_result(&name, d, arrays, Some(line));
                }
            }
        }
        let mut m = Map::new();
        m.insert("run_uid".into(), Value::from(k.run_uid.as_str()));
        let end_value = end.clone();
        m.insert("end".into(), end);
        m.insert("at_unix".into(), json!(now_unix()));
        m.insert(
            "summary".into(),
            json!({"loops": k.loops, "law_calls": k.law_seq, "snapshots": k.snapshots,
                   "identification": k.ident_sent}),
        );
        if let Some(r) = report {
            m.insert("report".into(), report_record(r));
        }
        if let Some(model) = &self.model {
            m.insert("model".into(), model.json());
        }
        crate::record::outcome::insert(&mut m, || {
            let by = lock(&self.shared.end_request)
                .as_ref()
                .map(|r| r.by.clone());
            let names = Names::of(&self.setup, &k.table, self.kept.as_deref());
            // The station counts from zero as the run starts.
            let frames = self.shared.station_frame.load(Ordering::Relaxed);
            let test_s = (k.loop_fs_hz > 0.0).then(|| frames as f64 / k.loop_fs_hz);
            mrec::outcome(
                &end_value,
                test_s,
                by.as_deref(),
                last_full.as_ref().map(|(i, r, _)| (r, *i)),
                k.judge_ref.as_ref(),
                k.band,
                k.df,
                &names,
                k.full_level_s,
            )
        });
        if let Some((r, _)) = lock(&self.shared.record).as_mut() {
            r.problem = k.status.problem();
        }
        k.record.finish(m);
    }

    // ---- the stored model ---------------------------------------------------------

    /// Judge the model the run was given against the station as it was built, and
    /// take it. The station comes back as a model states it, for one stored from
    /// this run.
    fn arm_model(
        &mut self,
        a: &ArmContext<'_>,
    ) -> Result<Result<hertzforge_article_model::header::Station, String>, MethodError> {
        let station = model::station_of(&rrec::station_member(
            a.class,
            a.provenance,
            &a.ctx.devices,
            a.caps,
        ));
        if let Some(loaded) = &self.pending_model {
            let could = |e: String| {
                refused(
                    "arm_refused",
                    format!("The model could not be compared with this station: {e}."),
                )
            };
            let mut blocks = hertzforge_article_model::Blocks::new();
            let armed = model::identity_of(
                &self.setup,
                a.table,
                station.clone().map_err(could)?,
                &loaded.request.stated,
                &mut blocks,
            )
            .map_err(could)?;
            let channels = channels_of(&self.setup, a.table, a.ctx);
            let loaded = loaded.at_arm(armed, channels)?;
            loaded.begin()?;
            self.model = Some(ModelRun::new(Arc::new(loaded)));
        }
        Ok(station)
    }

    fn check_cmd(&mut self, by: &str) -> Result<(), MethodError> {
        let phase = self.review_phase();
        let Some(m) = self.model.as_ref() else {
            return Err(refused(
                "no_model",
                "This run was given no stored model; load one before it starts.",
            ));
        };
        if m.loaded.request.mode == Mode::Compare {
            return Err(refused(
                "wrong_state",
                "In compare mode the test's own identification is what the model is compared \
                 with, so there is no check burst to play.",
            ));
        }
        if self.svc_state() != Some(MimoState::SysId) || m.plays() {
            return Err(wrong_state("Checking the model", phase));
        }
        // A later burst would read the same article with other noise: near a gate, some
        // would pass.
        if m.waiting == Some("acknowledge") {
            return Err(refused(
                "acknowledgment_awaited",
                "This check's reading waits for a person's acknowledgment, and another check does \
                 not take its place. Go on with a reason, or stop the run.",
            ));
        }
        self.begin_burst(BurstAsk {
            after: false,
            repeat: false,
        })?;
        self.shared.log_line_data(
            "model",
            format!("check burst asked by {by}"),
            Some(json!({"action": "check_model", "by": by})),
        );
        Ok(())
    }

    fn begin_burst(&mut self, ask: BurstAsk) -> Result<(), MethodError> {
        let Some(loaded) = self.model.as_ref().map(|m| m.loaded.clone()) else {
            return Err(MethodError::internal("no model to check"));
        };
        if self.model.as_ref().is_some_and(|m| m.bursts_left() == 0) {
            return Err(refused(
                "no_check_left",
                format!(
                    "This run has played its {MOST_BURSTS} check bursts, and each one drives the \
                     test article. A person may let the run identify in its own way, with a \
                     reason; or stop the run and find out why the check gives no verdict."
                ),
            ));
        }
        match self.call(|s| s.begin_check_burst(&loaded.frf, &loaded.drive_vrms)) {
            Ok(Some(Ok(()))) => {
                if let Some(m) = self.model.as_mut() {
                    m.burst = Some(ask);
                    m.bursts += 1;
                    m.hold = None;
                }
                Ok(())
            }
            Ok(Some(Err(e))) => Err(refused(
                "wrong_state",
                format!("The check burst was not played: {e}."),
            )),
            _ => Err(MethodError::internal("the run failed before the burst")),
        }
    }

    /// One segment of the burst, and its reading once it is over.
    fn burst_step(&mut self) {
        let r = match self.call(|s| s.check_burst_step()) {
            Ok(Some(r)) => r,
            _ => return,
        };
        match r {
            Ok(Some(end)) => self.burst_over(end),
            Ok(None) => {
                if self.svc_state().is_some_and(|s| s == MimoState::Aborted) {
                    self.finish_from_service();
                }
            }
            Err(e) if self.svc_state() == Some(MimoState::Stopped) => {
                // The run itself had completed.
                self.shared.log_line(
                    "model",
                    format!("the check after the run was not finished: {e}"),
                );
                self.finish_from_service();
            }
            Err(e) => {
                self.after_error(e);
                if self.svc_state().is_some_and(|s| s.is_terminal()) {
                    self.finish_from_service();
                }
            }
        }
    }

    /// Whether the check after the run is due or being played. It begins here, once,
    /// when the run came to its end by itself.
    fn checks_after(&mut self) -> bool {
        let Some(m) = self.model.as_ref() else {
            return false;
        };
        if m.burst.is_some() {
            return true;
        }
        let clean = self.svc.as_ref().is_some_and(|s| s.trip().is_none())
            && lock(&self.shared.end_request).is_none();
        if m.after || !m.loaded.request.check_after || !clean {
            return false;
        }
        if let Some(m) = self.model.as_mut() {
            m.after = true;
        }
        let begun = self.begin_burst(BurstAsk {
            after: true,
            repeat: false,
        });
        if let Err(e) = &begun {
            self.shared
                .log_line("model", format!("no check after the run: {}", e.message));
        }
        begun.is_ok()
    }

    /// A burst is over: judge it, write it down, and go on as its verdict says.
    fn burst_over(&mut self, end: BurstEnd) {
        let Some((loaded, ask, left)) = self
            .model
            .as_mut()
            .and_then(|m| Some((m.loaded.clone(), m.burst.take()?, m.bursts_left())))
        else {
            return;
        };
        let (judged, exposure, burst, over) = match end {
            BurstEnd::Recorded(b) => {
                let measured = Measured::from_burst(&b, &self.setup);
                let exposure = model::Exposure {
                    seconds: b.seconds,
                    drive_rms: b.drive_rms.clone(),
                    response_rms: b.response_rms.clone(),
                };
                let judged = loaded.judge(&self.setup, &measured);
                (judged, exposure, Some(b), None)
            }
            BurstEnd::OverPrediction {
                channel_index,
                measured_rms,
                predicted_rms,
                drive_rms,
                response_rms,
                seconds,
                ..
            } => {
                let words = format!(
                    "channel {channel_index} read {measured_rms:.4} rms where the model predicts \
                     {predicted_rms:.4}, so the burst was ended early"
                );
                let exposure = model::Exposure {
                    seconds,
                    drive_rms,
                    response_rms,
                };
                let ratio = measured_rms / predicted_rms;
                let j = loaded.over_prediction(&self.setup, channel_index, ratio, &words);
                (Ok(j.into()), exposure, None, Some(words))
            }
        };
        let (judged, failed) = match judged {
            Ok(j) => (j, None),
            Err(e) => {
                let mut j = loaded.not_judged();
                j.verdict = Verdict::NotJudgedBurst;
                (j.into(), Some(e))
            }
        };
        let verdict = judged.judgment.verdict;
        let again = !ask.after && !ask.repeat && left > 0 && verdict == Verdict::NotJudgedBurst;
        // The setup named in a verdict of not judged is corrected and checked again;
        // anything else to be looked at takes a person's word, on any setup. A response far
        // over the prediction is that too, though its burst gave no reading.
        let mut reasons = loaded.hold_reasons(&judged);
        let ended_early = over.is_some();
        reasons.extend(over.map(|why| ("over_prediction", why)));
        let not_judged =
            !ended_early && matches!(verdict, Verdict::NotJudgedSetup | Verdict::NotJudgedBurst);
        if !ask.after && !not_judged {
            reasons.extend(loaded.carried(&self.run_uid()));
        }
        let awaits_person = !reasons.is_empty() && !ask.after && !not_judged;
        let no_ledger = reasons.iter().any(|r| r.0 == "ledger_unusable");
        let earlier = |r: &model::HoldReason| matches!(r.0, "earlier_hold" | "ledger_unusable");
        let only_earlier = !reasons.is_empty() && reasons.iter().all(earlier);
        let as_the_model = loaded.reads_as_the_model(&judged);
        let would_read = judged.would_read.map(|v| {
            let v = json!(v).as_str().unwrap_or_default().replace('_', " ");
            format!("on the model's own setup it would have read {v}")
        });
        let asked = loaded.request.mode;
        let (kind, action, message) = match verdict {
            _ if ask.after => (
                CheckKind::AfterTest,
                ActionKind::Recorded,
                "Checked after the run and recorded.",
            ),
            Verdict::ComparedOnly if awaits_person && only_earlier => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                if no_ledger {
                    "The setup is not the model's own, so the reading is not judged, and the \
                     record of the model's earlier checks cannot be used. The run holds until a \
                     person acknowledges it with a reason, or stops it."
                } else {
                    "The setup is not the model's own, so the reading is not judged, and an \
                     earlier hold is still open. The run holds until a person acknowledges it \
                     with a reason, or stops it."
                },
            ),
            Verdict::ComparedOnly if awaits_person => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "The setup is not the model's own, so the reading is not judged, but it is not \
                 one to go on with unseen. The run holds until a person acknowledges it with a \
                 reason, or stops it.",
            ),
            Verdict::Current if awaits_person => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                if no_ledger {
                    "The response reads as the model does, but the record of the model's earlier \
                     checks cannot be used. The run holds until a person acknowledges it with a \
                     reason, or stops it."
                } else {
                    "The response reads as the model does, but an earlier hold is still open. The \
                     run holds until a person acknowledges it with a reason, or stops it."
                },
            ),
            Verdict::Drifted if awaits_person && as_the_model => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "What could be judged reads as the model does, but not every gauge could be. The \
                 run holds until a person acknowledges it with a reason, or stops it.",
            ),
            Verdict::Drifted if awaits_person => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "The response has drifted from the model. The run holds until a person \
                 acknowledges it with a reason, or stops it.",
            ),
            Verdict::Current if asked == Mode::StartAtLevel => (
                CheckKind::BeforeTest,
                ActionKind::ModelUsed,
                "The model still describes the test article. It is held, and the start-up is \
                 shortened.",
            ),
            Verdict::Current => (
                CheckKind::BeforeTest,
                ActionKind::ModelUsed,
                "The model still describes the test article. It is held, and the setup's own \
                 schedule is kept.",
            ),
            Verdict::Drifted if as_the_model => (
                CheckKind::BeforeTest,
                ActionKind::LadderRun,
                "What could be judged reads as the model does, but not every gauge could be. The \
                 model is held, and the setup's own schedule is kept.",
            ),
            Verdict::Drifted => (
                CheckKind::BeforeTest,
                ActionKind::LadderRun,
                "The response has drifted from the model. The model is held, and the setup's own \
                 schedule is kept.",
            ),
            Verdict::ComparedOnly => (
                CheckKind::BeforeTest,
                ActionKind::LadderRun,
                "The setup is not the model's own, so the reading is not judged. The model is \
                 held, and the setup's own schedule is kept.",
            ),
            Verdict::Changed => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "The response has changed from the model. The run holds until a person \
                 acknowledges it with a reason, or stops it.",
            ),
            Verdict::NotJudgedSetup if ended_early => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "A response read far over what the model predicts, so the burst was ended early \
                 and nothing was judged. A person must look at the setup. The run holds until a \
                 person acknowledges it with a reason, or stops it.",
            ),
            Verdict::NotJudgedSetup => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "The check points at the setup and not at the test article. Correct it and check \
                 again, or stop the run.",
            ),
            Verdict::NotJudgedBurst if again => (
                CheckKind::BeforeTest,
                ActionKind::BurstRepeated,
                "The burst could not be judged, so it is played once more.",
            ),
            Verdict::NotJudgedBurst => (
                CheckKind::BeforeTest,
                ActionKind::StoppedForPerson,
                "The burst could not be judged. Look at the setup and check again, or stop the run.",
            ),
        };
        let mut message = message.to_owned();
        match (verdict, failed) {
            _ if ended_early => {}
            (Verdict::NotJudgedBurst, why) => {
                let why = why.unwrap_or_else(|| "the burst was too short or too noisy".into());
                reasons = vec![("burst_not_judged", why)];
            }
            (Verdict::NotJudgedSetup, ..) if reasons.iter().all(|r| r.0 != "common_gain") => {
                reasons.push(("setup_fault", "a gauge could not be used".into()));
            }
            _ => {}
        }
        if let Some(names) = loaded.not_judged_gauges(&judged) {
            message = format!("{message} Too few lines could be judged at {names}.");
        }
        if !reasons.is_empty() {
            let words: Vec<&str> = reasons.iter().map(|r| r.1.as_str()).collect();
            message = format!("{message} Here, {}.", words.join(", and "));
        }
        let holds = action == ActionKind::StoppedForPerson;
        if let Some(words) = would_read.as_ref().filter(|_| awaits_person) {
            message = format!("{message} {}{}.", words[..1].to_uppercase(), &words[1..]);
        }
        let spent = holds && !awaits_person && left == 0;
        if ended_early && awaits_person {
            message = match left {
                0 => format!(
                    "{message} No check burst is left in this run, so after that the run \
                     identifies in its own way, and the model is only compared."
                ),
                _ => format!("{message} After that the check can be played again."),
            };
        }
        if spent {
            message = format!(
                "{message} No check burst is left in this run. A person may let the run identify \
                 in its own way, with a reason; the model is then only compared."
            );
        }
        let because: Vec<&'static str> = reasons.iter().map(|r| r.0).collect();
        let held_for = message.clone();
        // The ledger says why a run held in the entry itself.
        let action = Action {
            note: holds.then(|| {
                let words: Vec<&str> = reasons.iter().map(|r| r.1.as_str()).collect();
                let why = words.join(", and ");
                match would_read.filter(|_| awaits_person) {
                    Some(would) => format!("{why}; {would}"),
                    None => why,
                }
            }),
            ..model::action(action)
        };
        let kept = self.write_check(
            &loaded, kind, &exposure, judged, action, ask.repeat, message,
        );
        let recorded = kept.as_ref().is_some_and(model::Kept::anywhere);
        let in_ledger = kept.as_ref().is_some_and(|k| k.ledger.is_ok());
        let opens = kept.as_ref().is_some_and(|k| k.register.is_some());
        let hold = holds.then(|| {
            let words = match recorded {
                true if in_ledger => held_for,
                true => format!(
                    "{held_for} The model's ledger could not take the hold, so the service's own \
                     register of holds keeps it."
                ),
                false if no_ledger => format!(
                    "{held_for} The hold could not be recorded; a person's acknowledgment starts \
                     a new ledger."
                ),
                false if opens => format!(
                    "{held_for} The hold could not be recorded, in the model's ledger or in the \
                     service's register of holds, and nothing starts from a stored model until it \
                     can be."
                ),
                false => format!("{held_for} This could not be recorded in the model's ledger."),
            };
            (because, words, recorded)
        });
        if ask.after {
            self.finish_from_service();
            return;
        }
        let Some(m) = self.model.as_mut() else {
            return;
        };
        m.hold = hold;
        match (verdict, burst) {
            (_, Some(b)) if awaits_person => {
                m.waiting = Some("acknowledge");
                m.changed = Some(b);
            }
            (_, None) if awaits_person => {
                m.waiting = Some("acknowledge");
                m.changed = None;
            }
            (Verdict::Current, Some(b)) => {
                self.hold_model(&b);
            }
            (Verdict::Drifted, Some(b)) => {
                let why = if as_the_model {
                    "a gauge could not be judged"
                } else {
                    "the check read drifted"
                };
                m.force(Mode::Step, why);
                self.hold_model(&b);
            }
            (Verdict::ComparedOnly, Some(b)) => {
                m.force(Mode::Step, "the setup is not the model's own");
                self.hold_model(&b);
            }
            _ if again => {
                let r = self.begin_burst(BurstAsk {
                    repeat: true,
                    ..ask
                });
                if let Err(e) = r {
                    self.shared
                        .log_line("model", format!("no second burst: {}", e.message));
                }
            }
            _ => {
                m.waiting = Some(if spent { "identify" } else { "check" });
                m.changed = None;
            }
        }
    }

    /// Keep a check: in the model's ledger, the run's record and the status. Nothing
    /// is being driven when it is called, so the ledger's file is written here; when
    /// it cannot be, the run says so. Answers where it was kept.
    #[allow(clippy::too_many_arguments)]
    fn write_check(
        &mut self,
        loaded: &LoadedModel,
        kind: CheckKind,
        exposure: &model::Exposure,
        judged: Judged,
        action: Action,
        repeat: bool,
        message: String,
    ) -> Option<model::Kept> {
        let run = lock(&self.shared.armed).clone()?;
        let entry = loaded.entry(kind, &run, exposure, judged.judgment, action);
        let band_lines = self.svc.as_ref().map_or(0, |s| s.band().1 - s.band().0);
        let result = model::CheckResult {
            entry,
            lines: judged.lines,
            by_gauge: judged.gauges,
            band_lines,
            repeat,
            message,
            would_read: judged.would_read,
            gauges: loaded.test_gauges(),
            response_rms: exposure.response_rms.clone(),
        };
        let mut shown = result.json();
        let kept = model::record(loaded, &result.entry);
        shown["ledger_seq"] = json!(kept.ledger.as_ref().ok().map(|(seq, _)| seq));
        let fault = match &kept.ledger {
            Ok((_, None)) => None,
            Ok((_, Some(e))) => Some(format!(
                "The model's folder could not be marked as checked, so a ledger that is lost \
                 would not be missed: {e}"
            )),
            Err(e) => Some(format!("The model's ledger was not written: {e}")),
        };
        let unregistered = match &kept.register {
            Some(Err(e)) => Some(format!(
                "The service's register of holds was not written: {e}"
            )),
            _ => None,
        };
        self.faults
            .extend(fault.into_iter().chain(unregistered).map(|message| Fault {
                kind: "records",
                message,
            }));
        self.shared.log_line_data(
            "model",
            format!("model check: {}", result.message),
            Some(shown.clone()),
        );
        if let Some(m) = self.model.as_mut() {
            m.checks.push(shown);
            m.last = Some(result);
        }
        Some(kept)
    }

    /// The run's own name, as its record and a ledger have it.
    fn run_uid(&self) -> String {
        let armed = lock(&self.shared.armed);
        armed
            .as_ref()
            .map_or_else(String::new, |r| r.run_uid.clone())
    }

    /// Take the model in place of an identification and hold it, by what the burst
    /// measured of this setup. Whether the run took it; one that did not has ended.
    fn hold_model(&mut self, burst: &CheckBurst) -> bool {
        let Some(m) = self.model.as_mut() else {
            return false;
        };
        m.waiting = None;
        m.hold = None;
        m.changed = None;
        let (loaded, at_level) = (m.loaded.clone(), m.in_force == Mode::StartAtLevel);
        let r = self.call(|s| {
            s.adopt_model(loaded.frf.clone(), Some(&loaded.coherence), burst)?;
            if at_level {
                s.start_at_level()?;
            }
            Ok(())
        });
        match r {
            Ok(Some(Ok(()))) => {
                loaded.went_on();
                true
            }
            Ok(Some(Err(e))) => {
                self.after_error(e);
                false
            }
            _ => false,
        }
    }

    /// A person lets a run whose bursts are spent identify in its own way. The model is
    /// only compared with that identification, so the ledger has nobody accept it and an
    /// earlier hold stays open.
    fn identify_instead(
        &mut self,
        reason: &str,
        by: &str,
        recorded_in: Vec<PathBuf>,
    ) -> Result<(), MethodError> {
        let Some(m) = self.model.as_mut() else {
            return Err(MethodError::internal("no model to set aside"));
        };
        m.waiting = None;
        m.hold = None;
        m.changed = None;
        m.force(
            Mode::Compare,
            "no check could be judged, and a person let the run identify in its own way",
        );
        m.acknowledged = Some(json!({"by": by, "reason": reason, "recorded_in": recorded_in}));
        self.shared.log_line_data(
            "model",
            format!("{by} let the run identify in its own way: {reason}"),
            Some(json!({"action": "identify_instead", "by": by, "reason": reason})),
        );
        Ok(())
    }

    /// Whether the run holds for a person after a reading that leaves it nothing of the model to
    /// go on with: a burst that was ended early, or a comparison with its own identification.
    fn model_waits_unused(&self) -> bool {
        let Some(m) = self.model.as_ref() else {
            return false;
        };
        m.waiting == Some("acknowledge")
            && m.changed.is_none()
            && (self.svc_state() == Some(MimoState::SysId) || self.comparison_waits())
    }

    /// A person answers such a hold. The model is not taken, so the ledger has nobody accept it;
    /// the service's register has the answer.
    fn acknowledge_unused(&mut self, reason: &str, by: &str) -> Result<(), MethodError> {
        let run_uid = self.run_uid();
        let compared = self.comparison_waits();
        let Some(m) = self.model.as_mut() else {
            return Err(MethodError::internal("no model to answer for"));
        };
        let kept_in = m.loaded.answered(by, reason, &run_uid)?.paths();
        if !compared && m.bursts_left() == 0 {
            return self.identify_instead(reason, by, kept_in);
        }
        m.waiting = (!compared).then_some("check");
        m.hold = None;
        m.acknowledged = Some(json!({"by": by, "reason": reason, "recorded_in": kept_in}));
        // The answer is for every hold on the setup, the one a run that identifies speaks of too.
        self.setup_hold = None;
        self.shared.log_line_data(
            "model",
            format!("{by} answered the hold of the check: {reason}"),
            Some(json!({"action": "acknowledge", "by": by, "reason": reason})),
        );
        Ok(())
    }

    /// A person lets a run use its loaded identification set past a hold on the setup.
    fn acknowledge_setup(&mut self, reason: &str, by: &str) -> Result<(), MethodError> {
        let run_uid = self.run_uid();
        let Some(h) = self.setup_hold.as_mut() else {
            return Err(MethodError::internal("no hold on the setup"));
        };
        h.answered(by, reason, &run_uid)?;
        self.shared.log_line_data(
            "model",
            format!("{by} went on past a hold on this setup: {reason}"),
            Some(json!({"action": "acknowledge", "by": by, "reason": reason, "hold": h.json()})),
        );
        Ok(())
    }

    fn acknowledge_cmd(&mut self, reason: &str, by: &str) -> Result<(), MethodError> {
        if self.setup_waits() {
            return self.acknowledge_setup(reason, by);
        }
        let phase = self.review_phase();
        if self.model.as_ref().is_some_and(|m| m.burst.is_some()) {
            return Err(refused(
                "check_playing",
                "A check burst is playing, so there is no reading to acknowledge yet.",
            ));
        }
        let holding = self.svc_state() == Some(MimoState::SysId);
        if let Some(m) = self.model.as_mut() {
            if holding && m.waiting == Some("identify") {
                return self.identify_instead(reason, by, Vec::new());
            }
        }
        if self.model_waits_unused() {
            return self.acknowledge_unused(reason, by);
        }
        let awaited = self
            .model
            .as_ref()
            .filter(|m| holding && m.waiting == Some("acknowledge") && m.changed.is_some());
        let no_ledger = awaited.is_some_and(|m| {
            let because = m.hold.as_ref().map(|h| &h.0);
            because.is_some_and(|b| b.contains(&"ledger_unusable"))
        });
        // A word that is not kept is not taken, so the register has it before the run goes on.
        let before = match awaited {
            Some(m) => Some(m.loaded.answered(by, reason, &self.run_uid())?),
            None => None,
        };
        let taken = self
            .model
            .as_mut()
            .filter(|m| holding && m.waiting == Some("acknowledge"))
            .and_then(|m| Some((m.loaded.clone(), m.last.clone()?, m.changed.take()?)));
        let Some((loaded, last, burst)) = taken else {
            return Err(if phase == "model_check" {
                refused(
                    "wrong_state",
                    "Only a reading that waits for a person is acknowledged; this check is played \
                     again, or the run is stopped.",
                )
            } else {
                wrong_state("Acknowledging a check", phase)
            });
        };
        if let Some(m) = self.model.as_mut() {
            m.force(Mode::Step, "a person acknowledged the check's reading");
        }
        // The ledger and the run say accepted only once the run has taken the model.
        if !self.hold_model(&burst) {
            if let Some(Err(e)) = before.as_ref().map(Holds::put_back) {
                self.faults.push(Fault {
                    kind: "records",
                    message: format!("The service's register of holds was not written: {e}"),
                });
            }
            if self.svc_state().is_some_and(|s| s.is_terminal()) {
                self.finish_from_service();
            }
            return Err(refused(
                "wrong_state",
                "The run ended before it took the model, so nothing was acknowledged.",
            ));
        }
        if let Some(m) = self.model.as_mut() {
            m.acknowledged = Some(json!({"by": by, "reason": reason, "recorded_in": []}));
        }
        let judged = Judged {
            judgment: last.entry.judgment(),
            lines: last.lines,
            gauges: last.by_gauge,
            would_read: last.would_read,
        };
        // Only a person who was told that the ledger cannot be used starts a new one.
        let aside = match no_ledger {
            true => model::set_aside(&loaded.request.path, &loaded.content_hash),
            false => Ok(None),
        };
        let lost = before.as_ref().and_then(|r| r.lost());
        let note = match aside {
            Ok(None) => lost.map_or_else(|| reason.to_owned(), |why| format!("{reason} ({why})")),
            Ok(Some((why, kept))) => {
                let kept =
                    kept.map_or_else(String::new, |p| format!(" It is kept as {}.", p.display()));
                format!(
                    "{reason} (The model's earlier history could not be read, and a new ledger \
                     starts here. {why}{kept})"
                )
            }
            Err(e) => {
                self.faults.push(Fault {
                    kind: "records",
                    message: format!("The model's ledger could not be set aside: {e}"),
                });
                reason.to_owned()
            }
        };
        let action = Action {
            person: Some(by.to_owned()),
            note: Some(note),
            ..model::action(ActionKind::AcceptedByPerson)
        };
        // Nothing was driven for this entry: the burst's own holds its exposure.
        let exposure = model::Exposure {
            response_rms: last.response_rms,
            drive_rms: burst.drive_rms.clone(),
            seconds: 0.0,
        };
        let mut kept_in = before.map_or(Vec::new(), |r| r.paths());
        // Not in a ledger that is still not to be used: the next run holds for it again.
        let kept = self.write_check(
            &loaded,
            CheckKind::BeforeTest,
            &exposure,
            judged,
            action,
            false,
            format!("{by} went on after this reading: {reason}"),
        );
        if kept.is_some_and(|k| k.ledger.is_ok()) {
            kept_in.insert(0, model::ledger_path(&loaded.request.path));
        }
        if let Some(a) = self.model.as_mut().and_then(|m| m.acknowledged.as_mut()) {
            a["recorded_in"] = json!(kept_in);
        }
        if self.svc_state().is_some_and(|s| s.is_terminal()) {
            self.finish_from_service();
        }
        Ok(())
    }

    /// In a run that uses nothing of the model, compare the identification it just
    /// measured with the model, once.
    fn compare_identification(&mut self) {
        let Some(m) = self.model.as_mut() else {
            return;
        };
        if m.in_force != Mode::Compare || m.compared {
            return;
        }
        let loaded = m.loaded.clone();
        let Some(svc) = self.svc.as_ref() else {
            return;
        };
        let Some(set) = svc.identification().cloned() else {
            return;
        };
        m.compared = true;
        let (band, df) = (svc.band(), svc.df_hz());
        let judged = Measured::from_identification(&set, &self.setup, band, df)
            .map_err(|e| e.message)
            .and_then(|m| Ok((loaded.judge(&self.setup, &m)?, m.response_rms)));
        // A person who let the run identify after its checks has looked at the setup already.
        let reasons = match &judged {
            Ok((j, _)) if loaded.request.mode == Mode::Compare => loaded.compare_reasons(j),
            _ => Vec::new(),
        };
        let (judged, response_rms, mut message) = match judged {
            Ok((j, rms)) => (
                j,
                rms,
                "The test's own identification was compared with the model. Nothing of the model \
                 is used."
                    .to_owned(),
            ),
            Err(e) => {
                let mut j = loaded.not_judged();
                j.verdict = Verdict::NotJudgedBurst;
                (
                    j.into(),
                    Vec::new(),
                    format!("The test's own identification could not be compared: {e}."),
                )
            }
        };
        let exposure = model::Exposure {
            seconds: 0.0,
            drive_rms: set.drive_vrms.clone(),
            response_rms,
        };
        let words: Vec<&str> = reasons.iter().map(|r| r.1.as_str()).collect();
        let why = words.join(", and ");
        let mut action = model::action(ActionKind::Recorded);
        if !reasons.is_empty() {
            message = format!(
                "{message} The change is at a gauge or its row in the channel table, and this \
                 identification was measured through it. The run holds until a person acknowledges \
                 it with a reason, or stops it. Here, {why}."
            );
            action = Action {
                note: Some(why),
                ..model::action(ActionKind::StoppedForPerson)
            };
        }
        let held_for = message.clone();
        let kept = self.write_check(
            &loaded,
            CheckKind::BeforeTest,
            &exposure,
            judged,
            action,
            false,
            message,
        );
        if reasons.is_empty() {
            return;
        }
        if let Some(m) = self.model.as_mut() {
            let because = reasons.iter().map(|r| r.0).collect();
            let recorded = kept.as_ref().is_some_and(model::Kept::anywhere);
            m.waiting = Some("acknowledge");
            m.hold = Some((because, held_for, recorded));
        }
    }

    /// Follow a start at level: its comparisons, and the setup's own schedule once
    /// one of them failed.
    fn follow_start(&mut self) {
        let (Some(m), Some(svc)) = (self.model.as_mut(), self.svc.as_ref()) else {
            return;
        };
        let made = svc.start_checks();
        if made.len() == m.starts.len() {
            return;
        }
        m.starts = made
            .iter()
            .map(|c| json!({"level_db": c.level_db, "lines_out": c.lines_out, "passed": c.passed}))
            .collect();
        if !svc.starts_at_level() {
            m.force(
                Mode::Step,
                "the response on the way up was not what the model predicts",
            );
        }
        let last = m.starts.last().cloned();
        self.shared.record_entry(
            "model",
            "the response was compared with the model's prediction on the way to full level".into(),
            last,
        );
    }

    fn review_phase(&self) -> &'static str {
        self.publish_state().1
    }

    fn proceed_cmd(&mut self) -> Result<(), MethodError> {
        self.past_holds()?;
        match self.svc_state() {
            Some(MimoState::Predict) => {}
            Some(MimoState::Gate) => {
                return Err(refused(
                    "gate_failed",
                    "Identification failed a gate, so the run holds; override with your reason \
                     to engage anyway, or stop and correct the setup.",
                ))
            }
            _ => return Err(wrong_state("Proceeding", self.review_phase())),
        }
        if self.prediction_breach() {
            return Err(refused(
                "prediction_exceeded",
                "The prediction puts a drive over its ceiling, so the run holds; change the law \
                 or its parameters, or override with your reason (the ceilings still hold the \
                 drive).",
            ));
        }
        self.engage()
    }

    fn engage(&mut self) -> Result<(), MethodError> {
        match self.call(|s| s.proceed()) {
            Ok(Some(Ok(()))) => Ok(()),
            Ok(Some(Err(e))) => Err(refused(
                "wrong_state",
                format!("The run did not engage: {e}."),
            )),
            _ => Err(MethodError::internal("the run failed while engaging")),
        }
    }

    fn override_cmd(
        &mut self,
        ack: &str,
        by: &str,
        reason: Option<OverrideReason>,
    ) -> Result<(), MethodError> {
        self.past_holds()?;
        let st = self.svc_state();
        let gate_failed = st == Some(MimoState::Gate) && !self.gate_passed();
        let breach = st == Some(MimoState::Predict) && self.prediction_breach();
        let holds = if gate_failed {
            Some(OverrideReason::Gate)
        } else if breach {
            Some(OverrideReason::Prediction)
        } else {
            None
        };
        let Some(holds) = holds else {
            return match st {
                Some(MimoState::Predict) | Some(MimoState::Gate) => Err(refused(
                    "override_not_needed",
                    "Identification passed its gates and the prediction is within every \
                     ceiling; proceed instead.",
                )),
                _ => Err(wrong_state("Overriding", self.review_phase())),
            };
        };
        if let Some(r) = reason {
            if r != holds {
                let what = match holds {
                    OverrideReason::Gate => "a failed identification gate",
                    OverrideReason::Prediction => "a prediction over a drive ceiling",
                };
                return Err(refused(
                    "override_not_needed",
                    format!(
                        "The run holds for {what}, not for what this override names; read the \
                         Predict page and acknowledge what holds the run (reason \"{}\").",
                        holds.name()
                    ),
                ));
            }
        }
        let ack2 = ack.to_owned();
        let r = self.call(move |s| -> Result<(), MimoError> {
            s.override_with(&ack2)?;
            match holds {
                // Past the gate to the prediction; it engages only when the
                // prediction is within every ceiling.
                OverrideReason::Gate => {
                    s.proceed()?;
                    if s.state() == MimoState::Predict
                        && s.prediction().is_some_and(|p| p.breaches.is_empty())
                    {
                        s.proceed()?;
                    }
                }
                OverrideReason::Prediction => s.proceed()?,
            }
            Ok(())
        });
        self.override_ack.push(OverrideAck {
            by: by.to_owned(),
            text: ack.to_owned(),
            reason: holds,
        });
        self.shared.log_line_data(
            "override",
            format!("override ({}) by {by}: {ack}", holds.name()),
            Some(json!({"what": holds.name(), "acknowledgement": ack, "by": by})),
        );
        match r {
            Ok(Some(Ok(()))) => Ok(()),
            Ok(Some(Err(e))) => Err(refused(
                "gate_failed",
                format!("The run did not go on after the override: {e}."),
            )),
            _ => Err(MethodError::internal("the run failed while engaging")),
        }
    }

    /// The setup's control positions, in order, that the run controls now.
    fn kept_positions(&self) -> Vec<usize> {
        self.kept
            .clone()
            .unwrap_or_else(|| (0..self.setup.controlled()).collect())
    }

    /// The setup's positions excluded at the gate.
    fn excluded_positions(&self) -> Vec<usize> {
        let kept = self.kept_positions();
        (0..self.setup.controlled())
            .filter(|i| !kept.contains(i))
            .collect()
    }

    /// A per-control list of the run's, laid out on the setup's positions: an
    /// excluded control's entry is NaN (null on the wire).
    fn on_setup_positions(&self, v: &[f64]) -> Vec<f64> {
        let Some(kept) = self.kept.as_ref() else {
            return v.to_vec();
        };
        let mut out = vec![f64::NAN; self.setup.controlled()];
        for (k, &i) in kept.iter().enumerate() {
            if let (Some(o), Some(x)) = (out.get_mut(i), v.get(k)) {
                *o = *x;
            }
        }
        out
    }

    fn exclude_cmd(&mut self, positions: &[usize], ack: &str, by: &str) -> Result<(), MethodError> {
        self.past_holds()?;
        let st = self.svc_state();
        if st != Some(MimoState::Gate) || self.gate_passed() {
            return Err(refused(
                "wrong_state",
                "A control is excluded when identification has failed a gate and the run holds \
                 for it; it is not offered now.",
            ));
        }
        let n = self.setup.controlled();
        if let Some(bad) = positions.iter().find(|&&i| i >= n) {
            return Err(MethodError::bad_params(
                "controls",
                format!("there is no control at position {bad}; the setup has {n} controls"),
            ));
        }
        let kept = self.kept_positions();
        let mut svc_pos = Vec::new();
        for &i in positions {
            match kept.iter().position(|&k| k == i) {
                Some(k) => svc_pos.push(k),
                None => {
                    return Err(MethodError::bad_params(
                        "controls",
                        format!("the control at position {i} is already excluded"),
                    ))
                }
            }
        }
        let ack2 = ack.to_owned();
        match self.call(move |s| s.exclude_controls(&svc_pos, &ack2)) {
            Ok(Some(Ok(()))) => {}
            Ok(Some(Err(e))) => {
                return Err(refused(
                    "wrong_state",
                    format!("The control was not excluded: {e}."),
                ))
            }
            _ => return Err(MethodError::internal("the run failed while excluding")),
        }
        let keep: Vec<usize> = kept
            .into_iter()
            .filter(|i| !positions.contains(i))
            .collect();
        self.kept = Some(keep);
        let labels = self.setup.controlled_labels();
        let names: Vec<String> = positions
            .iter()
            .map(|&i| {
                labels
                    .get(i)
                    .cloned()
                    .unwrap_or_else(|| format!("control {i}"))
            })
            .collect();
        self.shared.log_line_data(
            "override",
            format!("excluded at the gate by {by}: {} ({ack})", names.join(", ")),
            Some(
                json!({"what": "exclude", "controls": names, "acknowledgement": ack,
                        "by": by}),
            ),
        );
        self.record_tick();
        self.record_reduced_reference();
        Ok(())
    }

    fn gate_passed(&self) -> bool {
        self.svc
            .as_ref()
            .and_then(|s| s.gate())
            .is_some_and(|g| g.passed)
    }

    fn iterate_cmd(
        &mut self,
        law: Option<(LawRef, Map<String, Value>)>,
    ) -> Result<Prediction, MethodError> {
        if self.svc_state() != Some(MimoState::Predict) {
            return Err(wrong_state("A new prediction", self.review_phase()));
        }
        let r = match law {
            Some((lr, params)) => {
                let (choice, factory, law_file) =
                    resolve_law(&lr.id, &params, self.setup.controlled(), &self.opts)
                        .map_err(|e| MethodError::bad_params("law", e))?;
                let r = self.call(move |s| {
                    s.set_law_file(law_file);
                    s.change_law(choice, factory)
                });
                if matches!(r, Ok(Some(Ok(())))) {
                    self.law = lr;
                }
                r
            }
            None => self.call(|s| s.iterate_prediction()),
        };
        match r {
            Ok(Some(Ok(()))) => {}
            Ok(Some(Err(e))) => return Err(MethodError::bad_params("law", e.to_string())),
            _ => return Err(MethodError::internal("the run failed while predicting")),
        }
        self.prediction()
            .ok_or_else(|| MethodError::internal("the run made no prediction"))
    }

    fn load_cmd(&mut self, dir: &Path) -> Result<(), MethodError> {
        if self.svc_state() != Some(MimoState::NoiseFloor) {
            return Err(refused(
                "wrong_state",
                "An identification set is loaded right after the run starts, before the noise \
                 floor is measured; start the run and load it then.",
            ));
        }
        let set = hertzforge_mimo_random::records::read_identification(dir).map_err(|e| {
            MethodError::bad_params(
                "path",
                format!("{e}; choose a run folder that holds an identification set"),
            )
        })?;
        match self.call(move |s| s.load_identification(set)) {
            Ok(Some(Ok(()))) => {
                self.shared.log_line(
                    "operator",
                    format!("identification loaded from {}", dir.display()),
                );
                Ok(())
            }
            Ok(Some(Err(e))) => Err(refused(
                "identification_mismatch",
                format!("The identification set was not loaded: {e}."),
            )),
            _ => Err(MethodError::internal("the run failed while loading")),
        }
    }

    fn prediction(&self) -> Option<Prediction> {
        let p = self.svc.as_ref()?.prediction()?;
        Some(Prediction {
            iteration: p.iterations + 1,
            law: self.law.clone(),
            drive_rms_v: p.drive_rms.clone(),
            ceiling_vrms: p.ceilings.clone(),
            error_db: self.on_setup_positions(&p.error_db),
            has_achievable: p.has_achievable,
            unreachable_db: self.on_setup_positions(&p.unreachable_db),
            drive_accel: p.drive_accel_rms.clone(),
            accel_control: {
                let kept = self.kept_positions();
                p.accel_control
                    .iter()
                    .map(|&i| kept.get(i).copied().unwrap_or(i))
                    .collect()
            },
            feasibility: p
                .feasibility
                .iter()
                .map(|r| DriveVerdict {
                    verdict: verdict_name(&r.verdict),
                    message: r.detail.clone(),
                })
                .collect(),
        })
    }

    fn gates(&self) -> Option<Gates> {
        let g = self.svc.as_ref()?.gate()?;
        let coherence_min = g
            .coherence
            .iter()
            .cloned()
            .fold(f64::INFINITY, f64::min)
            .clamp(0.0, 1.0);
        let condition_max = if g.worst_condition.is_finite() {
            g.worst_condition.max(1.0)
        } else {
            f64::MAX
        };
        Some(Gates {
            coherence_min,
            coherence_floor: g.coherence_threshold,
            condition_max,
            condition_limit: g.condition_threshold.max(1.0),
            coherence: self.on_setup_positions(&g.coherence),
        })
    }

    /// The wire state and phase of the service's state.
    fn publish_state(&self) -> (State, &'static str) {
        let Some(svc) = self.svc.as_ref() else {
            return if self.ended {
                (State::Finished, "stopped")
            } else {
                (State::Configured, "idle")
            };
        };
        match svc.state() {
            MimoState::Idle | MimoState::Feasibility => (State::Armed, "armed"),
            MimoState::NoiseFloor => (State::Running, "sysid_noise"),
            MimoState::SysId => match &self.model {
                Some(m) if m.burst.is_some() => (State::Running, "check_burst"),
                Some(m) if !m.plays() => (State::Review, "model_check"),
                _ => (State::Running, "sysid"),
            },
            MimoState::Gate | MimoState::Predict if self.setup_waits() => {
                (State::Review, "earlier_hold")
            }
            MimoState::Gate | MimoState::Predict if self.comparison_waits() => {
                (State::Review, "model_check")
            }
            MimoState::Gate => {
                if svc.gate().is_some_and(|g| g.passed) {
                    (State::Running, "sysid")
                } else {
                    (State::Review, "gate_failed")
                }
            }
            MimoState::Predict => {
                if self.prediction_breach() {
                    (State::Review, "prediction_exceeded")
                } else if self.review {
                    (State::Review, "awaiting_review")
                } else {
                    (State::Running, "sysid")
                }
            }
            MimoState::Engaged => {
                if svc.stopping() {
                    (State::Stopping, "ramping_down")
                } else {
                    (State::Running, "engaged")
                }
            }
            MimoState::FullLevel => {
                if svc.stopping() {
                    (State::Stopping, "ramping_down")
                } else {
                    (State::Running, "full_level")
                }
            }
            MimoState::Stopped if self.model.as_ref().is_some_and(|m| m.burst.is_some()) => {
                (State::Stopping, "check_burst")
            }
            MimoState::Stopped => (State::Stopping, "ramping_down"),
            MimoState::Aborted => (State::Stopping, "ramping_down"),
        }
    }

    fn publish(&mut self) {
        self.follow_start();
        let mut p = lock(&self.shared.published);
        if self.ended {
            if let Some(r) = self.report.clone() {
                p.report = Some(r);
            }
            p.status.law = self.law.clone();
            p.status.override_ack = self.override_ack.clone();
            p.status.faults = self.faults.clone();
            return;
        }
        let Some(svc) = self.svc.as_ref() else {
            p.status.law = self.law.clone();
            return;
        };
        let (state, phase) = self.publish_state();
        let caps = svc.drive_caps();
        if !caps.is_empty() {
            if self.min_cap.len() != caps.len() {
                self.min_cap = caps.clone();
            }
            for (m, c) in self.min_cap.iter_mut().zip(&caps) {
                *m = m.min(*c);
            }
        }
        let error = svc.error_db().to_vec();
        let kept = self.kept_positions();
        let alarm = error.iter().enumerate().any(|(i, e)| {
            let a = self.setup.band_of(kept.get(i).copied().unwrap_or(i)).0;
            e.is_finite() && *e > a[0].min(a[1])
        });
        let level = svc.level_db();
        let driving = matches!(svc.state(), MimoState::Engaged | MimoState::FullLevel);
        let mut faults = self.faults.clone();
        faults.extend(svc.status().faults.into_iter().map(|m| Fault {
            kind: "records",
            message: m,
        }));
        let st = MimoStatus {
            state,
            phase,
            elapsed_s: None,
            level_db: (driving && level.is_finite()).then_some(level),
            at_level_s: driving.then(|| svc.elapsed_at_level_s()),
            remaining_at_level_s: svc.remaining_at_full_level_s(),
            loop_index: svc.loop_count(),
            alarm,
            control_error_db: self.on_setup_positions(
                &error
                    .iter()
                    .map(|e| if e.is_finite() { *e } else { 0.0 })
                    .collect::<Vec<_>>(),
            ),
            gates: self.gates(),
            caps,
            drive_rms_v: svc.drive_rms().to_vec(),
            law: self.law.clone(),
            faults,
            override_ack: self.override_ack.clone(),
            prediction: self.prediction(),
            excluded: self.excluded_positions(),
            end: None,
            streaming: true,
            record: None,
            model: self.model.as_ref().map(ModelRun::json),
            setup_hold: self.setup_hold.as_ref().map(SetupHold::json),
        };
        let own = !svc.identification_loaded() && !svc.model_held() && self.kept.is_none();
        let ident = if p.ident.is_none() {
            svc.identification().cloned().map(Arc::new)
        } else {
            None
        };
        drop(p);
        let snapshot = Arc::new(svc.quantity_snapshot());
        let mut p = lock(&self.shared.published);
        // While the stop ramp runs, the readouts and plots keep the last loop at level: a
        // finished run shows what it ran, not the ramp's last frame (HMI pass, 2026-12-14: a
        // run held within 0.2 dB at full level ended reading +1.08 dB and drives at a third of
        // their level). The report already takes the last judged loop.
        let held = (phase == "ramping_down" || svc.state() == MimoState::Stopped)
            && matches!(
                p.status.phase,
                "engaged" | "full_level" | "ramping_down" | "check_burst"
            );
        let mut st = st;
        if held {
            st.control_error_db = p.status.control_error_db.clone();
            st.drive_rms_v = p.status.drive_rms_v.clone();
            st.caps = p.status.caps.clone();
            st.alarm = p.status.alarm;
        }
        p.status = st;
        if !held {
            p.snapshot = Some(snapshot);
        }
        p.kept = self.kept.clone();
        p.ident_own = own;
        if ident.is_some() {
            p.ident = ident;
        }
    }

    /// The service has ended (stopped or aborted): say how, and release the station.
    fn finish_from_service(&mut self) {
        if self.ended {
            return;
        }
        let Some(svc) = self.svc.as_ref() else {
            return;
        };
        let state = svc.state();
        let trip = svc.trip().cloned();
        let request = lock(&self.shared.end_request).clone();
        let level = svc.level_db();
        let (outcome, message, trip_json, level_db) = match (&trip, &request) {
            (Some(t), _) if matches!(t.kind, MimoTripKind::LawFault { .. }) => (
                "law_fault",
                t.kind.words(),
                Some(trip_json(t, &self.setup)),
                Some(t.at_level_db).filter(|x| x.is_finite()),
            ),
            // A stop during the check after the run ends that check, not the run,
            // which had completed.
            (None, Some(_)) if self.model.as_ref().is_some_and(|m| m.after) => (
                "completed",
                "The run completed its time at full level and stopped.".to_owned(),
                None,
                Some(0.0),
            ),
            (_, Some(r)) => (r.outcome, request_words(r), None, r.level_db),
            (Some(t), None) => match &t.kind {
                MimoTripKind::Plant { message } => (
                    "fault",
                    format!("The station faulted: {message}; the drive was taken to zero."),
                    None,
                    Some(t.at_level_db).filter(|x| x.is_finite()),
                ),
                k => (
                    "aborted",
                    k.words(),
                    Some(trip_json(t, &self.setup)),
                    Some(t.at_level_db).filter(|x| x.is_finite()),
                ),
            },
            (None, None) => {
                if state == MimoState::Aborted {
                    ("aborted", "The run was aborted.".to_owned(), None, None)
                } else {
                    (
                        "completed",
                        "The run completed its time at full level and stopped.".to_owned(),
                        None,
                        Some(0.0),
                    )
                }
            }
        };
        let _ = level;
        self.finish_now(outcome, message, trip_json.map(|t| (t, level_db)));
    }

    /// End the run now with `outcome`: the report, the final status, the station
    /// released.
    fn finish_now(
        &mut self,
        outcome: &'static str,
        message: String,
        trip: Option<(Value, Option<f64>)>,
    ) {
        if self.ended {
            return;
        }
        // The last state the service reached, published before it goes.
        if self.svc.is_some() {
            self.publish();
        }
        let elapsed = lock(&self.shared.started).map(|t| t.elapsed().as_secs_f64());
        let request_level = lock(&self.shared.end_request)
            .as_ref()
            .and_then(|r| r.level_db);
        let (trip, level) = match trip {
            Some((t, l)) => (Some(t), l),
            None => (None, request_level),
        };
        let end = End {
            outcome,
            message,
            at_s: elapsed,
            level_db: level,
            trip,
        };
        let phase = if matches!(outcome, "operator_abort" | "aborted" | "fault") {
            "aborted"
        } else {
            "stopped"
        };
        let report = self.svc.as_ref().map(|svc| {
            let snap = svc.quantity_snapshot();
            let (lo, hi) = snap.band();
            let df = snap.df_hz();
            let rms = |g: &HermitianStack, i: usize| {
                ((lo..hi).map(|l| g.get(l, i, i).re.max(0.0)).sum::<f64>() * df).sqrt()
            };
            let n = snap.reference().n();
            // What the run ended at is its last loop judged at a held level, never
            // the stop ramp's loop (read at full level from 30 dB down) or a level
            // step's: the bench's 4 by 4 loopback held every control within 0.2 dB
            // at full level and its report said 1.1 to 1.3 dB off and drives at a
            // third of their level, from the ramp-down loop (2026-12-13).
            let judged = svc.judged();
            MimoReport {
                law: self.law.clone(),
                end: Some(end.clone()),
                loops: svc.loop_count(),
                control_rms: self.on_setup_positions(
                    &(0..n)
                        .map(|i| judged.map_or(0.0, |j| rms(&j.response_full, i)))
                        .collect::<Vec<_>>(),
                ),
                reference_rms: self.on_setup_positions(
                    &(0..n).map(|i| rms(snap.reference(), i)).collect::<Vec<_>>(),
                ),
                control_error_db: self
                    .on_setup_positions(judged.map_or(&[][..], |j| j.error_db.as_slice())),
                drive_rms_v: judged.map_or_else(Vec::new, |j| j.drive_rms.clone()),
                min_cap: self.min_cap.clone(),
                gates: self.gates(),
                override_ack: self.override_ack.clone(),
            }
        });
        // What the run made last, into the record.
        self.record_tick();
        if let (Some(k), Some(svc)) = (self.keep.as_ref(), self.svc.as_ref()) {
            if !k.virtual_limits.is_empty() {
                let (name, d, arrays) = mrec::virtual_limits_result(
                    &k.virtual_limits,
                    svc.virtual_limit_trace(),
                    &self.setup.controls,
                    k.band,
                    k.df,
                );
                k.record.put_result(&name, d, arrays, None);
            }
        }
        // Release: the service (its station wrapper takes the drive to zero), then
        // the hardware lock.
        let svc = self.svc.take();
        let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(move || drop(svc)));
        self.lock = None;
        *lock(&self.shared.ramp) = None;
        self.ended = true;
        // The station is released, so its streams have every block: the record ends.
        let end_json = json!({
            "outcome": end.outcome, "message": end.message, "at_s": end.at_s,
            "level_db": end.level_db, "trip": end.trip.clone().unwrap_or(Value::Null),
        });
        self.report = report.or_else(|| {
            Some(MimoReport {
                law: self.law.clone(),
                end: Some(end.clone()),
                loops: 0,
                control_rms: Vec::new(),
                reference_rms: Vec::new(),
                control_error_db: Vec::new(),
                drive_rms_v: Vec::new(),
                min_cap: Vec::new(),
                gates: None,
                override_ack: self.override_ack.clone(),
            })
        });
        let mut p = lock(&self.shared.published);
        p.status.state = State::Finished;
        p.status.phase = phase;
        p.status.end = Some(end);
        p.status.elapsed_s = elapsed;
        if !matches!(outcome, "completed") {
            p.status.remaining_at_level_s = None;
        }
        p.report = self.report.clone();
        drop(p);
        // Only a stop, an abort or the service's own safe stop was sent by someone:
        // a completion, a protection, a law's end or a fault has no sender.
        let by = matches!(outcome, "operator_stop" | "operator_abort" | "safe_stop")
            .then(|| {
                lock(&self.shared.end_request)
                    .as_ref()
                    .map(|r| r.by.clone())
            })
            .flatten();
        self.shared.log_line_data(
            "operator",
            format!("finished: {outcome}"),
            Some(json!({"outcome": outcome, "by": by})),
        );
        let report = self.report.clone();
        self.finish_record(end_json, report.as_ref());
    }
}

/// How the operator's (or the service's) request ended the run, in words.
fn request_words(r: &EndRequest) -> String {
    match r.outcome {
        "operator_abort" => format!("Aborted by {}.", r.by),
        "safe_stop" if r.by == crate::session::LIMIT_BY => format!(
            "{}, so the service stopped the run.",
            crate::session::LIMIT_WORDS
        ),
        "safe_stop" => {
            "Nobody held control for the timeout, so the service stopped the run.".to_owned()
        }
        _ => format!("Stopped by {}.", r.by),
    }
}

/// What the arm hands the record besides the run itself.
struct ArmContext<'a> {
    ctx: &'a StartContext,
    table: &'a ChannelTable,
    class: hertzforge_module_abi::StationClass,
    sim: Option<Value>,
    provenance: &'a hertzforge_station::ProvenanceBasis,
    caps: &'a Caps,
    reference_source: &'a str,
    virtual_limits: Vec<limits::GridLimit>,
    links: (tap::TapLink, tap::TapLink),
    /// The law file, when the law is one.
    law_file: Option<PathBuf>,
}

/// The law's parameter values as the run holds them, every one in the manifest's
/// order, each `{"key","kind","value"}`.
fn law_values(svc: &MimoRandomService) -> Value {
    Value::Array(
        svc.law_choice()
            .params
            .iter()
            .map(hertzforge_mimo_random::records::param_json)
            .collect(),
    )
}

/// The report as the record's end keeps it: per controlled quantity (in the setup's
/// order) the rms, its reference's and the error; per drive the rms and the smallest
/// cap; the gates and the operator's acknowledgements.
fn report_record(r: &MimoReport) -> Value {
    json!({
        "loops": r.loops,
        "control_rms": r.control_rms,
        "reference_rms": r.reference_rms,
        "control_error_db": r.control_error_db,
        "drive_rms_v": r.drive_rms_v,
        "min_cap": r.min_cap,
        "gates": r.gates.as_ref().map(|g| json!({
            "coherence_min": g.coherence_min, "coherence_floor": g.coherence_floor,
            "condition_max": g.condition_max, "condition_limit": g.condition_limit,
            "passed": g.passed(), "coherence": g.coherence,
        })),
        "overrides": r.override_ack.iter().map(|a| json!({"by": a.by, "text": a.text, "reason": a.reason.name()})).collect::<Vec<_>>(),
    })
}

/// A trip as the protocol's `trip` object.
fn trip_json(t: &MimoTripRecord, setup: &MimoSetup) -> Value {
    let at_level_db = if t.at_level_db.is_finite() {
        t.at_level_db
    } else {
        setup.identification.level_db
    };
    let base = |kind: &str| -> Map<String, Value> {
        let mut m = Map::new();
        m.insert("kind".into(), json!(kind));
        m.insert("at_level_db".into(), json!(at_level_db));
        m.insert("at_loop".into(), json!(t.at_loop));
        m
    };
    let mut m;
    match &t.kind {
        MimoTripKind::Envelope {
            control,
            abort_lines,
            judged,
            worst_db,
            bands,
        } => {
            m = base("envelope");
            m.insert("abort_lines".into(), json!(abort_lines));
            m.insert("judged".into(), json!(judged));
            m.insert("worst_db".into(), json!(worst_db));
            m.insert("control".into(), json!(control));
            if let Some(per) = bands {
                m.insert("bands_per_octave".into(), json!(per));
            }
        }
        MimoTripKind::Limit {
            channel_index,
            over_db,
            ..
        } => {
            m = base("envelope");
            m.insert("abort_lines".into(), json!(1));
            m.insert("worst_db".into(), json!(over_db));
            m.insert("channel".into(), json!(channel_index));
        }
        MimoTripKind::VirtualLimit { label, over_db, .. } => {
            m = base("envelope");
            m.insert("abort_lines".into(), json!(1));
            m.insert("worst_db".into(), json!(over_db));
            m.insert("virtual_limit".into(), json!(label));
        }
        MimoTripKind::Kinematic {
            channel_index,
            axis,
            value,
            limit,
        } => {
            m = base("kinematic");
            let a = axis.to_ascii_lowercase();
            let axis = if a.starts_with("vel") {
                "velocity"
            } else if a.starts_with("disp") {
                "displacement"
            } else {
                "accel"
            };
            m.insert("channel".into(), json!(channel_index));
            m.insert("axis".into(), json!(axis));
            m.insert("value".into(), json!(value));
            m.insert("limit".into(), json!(limit));
        }
        MimoTripKind::DriveVrms {
            drive,
            channel_index,
            realized_vrms,
            limit_vrms,
        } => {
            m = base("drive_vrms");
            m.insert("realized_vrms".into(), json!(realized_vrms));
            m.insert("limit_vrms".into(), json!(limit_vrms));
            m.insert("drive".into(), json!(drive));
            m.insert("channel".into(), json!(channel_index));
        }
        MimoTripKind::Divergence {
            control,
            consecutive_loops,
            ..
        } => {
            m = base("divergence");
            m.insert("consecutive_loops".into(), json!(consecutive_loops));
            m.insert("divergent_bins".into(), json!(0));
            m.insert("control".into(), json!(control));
        }
        MimoTripKind::CapDivergence {
            drive,
            lines,
            consecutive_loops,
        } => {
            m = base("divergence");
            m.insert("consecutive_loops".into(), json!(consecutive_loops));
            m.insert("divergent_bins".into(), json!(lines));
            m.insert("drive".into(), json!(drive));
        }
        MimoTripKind::LawFault {
            reason,
            consecutive,
        } => {
            m = base("law_fault");
            let r = match reason {
                MimoFaultReason::Error => "error",
                MimoFaultReason::Panicked => "panicked",
                MimoFaultReason::OverBudget => "over_budget",
                MimoFaultReason::BadOutput(OutputFault::Dimensions) => "wrong_length",
                MimoFaultReason::BadOutput(OutputFault::NonFinite) => "non_finite",
                MimoFaultReason::BadOutput(OutputFault::NotPositiveSemiDefinite) => "negative",
                MimoFaultReason::BadOutput(_) => "error",
            };
            m.insert("reason".into(), json!(r));
            m.insert("consecutive".into(), json!((*consecutive).max(1)));
        }
        MimoTripKind::Plant { message } => {
            m = base("envelope");
            m.insert("abort_lines".into(), json!(0));
            m.insert("worst_db".into(), json!(0.0));
            m.insert("message".into(), json!(message));
        }
    }
    Value::Object(m)
}

#[cfg(test)]
mod tests {
    use super::*;

    /// A station that holds the drive itself, and goes on playing between two runs.
    struct LongStation(Arc<AtomicU64>);

    impl Backend for LongStation {
        fn caps(&self) -> Caps {
            Caps {
                output_buffer: Some(hertzforge_hal::OutputBufferContract {
                    min_lookahead_frames: 16_384,
                    underrun_policy: hertzforge_hal::UnderrunPolicy::RampDownThenAbort,
                }),
                ..hertzforge_hal_sim::SimConfig::default().build().caps()
            }
        }
        fn open(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn close(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn configure(
            &mut self,
            _t: &ChannelTable,
            _a: &AcquisitionConfig,
        ) -> Result<ConfiguredActual, HalError> {
            Err(HalError::NotConnected)
        }
        fn arm(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn start(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn stop(&mut self) -> Result<(), HalError> {
            self.0.fetch_add(1, Ordering::Relaxed);
            Ok(())
        }
        fn pause(&mut self) -> Result<bool, HalError> {
            Ok(true)
        }
        fn reserve_frames(&self) -> usize {
            410
        }
        fn read_input(&mut self, _o: &mut [f32]) -> Result<InputRead, HalError> {
            Ok(InputRead::NoDataYet)
        }
        fn write_drive(&mut self, _d: &[f32]) -> Result<usize, HalError> {
            Ok(0)
        }
        fn poll_status(&mut self) -> BackendStatus {
            BackendStatus::default()
        }
        fn emergency_stop(&mut self) -> Result<(), HalError> {
            self.0.fetch_add(1, Ordering::Relaxed);
            Ok(())
        }
    }

    /// What a run puts around its station says what the station does. One that forgets
    /// `pause` stops the output between two plays, and the next is heard at another delay;
    /// one that forgets `reserve_frames` has the drive held twice.
    ///
    /// RED-MUTATION: take either from any of them, and this reds with its name.
    #[test]
    fn every_wrapper_passes_on_a_pause_and_the_reserve() {
        use crate::pulse::observe::{Observed, Watch};
        use crate::random::backend::Interruptible;
        use crate::record::tap::{self, Recording};
        use std::sync::atomic::{AtomicBool, AtomicU8};
        let stops = Arc::new(AtomicU64::new(0));
        let station = || -> Box<dyn Backend> { Box::new(LongStation(stops.clone())) };
        let tap = || tap::pair(1, 1, 1).0;
        let count = || Arc::new(AtomicU64::new(0));
        let watch = |abort| Watch {
            asked: Arc::default(),
            own: Arc::default(),
            progress: Arc::default(),
            expected: count(),
            speed: 0.0,
            abort: Some(Arc::new(AtomicBool::new(abort))),
        };
        let signal = |abort| {
            Arc::new(AtomicU8::new(if abort {
                crate::random::backend::ABORT
            } else {
                0
            }))
        };
        let all: Vec<(&str, Box<dyn Backend>)> = vec![
            ("RunStation", RunStation::wrap(station(), None)),
            (
                "TimeTap",
                crate::mimo_sine::time::TimeTap::wrap(station(), Arc::default(), 1),
            ),
            (
                "Recording",
                Recording::wrap(station(), tap(), tap(), count()),
            ),
            (
                "srs",
                crate::srs::record::ShotRecording::wrap(station(), tap(), tap(), count(), count()),
            ),
            (
                "shock",
                crate::shock::record::ShotRecording::wrap(station(), tap(), tap(), count()),
            ),
            (
                "Interruptible",
                Interruptible::wrap(station(), signal(false)),
            ),
            ("Observed", Box::new(Observed::new(station(), watch(false)))),
        ];
        for (name, mut b) in all {
            assert_eq!(b.reserve_frames(), 410, "{name}");
            assert_eq!(b.held_ahead(512), 16_384 + 512 + 410, "{name}");
            assert!(b.pause().unwrap(), "{name}");
            assert_eq!(stops.load(Ordering::Relaxed), 0, "{name}");
            // The end of a run may well stop its station, and that is not the pause's.
            drop(b);
            stops.store(0, Ordering::Relaxed);
        }
        // An abort that somebody asked for is not a pause.
        let aborted: [Box<dyn Backend>; 2] = [
            Interruptible::wrap(station(), signal(true)),
            Box::new(Observed::new(station(), watch(true))),
        ];
        for (k, mut b) in aborted.into_iter().enumerate() {
            assert!(!b.pause().unwrap(), "{k}");
            assert_eq!(stops.swap(0, Ordering::Relaxed), 1, "{k}");
        }
    }

    /// A law file in the catalog's form, unchecked.
    fn imported_entry() -> CatalogEntry {
        let dir = std::env::temp_dir().join(format!("sds-gate-{}", std::process::id()));
        let cat = LawCatalog::open(&dir).unwrap();
        let mut e = cat.entry("pinv_closed").unwrap();
        e.id = "f".repeat(64);
        e.builtin = false;
        e.identity.sha256 = "f".repeat(64);
        e.check = hertzforge_random_laws::CheckStatus::Unchecked;
        e
    }

    #[test]
    fn hardware_arms_only_with_a_checked_law_and_the_simulator_with_any() {
        let e = imported_entry();
        let id = e.id.clone();
        // The simulator runs any law.
        assert!(hardware_law_gate("sim", &id, Some(&e)).is_ok());
        assert!(hardware_law_gate("sim", &id, None).is_ok());
        // Hardware refuses an unchecked law file, and one the catalog does not hold,
        // saying what to do.
        for entry in [Some(&e), None] {
            let r = hardware_law_gate("ni", &id, entry).unwrap_err();
            assert_eq!(r.reason, Some("law_not_checked"), "{r:?}");
            assert!(
                r.message.contains("run its check") || r.message.contains("check on the simulator"),
                "{}",
                r.message
            );
        }
        // A failed or unreadable check is refused too.
        let mut bad = e.clone();
        bad.check = hertzforge_random_laws::CheckStatus::Unreadable("torn".into());
        assert!(hardware_law_gate("ni", &id, Some(&bad)).is_err());
        // A built-in law is cleared for hardware.
        assert!(hardware_law_gate("ni", "pinv_closed", None).is_ok());
    }

    #[test]
    fn a_sized_table_finds_its_standard_plant() {
        assert_eq!(sim_plant_for(4, 4), Some(SimStandardPlant::Modal4x4));
        assert_eq!(sim_plant_for(12, 6), Some(SimStandardPlant::Modal12x6));
        assert_eq!(sim_plant_for(3, 2), None);
    }

    /// A reference of 24 controls on 1 Hz lines from 20 to 1000 Hz, built for a frame
    /// of 4096 points at 4096 Hz. It holds more values than a setup carries inline, so
    /// the service writes it as a reference folder; this is that folder, read back.
    fn large_reference(name: &str) -> hertzforge_reference::Reference {
        let root =
            std::env::temp_dir().join(format!("sds-file-on-frame-{}-{name}", std::process::id()));
        std::fs::create_dir_all(&root).unwrap();
        let tables: Vec<Value> = (0..24)
            .map(|k| {
                json!({"label": format!("C{k}"), "rows": [
                    {"freq_hz": 20, "psd_g2_hz": 0.01}, {"freq_hz": 1000, "psd_g2_hz": 0.01}]})
            })
            .collect();
        let params = json!({"grid": {"fs_hz": 4096, "n_pts": 4096}, "tables": tables,
                            "alarm_db": [3, 3], "abort_db": [6, 6]});
        let (v, _) =
            crate::mimo::reference::build_breakpoints(params.as_object().unwrap(), &root).unwrap();
        assert_eq!(v["reference"]["kind"], "file", "{}", v["errors"]);
        let r =
            hertzforge_reference::native::read(Path::new(v["reference"]["path"].as_str().unwrap()))
                .unwrap();
        std::fs::remove_dir_all(&root).ok();
        r
    }

    #[test]
    fn a_reference_file_that_stops_at_the_analysis_bandwidth_goes_on_the_run_grid() {
        let r = large_reference("short");
        // The file holds the lines to 4096 / 2.56 = 1600 Hz, and the run's grid goes on
        // to 2048 Hz.
        assert_eq!((r.lines(), r.band), (1601, (20, 1001)));
        let spec = file_reference_on_frame(r.clone(), 4096.0, 4096, 24).unwrap();
        assert_eq!(
            (spec.sdm.lines(), spec.sdm.n(), spec.band, spec.df_hz),
            (2049, 24, (20, 1001), 1.0)
        );
        // The lines the file holds are the file's; the lines above it are zero.
        let held = r.sdm.data().len();
        assert_eq!(&spec.sdm.data()[..held], r.sdm.data());
        assert!(spec.sdm.data()[held..]
            .iter()
            .all(|v| *v == C64::new(0.0, 0.0)));
        assert!((spec.sdm.get(500, 7, 7).re - 0.01).abs() < 1e-12);
        // So are the alarm and abort lines, with none above the file.
        let bits = |v: &[f64]| v.iter().map(|x| x.to_bits()).collect::<Vec<_>>();
        for (on_grid, in_file) in [
            (&spec.tolerances.alarm_upper, &r.tolerances.alarm_upper),
            (&spec.tolerances.alarm_lower, &r.tolerances.alarm_lower),
            (&spec.tolerances.abort_upper, &r.tolerances.abort_upper),
            (&spec.tolerances.abort_lower, &r.tolerances.abort_lower),
        ] {
            assert_eq!(on_grid.len(), 2049 * 24);
            assert_eq!(bits(&on_grid[..in_file.len()]), bits(in_file));
            assert!(on_grid[in_file.len()..].iter().all(|x| x.is_nan()));
        }
        let at = 500 * 24 + 7;
        assert!((spec.tolerances.abort_upper[at] - 0.01 * 10f64.powf(0.6)).abs() < 1e-12);
        assert!((spec.tolerances.alarm_lower[at] - 0.01 * 10f64.powf(-0.3)).abs() < 1e-12);
        // A file that holds every line of the grid is taken unchanged.
        let whole = file_reference_on_frame(r.clone(), 3200.0, 3200, 24).unwrap();
        assert_eq!(whole.sdm.data(), r.sdm.data());
        assert_eq!(
            bits(&whole.tolerances.abort_upper),
            bits(&r.tolerances.abort_upper)
        );
    }

    #[test]
    fn a_reference_file_off_the_run_grid_is_refused() {
        let r = large_reference("refused");
        // Another line spacing.
        let e = file_reference_on_frame(r.clone(), 4096.0, 2048, 24).unwrap_err();
        assert!(
            e.contains("1601 lines of 1 Hz") && e.contains("1025 lines of 2 Hz"),
            "{e}"
        );
        // The grid's spacing, with lines past the top of the grid: 1 Hz lines to 1600 Hz
        // for a run whose grid ends at 1024 Hz.
        let e = file_reference_on_frame(r.clone(), 2048.0, 2048, 24).unwrap_err();
        assert!(
            e.contains("1601 lines of 1 Hz") && e.contains("1025 lines of 1 Hz"),
            "{e}"
        );
        // Another number of controls.
        let e = file_reference_on_frame(r, 4096.0, 4096, 23).unwrap_err();
        assert!(
            e.contains("24 by 24") && e.contains("controls 23 quantities"),
            "{e}"
        );
    }

    #[test]
    fn json_parameters_take_the_kinds_the_manifest_declares() {
        let specs = builtin_mimo_manifest(BuiltinMimo::from_id("pinv_closed").unwrap())
            .law
            .params;
        let mut given = Map::new();
        given.insert("convergence".into(), json!(0.25));
        let p = params_of(&specs, &given);
        assert_eq!(p.len(), 1);
        assert_eq!(p[0].value, ParamValue::Number(0.25));
    }
}
