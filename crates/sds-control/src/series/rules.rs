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

    /// Its name on a screen.
    pub fn title(self) -> &'static str {
        match self {
            Choice::Again => "Do the Step Again",
            Choice::GoOn => "Go On",
            Choice::TailorAgain => "Tailor Again",
            Choice::LeaveOut => "Leave the Test Out",
            Choice::Resume => "Go On With the Series",
            Choice::End => "End the Series",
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

            /// The releases a person may choose from at its stop, the most cautious first;
            /// empty when it does not stop.
            pub fn choices(self) -> &'static [Choice] {
                match self { $(Rule::$rule => &[$(Choice::$choice,)*],)* }
            }
        }
    };
}

rules! {
    ModelCurrent "model_current" [];
    ModelOtherUnit "model_other_unit" [];
    ModelClosing "model_closing" [End, Again, GoOn];
    ModelAbrupt "model_abrupt" [End, Again];
    ModelNotTheOne "model_not_the_one" [End, Again];
    ModelEnded "model_ended" [End, Again];
    TailoredInside "tailored_inside" [];
    TailoredForPerson "tailored_for_person" [End, LeaveOut, Again, GoOn];
    TailoredRefused "tailored_refused" [End, LeaveOut, Again];
    NotTailored "not_tailored" [End, LeaveOut, Again];
    RevisionAsSigned "revision_as_signed" [];
    RevisionChanged "revision_changed" [End, LeaveOut, TailorAgain, Again];
    BeforeCurrent "before_current" [];
    BeforeDriftedStep "before_drifted_step" [];
    BeforeDrifted "before_drifted" [End, LeaveOut, Again, GoOn];
    BeforeComparedStep "before_compared_step" [];
    BeforeCompared "before_compared" [End, LeaveOut, Again, GoOn];
    BeforeAlarm "before_alarm" [End, LeaveOut, Again, GoOn];
    BeforeChanged "before_changed" [End, LeaveOut, Again, GoOn];
    BeforeSetupFault "before_setup_fault" [End, LeaveOut, Again];
    BeforeBurstAgain "before_burst_again" [];
    BeforeBurst "before_burst" [End, LeaveOut, Again];
    BeforeNotThis "before_not_this" [End, LeaveOut, Again];
    BeforeFailed "before_failed" [End, LeaveOut, Again];
    RunCompleted "run_completed" [];
    RunRecipe "run_recipe" [End, Again, GoOn];
    RunNotJudged "run_not_judged" [End, Again, GoOn];
    RunNotStarted "run_not_started" [End, LeaveOut, Again];
    RunHeld "run_held" [End, Again, GoOn];
    RunEnded "run_ended" [End, Again, GoOn];
    RunAbove "run_above" [End, GoOn];
    AfterCurrent "after_current" [];
    AfterDriftedStep "after_drifted_step" [];
    AfterDrifted "after_drifted" [End, Again, GoOn];
    AfterComparedStep "after_compared_step" [];
    AfterCompared "after_compared" [End, Again, GoOn];
    AfterAlarm "after_alarm" [End, Again, GoOn];
    AfterChanged "after_changed" [End, Again, GoOn];
    AfterChangedDuring "after_changed_during" [End, Again, GoOn];
    AfterSetupFault "after_setup_fault" [End, Again];
    AfterBurstAgain "after_burst_again" [];
    AfterBurst "after_burst" [End, Again, GoOn];
    AfterNotThis "after_not_this" [End, Again];
    StepFailed "step_failed" [End, Again];
    PersonStopped "person_stopped" [End, Resume];
    SeatLost "seat_lost" [End, Resume];
    RevisionDeclined "revision_declined" [End, LeaveOut, TailorAgain, GoOn];
    SigningDeclined "signing_declined" [End, Again];
}
