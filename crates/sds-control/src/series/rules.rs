//! The rules, by name, and what a person may do at each stop: the table of
//! docs/series.md. `tests/series_rules.rs` holds the two to each other.

use serde::{Deserialize, Serialize};

/// What a person may release a stop with.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Choice {
    /// Carry the step out again from its beginning.
    Again,
    /// Take the finding on themselves and go on.
    GoOn,
    /// Tailor the test again, and sign again.
    TailorAgain,
    /// Do not run the test.
    LeaveOut,
    /// Go on after a stop somebody asked for.
    Resume,
    /// End the series.
    End,
}

impl Choice {
    pub fn name(self) -> &'static str {
        match self {
            Choice::Again => "again",
            Choice::GoOn => "go_on",
            Choice::TailorAgain => "tailor_again",
            Choice::LeaveOut => "leave_out",
            Choice::Resume => "resume",
            Choice::End => "end",
        }
    }

    pub fn from_name(s: &str) -> Option<Choice> {
        [
            Choice::Again,
            Choice::GoOn,
            Choice::TailorAgain,
            Choice::LeaveOut,
            Choice::Resume,
            Choice::End,
        ]
        .into_iter()
        .find(|c| c.name() == s)
    }
}

macro_rules! rules {
    ($($rule:ident $name:literal [$($choice:ident),*];)*) => {
        /// A rule: what an outcome does. One that offers choices stops the series.
        #[derive(Debug, Clone, Copy, PartialEq, Eq, Hash, PartialOrd, Ord, Serialize, Deserialize)]
        pub enum Rule { $(#[serde(rename = $name)] $rule,)* }

        impl Rule {
            /// Every rule, in the table's order.
            pub const ALL: &'static [Rule] = &[$(Rule::$rule,)*];

            pub fn name(self) -> &'static str {
                match self { $(Rule::$rule => $name,)* }
            }

            /// The releases a person may choose from at its stop; empty when it does not stop.
            pub fn choices(self) -> &'static [Choice] {
                match self { $(Rule::$rule => &[$(Choice::$choice,)*],)* }
            }
        }
    };
}

rules! {
    ModelCurrent "model_current" [];
    ModelOtherUnit "model_other_unit" [];
    ModelClosing "model_closing" [Again, GoOn, End];
    ModelAbrupt "model_abrupt" [Again, End];
    ModelNotTheOne "model_not_the_one" [Again, End];
    ModelEnded "model_ended" [Again, End];
    TailoredInside "tailored_inside" [];
    TailoredForPerson "tailored_for_person" [GoOn, Again, LeaveOut, End];
    TailoredRefused "tailored_refused" [Again, LeaveOut, End];
    NotTailored "not_tailored" [Again, LeaveOut, End];
    RevisionAsSigned "revision_as_signed" [];
    RevisionChanged "revision_changed" [Again, TailorAgain, LeaveOut, End];
    BeforeCurrent "before_current" [];
    BeforeDriftedStep "before_drifted_step" [];
    BeforeDrifted "before_drifted" [GoOn, Again, LeaveOut, End];
    BeforeComparedStep "before_compared_step" [];
    BeforeCompared "before_compared" [GoOn, Again, LeaveOut, End];
    BeforeAlarm "before_alarm" [GoOn, Again, LeaveOut, End];
    BeforeChanged "before_changed" [GoOn, Again, LeaveOut, End];
    BeforeSetupFault "before_setup_fault" [Again, LeaveOut, End];
    BeforeBurstAgain "before_burst_again" [];
    BeforeBurst "before_burst" [Again, LeaveOut, End];
    BeforeNotThis "before_not_this" [Again, LeaveOut, End];
    RunCompleted "run_completed" [];
    RunRecipe "run_recipe" [GoOn, Again, End];
    RunNotStarted "run_not_started" [Again, LeaveOut, End];
    RunHeld "run_held" [GoOn, Again, End];
    RunEnded "run_ended" [GoOn, Again, End];
    RunAbove "run_above" [GoOn, End];
    AfterCurrent "after_current" [];
    AfterDriftedStep "after_drifted_step" [];
    AfterDrifted "after_drifted" [GoOn, Again, End];
    AfterComparedStep "after_compared_step" [];
    AfterCompared "after_compared" [GoOn, Again, End];
    AfterAlarm "after_alarm" [GoOn, Again, End];
    AfterChanged "after_changed" [GoOn, Again, End];
    AfterSetupFault "after_setup_fault" [Again, End];
    AfterBurstAgain "after_burst_again" [];
    AfterBurst "after_burst" [GoOn, Again, End];
    AfterNotThis "after_not_this" [Again, End];
    StepFailed "step_failed" [Again, End];
    PersonStopped "person_stopped" [Resume, End];
}
