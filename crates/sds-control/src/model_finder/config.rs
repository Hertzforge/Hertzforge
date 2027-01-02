//! A Model Finder configuration on the wire (schema/PROTOCOL.md, "Model Finder
//! Configuration"): its shape, its checks, and the engine's setup made from it.
//!
//! The channels, the references, the law and the grid are MIMO Random's and are read by
//! its own parser ([`crate::mimo::setup::parse`]), one setup per test of the series, so
//! one rule holds in both. What a person alone may change, the ceiling over 75 percent
//! and the protections, is not in the configuration: it comes in as [`Overrides`].

use super::ceiling::Typed;
use crate::mimo::adapter::{config_of, params_of, reference_on_grid};
use crate::mimo::model::Stated;
use crate::mimo::saved_settings;
use crate::mimo::setup::{self, LawInfo, MimoSetup, Reference, SetupContext};
use crate::protocol::{num, MethodError};
use crate::shock::config::Obj;
use crate::table::{At, Item, Report};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_model_finder::config::{DEFAULT_GAUGE_DROP_DB, DEFAULT_LADDER_DB, GAUGE_DROP_DB};
use hertzforge_model_finder::{BurstLaw, FinderConfig, Plan, ProtectionSet, SeriesReference};
use hertzforge_random::LoopConfig;
use hertzforge_random_laws::LawChoice;
use serde_json::{json, Map, Value};

/// The highest ceiling a configuration may ask for, percent of the highest test in
/// amplitude. A person raises it further with `model_finder.set_ceiling`.
pub const CEILING_PERCENT: f64 = 75.0;
/// A model's file refuses a number of 2^53 or more in size.
const LARGEST: f64 = 9_007_199_254_740_992.0;
/// The controlled stop's longest ramp, seconds. The engine holds it inside one frame.
pub const STOP_RAMP_S: f64 = 1.0;
/// The per-line pseudo-inverse drops singular values under this share of the largest.
const PINV_RCOND: f64 = 0.01;
/// The fewest frames of a survey.
const SURVEY_FRAMES: usize = 39;

/// Who changed a person's setting, why and when.
#[derive(Debug, Clone, PartialEq)]
pub struct Change {
    pub by: String,
    pub reason: String,
    pub at_unix: f64,
}

impl Change {
    pub fn to_json(&self) -> Value {
        json!({"by": self.by, "reason": self.reason, "at_unix": num(self.at_unix)})
    }
}

/// The three protections, by their protocol name.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Protection {
    MeasuredLimit,
    WidenedDips,
    NeighborBound,
}

impl Protection {
    pub const ALL: [Protection; 3] = [
        Protection::MeasuredLimit,
        Protection::WidenedDips,
        Protection::NeighborBound,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Protection::MeasuredLimit => "measured_limit",
            Protection::WidenedDips => "widened_dips",
            Protection::NeighborBound => "neighbor_bound",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Protection::MeasuredLimit => "Limit on the Measured Response",
            Protection::WidenedDips => "Widened Dips",
            Protection::NeighborBound => "Bound Against Neighboring Lines",
        }
    }

    pub fn from_name(name: &str) -> Option<Protection> {
        Self::ALL.into_iter().find(|p| p.name() == name)
    }
}

/// What a person changed on a configured run. A new configuration starts with none.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Overrides {
    pub ceiling: Option<(f64, Change)>,
    /// The ceiling as a person typed it for this article, when they gave their name to it.
    pub typed: Option<Typed>,
    /// In the order of [`Protection::ALL`]: whether it is on, and who said so.
    pub protections: [Option<(bool, Change)>; 3],
}

impl Overrides {
    pub fn on(&self, p: Protection) -> bool {
        self.protections[p as usize]
            .as_ref()
            .is_none_or(|(on, _)| *on)
    }

    pub fn change(&self, p: Protection) -> Option<&Change> {
        self.protections[p as usize].as_ref().map(|(_, c)| c)
    }

    /// The protections in force.
    fn set(&self) -> ProtectionSet {
        let d = ProtectionSet::default();
        ProtectionSet {
            measured_limit: d
                .measured_limit
                .filter(|_| self.on(Protection::MeasuredLimit)),
            widened_dips: d.widened_dips.filter(|_| self.on(Protection::WidenedDips)),
            neighbor_bound: d
                .neighbor_bound
                .filter(|_| self.on(Protection::NeighborBound)),
        }
    }
}

/// `protections` as the state and the record say it.
pub fn protections_json(o: &Overrides) -> Value {
    let d = ProtectionSet::default();
    let mut out = Map::new();
    for p in Protection::ALL {
        let settings = match p {
            Protection::MeasuredLimit => d.measured_limit.map_or(Value::Null, |m| {
                json!({"cut_db": num(m.cut_db), "hold_db": num(m.hold_db),
                       "early_db": num(m.early_db), "false_cut_percent": num(100.0 * m.false_cut),
                       "move_shift_percent": num(100.0 * m.move_shift), "move_db": num(m.move_db),
                       "quick_db": m.quick_db.map(num), "frame_db": m.frame_db.map(num)})
            }),
            Protection::WidenedDips => d.widened_dips.map_or(
                Value::Null,
                |w| json!({"shift_percent": num(100.0 * w.shift), "slack_db": num(w.slack_db)}),
            ),
            Protection::NeighborBound => d.neighbor_bound.map_or(
                Value::Null,
                |n| json!({"octaves": num(n.octaves), "over_db": num(n.over_db)}),
            ),
        };
        out.insert(
            p.name().into(),
            json!({"on": o.on(p), "label": p.label(), "settings": settings,
                   "changed": o.change(p).map(Change::to_json)}),
        );
    }
    Value::Object(out)
}

fn bad(path: &str, message: impl Into<String>) -> MethodError {
    MethodError::bad_params(path, message)
}

/// `bad_params` for the first member `o` has and the configuration does not.
fn only(o: &Obj<'_>, keys: &[&str]) -> Result<(), MethodError> {
    match o.m.keys().find(|k| !keys.contains(&k.as_str())) {
        None => Ok(()),
        Some(k) => Err(bad(
            &o.at(k),
            format!(
                "\"{}\" is not a field of the configuration; {} takes {}",
                o.at(k),
                o.path,
                keys.join(", ")
            ),
        )),
    }
}

/// The levels as asked for.
#[derive(Debug, Clone, PartialEq)]
pub struct Levels {
    pub ceiling_percent: f64,
    pub ladder_db: Vec<f64>,
    pub burst_frames: usize,
    pub growth_cap_db: f64,
    pub gauge_drop_db: f64,
    pub exposure_budget_s: Option<f64>,
}

/// A configuration read: every default filled in and every channel and reference
/// checked by MIMO Random's rules.
#[derive(Debug, Clone)]
pub struct WireFinder {
    pub title: String,
    /// Each test of the series by name, as a MIMO Random setup.
    pub series: Vec<(String, MimoSetup)>,
    pub levels: Levels,
    /// None: the per-line pseudo-inverse.
    pub law: Option<(String, Map<String, Value>)>,
    pub stated: Stated,
    pub seed: Option<u64>,
    pub raw: Value,
}

impl WireFinder {
    /// The setup whose channels, grid and words are the run's.
    pub fn first(&self) -> &MimoSetup {
        &self.series[0].1
    }

    /// The gauges with a response limit.
    pub fn limits(&self) -> Vec<u32> {
        self.first().limits.iter().map(|l| l.channel).collect()
    }
}

/// The place in this configuration of a place in the `k`th test's MIMO Random setup.
fn place(path: &str, k: usize) -> String {
    match path.strip_prefix("setup") {
        Some(rest) if rest.starts_with(".reference") => format!("config.series[{k}]{rest}"),
        Some(rest) => format!("config{rest}"),
        None => path.to_owned(),
    }
}

/// `e` of the `k`th test's setup, named by its place in this configuration.
fn placed(mut e: MethodError, k: usize) -> MethodError {
    if let Some(d) = e.detail.as_mut() {
        if let Some(p) = d.get("param").and_then(Value::as_str) {
            let p = place(p, k);
            d["param"] = Value::from(p);
        }
    }
    e.message = e
        .message
        .replace("setup.reference", &format!("config.series[{k}].reference"))
        .replace("setup.", "config.");
    e
}

/// Read `config`: its shape (`bad_params` naming the field) and what MIMO Random's
/// rules find in its channels and references.
pub fn parse(
    config: &Value,
    table: &ChannelTable,
    kind: &str,
    law_of: &dyn Fn(&str) -> Option<LawInfo>,
) -> Result<(WireFinder, Report), MethodError> {
    let (config, renamed) =
        saved_settings::read(config, "/law", "law_param_unknown", "config.law.params");
    let config = &*config;
    let c = Obj::of(config, "config")?;
    only(
        &c,
        &[
            "title",
            "operator",
            "article",
            "notes",
            "specification",
            "channels",
            "estimation",
            "series",
            "law",
            "levels",
            "identity",
            "seed",
            "record",
        ],
    )?;
    let title = c
        .opt_str("title")?
        .map(str::trim)
        .filter(|t| !t.is_empty())
        .ok_or_else(|| bad("config.title", "A Model Finder run has a title."))?
        .to_owned();
    let ch = c.obj("channels")?;
    only(&ch, &["controls", "drives", "limits", "article_mass_lb"])?;
    for (list, takes) in [
        ("controls", &["channel"][..]),
        ("limits", &["channel", "ceiling"][..]),
    ] {
        for (i, v) in ch.array(list)?.into_iter().flatten().enumerate() {
            only(&Obj::of(v, &format!("config.channels.{list}[{i}]"))?, takes)?;
        }
    }
    let est = c.obj("estimation")?;
    only(&est, &["fs_hz", "n_pts"])?;
    est.require("fs_hz")?;
    est.require("n_pts")?;
    let law = match c.opt_obj("law")? {
        None => None,
        Some(l) => {
            only(&l, &["id", "params"])?;
            let id = l
                .opt_str("id")?
                .ok_or_else(|| bad("config.law.id", "A law is named by its id."))?;
            let params = l.opt_obj("params")?.map(|p| p.m.clone());
            Some((id.to_owned(), params.unwrap_or_default()))
        }
    };

    let list = c
        .array("series")?
        .filter(|l| !l.is_empty())
        .ok_or_else(|| {
            bad(
                "config.series",
                "Give at least one test of the series: the bursts are shaped to it.",
            )
        })?;
    let mut report = Report::default();
    report.warnings.extend(renamed);
    let mut series: Vec<(String, MimoSetup)> = Vec::with_capacity(list.len());
    for (k, item) in list.iter().enumerate() {
        let s = Obj::of(item, &format!("config.series[{k}]"))?;
        only(&s, &["name", "reference"])?;
        let name = s
            .opt_str("name")?
            .map(str::trim)
            .filter(|n| !n.is_empty())
            .ok_or_else(|| bad(&s.at("name"), "Each test of the series has a name."))?;
        if series.iter().any(|(n, _)| n == name) {
            report.errors.push(Item::field(
                "config_invalid",
                s.at("name"),
                format!("Two tests of the series are named \"{name}\"; name each once."),
            ));
        }
        let mut m = Map::new();
        for key in [
            "title",
            "operator",
            "article",
            "notes",
            "specification",
            "channels",
            "estimation",
            "law",
            "record",
        ] {
            if let Some(v) = c.m.get(key) {
                m.insert(key.into(), v.clone());
            }
        }
        m.insert("reference".into(), s.require("reference")?.clone());
        // A Model Finder run has no schedule of its own there; MIMO Random's is read.
        m.insert(
            "schedule".into(),
            json!({"mode": "auto", "levels": [{"db": 0.0}]}),
        );
        let ctx = SetupContext {
            table,
            selected_kind: kind,
            law: law_of,
        };
        let (setup, found) = setup::parse(&Value::Object(m), &ctx).map_err(|e| placed(e, k))?;
        for (from, to) in [
            (found.errors, &mut report.errors),
            (found.warnings, &mut report.warnings),
        ] {
            for mut i in from {
                let field = match &i.at {
                    At::Field(f) => f.clone(),
                    _ => String::new(),
                };
                // Without a law of its own a run takes the pseudo-inverse, and MIMO
                // Random's default law is not its concern.
                if law.is_none() && field.starts_with("setup.law") {
                    continue;
                }
                if let At::Field(f) = &mut i.at {
                    *f = place(f, k);
                }
                // The channels and the grid are read once for each test.
                if !to.contains(&i) {
                    to.push(i);
                }
            }
        }
        series.push((name.to_owned(), setup));
    }

    let levels = levels(&c, &mut report)?;
    // The seed is kept as text; every other number goes into the model's file as it is.
    for (key, v) in c.m.iter().filter(|(k, _)| *k != "seed") {
        too_large(v, &format!("config.{key}"), &mut report);
    }
    let article = series[0].1.record.article.clone();
    let mut id = Map::new();
    if let Some(v) = c.m.get("identity") {
        id.insert("identity".into(), v.clone());
    }
    let stated = match Stated::parse(&id, &article) {
        Ok(s) => s,
        Err(e) => {
            return Err(MethodError {
                message: e.message.replace("identity.", "config.identity."),
                detail: e.detail.map(|mut d| {
                    if let Some(p) = d.get("param").and_then(Value::as_str) {
                        let p = format!("config.{p}");
                        d["param"] = Value::from(p);
                    }
                    d
                }),
                ..e
            })
        }
    };
    let w = WireFinder {
        title,
        series,
        levels,
        law,
        stated,
        seed: c.opt_count("seed")?,
        raw: config.clone(),
    };
    Ok((w, report))
}

/// Name the numbers a model's file does not take. A run with one would climb to its end
/// and store nothing.
fn too_large(v: &Value, at: &str, report: &mut Report) {
    match v {
        Value::Number(n) if n.as_f64().is_some_and(|x| x.abs() >= LARGEST) => {
            report.errors.push(Item::field(
                "out_of_range",
                at,
                format!("\"{at}\" is {n}; a number is under {LARGEST} in size."),
            ));
        }
        Value::Array(list) => {
            for (i, x) in list.iter().enumerate() {
                too_large(x, &format!("{at}[{i}]"), report);
            }
        }
        Value::Object(m) => {
            for (k, x) in m {
                too_large(x, &format!("{at}.{k}"), report);
            }
        }
        _ => {}
    }
}

fn levels(c: &Obj<'_>, report: &mut Report) -> Result<Levels, MethodError> {
    let empty = Map::new();
    let l = c.opt_obj("levels")?.unwrap_or(Obj {
        m: &empty,
        path: "config.levels".into(),
    });
    only(
        &l,
        &[
            "ceiling_percent",
            "ladder_db",
            "burst_frames",
            "growth_cap_db",
            "gauge_drop_db",
            "limit_gauge_drop_db",
            "exposure_budget_s",
        ],
    )?;
    let ceiling_percent = l.f64_or("ceiling_percent", CEILING_PERCENT)?;
    if ceiling_percent > CEILING_PERCENT {
        report.errors.push(Item::field(
            "ceiling_needs_person",
            l.at("ceiling_percent"),
            format!(
                "A configuration's ceiling is at most {CEILING_PERCENT} percent of the highest \
                 test. A person raises it with model_finder.set_ceiling, with a reason."
            ),
        ));
    } else if ceiling_percent <= 0.0 {
        report.errors.push(Item::field(
            "out_of_range",
            l.at("ceiling_percent"),
            "The ceiling is above 0 percent.",
        ));
    }
    let ladder_db = match l.array("ladder_db")? {
        None => DEFAULT_LADDER_DB.to_vec(),
        Some(a) => a
            .iter()
            .map(|v| {
                v.as_f64()
                    .ok_or_else(|| bad(&l.at("ladder_db"), "Each level is a number, dB."))
            })
            .collect::<Result<_, _>>()?,
    };
    if ladder_db.is_empty()
        || ladder_db.iter().any(|x| !(-60.0..=0.0).contains(x))
        || ladder_db.windows(2).any(|w| w[0] >= w[1])
    {
        report.errors.push(Item::field(
            "out_of_range",
            l.at("ladder_db"),
            "The levels rise, from -60 dB at the lowest to 0 dB, the ceiling, at the highest.",
        ));
    }
    let burst_frames = l.opt_count("burst_frames")?.unwrap_or(32) as usize;
    if !(8..=1024).contains(&burst_frames) {
        report.errors.push(Item::field(
            "out_of_range",
            l.at("burst_frames"),
            "A burst averages 8 to 1024 frames.",
        ));
    }
    let growth_cap_db = l.f64_or("growth_cap_db", 3.0)?;
    if !(0.0..=20.0).contains(&growth_cap_db) {
        report.errors.push(Item::field(
            "out_of_range",
            l.at("growth_cap_db"),
            "The growth cap is 0 to 20 dB.",
        ));
    }
    // The margin was of the limit gauges alone, and that name is still taken.
    let older = l.opt_f64("limit_gauge_drop_db")?;
    let named = l.opt_f64("gauge_drop_db")?;
    let name = match (named, older) {
        (None, Some(_)) => "limit_gauge_drop_db",
        _ => "gauge_drop_db",
    };
    let gauge_drop_db = named.or(older).unwrap_or(DEFAULT_GAUGE_DROP_DB);
    if !GAUGE_DROP_DB.contains(&gauge_drop_db) {
        report.errors.push(Item::field(
            "out_of_range",
            l.at(name),
            "The most a control or a limit gauge may read under its prediction is 3 to 20 dB.",
        ));
    } else if older.is_some_and(|db| db != gauge_drop_db) {
        report.errors.push(Item::field(
            "out_of_range",
            l.at("limit_gauge_drop_db"),
            "It is the older name of gauge_drop_db, and the two differ. Leave it out.",
        ));
    }
    let exposure_budget_s = l.opt_f64("exposure_budget_s")?;
    if exposure_budget_s.is_some_and(|b| b <= 0.0) {
        report.errors.push(Item::field(
            "out_of_range",
            l.at("exposure_budget_s"),
            "An exposure budget is above 0 seconds; leave it out for none.",
        ));
    }
    Ok(Levels {
        ceiling_percent,
        ladder_db,
        burst_frames,
        growth_cap_db,
        gauge_drop_db,
        exposure_budget_s,
    })
}

/// The engine's setup and its plan, made from a configuration with no errors.
#[derive(Debug, Clone)]
pub struct Ready {
    pub finder: FinderConfig,
    pub loop_cfg: LoopConfig,
    pub plan: Plan,
}

/// The engine's setup of `w` on `table` with what a person changed, or what is wrong
/// with it. `choice` is `w`'s law with its parameters as the law declares them.
pub fn ready(
    w: &WireFinder,
    o: &Overrides,
    table: &ChannelTable,
    choice: Option<LawChoice>,
) -> Result<Ready, Vec<Item>> {
    let mut errors = Vec::new();
    let mut series = Vec::with_capacity(w.series.len());
    let mut base = None;
    for (k, (name, s)) in w.series.iter().enumerate() {
        let at = format!("config.series[{k}].reference");
        let reference = match reference_on_grid(s) {
            Ok(r) => r,
            Err(e) => {
                errors.push(Item::field(
                    "reference_invalid",
                    at,
                    format!("The reference of \"{name}\" could not be used: {e}."),
                ));
                continue;
            }
        };
        if base.is_none() {
            match config_of(s, &reference, hertzforge_random_laws::default_mimo_choice()) {
                Ok(c) => base = Some(c),
                Err(e) => errors.push(Item::field("config_invalid", "config.channels", e)),
            }
        }
        series.push(SeriesReference {
            name: name.clone(),
            sha256: match &s.reference {
                Reference::File { sha256, .. } => Some(format!(
                    "sha256:{}",
                    sha256.trim_start_matches("sha256:").to_ascii_lowercase()
                )),
                Reference::Inline { .. } => None,
            },
            spec: reference.spec,
        });
    }
    let (Some((mimo, mut lc)), true) = (base, errors.is_empty()) else {
        return Err(errors);
    };
    let n = mimo.drives.len();
    let mut cfg = FinderConfig::new(mimo.controls, mimo.drives, series);
    cfg.limits = mimo.limits;
    let named: Vec<u32> = cfg.gauges();
    cfg.monitors = table
        .channels
        .iter()
        .filter(|c| c.enabled && c.role != ChannelRole::Drive && !named.contains(&c.index))
        .map(|c| c.index)
        .collect();
    cfg.article_mass_lb = mimo.article_mass_lb;
    cfg.ceiling_share = o
        .ceiling
        .as_ref()
        .map_or(w.levels.ceiling_percent, |(p, _)| *p)
        / 100.0;
    cfg.typed_share = o.typed.as_ref().map(|t| t.given.percent / 100.0);
    cfg.ladder_db = w.levels.ladder_db.clone();
    cfg.burst.frames = w.levels.burst_frames;
    // Several drives take more frames to tell apart.
    cfg.burst.least_frames = cfg
        .burst
        .least_frames
        .min(w.levels.burst_frames)
        .max(2 * n + 4);
    cfg.survey.frames = SURVEY_FRAMES.max(2 * n + 4);
    cfg.survey.frames += cfg.survey.frames / 8 * usize::from(n > 16);
    cfg.burst.law = match choice {
        None => BurstLaw::PerLinePseudoInverse { rcond: PINV_RCOND },
        Some(c) => BurstLaw::Series(c),
    };
    cfg.burst.stop_ramp_s = STOP_RAMP_S.min(lc.nfft as f64 / lc.fs_hz);
    cfg.growth_cap_db = w.levels.growth_cap_db;
    cfg.gauge_drop_db = w.levels.gauge_drop_db;
    cfg.exposure_budget_s = w.levels.exposure_budget_s;
    cfg.protections = o.set();
    if let Some(seed) = w.seed {
        cfg.seed = seed;
    }
    lc.block_frames = 256;
    cfg.validate(&lc, table)
        .map_err(|e| vec![Item::field("config_invalid", "config", sentence(&e.0))])?;
    Ok(Ready {
        plan: Plan::new(&cfg, &lc),
        finder: cfg,
        loop_cfg: lc,
    })
}

/// The law `w` names, its parameters as its manifest declares them.
pub fn choice_of(w: &WireFinder, info: Option<&LawInfo>) -> Option<LawChoice> {
    let (id, params) = w.law.as_ref()?;
    let specs = info.and_then(|i| i.mimo.as_ref()).map(|m| &m.law.params);
    Some(LawChoice::new(
        id.as_str(),
        specs.map(|s| params_of(s, params)).unwrap_or_default(),
    ))
}

/// The engine's words as a sentence.
pub fn sentence(words: &str) -> String {
    let mut c = words.trim().chars();
    let first = c.next().map(|x| x.to_uppercase().collect::<String>());
    let mut s = first.unwrap_or_default() + c.as_str();
    if !s.ends_with(['.', '!', '?']) {
        s.push('.');
    }
    s
}
