//! MIMO TWR display subscriptions (schema/PROTOCOL.md, "MIMO TWR Display"):
//! what one connection asks to be sent, parsed and checked, and the
//! `mimo_twr.data` frame built for it from the figures the run keeps.
//!
//! A subscription narrows the display and nothing else. A plot is assembled
//! only from what the run already keeps: the conditioned reference, the
//! identification, the prediction, the last plays' measured records (taken
//! from the engine between plays), the play rows, and the inputs the station
//! last read while a play is in flight.

use super::view::MtView;
use crate::codec::Arrays;
use crate::protocol::{num, MethodError};
pub use crate::shock::subscribe::{
    DEFAULT_POINTS, DEFAULT_RATE_HZ, MAX_ID_CHARS, MAX_PLOTS, MAX_POINTS, MAX_RATE_HZ, MIN_POINTS,
    MIN_RATE_HZ,
};
use crate::shock::view::{time_axis, time_series};
use crate::views::{self, Axis, Role, Row as ReadingRow, Scale, Series, Status};
use hertzforge_mimo_twr::judge::{band_errors, BandError};
use serde_json::{json, Map, Value};
use std::collections::BTreeMap;
use std::sync::{Arc, OnceLock};

/// The quantities this service offers, in the order the result lists them.
pub const QUANTITIES: [&str; 16] = [
    "reference",
    "response",
    "control_error",
    "error",
    "envelope",
    "drive",
    "limit",
    "frf",
    "coherence",
    "condition",
    "prediction",
    "error_by_play",
    "law",
    "scope",
    "readings",
    "plays",
];

/// What a plot shows.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Quantity {
    Reference,
    Response,
    ControlError,
    Error,
    Envelope,
    Drive,
    Limit,
    Frf,
    Coherence,
    Condition,
    Prediction,
    ErrorByPlay,
    Law,
    Scope,
    Readings,
    Plays,
}

/// Which of the run's channels a per-channel plot draws.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Takes {
    /// A control or a monitor.
    Measured,
    /// A control.
    Control,
    /// A drive.
    Drive,
    /// A limit channel.
    Limit,
    /// A control or a limit channel.
    Identified,
    /// No channel.
    None,
}

impl Quantity {
    pub fn parse(name: &str) -> Option<Quantity> {
        Some(match name {
            "reference" => Quantity::Reference,
            "response" => Quantity::Response,
            "control_error" => Quantity::ControlError,
            "error" => Quantity::Error,
            "envelope" => Quantity::Envelope,
            "drive" => Quantity::Drive,
            "limit" => Quantity::Limit,
            "frf" => Quantity::Frf,
            "coherence" => Quantity::Coherence,
            "condition" => Quantity::Condition,
            "prediction" => Quantity::Prediction,
            "error_by_play" => Quantity::ErrorByPlay,
            "law" => Quantity::Law,
            "scope" => Quantity::Scope,
            "readings" => Quantity::Readings,
            "plays" => Quantity::Plays,
            _ => return None,
        })
    }

    pub fn name(self) -> &'static str {
        match self {
            Quantity::Reference => "reference",
            Quantity::Response => "response",
            Quantity::ControlError => "control_error",
            Quantity::Error => "error",
            Quantity::Envelope => "envelope",
            Quantity::Drive => "drive",
            Quantity::Limit => "limit",
            Quantity::Frf => "frf",
            Quantity::Coherence => "coherence",
            Quantity::Condition => "condition",
            Quantity::Prediction => "prediction",
            Quantity::ErrorByPlay => "error_by_play",
            Quantity::Law => "law",
            Quantity::Scope => "scope",
            Quantity::Readings => "readings",
            Quantity::Plays => "plays",
        }
    }

    /// The channels a plot of this quantity may name.
    pub fn takes(self) -> Takes {
        match self {
            Quantity::Reference | Quantity::Response | Quantity::Error => Takes::Measured,
            Quantity::ControlError | Quantity::Envelope | Quantity::Scope => Takes::Control,
            Quantity::Drive => Takes::Drive,
            Quantity::Limit => Takes::Limit,
            Quantity::Frf | Quantity::Coherence => Takes::Identified,
            _ => Takes::None,
        }
    }

    /// Whether `points` applies: the records along time and the scope.
    pub fn takes_points(self) -> bool {
        matches!(
            self,
            Quantity::Reference
                | Quantity::Response
                | Quantity::Error
                | Quantity::Envelope
                | Quantity::Drive
                | Quantity::Limit
                | Quantity::Scope
        )
    }
}

/// One plot of a subscription.
#[derive(Debug, Clone, PartialEq)]
pub struct Plot {
    pub id: String,
    pub quantity: Quantity,
    /// The channel table id a per-channel plot names; `None` draws the run's
    /// first channel of the kind the quantity takes, and the control error's controls furthest
    /// out.
    pub channel: Option<String>,
    /// Set for the quantities that take points only.
    pub points: Option<usize>,
}

/// What one connection asked to be sent, every default filled in.
#[derive(Debug, Clone, PartialEq)]
pub struct Subscription {
    pub rate_hz: f64,
    pub plots: Vec<Plot>,
}

impl Subscription {
    /// The least time between two frames.
    pub fn period(&self) -> std::time::Duration {
        std::time::Duration::from_secs_f64(1.0 / self.rate_hz)
    }
}

fn bad(param: &str, message: impl Into<String>) -> MethodError {
    MethodError::bad_params(param, message)
}

/// `mimo_twr.subscribe`'s params; `None` is the default subscription (no
/// `mimo_twr.data`).
pub fn parse(params: &Map<String, Value>) -> Result<Option<Subscription>, MethodError> {
    let default = match params.get("default") {
        None | Some(Value::Null) => false,
        Some(Value::Bool(b)) => *b,
        Some(_) => return Err(bad("default", "\"default\" is true or false")),
    };
    if let Some(k) = params
        .keys()
        .find(|k| !matches!(k.as_str(), "default" | "rate_hz" | "plots"))
    {
        return Err(bad(
            k,
            format!(
                "a subscription has a rate and its plots, or asks for the default; not \"{k}\""
            ),
        ));
    }
    if default {
        if params.get("plots").is_some_and(|p| !p.is_null()) {
            return Err(bad(
                "plots",
                "the default subscription takes no plots; send either \"default\": true or a \
                 list of plots",
            ));
        }
        return Ok(None);
    }
    let rate_hz = match params.get("rate_hz") {
        None | Some(Value::Null) => DEFAULT_RATE_HZ,
        Some(v) => match v.as_f64() {
            Some(x) if x.is_finite() && (MIN_RATE_HZ..=MAX_RATE_HZ).contains(&x) => x,
            _ => {
                return Err(bad(
                    "rate_hz",
                    format!(
                        "\"rate_hz\" is a number of frames per second from {} to {}",
                        num(MIN_RATE_HZ),
                        num(MAX_RATE_HZ)
                    ),
                ))
            }
        },
    };
    let list = match params.get("plots") {
        Some(Value::Array(a)) => a,
        None | Some(Value::Null) => {
            return Err(bad(
                "plots",
                "a subscription lists its plots (\"plots\", possibly empty), or asks for the \
                 default with \"default\": true",
            ))
        }
        Some(_) => return Err(bad("plots", "\"plots\" is a list")),
    };
    if list.len() > MAX_PLOTS {
        return Err(bad(
            "plots",
            format!(
                "a subscription holds at most {MAX_PLOTS} plots; {} were sent",
                list.len()
            ),
        ));
    }
    let mut plots: Vec<Plot> = Vec::with_capacity(list.len());
    for (i, p) in list.iter().enumerate() {
        let at = |field: &str| format!("plots[{i}].{field}");
        let o = p
            .as_object()
            .ok_or_else(|| bad(&format!("plots[{i}]"), "each plot is an object"))?;
        if let Some(k) = o
            .keys()
            .find(|k| !matches!(k.as_str(), "id" | "quantity" | "channel" | "points"))
        {
            return Err(bad(
                &at(k),
                format!(
                    "a plot has an id, a quantity and, as its quantity takes them, a channel \
                     and points; not \"{k}\""
                ),
            ));
        }
        let id = match o.get("id") {
            Some(Value::String(s)) if !s.is_empty() && s.chars().count() <= MAX_ID_CHARS => {
                s.clone()
            }
            _ => {
                return Err(bad(
                    &at("id"),
                    format!("a plot's \"id\" is text of 1 to {MAX_ID_CHARS} characters"),
                ))
            }
        };
        if plots.iter().any(|q| q.id == id) {
            return Err(bad(
                &at("id"),
                format!("the plot id \"{id}\" is used twice; each plot's id is its own"),
            ));
        }
        let quantity = match o.get("quantity") {
            Some(Value::String(s)) => Quantity::parse(s),
            _ => None,
        }
        .ok_or_else(|| {
            bad(
                &at("quantity"),
                format!("a plot's \"quantity\" is one of {}", QUANTITIES.join(", ")),
            )
        })?;
        let channel = match (quantity.takes(), o.get("channel")) {
            (_, None | Some(Value::Null)) => None,
            (Takes::None, Some(_)) => {
                return Err(bad(
                    &at("channel"),
                    format!("a {} plot names no channel", quantity.name()),
                ))
            }
            (_, Some(Value::String(s))) if !s.is_empty() => Some(s.clone()),
            (_, Some(_)) => {
                return Err(bad(
                    &at("channel"),
                    "a plot's \"channel\" is a channel table id, as text",
                ))
            }
        };
        let points = crate::twr::subscribe::parse_points(
            quantity.takes_points(),
            o.get("points"),
            &at("points"),
        )
        .map_err(|e| {
            if quantity.takes_points() {
                e
            } else {
                bad(
                    &at("points"),
                    "\"points\" applies to the reference, response, error, envelope, drive, \
                     limit and scope plots",
                )
            }
        })?;
        plots.push(Plot {
            id,
            quantity,
            channel,
            points,
        });
    }
    Ok(Some(Subscription { rate_hz, plots }))
}

fn quantities() -> Value {
    Value::Array(QUANTITIES.iter().map(|q| Value::from(*q)).collect())
}

/// The `mimo_twr.subscribe` result: the subscription with every default
/// filled in.
pub fn result_json(sub: Option<&Subscription>) -> Value {
    let Some(sub) = sub else {
        return json!({
            "default": true, "rate_hz": num(DEFAULT_RATE_HZ), "plots": null,
            "quantities": quantities(),
        });
    };
    let plots: Vec<Value> = sub
        .plots
        .iter()
        .map(|p| {
            let mut m = Map::new();
            m.insert("id".into(), Value::from(p.id.as_str()));
            m.insert("quantity".into(), Value::from(p.quantity.name()));
            if let Some(c) = &p.channel {
                m.insert("channel".into(), Value::from(c.as_str()));
            }
            if let Some(n) = p.points {
                m.insert("points".into(), Value::from(n));
            }
            Value::Object(m)
        })
        .collect();
    json!({
        "default": false,
        "rate_hz": num(sub.rate_hz),
        "plots": plots,
        "quantities": quantities(),
    })
}

/// The identification as the display draws it, on the identification's grid
/// from its first line above 0 Hz: for each control, then each limit channel,
/// the gain and phase to every drive and the multiple coherence; the
/// condition number by line.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct IdentFigures {
    pub freqs_hz: Vec<f64>,
    /// The controls, then the limit channels.
    pub channels: Vec<String>,
    /// `[channel][drive][line]`.
    pub gain: Vec<Vec<Vec<f64>>>,
    pub phase_deg: Vec<Vec<Vec<f64>>>,
    /// `[channel][line]`.
    pub coherence: Vec<Vec<f64>>,
    pub condition: Vec<f64>,
    pub coherence_floor: f64,
}

impl IdentFigures {
    /// The figures of the engine's identification model, for the run's
    /// controls and limit channels.
    pub fn of_model(
        m: &hertzforge_mimo_twr::Model,
        controls: &[String],
        limits: &[String],
        coherence_floor: f64,
    ) -> IdentFigures {
        let lines = m.lines();
        let freqs_hz: Vec<f64> = (1..lines).map(|k| k as f64 * m.grid_df_hz).collect();
        let mut f = IdentFigures {
            freqs_hz,
            coherence_floor,
            condition: m.condition.iter().skip(1).copied().collect(),
            ..IdentFigures::default()
        };
        for (stack, coh, ids) in [
            (&m.response, &m.coherence, controls),
            (&m.limit_response, &m.limit_coherence, limits),
        ] {
            let (nl, rows, cols) = stack.dims();
            let data = stack.data();
            for (r, id) in ids.iter().enumerate().take(rows) {
                let mut gain = Vec::with_capacity(cols);
                let mut phase = Vec::with_capacity(cols);
                for c in 0..cols {
                    let at = |k: usize| data[(k * rows + r) * cols + c];
                    gain.push((1..nl).map(|k| at(k).norm()).collect());
                    phase.push((1..nl).map(|k| at(k).arg().to_degrees()).collect());
                }
                f.channels.push(id.clone());
                f.gain.push(gain);
                f.phase_deg.push(phase);
                f.coherence.push(
                    coh.get(r * nl + 1..(r + 1) * nl)
                        .map_or_else(Vec::new, <[f64]>::to_vec),
                );
            }
        }
        f
    }
}

/// What the run keeps for its display, beyond its state and rows.
#[derive(Debug, Clone, Default)]
pub struct Figures {
    pub fs_hz: f64,
    pub record_len: usize,
    pub controls: Vec<String>,
    pub monitors: Vec<String>,
    pub limits: Vec<String>,
    pub drives: Vec<String>,
    /// Each channel's unit, by its channel table id.
    pub units: BTreeMap<String, String>,
    /// Each control's gate, percent.
    pub gates: Vec<f64>,
    pub band_hz: [f64; 2],
    /// The reference at full level as conditioned, `controls * record_len`.
    pub reference_full: Arc<Vec<f64>>,
    pub identification: Option<Arc<IdentFigures>>,
    /// The drive the last play played, `drives * record_len`, volts.
    pub drive: Option<Arc<Vec<f64>>>,
    /// Each monitor's reference at full level as conditioned, in monitor
    /// order; empty for a monitor given none.
    pub monitor_refs: Arc<Vec<Vec<f64>>>,
    /// What each control's envelope is drawn about, once the prediction has
    /// been made (and any hold answered).
    pub envelope: Option<Arc<EnvelopeFigures>>,
    /// Each limit channel's bounds, in limit order.
    pub limit_bounds: Vec<hertzforge_mimo_twr::LimitBound>,
    /// Each input's place in the station's read, by its channel table id.
    pub input_slots: BTreeMap<String, usize>,
    /// The last play's measured record, while it is kept.
    pub last: Option<Arc<hertzforge_mimo_twr::PlayRecord>>,
    /// The first frame of the section a play is judged over, and its length.
    pub section: [usize; 2],
    /// Each control's third-octave errors on the last play, worked out the first time they are
    /// drawn.
    pub last_errors: Arc<OnceLock<Vec<Vec<BandError>>>>,
}

/// What each control's envelope is drawn about, at full level, as the engine
/// watches it: the reference the control is judged against, the peak its
/// bands are a fraction of, and for a control widened at the hold how far
/// both bands grow at each frame.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct EnvelopeFigures {
    /// `controls * record_len`: each control's reference, or its reachable
    /// reference when it is judged against that.
    pub target_full: Vec<f64>,
    /// Each control's envelope peak at full level, in its units.
    pub peak_full: Vec<f64>,
    /// Each control's growth of both bands at each frame at full level;
    /// empty for none.
    pub widening_full: Vec<Vec<f64>>,
    pub alarm_frac: f64,
    pub abort_frac: f64,
    /// Each control's basis: `reference`, `reachable` or `widened`.
    pub basis: Vec<&'static str>,
}

/// The inputs the station last read and the station frame after the last,
/// for the scope of the play in flight.
pub struct ScopeNow {
    pub ring: crate::mimo_sine::time::Ring,
    pub end_frame: u64,
}

impl Figures {
    fn unit(&self, id: &str) -> &str {
        self.units.get(id).map_or("", String::as_str)
    }

    /// The channel a plot of `q` draws: the one it names when the run has it
    /// in that kind, the run's first of that kind when it names none.
    fn channel(&self, q: Quantity, named: Option<&str>) -> Option<(usize, String, Takes)> {
        let find = |list: &[String], kind: Takes| -> Option<(usize, String, Takes)> {
            match named {
                Some(n) => list
                    .iter()
                    .position(|c| c == n)
                    .map(|i| (i, n.to_owned(), kind)),
                None => list.first().map(|c| (0, c.clone(), kind)),
            }
        };
        match q.takes() {
            Takes::Measured => find(&self.controls, Takes::Control)
                .or_else(|| named.and_then(|_| find(&self.monitors, Takes::Measured))),
            Takes::Control => find(&self.controls, Takes::Control),
            Takes::Drive => find(&self.drives, Takes::Drive),
            Takes::Limit => find(&self.limits, Takes::Limit),
            Takes::Identified => find(&self.controls, Takes::Control).or_else(|| {
                named
                    .and_then(|_| find(&self.limits, Takes::Limit))
                    .map(|(i, c, k)| (self.controls.len() + i, c, k))
            }),
            Takes::None => None,
        }
    }
}

/// What a `mimo_twr.data` frame is assembled from.
pub struct DataContext<'a> {
    pub view: &'a MtView,
    pub figures: &'a Figures,
    pub rows: &'a [Value],
    /// The station's last inputs while a play is in flight, else `None`.
    pub scope: Option<&'a ScopeNow>,
}

fn time_x() -> Axis {
    Axis::new("Time", Some("s"), Scale::Linear)
}

fn freq_x() -> Axis {
    Axis::new("Frequency", Some("Hz"), Scale::Log)
}

fn db(x: f64) -> f64 {
    10f64.powf(x / 20.0)
}

/// The level the reference is drawn at: the last play's rung, else the
/// ladder's first, else full level.
fn level_db(v: &MtView) -> f64 {
    v.level_db
        .or_else(|| v.levels_db.first().copied())
        .unwrap_or(0.0)
}

fn reference_view(
    f: &Figures,
    v: &MtView,
    c: usize,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let n = f.record_len;
    let s = db(level_db(v));
    let col = f.reference_full.get(c * n..(c + 1) * n)?;
    let y: Vec<f64> = col.iter().map(|x| x * s).collect();
    Some(views::spectrum(
        arrays,
        "Reference",
        &time_x(),
        &Axis::new("Reference", Some(f.unit(id)), Scale::Linear),
        vec![time_series(
            "Reference",
            Role::Reference,
            time_axis(0, n, f.fs_hz),
            &y,
            points,
        )],
        Some("time"),
    ))
}

/// A monitor's reference at the rung over the record.
fn monitor_reference_view(
    f: &Figures,
    v: &MtView,
    m: usize,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let col = f.monitor_refs.get(m).filter(|c| !c.is_empty())?;
    let s = db(level_db(v));
    let y: Vec<f64> = col.iter().map(|x| x * s).collect();
    Some(views::spectrum(
        arrays,
        "Reference",
        &time_x(),
        &Axis::new("Reference", Some(f.unit(id)), Scale::Linear),
        vec![time_series(
            "Reference",
            Role::Reference,
            time_axis(0, y.len(), f.fs_hz),
            &y,
            points,
        )],
        Some("time"),
    ))
}

/// Control `c`'s target at gain `s`: what it is judged against (its
/// reference, or its reachable reference), and the series' name.
fn target_at(f: &Figures, c: usize, n: usize, s: f64) -> Option<(Vec<f64>, &'static str)> {
    let (src, name) = match &f.envelope {
        Some(e) if e.target_full.len() >= (c + 1) * n => (
            &e.target_full[..],
            if e.basis.get(c) == Some(&"reachable") {
                "Reachable reference"
            } else {
                "Reference"
            },
        ),
        _ => (&f.reference_full[..], "Reference"),
    };
    src.get(c * n..(c + 1) * n)
        .map(|x| (x.iter().map(|v| v * s).collect(), name))
}

/// The record of `id` among `ids` in `data` (`ids.len() * n`).
fn slice_of<'a>(ids: &[String], data: &'a [f64], n: usize, id: &str) -> Option<&'a [f64]> {
    let k = ids.iter().position(|x| x == id)?;
    data.get(k * n..(k + 1) * n)
}

fn time_view(
    f: &Figures,
    title: &str,
    id: &str,
    series: Vec<Series>,
    arrays: &mut Arrays,
) -> Value {
    views::spectrum(
        arrays,
        title,
        &time_x(),
        &Axis::new(title, Some(f.unit(id)), Scale::Linear),
        series,
        Some("time"),
    )
}

/// **Response**: control `c`'s measured record in `rec` with its target at
/// the play's rung.
pub fn response_view(
    f: &Figures,
    rec: &hertzforge_mimo_twr::PlayRecord,
    c: usize,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let n = rec.record_len;
    let y = slice_of(&rec.control_ids, &rec.controls, n, id)?;
    let (r, name) = target_at(f, c, n, db(rec.rung_db))?;
    let t = || time_axis(0, n, rec.fs_hz);
    Some(time_view(
        f,
        "Response",
        id,
        vec![
            time_series("Response", Role::Measured, t(), y, points),
            time_series(name, Role::Reference, t(), &r, points),
        ],
        arrays,
    ))
}

/// **Control Error**: each control's response over its target on the last play by third-octave band,
/// dB, as the play's spectral error is judged: control `only`, or the ones furthest out. Its gates
/// and limits are on the record, not by frequency, so none is drawn.
fn control_error_view(f: &Figures, only: Option<usize>, arrays: &mut Arrays) -> Option<Value> {
    let rec = f.last.as_deref()?;
    let all = f.last_errors.get_or_init(|| band_errors_of(f, rec));
    let center = |b: &BandError| (b.lo_hz * b.hi_hz).sqrt();
    let points: Vec<f64> = all.first()?.iter().map(center).collect();
    let errors: Vec<Vec<f64>> = (all.iter())
        .map(|bands| {
            (bands.iter().map(|b| b.error_db))
                .map(|e| if e.is_finite() { e } else { f64::NAN })
                .collect()
        })
        .collect();
    let shown = match only {
        Some(c) => vec![c],
        None => views::furthest_out(&errors.iter().map(Vec::as_slice).collect::<Vec<_>>(), &[]),
    };
    Some(views::control_error(
        arrays,
        views::ControlError {
            x: Axis::new("Frequency", Some("Hz"), Scale::Log),
            link: "frequency",
            points: &points,
            binned: false,
            controls: (shown.iter())
                .filter_map(|c| {
                    Some((
                        format!("Control {}", f.controls.get(*c)?),
                        errors.get(*c)?.clone(),
                    ))
                })
                .collect(),
            parts: Vec::new(),
            held: Vec::new(),
            bounds: Vec::new(),
        },
    ))
}

/// Each control's third-octave errors on `rec`, over the section it was judged on; none when a
/// record is missing.
fn band_errors_of(f: &Figures, rec: &hertzforge_mimo_twr::PlayRecord) -> Vec<Vec<BandError>> {
    let n = rec.record_len;
    let [a, len] = f.section;
    (f.controls.iter().enumerate())
        .map(|(c, id)| {
            let y = slice_of(&rec.control_ids, &rec.controls, n, id)?;
            let (r, _) = target_at(f, c, n, db(rec.rung_db))?;
            band_errors(
                r.get(a..a + len)?,
                y.get(a..a + len)?,
                rec.fs_hz,
                (f.band_hz[0], f.band_hz[1]),
            )
        })
        .collect::<Option<_>>()
        .unwrap_or_default()
}

/// **Error**: control `c`'s measured record less its target.
pub fn error_view(
    f: &Figures,
    rec: &hertzforge_mimo_twr::PlayRecord,
    c: usize,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let n = rec.record_len;
    let y = slice_of(&rec.control_ids, &rec.controls, n, id)?;
    let (r, _) = target_at(f, c, n, db(rec.rung_db))?;
    let e: Vec<f64> = y.iter().zip(&r).map(|(a, b)| a - b).collect();
    Some(time_view(
        f,
        "Error",
        id,
        vec![time_series(
            "Error",
            Role::Measured,
            time_axis(0, n, rec.fs_hz),
            &e,
            points,
        )],
        arrays,
    ))
}

/// Control `c`'s alarm and abort bands at gain `s`, about its target, each
/// as (low, high): a fraction of its envelope peak, grown at each frame by
/// its widening when it was widened at the hold.
pub fn envelope_bands(
    e: &EnvelopeFigures,
    c: usize,
    n: usize,
    s: f64,
) -> Option<[(Vec<f64>, Vec<f64>); 2]> {
    let r = e.target_full.get(c * n..(c + 1) * n)?;
    let pk = e.peak_full.get(c).copied()? * s;
    let grow = e.widening_full.get(c).filter(|w| w.len() == n);
    let band = |frac: f64| -> (Vec<f64>, Vec<f64>) {
        (0..n)
            .map(|i| {
                let b = frac * pk + grow.map_or(0.0, |w| w[i] * s);
                (r[i] * s - b, r[i] * s + b)
            })
            .unzip()
    };
    Some([band(e.alarm_frac), band(e.abort_frac)])
}

/// **Envelope**: control `c`'s measured record with its alarm and abort
/// bands at the play's rung, as the watch judged it.
pub fn envelope_view(
    f: &Figures,
    rec: &hertzforge_mimo_twr::PlayRecord,
    c: usize,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let n = rec.record_len;
    let y = slice_of(&rec.control_ids, &rec.controls, n, id)?;
    let e = f.envelope.as_ref()?;
    let [(alo, ahi), (blo, bhi)] = envelope_bands(e, c, n, db(rec.rung_db))?;
    let t = || time_axis(0, n, rec.fs_hz);
    Some(time_view(
        f,
        "Envelope",
        id,
        vec![
            time_series("Response", Role::Measured, t(), y, points),
            time_series("Alarm high", Role::Tolerance, t(), &ahi, points),
            time_series("Alarm low", Role::Tolerance, t(), &alo, points),
            time_series("Abort high", Role::Abort, t(), &bhi, points),
            time_series("Abort low", Role::Abort, t(), &blo, points),
        ],
        arrays,
    ))
}

/// The running rms about the mean over `w` frames, at each frame.
fn running_rms(y: &[f64], w: usize) -> Vec<f64> {
    let m = y.iter().sum::<f64>() / y.len().max(1) as f64;
    let w = w.max(1);
    let mut acc = 0.0;
    y.iter()
        .enumerate()
        .map(|(i, v)| {
            acc += (v - m) * (v - m);
            if i >= w {
                acc -= (y[i - w] - m) * (y[i - w] - m);
            }
            (acc.max(0.0) / (i + 1).min(w) as f64).sqrt()
        })
        .collect()
}

/// **Limit**: limit channel `l`'s measured record with its bounds: the peak
/// bound about its mean, and its running rms against the rms bound.
pub fn limit_view(
    f: &Figures,
    rec: &hertzforge_mimo_twr::PlayRecord,
    l: usize,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let n = rec.record_len;
    let y = slice_of(&rec.limit_ids, &rec.limits, n, id)?;
    let t = || time_axis(0, n, rec.fs_hz);
    let mut series = vec![time_series("Limit", Role::Measured, t(), y, points)];
    if let Some(b) = f.limit_bounds.get(l) {
        let m = y.iter().sum::<f64>() / n.max(1) as f64;
        if let Some(p) = b.peak {
            series.push(time_series(
                "Peak bound high",
                Role::Abort,
                t(),
                &vec![m + p; n],
                points,
            ));
            series.push(time_series(
                "Peak bound low",
                Role::Abort,
                t(),
                &vec![m - p; n],
                points,
            ));
        }
        if let Some(r) = b.running_rms {
            let w = (b.rms_window_s * rec.fs_hz).round() as usize;
            series.push(time_series(
                "Running rms",
                Role::Other,
                t(),
                &running_rms(y, w),
                points,
            ));
            series.push(time_series(
                "Rms bound",
                Role::Abort,
                t(),
                &vec![r; n],
                points,
            ));
        }
    }
    Some(time_view(f, "Limit", id, series, arrays))
}

/// **Drive**: drive `id` as `rec` played it, volts.
pub fn record_drive_view(
    rec: &hertzforge_mimo_twr::PlayRecord,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let n = rec.record_len;
    let y = slice_of(&rec.drive_ids, &rec.drives, n, id)?;
    Some(views::spectrum(
        arrays,
        "Drive",
        &time_x(),
        &Axis::new("Drive", Some("V"), Scale::Linear),
        vec![time_series(
            "Drive",
            Role::Drive,
            time_axis(0, n, rec.fs_hz),
            y,
            points,
        )],
        Some("time"),
    ))
}

/// **Scope**: control `id` as the station last read it during the play in
/// flight, on the station's clock.
fn scope_view(
    f: &Figures,
    sc: &ScopeNow,
    id: &str,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Option<Value> {
    let slot = *f.input_slots.get(id)?;
    let y: Vec<f64> = sc
        .ring
        .last(slot, crate::mimo_sine::time::RING_FRAMES)
        .into_iter()
        .map(f64::from)
        .collect();
    if y.is_empty() || f.fs_hz <= 0.0 {
        return None;
    }
    let first = sc.end_frame.saturating_sub(y.len() as u64) as i64;
    Some(time_view(
        f,
        "Scope",
        id,
        vec![time_series(
            "Scope",
            Role::Measured,
            time_axis(first, y.len(), f.fs_hz),
            &y,
            points,
        )],
        arrays,
    ))
}

/// The views of `mimo_twr.record` for one play's record: each control's
/// response, each limit channel, then each drive.
pub fn record_views(
    f: &Figures,
    rec: &hertzforge_mimo_twr::PlayRecord,
    points: Option<usize>,
    arrays: &mut Arrays,
) -> Vec<Value> {
    let mut out = Vec::new();
    for (c, id) in rec.control_ids.iter().enumerate() {
        out.extend(response_view(f, rec, c, id, points, arrays));
    }
    for (l, id) in rec.limit_ids.iter().enumerate() {
        out.extend(limit_view(f, rec, l, id, points, arrays));
    }
    for id in &rec.drive_ids {
        out.extend(record_drive_view(rec, id, points, arrays));
    }
    out
}

fn drive_view(f: &Figures, d: usize, points: Option<usize>, arrays: &mut Arrays) -> Option<Value> {
    let n = f.record_len;
    let drive = f.drive.as_ref()?;
    let y = drive.get(d * n..(d + 1) * n)?;
    Some(views::spectrum(
        arrays,
        "Drive",
        &time_x(),
        &Axis::new("Drive", Some("V"), Scale::Linear),
        vec![time_series(
            "Drive",
            Role::Drive,
            time_axis(0, n, f.fs_hz),
            y,
            points,
        )],
        Some("time"),
    ))
}

fn frf_views(f: &Figures, k: usize, id: &str, arrays: &mut Arrays) -> Vec<Value> {
    let Some(ident) = f.identification.as_ref() else {
        return Vec::new();
    };
    let (Some(gain), Some(phase)) = (ident.gain.get(k), ident.phase_deg.get(k)) else {
        return Vec::new();
    };
    let named = |rows: &[Vec<f64>]| -> Vec<Series> {
        rows.iter()
            .enumerate()
            .map(|(d, y)| {
                Series::new(
                    &format!("To drive {}", f.drives.get(d).map_or("", String::as_str)),
                    Role::Measured,
                    ident.freqs_hz.clone(),
                    y.clone(),
                )
            })
            .collect()
    };
    let unit = format!("{}/V", f.unit(id));
    let phase = phase_where_heard(gain, phase);
    vec![
        views::spectrum(
            arrays,
            "Identification Gain",
            &freq_x(),
            &Axis::new("Gain", Some(&unit), Scale::Log),
            named(gain),
            Some("frequency"),
        ),
        views::spectrum(
            arrays,
            "Identification Phase",
            &freq_x(),
            &Axis::new("Phase", Some("deg"), Scale::Linear),
            named(&phase),
            Some("frequency"),
        ),
    ]
}

/// The fraction of a line's largest gain to a channel under which a path's
/// phase is not drawn: 40 dB down.
const PHASE_FLOOR: f64 = 0.01;

/// Each drive's phase to a channel, left out (NaN) on a line where that
/// path's gain is under `PHASE_FLOOR` of the line's largest. A path the
/// channel barely hears has the noise's phase, which spans the whole range:
/// on a decoupled four by four (the NI loopback, 2026-12-13) the twelve
/// unheard paths drew a solid band over the four that carry the drive.
fn phase_where_heard(gain: &[Vec<f64>], phase: &[Vec<f64>]) -> Vec<Vec<f64>> {
    let lines = gain.iter().map(Vec::len).max().unwrap_or(0);
    let most: Vec<f64> = (0..lines)
        .map(|i| {
            gain.iter()
                .filter_map(|g| g.get(i).copied())
                .filter(|g| g.is_finite())
                .fold(0.0, f64::max)
        })
        .collect();
    phase
        .iter()
        .zip(gain)
        .map(|(p, g)| {
            p.iter()
                .enumerate()
                .map(|(i, &v)| match (g.get(i), most.get(i)) {
                    (Some(&gi), Some(&m)) if m > 0.0 && gi >= PHASE_FLOOR * m => v,
                    _ => f64::NAN,
                })
                .collect()
        })
        .collect()
}

#[cfg(test)]
mod phase_tests {
    use super::*;

    #[test]
    fn a_path_forty_db_under_the_lines_strongest_has_no_phase_drawn() {
        let gain = vec![vec![1.0, 0.5, 0.0], vec![0.001, 0.4, 0.0]];
        let phase = vec![vec![10.0, 20.0, 30.0], vec![-170.0, 25.0, 35.0]];
        let out = phase_where_heard(&gain, &phase);
        assert_eq!(out[0][..2], [10.0, 20.0]);
        assert!(out[1][0].is_nan(), "a path at -60 dB is left out");
        assert_eq!(out[1][1], 25.0);
        assert!(
            out[0][2].is_nan() && out[1][2].is_nan(),
            "a line no path hears is left out"
        );
    }
}

fn ends(x: &[f64]) -> Vec<f64> {
    vec![
        x.first().copied().unwrap_or(0.0),
        x.last().copied().unwrap_or(0.0),
    ]
}

fn coherence_view(f: &Figures, k: usize, arrays: &mut Arrays) -> Option<Value> {
    let ident = f.identification.as_ref()?;
    let coh = ident.coherence.get(k)?;
    Some(views::spectrum(
        arrays,
        "Coherence",
        &freq_x(),
        &Axis::new("Coherence", None, Scale::Linear),
        vec![
            Series::new(
                "Coherence",
                Role::Measured,
                ident.freqs_hz.clone(),
                coh.clone(),
            ),
            Series::new(
                "Coherence floor",
                Role::Tolerance,
                ends(&ident.freqs_hz),
                vec![ident.coherence_floor; 2],
            ),
        ],
        Some("frequency"),
    ))
}

fn condition_view(f: &Figures, arrays: &mut Arrays) -> Option<Value> {
    let ident = f.identification.as_ref()?;
    let [lo, hi] = f.band_hz;
    let (x, y): (Vec<f64>, Vec<f64>) = ident
        .freqs_hz
        .iter()
        .zip(&ident.condition)
        .filter(|(fr, c)| **fr >= lo && **fr <= hi && c.is_finite())
        .map(|(fr, c)| (*fr, *c))
        .unzip();
    Some(views::spectrum(
        arrays,
        "Conditioning",
        &freq_x(),
        &Axis::new("Condition number", None, Scale::Log),
        vec![Series::new("Condition number", Role::Measured, x, y)],
        Some("frequency"),
    ))
}

fn text(v: &Value) -> String {
    match v {
        Value::Null => String::new(),
        Value::String(s) => s.clone(),
        Value::Bool(b) => if *b { "yes" } else { "no" }.to_owned(),
        other => other.to_string(),
    }
}

fn prediction_view(v: &MtView) -> Option<Value> {
    let p = v.prediction.as_ref()?;
    let mut rows: Vec<Value> = Vec::new();
    for c in p["controls"].as_array().into_iter().flatten() {
        rows.push(json!([
            text(&c["channel"]),
            "control",
            text(&c["unreachable_pct"]),
            text(&c["gate_pct"]),
            text(&c["held"]),
            "",
            "",
            ""
        ]));
    }
    for d in p["drives"].as_array().into_iter().flatten() {
        rows.push(json!([
            text(&d["channel"]),
            "drive",
            "",
            "",
            "",
            text(&d["peak_v"]),
            text(&d["rms_v"]),
            text(&d["ceiling_v"])
        ]));
    }
    Some(json!({
        "view": "table",
        "title": "Prediction",
        "columns": ["Channel", "Kind", "Unreachable (%)", "Gate (%)", "Held", "Peak (V)",
                    "Rms (V)", "Ceiling (V)"],
        "rows": rows,
    }))
}

fn error_by_play_view(f: &Figures, rows: &[Value], arrays: &mut Arrays) -> Option<Value> {
    if rows.is_empty() {
        return None;
    }
    let x: Vec<f64> = rows
        .iter()
        .map(|r| r["index"].as_f64().map_or(f64::NAN, |i| i + 1.0))
        .collect();
    let mut series: Vec<Series> = f
        .controls
        .iter()
        .enumerate()
        .map(|(c, id)| {
            let y: Vec<f64> = rows
                .iter()
                .map(|r| {
                    r["verdict"]["controls"][c]["rms_error_pct"]
                        .as_f64()
                        .unwrap_or(f64::NAN)
                })
                .collect();
            Series::new(&format!("Control {id}"), Role::Measured, x.clone(), y)
        })
        .collect();
    for (id, g) in f.controls.iter().zip(&f.gates) {
        series.push(Series::new(
            &format!("Gate {id}"),
            Role::Tolerance,
            ends(&x),
            vec![*g; 2],
        ));
    }
    Some(views::spectrum(
        arrays,
        "Convergence",
        &Axis::new("Play", None, Scale::Linear),
        &Axis::new("Error", Some("%"), Scale::Log),
        series,
        None,
    ))
}

fn law_views(v: &MtView, rows: &[Value], arrays: &mut Arrays) -> Vec<Value> {
    let called: Vec<&Value> = rows.iter().filter(|r| r["law"].is_object()).collect();
    if called.is_empty() {
        return Vec::new();
    }
    let mut keys: Vec<String> = Vec::new();
    for r in &called {
        for k in r["law"]["values"]
            .as_object()
            .into_iter()
            .flat_map(Map::keys)
        {
            if !keys.contains(k) {
                keys.push(k.clone());
            }
        }
    }
    let x: Vec<f64> = called
        .iter()
        .map(|r| r["index"].as_f64().map_or(f64::NAN, |i| i + 1.0))
        .collect();
    let series: Vec<Series> = keys
        .iter()
        .map(|k| {
            let y = called
                .iter()
                .map(|r| r["law"]["values"][k].as_f64().unwrap_or(f64::NAN))
                .collect();
            Series::new(k, Role::Measured, x.clone(), y)
        })
        .collect();
    let law = views::spectrum(
        arrays,
        "Law",
        &Axis::new("Play", None, Scale::Linear),
        &Axis::new("Value", None, Scale::Linear),
        series,
        None,
    );
    let last = called.last().map_or(&Value::Null, |r| &r["law"]["values"]);
    let mut out: Vec<ReadingRow> = keys
        .iter()
        .filter_map(|k| {
            last[k]
                .as_f64()
                .map(|x| ReadingRow::number(k, x, None, Status::Info))
        })
        .collect();
    out.push(ReadingRow::number(
        "Unusable calls in a row",
        f64::from(v.misses),
        None,
        if v.misses == 0 {
            Status::Pass
        } else {
            Status::Warn
        },
    ));
    vec![law, reading("Law Values", out)]
}

/// A `reading` view whose numbers are written as the binary frames' headers
/// write them: a whole number as an integer, so every language's writer gives
/// the same bytes.
fn reading(title: &str, rows: Vec<ReadingRow>) -> Value {
    let rows: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            let mut e = Map::new();
            e.insert("label".into(), Value::from(r.label));
            e.insert(
                "value".into(),
                match r.value {
                    views::RowValue::Number(x) => num(x),
                    views::RowValue::Text(s) => Value::from(s),
                },
            );
            e.insert("unit".into(), r.unit.map_or(Value::Null, Value::from));
            e.insert("status".into(), Value::from(r.status.as_str()));
            Value::Object(e)
        })
        .collect();
    json!({"view": "reading", "title": title, "rows": rows})
}

/// The run's numbers, as a reading.
pub fn readings_view(v: &MtView, gate_pct: f64) -> Value {
    let mut rows = Vec::new();
    if let Some(l) = v.level_db {
        rows.push(ReadingRow::number("Level", l, Some("dB"), Status::Info));
    }
    rows.push(ReadingRow::number(
        "Plays",
        v.plays.done as f64,
        None,
        Status::Info,
    ));
    if let Some(p) = &v.last_play {
        if let Some(e) = p["verdict"]["global_rms_error_pct"].as_f64() {
            let passed = p["verdict"]["passed"] == true;
            rows.push(ReadingRow::number(
                "Last error",
                views::round_to(e, 3),
                Some("%"),
                if passed { Status::Pass } else { Status::Info },
            ));
        }
    }
    rows.push(ReadingRow::number(
        "Gate",
        gate_pct,
        Some("%"),
        Status::Info,
    ));
    if let Some(t) = v.t_s {
        rows.push(ReadingRow::number(
            "Station time",
            views::round_to(t, 3),
            Some("s"),
            Status::Info,
        ));
    }
    reading("Run", rows)
}

/// The Plays table.
pub fn plays_view(rows: &[Value]) -> Value {
    let body: Vec<Value> = rows
        .iter()
        .map(|r| {
            let peak = r["drive_vpk"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_f64)
                .fold(f64::NAN, f64::max);
            json!([
                r["index"]
                    .as_u64()
                    .map_or_else(String::new, |i| (i + 1).to_string()),
                text(&r["kind"]),
                text(&r["rung_db"]),
                text(&r["plays_at_rung"]),
                text(&r["verdict"]["global_rms_error_pct"]),
                text(&r["verdict"]["passed"]),
                if peak.is_finite() {
                    text(&num(peak))
                } else {
                    String::new()
                },
                text(&r["limited"]),
                text(&r["trip"]["kind"]),
            ])
        })
        .collect();
    json!({
        "view": "table",
        "title": "Plays",
        "columns": ["Play", "Kind", "Rung (dB)", "At rung", "Global error (%)", "Passed",
                    "Drive peak (V)", "Limited", "Trip"],
        "rows": body,
    })
}

/// The views of one plot. A plot is empty until there is something to draw:
/// `reference` until the run is configured, `drive` until a play has been
/// played, `frf`, `coherence` and `condition` until identification has ended,
/// `prediction` until the prediction is made, `error_by_play` and `law` until
/// a play has been judged and the law called. `response`, `control_error`, `error`,
/// `envelope` and `limit` draw the last play's measured record once a play has left one
/// (a play the watch or the station cut short leaves none), and `scope` the
/// control as the station reads it while a play is in flight.
pub fn plot_views(p: &Plot, ctx: &DataContext<'_>, arrays: &mut Arrays) -> Vec<Value> {
    let f = ctx.figures;
    let v = ctx.view;
    let ch = f.channel(p.quantity, p.channel.as_deref());
    let one = |x: Option<Value>| x.map_or_else(Vec::new, |v| vec![v]);
    match p.quantity {
        Quantity::Reference => match ch {
            Some((c, id, Takes::Control)) => one(reference_view(f, v, c, &id, p.points, arrays)),
            Some((m, id, Takes::Measured)) => {
                one(monitor_reference_view(f, v, m, &id, p.points, arrays))
            }
            _ => Vec::new(),
        },
        Quantity::Drive => match (ch, f.last.as_deref()) {
            (Some((_, id, _)), Some(rec)) => one(record_drive_view(rec, &id, p.points, arrays)),
            (Some((d, _, _)), None) => one(drive_view(f, d, p.points, arrays)),
            (None, _) => Vec::new(),
        },
        Quantity::Frf => match ch {
            Some((k, id, _)) => frf_views(f, k, &id, arrays),
            None => Vec::new(),
        },
        Quantity::Coherence => match ch {
            Some((k, _, _)) => one(coherence_view(f, k, arrays)),
            None => Vec::new(),
        },
        Quantity::Condition => one(condition_view(f, arrays)),
        Quantity::Prediction => one(prediction_view(v)),
        Quantity::ControlError => match (&p.channel, ch) {
            (Some(_), None) => Vec::new(),
            (named, ch) => one(control_error_view(
                f,
                ch.filter(|_| named.is_some()).map(|c| c.0),
                arrays,
            )),
        },
        Quantity::ErrorByPlay => one(error_by_play_view(f, ctx.rows, arrays)),
        Quantity::Law => law_views(v, ctx.rows, arrays),
        Quantity::Readings => {
            let gate = f.gates.first().copied().unwrap_or(f64::NAN);
            vec![readings_view(v, gate)]
        }
        Quantity::Plays => vec![plays_view(ctx.rows)],
        Quantity::Response | Quantity::Error | Quantity::Envelope => {
            match (ch, f.last.as_deref()) {
                (Some((c, id, Takes::Control)), Some(rec)) => one(match p.quantity {
                    Quantity::Response => response_view(f, rec, c, &id, p.points, arrays),
                    Quantity::Error => error_view(f, rec, c, &id, p.points, arrays),
                    _ => envelope_view(f, rec, c, &id, p.points, arrays),
                }),
                _ => Vec::new(),
            }
        }
        Quantity::Limit => match (ch, f.last.as_deref()) {
            (Some((l, id, _)), Some(rec)) => one(limit_view(f, rec, l, &id, p.points, arrays)),
            _ => Vec::new(),
        },
        Quantity::Scope => match (ch, ctx.scope) {
            (Some((_, id, _)), Some(sc)) => one(scope_view(f, sc, &id, p.points, arrays)),
            _ => Vec::new(),
        },
    }
}

/// The `mimo_twr.data` message data for `sub`: the live fields and each plot.
pub fn data_json(ctx: &DataContext<'_>, sub: &Subscription, arrays: &mut Arrays) -> Value {
    let mut m = match super::view::live_json(ctx.view, Vec::new()) {
        Value::Object(m) => m,
        _ => Map::new(),
    };
    m.remove("views");
    let plots: Vec<Value> = sub
        .plots
        .iter()
        .map(|p| {
            let mut e = Map::new();
            e.insert("id".into(), Value::from(p.id.as_str()));
            e.insert("quantity".into(), Value::from(p.quantity.name()));
            if let Some(c) = &p.channel {
                e.insert("channel".into(), Value::from(c.as_str()));
            }
            e.insert("views".into(), Value::Array(plot_views(p, ctx, arrays)));
            Value::Object(e)
        })
        .collect();
    m.insert("plots".into(), Value::Array(plots));
    Value::Object(m)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn params(v: Value) -> Map<String, Value> {
        v.as_object().unwrap().clone()
    }

    #[test]
    fn mimo_twr_a_plot_names_a_channel_only_where_its_quantity_takes_one() {
        let s = parse(&params(json!({"plots": [
            {"id": "r", "quantity": "reference", "channel": "1"},
            {"id": "d", "quantity": "drive", "channel": "5", "points": 512},
            {"id": "c", "quantity": "condition"},
            {"id": "f", "quantity": "frf"},
        ]})))
        .unwrap()
        .unwrap();
        assert_eq!(s.plots[0].channel.as_deref(), Some("1"));
        assert_eq!(s.plots[0].points, Some(DEFAULT_POINTS));
        assert_eq!(s.plots[1].points, Some(512));
        assert_eq!(s.plots[2].points, None);
        assert_eq!(s.plots[3].channel, None);
        for bad in [
            json!({"plots": [{"id": "c", "quantity": "condition", "channel": "1"}]}),
            json!({"plots": [{"id": "c", "quantity": "plays", "channel": "1"}]}),
            json!({"plots": [{"id": "f", "quantity": "frf", "points": 512}]}),
            json!({"plots": [{"id": "r", "quantity": "reference", "channel": 1}]}),
            json!({"plots": [{"id": "r", "quantity": "reference", "points": 10}]}),
            json!({"plots": [{"id": "r", "quantity": "target"}]}),
            json!({"plots": [{"id": "r", "quantity": "drive"}, {"id": "r", "quantity": "law"}]}),
            json!({"rate_hz": 20, "plots": []}),
            json!({"default": true, "plots": []}),
            json!({"plots": [], "speed": 2}),
        ] {
            let e = parse(&params(bad.clone())).unwrap_err();
            assert_eq!(e.reason, Some("bad_params"), "{bad}");
        }
        assert!(parse(&params(json!({"default": true}))).unwrap().is_none());
    }

    fn figures() -> Figures {
        Figures {
            fs_hz: 4.0,
            record_len: 4,
            controls: vec!["1".into(), "2".into()],
            monitors: vec!["3".into()],
            limits: vec!["4".into()],
            drives: vec!["5".into(), "6".into()],
            reference_full: Arc::new(vec![0.0, 1.0, -1.0, 0.0, 0.0, 2.0, -2.0, 0.0]),
            ..Figures::default()
        }
    }

    #[test]
    fn mimo_twr_a_plot_draws_the_channel_it_names_in_the_kind_its_quantity_takes() {
        let f = figures();
        let at = |q: &str, c: Option<&str>| {
            f.channel(Quantity::parse(q).unwrap(), c)
                .map(|(i, id, _)| (i, id))
        };
        assert_eq!(at("reference", None), Some((0, "1".into())));
        assert_eq!(at("reference", Some("2")), Some((1, "2".into())));
        assert_eq!(at("reference", Some("3")), Some((0, "3".into())));
        assert_eq!(at("reference", Some("5")), None);
        assert_eq!(at("drive", None), Some((0, "5".into())));
        assert_eq!(at("drive", Some("6")), Some((1, "6".into())));
        assert_eq!(at("drive", Some("1")), None);
        assert_eq!(at("frf", Some("4")), Some((2, "4".into())));
        assert_eq!(at("envelope", Some("3")), None);
        assert_eq!(at("limit", None), Some((0, "4".into())));
    }

    #[test]
    fn mimo_twr_the_envelope_grows_a_widened_control_by_its_unreachable_part_only() {
        let e = EnvelopeFigures {
            target_full: vec![0.0, 1.0, -1.0, 0.0, 0.0, 2.0, -2.0, 0.0],
            peak_full: vec![1.0, 2.0],
            widening_full: vec![Vec::new(), vec![0.0, 0.5, 0.25, 0.0]],
            alarm_frac: 0.25,
            abort_frac: 0.5,
            basis: vec!["reference", "widened"],
        };
        let [(alo, ahi), (blo, bhi)] = envelope_bands(&e, 0, 4, 1.0).unwrap();
        assert_eq!(ahi, vec![0.25, 1.25, -0.75, 0.25]);
        assert_eq!(alo, vec![-0.25, 0.75, -1.25, -0.25]);
        assert_eq!(bhi[1], 1.5);
        assert_eq!(blo[1], 0.5);
        // At half the level both the band and the growth halve.
        let [(_, ahi), (_, bhi)] = envelope_bands(&e, 1, 4, 0.5).unwrap();
        assert_eq!(ahi, vec![0.25, 1.5, -0.625, 0.25]);
        assert_eq!(bhi, vec![0.5, 1.75, -0.375, 0.5]);
        assert!(envelope_bands(&e, 2, 4, 1.0).is_none());
    }
}
