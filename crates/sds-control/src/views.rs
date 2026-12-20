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

    fn to_json(&self) -> Value {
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
