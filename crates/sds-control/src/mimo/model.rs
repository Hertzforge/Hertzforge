//! Stored article models in MIMO Random (`docs/article-model.md`): writing one from
//! the identification a run measured, reading one onto a test's channels and lines,
//! and judging whether it still describes the test article.
//!
//! Nothing here drives. The run thread (`super::adapter`) plays the check burst and
//! holds the model; this file only works out what may be used and what it says.

use super::holds::{free_name, Before, Holds};
use super::setup::{ControlSpace, MimoSetup, RealMatrix, Reference};
use crate::protocol::{ErrorCode, MethodError};
use hertzforge_article_model::check::{
    check, gates_from_repeat, scaled, unit_scales, CheckInput, Directions, GaugeCondition,
    GaugeReading, Resonance, Uncertainty, MIN_JUDGED,
};
use hertzforge_article_model::compare::{IdentityComparison, Item, Outcome, RowName};
use hertzforge_article_model::header::*;
use hertzforge_article_model::hold::NO_LEDGER;
use hertzforge_article_model::holds::{Answer, Held, Use};
use hertzforge_article_model::ledger::{
    self, Action, ActionKind, CheckKind, Checked, Entry, Finding, Gauge, Judgment, Ledger, Marked,
    Pattern, SetupState, Verdict,
};
use hertzforge_article_model::{
    compare, ArticleModel, Blocks, IdentityRecord, ModelError, Request, C64, HEADER_FILE,
};
use hertzforge_channel_table::{Channel, ChannelTable};
use hertzforge_mimo_random::service::CheckBurst;
use hertzforge_mimo_random::{IdentificationSet, ReferenceSpec};
use hertzforge_random::RunMode;
use hertzforge_sdm::{linalg, HermitianStack, MatrixStack};
use serde_json::{json, Map, Value};
use std::path::{Path, PathBuf};

fn refused(reason: &'static str, message: impl Into<String>) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message)
}

// ---- what a person states -------------------------------------------------------------

/// The declared part of an identity: what no code can check.
#[derive(Debug, Clone, PartialEq)]
pub struct Stated {
    pub design: Design,
    pub unit: Option<Unit>,
    pub declared: Option<Declared>,
}

fn bad(param: &str, message: impl Into<String>) -> MethodError {
    MethodError::bad_params(param, message)
}

/// The object at `key`, its members only the ones `allowed`.
fn object<'a>(
    m: &'a Map<String, Value>,
    path: &str,
    key: &str,
    allowed: &[&str],
) -> Result<Option<&'a Map<String, Value>>, MethodError> {
    let at = format!("{path}.{key}");
    match m.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::Object(o)) => match o.keys().find(|k| !allowed.contains(&k.as_str())) {
            Some(k) => Err(bad(
                &format!("{at}.{k}"),
                format!(
                    "\"{at}\" has no member \"{k}\"; it takes {}.",
                    allowed.join(", ")
                ),
            )),
            None => Ok(Some(o)),
        },
        Some(_) => Err(bad(&at, format!("\"{at}\" is an object."))),
    }
}

/// The text at `key`, trimmed; blank counts as not stated.
fn text(m: &Map<String, Value>, path: &str, key: &str) -> Result<Option<String>, MethodError> {
    match m.get(key) {
        None | Some(Value::Null) => Ok(None),
        Some(Value::String(s)) => Ok(Some(s.trim().to_owned()).filter(|s| !s.is_empty())),
        Some(_) => {
            let at = format!("{path}.{key}");
            Err(bad(&at, format!("\"{at}\" is text.")))
        }
    }
}

impl Stated {
    /// Read `identity` of a request. The design's name may be left to the setup's
    /// own article name.
    pub fn parse(params: &Map<String, Value>, article: &str) -> Result<Stated, MethodError> {
        let empty = Map::new();
        let id = object(
            params,
            "params",
            "identity",
            &["design", "unit", "fixture", "mounting", "amplifier_gains"],
        )?
        .unwrap_or(&empty);
        const DESIGN: &str = "identity.design";
        let d = object(
            id,
            "identity",
            "design",
            &["name", "part_number", "revision"],
        )?
        .unwrap_or(&empty);
        let name = text(d, DESIGN, "name")?
            .or_else(|| Some(article.trim().to_owned()).filter(|s| !s.is_empty()))
            .ok_or_else(|| {
                bad(
                    "identity.design.name",
                    "A model names its design: give \"identity.design.name\", or the test \
                     article's name in the setup.",
                )
            })?;
        let design = Design {
            name,
            part_number: text(d, DESIGN, "part_number")?,
            revision: text(d, DESIGN, "revision")?,
        };
        let unit = match object(id, "identity", "unit", &["serial"])? {
            Some(u) => text(u, "identity.unit", "serial")?.map(|serial| Unit { serial }),
            None => None,
        };
        const FIXTURE: &str = "identity.fixture";
        let fixture = match object(
            id,
            "identity",
            "fixture",
            &["name", "part_number", "serial"],
        )? {
            Some(f) => Some(Fixture {
                name: text(f, FIXTURE, "name")?.ok_or_else(|| {
                    bad("identity.fixture.name", "A fixture is given by its name.")
                })?,
                part_number: text(f, FIXTURE, "part_number")?,
                serial: text(f, FIXTURE, "serial")?,
            }),
            None => None,
        };
        const MOUNTING: &str = "identity.mounting";
        let members = ["fasteners", "torque", "orientation", "notes"];
        let mounting = match object(id, "identity", "mounting", &members)? {
            Some(m) => Some(Mounting {
                fasteners: text(m, MOUNTING, "fasteners")?,
                torque: text(m, MOUNTING, "torque")?,
                orientation: text(m, MOUNTING, "orientation")?,
                notes: text(m, MOUNTING, "notes")?,
            })
            .filter(|m| *m != Mounting::default()),
            None => None,
        };
        let gains_words = "\"identity.amplifier_gains\" is a list of {\"channel\", \"setting\"}: \
                           a drive's channel and its amplifier's setting as text.";
        let gains = match id.get("amplifier_gains") {
            None | Some(Value::Null) => None,
            Some(v) => {
                let list: Vec<AmplifierGain> = serde_json::from_value(v.clone())
                    .map_err(|_| bad("identity.amplifier_gains", gains_words))?;
                for (i, g) in list.iter().enumerate() {
                    if list[..i].iter().any(|h| h.channel == g.channel) {
                        return Err(bad(
                            "identity.amplifier_gains",
                            format!(
                                "The amplifier of channel {} is given two settings.",
                                g.channel
                            ),
                        ));
                    }
                }
                Some(list).filter(|l| !l.is_empty())
            }
        };
        let declared = Declared {
            fixture,
            mounting,
            amplifier_gains: gains,
        };
        Ok(Stated {
            design,
            unit,
            declared: Some(declared).filter(|d| *d != Declared::default()),
        })
    }
}

// ---- what the service holds ----------------------------------------------------------

/// The station as a model states it, from a run record's `station` member.
pub fn station_of(v: &Value) -> Result<Station, String> {
    let words = |v: &Value| v.as_str().map(str::to_owned).filter(|s| !s.is_empty());
    let mut devices = Vec::new();
    for d in v["devices"].as_array().into_iter().flatten() {
        let id = words(&d["id"]).ok_or("a device has no id")?;
        devices.push(Device {
            model: words(&d["model"]).ok_or(format!("the model of device {id} is not known"))?,
            serial: words(&d["serial"]),
            id,
        });
    }
    Ok(Station {
        kind: words(&v["kind"]).ok_or("the station's kind is not known")?,
        devices,
        calibration_record_sha256: words(&v["calibration"]["sha256"]).map(hash_text),
        experimental: (v["experimental"] == Value::Bool(true)).then_some(true),
    })
}

/// A SHA-256 as the format writes it.
fn hash_text(s: String) -> String {
    if s.starts_with("sha256:") {
        s
    } else {
        format!("sha256:{}", s.to_ascii_lowercase())
    }
}

/// The run that measured what a model is stored from, as it was armed.
#[derive(Debug, Clone)]
pub struct ArmedRun {
    pub run_uid: String,
    pub folder: Option<String>,
    pub armed_unix: f64,
    pub utc_offset_s: Option<i64>,
    pub source: Source,
    pub station: Result<Station, String>,
    pub software: Software,
    pub table: ChannelTable,
}

impl ArmedRun {
    /// The run as a ledger names it, without its folder.
    fn ledger_run(&self) -> Run {
        Run {
            run_uid: self.run_uid.clone(),
            test: "mimo_random".into(),
            folder: None,
        }
    }
}

fn row_of(ch: &Channel, role: Role) -> ChannelRow {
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

/// The setup's channels, the controls, then the limit channels, then the drives:
/// the order of an identification's matrices.
fn rows_of(setup: &MimoSetup, table: &ChannelTable) -> Result<Vec<ChannelRow>, String> {
    let controls = setup.controls.iter().map(|c| (c.channel, Role::Control));
    let limits = setup.limits.iter().map(|l| (l.channel, Role::Limit));
    let drives = setup.drives.iter().map(|d| (d.channel, Role::Drive));
    controls
        .chain(limits)
        .chain(drives)
        .map(|(channel, role)| {
            let row = table.channels.iter().find(|c| c.index == channel);
            row.map(|c| row_of(c, role))
                .ok_or_else(|| format!("channel {channel} is not in the channel table"))
        })
        .collect()
}

fn stack(m: &RealMatrix) -> Result<MatrixStack, String> {
    let values = m.values.iter().map(|v| C64::new(*v, 0.0)).collect();
    MatrixStack::from_vec(1, m.rows, m.cols, values).map_err(|e| e.0)
}

/// The identity of the unit and setup in front of the service: the part it holds,
/// and what a person stated.
pub fn identity_of(
    setup: &MimoSetup,
    table: &ChannelTable,
    station: Station,
    stated: &Stated,
    blocks: &mut Blocks,
) -> Result<IdentityRecord, String> {
    let channels = rows_of(setup, table)?;
    if let Some(gains) = stated
        .declared
        .as_ref()
        .and_then(|d| d.amplifier_gains.as_ref())
    {
        if let Some(g) = gains
            .iter()
            .find(|g| !setup.drives.iter().any(|d| d.channel == g.channel))
        {
            return Err(format!(
                "an amplifier gain is stated for channel {}, which is not a drive",
                g.channel
            ));
        }
    }
    let unit_of = |c: u32| channels.iter().find(|r| r.channel == c).map(|r| &r.units);
    let (mut response_values, mut drive_values) = (None, None);
    let transformations = match &setup.space {
        ControlSpace::Physical => None,
        ControlSpace::Virtual {
            dofs,
            response,
            drive,
        } => {
            let columns: Vec<u32> = setup.controls.iter().map(|c| c.channel).collect();
            let mut units: Vec<_> = columns.iter().filter_map(|c| unit_of(*c)).collect();
            units.dedup();
            let [unit] = units[..] else {
                return Err(
                    "the controls behind the response transformation are in more than one unit, \
                     so the unit of its rows is not known"
                        .into(),
                );
            };
            let values = stack(response)?;
            let response = ResponseTransformation {
                rows: dofs.clone(),
                units: vec![unit.clone(); dofs.len()],
                columns,
                values: blocks.matrix(&values).map_err(|e| e.to_string())?,
            };
            response_values = Some(values);
            let drive = match drive {
                Some(d) => {
                    let values = stack(d)?;
                    let t = DriveTransformation {
                        rows: setup.drives.iter().map(|d| d.channel).collect(),
                        columns: (1..=d.cols).map(|k| format!("Virtual drive {k}")).collect(),
                        values: blocks.matrix(&values).map_err(|e| e.to_string())?,
                    };
                    drive_values = Some(values);
                    Some(t)
                }
                None => None,
            };
            Some(Transformations {
                response: Some(response),
                drive,
            })
        }
    };
    Ok(IdentityRecord {
        identity: Identity {
            design: stated.design.clone(),
            unit: stated.unit.clone(),
            setup: Setup {
                channels,
                station,
                transformations,
                declared: stated.declared.clone(),
            },
        },
        response_values,
        drive_values,
    })
}

/// How a row with no whole place is put right.
fn no_place(rows: &[ChannelRow]) -> Option<String> {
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

fn band_rms(power: impl Iterator<Item = f64>, df: f64) -> f64 {
    (power.map(|p| p.max(0.0)).sum::<f64>() * df).sqrt()
}

/// Each controlled quantity's rms over the band at full level.
fn reference_rms(r: &ReferenceSpec) -> Vec<f64> {
    (0..r.sdm.n())
        .map(|i| band_rms((r.band.0..r.band.1).map(|l| r.sdm.get(l, i, i).re), r.df_hz))
        .collect()
}

/// 10 log10 of the mean of each rms over its reference, squared.
fn overall_db(rms: &[f64], reference: &[f64]) -> f64 {
    let ratios = rms.iter().zip(reference).map(|(a, r)| (a / r).powi(2));
    10.0 * (ratios.sum::<f64>() / rms.len().max(1) as f64).log10()
}

// ---- store ---------------------------------------------------------------------------

fn incomplete(message: impl std::fmt::Display) -> MethodError {
    refused(
        "model_incomplete",
        format!("The model was not stored: {message}."),
    )
}

/// The lines of the band of a Hermitian stack, its diagonal real.
fn band_of(g: &HermitianStack, band: (usize, usize)) -> HermitianStack {
    let mut out = HermitianStack::zeros(band.1 - band.0, g.n());
    for l in band.0..band.1 {
        for r in 0..g.n() {
            for c in r..g.n() {
                let v = g.get(l, r, c);
                let im = if r == c { 0.0 } else { v.im };
                out.set(l - band.0, r, c, C64::new(v.re, im));
            }
        }
    }
    out
}

/// Write a model of the kind `stored_from_test` into the new folder `dir`, from the
/// identification `set` that the run `run` measured.
pub fn store(
    dir: &Path,
    setup: &MimoSetup,
    run: &ArmedRun,
    set: &IdentificationSet,
    reference: &ReferenceSpec,
    stated: &Stated,
) -> Result<ArticleModel, MethodError> {
    let mut blocks = Blocks::new();
    let station = run.station.clone().map_err(incomplete)?;
    let identity =
        identity_of(setup, &run.table, station, stated, &mut blocks).map_err(incomplete)?;
    if let Some(words) = no_place(&identity.identity.setup.channels) {
        return Err(incomplete(words));
    }
    let (band, df) = (reference.band, reference.df_hz);
    let (g_cc, g_dd) = (band_of(&set.g_cc, band), band_of(&set.g_dd, band));
    let noise = band_of(&set.noise, band);
    let (_, rows, cols) = set.g_rd.dims();
    let mut g_rd = MatrixStack::zeros(band.1 - band.0, rows, cols);
    for l in band.0..band.1 {
        g_rd.line_mut(l - band.0).copy_from_slice(set.g_rd.line(l));
    }
    // The format can say which directions were measured where the drives were not
    // independent. An identification drives every direction, so it is a fault here.
    let eigen = linalg::eigh(&g_dd).map_err(|e| MethodError::internal(e.to_string()))?;
    let floor = cols as f64 * f64::EPSILON;
    let short = eigen.values.chunks(cols).filter(|v| {
        let (lo, hi) = v.iter().fold((f64::INFINITY, 0.0f64), |(lo, hi), x| {
            (lo.min(*x), hi.max(*x))
        });
        lo.is_nan() || lo <= floor * hi
    });
    let short = short.count();
    if short > 0 {
        return Err(incomplete(format!(
            "the drives were not independent of each other on {short} lines of the \
             identification, so the response to each is not known there"
        )));
    }
    let e = &setup.estimation;
    let rms = |g: &HermitianStack| -> Vec<f64> {
        (0..g.n())
            .map(|i| band_rms((0..g.lines()).map(|l| g.get(l, i, i).re), df))
            .collect()
    };
    let control_rms = rms(&g_cc);
    let level_rms = reference_rms(reference);
    let controlled = match &identity.response_values {
        None => control_rms.clone(),
        Some(t) => {
            let mut wide = MatrixStack::zeros(g_cc.lines(), t.dims().1, t.dims().2);
            for l in 0..g_cc.lines() {
                wide.line_mut(l).copy_from_slice(t.line(0));
            }
            rms(&linalg::response_from_drive(&wide, &g_cc)
                .map_err(|e| MethodError::internal(e.to_string()))?)
        }
    };
    let overall = overall_db(&controlled, &level_rms);
    let hash = match &setup.reference {
        Reference::File { sha256, .. } => Some(hash_text(sha256.clone())),
        Reference::Inline { .. } => None,
    };
    let mut gauges: Vec<Option<f64>> = control_rms.into_iter().map(Some).collect();
    gauges.resize(rows, None);
    let model_error = |e: ModelError| incomplete(e);
    let matrices = Matrices {
        response: blocks.hermitian(&g_cc).map_err(model_error)?,
        response_diagonal: None,
        drive: blocks.hermitian(&g_dd).map_err(model_error)?,
        cross: blocks.matrix(&g_rd).map_err(model_error)?,
        noise: if noise.data().iter().all(|v| v.norm_sqr() == 0.0) {
            None
        } else {
            Some(blocks.hermitian(&noise).map_err(model_error)?)
        },
        noise_diagonal: None,
        directions: None,
        direction_source: None,
    };
    let played = 1.0 + (set.frames as f64 - 1.0) * (1.0 - e.overlap);
    let header = Header {
        format: String::new(),
        format_minor: 0,
        content_hash: String::new(),
        binary: Binary::default(),
        convention: String::new(),
        provenance: Provenance {
            source: run.source,
            made_by: MadeBy::StoredFromTest,
            measured: Time {
                unix: run.armed_unix,
                utc_offset_s: run.utc_offset_s,
            },
            run: Some(Run {
                folder: run.folder.clone(),
                ..run.ledger_run()
            }),
            software: run.software.clone(),
            parent_model: None,
            seed_model: None,
            converted_from: None,
        },
        grid: Grid {
            df_hz: e.fs_hz / e.n_pts as f64,
            lines: e.n_pts / 2 + 1,
            band: [band.0, band.1],
            sample_rate_hz: e.fs_hz,
            frame_length: e.n_pts,
        },
        storage: Storage {
            form: if setup.limits.is_empty() {
                StorageForm::Full
            } else {
                StorageForm::Partial
            },
            full_gauges: setup.controls.iter().map(|c| c.channel).collect(),
            diagonal_gauges: Vec::new(),
            timing_level: 0,
        },
        level_reference: LevelReference {
            description: "The test's reference at full level".into(),
            rms: level_rms,
            reference_sha256: hash,
        },
        levels: vec![Level {
            reached: Reached {
                statistic: ReachedStatistic::BandRms,
                gauges: gauges.clone(),
                overall_db: Some(overall),
            },
            asked_db: None,
            signal: Signal {
                kind: SignalKind::RandomSurvey,
                shaped_to: None,
                reference_sha256: None,
                spectrum: None,
                seed: None,
                peak_factor: None,
                ramp_s: None,
            },
            law: None,
            drive_rms_v: rms(&g_dd),
            time_at_level_s: played * e.n_pts as f64 / e.fs_hz,
            time_basis: TimeBasis::FromFrames,
            limit_mask: None,
            resonances: None,
            delay: None,
            random: Some(Random {
                frames: set.frames as u64,
                noise_frames: None,
                overlap: e.overlap,
                window: if e.window == "rectangular" {
                    Window::Boxcar
                } else {
                    Window::Hann
                },
                delay: Delay {
                    aligned_s: set.lag_frames as f64 / e.fs_hz,
                    fitted_s: None,
                    strength: None,
                    applied_s: 0.0,
                },
                direction_floor: None,
                matrices,
            }),
            sine_windows: None,
            pulse: None,
        }],
        limits: None,
        station_limits: None,
        surveys: Surveys {
            reference_level: 0,
            opening: None,
            repeat_reading: None,
            gates: Gates::default(),
            closing: None,
            closing_reading: None,
        },
        validity: Validity {
            band: [band.0, band.1],
            highest: Highest {
                overall_db: overall,
                gauges,
            },
        },
        identity: identity.identity,
    };
    hertzforge_article_model::write(dir, header, blocks).map_err(|e| match e {
        ModelError::Exists(_) => refused(
            "model_exists",
            format!("The model was not stored: {e}. A stored model is never changed; choose a new folder."),
        ),
        ModelError::File(_) => bad("path", format!("The model was not stored: {e}.")),
        e => incomplete(e),
    })
}

/// What a person reads about a stored model. `before` are the folders that have the same
/// measurement already.
pub fn stored_json(dir: &Path, m: &ArticleModel, before: &[PathBuf]) -> Value {
    let h = m.header();
    json!({
        "path": dir.display().to_string(),
        "content_hash": m.content_hash(),
        "ledger": ledger_path(dir).display().to_string(),
        "already_stored_at": before,
        "design": h.identity.design,
        "unit": h.identity.unit,
        "source": h.provenance.source,
        "overall_db": h.validity.highest.overall_db,
        "band_hz": [m.valid_band_hz().0, m.valid_band_hz().1],
        "df_hz": h.grid.df_hz,
    })
}

// ---- load ----------------------------------------------------------------------------

/// How a loaded model is used.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    /// The test identifies as it always does, and the result is compared.
    Compare,
    /// The model replaces the identification; the start-up schedule stays.
    Step,
    /// The model replaces the identification and the start-up is shortened.
    StartAtLevel,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Compare => "compare",
            Mode::Step => "step",
            Mode::StartAtLevel => "start_at_level",
        }
    }

    pub fn from_name(s: &str) -> Option<Mode> {
        match s {
            "compare" => Some(Mode::Compare),
            "step" => Some(Mode::Step),
            "start_at_level" => Some(Mode::StartAtLevel),
            _ => None,
        }
    }
}

/// What a load asks for.
#[derive(Debug, Clone)]
pub struct LoadRequest {
    pub path: PathBuf,
    pub content_hash: String,
    pub mode: Mode,
    /// The level nearest this overall response; `None`: the highest.
    pub level_db: Option<f64>,
    pub stated: Stated,
    /// A person's word that nothing was touched since the model was measured.
    pub untouched: Option<String>,
    pub check_after: bool,
    pub by: String,
}

/// What `mimo_random.model.load` takes.
pub const LOAD_PARAMS: &[&str] = &[
    "path",
    "content_hash",
    "mode",
    "level",
    "identity",
    "untouched",
    "check_after",
    "refresh",
];

/// The refusal of a louder burst in place of a drifted model, which is not built.
pub fn refuse_refresh(params: &Map<String, Value>) -> Result<(), MethodError> {
    if params.get("refresh").is_some_and(|v| !v.is_null()) {
        return Err(refused(
            "refresh_not_built",
            "Measuring a louder burst in place of a drifted model is not offered. A drifted \
             model runs with the setup's own schedule; identify again to replace it.",
        ));
    }
    Ok(())
}

impl LoadRequest {
    /// Whether anything made from the model reaches a drive: the run itself, or the check
    /// burst after it.
    pub fn plays(&self) -> bool {
        self.mode != Mode::Compare || self.check_after
    }

    pub fn parse(
        params: &Map<String, Value>,
        article: &str,
        by: &str,
    ) -> Result<LoadRequest, MethodError> {
        let need = |key: &str, words: &str| {
            text(params, "params", key)?.ok_or_else(|| bad(key, words.to_owned()))
        };
        refuse_refresh(params)?;
        let path = need("path", "Name the model's folder with \"path\".")?;
        full_path(Path::new(&path))?;
        let content_hash = need(
            "content_hash",
            "Give the \"content_hash\" of the model that is meant, sha256: and its digest.",
        )?;
        let mode = need("mode", "\"mode\" is compare, step or start_at_level.")?;
        let mode = Mode::from_name(&mode)
            .ok_or_else(|| bad("mode", "\"mode\" is compare, step or start_at_level."))?;
        let level_db = match object(params, "params", "level", &["overall_db"])? {
            None => None,
            Some(l) => Some(
                l.get("overall_db")
                    .and_then(Value::as_f64)
                    .ok_or_else(|| bad("level.overall_db", "\"level.overall_db\" is in dB."))?,
            ),
        };
        let untouched = match object(params, "params", "untouched", &["reason"])? {
            None => None,
            Some(u) => Some(text(u, "untouched", "reason")?.ok_or_else(|| {
                bad(
                    "untouched.reason",
                    "Declaring the setup untouched needs your reason in words.",
                )
            })?),
        };
        Ok(LoadRequest {
            path: PathBuf::from(path),
            content_hash,
            mode,
            level_db,
            stated: Stated::parse(params, article)?,
            untouched,
            check_after: crate::protocol::param_bool(params, "check_after")?.unwrap_or(false),
            by: by.to_owned(),
        })
    }
}

/// How the test's unit and setup stand against the model's.
#[derive(Debug, Clone)]
pub struct Standing {
    pub state: SetupState,
    pub comparison: IdentityComparison,
    /// Why the model cannot stand in for an identification here, first reason first.
    pub unusable: Vec<String>,
    /// Why the setup is not the model's own.
    pub not_same: Vec<String>,
    /// The checked setup, as a ledger names it.
    pub checked: Checked,
}

/// Judge the test's identity against the model's.
pub fn standing(
    model: &IdentityRecord,
    test: &IdentityRecord,
    untouched: bool,
) -> Result<Standing, ModelError> {
    let c = compare(model, test);
    let named = |r: &RowName| format!("channel {} ({})", r.channel, r.label);
    let shown = |i: &Item| {
        let side = |s: &Option<String>| s.clone().unwrap_or_else(|| "not stated".into());
        format!(
            "{}: {} in the model, {} here",
            i.name,
            side(&i.model),
            side(&i.other)
        )
    };
    let mut unusable = Vec::new();
    let differs = |i: &&Item| i.outcome == Outcome::Differs;
    for i in c.design.iter().filter(differs) {
        unusable.push(format!("the design differs ({})", shown(i)));
    }
    for i in c.declared.iter().filter(differs) {
        if i.name.starts_with("fixture.") {
            unusable.push(format!("the fixture differs ({})", shown(i)));
        }
    }
    let other = |i: &&Item| {
        matches!(
            i.outcome,
            Outcome::Differs | Outcome::OnlyInModel | Outcome::OnlyInOther
        )
    };
    for i in c.station.iter().filter(other) {
        if i.name != "calibration_record_sha256" {
            unusable.push(format!("the station differs ({})", shown(i)));
        }
    }
    for r in &c.only_in_model {
        unusable.push(format!(
            "the model's {} has no match in this test",
            named(r)
        ));
    }
    for r in &c.only_in_other {
        unusable.push(format!(
            "this test's {} has no match in the model",
            named(r)
        ));
    }
    for r in &c.rows {
        for i in r.items.iter().filter(differs) {
            if i.name == "units" || i.name == "polarity" {
                unusable.push(format!("{} differs in {}", named(&r.other), shown(i)));
            }
        }
    }
    let mut not_same = Vec::new();
    match c.unit.outcome {
        Outcome::Same => {}
        Outcome::Differs => not_same.push(format!("another unit ({})", shown(&c.unit))),
        _ => not_same.push("the unit's serial number is not stated in both".into()),
    }
    if !untouched {
        not_same.push("nobody declared the setup untouched since the model was measured".into());
    }
    not_same.extend(
        c.differences()
            .iter()
            .filter(|(part, i)| *part != "unit" && other(i))
            .map(|(part, i)| format!("{part}: {}", shown(i))),
    );
    not_same.extend(unusable.iter().filter(|u| u.contains("no match")).cloned());
    let state = if c.unit.outcome == Outcome::Differs {
        SetupState::OtherUnit
    } else if !c.only_in_model.is_empty() || !c.only_in_other.is_empty() {
        SetupState::Partial
    } else if not_same.is_empty() {
        SetupState::Same
    } else {
        SetupState::Remounted
    };
    let checked = Checked {
        unit_serial: test.identity.unit.as_ref().map(|u| u.serial.clone()),
        setup_sha256: test.identity.setup.sha256()?,
    };
    Ok(Standing {
        state,
        comparison: c,
        unusable,
        not_same,
        checked,
    })
}

/// A model read onto a test: its response on the test's channels and lines.
#[derive(Debug, Clone)]
pub struct LoadedModel {
    pub request: LoadRequest,
    pub content_hash: String,
    pub identity: IdentityRecord,
    /// The test's own.
    pub test: IdentityRecord,
    pub standing: Standing,
    pub gates: Gates,
    level: usize,
    levels: usize,
    level_overall_db: f64,
    source: Source,
    resonances: Vec<Resonance>,
    /// Where the test goes past what was measured, as data; `null`: nowhere.
    outside: Value,
    /// Controls, then limit channels, by drives, zero where the model has nothing.
    pub frf: MatrixStack,
    /// Of each control, line-major over the whole grid.
    pub coherence: Vec<f64>,
    /// Of each gauge, line-major; NaN where the model stores none.
    gauge_coherence: Vec<f64>,
    /// What each drive played over the test's band, volts.
    pub drive_vrms: Vec<f64>,
    averages: f64,
    /// The band's lines the model covers.
    covered: Vec<usize>,
    band: (usize, usize),
    df_hz: f64,
    /// The model's row for each of the test's gauges and drives.
    gauge_rows: Vec<ChannelRow>,
    drive_rows: Vec<ChannelRow>,
    /// The gauges with no match in the model.
    left_out: Vec<bool>,
    /// The model's own reference rms of each control, when control is physical.
    control_reference: Option<Vec<f64>>,
    made_by: MadeBy,
    /// Where the service keeps the holds of what this model measured and of the setup in front.
    pub holds: Holds,
    /// The model's ledger as it was when the model was loaded.
    history: Value,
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
    refused(reason, format!("The model was not loaded: {e}."))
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

/// Whether a hardware station may play anything that comes from a stored model: a run in
/// Step or Start at Level, or the check burst after a run. Off until a bench pass has been
/// made; this is the one place it is set.
const STARTS_FROM_A_MODEL_ON_HARDWARE: bool = false;

/// Refuse a load that would play anything from a model on a hardware station while that is
/// off, whoever made the model. Compare by itself is allowed: it reads the run's own
/// identification, and nothing of the model reaches a drive. The check after the run is a
/// burst scaled by the model, so it is refused with every mode.
/// A model that nobody measured on hardware is refused as that, which would be so with the
/// rest switched on.
fn hardware_gate(
    request: &LoadRequest,
    test: &IdentityRecord,
    made_by: MadeBy,
    source: Source,
) -> Result<(), MethodError> {
    let hardware = test.identity.setup.station.kind != "sim";
    if hardware && request.mode != Mode::Compare {
        let not_measured = match (made_by, source) {
            (MadeBy::Computed, _) => Some(("model_computed", "it was computed and not measured")),
            (_, Source::Sim) => Some(("model_simulated", "it was measured on the simulator")),
            _ => None,
        };
        if let Some((reason, why)) = not_measured {
            let e = unusable(format!("{why}, and this station is hardware"));
            return Err(refused(reason, e.message));
        }
    }
    if STARTS_FROM_A_MODEL_ON_HARDWARE || !hardware || !request.plays() {
        return Ok(());
    }
    let words = if request.mode != Mode::Compare {
        "A run does not start from a stored model on a hardware station: that is offered on the \
         simulator only until it has been tried on the bench. Load the model with mode compare, \
         and the run identifies first."
    } else {
        "The check after the run plays a burst made from the stored model, and on a hardware \
         station nothing made from a model is played: that is offered on the simulator only \
         until it has been tried on the bench. Load the model in compare without check_after."
    };
    Err(refused("model_hardware_off", words))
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

/// Read the model a request names onto the test `front`. Nothing is driven.
/// `root` is the service's data root.
pub fn load(
    request: LoadRequest,
    front: &InFront,
    root: &Path,
) -> Result<LoadedModel, MethodError> {
    let m = ArticleModel::read(&request.path).map_err(unreadable)?;
    let loaded = load_read(&m, request, front, root)?;
    if loaded.request.mode != Mode::Compare {
        waiting_gate(&loaded.request.path, &loaded.content_hash, &loaded.holds)?;
    }
    // Read again, since a hold that waited may be in the register only now.
    let history = ledger_json(&loaded.request.path, &loaded.content_hash, &loaded.holds);
    Ok(LoadedModel { history, ..loaded })
}

/// [`load`] with the model's folder read. A preview asks this too, so what it says of
/// a load is what the load would say.
fn load_read(
    m: &ArticleModel,
    request: LoadRequest,
    front: &InFront,
    root: &Path,
) -> Result<LoadedModel, MethodError> {
    let (setup, reference, test) = (&*front.setup, &front.reference, front.test.clone());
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
        .with_detail(json!({"content_hash": m.content_hash(), "asked": request.content_hash})));
    }
    let own = m.identity_record().map_err(unreadable)?;
    let st = standing(&own, &test, request.untouched.is_some()).map_err(unreadable)?;
    let detail = json!({"identity": comparison_json(&st)});
    let replaces = request.mode != Mode::Compare;
    let h = m.header();
    // Before the station's own differences, which say less of why.
    hardware_gate(&request, &test, h.provenance.made_by, h.provenance.source)
        .map_err(|e| e.with_detail(detail.clone()))?;
    may_use(request.mode, &st)?;
    if request.mode == Mode::StartAtLevel && setup.schedule.mode != RunMode::Auto {
        return Err(at_level_refused("the setup's schedule is manual").with_detail(detail));
    }
    let level = level_read(m, request.level_db)?;
    let on = m
        .on_grid(level, reference.df_hz)
        .map_err(|e| refused("model_grid", format!("The model was not loaded: {e}.")))?;
    let grid_error = |e: ModelError| unreadable(e);
    let drive = m.drive_matrix(level).map_err(grid_error)?;
    let random = m.random(level).map_err(grid_error)?;

    // The model's gauge and drive behind each of the test's, by place.
    let (gauges, drives) = (h.gauges(), h.drives());
    let matched = |channel: u32| {
        let rows = &st.comparison.rows;
        rows.iter()
            .find(|r| r.other.channel == channel)
            .map(|r| r.model.channel)
    };
    let at = |rows: &[&ChannelRow], channel: u32| {
        let c = matched(channel)?;
        rows.iter().position(|r| r.channel == c)
    };
    let test_gauges: Vec<u32> = (setup.controls.iter().map(|c| c.channel))
        .chain(setup.limits.iter().map(|l| l.channel))
        .collect();
    let from: Vec<Option<usize>> = test_gauges.iter().map(|&c| at(&gauges, c)).collect();
    let mut drive_from = Vec::new();
    for d in &setup.drives {
        drive_from.push(at(&drives, d.channel).ok_or_else(|| {
            unusable(format!(
                "drive {} ({}) has no match in the model",
                d.channel, d.label
            ))
            .with_detail(detail.clone())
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
        return Err(unusable("no gauge of this test is in the model").with_detail(detail));
    }

    let (lo, hi) = reference.band;
    let (lines, n, nd) = (reference.sdm.lines(), from.len(), drive_from.len());
    let nc = setup.controls.len();
    let mut frf = MatrixStack::zeros(lines, n, nd);
    let mut gauge_coherence = vec![f64::NAN; lines * n];
    let mut covered = Vec::new();
    for l in lo..hi {
        let Some(k) = l.checked_sub(on.first_line) else {
            continue;
        };
        if !on.covered.get(k).copied().unwrap_or(false) {
            continue;
        }
        for (i, g) in from.iter().enumerate() {
            let Some(g) = *g else { continue };
            for (j, &d) in drive_from.iter().enumerate() {
                frf.set(l, i, j, on.frf.get(k, g, d));
            }
            if let Some(c) = &on.coherence[g] {
                gauge_coherence[l * n + i] = c[k];
            }
        }
        covered.push(l);
    }
    if replaces && covered.len() < hi - lo {
        return Err(refused(
            "model_incomplete_lines",
            format!(
                "The model does not know the response on {} of the test's {} lines, so it cannot \
                 stand in for an identification. Its band is {:.1} to {:.1} Hz; the test's is \
                 {:.1} to {:.1} Hz.",
                hi - lo - covered.len(),
                hi - lo,
                m.valid_band_hz().0,
                m.valid_band_hz().1,
                lo as f64 * reference.df_hz,
                (hi - 1) as f64 * reference.df_hz,
            ),
        ));
    }
    if covered.is_empty() {
        return Err(refused(
            "model_incomplete_lines",
            "The model knows the response on none of the test's lines, so there is nothing to \
             compare.",
        ));
    }
    let g = &h.grid;
    let (f_lo, f_hi) = (
        lo as f64 * reference.df_hz,
        (hi - 1) as f64 * reference.df_hz,
    );
    let in_band = |b: &usize| {
        let f = (g.band[0] + b) as f64 * g.df_hz;
        f >= f_lo - 0.5 * g.df_hz && f <= f_hi + 0.5 * g.df_hz
    };
    let drive_vrms: Vec<f64> = drive_from
        .iter()
        .map(|&d| {
            let power = (0..drive.lines()).filter(in_band);
            band_rms(power.map(|b| drive.get(b, d, d).re), g.df_hz)
        })
        .collect();
    if let Some(k) = drive_vrms.iter().position(|v| *v <= 0.0) {
        if replaces {
            return Err(unusable(format!(
                "its level {level} did not play drive {}",
                setup.drives[k].channel
            )));
        }
    }

    // What this test asks for against what was measured.
    let rms = reference_rms(reference);
    let physical = matches!(setup.space, ControlSpace::Physical);
    let model_controls = h.controls();
    let own_reference = |i: usize| -> Option<f64> {
        let c = gauges[from[i]?].channel;
        let at = model_controls.iter().position(|r| r.channel == c)?;
        h.level_reference.rms.get(at).copied()
    };
    let control_reference: Option<Vec<f64>> = (physical && h.response_transformation().is_none())
        .then(|| (0..nc).map(own_reference).collect())
        .flatten();
    let asked = Request {
        band_hz: Some((f_lo, f_hi)),
        overall_db: control_reference
            .as_ref()
            .map(|own| overall_db(&rms, own))
            .filter(|db| db.is_finite()),
        gauges: if physical {
            (0..nc)
                .filter_map(|i| Some((gauges[from[i]?].channel, rms[i])))
                .collect()
        } else {
            Vec::new()
        },
    };
    let coverage = m.coverage(&asked);
    let outside = if coverage.is_inside() {
        Value::Null
    } else {
        let gauges_out: Vec<Value> = coverage
            .gauges
            .iter()
            .map(|o| json!({"model_channel": o.channel, "asked": o.asked, "highest": o.highest}))
            .collect();
        json!({
            "band_hz": coverage.band_hz.as_ref().map(|o| json!({
                "asked": [o.asked.0, o.asked.1], "measured": [o.measured.0, o.measured.1]})),
            "overall_db": coverage.overall_db.as_ref().map(|o| json!({
                "asked": o.asked, "measured": o.measured})),
            "gauges": gauges_out,
            "message": "This test goes past what the model was measured at. The model is held as \
                        it was measured, and how the test article answers above that is not known \
                        from it.",
        })
    };
    let gauge_rows = from.iter().zip(&test_gauges).map(|(g, c)| match g {
        Some(g) => Ok(gauges[*g].clone()),
        None => test
            .identity
            .setup
            .channels
            .iter()
            .find(|r| r.channel == *c)
            .cloned()
            .ok_or_else(|| MethodError::internal("a gauge of the test has no row")),
    });
    let gauge_rows: Vec<ChannelRow> = gauge_rows.collect::<Result<_, _>>()?;
    let coherence = (0..lines * nc)
        .map(|k| gauge_coherence[(k / nc) * n + k % nc])
        .collect();
    let lv = &h.levels[level];
    let holds = Holds::of(root, m, front.channels.clone());
    Ok(LoadedModel {
        content_hash: m.content_hash().to_owned(),
        identity: own,
        gates: match &h.surveys.repeat_reading {
            Some(r) => gates_from_repeat(r),
            None => Gates::default(),
        },
        level,
        levels: h.levels.len(),
        level_overall_db: lv.reached.overall_db.unwrap_or(f64::NAN),
        source: h.provenance.source,
        made_by: h.provenance.made_by,
        resonances: lv.resonances.iter().flatten().map(Into::into).collect(),
        outside,
        frf,
        coherence,
        gauge_coherence,
        drive_vrms,
        averages: random.frames as f64 * frame_worth(random.window, random.overlap),
        covered,
        band: (lo, hi),
        df_hz: reference.df_hz,
        gauge_rows,
        drive_rows: drive_from.iter().map(|&d| drives[d].clone()).collect(),
        left_out: from.iter().map(Option::is_none).collect(),
        control_reference,
        history: ledger_json(&request.path, m.content_hash(), &holds),
        holds,
        standing: st,
        test,
        request,
    })
}

/// The level a load uses: the nearest to `level_db`, or the highest.
fn level_read(m: &ArticleModel, level_db: Option<f64>) -> Result<usize, MethodError> {
    match level_db {
        Some(db) => m.nearest_level(db),
        None => m.highest_level(),
    }
    .map_err(unreadable)
}

fn item_json(part: &str, i: &Item) -> Value {
    let outcome = match i.outcome {
        Outcome::Same => "same",
        Outcome::Differs => "differs",
        Outcome::OnlyInModel => "only_in_model",
        Outcome::OnlyInOther => "only_in_test",
        Outcome::NotStated => "not_stated",
    };
    json!({"part": part, "name": i.name, "outcome": outcome, "model": i.model, "test": i.other})
}

fn row_json(r: &RowName) -> Value {
    json!({"channel": r.channel, "label": r.label, "node": r.node, "direction": r.direction,
           "quantity": r.quantity, "has_place": r.has_place})
}

/// The comparison of the two identities as data: every difference, and the rows with
/// no counterpart.
pub fn comparison_json(s: &Standing) -> Value {
    let c = &s.comparison;
    let mut differences: Vec<Value> = Vec::new();
    for (part, items) in [("design", &c.design), ("station", &c.station)] {
        let stated = items
            .iter()
            .filter(|i| !matches!(i.outcome, Outcome::Same | Outcome::NotStated));
        differences.extend(stated.map(|i| item_json(part, i)));
    }
    for r in &c.rows {
        for i in &r.items {
            if !matches!(i.outcome, Outcome::Same | Outcome::NotStated) {
                let mut v = item_json("channels", i);
                v["channel"] = Value::from(r.other.channel);
                differences.push(v);
            }
        }
    }
    for (part, items) in [
        ("transformations", &c.transformations),
        ("declared", &c.declared),
    ] {
        let stated = items
            .iter()
            .filter(|i| !matches!(i.outcome, Outcome::Same | Outcome::NotStated));
        differences.extend(stated.map(|i| item_json(part, i)));
    }
    json!({
        "setup": s.state,
        "unit": item_json("unit", &c.unit),
        "differences": differences,
        "only_in_model": c.only_in_model.iter().map(row_json).collect::<Vec<_>>(),
        "only_in_test": c.only_in_other.iter().map(row_json).collect::<Vec<_>>(),
        "not_same_because": s.not_same,
    })
}

// ---- the check -----------------------------------------------------------------------

/// What was measured on the setup, to compare with a model: a check burst, or the
/// test's own identification.
pub struct Measured<'a> {
    /// Controls, then limit channels, by drives, over the whole grid.
    pub frf: &'a MatrixStack,
    /// Of each gauge, line-major; NaN where it is not known.
    pub coherence: Vec<f64>,
    pub frames: usize,
    pub window: Window,
    pub overlap: f64,
    /// Channels that clipped.
    pub overloaded: Vec<u32>,
    pub drive_rms: Vec<f64>,
    /// Each gauge's rms over the band; NaN where it is not known.
    pub response_rms: Vec<f64>,
    /// How long the drives played for this alone, s.
    pub seconds: f64,
}

impl<'a> Measured<'a> {
    pub fn from_burst(b: &'a CheckBurst, setup: &MimoSetup) -> Self {
        Measured {
            frf: &b.frf,
            coherence: b.coherence.clone(),
            frames: b.estimate.frames,
            window: window_of(setup),
            overlap: setup.estimation.overlap,
            overloaded: b.overloaded.clone(),
            drive_rms: b.drive_rms.clone(),
            response_rms: b.response_rms.clone(),
            seconds: b.seconds,
        }
    }

    /// The test's own identification. It keeps no autospectrum of a limit channel,
    /// so those are left out of the comparison.
    pub fn from_identification(
        set: &'a IdentificationSet,
        setup: &MimoSetup,
        band: (usize, usize),
        df: f64,
    ) -> Result<Self, MethodError> {
        let explained = linalg::response_from_drive(&set.frf, &set.g_dd)
            .map_err(|e| MethodError::internal(e.to_string()))?;
        let (lines, n, _) = set.frf.dims();
        let nc = set.g_cc.n();
        let mut coherence = vec![f64::NAN; lines * n];
        for l in band.0..band.1 {
            for i in 0..nc {
                let auto = set.g_cc.get(l, i, i).re;
                if auto > 0.0 {
                    coherence[l * n + i] = (explained.get(l, i, i).re / auto).clamp(0.0, 1.0);
                }
            }
        }
        let rms = |i: usize| {
            if i < nc {
                band_rms((band.0..band.1).map(|l| set.g_cc.get(l, i, i).re), df)
            } else {
                f64::NAN
            }
        };
        Ok(Measured {
            frf: &set.frf,
            coherence,
            frames: set.frames,
            window: window_of(setup),
            overlap: setup.estimation.overlap,
            overloaded: Vec::new(),
            drive_rms: set.drive_vrms.clone(),
            response_rms: (0..n).map(rms).collect(),
            seconds: 0.0,
        })
    }
}

fn window_of(setup: &MimoSetup) -> Window {
    if setup.estimation.window == "rectangular" {
        Window::Boxcar
    } else {
        Window::Hann
    }
}

/// One check of a model: what was read, and what was done about it.
#[derive(Debug, Clone)]
pub struct CheckResult {
    pub entry: Entry,
    /// Lines compared, of the band's.
    pub lines: usize,
    /// Each gauge by itself, in the order of `gauges`.
    pub by_gauge: Vec<GaugeReading>,
    pub band_lines: usize,
    pub repeat: bool,
    pub message: String,
    /// What a reading that was only compared would have read on the model's own setup.
    pub would_read: Option<Verdict>,
    /// Each gauge as the test names it: channel, label and unit.
    pub gauges: Vec<(u32, String, String)>,
    /// Of each gauge over the band.
    pub response_rms: Vec<f64>,
}

/// A judgment, and what of the measurement it rests on.
#[derive(Debug, Clone)]
pub struct Judged {
    pub judgment: Judgment,
    /// Lines compared.
    pub lines: usize,
    /// Each gauge by itself, in the test's order.
    pub gauges: Vec<GaugeReading>,
    /// As [`CheckResult::would_read`].
    pub would_read: Option<Verdict>,
}

impl From<Judgment> for Judged {
    /// Nothing was compared.
    fn from(judgment: Judgment) -> Judged {
        Judged {
            judgment,
            lines: 0,
            gauges: Vec::new(),
            would_read: None,
        }
    }
}

/// One reason a run holds after a check: its name on the wire, and in words.
pub type HoldReason = (&'static str, String);

const EARLIER: &str = "an earlier hold still awaits a person's acknowledgment";
const UNUSABLE: &str = "the record of the model's earlier checks cannot be used";

/// What earlier runs left for a person, as reasons of a hold: every hold that nobody has
/// answered, the oldest first, and why the records cannot say whether there is another.
fn left_open(open: &[Held], problem: Option<&str>) -> Vec<HoldReason> {
    let mut reasons = Vec::new();
    if let Some(why) = problem {
        let why = why.trim_end_matches('.');
        let words =
            format!("{UNUSABLE}, so a hold that nobody has acknowledged may be missed ({why})");
        reasons.push((NO_LEDGER, words));
    }
    let of = |h: &Held| {
        let unit = h.entry.checked.unit_serial.as_ref().map_or_else(
            || "a unit whose serial number was not stated".into(),
            |s| format!("serial {s}"),
        );
        format!(
            "a check on {unit} of the model in {} held its run {} because {}",
            h.folder,
            h.run_uid(),
            own_reason(h)
        )
    };
    match open {
        [] => {}
        [one] => reasons.push(("earlier_hold", format!("{EARLIER}: {}", of(one)))),
        all => {
            let each: Vec<String> = all.iter().map(of).collect();
            let words = format!("{EARLIER}, {} of them: {}", all.len(), each.join("; "));
            reasons.push(("earlier_hold", words));
        }
    }
    reasons
}

/// What earlier runs of the measurement in `dir` or on its setup left for a person, on whatever
/// unit and from whichever folder: the run `run_uid` then holds too, whatever its own check
/// reads.
pub fn carried(dir: &Path, model: &str, holds: &Holds, run_uid: &str) -> Vec<HoldReason> {
    let now = earlier(dir, model, holds, Some(run_uid));
    let mut reasons = left_open(&now.open, now.problem.as_deref());
    if now.open.is_empty() && holds.waits() {
        let words = format!("{EARLIER}, and it could not be recorded");
        reasons.push(("earlier_hold", words));
    }
    reasons
}

/// A person's word on every hold there is of the measurement in `dir` and of its setup, kept in
/// the service's register. Answers the holds it closed and the registers as they were.
pub fn answered(
    dir: &Path,
    model: &str,
    holds: &Holds,
    (by, reason, run_uid): (&str, &str, &str),
) -> Result<(Vec<Held>, Before), MethodError> {
    let closes = earlier(dir, model, holds, None).open;
    let l = read_ledger(dir, model).ok().flatten();
    let beside = l.map_or(Vec::new(), |l| open_beside(dir, &l));
    let before = holds.close(beside, answer(dir, by, reason, run_uid))?;
    Ok((closes, before))
}

fn answer(from: &Path, by: &str, reason: &str, run_uid: &str) -> Answer {
    Answer {
        by: by.to_owned(),
        reason: reason.to_owned(),
        unix: now_unix(),
        folder: real_folder(from).display().to_string(),
        run_uid: run_uid.to_owned(),
    }
}

/// A hold that is open on the setup of a run that has no stored model in use: one that
/// identifies as it always does, which it does not stop, or one that would skip that with a
/// saved identification set, which waits for a person.
#[derive(Debug, Clone)]
pub struct SetupHold {
    holds: Holds,
    /// The oldest first.
    open: Vec<Held>,
    reasons: Vec<HoldReason>,
    /// The saved identification set the run was given.
    set: Option<PathBuf>,
    /// The run holds for it now.
    pub waiting: bool,
    acknowledged: Option<Value>,
}

impl SetupHold {
    /// What is open on the setup `holds` was asked for; `None` when nothing is.
    pub fn met(holds: Holds, set: Option<PathBuf>) -> Option<SetupHold> {
        let met = holds.met(None);
        let open = by_age(met.open);
        let reasons = left_open(&open, met.problem.as_deref());
        (!reasons.is_empty()).then_some(SetupHold {
            holds,
            open,
            reasons,
            set,
            waiting: false,
            acknowledged: None,
        })
    }

    /// A person's word, which is taken only when the register has it.
    pub fn answered(&mut self, by: &str, reason: &str, run_uid: &str) -> Result<(), MethodError> {
        let from = self.set.clone().unwrap_or_default();
        let answer = answer(&from, by, reason, run_uid);
        let before = self.holds.close(Vec::new(), answer)?;
        self.waiting = false;
        self.acknowledged =
            Some(json!({"by": by, "reason": reason, "recorded_in": before.paths()}));
        Ok(())
    }

    pub fn message(&self) -> String {
        let words: Vec<&str> = self.reasons.iter().map(|r| r.1.as_str()).collect();
        let words = words.join(", and ");
        let what = match (&self.set, &self.acknowledged) {
            (_, Some(_)) => "A person went on past a hold on this setup.",
            (Some(_), None) => {
                "A loaded identification set does not measure the article as it is now, so the \
                 run holds until a person acknowledges it with a reason, or stops it."
            }
            (None, None) => {
                "This run identifies the article as it is now, so it is not held. A start from a \
                 stored model or a loaded identification set on this setup is, until a person \
                 acknowledges it there."
            }
        };
        format!("{what} Here, {words}.")
    }

    pub fn json(&self) -> Value {
        let because: Vec<&str> = self.reasons.iter().map(|r| r.0).collect();
        json!({
            "open_hold": self.open.last().map(open_hold_json),
            "open_holds": self.open.iter().map(open_hold_json).collect::<Vec<_>>(),
            "because": because,
            "message": self.message(),
            "waiting": self.waiting,
            "acknowledged": self.acknowledged,
        })
    }
}

/// Why a check held by its own reading, without what it carried from earlier ones in turn.
pub(super) fn own_reason(held: &Held) -> &str {
    let mut why = held.why();
    for carried in [UNUSABLE, EARLIER] {
        why = why.split(&format!(", and {carried}")).next().unwrap_or(why);
    }
    why
}

/// The test's channels that state another polarity than the model's, by number, and that in
/// words.
pub fn turned(st: &Standing) -> Vec<(u32, String)> {
    let mut out = Vec::new();
    for r in &st.comparison.rows {
        let differs = |i: &&Item| i.name == "polarity" && i.outcome == Outcome::Differs;
        for i in r.items.iter().filter(differs) {
            let side = |s: &Option<String>| s.clone().unwrap_or_else(|| "not stated".into());
            let (channel, label) = (r.other.channel, &r.other.label);
            let (here, model) = (side(&i.other), side(&i.model));
            let words =
                format!("channel {channel} ({label}) is {here} here and {model} in the model");
            out.push((channel, words));
        }
    }
    out
}

impl LoadedModel {
    /// The gauges `pick` takes, by the test's own names: `channel 3 (3X+)`.
    fn named(&self, read: &Judged, pick: impl Fn(&GaugeReading) -> bool) -> String {
        let all = self.test_gauges();
        let names: Vec<String> = (read.gauges.iter().filter(|g| pick(g)))
            .filter_map(|g| all.get(g.gauge))
            .map(|(channel, label, _)| format!("channel {channel} ({label})"))
            .collect();
        names.join(", ")
    }

    /// What a person looks at in this reading before the run goes on, whatever the setup
    /// is; empty when there is nothing.
    pub fn hold_reasons(&self, read: &Judged) -> Vec<HoldReason> {
        let j = &read.judgment;
        let alarms = j.alarms();
        let mut out: Vec<HoldReason> = Vec::new();
        if alarms.over_upper_gate {
            out.push((
                "over_upper_gate",
                "the reading is over the upper gate".into(),
            ));
        }
        if alarms.common_gain {
            out.push((
                "common_gain",
                "a gain on the drives explains the whole change".into(),
            ));
        }
        if alarms.one_gauge {
            let at = self.named(read, |g| g.is_change);
            out.push(("one_gauge", format!("the change is at one gauge, {at}")));
        }
        if alarms.resonance {
            out.push(("resonance", "a resonance came or went".into()));
        }
        if let Some(rows) = self.turned_rows().filter(|_| alarms.any()) {
            out.push(("polarity", format!("the polarity stated for {rows}")));
        }
        out
    }

    /// The test's channels that state another polarity than the model's, by number.
    fn turned(&self) -> impl Iterator<Item = (&RowName, &Item)> {
        self.standing.comparison.rows.iter().flat_map(|r| {
            let differs = |i: &&Item| i.name == "polarity" && i.outcome == Outcome::Differs;
            r.items.iter().filter(differs).map(|i| (&r.other, i))
        })
    }

    /// Those channels in words, when there are any.
    fn turned_rows(&self) -> Option<String> {
        let named = |(r, i): (&RowName, &Item)| {
            let side = |s: &Option<String>| s.clone().unwrap_or_else(|| "not stated".into());
            format!(
                "channel {} ({}) is {} here and {} in the model",
                r.channel,
                r.label,
                side(&i.other),
                side(&i.model)
            )
        };
        let names: Vec<String> = self.turned().map(named).collect();
        (!names.is_empty()).then(|| names.join(", "))
    }

    /// What holds a run that only compares its own identification with the model: a change at
    /// one gauge, or at a channel whose polarity is stated the other way round. That
    /// identification was measured through the same gauge, so it does not get round it.
    pub fn compare_reasons(&self, read: &Judged) -> Vec<HoldReason> {
        let reasons = self.hold_reasons(read);
        let of_the_gauge = |r: &HoldReason| matches!(r.0, "one_gauge" | "polarity");
        match reasons.iter().any(of_the_gauge) {
            true => reasons,
            false => Vec::new(),
        }
    }

    /// Whether nothing that was judged is over the lower gate, so what keeps the reading from
    /// Current is only a gauge that could not be judged.
    pub fn reads_as_the_model(&self, read: &Judged) -> bool {
        read.judgment.reading.clone().is_some_and(|mut r| {
            r.gauges_not_judged = None;
            self.gates.judge(&r) == Verdict::Current
        })
    }

    /// What earlier runs left for a person ([`carried`]).
    pub fn carried(&self, run_uid: &str) -> Vec<HoldReason> {
        carried(&self.request.path, &self.content_hash, &self.holds, run_uid)
    }

    /// A person's word on this reading and on every hold there is of the measurement and of the
    /// setup ([`answered`]).
    pub fn answered(
        &self,
        by: &str,
        reason: &str,
        run_uid: &str,
    ) -> Result<(Vec<Held>, Before), MethodError> {
        let word = (by, reason, run_uid);
        answered(&self.request.path, &self.content_hash, &self.holds, word)
    }

    /// The run is about to use the model: the register says so while it can be written. A
    /// comparison is not refused when it cannot.
    pub fn begin(&self) -> Result<(), MethodError> {
        if !self.request.plays() {
            return Ok(());
        }
        let begun = self.holds.begin(&self.content_hash, &self.folder());
        match self.request.mode {
            Mode::Compare => Ok(()),
            _ => begun,
        }
    }

    /// The run took the model, so nothing its check left is only in the ledger.
    pub fn went_on(&self) {
        self.holds.went_on(&self.folder());
    }

    fn folder(&self) -> String {
        real_folder(&self.request.path).display().to_string()
    }

    /// The gauges that were judged on too few lines, by name, when there are any.
    pub fn not_judged_gauges(&self, read: &Judged) -> Option<String> {
        let names = self.named(read, |g| g.judged < MIN_JUDGED);
        (!names.is_empty()).then_some(names)
    }

    /// The test's own gauges: channel, label and unit.
    pub fn test_gauges(&self) -> Vec<(u32, String, String)> {
        let rows = self.test.identity.setup.channels.iter();
        rows.filter(|r| r.role != Role::Drive)
            .map(|r| (r.channel, r.label.clone(), r.units.clone()))
            .collect()
    }

    /// The same model judged against the setup as it was armed. The channel table
    /// must be the one the model was read onto.
    pub fn at_arm(
        &self,
        armed: IdentityRecord,
        channels: Vec<String>,
    ) -> Result<LoadedModel, MethodError> {
        let mut holds = self.holds.clone();
        holds.channels = channels;
        if armed.identity.setup.channels != self.test.identity.setup.channels {
            return Err(unusable(
                "the channel table changed after the model was loaded, so load the model again",
            ));
        }
        let standing = standing(&self.identity, &armed, self.request.untouched.is_some())
            .map_err(unreadable)?;
        hardware_gate(&self.request, &armed, self.made_by, self.source)?;
        may_use(self.request.mode, &standing)?;
        // Another run may have held since the load.
        if self.request.mode != Mode::Compare {
            waiting_gate(&self.request.path, &self.content_hash, &holds)?;
        }
        let history = ledger_json(&self.request.path, &self.content_hash, &holds);
        Ok(LoadedModel {
            holds,
            standing,
            test: armed,
            history,
            ..self.clone()
        })
    }

    /// Compare a measured response with the model.
    pub fn judge(&self, setup: &MimoSetup, m: &Measured<'_>) -> Result<Judged, String> {
        let (_, n, nd) = self.frf.dims();
        let channels: Vec<u32> = (setup.controls.iter().map(|c| c.channel))
            .chain(setup.limits.iter().map(|l| l.channel))
            .collect();
        let conditions: Vec<GaugeCondition> = (0..n)
            .map(|i| {
                if self.left_out[i] || m.response_rms[i].is_nan() {
                    GaugeCondition::LeftOut
                } else if m.overloaded.contains(&channels[i]) {
                    GaugeCondition::Saturated
                } else if m.response_rms[i] <= 0.0 {
                    GaugeCondition::Missing
                } else {
                    GaugeCondition::Ok
                }
            })
            .collect();
        // Every line both know, above zero frequency.
        let known = |l: &&usize| {
            **l > 0
                && m.frf
                    .line(**l)
                    .iter()
                    .chain(self.frf.line(**l))
                    .all(|v| v.re.is_finite() && v.im.is_finite())
        };
        let lines: Vec<usize> = self.covered.iter().filter(known).copied().collect();
        let band = self.band.1 - self.band.0;
        if 2 * lines.len() < band {
            return Err(format!(
                "only {} of the band's {band} lines could be compared, and a verdict needs half of \
                 them",
                lines.len()
            ));
        }
        let freqs: Vec<f64> = lines.iter().map(|&l| l as f64 * self.df_hz).collect();
        let take = |s: &MatrixStack| -> Vec<C64> {
            lines.iter().flat_map(|&l| s.line(l)).copied().collect()
        };
        let share = |c: &[f64]| -> Vec<f64> {
            let on = lines.iter().flat_map(|&l| &c[l * n..(l + 1) * n]);
            on.map(|v| if v.is_finite() { *v } else { 0.0 }).collect()
        };
        let (stored, measured) = (take(&self.frf), take(m.frf));
        let gauges: Vec<&ChannelRow> = self.gauge_rows.iter().collect();
        let drives: Vec<&ChannelRow> = self.drive_rows.iter().collect();
        let scales = unit_scales(&gauges, nd, &stored).map_err(|e| e.to_string())?;
        let (stored, mut measured) = (scaled(&stored, nd, &scales), scaled(&measured, nd, &scales));
        // No polarity is applied to samples, so a channel that states the other one was measured
        // with its sign the other way round from the model's.
        let turned: Vec<u32> = self.turned().map(|(r, _)| r.channel).collect();
        let sign = |channel: u32| if turned.contains(&channel) { -1.0 } else { 1.0 };
        if !turned.is_empty() {
            let gauge: Vec<f64> = channels.iter().map(|c| sign(*c)).collect();
            let drive: Vec<f64> = setup.drives.iter().map(|d| sign(d.channel)).collect();
            for (k, v) in measured.iter_mut().enumerate() {
                *v = v.scale(gauge[(k / nd) % n] * drive[k % nd]);
            }
        }
        let (burst, own) = (share(&m.coherence), share(&self.gauge_coherence));
        // Each drive is a direction of its own; one that did not play measured none.
        let played: Vec<bool> = lines
            .iter()
            .flat_map(|_| m.drive_rms.iter().map(|v| *v > 0.0))
            .collect();
        // A limit channel of a stored identification has no autospectrum, so the
        // model's own coherence of it is not known; the burst's then stands for both.
        let own_known = self.covered.iter().all(|&l| {
            self.gauge_coherence[l * n..(l + 1) * n]
                .iter()
                .all(|c| c.is_finite())
        });
        let found = check(&CheckInput {
            gauges: n,
            drives: nd,
            freqs_hz: &freqs,
            stored: &stored,
            measured: &measured,
            burst: Uncertainty {
                coherence: &burst,
                averages: m.frames as f64 * frame_worth(m.window, m.overlap),
            },
            stored_uncertainty: own_known.then_some(Uncertainty {
                coherence: &own,
                averages: self.averages,
            }),
            directions: Some(Directions {
                measured: &played,
                vectors: None,
            }),
            conditions: Some(&conditions),
            resonances: &self.resonances,
            gates: self.gates,
            setup: self.standing.state,
        })
        .map_err(|e| e.to_string())?;
        let judgment = found
            .judgment(&gauges, &drives)
            .map_err(|e| e.to_string())?;
        Ok(Judged {
            judgment,
            lines: lines.len(),
            gauges: found.gauges,
            would_read: (found.verdict == Verdict::ComparedOnly).then_some(found.if_same),
        })
    }

    /// The ledger's entry for a judgment, with what was done about it.
    pub fn entry(
        &self,
        kind: CheckKind,
        run: &ArmedRun,
        measured: &Exposure,
        j: Judgment,
        action: Action,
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
            kind,
            source: run.source,
            run: run.ledger_run(),
            checked: self.standing.checked.clone(),
            declared_by: (self.standing.state == SetupState::Same).then(|| self.request.by.clone()),
            setup: self.standing.state,
            // In the model's drive order.
            drive_rms_v: self.in_model_order(&measured.drive_rms),
            overall_db: overall,
            time_at_level_s: (measured.seconds > 0.0).then_some(measured.seconds),
            reading: j.reading,
            gates: j.gates,
            verdict: j.verdict,
            sorting: j.sorting,
            extent: j.extent,
            worst_band_noise: j.worst_band_noise,
            action,
        }
    }

    fn in_model_order(&self, drive_rms: &[f64]) -> Option<Vec<f64>> {
        let rows = &self.identity.identity.setup.channels;
        let mut out = Vec::new();
        for r in rows.iter().filter(|r| r.role == Role::Drive) {
            let at = self
                .drive_rows
                .iter()
                .position(|d| d.channel == r.channel)?;
            out.push(*drive_rms.get(at)?);
        }
        (!out.is_empty()).then_some(out)
    }

    /// The verdict of a burst that ended because `channel` read far over the model's
    /// prediction, `why` in words. It is a finding of its own, so that it leaves a hold open.
    pub fn over_prediction(
        &self,
        setup: &MimoSetup,
        channel: u32,
        ratio: f64,
        why: &str,
    ) -> Judgment {
        let channels = (setup.controls.iter().map(|c| c.channel))
            .chain(setup.limits.iter().map(|l| l.channel));
        let row = channels.zip(&self.gauge_rows).find(|(c, _)| *c == channel);
        let gain = 20.0 * ratio.log10();
        Judgment {
            sorting: vec![Finding {
                pattern: Pattern::OverPrediction,
                gauges: row.map(|(_, r)| {
                    vec![Gauge {
                        channel: r.channel,
                        node: r.node,
                        direction: r.direction.clone(),
                    }]
                }),
                modes: None,
                gain_change_db: gain.is_finite().then_some(gain),
                delay_change_s: None,
                note: Some(why.to_owned()),
            }],
            ..self.not_judged()
        }
    }

    /// The verdict of a check that gave no reading: the setup is looked at first.
    pub fn not_judged(&self) -> Judgment {
        Judgment {
            reading: None,
            gates: self.gates,
            verdict: Verdict::NotJudgedSetup,
            sorting: Vec::new(),
            extent: None,
            worst_band_noise: None,
        }
    }

    /// The loaded model as the wire and the record show it.
    pub fn json(&self) -> Value {
        let d = &self.identity.identity;
        json!({
            "path": self.request.path.display().to_string(),
            "content_hash": self.content_hash,
            "ledger": ledger_path(&self.request.path).display().to_string(),
            "history": self.history,
            "source": self.source,
            "design": d.design,
            "unit": d.unit,
            "level": {"index": self.level, "of": self.levels, "overall_db": self.level_overall_db,
                      "chosen": if self.request.level_db.is_some() { "nearest" } else { "highest" },
                      "asked_db": self.request.level_db},
            "outside": self.outside,
            "lines": {"known": self.covered.len(), "band": self.band.1 - self.band.0},
            "gates": self.gates,
            "mode": self.request.mode.name(),
            "held": self.request.mode != Mode::Compare,
            "check_after": self.request.check_after,
            "declared_by": self.request.untouched.as_ref().map(|why| json!({
                "by": self.request.by, "reason": why})),
            "identity": comparison_json(&self.standing),
        })
    }
}

/// What a check asked of the test article.
#[derive(Debug, Clone, Default)]
pub struct Exposure {
    pub seconds: f64,
    pub drive_rms: Vec<f64>,
    /// Controls, then limit channels.
    pub response_rms: Vec<f64>,
}

impl CheckResult {
    pub fn json(&self) -> Value {
        let e = &self.entry;
        let finite = |x: f64| x.is_finite().then_some(x);
        let response: Vec<Value> = self
            .gauges
            .iter()
            .zip(&self.response_rms)
            .map(|((channel, label, unit), rms)| {
                json!({"channel": channel, "label": label, "unit": unit, "rms": finite(*rms)})
            })
            .collect();
        let gauges: Vec<Value> = self
            .by_gauge
            .iter()
            .filter_map(|g| Some((g, self.gauges.get(g.gauge)?)))
            .map(|(g, (channel, label, _))| {
                json!({"channel": channel, "label": label, "judged": g.judged,
                       "changed": g.is_change, "worst": g.worst})
            })
            .collect();
        let alarms = e.judgment().alarms();
        json!({
            "kind": e.kind,
            "at_unix": e.time.unix,
            "verdict": e.verdict,
            "would_read": self.would_read,
            "message": self.message,
            "alarms": {"over_upper_gate": alarms.over_upper_gate,
                       "common_gain": alarms.common_gain, "one_gauge": alarms.one_gauge,
                       "resonance": alarms.resonance},
            "gauges": gauges,
            "setup": e.setup,
            "reading": e.reading,
            "gates": e.gates,
            "sorting": e.sorting,
            "extent": e.extent,
            "worst_band_noise": e.worst_band_noise,
            "lines": {"compared": self.lines, "band": self.band_lines},
            "repeat": self.repeat,
            "overall_db": e.overall_db,
            "exposure": {"seconds": e.time_at_level_s.unwrap_or(0.0), "response_rms": response,
                         "drive_rms_v": e.drive_rms_v},
            "action": e.action,
        })
    }
}

// ---- preview -------------------------------------------------------------------------

/// What `mimo_random.model.preview` takes: the members of a load that say which model,
/// which of its levels, and what is on the station now.
pub const PREVIEW_PARAMS: &[&str] = &["path", "level", "identity", "untouched"];

/// The test in front of the service, as a load would compare a model with it.
pub struct InFront {
    pub run_id: String,
    pub setup: std::sync::Arc<MimoSetup>,
    pub reference: ReferenceSpec,
    pub test: IdentityRecord,
    /// The station's channels it uses ([`super::holds::channels_of`]).
    pub channels: Vec<String>,
}

/// A model opened to be looked at, and the load it is looked at for.
pub struct Previewed {
    path: PathBuf,
    /// The service's data root.
    root: PathBuf,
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
        root: &Path,
    ) -> Result<Previewed, MethodError> {
        let path = text(params, "params", "path")?
            .map(PathBuf::from)
            .ok_or_else(|| bad("path", "Name the model's folder with \"path\"."))?;
        let model = ArticleModel::read(&path).map_err(unreadable)?;
        let mut load = params.clone();
        load.insert("content_hash".into(), model.content_hash().into());
        load.insert("mode".into(), Mode::Compare.name().into());
        let asked = LoadRequest::parse(&load, article, by);
        // A design nobody has named yet stops a load and not a look at the model. Any
        // other fault is in what this preview was sent.
        if let Err(e) = &asked {
            let unnamed = e
                .detail
                .as_ref()
                .is_some_and(|d| d["param"] == "identity.design.name");
            if !unnamed {
                return Err(e.clone());
            }
        }
        let level_db = load
            .get("level")
            .and_then(|l| l.get("overall_db"))
            .and_then(Value::as_f64);
        Ok(Previewed {
            path,
            root: root.to_owned(),
            model,
            level_db,
            asked,
        })
    }

    /// What was stated of the article on the station, or why a load would refuse it.
    pub fn stated(&self) -> Result<&Stated, MethodError> {
        self.asked
            .as_ref()
            .map(|r| &r.stated)
            .map_err(MethodError::clone)
    }

    /// What the model says of itself and what a load of it would answer now.
    /// `not_now` is why no model can be loaded at present, and `front` the test it
    /// would be loaded onto, or why there is none.
    pub fn json(
        &self,
        not_now: Option<MethodError>,
        front: Result<InFront, MethodError>,
    ) -> Result<Value, MethodError> {
        let (m, h) = (&self.model, self.model.header());
        let level = level_read(m, self.level_db)?;
        let load = |mode: Mode| -> Result<LoadedModel, MethodError> {
            let request = LoadRequest {
                mode,
                ..self.asked.clone()?
            };
            let f = front.as_ref().map_err(MethodError::clone)?;
            load_read(m, request, f, &self.root)
        };
        let channels = front.as_ref().map_or(Vec::new(), |f| f.channels.clone());
        let holds = Holds::of(&self.root, m, channels);
        let answers =
            [Mode::Compare, Mode::Step, Mode::StartAtLevel].map(|mode| (mode, load(mode)));
        // What a load says besides its mode, from the first that would be taken.
        let taken = answers.iter().find_map(|(_, r)| r.as_ref().ok());
        let comparison = match (&front, &self.asked) {
            (Ok(f), Ok(asked)) => {
                let own = m.identity_record().map_err(unreadable)?;
                let st = standing(&own, &f.test, asked.untouched.is_some()).map_err(unreadable)?;
                json!({
                    "run_id": f.run_id,
                    "identity": comparison_json(&st),
                    "cannot_stand_in_because": st.unusable,
                    "lines": taken.map(|l| json!({"known": l.covered.len(),
                                                  "band": l.band.1 - l.band.0})),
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
                (
                    mode.name().to_owned(),
                    json!({"allowed": refusal.is_none(), "refusal": refusal}),
                )
            })
            .collect();
        let levels: Vec<Value> = h
            .levels
            .iter()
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
            "level": {"index": level, "of": h.levels.len(),
                      "overall_db": h.levels[level].reached.overall_db,
                      "chosen": if self.level_db.is_some() { "nearest" } else { "highest" },
                      "asked_db": self.level_db},
            "ledger": ledger_json(&self.path, m.content_hash(), &holds),
            "comparison": comparison,
            "modes": modes,
        }))
    }
}

/// The hold that no person has answered, as the wire has it: the entry, why it held, the run
/// it held and the folder that run had the model from.
pub fn open_hold_json(h: &Held) -> Value {
    let mut v = entry_json(&h.entry);
    v["seq"] = json!(h.seq);
    v["why"] = json!(h.entry.action.note.as_ref().map(|_| own_reason(h)));
    v["run_uid"] = json!(h.run_uid());
    v["folder"] = json!(h.folder);
    v
}

fn entry_json(e: &Entry) -> Value {
    json!({
        "seq": e.seq,
        "at_unix": e.time.unix,
        "kind": e.kind,
        "verdict": e.verdict,
        "setup": e.setup,
        "source": e.source,
        "unit_serial": e.checked.unit_serial,
        "worst_third_octave": e.reading.as_ref().map(|r| &r.worst_third_octave),
    })
}

/// What a model's ledger says of it: how many checks, the last, the last made on the
/// model's own unit and setup, and the holds that no person has answered, on any unit,
/// from any folder of the same measurement or on the setup in front, which holds the next run too. A ledger that
/// cannot be used is said to be so: it stops no load, and holds the run
/// ([`LoadedModel::carried`]).
pub fn ledger_json(dir: &Path, model: &str, holds: &Holds) -> Value {
    let Earlier {
        ledger,
        open,
        problem,
    } = earlier(dir, model, holds, None);
    json!({
        "path": ledger_path(dir).display().to_string(),
        "checks": ledger.as_ref().map_or(0, |l| l.entries.len()),
        "last": ledger.as_ref().and_then(Ledger::last).map(entry_json),
        "last_own": ledger.as_ref().and_then(Ledger::last_own).map(entry_json),
        "open_hold": open.last().map(open_hold_json),
        "open_holds": open.iter().map(open_hold_json).collect::<Vec<_>>(),
        "problem": problem,
        "not_recorded": holds.not_recorded(),
    })
}

fn now_unix() -> f64 {
    std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0.0, |d| d.as_secs_f64())
}

// ---- the ledger ----------------------------------------------------------------------

/// A model's ledger is beside its folder: `<folder>.ledger.json`. The folder is the real one,
/// so a link to it has no ledger of its own.
pub fn ledger_path(dir: &Path) -> PathBuf {
    let dir = real_folder(dir);
    let mut name = dir
        .file_name()
        .map(|n| n.to_os_string())
        .unwrap_or_else(|| "model".into());
    name.push(".ledger.json");
    dir.with_file_name(name)
}

/// The folder with every link in its path followed; the path as given when it is not there.
pub fn real_folder(dir: &Path) -> PathBuf {
    let Ok(real) = std::fs::canonicalize(dir) else {
        return dir.to_owned();
    };
    // Windows answers a drive's path in its long form, which a person does not write.
    let text = real.to_str().and_then(|s| s.strip_prefix(r"\\?\"));
    match text.filter(|s| s.as_bytes().get(1) == Some(&b':')) {
        Some(short) => PathBuf::from(short),
        None => real,
    }
}

/// The ledger beside a model's folder, `None` for a model that was never checked, or what is
/// wrong with it, in a sentence. A folder keeps a mark of its checks, so a ledger that was
/// deleted, cut short or not copied with it is missed.
pub fn read_ledger(dir: &Path, model: &str) -> Result<Option<Ledger>, String> {
    let path = ledger_path(dir);
    let marked = ledger::marked(dir, model);
    if let Marked::Unknown(why) = marked {
        return Err(format!(
            "The model has been checked before, and how often is not known: the mark in its folder \
             ({}) {why}.",
            ledger::CHECKED_FILE
        ));
    }
    let there = path
        .try_exists()
        .map_err(|e| format!("The ledger could not be read: {e}."))?;
    if !there {
        return match marked {
            Marked::Never => Ok(None),
            _ => Err(
                "The model has been checked before, and its ledger is not beside its folder."
                    .into(),
            ),
        };
    }
    let l = Ledger::read(&path).map_err(|e| format!("The ledger could not be read: {e}."))?;
    if l.model != model {
        return Err("The ledger beside the folder is another model's.".into());
    }
    match marked {
        Marked::Entries(n) if n > l.entries.len() as u64 => Err(format!(
            "The ledger has {} entries, and the model's folder says that it had {n}.",
            l.entries.len()
        )),
        _ => Ok(Some(l)),
    }
}

/// Refuse a model's folder that is not named by its full path: it would be looked for, or
/// made, under the folder the service happened to be started in.
pub fn full_path(path: &Path) -> Result<(), MethodError> {
    if path.is_absolute() {
        return Ok(());
    }
    Err(bad(
        "path",
        format!(
            "The model's folder is named by its full path on the computer that runs the test, \
             not \"{}\".",
            path.display()
        ),
    ))
}

/// Refuse a folder that was given another model since this one was read from it: the ledger
/// beside it, and the mark in it, are that model's.
fn still_holds(dir: &Path, model: &str) -> Result<(), String> {
    let header = dir.join(HEADER_FILE);
    if !header.is_file() {
        return Ok(());
    }
    let text = std::fs::read_to_string(header).unwrap_or_default();
    match hertzforge_article_model::content_hash(&text) {
        Ok(now) if now != model => Err(format!(
            "{} holds another model now, {now}, so its ledger is not this model's",
            dir.display()
        )),
        _ => Ok(()),
    }
}

/// The holds that the ledger beside the folder has open, oldest first; none when it cannot be
/// used, which holds the run by itself.
fn open_beside(dir: &Path, l: &Ledger) -> Vec<Held> {
    let held = |e: &Entry| held_by(dir, &l.model, Some(e.seq), e);
    let mut open: Vec<Held> = l.open_holds().map(held).collect();
    open.reverse();
    open
}

fn held_by(dir: &Path, model: &str, seq: Option<u64>, e: &Entry) -> Held {
    Held {
        model: model.to_owned(),
        folder: real_folder(dir).display().to_string(),
        seq,
        channels: Vec::new(),
        open: true,
        entry: e.clone(),
    }
}

/// The holds open in the ledger beside a folder that a run was armed with, on that run's
/// channels; or why the ledger cannot be used. A folder that is gone holds nothing.
pub(super) fn open_beside_use(u: &Use) -> Result<Vec<Held>, String> {
    let dir = Path::new(&u.folder);
    if !dir.is_dir() {
        return Ok(Vec::new());
    }
    let l = read_ledger(dir, &u.model)?;
    let mut open = l.map_or(Vec::new(), |l| open_beside(dir, &l));
    open.iter_mut()
        .for_each(|h| h.channels = u.channels.clone());
    Ok(open)
}

/// The oldest first.
pub fn by_age(mut open: Vec<Held>) -> Vec<Held> {
    open.sort_by(|a, b| a.entry.time.unix.total_cmp(&b.entry.time.unix));
    open
}

/// What earlier runs left of a model: its ledger, the holds that no person has answered, the
/// oldest first, in the ledger or in the service's register, and why either cannot be used.
struct Earlier {
    ledger: Option<Ledger>,
    open: Vec<Held>,
    problem: Option<String>,
}

/// `but` is a run whose own holds are not earlier ones.
fn earlier(dir: &Path, model: &str, holds: &Holds, but: Option<&str>) -> Earlier {
    let (ledger, mut problem) = match read_ledger(dir, model) {
        Ok(l) => (l, None),
        Err(why) => (None, Some(why)),
    };
    let mut open = ledger.as_ref().map_or(Vec::new(), |l| open_beside(dir, l));
    let met = holds.met(but);
    open.retain(|h| !met.knows(h.run_uid()) && Some(h.run_uid()) != but);
    open.extend(met.open);
    problem = problem.or(met.problem);
    Earlier {
        ledger,
        open: by_age(open),
        problem,
    }
}

/// Refuse a start from a model while the service could not keep a hold it raises, or has not
/// kept an earlier one ([`Holds::gate`]).
pub fn waiting_gate(dir: &Path, model: &str, holds: &Holds) -> Result<(), MethodError> {
    let l = read_ledger(dir, model).ok().flatten();
    holds.gate(&l.map_or(Vec::new(), |l| open_beside(dir, &l)))
}

/// Add an entry to a model's ledger, made when there is none, and count it in the folder's
/// mark. A ledger that cannot be used is left as it is. Answers the entry's `seq`, and why the
/// folder could not be marked when it could not.
pub fn append(dir: &Path, model: &str, entry: &Entry) -> Result<(u64, Option<String>), String> {
    if !dir.is_dir() {
        return Err(format!("{} is not there", dir.display()));
    }
    // Two services may check one model: the one that adds an entry waits for the other, or the
    // later one would write over it. A disk that takes no locks is written all the same.
    let header = dir.join(HEADER_FILE);
    let one_at_a_time =
        (header.is_file().then(|| std::fs::File::open(header))).and_then(Result::ok);
    let _held = one_at_a_time.as_ref().map(std::fs::File::lock);
    still_holds(dir, model)?;
    let path = ledger_path(dir);
    if read_ledger(dir, model)?.is_none() {
        let new = Ledger::new(model).map_err(|e| e.to_string())?;
        new.create(&path).map_err(|e| e.to_string())?;
    }
    let l = Ledger::append(&path, model, entry).map_err(|e| e.to_string())?;
    let seq = l.entries.len() as u64;
    let marked = ledger::mark(dir, model, seq);
    Ok((seq, marked.err().map(|e| e.to_string())))
}

/// Where an entry was kept.
pub struct Kept {
    /// Its place in the model's ledger, and why the folder could not be marked when it could
    /// not; or why it is not in the ledger.
    pub ledger: Result<(u64, Option<String>), String>,
    /// Whether the service's register took it: `None` for an entry that opens no hold.
    pub register: Option<Result<(), String>>,
}

impl Kept {
    pub fn anywhere(&self) -> bool {
        self.ledger.is_ok() || matches!(self.register, Some(Ok(())))
    }
}

/// Keep an entry in the model's ledger, as [`append`] does, and a hold in the service's
/// register too.
pub fn record(dir: &Path, model: &str, holds: &Holds, entry: &Entry) -> Kept {
    let ledger = append(dir, model, entry);
    let register = entry.opens_hold().then(|| {
        let seq = ledger.as_ref().ok().map(|(seq, _)| *seq);
        holds.raise(Held {
            channels: holds.channels.clone(),
            ..held_by(dir, model, seq, entry)
        })
    });
    Kept { ledger, register }
}

/// A person went on past a ledger that cannot be used: put it aside under a name of its own, so
/// that the next entry starts a new one. Answers what was wrong with it, and where it is now
/// when there was a file. `None` when nothing is wrong with it by now.
pub fn set_aside(dir: &Path, model: &str) -> Result<Option<(String, Option<PathBuf>)>, String> {
    still_holds(dir, model)?;
    let Err(why) = read_ledger(dir, model) else {
        return Ok(None);
    };
    // The mark first: while it cannot be taken out, the ledger stays where it is.
    match std::fs::remove_file(dir.join(ledger::CHECKED_FILE)) {
        Err(e) if e.kind() != std::io::ErrorKind::NotFound => return Err(e.to_string()),
        _ => {}
    }
    let path = ledger_path(dir);
    let mut kept = None;
    if path.symlink_metadata().is_ok() {
        let to = free_name(&path);
        std::fs::rename(&path, &to).map_err(|e| e.to_string())?;
        kept = Some(to);
    }
    Ok(Some((why, kept)))
}

/// An action with no person and no words.
pub fn action(kind: ActionKind) -> Action {
    Action {
        kind,
        child_model: None,
        person: None,
        note: None,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn half_overlapped_hann_frames_are_worth_a_little_less_than_one_each() {
        let hann = frame_worth(Window::Hann, 0.5);
        assert!((hann - 0.947).abs() < 0.002, "{hann}");
        assert_eq!(frame_worth(Window::Boxcar, 0.0), 1.0);
        assert!(frame_worth(Window::Hann, 0.75) < 0.6);
    }

    /// The stored example loaded onto its own setup in `mode`, on a hardware station if asked:
    /// nothing but the station can then refuse it.
    fn loaded(mode: Mode, check_after: bool, station: &str) -> (LoadedModel, IdentityRecord) {
        let dir = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden/article_model");
        let m = ArticleModel::read(&dir).unwrap();
        let mut own = m.identity_record().unwrap();
        own.identity.setup.station.kind = station.into();
        let model = LoadedModel {
            request: LoadRequest {
                path: dir,
                content_hash: String::new(),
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
            },
            content_hash: String::new(),
            standing: standing(&own, &own, true).unwrap(),
            identity: own.clone(),
            test: own.clone(),
            gates: Gates::default(),
            level: 0,
            levels: 1,
            level_overall_db: 0.0,
            source: Source::Sim,
            made_by: MadeBy::StoredFromTest,
            holds: Holds::of(&std::env::temp_dir(), &m, Vec::new()),
            resonances: Vec::new(),
            outside: Value::Null,
            frf: MatrixStack::zeros(1, 1, 1),
            coherence: Vec::new(),
            gauge_coherence: Vec::new(),
            drive_vrms: Vec::new(),
            averages: 1.0,
            covered: Vec::new(),
            band: (0, 1),
            df_hz: 1.0,
            gauge_rows: Vec::new(),
            drive_rows: Vec::new(),
            left_out: Vec::new(),
            control_reference: None,
            history: Value::Null,
        };
        (model, own)
    }

    /// A model loaded while the station was the simulator is asked again when the run is
    /// armed, on the station it is armed on.
    #[test]
    fn a_model_that_would_be_played_is_refused_when_hardware_is_armed() {
        for (mode, after) in [
            (Mode::Step, false),
            (Mode::StartAtLevel, false),
            (Mode::Compare, true),
        ] {
            // Refused by the name that a load on that station has for it.
            for (made_by, source, reason) in [
                (MadeBy::StoredFromTest, Source::Sim, "model_simulated"),
                (MadeBy::Computed, Source::Sim, "model_computed"),
                (
                    MadeBy::StoredFromTest,
                    Source::Hardware,
                    "model_hardware_off",
                ),
            ] {
                let (m, sim) = loaded(mode, after, "sim");
                let made = |m| LoadedModel {
                    made_by,
                    source,
                    ..m
                };
                assert!(made(m).at_arm(sim, Vec::new()).is_ok(), "{mode:?}");
                let (m, hardware) = loaded(mode, after, "ni");
                let e = made(m).at_arm(hardware, Vec::new()).unwrap_err();
                let reason = match mode {
                    Mode::Compare => "model_hardware_off",
                    _ => reason,
                };
                assert_eq!(e.reason, Some(reason), "{mode:?}");
            }
        }
        let (m, hardware) = loaded(Mode::Compare, false, "ni");
        assert!(
            m.at_arm(hardware, Vec::new()).is_ok(),
            "compared, it drives nothing"
        );
    }

    #[test]
    fn entries_added_at_once_are_all_kept() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let l = Ledger::read(&golden.join("model_ledger.json")).unwrap();
        let base = std::env::temp_dir().join(format!("ledger-at-once-{}", std::process::id()));
        let dir = base.join("bracket");
        m.copy_to(&dir).unwrap();
        std::thread::scope(|s| {
            for _ in 0..8 {
                s.spawn(|| {
                    for _ in 0..5 {
                        append(&dir, m.content_hash(), &l.entries[0]).unwrap();
                    }
                });
            }
        });
        let kept = read_ledger(&dir, m.content_hash()).unwrap().unwrap();
        std::fs::remove_dir_all(&base).unwrap();
        assert_eq!(kept.entries.len(), 40);
    }

    #[test]
    fn no_ledger_is_begun_for_a_model_that_is_not_in_the_folder() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let l = Ledger::read(&golden.join("model_ledger.json")).unwrap();
        let base = std::env::temp_dir().join(format!("ledger-other-{}", std::process::id()));
        let dir = base.join("bracket");
        m.copy_to(&dir).unwrap();
        let gone = format!("sha256:{}", "1".repeat(64));
        let e = append(&dir, &gone, &l.entries[0]).unwrap_err();
        let begun = ledger_path(&dir).exists() || dir.join(ledger::CHECKED_FILE).exists();
        std::fs::remove_dir_all(&base).unwrap();
        assert!(e.contains("holds another model now"), "{e}");
        assert!(!begun);
    }

    #[test]
    fn a_ledger_is_beside_the_folder_and_never_in_it() {
        let p = ledger_path(Path::new("/data/models/bracket"));
        assert_eq!(p, Path::new("/data/models/bracket.ledger.json"));
    }

    #[cfg(unix)]
    #[test]
    fn a_link_to_a_folder_has_the_ledger_of_the_folder() {
        let dir = std::env::temp_dir().join(format!("ledger-link-{}", std::process::id()));
        std::fs::create_dir_all(dir.join("bracket")).unwrap();
        std::os::unix::fs::symlink(dir.join("bracket"), dir.join("link")).unwrap();
        let of = |name: &str| ledger_path(&dir.join(name));
        assert_eq!(of("link"), of("bracket"));
        assert!(of("link").ends_with("bracket.ledger.json"));
        std::fs::remove_dir_all(&dir).unwrap();
    }

    #[test]
    fn an_identity_is_read_by_its_own_members_only() {
        let read = |v: Value, article: &str| Stated::parse(v.as_object().unwrap(), article);
        let s = read(
            json!({"identity": {"design": {"name": " Bracket "}, "unit": {"serial": ""},
                            "mounting": {"torque": " "}}}),
            "",
        )
        .unwrap();
        assert_eq!(s.design.name, "Bracket");
        assert_eq!((s.unit, s.declared), (None, None), "blank is not stated");
        assert_eq!(read(json!({}), "Panel").unwrap().design.name, "Panel");
        for (v, param) in [
            (json!({}), "identity.design.name"),
            (
                json!({"identity": {"desing": {}}}),
                "params.identity.desing",
            ),
            (
                json!({"identity": {"design": {"name": "Bracket"}, "amplifier_gains":
                    [{"channel": 3, "setting": "2"}, {"channel": 3, "setting": "10"}]}}),
                "identity.amplifier_gains",
            ),
            (
                json!({"identity": {"design": {"name": "B"}, "fixture": {}}}),
                "identity.fixture.name",
            ),
            (
                json!({"identity": {"design": {"name": "B"}, "amplifier_gains": [3]}}),
                "identity.amplifier_gains",
            ),
        ] {
            let e = read(v, "").unwrap_err();
            assert_eq!(e.detail.unwrap()["param"], param);
        }
    }
}
