//! A stored article model in a test, for any module (`docs/article-model.md`): the
//! model read onto the test's channels and lines, judged against what was measured on
//! the setup, held through a run, and written down.
//!
//! Nothing here drives or controls. A module says what its test is ([`Test`]), plays
//! its own check burst, and does what [`ModelRun`] answers; the states and what a
//! verdict allows are [`hertzforge_article_model::hold`]'s. The words of the wire are
//! the ones MIMO Random settled on.

use crate::mimo::holds::{Before, Holds};
use crate::mimo::model::{
    action, answered, carried, closes_json, comparison_json, full_path, ledger_json, ledger_path,
    read_ledger, real_folder, record, set_aside, standing, turned, waiting_gate, ArmedRun,
    CheckResult, Exposure, Judged, LoadRequest, Mode as WireMode, Standing, Stated,
};
use crate::protocol::{ErrorCode, MethodError};
use hertzforge_article_model::adapt::{AdaptError, Adapted, ModuleGrid, WantedLevel};
use hertzforge_article_model::apart::check;
use hertzforge_article_model::check::{
    gates_from_repeat, scaled, unit_scales, CheckInput, Directions, GaugeCondition, GaugeReading,
    Resonance, Uncertainty,
};
use hertzforge_article_model::compare::{compare, IdentityComparison};
use hertzforge_article_model::header::*;
use hertzforge_article_model::hold::{
    Decision, Hold, HoldReason, Mode, Outcome, Reading as HoldReading, Released, State, NO_LEDGER,
};
use hertzforge_article_model::holds::Held;
use hertzforge_article_model::ledger::{
    Action, ActionKind, CheckKind, Entry, Finding, Gauge, GaugePeak, Judgment, Pattern, SetupState,
    Verdict,
};
use hertzforge_article_model::{refresh, ArticleModel, IdentityRecord, ModelError, Request, C64};
use hertzforge_channel_table::{Channel, ChannelTable};
use hertzforge_dsp::check_burst::{BurstLimit, BurstNow, CheckTimes};
use hertzforge_sdm::MatrixStack;
use serde_json::{json, Map, Value};
use std::path::PathBuf;
use std::sync::Arc;

use refreshed::Refreshes;

mod burst;
mod desk;
mod refreshed;
mod seat;
mod store;

#[cfg(debug_assertions)]
#[doc(hidden)]
pub mod fault_injection;

pub use burst::{BurstPlan, Bursts, Peaks};
pub use desk::{CheckDesk, Kept, RECENT_CHECK};
pub use seat::{
    as_model, no_model, not_acknowledged, not_begun, not_taken, refusal, renewed, Armed, Do, GoOn,
    ModelCmd, ModelSlot, Next, Part, Programmed, RunLog, Seat, Signed, BEGUN, LOAD_NOT_NOW,
};
pub use store::{
    incomplete, not_written, one_drive, preview, response_of, store, InFront, OneDrive, Own,
    TestSetup,
};

pub fn refused(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

fn mode_of(m: WireMode) -> Mode {
    match m {
        WireMode::Compare => Mode::Compare,
        WireMode::Step => Mode::Step,
        WireMode::StartAtLevel => Mode::StartAtLevel,
    }
}

/// What the simulator plays, as a person reads it.
fn structure_words(name: &str) -> String {
    match name {
        "resonator_bank" => "the simulator's own structure for one drive".to_owned(),
        "structure_file" => "a structure given to the simulator as a file".to_owned(),
        other => format!("the simulator's own structure {other}"),
    }
}

// ---- the test ------------------------------------------------------------------------

/// The test a model is read onto.
#[derive(Debug, Clone)]
pub struct Test {
    pub run_id: String,
    /// The module, as a ledger names it: `random`.
    pub module: &'static str,
    pub controls: Vec<u32>,
    /// The limit channels that are not controls.
    pub limits: Vec<u32>,
    /// The other enabled monitors: a check reads each one that the model holds.
    pub monitors: Vec<u32>,
    pub drives: Vec<u32>,
    /// Whether the references are of the controls themselves, and not of what a transformation
    /// makes of them.
    pub physical: bool,
    pub grid: ModuleGrid,
    /// Lines of the whole grid, from zero frequency.
    pub lines: usize,
    /// Each control's rms over the band at full level.
    pub reference_rms: Vec<f64>,
    pub window: Window,
    pub overlap: f64,
    pub short_start: ShortStart,
    /// Whether the module may play anything made from a model on a hardware station.
    pub on_hardware: bool,
    /// What a check burst costs beside the test's own identification.
    pub times: CheckTimes,
    /// How loud a check burst is.
    pub bursts: Bursts,
    pub identity: IdentityRecord,
    /// What the simulator plays the test on ([`crate::station::structure_name`]), when the
    /// station is the simulator. Whoever reads a model onto the test sets it.
    pub structure: Option<String>,
}

/// Whether a start at level can be asked for.
#[derive(Debug, Clone, PartialEq)]
pub enum ShortStart {
    Offered,
    /// This test has no start-up to shorten, and why.
    NothingToShorten(String),
    /// The module offers no such start in any test, and why.
    NotOffered(&'static str),
}

impl Test {
    /// The rate the test samples at, from its grid.
    fn rate_hz(&self) -> f64 {
        2.0 * (self.lines as f64 - 1.0) * self.grid.df_hz
    }

    fn gauges(&self) -> Vec<u32> {
        [&self.controls[..], &self.limits, &self.monitors].concat()
    }

    /// Whether each gauge can be one of a model's: a control and a limit always, and a monitor
    /// that has a place no gauge before it has and that `keep` takes.
    fn places(&self, keep: impl Fn(usize, u32) -> bool) -> Vec<bool> {
        let rows = &self.identity.identity.setup.channels;
        let first = self.controls.len() + self.limits.len();
        (0..first + self.monitors.len())
            .map(|i| {
                let place = rows[i].place();
                let own = place.is_some() && rows[..i].iter().all(|r| r.place() != place);
                i < first || (own && keep(i, rows[i].channel))
            })
            .collect()
    }

    /// The same test with the monitors that `kept` has, by the place of each gauge.
    fn of_gauges(&self, kept: &[bool]) -> Test {
        let mut test = self.clone();
        let mut at = kept.iter();
        let mut stays = || *at.next().unwrap_or(&true);
        test.identity.identity.setup.channels.retain(|_| stays());
        let first = self.controls.len() + self.limits.len();
        let mut at = kept[first..].iter();
        test.monitors.retain(|_| *at.next().unwrap_or(&true));
        test
    }

    /// How this test's setup stands to the model `own` is of. A monitor the model does not
    /// hold does not make it another setup: the check leaves it out and says so.
    fn standing(&self, own: &IdentityRecord, untouched: bool) -> Result<Standing, ModelError> {
        let placed = self.of_gauges(&self.places(|_, _| true));
        let unknown = compare(own, &placed.identity).only_in_other;
        let known = |_, channel| unknown.iter().all(|r| r.channel != channel);
        let on = self.of_gauges(&self.places(known));
        standing(own, &on.identity, untouched)
    }

    /// Whether the station may play what is made from a model.
    fn may_play(&self) -> bool {
        self.on_hardware || self.identity.identity.setup.station.kind == "sim"
    }

    /// How a model is used when the load names no mode: in place of the identification
    /// only where the check it takes is no longer than what it replaces.
    pub fn default_mode(&self) -> WireMode {
        if self.may_play() && self.times.burst_s <= self.times.identification_s {
            WireMode::Step
        } else {
            WireMode::Compare
        }
    }

    /// The times a person chooses a mode by, and in plain words.
    fn times_json(&self) -> Value {
        let CheckTimes {
            identification_s: own,
            burst_s: burst,
            ..
        } = self.times;
        let mode = self.default_mode();
        let message = if !self.may_play() {
            "On a hardware station the test identifies in its own way and the model is only \
             compared with it."
                .to_owned()
        } else if mode == WireMode::Compare {
            format!(
                "This test identifies in about {own:.0} s and a check burst takes about \
                 {burst:.0} s, so Step costs about {:.0} s here and saves none. What it is for is \
                 a verdict on the test article before the test. Unless Step is asked for, the \
                 test identifies in its own way and the model is compared.",
                burst - own
            )
        } else {
            format!(
                "This test identifies in about {own:.0} s, and the check burst that takes its \
                 place in Step takes about {burst:.0} s. What Step is for is a verdict on the test \
                 article before the test: the run also holds for the check, so it may start no \
                 sooner."
            )
        };
        json!({"identification_s": own, "check_burst_s": burst,
               "default_mode": mode.name(), "message": message})
    }

    fn band_hz(&self) -> (f64, f64) {
        let (lo, hi) = self.grid.band;
        (
            lo as f64 * self.grid.df_hz,
            (hi - 1) as f64 * self.grid.df_hz,
        )
    }
}

pub fn row_of(ch: &Channel, role: Role) -> ChannelRow {
    let stated = |s: &str| Some(s.trim().to_owned()).filter(|s| !s.is_empty());
    let a = &ch.analysis;
    let gauge = role != Role::Drive;
    let sensor = Sensor {
        make: stated(&a.make),
        model: stated(&a.model),
        serial: stated(&a.serial_number),
    };
    // A degree of freedom is both of them or neither.
    let place = a.node.zip(stated(&a.direction));
    ChannelRow {
        channel: ch.index,
        label: stated(&ch.description).unwrap_or_else(|| ch.index.to_string()),
        node: place.as_ref().map(|p| u64::from(p.0)),
        direction: place.map(|p| p.1),
        role,
        quantity: stated(&a.channel_type).filter(|_| gauge),
        units: if gauge {
            ch.units.name().to_owned()
        } else {
            "V".into()
        },
        polarity: Some(match ch.polarity {
            hertzforge_channel_table::Polarity::Positive => Polarity::Positive,
            hertzforge_channel_table::Polarity::Negative => Polarity::Negative,
        }),
        sensor: (gauge && sensor != Sensor::default()).then_some(sensor),
        // The channel table holds the value and not where it came from.
        sensitivity: gauge.then_some(Sensitivity {
            mv_per_unit: ch.sensitivity_mv_per_eu,
            source: SensitivitySource::NotStated,
            record_sha256: None,
        }),
    }
}

/// The identity of the unit and setup in front of the service: the part the channel
/// table and the station hold, and what a person stated. The rows are in the order of
/// an identification's matrices.
pub fn identity_of(
    channels: &[(u32, Role)],
    table: &ChannelTable,
    station: Station,
    stated: &Stated,
) -> Result<IdentityRecord, String> {
    let gains = stated.declared.as_ref();
    let gains = gains.and_then(|d| d.amplifier_gains.as_ref());
    for g in gains.into_iter().flatten() {
        if !channels.contains(&(g.channel, Role::Drive)) {
            return Err(format!(
                "an amplifier gain is stated for channel {}, which is not a drive",
                g.channel
            ));
        }
    }
    let rows = channels.iter().map(|&(channel, role)| {
        let row = table.channels.iter().find(|c| c.index == channel);
        row.map(|c| row_of(c, role))
            .ok_or_else(|| format!("channel {channel} is not in the channel table"))
    });
    Ok(IdentityRecord {
        identity: Identity {
            design: stated.design.clone(),
            unit: stated.unit.clone(),
            setup: Setup {
                channels: rows.collect::<Result<_, _>>()?,
                station,
                transformations: None,
                declared: stated.declared.clone(),
            },
        },
        response_values: None,
        drive_values: None,
    })
}

/// How rows with no whole place are put right, when there are any.
pub fn no_place(rows: &[ChannelRow]) -> Option<String> {
    let missing: Vec<String> = rows
        .iter()
        .filter(|r| r.place().is_none())
        .map(|r| format!("{} ({})", r.channel, r.label))
        .collect();
    (!missing.is_empty()).then(|| {
        format!(
            "channel {} has no place on the test article: a gauge needs a node, a direction and \
             a channel type in the channel table, and a drive a node and a direction",
            missing.join(", ")
        )
    })
}

/// `said`, that a channel has no match, with what to do about it when the reason is a
/// channel with no whole place: it matches nothing.
pub fn with_places(said: String, c: &IdentityComparison) -> String {
    let what = "a node and a direction, and a gauge a channel type too";
    if c.only_in_model.iter().any(|r| !r.has_place) {
        format!(
            "{said} (the model was stored with no whole place for its channels: give each \
             {what}, in the channel table, and measure the model again)"
        )
    } else if c.only_in_other.iter().any(|r| !r.has_place) {
        format!("{said} (give each channel of this test {what}, in the channel table)")
    } else {
        said
    }
}

/// `standing`'s comparison as data. A model measured at another sample rate than the test's is
/// among the differences: its response may read otherwise with nothing touched. It is not of the
/// setup, so it neither refuses the model nor makes the setup another.
fn compared_json(standing: &Standing, model_hz: f64, test: &Test) -> Value {
    let mut v = comparison_json(standing);
    let test_hz = test.rate_hz();
    if (model_hz / test_hz - 1.0).abs() > 1e-6 {
        if let Some(d) = v["differences"].as_array_mut() {
            d.push(
                json!({"part": "station", "name": "sample_rate", "outcome": "differs",
                          "model": format!("{model_hz} Hz"), "test": format!("{test_hz} Hz")}),
            );
        }
    }
    v
}

/// 10 log10 of the mean of each rms over its reference, squared.
pub fn overall_db(rms: &[f64], reference: &[f64]) -> f64 {
    let ratios = rms.iter().zip(reference).map(|(a, r)| (a / r).powi(2));
    10.0 * (ratios.sum::<f64>() / rms.len().max(1) as f64).log10()
}

// ---- the model on the test -------------------------------------------------------------

/// A model read onto a test: its response on the test's channels and lines.
#[derive(Debug, Clone)]
pub struct Loaded {
    pub request: LoadRequest,
    pub content_hash: String,
    pub test: Arc<Test>,
    pub standing: Standing,
    own: IdentityRecord,
    /// The sample rate the model was measured at.
    model_hz: f64,
    gates: Gates,
    level: usize,
    levels: usize,
    level_overall_db: Option<f64>,
    source: Source,
    /// The level a check compares with, the model's reference level.
    checked: Checked,
    /// What the climb that made it met ([`climb_json`]).
    climb: Value,
    /// Where the test goes past what was measured, as data; `null`: nowhere.
    outside: Value,
    /// Gauges by drives over the whole grid, zero where the model has nothing.
    pub frf: MatrixStack,
    /// Of each gauge with all the drives, line-major; NaN where the model stores none.
    pub coherence: Vec<f64>,
    /// What each drive played over the test's band, volts.
    pub drive_vrms: Vec<f64>,
    /// The band's lines the model covers.
    covered: Vec<usize>,
    /// The model's row for each of the test's gauges and drives.
    gauge_rows: Vec<ChannelRow>,
    drive_rows: Vec<ChannelRow>,
    /// The gauges with no match in the model.
    left_out: Vec<bool>,
    /// The model's own reference rms of each control.
    control_reference: Option<Vec<f64>>,
    /// The test's channels that state another polarity than the model's, and that in words.
    turned: Vec<(u32, String)>,
    /// The service's register of holds, for this measurement on this setup.
    pub holds: Holds,
    /// The model's ledger as it was when the model was loaded.
    history: Value,
    /// What has been kept beside the model since it was measured.
    refreshes: Refreshes,
    /// The burst made from it on this test, once it was asked for.
    burst: std::sync::OnceLock<Option<BurstPlan>>,
}

/// The level of a model that a check compares with, on the test's grid. It is the survey, as the
/// format says, and not the level a run starts from: a louder level played a drive shaped to the
/// article, which reads a narrow resonance otherwise than a flat one does, and an article nobody
/// touched would then read as changed.
#[derive(Debug, Clone)]
struct Checked {
    level: usize,
    on: OnTest,
    averages: f64,
    resonances: Vec<Resonance>,
}

/// A response of the model on the test's grid, in the order of the test's gauges and drives.
#[derive(Debug, Clone)]
struct OnTest {
    frf: MatrixStack,
    coherence: Vec<f64>,
    covered: Vec<usize>,
}

/// Each frame's worth of independent averages, for Welch frames of `window` that
/// overlap by `overlap`.
fn frame_worth(window: Window, overlap: f64) -> f64 {
    const N: usize = 1024;
    let w = |k: usize| match window {
        Window::Boxcar => 1.0,
        Window::Hann => 0.5 - 0.5 * (2.0 * std::f64::consts::PI * k as f64 / N as f64).cos(),
    };
    let hop = (((1.0 - overlap) * N as f64).round() as usize).max(1);
    let power: f64 = (0..N).map(|k| w(k) * w(k)).sum();
    let shared: f64 = (1..)
        .map(|j| j * hop)
        .take_while(|s| *s < N)
        .map(|s| {
            let r = (0..N - s).map(|k| w(k) * w(k + s)).sum::<f64>() / power;
            r * r
        })
        .sum();
    1.0 / (1.0 + 2.0 * shared)
}

fn unreadable(e: ModelError) -> MethodError {
    let reason = match e {
        ModelError::Hash { .. } => "model_damaged",
        _ => "model_unreadable",
    };
    refused(reason, format!("The model cannot be read: {e}."))
}

fn unusable(words: impl std::fmt::Display) -> MethodError {
    refused(
        "model_mismatch",
        format!("The model cannot stand in for an identification of this test: {words}."),
    )
}

fn at_level_refused(why: &str) -> MethodError {
    refused(
        "start_at_level_refused",
        format!(
            "Start at level is for the model's own unit and untouched setup: {why}. Load the \
             model with mode step."
        ),
    )
}

fn adapt_refused(e: AdaptError) -> MethodError {
    match e {
        AdaptError::Model(e) => unreadable(e),
        e => refused(e.name(), format!("The model was not loaded: {e}.")),
    }
}

fn level_of(level_db: Option<f64>) -> WantedLevel {
    level_db.map_or(WantedLevel::Highest, WantedLevel::Nearest)
}

/// Whether a model that stands as `st` may be used in `mode`.
fn may_use(mode: Mode, st: &Standing) -> Result<(), MethodError> {
    let detail = || json!({"identity": comparison_json(st)});
    if mode == Mode::Compare {
        return Ok(());
    }
    if let Some(first) = st.unusable.first() {
        return Err(unusable(first).with_detail(detail()));
    }
    if mode == Mode::StartAtLevel && st.state != SetupState::Same {
        let why = st.not_same.first().map_or("it is not", String::as_str);
        return Err(at_level_refused(why).with_detail(detail()));
    }
    Ok(())
}

impl Loaded {
    /// Read the model a request names onto the test. Nothing is driven. `place` is what is
    /// held on the setup's channels ([`Holds::on`]).
    pub fn open(
        request: LoadRequest,
        test: Arc<Test>,
        place: &Holds,
    ) -> Result<Loaded, MethodError> {
        let m = ArticleModel::read(&request.path).map_err(unreadable)?;
        let mut on = Self::read(&m, request, test, place)?;
        let (path, model) = (&on.request.path, &on.content_hash);
        if on.mode() != Mode::Compare {
            waiting_gate(path, model, &on.holds)?;
        }
        // Read again, since a hold that waited may be in the register only now.
        on.history = ledger_json(path, model, &on.holds);
        Ok(on)
    }

    /// The same model read again onto the test as it was armed. The channel table must
    /// be the one the model was loaded onto. `channels` are the setup's, by the station's
    /// own names.
    pub fn at_arm(&self, armed: Test, channels: Vec<String>) -> Result<Loaded, MethodError> {
        let rows = |t: &Test| t.identity.identity.setup.channels.clone();
        if rows(&armed) != rows(&self.test) {
            return Err(unusable(
                "the channel table changed after the model was loaded, so load the model again",
            ));
        }
        let place = self.holds.on_channels(channels);
        Self::open(self.request.clone(), Arc::new(armed), &place)
    }

    /// The run is about to use the model: the register says so while it can be written. A
    /// comparison is not refused when it cannot.
    pub fn begin(&self) -> Result<(), MethodError> {
        if !self.request.plays() {
            return Ok(());
        }
        let begun = self.holds.begin(&self.content_hash, &self.folder());
        match self.mode() {
            Mode::Compare => Ok(()),
            _ => begun,
        }
    }

    /// The model's real folder, as the register names it.
    fn folder(&self) -> String {
        real_folder(&self.request.path).display().to_string()
    }

    /// [`Self::open`] with the model's folder read. A preview asks this too, so what it
    /// says of a load is what the load would say.
    fn read(
        m: &ArticleModel,
        request: LoadRequest,
        test: Arc<Test>,
        place: &Holds,
    ) -> Result<Loaded, MethodError> {
        if refresh::is_refresh(m.header()) {
            let of = m.header().provenance.parent_model.as_deref();
            return Err(refused(
                "model_is_refresh",
                format!(
                    "This is a refresh of the model {}, made by a check after a test. Load that \
                     model: the test then starts from its newest refresh, and every check is \
                     judged against the model as it was measured too.",
                    of.unwrap_or("it was made of")
                ),
            ));
        }
        let mut on = Self::read_one(m, request, test, place)?;
        on.refreshes = Refreshes::find(&on, |m, named| {
            let request = LoadRequest {
                path: named.folder.clone(),
                content_hash: named.content_hash.clone(),
                level_db: None,
                ..on.request.clone()
            };
            Self::read_one(m, request, on.test.clone(), place)
        });
        Ok(on)
    }

    /// One model, a refresh or not, on the test.
    fn read_one(
        m: &ArticleModel,
        request: LoadRequest,
        test: Arc<Test>,
        place: &Holds,
    ) -> Result<Loaded, MethodError> {
        if m.content_hash() != request.content_hash {
            return Err(refused(
                "model_hash_mismatch",
                format!(
                    "The model in {} is {} and the one asked for is {}; choose the folder of the \
                     model that is meant.",
                    request.path.display(),
                    m.content_hash(),
                    request.content_hash
                ),
            )
            .with_detail(
                json!({"content_hash": m.content_hash(), "asked": request.content_hash}),
            ));
        }
        let mode = mode_of(request.mode);
        let own = m.identity_record().map_err(unreadable)?;
        let st = test
            .standing(&own, request.untouched.is_some())
            .map_err(unreadable)?;
        let detail = json!({"identity": comparison_json(&st)});
        let replaces = mode != Mode::Compare;
        // The run itself, or the check burst after it.
        let plays = replaces || request.check_after;
        let h = m.header();
        // No other setup, station or model would change this one.
        if let (Mode::StartAtLevel, ShortStart::NotOffered(why)) = (mode, &test.short_start) {
            let words = format!("{why} Load the model with mode step.");
            return Err(refused("start_at_level_not_offered", words).with_detail(detail));
        }
        if plays && !replaces && !test.may_play() {
            return Err(refused(
                "model_hardware_off",
                "The check after the run plays a burst made from the stored model, and on a \
                 hardware station nothing made from a model is played: that is offered on the \
                 simulator only until it has been tried on the bench. Load the model in compare \
                 without check_after.",
            )
            .with_detail(detail));
        }
        // The simulator has more than one structure of its own. Two of them compared are no
        // change of the article, in any mode: nothing is driven and no hold is raised.
        let measured_on = h
            .climb
            .as_ref()
            .and_then(|c| c.simulated_structure.as_ref());
        if let Some((model, here)) = measured_on.zip(test.structure.as_ref()) {
            if model != here {
                return Err(refused(
                    "model_other_structure",
                    format!(
                        "The model was measured on {}, and this test would run on {}. Those are \
                         two structures and not one that changed, so they are not compared. Select \
                         the simulator, and a channel table, as they were for the model, or measure \
                         a model as they are now.",
                        structure_words(model),
                        structure_words(here)
                    ),
                )
                .with_detail(json!({"identity": comparison_json(&st),
                                    "measured_on": model, "runs_on": here})));
            }
        }
        // Before the station's own differences, which say less of why.
        if plays && test.identity.identity.setup.station.kind != "sim" {
            let not_measured = if h.provenance.made_by == MadeBy::Computed {
                Some(("model_computed", "it was computed and not measured"))
            } else if h.provenance.source == Source::Sim {
                Some(("model_simulated", "it was measured on the simulator"))
            } else {
                None
            };
            if let Some((reason, why)) = not_measured {
                let e = unusable(format!("{why}, and this station is hardware"));
                return Err(refused(reason, e.message).with_detail(detail));
            }
        }
        if replaces && !test.may_play() {
            return Err(refused(
                "model_hardware_off",
                "On a hardware station this test identifies for itself: only a run on the \
                 simulator takes a stored model in its place, until that has been \
                 tried on the bench. Load the model with mode compare.",
            )
            .with_detail(detail));
        }
        may_use(mode, &st)?;
        if let Some(first) = st.unusable.first().filter(|_| plays) {
            return Err(unusable(first).with_detail(detail));
        }
        if let (Mode::StartAtLevel, ShortStart::NothingToShorten(why)) = (mode, &test.short_start) {
            return Err(at_level_refused(why).with_detail(detail));
        }
        let mut on = m
            .adapted(level_of(request.level_db), test.grid)
            .map_err(adapt_refused)?;
        if plays {
            on = on.whole(m).map_err(adapt_refused)?;
        }
        let level = on.level;

        // The model's gauge and drive behind each of the test's, by place.
        let (gauges, drives) = (h.gauges(), h.drives());
        let at = |rows: &[&ChannelRow], channel: u32| {
            let matched = st.comparison.rows.iter();
            let c = matched
                .clone()
                .find(|r| r.other.channel == channel)
                .map(|r| r.model.channel)?;
            rows.iter().position(|r| r.channel == c)
        };
        let test_gauges = test.gauges();
        let from: Vec<Option<usize>> = test_gauges.iter().map(|&c| at(&gauges, c)).collect();
        let mut drive_from = Vec::new();
        for &d in &test.drives {
            drive_from.push(at(&drives, d).ok_or_else(|| {
                let said = format!("drive {d} has no match in the model");
                unusable(with_places(said, &st.comparison)).with_detail(detail.clone())
            })?);
        }
        if drives.len() != drive_from.len() {
            return Err(unusable(format!(
                "the model has {} drives and this test {}",
                drives.len(),
                drive_from.len()
            ))
            .with_detail(detail));
        }
        if from.iter().all(Option::is_none) {
            let said = "no gauge of this test is in the model".to_owned();
            let said = with_places(said, &st.comparison);
            return Err(unusable(said).with_detail(detail));
        }

        let checked = h.surveys.reference_level;
        let checked_on = m
            .adapted(WantedLevel::Number(checked), test.grid)
            .map_err(adapt_refused)?;
        let survey = m.random(checked).map_err(unreadable)?;
        let checked = Checked {
            level: checked,
            on: on_test(&checked_on, &test, &from, &drive_from),
            averages: survey.frames as f64 * frame_worth(survey.window, survey.overlap),
            resonances: (h.levels[checked].resonances.iter().flatten())
                .map(Into::into)
                .collect(),
        };
        let OnTest {
            frf,
            coherence,
            covered,
        } = on_test(&on, &test, &from, &drive_from);
        let (f_lo, f_hi) = test.band_hz();
        let g = &h.grid;
        let drive = m.drive_matrix(level).map_err(unreadable)?;
        let in_band = |b: &usize| {
            let f = (g.band[0] + b) as f64 * g.df_hz;
            f >= f_lo - 0.5 * g.df_hz && f <= f_hi + 0.5 * g.df_hz
        };
        let drive_vrms: Vec<f64> = drive_from
            .iter()
            .map(|&d| {
                let lines = (0..drive.lines()).filter(in_band);
                let power: f64 = lines.map(|b| drive.get(b, d, d).re.max(0.0)).sum();
                (power * g.df_hz).sqrt()
            })
            .collect();
        if let Some(k) = drive_vrms.iter().position(|v| *v <= 0.0) {
            if plays {
                return Err(unusable(format!(
                    "its level {level} did not play drive {}",
                    test.drives[k]
                )));
            }
        }

        // What this test asks for against what was measured.
        let model_controls = h.controls();
        let own_reference = |i: usize| -> Option<f64> {
            let c = gauges[from[i]?].channel;
            let at = model_controls.iter().position(|r| r.channel == c)?;
            h.level_reference.rms.get(at).copied()
        };
        let control_reference: Option<Vec<f64>> = (test.physical
            && h.response_transformation().is_none())
        .then(|| (0..test.controls.len()).map(own_reference).collect())
        .flatten();
        let asked = Request {
            band_hz: Some((f_lo, f_hi)),
            overall_db: control_reference
                .as_ref()
                .map(|own| overall_db(&test.reference_rms, own))
                .filter(|db| db.is_finite()),
            gauges: (0..test.controls.len())
                .filter(|_| test.physical)
                .filter_map(|i| Some((gauges[from[i]?].channel, test.reference_rms[i])))
                .collect(),
        };
        let gauge_rows: Vec<ChannelRow> = from
            .iter()
            .zip(&test.identity.identity.setup.channels)
            .map(|(g, own)| g.map_or_else(|| own.clone(), |g| gauges[g].clone()))
            .collect();
        let lv = &h.levels[level];
        let holds = place.of_model(m);
        Ok(Loaded {
            content_hash: m.content_hash().to_owned(),
            gates: match &h.surveys.repeat_reading {
                Some(r) => gates_from_repeat(r),
                None => Gates::default(),
            },
            level,
            levels: h.levels.len(),
            level_overall_db: lv.reached.overall_db,
            source: h.provenance.source,
            checked,
            climb: climb_json(h),
            outside: outside_json(m, &asked),
            frf,
            coherence,
            drive_vrms,
            covered,
            gauge_rows,
            drive_rows: drive_from.iter().map(|&d| drives[d].clone()).collect(),
            left_out: from.iter().map(Option::is_none).collect(),
            control_reference,
            history: ledger_json(&request.path, m.content_hash(), &holds),
            holds,
            turned: turned(&st),
            refreshes: Refreshes::default(),
            burst: std::sync::OnceLock::new(),
            own,
            model_hz: h.grid.sample_rate_hz,
            standing: st,
            test,
            request,
        })
    }

    /// The response a run starts from: the newest refresh, or the model itself.
    pub fn newest(&self) -> &Loaded {
        self.refreshes.used.as_ref().map_or(self, |r| &r.on)
    }

    /// Whether this is known on every line and gauge that `other` is.
    fn covers(&self, other: &Loaded) -> bool {
        let mut gauges = self.left_out.iter().zip(&other.left_out);
        self.covered == other.covered && gauges.all(|(here, there)| !here || *there)
    }

    pub fn level(&self) -> usize {
        self.level
    }

    pub fn mode(&self) -> Mode {
        mode_of(self.request.mode)
    }

    /// The test's own gauges: channel, label and unit.
    fn test_gauges(&self) -> Vec<(u32, String, String)> {
        let rows = self.test.identity.identity.setup.channels.iter();
        rows.filter(|r| r.role != Role::Drive)
            .map(|r| (r.channel, r.label.clone(), r.units.clone()))
            .collect()
    }

    /// The test's gauges that no check reads, since the model does not hold them.
    fn not_checked(&self) -> Vec<(u32, String, String)> {
        let left_out = self.test_gauges().into_iter().zip(&self.left_out);
        left_out.filter(|(_, out)| **out).map(|(g, _)| g).collect()
    }

    /// The same as a finding of a check, whatever else it found.
    fn unread(&self) -> Option<Finding> {
        let gauges = self.not_checked();
        let names: Vec<String> = gauges.iter().map(|g| self.gauge_words(g.0).0).collect();
        (!gauges.is_empty()).then(|| Finding {
            pattern: Pattern::GaugeNotJudged,
            gauges: gauges.iter().map(|g| self.gauge_of(g.0)).collect(),
            modes: None,
            gain_change_db: None,
            delay_change_s: None,
            note: Some(format!(
                "not checked, since the model does not hold it: {}",
                names.join(", ")
            )),
        })
    }

    /// What a burst that was ended early is written down as: the gauge that read far over
    /// the model's prediction, and by how much.
    pub fn ended_by(&self, channel: u32, measured_rms: f64, predicted_rms: f64) -> Finding {
        let (name, unit) = self.gauge_words(channel);
        let gain = 20.0 * (measured_rms / predicted_rms).log10();
        Finding {
            pattern: Pattern::OverPrediction,
            gauges: self.gauge_of(channel).map(|g| vec![g]),
            modes: None,
            gain_change_db: gain.is_finite().then_some(gain),
            delay_change_s: None,
            note: Some(format!(
                "{name} read {measured_rms:.3} {unit}rms where the model predicts \
                 {predicted_rms:.3} {unit}rms, so the burst was ended early"
            )),
        }
    }

    /// A channel by its own label, and its unit with a space after it.
    fn gauge_words(&self, channel: u32) -> (String, String) {
        let all = self.test_gauges();
        all.iter().find(|g| g.0 == channel).map_or_else(
            || (format!("channel {channel}"), String::new()),
            |(_, label, unit)| (format!("channel {channel} ({label})"), format!("{unit} ")),
        )
    }

    /// The model's gauge that a channel of the test is.
    fn gauge_of(&self, channel: u32) -> Option<Gauge> {
        let at = self.test_gauges().iter().position(|g| g.0 == channel)?;
        self.gauge_rows.get(at).map(|r| Gauge {
            channel: r.channel,
            node: r.node,
            direction: r.direction.clone(),
        })
    }

    /// The finding of a burst that a limit of the test ended.
    pub fn limited_by(&self, by: &BurstLimit) -> Finding {
        let (measured, limit) = (by.measured, by.limit);
        let note = match (by.channel_index, by.freq_hz) {
            (Some(channel), Some(hz)) => {
                let (name, unit) = self.gauge_words(channel);
                let unit = unit.trim_end();
                format!(
                    "{name} reached its limit at {hz:.1} Hz, {measured:.3e} {unit}^2/Hz against \
                     {limit:.3e}, so the burst was cut there"
                )
            }
            (Some(channel), None) => {
                let (name, unit) = self.gauge_words(channel);
                format!(
                    "{name} reached the test's response limit, {measured:.4} {unit}rms against \
                     {limit:.4}, so the burst was cut there"
                )
            }
            (None, Some(hz)) if !self.test.physical => format!(
                "a controlled quantity or a virtual limit reached the test's limit at {hz:.1} Hz, \
                 {measured:.3e} against {limit:.3e}, so the burst was cut there"
            ),
            (None, _) => format!(
                "the control response reached the test's abort line at {:.1} Hz, {measured:.3e} \
                 against {limit:.3e}, so the burst was cut there",
                by.freq_hz.unwrap_or(0.0)
            ),
        };
        let gauge = by.channel_index.and_then(|c| self.gauge_of(c));
        Finding {
            pattern: Pattern::LimitReached,
            gauges: gauge.map(|g| vec![g]),
            modes: None,
            gain_change_db: None,
            delay_change_s: None,
            note: Some(note),
        }
    }

    /// The gauges `pick` takes, by the test's own names: `channel 3 (3X+)`.
    fn named(&self, read: &Judged, pick: impl Fn(&GaugeReading) -> bool) -> String {
        let all = self.test_gauges();
        let names: Vec<String> = (read.gauges.iter().filter(|g| pick(g)))
            .filter_map(|g| all.get(g.gauge))
            .map(|(channel, label, _)| format!("channel {channel} ({label})"))
            .collect();
        names.join(", ")
    }

    /// Compare a measured response with the model.
    fn judge(&self, m: &Measured) -> Result<Judged, String> {
        self.judge_by(
            m,
            &Against {
                frf: &self.checked.on.frf,
                coherence: &self.checked.on.coherence,
                covered: &self.checked.on.covered,
                averages: self.checked.averages,
                resonances: &self.checked.resonances,
                setup: self.standing.state,
                turned: &self.turned,
            },
        )
    }

    /// Compare a measured response with one measured earlier in the same run, by the
    /// model's gates.
    fn judge_since(&self, m: &Measured, before: &Measured) -> Result<Judged, String> {
        self.judge_by(
            m,
            &Against {
                frf: &before.frf,
                coherence: &before.coherence,
                covered: &self.covered,
                averages: self.averages_of(before.frames),
                resonances: &[],
                setup: SetupState::Same,
                turned: &[],
            },
        )
    }

    fn averages_of(&self, frames: usize) -> f64 {
        frames as f64 * frame_worth(self.test.window, self.test.overlap)
    }

    fn judge_by(&self, m: &Measured, to: &Against) -> Result<Judged, String> {
        let (_, n, nd) = self.frf.dims();
        let rms = &m.exposure.response_rms;
        let conditions: Vec<GaugeCondition> = (self.test.gauges().iter().enumerate())
            .map(|(i, channel)| {
                if self.left_out[i] || rms[i].is_nan() {
                    GaugeCondition::LeftOut
                } else if m.overloaded.contains(channel) {
                    GaugeCondition::Saturated
                } else if rms[i] <= 0.0 {
                    GaugeCondition::Missing
                } else {
                    GaugeCondition::Ok
                }
            })
            .collect();
        // Every line both know, above zero frequency.
        let finite = |s: &MatrixStack, l: usize| {
            let mut on = s.line(l).iter();
            on.all(|v| v.re.is_finite() && v.im.is_finite())
        };
        let known = |l: &usize| *l > 0 && finite(&m.frf, *l) && finite(to.frf, *l);
        let lines: Vec<usize> = to.covered.iter().copied().filter(known).collect();
        let band = self.band_lines();
        if 2 * lines.len() < band {
            return Err(format!(
                "only {} of the band's {band} lines could be compared, and a verdict needs half of \
                 them",
                lines.len()
            ));
        }
        let freqs: Vec<f64> = lines
            .iter()
            .map(|&l| l as f64 * self.test.grid.df_hz)
            .collect();
        let take = |s: &MatrixStack| -> Vec<C64> {
            lines.iter().flat_map(|&l| s.line(l)).copied().collect()
        };
        let share = |c: &[f64]| -> Vec<f64> {
            let on = lines.iter().flat_map(|&l| &c[l * n..(l + 1) * n]);
            on.map(|v| if v.is_finite() { *v } else { 0.0 }).collect()
        };
        let gauges: Vec<&ChannelRow> = self.gauge_rows.iter().collect();
        let drives: Vec<&ChannelRow> = self.drive_rows.iter().collect();
        let (stored, measured) = (take(to.frf), take(&m.frf));
        let scales = unit_scales(&gauges, nd, &stored).map_err(|e| e.to_string())?;
        let (stored, mut measured) = (scaled(&stored, nd, &scales), scaled(&measured, nd, &scales));
        // No polarity is applied to samples, so a channel that states the other one was measured
        // with its sign the other way round from the model's.
        if !to.turned.is_empty() {
            let sign = |channel: &u32| match to.turned.iter().any(|t| t.0 == *channel) {
                true => -1.0,
                false => 1.0,
            };
            let gauge: Vec<f64> = self.test.gauges().iter().map(sign).collect();
            let drive: Vec<f64> = self.test.drives.iter().map(sign).collect();
            for (k, v) in measured.iter_mut().enumerate() {
                *v = v.scale(gauge[(k / nd) % n] * drive[k % nd]);
            }
        }
        let (burst, own) = (share(&m.coherence), share(to.coherence));
        // Each drive is a direction of its own; one that did not play measured none.
        let drive_rms = &m.exposure.drive_rms;
        let played: Vec<bool> = lines
            .iter()
            .flat_map(|_| drive_rms.iter().map(|v| *v > 0.0))
            .collect();
        // Where the model's own coherence is not known, the measurement's stands for both.
        let own_known = lines
            .iter()
            .all(|&l| (0..n).all(|i| self.left_out[i] || to.coherence[l * n + i].is_finite()));
        let found = check(&CheckInput {
            gauges: n,
            drives: nd,
            freqs_hz: &freqs,
            stored: &stored,
            measured: &measured,
            burst: Uncertainty {
                coherence: &burst,
                averages: self.averages_of(m.frames),
            },
            stored_uncertainty: own_known.then_some(Uncertainty {
                coherence: &own,
                averages: to.averages,
            }),
            directions: Some(Directions {
                measured: &played,
                vectors: None,
            }),
            conditions: Some(&conditions),
            resonances: to.resonances,
            gates: self.gates,
            setup: to.setup,
            sample_s: 1.0 / self.model_hz.min(self.test.rate_hz()),
        })
        .map_err(|e| e.to_string())?;
        let judgment = found
            .judgment(&gauges, &drives)
            .map_err(|e| e.to_string())?;
        let mut judged = Judged::from(judgment);
        judged.lines = lines.len();
        judged.gauges = found.gauges;
        judged.would_read = (found.verdict == Verdict::ComparedOnly).then_some(found.if_same);
        Ok(judged)
    }

    /// Whether nothing that was judged is over the lower gate, so what keeps the reading
    /// from current is only a gauge that could not be judged.
    fn reads_as_the_model(&self, j: &Judgment) -> bool {
        j.reading.clone().is_some_and(|mut r| {
            r.gauges_not_judged = None;
            self.gates.judge_against(&r, &self.checked.resonances) == Verdict::Current
        })
    }

    /// What earlier runs left for a person, but for the run `run_uid`.
    fn earlier_hold(&self, run_uid: &str) -> Vec<HoldReason> {
        carried(&self.request.path, &self.content_hash, &self.holds, run_uid)
    }

    /// The channels that state another polarity than the model's, in words.
    fn turned_rows(&self) -> Option<String> {
        let words: Vec<&str> = self.turned.iter().map(|t| t.1.as_str()).collect();
        (!words.is_empty()).then(|| words.join(", "))
    }

    /// A reading as [`Hold`] is asked about it.
    fn reading(
        &self,
        r: &Judged,
        over: Option<String>,
        failed: Option<String>,
        earlier_hold: Vec<HoldReason>,
    ) -> HoldReading {
        let short = self.named(r, |g| !g.is_judged());
        let j = &r.judgment;
        let limited = j.sorting.iter().any(|f| f.pattern == Pattern::LimitReached);
        let (limit_reached, over_prediction) = if limited { (over, None) } else { (None, over) };
        HoldReading {
            verdict: j.verdict,
            alarms: j.alarms(),
            one_gauge: self.named(r, |g| g.is_change),
            bands_aside: j.reading.as_ref().and_then(|r| r.bands_words()),
            gauges_short: (!short.is_empty()).then_some(short),
            moved: j.decided().and_then(|d| d.resonance).map(|m| {
                format!(
                    "Resonance {} moved from {:.1} to {:.1} Hz ({:+.2} percent)",
                    m.mode, m.f_before_hz, m.f_after_hz, m.shift_percent
                )
            }),
            over_prediction,
            limit_reached,
            not_judged: failed.or_else(|| self.faults(j)),
            would_read: r.would_read,
            as_the_model: self.reads_as_the_model(j),
            earlier_hold,
            polarity: self.turned_rows().filter(|_| j.alarms().any()),
            both: None,
            too_quiet: false,
        }
    }

    /// The gauges that could not be used, each with what is wrong with it.
    fn faults(&self, j: &Judgment) -> Option<String> {
        let gauges = self.test.gauges();
        let words = j.sorting.iter().filter_map(|f| {
            let what = match f.pattern {
                Pattern::GaugeMissing => "read nothing",
                Pattern::GaugeSaturated => "clipped",
                Pattern::CoherenceLost => "did not follow the drive",
                _ => return None,
            };
            let of = |g: &Gauge| {
                let at = self.gauge_rows.iter().position(|r| r.channel == g.channel);
                at.map(|i| format!("{} {what}", self.gauge_words(gauges[i]).0))
            };
            let each: Vec<String> = f.gauges.iter().flatten().filter_map(of).collect();
            (!each.is_empty()).then(|| each.join(", "))
        });
        let words: Vec<String> = words.collect();
        (!words.is_empty()).then(|| words.join(", "))
    }

    fn band_lines(&self) -> usize {
        self.test.grid.band.1 - self.test.grid.band.0
    }

    /// Nothing was compared, and why it is `verdict`.
    fn not_judged(&self, verdict: Verdict) -> Judged {
        let judgment = Judgment {
            reading: None,
            gates: self.gates,
            verdict,
            sorting: Vec::new(),
            extent: None,
            worst_band_noise: None,
        };
        judgment.into()
    }

    /// The ledger's entry for a judgment, with what was done about it.
    fn entry(
        &self,
        run: &ArmedRun,
        measured: &Exposure,
        peaks: Option<&Peaks>,
        j: Judgment,
        out: &Outcome,
    ) -> Entry {
        let nc = self.control_reference.as_ref().map_or(0, Vec::len);
        let overall = self.control_reference.as_ref().and_then(|own| {
            let db = overall_db(measured.response_rms.get(..nc)?, own);
            db.is_finite().then_some(db)
        });
        Entry {
            seq: 0,
            time: Time {
                unix: now_unix(),
                utc_offset_s: run.utc_offset_s,
            },
            kind: out.kind,
            source: run.source,
            run: Run {
                run_uid: run.run_uid.clone(),
                test: self.test.module.into(),
                folder: None,
            },
            checked: self.standing.checked.clone(),
            declared_by: (self.standing.state == SetupState::Same).then(|| self.request.by.clone()),
            setup: self.standing.state,
            drive_rms_v: self.in_model_order(&measured.drive_rms),
            drive_peak_v: peaks.and_then(|p| self.in_model_order(&p.drive)),
            gauge_peaks: peaks.map(|p| self.gauge_peaks(&p.response)),
            overall_db: overall,
            time_at_level_s: (measured.seconds > 0.0).then_some(measured.seconds),
            reading: j.reading,
            gates: j.gates,
            verdict: j.verdict,
            sorting: j.sorting.into_iter().chain(self.unread()).collect(),
            extent: j.extent,
            worst_band_noise: j.worst_band_noise,
            action: out.action.clone(),
        }
    }

    fn gauge_peaks(&self, response: &[f64]) -> Vec<GaugePeak> {
        let units = self.test_gauges().into_iter().map(|g| g.2);
        (self.gauge_rows.iter().zip(&self.left_out))
            .zip(units.zip(response))
            .filter(|((_, out), (_, peak))| !**out && peak.is_finite())
            .map(|((row, _), (unit, peak))| GaugePeak {
                channel: row.channel,
                unit,
                peak: *peak,
            })
            .collect()
    }

    fn in_model_order(&self, drives: &[f64]) -> Option<Vec<f64>> {
        let rows = &self.own.identity.setup.channels;
        let mut out = Vec::new();
        for r in rows.iter().filter(|r| r.role == Role::Drive) {
            let at = (self.drive_rows.iter()).position(|d| d.channel == r.channel)?;
            out.push(*drives.get(at)?);
        }
        (!out.is_empty()).then_some(out)
    }

    /// The loaded model as the wire and the record show it.
    pub fn json(&self) -> Value {
        let d = &self.own.identity;
        let of = |(channel, label, _)| json!({"channel": channel, "label": label});
        let not_checked: Vec<Value> = self.not_checked().into_iter().map(of).collect();
        json!({
            "path": self.request.path.display().to_string(),
            "content_hash": self.content_hash,
            "ledger": ledger_path(&self.request.path).display().to_string(),
            "history": self.history,
            "refresh": self.refreshes.json(),
            "source": self.source,
            "design": d.design,
            "unit": d.unit,
            "climb": self.climb,
            "level": {"index": self.level, "of": self.levels, "overall_db": self.level_overall_db,
                      "checked": self.checked.level,
                      "chosen": if self.request.level_db.is_some() { "nearest" } else { "highest" },
                      "asked_db": self.request.level_db},
            "outside": self.outside,
            "not_checked": not_checked,
            "lines": {"known": self.covered.len(), "band": self.band_lines()},
            "gates": self.gates,
            "mode": self.request.mode.name(),
            "held": self.mode() != Mode::Compare,
            "check_after": self.request.check_after,
            "time": self.test.times_json(),
            "burst": self.burst_json(),
            "declared_by": self.request.untouched.as_ref().map(|why| json!({
                "by": self.request.by, "reason": why})),
            "identity": compared_json(&self.standing, self.model_hz, &self.test),
        })
    }
}

/// What a measured response is compared with.
struct Against<'a> {
    frf: &'a MatrixStack,
    coherence: &'a [f64],
    /// The band's lines it is known on.
    covered: &'a [usize],
    averages: f64,
    resonances: &'a [Resonance],
    setup: SetupState,
    /// The channels it was measured through with the other sign ([`Loaded::turned`]).
    turned: &'a [(u32, String)],
}

/// `on`, read for the test: `from` and `drive_from` give the model's gauge and drive behind each of
/// the test's.
fn on_test(on: &Adapted, test: &Test, from: &[Option<usize>], drive_from: &[usize]) -> OnTest {
    let n = from.len();
    let mut out = OnTest {
        frf: MatrixStack::zeros(test.lines, n, drive_from.len()),
        coherence: vec![f64::NAN; test.lines * n],
        covered: Vec::new(),
    };
    for (k, l) in (test.grid.band.0..test.grid.band.1).enumerate() {
        if !on.covered[k] {
            continue;
        }
        for (i, g) in from.iter().enumerate() {
            let Some(g) = *g else { continue };
            for (j, &d) in drive_from.iter().enumerate() {
                out.frf.set(l, i, j, on.frf.get(k, g, d));
            }
            if let Some(c) = &on.coherence[g] {
                out.coherence[l * n + i] = c[k];
            }
        }
        out.covered.push(l);
    }
    out
}

/// What the climb that made a model met and whoever uses it has to know, as the model's own page
/// says it: the levels where the response jumped, and how the closing survey read. `null` for a
/// model no climb made.
fn climb_json(h: &Header) -> Value {
    let Some(climb) = &h.climb else {
        return Value::Null;
    };
    let below = 20.0 * climb.ceiling_share.log10();
    let jumped = |b: &&ClimbBurst| {
        b.verdict
            .as_ref()
            .is_some_and(|v| v.step == ClimbStep::Abrupt)
    };
    let abrupt: Vec<Value> = (climb.bursts.iter().filter(jumped))
        .map(|b| {
            json!({"level": b.level, "asked_db": b.asked_db + below, "from_ceiling_db": b.asked_db,
                   "reasons": b.reasons_said(&h.levels)})
        })
        .collect();
    let gates = h.surveys.gates;
    let changed =
        (h.surveys.closing_reading.as_ref()).is_some_and(|r| gates.judge(r) == Verdict::Changed);
    let closing = (climb.closing_state).map(|state| json!({"state": state, "changed": changed}));
    json!({"abrupt": abrupt, "closing": closing})
}

/// Where a test goes past what the model was measured at; `null`: nowhere.
fn outside_json(m: &ArticleModel, asked: &Request) -> Value {
    let coverage = m.coverage(asked);
    if coverage.is_inside() {
        return Value::Null;
    }
    let gauges: Vec<Value> = coverage
        .gauges
        .iter()
        .map(|o| json!({"model_channel": o.channel, "asked": o.asked, "highest": o.highest}))
        .collect();
    json!({
        "band_hz": coverage.band_hz.as_ref().map(|o| json!({
            "asked": [o.asked.0, o.asked.1], "measured": [o.measured.0, o.measured.1]})),
        "overall_db": coverage.overall_db.as_ref().map(|o| json!({
            "asked": o.asked, "measured": o.measured})),
        "gauges": gauges,
        "message": "This test goes past what the model was measured at. The model is held as it \
                    was measured, and how the test article answers above that is not known from \
                    it.",
    })
}

// ---- a model in a run --------------------------------------------------------------------

/// What was measured on the setup, to compare with a model: a check burst, or the
/// test's own identification.
#[derive(Debug, Clone)]
pub struct Measured {
    /// Controls, then limit channels, by drives, over the whole grid.
    pub frf: MatrixStack,
    /// Of each gauge, line-major; NaN where it is not known.
    pub coherence: Vec<f64>,
    pub frames: usize,
    /// Channels that clipped.
    pub overloaded: Vec<u32>,
    pub exposure: Exposure,
    /// Of a burst; an identification keeps none.
    pub peaks: Option<Peaks>,
}

/// How a burst came out.
pub enum Burst {
    Measured(Measured),
    /// A response read far over the model's prediction and ended it.
    Over(Finding, Exposure, Peaks),
    /// It was played to its end and cannot be read, for this reason.
    Unread(String, Exposure, Peaks),
}

/// A check written down: what the run says of it, and what kept the ledger from it.
#[derive(Debug)]
pub struct Written {
    pub message: String,
    pub shown: Value,
    pub problem: Option<String>,
}

/// A stored model in one run. `B` is what the module takes the model by.
pub struct ModelRun<B> {
    pub loaded: Arc<Loaded>,
    pub hold: Hold<B>,
    checks: Vec<Value>,
    /// The last check's reading and what it asked of the test article.
    last: Option<(Judged, Exposure)>,
    /// The peaks of the burst that is written next.
    peaks: Option<Peaks>,
    /// What the run was judged by before it drove: its check burst, or in compare mode its
    /// own identification.
    before: Option<Measured>,
    /// The run's own identification was compared with the model.
    compared: bool,
    /// The burst that is playing: its part, the time left and the last readings.
    playing: Value,
    /// The ledger was set aside, and the next entry begins a new one.
    anew: bool,
    /// What else is shown of the check being written.
    beside: Map<String, Value>,
    /// The comparisons of a start at level.
    starts: Vec<Value>,
    /// Who gave the last word, as they signed it.
    signed: Option<Signed>,
    answer: Option<Answered>,
    /// The hold the run waits at is in the model's ledger or in the service's register, and
    /// what is said of it when it is not in both.
    recorded: bool,
    unrecorded: String,
    /// This run left a hold that no person has answered.
    open: bool,
}

/// A person's word on the holds there were, as it was kept.
struct Answered {
    /// Every hold it closed, the oldest first.
    closes: Vec<Held>,
    /// The registers as they were, until the run has gone on by it.
    before: Option<Before>,
    recorded_in: Vec<PathBuf>,
}

impl Answered {
    fn names(&self) -> String {
        let named = |h: &Held| match h.seq {
            Some(seq) => format!(
                "of run {} (entry {seq} of the ledger of {})",
                h.run_uid(),
                h.folder
            ),
            None => format!("of run {} (in no ledger)", h.run_uid()),
        };
        let all: Vec<String> = self.closes.iter().map(named).collect();
        all.join(", and ")
    }
}

/// The note of the entry of a burst that was ended before it was read, whatever ended it. Such
/// an entry says what was driven. It is no reading.
pub const CUT_SHORT: &str = "the burst was ended before it was read, so nothing is known from it";

impl<B> ModelRun<B> {
    pub fn new(loaded: Arc<Loaded>) -> Self {
        let r = &loaded.request;
        ModelRun {
            hold: Hold::new(loaded.mode(), loaded.standing.state, r.check_after),
            loaded,
            checks: Vec::new(),
            last: None,
            peaks: None,
            before: None,
            compared: false,
            playing: Value::Null,
            anew: false,
            answer: None,
            recorded: true,
            unrecorded: String::new(),
            open: false,
            signed: None,
            beside: Map::new(),
            starts: Vec::new(),
        }
    }

    /// A protection ended the run while a burst played: written down, and left open for the
    /// next run, which holds until a person has looked. `None` when none was playing.
    pub fn tripped(&mut self, words: &str, driven_s: f64, run: &ArmedRun) -> Option<Written> {
        if self.hold.state() != State::Checking {
            return None;
        }
        let kind = if self.hold.checking_after() {
            CheckKind::AfterTest
        } else {
            CheckKind::BeforeTest
        };
        self.hold.ended();
        let mut read = self.loaded.not_judged(Verdict::NotJudgedSetup);
        read.judgment.sorting = vec![Finding {
            pattern: Pattern::LimitReached,
            gauges: None,
            modes: None,
            gain_change_db: None,
            delay_change_s: None,
            note: Some(words.to_owned()),
        }];
        // What was read until then is not known.
        let exposure = Exposure {
            seconds: driven_s,
            drive_rms: Vec::new(),
            response_rms: Vec::new(),
        };
        self.last = Some((read, exposure));
        let out = Outcome {
            kind,
            action: Action {
                kind: ActionKind::StoppedForPerson,
                child_model: None,
                person: None,
                note: Some(words.to_owned()),
            },
            repeat: false,
            message: format!(
                "A protection ended the run during the check burst. {words} The next run that \
                 would use this model holds until a person acknowledges this with a reason."
            ),
        };
        self.write(&out, run)
    }

    /// What the run does with a burst that is over. `take` is what the module takes the
    /// model by; it is given back in [`Decision::Take`] only.
    pub fn over(&mut self, burst: Burst, take: Option<B>, run: &ArmedRun) -> Decision<B> {
        let after = self.hold.checking_after();
        self.playing = Value::Null;
        let mut measured = None;
        let mut too_quiet = false;
        let (read, exposure, over, failed) = match burst {
            Burst::Measured(m) => {
                let (read, mut failed) = match self.loaded.judge(&m) {
                    Ok(r) => (r, None),
                    Err(e) => (self.loaded.not_judged(Verdict::NotJudgedBurst), Some(e)),
                };
                // Its level is not raised, so another like it would read no better.
                too_quiet =
                    read.judgment.verdict == Verdict::NotJudgedBurst && self.loaded.too_quiet(&m);
                if too_quiet {
                    failed = Some(burst::TOO_QUIET.into());
                }
                self.peaks = m.peaks.clone();
                let exposure = m.exposure.clone();
                measured = Some(m);
                (read, exposure, None, failed)
            }
            Burst::Over(finding, exposure, peaks) => {
                self.peaks = Some(peaks);
                let mut r = self.loaded.not_judged(Verdict::NotJudgedSetup);
                let why = finding.note.clone();
                r.judgment.sorting = vec![finding];
                (r, exposure, why, None)
            }
            Burst::Unread(why, exposure, peaks) => {
                self.peaks = Some(peaks);
                let r = self.loaded.not_judged(Verdict::NotJudgedBurst);
                (r, exposure, None, Some(why))
            }
        };
        let earlier = self.loaded.earlier_hold(&run.run_uid);
        let mut reading = self.loaded.reading(&read, over, failed, earlier);
        reading.too_quiet = too_quiet;
        let reading = self.by_both(reading, measured.as_ref());
        self.last = Some((read, exposure));
        if !after {
            self.before = measured;
            return self.hold.judged(reading, take);
        }
        let since = self.before.as_ref().zip(measured.as_ref());
        let since = since.and_then(|(b, m)| self.loaded.judge_since(m, b).ok());
        if let Some(r) = &since {
            let j = &r.judgment;
            let shown = json!({"verdict": j.verdict, "reading": j.reading,
                               "decided": j.decided(),
                               "alarms": alarms_json(j)});
            self.beside.insert("against_before".into(), shown);
        }
        let since = since.map(|r| self.loaded.reading(&r, None, None, Vec::new()));
        self.hold.judged_after(reading, since)
    }

    /// What is shown of the burst that is playing, and none is once the run is not.
    pub fn plays(&mut self, now: Option<&BurstNow>) {
        self.playing = now.map_or(Value::Null, |now| {
            self.loaded.playing_json(now, self.hold.checking_after())
        });
    }

    /// The reading the run goes by, with the one against the model's refresh shown beside
    /// the check that is written next.
    fn by_both(&mut self, reading: HoldReading, m: Option<&Measured>) -> HoldReading {
        let hold = reading.earlier_hold.clone();
        let (reading, shown) = self.loaded.refreshes.by_both(reading, m, hold);
        self.beside.remove("against_refresh");
        if let Some(shown) = shown {
            self.beside.insert("against_refresh".into(), shown);
        }
        reading
    }

    /// Take a check made a moment ago for this run's own, when it goes on by it. `Err` is
    /// why it cannot, and nothing has then changed.
    pub fn rely_on(
        &mut self,
        check: &Kept,
        take: B,
        run: &ArmedRun,
    ) -> Result<Decision<B>, String> {
        let mut m = Measured::of_burst(&check.burst);
        // That run's entry holds what the burst asked of the test article.
        m.exposure.seconds = 0.0;
        let read = self.loaded.judge(&m)?;
        let earlier = self.loaded.earlier_hold(&run.run_uid);
        let reading = self.loaded.reading(&read, None, None, earlier);
        let same = reading.verdict == check.verdict;
        let reading = self.by_both(reading, Some(&m));
        if !same || self.hold.goes_on(&reading).is_none() {
            return Err("read again on this run, it is not one to go on by".into());
        }
        self.hold.reused();
        self.beside.insert(
            "relied_on".into(),
            json!({"seq": check.seq, "run_uid": check.run_uid, "at_unix": check.at_unix}),
        );
        Ok(self.over(Burst::Measured(m), Some(take), run))
    }

    /// A person's word on what the run waits for. A word that is not kept is not taken, so
    /// the service's register has it before the run goes on.
    pub fn acknowledge(
        &mut self,
        by: &Signed,
        reason: &str,
        run_uid: &str,
    ) -> Result<Released<B>, MethodError> {
        let refuse = |r: hertzforge_article_model::hold::Refusal| refused(r.name, r.message);
        self.hold.may_acknowledge().map_err(refuse)?;
        // A run whose checks could not be judged identifies: nobody has accepted the model, so
        // an earlier hold stays open.
        let mut answer = Answered {
            closes: Vec::new(),
            before: None,
            recorded_in: Vec::new(),
        };
        if self.hold.waiting() != Some("identify") {
            let l = &self.loaded;
            let word = (&*by.to_string(), reason, run_uid);
            let (closes, before) = answered(&l.request.path, &l.content_hash, &l.holds, word)?;
            answer = Answered {
                closes,
                recorded_in: before.paths(),
                before: Some(before),
            };
        }
        let released = self
            .hold
            .acknowledge(&by.to_string(), reason)
            .map_err(refuse)?;
        if !matches!(released, Released::Take(_)) {
            answer.before = None;
        }
        self.open = false;
        self.signed = Some(by.clone());
        self.answer = Some(answer);
        Ok(released)
    }

    /// The run did not take the model a person went on with: their word is taken back. `Err`
    /// is why the register could not be written.
    pub fn take_back(&mut self) -> Result<(), String> {
        let answer = self.answer.take();
        match answer.and_then(|a| a.before) {
            Some(before) => {
                self.open = true;
                Holds::put_back(&before)
                    .map_err(|e| format!("The service's register of holds was not written: {e}"))
            }
            None => Ok(()),
        }
    }

    /// The holds the last acknowledgment closed, by the run each had held.
    pub fn closed(&self) -> impl Iterator<Item = &str> {
        let closes = self.answer.iter().flat_map(|a| &a.closes);
        closes.map(Held::run_uid)
    }

    /// Whether the run took the model it was told to take; what is written of it.
    pub fn taken(&mut self, took: bool, run: &ArmedRun) -> Option<Written> {
        let no_ledger = self
            .hold
            .because()
            .is_some_and(|(reasons, _)| reasons.iter().any(|r| r.0 == NO_LEDGER));
        let mut out = self.hold.taken(took)?;
        if let Some(seq) = self.beside.get("relied_on").map(|r| r["seq"].clone()) {
            let words =
                format!("no burst was played: the check of entry {seq} stands for this one");
            out.message = format!("{} Here, {words}.", out.message);
            out.action.note = Some(words);
        }
        let mut left = None;
        if out.action.person.is_some() {
            if let Some(a) = &self.answer {
                if !a.closes.is_empty() {
                    let holds = match a.closes.len() {
                        1 => "the open hold",
                        _ => "every open hold",
                    };
                    out.message = format!(
                        "{} This closes {holds}: {}.",
                        stopped(&out.message),
                        a.names()
                    );
                }
                self.beside.insert("closes".into(), closes_json(&a.closes));
                if let Some(why) = a.before.as_ref().and_then(Before::lost) {
                    let reason = out.action.note.unwrap_or_default();
                    out.action.note = Some(format!("{reason} ({why})"));
                }
            }
            // Only a person who was told that the ledger cannot be used starts a new one.
            if no_ledger {
                let l = &self.loaded;
                match set_aside(&l.request.path, &l.content_hash) {
                    Ok(None) => {}
                    Ok(Some((why, kept))) => {
                        self.anew = true;
                        let kept = kept.map_or_else(String::new, |p| {
                            format!(" It is kept as {}.", p.display())
                        });
                        let reason = out.action.note.unwrap_or_default();
                        out.action.note = Some(format!(
                            "{reason} (The model's earlier history could not be read, and a new \
                             ledger starts here. {why}{kept})"
                        ));
                    }
                    Err(e) => {
                        left = Some(format!("The model's ledger could not be set aside: {e}"))
                    }
                }
            }
        }
        let ledger = ledger_path(&self.loaded.request.path);
        let mut written = self.write(&out, run)?;
        if out.action.person.is_some() && !written.shown["ledger_seq"].is_null() {
            if let Some(a) = self.answer.as_mut() {
                a.recorded_in.insert(0, ledger);
            }
        }
        if took {
            // Nothing its check left is only in the ledger.
            self.loaded.holds.went_on(&self.loaded.folder());
        }
        written.problem = written.problem.or(left);
        Some(written)
    }

    /// Whether the run's own identification is still to be compared with the model.
    pub fn compares(&self) -> bool {
        self.hold.mode().0 == Mode::Compare && !self.compared
    }

    /// Compare the test's own identification with the model, once, in a run that uses
    /// nothing of it.
    pub fn compare(
        &mut self,
        measured: Result<Measured, String>,
        run: &ArmedRun,
    ) -> Option<Written> {
        if self.hold.mode().0 != Mode::Compare || std::mem::replace(&mut self.compared, true) {
            return None;
        }
        self.before = measured.as_ref().ok().cloned();
        let mut holds: Vec<HoldReason> = Vec::new();
        let read = measured.and_then(|m| {
            let read = self.loaded.judge(&m)?;
            let reading = self.loaded.reading(&read, None, None, Vec::new());
            let by = self.by_both(reading, Some(&m));
            // The run's own identification was measured through that gauge too. A person who
            // let the run identify after its checks has looked at the setup already.
            let reasons = by.reasons();
            let of_the_gauge = |r: &HoldReason| matches!(r.0, "one_gauge" | "polarity");
            if self.loaded.mode() == Mode::Compare && reasons.iter().any(of_the_gauge) {
                holds = reasons;
            }
            Ok((read, m.exposure))
        });
        let (judged, exposure, mut message) = match read {
            Ok((j, exposure)) => (
                j,
                exposure,
                "The test's own identification was compared with the model. Nothing of the model \
                 is used."
                    .to_owned(),
            ),
            Err(e) => (
                self.loaded.not_judged(Verdict::NotJudgedBurst),
                Exposure::default(),
                format!("The test's own identification could not be compared: {e}."),
            ),
        };
        if !holds.is_empty() {
            let words: Vec<&str> = holds.iter().map(|r| r.1.as_str()).collect();
            let why = words.join(", and ");
            message = format!(
                "{message} The change is at a gauge or its row in the channel table, and this \
                 identification was measured through it. The run holds until a person acknowledges \
                 it with a reason, or stops it. Here, {why}."
            );
            self.last = Some((judged, exposure));
            self.hold.compared(holds, message.clone());
            let mut out = Outcome::compared(message);
            out.action.kind = ActionKind::StoppedForPerson;
            out.action.note = Some(why);
            return self.write(&out, run);
        }
        self.last = Some((judged, exposure));
        self.write(&Outcome::compared(message), run)
    }

    /// Keep a check, in the model's ledger and in what the run shows. The ledger's file
    /// is written here, so nothing may be driving; when it cannot be, that is said and
    /// the run goes on.
    pub fn write(&mut self, out: &Outcome, run: &ArmedRun) -> Option<Written> {
        let (judged, exposure) = self.last.clone()?;
        let alarms = alarms_json(&judged.judgment);
        let peaks = self.peaks.take();
        let entry = (self.loaded).entry(run, &exposure, peaks.as_ref(), judged.judgment, out);
        let result = CheckResult {
            entry,
            lines: judged.lines,
            by_gauge: judged.gauges,
            band_lines: self.loaded.band_lines(),
            repeat: out.repeat,
            would_read: judged.would_read,
            message: match self.loaded.unread().and_then(|f| f.note) {
                Some(note) => format!("{} Of this test's gauges, {note}.", out.message),
                None => out.message.clone(),
            },
            gauges: self.loaded.test_gauges(),
            response_rms: exposure.response_rms.clone(),
        };
        let mut shown = result.json();
        shown["alarms"] = alarms;
        if let Some(peaks) = &peaks {
            peaks.beside(&mut shown);
        }
        for (k, v) in std::mem::take(&mut self.beside) {
            shown[k] = v;
        }
        let anew = std::mem::take(&mut self.anew);
        let l = &self.loaded;
        let kept = record(
            &l.request.path,
            &l.content_hash,
            &l.holds,
            &result.entry,
            anew,
        );
        let (seq, fault) = match &kept.ledger {
            Ok((seq, None)) => (Some(*seq), None),
            Ok((seq, Some(e))) => (
                Some(*seq),
                Some(format!(
                    "The model's folder could not be marked as checked, so a ledger that is lost \
                     would not be missed: {e}"
                )),
            ),
            Err(e) => (
                None,
                Some(format!("The model's ledger was not written: {e}")),
            ),
        };
        shown["ledger_seq"] = json!(seq);
        let unregistered = match &kept.register {
            Some(Err(e)) => Some(format!(
                "The service's register of holds was not written: {e}"
            )),
            _ => None,
        };
        self.recorded = kept.anywhere();
        self.open |= kept.register.is_some();
        self.unrecorded = if seq.is_some() {
            match kept.register {
                Some(Err(_)) => " Only the model's ledger has the hold, because the service's own \
                                 register of holds could not be written. Until it is, nothing \
                                 starts from a stored model and nothing is driven on these \
                                 channels. Each start tries it again."
                    .into(),
                _ => String::new(),
            }
        } else if self.recorded {
            " The model's ledger could not take the hold, so the service's own register of holds \
             keeps it."
                .into()
        } else if kept.register.is_some() {
            " The hold could not be recorded, in the model's ledger or in the service's register \
             of holds. Until it can be, nothing starts from a stored model and nothing is driven \
             on these channels. The service keeps it only while it runs."
                .into()
        } else {
            " This could not be recorded in the model's ledger.".into()
        };
        let faults: Vec<String> = fault.into_iter().chain(unregistered).collect();
        let problem = (!faults.is_empty()).then(|| faults.join(" "));
        // Another entry about the same burst drove nothing more.
        if let Some((_, exposure)) = self.last.as_mut() {
            exposure.seconds = 0.0;
        }
        self.checks.push(shown.clone());
        Some(Written {
            message: result.message,
            shown,
            problem,
        })
    }

    /// A stop or an abort has been asked for: see [`Hold::leave`].
    pub fn leave(&mut self) {
        self.hold.leave();
    }

    /// The burst that is playing, if one is, was ended after `driven_s` seconds, before it
    /// was read. It drove the test article all the same, so that is written down: the record
    /// and the ledger say that nothing is known from it. The drive is at zero by now.
    pub fn cut_short(&mut self, driven_s: f64, run: &ArmedRun) -> Option<Written> {
        self.playing = Value::Null;
        if self.hold.state() != State::Checking {
            return None;
        }
        let after = self.hold.checking_after();
        self.hold.not_played();
        if driven_s <= 0.0 {
            return None;
        }
        let exposure = Exposure {
            seconds: driven_s,
            drive_rms: Vec::new(),
            response_rms: Vec::new(),
        };
        self.last = Some((self.loaded.not_judged(Verdict::NotJudgedBurst), exposure));
        self.peaks = None;
        let out = Outcome {
            kind: if after {
                CheckKind::AfterTest
            } else {
                CheckKind::BeforeTest
            },
            action: Action {
                note: Some(CUT_SHORT.into()),
                ..action(ActionKind::Recorded)
            },
            repeat: false,
            message: format!(
                "The check burst was ended after {driven_s:.1} s, before it was read. What the \
                 test article did in it was not judged."
            ),
        };
        self.write(&out, run)
    }

    /// What the run's end says of a hold it leaves behind; empty when it leaves none.
    pub fn leaves(&self) -> String {
        if !self.open {
            return String::new();
        }
        format!(
            " Its check of the stored model leaves a hold: the next run on this setup that would \
             use a stored model waits until a person acknowledges it with a reason.{}",
            self.unrecorded
        )
    }

    /// Show `value` beside the check that is written next.
    pub fn show_beside(&mut self, name: &str, value: Value) {
        self.beside.insert(name.to_owned(), value);
    }

    /// The verdict of the check just written as entry `seq`, and when.
    fn last_verdict(&self, seq: u64) -> Option<(Verdict, f64)> {
        let shown = self.checks.last().filter(|c| c["ledger_seq"] == seq)?;
        let read = &self.last.as_ref()?.0;
        Some((read.judgment.verdict, shown["at_unix"].as_f64()?))
    }

    /// The comparisons a start at level has made, `(level dB, share of lines out,
    /// passed)`; `on` while the shortened start-up stands. The last one when it is new.
    pub fn starts(&mut self, made: &[(f64, f64, bool)], on: bool) -> Option<Value> {
        if self.hold.mode().0 == Mode::StartAtLevel && !on {
            self.hold.start_given_up(made.iter().all(|m| m.2));
        }
        if made.len() == self.starts.len() {
            return None;
        }
        let shown =
            |m: &(f64, f64, bool)| json!({"level_db": m.0, "lines_out": m.1, "passed": m.2});
        self.starts = made.iter().map(shown).collect();
        self.starts.last().cloned()
    }

    pub fn json(&self) -> Value {
        let mut v = self.loaded.json();
        let seconds = self.checks.iter();
        let seconds = seconds.filter_map(|c| c["exposure"]["seconds"].as_f64());
        let (mode, why) = self.hold.mode();
        let (played, left) = self.hold.bursts();
        v["mode_in_force"] = Value::from(mode.name());
        v["held"] = json!(mode != Mode::Compare);
        v["mode_reason"] = json!(why);
        v["waiting"] = json!(self.hold.waiting());
        v["hold"] = json!(self.hold.because().map(|(reasons, message)| {
            let because: Vec<&str> = reasons.iter().map(|r| r.0).collect();
            json!({"because": because, "message": format!("{message}{}", self.unrecorded),
                   "recorded": self.recorded})
        }));
        v["bursts"] = json!({"played": played, "left": left});
        v["playing"] = self.playing.clone();
        v["check_seconds"] = json!(seconds.sum::<f64>());
        v["checks"] = Value::from(self.checks.clone());
        let by = self.hold.acknowledged().zip(self.signed.as_ref());
        v["acknowledged"] = json!(by.map(|((_, reason), by)| json!({
            "by": by.name, "seat": by.seat, "at_unix": by.at_unix, "reason": reason,
            "closes": self.answer.as_ref().map_or(json!([]), |a| closes_json(&a.closes)),
            "recorded_in": self.answer.as_ref().map_or(&[][..], |a| &a.recorded_in)})));
        v["start_checks"] = Value::from(self.starts.clone());
        v
    }
}

// ---- preview -------------------------------------------------------------------------

/// A model opened to be looked at, and the load it is looked at for.
pub struct Previewed {
    path: PathBuf,
    model: ArticleModel,
    level_db: Option<f64>,
    /// The load as it would be asked for, or why it could not be.
    asked: Result<LoadRequest, MethodError>,
}

impl Previewed {
    /// Read and verify the model `params` names. Nothing is written.
    pub fn open(
        params: &Map<String, Value>,
        article: &str,
        by: &str,
    ) -> Result<Previewed, MethodError> {
        let path = crate::protocol::named_str(params, "path")?
            .map(str::trim)
            .filter(|p| !p.is_empty())
            .map(PathBuf::from)
            .ok_or_else(|| {
                MethodError::bad_params("path", "Name the model's folder with \"path\".")
            })?;
        full_path(&path)?;
        let model = ArticleModel::read(&path).map_err(unreadable)?;
        let mut load = params.clone();
        load.insert("content_hash".into(), model.content_hash().into());
        load.insert("mode".into(), Mode::Compare.name().into());
        let asked = LoadRequest::parse(&load, article, by);
        // A design nobody has named yet stops a load and not a look at the model. Any
        // other fault is in what this preview was sent.
        if let Err(e) = &asked {
            let detail = e.detail.as_ref();
            if !detail.is_some_and(|d| d["param"] == "identity.design.name") {
                return Err(e.clone());
            }
        }
        let level_db = load.get("level").and_then(|l| l["overall_db"].as_f64());
        Ok(Previewed {
            path,
            model,
            level_db,
            asked,
        })
    }

    /// What was stated of the article on the station, or why a load would refuse it.
    pub fn stated(&self) -> Result<&Stated, MethodError> {
        let asked = self.asked.as_ref();
        asked.map(|r| &r.stated).map_err(MethodError::clone)
    }

    /// What the model says of itself and what a load of it would answer now.
    /// `not_now` is why no model can be loaded at present, and `front` the test it
    /// would be loaded onto, or why there is none.
    pub fn json(
        &self,
        not_now: Option<MethodError>,
        place: &Holds,
        front: Result<Arc<Test>, MethodError>,
    ) -> Result<Value, MethodError> {
        let (m, h) = (&self.model, self.model.header());
        let level = m
            .level_wanted(level_of(self.level_db))
            .map_err(adapt_refused)?;
        let load = |mode: WireMode| -> Result<Loaded, MethodError> {
            let (mut request, test) = (self.asked.clone()?, front.clone()?);
            request.mode = mode;
            Loaded::read(m, request, test, place)
        };
        let answers = [WireMode::Compare, WireMode::Step, WireMode::StartAtLevel]
            .map(|mode| (mode, load(mode)));
        // What a load says besides its mode, from the first that would be taken.
        let taken = answers.iter().find_map(|(_, r)| r.as_ref().ok());
        let comparison = match (&front, &self.asked) {
            (Ok(f), Ok(asked)) => {
                let own = m.identity_record().map_err(unreadable)?;
                let st = f
                    .standing(&own, asked.untouched.is_some())
                    .map_err(unreadable)?;
                json!({
                    "run_id": f.run_id,
                    "identity": compared_json(&st, h.grid.sample_rate_hz, f),
                    "cannot_stand_in_because": st.unusable,
                    "lines": taken.map(|l| json!({"known": l.covered.len(),
                                                  "band": l.band_lines()})),
                    "outside": taken.map_or(&Value::Null, |l| &l.outside),
                })
            }
            _ => Value::Null,
        };
        let modes: Map<String, Value> = answers
            .iter()
            .map(|(mode, answer)| {
                let refusal = not_now.as_ref().or(answer.as_ref().err());
                let refusal = refusal.map(|e| json!({"reason": e.reason, "message": e.message}));
                let answer = json!({"allowed": refusal.is_none(), "refusal": refusal});
                (mode.name().to_owned(), answer)
            })
            .collect();
        let levels = h.levels.iter();
        let levels: Vec<Value> = levels
            .map(|l| json!({"overall_db": l.reached.overall_db, "seconds": l.time_at_level_s}))
            .collect();
        let setup = &h.identity.setup;
        let made = &h.provenance;
        let rows = |role: Role| setup.channels.iter().filter(|r| r.role == role).count();
        Ok(json!({
            "path": self.path.display().to_string(),
            "content_hash": m.content_hash(),
            "design": h.identity.design,
            "unit": h.identity.unit,
            "setup": {
                "station": setup.station,
                "controls": rows(Role::Control),
                "limits": rows(Role::Limit),
                "drives": rows(Role::Drive),
                "declared": setup.declared,
            },
            "made": {
                "source": made.source,
                "by": made.made_by,
                "at_unix": made.measured.unix,
                "utc_offset_s": made.measured.utc_offset_s,
                "run": made.run,
                "software": made.software.version,
            },
            "band_hz": [m.valid_band_hz().0, m.valid_band_hz().1],
            "df_hz": h.grid.df_hz,
            "levels": levels,
            "climb": climb_json(h),
            "level": {"index": level, "of": h.levels.len(), "checked": h.surveys.reference_level,
                      "overall_db": h.levels[level].reached.overall_db,
                      "chosen": if self.level_db.is_some() { "nearest" } else { "highest" },
                      "asked_db": self.level_db},
            "ledger": ledger_json(&self.path, m.content_hash(), &place.of_model(m)),
            "time": front.as_ref().ok().map(|t| t.times_json()),
            "burst": taken.map_or(Value::Null, Loaded::burst_json),
            "comparison": comparison,
            "modes": modes,
        }))
    }
}

fn alarms_json(j: &Judgment) -> Value {
    let a = j.alarms();
    json!({"over_upper_gate": a.over_upper_gate, "common_gain": a.common_gain,
           "one_gauge": a.one_gauge, "resonance": a.resonance})
}

/// Words that end in a stop, for a sentence to follow.
fn stopped(words: &str) -> String {
    format!("{}.", words.trim_end_matches('.'))
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::mimo::model::Mode as Asked;
    use std::path::Path;

    #[test]
    fn half_overlapped_hann_frames_are_worth_a_little_less_than_one_each() {
        let hann = frame_worth(Window::Hann, 0.5);
        assert!((hann - 0.947).abs() < 0.002, "{hann}");
        assert_eq!(frame_worth(Window::Boxcar, 0.0), 1.0);
        assert!(frame_worth(Window::Hann, 0.75) < 0.6);
    }

    #[test]
    fn a_model_of_another_sample_rate_is_said_and_neither_refused_nor_another_setup() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let own = m.identity_record().unwrap();
        let rate = m.header().grid.sample_rate_hz;
        let mut test = own_test(&m, "sim");
        let shown = |test: &Test| {
            let st = test.standing(&own, true).unwrap();
            assert_eq!((st.state, st.unusable.len()), (SetupState::Same, 0));
            let v = compared_json(&st, rate, test);
            let all = v["differences"].as_array().unwrap().clone();
            let of_rate = all.into_iter().filter(|d| d["name"] == "sample_rate");
            of_rate.collect::<Vec<_>>()
        };
        assert_eq!(shown(&test), Vec::<Value>::new());
        test.lines = 129;
        let said = shown(&test);
        assert_eq!(said.len(), 1, "{said:?}");
        assert_eq!(
            (&said[0]["model"], &said[0]["test"]),
            (&json!("1024 Hz"), &json!("2048 Hz"))
        );
    }

    /// The stored example's own setup as a test, on a station of `kind`, that may play what is
    /// made from a model on the simulator only.
    fn own_test(m: &ArticleModel, kind: &str) -> Test {
        let mut identity = m.identity_record().unwrap();
        identity.identity.setup.station.kind = kind.into();
        Test {
            run_id: "t-1".into(),
            module: "mimo_random",
            controls: vec![1],
            limits: vec![2],
            monitors: vec![3],
            drives: vec![4, 5],
            physical: true,
            grid: ModuleGrid {
                df_hz: 8.0,
                band: (3, 23),
            },
            lines: 65,
            reference_rms: vec![1.0],
            window: Window::Hann,
            overlap: 0.5,
            short_start: ShortStart::Offered,
            on_hardware: false,
            times: CheckTimes {
                identification_s: 10.0,
                burst_s: 5.0,
                at_level_s: 4.0,
            },
            bursts: Bursts::new(|_| Err::<BurstPlan, _>("not planned here"), None),
            identity,
            structure: None,
        }
    }

    /// A model loaded while the station was the simulator is asked again when the run is
    /// armed, on the station it is armed on.
    #[test]
    fn a_model_that_would_be_played_is_refused_when_hardware_is_armed() {
        let root = std::env::temp_dir().join(format!("hf-at-arm-{}", std::process::id()));
        let golden =
            Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/article_model");
        let hash_of_nothing = format!("sha256:{}", "0".repeat(64));
        // Refused by the name that a load on that station has for it.
        for (name, made_by, source, reason) in [
            ("simulated", "model_finder", "SIM", "model_simulated"),
            ("computed", "computed", "SIM", "model_computed"),
            ("measured", "model_finder", "HARDWARE", "model_hardware_off"),
        ] {
            let dir = root.join(name);
            std::fs::create_dir_all(&dir).unwrap();
            std::fs::copy(golden.join("model.bin"), dir.join("model.bin")).unwrap();
            let text = std::fs::read_to_string(golden.join("model.json")).unwrap();
            let mut h: Value = serde_json::from_str(&text).unwrap();
            h["provenance"]["made_by"] = json!(made_by);
            h["provenance"]["source"] = json!(source);
            if made_by == "computed" {
                h["provenance"]["converted_from"] =
                    json!({"format": "analysis", "sha256": hash_of_nothing});
            }
            let hash = hertzforge_article_model::content_hash(&h.to_string()).unwrap();
            h["content_hash"] = json!(hash);
            std::fs::write(dir.join("model.json"), h.to_string()).unwrap();
            let m = ArticleModel::read(&dir).unwrap();
            let own = m.identity_record().unwrap();
            let open = |mode, check_after| {
                let request = LoadRequest {
                    path: dir.clone(),
                    content_hash: hash.clone(),
                    mode,
                    level_db: None,
                    stated: Stated {
                        design: own.identity.design.clone(),
                        unit: own.identity.unit.clone(),
                        declared: None,
                    },
                    untouched: Some("Nothing was moved".into()),
                    check_after,
                    by: "Operator".into(),
                };
                let place = Holds::on(&root, Vec::new());
                let sim = Arc::new(own_test(&m, "sim"));
                Loaded::open(request, sim, &place).unwrap()
            };
            for (mode, after) in [
                (Asked::Step, false),
                (Asked::StartAtLevel, false),
                (Asked::Compare, true),
            ] {
                let on = open(mode, after);
                assert!(
                    on.at_arm(own_test(&m, "sim"), Vec::new()).is_ok(),
                    "{mode:?}"
                );
                let e = on.at_arm(own_test(&m, "ni"), Vec::new()).err().unwrap();
                let reason = match mode {
                    Asked::Compare => "model_hardware_off",
                    _ => reason,
                };
                assert_eq!(e.reason, Some(reason), "{name}, {mode:?}");
            }
            let compared = open(Asked::Compare, false);
            let ni = compared.at_arm(own_test(&m, "ni"), Vec::new());
            assert!(ni.is_ok(), "compared, it drives nothing");
        }
        std::fs::remove_dir_all(&root).unwrap();
    }
}
