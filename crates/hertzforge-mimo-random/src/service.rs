//! [`MimoRandomService`]: the multiple-output Random run.
//!
//! One run, in order (design 2): feasibility, the noise floor (drives off),
//! system identification (uncorrelated random on every drive, H1, multiple
//! coherence, conditioning), the gates, the prediction (the law's seed against
//! the identification set), then the closed loop under the level schedule, and
//! a ramped stop or an immediate abort. Every transition is an event.
//!
//! Each loop (design 7.1): play the drive in force, estimate the response
//! spectral matrix and the response-to-drive cross spectrum, transform to the
//! control space and refer to full level, judge the envelope and the core's
//! divergence, call the law under its guards, check its drive, expand it through
//! the drive transformation, cap each drive's change, hold each drive's ceiling,
//! limit the limit channels, and keep the result as the drive in force. The law
//! works at full level; the core owns the level (D9).
//!
//! Reused from the single-output module unchanged: the plant loop and its arm
//! gate (`PlantLoop::open_outputs`), the level ramp (`DriveRamp`), the level
//! schedule (`LevelSchedule`), the kinematic monitor, the law clock, and the
//! generalized drive synthesizer.

use crate::config::{ConfigError, ControlSpace, FrfMode, MimoConfig, VirtualLimit};
use crate::estimate::{Estimate, SdmEstimator};
use crate::guards::{self, DriveFactors};
use crate::law::{guarded_call, Miss};
use crate::pool;
use crate::quantities::ToleranceLoop;
use crate::report::*;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::Backend;
use hertzforge_law_band_average_math::band_line_ranges;
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::config::{LevelSchedule, RunMode};
use hertzforge_random::service::engine::{
    crossfade_head, DriveFactor, DriveSynth, KinematicMonitor, LoopConfig, PlantLoop, SegmentResult,
};
use hertzforge_random::service::law::{LawClock, MonotonicClock};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_random_laws::{LawBudgets, MimoLawFactory};
use hertzforge_sdm::law::{
    DiagnosticValue, LoopSpectra, MimoControlLaw, MimoInput, MimoLoopInputs, MimoLoopOutputs,
    MimoSetup, MimoShape,
};
use hertzforge_sdm::linalg::Regularization;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use std::fmt;
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Instant;

mod burst;
mod held;
pub use burst::{burst_plan, check_times, BurstPlan};
pub use held::{
    BurstEnd, CheckBurst, StartCheck, START_AT_LEVEL_DB, START_LINES_OUT, START_LINE_DB,
};
pub use hertzforge_dsp::check_burst::{CHECK_BURST_MARGIN_DB, CHECK_BURST_S, CHECK_BURST_STEPS_DB};

/// The depth of a controlled stop's ramp-down, dB (the single-output value).
pub const STOP_RAMP_DEPTH_DB: f64 = 40.0;

/// No envelope judgement on an estimate with fewer degrees of freedom.
pub const MIN_ENVELOPE_DOF: f64 = 16.0;

/// The most frames the lag search looks back, on a station that does not hold more than a
/// segment ([`MimoRandomService::longest_lag`]).
const MAX_LAG_FRAMES: usize = 4096;

/// Why a service call could not do what was asked.
#[derive(Debug, Clone, PartialEq)]
pub enum MimoError {
    /// The configuration is not usable.
    Config(ConfigError),
    /// The call does not apply in the run's state.
    BadState(String),
    /// The plant loop could not open or faulted.
    Plant(String),
    /// The law could not be built or seeded.
    Law(String),
    /// The identification could not reach its level within the drive limits.
    IdentUnreachable(String),
    /// A gate, a feasibility verdict or a prediction holds the run until an
    /// override is acknowledged.
    Blocked(String),
    /// Records could not be written or read.
    Io(String),
}

impl fmt::Display for MimoError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            MimoError::Config(e) => write!(f, "configuration: {e}"),
            MimoError::BadState(s) => write!(f, "{s}"),
            MimoError::Plant(s) => write!(f, "station loop: {s}"),
            MimoError::Law(s) => write!(f, "control law: {s}"),
            MimoError::IdentUnreachable(s) => write!(f, "identification: {s}"),
            MimoError::Blocked(s) => write!(f, "{s}"),
            MimoError::Io(s) => write!(f, "records: {s}"),
        }
    }
}

impl std::error::Error for MimoError {}

impl From<ConfigError> for MimoError {
    fn from(e: ConfigError) -> Self {
        MimoError::Config(e)
    }
}

fn la<T>(r: Result<T, hertzforge_sdm::linalg::LinalgError>) -> Result<T, MimoError> {
    r.map_err(|e| MimoError::Law(e.to_string()))
}

/// Everything system identification measured, kept for the run and loadable into
/// a later run on the same setup.
#[derive(Debug, Clone, PartialEq)]
pub struct IdentificationSet {
    /// The setup hash: the channel roles, sensitivities, transformations and grid.
    pub setup_hash: String,
    /// Physical FRF, responses (controls then limit channels) by drives.
    pub frf: MatrixStack,
    /// Control response SDM during identification (physical controls).
    pub g_cc: HermitianStack,
    /// Response-to-drive cross spectrum during identification.
    pub g_rd: MatrixStack,
    /// Drive SDM during identification.
    pub g_dd: HermitianStack,
    /// Control response SDM with the drives off (physical controls).
    pub noise: HermitianStack,
    /// Multiple coherence of each control-space DOF, line-major.
    pub coherence: Vec<f64>,
    /// Condition number of the control-space FRF per line (NaN out of band).
    pub condition: Vec<f64>,
    /// The rms each drive played, volts.
    pub drive_vrms: Vec<f64>,
    /// The controls' level relative to the reference, dB.
    pub level_db: f64,
    pub frames: usize,
    pub steps: usize,
    /// Response-to-drive lag the estimates were aligned by, frames.
    pub lag_frames: usize,
}

/// The run's drive and estimate state between loops.
/// The noise floor and the identification as they are measured, for the screen
/// only: each running estimate is replaced segment by segment, so the plots fill
/// in while the drives play rather than after. Nothing on the drive path reads it.
#[derive(Default)]
struct LiveIdent {
    /// Each control's noise floor so far (control space, line-major `lines * n_r`).
    noise: Vec<f64>,
    /// Each control's PSD under the identification drive so far, at the level it
    /// played (control space, line-major).
    response: Vec<f64>,
    /// The FRF the law will see, its condition number and each control's multiple
    /// coherence, from the identification record so far.
    frf: Option<MatrixStack>,
    condition: Vec<f64>,
    coherence: Vec<f64>,
}

/// Where a running identification is: the level search, then the record.
struct IdentRun {
    vrms: Vec<f64>,
    /// Segments left to play before one is a response to `vrms`.
    unheard: usize,
    steps: usize,
    acc: Option<Estimate>,
    recording: bool,
}

/// The plant measured from an identification estimate.
struct PlantEstimate {
    frf: MatrixStack,
    coherence: Vec<f64>,
    frf_law: MatrixStack,
    condition: Vec<f64>,
}

struct LoopState {
    /// The accumulated estimate, at the level the run is at.
    est: Option<Estimate>,
    est_loops: u32,
    /// The drive in force, physical, at full level.
    drive_full: HermitianStack,
    /// The drive the law last proposed, in its own space, at full level.
    law_drive: HermitianStack,
    /// The control-space response at full level from the last judged loop.
    response_full: Option<HermitianStack>,
    /// Per control and line, the dB error at full level, line-major.
    error_lines: Vec<f64>,
    /// The limit the drive in force was held to on each line: a limit channel's place, then
    /// past them a virtual limit's.
    held_by: Vec<Option<usize>>,
    /// On each line held while the last judged loop played, that limit and its measured level
    /// over its ceiling, dB.
    limit_holds: Vec<Option<(usize, f64)>>,
    /// How far under each limit the prediction's drive leaves it before any limit acts, by line
    /// ([`guards::limit_margins`]).
    limit_margins: Vec<guards::Margins>,
    /// Per control, the in-band rms error, dB.
    error_db: Vec<f64>,
    /// Per control, the worst in-band line error, dB.
    worst_db: Vec<f64>,
    /// Divergence bookkeeping per control: loops without improvement and the best
    /// error seen.
    div_streak: Vec<u32>,
    div_best: Vec<f64>,
    /// Per drive and line (line-major): which of the last loops the change cap
    /// held it back in, one bit per loop, newest lowest.
    cap_hist: Vec<u32>,
    settle: u32,
    /// On a station whose lag is a segment or more: the segments left to play before one is
    /// a response to the level now, the highest level still to be heard, dB, and the segments
    /// left before one is a response to the law's last drive.
    unheard_level: usize,
    level_is_heard: bool,
    highest_unheard_db: f64,
    unheard_drive: usize,
    caps: Option<DriveFactors>,
    diagnostics: Vec<DiagnosticValue>,
    drive_rms: Vec<f64>,
    /// The last loop judged at a held level.
    judged: Option<JudgedLoop>,
    /// Each judged loop's envelope as a share of what it judged, over the run.
    tolerance: Vec<ToleranceLoop>,
}

/// A loop judged at a held level (see [`MimoRandomService::judged`]).
#[derive(Debug, Clone)]
pub struct JudgedLoop {
    /// Per control, the in-band rms error at full level, dB.
    pub error_db: Vec<f64>,
    /// Per control, the worst in-band line error, dB.
    pub worst_db: Vec<f64>,
    /// The control-space response at full level.
    pub response_full: HermitianStack,
    /// Each drive's realized rms that loop, volts.
    pub drive_rms: Vec<f64>,
    /// The level it was judged at, dB.
    pub level_db: f64,
}

/// The multiple-output Random run service.
pub struct MimoRandomService {
    cfg: MimoConfig,
    loop_cfg: LoopConfig,
    backend: Option<Box<dyn Backend>>,
    station: StationClass,
    table: ChannelTable,
    state: MimoState,
    log: MimoEventLog,
    data_root: PathBuf,

    lines: usize,
    df_hz: f64,
    band: (usize, usize),
    /// What the envelope judges at once, as half-open line ranges inside `band`:
    /// each line alone, or the bands of `protections.envelope_bands`.
    envelope_groups: Arc<Vec<(usize, usize)>>,
    n_c: usize,
    n_d: usize,
    n_l: usize,
    n_r: usize,
    n_u: usize,
    /// Interleave slot of each control, then each limit channel.
    response_slots: Vec<usize>,
    /// The reference in the control space, full level.
    reference: HermitianStack,
    /// The same reference and its tolerances, shared with display snapshots.
    reference_shared: Arc<HermitianStack>,
    tolerances_shared: Arc<hertzforge_sdm::law::Tolerances>,
    /// The reference's diagonal per line (line-major, `lines * n_r`).
    ref_diag: Vec<f64>,
    /// What the plant can reach of the reference (`P G_ref P^H`), for the core's
    /// divergence judgement; the reference itself on a square plant.
    achievable_diag: Vec<f64>,
    /// The whole achievable reference `P G_ref P^H` (full level, control space),
    /// once identification has measured `P`, when controls outnumber the law's
    /// drives.
    achievable: Option<Arc<HermitianStack>>,
    t_resp: Option<MatrixStack>,
    t_drive: Option<MatrixStack>,
    t_drive_pinv: Option<MatrixStack>,

    law_factory: Option<Arc<dyn MimoLawFactory>>,
    /// The law file behind `law_factory`, when the law is one (for the law record).
    law_file: Option<PathBuf>,
    law_clock: Arc<dyn LawClock>,
    law: Option<Box<dyn MimoControlLaw + Send>>,
    law_needs: Vec<MimoInput>,
    /// The bands the run's law declared (`MimoControlLaw::control_bands`), kept to
    /// the controlled band: the core's divergence judgement reads each control's
    /// band error over them. `None` for a law that controls every line.
    law_bands: Option<Vec<(usize, usize)>>,
    law_line: Option<LawLine>,
    law_stats: LawStats,
    law_misses: u32,
    law_stop_due: Option<MimoFaultReason>,
    law_retired: bool,
    last_miss: Option<Miss>,

    ident: Option<IdentificationSet>,
    ident_loaded: bool,
    noise: Option<HermitianStack>,
    noise_acc: Option<Estimate>,
    /// Each response's rms over the band with the drives off, its own units: the controls,
    /// then the limit channels. Measured with `noise`.
    noise_rms: Vec<f64>,
    ident_run: Option<IdentRun>,
    live: LiveIdent,
    /// Physical FRF of the controls and of the limit channels.
    frf_c: Option<MatrixStack>,
    frf_l: Option<MatrixStack>,
    /// The virtual limits' rows (one per limit, by the controls), empty with none.
    virtual_rows: Option<MatrixStack>,
    virtual_trace: VirtualLimitTrace,
    /// The identification's FRF in the law's space (control space by law drives). A
    /// law that updates it during the run starts from this one and keeps its own.
    frf_law: Option<MatrixStack>,
    coherence: Vec<f64>,
    condition: Vec<f64>,
    gate: Option<GateReport>,
    prediction: Option<Prediction>,
    feasibility: Vec<DriveFeasibilityRow>,
    acknowledged: Vec<String>,

    ls: LoopState,
    schedule_level_db: f64,
    level_target_db: f64,
    level_index: usize,
    ramp: Arc<DriveRamp>,
    /// The soft start's floor while the loop still climbs to the start level.
    soft_start_floor_db: Option<f64>,
    elapsed_at_level_s: f64,
    loop_count: u64,
    full_level_loops: u64,

    plant_loop: Option<PlantLoop>,
    synth: Option<DriveSynth>,
    estimator: Option<SdmEstimator>,
    /// The drive stream's last frames per output, for aligning the drive with the
    /// response.
    drive_tail: Vec<Vec<f64>>,
    /// Inputs acquired while the output was fed between the last segment and the
    /// one now playing (see `PlantLoop::keep_fed`), for the kinematic monitor and
    /// the raw record, which see the acquisition as one stream.
    gap_input: Option<(Vec<f64>, usize)>,
    /// Whether the output is fed between loops, if not the station's own answer
    /// (on for hardware, off for HERTZFORGE-SIM). See [`Self::set_gap_feed`].
    gap_feed: Option<bool>,
    lag_frames: usize,
    /// Measure the lag on the next segment played.
    need_lag: bool,
    /// The run holds a stored model: the loop never updates the FRF.
    held: bool,
    burst: Option<held::BurstRun>,
    /// How long the last check burst has driven, seconds.
    burst_s: f64,
    start: Option<held::StartAtLevel>,
    kinematic: Option<KinematicMonitor>,
    overloads: Vec<(u32, f64, bool)>,
    trip: Option<MimoTripRecord>,
    timing: LoopTiming,
    guards_last: GuardSummary,
    faults: Vec<String>,
    pub(crate) records: Option<crate::records::RunRecorder>,
    /// Keep copies of each loop and law call for a host's own record
    /// ([`Self::keep_for_record`]); taken with [`Self::take_kept`].
    keep: bool,
    kept: Kept,
}

/// One loop as a host's record takes it: what [`crate::records::RunRecorder::write_loop`]
/// is given, copied.
#[derive(Debug, Clone)]
pub struct KeptLoop {
    pub summary: crate::records::LoopSummary,
    /// The control-space response at full level (`None` before the first judged loop).
    pub response_full: Option<HermitianStack>,
    /// The physical drive in force at full level.
    pub drive_full: HermitianStack,
    /// Per line and control (line-major), the error against the reference, dB; NaN
    /// out of band.
    pub error_lines: Vec<f64>,
    pub at_full_level: bool,
    pub segment_s: f64,
}

/// One law call as a host's record takes it: the inputs that change from call to
/// call, and what the law returned.
#[derive(Debug, Clone)]
pub struct KeptLawCall {
    pub seed: bool,
    pub loop_index: u64,
    pub response_dof: f64,
    pub response: HermitianStack,
    pub frf: MatrixStack,
    pub multiple_coherence: Vec<f64>,
    pub last_drive: Option<HermitianStack>,
    pub response_drive_csd: Option<MatrixStack>,
    /// The loop's own spectra, while the FRF is updated during the run.
    pub loop_spectra: Option<LoopSpectra>,
    /// The law's output as it returned it, or the words of a call that returned none.
    pub outcome: Result<MimoLoopOutputs, String>,
}

/// What [`MimoRandomService::take_kept`] hands over.
#[derive(Debug, Clone, Default)]
pub struct Kept {
    pub loops: Vec<KeptLoop>,
    pub law_calls: Vec<KeptLawCall>,
}

/// What the virtual limits did and measured over a run, line-major
/// (`lines * limits`), for the run's record.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct VirtualLimitTrace {
    pub limits: usize,
    /// Loops whose proposed drive was predicted over the limit's ceiling.
    pub loops_acted: Vec<u32>,
    /// The measured PSD of the last loop at full level, and the highest of any loop
    /// at full level; NaN with none.
    pub psd_last: Vec<f64>,
    pub psd_highest: Vec<f64>,
}

impl VirtualLimitTrace {
    fn new(limits: usize, lines: usize) -> Self {
        VirtualLimitTrace {
            limits,
            loops_acted: vec![0; lines * limits],
            psd_last: vec![f64::NAN; lines * limits],
            psd_highest: vec![f64::NAN; lines * limits],
        }
    }
}

/// The virtual limits' weights as one matrix, a row per limit: on one line when
/// every limit's are, else one per line. `None` with no virtual limit.
fn stack_rows(limits: &[VirtualLimit], lines: usize) -> Option<MatrixStack> {
    let n_c = limits.first()?.weights.cols();
    let tl = if limits.iter().all(|l| l.weights.lines() == 1) {
        1
    } else {
        lines
    };
    let mut out = MatrixStack::zeros(tl, limits.len(), n_c);
    for (i, l) in limits.iter().enumerate() {
        for line in 0..tl {
            let from = if l.weights.lines() == 1 { 0 } else { line };
            for c in 0..n_c {
                out.set(line, i, c, l.weights.get(from, 0, c));
            }
        }
    }
    Some(out)
}

/// The `n` by `n` identity on one line.
fn identity1(n: usize) -> MatrixStack {
    MatrixStack::identity(1, n)
}

impl MimoRandomService {
    /// A run of `cfg` on `table`, through `backend` (the station factory builds
    /// it), with the loop settings `loop_cfg` (its line grid must carry the
    /// reference). Records go under `data_root`. The configuration and the table
    /// are checked here; nothing is opened until [`Self::start`].
    pub fn new(
        cfg: MimoConfig,
        table: ChannelTable,
        mut loop_cfg: LoopConfig,
        backend: Box<dyn Backend>,
        station: StationClass,
        data_root: impl Into<PathBuf>,
    ) -> Result<Self, MimoError> {
        // The loop measures `frames_per_loop` Welch frames at the setup's overlap.
        // The synthesis keeps its own 50% hop (`loop_cfg.overlap`).
        loop_cfg.overlap = 0.5;
        loop_cfg.blocks_per_window = cfg.estimation.blocks_per_loop(loop_cfg.nfft);
        let lines = loop_cfg.nbins();
        let df = loop_cfg.df();
        cfg.validate(lines, df)?;
        let (n_c, n_d, n_l) = (cfg.n_controls(), cfg.n_drives(), cfg.limits.len());
        let (n_r, n_u) = (cfg.n_reference(), cfg.n_law_drives());
        // The table: every control and limit an enabled input, the drives the
        // enabled Drive rows in the order the config lists them.
        let mut slot = 0usize;
        let mut slot_of = std::collections::BTreeMap::new();
        let mut drive_rows = Vec::new();
        for ch in &table.channels {
            if !ch.enabled {
                continue;
            }
            if ch.role == ChannelRole::Drive {
                drive_rows.push(ch.index);
            } else {
                slot_of.insert(ch.index, slot);
                slot += 1;
            }
        }
        let want: Vec<u32> = cfg.drives.iter().map(|d| d.channel_index).collect();
        if drive_rows != want {
            return Err(MimoError::Config(ConfigError(format!(
                "the channel table's enabled drive rows are {drive_rows:?} and the test lists \
                 drives {want:?}; list the drives in the order of the table's drive rows"
            ))));
        }
        let mut response_slots = Vec::with_capacity(n_c + n_l);
        for idx in cfg
            .controls
            .iter()
            .copied()
            .chain(cfg.limits.iter().map(|l| l.channel_index))
        {
            match slot_of.get(&idx) {
                Some(&s) => response_slots.push(s),
                None => {
                    return Err(MimoError::Config(ConfigError(format!(
                        "channel {idx} is not an enabled input in the channel table; enable it or \
                         remove it from the test"
                    ))))
                }
            }
        }
        let band = cfg.reference.band;
        let mut reference = cfg.reference.sdm.clone();
        // The reference must be realizable: repair rounding-level negatives the
        // same way a law's drive is repaired, refuse anything worse.
        let rep = pool::psd_repair(
            &mut reference,
            hertzforge_sdm::linalg::PSD_CLAMP_REL,
            hertzforge_sdm::linalg::PSD_REJECT_REL,
            band,
        )
        .map_err(|e| {
            MimoError::Config(ConfigError(format!(
                "the reference is not positive semi-definite: {e}; check its coherence and \
                 phase entries"
            )))
        })?;
        let ref_diag = hertzforge_sdm::linalg::diagonals(&reference);
        let t_resp = match &cfg.control_space {
            ControlSpace::Physical => None,
            ControlSpace::Virtual { response } => Some(response.clone()),
        };
        let virtual_rows = stack_rows(&cfg.virtual_limits, lines);
        let virtual_trace = VirtualLimitTrace::new(cfg.virtual_limits.len(), lines);
        let t_drive = cfg.drive_transform.clone();
        let t_drive_pinv = match &t_drive {
            Some(t) if t.lines() == 1 => {
                Some(la(hertzforge_sdm::linalg::pinv(t, Regularization::None))?.0)
            }
            Some(t) => Some(la(pool::pinv(t, Regularization::None, (0, t.lines())))?),
            None => None,
        };
        let mut log = MimoEventLog::default();
        if rep.total_clamped() > 0 {
            log.push(MimoEventKind::Note {
                text: format!(
                    "The reference was repaired to be positive semi-definite on {} lines \
                     ({} eigenvalues clamped, the autospectra kept).",
                    rep.lines_repaired(),
                    rep.total_clamped()
                ),
            });
        }
        let overloads = table
            .channels
            .iter()
            .filter(|c| c.enabled && c.role != ChannelRole::Drive)
            .map(|c| (c.index, c.range_max, false))
            .collect();
        let ramp = Arc::new(DriveRamp::new(STOP_RAMP_DEPTH_DB, cfg.shutdown_ramp_s));
        let law_factory = crate::law::builtin_factory(&cfg.law, n_r).ok();
        let ls = LoopState {
            est: None,
            est_loops: 0,
            drive_full: HermitianStack::zeros(lines, n_d),
            law_drive: HermitianStack::zeros(lines, n_u),
            response_full: None,
            error_lines: Vec::new(),
            held_by: Vec::new(),
            limit_holds: Vec::new(),
            limit_margins: Vec::new(),
            error_db: Vec::new(),
            worst_db: Vec::new(),
            div_streak: vec![0; n_r],
            div_best: vec![f64::INFINITY; n_r],
            cap_hist: vec![0; lines * n_d],
            settle: 0,
            unheard_level: 0,
            level_is_heard: true,
            highest_unheard_db: f64::NEG_INFINITY,
            unheard_drive: 0,
            caps: None,
            diagnostics: Vec::new(),
            drive_rms: vec![0.0; n_d],
            judged: None,
            tolerance: Vec::new(),
        };
        let tolerances_shared = Arc::new(cfg.reference.tolerances.clone());
        let envelope_groups = envelope_groups(cfg.protections.envelope_bands, df, lines, band);
        Ok(MimoRandomService {
            achievable_diag: ref_diag.clone(),
            achievable: None,
            cfg,
            loop_cfg,
            backend: Some(backend),
            station,
            table,
            state: MimoState::Idle,
            log,
            data_root: data_root.into(),
            lines,
            df_hz: df,
            band,
            envelope_groups: Arc::new(envelope_groups),
            n_c,
            n_d,
            n_l,
            n_r,
            n_u,
            response_slots,
            reference_shared: Arc::new(reference.clone()),
            tolerances_shared,
            reference,
            ref_diag,
            t_resp,
            t_drive,
            t_drive_pinv,
            law_factory,
            law_file: None,
            law_clock: Arc::new(MonotonicClock::new()),
            law: None,
            law_needs: Vec::new(),
            law_bands: None,
            law_line: None,
            law_stats: LawStats::default(),
            law_misses: 0,
            law_stop_due: None,
            law_retired: false,
            last_miss: None,
            ident: None,
            ident_loaded: false,
            noise: None,
            noise_acc: None,
            noise_rms: Vec::new(),
            ident_run: None,
            live: LiveIdent::default(),
            frf_c: None,
            frf_l: None,
            virtual_rows,
            virtual_trace,
            frf_law: None,
            coherence: Vec::new(),
            condition: Vec::new(),
            gate: None,
            prediction: None,
            feasibility: Vec::new(),
            acknowledged: Vec::new(),
            ls,
            schedule_level_db: -f64::INFINITY,
            level_target_db: -f64::INFINITY,
            level_index: 0,
            ramp,
            soft_start_floor_db: None,
            elapsed_at_level_s: 0.0,
            loop_count: 0,
            full_level_loops: 0,
            plant_loop: None,
            synth: None,
            estimator: None,
            drive_tail: vec![Vec::new(); n_d],
            gap_input: None,
            gap_feed: None,
            lag_frames: 0,
            need_lag: false,
            held: false,
            burst: None,
            burst_s: 0.0,
            start: None,
            kinematic: None,
            overloads,
            trip: None,
            timing: LoopTiming::default(),
            guards_last: GuardSummary::default(),
            faults: Vec::new(),
            records: None,
            keep: false,
            kept: Kept::default(),
        })
    }

    /// Run with a law from the catalog (an imported law file, or a built-in law
    /// resolved there). Without this the configured built-in law is used.
    pub fn with_law_factory(mut self, factory: Arc<dyn MimoLawFactory>) -> Self {
        self.law_factory = Some(factory);
        self
    }

    /// Name the law file the law factory builds from (an imported law's place in the
    /// catalog), so the run's law record carries a copy of it.
    pub fn set_law_file(&mut self, path: Option<PathBuf>) {
        self.law_file = path;
    }

    /// Time law calls on `clock` (tests make a law slow deterministically).
    pub fn with_law_clock(mut self, clock: Arc<dyn LawClock>) -> Self {
        self.law_clock = clock;
        self
    }

    /// Feed the output between loops (`Some(true)`), never (`Some(false)`), or as
    /// the station decides (`None`, the default: on for a hardware station, off
    /// for HERTZFORGE-SIM, whose runs must stay deterministic). For a test over a
    /// real-time double; set before the run arms.
    pub fn set_gap_feed(&mut self, on: Option<bool>) {
        self.gap_feed = on;
    }

    /// Keep a copy of every loop and every law call for a host that records the run
    /// itself, taken between calls with [`Self::take_kept`]. Copies only: nothing is
    /// written here.
    pub fn keep_for_record(&mut self, on: bool) {
        self.keep = on;
    }

    /// The loops and law calls kept since the last take.
    pub fn take_kept(&mut self) -> Kept {
        std::mem::take(&mut self.kept)
    }

    // --- read-only surface --------------------------------------------------------

    pub fn state(&self) -> MimoState {
        self.state
    }
    pub fn config(&self) -> &MimoConfig {
        &self.cfg
    }
    pub fn loop_config(&self) -> &LoopConfig {
        &self.loop_cfg
    }
    pub fn log(&self) -> &MimoEventLog {
        &self.log
    }
    pub fn trip(&self) -> Option<&MimoTripRecord> {
        self.trip.as_ref()
    }
    pub fn gate(&self) -> Option<&GateReport> {
        self.gate.as_ref()
    }
    pub fn prediction(&self) -> Option<&Prediction> {
        self.prediction.as_ref()
    }
    pub fn identification(&self) -> Option<&IdentificationSet> {
        self.ident.as_ref()
    }
    /// True when the identification set in use was loaded rather than measured.
    pub fn identification_loaded(&self) -> bool {
        self.ident_loaded
    }
    /// The frequency response the law is handed, the identification's, in the law's
    /// space (controls by drives when no response or drive transformation is set). A
    /// law that updates the FRF during the run works from its own, not this one. Read
    /// only.
    pub fn frf_law(&self) -> Option<&MatrixStack> {
        self.frf_law.as_ref()
    }
    /// True when the law's space is the physical controls by drives (no response or
    /// drive transformation), so [`Self::frf_law`] is in the identification's layout.
    pub fn law_space_is_physical(&self) -> bool {
        self.t_resp.is_none() && self.t_drive.is_none()
    }
    pub fn level_db(&self) -> f64 {
        self.schedule_level_db
    }
    pub fn loop_count(&self) -> u64 {
        self.loop_count
    }
    pub fn loops_at_full_level(&self) -> u64 {
        self.full_level_loops
    }
    pub fn lines(&self) -> usize {
        self.lines
    }
    pub fn band(&self) -> (usize, usize) {
        self.band
    }
    pub fn df_hz(&self) -> f64 {
        self.df_hz
    }
    /// The drive ramp, so a front end can start the controlled stop from another
    /// thread (`drive_ramp().request_stop()`), as single-output Random allows.
    pub fn drive_ramp(&self) -> Arc<DriveRamp> {
        self.ramp.clone()
    }
    /// The drive in force, physical, at full level.
    pub fn drive_full_level(&self) -> &HermitianStack {
        &self.ls.drive_full
    }
    /// Each drive's realized rms on the last loop, volts.
    pub fn drive_rms(&self) -> &[f64] {
        &self.ls.drive_rms
    }
    /// The in-band rms error per control (control space), dB, last loop: a loop
    /// whose level moved (the soft start, a level step, the stop ramp) included,
    /// referred to full level. What the run ended at is [`Self::judged`].
    pub fn error_db(&self) -> &[f64] {
        &self.ls.error_db
    }
    /// The worst in-band line error per control, dB, last loop (as
    /// [`Self::error_db`]).
    pub fn worst_error_db(&self) -> &[f64] {
        &self.ls.worst_db
    }
    /// The control-space response at full level, last loop (as
    /// [`Self::error_db`]).
    pub fn response_full_level(&self) -> Option<&HermitianStack> {
        self.ls.response_full.as_ref()
    }
    /// The last loop judged at a held level: what a run's report says it ended at.
    /// A loop whose level moved is not judged, so the stop ramp's loop, read
    /// against the reference at full level from 30 dB down, never stands for the
    /// run. `None` when no loop was judged.
    pub fn judged(&self) -> Option<&JudgedLoop> {
        self.ls.judged.as_ref()
    }
    /// The reference in the control space.
    /// The achievable reference `P G_ref P^H` with `P = H H^+` (full level, control
    /// space): the part of the reference the drives can reach. Known after
    /// identification, on a test with more controlled quantities than drives.
    pub fn achievable_reference(&self) -> Option<&HermitianStack> {
        self.achievable.as_deref()
    }

    pub fn reference(&self) -> &HermitianStack {
        &self.reference
    }
    /// What the law and guards did, last loop.
    pub fn guard_summary(&self) -> &GuardSummary {
        &self.guards_last
    }
    /// What the virtual limits did and measured so far.
    pub fn virtual_limit_trace(&self) -> &VirtualLimitTrace {
        &self.virtual_trace
    }
    pub fn law_stats(&self) -> LawStats {
        self.law_stats
    }
    pub fn timing(&self) -> LoopTiming {
        self.timing
    }
    /// The drive's peak clip and rms ceiling hold the drive; this is what played.
    pub fn data_root(&self) -> &std::path::Path {
        &self.data_root
    }

    pub(crate) fn reference_shared(&self) -> Arc<HermitianStack> {
        self.reference_shared.clone()
    }

    pub(crate) fn achievable_shared(&self) -> Option<Arc<HermitianStack>> {
        self.achievable.clone()
    }

    pub(crate) fn tolerances_shared(&self) -> Arc<hertzforge_sdm::law::Tolerances> {
        self.tolerances_shared.clone()
    }

    pub(crate) fn envelope_groups_shared(&self) -> Arc<Vec<(usize, usize)>> {
        self.envelope_groups.clone()
    }

    /// Per drive, the smallest power factor the change cap and the ceiling applied
    /// on any band line in the last accepted loop (1 when nothing held it down);
    /// empty before the first.
    pub fn drive_caps(&self) -> Vec<f64> {
        let Some(c) = self.ls.caps.as_ref() else {
            return Vec::new();
        };
        (0..c.drives)
            .map(|k| {
                (self.band.0..self.band.1)
                    .filter_map(|l| c.factors.get(l * c.drives + k).copied())
                    .filter(|f| f.is_finite())
                    .fold(1.0f64, f64::min)
                    .clamp(0.0, 1.0)
            })
            .collect()
    }

    /// Seconds at the present level (the loop's acquisition time summed).
    pub fn elapsed_at_level_s(&self) -> f64 {
        self.elapsed_at_level_s
    }

    /// Seconds left at full level before the run stops by itself, at full level
    /// with a duration set.
    pub fn remaining_at_full_level_s(&self) -> Option<f64> {
        if self.state != MimoState::FullLevel {
            return None;
        }
        self.cfg
            .full_level_duration_s
            .map(|d| (d - self.elapsed_at_level_s).max(0.0))
    }

    /// A stop has been asked for and the drive is ramping down to it.
    pub fn stopping(&self) -> bool {
        self.ramp.stop_requested().is_some()
            && matches!(self.state, MimoState::Engaged | MimoState::FullLevel)
    }

    /// The law the run uses, by the catalog's id, with its parameter values.
    pub fn law_choice(&self) -> &hertzforge_random_laws::LawChoice {
        &self.cfg.law
    }

    /// Choose another law (or other parameters) during the prediction step: the law
    /// is built and seeded again against the identification set and the prediction
    /// starts over. `factory` builds an imported law file (resolved through the law
    /// catalog); `None` builds the built-in law `choice` names.
    pub fn change_law(
        &mut self,
        choice: hertzforge_random_laws::LawChoice,
        factory: Option<Arc<dyn MimoLawFactory>>,
    ) -> Result<(), MimoError> {
        if self.state != MimoState::Predict {
            return Err(MimoError::BadState(format!(
                "the law is changed in the prediction step; the run is {:?}",
                self.state
            )));
        }
        let factory = match factory {
            Some(f) => f,
            None => crate::law::builtin_factory(&choice, self.n_r)
                .map_err(|e| MimoError::Law(e.to_string()))?,
        };
        let before = (self.law_factory.clone(), self.cfg.law.clone());
        self.law_factory = Some(factory);
        self.cfg.law = choice;
        self.law_misses = 0;
        self.law_stop_due = None;
        if let Err(e) = self.predict() {
            // Keep the law that was there; the prediction it made stands.
            self.law_factory = before.0;
            self.cfg.law = before.1;
            let _ = self.predict();
            return Err(e);
        }
        self.note(format!(
            "Law changed to `{}` in the prediction step.",
            self.cfg.law.id
        ));
        Ok(())
    }

    fn transition(&mut self, to: MimoState) {
        if self.state != to {
            self.log.push(MimoEventKind::StateChange {
                from: self.state,
                to,
            });
            self.state = to;
        }
    }

    fn note(&mut self, text: impl Into<String>) {
        self.log.push(MimoEventKind::Note { text: text.into() });
    }

    // --- control-space transforms -------------------------------------------------

    /// `T_r G T_r^H` (or `G`) on the band.
    fn to_control(&self, g_cc: &HermitianStack) -> Result<HermitianStack, MimoError> {
        match &self.t_resp {
            Some(t) => la(pool::congruence(t, g_cc, self.band)),
            None => Ok(g_cc.clone()),
        }
    }

    /// `T_r G_cd` (or `G_cd`), control space by physical drives.
    fn csd_to_control(&self, g_cd: &MatrixStack) -> Result<MatrixStack, MimoError> {
        match &self.t_resp {
            Some(t) => la(pool::frf_transform(t, g_cd, None, self.band)),
            None => Ok(g_cd.clone()),
        }
    }

    /// The FRF the law sees: `T_r H T_d`.
    fn frf_to_law(&self, h_c: &MatrixStack) -> Result<MatrixStack, MimoError> {
        let tr = self.t_resp.clone().unwrap_or_else(|| identity1(self.n_c));
        la(pool::frf_transform(
            &tr,
            h_c,
            self.t_drive.as_ref(),
            self.band,
        ))
    }

    /// The physical drive SDM from the law's: `T_d G_uu T_d^H` (or `G_uu`).
    fn expand_drive(&self, g_uu: &HermitianStack) -> Result<HermitianStack, MimoError> {
        match &self.t_drive {
            Some(t) => la(pool::congruence(t, g_uu, self.band)),
            None => Ok(g_uu.clone()),
        }
    }

    /// The law's drive space from the physical: `T_d^+ G_dd T_d^+^H` (or `G_dd`).
    fn reduce_drive(&self, g_dd: &HermitianStack) -> Result<HermitianStack, MimoError> {
        match &self.t_drive_pinv {
            Some(t) => la(pool::congruence(t, g_dd, self.band)),
            None => Ok(g_dd.clone()),
        }
    }

    /// The control-space cross spectrum against the law's drives:
    /// `T_r G_cd T_d^+^H`.
    fn csd_to_law(&self, g_cd: &MatrixStack) -> Result<MatrixStack, MimoError> {
        let v = self.csd_to_control(g_cd)?;
        match &self.t_drive_pinv {
            Some(tp) => {
                // (T_d^+ G_dc)^H = G_cd T_d^+^H.
                let tph = tp.conj_transposed();
                let id = identity1(v.rows());
                la(pool::frf_transform(&id, &v, Some(&tph), self.band))
            }
            None => Ok(v),
        }
    }

    // --- feasibility, arm -----------------------------------------------------------

    /// Feasibility, then arm the plant loop: `Idle -> NoiseFloor`, or `Idle ->
    /// Feasibility` (held) when a drive's shaker would be exceeded; then
    /// [`Self::override_with`] releases it.
    pub fn start(&mut self) -> Result<(), MimoError> {
        if self.state != MimoState::Idle {
            return Err(MimoError::BadState(format!(
                "start applies to a run that has not started; this one is {:?}",
                self.state
            )));
        }
        self.assess_feasibility();
        if self.feasibility.iter().any(|r| r.verdict == "Exceeded") {
            self.transition(MimoState::Feasibility);
            return Err(MimoError::Blocked(
                "a drive's shaker would be exceeded at the reference; change the test or \
                 acknowledge an override to go on"
                    .into(),
            ));
        }
        self.arm()
    }

    fn assess_feasibility(&mut self) {
        // Before identification the acceleration at each shaker is taken as the
        // controls' mean reference PSD (the rigid-body estimate).
        let (lo, hi) = self.band;
        let mut psd = vec![0.0; self.lines];
        for (line, p) in psd.iter_mut().enumerate().take(hi).skip(lo) {
            let d = &self.ref_diag[line * self.n_r..(line + 1) * self.n_r];
            *p = d.iter().sum::<f64>() / self.n_r as f64;
        }
        self.feasibility = self.feasibility_rows(&vec![psd; self.n_d]);
    }

    /// The feasibility the run armed on (the rigid-body estimate), one row per
    /// drive.
    pub fn feasibility_rows_now(&self) -> Vec<DriveFeasibilityRow> {
        self.feasibility.clone()
    }

    /// Each drive's shaker against an acceleration PSD at that shaker (one per
    /// drive, on the line grid, full level).
    fn feasibility_rows(&self, psd: &[Vec<f64>]) -> Vec<DriveFeasibilityRow> {
        use hertzforge_breakpoints::LineSpectrum;
        use hertzforge_shaker_db::{FeasibilityCalculator, Verdict};
        let profile = |k: usize| LineSpectrum {
            f0_hz: 0.0,
            df_hz: self.df_hz,
            psd: psd.get(k).cloned().unwrap_or_default(),
        };
        let shakers: Vec<(usize, &crate::config::DriveSpec)> = self
            .cfg
            .drives
            .iter()
            .enumerate()
            .filter(|(_, d)| d.shaker.is_some())
            .collect();
        let pairs: Vec<_> = shakers
            .iter()
            .map(|(_, d)| (d.shaker.clone().unwrap_or_default(), d.moving_mass))
            .collect();
        let profiles: Vec<LineSpectrum> = shakers.iter().map(|(k, _)| profile(*k)).collect();
        let shared = FeasibilityCalculator::assess_shared(
            &pairs,
            self.cfg.article_mass_lb,
            &profiles,
            self.cfg.crest_factor,
        );
        let mut rows = Vec::new();
        for (k, d) in self.cfg.drives.iter().enumerate() {
            let rep = shakers
                .iter()
                .position(|(i, _)| *i == k)
                .map(|p| &shared.drives[p]);
            rows.push(DriveFeasibilityRow {
                drive: k,
                channel_index: d.channel_index,
                verdict: rep
                    .map(|r| r.overall.to_string())
                    .unwrap_or_else(|| Verdict::NotEvaluated.to_string()),
                detail: rep
                    .map(|r| {
                        r.items
                            .iter()
                            .filter(|i| i.verdict != Verdict::Pass)
                            .map(|i| format!("{}: {}", i.label, i.verdict))
                            .collect::<Vec<_>>()
                            .join("; ")
                    })
                    .unwrap_or_else(|| "no shaker record".into()),
            });
        }
        rows
    }

    /// The acceleration each drive's shaker would see at full level, predicted
    /// from the identification FRF and the physical drive `played`: per drive, the
    /// PSD of the physical control that drive moves most in band. Returns the
    /// rms per drive, that control's position, and the PSDs.
    fn drive_accelerations(
        &self,
        played: &HermitianStack,
    ) -> (Vec<f64>, Vec<usize>, Vec<Vec<f64>>) {
        let (lo, hi) = self.band;
        let Some(h) = self.frf_c.as_ref() else {
            return (Vec::new(), Vec::new(), Vec::new());
        };
        let Ok(resp) = pool::response_from_drive(h, played, self.band) else {
            return (Vec::new(), Vec::new(), Vec::new());
        };
        let (mut rms, mut at, mut psds) = (Vec::new(), Vec::new(), Vec::new());
        for k in 0..self.n_d {
            let mut best = (0usize, -1.0f64);
            for i in 0..self.n_c {
                let g: f64 = (lo..hi).map(|l| h.get(l, i, k).norm_sqr()).sum();
                if g > best.1 {
                    best = (i, g);
                }
            }
            let i = best.0;
            let mut psd = vec![0.0; self.lines];
            for (l, p) in psd.iter_mut().enumerate().take(hi).skip(lo) {
                *p = resp.get(l, i, i).re.max(0.0);
            }
            let ms: f64 = psd.iter().sum::<f64>() * self.df_hz;
            rms.push(ms.sqrt());
            at.push(i);
            psds.push(psd);
        }
        (rms, at, psds)
    }

    /// Acknowledge what holds the run (a feasibility verdict, a failed gate, a
    /// prediction over a ceiling) with the operator's words, and go on: from
    /// `Feasibility` the run arms; at `Gate` and `Predict` the next `proceed`
    /// is allowed.
    pub fn override_with(&mut self, ack: &str) -> Result<(), MimoError> {
        if ack.trim().is_empty() {
            return Err(MimoError::Blocked(
                "an override needs the operator's acknowledgement in words".into(),
            ));
        }
        let what = match self.state {
            MimoState::Feasibility => "feasibility",
            MimoState::Gate => "gate",
            MimoState::Predict => "prediction",
            s => {
                return Err(MimoError::BadState(format!(
                    "there is nothing to override in {s:?}"
                )))
            }
        };
        self.log.push(MimoEventKind::Override {
            what: what.into(),
            ack: ack.into(),
        });
        self.acknowledged.push(what.into());
        if self.state == MimoState::Feasibility {
            self.arm()?;
        }
        Ok(())
    }

    fn arm(&mut self) -> Result<(), MimoError> {
        let backend = self.backend.take().ok_or_else(|| {
            MimoError::Plant("the station backend was already used; rebuild the service".into())
        })?;
        let before = (self.loop_cfg.fs_hz, self.loop_cfg.df());
        let plant = PlantLoop::open_outputs(
            backend,
            self.station,
            &mut self.loop_cfg,
            self.table.clone(),
        )
        .map_err(MimoError::Plant)?;
        if (self.loop_cfg.df() - before.1).abs() > 1e-9 * before.1 {
            return Err(MimoError::Plant(format!(
                "the station runs at {} Hz, not the {} Hz this setup asks for, and the reference \
                 is built on the setup's rate; set the sample rate (Control, Estimation) to one \
                 the station runs exactly (on an NI 9234, 51200 Hz over a whole number, such as \
                 12800 or 6400 Hz) and apply the setup again",
                round_rate(self.loop_cfg.fs_hz),
                round_rate(before.0)
            )));
        }
        if plant.n_outputs() != self.n_d {
            return Err(MimoError::Plant(format!(
                "the station loop drives {} outputs and the test has {} drives",
                plant.n_outputs(),
                self.n_d
            )));
        }
        let mut plant = plant;
        if let Some(on) = self.gap_feed {
            plant.set_gap_feed(on);
        }
        plant
            .set_peak_limits(self.cfg.drives.iter().map(|d| d.peak_v).collect())
            .map_err(MimoError::Plant)?;
        self.plant_loop = Some(plant);
        let mut lc = self.loop_cfg.clone();
        lc.cola_seed = self.cfg.seed;
        self.synth = Some(DriveSynth::with_outputs(&lc, self.n_d));
        self.estimator = Some(SdmEstimator::with_window(
            self.loop_cfg.nfft,
            self.loop_cfg.fs_hz,
            self.cfg.estimation.overlap,
            self.cfg.estimation.window,
            self.band,
        ));
        self.kinematic = self.build_kinematic();
        self.note(format!(
            "Armed: {} drives, {} controls ({} in the control space), {} limit channels, {} \
             lines of {:.3} Hz, band lines {} to {}, seed {:#x}.",
            self.n_d,
            self.n_c,
            self.n_r,
            self.n_l,
            self.lines,
            self.df_hz,
            self.band.0,
            self.band.1 - 1,
            self.cfg.seed
        ));
        if self.cfg.records.enabled {
            if let Err(e) = self.start_records() {
                self.note(format!(
                    "Records could not start ({e}); the run continues without them."
                ));
            }
        }
        self.transition(MimoState::NoiseFloor);
        Ok(())
    }

    fn build_kinematic(&self) -> Option<KinematicMonitor> {
        let k = KinematicMonitor::new(&self.table, self.loop_cfg.fs_hz, 5.0, 1, 5.0);
        k.is_active().then_some(k)
    }

    // --- playing a drive ---------------------------------------------------------------

    /// The factor of a physical drive SDM at `level_db`, for the synthesizer.
    fn factor_of(
        &self,
        g_dd_full: &HermitianStack,
        level_db: f64,
    ) -> Result<DriveFactor, MimoError> {
        let mut g = g_dd_full.clone();
        let p = 10f64.powf(level_db / 10.0);
        let _ = g.scale_lines(&vec![p; self.lines]);
        let l = la(pool::sqrt_factor(&g, self.band))?;
        let n = self.n_d;
        let mut f = DriveFactor::zeros(self.lines, n, n);
        for line in self.band.0..self.band.1 {
            let src = l.line(line);
            let dst = &mut f.data[line * n * n..(line + 1) * n * n];
            for (d, s) in dst.iter_mut().zip(src) {
                *d = (s.re, s.im);
            }
        }
        Ok(f)
    }

    /// The most output the feed after the next segment plays, seconds: the level
    /// ramp goes on through it.
    fn fed_seconds(&self) -> f64 {
        let fill = |p: &PlantLoop| p.gap_fill_frames(self.synth.as_ref().map_or(1, |s| s.hop()));
        self.plant_loop.as_ref().map_or(0, fill) as f64 / self.loop_cfg.fs_hz.max(1.0)
    }

    /// Synthesize, clip, play one segment. Returns the segment and each output's
    /// drive record aligned to the response.
    fn play(
        &mut self,
        factor: &DriveFactor,
        ramp_base_db: Option<f64>,
    ) -> Result<(SegmentResult, Vec<Vec<f64>>), MimoError> {
        let n = self.n_d;
        let t0 = Instant::now();
        let plant = self
            .plant_loop
            .as_mut()
            .ok_or_else(|| MimoError::BadState("the run is not armed".into()))?;
        let lead = plant.cold_leadin_frames();
        let synth = self
            .synth
            .as_mut()
            .ok_or_else(|| MimoError::BadState("the run is not armed".into()))?;
        let fill = plant.gap_fill_frames(synth.hop());
        let mut leadin = if lead > 0 {
            synth
                .frames_factored(lead, factor)
                .map_err(MimoError::Plant)?
        } else {
            Vec::new()
        };
        let mut record = synth.segment_factored(factor).map_err(MimoError::Plant)?;
        // The drive that keeps the output fed while the next loop is worked out:
        // the continuation of this record, in whole hops.
        let mut filler = if fill > 0 {
            synth
                .frames_factored(fill, factor)
                .map_err(MimoError::Plant)?
        } else {
            Vec::new()
        };
        // Peak clip per output.
        let peaks: Vec<f64> = self.cfg.drives.iter().map(|d| d.peak_v).collect();
        for buf in [&mut leadin, &mut record, &mut filler] {
            for (i, v) in buf.iter_mut().enumerate() {
                let pk = peaks[i % n];
                *v = v.clamp(-pk, pk);
            }
        }
        self.timing.synth_ms = t0.elapsed().as_secs_f64() * 1e3;
        // The feed playing since the last segment comes back here, as late as
        // possible: what it played joins the stream, its unplayed continuation
        // fades into this record's head.
        let gap = plant.take_fed();
        let mut played_gap: Vec<f64> = Vec::new();
        let mut peak_held = gap.as_ref().map_or(0, |g| g.peak_held);
        if let Some(g) = gap {
            let gain = match (g.ramp_base_db, ramp_base_db) {
                (Some(from), Some(to)) => 10f64.powf((to - from) / 20.0),
                _ => 1.0,
            };
            crossfade_head(
                &mut record,
                &g.remainder,
                n,
                gain,
                plant.crossfade_frames(),
                &peaks,
            );
            if g.zero_filled > 0 {
                let ms = g.zero_filled as f64 / self.loop_cfg.fs_hz.max(1.0) * 1e3;
                self.log.push(MimoEventKind::Note {
                    text: format!(
                        "The work between loops took {:.0} ms and outlasted the drive fed \
                         to the output for it; the output played {ms:.0} ms of silence.",
                        g.seconds * 1e3
                    ),
                });
            }
            played_gap = g.played;
            self.gap_input = Some((g.interleaved, g.n_ch));
        }
        let frames = record.len() / n;
        // The stream as played, per output: the tail of what came before, the
        // feed between segments, the lead-in, the record.
        let mut streams: Vec<Vec<f64>> = Vec::with_capacity(n);
        for k in 0..n {
            let mut s = std::mem::take(&mut self.drive_tail[k]);
            s.extend(played_gap.iter().skip(k).step_by(n));
            s.extend(leadin.iter().skip(k).step_by(n));
            s.extend(record.iter().skip(k).step_by(n));
            streams.push(s);
        }
        let t1 = Instant::now();
        plant.set_drive_ramp(ramp_base_db.map(|b| (self.ramp.clone(), b)));
        let seg = plant.run_segment(leadin, record);
        // At once: the output's queue covers only a few tens of milliseconds.
        plant.keep_fed(filler);
        peak_held += seg.peak_held;
        if peak_held > 0 {
            self.log.push(MimoEventKind::Note {
                text: format!(
                    "The level ramp took {peak_held} drive sample(s) over a peak level; \
                     they were held at it."
                ),
            });
        }
        self.timing.plant_ms = t1.elapsed().as_secs_f64() * 1e3;
        let played = seg.faulted.is_none() && seg.watchdog_trip.is_none();
        if self.need_lag && played {
            self.need_lag = false;
            self.lag_frames = self.measure_lag(&seg, &streams[0]);
        }
        // Aligned drive: response frame t pairs with stream frame t - lag.
        let lag = self.lag_frames;
        let keep = self.longest_lag().max(lag) + 1;
        let mut aligned = Vec::with_capacity(n);
        for s in &mut streams {
            let end = s.len();
            let start = end - frames;
            let a: Vec<f64> = (0..frames)
                .map(|t| {
                    let i = (start + t) as isize - lag as isize;
                    if i >= 0 {
                        s[i as usize]
                    } else {
                        0.0
                    }
                })
                .collect();
            aligned.push(a);
            let cut = end.saturating_sub(keep);
            s.drain(..cut);
        }
        self.drive_tail = streams;
        Ok((seg, aligned))
    }

    /// Mark the drive stream as interrupted (a suspend): what came before is
    /// silence.
    fn drive_discontinuity(&mut self) {
        for t in &mut self.drive_tail {
            t.clear();
        }
        self.gap_input = None;
        self.heard();
        if let Some(p) = self.plant_loop.as_mut() {
            p.pause();
        }
    }

    /// The station holds nothing from before: what it plays next is heard at once.
    fn heard(&mut self) {
        self.ls.unheard_level = 0;
        self.ls.level_is_heard = true;
        self.ls.highest_unheard_db = f64::NEG_INFINITY;
        self.ls.unheard_drive = 0;
    }

    /// [`burst::segments_behind`], in this run's segments.
    fn segments_behind(&self, frames: usize) -> usize {
        burst::segments_behind(frames, self.loop_cfg.window_len())
    }

    /// The most frames the lag can be: [`MAX_LAG_FRAMES`], or on a station that holds a
    /// segment or more, what it holds and a third more.
    fn longest_lag(&self) -> usize {
        let held = self.plant_loop.as_ref().map_or(0, |p| p.held_frames());
        match self.segments_behind(held) {
            0 => MAX_LAG_FRAMES,
            _ => MAX_LAG_FRAMES.max(held + held / 3),
        }
    }

    /// The level leaves `from_db`: the response to it goes on arriving for as long as the
    /// station is behind.
    fn level_changed(&mut self, from_db: f64) {
        let behind = self.segments_behind(self.lag_frames);
        if behind > 0 {
            self.ls.unheard_level = behind;
            self.ls.highest_unheard_db = self.ls.highest_unheard_db.max(from_db);
        }
    }

    /// The response records of a segment: controls, then limit channels.
    fn responses(&self, seg: &SegmentResult) -> Vec<Vec<f64>> {
        self.response_slots
            .iter()
            .map(|&s| seg.channel(s))
            .collect()
    }

    fn estimate(&self, seg: &SegmentResult, drives: &[Vec<f64>]) -> Estimate {
        let resp = self.responses(seg);
        let r: Vec<&[f64]> = resp.iter().map(|v| v.as_slice()).collect();
        let d: Vec<&[f64]> = drives.iter().map(|v| v.as_slice()).collect();
        self.estimator
            .as_ref()
            .map(|e| e.estimate(&r, self.n_c, &d))
            .unwrap_or_else(|| Estimate::zeros(self.lines, self.n_c, self.n_c + self.n_l, self.n_d))
    }

    /// The protections every segment is judged by, identification included: a
    /// faulted engine, the engine's watchdog, the kinematic monitor, each drive's
    /// rms abort, the overload latches. Returns `false` when the run aborted.
    fn segment_protections(&mut self, seg: &SegmentResult, drive_rms: &[f64]) -> bool {
        // What was acquired while the output was fed before this segment: the
        // kinematic monitor and the raw record see it first, in stream order.
        if let Some((gap, n_ch)) = self.gap_input.take() {
            if let Some(k) = self.kinematic.as_mut() {
                if let Some(t) = k.feed(&gap) {
                    self.abort(MimoTripKind::Kinematic {
                        channel_index: t.channel_index,
                        axis: format!("{:?}", t.axis),
                        value: t.value,
                        limit: t.limit,
                    });
                    return false;
                }
            }
            if let Some(r) = self.records.as_mut() {
                r.feed_interleaved(&gap, n_ch);
            }
        }
        if let Some(msg) = seg.faulted.clone() {
            if let Some(abort) = requested_end(&msg) {
                self.log.push(MimoEventKind::RequestedEnd { abort });
                self.end_aborted();
                return false;
            }
            self.abort(MimoTripKind::Plant { message: msg });
            return false;
        }
        if let Some(t) = seg.watchdog_trip {
            self.abort(MimoTripKind::Kinematic {
                channel_index: t.channel_index,
                axis: format!("{:?}", t.axis),
                value: t.value,
                limit: t.limit,
            });
            return false;
        }
        if let Some(k) = self.kinematic.as_mut() {
            if let Some(t) = k.feed(&seg.interleaved) {
                self.abort(MimoTripKind::Kinematic {
                    channel_index: t.channel_index,
                    axis: format!("{:?}", t.axis),
                    value: t.value,
                    limit: t.limit,
                });
                return false;
            }
        }
        for (k, &rms) in drive_rms.iter().enumerate() {
            let d = &self.cfg.drives[k];
            if rms >= d.abort_level_vrms() {
                let kind = MimoTripKind::DriveVrms {
                    drive: k,
                    channel_index: d.channel_index,
                    realized_vrms: rms,
                    limit_vrms: d.abort_level_vrms(),
                };
                self.abort(kind);
                return false;
            }
        }
        self.check_overloads(seg);
        if let Some(r) = self.records.as_mut() {
            r.feed_raw(seg);
        }
        true
    }

    fn check_overloads(&mut self, seg: &SegmentResult) {
        let station = self
            .plant_loop
            .as_mut()
            .map(|p| p.input_overloads())
            .unwrap_or_default();
        let frac = self.cfg.protections.overload_fraction;
        let n_ch = seg.n_ch.max(1);
        let frames = seg.interleaved.len() / n_ch;
        let mut latched = Vec::new();
        for (slot, (idx, range, l)) in self.overloads.iter_mut().enumerate() {
            if *l {
                continue;
            }
            let hit = station.get(slot).copied().unwrap_or(false)
                || (slot < n_ch
                    && (0..frames)
                        .any(|f| seg.interleaved[f * n_ch + slot].abs() >= frac * *range));
            if hit {
                *l = true;
                latched.push(*idx);
            }
        }
        for idx in latched {
            self.log
                .push(MimoEventKind::OverloadLatch { channel_index: idx });
        }
    }

    /// The realized rms of each output's record, volts.
    fn record_rms(drives: &[Vec<f64>]) -> Vec<f64> {
        drives
            .iter()
            .map(|d| {
                if d.is_empty() {
                    0.0
                } else {
                    (d.iter().map(|x| x * x).sum::<f64>() / d.len() as f64).sqrt()
                }
            })
            .collect()
    }

    /// Limit channels and virtual limits measured against their ceilings plus margin
    /// (`level_db` referred). Returns `false` when the run aborted.
    fn limit_aborts(&mut self, est: &Estimate, level_db: f64) -> bool {
        let nr = self.n_c + self.n_l;
        let p = 10f64.powf(level_db / 10.0);
        let mut trip = None;
        'channels: for (i, l) in self.cfg.limits.iter().enumerate() {
            for line in self.band.0..self.band.1 {
                let m = est.auto[line * nr + self.n_c + i];
                if let Some(over) = over_limit(m, l.ceiling(line) * p, l.abort_margin_db) {
                    trip = Some(match over {
                        Some(over_db) => MimoTripKind::Limit {
                            channel_index: l.channel_index,
                            line,
                            over_db,
                        },
                        None => not_a_number(&format!("limit channel {}", l.channel_index), line),
                    });
                    break 'channels;
                }
            }
        }
        if let Some(kind) = trip {
            self.abort(kind);
            return false;
        }
        self.virtual_limit_aborts(est, p)
    }

    /// Each line the drive in force was held on: the limit that held it, and `est` of it over its
    /// ceiling, dB (`to_full` takes a power to full level). For a display only.
    fn limit_holds(&self, est: &Estimate, to_full: f64) -> Vec<Option<(usize, f64)>> {
        let nr = self.n_c + self.n_l;
        let of_virtual = self
            .virtual_rows
            .as_ref()
            .filter(|_| self.ls.held_by.iter().flatten().any(|i| *i >= self.n_l))
            .and_then(|rows| pool::congruence(rows, &est.g_cc, self.band).ok());
        (self.ls.held_by.iter().enumerate())
            .map(|(line, by)| {
                let i = (*by)?;
                let (m, ceiling) = match i.checked_sub(self.n_l) {
                    None => (
                        est.auto[line * nr + self.n_c + i],
                        self.cfg.limits[i].ceiling(line),
                    ),
                    Some(v) => (
                        of_virtual.as_ref()?.get(line, v, v).re,
                        self.cfg.virtual_limits[v].ceiling(line),
                    ),
                };
                let over_db = 10.0 * (m * to_full / ceiling).log10();
                over_db.is_finite().then_some((i, over_db))
            })
            .collect()
    }

    /// The virtual limits, from the same estimate's control spectral matrix
    /// (`w G_cc w^H`), judged as the limit channels are. Runs after every other check
    /// of the segment. `p` is the level as a power factor.
    fn virtual_limit_aborts(&mut self, est: &Estimate, p: f64) -> bool {
        let Some(rows) = &self.virtual_rows else {
            return true;
        };
        let nv = rows.rows();
        let g = match pool::congruence(rows, &est.g_cc, self.band) {
            Ok(g) => g,
            Err(e) => {
                self.abort(MimoTripKind::Plant {
                    message: format!("the virtual limits could not be computed ({e})"),
                });
                return false;
            }
        };
        let mut trip = None;
        for (i, l) in self.cfg.virtual_limits.iter().enumerate() {
            for line in self.band.0..self.band.1 {
                let m = g.get(line, i, i).re;
                if self.state == MimoState::FullLevel {
                    let k = line * nv + i;
                    let t = &mut self.virtual_trace;
                    t.psd_last[k] = m / p;
                    t.psd_highest[k] = t.psd_highest[k].max(m / p);
                }
                if trip.is_some() {
                    continue;
                }
                if let Some(over) = over_limit(m, l.ceiling(line) * p, l.abort_margin_db) {
                    trip = Some(match over {
                        Some(over_db) => MimoTripKind::VirtualLimit {
                            label: l.label.clone(),
                            line,
                            over_db,
                        },
                        None => not_a_number(&format!("virtual limit \"{}\"", l.label), line),
                    });
                }
            }
        }
        if let Some(kind) = trip {
            self.abort(kind);
            return false;
        }
        true
    }

    // --- noise floor and identification ------------------------------------------------

    /// Measure the controls with the drives off: `NoiseFloor -> SysId`.
    pub fn run_noise_floor(&mut self) -> Result<(), MimoError> {
        self.noise_floor_step()?;
        while self.state == MimoState::NoiseFloor {
            self.noise_floor_step()?;
        }
        Ok(())
    }

    /// One segment of the noise floor, then `NoiseFloor -> SysId` once it holds
    /// the frames asked for. A host calls this once per step, so the noise floor
    /// can be shown as it builds and a stop is answered between segments.
    pub fn noise_floor_step(&mut self) -> Result<(), MimoError> {
        if self.state != MimoState::NoiseFloor {
            return Err(MimoError::BadState(format!(
                "the noise floor is measured right after arming; the run is {:?}",
                self.state
            )));
        }
        let want = self.cfg.identification.noise_frames;
        if self.noise_acc.as_ref().map(|e| e.frames).unwrap_or(0) < want {
            let zero = DriveFactor::zeros(self.lines, self.n_d, self.n_d);
            let (seg, drives) = self.play(&zero, None)?;
            if !self.segment_protections(&seg, &vec![0.0; self.n_d]) {
                return Ok(());
            }
            let e = self.estimate(&seg, &drives);
            let acc = merge(self.noise_acc.take(), e);
            if let Ok(v) = self.to_control(&acc.g_cc) {
                self.live.noise = hertzforge_sdm::linalg::diagonals(&v);
            }
            let done = acc.frames >= want;
            self.noise_acc = Some(acc);
            if !done {
                return Ok(());
            }
        }
        let e = self.noise_acc.take().expect("at least one segment");
        self.noise = Some(e.g_cc.clone());
        self.noise_rms = self.band_rms(&e.auto, self.n_c + self.n_l);
        self.note(format!("Noise floor measured over {} frames.", e.frames));
        self.transition(MimoState::SysId);
        Ok(())
    }

    /// The flat, uncorrelated identification drive: each output `vrms` over the
    /// band, independent phases per output.
    fn ident_factor(&self, vrms: &[f64]) -> DriveFactor {
        let n = self.n_d;
        let bw = (self.band.1 - self.band.0) as f64 * self.df_hz;
        let mut f = DriveFactor::zeros(self.lines, n, n);
        for line in self.band.0..self.band.1 {
            for k in 0..n {
                f.data[(line * n + k) * n + k] = ((vrms[k] * vrms[k] / bw).sqrt(), 0.0);
            }
        }
        f
    }

    /// The controls' mean in-band power relative to the reference, dB.
    fn level_vs_reference(&self, g_cc: &HermitianStack) -> Result<f64, MimoError> {
        let v = self.to_control(g_cc)?;
        let (mut m, mut r) = (0.0, 0.0);
        for line in self.band.0..self.band.1 {
            for i in 0..self.n_r {
                m += v.get(line, i, i).re.max(0.0);
                r += self.ref_diag[line * self.n_r + i].max(0.0);
            }
        }
        Ok(if r > 0.0 && m > 0.0 {
            10.0 * (m / r).log10()
        } else {
            f64::NEG_INFINITY
        })
    }

    /// The lag between the drive as synthesized and the response, frames: the peak
    /// of the whitened cross-correlation of drive 0 with the first controls over the
    /// end of the record, on the band ([`crate::estimate::whitened_lag`]). A lag
    /// common to every drive is a pure delay the FRF absorbs; aligning by it keeps
    /// the coherence (an unaligned lag near the frame length destroys it).
    ///
    /// Whitening weighs every line alike, so the peak falls at the response's onset.
    /// The raw correlation of a lightly damped structure peaks wherever its ringing
    /// lines up with the drive: on the 48 x 12 RC plate at 16 384 Hz it returned
    /// 2700 frames against a true 273.
    ///
    /// It runs at the seam after the identification's first segment, while the
    /// station's output buffer drains with nothing feeding it, so it is held to at
    /// most four controls and a 16 384-point window, nine transforms. The direct sum
    /// the FFT search replaced held that seam for about 150 ms at four controls,
    /// longer than a DAQ card's 60 ms buffer lasts, and the output stopped.
    fn measure_lag(&self, seg: &SegmentResult, stream0: &[f64]) -> usize {
        let resp = self.responses(seg);
        let len = resp.first().map(|r| r.len()).unwrap_or(0);
        if len < 256 || stream0.len() < len {
            return 0;
        }
        let offset = stream0.len() - len;
        let longest = self.longest_lag();
        let max_lag = MAX_LAG_FRAMES.min(offset).min(len / 2);
        let controls: Vec<&[f64]> = resp
            .iter()
            .take(self.n_c.min(4))
            .map(|r| r.as_slice())
            .collect();
        let (band, nfft) = (self.band, self.loop_cfg.nfft);
        if longest > MAX_LAG_FRAMES {
            // Such a station holds a segment or more, so it waits for the longer search.
            return crate::estimate::long_whitened_lag(&controls, stream0, band, nfft, longest);
        }
        crate::estimate::whitened_lag(&controls, stream0, band, nfft, max_lag)
    }

    /// System identification (Q34): uncorrelated random on every drive, stepped
    /// from the start level until the controls sit `below_reference_db` under the
    /// reference (never above any drive's identification limit), then recorded for
    /// `frames` Welch frames. Every absolute protection is armed. `SysId -> Gate`,
    /// or `Aborted` with the trip recorded (and `Ok`).
    pub fn run_identification(&mut self) -> Result<(), MimoError> {
        self.identification_step()?;
        while self.state == MimoState::SysId {
            self.identification_step()?;
        }
        Ok(())
    }

    /// One segment of the identification: a step of the level search, or a
    /// segment of the record; the last adopts it (`SysId -> Gate`). A host calls
    /// this once per step, so the plant can be shown as it builds.
    pub fn identification_step(&mut self) -> Result<(), MimoError> {
        if self.state != MimoState::SysId {
            return Err(MimoError::BadState(format!(
                "identification follows the noise floor; the run is {:?}",
                self.state
            )));
        }
        let id = self.cfg.identification;
        let target = -id.below_reference_db;
        let mut run = self.ident_run.take().unwrap_or_else(|| IdentRun {
            vrms: vec![id.start_vrms; self.n_d],
            unheard: self.segments_behind(self.plant_loop.as_ref().map_or(0, |p| p.held_frames())),
            steps: 0,
            acc: None,
            recording: false,
        });
        if !run.recording {
            // A step of the level search.
            let factor = self.ident_factor(&run.vrms);
            if run.steps == 0 && run.unheard == 0 {
                self.need_lag = true;
            }
            let (seg, drives) = self.play(&factor, None)?;
            let rms = Self::record_rms(&drives);
            if !self.segment_protections(&seg, &rms) {
                return Ok(());
            }
            let e = self.estimate(&seg, &drives);
            if !self.limit_aborts(&e, 0.0) {
                return Ok(());
            }
            if run.unheard > 0 {
                run.unheard -= 1;
                self.ident_run = Some(run);
                return Ok(());
            }
            let level = self.level_vs_reference(&e.g_cc)?;
            run.steps += 1;
            let behind = self.segments_behind(self.lag_frames);
            if run.steps == 1 && behind > 0 {
                self.note(format!(
                    "The inputs hear the drive {:.2} s after it is worked out, longer than a \
                     loop. A new level or drive is judged {behind} loops after it is played.",
                    self.lag_frames as f64 / self.loop_cfg.fs_hz.max(1.0)
                ));
            }
            self.show_identification(&e, false);
            if (level - target).abs() <= id.tolerance_db {
                run.acc = Some(e);
                run.recording = true;
            } else {
                let at_limit = run
                    .vrms
                    .iter()
                    .zip(&self.cfg.drives)
                    .all(|(v, d)| *v >= d.pretest_max_vrms * (1.0 - 1e-9));
                if (level < target && at_limit) || run.steps >= id.max_steps || !level.is_finite() {
                    let msg = format!(
                        "the controls reached {level:.1} dB against the reference after {} \
                         steps, short of {target:.1} dB within {:.1} dB, with each drive at \
                         most at its identification limit; raise the identification limits or \
                         check the wiring and sensitivities",
                        run.steps, id.tolerance_db
                    );
                    self.drive_discontinuity();
                    self.note(msg.clone());
                    return Err(MimoError::IdentUnreachable(msg));
                }
                let gain = 10f64.powf(((target - level) / 20.0).clamp(-1.0, 1.0));
                for (v, d) in run.vrms.iter_mut().zip(&self.cfg.drives) {
                    *v = (*v * gain).min(d.pretest_max_vrms);
                }
                run.unheard = self.segments_behind(self.lag_frames);
            }
            self.ident_run = Some(run);
            return Ok(());
        }
        // A segment of the record.
        if run.acc.as_ref().map(|e| e.frames).unwrap_or(0) < id.frames {
            let factor = self.ident_factor(&run.vrms);
            let (seg, drives) = self.play(&factor, None)?;
            let rms = Self::record_rms(&drives);
            if !self.segment_protections(&seg, &rms) {
                return Ok(());
            }
            let e = self.estimate(&seg, &drives);
            if !self.limit_aborts(&e, 0.0) {
                return Ok(());
            }
            let acc = merge(run.acc.take(), e);
            let done = acc.frames >= id.frames;
            if !done {
                self.show_identification(&acc, true);
                run.acc = Some(acc);
                self.ident_run = Some(run);
                return Ok(());
            }
            run.acc = Some(acc);
        }
        let e = run.acc.take().expect("identification record");
        // Nothing feeds the outputs from here until the loop engages: the
        // matrices are solved, the gate may hold for the operator and the law's
        // first solve may take seconds. Stop the station now, with its
        // controlled ramp to zero, so the outputs sit at zero through all of
        // it. Left running, the output buffer runs dry within its lookahead and
        // a DAQ card then holds its last identification sample on the wire.
        self.drive_discontinuity();
        self.note(
            "Identification is recorded: the outputs are ramped to zero and stopped until the \
             loop engages.",
        );
        self.show_identification(&e, false);
        let level = self.level_vs_reference(&e.g_cc)?;
        self.finish_identification(e, run.vrms, level, run.steps)?;
        Ok(())
    }

    /// The identification so far, for the screen: the controls' PSD, and with
    /// `plant` the FRF, its condition number and the multiple coherence. A
    /// failure here only leaves the screen as it was.
    fn show_identification(&mut self, e: &Estimate, plant: bool) {
        if let Ok(v) = self.to_control(&e.g_cc) {
            self.live.response = hertzforge_sdm::linalg::diagonals(&v);
        }
        if !plant {
            return;
        }
        if let Ok(p) = self.plant_estimate(e) {
            self.live.frf = Some(p.frf_law);
            self.live.condition = p.condition;
            self.live.coherence = p.coherence;
        }
    }

    /// The FRF from the drives to every response, the controls' multiple
    /// coherence, the FRF the law sees and its condition number, from an
    /// identification estimate.
    fn plant_estimate(&self, e: &Estimate) -> Result<PlantEstimate, MimoError> {
        let frf = la(pool::h1_frf(
            &e.g_rd,
            &e.g_dd,
            Regularization::None,
            self.band,
        ))?;
        let g_cd = e.g_cd(self.n_c);
        let g_vv = self.to_control(&e.g_cc)?;
        let g_vd = self.csd_to_control(&g_cd)?;
        let coherence = la(pool::multiple_coherence(
            &g_vv,
            &g_vd,
            &e.g_dd,
            Regularization::None,
            self.band,
        ))?;
        let h_c = crate::estimate::rows(&frf, 0..self.n_c);
        let frf_law = self.frf_to_law(&h_c)?;
        let condition = la(pool::condition_numbers(&frf_law, self.band))?;
        Ok(PlantEstimate {
            frf,
            coherence,
            frf_law,
            condition,
        })
    }

    fn finish_identification(
        &mut self,
        e: Estimate,
        vrms: Vec<f64>,
        level_db: f64,
        steps: usize,
    ) -> Result<(), MimoError> {
        let PlantEstimate {
            frf,
            coherence,
            condition,
            ..
        } = self.plant_estimate(&e)?;
        let set = IdentificationSet {
            setup_hash: self.setup_hash(),
            frf,
            g_cc: e.g_cc,
            g_rd: e.g_rd,
            g_dd: e.g_dd,
            noise: self
                .noise
                .clone()
                .unwrap_or_else(|| HermitianStack::zeros(self.lines, self.n_c)),
            coherence,
            condition,
            drive_vrms: vrms,
            level_db,
            frames: e.frames,
            steps,
            lag_frames: self.lag_frames,
        };
        self.adopt_identification(set, false)
    }

    /// The identified response at every limit: the limit channels' rows, then each
    /// virtual limit's weights times the controls' rows. One that is not finite in
    /// the band is refused, so no run engages with a limit it cannot predict.
    fn limit_frf(&self, frf: &MatrixStack, h_c: &MatrixStack) -> Result<MatrixStack, MimoError> {
        let channels = crate::estimate::rows(frf, self.n_c..self.n_c + self.n_l);
        let Some(rows) = &self.virtual_rows else {
            return Ok(channels);
        };
        let combined = la(pool::frf_transform(rows, h_c, None, self.band))?;
        let nv = rows.rows();
        let mut out = MatrixStack::zeros(self.lines, self.n_l + nv, self.n_d);
        for line in self.band.0..self.band.1 {
            for d in 0..self.n_d {
                for i in 0..self.n_l {
                    out.set(line, i, d, channels.get(line, i, d));
                }
                for i in 0..nv {
                    let v = combined.get(line, i, d);
                    if !(v.re.is_finite() && v.im.is_finite()) {
                        return Err(MimoError::Blocked(format!(
                            "the identified response of virtual limit \"{}\" is not a number on \
                             line {line}, so the limit cannot be kept; identify again",
                            self.cfg.virtual_limits[i].label
                        )));
                    }
                    out.set(line, self.n_l + i, d, v);
                }
            }
        }
        Ok(out)
    }

    fn adopt_identification(
        &mut self,
        set: IdentificationSet,
        loaded: bool,
    ) -> Result<(), MimoError> {
        let h_c = crate::estimate::rows(&set.frf, 0..self.n_c);
        let h_l = self.limit_frf(&set.frf, &h_c)?;
        let frf_law = self.frf_to_law(&h_c)?;
        if self.n_r > self.n_u {
            let ach = la(pool::projection_achievable(
                &frf_law,
                &self.reference,
                Regularization::None,
                self.band,
            ))?;
            self.achievable_diag = hertzforge_sdm::linalg::diagonals(&ach);
            self.achievable = Some(Arc::new(ach));
        }
        self.live.frf = None;
        self.live.condition = Vec::new();
        self.live.coherence = Vec::new();
        self.coherence = set.coherence.clone();
        self.condition = set.condition.clone();
        self.frf_c = Some(h_c);
        self.frf_l = Some(h_l);
        self.frf_law = Some(frf_law);
        self.noise = Some(set.noise.clone());
        self.lag_frames = set.lag_frames;
        self.ident_loaded = loaded;
        self.note(format!(
            "Identification {}: {} frames, controls at {:.1} dB against the reference, lag {} \
             frames.",
            if loaded { "loaded" } else { "measured" },
            set.frames,
            set.level_db,
            set.lag_frames
        ));
        if let Some(r) = self.records.as_mut() {
            match r.write_identification(&set) {
                Ok(p) => self.log.push(MimoEventKind::Record { path: p }),
                Err(e) => self.faults.push(format!("identification record: {e}")),
            }
        }
        self.ident = Some(set);
        self.gate = Some(self.gate_report());
        self.transition(MimoState::Gate);
        Ok(())
    }

    /// Take the controls at positions `drop` (in the configured control order) out
    /// of control at the gate, with the operator's words: each is still measured
    /// and recorded (as a monitor), the reference and its tolerances are reduced to
    /// the controls kept, and the identification is adopted again on them, so the
    /// gate is judged afresh. Physical control only: under virtual control every
    /// control channel feeds the degrees of freedom through the response
    /// transformation, which is changed in the setup instead.
    pub fn exclude_controls(&mut self, drop: &[usize], ack: &str) -> Result<(), MimoError> {
        if self.state != MimoState::Gate {
            return Err(MimoError::BadState(format!(
                "a control is excluded at the identification gate; the run is {:?}",
                self.state
            )));
        }
        if self.held {
            return Err(MimoError::Blocked(
                "the run holds a stored model, which was checked with every control; to take a \
                 control out, change the setup and load the model again"
                    .into(),
            ));
        }
        if ack.trim().is_empty() {
            return Err(MimoError::Blocked(
                "excluding a control needs the operator's reason in words".into(),
            ));
        }
        if !matches!(self.cfg.control_space, ControlSpace::Physical) {
            return Err(MimoError::Blocked(
                "under virtual control every control channel feeds the degrees of freedom; \
                 change the response transformation in the setup instead"
                    .into(),
            ));
        }
        let mut drop: Vec<usize> = drop.to_vec();
        drop.sort_unstable();
        drop.dedup();
        if let Some(bad) = drop.iter().find(|&&i| i >= self.n_c) {
            return Err(MimoError::Blocked(format!(
                "there is no control at position {bad}; the test has {} controls",
                self.n_c
            )));
        }
        let keep: Vec<usize> = (0..self.n_c).filter(|i| !drop.contains(i)).collect();
        if keep.is_empty() || drop.is_empty() {
            return Err(MimoError::Blocked(
                "name at least one control to exclude and keep at least one to control".into(),
            ));
        }
        // A virtual limit reads the control: without it the limit would be another one.
        for l in &self.cfg.virtual_limits {
            let reads = |i: usize| {
                (0..l.weights.lines()).any(|k| l.weights.get(k, 0, i) != C64::new(0.0, 0.0))
            };
            if let Some(&i) = drop.iter().find(|&&i| reads(i)) {
                return Err(MimoError::Blocked(format!(
                    "virtual limit \"{}\" is computed from control channel {}; change the limit \
                     in the setup before excluding that control",
                    l.label, self.cfg.controls[i]
                )));
            }
        }
        let set = self.ident.clone().ok_or_else(|| {
            MimoError::BadState("there is no identification set to reduce".into())
        })?;
        let (lines, n_c, n_l) = (self.lines, self.n_c, self.n_l);
        // The rows kept: the kept controls, then every limit channel.
        let rows: Vec<usize> = keep.iter().copied().chain(n_c..n_c + n_l).collect();
        let pick_h = |g: &HermitianStack, idx: &[usize]| {
            let mut out = HermitianStack::zeros(g.lines(), idx.len());
            for line in 0..g.lines() {
                for (r, &i) in idx.iter().enumerate() {
                    for (c, &j) in idx.iter().enumerate().skip(r) {
                        out.set(line, r, c, g.get(line, i, j));
                    }
                }
            }
            out
        };
        let pick_rows = |m: &MatrixStack, idx: &[usize]| {
            let (l, _, cols) = m.dims();
            let mut out = MatrixStack::zeros(l, idx.len(), cols);
            for line in 0..l {
                for (r, &i) in idx.iter().enumerate() {
                    for c in 0..cols {
                        out.set(line, r, c, m.get(line, i, c));
                    }
                }
            }
            out
        };
        let pick_lines = |v: &[f64], n: usize| -> Vec<f64> {
            if v.len() != lines * n {
                return v.to_vec();
            }
            (0..lines)
                .flat_map(|l| keep.iter().map(move |&i| v[l * n + i]))
                .collect()
        };
        // The configuration and the reference, on the controls kept.
        let excluded: Vec<u32> = drop.iter().map(|&i| self.cfg.controls[i]).collect();
        let t = &self.cfg.reference.tolerances;
        let tolerances = hertzforge_sdm::law::Tolerances {
            alarm_upper: pick_lines(&t.alarm_upper, n_c),
            alarm_lower: pick_lines(&t.alarm_lower, n_c),
            abort_upper: pick_lines(&t.abort_upper, n_c),
            abort_lower: pick_lines(&t.abort_lower, n_c),
        };
        let law_factory =
            if hertzforge_random_laws::BuiltinMimo::from_id(&self.cfg.law.id).is_some() {
                Some(
                    crate::law::builtin_factory(&self.cfg.law, keep.len()).map_err(|e| {
                        MimoError::Law(format!(
                    "the law's parameters do not fit {} controls ({e}); change the per-control \
                     parameters in the setup instead",
                    keep.len()
                ))
                    })?,
                )
            } else {
                None
            };
        self.live.response = pick_lines(&self.live.response, n_c);
        self.live.noise = pick_lines(&self.live.noise, n_c);
        self.cfg.controls = keep.iter().map(|&i| self.cfg.controls[i]).collect();
        self.cfg.reference.sdm = pick_h(&self.cfg.reference.sdm, &keep);
        self.cfg.reference.tolerances = tolerances.clone();
        self.reference = pick_h(&self.reference, &keep);
        self.reference_shared = Arc::new(self.reference.clone());
        self.tolerances_shared = Arc::new(tolerances);
        self.ref_diag = hertzforge_sdm::linalg::diagonals(&self.reference);
        self.achievable_diag = self.ref_diag.clone();
        self.achievable = None;
        self.response_slots = keep
            .iter()
            .map(|&i| self.response_slots[i])
            .chain(self.response_slots[n_c..].iter().copied())
            .collect();
        for l in &mut self.cfg.virtual_limits {
            let mut w = MatrixStack::zeros(l.weights.lines(), 1, keep.len());
            for line in 0..w.lines() {
                for (c, &i) in keep.iter().enumerate() {
                    w.set(line, 0, c, l.weights.get(line, 0, i));
                }
            }
            l.weights = w;
        }
        self.virtual_rows = stack_rows(&self.cfg.virtual_limits, lines);
        self.n_c = keep.len();
        self.n_r = keep.len();
        self.ls.div_streak = vec![0; self.n_r];
        self.ls.div_best = vec![f64::INFINITY; self.n_r];
        if let Some(f) = law_factory {
            self.law_factory = Some(f);
        }
        // The identification on the controls kept; its coherence and conditioning
        // are judged again.
        let frf = pick_rows(&set.frf, &rows);
        let h_c = crate::estimate::rows(&frf, 0..self.n_c);
        let condition = la(pool::condition_numbers(&h_c, self.band))?;
        let reduced = IdentificationSet {
            setup_hash: setup_hash_of(&self.cfg, &self.table, self.lines, self.df_hz),
            g_cc: pick_h(&set.g_cc, &keep),
            g_rd: pick_rows(&set.g_rd, &rows),
            noise: pick_h(&set.noise, &keep),
            coherence: pick_lines(&set.coherence, n_c),
            condition,
            frf,
            ..set
        };
        for ch in &excluded {
            self.log.push(MimoEventKind::ControlExcluded {
                channel_index: *ch,
                ack: ack.into(),
            });
        }
        self.note(format!(
            "Control channel{} {} excluded at the gate and kept as a monitor; {} controls remain.",
            if excluded.len() == 1 { "" } else { "s" },
            excluded
                .iter()
                .map(u32::to_string)
                .collect::<Vec<_>>()
                .join(", "),
            self.n_c
        ));
        let loaded = self.ident_loaded;
        self.adopt_identification(reduced, loaded)
    }

    /// The control channels taken out of control at the gate, by table index.
    pub fn excluded_controls(&self) -> Vec<u32> {
        self.log
            .events()
            .iter()
            .filter_map(|e| match &e.kind {
                MimoEventKind::ControlExcluded { channel_index, .. } => Some(*channel_index),
                _ => None,
            })
            .collect()
    }

    /// Load an identification set from an earlier run on the same setup, skipping
    /// the noise floor and the identification: `NoiseFloor -> Gate`. Refused when
    /// the setup hash differs.
    pub fn load_identification(&mut self, set: IdentificationSet) -> Result<(), MimoError> {
        if self.state != MimoState::NoiseFloor {
            return Err(MimoError::BadState(format!(
                "an identification set is loaded right after arming; the run is {:?}",
                self.state
            )));
        }
        let want = self.setup_hash();
        if set.setup_hash != want {
            return Err(MimoError::Blocked(format!(
                "the identification set was measured on another setup (hash {}, this setup {}); \
                 run the identification again",
                set.setup_hash, want
            )));
        }
        if set.frf.dims() != (self.lines, self.n_c + self.n_l, self.n_d) {
            return Err(MimoError::Blocked(
                "the identification set does not fit this test's grid or channels; run the \
                 identification again"
                    .into(),
            ));
        }
        self.adopt_identification(set, true)
    }

    /// Research: at the gate, after the identification was measured, replace the
    /// identification's frequency response with `frf` (physical, responses by drives,
    /// every line) and adopt the set again, so the gate is judged afresh on it and the
    /// law's first solve uses it. Everything else the identification measured (its
    /// response, coherence, noise floor, level and lag) is kept; the condition numbers
    /// are recomputed from `frf`. The same checks as [`Self::load_identification`]
    /// apply (setup and size); the set is then marked loaded.
    pub fn replace_identification_frf(
        &mut self,
        frf: MatrixStack,
        source: &str,
    ) -> Result<(), MimoError> {
        if self.state != MimoState::Gate {
            return Err(MimoError::BadState(format!(
                "a frequency response replaces the identification's at the gate; the run is {:?}",
                self.state
            )));
        }
        if self.held {
            return Err(MimoError::Blocked(
                "the run holds a stored model, and nothing replaces its frequency response".into(),
            ));
        }
        let mut set = self.ident.clone().ok_or_else(|| {
            MimoError::BadState("there is no identification set to replace".into())
        })?;
        let want = self.setup_hash();
        if set.setup_hash != want {
            return Err(MimoError::Blocked(format!(
                "the identification set was measured on another setup (hash {}, this setup {})",
                set.setup_hash, want
            )));
        }
        if frf.dims() != (self.lines, self.n_c + self.n_l, self.n_d) {
            return Err(MimoError::Blocked(
                "the frequency response does not fit this test's grid or channels".into(),
            ));
        }
        let h_c = crate::estimate::rows(&frf, 0..self.n_c);
        let frf_law = self.frf_to_law(&h_c)?;
        set.condition = la(pool::condition_numbers(&frf_law, self.band))?;
        set.frf = frf;
        self.note(format!(
            "Identification frequency response replaced from {source}."
        ));
        self.adopt_identification(set, true)
    }

    /// The setup hash: FNV-1a over the channel roles and sensitivities, the
    /// transformations, the drives and the grid. A loaded identification set must
    /// carry the same.
    pub fn setup_hash(&self) -> String {
        setup_hash_of(&self.cfg, &self.table, self.lines, self.df_hz)
    }

    fn gate_report(&self) -> GateReport {
        let (lo, hi) = self.band;
        let n = self.n_r;
        let coherence: Vec<f64> = (0..n)
            .map(|i| {
                let s: f64 = (lo..hi).map(|l| self.coherence[l * n + i]).sum();
                s / (hi - lo) as f64
            })
            .collect();
        let g = self.cfg.gates;
        let low: Vec<usize> = (0..n)
            .filter(|&i| coherence[i] < g.coherence_threshold)
            .collect();
        let ill: Vec<usize> = (lo..hi)
            .filter(|&l| self.condition[l].is_nan() || self.condition[l] > g.condition_threshold)
            .collect();
        let worst = (lo..hi).map(|l| self.condition[l]).fold(0.0f64, |a, b| {
            if b.is_nan() {
                f64::INFINITY
            } else {
                a.max(b)
            }
        });
        GateReport {
            passed: low.is_empty() && ill.is_empty(),
            coherence,
            coherence_threshold: g.coherence_threshold,
            low_coherence: low,
            ill_conditioned_lines: ill,
            condition_threshold: g.condition_threshold,
            worst_condition: worst,
        }
    }

    // --- gate, prediction, engage ----------------------------------------------------

    /// Go on: from `Gate` to `Predict` (a failed gate needs an override first);
    /// from `Predict` to `Engaged` (a prediction over a ceiling needs an override
    /// first).
    pub fn proceed(&mut self) -> Result<(), MimoError> {
        match self.state {
            MimoState::Gate => {
                let passed = self.gate.as_ref().map(|g| g.passed).unwrap_or(false);
                if !passed && !self.acknowledged.iter().any(|a| a == "gate") {
                    return Err(MimoError::Blocked(
                        "the identification gate did not pass (low coherence or ill-conditioned \
                         lines); acknowledge an override or change the setup"
                            .into(),
                    ));
                }
                self.predict()
            }
            MimoState::Predict => {
                let breach = self
                    .prediction
                    .as_ref()
                    .map(|p| !p.breaches.is_empty())
                    .unwrap_or(true);
                if breach && !self.acknowledged.iter().any(|a| a == "prediction") {
                    return Err(MimoError::Blocked(
                        "the predicted drive is over a ceiling on at least one output; change \
                         the law, its parameters or the setup, or acknowledge an override (the \
                         ceilings still hold the drive)"
                            .into(),
                    ));
                }
                self.engage();
                Ok(())
            }
            s => Err(MimoError::BadState(format!(
                "proceed applies at the gate and the prediction; the run is {s:?}"
            ))),
        }
    }

    fn law_budget_s(&self) -> f64 {
        self.cfg.law_guards.budget_fraction * self.loop_cfg.segment_seconds()
    }

    /// The budget of the law's first solve, which runs once with the outputs
    /// stopped.
    fn seed_budget_s(&self) -> f64 {
        self.cfg.seed_budget_s
    }

    fn setup(&self) -> MimoSetup {
        MimoSetup {
            controls: self.n_r,
            drives: self.n_u,
            lines: self.lines,
            df_hz: self.df_hz,
            band: self.band,
            reference: self.reference.clone(),
            tolerances: self.cfg.reference.tolerances.clone(),
        }
    }

    /// Build the law and seed it against the identification set; the prediction
    /// follows. `Gate -> Predict`.
    fn predict(&mut self) -> Result<(), MimoError> {
        let factory = self.law_factory.clone().ok_or_else(|| {
            MimoError::Law(format!(
                "no factory for law `{}`; choose a built-in law or resolve the law file through \
                 the catalog",
                self.cfg.law.id
            ))
        })?;
        let setup = self.setup();
        let budgets = LawBudgets {
            call: std::time::Duration::from_secs_f64(self.law_budget_s().max(1e-3)),
            seed: std::time::Duration::from_secs_f64(self.seed_budget_s().max(1e-3)),
        };
        let law = factory
            .build(&setup, budgets)
            .map_err(|e| MimoError::Law(e.to_string()))?;
        let shape = MimoShape::of(self.n_r, self.n_u);
        if !law.shapes().contains(&shape) {
            return Err(MimoError::Law(format!(
                "the law does not support a test of {} controls and {} drives ({shape:?}); \
                 choose another law",
                self.n_r, self.n_u
            )));
        }
        if self.cfg.frf_mode == FrfMode::Update && !law.needs().contains(&MimoInput::LoopSpectra) {
            return Err(MimoError::Law(
                "the law does not measure the FRF during the run; hold the FRF from System ID, \
                 or choose a law that updates it"
                    .into(),
            ));
        }
        self.law_needs = law.needs().to_vec();
        self.law_bands = law
            .control_bands()
            .and_then(|bands| checked_bands(&bands, self.band));
        let id = factory.identity();
        self.law_line = Some(LawLine {
            id: self.cfg.law.id.clone(),
            name: id.name,
            version: id.version,
            sha256: id.sha256,
            parameters: factory
                .params()
                .iter()
                .map(|p| format!("{}={:?}", p.key, p.value))
                .collect(),
        });
        self.law = Some(law);
        if let (Some(r), Some(line)) = (self.records.as_mut(), self.law_line.as_ref()) {
            let record = crate::records::LawRecord {
                id: line.id.clone(),
                name: line.name.clone(),
                version: line.version.clone(),
                sha256: line.sha256.clone(),
                builtin: line.sha256.is_empty(),
                params: factory
                    .params()
                    .iter()
                    .map(crate::records::param_json)
                    .collect(),
                file: None,
                catalog_path: None,
                parameters: line.parameters.clone(),
            };
            if let Err(e) = r.write_law_record(record, self.law_file.as_deref()) {
                self.faults.push(format!("law record: {e}"));
            }
        }
        // The seed: the identification response referred to the reference's level.
        let set = self.ident.clone().ok_or_else(|| {
            MimoError::BadState("there is no identification set to seed the law with".into())
        })?;
        let mut resp = self.to_control(&set.g_cc)?;
        let k = 10f64.powf(-set.level_db / 10.0);
        if k.is_finite() {
            let _ = resp.scale_lines(&vec![k; self.lines]);
        }
        let t0 = Instant::now();
        let out = self.call_law(0, &resp, f64::from(2 * set.frames as u32), None, None);
        let took_s = t0.elapsed().as_secs_f64();
        let out = match out {
            Ok(o) => o,
            Err(m) if m.reason == MimoFaultReason::OverBudget => {
                return Err(MimoError::Law(format!(
                    "the law's first solve ran past its budget of {:.0} s ({}), so it was not \
                     used and nothing was driven; choose a faster law or parameters",
                    self.seed_budget_s(),
                    m.detail
                )))
            }
            Err(m) => {
                return Err(MimoError::Law(format!(
                    "the law's seed was not usable: {}; change the law or its parameters",
                    m.words()
                )))
            }
        };
        self.note(format!(
            "The law's first solve took {took_s:.1} s of its {:.0} s budget, with the outputs \
             stopped.",
            self.seed_budget_s()
        ));
        self.prediction_from(out, 0)?;
        self.transition(MimoState::Predict);
        Ok(())
    }

    /// Feed the predicted response back to the law as if measured, to see where a
    /// closed-loop law settles before anything drives at test level.
    pub fn iterate_prediction(&mut self) -> Result<(), MimoError> {
        if self.state != MimoState::Predict {
            return Err(MimoError::BadState(format!(
                "the prediction is iterated in the prediction step; the run is {:?}",
                self.state
            )));
        }
        let frf = self
            .frf_law
            .clone()
            .ok_or_else(|| MimoError::BadState("no FRF".into()))?;
        let pred = la(pool::response_from_drive(
            &frf,
            &self.ls.law_drive,
            self.band,
        ))?;
        let it = self.prediction.as_ref().map(|p| p.iterations).unwrap_or(0) + 1;
        let dof = 2.0 * self.cfg.estimation.frames_per_loop as f64;
        let out = self
            .call_law(u64::from(it), &pred, dof, None, None)
            .map_err(|m| {
                MimoError::Law(format!("the iterated prediction failed: {}", m.words()))
            })?;
        self.prediction_from(out, it)
    }

    /// Guard a proposed drive and make the prediction from it.
    fn prediction_from(&mut self, out: MimoLoopOutputs, iterations: u32) -> Result<(), MimoError> {
        let mut drive_u = out.drive;
        let rep = guards::check_output(&mut drive_u, self.lines, self.n_u, self.band)
            .map_err(|(f, d)| MimoError::Law(format!("{} ({d})", f.words())))?;
        let requested = self.expand_drive(&drive_u)?;
        let req_rms = guards::drive_rms(&requested, self.band, self.df_hz);
        let ceilings: Vec<f64> = self.cfg.drives.iter().map(|d| d.ceiling_vrms).collect();
        let breaches: Vec<usize> = (0..self.n_d)
            .filter(|&k| req_rms[k] > ceilings[k])
            .collect();
        let mut played = requested;
        let cf = guards::apply_ceilings(&mut played, self.band, self.df_hz, &ceilings);
        self.ls.limit_margins = self.limit_margins_of(&played);
        let limited = self.apply_limits(&mut played);
        let (drive_accel_rms, accel_control, accel_psd) = self.drive_accelerations(&played);
        let feasibility = if accel_psd.is_empty() {
            Vec::new()
        } else {
            self.feasibility_rows(&accel_psd)
        };
        let frf = self.frf_law.clone().expect("identified");
        let played_u = self.reduce_drive(&played)?;
        let resp = la(pool::response_from_drive(&frf, &played_u, self.band))?;
        let (err, _, _) = self.errors_of(&resp, false);
        let unreachable_db: Vec<f64> = (0..self.n_r)
            .map(|i| {
                let (mut a, mut r) = (0.0, 0.0);
                for l in self.band.0..self.band.1 {
                    a += self.achievable_diag[l * self.n_r + i];
                    r += self.ref_diag[l * self.n_r + i];
                }
                if a > 0.0 && r > 0.0 {
                    10.0 * (a / r).log10()
                } else {
                    0.0
                }
            })
            .collect();
        self.guards_last = GuardSummary {
            repair: rep,
            capped: 0,
            ceiling_bound: cf.bound,
            limited_lines: limited.lines,
            peak_change_db: 0.0,
            virtual_limits: self.virtual_limits_acted(&limited),
        };
        self.ls.held_by = limited.held_by();
        self.ls.law_drive = drive_u;
        self.ls.drive_full = played;
        self.ls.diagnostics = out.diagnostics;
        self.prediction = Some(Prediction {
            drive_rms: req_rms,
            ceilings,
            breaches,
            error_db: err,
            iterations,
            has_achievable: self.n_r > self.n_u,
            unreachable_db,
            drive_accel_rms,
            accel_control,
            feasibility,
        });
        Ok(())
    }

    /// Engage: `Predict -> Engaged`. With a soft start (single-output Random's
    /// rule) the loop takes hold `soft_start_db` below the lowest scheduled level
    /// and ramps up to the start level; the first rung's dwell begins when it is
    /// reached, and until then the envelope is judged with relaxed bands.
    fn engage(&mut self) {
        self.drive_discontinuity();
        self.ls.settle = self.cfg.protections.settle_loops;
        self.ls.est = None;
        self.ls.est_loops = 0;
        self.kinematic = self.build_kinematic();
        self.level_index = 0;
        let start = self.cfg.schedule.start_db;
        let lowest = self
            .cfg
            .schedule
            .table_db
            .iter()
            .copied()
            .fold(start, f64::min);
        let soft = self.cfg.soft_start_db.max(0.0);
        if soft > 0.0 {
            let floor = lowest - soft;
            self.soft_start_floor_db = Some(floor);
            self.set_level_now(floor);
            self.ramp.set(floor);
            self.level_target_db = start;
            let ramp_s = if self.cfg.level_ramp_s > f64::EPSILON {
                self.cfg.level_ramp_s
            } else {
                crate::config::DEFAULT_SOFT_START_S
            };
            let rate = ((start - floor).abs() / ramp_s).max(0.1);
            self.ramp.ramp_to(start, rate);
            self.note(format!(
                "Soft start: engaging at {floor:.1} dB ({soft:.0} dB below the lowest scheduled \
                 level) and ramping to {start:.1} dB over {ramp_s:.0} s; envelope bands widened \
                 by {:.0} dB until the start level is reached.",
                self.cfg.soft_start_relax_db
            ));
        } else {
            self.soft_start_floor_db = None;
            self.set_level_now(start);
            self.level_target_db = start;
            self.ramp.set(start);
        }
        self.elapsed_at_level_s = 0.0;
        self.transition(MimoState::Engaged);
        if self.cfg.schedule.mode == RunMode::Auto {
            // Start on the first rung at or above the start level.
            self.level_index = self
                .cfg
                .schedule
                .table_db
                .iter()
                .position(|&l| l >= start - 1e-9)
                .unwrap_or(0);
        }
    }

    fn set_level_now(&mut self, level_db: f64) {
        let from = self.schedule_level_db;
        if from.is_finite() && (level_db - from).abs() > 1e-12 {
            let p = 10f64.powf((level_db - from) / 10.0);
            if let Some(e) = self.ls.est.as_mut() {
                e.scale(p);
            }
        }
        self.schedule_level_db = level_db;
    }

    /// Command a level (the ladder, or an operator step): ramped over
    /// `level_ramp_s` while the loop drives, instant otherwise.
    pub fn set_level(&mut self, level_db: f64, auto: bool) {
        let level_db = level_db.min(0.0);
        let from = self.schedule_level_db;
        self.level_target_db = level_db;
        let driving = matches!(self.state, MimoState::Engaged | MimoState::FullLevel);
        if driving && self.cfg.level_ramp_s > f64::EPSILON && (level_db - from).abs() > 1e-9 {
            let rate = ((level_db - from).abs() / self.cfg.level_ramp_s).max(0.1);
            self.ramp.ramp_to(level_db, rate);
        } else {
            if driving && (level_db - from).abs() > 1e-9 {
                self.level_changed(from);
            }
            self.set_level_now(level_db);
            self.ramp.set(level_db);
        }
        self.elapsed_at_level_s = 0.0;
        self.log.push(MimoEventKind::LevelChange {
            from_db: from,
            to_db: level_db,
            auto,
        });
    }

    /// The soft start's level while it climbs, if it is still climbing.
    pub fn soft_start_floor_db(&self) -> Option<f64> {
        self.soft_start_floor_db
    }

    /// Extra dB on the envelope's bands now: the soft start's relaxation while it
    /// is still below the start level, else 0.
    fn envelope_relax_db(&self) -> f64 {
        match self.soft_start_floor_db {
            Some(_) if self.schedule_level_db < self.cfg.schedule.start_db - 1e-9 => {
                self.cfg.soft_start_relax_db.max(0.0)
            }
            _ => 0.0,
        }
    }

    fn maybe_advance_auto(&mut self) {
        // The soft start ends where the climb reaches the start level; the first
        // rung's dwell is counted from there.
        if self.soft_start_floor_db.is_some()
            && self.schedule_level_db >= self.cfg.schedule.start_db - 1e-9
        {
            self.soft_start_floor_db = None;
            self.elapsed_at_level_s = 0.0;
            self.note("Soft start done: at the start level.".to_owned());
            return;
        }
        if self.soft_start_floor_db.is_some() {
            return;
        }
        if self.state != MimoState::Engaged || self.cfg.schedule.mode != RunMode::Auto {
            return;
        }
        if self.start_waits()
            || self.start_gives_up()
            || self.elapsed_at_level_s < self.cfg.schedule.dwell_for(self.level_index)
        {
            return;
        }
        if self.level_index + 1 < self.cfg.schedule.table_db.len() {
            // A level nobody has heard is not left for a higher one.
            if !self.ls.level_is_heard {
                return;
            }
            self.level_index += 1;
            self.start_level_left();
            let next = self.cfg.schedule.table_db[self.level_index];
            self.set_level(next, true);
        } else if self.schedule_level_db >= -1e-9 {
            self.transition(MimoState::FullLevel);
            self.elapsed_at_level_s = 0.0;
        }
    }

    /// A controlled stop: the drive ramps down over `shutdown_ramp_s`, then the run
    /// stops. Immediate when nothing drives or no ramp is set.
    pub fn request_stop(&mut self) -> Result<(), MimoError> {
        if matches!(self.state, MimoState::Engaged | MimoState::FullLevel)
            && self.ramp.request_stop().is_some()
        {
            self.level_target_db = self.ramp.target_db();
            self.note(format!(
                "Controlled stop: ramping down over {:.1} s, then stopping.",
                self.cfg.shutdown_ramp_s
            ));
            return Ok(());
        }
        self.stop();
        Ok(())
    }

    /// Stop now (clean): `Stopped`, unless already aborted.
    pub fn stop(&mut self) {
        if let Some(p) = self.plant_loop.as_mut() {
            p.suspend();
        }
        if self.state != MimoState::Aborted {
            self.transition(MimoState::Stopped);
        }
        // After the transition, so the report records the state the run ended in.
        self.finish_records();
    }

    /// The operator's abort: the drive to zero at once.
    pub fn abort_now(&mut self, why: &str) {
        match requested_end(why) {
            Some(abort) => self.log.push(MimoEventKind::RequestedEnd { abort }),
            None => self.note(format!("Abort command: {why}")),
        }
        self.end_aborted();
    }

    fn end_aborted(&mut self) {
        if let Some(p) = self.plant_loop.as_mut() {
            p.suspend();
        }
        self.transition(MimoState::Aborted);
        self.finish_records();
    }

    fn abort(&mut self, kind: MimoTripKind) {
        let record = MimoTripRecord {
            kind,
            at_level_db: self.schedule_level_db,
            at_loop: self.loop_count,
        };
        self.log.push(MimoEventKind::Trip {
            record: record.clone(),
        });
        self.trip = Some(record);
        self.end_aborted();
    }

    fn stop_for_law(&mut self, reason: MimoFaultReason) {
        if self.law_retired {
            return;
        }
        self.law_retired = true;
        let record = MimoTripRecord {
            kind: MimoTripKind::LawFault {
                reason,
                consecutive: self.law_misses,
            },
            at_level_db: self.schedule_level_db,
            at_loop: self.loop_count,
        };
        self.log.push(MimoEventKind::Trip {
            record: record.clone(),
        });
        self.trip = Some(record);
        let _ = self.request_stop();
    }

    // --- the law call -----------------------------------------------------------------

    /// One guarded law call with the declared inputs. `response` is at full level
    /// in the control space.
    fn call_law(
        &mut self,
        loop_index: u64,
        response: &HermitianStack,
        dof: f64,
        csd: Option<&MatrixStack>,
        loop_spectra: Option<LoopSpectra>,
    ) -> Result<MimoLoopOutputs, Miss> {
        let frf = match self.frf_law.clone() {
            Some(f) => f,
            None => {
                return Err(Miss {
                    reason: MimoFaultReason::Error,
                    detail: "no FRF".into(),
                })
            }
        };
        let needs = self.law_needs.clone();
        let want = |n: MimoInput| needs.contains(&n);
        let last_drive = if want(MimoInput::LastDrive) {
            Some(
                self.reduce_drive(&self.ls.drive_full)
                    .unwrap_or_else(|_| self.ls.law_drive.clone()),
            )
        } else {
            None
        };
        let ident = self.ident.clone();
        let sysid_response = match (&ident, want(MimoInput::SysidResponse)) {
            (Some(s), true) => self.to_control(&s.g_cc).ok(),
            _ => None,
        };
        let sysid_drive = match (&ident, want(MimoInput::SysidDrive)) {
            (Some(s), true) => self.reduce_drive(&s.g_dd).ok(),
            _ => None,
        };
        let sysid_noise = match (&self.noise, want(MimoInput::SysidNoise)) {
            (Some(n), true) => self.to_control(n).ok(),
            _ => None,
        };
        let csd_owned = if want(MimoInput::ResponseDriveCsd) {
            match csd {
                Some(c) => Some(c.clone()),
                None => ident.as_ref().and_then(|s| {
                    self.csd_to_law(&crate::estimate::rows(&s.g_rd, 0..self.n_c))
                        .ok()
                }),
            }
        } else {
            None
        };
        let tolerances = self.cfg.reference.tolerances.clone();
        let reference = self.reference.clone();
        let coherence = self.coherence.clone();
        let inputs = MimoLoopInputs {
            reference: &reference,
            tolerances: &tolerances,
            response,
            response_dof: dof,
            frf: &frf,
            multiple_coherence: &coherence,
            df_hz: self.df_hz,
            band: self.band,
            loop_index,
            last_drive: last_drive.as_ref(),
            response_drive_csd: csd_owned.as_ref(),
            sysid_response: sysid_response.as_ref(),
            sysid_drive: sysid_drive.as_ref(),
            sysid_noise: sysid_noise.as_ref(),
            loop_spectra: loop_spectra.as_ref(),
        };
        let clock = self.law_clock.clone();
        // The first solve has its own budget; every call after it has the loop's.
        let budget = if loop_index == 0 {
            self.seed_budget_s()
        } else {
            self.law_budget_s()
        };
        let law = match self.law.as_mut() {
            Some(l) => l,
            None => {
                return Err(Miss {
                    reason: MimoFaultReason::Error,
                    detail: "no law".into(),
                })
            }
        };
        let t0 = Instant::now();
        let r = guarded_call(law.as_mut(), clock.as_ref(), budget, |l| {
            if loop_index == 0 {
                l.seed(&inputs)
            } else {
                l.iterate(&inputs)
            }
        });
        self.timing.law_ms = t0.elapsed().as_secs_f64() * 1e3;
        if self.keep {
            self.kept.law_calls.push(KeptLawCall {
                seed: loop_index == 0,
                loop_index,
                response_dof: dof,
                response: response.clone(),
                frf: frf.clone(),
                multiple_coherence: coherence.clone(),
                last_drive: last_drive.clone(),
                response_drive_csd: csd_owned.clone(),
                loop_spectra: loop_spectra.clone(),
                outcome: match &r {
                    Ok(o) => Ok(o.clone()),
                    Err(m) => Err(m.words()),
                },
            });
        }
        if self.cfg.records.law_inputs {
            let seed = loop_index == 0;
            let params: Vec<serde_json::Value> = match (&self.law_factory, seed) {
                (Some(f), true) => f.params().iter().map(crate::records::param_json).collect(),
                _ => Vec::new(),
            };
            let id = self.cfg.law.id.clone();
            if let Some(rec) = self.records.as_mut() {
                let words = r.as_ref().err().map(|m| m.words());
                let outcome = match &r {
                    Ok(o) => Ok(o),
                    Err(_) => Err(words.as_deref().unwrap_or("")),
                };
                let law = seed.then_some((id.as_str(), params.as_slice()));
                if let Err(e) = rec.write_law_call(seed, &inputs, outcome, law) {
                    self.faults.push(format!("law-input record: {e}"));
                }
            }
        }
        r
    }

    fn law_missed(&mut self, miss: Miss) {
        self.law_stats.calls += 1;
        self.law_stats.misses += 1;
        self.law_misses += 1;
        self.log.push(MimoEventKind::LawMiss {
            reason: miss.reason,
            detail: miss.detail.clone(),
        });
        if self.law_misses >= self.cfg.law_guards.max_misses && self.law_stop_due.is_none() {
            self.law_stop_due = Some(miss.reason);
        }
        self.last_miss = Some(miss);
    }

    /// Limit the limit channels and the virtual limits by uniform scaling per line
    /// (design 8.2).
    fn apply_limits(&self, g: &mut HermitianStack) -> guards::Limited {
        let none = MatrixStack::zeros(self.lines, 0, self.n_d);
        let h_l = self.frf_l.as_ref().unwrap_or(&none);
        let c = &self.cfg;
        let ceiling = |i: usize, line: usize| match c.limits.get(i) {
            Some(l) => l.ceiling(line),
            None => c.virtual_limits[i - self.n_l].ceiling(line),
        };
        guards::limit_lines(g, h_l, &ceiling, self.band)
    }

    /// What the drive `g` leaves under each limit, in [`Self::apply_limits`]'s order.
    fn limit_margins_of(&self, g: &HermitianStack) -> Vec<guards::Margins> {
        let c = &self.cfg;
        let ceiling = |i: usize, line: usize| match c.limits.get(i) {
            Some(l) => l.ceiling(line),
            None => c.virtual_limits[i - self.n_l].ceiling(line),
        };
        (self.frf_l.as_ref()).map_or_else(Vec::new, |h_l| {
            guards::limit_margins(h_l, g, &ceiling, self.band, self.df_hz)
        })
    }

    /// Each limit of the setup with how far under it the predicted drive leaves it at full level
    /// before any limit acts, dB by line (negative: over it, so it will hold the drive down): a
    /// limit channel's index or a virtual limit's label. Empty before the prediction.
    pub fn limit_margins(&self) -> Vec<(Option<u32>, String, guards::Margins)> {
        let c = &self.cfg;
        (self.ls.limit_margins.iter().enumerate())
            .map(|(i, m)| match c.limits.get(i) {
                Some(l) => (Some(l.channel_index), String::new(), m.clone()),
                None => (
                    None,
                    c.virtual_limits[i - self.n_l].label.clone(),
                    m.clone(),
                ),
            })
            .collect()
    }

    /// Which virtual limits a limiting acted for, and where.
    fn virtual_limits_acted(&self, l: &guards::Limited) -> Vec<VirtualLimitActed> {
        let n = self.n_l + self.cfg.virtual_limits.len();
        let mut out = Vec::new();
        for (i, v) in self.cfg.virtual_limits.iter().enumerate() {
            let over = |line: usize| l.over[line * n + self.n_l + i];
            let hit: Vec<usize> = (self.band.0..self.band.1)
                .filter(|&line| over(line) > 0.0)
                .collect();
            let (Some(&first_line), Some(&last_line)) = (hit.first(), hit.last()) else {
                continue;
            };
            let worst_line =
                hit.iter()
                    .copied()
                    .fold(first_line, |a, b| if over(b) > over(a) { b } else { a });
            out.push(VirtualLimitActed {
                label: v.label.clone(),
                lines: hit.len(),
                first_line,
                last_line,
                worst_line,
                worst_over_db: Some(10.0 * over(worst_line).log10()).filter(|x| x.is_finite()),
            });
        }
        out
    }

    /// A usable law drive becomes the drive in force: checked, expanded, capped,
    /// held under each ceiling, limited.
    fn accept(&mut self, out: MimoLoopOutputs) -> Result<(), Miss> {
        let t0 = Instant::now();
        let mut drive_u = out.drive;
        let rep = match guards::check_output(&mut drive_u, self.lines, self.n_u, self.band) {
            Ok(r) => r,
            Err((fault, detail)) => {
                return Err(Miss {
                    reason: MimoFaultReason::BadOutput(fault),
                    detail,
                })
            }
        };
        let mut g = self.expand_drive(&drive_u).map_err(|e| Miss {
            reason: MimoFaultReason::Error,
            detail: e.to_string(),
        })?;
        let caps = guards::cap_change(
            &mut g,
            &self.ls.drive_full,
            self.band,
            self.cfg.caps.up_db,
            self.cfg.caps.down_db,
        );
        let ceilings: Vec<f64> = self.cfg.drives.iter().map(|d| d.ceiling_vrms).collect();
        let cf = guards::apply_ceilings(&mut g, self.band, self.df_hz, &ceilings);
        let limited = self.apply_limits(&mut g);
        let (nl, nv) = (self.n_l, self.virtual_trace.limits);
        for (k, n) in self.virtual_trace.loops_acted.iter_mut().enumerate() {
            let (line, i) = (k / nv, k % nv);
            *n += u32::from(limited.over[line * (nl + nv) + nl + i] > 0.0);
        }
        self.law_stats.calls += 1;
        self.law_stats.capped_drive_lines += caps.bound as u64;
        self.law_stats.repaired_lines += rep.lines_repaired as u64;
        self.law_misses = 0;
        self.guards_last = GuardSummary {
            repair: rep,
            capped: caps.bound,
            ceiling_bound: cf.bound,
            limited_lines: limited.lines,
            peak_change_db: caps.peak_change_db,
            virtual_limits: self.virtual_limits_acted(&limited),
        };
        let window = cap_window(self.cfg.protections.divergence_loops);
        for (h, f) in self.ls.cap_hist.iter_mut().zip(&caps.factors) {
            *h = ((*h << 1) | u32::from(*f != 1.0)) & window;
        }
        self.ls.caps = Some(caps);
        self.ls.held_by = limited.held_by();
        self.ls.law_drive = drive_u;
        self.ls.drive_full = g;
        self.ls.diagnostics = out.diagnostics;
        self.timing.guards_ms = t0.elapsed().as_secs_f64() * 1e3;
        Ok(())
    }

    // --- errors and judgement -----------------------------------------------------------

    /// Per-control errors of a control-space response at full level: in-band rms
    /// dB, worst line dB, and the per-line errors. `achievable` judges against what
    /// the plant can reach rather than the reference.
    fn errors_of(&self, resp: &HermitianStack, achievable: bool) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
        let n = self.n_r;
        let target = if achievable {
            &self.achievable_diag
        } else {
            &self.ref_diag
        };
        let mut lines = vec![f64::NAN; self.lines * n];
        let mut rms = vec![0.0; n];
        let mut worst = vec![0.0f64; n];
        let mut count = vec![0usize; n];
        for line in self.band.0..self.band.1 {
            for i in 0..n {
                let r = target[line * n + i];
                let m = resp.get(line, i, i).re;
                if r > 0.0 && m > 0.0 {
                    let e = 10.0 * (m / r).log10();
                    lines[line * n + i] = e;
                    rms[i] += e * e;
                    count[i] += 1;
                    if e.abs() > worst[i].abs() {
                        worst[i] = e;
                    }
                }
            }
        }
        for i in 0..n {
            rms[i] = if count[i] > 0 {
                (rms[i] / count[i] as f64).sqrt()
            } else {
                f64::NAN
            };
        }
        (rms, worst, lines)
    }

    /// Per-control band error of a control-space response at full level, for a
    /// law that declares its bands: for each band, the dB of the response summed
    /// over the band's lines against the target summed over the same lines, then
    /// the rms over the bands. Power is summed before the dB, as a band law treats
    /// a band. `achievable` is as in [`Self::errors_of`].
    fn band_errors_of(
        &self,
        resp: &HermitianStack,
        achievable: bool,
        bands: &[(usize, usize)],
    ) -> Vec<f64> {
        let n = self.n_r;
        let target = if achievable {
            &self.achievable_diag
        } else {
            &self.ref_diag
        };
        let mut rms = vec![0.0; n];
        let mut count = vec![0usize; n];
        for &(first, end) in bands {
            for i in 0..n {
                let (mut r, mut m) = (0.0, 0.0);
                for line in first..end {
                    let (t, v) = (target[line * n + i], resp.get(line, i, i).re);
                    if t > 0.0 && v > 0.0 {
                        r += t;
                        m += v;
                    }
                }
                if r > 0.0 && m > 0.0 {
                    let e = 10.0 * (m / r).log10();
                    rms[i] += e * e;
                    count[i] += 1;
                }
            }
        }
        for i in 0..n {
            rms[i] = if count[i] > 0 {
                (rms[i] / count[i] as f64).sqrt()
            } else {
                f64::NAN
            };
        }
        rms
    }

    /// The envelope on each control's PSD (D11), on each line or on each band
    /// (`envelope_groups`): a band's mean response against the mean of its lines'
    /// limits, a line's against its own. Returns `false` when it aborted.
    fn check_envelope(&mut self, resp: &HermitianStack, dof: f64) -> bool {
        if dof < MIN_ENVELOPE_DOF {
            return true;
        }
        let n = self.n_r;
        let tol = self.cfg.reference.tolerances.clone();
        let bands = self.cfg.protections.envelope_bands;
        // While the soft start climbs, the bands are widened (alarm and abort alike).
        let relax = 10f64.powf(self.envelope_relax_db() / 10.0);
        let p = self.cfg.protections;
        let counts: Vec<(usize, usize, f64, usize)> = (0..n)
            .map(|i| {
                let at = |l: usize| l * n + i;
                envelope_counts(
                    &self.envelope_groups,
                    |l| resp.get(l, i, i).re,
                    |l| self.ref_diag[at(l)],
                    |l| EnvelopeLimits {
                        abort_upper: tol.abort_upper[at(l)],
                        abort_lower: tol.abort_lower[at(l)],
                        alarm_upper: tol.alarm_upper[at(l)],
                        alarm_lower: tol.alarm_lower[at(l)],
                    },
                    relax,
                )
            })
            .collect();
        let trip = |judged| p.envelope_abort_count(judged);
        let time_s = self.loop_count as f64 * self.loop_cfg.segment_seconds();
        if let Some(t) = tolerance_loop(time_s, &counts, trip) {
            self.ls.tolerance.push(t);
        }
        let on = self.cfg.level_switches.at(self.schedule_level_db);
        for (i, &(abort, alarm, worst, judged)) in counts.iter().enumerate() {
            if on.aborts && abort >= trip(judged) {
                self.abort(MimoTripKind::Envelope {
                    control: i,
                    abort_lines: abort,
                    judged,
                    worst_db: worst,
                    bands,
                });
                return false;
            }
            if on.alarms && alarm > 0 {
                self.log.push(MimoEventKind::EnvelopeAlarm {
                    control: i,
                    lines: alarm,
                    worst_db: worst,
                    bands,
                });
            }
        }
        true
    }

    /// The core's own divergence judgement (design 8.4): a control whose error
    /// against what the plant can reach stays at or above the floor without
    /// improving for `divergence_loops` judged loops. `measure` says which error
    /// `err_ach` holds. Returns `false` when it aborted.
    fn check_divergence(&mut self, err_ach: &[f64], measure: DivergenceMeasure) -> bool {
        let p = self.cfg.protections;
        for (i, &e) in err_ach.iter().enumerate() {
            if !e.is_finite() || e < p.divergence_floor_db {
                self.ls.div_streak[i] = 0;
                self.ls.div_best[i] = self.ls.div_best[i].min(e.max(0.0));
                continue;
            }
            if e < self.ls.div_best[i] - 0.1 {
                self.ls.div_best[i] = e;
                self.ls.div_streak[i] = 0;
            } else {
                self.ls.div_streak[i] += 1;
            }
            if self.ls.div_streak[i] >= p.divergence_loops {
                self.abort(MimoTripKind::Divergence {
                    control: i,
                    consecutive_loops: self.ls.div_streak[i],
                    error_db: e,
                    measure,
                });
                return false;
            }
        }
        true
    }

    /// The core's other divergence count (the single-output rule, per drive): a
    /// drive line the change cap has held back in `divergence_loops` of the last
    /// `2 * divergence_loops` loops is divergent whatever the law says;
    /// `cap_divergence_lines` of them on one drive abort the run. A law that swings
    /// the drive faster than the caps allow is caught here even when the averaged
    /// estimate looks right. Returns `false` when it aborted.
    fn check_cap_divergence(&mut self) -> bool {
        let p = self.cfg.protections;
        let n = self.n_d;
        for k in 0..n {
            let lines = (self.band.0..self.band.1)
                .filter(|&l| self.ls.cap_hist[l * n + k].count_ones() >= p.divergence_loops)
                .count();
            if lines >= p.cap_divergence_lines {
                self.abort(MimoTripKind::CapDivergence {
                    drive: k,
                    lines,
                    consecutive_loops: p.divergence_loops,
                });
                return false;
            }
        }
        true
    }

    // --- the loop -----------------------------------------------------------------------

    /// One closed-loop step. Returns `true` while the run goes on.
    pub fn loop_tick(&mut self) -> Result<bool, MimoError> {
        if !matches!(self.state, MimoState::Engaged | MimoState::FullLevel) {
            return Err(MimoError::BadState(format!(
                "the loop runs while engaged; the run is {:?}",
                self.state
            )));
        }
        if let Some(reason) = self.law_stop_due.take() {
            self.stop_for_law(reason);
            if !matches!(self.state, MimoState::Engaged | MimoState::FullLevel) {
                return Ok(false);
            }
        }
        // 1. Play the drive in force at the scheduled level; the ramp walks it.
        let base_db = self.schedule_level_db;
        let factor = self.factor_of(&self.ls.drive_full.clone(), base_db)?;
        let peak_db = self
            .ramp
            .projected(self.loop_cfg.segment_seconds() + self.fed_seconds())
            .max(base_db);
        let lift = 10f64.powf((peak_db - base_db) / 20.0);
        let (seg, drives) = self.play(&factor, Some(base_db))?;
        let rms: Vec<f64> = Self::record_rms(&drives).iter().map(|r| r * lift).collect();
        self.ls.drive_rms = rms.clone();
        self.loop_count += 1;
        self.elapsed_at_level_s += self.loop_cfg.segment_seconds();
        if self.state == MimoState::FullLevel {
            self.full_level_loops += 1;
        }
        // 2. Protections on what was played.
        if !self.segment_protections(&seg, &rms) {
            return Ok(false);
        }
        let end_db = self.ramp.level_db();
        let moved = (end_db - base_db).abs() > 1e-9;
        // On a station that is behind, what this segment is a response to.
        let behind = self.segments_behind(self.lag_frames);
        self.ls.level_is_heard = self.ls.unheard_level == 0 && !(moved && behind > 0);
        let drive_is_heard = self.ls.unheard_drive == 0;
        self.ls.unheard_level = self.ls.unheard_level.saturating_sub(1);
        self.ls.unheard_drive = self.ls.unheard_drive.saturating_sub(1);
        if moved {
            self.level_changed(base_db);
            if let Some(s) = self.synth.as_mut() {
                s.scale_carry(10f64.powf((end_db - base_db) / 20.0));
            }
            self.set_level_now(end_db);
        }
        // The ramp has been written. A station that is behind has yet to play the end of it.
        let played = self.ls.unheard_level == 0;
        if self.ramp.stop_requested().is_some() && !self.ramp.moving() && played {
            self.stop();
            return Ok(false);
        }
        // 3. Estimate; fold into the accumulated estimate at the level reached.
        let t0 = Instant::now();
        let mut raw = self.estimate(&seg, &drives);
        if !self.ls.level_is_heard {
            // To a level from before: held to the limits at the highest it can be, and
            // neither judged nor averaged.
            let highest = self.ls.highest_unheard_db.max(self.schedule_level_db);
            if !self.limit_aborts(&raw, highest) {
                return Ok(false);
            }
            if self.ls.unheard_level == 0 {
                self.ls.highest_unheard_db = f64::NEG_INFINITY;
            }
            self.ls.settle = self.ls.settle.saturating_sub(1);
            self.ls.est = None;
            self.ls.est_loops = 0;
            self.timing.estimate_ms = t0.elapsed().as_secs_f64() * 1e3;
            self.after_loop();
            return Ok(self.state.is_running());
        }
        if moved {
            let k = 10f64.powf((end_db - base_db) / 10.0) / seg.drive_power_gain.max(1e-12);
            raw.scale(k);
        }
        if !self.limit_aborts(&raw, self.schedule_level_db) {
            return Ok(false);
        }
        if self.ls.settle > 0 {
            self.ls.settle -= 1;
            self.ls.est = None;
            self.ls.est_loops = 0;
            self.timing.estimate_ms = t0.elapsed().as_secs_f64() * 1e3;
            self.after_loop();
            return Ok(self.state.is_running());
        }
        let mem = self.cfg.estimation.memory_loops;
        let alpha = (2.0 / (mem + 1.0)).max(1.0 / f64::from(self.ls.est_loops + 1));
        let est = match self.ls.est.take() {
            Some(mut e) => {
                e.blend(&raw, alpha);
                e
            }
            None => raw.clone(),
        };
        self.ls.est_loops += 1;
        let dof_frames = (est.frames as f64).min(2.0 / alpha * raw.frames as f64);
        let dof = 2.0 * dof_frames;
        // 4. The control space at full level.
        let mut resp = self
            .to_control(&est.g_cc)
            .map_err(|e| MimoError::Law(e.to_string()))?;
        let to_full = 10f64.powf(-self.schedule_level_db / 10.0);
        let _ = resp.scale_lines(&vec![to_full; self.lines]);
        self.ls.est = Some(est.clone());
        self.timing.estimate_ms = t0.elapsed().as_secs_f64() * 1e3;
        let (err, worst, lines) = self.errors_of(&resp, false);
        self.ls.error_db = err;
        self.ls.worst_db = worst;
        self.ls.error_lines = lines;
        self.ls.limit_holds = self.limit_holds(&est, to_full);
        self.ls.response_full = Some(resp.clone());
        if moved {
            // Not judged and not steering the law while the level moves.
            self.after_loop();
            return Ok(self.state.is_running());
        }
        self.ls.judged = Some(JudgedLoop {
            error_db: self.ls.error_db.clone(),
            worst_db: self.ls.worst_db.clone(),
            response_full: resp.clone(),
            drive_rms: self.ls.drive_rms.clone(),
            level_db: self.schedule_level_db,
        });
        // 5. Run-level judgement.
        if !self.check_envelope(&resp, dof) {
            return Ok(false);
        }
        // The core's divergence judges this loop's own estimate, not the averaged
        // one: an average across loops hides a drive that swings loop to loop.
        let mut raw_resp = self
            .to_control(&raw.g_cc)
            .map_err(|e| MimoError::Law(e.to_string()))?;
        let _ = raw_resp.scale_lines(&vec![to_full; self.lines]);
        // A law that sets band levels is judged on band error: its line error
        // holds the structure's peaks and valleys inside each band, which it does
        // not try to remove. The envelope above judged every line.
        let achievable = self.n_r > self.n_u;
        let (err_ach, measure) = match self.law_bands.as_deref() {
            Some(bands) => (
                self.band_errors_of(&raw_resp, achievable, bands),
                DivergenceMeasure::Bands,
            ),
            None => (
                self.errors_of(&raw_resp, achievable).0,
                DivergenceMeasure::Lines,
            ),
        };
        // Once for each drive the law made: until its own response is in, the error is that of
        // the one before.
        if drive_is_heard && !self.check_divergence(&err_ach, measure) {
            return Ok(false);
        }
        self.check_start(&raw)?;
        // 6. What the law measures the FRF from, when it is updated during the run:
        // this loop's own spectra, averaged with nothing. The controller's estimate
        // above is averaged over loops for its own judgments; how the FRF is averaged
        // is the law's. A run that holds a stored model updates nothing.
        let loop_spectra = if !self.held && self.cfg.frf_mode == FrfMode::Update {
            self.loop_spectra(&raw, raw_resp, to_full)
        } else {
            None
        };
        // 7. The law.
        if !self.law_retired && drive_is_heard {
            let csd = if self.law_needs.contains(&MimoInput::ResponseDriveCsd) {
                let mut c = est.g_cd(self.n_c);
                for v in c.data_mut() {
                    *v *= to_full;
                }
                self.csd_to_law(&c).ok()
            } else {
                None
            };
            let idx = self.loop_count;
            match self.call_law(idx, &resp, dof, csd.as_ref(), loop_spectra) {
                Ok(out) => match self.accept(out) {
                    Ok(()) => {
                        self.ls.unheard_drive = behind;
                        if !self.check_cap_divergence() {
                            return Ok(false);
                        }
                    }
                    Err(m) => self.law_missed(m),
                },
                Err(m) => self.law_missed(m),
            }
        }
        self.after_loop();
        Ok(self.state.is_running())
    }

    /// The spectra of the loop `raw`, in the law's spaces at full level (`to_full`
    /// takes a power there), `response` its control response already in both. `None`
    /// when a transformation cannot be applied; the law then keeps the FRF it has.
    fn loop_spectra(
        &self,
        raw: &Estimate,
        response: HermitianStack,
        to_full: f64,
    ) -> Option<LoopSpectra> {
        let mut cross = raw.g_cd(self.n_c);
        for v in cross.data_mut() {
            *v *= to_full;
        }
        let mut drive = raw.g_dd.clone();
        drive.scale_lines(&vec![to_full; self.lines]).ok()?;
        Some(LoopSpectra {
            response,
            response_drive: self.csd_to_law(&cross).ok()?,
            drive: self.reduce_drive(&drive).ok()?,
            frames: raw.frames,
        })
    }

    fn after_loop(&mut self) {
        if self.keep {
            self.kept.loops.push(KeptLoop {
                summary: self.loop_summary(),
                response_full: self.ls.response_full.clone(),
                drive_full: self.ls.drive_full.clone(),
                error_lines: self.ls.error_lines.clone(),
                at_full_level: self.state == MimoState::FullLevel,
                segment_s: self.loop_cfg.segment_seconds(),
            });
        }
        if let Some(r) = self.records.as_mut() {
            let summary = crate::records::LoopSummary {
                loop_index: self.loop_count,
                level_db: self.schedule_level_db,
                state: self.state,
                error_db: self.ls.error_db.clone(),
                drive_rms: self.ls.drive_rms.clone(),
                guards: self.guards_last.clone(),
                timing: self.timing,
                law_misses: self.law_misses,
            };
            if let Err(e) = r.write_loop(
                &summary,
                self.ls.response_full.as_ref(),
                &self.ls.drive_full,
                &self.ls.error_lines,
                self.state == MimoState::FullLevel,
                self.loop_cfg.segment_seconds(),
            ) {
                self.faults.push(format!("loop record: {e}"));
            }
        }
        self.maybe_advance_auto();
        if self.state == MimoState::FullLevel {
            if let Some(d) = self.cfg.full_level_duration_s {
                if self.elapsed_at_level_s >= d && self.ramp.stop_requested().is_none() {
                    let _ = self.request_stop();
                }
            }
        }
    }

    fn loop_summary(&self) -> crate::records::LoopSummary {
        crate::records::LoopSummary {
            loop_index: self.loop_count,
            level_db: self.schedule_level_db,
            state: self.state,
            error_db: self.ls.error_db.clone(),
            drive_rms: self.ls.drive_rms.clone(),
            guards: self.guards_last.clone(),
            timing: self.timing,
            law_misses: self.law_misses,
        }
    }

    /// The whole run without an operator: start, noise floor, identification, the
    /// gate, the prediction, then loops until the run ends or `max_loops` pass.
    /// Gates and predictions that need an override hold the run in their state and
    /// return.
    pub fn run_auto(&mut self, max_loops: usize) -> Result<MimoState, MimoError> {
        if self.state == MimoState::Idle {
            self.start()?;
        }
        if self.state == MimoState::NoiseFloor {
            self.run_noise_floor()?;
        }
        if self.state == MimoState::SysId {
            self.run_identification()?;
        }
        if self.state == MimoState::Gate {
            self.proceed()?;
        }
        if self.state == MimoState::Predict {
            self.proceed()?;
        }
        let mut n = 0;
        while matches!(self.state, MimoState::Engaged | MimoState::FullLevel) && n < max_loops {
            self.loop_tick()?;
            n += 1;
        }
        Ok(self.state)
    }

    // --- status and report ---------------------------------------------------------------

    /// The live status.
    pub fn status(&self) -> MimoStatus {
        MimoStatus {
            state: self.state,
            level_db: self.schedule_level_db,
            target_level_db: self.level_target_db,
            loop_index: self.loop_count,
            error_db: self.ls.error_db.clone(),
            gate: self.gate.clone(),
            prediction: self.prediction.clone(),
            guards: self.guards_last.clone(),
            law: self.law_line.clone(),
            law_stats: self.law_stats,
            faults: self.faults.clone(),
            trip: self.trip.clone(),
            timing: self.timing,
            drive_rms: self.ls.drive_rms.clone(),
            overloads: self.overloads.iter().filter(|o| o.2).map(|o| o.0).collect(),
        }
    }

    /// The report data (design 11): the law line, the identification summary, the
    /// final error per control, the gates and the trips.
    pub fn report(&self) -> MimoReport {
        MimoReport {
            law: self.law_line.clone(),
            identification: self.ident.as_ref().map(|s| IdentSummary {
                drive_vrms: s.drive_vrms.clone(),
                level_db: s.level_db,
                frames: s.frames,
                steps: s.steps,
                setup_hash: s.setup_hash.clone(),
                loaded: self.ident_loaded,
            }),
            gate: self.gate.clone(),
            prediction: self.prediction.clone(),
            feasibility: self.feasibility.clone(),
            final_error_db: self
                .ls
                .judged
                .as_ref()
                .map_or_else(Vec::new, |j| j.error_db.clone()),
            final_worst_db: self
                .ls
                .judged
                .as_ref()
                .map_or_else(Vec::new, |j| j.worst_db.clone()),
            loops: self.loop_count,
            loops_at_full_level: self.full_level_loops,
            trip: self.trip.clone(),
            law_stats: self.law_stats,
            final_state: self.state,
            seed: self.cfg.seed,
            events: self.log.events().to_vec(),
        }
    }

    // --- access for the quantities and records modules -----------------------------------

    pub(crate) fn quantity_state(&self) -> crate::quantities::View<'_> {
        crate::quantities::View {
            lines: self.lines,
            df_hz: self.df_hz,
            band: self.band,
            n_r: self.n_r,
            n_d: self.n_d,
            level_db: self.schedule_level_db,
            reference: &self.reference,
            tolerances: &self.cfg.reference.tolerances,
            response_full: self.ls.response_full.as_ref(),
            live_response: &self.live.response,
            noise: &self.live.noise,
            error_lines: &self.ls.error_lines,
            limit_holds: &self.ls.limit_holds,
            drive_full: &self.ls.drive_full,
            frf: self.frf_law.as_ref().or(self.live.frf.as_ref()),
            coherence: if self.coherence.is_empty() {
                &self.live.coherence
            } else {
                &self.coherence
            },
            condition: if self.condition.is_empty() {
                &self.live.condition
            } else {
                &self.condition
            },
            caps: self.ls.caps.as_ref(),
            prediction: self.prediction.as_ref(),
            diagnostics: &self.ls.diagnostics,
            envelope_groups: &self.envelope_groups,
            envelope_relax_db: self.envelope_relax_db(),
            tolerance: &self.ls.tolerance,
        }
    }

    fn start_records(&mut self) -> Result<(), MimoError> {
        let unix = std::time::SystemTime::now()
            .duration_since(std::time::UNIX_EPOCH)
            .map(|d| d.as_secs())
            .unwrap_or(0);
        let name = format!("mimo_random_{unix}_{:08x}", self.cfg.seed as u32);
        let n_ch = self
            .plant_loop
            .as_ref()
            .map(|p| p.n_input_channels())
            .unwrap_or(1);
        let rec = crate::records::RunRecorder::start(
            &self.data_root,
            &name,
            n_ch,
            self.loop_cfg.fs_hz,
            self.table.clone(),
            &self.settings_json(),
        )
        .map_err(MimoError::Io)?;
        let mut rec = rec;
        rec.set_snapshot_every_s(self.cfg.records.snapshot_every_s);
        let space = match self.cfg.control_space {
            ControlSpace::Physical => "physical",
            ControlSpace::Virtual { .. } => "virtual",
        };
        if let Err(e) = rec.write_reference(
            &self.reference,
            &self.cfg.reference.tolerances,
            self.band,
            self.df_hz,
            &self.cfg.controls,
            space,
        ) {
            self.faults.push(format!("reference record: {e}"));
        }
        self.log.push(MimoEventKind::Record {
            path: rec.run_dir().display().to_string(),
        });
        self.records = Some(rec);
        Ok(())
    }

    /// The settings the run actually holds, as recorded with it: every value the
    /// operator can set, so a record says what the run did.
    pub fn config_json(&self) -> serde_json::Value {
        let c = &self.cfg;
        let mut v = serde_json::json!({
            "drives": c.drives.iter().map(|d| serde_json::json!({
                "channel": d.channel_index,
                "ceiling_vrms": d.ceiling_vrms,
                "peak_v": d.peak_v,
                "abort_vrms": d.abort_level_vrms(),
                "shaker": d.shaker.as_ref().map(|s| s.name.clone()),
                "moving_mass_lb": d.moving_mass.total(),
            })).collect::<Vec<_>>(),
            "limits": c.limits.iter().map(|l| serde_json::json!({
                "channel": l.channel_index,
                "ceiling": l.ceiling_psd,
                "abort_margin_db": l.abort_margin_db,
            })).collect::<Vec<_>>(),
            "article_mass_lb": c.article_mass_lb,
            "frf": match c.frf_mode {
                FrfMode::Hold => serde_json::json!({"mode": "hold"}),
                FrfMode::Update => serde_json::json!({"mode": "update"}),
            },
            "estimation": c.estimation,
            "identification": c.identification,
            "caps": c.caps,
            "law_budget": c.law_guards.budget_fraction,
            "seed_budget_s": c.seed_budget_s,
            "soft_start_db": c.soft_start_db,
            "law_misses": c.law_guards.max_misses,
        });
        if !c.virtual_limits.is_empty() {
            v["virtual_limits"] = c
                .virtual_limits
                .iter()
                .map(|l| {
                    let part = |f: fn(&C64) -> f64| -> Vec<Vec<f64>> {
                        l.weights
                            .data()
                            .chunks(l.weights.cols())
                            .map(|row| row.iter().map(f).collect())
                            .collect()
                    };
                    serde_json::json!({
                        "label": l.label,
                        "weights_re": part(|w| w.re),
                        "weights_im": part(|w| w.im),
                        "ceiling": l.ceiling_psd,
                        "abort_margin_db": l.abort_margin_db,
                    })
                })
                .collect();
        }
        v
    }

    fn settings_json(&self) -> String {
        serde_json::json!({
            "test": "mimo_random",
            "controls": self.cfg.controls,
            "drives": self.cfg.drives.iter().map(|d| d.channel_index).collect::<Vec<_>>(),
            "limits": self.cfg.limits.iter().map(|l| l.channel_index).collect::<Vec<_>>(),
            "control_space_dofs": self.n_r,
            "law_drives": self.n_u,
            "lines": self.lines,
            "df_hz": self.df_hz,
            "band": [self.band.0, self.band.1],
            "law": self.cfg.law.id,
            "seed": self.cfg.seed,
            "setup_hash": self.setup_hash(),
            "station": self.station.to_string(),
            "source": if self.station.is_hardware() { "HARDWARE" } else { "SIM" },
            "config": self.config_json(),
        })
        .to_string()
    }

    fn finish_records(&mut self) {
        if let Some(mut r) = self.records.take() {
            let law = self.law_line.clone();
            let report = self.report();
            if let Err(e) = r.finish(law.as_ref(), &report) {
                self.faults.push(format!("records: {e}"));
            }
        }
    }

    /// The run's record folder, while records are being written.
    pub fn records_dir(&self) -> Option<PathBuf> {
        self.records.as_ref().map(|r| r.run_dir().to_path_buf())
    }
}

/// Whether a measured PSD `m` is past `ceiling` plus its abort margin: `None` when it
/// is not, else the decibels it is over the ceiling, or `Some(None)` when it is not a
/// finite number, which counts as over.
fn over_limit(m: f64, ceiling: f64, margin_db: f64) -> Option<Option<f64>> {
    if !m.is_finite() {
        return Some(None);
    }
    (m > ceiling * 10f64.powf(margin_db / 10.0)).then(|| Some(10.0 * (m / ceiling).log10()))
}

/// The trip of a limit whose measured level is not a finite number.
fn not_a_number(what: &str, line: usize) -> MimoTripKind {
    MimoTripKind::Plant {
        message: format!("the measured level of {what} on line {line} is not a number"),
    }
}

/// The setup hash of a run of `cfg` on `table` with `lines` lines of `df_hz`
/// (what [`MimoRandomService::setup_hash`] returns once the run is built): FNV-1a
/// over the channel roles and sensitivities, the transformations, the drives and
/// the grid. Lets a caller check an identification set against a setup before the
/// run exists.
pub fn setup_hash_of(cfg: &MimoConfig, table: &ChannelTable, lines: usize, df_hz: f64) -> String {
    let mut s = String::new();
    s.push_str(&format!(
        "lines={};df={:.12e};band={:?};",
        lines, df_hz, cfg.reference.band
    ));
    let find = |idx: u32| table.channels.iter().find(|c| c.index == idx);
    for (role, idx) in cfg
        .controls
        .iter()
        .map(|&c| ("c", c))
        .chain(cfg.limits.iter().map(|l| ("l", l.channel_index)))
        .chain(cfg.drives.iter().map(|d| ("d", d.channel_index)))
    {
        let sens = find(idx)
            .map(|c| c.sensitivity_mv_per_eu)
            .unwrap_or(f64::NAN);
        s.push_str(&format!("{role}{idx}:{sens:.12e};"));
    }
    let t_resp = match &cfg.control_space {
        ControlSpace::Physical => None,
        ControlSpace::Virtual { response } => Some(response),
    };
    for t in [t_resp, cfg.drive_transform.as_ref()].into_iter().flatten() {
        s.push_str(&format!("t{:?}:", t.dims()));
        for v in t.data() {
            s.push_str(&format!("{:.12e},{:.12e};", v.re, v.im));
        }
    }
    let mut h: u64 = 0xcbf2_9ce4_8422_2325;
    for b in s.bytes() {
        h ^= u64::from(b);
        h = h.wrapping_mul(0x0000_0100_0000_01b3);
    }
    format!("{h:016x}")
}

/// Fold `e` into an average weighted by frames.
fn merge(acc: Option<Estimate>, e: Estimate) -> Estimate {
    match acc {
        None => e,
        Some(mut a) => {
            let w = e.frames as f64 / (a.frames + e.frames).max(1) as f64;
            a.blend(&e, w);
            a
        }
    }
}

#[allow(dead_code)]
fn _c64_used(_: C64) {}

/// The bits of the change-cap history the divergence count looks at: the last
/// `2 * loops` loops (at most 32).
fn cap_window(loops: u32) -> u32 {
    let bits = (2 * loops).min(32);
    if bits >= 32 {
        u32::MAX
    } else {
        (1u32 << bits) - 1
    }
}

/// The envelope's groups of lines inside `band`: each line alone, or the
/// 1/`per_octave` bands the band average law places lines in (`band_line_ranges`
/// on the run's `lines` lines `df` apart), kept to the band as a law's declared
/// bands are (`checked_bands`). Bands that hold no line in the band are left out.
fn envelope_groups(
    per_octave: Option<usize>,
    df: f64,
    lines: usize,
    band: (usize, usize),
) -> Vec<(usize, usize)> {
    let each = || (band.0..band.1).map(|l| (l, l + 1)).collect();
    match per_octave {
        Some(per) if lines > 1 => {
            checked_bands(&band_line_ranges(df, per, lines), band).unwrap_or_else(each)
        }
        _ => each(),
    }
}

/// One line's envelope limits, PSD; NaN where a side has none.
#[derive(Debug, Clone, Copy)]
struct EnvelopeLimits {
    abort_upper: f64,
    abort_lower: f64,
    alarm_upper: f64,
    alarm_lower: f64,
}

/// A judged loop's envelope as a share of what it judged, from each control's
/// [`envelope_counts`]: all controls' groups outside the alarm lines and outside the
/// abort lines, and the control with the largest share outside its abort lines,
/// with the share outside at which `trip` (the count that aborts, of the groups
/// judged) stops the run. `None` when no group was judged.
fn tolerance_loop(
    time_s: f64,
    counts: &[(usize, usize, f64, usize)],
    trip: impl Fn(usize) -> usize,
) -> Option<ToleranceLoop> {
    let judged: usize = counts.iter().map(|c| c.3).sum();
    if judged == 0 {
        return None;
    }
    let outside = |out: usize, of: usize| (100.0 * out as f64 / of as f64).clamp(0.0, 100.0);
    let alarm: usize = counts.iter().map(|c| c.1).sum();
    let abort: usize = counts.iter().map(|c| c.0).sum();
    let &(worst_abort, _, _, worst_judged) = counts
        .iter()
        .filter(|c| c.3 > 0)
        .max_by(|a, b| (a.0 as f64 / a.3 as f64).total_cmp(&(b.0 as f64 / b.3 as f64)))?;
    Some(ToleranceLoop {
        time_s,
        outside_alarm_pct: outside(alarm, judged),
        outside_abort_pct: outside(abort, judged),
        worst_outside_abort_pct: outside(worst_abort, worst_judged),
        trip_pct: outside(trip(worst_judged), worst_judged),
    })
}

/// One control's envelope over `groups` (each line, or each band): the groups
/// outside the abort lines, those outside the alarm lines, the worst dB error
/// of those outside the alarm lines, and the groups judged against an abort
/// limit on either side. A group's mean response is judged
/// against the mean of its lines' limits, a side with no limit on any of its
/// lines left unjudged; `relax` (a power ratio, 1 for none) widens both sides.
fn envelope_counts(
    groups: &[(usize, usize)],
    response: impl Fn(usize) -> f64,
    reference: impl Fn(usize) -> f64,
    limits: impl Fn(usize) -> EnvelopeLimits,
    relax: f64,
) -> (usize, usize, f64, usize) {
    let (mut abort, mut alarm, mut judged) = (0usize, 0usize, 0usize);
    let mut worst = 0.0f64;
    for &(first, end) in groups {
        let m = mean((first..end).map(&response));
        let side = |pick: fn(&EnvelopeLimits) -> f64| {
            mean(
                (first..end)
                    .map(|l| pick(&limits(l)))
                    .filter(|x| !x.is_nan()),
            )
        };
        let out =
            |hi: f64, lo: f64| (!hi.is_nan() && m > hi * relax) || (!lo.is_nan() && m < lo / relax);
        let (hi, lo) = (side(|x| x.abort_upper), side(|x| x.abort_lower));
        if !(hi.is_nan() && lo.is_nan()) {
            judged += 1;
        }
        if out(hi, lo) {
            abort += 1;
        }
        if out(side(|x| x.alarm_upper), side(|x| x.alarm_lower)) {
            alarm += 1;
            let r = mean((first..end).map(&reference));
            if r > 0.0 && m > 0.0 {
                let e = 10.0 * (m / r).log10();
                if e.abs() > worst.abs() {
                    worst = e;
                }
            }
        }
    }
    (abort, alarm, worst, judged)
}

/// The mean of the values, NaN when there are none.
fn mean(values: impl Iterator<Item = f64>) -> f64 {
    let (sum, n) = values.fold((0.0, 0usize), |(s, n), x| (s + x, n + 1));
    if n == 0 {
        f64::NAN
    } else {
        sum / n as f64
    }
}

/// A law's declared bands as the divergence judgement uses them: kept to the
/// controlled band, a band left with no line dropped. A declaration that is not
/// half-open ranges in line order, none overlapping, is not used, and neither is
/// one with no line in the band: the law is then judged line by line, the
/// stricter measure for a law that leaves lines inside a band alone.
fn checked_bands(bands: &[(usize, usize)], band: (usize, usize)) -> Option<Vec<(usize, usize)>> {
    let ordered =
        bands.iter().all(|&(first, end)| first < end) && bands.windows(2).all(|w| w[0].1 <= w[1].0);
    if !ordered {
        return None;
    }
    let kept: Vec<(usize, usize)> = bands
        .iter()
        .map(|&(first, end)| (first.max(band.0), end.min(band.1)))
        .filter(|&(first, end)| first < end)
        .collect();
    (!kept.is_empty()).then_some(kept)
}

/// A rate as an operator types it back: at most two decimals (8533.33, not 8533.333333333334).
fn round_rate(hz: f64) -> f64 {
    (hz * 100.0).round() / 100.0
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_hal_sim::plants::StandardPlant;
    use hertzforge_hal_sim::SimConfig;

    /// A 4 x 4 run just built, on the simulator, with a limit channel (input 5) and a
    /// virtual limit on the second control; ceilings of 1.
    fn limited() -> MimoRandomService {
        let (lines, band) = (1025, (20, 200));
        let mut sdm = HermitianStack::zeros(lines, 4);
        for line in band.0..band.1 {
            for i in 0..4 {
                sdm.set(line, i, i, C64::new(1.0, 0.0));
            }
        }
        let mut table = ChannelTable::new();
        for i in 1..=5 {
            let mut c = hertzforge_channel_table::Channel::new(i);
            c.role = if i == 5 {
                ChannelRole::Monitor
            } else {
                ChannelRole::Control
            };
            table.channels.push(c);
        }
        for i in 101..=104 {
            let mut c = hertzforge_channel_table::Channel::new(i);
            c.role = ChannelRole::Drive;
            table.channels.push(c);
        }
        let reference = crate::ReferenceSpec {
            sdm,
            tolerances: hertzforge_sdm::law::Tolerances::none(lines, 4),
            band,
            df_hz: 2.0,
        };
        let drives = (101..=104).map(|c| crate::DriveSpec::new(c, 1.0)).collect();
        let mut cfg = MimoConfig::new(vec![1, 2, 3, 4], drives, reference);
        cfg.records.enabled = false;
        cfg.limits = vec![crate::LimitSpec {
            channel_index: 5,
            ceiling_psd: vec![1.0],
            abort_margin_db: 3.0,
        }];
        let mut weights = MatrixStack::zeros(1, 1, 4);
        weights.set(0, 0, 1, C64::new(1.0, 0.0));
        cfg.virtual_limits = vec![VirtualLimit {
            label: "second".into(),
            weights,
            ceiling_psd: vec![1.0],
            abort_margin_db: 3.0,
        }];
        let mut loop_cfg = LoopConfig::demo_default();
        loop_cfg.fs_hz = 4096.0;
        loop_cfg.nfft = 2048;
        let plant = StandardPlant::Modal4x4.build();
        MimoRandomService::new(
            cfg,
            table,
            loop_cfg,
            Box::new(SimConfig::new().plant(plant.model).build()),
            StationClass::HertzforgeSim,
            std::env::temp_dir(),
        )
        .expect("the service builds")
    }

    #[test]
    fn a_measured_level_that_is_not_a_number_aborts_as_over_its_ceiling() {
        for (bad, on_channel) in [
            (f64::NAN, true),
            (f64::INFINITY, true),
            (f64::NAN, false),
            (f64::INFINITY, false),
        ] {
            let mut svc = limited();
            svc.state = MimoState::Engaged;
            let mut est = Estimate::zeros(svc.lines, 4, 5, 4);
            assert!(svc.limit_aborts(&est, 0.0), "a quiet segment goes on");
            if on_channel {
                est.auto[50 * 5 + 4] = bad;
            } else {
                est.g_cc.set(50, 1, 1, C64::new(bad, 0.0));
            }
            assert!(!svc.limit_aborts(&est, 0.0));
            assert_eq!(svc.state, MimoState::Aborted);
            let words = svc.trip().expect("a trip").kind.words();
            let name = if on_channel {
                "limit channel 5"
            } else {
                "virtual limit \"second\""
            };
            assert!(
                words.contains(name) && words.contains("not a number"),
                "{words}"
            );
        }
    }

    #[test]
    fn the_limit_furthest_over_holds_a_line_and_its_measured_level_is_read_against_it() {
        let mut svc = limited();
        // the channel's prediction is 2 over on line 50, the combination's 4 over on 51 and both
        // on 52
        let mut h = MatrixStack::zeros(svc.lines, 2, 4);
        for (line, limit, over) in [(50, 0, 2.0), (51, 1, 4.0), (52, 0, 2.0), (52, 1, 4.0)] {
            h.set(line, limit, 0, C64::new(f64::sqrt(over), 0.0));
        }
        svc.frf_l = Some(h);
        let mut g = HermitianStack::zeros(svc.lines, 4);
        for line in svc.band.0..svc.band.1 {
            g.set(line, 0, 0, C64::new(1.0, 0.0));
        }
        svc.ls.held_by = svc.apply_limits(&mut g).held_by();
        // 6 dB down: the channel at half its ceiling at full level, the combination at its own
        let mut est = Estimate::zeros(svc.lines, 4, 5, 4);
        for line in 50..53 {
            est.auto[line * 5 + 4] = 0.125;
            est.g_cc.set(line, 1, 1, C64::new(0.25, 0.0));
        }
        let holds = svc.limit_holds(&est, 4.0);
        let db = |line: usize| holds[line].map(|(i, db)| (i, (db * 100.0).round() / 100.0));
        assert_eq!(db(49), None);
        assert_eq!(db(50), Some((0, -3.01)));
        assert_eq!(db(51), Some((1, 0.0)));
        assert_eq!(db(52), Some((1, 0.0)));
    }

    #[test]
    fn a_limit_predicted_to_be_no_number_drives_nothing_on_its_line() {
        let mut svc = limited();
        let mut h = MatrixStack::zeros(svc.lines, 2, 4);
        h.set(50, 1, 2, C64::new(f64::NAN, 0.0));
        svc.frf_l = Some(h);
        let mut g = HermitianStack::zeros(svc.lines, 4);
        for line in svc.band.0..svc.band.1 {
            g.set(line, 0, 0, C64::new(1.0, 0.0));
        }
        let limited = svc.apply_limits(&mut g);
        assert_eq!(limited.lines, 1);
        assert_eq!(g.get(50, 0, 0).re, 0.0);
        assert_eq!(g.get(51, 0, 0).re, 1.0);
        let acted = svc.virtual_limits_acted(&limited);
        assert_eq!((acted[0].first_line, acted[0].last_line), (50, 50));
        assert_eq!(acted[0].worst_over_db, None);
    }

    /// Reference 1 on every line, abort lines at 6 dB and alarm lines at 3 dB
    /// either side.
    fn limits(_: usize) -> EnvelopeLimits {
        EnvelopeLimits {
            abort_upper: 10f64.powf(0.6),
            abort_lower: 10f64.powf(-0.6),
            alarm_upper: 10f64.powf(0.3),
            alarm_lower: 10f64.powf(-0.3),
        }
    }

    /// A response 8 dB over and 8 dB under the reference on alternate lines.
    fn scattered(l: usize) -> f64 {
        10f64.powf(if l.is_multiple_of(2) { 0.8 } else { -0.8 })
    }

    #[test]
    fn the_envelope_groups_are_each_line_or_the_law_s_bands_kept_to_the_band() {
        let band = (200, 2000);
        assert_eq!(
            envelope_groups(None, 1.0, 4097, band),
            (200..2000).map(|l| (l, l + 1)).collect::<Vec<_>>()
        );
        let sixth = envelope_groups(Some(6), 1.0, 4097, band);
        // the law's own bands, cut at the band's edges, covering every line in it
        assert_eq!(sixth.first().unwrap().0, 200);
        assert_eq!(sixth.last().unwrap().1, 2000);
        assert!(sixth.windows(2).all(|w| w[0].1 == w[1].0));
        let law = band_line_ranges(1.0, 6, 4097);
        for g in &sixth[1..sixth.len() - 1] {
            assert!(law.contains(g), "{g:?} is not one of the law's bands");
        }
        assert!(
            sixth.len() > 20 && sixth.len() < 30,
            "{} sixth-octave bands from 200 to 2000 Hz",
            sixth.len()
        );
        // a third has about half as many
        let third = envelope_groups(Some(3), 1.0, 4097, band);
        assert!(
            third.len() * 2 <= sixth.len() + 2,
            "{} against {}",
            third.len(),
            sixth.len()
        );
    }

    #[test]
    fn lines_scattered_about_the_reference_are_out_on_lines_and_in_on_bands() {
        let lines = envelope_groups(None, 1.0, 4097, (200, 2000));
        let (abort, alarm, worst, judged) =
            envelope_counts(&lines, scattered, |_| 1.0, limits, 1.0);
        assert_eq!((abort, alarm, judged), (1800, 1800, 1800));
        assert!((worst.abs() - 8.0).abs() < 1e-9, "{worst}");
        // each band's mean is (6.31 + 0.158) / 2 of the reference, +5.1 dB: past
        // the alarm lines, inside the abort lines
        let bands = envelope_groups(Some(6), 1.0, 4097, (200, 2000));
        let (abort, alarm, worst, judged) =
            envelope_counts(&bands, scattered, |_| 1.0, limits, 1.0);
        assert_eq!((abort, alarm, judged), (0, bands.len(), bands.len()));
        assert!(worst > 5.0 && worst < 5.5, "{worst}");
        // widened by the soft start's relaxation, nothing is out
        let relax = 10f64.powf(0.3);
        assert_eq!(
            envelope_counts(&bands, scattered, |_| 1.0, limits, relax).1,
            0
        );
    }

    #[test]
    fn a_trip_on_bands_says_bands() {
        use crate::report::MimoTripKind;
        let trip = |bands| {
            MimoTripKind::Envelope {
                control: 3,
                abort_lines: 12,
                judged: 120,
                worst_db: 7.25,
                bands,
            }
            .words()
        };
        assert_eq!(
            trip(None),
            "Control 3 was outside its abort lines on 12 of 120 lines (worst +7.2 dB)."
        );
        assert_eq!(
            trip(Some(6)),
            "Control 3 was outside its abort lines on 12 of 120 1/6-octave bands (worst +7.2 dB)."
        );
        assert_eq!(
            trip(Some(1)),
            "Control 3 was outside its abort lines on 12 of 120 octave bands (worst +7.2 dB)."
        );
        assert_eq!(crate::report::counted(1, Some(3)), "1 1/3-octave band");
    }

    #[test]
    fn a_band_is_judged_on_the_limits_its_lines_have() {
        // lines 0 to 3 in one band; only lines 2 and 3 have an upper abort line,
        // at 2 and 4; none has a lower one
        let side = |l: usize| EnvelopeLimits {
            abort_upper: [f64::NAN, f64::NAN, 2.0, 4.0][l],
            abort_lower: f64::NAN,
            alarm_upper: f64::NAN,
            alarm_lower: f64::NAN,
        };
        let band = [(0, 4)];
        assert_eq!(
            envelope_counts(&band, |_| 2.9, |_| 1.0, side, 1.0).0,
            0,
            "under the mean of 2 and 4"
        );
        assert_eq!(
            envelope_counts(&band, |_| 3.1, |_| 1.0, side, 1.0).0,
            1,
            "over it"
        );
        assert_eq!(
            envelope_counts(&band, |_| 1e-9, |_| 1.0, side, 1.0).0,
            0,
            "no lower line to be under"
        );
        // a response that is not a number is out of nothing
        assert_eq!(
            envelope_counts(&band, |_| f64::NAN, |_| 1.0, side, 1.0),
            (0, 0, 0.0, 1)
        );
        // a band whose lines have no abort limit on either side is not judged
        let none = |_: usize| EnvelopeLimits {
            abort_upper: f64::NAN,
            abort_lower: f64::NAN,
            alarm_upper: f64::NAN,
            alarm_lower: f64::NAN,
        };
        assert_eq!(envelope_counts(&band, |_| 3.1, |_| 1.0, none, 1.0).3, 0);
    }

    fn count(lines: usize, percent: Option<f64>, judged: usize) -> usize {
        let p = crate::config::Protections {
            envelope_abort_lines: lines,
            envelope_abort_percent: percent,
            ..Default::default()
        };
        p.envelope_abort_count(judged)
    }

    /// Mutation: share the abort counts over the alarm's, pick the control with the
    /// fewest lines out as the nearest to its abort, or take the trip from the count
    /// of all controls' lines judged, in `tolerance_loop`.
    #[test]
    fn the_share_outside_counts_every_control_and_marks_the_nearest_to_its_abort() {
        let trip = |judged| count(10, Some(10.0), judged);
        let t = tolerance_loop(
            12.5,
            &[(3, 5, 0.0, 100), (10, 20, 0.0, 100), (0, 0, 0.0, 0)],
            trip,
        )
        .expect("judged");
        assert_eq!(t.time_s, 12.5);
        assert!((t.outside_alarm_pct - 12.5).abs() < 1e-12, "{t:?}");
        assert!((t.outside_abort_pct - 6.5).abs() < 1e-12, "{t:?}");
        assert!((t.worst_outside_abort_pct - 10.0).abs() < 1e-12, "{t:?}");
        assert!((t.trip_pct - 10.0).abs() < 1e-12, "{t:?}");
        assert_eq!(tolerance_loop(1.0, &[(0, 0, 0.0, 0)], trip), None);
    }

    #[test]
    fn a_percent_of_the_judged_lines_rounds_up_and_is_at_least_one() {
        assert_eq!(count(10, Some(10.0), 120), 12);
        assert_eq!(count(10, Some(10.0), 121), 13);
        assert_eq!(count(10, Some(10.0), 25), 3);
        assert_eq!(count(10, Some(10.0), 3), 1);
        assert_eq!(count(10, Some(10.0), 0), 1);
        assert_eq!(count(10, Some(100.0), 30), 30);
        assert_eq!(count(10, Some(0.5), 2000), 10);
        // a fixed count ignores how many were judged
        assert_eq!(count(7, None, 2000), 7);
    }

    #[test]
    fn declared_bands_are_kept_to_the_controlled_band() {
        let band = (10, 40);
        assert_eq!(
            checked_bands(&[(0, 8), (8, 16), (16, 32), (32, 64)], band),
            Some(vec![(10, 16), (16, 32), (32, 40)])
        );
        // A gap between bands is allowed; its lines are in no band.
        assert_eq!(
            checked_bands(&[(12, 14), (20, 30)], band),
            Some(vec![(12, 14), (20, 30)])
        );
    }

    #[test]
    fn a_malformed_declaration_is_not_used() {
        let band = (10, 40);
        assert_eq!(checked_bands(&[(16, 16)], band), None, "an empty band");
        assert_eq!(checked_bands(&[(20, 12)], band), None, "a reversed band");
        assert_eq!(
            checked_bands(&[(10, 20), (18, 30)], band),
            None,
            "overlapping"
        );
        assert_eq!(
            checked_bands(&[(20, 30), (10, 20)], band),
            None,
            "out of order"
        );
        assert_eq!(
            checked_bands(&[(0, 10), (40, 50)], band),
            None,
            "none in the band"
        );
        assert_eq!(checked_bands(&[], band), None);
    }
}
