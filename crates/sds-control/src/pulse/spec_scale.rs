//! A pulse test run higher or lower than its spec as sent: the whole spec scaled, by a
//! multiplier on its peak g or in dB, and a run that goes above it, which a person
//! confirms. The spec as sent is kept; the run is of the scaled one.

use crate::protocol::{num, MethodError};
use crate::shock::config::{round, Obj, LEVEL_DB_RANGE};
use crate::table::{Item, Report};
use serde_json::{json, Map, Value};

/// The least and the most a spec's peak may be multiplied by.
const SCALE_RANGE: (f64, f64) = (0.001, 4.0);

/// What a scale's value is of.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScaleBy {
    /// Times the peak g: 2 is +6 dB.
    PeakG,
    Db,
}

/// The whole test spec scaled up or down, the spec as sent kept.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Scale {
    pub by: ScaleBy,
    pub value: f64,
}

impl Scale {
    /// `scale` of a pulse or a target object; `None` when absent or null.
    pub(crate) fn parse(spec: &Obj<'_>) -> Result<Option<Scale>, MethodError> {
        let Some(o) = spec.opt_obj("scale")? else {
            return Ok(None);
        };
        Ok(Some(Scale {
            by: o.choice(
                "by",
                &[("peak_g", ScaleBy::PeakG), ("db", ScaleBy::Db)],
                None,
            )?,
            value: o.f64("value")?,
        }))
    }

    fn accepted(self) -> (f64, f64, &'static str) {
        match self.by {
            ScaleBy::PeakG => (SCALE_RANGE.0, SCALE_RANGE.1, "times"),
            ScaleBy::Db => (LEVEL_DB_RANGE.0, LEVEL_DB_RANGE.1, "dB"),
        }
    }

    /// What it multiplies every g of the spec by; `None` for a size that is not accepted.
    fn sized(self) -> Option<f64> {
        let (lo, hi, _) = self.accepted();
        (lo..=hi).contains(&self.value).then(|| match self.by {
            ScaleBy::PeakG => self.value,
            ScaleBy::Db => 10f64.powf(self.value / 20.0),
        })
    }

    /// What the spec is multiplied by: 1 without a scale, and for one [`check`] refuses.
    pub fn factor(scale: Option<Scale>) -> f64 {
        scale.and_then(Scale::sized).unwrap_or(1.0)
    }

    fn name(self) -> &'static str {
        match self.by {
            ScaleBy::PeakG => "peak_g",
            ScaleBy::Db => "db",
        }
    }
}

/// A test spec as sent, and what it is run at.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct Spec<'a> {
    /// The spec's peak as sent, g.
    pub peak_g: f64,
    /// What the peak is of, after the number: `g peak`.
    pub of: &'static str,
    pub scale: Option<Scale>,
    pub levels_db: &'a [f64],
}

/// The scale on the test spec, with its peak before and after.
#[derive(Debug, Clone, PartialEq)]
pub struct AppliedScale {
    pub scale: Scale,
    pub db: f64,
    pub spec_peak_g: f64,
    pub peak_g: f64,
    of: &'static str,
}

impl AppliedScale {
    pub fn message(&self) -> String {
        let db = signed_db(self.db);
        let how = match self.scale.by {
            ScaleBy::PeakG => format!("{}x on peak g ({db})", num(self.scale.value)),
            ScaleBy::Db => db,
        };
        format!(
            "Scaled {how}: {} {of}, where the test spec is {} {of}.",
            num(round(self.peak_g, 3)),
            num(round(self.spec_peak_g, 3)),
            of = self.of,
        )
    }

    fn to_json(&self) -> Value {
        json!({"by": self.scale.name(), "value": num(self.scale.value),
               "db": num(round(self.db, 3)), "spec_peak_g": num(round(self.spec_peak_g, 3)),
               "peak_g": num(round(self.peak_g, 3)), "message": self.message()})
    }
}

/// How far a run goes over the test spec, by a level above 0 dB or by the spec's scale.
#[derive(Debug, Clone, PartialEq)]
pub struct AboveSpec {
    /// The run's highest level, dB from the test spec.
    pub db: f64,
    /// The test spec, and what the highest level asks for.
    pub spec_peak_g: f64,
    pub peak_g: f64,
    /// A level above 0 dB over a spec scaled down: over the scaled spec, not the original.
    pub as_scaled: bool,
    /// The dB that may have lost its minus sign.
    pub unsigned_db: Option<f64>,
    of: &'static str,
}

impl AboveSpec {
    /// What the operator confirms, and what the run's record says was confirmed.
    pub fn message(&self) -> String {
        format!(
            "This run goes to {} {of}, {} dB above the test spec{} of {} {of}.",
            num(round(self.peak_g, 3)),
            num(round(self.db, 2)),
            as_scaled(self.as_scaled),
            num(round(self.spec_peak_g, 3)),
            of = self.of,
        )
    }

    pub fn to_json(&self) -> Value {
        let mut out = json!({"db": num(round(self.db, 3)),
               "spec_peak_g": num(round(self.spec_peak_g, 3)),
               "peak_g": num(round(self.peak_g, 3)), "message": self.message()});
        if let Some(db) = self.unsigned_db {
            out["question"] = json!(did_you_mean(db));
        }
        out
    }

    /// The refusal of an arm nobody has confirmed.
    pub fn unconfirmed(&self) -> MethodError {
        MethodError::named(
            crate::protocol::ErrorCode::Refused,
            "above_spec_unconfirmed",
            format!("{} Confirm it to arm.", self.message()),
        )
        .with_detail(json!({"above_spec": self.to_json()}))
    }
}

impl Spec<'_> {
    /// The scale on the spec, or `None` where it is run as sent.
    pub fn applied(&self) -> Option<AppliedScale> {
        let scale = self.scale?;
        let factor = scale.sized().filter(|f| *f != 1.0)?;
        Some(AppliedScale {
            scale,
            db: 20.0 * factor.log10(),
            spec_peak_g: self.peak_g,
            peak_g: self.peak_g * factor,
            of: self.of,
        })
    }

    /// How far the run goes over the spec as sent, by a level above 0 dB, by its scale or
    /// by both; `None` where it does not.
    pub fn above(&self) -> Option<AboveSpec> {
        let top = self.levels_db.iter().copied().reduce(f64::max)?;
        let scale = self.applied();
        // Rounded, so that a level that undoes the scale to the last digit is at the spec.
        let total = round(top + scale.as_ref().map_or(0.0, |s| s.db), 3);
        let as_scaled = total <= 0.0;
        if as_scaled && top <= 0.0 {
            return None;
        }
        let (db, spec_peak_g) = if as_scaled {
            (top, scale.as_ref()?.peak_g)
        } else {
            (total, self.peak_g)
        };
        Some(AboveSpec {
            db,
            spec_peak_g,
            peak_g: spec_peak_g * 10f64.powf(db / 20.0),
            as_scaled,
            unsigned_db: Some(top).filter(|t| *t > 0.0).or_else(|| {
                scale
                    .map(|s| s.scale)
                    .filter(|s| s.by == ScaleBy::Db)
                    .map(|s| s.value)
            }),
            of: self.of,
        })
    }

    /// Refuse a scale of no accepted size, and name one and each level above the spec with
    /// what it asks for: a minus sign left out is the usual way to get one. `field` is the
    /// scale's value in the configuration.
    pub fn check(&self, r: &mut Report, field: &str) {
        if let Some(s) = self.scale.filter(|s| s.sized().is_none()) {
            let (lo, hi, unit) = s.accepted();
            r.errors.push(Item::field(
                "out_of_range",
                field,
                format!(
                    "The test spec's scale is {}; it is from {} to {} {unit}.",
                    num(s.value),
                    num(lo),
                    num(hi)
                ),
            ));
            return;
        }
        let scale = self.applied();
        if let Some(s) = scale.as_ref().filter(|s| s.db > 0.0) {
            let mut message = s.message();
            if s.scale.by == ScaleBy::Db {
                message = format!("{message} {}", did_you_mean(s.scale.value));
            }
            r.warnings
                .push(Item::field("scale_above_spec", field, message));
        }
        let peak = scale.as_ref().map_or(self.peak_g, |s| s.peak_g);
        for (i, &db) in self.levels_db.iter().enumerate().filter(|(_, l)| **l > 0.0) {
            r.warnings.push(Item::field(
                "level_above_spec",
                format!("schedule.levels_db[{i}]"),
                format!(
                    "+{} dB is above the test spec{}: {} {of}, where the spec is {} {of}. {}",
                    num(db),
                    as_scaled(scale.is_some()),
                    num(round(peak * 10f64.powf(db / 20.0), 3)),
                    num(round(peak, 3)),
                    did_you_mean(db),
                    of = self.of,
                ),
            ));
        }
    }
}

/// `scale` and `above_spec` in a configuration's derived values, each where there is one.
pub fn describe(derived: &mut Value, scale: Option<&AppliedScale>, above: Option<&AboveSpec>) {
    if let Some(s) = scale {
        derived["scale"] = s.to_json();
    }
    if let Some(a) = above {
        derived["above_spec"] = a.to_json();
    }
}

/// `above_spec_confirmed` of an arm's params.
pub fn confirmed(params: &Map<String, Value>) -> Result<bool, MethodError> {
    match params.get("above_spec_confirmed") {
        None | Some(Value::Null) => Ok(false),
        Some(Value::Bool(b)) => Ok(*b),
        Some(_) => Err(MethodError::bad_params(
            "above_spec_confirmed",
            "\"above_spec_confirmed\" is true or false.",
        )),
    }
}

fn as_scaled(yes: bool) -> &'static str {
    if yes {
        " as scaled"
    } else {
        ""
    }
}

/// `+6.02 dB`: a level with its sign, to the hundredth.
fn signed_db(db: f64) -> String {
    let db = round(db, 2);
    format!("{}{} dB", if db > 0.0 { "+" } else { "" }, num(db))
}

fn did_you_mean(db: f64) -> String {
    format!("Did you mean -{} dB?", num(db))
}

#[cfg(test)]
mod tests {
    use super::*;

    fn spec(scale: Option<(ScaleBy, f64)>, levels_db: &[f64]) -> Spec<'_> {
        Spec {
            peak_g: 20.0,
            of: "g peak",
            scale: scale.map(|(by, value)| Scale { by, value }),
            levels_db,
        }
    }

    #[test]
    fn a_scale_is_on_peak_g_or_in_db_and_says_what_it_makes_of_the_spec() {
        for (by, value, peak, said) in [
            (
                ScaleBy::PeakG,
                2.0,
                40.0,
                "Scaled 2x on peak g (+6.02 dB): 40 g peak, where the test spec is 20 g peak.",
            ),
            (
                ScaleBy::PeakG,
                0.5,
                10.0,
                "Scaled 0.5x on peak g (-6.02 dB): 10 g peak, where the test spec is 20 g peak.",
            ),
            (
                ScaleBy::Db,
                -3.0,
                14.159,
                "Scaled -3 dB: 14.159 g peak, where the test spec is 20 g peak.",
            ),
        ] {
            let s = spec(Some((by, value)), &[0.0]).applied().unwrap();
            assert!((s.peak_g - peak).abs() < 1e-3, "{}", s.peak_g);
            assert_eq!(s.message(), said);
        }
        assert_eq!(spec(Some((ScaleBy::Db, 0.0)), &[0.0]).applied(), None);
        assert_eq!(Scale::factor(None), 1.0);
    }

    #[test]
    fn the_spec_as_sent_is_what_a_run_goes_above() {
        let above = |scale, levels: &[f64]| spec(scale, levels).above();
        assert_eq!(above(None, &[-6.0, 0.0]), None);
        // A schedule that stops short of a scale's rise stays under the original.
        assert_eq!(above(Some((ScaleBy::Db, 6.0)), &[-6.0]), None);
        let a = above(None, &[0.0, 3.0]).unwrap();
        assert_eq!(
            a.message(),
            "This run goes to 28.251 g peak, 3 dB above the test spec of 20 g peak."
        );
        assert_eq!(a.to_json()["question"], "Did you mean -3 dB?");
        let a = above(Some((ScaleBy::PeakG, 2.0)), &[0.0]).unwrap();
        assert!((a.peak_g - 40.0).abs() < 1e-2 && a.unsigned_db.is_none());
        // Under the original, yet above 0 dB: a minus sign left out is still asked about.
        let a = above(Some((ScaleBy::Db, -6.0)), &[3.0]).unwrap();
        assert!(a.as_scaled && a.db == 3.0);
        assert!(a.message().contains("above the test spec as scaled of"));
    }

    #[test]
    fn a_rise_is_warned_of_and_a_scale_of_no_accepted_size_is_refused() {
        let report = |scale, levels: &[f64]| {
            let mut r = Report::default();
            spec(scale, levels).check(&mut r, "pulse.scale.value");
            r
        };
        let reasons = |r: &Report| r.warnings.iter().map(|w| w.reason).collect::<Vec<_>>();
        let r = report(Some((ScaleBy::Db, 6.0)), &[-3.0, 0.0, 1.0]);
        assert_eq!(reasons(&r), ["scale_above_spec", "level_above_spec"]);
        assert!(r.warnings[0].message.ends_with("Did you mean -6 dB?"));
        assert_eq!(
            reasons(&report(Some((ScaleBy::PeakG, 0.5)), &[0.0])),
            [""; 0]
        );
        for (by, value) in [
            (ScaleBy::PeakG, 0.0),
            (ScaleBy::PeakG, 4.1),
            (ScaleBy::Db, 12.5),
            (ScaleBy::Db, -61.0),
        ] {
            let r = report(Some((by, value)), &[0.0]);
            assert_eq!(r.errors.len(), 1, "{by:?} {value}");
            assert_eq!(r.errors[0].reason, "out_of_range");
        }
    }
}
