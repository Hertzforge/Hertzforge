//! Which levels of a schedule judge the control against its alarm and abort bands.
//!
//! A level can have its alarms off, its aborts off, or both. Off covers the bands around the
//! target only. What protects the equipment and what finds a lost control signal are never
//! switched here: the drive ceiling and the drive abort, each channel's own abort, a limit
//! channel's abort, an overload, and the divergence and servo-fault aborts.

use serde::{Deserialize, Serialize};

/// How near two levels are one, dB.
const SAME_DB: f64 = 1e-6;

/// What is judged at a level.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Judged {
    pub alarms: bool,
    pub aborts: bool,
}

/// One level of the schedule and what is judged there.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
pub struct LevelBands {
    pub level_db: f64,
    pub alarms: bool,
    pub aborts: bool,
}

/// A schedule's levels and what each judges. Empty, every level judges both.
#[derive(Debug, Clone, PartialEq, Default, Serialize, Deserialize)]
pub struct LevelSwitches(Vec<LevelBands>);

impl LevelSwitches {
    /// From a schedule's levels, in any order. Kept only where some level has one off.
    pub fn new(levels: impl IntoIterator<Item = LevelBands>) -> Self {
        let mut v: Vec<LevelBands> = levels.into_iter().collect();
        if v.iter().all(|l| l.alarms && l.aborts) {
            v.clear();
        }
        v.sort_by(|a, b| a.level_db.total_cmp(&b.level_db));
        LevelSwitches(v)
    }

    /// From a schedule's levels and the lists of those with alarms and with aborts off.
    pub fn from_lists(levels: &[f64], alarms_off: &[f64], aborts_off: &[f64]) -> Self {
        let off = |list: &[f64], db: f64| list.iter().any(|l| (l - db).abs() <= SAME_DB);
        Self::new(levels.iter().map(|&level_db| LevelBands {
            level_db,
            alarms: !off(alarms_off, level_db),
            aborts: !off(aborts_off, level_db),
        }))
    }

    /// Every level judges both.
    pub fn is_all_on(&self) -> bool {
        self.0.is_empty()
    }

    /// What is judged at `level_db`. Between two levels, as on a ramp or after an operator's
    /// step, it is what the upper one judges, so the bands are on before the level that wants
    /// them is reached. Under the lowest it is the lowest's, and over the highest both are
    /// judged. Two entries at one level judge whatever either does.
    pub fn at(&self, level_db: f64) -> Judged {
        let on = Judged {
            alarms: true,
            aborts: true,
        };
        if self.0.is_empty() || !level_db.is_finite() {
            return on;
        }
        let Some(next) = self.0.iter().find(|l| l.level_db >= level_db - SAME_DB) else {
            return on;
        };
        self.0
            .iter()
            .filter(|l| (l.level_db - next.level_db).abs() <= SAME_DB)
            .fold(
                Judged {
                    alarms: false,
                    aborts: false,
                },
                |j, l| Judged {
                    alarms: j.alarms || l.alarms,
                    aborts: j.aborts || l.aborts,
                },
            )
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn switches(levels: &[(f64, bool, bool)]) -> LevelSwitches {
        LevelSwitches::new(levels.iter().map(|&(level_db, alarms, aborts)| LevelBands {
            level_db,
            alarms,
            aborts,
        }))
    }

    fn at(s: &LevelSwitches, db: f64) -> (bool, bool) {
        let j = s.at(db);
        (j.alarms, j.aborts)
    }

    #[test]
    fn each_level_judges_what_it_says_and_the_upper_one_governs_between_two() {
        let s = switches(&[
            (-12.0, false, false),
            (-9.0, false, false),
            (-6.0, true, false),
            (0.0, true, true),
        ]);
        assert_eq!(at(&s, -21.0), (false, false), "the soft start");
        assert_eq!(at(&s, -12.0), (false, false));
        assert_eq!(at(&s, -9.0), (false, false));
        assert_eq!(at(&s, -8.9), (true, false), "the ramp to -6 dB");
        assert_eq!(at(&s, -6.0), (true, false));
        assert_eq!(at(&s, -5.0), (true, true));
        assert_eq!(at(&s, 0.0), (true, true));
    }

    #[test]
    fn all_on_past_the_schedule_or_where_nothing_is_off() {
        let s = switches(&[(-6.0, false, false), (0.0, false, false)]);
        assert_eq!(at(&s, 0.5), (true, true), "over the highest level");
        assert_eq!(at(&s, f64::NAN), (true, true));
        let none = switches(&[(-6.0, true, true), (0.0, true, true)]);
        assert!(none.is_all_on());
        assert_eq!(none, LevelSwitches::default());
        assert_eq!(at(&none, -6.0), (true, true));
    }

    #[test]
    fn two_entries_at_one_level_judge_what_either_does() {
        let s = switches(&[(-6.0, false, true), (-6.0, true, false), (0.0, true, true)]);
        assert_eq!(at(&s, -6.0), (true, true));
    }
}
