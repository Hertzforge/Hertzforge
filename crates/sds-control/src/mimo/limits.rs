//! Virtual limits of a MIMO Random setup: a ceiling on a linear combination of the
//! control channels (a table motion that is held under a level and not controlled).
//!
//! They come from two places. The setup lists them (`channels.virtual_limits`), each
//! with its weights; or the setup asks for the limited motions a reference folder
//! carries beside its reference (`channels.reference_limits`), in the file
//! `table_coordinates.json` the analysis side writes. That file is held to the setup three
//! ways, and one that fails any is refused:
//!
//! - its sensors are the control channels by name, one for one and in their order
//!   ([`match_sensors`]);
//! - the weights are worked out here from the sensors' positions and directions, with the
//!   controller's own rigid-body fit ([`hertzforge_reference::rigid`]), and those of the
//!   motions the reference specifies must be the setup's own response transformation, which
//!   also pins the rotations' unit;
//! - those of each limited motion must be the ones the file states for it.
//!
//! No one of them is enough. On a symmetric layout, exchanging two sensors can leave every
//! specified motion's weights as they were and change only a limited one's.
//!
//! [`on_grid`] is the one place both become what the run is given. It is called when the
//! setup is checked, when the run starts and never on the loop's thread.

use super::adapter::{reference_dir, GridReference};
use super::check::sig;
use super::setup::{
    bad, closed, number, numbers, obj, opt, text, ControlRow, ControlSpace, MimoSetup, RealMatrix,
    Reference,
};
use crate::protocol::{num, MethodError};
use crate::table::{Item, Report};
use hertzforge_mimo_random::{pool, VirtualLimit};
use hertzforge_reference::rigid::{RigidBodyGeometry, Sensor, DOF_LABELS};
use hertzforge_sdm::linalg::{self, Regularization};
use hertzforge_sdm::{MatrixStack, C64};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;

/// The file beside a reference that carries its limited motions.
pub const TABLE_FILE: &str = "table_coordinates.json";
/// The largest such file read.
pub const MAX_TABLE_FILE_BYTES: u64 = 64 << 20;
/// Virtual limits a test may have, and points a spectral ceiling may.
pub const MAX_VIRTUAL_LIMITS: usize = 24;
pub const MAX_CEILING_POINTS: usize = 65_536;
/// The abort margin when none is given, dB (a limit channel's).
pub const DEFAULT_ABORT_MARGIN_DB: f64 = 3.0;
/// A ceiling more than this over the level the reference gives the combination, on every
/// line, is warned about: the limit cannot act unless the response rises that much. The
/// number is this project's own; no standard sets it. A ceiling with room left on purpose is
/// some 10 or 20 dB up and gets no warning, a controlled response 30 dB (1000 times) over
/// its reference is far past the abort band it has by default (6 dB), and a rotation's
/// ceiling or weights in degrees where radians were meant (35 dB) is over it.
pub const HEADROOM_WARN_DB: f64 = 30.0;
/// The part of the sum of a combination's terms that rounding may leave when they cancel; a
/// level under it is stated as this.
const ROUNDING: f64 = 1e-12;
/// How far a recomputed row may be from the setup's, relative to the row's largest
/// weight.
const ROW_TOL: f64 = 1e-6;

/// A ceiling on a power spectral density at full level.
#[derive(Debug, Clone, PartialEq)]
pub enum Ceiling {
    /// One value for every line.
    Level(f64),
    /// `(frequency, density)` points, straight between them on logarithmic axes.
    Spectrum(Vec<(f64, f64)>),
}

/// One virtual limit as the setup states it.
#[derive(Debug, Clone, PartialEq)]
pub struct VirtualLimitRow {
    pub label: String,
    /// One weight per control, in the setup's control order.
    pub weights: Vec<C64>,
    /// The combination's unit, for the record and the report; empty when not given.
    pub unit: String,
    pub ceiling: Ceiling,
    pub abort_margin_db: f64,
}

/// The setup's request for the limited motions beside its reference file.
#[derive(Debug, Clone, PartialEq)]
pub struct ReferenceLimits {
    /// The SHA-256 of the bytes of [`TABLE_FILE`].
    pub sha256: String,
    pub abort_margin_db: f64,
}

/// A virtual limit on the run's grid.
#[derive(Debug, Clone, PartialEq)]
pub struct GridLimit {
    pub row: VirtualLimitRow,
    /// `setup` or `reference`.
    pub source: &'static str,
    /// One value, or one per line of the grid.
    pub ceiling_psd: Vec<f64>,
    /// The ceiling over the level the reference gives the combination; `None` when the
    /// reference does not say its level.
    pub headroom: Option<Headroom>,
}

/// A ceiling over the density the reference gives the limit's combination, at full level,
/// over the lines of the band. Below 0 the reference itself is over the ceiling.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Headroom {
    pub low_db: f64,
    pub high_db: f64,
    /// The lines on which the reference is over the ceiling, of `lines`.
    pub under: usize,
    pub lines: usize,
}

impl GridLimit {
    fn ceiling(&self, line: usize) -> f64 {
        match self.ceiling_psd.as_slice() {
            [one] => *one,
            each => each[line],
        }
    }

    /// The ceiling's lowest and highest value on `band`.
    pub fn range(&self, band: (usize, usize)) -> (f64, f64) {
        (band.0..band.1).fold((f64::INFINITY, 0.0), |(lo, hi), l| {
            (self.ceiling(l).min(lo), self.ceiling(l).max(hi))
        })
    }

    /// As the controller takes it.
    pub fn core(&self) -> Result<VirtualLimit, String> {
        let n = self.row.weights.len();
        Ok(VirtualLimit {
            label: self.row.label.clone(),
            weights: MatrixStack::from_vec(1, 1, n, self.row.weights.clone()).map_err(|e| e.0)?,
            ceiling_psd: self.ceiling_psd.clone(),
            abort_margin_db: self.row.abort_margin_db,
        })
    }

    /// What the validation report and the record's setup say of it, with the name of the
    /// control each weight is for, so a client that did not send the setup can say what
    /// the limit combines.
    pub fn describe(&self, setup: &MimoSetup, band: (usize, usize)) -> Value {
        let (lo, hi) = self.range(band);
        let mut m = weights_json(&self.row.weights);
        m.insert("label".into(), json!(self.row.label));
        m.insert("source".into(), json!(self.source));
        m.insert("unit".into(), json!(self.row.unit));
        m.insert(
            "controls".into(),
            setup.controls.iter().map(|c| c.label.as_str()).collect(),
        );
        m.insert("ceiling_low".into(), num(lo));
        m.insert("ceiling_high".into(), num(hi));
        m.insert("abort_margin_db".into(), num(self.row.abort_margin_db));
        let db = |x: fn(&Headroom) -> f64| {
            self.headroom
                .as_ref()
                .map_or(Value::Null, |h| num(thousandths(x(h))))
        };
        m.insert("headroom_low_db".into(), db(|h| h.low_db));
        m.insert("headroom_high_db".into(), db(|h| h.high_db));
        Value::Object(m)
    }

    /// The warning this limit's headroom calls for, if any, on the setup's member `field`.
    /// Only said: the limit is held as it was asked for.
    fn headroom_warning(&self, field: String) -> Option<Item> {
        let h = self.headroom?;
        let label = &self.row.label;
        if h.under > 0 {
            return Some(Item::field(
                "virtual_limit_under_reference",
                field,
                format!(
                    "The reference itself is over the ceiling of virtual limit \"{label}\", by up \
                     to {} dB, on {} of {} lines. The limit will hold the whole drive down there \
                     from the start, and the controlled levels with it. Check the ceiling, the \
                     weights and their units, or lower the reference there.",
                    sig(-h.low_db, 3),
                    h.under,
                    h.lines
                ),
            ));
        }
        (h.low_db > HEADROOM_WARN_DB).then(|| {
            Item::field(
                "virtual_limit_out_of_reach",
                field,
                format!(
                    "The ceiling of virtual limit \"{label}\" is {} dB or more over the level the \
                     reference gives the combination, on every line. The limit cannot act unless \
                     the response rises that much (this check warns above {HEADROOM_WARN_DB} dB). \
                     Check the ceiling, the weights and their units.",
                    sig(h.low_db, 3)
                ),
            )
        })
    }
}

/// `x` to three decimals, and 0 without a sign.
fn thousandths(x: f64) -> f64 {
    (x * 1e3).round() / 1e3 + 0.0
}

/// The headroom warnings of the limits [`on_grid`] gives for `setup`, in their order.
pub fn headroom_warnings(setup: &MimoSetup, limits: &[GridLimit]) -> Vec<Item> {
    let field = |k: usize| {
        if k < setup.virtual_limits.len() {
            format!("setup.channels.virtual_limits[{k}]")
        } else {
            "setup.channels.reference_limits".to_owned()
        }
    };
    limits
        .iter()
        .enumerate()
        .filter_map(|(k, l)| l.headroom_warning(field(k)))
        .collect()
}

/// The limit channels as the validation report states them.
pub fn channels(setup: &MimoSetup) -> Vec<Value> {
    setup
        .limits
        .iter()
        .map(|l| {
            json!({"channel": l.channel, "label": l.label, "unit": l.unit,
                   "ceiling": num(l.ceiling), "abort_margin_db": num(l.abort_margin_db)})
        })
        .collect()
}

/// `weights`, and `weights_im` when any weight has an imaginary part.
fn weights_json(w: &[C64]) -> Map<String, Value> {
    let part = |f: fn(&C64) -> f64| Value::from(w.iter().map(|x| num(f(x))).collect::<Vec<_>>());
    let mut m = Map::new();
    m.insert("weights".into(), part(|x| x.re));
    if w.iter().any(|x| x.im != 0.0) {
        m.insert("weights_im".into(), part(|x| x.im));
    }
    m
}

/// A setup row as sent, its defaults filled in (`mimo_random.setup`'s echo).
pub fn row_json(r: &VirtualLimitRow) -> Value {
    let mut m = weights_json(&r.weights);
    m.insert("label".into(), json!(r.label));
    m.insert("unit".into(), json!(r.unit));
    m.insert(
        "ceiling".into(),
        match &r.ceiling {
            Ceiling::Level(x) => num(*x),
            Ceiling::Spectrum(p) => p.iter().map(|(f, v)| json!([num(*f), num(*v)])).collect(),
        },
    );
    m.insert("abort_margin_db".into(), num(r.abort_margin_db));
    Value::Object(m)
}

/// The members of `channels.virtual_limits` and `channels.reference_limits`. A wrong
/// shape is refused `bad_params`; what is wrong with the content goes on `report`.
pub(super) fn parse(
    ch: &Map<String, Value>,
    controls: &[ControlRow],
    report: &mut Report,
) -> Result<(Vec<VirtualLimitRow>, Option<ReferenceLimits>), MethodError> {
    let mut rows = Vec::new();
    let at = "setup.channels.virtual_limits";
    if let Some(v) = opt(ch, "virtual_limits") {
        let list = v
            .as_array()
            .ok_or_else(|| bad(at, "\"virtual_limits\" is a list"))?;
        for (k, v) in list.iter().enumerate() {
            rows.push(row(v, &format!("{at}[{k}]"), controls.len(), report)?);
        }
    }
    let at = "setup.channels.reference_limits";
    let asked = match opt(ch, "reference_limits") {
        None => None,
        Some(v) => {
            let m = obj(v, at)?;
            closed(m, &["sha256", "abort_margin_db"], at)?;
            let sha256 = text(m, "sha256", at)?
                .filter(|s| s.len() == 64 && s.bytes().all(|b| b.is_ascii_hexdigit()))
                .ok_or_else(|| {
                    bad(
                        &format!("{at}.sha256"),
                        format!("\"sha256\" is the SHA-256 of {TABLE_FILE}, 64 hex digits"),
                    )
                })?;
            Some(ReferenceLimits {
                sha256: sha256.to_ascii_lowercase(),
                abort_margin_db: margin(m, at, report)?,
            })
        }
    };
    Ok((rows, asked))
}

fn margin(m: &Map<String, Value>, path: &str, report: &mut Report) -> Result<f64, MethodError> {
    let x = number(m, "abort_margin_db", path)?.unwrap_or(DEFAULT_ABORT_MARGIN_DB);
    if x <= 0.0 {
        report.errors.push(Item::field(
            "out_of_range",
            format!("{path}.abort_margin_db"),
            "A limit's abort margin is above 0 dB.",
        ));
    }
    Ok(x)
}

fn row(
    v: &Value,
    path: &str,
    controls: usize,
    report: &mut Report,
) -> Result<VirtualLimitRow, MethodError> {
    let m = obj(v, path)?;
    closed(
        m,
        &[
            "label",
            "weights",
            "weights_im",
            "unit",
            "ceiling",
            "abort_margin_db",
        ],
        path,
    )?;
    let label = text(m, "label", path)?.unwrap_or("").trim().to_owned();
    if label.is_empty() {
        return Err(bad(
            &format!("{path}.label"),
            "each virtual limit has a name (\"label\")",
        ));
    }
    let part = |key: &str| -> Result<Option<Vec<f64>>, MethodError> {
        opt(m, key)
            .map(|v| numbers(v, &format!("{path}.{key}")))
            .transpose()
    };
    let re = part("weights")?.ok_or_else(|| {
        bad(
            &format!("{path}.weights"),
            "each virtual limit has one weight per control (\"weights\")",
        )
    })?;
    let im = part("weights_im")?.unwrap_or_else(|| vec![0.0; re.len()]);
    if re.len() != controls || im.len() != controls {
        let (key, n) = if re.len() != controls {
            ("weights", re.len())
        } else {
            ("weights_im", im.len())
        };
        report.errors.push(Item::field(
            "virtual_limit_shape",
            format!("{path}.{key}"),
            format!("Virtual limit \"{label}\" has {n} weights for {controls} controls; give one per control, in their order."),
        ));
    }
    let weights: Vec<C64> = re
        .iter()
        .zip(im.iter().chain(std::iter::repeat(&0.0)))
        .map(|(a, b)| C64::new(*a, *b))
        .collect();
    if weights.iter().all(|w| w.re == 0.0 && w.im == 0.0) {
        report.errors.push(Item::field(
            "out_of_range",
            format!("{path}.weights"),
            format!("Virtual limit \"{label}\" has only zero weights, so it would limit nothing; give at least one control a weight."),
        ));
    }
    let ceiling = match opt(m, "ceiling") {
        Some(v @ Value::Array(_)) => Ceiling::Spectrum(points(v, path, &label, report)?),
        Some(_) => {
            let x = number(m, "ceiling", path)?.unwrap_or(f64::NAN);
            if x <= 0.0 {
                report.errors.push(Item::field(
                    "out_of_range",
                    format!("{path}.ceiling"),
                    "A limit's ceiling is above 0.",
                ));
            }
            Ceiling::Level(x)
        }
        None => {
            return Err(bad(
                &format!("{path}.ceiling"),
                "each virtual limit has its ceiling (\"ceiling\"): one density, or [frequency, density] points",
            ))
        }
    };
    Ok(VirtualLimitRow {
        label,
        weights,
        unit: text(m, "unit", path)?.unwrap_or("").to_owned(),
        ceiling,
        abort_margin_db: margin(m, path, report)?,
    })
}

fn points(
    v: &Value,
    path: &str,
    label: &str,
    report: &mut Report,
) -> Result<Vec<(f64, f64)>, MethodError> {
    let path = format!("{path}.ceiling");
    let mut out = Vec::new();
    for p in v.as_array().into_iter().flatten() {
        match numbers(p, &path)?.as_slice() {
            [f, x] => out.push((*f, *x)),
            _ => {
                return Err(bad(
                    &path,
                    "each point of a ceiling is [frequency, density]",
                ))
            }
        }
    }
    if let Err(why) = check_points(&out) {
        report.errors.push(Item::field(
            "out_of_range",
            &path,
            format!("The ceiling of virtual limit \"{label}\" {why}."),
        ));
    }
    Ok(out)
}

/// The first thing wrong with a spectral ceiling's points.
fn check_points(p: &[(f64, f64)]) -> Result<(), String> {
    if p.len() < 2 || p.len() > MAX_CEILING_POINTS {
        return Err(format!(
            "has {} points; give from 2 to {MAX_CEILING_POINTS}",
            p.len()
        ));
    }
    // From above 0 and each above the last; a value that is not a number is neither.
    let mut last = 0.0;
    for (f, _) in p {
        if f.partial_cmp(&last) != Some(std::cmp::Ordering::Greater) {
            return Err("needs frequencies that rise from above 0".into());
        }
        last = *f;
    }
    if p.iter()
        .any(|(f, x)| !(f.is_finite() && x.is_finite() && *x > 0.0))
    {
        return Err("holds a density that is not above 0".into());
    }
    Ok(())
}

/// The first of `rows` whose name something else in the test has, in words.
fn label_clash(setup: &MimoSetup, rows: &[GridLimit]) -> Option<String> {
    let mut taken: Vec<(&str, &str)> = setup
        .controls
        .iter()
        .map(|c| (c.label.as_str(), "a control channel"))
        .chain(
            setup
                .limits
                .iter()
                .map(|l| (l.label.as_str(), "a limit channel")),
        )
        .collect();
    if let ControlSpace::Virtual { dofs, .. } = &setup.space {
        taken.extend(
            dofs.iter()
                .map(|d| (d.as_str(), "a controlled degree of freedom")),
        );
    }
    for l in rows {
        let label = l.row.label.as_str();
        if let Some((_, what)) = taken.iter().find(|(t, _)| *t == label) {
            return Some(format!(
                "virtual limit \"{label}\" has the name of {what}; give it its own"
            ));
        }
        taken.push((label, "another virtual limit"));
    }
    None
}

/// Every virtual limit of `setup` on the grid of its `reference`: the rows it lists,
/// then the limited motions beside its reference file when it asks for them.
pub fn on_grid(setup: &MimoSetup, reference: &GridReference) -> Result<Vec<GridLimit>, String> {
    let mut out = Vec::new();
    for r in &setup.virtual_limits {
        out.push(grid_limit(r.clone(), "setup", reference)?);
    }
    if let Some(asked) = &setup.reference_limits {
        for r in limited_motions(setup, asked)? {
            out.push(grid_limit(r, "reference", reference)?);
        }
    }
    if let Some(clash) = label_clash(setup, &out) {
        return Err(clash);
    }
    if out.len() > MAX_VIRTUAL_LIMITS {
        return Err(format!(
            "there are {} virtual limits; a test has at most {MAX_VIRTUAL_LIMITS}",
            out.len()
        ));
    }
    let lines = reference.spec.sdm.lines();
    for l in &out {
        l.core()?
            .check(setup.controls.len(), lines)
            .map_err(|e| e.to_string())?;
    }
    for l in &mut out {
        l.headroom = headroom(l, setup, reference)?;
    }
    Ok(out)
}

/// The ceiling of `limit` over the level the reference gives its combination, line by line
/// (`w S w^H`, by the function the measured check works its level out with). Under virtual
/// control the reference is on the controlled degrees of freedom `z = T c`, so the
/// combination `w c` is `a z` when `w = a T` and is otherwise not in the reference: `None`.
fn headroom(
    limit: &GridLimit,
    setup: &MimoSetup,
    reference: &GridReference,
) -> Result<Option<Headroom>, String> {
    // Taken relative to the largest weight, which goes back in as decibels, so weights of
    // any size the check lets through give a number.
    let size = limit
        .row
        .weights
        .iter()
        .fold(0.0f64, |a, w| a.max(w.norm()));
    let w: Vec<C64> = limit.row.weights.iter().map(|w| w / size).collect();
    let a = match &setup.space {
        ControlSpace::Physical => w,
        ControlSpace::Virtual { response, .. } => match in_terms_of(&w, response)? {
            Some(a) => a,
            None => return Ok(None),
        },
    };
    let n = a.len();
    let r = &reference.spec;
    let row = MatrixStack::from_vec(1, 1, n, a.clone()).map_err(|e| e.0)?;
    let level = pool::congruence(&row, &r.sdm, r.band).map_err(|e| e.to_string())?;
    let mut out: Option<Headroom> = None;
    for line in r.band.0..r.band.1 {
        let terms: f64 = (0..n)
            .map(|i| a[i].norm() * r.sdm.get(line, i, i).re.max(0.0).sqrt())
            .sum();
        // A line the reference leaves at 0 has nothing to compare the ceiling with.
        let p = level.get(line, 0, 0).re.max(ROUNDING * terms * terms);
        if p <= 0.0 {
            continue;
        }
        let db = 10.0 * (limit.ceiling(line).log10() - p.log10()) - 20.0 * size.log10();
        let h = out.get_or_insert(Headroom {
            low_db: f64::INFINITY,
            high_db: f64::NEG_INFINITY,
            under: 0,
            lines: r.band.1 - r.band.0,
        });
        h.low_db = h.low_db.min(db);
        h.high_db = h.high_db.max(db);
        // Equal but for rounding is not over.
        h.under += usize::from(db < -1e-6);
    }
    Ok(out)
}

/// `a` with `w = a T`, or `None` when no combination of the rows of `T` is `w`.
fn in_terms_of(w: &[C64], t: &RealMatrix) -> Result<Option<Vec<C64>>, String> {
    let entries = t.values.iter().map(|x| C64::new(*x, 0.0)).collect();
    let m = MatrixStack::from_vec(1, t.rows, t.cols, entries).map_err(|e| e.0)?;
    let (inverse, _) = linalg::pinv(&m, Regularization::None).map_err(|e| e.to_string())?;
    let a: Vec<C64> = (0..t.rows)
        .map(|r| (0..t.cols).map(|c| w[c] * inverse.get(0, c, r)).sum())
        .collect();
    let held = (0..t.cols).all(|c| {
        let back: C64 = (0..t.rows).map(|r| a[r] * m.get(0, r, c)).sum();
        (back - w[c]).norm() <= ROW_TOL
    });
    Ok(held.then_some(a))
}

fn grid_limit(
    row: VirtualLimitRow,
    source: &'static str,
    reference: &GridReference,
) -> Result<GridLimit, String> {
    let ceiling_psd = match &row.ceiling {
        Ceiling::Level(x) => vec![*x],
        Ceiling::Spectrum(p) => {
            let what = format!("the ceiling of virtual limit \"{}\"", row.label);
            check_points(p).map_err(|e| format!("{what} {e}"))?;
            let r = &reference.spec;
            let (f0, f1) = (r.band.0 as f64 * r.df_hz, (r.band.1 - 1) as f64 * r.df_hz);
            let (a, b) = (p[0].0, p[p.len() - 1].0);
            let eps = 1e-6 * r.df_hz;
            if a > f0 + eps || b < f1 - eps {
                return Err(format!(
                    "{what} runs from {a} to {b} Hz and the test is controlled from {f0} to {f1} \
                     Hz; give it on the whole band"
                ));
            }
            // Outside the band no line is judged; there the nearest edge is held.
            (0..r.sdm.lines())
                .map(|l| at(p, (l as f64 * r.df_hz).clamp(f0, f1)))
                .collect()
        }
    };
    Ok(GridLimit {
        row,
        source,
        ceiling_psd,
        headroom: None,
    })
}

/// The ceiling at `f`, straight between the points around it on logarithmic axes; the
/// end point's value beyond either end.
fn at(p: &[(f64, f64)], f: f64) -> f64 {
    let k = p.partition_point(|(x, _)| *x <= f);
    if k == 0 {
        return p[0].1;
    }
    let (f0, v0) = p[k - 1];
    if k == p.len() || f0 == f {
        return v0;
    }
    let (f1, v1) = p[k];
    let t = (f / f0).ln() / (f1 / f0).ln();
    v0 * (v1 / v0).powf(t)
}

/// The part of [`TABLE_FILE`] a limit needs; its other members are the analysis side's.
#[derive(Debug)]
struct TableCoordinates {
    /// The reference this file belongs to, `sha256:` and its hex digits.
    content_hash: String,
    sensors: Vec<Sensor>,
    reference_point: [f64; 3],
    sensor_unit: String,
    length_unit: String,
    units: BTreeMap<String, String>,
    states: BTreeMap<String, String>,
    frequencies_hz: Vec<f64>,
    ceilings_psd: BTreeMap<String, Vec<f64>>,
    /// Each limited motion's weights, one per sensor in their order, as the writer had
    /// them; `None` in a file without them.
    limited_weights: Option<BTreeMap<String, Vec<f64>>>,
}

impl TableCoordinates {
    fn read(v: &Value) -> Result<Self, String> {
        let list = |v: &Value, key: &str| -> Result<Vec<f64>, String> {
            v.as_array()
                .and_then(|a| a.iter().map(Value::as_f64).collect())
                .ok_or_else(|| format!("\"{key}\" is not a list of numbers"))
        };
        let words = |v: &Value, key: &str| -> Result<String, String> {
            v[key]
                .as_str()
                .map(str::to_owned)
                .ok_or_else(|| format!("\"{key}\" is not text"))
        };
        let three = |v: &Value, key: &str| -> Result<[f64; 3], String> {
            <[f64; 3]>::try_from(list(&v[key], key)?)
                .map_err(|_| format!("\"{key}\" is not three numbers"))
        };
        let table = |key: &str| {
            v[key]
                .as_object()
                .ok_or_else(|| format!("\"{key}\" is not one entry per motion"))
        };
        let texts = |key: &str| -> Result<BTreeMap<String, String>, String> {
            table(key)?
                .keys()
                .map(|k| Ok((k.clone(), words(&v[key], k)?)))
                .collect()
        };
        Ok(Self {
            content_hash: words(v, "content_hash")?,
            sensors: v["sensors"]
                .as_array()
                .ok_or("\"sensors\" is not a list")?
                .iter()
                .map(|s| {
                    Ok(Sensor {
                        label: words(s, "label")?,
                        position: three(s, "position")?,
                        direction: three(s, "direction")?,
                    })
                })
                .collect::<Result<_, String>>()?,
            reference_point: three(v, "reference_point")?,
            sensor_unit: words(v, "sensor_unit")?,
            length_unit: words(v, "length_unit")?,
            units: texts("units")?,
            states: texts("states")?,
            frequencies_hz: list(&v["frequencies_hz"], "frequencies_hz")?,
            ceilings_psd: table("ceilings_psd")?
                .iter()
                .map(|(k, x)| Ok((k.clone(), list(x, k)?)))
                .collect::<Result<_, String>>()?,
            limited_weights: match &v["limited_motions"] {
                Value::Null => None,
                _ => Some(
                    table("limited_motions")?
                        .iter()
                        .map(|(k, x)| Ok((k.clone(), list(&x["weights"], "weights")?)))
                        .collect::<Result<_, String>>()?,
                ),
            },
        })
    }
}

/// The table's motions beside a reference file, and the SHA-256 of the bytes they were
/// read from; `None` where the reference has no such file.
fn table_beside(path: &str) -> Result<Option<(String, TableCoordinates)>, String> {
    let file = reference_dir(path).join(TABLE_FILE);
    let shown = file.display();
    let size = match std::fs::metadata(&file) {
        Ok(m) => m.len(),
        Err(e) if e.kind() == std::io::ErrorKind::NotFound => return Ok(None),
        Err(e) => return Err(format!("{shown} could not be read ({e})")),
    };
    if size > MAX_TABLE_FILE_BYTES {
        return Err(format!(
            "{shown} is {size} bytes, more than a table's motions take"
        ));
    }
    let bytes = std::fs::read(&file).map_err(|e| format!("{shown} could not be read ({e})"))?;
    let hash = hertzforge_reference::native::content_hash(&bytes);
    let hash = hash.trim_start_matches("sha256:").to_owned();
    let t = serde_json::from_slice::<Value>(&bytes)
        .map_err(|e| e.to_string())
        .and_then(|v| TableCoordinates::read(&v))
        .map_err(|e| {
            format!("{shown} is not a table's motions as the reference writer has them ({e})")
        })?;
    Ok(Some((hash, t)))
}

/// Whether the motions were written with the reference of this content hash.
fn written_with(t: &TableCoordinates, sha256: &str, path: &str) -> Result<(), String> {
    if t.content_hash
        .trim_start_matches("sha256:")
        .eq_ignore_ascii_case(sha256)
    {
        return Ok(());
    }
    Err(format!(
        "{} was written for another reference (content hash {}); use the file written with this \
         one",
        reference_dir(path).join(TABLE_FILE).display(),
        t.content_hash
    ))
}

/// The limited motions a setup's reference carries beside it.
#[derive(Debug, Clone, PartialEq)]
pub struct Carried {
    /// The SHA-256 of the file they are in, as `channels.reference_limits` names it.
    pub sha256: String,
    /// Their names, never empty.
    pub motions: Vec<String>,
}

/// The limited motions beside the setup's reference file, by name: `None` for a
/// reference that is not a file, has none, or limits none.
pub fn carried(setup: &MimoSetup) -> Result<Option<Carried>, String> {
    let Reference::File { path, sha256 } = &setup.reference else {
        return Ok(None);
    };
    let Some((hash, t)) = table_beside(path)? else {
        return Ok(None);
    };
    written_with(&t, sha256, path)?;
    let motions: Vec<String> = t
        .states
        .iter()
        .filter(|(_, s)| *s == "limited")
        .map(|(m, _)| m.clone())
        .collect();
    Ok((!motions.is_empty()).then_some(Carried {
        sha256: hash,
        motions,
    }))
}

/// The limited motions beside the setup's reference file, each with its weights over
/// the controls and its ceiling.
fn limited_motions(
    setup: &MimoSetup,
    asked: &ReferenceLimits,
) -> Result<Vec<VirtualLimitRow>, String> {
    let Reference::File { path, sha256 } = &setup.reference else {
        return Err(format!(
            "the limited motions are read beside a reference file ({TABLE_FILE}) and this \
             setup's reference is in the setup itself; choose the reference by file"
        ));
    };
    let ControlSpace::Virtual { dofs, response, .. } = &setup.space else {
        return Err(
            "the limited motions belong to a reference in table coordinates and this setup \
             controls the channels themselves; control the reference's degrees of freedom"
                .into(),
        );
    };
    let file = reference_dir(path).join(TABLE_FILE);
    let shown = file.display();
    let Some((hash, t)) = table_beside(path)? else {
        return Err(format!("{shown} could not be read (there is no such file)"));
    };
    if hash != asked.sha256 {
        return Err(format!(
            "the SHA-256 of {shown} is {hash} but the setup names {}; the file changed after it \
             was chosen, so choose it again",
            asked.sha256
        ));
    }
    written_with(&t, sha256, path)?;
    motions(&t, setup, dofs, response)
        .map_err(|e| format!("{shown}: {e}"))
        .map(|rows| {
            rows.into_iter()
                .map(|r| VirtualLimitRow {
                    abort_margin_db: asked.abort_margin_db,
                    ..r
                })
                .collect()
        })
}

/// A unit's factor to SI, for the accelerations and lengths a table's motions use.
fn si(unit: &str) -> Option<f64> {
    Some(match caret(unit).as_str() {
        "g" => 9.80665,
        "m/s^2" | "m" => 1.0,
        "cm/s^2" | "cm" => 0.01,
        "mm/s^2" | "mm" => 0.001,
        "in/s^2" | "in" => 0.0254,
        "ft/s^2" | "ft" => 0.3048,
        _ => return None,
    })
}

/// A unit with its powers written with a caret, as the channel table has them.
fn caret(unit: &str) -> String {
    unit.replace("**", "^")
}

/// A control channel as a message names it.
fn named(c: &ControlRow) -> String {
    format!("channel {} \"{}\"", c.channel, c.label)
}

/// The channels whose weights in `have` are not those in `want`, the furthest first and at
/// most four, in words; `None` when the rows agree. A weight that is not a number differs.
fn differing(want: &[f64], have: &[f64], controls: &[ControlRow]) -> Option<String> {
    let size = want.iter().fold(0.0f64, |a, x| a.max(x.abs()));
    if have.len() != want.len() {
        return Some(format!(
            "their count ({} weights for {})",
            have.len(),
            want.len()
        ));
    }
    let mut off: Vec<(f64, &ControlRow)> = want
        .iter()
        .zip(have)
        .map(|(a, b)| (a - b).abs())
        .zip(controls)
        .filter(|(d, _)| d.is_nan() || *d > ROW_TOL * size)
        .collect();
    off.sort_by(|a, b| b.0.total_cmp(&a.0));
    let names: Vec<String> = off.iter().take(4).map(|(_, c)| named(c)).collect();
    (!names.is_empty()).then(|| names.join(", "))
}

/// The sensors are the control channels, one for one and in their order, by name: a
/// channel's name in the table, or its node and direction. The weights go to the controls
/// by position, so a sensor that is not its channel is refused, and so is a name that fits
/// two channels.
fn match_sensors(sensors: &[Sensor], controls: &[ControlRow]) -> Result<(), String> {
    let mut of_sensor = Vec::with_capacity(sensors.len());
    let mut unknown = Vec::new();
    for (k, s) in sensors.iter().enumerate() {
        let label = s.label.trim();
        if sensors[..k].iter().any(|o| o.label.trim() == label) {
            return Err(format!("it names sensor \"{label}\" twice"));
        }
        let fits: Vec<usize> = (0..controls.len())
            .filter(|&i| {
                let c = &controls[i];
                !label.is_empty() && (c.label == label || c.dof == label)
            })
            .collect();
        match fits[..] {
            [] => unknown.push(format!("\"{label}\"")),
            [i] => of_sensor.push((k, i)),
            _ => {
                let all: Vec<String> = fits.iter().map(|&i| named(&controls[i])).collect();
                return Err(format!(
                    "its sensor \"{label}\" fits more than one control ({}); give each channel \
                     a name of its own",
                    all.join(", ")
                ));
            }
        }
    }
    let missing: Vec<String> = (0..controls.len())
        .filter(|i| !of_sensor.iter().any(|(_, c)| c == i))
        .map(|i| named(&controls[i]))
        .collect();
    let counts = format!(
        "it has {} sensors and the setup {} controls, and they must be the same channels by \
         name, in the same order",
        sensors.len(),
        controls.len()
    );
    if !(unknown.is_empty() && missing.is_empty()) {
        let mut said = vec![counts];
        if !unknown.is_empty() {
            said.push(format!(
                "no control is named for its {}",
                unknown.join(", ")
            ));
        }
        if !missing.is_empty() {
            said.push(format!("it has no sensor for {}", missing.join(", ")));
        }
        return Err(said.join("; "));
    }
    let moved: Vec<String> = of_sensor
        .iter()
        .filter(|(k, i)| k != i)
        .map(|&(k, i)| {
            let here = controls
                .get(k)
                .map_or("there is no such control".to_owned(), |c| {
                    format!("control {} is {}", k + 1, named(c))
                });
            format!(
                "sensor {} \"{}\" is {} and {here}",
                k + 1,
                sensors[k].label.trim(),
                named(&controls[i])
            )
        })
        .collect();
    if moved.is_empty() {
        return Ok(());
    }
    Err(format!("{counts}; {}", moved.join("; ")))
}

fn motions(
    t: &TableCoordinates,
    setup: &MimoSetup,
    dofs: &[String],
    response: &RealMatrix,
) -> Result<Vec<VirtualLimitRow>, String> {
    let n_c = setup.controls.len();
    match_sensors(&t.sensors, &setup.controls)?;
    if let Some(c) = setup
        .controls
        .iter()
        .find(|c| caret(&c.unit) != caret(&t.sensor_unit))
    {
        return Err(format!(
            "its sensors read {} and control channel {} reads {}; the ceilings would be in \
             another unit",
            if t.sensor_unit.is_empty() {
                "no declared unit"
            } else {
                &t.sensor_unit
            },
            c.channel,
            c.unit
        ));
    }
    let fit = RigidBodyGeometry {
        sensors: t.sensors.clone(),
        reference_point: t.reference_point,
        sensor_unit: t.sensor_unit.clone(),
        length_unit: t.length_unit.clone(),
    }
    .fit()
    .map_err(|e| e.to_string())?;
    let weights = |motion: &str| -> Result<(Vec<f64>, String), String> {
        let k = DOF_LABELS
            .iter()
            .position(|d| *d == motion)
            .ok_or_else(|| format!("\"{motion}\" is not a motion"))?;
        let unit = t.units.get(motion).cloned().unwrap_or_default();
        let scale = if caret(&unit) == caret(&fit.dof_units[k]) {
            1.0
        } else if k >= 3 && caret(&unit) == "rad/s^2" {
            match (si(&t.sensor_unit), si(&t.length_unit)) {
                (Some(a), Some(l)) => a / l,
                _ => {
                    return Err(format!(
                        "{motion} is in {unit} from sensors in {} at positions in {}, which are \
                         not units it is worked out from",
                        t.sensor_unit, t.length_unit
                    ))
                }
            }
        } else {
            return Err(format!(
                "{motion} is in \"{unit}\"; a motion is in {} or, for a rotation, rad/s**2",
                fit.dof_units[k]
            ));
        };
        let row = (0..n_c)
            .map(|c| fit.transformation.matrix.get(0, k, c).re * scale)
            .collect();
        Ok((row, unit))
    };
    let state = |s: &str| -> Vec<&str> {
        DOF_LABELS
            .into_iter()
            .filter(|d| t.states.get(*d).is_some_and(|x| x == s))
            .collect()
    };
    // The specified motions' rows, worked out here, must be the setup's own.
    let specified = state("specified");
    if specified.is_empty() {
        return Err("it specifies no motion".into());
    }
    for m in specified {
        let Some(r) = dofs.iter().position(|d| d == m) else {
            return Err(format!(
                "it specifies {m}, which the setup does not control ({})",
                dofs.join(", ")
            ));
        };
        let (want, _) = weights(m)?;
        let have = &response.values[r * response.cols..(r + 1) * response.cols];
        if let Some(at) = differing(&want, have, &setup.controls) {
            return Err(format!(
                "its sensors give {m} other weights than the setup's response transformation, \
                 most at {at}; use the transformation the reference was written with, and check \
                 those sensors' positions and directions"
            ));
        }
    }
    let limited = state("limited");
    if limited.is_empty() {
        return Err("it limits no motion; leave \"reference_limits\" out".into());
    }
    limited
        .into_iter()
        .map(|m| {
            let psd = t
                .ceilings_psd
                .get(m)
                .filter(|v| v.len() == t.frequencies_hz.len())
                .ok_or_else(|| format!("{m} is limited and has no ceiling on the file's lines"))?;
            let (row, unit) = weights(m)?;
            let stated = t
                .limited_weights
                .as_ref()
                .and_then(|w| w.get(m))
                .ok_or_else(|| {
                    format!(
                        "it states no weights for {m} (\"limited_motions\"), so they cannot be \
                         checked; write the reference folder again"
                    )
                })?;
            if let Some(at) = differing(&row, stated, &setup.controls) {
                return Err(format!(
                    "the weights it states for {m} are not the ones its sensors give, most at \
                     {at}; check those sensors' positions and directions, and write the \
                     reference folder again"
                ));
            }
            Ok(VirtualLimitRow {
                label: m.to_owned(),
                weights: row.into_iter().map(|w| C64::new(w, 0.0)).collect(),
                unit,
                // A line at 0 Hz is never in a band.
                ceiling: Ceiling::Spectrum(
                    t.frequencies_hz
                        .iter()
                        .copied()
                        .zip(psd.iter().copied())
                        .filter(|(f, _)| *f != 0.0)
                        .collect(),
                ),
                abort_margin_db: DEFAULT_ABORT_MARGIN_DB,
            })
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_ceiling_is_its_points_and_straight_between_them_on_logarithmic_axes() {
        let p = [(10.0, 1.0), (100.0, 0.01), (200.0, 0.01)];
        assert_eq!(at(&p, 10.0), 1.0);
        assert_eq!(at(&p, 100.0), 0.01);
        assert_eq!(at(&p, 200.0), 0.01);
        assert!((at(&p, 1000f64.sqrt()) - 0.1).abs() < 1e-12);
        assert_eq!((at(&p, 5.0), at(&p, 500.0)), (1.0, 0.01));
    }

    #[test]
    fn a_ceiling_that_cannot_be_read_is_refused() {
        for (p, words) in [
            (vec![(10.0, 1.0)], "1 points"),
            (vec![(0.0, 1.0), (1.0, 1.0)], "rise from above 0"),
            (vec![(2.0, 1.0), (2.0, 1.0)], "rise from above 0"),
            (vec![(1.0, 1.0), (2.0, 0.0)], "not above 0"),
            (vec![(1.0, 1.0), (2.0, f64::NAN)], "not above 0"),
            (vec![(1.0, 1.0), (f64::NAN, 1.0)], "rise from above 0"),
        ] {
            let e = check_points(&p).unwrap_err();
            assert!(e.contains(words), "{e}");
        }
    }
}
