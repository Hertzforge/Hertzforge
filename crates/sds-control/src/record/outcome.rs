//! The run's outcome: one summary of how a run ended and what it met, written as
//! `outcome` in `end.json` at the end of every control module's run
//! (`docs/run-folder.md`, "The Outcome").
//!
//! The summary is made on the run's own thread from what the controller already
//! holds at the end (its end, who sent it, its tolerances and its last
//! full-level measurements), and handed to the record with the end. It is
//! arithmetic over a few vectors: no file is touched here, and [`insert`] keeps a
//! summary that cannot be made from taking the end with it.
//!
//! The shape is the same for every module:
//!
//! - `reason`: `completed`, `stop` (a stop command), `abort` (an abort command),
//!   `protection` (a protection or a gate of the controller's own ended it; the
//!   protection is named), `safe_stop` (the service stopped it), `fault`, or
//!   `not_started` (it ended before it drove);
//! - `outcome`, `protection`, `by`, `message`: the module's own outcome word, the
//!   protection that ended it, who sent the end (a sender only for a stop, an
//!   abort or a safe stop) and the end's words;
//! - `duration_s` and `full_level_s`: the run's time to its end and its time at
//!   full level, both on the run's test clock, so the second is never more
//!   than the first;
//! - `judged` and `all_within`: per control or limit channel, what was judged
//!   against the setup's tolerance (lines, bands, points, pulses or plays) and
//!   how many were within it, with the worst few;
//! - `spectra`: where the full-level spectra are in the record;
//! - `detail`: what only this module has.

use crate::protocol::num;
use serde_json::{json, Map, Value};

/// How many of the worst lines, bands, points, pulses or plays each judged
/// channel lists.
pub const WORST: usize = 5;

/// How a run ended, in the words every module shares.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Reason {
    /// The schedule (or the session) finished.
    Completed,
    /// A stop command.
    Stop,
    /// An abort command.
    Abort,
    /// A protection or a gate of the controller's own.
    Protection,
    /// The service stopped the run: nobody held control, or it shut down.
    SafeStop,
    /// The loop, the station, the law or the record failed.
    Fault,
    /// The run ended before it drove (reset, cleared, withdrawn, refused).
    NotStarted,
    /// An outcome this table does not know.
    Other,
}

impl Reason {
    pub fn name(self) -> &'static str {
        match self {
            Reason::Completed => "completed",
            Reason::Stop => "stop",
            Reason::Abort => "abort",
            Reason::Protection => "protection",
            Reason::SafeStop => "safe_stop",
            Reason::Fault => "fault",
            Reason::NotStarted => "not_started",
            Reason::Other => "other",
        }
    }

    /// The reason for an outcome in the vocabulary of the controlled modules
    /// (Random's, shared by Sine, the pulse modules, TWR, Mixed, the MIMO modules
    /// and the Recorder).
    pub fn of(outcome: &str) -> Reason {
        match outcome {
            "completed" => Reason::Completed,
            "operator_stop" => Reason::Stop,
            "operator_abort" => Reason::Abort,
            "safe_stop" => Reason::SafeStop,
            "aborted" | "not_converged" | "held" | "limit_stop" | "sysid_level_unreachable" => {
                Reason::Protection
            }
            "fault" | "law_fault" | "faulted" | "run_panicked" | "write_failed"
            | "write_behind" => Reason::Fault,
            "reset" | "cleared" | "start_withdrawn" | "not_started" | "arm_refused"
            | "run_not_started" => Reason::NotStarted,
            _ => Reason::Other,
        }
    }

    /// The reason for an outcome in the vocabulary of the open-loop hosts
    /// (Playback and Modal Test), where `aborted` and `stopped` are the
    /// operator's commands and a protection is named by its outcome.
    pub fn of_host(outcome: &str) -> Reason {
        match outcome {
            "completed" | "ended" => Reason::Completed,
            "stopped" => Reason::Stop,
            "aborted" => Reason::Abort,
            "response_abort" | "drive_ceiling" | "input_overload" => Reason::Protection,
            "drive_underrun" | "loop_panicked" | "loop_faulted" | "reader_failed"
            | "source_failed" | "run_panicked" => Reason::Fault,
            other => Reason::of(other),
        }
    }

    /// [`Reason::of_host`], with `by` the end's sender: a stop or an end the
    /// service sent as it shut down is its safe stop.
    pub fn of_host_by(outcome: &str, by: Option<&str>) -> Reason {
        match outcome {
            "stopped" | "ended" if by == Some(crate::random::run::SHUTDOWN_BY) => Reason::SafeStop,
            other => Reason::of_host(other),
        }
    }

    /// Whether someone sent this end: only a stop, an abort or a safe stop has a
    /// sender.
    pub fn has_sender(self) -> bool {
        matches!(self, Reason::Stop | Reason::Abort | Reason::SafeStop)
    }
}

/// The worst few of a judged channel, ranked by a score (largest first, the
/// earlier pushed first among equals).
#[derive(Debug, Clone, Default)]
pub struct Worst {
    kept: Vec<(f64, u64, Value)>,
    pushed: u64,
}

impl Worst {
    /// Offer one item. A non-finite score is not ranked.
    pub fn push(&mut self, score: f64, item: impl FnOnce() -> Value) {
        let order = self.pushed;
        self.pushed += 1;
        if !score.is_finite() {
            return;
        }
        if self.kept.len() == WORST {
            match self.kept.last() {
                Some((s, _, _)) if score > *s => {}
                _ => return,
            }
            self.kept.pop();
        }
        let at = self
            .kept
            .iter()
            .position(|(s, o, _)| score > *s || (score == *s && order < *o))
            .unwrap_or(self.kept.len());
        self.kept.insert(at, (score, order, item()));
    }

    pub fn items(self) -> Vec<Value> {
        self.kept.into_iter().map(|(_, _, v)| v).collect()
    }
}

/// One channel judged against its tolerance.
#[derive(Debug, Clone)]
pub struct Judged {
    /// The channel's table index (`None` for the composite of the control
    /// channels, or a virtual degree of freedom, then named by `label`).
    pub index: Option<u32>,
    pub label: Option<String>,
    /// `control`, `limit` or `tone`.
    pub role: &'static str,
    /// What was judged: `lines`, `bands`, `points`, `pulses` or `plays`.
    pub basis: &'static str,
    pub judged: usize,
    pub within: usize,
    /// The tolerance in dB about the reference, when it is one band for every
    /// item judged (a limit's is its ceiling, 0 dB).
    pub tolerance_db: Option<(f64, f64)>,
    /// Any other tolerance in words or numbers (a play's gate, a pulse's).
    pub tolerance: Option<Value>,
    /// The parts judged as part of this one (a band folded into the floor,
    /// judged on the floor's lines against floor plus band); empty for most.
    pub includes: Vec<String>,
    pub worst: Vec<Value>,
}

impl Judged {
    pub fn new(index: Option<u32>, role: &'static str, basis: &'static str) -> Judged {
        Judged {
            index,
            label: None,
            role,
            basis,
            judged: 0,
            within: 0,
            tolerance_db: None,
            tolerance: None,
            includes: Vec::new(),
            worst: Vec::new(),
        }
    }

    pub fn label(mut self, label: impl Into<String>) -> Judged {
        self.label = Some(label.into());
        self
    }

    pub fn to_json(&self) -> Value {
        let mut m = Map::new();
        m.insert("index".into(), json!(self.index));
        if let Some(l) = &self.label {
            m.insert("label".into(), Value::from(l.as_str()));
        }
        m.insert("role".into(), Value::from(self.role));
        m.insert("basis".into(), Value::from(self.basis));
        m.insert("judged".into(), Value::from(self.judged));
        m.insert("within".into(), Value::from(self.within));
        m.insert(
            "fraction".into(),
            if self.judged == 0 {
                Value::Null
            } else {
                num(round(self.within as f64 / self.judged as f64, 4))
            },
        );
        if let Some((lo, hi)) = self.tolerance_db {
            m.insert("tolerance_db".into(), json!([num(lo), num(hi)]));
        }
        if let Some(t) = &self.tolerance {
            m.insert("tolerance".into(), t.clone());
        }
        if !self.includes.is_empty() {
            m.insert("includes".into(), json!(self.includes));
        }
        m.insert("worst".into(), Value::Array(self.worst.clone()));
        Value::Object(m)
    }
}

/// `x` to `places` decimals.
pub fn round(x: f64, places: i32) -> f64 {
    let p = 10f64.powi(places);
    (x * p).round() / p
}

/// A level ratio in dB: power (`10 log10`) or amplitude (`20 log10`).
fn db(ratio: f64, power: bool) -> f64 {
    (if power { 10.0 } else { 20.0 }) * ratio.log10()
}

/// The one tolerance every item shares, kept as items are judged.
#[derive(Debug, Clone, Default)]
struct Uniform {
    first: Option<(f64, f64)>,
    differs: bool,
}

impl Uniform {
    fn see(&mut self, lo: f64, hi: f64) {
        let (lo, hi) = (round(lo, 2), round(hi, 2));
        match self.first {
            None => self.first = Some((lo, hi)),
            Some(f) if !same(f.0, lo) || !same(f.1, hi) => self.differs = true,
            _ => {}
        }
    }

    fn get(&self) -> Option<(f64, f64)> {
        (!self.differs).then_some(self.first).flatten()
    }
}

/// Equal, a missing side (NaN) included.
fn same(a: f64, b: f64) -> bool {
    a == b || (a.is_nan() && b.is_nan())
}

/// One series judged item by item against a band about its reference: each
/// item's frequency, measured value, reference, and the band's low and high edges
/// in the same unit (a non-finite edge is no edge on that side). An item with no
/// finite measurement, no positive reference or no edge is not judged.
pub fn judge_band(
    j: Judged,
    power: bool,
    items: impl IntoIterator<Item = (f64, f64, f64, f64, f64)>,
) -> Judged {
    judge_band_held(j, power, items, |_| false)
}

/// [`judge_band`], where an item `held` (by its place among `items`) that reads
/// below its reference is within: the controller holds it there on purpose.
/// Its worst entry says so (`limit_held`).
pub fn judge_band_held(
    mut j: Judged,
    power: bool,
    items: impl IntoIterator<Item = (f64, f64, f64, f64, f64)>,
    held: impl Fn(usize) -> bool,
) -> Judged {
    let mut worst = Worst::default();
    let mut tol = Uniform::default();
    for (k, (hz, m, r, lo, hi)) in items.into_iter().enumerate() {
        if !m.is_finite() || !r.is_finite() || r <= 0.0 || !(lo.is_finite() || hi.is_finite()) {
            continue;
        }
        j.judged += 1;
        let in_band = (!lo.is_finite() || m >= lo) && (!hi.is_finite() || m <= hi);
        let limit_held = !in_band && m < r && held(k);
        let inside = in_band || limit_held;
        if inside {
            j.within += 1;
        }
        let edge = |e: f64| {
            if e.is_finite() && e > 0.0 {
                db(e / r, power)
            } else {
                f64::NAN
            }
        };
        tol.see(edge(lo), edge(hi));
        let error = if m > 0.0 {
            db(m / r, power)
        } else {
            f64::NEG_INFINITY
        };
        let score = if error.is_finite() {
            error.abs()
        } else {
            f64::MAX
        };
        worst.push(score, || {
            let mut v =
                json!({"hz": num(round(hz, 3)), "error_db": num(round(error, 2)), "within": inside});
            if limit_held {
                v["limit_held"] = Value::Bool(true);
            }
            v
        });
    }
    j.tolerance_db = tol.get();
    j.worst = worst.items();
    j
}

/// A limit channel judged item by item against its ceiling: each item's
/// frequency, measured value and ceiling in the same unit. An item is within
/// when it is at or under its ceiling; its `error_db` is its margin to it
/// (positive over).
pub fn judge_limit(
    mut j: Judged,
    power: bool,
    items: impl IntoIterator<Item = (f64, f64, f64)>,
) -> Judged {
    let mut worst = Worst::default();
    for (hz, m, ceiling) in items {
        if !m.is_finite() || !ceiling.is_finite() || ceiling <= 0.0 {
            continue;
        }
        j.judged += 1;
        let inside = m <= ceiling;
        if inside {
            j.within += 1;
        }
        let margin = if m > 0.0 {
            db(m / ceiling, power)
        } else {
            f64::NEG_INFINITY
        };
        worst.push(margin, || {
            json!({"hz": num(round(hz, 3)), "error_db": num(round(margin, 2)), "within": inside})
        });
    }
    j.tolerance_db = (j.judged > 0).then_some((f64::NAN, 0.0));
    j.worst = worst.items();
    j
}

/// Points judged as a run goes (a sine sweep's, a tone's): each at full level
/// is counted against its band, the worst kept one per frequency.
#[derive(Debug, Clone)]
pub struct Points {
    j: Judged,
    tol: Uniform,
    worst: Vec<(f64, f64, f64, bool)>,
}

impl Points {
    pub fn new(j: Judged) -> Points {
        Points {
            j,
            tol: Uniform::default(),
            worst: Vec::new(),
        }
    }

    /// One amplitude point: its frequency, measured value, target, and the band's
    /// low and high edges (absolute, as [`judge_band`] takes them).
    pub fn push(&mut self, hz: f64, m: f64, r: f64, lo: f64, hi: f64) {
        if !m.is_finite() || !r.is_finite() || r <= 0.0 || !(lo.is_finite() || hi.is_finite()) {
            return;
        }
        let inside = (!lo.is_finite() || m >= lo) && (!hi.is_finite() || m <= hi);
        let edge = |e: f64| {
            if e.is_finite() && e > 0.0 {
                db(e / r, false)
            } else {
                f64::NAN
            }
        };
        self.tol.see(edge(lo), edge(hi));
        let error = if m > 0.0 { db(m / r, false) } else { -300.0 };
        self.push_judged(hz, error, inside);
    }

    /// One point the controller judged itself: its frequency, its error in dB
    /// and whether it was within its tolerance.
    pub fn push_judged(&mut self, hz: f64, error: f64, inside: bool) {
        if !error.is_finite() {
            return;
        }
        self.j.judged += 1;
        if inside {
            self.j.within += 1;
        }
        let key = round(hz, 2);
        if let Some(w) = self.worst.iter_mut().find(|w| w.0 == key) {
            if error.abs() > w.1.abs() {
                *w = (key, error, hz, inside);
            }
        } else {
            self.worst.push((key, error, hz, inside));
        }
        // Keep the worst few frequencies only, so the tally stays small.
        if self.worst.len() > 4 * WORST {
            self.worst
                .sort_by(|a, b| b.1.abs().total_cmp(&a.1.abs()).then(a.2.total_cmp(&b.2)));
            self.worst.truncate(WORST);
        }
    }

    pub fn judged(mut self) -> Judged {
        self.worst
            .sort_by(|a, b| b.1.abs().total_cmp(&a.1.abs()).then(a.2.total_cmp(&b.2)));
        self.worst.truncate(WORST);
        self.j.tolerance_db = self.tol.get();
        self.j.worst = self
            .worst
            .iter()
            .map(|(_, e, hz, inside)| {
                json!({"hz": num(round(*hz, 3)), "error_db": num(round(*e, 2)), "within": inside})
            })
            .collect();
        self.j
    }
}

/// Pulses or plays judged as a run goes, each by the controller's own verdict:
/// how many at full level were judged and passed, and the worst few.
#[derive(Debug, Clone)]
pub struct Verdicts {
    j: Judged,
    worst: Worst,
}

impl Verdicts {
    pub fn new(j: Judged) -> Verdicts {
        Verdicts {
            j,
            worst: Worst::default(),
        }
    }

    /// One pulse or play the controller judged: whether it passed, how bad it
    /// was (larger is worse; one that failed ranks before every one that passed)
    /// and what to list when it is among the worst.
    pub fn push(&mut self, passed: bool, score: f64, item: impl FnOnce() -> Value) {
        self.j.judged += 1;
        if passed {
            self.j.within += 1;
        }
        let score = if score.is_finite() { score } else { 0.0 };
        self.worst
            .push(if passed { score } else { 1.0e12 + score }, item);
    }

    pub fn tolerance(mut self, t: Value) -> Verdicts {
        self.j.tolerance = Some(t);
        self
    }

    pub fn judged(&self) -> Judged {
        let mut j = self.j.clone();
        j.worst = self.worst.clone().items();
        j
    }
}

/// Time at full level on a module's own clock: each step's time and whether the
/// run was at full level through it.
#[derive(Debug, Clone, Copy, Default)]
pub struct FullLevelClock {
    last: Option<f64>,
    held_s: f64,
    reached: bool,
}

impl FullLevelClock {
    pub fn tick(&mut self, t_s: f64, at_full: bool) {
        if !t_s.is_finite() {
            return;
        }
        if at_full {
            self.reached = true;
            if let Some(last) = self.last {
                self.held_s += (t_s - last).max(0.0);
            }
            self.last = Some(t_s);
        } else {
            self.last = None;
        }
    }

    /// The time held at full level, `None` when the run never reached it.
    pub fn held_s(&self) -> Option<f64> {
        self.reached.then_some(self.held_s)
    }
}

/// The summary, built at the end.
#[derive(Debug, Clone)]
pub struct Outcome {
    module: &'static str,
    outcome: String,
    reason: Reason,
    protection: Option<String>,
    by: Option<String>,
    message: Value,
    duration_s: Option<f64>,
    full_level_s: Option<f64>,
    judged_on: Option<String>,
    judged: Vec<Judged>,
    spectra: Value,
    detail: Map<String, Value>,
}

impl Outcome {
    /// From the run's end as its state reports it (`outcome`, `message`, `at_s`
    /// and `trip`), with the controlled modules' reasons ([`Reason::of`]).
    pub fn new(module: &'static str, end: &Value) -> Outcome {
        let outcome = end
            .get("outcome")
            .and_then(Value::as_str)
            .unwrap_or("")
            .to_owned();
        let reason = Reason::of(&outcome);
        let mut o = Outcome {
            module,
            outcome,
            reason,
            protection: None,
            by: None,
            message: end.get("message").cloned().unwrap_or(Value::Null),
            duration_s: end.get("at_s").and_then(Value::as_f64),
            full_level_s: None,
            judged_on: None,
            judged: Vec::new(),
            spectra: Value::Null,
            detail: Map::new(),
        };
        o.protection = o.protection_of(end);
        o
    }

    fn protection_of(&self, end: &Value) -> Option<String> {
        if self.reason != Reason::Protection {
            return None;
        }
        let kind = end
            .get("trip")
            .and_then(|t| t.get("kind"))
            .and_then(Value::as_str);
        Some(kind.unwrap_or(&self.outcome).to_owned())
    }

    /// Take the reason from another vocabulary ([`Reason::of_host`]).
    pub fn reason(mut self, reason: Reason, end: &Value) -> Outcome {
        self.reason = reason;
        self.protection = self.protection_of(end);
        self
    }

    /// Who sent the end; kept only for a stop, an abort or a safe stop.
    pub fn by(mut self, by: Option<&str>) -> Outcome {
        self.by = by.filter(|_| self.reason.has_sender()).map(str::to_owned);
        self
    }

    pub fn duration_s(mut self, s: Option<f64>) -> Outcome {
        self.duration_s = s;
        self
    }

    pub fn full_level_s(mut self, s: Option<f64>) -> Outcome {
        self.full_level_s = s;
        self
    }

    /// What was judged, in words (the record and the moment).
    pub fn judged_on(mut self, words: impl Into<String>) -> Outcome {
        self.judged_on = Some(words.into());
        self
    }

    /// Name the control channel on the judged entries that name no channel and
    /// carry no label of their own.
    pub fn judged_index(mut self, index: u32) -> Outcome {
        for j in &mut self.judged {
            if j.index.is_none() && j.label.is_none() {
                j.index = Some(index);
            }
        }
        self
    }

    pub fn judge(mut self, j: Judged) -> Outcome {
        self.judged.push(j);
        self
    }

    pub fn judge_all(mut self, js: impl IntoIterator<Item = Judged>) -> Outcome {
        self.judged.extend(js);
        self
    }

    /// Where the full-level spectra are: the results and the record
    /// (`{"results": [...], "record": <index>, "why": ...}`).
    pub fn spectra(mut self, v: Value) -> Outcome {
        self.spectra = v;
        self
    }

    pub fn detail(mut self, key: &str, v: Value) -> Outcome {
        self.detail.insert(key.into(), v);
        self
    }

    /// True when every item judged was within its tolerance, false when one was
    /// not, null when nothing was judged.
    fn all_within(&self) -> Value {
        let judged: usize = self.judged.iter().map(|j| j.judged).sum();
        if judged == 0 {
            return Value::Null;
        }
        Value::from(self.judged.iter().all(|j| j.within == j.judged))
    }

    /// The time at full level is never more than the duration: both are on the
    /// run's test clock, so one that is (a module reading two clocks) is given
    /// as the duration, and `detail` keeps what was measured
    /// (`full_level_s_measured`).
    fn within_duration(mut self) -> Outcome {
        if let (Some(d), Some(f)) = (self.duration_s, self.full_level_s) {
            if round(f, 3) > round(d, 3) {
                self.detail
                    .insert("full_level_s_measured".into(), num(round(f, 3)));
                self.full_level_s = Some(d);
            }
        }
        self
    }

    pub fn to_json(&self) -> Value {
        json!({
            "module": self.module,
            "reason": self.reason.name(),
            "outcome": self.outcome,
            "protection": self.protection,
            "by": self.by,
            "message": self.message,
            "duration_s": self.duration_s.map_or(Value::Null, |s| num(round(s, 3))),
            "full_level_s": self.full_level_s.map_or(Value::Null, |s| num(round(s, 3))),
            "all_within": self.all_within(),
            "judged_on": self.judged_on,
            "judged": self.judged.iter().map(Judged::to_json).collect::<Vec<_>>(),
            "spectra": self.spectra,
            "detail": if self.detail.is_empty() { Value::Null } else { Value::Object(self.detail.clone()) },
        })
    }
}

/// Put the summary `make` builds into `end` as `outcome`. A summary that panics
/// is not allowed to take the end with it: `outcome` then says it could not be
/// made, and the end is written as before.
pub fn insert(end: &mut Map<String, Value>, make: impl FnOnce() -> Outcome) {
    let made = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        make().within_duration().to_json()
    }));
    let v = made.unwrap_or_else(|_| json!({"error": "the outcome summary could not be made"}));
    end.insert("outcome".into(), v);
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The summary as `insert` writes it.
    fn inserted(o: Outcome) -> Value {
        let mut end = Map::new();
        insert(&mut end, || o);
        end["outcome"].clone()
    }

    #[test]
    fn the_time_at_full_level_is_never_more_than_the_duration() {
        let end = json!({"outcome": "completed", "message": "done", "at_s": 10.0});
        // On one clock: kept as it is.
        let o = inserted(Outcome::new("random", &end).full_level_s(Some(6.0)));
        assert_eq!(o["full_level_s"], 6.0, "{o}");
        assert_eq!(o["detail"], Value::Null, "{o}");
        // Read off another clock: given as the duration, what was measured kept.
        let o = inserted(Outcome::new("random", &end).full_level_s(Some(39.0)));
        assert_eq!(o["full_level_s"], 10.0, "{o}");
        assert_eq!(o["detail"]["full_level_s_measured"], 39.0, "{o}");
        // A duration on the test clock replaces the end's.
        let o = inserted(
            Outcome::new("random", &end)
                .duration_s(Some(40.0))
                .full_level_s(Some(39.0)),
        );
        assert_eq!(o["duration_s"], 40.0, "{o}");
        assert_eq!(o["full_level_s"], 39.0, "{o}");
        let (d, f) = (o["duration_s"].as_f64(), o["full_level_s"].as_f64());
        assert!(f.unwrap() <= d.unwrap(), "{o}");
    }

    #[test]
    fn a_host_stopped_or_ended_as_the_service_shuts_down_is_its_safe_stop() {
        let shutdown = crate::random::run::SHUTDOWN_BY;
        let made = |word: &str, by: Option<&str>| {
            let end = json!({"outcome": word, "message": "ended"});
            Outcome::new("playback", &end)
                .reason(Reason::of_host_by(word, by), &end)
                .by(by)
                .to_json()
        };
        for word in ["stopped", "ended"] {
            let o = made(word, Some(shutdown));
            assert_eq!(o["reason"], "safe_stop", "{o}");
            assert_eq!(o["by"], shutdown, "{o}");
        }
        assert_eq!(made("stopped", Some("an operator"))["reason"], "stop");
        assert_eq!(made("ended", None)["reason"], "completed");
        // The abort the service sends when the stop takes too long stays an abort.
        assert_eq!(made("aborted", Some(shutdown))["reason"], "abort");
    }

    #[test]
    fn reasons_name_each_end() {
        assert_eq!(Reason::of("completed"), Reason::Completed);
        assert_eq!(Reason::of("operator_stop"), Reason::Stop);
        assert_eq!(Reason::of("operator_abort"), Reason::Abort);
        assert_eq!(Reason::of("aborted"), Reason::Protection);
        assert_eq!(Reason::of("not_converged"), Reason::Protection);
        assert_eq!(Reason::of("safe_stop"), Reason::SafeStop);
        assert_eq!(Reason::of("law_fault"), Reason::Fault);
        assert_eq!(Reason::of("cleared"), Reason::NotStarted);
        assert_eq!(Reason::of("something new"), Reason::Other);
        assert_eq!(Reason::of_host("aborted"), Reason::Abort);
        assert_eq!(Reason::of_host("stopped"), Reason::Stop);
        assert_eq!(Reason::of_host("response_abort"), Reason::Protection);
        assert_eq!(Reason::of_host("ended"), Reason::Completed);
        assert_eq!(Reason::of_host("drive_underrun"), Reason::Fault);
    }

    #[test]
    fn a_sender_is_kept_only_for_a_stop_an_abort_or_a_safe_stop() {
        let end = json!({"outcome": "completed", "message": "done", "at_s": 3.0});
        let o = Outcome::new("random", &end).by(Some("Shell (controller)"));
        assert_eq!(o.to_json()["by"], Value::Null);
        let end = json!({"outcome": "operator_stop", "message": "stopped", "at_s": 3.0});
        let o = Outcome::new("random", &end).by(Some("Shell (controller)"));
        assert_eq!(o.to_json()["by"], "Shell (controller)");
        assert_eq!(o.to_json()["reason"], "stop");
    }

    #[test]
    fn a_protection_is_named_by_its_trip() {
        let end = json!({"outcome": "aborted", "message": "m", "at_s": 1.5,
                         "trip": {"kind": "envelope", "abort_lines": 3}});
        let v = Outcome::new("random", &end).to_json();
        assert_eq!(v["reason"], "protection");
        assert_eq!(v["protection"], "envelope");
        let end = json!({"outcome": "not_converged", "message": "m", "trip": null});
        assert_eq!(
            Outcome::new("shock", &end).to_json()["protection"],
            "not_converged"
        );
    }

    #[test]
    fn a_band_counts_lines_within_and_lists_the_worst() {
        // Reference 1, band -3/+3 dB (power): 0.5 and 2.0 at the edges.
        let lines = (0..10).map(|k| {
            let m = match k {
                3 => 0.25, // -6 dB, outside
                7 => 2.5,  // +4 dB, outside
                _ => 1.0,
            };
            (10.0 * (k + 1) as f64, m, 1.0, 0.501_187, 1.995_262)
        });
        let j = judge_band(Judged::new(None, "control", "lines"), true, lines);
        assert_eq!((j.judged, j.within), (10, 8));
        assert_eq!(j.tolerance_db, Some((-3.0, 3.0)));
        let v = j.to_json();
        assert_eq!(v["fraction"], 0.8);
        assert_eq!(v["worst"][0]["hz"], 40);
        assert_eq!(v["worst"][0]["error_db"], -6.02);
        assert_eq!(v["worst"][0]["within"], false);
        assert_eq!(v["worst"][1]["hz"], 80);
        assert_eq!(v["worst"].as_array().unwrap().len(), WORST);
    }

    #[test]
    fn a_limit_is_met_at_or_under_its_ceiling() {
        let j = judge_limit(
            Judged::new(Some(2), "limit", "lines"),
            true,
            [(10.0, 0.5, 1.0), (20.0, 2.0, 1.0), (30.0, 1.0, 1.0)],
        );
        assert_eq!((j.judged, j.within), (3, 2));
        assert_eq!(j.to_json()["worst"][0]["hz"], 20);
        assert_eq!(j.to_json()["worst"][0]["error_db"], 3.01);
    }

    #[test]
    fn points_keep_one_worst_per_frequency() {
        let mut p = Points::new(Judged::new(Some(0), "control", "points"));
        for k in 0..100 {
            let hz = 20.0 + k as f64;
            p.push(hz, 1.0, 1.0, 0.9, 1.1);
        }
        p.push(50.0, 1.2, 1.0, 0.9, 1.1);
        p.push(50.0, 1.3, 1.0, 0.9, 1.1);
        let j = p.judged();
        assert_eq!((j.judged, j.within), (102, 100));
        assert_eq!(j.worst[0]["hz"], 50);
        assert_eq!(j.worst[0]["error_db"], 2.28);
        assert_eq!(j.worst[1]["error_db"], 0);
    }

    #[test]
    fn the_clock_counts_only_time_held_at_full_level() {
        let mut c = FullLevelClock::default();
        assert_eq!(c.held_s(), None);
        for (t, full) in [
            (0.0, false),
            (1.0, true),
            (2.0, true),
            (3.5, true),
            (4.0, false),
        ] {
            c.tick(t, full);
        }
        assert_eq!(c.held_s(), Some(2.5));
    }

    #[test]
    fn a_summary_that_panics_leaves_the_end_whole() {
        let mut end = Map::new();
        end.insert("run_uid".into(), Value::from("x"));
        insert(&mut end, || panic!("no summary"));
        assert_eq!(end["run_uid"], "x");
        assert!(end["outcome"]["error"].is_string());
    }
}
