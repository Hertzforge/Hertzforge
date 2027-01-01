//! The test spec run at more or less than it says: the scale on the whole profile, and how far a
//! run goes over the spec as sent, by its scale or by a level above 0 dB. Random's rules, on the
//! peak g a sine is given in. Every quantity of a profile goes as the amplitude, so one factor
//! scales acceleration, velocity and displacement alike.

use super::config::{WireSine, LEVEL_DB_RANGE};
use super::profile::{peaks, quantity_name};
use crate::protocol::{num, MethodError};
use crate::random::config::{did_you_mean, round, signed_db, SCALE_G_RANGE};
use crate::shock::config::Obj;
use crate::table::{Item, Report};
use hertzforge_sine::SineProfile;
use serde_json::{json, Value};

/// What a scale's value is of.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum ScaleBy {
    /// Times the peak g: 2 is +6 dB.
    PeakG,
    Db,
}

const BY: [(&str, ScaleBy); 2] = [("peak_g", ScaleBy::PeakG), ("db", ScaleBy::Db)];

/// The whole test spec scaled up or down.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct SpecScale {
    pub by: ScaleBy,
    pub value: f64,
}

impl SpecScale {
    /// `scale` of a profile on the wire, absent or null for none.
    pub(crate) fn parse(profile: &Obj<'_>) -> Result<Option<SpecScale>, MethodError> {
        let Some(o) = profile.opt_obj("scale")? else {
            return Ok(None);
        };
        Ok(Some(SpecScale {
            by: o.choice("by", &BY, None)?,
            value: o.f64("value")?,
        }))
    }

    /// What it multiplies the profile by; `None` for a size that is not accepted.
    fn factor(self) -> Option<f64> {
        let (lo, hi, _) = self.accepted();
        (lo..=hi).contains(&self.value).then_some(match self.by {
            ScaleBy::PeakG => self.value,
            ScaleBy::Db => 10f64.powf(self.value / 20.0),
        })
    }

    fn accepted(self) -> (f64, f64, &'static str) {
        match self.by {
            ScaleBy::PeakG => (SCALE_G_RANGE.0, SCALE_G_RANGE.1, "times"),
            ScaleBy::Db => (LEVEL_DB_RANGE.0, LEVEL_DB_RANGE.1, "dB"),
        }
    }

    /// `sent` at this scale; as sent for a size that is not accepted, which the checks refuse.
    pub fn of(self, sent: &SineProfile) -> SineProfile {
        let factor = self.factor().unwrap_or(1.0);
        let mut p = sent.clone();
        for row in &mut p.rows {
            row.value *= factor;
        }
        p
    }

    pub fn check(self, r: &mut Report) {
        if self.factor().is_none() {
            let (lo, hi, unit) = self.accepted();
            r.errors.push(Item::field(
                "out_of_range",
                "profile.scale.value",
                format!(
                    "The scale is {}; it runs from {lo} to {hi} {unit}.",
                    num(self.value)
                ),
            ));
        }
    }
}

/// The scale on the test spec, with the spec before and after it.
#[derive(Debug, Clone, PartialEq)]
pub struct AppliedScale {
    pub scale: SpecScale,
    pub db: f64,
    pub spec_peak_g: f64,
    pub peak_g: f64,
    rows: Value,
}

impl AppliedScale {
    pub fn message(&self) -> String {
        let db = signed_db(self.db);
        let how = match self.scale.by {
            ScaleBy::PeakG => format!("{}x on peak g ({db})", self.scale.value),
            ScaleBy::Db => db,
        };
        format!(
            "Scaled {how}: {} g peak, where the test spec is {} g peak.",
            round(self.peak_g, 3),
            round(self.spec_peak_g, 3)
        )
    }

    pub fn to_json(&self) -> Value {
        let by = BY.iter().find(|(_, b)| *b == self.scale.by).unwrap().0;
        json!({"by": by, "value": num(self.scale.value), "db": num(round(self.db, 3)),
               "spec_peak_g": num(round(self.spec_peak_g, 3)),
               "peak_g": num(round(self.peak_g, 3)), "rows": self.rows,
               "message": self.message()})
    }
}

/// How far a run goes over the test spec.
#[derive(Debug, Clone, PartialEq)]
pub struct AboveSpec {
    /// The run's highest level, dB from the test spec.
    pub db: f64,
    /// The test spec, and what the highest level asks for, g peak.
    pub spec_peak_g: f64,
    pub peak_g: f64,
    /// A level above 0 dB over a spec scaled down: over the scaled spec, not the original.
    pub as_scaled: bool,
    /// The dB that may have lost its minus sign.
    pub unsigned_db: Option<f64>,
}

impl AboveSpec {
    /// What the operator confirms, and what the run's record says was confirmed.
    pub fn message(&self) -> String {
        format!(
            "This run goes to {} g peak, {} dB above the test spec{} of {} g peak.",
            round(self.peak_g, 3),
            round(self.db, 2),
            if self.as_scaled { " as scaled" } else { "" },
            round(self.spec_peak_g, 3)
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
}

impl WireSine {
    /// The scale on the test spec, or `None` where it is run as sent.
    pub fn applied_scale(&self) -> Option<AppliedScale> {
        let scale = self.scale?;
        let factor = scale.factor().filter(|f| *f != 1.0)?;
        let band = self.test.band();
        let rows = self.sent_profile.rows.iter().zip(&self.profile.rows);
        Some(AppliedScale {
            scale,
            db: 20.0 * factor.log10(),
            spec_peak_g: peaks(&self.sent_profile, band)?.accel_g,
            peak_g: peaks(&self.profile, band)?.accel_g,
            rows: rows
                .map(|(before, after)| {
                    json!({"freq_hz": num(before.freq_hz),
                           "quantity": quantity_name(before.quantity),
                           "spec_value": num(before.value), "value": num(after.value)})
                })
                .collect(),
        })
    }

    /// How far the run goes over the test spec as sent; `None` where it does not.
    pub fn above_spec(&self) -> Option<AboveSpec> {
        let top = self.levels_db.iter().copied().reduce(f64::max)?;
        let scale = self.applied_scale();
        // Rounded, so that a level that undoes the scale to the last digit is at the spec.
        let total = round(top + scale.as_ref().map_or(0.0, |s| s.db), 3);
        let as_scaled = total <= 0.0;
        if as_scaled && top <= 0.0 {
            return None;
        }
        let (db, spec) = if as_scaled {
            (top, &self.profile)
        } else {
            (total, &self.sent_profile)
        };
        let spec_peak_g = peaks(spec, self.test.band())?.accel_g;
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
        })
    }

    /// Name a scale and each level above the test spec with what it asks for: a minus sign
    /// left out is the usual way to get one.
    pub(super) fn warn_above_spec(&self, r: &mut Report) {
        let scale = self.applied_scale();
        if let Some(s) = scale.as_ref().filter(|s| s.db > 0.0) {
            let mut message = s.message();
            if s.scale.by == ScaleBy::Db {
                message = format!("{message} {}", did_you_mean(s.scale.value));
            }
            r.warnings.push(Item::field(
                "scale_above_spec",
                "profile.scale.value",
                message,
            ));
        }
        let Some(p) = peaks(&self.profile, self.test.band()) else {
            return;
        };
        for (i, db) in self.levels_db.iter().enumerate().filter(|(_, l)| **l > 0.0) {
            r.warnings.push(Item::field(
                "level_above_spec",
                format!("schedule.levels_db[{i}]"),
                format!(
                    "+{db} dB is above the test spec{}: {} g peak, where the spec is {} g peak. {}",
                    if scale.is_some() { " as scaled" } else { "" },
                    round(p.accel_g * 10f64.powf(db / 20.0), 3),
                    round(p.accel_g, 3),
                    did_you_mean(*db)
                ),
            ));
        }
    }
}
