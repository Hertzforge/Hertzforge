//! The levels of a schedule whose alarms or aborts are switched off: `alarms_off_db` and
//! `aborts_off_db` in a test's `schedule`, each a list of the schedule's own levels
//! (schema/PROTOCOL.md, "Alarms and Aborts by Level"). Every test type reads them here, so
//! they mean the same in each.

use crate::protocol::MethodError;
use crate::table::{Item, Report};
use hertzforge_channel_table::level_bands::LevelSwitches;
use serde_json::{json, Map, Value};

pub const ALARMS_OFF: &str = "alarms_off_db";
pub const ABORTS_OFF: &str = "aborts_off_db";

/// The two lists as a setup gives them.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct LevelsOff {
    pub alarms_db: Vec<f64>,
    pub aborts_db: Vec<f64>,
}

/// A finding on a list: `(reason, field, message)`.
pub type Finding = (&'static str, String, String);

fn same(a: f64, b: f64) -> bool {
    (a - b).abs() < 1e-6
}

impl LevelsOff {
    /// Read from a `schedule` object at `path`. Absent or null: none off.
    pub fn parse(schedule: &Map<String, Value>, path: &str) -> Result<Self, MethodError> {
        let list = |key: &str| -> Result<Vec<f64>, MethodError> {
            let at = format!("{path}.{key}");
            match schedule.get(key) {
                None | Some(Value::Null) => Ok(Vec::new()),
                Some(Value::Array(a)) => a
                    .iter()
                    .enumerate()
                    .map(|(i, v)| {
                        v.as_f64().filter(|x| x.is_finite()).ok_or_else(|| {
                            MethodError::bad_params(
                                &format!("{at}[{i}]"),
                                format!("\"{at}[{i}]\" must be a level in dB"),
                            )
                        })
                    })
                    .collect(),
                Some(_) => Err(MethodError::bad_params(
                    &at,
                    format!("\"{at}\" must be a list of levels in dB"),
                )),
            }
        };
        Ok(LevelsOff {
            alarms_db: list(ALARMS_OFF)?,
            aborts_db: list(ABORTS_OFF)?,
        })
    }

    pub fn is_none(&self) -> bool {
        self.alarms_db.is_empty() && self.aborts_db.is_empty()
    }

    /// Against the schedule's levels: `(errors, warnings)`. A level the schedule does not have
    /// is an error, so an edited level never leaves a switch behind it. Aborts off at the
    /// highest level is a warning: it is allowed, and it is said.
    pub fn check(&self, levels: &[f64], path: &str) -> (Vec<Finding>, Vec<Finding>) {
        let mut errors = Vec::new();
        for (key, list, what) in [
            (ALARMS_OFF, &self.alarms_db, "alarms"),
            (ABORTS_OFF, &self.aborts_db, "aborts"),
        ] {
            for (i, db) in list.iter().enumerate() {
                if !levels.iter().any(|l| same(*l, *db)) {
                    errors.push((
                        "not_a_schedule_level",
                        format!("{path}.{key}[{i}]"),
                        format!("The {what} are switched off at {db} dB, which is not a level of the schedule."),
                    ));
                }
            }
        }
        let mut warnings = Vec::new();
        let top = levels.iter().copied().fold(f64::NEG_INFINITY, f64::max);
        if let Some(i) = self.aborts_db.iter().position(|db| same(*db, top)) {
            warnings.push((
                "aborts_off_at_full_level",
                format!("{path}.{ABORTS_OFF}[{i}]"),
                format!(
                    "The aborts on the control are off at {top} dB, the highest level. The drive \
                     limits and each channel's own abort still stop the run."
                ),
            ));
        }
        (errors, warnings)
    }

    /// [`Self::check`], into a setup's report.
    pub fn report(&self, levels: &[f64], path: &str, report: &mut Report) {
        let (errors, warnings) = self.check(levels, path);
        let item = |(reason, field, message)| Item::field(reason, field, message);
        report.errors.extend(errors.into_iter().map(item));
        report.warnings.extend(warnings.into_iter().map(item));
    }

    /// For the controller: each of the schedule's levels and what it judges.
    pub fn switches(&self, levels: &[f64]) -> LevelSwitches {
        LevelSwitches::from_lists(levels, &self.alarms_db, &self.aborts_db)
    }

    /// `schedule` with the lists added, for a run's record. Nothing off adds nothing, so a run
    /// without them records what it always has.
    pub fn described(&self, mut schedule: Value) -> Value {
        if !self.alarms_db.is_empty() {
            schedule[ALARMS_OFF] = json!(self.alarms_db);
        }
        if !self.aborts_db.is_empty() {
            schedule[ABORTS_OFF] = json!(self.aborts_db);
        }
        schedule
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const LEVELS: [f64; 3] = [-12.0, -9.0, 0.0];

    fn off(v: Value) -> LevelsOff {
        LevelsOff::parse(v.as_object().unwrap(), "config.schedule").unwrap()
    }

    #[test]
    fn the_lists_switch_the_levels_they_name() {
        let o = off(json!({"alarms_off_db": [-12, -9], "aborts_off_db": [-12]}));
        let s = o.switches(&LEVELS);
        let at = |db| (s.at(db).alarms, s.at(db).aborts);
        assert_eq!(at(-12.0), (false, false));
        assert_eq!(at(-9.0), (false, true));
        assert_eq!(at(0.0), (true, true));
        assert_eq!(o.check(&LEVELS, "schedule"), (vec![], vec![]));
        let v = o.described(json!({}));
        assert_eq!(
            v,
            json!({"alarms_off_db": [-12.0, -9.0], "aborts_off_db": [-12.0]})
        );
    }

    #[test]
    fn absent_and_null_are_all_on_and_record_nothing() {
        for v in [
            json!({}),
            json!({"alarms_off_db": null, "aborts_off_db": []}),
        ] {
            let o = off(v);
            assert!(o.is_none() && o.switches(&LEVELS).is_all_on());
            assert_eq!(o.described(json!({})), json!({}));
        }
    }

    #[test]
    fn a_level_the_schedule_does_not_have_is_refused_and_the_top_level_is_said() {
        let (errors, warnings) = off(json!({"aborts_off_db": [-6, 0]})).check(&LEVELS, "schedule");
        assert_eq!(errors.len(), 1);
        assert_eq!(
            (errors[0].0, errors[0].1.as_str()),
            ("not_a_schedule_level", "schedule.aborts_off_db[0]")
        );
        assert_eq!(warnings.len(), 1);
        assert_eq!(warnings[0].0, "aborts_off_at_full_level");
        let bad = json!({"alarms_off_db": ["x"]});
        assert!(LevelsOff::parse(bad.as_object().unwrap(), "config.schedule").is_err());
    }
}
