//! The pre-run checks: what the setup and the identified system predict about a
//! run before anything drives at test level.
//!
//! A run computes them once, when its identification is done (the review hold, or
//! the moment the run would have held for review), and shows them in its state as
//! `feasibility.checks` beside the shaker-ratings verdict it took at arm, so a
//! person at the review screen, or any client, reads one `feasibility` object. The
//! same list goes into the run's log as one `feasibility` entry, and so into the
//! run record (schema/PROTOCOL.md, "Pre-Run Checks").
//!
//! Every check is deterministic: the same setup and the same identification give
//! the same list. A check names a risk the run can be predicted to meet; it never
//! stops the run, and a run with warnings proceeds as one without. A check that
//! finds nothing says so (severity `info`), and a module with no check says that
//! none applies, so the list is never empty once the identification is done.
//!
//! The checks themselves are pure functions of plain inputs, one file per module:
//! [`random`] (lines the trust gate never corrects, drive headroom), [`sine`]
//! (target jumps at profile breaks, drive headroom), [`shock`] (the
//! identification's coverage of a classical pulse's energy and of an SRS's bands)
//! [`mixed`] (tone sums and differences on the floor's lines) and [`twr`] (the least
//! error a replication can reach against its gate, drive headroom, its own high-pass).

pub mod mixed;
pub mod random;
pub mod shock;
pub mod sine;
pub mod twr;

use crate::protocol::num;
use serde_json::{json, Map, Value};

/// How much a check's finding matters. Neither blocks the run.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Severity {
    /// A risk the run can be predicted to meet: a person should read it before
    /// proceeding.
    Warning,
    /// What the check found when there is no risk, or a fact worth knowing.
    Info,
}

impl Severity {
    pub fn name(self) -> &'static str {
        match self {
            Severity::Warning => "warning",
            Severity::Info => "info",
        }
    }
}

/// One check's finding: a stable code, its severity, a sentence for a person and
/// the numbers it rests on.
#[derive(Debug, Clone, PartialEq)]
pub struct Check {
    /// The check's stable name on the wire (`uncorrected_lines`, `drive_headroom`,
    /// `target_jump`, `pulse_coverage`, `band_coverage`, `tone_products`, `error_floor`,
    /// `reference_highpass`, `none_apply`).
    pub code: &'static str,
    pub severity: Severity,
    /// What it found, in words for the person at the review screen.
    pub message: String,
    /// The numbers, by name.
    pub values: Map<String, Value>,
}

impl Check {
    pub fn new(code: &'static str, severity: Severity, message: String, values: Value) -> Check {
        Check {
            code,
            severity,
            message,
            values: match values {
                Value::Object(m) => m,
                _ => Map::new(),
            },
        }
    }

    pub fn is_warning(&self) -> bool {
        self.severity == Severity::Warning
    }

    pub fn to_json(&self) -> Value {
        json!({"code": self.code, "severity": self.severity.name(), "message": self.message,
               "values": Value::Object(self.values.clone())})
    }
}

/// The checks as the wire carries them.
pub fn checks_json(checks: &[Check]) -> Value {
    Value::Array(checks.iter().map(Check::to_json).collect())
}

/// The state's `feasibility` object: the verdict against the shaker's ratings
/// taken at arm, and `checks`, null until the identification is done. Null before
/// arm.
pub fn feasibility_json(
    verdict: Option<&(&'static str, String)>,
    checks: Option<&[Check]>,
) -> Value {
    match verdict {
        None => Value::Null,
        Some((verdict, message)) => json!({
            "verdict": verdict,
            "message": message,
            "checks": checks.map_or(Value::Null, checks_json),
        }),
    }
}

/// The finding of a module none of the checks applies to.
pub fn none_apply(what: &str) -> Check {
    Check::new(
        "none_apply",
        Severity::Info,
        format!("No pre-run check applies to {what}."),
        json!({}),
    )
}

/// The run log's words for the checks: how many warnings, then each warning's
/// sentence.
pub fn log_text(checks: &[Check]) -> String {
    let warnings: Vec<&Check> = checks.iter().filter(|c| c.is_warning()).collect();
    match warnings.len() {
        0 => "pre-run checks: no warnings".to_owned(),
        n => format!(
            "pre-run checks: {n} warning{}. {}",
            if n == 1 { "" } else { "s" },
            warnings
                .iter()
                .map(|c| c.message.as_str())
                .collect::<Vec<_>>()
                .join(" ")
        ),
    }
}

/// The run log entry's data: the checks whole.
pub fn log_data(checks: &[Check]) -> Value {
    json!({"checks": checks_json(checks)})
}

/// `x` to `d` decimals, as a JSON number (null when not finite).
pub(crate) fn rnd(x: f64, d: i32) -> Value {
    let p = 10f64.powi(d);
    num((x * p).round() / p)
}

/// `x` to `d` decimals, for a sentence.
pub(crate) fn words(x: f64, d: usize) -> String {
    format!("{x:.d$}")
}

/// Runs of neighbouring indices (each next index one more than the last) as
/// `(first, last)` pairs, in order.
pub(crate) fn runs(idx: &[usize]) -> Vec<(usize, usize)> {
    let mut out: Vec<(usize, usize)> = Vec::new();
    for &k in idx {
        match out.last_mut() {
            Some((_, last)) if k == *last + 1 => *last = k,
            _ => out.push((k, k)),
        }
    }
    out
}

/// Frequency ranges for a sentence: `"5.0 to 9.0 Hz"`, `"14.0 Hz"`, at most
/// `shown` of them, then how many more.
pub(crate) fn ranges_words(ranges: &[(f64, f64)], shown: usize) -> String {
    let mut parts: Vec<String> = ranges
        .iter()
        .take(shown)
        .map(|&(a, b)| {
            if (b - a).abs() < 1e-9 {
                format!("{a:.1} Hz")
            } else {
                format!("{a:.1} to {b:.1} Hz")
            }
        })
        .collect();
    let more = ranges.len().saturating_sub(shown);
    if more > 0 {
        parts.push(format!(
            "{more} more range{}",
            if more == 1 { "" } else { "s" }
        ));
    }
    parts.join(", ")
}

/// Frequency ranges as JSON `[[lo, hi], ...]`, Hz to 0.01.
pub(crate) fn ranges_json(ranges: &[(f64, f64)]) -> Value {
    Value::Array(
        ranges
            .iter()
            .map(|&(a, b)| json!([rnd(a, 2), rnd(b, 2)]))
            .collect(),
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_check_carries_its_code_severity_words_and_numbers() {
        let c = Check::new(
            "drive_headroom",
            Severity::Warning,
            "words".into(),
            json!({"x": 1}),
        );
        assert_eq!(
            c.to_json(),
            json!({"code": "drive_headroom", "severity": "warning", "message": "words",
                   "values": {"x": 1}})
        );
    }

    #[test]
    fn the_feasibility_object_holds_the_verdict_and_the_checks() {
        let v = ("pass", "fine".to_owned());
        assert_eq!(feasibility_json(None, None), Value::Null);
        assert_eq!(
            feasibility_json(Some(&v), None),
            json!({"verdict": "pass", "message": "fine", "checks": null})
        );
        let c = [none_apply("this test")];
        let j = feasibility_json(Some(&v), Some(&c));
        assert_eq!(j["checks"][0]["code"], "none_apply");
        assert_eq!(j["checks"][0]["severity"], "info");
    }

    #[test]
    fn the_log_names_each_warning() {
        let w = Check::new("a", Severity::Warning, "First.".into(), json!({}));
        let i = Check::new("b", Severity::Info, "Fine.".into(), json!({}));
        assert_eq!(
            log_text(std::slice::from_ref(&i)),
            "pre-run checks: no warnings"
        );
        assert_eq!(
            log_text(&[w.clone(), i, w]),
            "pre-run checks: 2 warnings. First. First."
        );
    }

    #[test]
    fn runs_and_ranges() {
        assert_eq!(runs(&[1, 2, 3, 7, 9, 10]), vec![(1, 3), (7, 7), (9, 10)]);
        assert_eq!(
            ranges_words(&[(5.0, 9.0), (14.0, 14.0), (20.0, 21.0)], 2),
            "5.0 to 9.0 Hz, 14.0 Hz, 1 more range"
        );
    }
}
