//! What a series came to, test by test (docs/series.md, "What a Series Comes To"). A test is
//! completed only when its run went to its own end at its level and was judged passed;
//! nothing a person says at a stop makes it so.

use super::rules::Rule;
use super::signing::Actor;
use serde::{Deserialize, Serialize};

/// The outcome of a run that a protection of the article ended.
pub(super) const PROTECTION: &str = "aborted";

/// Whether a run's outcome says that a stop or an abort somebody asked for ended it.
pub(super) fn by_request(how: &str) -> bool {
    how.starts_with("operator_")
}

/// How a test ended.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum TestEnd {
    #[default]
    NotRun,
    Completed,
    /// It ran to its end and a pass condition was not met.
    NotPassed,
    /// It ran to its end and nothing judged it, or not all could be judged.
    NotJudged,
    /// It ran in a higher start than it was allowed.
    StartedAbove,
    StoppedByPerson,
    StoppedByAgent,
    /// A limit was crossed, whoever asked for a stop beside it.
    EndedByProtection,
    EndedEarly,
    EndNotKnown,
    /// It was held at its check, or its start was refused.
    DidNotLeaveCheck,
    LeftOut,
}

impl TestEnd {
    pub const ALL: [TestEnd; 12] = [
        TestEnd::Completed,
        TestEnd::NotPassed,
        TestEnd::NotJudged,
        TestEnd::StartedAbove,
        TestEnd::StoppedByPerson,
        TestEnd::StoppedByAgent,
        TestEnd::EndedByProtection,
        TestEnd::EndedEarly,
        TestEnd::EndNotKnown,
        TestEnd::DidNotLeaveCheck,
        TestEnd::LeftOut,
        TestEnd::NotRun,
    ];

    /// What the rule that judged a run's outcome makes of its test. `how` is the outcome of a
    /// run that ended early, `None` when its end is not known.
    pub(super) fn of(
        rule: Option<Rule>,
        how: Option<&str>,
        judged: bool,
        asked_by: Option<&Actor>,
    ) -> TestEnd {
        match (rule, how) {
            (Some(Rule::RunCompleted), _) if judged => TestEnd::Completed,
            (Some(Rule::RunCompleted | Rule::RunNotJudged), _) => TestEnd::NotJudged,
            (Some(Rule::RunRecipe), _) => TestEnd::NotPassed,
            (Some(Rule::RunAbove), _) => TestEnd::StartedAbove,
            (Some(Rule::RunHeld | Rule::RunNotStarted), _) => TestEnd::DidNotLeaveCheck,
            (Some(Rule::RunEnded), None) => TestEnd::EndNotKnown,
            // What ended the run decides, never who asked for something beside it.
            (Some(Rule::RunEnded), Some(how)) => match asked_by {
                Some(Actor::Agent(_)) if by_request(how) => TestEnd::StoppedByAgent,
                _ if by_request(how) => TestEnd::StoppedByPerson,
                _ if how == PROTECTION => TestEnd::EndedByProtection,
                _ => TestEnd::EndedEarly,
            },
            _ => TestEnd::NotRun,
        }
    }

    /// Said of one test.
    pub fn words(self) -> &'static str {
        match self {
            TestEnd::Completed => "Completed and passed",
            TestEnd::NotPassed => "Ran to its end and did not pass",
            TestEnd::NotJudged => "Ran to its end and was not judged",
            TestEnd::StartedAbove => "Started higher than it was allowed",
            TestEnd::StoppedByPerson => "Stopped by a person",
            TestEnd::StoppedByAgent => "Stopped by an agent",
            TestEnd::EndedByProtection => "Ended by its protection",
            TestEnd::EndedEarly => "Ended early",
            TestEnd::EndNotKnown => "Its end is not known",
            TestEnd::DidNotLeaveCheck => "Did not leave its check",
            TestEnd::LeftOut => "Left out by a person",
            TestEnd::NotRun => "Not run",
        }
    }

    /// Said of `n` tests in a sentence.
    fn counted(self, n: usize) -> String {
        let many = n != 1;
        let said = match self {
            TestEnd::Completed => "completed",
            TestEnd::NotPassed if many => "ran to their end and did not pass",
            TestEnd::NotPassed => "ran to its end and did not pass",
            TestEnd::NotJudged if many => "ran to their end and were not judged",
            TestEnd::NotJudged => "ran to its end and was not judged",
            TestEnd::StartedAbove if many => "started higher than they were allowed",
            TestEnd::StartedAbove => "started higher than it was allowed",
            TestEnd::StoppedByPerson => "stopped by a person",
            TestEnd::StoppedByAgent => "stopped by an agent",
            TestEnd::EndedByProtection if many => "ended by their protection",
            TestEnd::EndedByProtection => "ended by its protection",
            TestEnd::EndedEarly => "ended early",
            TestEnd::EndNotKnown => "whose end is not known",
            TestEnd::DidNotLeaveCheck if many => "did not leave their check",
            TestEnd::DidNotLeaveCheck => "did not leave its check",
            TestEnd::LeftOut => "left out by a person",
            TestEnd::NotRun => "not run",
        };
        format!("{n} {said}")
    }
}

/// What a series whose tests ended as `ends` came to. `completed` is whether it went to its own
/// end, and `article` is what the last check read when it was not as the model.
pub(super) fn sentence(ends: &[TestEnd], completed: bool, article: Option<&str>) -> String {
    let count = |e: TestEnd| ends.iter().filter(|x| **x == e).count();
    let (done, of) = (count(TestEnd::Completed), ends.len());
    let tests = if of == 1 { "test" } else { "tests" };
    let mut said = if done == of {
        let word = if completed { "Completed" } else { "Ended" };
        format!("{word}: {done} of {of} {tests} completed and passed.")
    } else {
        let rest: Vec<String> = TestEnd::ALL
            .into_iter()
            .filter(|e| *e != TestEnd::Completed && count(*e) > 0)
            .map(|e| e.counted(count(e)))
            .collect();
        format!(
            "Ended: {done} of {of} {tests} completed. {}.",
            rest.join(", ")
        )
    };
    if let Some(a) = article {
        said += &format!(" The article reads {a}.");
    }
    said
}

/// A run's outcome in the words of a sentence that begins "The run".
pub(super) fn how_words(how: &str) -> String {
    match how {
        "operator_stop" => "was stopped by its controlled stop".into(),
        "operator_abort" => "was aborted by a person".into(),
        "safe_stop" => "was stopped by the service".into(),
        "aborted" => "was ended by its protection".into(),
        "completed" => "ran to its end".into(),
        "fault" => "ended with a fault".into(),
        other => format!("ended early ({})", other.replace('_', " ")),
    }
}
