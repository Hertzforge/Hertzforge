//! Stored article models in MIMO Random (`docs/article-model.md`): writing one from
//! the identification a run measured, reading one onto a test's channels and lines,
//! and judging whether it still describes the test article.
//!
//! Nothing here drives. The run thread (`super::adapter`) plays the check burst and
//! holds the model; this file only works out what may be used and what it says.

use super::holds::{by_finder, free_name, Before, Holds};
use super::setup::{ControlSpace, MimoSetup, RealMatrix, Reference};
use crate::protocol::{ErrorCode, MethodError};
use crate::stored_model::{
    incomplete, no_place, not_written, overall_db, row_of, with_places, Signed,
};
use hertzforge_article_model::check::GaugeReading;
use hertzforge_article_model::compare::{IdentityComparison, Item, Outcome, RowName};
use hertzforge_article_model::header::*;
use hertzforge_article_model::hold::NO_LEDGER;
use hertzforge_article_model::holds::{Answer, Held, Use};
use hertzforge_article_model::ledger::{
    self, Action, ActionKind, Checked, Entry, Judgment, Ledger, Marked, SetupState, Verdict,
};
use hertzforge_article_model::{
    compare, ArticleModel, Blocks, IdentityRecord, ModelError, C64, HEADER_FILE,
};
use hertzforge_channel_table::ChannelTable;
use hertzforge_mimo_random::service::CheckBurst;
use hertzforge_mimo_random::{IdentificationSet, ReferenceSpec};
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

fn band_rms(power: impl Iterator<Item = f64>, df: f64) -> f64 {
    (power.map(|p| p.max(0.0)).sum::<f64>() * df).sqrt()
}

/// Each controlled quantity's rms over the band at full level.
pub fn reference_rms(r: &ReferenceSpec) -> Vec<f64> {
    (0..r.sdm.n())
        .map(|i| band_rms((r.band.0..r.band.1).map(|l| r.sdm.get(l, i, i).re), r.df_hz))
        .collect()
}

// ---- store ---------------------------------------------------------------------------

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

/// The spectral matrices a model is stored from, over the whole grid.
pub struct Found<'a> {
    pub g_cc: &'a HermitianStack,
    pub g_rd: &'a MatrixStack,
    pub g_dd: &'a HermitianStack,
    /// The controls with the drives off, when it was measured with them.
    pub noise: Option<&'a HermitianStack>,
    pub frames: usize,
    pub lag_frames: usize,
}

impl<'a> From<&'a IdentificationSet> for Found<'a> {
    fn from(set: &'a IdentificationSet) -> Found<'a> {
        Found {
            g_cc: &set.g_cc,
            g_rd: &set.g_rd,
            g_dd: &set.g_dd,
            noise: Some(&set.noise),
            frames: set.frames,
            lag_frames: set.lag_frames,
        }
    }
}

impl<'a> From<&'a CheckBurst> for Found<'a> {
    fn from(b: &'a CheckBurst) -> Found<'a> {
        let e = &b.estimate;
        Found {
            g_cc: &e.g_cc,
            g_rd: &e.g_rd,
            g_dd: &e.g_dd,
            noise: None,
            frames: e.frames,
            lag_frames: b.lag_frames,
        }
    }
}

/// Write what the run `run` measured in the new folder `dir`: its identification as a model
/// of its own, or its check after the test as a refresh of the model `refreshes`.
pub fn store(
    dir: &Path,
    setup: &MimoSetup,
    run: &ArmedRun,
    set: Found<'_>,
    reference: &ReferenceSpec,
    stated: &Stated,
    refreshes: Option<&str>,
) -> Result<ArticleModel, MethodError> {
    let mut blocks = Blocks::new();
    let station = run.station.clone().map_err(incomplete)?;
    let identity =
        identity_of(setup, &run.table, station, stated, &mut blocks).map_err(incomplete)?;
    if let Some(words) = no_place(&identity.identity.setup.channels) {
        return Err(incomplete(words));
    }
    let (band, df) = (reference.band, reference.df_hz);
    let (g_cc, g_dd) = (band_of(set.g_cc, band), band_of(set.g_dd, band));
    let noise = (set.noise.map(|n| band_of(n, band)))
        .filter(|n| n.data().iter().any(|v| v.norm_sqr() > 0.0));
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
        noise: match &noise {
            Some(n) => Some(blocks.hermitian(n).map_err(model_error)?),
            None => None,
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
            made_by: match refreshes {
                Some(_) => MadeBy::Refreshed,
                None => MadeBy::StoredFromTest,
            },
            measured: Time {
                unix: run.armed_unix,
                utc_offset_s: run.utc_offset_s,
            },
            run: Some(Run {
                folder: run.folder.clone(),
                ..run.ledger_run()
            }),
            software: run.software.clone(),
            parent_model: refreshes.map(str::to_owned),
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
        climb: None,
    };
    hertzforge_article_model::write(dir, header, blocks).map_err(not_written)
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
    "operator",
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
    let in_model = c.only_in_model.iter();
    let in_test = c.only_in_other.iter();
    let mut unmatched = in_model
        .map(|r| format!("the model's {} has no match in this test", named(r)))
        .chain(in_test.map(|r| format!("this test's {} has no match in the model", named(r))));
    // What to do is said once.
    unusable.extend(unmatched.next().map(|first| with_places(first, &c)));
    unusable.extend(unmatched);
    for r in &c.rows {
        for i in r.items.iter().filter(differs) {
            if i.name == "units" || i.name == "polarity" {
                unusable.push(format!("{} differs in {}", named(&r.other), shown(i)));
            }
        }
    }
    // What a gauge that is not controlled on is for is the test's, not the setup's: a Model Finder
    // run's limit gauge is a monitor in a test's channel table, and nobody has touched it. It is
    // still named among the differences.
    let watched = |s: &Option<String>| matches!(s.as_deref(), Some("limit" | "monitor"));
    let only_watched = |i: &Item| i.name == "role" && watched(&i.model) && watched(&i.other);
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
            .filter(|(part, i)| *part != "unit" && other(i) && !only_watched(i))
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
pub(crate) fn left_open(open: &[Held], problem: Option<&str>) -> Vec<HoldReason> {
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
        let why = own_reason(h);
        if by_finder(&h.entry) {
            return format!(
                "the Model Finder run {} on {unit} was held because {why}",
                h.run_uid()
            );
        }
        format!(
            "a check on {unit} of the model in {} held its run {} because {why}",
            h.folder,
            h.run_uid()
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
    pub fn answered(
        &mut self,
        by: &Signed,
        reason: &str,
        run_uid: &str,
    ) -> Result<(), MethodError> {
        let from = self.set.clone().unwrap_or_default();
        let answer = answer(&from, &by.to_string(), reason, run_uid);
        let before = self.holds.close(Vec::new(), answer)?;
        self.waiting = false;
        self.acknowledged = Some(json!({
            "by": by.name, "seat": by.seat, "at_unix": by.at_unix, "reason": reason,
            "closes": closes_json(&self.open), "recorded_in": before.paths()}));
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

/// The holds an acknowledgment closed, by name.
pub fn closes_json(closed: &[Held]) -> Value {
    let named = |h: &Held| json!({"seq": h.seq, "run_uid": h.run_uid(), "folder": h.folder});
    closed.iter().map(named).collect()
}

/// Why a check held by its own reading, without what it carried from earlier ones in turn.
pub(crate) fn own_reason(held: &Held) -> &str {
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
        let judgment = e.judgment();
        let alarms = judgment.alarms();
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
            "decided": judgment.decided(),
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

/// The hold that no person has answered, as the wire has it: the entry, why it held, the run
/// it held and the folder that run had the model from.
pub fn open_hold_json(h: &Held) -> Value {
    let mut v = entry_json(&h.entry);
    v["seq"] = json!(h.seq);
    v["why"] = json!(h.entry.action.note.as_ref().map(|_| own_reason(h)));
    v["run_uid"] = json!(h.run_uid());
    v["test"] = json!(h.entry.run.test);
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
        "decided": e.judgment().decided(),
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
    beside(dir, ".ledger.json")
}

/// The file beside a model's folder with the folder's name and `ending`.
fn beside(dir: &Path, ending: &str) -> PathBuf {
    let dir = real_folder(dir);
    let mut name = dir
        .file_name()
        .map(|n| n.to_os_string())
        .unwrap_or_else(|| "model".into());
    name.push(ending);
    dir.with_file_name(name)
}

/// Wait until no other service adds to the ledger beside the folder, and keep them out until
/// the file is dropped. The lock is a file of its own, `<folder>.ledger.lock`: Windows lets
/// nobody read a file that is locked, the program that locked it through another handle
/// included. `None` where no file can be made or locked: the ledger is written all the same.
/// A service that hangs on to it is not waited for longer than two seconds, since a run's
/// thread asks and a stop is answered after it.
fn one_at_a_time(dir: &Path) -> Result<Option<std::fs::File>, String> {
    let mut open = std::fs::File::options();
    let open = open.create(true).truncate(false).write(true);
    let Ok(file) = open.open(beside(dir, ".ledger.lock")) else {
        return Ok(None);
    };
    for _ in 0..200 {
        match file.try_lock() {
            Ok(()) => return Ok(Some(file)),
            Err(std::fs::TryLockError::WouldBlock) => {
                std::thread::sleep(std::time::Duration::from_millis(10));
            }
            Err(_) => return Ok(None),
        }
    }
    Err("another service is using it".into())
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
/// beside it, and the mark in it, are that model's. A header that is there and cannot be read
/// may be another model's too. A folder with no header has no other model.
fn still_holds(dir: &Path, model: &str) -> Result<(), String> {
    let unknown = |e: String| {
        format!(
            "the model in {} cannot be read now, so whether its ledger is this model's is not \
             known: {e}",
            dir.display()
        )
    };
    let text = match std::fs::read_to_string(dir.join(HEADER_FILE)) {
        Ok(text) => text,
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(()),
        Err(e) => return Err(unknown(e.to_string())),
    };
    match hertzforge_article_model::content_hash(&text) {
        Ok(now) if now == model => Ok(()),
        Ok(now) => Err(format!(
            "{} holds another model now, {now}, so its ledger is not this model's",
            dir.display()
        )),
        Err(e) => Err(unknown(e.to_string())),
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
/// mark. A ledger that cannot be used is left as it is; `anew`: it was put aside
/// ([`set_aside`]), and the entry begins the one after it. Answers the entry's `seq`, and why
/// the folder could not be marked when it could not.
pub fn append(
    dir: &Path,
    model: &str,
    entry: &Entry,
    anew: bool,
) -> Result<(u64, Option<String>), String> {
    if !dir.is_dir() {
        return Err(format!("{} is not there", dir.display()));
    }
    // Two services may check one model: the one that adds an entry waits for the other, or the
    // later one would write over it.
    let _alone = one_at_a_time(dir)?;
    still_holds(dir, model)?;
    let path = ledger_path(dir);
    let begins = anew && path.symlink_metadata().is_err();
    if begins || read_ledger(dir, model)?.is_none() {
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
/// register too. The register comes first and waits for nothing else, so whatever becomes of
/// the ledger or of the run, the hold is there; it is then told the entry's place.
pub fn record(dir: &Path, model: &str, holds: &Holds, entry: &Entry, anew: bool) -> Kept {
    let register = entry.opens_hold().then(|| {
        holds.raise(Held {
            channels: holds.channels.clone(),
            ..held_by(dir, model, None, entry)
        })
    });
    let ledger = append(dir, model, entry, anew);
    if let (Some(_), Ok((seq, _))) = (&register, &ledger) {
        holds.placed(&entry.run.run_uid, *seq);
    }
    Kept { ledger, register }
}

/// A person went on past a ledger that cannot be used: put it aside under a name of its own, so
/// that the next entry starts a new one ([`append`], `anew`). The folder's mark says until then
/// that the model was checked, so wherever this ends early the next run waits for a person.
/// Answers what was wrong with the ledger, and where it is now when there was a file. `None`
/// when nothing is wrong with it by now.
pub fn set_aside(dir: &Path, model: &str) -> Result<Option<(String, Option<PathBuf>)>, String> {
    still_holds(dir, model)?;
    let Err(why) = read_ledger(dir, model) else {
        return Ok(None);
    };
    // The mark first: while it cannot be written, the ledger stays where it is. One that is
    // damaged says enough as it is.
    let entries = match ledger::marked(dir, model) {
        Marked::Never => Some(1),
        Marked::Entries(n) => Some(n.max(1)),
        Marked::Unknown(_) => None,
    };
    if let Some(n) = entries {
        ledger::mark(dir, model, n).map_err(|e| e.to_string())?;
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
                        append(&dir, m.content_hash(), &l.entries[0], false).unwrap();
                    }
                });
            }
        });
        let kept = read_ledger(&dir, m.content_hash()).unwrap().unwrap();
        std::fs::remove_dir_all(&base).unwrap();
        assert_eq!(kept.entries.len(), 40);
    }

    /// Between putting the old ledger aside and the first entry of the new one the service may
    /// go down. The model must not look as if it had never been checked then.
    /// Mutation: take the mark out in `set_aside`, as it was.
    #[test]
    fn a_ledger_put_aside_is_missed_until_the_new_one_has_its_entry() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let l = Ledger::read(&golden.join("model_ledger.json")).unwrap();
        let base = std::env::temp_dir().join(format!("ledger-aside-{}", std::process::id()));
        let hash = m.content_hash();
        for (name, mark) in [
            ("counted", Some(3)),
            ("never-marked", None),
            ("damaged", Some(0)),
        ] {
            let dir = base.join(name);
            m.copy_to(&dir).unwrap();
            std::fs::write(ledger_path(&dir), "{").unwrap();
            match mark {
                Some(0) => std::fs::write(dir.join(ledger::CHECKED_FILE), "{").unwrap(),
                Some(n) => ledger::mark(&dir, hash, n).unwrap(),
                None => {}
            }
            let (_, kept) = set_aside(&dir, hash).unwrap().expect("it cannot be used");
            assert!(kept.expect("there was a file").is_file(), "{name}");
            assert!(!ledger_path(&dir).exists(), "{name}");
            // The service goes down here, and the next run looks.
            let next = read_ledger(&dir, hash);
            assert!(next.is_err(), "{name}: the fact is lost: {next:?}");
            let e = append(&dir, hash, &l.entries[0], false).unwrap_err();
            assert!(e.contains("checked before"), "{name}: {e}");
            // The word of the person who went on begins the new one.
            let wrote = append(&dir, hash, &l.entries[0], true).unwrap();
            assert_eq!(wrote, (1, None), "{name}");
            let now = read_ledger(&dir, hash).unwrap().unwrap();
            assert_eq!(now.entries.len(), 1, "{name}");
            assert_eq!(ledger::marked(&dir, hash), Marked::Entries(1), "{name}");
        }
        std::fs::remove_dir_all(&base).unwrap();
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
        let e = append(&dir, &gone, &l.entries[0], false).unwrap_err();
        let begun = ledger_path(&dir).exists() || dir.join(ledger::CHECKED_FILE).exists();
        std::fs::remove_dir_all(&base).unwrap();
        assert!(e.contains("holds another model now"), "{e}");
        assert!(!begun);
    }

    #[test]
    fn a_limit_gauge_that_is_a_monitor_here_is_the_same_setup() {
        use hertzforge_article_model::header::Role;
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let of = m.identity_record().unwrap();
        let as_role = |from: Role, to: Role, untouched: bool| {
            let mut test = of.clone();
            let rows = &mut test.identity.setup.channels;
            rows.iter_mut().find(|r| r.role == from).unwrap().role = to;
            standing(&of, &test, untouched).unwrap()
        };
        for (from, to) in [(Role::Limit, Role::Monitor), (Role::Monitor, Role::Limit)] {
            let s = as_role(from, to, true);
            assert_eq!(s.state, SetupState::Same, "{:?}", s.not_same);
            let said = comparison_json(&s);
            assert_eq!(said["differences"][0]["name"], "role", "{said}");
            // It takes no one's word for the setup, and a control is another matter.
            assert_eq!(as_role(from, to, false).state, SetupState::Remounted);
            let control = as_role(from, Role::Control, true);
            assert_eq!(control.state, SetupState::Remounted);
            assert_eq!(control.not_same.len(), 1, "{:?}", control.not_same);
        }
    }

    #[test]
    fn a_channel_with_no_place_is_said_with_what_to_do() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let of = m.identity_record().unwrap();
        let mut bare = of.clone();
        for r in &mut bare.identity.setup.channels {
            r.node = None;
            r.direction = None;
        }
        let said = |model: &IdentityRecord, test: &IdentityRecord| {
            let s = standing(model, test, true).unwrap();
            let told = s
                .unusable
                .iter()
                .filter(|u| u.contains("a node and a direction"));
            assert_eq!(told.count(), 1, "{:?}", s.unusable);
            s.unusable[0].clone()
        };
        let model = said(&bare, &of);
        assert!(model.contains("measure the model again"), "{model}");
        let test = said(&of, &bare);
        assert!(test.contains("give each channel of this test"), "{test}");
        // A gauge that was moved has a place, and is told apart from one with none.
        let mut moved = of.clone();
        moved.identity.setup.channels[0].node = Some(9999);
        let s = standing(&of, &moved, true).unwrap();
        assert!(
            !s.unusable[0].contains("a node and a direction"),
            "{:?}",
            s.unusable
        );
    }

    #[test]
    fn a_model_is_read_while_its_ledger_is_written() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let base = std::env::temp_dir().join(format!("ledger-lock-{}", std::process::id()));
        let dir = base.join("bracket");
        m.copy_to(&dir).unwrap();
        let alone = one_at_a_time(&dir).unwrap().expect("a lock");
        let read = ArticleModel::read(&dir).map(|m| m.content_hash().to_owned());
        let ledger = read_ledger(&dir, m.content_hash());
        let same = still_holds(&dir, m.content_hash());
        let kept = std::fs::File::open(beside(&dir, ".ledger.lock")).unwrap();
        let taken = matches!(kept.try_lock(), Err(std::fs::TryLockError::WouldBlock));
        // One that hangs on to it keeps the entry out, and no run waiting.
        let not_now = one_at_a_time(&dir).map(|_| ()).unwrap_err();
        drop((alone, kept));
        std::fs::remove_dir_all(&base).unwrap();
        assert_eq!(read.unwrap(), m.content_hash());
        assert_eq!(ledger, Ok(None));
        assert_eq!(same, Ok(()));
        assert!(taken, "another service would not have waited");
        assert!(not_now.contains("another service"), "{not_now}");
    }

    #[test]
    fn no_ledger_is_begun_beside_a_model_that_cannot_be_read() {
        let golden = Path::new(env!("CARGO_MANIFEST_DIR")).join("../../schema/golden");
        let m = ArticleModel::read(&golden.join("article_model")).unwrap();
        let l = Ledger::read(&golden.join("model_ledger.json")).unwrap();
        let base = std::env::temp_dir().join(format!("ledger-unread-{}", std::process::id()));
        let dir = base.join("bracket");
        m.copy_to(&dir).unwrap();
        // Not a header, and not a file that can be read as text.
        let tried = [&b"{"[..], b"\xff"].map(|header| {
            std::fs::write(dir.join(HEADER_FILE), header).unwrap();
            let e = append(&dir, m.content_hash(), &l.entries[0], false).unwrap_err();
            (e, set_aside(&dir, m.content_hash()).unwrap_err())
        });
        let begun = ledger_path(&dir).exists() || dir.join(ledger::CHECKED_FILE).exists();
        std::fs::remove_dir_all(&base).unwrap();
        for (e, aside) in tried {
            assert!(e.contains("cannot be read now"), "{e}");
            assert!(aside.contains("cannot be read now"), "{aside}");
        }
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
