//! A tailored revision, the control service's prediction of it, and the rule that
//! says whether it may be kept (docs/series.md, "The Rules", `tailored_*`).
//!
//! Specify's word is not enough: what the revision says it changed is held to the
//! policy, and the reference the control service reads out of the setup is held,
//! line by line, to the issued reference under the first signature.

use super::given::{Allowed, Given, Notches, Test};
use serde::{Deserialize, Serialize};
use serde_json::Value;
use std::collections::BTreeSet;

/// Over a bound by no more than this, as a ratio, is rounding (the policy's own).
const ROUNDING: f64 = 1e-6;
/// A level changed by no more than this, in dB, is not changed (the policy's own).
const UNCHANGED_DB: f64 = 0.01;
/// A coherence or a phase past what was declared by no more than this is rounding.
const COHERENCE_ROUNDING: f64 = 1e-4;
const PHASE_ROUNDING_DEG: f64 = 0.01;

/// A reference at one gauge: spectral density by line, at full level.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Curve {
    pub gauge: String,
    pub frequency_hz: Vec<f64>,
    pub psd: Vec<f64>,
}

impl Curve {
    pub(super) fn is_sound(&self) -> bool {
        !self.gauge.trim().is_empty()
            && !self.psd.is_empty()
            && self.psd.len() == self.frequency_hz.len()
            && self.psd.iter().all(|v| v.is_finite() && *v >= 0.0)
            && self.frequency_hz.iter().all(|f| f.is_finite())
            && self.frequency_hz.windows(2).all(|w| w[0] < w[1])
    }
}

/// One change a revision says it made, by the policy's classes. The control set
/// (class 1) and added limit channels (class 2) are read from the setup itself.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(tag = "class", rename_all = "snake_case", deny_unknown_fields)]
pub enum Change {
    /// The reference lowered between `start_hz` and `stop_hz`.
    Notches {
        start_hz: f64,
        stop_hz: f64,
        depth_db: f64,
    },
    /// Cross terms filled or written on lines.
    Reference {
        low_hz: f64,
        high_hz: f64,
        coherence: [f64; 2],
        phase_deg: [f64; 2],
    },
    /// The level changed at a gauge.
    Reshape {
        gauge: String,
        low_hz: f64,
        high_hz: f64,
        up_db: f64,
        down_db: f64,
    },
}

/// What Specify gives back for one test.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Tailored {
    /// The revision's name (`B-t1`).
    pub revision: String,
    /// The issued specification it was made from.
    pub issued_sha256: String,
    pub specification_sha256: String,
    pub derivation_sha256: String,
    pub model_hash: String,
    pub level: u32,
    pub controls: Vec<String>,
    pub control_law: String,
    pub changes: Vec<Change>,
    /// What Specify itself found outside the policy, in words.
    pub outside: Vec<String>,
    /// The module's whole setup.
    pub setup: Value,
}

/// A predicted figure as a share of its limit.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Share {
    pub name: String,
    pub share: f64,
}

/// A row of the setup by the gauge it is, from the channel table.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Gauge {
    pub channel: u64,
    pub name: String,
    /// The unit of what it reads, by the model's own channel row.
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub unit: Option<String>,
}

/// The cross term of two controls at one line. The coherence is the squared one, as the
/// policy's bounds are.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct CrossTerm {
    pub frequency_hz: f64,
    pub coherence: f64,
    pub phase_deg: f64,
}

/// The control service's own prediction of a setup.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct Prediction {
    /// The digest of the setup predicted ([`crate::approvals::digest`]).
    pub setup_digest: String,
    pub model_hash: String,
    /// Every control and limit gauge of the setup.
    pub gauges: Vec<Gauge>,
    /// The reference read out of the setup, at every control.
    pub reference: Vec<Curve>,
    /// Whether the coherence or phase between any two controls differs from the untailored
    /// setup's. A notch lowers cross terms with the levels and changes neither.
    pub cross_terms_changed: bool,
    /// What each changed cross term became. Not in the record, where it would be a row for
    /// each line of each pair.
    #[serde(default, skip_serializing)]
    pub cross_terms: Vec<CrossTerm>,
    /// Whether the alarm and abort lines lie at another distance from the reference than the
    /// untailored setup's do: a reference file brings its own.
    #[serde(default, skip_serializing_if = "std::ops::Not::not")]
    pub tolerances_changed: bool,
    pub responses: Vec<Share>,
    pub drives: Vec<Share>,
}

/// What the rule found, in words: what no acceptance allows, and what a person may
/// accept. Both empty: the revision is kept without a person.
#[derive(Debug, Clone, Default, PartialEq)]
pub struct Judged {
    pub refused: Vec<String>,
    pub person: Vec<String>,
}

impl Judged {
    /// A class was used: by its state, refused, a person's, or inside unless `outside`
    /// says otherwise.
    fn class(&mut self, state: Allowed, what: &str, outside: Vec<String>) {
        match state {
            Allowed::NotAllowed => self
                .refused
                .push(format!("{what}: the policy does not allow it.")),
            Allowed::WithPerson => {
                self.person
                    .push(format!("{what}: the policy leaves it to a person."));
                self.person.extend(outside);
            }
            Allowed::WithoutPerson => self.person.extend(outside),
        }
    }
}

/// What of a revision names the wrong thing, before it is worth predicting.
pub fn judge_names(test: &Test, model: &str, t: &Tailored) -> Vec<String> {
    let mut out = Vec::new();
    if t.issued_sha256 != test.specification_sha256 {
        out.push("It was made from another specification than the one signed.".to_owned());
    }
    if t.model_hash != model {
        out.push("It was tailored to another model than the series'.".to_owned());
    }
    if t.control_law != test.control_law {
        out.push(format!(
            "It changes the control law, which is fixed at \"{}\" when the series is signed.",
            test.control_law
        ));
    }
    if t.revision.trim().is_empty()
        || t.specification_sha256.is_empty()
        || t.derivation_sha256.is_empty()
    {
        out.push("It does not name its revision, specification and derivation.".to_owned());
    }
    out
}

/// Judge a revision with its prediction.
pub fn judge(given: &Given, test: &Test, model: &str, t: &Tailored, p: &Prediction) -> Judged {
    let mut j = Judged {
        refused: judge_names(test, model, t),
        person: t.outside.clone(),
    };
    if p.setup_digest != crate::approvals::digest(&test.module, &t.setup) || p.model_hash != model {
        j.refused
            .push("The prediction is not of this setup on this model.".to_owned());
        return j;
    }
    changes(given, test, t, &mut j);
    setup(given, test, t, p, &mut j);
    reference(given, test, t, p, &mut j);
    shares(given, t, p, &mut j);
    j
}

fn over(value: f64, bound: f64) -> bool {
    // A value that is not a number is over every bound.
    value.is_nan() || value > bound * (1.0 + ROUNDING)
}

/// A value past its bound, with as many digits as it takes to be seen past it.
fn past(value: f64, bound: f64, digits: usize) -> String {
    (digits..12)
        .map(|d| format!("{value:.d$}"))
        .find(|t| t.parse::<f64>().is_ok_and(|shown| shown > bound))
        .unwrap_or_else(|| value.to_string())
}

/// What of a notch is past the band agreed for it. Nothing when one agreed band holds all of
/// it, at its depth and width.
fn past_agreed(c: &Notches, what: &str, start: f64, stop: f64, depth_db: f64) -> Vec<String> {
    let octaves = (stop / start).log2();
    c.bands
        .iter()
        .filter(|b| b.low <= start && b.high.is_none_or(|h| stop <= h))
        .map(|b| {
            let mut out = Vec::new();
            if over(depth_db, b.deepest_db) {
                out.push(format!(
                    "{what}: {} dB deep, and the policy allows {} dB.",
                    past(depth_db, b.deepest_db, 2),
                    b.deepest_db
                ));
            }
            if over(octaves, b.widest_octaves) {
                out.push(format!(
                    "{what}: {} octaves wide, and the policy allows {}.",
                    past(octaves, b.widest_octaves, 3),
                    b.widest_octaves
                ));
            }
            out
        })
        .min_by_key(Vec::len)
        .unwrap_or_else(|| {
            vec![format!(
                "{what}: not inside a band the policy agrees notches in."
            )]
        })
}

/// A notch: where it starts and stops, in Hz, and its depth in dB.
type Band = (f64, f64, f64);

/// The notches that lie over one another, or beside one another with no line between them, as
/// the one notch they make: its band, and its depth where they add the most.
fn joined(test: &Test, mut notches: Vec<Band>) -> Vec<Band> {
    notches.sort_by(|a, b| a.0.total_cmp(&b.0));
    let line_between = |from: f64, to: f64| {
        test.issued
            .iter()
            .flat_map(|c| &c.frequency_hz)
            .any(|f| from < *f && *f < to)
    };
    let mut groups: Vec<(f64, Vec<Band>)> = Vec::new();
    for n in notches {
        match groups.last_mut() {
            Some((stop, group)) if n.0 <= *stop || !line_between(*stop, n.0) => {
                *stop = stop.max(n.1);
                group.push(n);
            }
            _ => groups.push((n.1, vec![n])),
        }
    }
    groups
        .into_iter()
        .filter(|(_, group)| group.len() > 1)
        .map(|(stop, group)| {
            // The depth changes only where a notch starts or stops, so it is most at a start.
            let depth = |f: f64| -> f64 {
                group
                    .iter()
                    .filter(|n| n.0 <= f && f <= n.1)
                    .map(|n| n.2)
                    .sum()
            };
            let deepest = group.iter().map(|n| depth(n.0)).fold(0.0, f64::max);
            (group[0].0, stop, deepest)
        })
        .collect()
}

/// What the revision says it changed, against the policy's bounds.
fn changes(given: &Given, test: &Test, t: &Tailored, j: &mut Judged) {
    let c = &given.policy.classes;
    let mut notches = 0;
    let mut sound = Vec::new();
    for change in &t.changes {
        match change {
            Change::Notches {
                start_hz,
                stop_hz,
                depth_db,
            } => {
                notches += 1;
                let what = format!("The notch at {start_hz:.4} to {stop_hz:.4} Hz");
                if !(*start_hz > 0.0 && start_hz < stop_hz && *depth_db >= 0.0) {
                    j.refused.push(format!("{what} is not a band lowered."));
                    continue;
                }
                sound.push((*start_hz, *stop_hz, *depth_db));
                let mut outside = past_agreed(&c.notches, &what, *start_hz, *stop_hz, *depth_db);
                for [low, high] in &c.notches.never {
                    if start_hz < high && stop_hz > low {
                        outside.push(format!(
                            "{what} reaches into {low} to {high} Hz, where the policy allows none."
                        ));
                    }
                }
                j.class(c.notches.state, &what, outside);
            }
            Change::Reference {
                low_hz,
                high_hz,
                coherence,
                phase_deg,
            } => {
                let what = format!("The cross terms at {low_hz:.4} to {high_hz:.4} Hz");
                let within = |v: &[f64; 2], b: &[f64; 2]| {
                    v[0] >= b[0] - ROUNDING && v[1] <= b[1] + ROUNDING && v[0] <= v[1]
                };
                let inside = low_hz <= high_hz
                    && c.reference.bands.iter().any(|b| {
                        b.low <= *low_hz
                            && *high_hz <= b.high
                            && within(coherence, &b.coherence)
                            && within(phase_deg, &b.phase_deg)
                    });
                let outside = if inside {
                    Vec::new()
                } else {
                    vec![format!("{what} are outside the policy's bounds.")]
                };
                j.class(c.reference.state, &what, outside);
            }
            Change::Reshape {
                gauge,
                low_hz,
                high_hz,
                up_db,
                down_db,
            } => {
                let what = format!("The level at {gauge}, {low_hz:.4} to {high_hz:.4} Hz");
                let inside = low_hz <= high_hz
                    && c.reshape.gauges.contains(gauge)
                    && c.reshape.bands.iter().any(|b| {
                        b.low <= *low_hz
                            && *high_hz <= b.high
                            && !over(*up_db, b.up_db)
                            && !over(*down_db, b.down_db)
                    });
                let outside = if inside {
                    Vec::new()
                } else {
                    vec![format!("{what} is changed outside the policy's bounds.")]
                };
                j.class(c.reshape.state, &what, outside);
            }
        }
    }
    if c.notches.state != Allowed::NotAllowed {
        for (start, stop, depth) in joined(test, sound) {
            let what = format!("The notches at {start:.4} to {stop:.4} Hz together");
            j.person
                .extend(past_agreed(&c.notches, &what, start, stop, depth));
        }
    }
    if c.notches.most.is_some_and(|most| notches > most) {
        j.person.push(format!(
            "It has {notches} notches, and the policy allows {}.",
            c.notches.most.unwrap_or(0)
        ));
    }
}

/// The rows of `channels.<which>` in a MIMO Random setup.
fn rows<'a>(setup: &'a Value, which: &str) -> &'a [Value] {
    setup["channels"][which]
        .as_array()
        .map_or(&[], Vec::as_slice)
}

/// A MIMO Random setup without what tailoring may change.
fn fixed_part(setup: &Value) -> Value {
    let mut v = setup.clone();
    if let Some(o) = v.as_object_mut() {
        o.remove("reference");
        if let Some(c) = o.get_mut("channels").and_then(Value::as_object_mut) {
            c.remove("controls");
            c.remove("limits");
        }
    }
    v
}

/// The setup against the signed, untailored one.
fn setup(given: &Given, test: &Test, t: &Tailored, p: &Prediction, j: &mut Judged) {
    let c = &given.policy.classes;
    let name = |row: &Value| {
        row["channel"]
            .as_u64()
            .and_then(|n| p.gauges.iter().find(|g| g.channel == n))
            .map(|g| g.name.clone())
    };
    let digest = |v: &Value| crate::approvals::digest(&test.module, v);
    if test.module != "mimo_random" {
        if digest(&t.setup) != digest(&test.setup) {
            j.refused.push(format!(
                "It changes the setup of a {} test, and only a MIMO Random setup may be tailored.",
                test.module
            ));
        }
        return;
    }
    if digest(&fixed_part(&t.setup)) != digest(&fixed_part(&test.setup)) {
        let mut why =
            "It changes the setup in more than its reference, controls and limits".to_owned();
        if let Some(list) = crate::seat_protected::of_module(&test.module) {
            let named = crate::seat_protected::changes(
                list,
                Some(&fixed_part(&test.setup)),
                &fixed_part(&t.setup),
            );
            if !named.is_empty() {
                why = format!("{why}, protections among them: {}", named.join(", "));
            }
        }
        j.refused.push(format!("{why}."));
    }
    let (was, now) = (rows(&test.setup, "controls"), rows(&t.setup, "controls"));
    let channels: BTreeSet<Option<u64>> = now.iter().map(|r| r["channel"].as_u64()).collect();
    if now.is_empty() || channels.len() != now.len() || now.iter().any(|r| !was.contains(r)) {
        j.refused
            .push("Its controls are not some of the signed ones, unchanged.".to_owned());
    }
    let names: BTreeSet<Option<String>> = now.iter().map(name).collect();
    if names.len() < now.len() {
        j.refused.push(
            "Two of its controls have one name in the channel table, so the reference of one \
             cannot be compared with the issued one."
                .to_owned(),
        );
    }
    if names != t.controls.iter().cloned().map(Some).collect() {
        j.refused
            .push("The controls it names are not those of its setup.".to_owned());
    }
    if now.len() != was.len() {
        let outside = t
            .controls
            .iter()
            .filter(|g| !c.feasibility.gauges.contains(g))
            .map(|g| {
                format!("Control {g} is not one the policy lets a control set be chosen from.")
            })
            .collect();
        j.class(c.feasibility.state, "The control set", outside);
    }
    let (was, now) = (rows(&test.setup, "limits"), rows(&t.setup, "limits"));
    if was.iter().any(|r| !now.contains(r)) {
        j.refused
            .push("It changes or removes a signed response limit.".to_owned());
    }
    for row in now.iter().filter(|r| !was.contains(r)) {
        let agreed = |g: &String| {
            c.notches
                .bands
                .iter()
                .any(|b| b.limit_channel.as_ref() == Some(g))
        };
        let same_channel = was.iter().any(|r| r["channel"] == row["channel"]);
        match name(row).filter(|g| agreed(g) && !same_channel) {
            Some(g) => j.class(
                c.notches.state,
                &format!("The limit added at {g}"),
                Vec::new(),
            ),
            None => j.refused.push(format!(
                "It adds a limit at channel {}, which the policy does not name as a limit channel.",
                row["channel"]
            )),
        }
    }
}

/// The reference in the setup against the issued one, line by line.
fn reference(given: &Given, test: &Test, t: &Tailored, p: &Prediction, j: &mut Judged) {
    let reshape = &given.policy.classes.reshape;
    for gauge in &t.controls {
        let issued = test.issued.iter().find(|c| c.gauge == *gauge);
        let now = p.reference.iter().find(|c| c.gauge == *gauge);
        let (Some(issued), Some(now)) = (issued, now) else {
            j.refused.push(format!(
                "Its reference at {gauge} cannot be compared with the issued one."
            ));
            continue;
        };
        if !now.is_sound() || now.frequency_hz != issued.frequency_hz {
            j.refused.push(format!(
                "Its reference at {gauge} is not on the issued one's lines."
            ));
            continue;
        }
        // The worst line over what is allowed, up and down: (dB past it, Hz, dB changed).
        let mut up: Option<(f64, f64, f64)> = None;
        let mut down: Option<(f64, f64, f64)> = None;
        for ((f, was), is) in issued.frequency_hz.iter().zip(&issued.psd).zip(&now.psd) {
            if was == is {
                continue;
            }
            let change = 10.0 * (is / was).log10();
            let raise = if reshape.state != Allowed::NotAllowed && reshape.gauges.contains(gauge) {
                reshape
                    .bands
                    .iter()
                    .filter(|b| (b.low..=b.high).contains(f))
                    .map(|b| b.up_db)
                    .fold(0.0, f64::max)
            } else {
                0.0
            };
            // Notches over one another add.
            let lowered: f64 = t
                .changes
                .iter()
                .map(|c| match c {
                    Change::Notches {
                        start_hz,
                        stop_hz,
                        depth_db,
                    } if (*start_hz..=*stop_hz).contains(f) => *depth_db,
                    Change::Reshape {
                        gauge: g,
                        low_hz,
                        high_hz,
                        down_db,
                        ..
                    } if g == gauge && (*low_hz..=*high_hz).contains(f) => *down_db,
                    _ => 0.0,
                })
                .sum();
            let raised: f64 = t
                .changes
                .iter()
                .map(|c| match c {
                    Change::Reshape {
                        gauge: g,
                        low_hz,
                        high_hz,
                        up_db,
                        ..
                    } if g == gauge && (*low_hz..=*high_hz).contains(f) => *up_db,
                    _ => 0.0,
                })
                .fold(0.0, f64::max);
            // No rise is let through as rounding but the policy's own ratio.
            let ceiling = raise.min(raised);
            if *is > was * 10f64.powf(ceiling / 10.0) * (1.0 + ROUNDING) {
                let past = change - ceiling;
                if up.is_none_or(|u| past > u.0) {
                    up = Some((past, *f, change));
                }
            }
            let past = -change - lowered;
            if past > UNCHANGED_DB && down.is_none_or(|d| past > d.0) {
                down = Some((past, *f, change));
            }
        }
        if let Some((_, f, change)) = up {
            j.refused.push(format!(
                "Its reference at {gauge} is {change:+.3} dB from the issued one at {f} Hz, above \
                 what the policy allows and it declares."
            ));
        }
        if let Some((_, f, change)) = down {
            j.refused.push(format!(
                "Its reference at {gauge} is {change:+.3} dB from the issued one at {f} Hz, lower \
                 than any change it declares."
            ));
        }
    }
    if p.tolerances_changed {
        j.refused.push(
            "Its alarm or abort lines are not at the signed distance from its reference."
                .to_owned(),
        );
    }
    cross_terms(t, p, j);
}

/// Each cross term that changed, against the changes declared: what a revision says of its
/// cross terms is held to the policy, so what they became is held to what it says.
fn cross_terms(t: &Tailored, p: &Prediction, j: &mut Judged) {
    if !p.cross_terms_changed {
        return;
    }
    let declared: Vec<_> = t
        .changes
        .iter()
        .filter_map(|c| match c {
            Change::Reference {
                low_hz,
                high_hz,
                coherence,
                phase_deg,
            } => Some((low_hz, high_hz, coherence, phase_deg)),
            _ => None,
        })
        .collect();
    if declared.is_empty() {
        j.refused
            .push("Its cross terms changed, and it declares no such change.".to_owned());
        return;
    }
    let within = |v: f64, b: &[f64; 2], slack: f64| v >= b[0] - slack && v <= b[1] + slack;
    let as_declared = |c: &CrossTerm| {
        declared.iter().any(|(low, high, coherence, phase)| {
            (**low..=**high).contains(&c.frequency_hz)
                && within(c.coherence, coherence, COHERENCE_ROUNDING)
                // Two signals with nothing in common have no phase between them.
                && (c.coherence <= COHERENCE_ROUNDING
                    || [-360.0, 0.0, 360.0]
                        .iter()
                        .any(|turn| within(c.phase_deg + turn, phase, PHASE_ROUNDING_DEG)))
        })
    };
    if p.cross_terms.is_empty() {
        j.refused
            .push("The prediction does not say what its cross terms became.".to_owned());
    } else if let Some(c) = p.cross_terms.iter().find(|c| !as_declared(c)) {
        j.refused.push(format!(
            "Its cross terms at {} Hz became a coherence of {:.3} at {:.1} degrees, which is not \
             inside any change it declares.",
            c.frequency_hz, c.coherence, c.phase_deg
        ));
    }
}

/// The predicted response and drive against the limits and the policy's shares.
fn shares(given: &Given, t: &Tailored, p: &Prediction, j: &mut Judged) {
    let f = &given.policy.classes.feasibility;
    for g in &p.gauges {
        if !p.responses.iter().any(|r| r.name == g.name) {
            j.refused
                .push(format!("The prediction leaves out gauge {}.", g.name));
        }
    }
    let drives = rows(&t.setup, "drives").len().max(1);
    if p.drives.len() < drives {
        j.refused
            .push("The prediction leaves out a drive.".to_owned());
    }
    for (list, bound, what) in [
        (&p.responses, f.response_share, "response at"),
        (&p.drives, f.drive_share, "drive of"),
    ] {
        for s in list.iter() {
            let percent = 100.0 * s.share;
            if s.share.is_nan() || s.share < 0.0 || over(s.share, 1.0) {
                j.refused.push(format!(
                    "The predicted {what} {} is {percent:.1} percent of its limit.",
                    s.name
                ));
            } else if over(s.share, bound) {
                j.person.push(format!(
                    "The predicted {what} {} is {percent:.1} percent of its limit, and the policy \
                     allows {:.1} percent.",
                    s.name,
                    100.0 * bound
                ));
            }
        }
    }
}
