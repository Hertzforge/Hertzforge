//! Builders for the viz kit's `spectrum` and `reading` views (schema/PROTOCOL.md,
//! "Views"). Keys are written in contract order; series data is attached to an
//! [`Arrays`] set as `f64` vectors and referenced from the view.

use crate::codec::Arrays;
use serde_json::{Map, Value};

/// Axis scale.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Scale {
    Log,
    Linear,
}

impl Scale {
    pub fn as_str(self) -> &'static str {
        match self {
            Scale::Log => "log",
            Scale::Linear => "linear",
        }
    }
}

/// A plot axis.
#[derive(Debug, Clone, PartialEq)]
pub struct Axis {
    pub label: String,
    pub unit: Option<String>,
    pub scale: Scale,
}

impl Axis {
    pub fn new(label: &str, unit: Option<&str>, scale: Scale) -> Axis {
        Axis {
            label: label.to_owned(),
            unit: unit.map(str::to_owned),
            scale,
        }
    }

    pub fn to_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("label".into(), Value::from(self.label.as_str()));
        m.insert(
            "unit".into(),
            self.unit.as_deref().map_or(Value::Null, Value::from),
        );
        m.insert("scale".into(), Value::from(self.scale.as_str()));
        Value::Object(m)
    }
}

/// A series role; it sets the line style so no meaning rests on color alone.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Role {
    Measured,
    Reference,
    Tolerance,
    Abort,
    /// A ceiling the controller holds a channel under; it never aborts.
    Limit,
    Drive,
    Other,
}

impl Role {
    pub fn as_str(self) -> &'static str {
        match self {
            Role::Measured => "measured",
            Role::Reference => "reference",
            Role::Tolerance => "tolerance",
            Role::Abort => "abort",
            Role::Limit => "limit",
            Role::Drive => "drive",
            Role::Other => "other",
        }
    }
}

/// One x-y curve. `edges` set means the values are binned (`shape: "steps"`).
/// `y_min` set means the curve is an envelope of a decimated one: `y` is the
/// largest value in each point's interval and `y_min` the smallest.
#[derive(Debug, Clone, PartialEq)]
pub struct Series {
    pub name: String,
    pub role: Role,
    pub x: Vec<f64>,
    pub y: Vec<f64>,
    pub y_min: Option<Vec<f64>>,
    pub edges: Option<Vec<f64>>,
    /// Per point, whether the curve is over its abort line (1), under it (-1) or within (0),
    /// judged on the run's own lines before the curve was decimated ([`spectrum`] judges an
    /// undecimated curve itself). Not sent: it becomes the view's past-abort regions.
    pub exceed: Option<Vec<i8>>,
    /// A density's values on octave bands of every width a plot offers, taken from the run's
    /// own lines ([`crate::octave::band`]); [`spectrum`] bands an undecimated density itself.
    pub octave: Option<crate::octave::Octaves>,
    /// A stepped curve is a density unless this is false: one that is not (an error in dB)
    /// is drawn flat across its bins but never banded.
    pub density: bool,
}

impl Series {
    pub fn new(name: &str, role: Role, x: Vec<f64>, y: Vec<f64>) -> Series {
        Series {
            name: name.to_owned(),
            role,
            x,
            y,
            y_min: None,
            edges: None,
            exceed: None,
            octave: None,
            density: true,
        }
    }

    /// Mark the values as a density over each line's own bin, drawn flat across it
    /// (schema/PROTOCOL.md, `shape: "steps"`), with the bins from [`bin_edges`].
    pub fn stepped(mut self) -> Series {
        self.edges = Some(bin_edges(&self.x));
        self
    }
}

/// The edges of the bins a set of evenly spaced line centers represents: midway
/// between lines, and the outer edges as far beyond the end lines as the nearest
/// midpoints are inside them, so every bin of an FFT spectrum is `df` wide. One more
/// edge than there are lines. The same rule the analysis side draws with.
pub fn bin_edges(centers: &[f64]) -> Vec<f64> {
    let n = centers.len();
    if n < 2 {
        return centers.to_vec();
    }
    let mut edges = Vec::with_capacity(n + 1);
    edges.push(centers[0] - 0.5 * (centers[1] - centers[0]));
    edges.extend(centers.windows(2).map(|w| 0.5 * (w[0] + w[1])));
    edges.push(centers[n - 1] + 0.5 * (centers[n - 1] - centers[n - 2]));
    edges
}

/// The names a run's abort lines are sent under.
const ABORT_HIGH: &str = "Abort high";
const ABORT_LOW: &str = "Abort low";

/// The spans of x where a view's one measured curve is past its abort lines, each line
/// across its own bin and neighbors joined, as `over` and `under` regions: the marks a
/// report draws on a line outside an abort limit. A view with more than one measured curve,
/// or without abort lines on the measured curve's points, has none. A decimated curve is
/// judged only through its `exceed`, set from the lines it was decimated from: its envelope
/// against the limits' cannot say whether one line was out.
fn past_abort(series: &[Series]) -> Vec<Value> {
    let measured: Vec<&Series> = series.iter().filter(|s| s.role == Role::Measured).collect();
    let [m] = measured.as_slice() else {
        return Vec::new();
    };
    let n = m.x.len().min(m.y.len());
    let limit = |name: &str| {
        series
            .iter()
            .find(|s| s.role == Role::Abort && s.name == name && s.y.len() == n)
    };
    let state: Vec<i8> = match (&m.exceed, &m.y_min) {
        (Some(e), _) if e.len() == n => e.clone(),
        (None, None) => {
            let (hi, lo) = (limit(ABORT_HIGH), limit(ABORT_LOW));
            (0..n)
                .map(|i| {
                    let y = m.y[i];
                    if hi.is_some_and(|h| h.y[i].is_finite() && y > h.y[i]) {
                        1
                    } else if lo.is_some_and(|l| l.y[i].is_finite() && y < l.y[i]) {
                        -1
                    } else {
                        0
                    }
                })
                .collect()
        }
        _ => return Vec::new(),
    };
    let (low, high): (Vec<f64>, Vec<f64>) = match &m.edges {
        Some(e) if e.len() == n + 1 => (e[..n].to_vec(), e[1..].to_vec()),
        _ => (0..n)
            .map(|i| {
                let before = if i > 0 {
                    0.5 * (m.x[i - 1] + m.x[i])
                } else {
                    m.x[i]
                };
                let after = if i + 1 < n {
                    0.5 * (m.x[i] + m.x[i + 1])
                } else {
                    m.x[i]
                };
                (before, after)
            })
            .unzip(),
    };
    let mut out = Vec::new();
    let mut i = 0;
    while i < n {
        let side = state[i];
        if side == 0 {
            i += 1;
            continue;
        }
        let start = i;
        while i + 1 < n && state[i + 1] == side {
            i += 1;
        }
        let (x0, x1) = (low[start], high[i]);
        if x0.is_finite() && x1.is_finite() && x1 > x0 {
            let mut r = Map::new();
            r.insert("x0".into(), Value::from(x0));
            r.insert("x1".into(), Value::from(x1));
            r.insert(
                "kind".into(),
                Value::from(if side > 0 { "over" } else { "under" }),
            );
            out.push(Value::Object(r));
        }
        i += 1;
    }
    out
}

/// A `spectrum` view. Each series' `x` then `y` is attached to `arrays` in series
/// order (every array is referenced exactly once, so each series carries its own x).
/// The lines of its one measured curve past the abort lines are its `regions`
/// ([`past_abort`]). Each density also carries its values on octave bands (`octave`), one
/// array for each width a plot offers, and the view each width's band centers and edges and
/// the width to open on, for a plot drawn on bands.
pub fn spectrum(
    arrays: &mut Arrays,
    title: &str,
    x: &Axis,
    y: &Axis,
    series: Vec<Series>,
    link: Option<&str>,
) -> Value {
    let mut m = Map::new();
    m.insert("view".into(), Value::from("spectrum"));
    m.insert("title".into(), Value::from(title));
    m.insert("x".into(), x.to_json());
    m.insert("y".into(), y.to_json());
    let regions = past_abort(&series);
    let mut series = series;
    for s in series.iter_mut() {
        if s.density && s.octave.is_none() && s.y_min.is_none() {
            if let Some(e) = &s.edges {
                s.octave = crate::octave::band(e, &s.y, None);
            }
        }
    }
    // One set of band grids a view: every density of a view is on the same lines.
    let grid: Option<BandGrids> = series.iter().find_map(|s| {
        s.octave.as_ref().map(|o| {
            let widths = o
                .widths
                .iter()
                .map(|(n, b)| (*n, b.edges.clone()))
                .collect();
            (o.default, widths)
        })
    });
    let series: Vec<Value> = series
        .into_iter()
        .map(|s| {
            let mut e = Map::new();
            e.insert("name".into(), Value::from(s.name));
            e.insert("role".into(), Value::from(s.role.as_str()));
            e.insert("x".into(), arrays.push_f64(s.x));
            e.insert("y".into(), arrays.push_f64(s.y));
            if let Some(y_min) = s.y_min {
                e.insert("y_min".into(), arrays.push_f64(y_min));
            }
            if let Some(edges) = s.edges {
                e.insert("shape".into(), Value::from("steps"));
                e.insert("edges".into(), arrays.push_f64(edges));
            }
            if let (Some(o), Some((_, g))) = (s.octave, &grid) {
                let same = o.widths.len() == g.len()
                    && o.widths
                        .iter()
                        .zip(g)
                        .all(|((n, b), (m, e))| n == m && b.edges == *e);
                if same {
                    let each: Vec<Value> = o
                        .widths
                        .into_iter()
                        .map(|(_, b)| arrays.push_f64(b.y))
                        .collect();
                    e.insert("octave".into(), Value::Array(each));
                }
            }
            Value::Object(e)
        })
        .collect();
    m.insert("series".into(), Value::Array(series));
    if let Some(link) = link {
        m.insert("link".into(), Value::from(link));
    }
    // after the link, before any regions, so a caller's own regions follow it
    if let Some((default, widths)) = grid {
        let widths: Vec<Value> = widths
            .into_iter()
            .map(|(n, edges)| {
                let mut w = Map::new();
                w.insert("per_octave".into(), Value::from(n));
                w.insert("x".into(), arrays.push_f64(crate::octave::centers(&edges)));
                w.insert("edges".into(), arrays.push_f64(edges));
                Value::Object(w)
            })
            .collect();
        let mut o = Map::new();
        o.insert("default".into(), Value::from(default));
        o.insert("widths".into(), Value::Array(widths));
        m.insert("octave".into(), Value::Object(o));
    }
    if !regions.is_empty() {
        m.insert("regions".into(), Value::Array(regions));
    }
    Value::Object(m)
}

/// The alarm and abort bounds of an error, in dB about 0 on each of its points, the low ones
/// below it; empty for a bound the test does not have.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct ErrorBounds {
    pub alarm_hi: Vec<f64>,
    pub alarm_lo: Vec<f64>,
    pub abort_hi: Vec<f64>,
    pub abort_lo: Vec<f64>,
}

/// The limits that held the drive down, point by point.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct LimitHolds {
    /// The limited channel that held each point; `None` where no limit did.
    pub channel: Vec<Option<u32>>,
    /// That channel's response against its limit, dB; NaN where no limit held the point.
    pub error_db: Vec<f64>,
}

impl LimitHolds {
    /// Each channel that held a point somewhere, by index, with its error on the points it held.
    /// `describe` gives a channel's description.
    pub fn by_channel(&self, describe: impl Fn(u32) -> String) -> Vec<HeldBy> {
        let mut channels: Vec<u32> = self.channel.iter().flatten().copied().collect();
        channels.sort_unstable();
        channels.dedup();
        channels
            .into_iter()
            .map(|channel| HeldBy {
                channel: Some(channel),
                description: describe(channel),
                error_db: self
                    .channel
                    .iter()
                    .zip(&self.error_db)
                    .map(|(c, e)| if *c == Some(channel) { *e } else { f64::NAN })
                    .collect(),
            })
            .collect()
    }
}

/// How many controls a **Control Error** view of every control draws at once, where each could not
/// be read among them all.
pub const WORST_CONTROLS: usize = 4;

/// Which of the curves `error_db` a view draws: every one up to [`WORST_CONTROLS`], and past that
/// the ones with the largest rms over the points no limit in `held` took, in their own order.
pub fn furthest_out(error_db: &[&[f64]], held: &[HeldBy]) -> Vec<usize> {
    let free = |k: usize| held.iter().all(|h| h.error_db[k].is_nan());
    let rms: Vec<f64> = (error_db.iter())
        .map(|y| {
            let on = || (0..y.len()).filter(|k| y[*k].is_finite() && free(*k));
            (on().map(|k| y[k] * y[k]).sum::<f64>() / on().count().max(1) as f64).sqrt()
        })
        .collect();
    let mut shown: Vec<usize> = (0..rms.len()).collect();
    shown.sort_by(|a, b| rms[*b].total_cmp(&rms[*a]));
    shown.truncate(WORST_CONTROLS);
    shown.sort_unstable();
    shown
}

/// Bounds for a view of several controls ([`ControlError::bounds`]): one set for all where each
/// has the same, otherwise each under the suffix it came with.
pub fn shared_bounds(mut each: Vec<(String, ErrorBounds)>) -> Vec<(String, ErrorBounds)> {
    let same = |a: &[f64], b: &[f64]| {
        a.len() == b.len()
            && (a.iter().zip(b)).all(|(a, b)| (a - b).abs() < 1e-6 || (a.is_nan() && b.is_nan()))
    };
    let shared = each.iter().all(|(_, b)| {
        let a = &each[0].1;
        same(&a.alarm_hi, &b.alarm_hi)
            && same(&a.alarm_lo, &b.alarm_lo)
            && same(&a.abort_hi, &b.abort_hi)
            && same(&a.abort_lo, &b.abort_lo)
    });
    if shared {
        each.truncate(1);
        each.iter_mut().for_each(|(suffix, _)| suffix.clear());
    }
    each
}

/// A limited channel that held the drive down on some points: there it is the control point, and
/// its error is its response against its limit.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct HeldBy {
    /// None for a limit on a combination of the controls, which its description names.
    pub channel: Option<u32>,
    pub description: String,
    /// dB on the points it held, NaN on the rest.
    pub error_db: Vec<f64>,
}

impl HeldBy {
    /// The channel after `word`, or what the limit is called where it is not on one channel.
    fn called(&self, word: &str) -> String {
        match self.channel {
            Some(c) => format!("{word} {c}"),
            None => self.description.trim().to_owned(),
        }
    }
}

/// What a **Control Error** view is drawn from ([`control_error`]).
pub struct ControlError<'a> {
    pub x: Axis,
    /// The x axis's link group.
    pub link: &'static str,
    pub points: &'a [f64],
    /// The points are spectral lines, drawn flat across their bins.
    pub binned: bool,
    /// Each control's name and its error, dB.
    pub controls: Vec<(String, Vec<f64>)>,
    /// What is controlled at one frequency rather than on the points (a tone, a narrowband), as
    /// short bars: name, frequency and error, dB.
    pub parts: Vec<(String, f64, f64)>,
    pub held: Vec<HeldBy>,
    /// The bounds the controls are judged by and what follows their names: one set with nothing
    /// after it when every control shares it, a set a control where they differ, none where the
    /// test has none.
    pub bounds: Vec<(String, ErrorBounds)>,
}

/// The gap in frequency, as a fraction, within which points a limit holds are one stretch.
const STRETCH: f64 = 0.06;
/// The same on a linear axis, as a fraction of its whole span.
const STRETCH_LINEAR: f64 = 0.02;

/// Half the width of the bar that marks a tone's or a narrowband's error, as a fraction of its
/// frequency.
const PART_HALF: f64 = 0.02;

/// Where each channel of `held` held the drive down, as the named regions of an error view:
/// neighboring points are one stretch, and so are points a small gap apart.
fn held_stretches(points: &[f64], x: Scale, held: &[HeldBy]) -> Vec<Value> {
    let n = points.len();
    let edges = bin_edges(points);
    let span = |i: usize| match edges.get(i..i + 2) {
        Some(e) => (e[0], e[1]),
        None => (points[i], points[i]),
    };
    let whole = points
        .last()
        .zip(points.first())
        .map_or(0.0, |(b, a)| b - a);
    let mut out = Vec::new();
    for h in held {
        // the stretches so far: where each begins and ends, and its last point
        let mut spans: Vec<(f64, f64, usize)> = Vec::new();
        for i in (0..n.min(h.error_db.len())).filter(|i| !h.error_db[*i].is_nan()) {
            let (lo, hi) = span(i);
            let gap = |end: f64| match x {
                Scale::Log => end * STRETCH,
                Scale::Linear => whole * STRETCH_LINEAR,
            };
            match spans.last_mut() {
                Some(s) if i == s.2 + 1 || lo - s.1 <= gap(s.1) => (s.1, s.2) = (hi, i),
                _ => spans.push((lo, hi, i)),
            }
        }
        out.extend(spans.iter().map(|(x0, x1, _)| {
            serde_json::json!({"x0": x0, "x1": x1, "kind": "segment", "status": "info",
                               "label": format!("{} Limit Active", h.called("Ch"))})
        }));
    }
    out
}

/// The **Control Error** view (schema/PROTOCOL.md, "Control Error"): how far each control is
/// from its target in dB, against the alarm and abort bounds about a flat line at 0. Where a
/// limit held the drive down the control was not asked to reach its target, so the limited
/// channel's error against its limit stands in its place, and the stretch is named.
pub fn control_error(arrays: &mut Arrays, e: ControlError<'_>) -> Value {
    let n = e.points.len();
    let curve = |name: &str, role: Role, y: Vec<f64>| {
        let s = Series::new(name, role, e.points.to_vec(), y);
        let mut s = if e.binned { s.stepped() } else { s };
        s.density = false;
        s
    };
    let mut series = Vec::with_capacity(e.controls.len() + e.held.len() + 5);
    for (name, mut y) in e.controls {
        for h in &e.held {
            for (y, at_limit) in y.iter_mut().zip(&h.error_db) {
                if !at_limit.is_nan() {
                    *y = f64::NAN;
                }
            }
        }
        series.push(curve(&name, Role::Measured, y));
    }
    for (name, f, error_db) in e.parts {
        let mut s = Series::new(&name, Role::Other, vec![f], vec![error_db]);
        s.edges = Some(vec![f * (1.0 - PART_HALF), f * (1.0 + PART_HALF)]);
        s.density = false;
        series.push(s);
    }
    let stretches = held_stretches(e.points, e.x.scale, &e.held);
    for h in e.held {
        if h.error_db.iter().all(|y| y.is_nan()) {
            continue;
        }
        let what = h.description.trim();
        let called = h.called("Channel");
        let name = if what.is_empty() || h.channel.is_none() {
            format!("Active limit: {called}")
        } else {
            format!("Active limit: {called}, {what}")
        };
        series.push(curve(&name, Role::Limit, h.error_db));
    }
    series.push(curve("Target", Role::Reference, vec![0.0; n]));
    for (of, b) in e.bounds {
        let named = |name: &str| format!("{name}{of}");
        for (name, role, y) in [
            ("Alarm high", Role::Tolerance, b.alarm_hi),
            ("Alarm low", Role::Tolerance, b.alarm_lo),
            (ABORT_HIGH, Role::Abort, b.abort_hi),
            (ABORT_LOW, Role::Abort, b.abort_lo),
        ] {
            if !y.is_empty() {
                series.push(curve(&named(name), role, y));
            }
        }
    }
    let mut view = spectrum(
        arrays,
        "Control Error",
        &e.x,
        &Axis::new("Error", Some("dB"), Scale::Linear),
        series,
        Some(e.link),
    );
    if let (false, Value::Object(m)) = (stretches.is_empty(), &mut view) {
        match m.get_mut("regions") {
            Some(Value::Array(r)) => r.extend(stretches),
            _ => {
                m.insert("regions".into(), Value::Array(stretches));
            }
        }
    }
    view
}

/// `x` against `of` in dB, `per` a decade: 10 for a density, 20 for an amplitude. NaN where either
/// is not a positive number.
pub fn error_of(x: f64, of: f64, per: f64) -> f64 {
    if x > 0.0 && of > 0.0 {
        per * (x / of).log10()
    } else {
        f64::NAN
    }
}

/// A view's band grids: the width a plot opens on, and each width offered with its band edges.
type BandGrids = (u32, Vec<(u32, Vec<f64>)>);

/// A reading row's status, shown as a word or symbol as well as a color.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Status {
    Pass,
    Warn,
    Fail,
    Info,
}

impl Status {
    pub fn as_str(self) -> &'static str {
        match self {
            Status::Pass => "pass",
            Status::Warn => "warn",
            Status::Fail => "fail",
            Status::Info => "info",
        }
    }
}

/// A reading row's value.
#[derive(Debug, Clone, PartialEq)]
pub enum RowValue {
    Number(f64),
    Text(String),
}

/// One reading row.
#[derive(Debug, Clone, PartialEq)]
pub struct Row {
    pub label: String,
    pub value: RowValue,
    pub unit: Option<String>,
    pub status: Status,
}

impl Row {
    pub fn number(label: &str, value: f64, unit: Option<&str>, status: Status) -> Row {
        Row {
            label: label.to_owned(),
            value: RowValue::Number(value),
            unit: unit.map(str::to_owned),
            status,
        }
    }

    pub fn text(label: &str, value: &str, status: Status) -> Row {
        Row {
            label: label.to_owned(),
            value: RowValue::Text(value.to_owned()),
            unit: None,
            status,
        }
    }
}

/// A `reading` view.
pub fn reading(title: &str, rows: Vec<Row>) -> Value {
    let rows: Vec<Value> = rows
        .into_iter()
        .map(|r| {
            let mut e = Map::new();
            e.insert("label".into(), Value::from(r.label));
            e.insert(
                "value".into(),
                match r.value {
                    RowValue::Number(x) => {
                        serde_json::Number::from_f64(x).map_or(Value::Null, Value::Number)
                    }
                    RowValue::Text(s) => Value::from(s),
                },
            );
            e.insert("unit".into(), r.unit.map_or(Value::Null, Value::from));
            e.insert("status".into(), Value::from(r.status.as_str()));
            Value::Object(e)
        })
        .collect();
    let mut m = Map::new();
    m.insert("view".into(), Value::from("reading"));
    m.insert("title".into(), Value::from(title));
    m.insert("rows".into(), Value::Array(rows));
    Value::Object(m)
}

/// Round to `digits` decimal places, for readings (keeps frames short and the
/// displayed value free of float noise).
pub fn round_to(x: f64, digits: i32) -> f64 {
    let p = 10f64.powi(digits);
    (x * p).round() / p
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::codec::Arrays;

    fn regions_of(view: &Value) -> Vec<(f64, f64, String)> {
        view.get("regions")
            .and_then(Value::as_array)
            .map(|r| {
                r.iter()
                    .map(|e| {
                        (
                            e["x0"].as_f64().unwrap(),
                            e["x1"].as_f64().unwrap(),
                            e["kind"].as_str().unwrap().to_owned(),
                        )
                    })
                    .collect()
            })
            .unwrap_or_default()
    }

    /// Where a limit holds the drive the limited channel stands in the control's place, judged
    /// against its limit, and the stretch is named; everywhere else the control is judged.
    #[test]
    fn an_active_limit_takes_the_controls_place_in_the_error() {
        let nan = f64::NAN;
        let points: Vec<f64> = (0..8).map(|i| 100.0 + 10.0 * f64::from(i)).collect();
        let control = || {
            vec![(
                "Control".to_owned(),
                vec![0.5, 7.0, 0.1, -9.0, -12.0, -9.0, 0.2, 0.3],
            )]
        };
        let plot = |held: Vec<HeldBy>| ControlError {
            x: Axis::new("Frequency", Some("Hz"), Scale::Log),
            link: "frequency",
            points: &points,
            binned: true,
            controls: control(),
            parts: Vec::new(),
            held,
            bounds: vec![(
                String::new(),
                ErrorBounds {
                    alarm_hi: vec![3.0; 8],
                    alarm_lo: vec![-3.0; 8],
                    abort_hi: vec![6.0; 8],
                    abort_lo: vec![-6.0; 8],
                },
            )],
        };
        let mut arrays = Arrays::new();
        let held = vec![HeldBy {
            channel: Some(3),
            description: "Fixture".into(),
            error_db: vec![nan, nan, nan, 0.4, -0.2, 0.1, nan, nan],
        }];
        let view = control_error(&mut arrays, plot(held));
        let names: Vec<&str> = view["series"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s["name"].as_str().unwrap())
            .collect();
        assert_eq!(
            names,
            [
                "Control",
                "Active limit: Channel 3, Fixture",
                "Target",
                "Alarm high",
                "Alarm low",
                "Abort high",
                "Abort low"
            ]
        );
        // the control's -9 to -12 dB under its target is not out: the limit held it there
        assert_eq!(
            regions_of(&view),
            [
                (105.0, 115.0, "over".to_owned()),
                (125.0, 155.0, "segment".to_owned())
            ]
        );
        assert_eq!(view["regions"][1]["label"], "Ch 3 Limit Active");
        // with no limit active the same control is out below its abort line
        let free = control_error(&mut arrays, plot(vec![]));
        assert_eq!(
            regions_of(&free),
            [
                (105.0, 115.0, "over".to_owned()),
                (125.0, 155.0, "under".to_owned())
            ]
        );
    }

    /// Points farther apart than a small gap are still one stretch when they are neighbors, as
    /// the natural frequencies of a shock response spectrum are; free points between two held
    /// ones far apart part them. With no bounds the view has none.
    #[test]
    fn neighboring_points_a_limit_holds_are_one_stretch() {
        let nan = f64::NAN;
        let points = [100.0, 125.0, 160.0, 200.0, 250.0, 315.0];
        let mut arrays = Arrays::new();
        let view = control_error(
            &mut arrays,
            ControlError {
                x: Axis::new("Natural frequency", Some("Hz"), Scale::Log),
                link: "frequency",
                points: &points,
                binned: false,
                controls: vec![("Control".into(), vec![0.0; 6])],
                parts: Vec::new(),
                held: vec![HeldBy {
                    channel: Some(2),
                    description: String::new(),
                    error_db: vec![0.1, 0.2, 0.1, nan, nan, -0.3],
                }],
                bounds: vec![],
            },
        );
        assert_eq!(
            regions_of(&view),
            [
                (87.5, 180.0, "segment".to_owned()),
                (282.5, 347.5, "segment".to_owned())
            ]
        );
        let roles: Vec<&str> = view["series"]
            .as_array()
            .unwrap()
            .iter()
            .map(|s| s["role"].as_str().unwrap())
            .collect();
        assert_eq!(roles, ["measured", "limit", "reference"]);
        assert!(view["series"][0].get("shape").is_none(), "points, not bins");
    }

    fn judged(series: Vec<Series>) -> Vec<(f64, f64, String)> {
        let axis = Axis::new("Frequency", Some("Hz"), Scale::Log);
        regions_of(&spectrum(
            &mut Arrays::new(),
            "Control",
            &axis,
            &axis,
            series,
            None,
        ))
    }

    /// The lines past the abort lines are marked as a report marks them: each across its
    /// own bin, neighbors out on the same side joined into one span, a line over the high
    /// line red and one under the low line blue. A line exactly on its limit is not out.
    #[test]
    fn the_lines_past_abort_are_marked_across_their_bins() {
        let x: Vec<f64> = (0..8).map(|k| 10.0 + 2.0 * k as f64).collect();
        let flat = |v: f64| vec![v; 8];
        let control = vec![1.0, 2.5, 2.1, 1.0, 2.0, 0.4, 1.0, 1.0];
        let series = |c: Vec<f64>| {
            vec![
                Series::new("Control", Role::Measured, x.clone(), c).stepped(),
                Series::new("Reference", Role::Reference, x.clone(), flat(1.0)).stepped(),
                Series::new("Abort high", Role::Abort, x.clone(), flat(2.0)).stepped(),
                Series::new("Abort low", Role::Abort, x.clone(), flat(0.5)).stepped(),
            ]
        };
        assert_eq!(
            judged(series(control.clone())),
            vec![
                (11.0, 15.0, "over".to_owned()),
                (19.0, 21.0, "under".to_owned())
            ]
        );
        assert!(
            judged(series(flat(1.0))).is_empty(),
            "nothing out, no regions"
        );
    }

    /// With two measured curves on one plot, whose line is out is not one thing: no marks.
    /// A decimated curve is not judged from its envelope, only from what its lines said.
    #[test]
    fn marks_need_one_measured_curve_judged_on_its_own_lines() {
        let x = vec![10.0, 12.0, 14.0];
        let out = vec![1.0, 9.0, 1.0];
        let abort = || Series::new("Abort high", Role::Abort, x.clone(), vec![2.0; 3]);
        let two = vec![
            Series::new("Control 1", Role::Measured, x.clone(), out.clone()),
            Series::new("Control 2", Role::Measured, x.clone(), out.clone()),
            abort(),
        ];
        assert!(judged(two).is_empty());
        let mut envelope = Series::new("Control", Role::Measured, x.clone(), out.clone());
        envelope.y_min = Some(vec![1.0; 3]);
        assert!(judged(vec![envelope.clone(), abort()]).is_empty());
        envelope.exceed = Some(vec![0, 0, 1]);
        assert_eq!(
            judged(vec![envelope, abort()]),
            vec![(13.0, 14.0, "over".to_owned())]
        );
    }

    #[test]
    fn bins_are_df_wide_and_centered_on_their_lines() {
        let x: Vec<f64> = (1..=5).map(|k| 2.5 * k as f64).collect();
        let e = bin_edges(&x);
        assert_eq!(e.len(), x.len() + 1);
        for w in e.windows(2) {
            assert!((w[1] - w[0] - 2.5).abs() < 1e-12);
        }
        for (k, &c) in x.iter().enumerate() {
            assert!((0.5 * (e[k] + e[k + 1]) - c).abs() < 1e-12);
        }
    }

    #[test]
    fn a_stepped_series_carries_its_shape_and_edges() {
        let mut arrays = Arrays::default();
        let s = Series::new(
            "Control",
            Role::Measured,
            vec![10.0, 20.0, 30.0],
            vec![1.0, 2.0, 3.0],
        )
        .stepped();
        let axis = Axis::new("Frequency", Some("Hz"), Scale::Log);
        let v = spectrum(&mut arrays, "t", &axis, &axis, vec![s], None);
        let series = &v["series"][0];
        assert_eq!(series["shape"], "steps");
        assert!(series["edges"]["$array"].is_string());
        let keys: Vec<&str> = series
            .as_object()
            .unwrap()
            .keys()
            .map(|k| k.as_str())
            .collect();
        assert_eq!(keys, ["name", "role", "x", "y", "shape", "edges", "octave"]);
    }

    /// A density carries its values on octave bands, and the view the bands; a curve that is
    /// not a density, or a decimated one with no bands of its own, carries none.
    #[test]
    fn a_density_carries_its_octave_bands_and_the_view_the_grid() {
        let mut arrays = Arrays::default();
        let f: Vec<f64> = (0..1025).map(|k| k as f64 * 2.0).collect();
        let flat = |v: f64| vec![v; f.len()];
        let mut decimated = Series::new("Envelope", Role::Other, vec![1.0, 2.0], vec![1.0, 1.0]);
        decimated.y_min = Some(vec![0.5, 0.5]);
        decimated.edges = Some(vec![0.5, 1.5, 2.5]);
        let series = vec![
            Series::new("Control", Role::Measured, f.clone(), flat(0.5)).stepped(),
            Series::new("Reference", Role::Reference, f.clone(), flat(1.0)).stepped(),
            Series::new("Coherence", Role::Other, f.clone(), flat(1.0)),
            decimated,
        ];
        let axis = Axis::new("Frequency", Some("Hz"), Scale::Log);
        let v = spectrum(&mut arrays, "t", &axis, &axis, series, None);
        assert_eq!(v["octave"]["default"], 6);
        let offered: Vec<u64> = v["octave"]["widths"]
            .as_array()
            .unwrap()
            .iter()
            .map(|w| w["per_octave"].as_u64().unwrap())
            .collect();
        assert_eq!(offered, [1, 3, 6, 12, 24]);
        let has = |i: usize| v["series"][i].get("octave").is_some();
        assert_eq!([has(0), has(1), has(2), has(3)], [true, true, false, false]);
        assert_eq!(v["series"][0]["octave"].as_array().unwrap().len(), 5);
        let own = crate::octave::band(&bin_edges(&f), &flat(0.5), None).unwrap();
        // each density's bands, width by width, then each width's centers and edges, last
        let lens: Vec<usize> = arrays.iter().map(|(_, a)| a.data.len()).collect();
        let grids: Vec<usize> = own
            .widths
            .iter()
            .flat_map(|(_, b)| [b.y.len(), b.edges.len()])
            .collect();
        assert_eq!(lens[lens.len() - 10..], grids[..]);
        for (_, b) in &own.widths {
            let n = b.y.len();
            assert_eq!(lens.iter().filter(|l| **l == n).count(), 3, "{n} {lens:?}");
        }
        let keys: Vec<&str> = v.as_object().unwrap().keys().map(|k| k.as_str()).collect();
        assert_eq!(keys[keys.len() - 2..], ["series", "octave"]);
    }
}
