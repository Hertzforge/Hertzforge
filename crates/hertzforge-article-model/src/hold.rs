//! A stored model in a run: what the run waits for, what a check's verdict allows, and
//! what the ledger is told. It is the same for every test module.
//!
//! [`Hold`] drives nothing and writes nothing. The module plays the bursts, takes the
//! model and writes the entries; it asks here before each and says what came of it:
//!
//! 1. [`Hold::may_check`], then [`Hold::begun`] once the burst has started;
//! 2. [`Hold::judged`] with the reading, which answers a [`Decision`];
//! 3. on [`Decision::Take`], the module takes the model and says so with
//!    [`Hold::taken`]. Only then is there an entry that says the model was used, so a
//!    ledger never holds one for a run that did not take it.

use crate::check::Alarms;
use crate::ledger::{Action, ActionKind, CheckKind, SetupState, Verdict};

/// The most check bursts one run plays, the repeats and the check after the run among
/// them: each drives the test article again.
pub const MOST_BURSTS: u32 = 3;

/// How a loaded model is used.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Mode {
    /// The test identifies as it always does, and the result is compared.
    Compare,
    /// The model replaces the identification; the start-up schedule stays.
    Step,
    /// The model replaces the identification and the start-up is shortened.
    StartAtLevel,
}

impl Mode {
    pub fn name(self) -> &'static str {
        match self {
            Mode::Compare => "compare",
            Mode::Step => "step",
            Mode::StartAtLevel => "start_at_level",
        }
    }

    pub fn from_name(s: &str) -> Option<Mode> {
        [Mode::Compare, Mode::Step, Mode::StartAtLevel]
            .into_iter()
            .find(|m| m.name() == s)
    }
}

/// The mode a run goes on in after a check, without a person: `None` when it holds.
/// Start at level needs a current check of the model's own unit in a setup declared
/// untouched. A reading with an alarm holds on any setup.
pub fn mode_after(
    asked: Mode,
    setup: SetupState,
    verdict: Verdict,
    alarms: Alarms,
) -> Option<Mode> {
    if alarms.any() {
        return None;
    }
    match verdict {
        Verdict::Current if setup == SetupState::Same => Some(asked),
        Verdict::Current | Verdict::Drifted | Verdict::ComparedOnly => Some(match asked {
            Mode::StartAtLevel => Mode::Step,
            asked => asked,
        }),
        Verdict::Changed | Verdict::NotJudgedSetup | Verdict::NotJudgedBurst => None,
    }
}

/// Where a run stands with its model.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    /// The model is loaded and a check is waited for.
    Loaded,
    /// A burst is playing.
    Checking,
    /// A reading waits for a person's acknowledgment.
    HeldForPerson,
    /// The run may take the model and has not said yet whether it did.
    Taking,
    /// The run holds the model.
    Adopted,
    /// The run ended without taking the model.
    Refused,
}

/// Why something asked of the model is refused: the refusal's name, and in words.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Refusal {
    pub name: &'static str,
    pub message: String,
}

fn refusal(name: &'static str, message: impl Into<String>) -> Refusal {
    Refusal {
        name,
        message: message.into(),
    }
}

/// One reason a run holds after a check: its name on the wire, and in words.
pub type HoldReason = (&'static str, String);

/// What a burst came to.
#[derive(Debug, Clone)]
pub struct Reading {
    pub verdict: Verdict,
    pub alarms: Alarms,
    /// The gauge or gauges behind `alarms.one_gauge`, by the test's own names.
    pub one_gauge: String,
    /// The gauges judged on too few lines, by name, when there are any.
    pub gauges_short: Option<String>,
    /// A response read far over the model's prediction and ended the burst, in words.
    pub over_prediction: Option<String>,
    /// Why the burst could not be judged, in words, when it could not.
    pub not_judged: Option<String>,
}

/// What is written of a check.
#[derive(Debug, Clone)]
pub struct Outcome {
    pub kind: CheckKind,
    pub action: Action,
    /// The burst was a repeat of one that could not be judged.
    pub repeat: bool,
    pub message: String,
}

impl Outcome {
    /// The test's own identification was compared with the model, and nothing more.
    pub fn compared(message: String) -> Outcome {
        Outcome {
            kind: CheckKind::BeforeTest,
            action: action(ActionKind::Recorded),
            repeat: false,
            message,
        }
    }
}

/// What a run does after a check.
#[derive(Debug)]
pub enum Decision<B> {
    /// Write this, and wait ([`Hold::waiting`]), or end the run after its last check.
    Write(Outcome),
    /// Write this and play the burst once more.
    Repeat(Outcome),
    /// Take the model with this burst, then [`Hold::taken`].
    Take(B),
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
struct Asked {
    after: bool,
    repeat: bool,
}

/// What is written, and the mode the run goes on in, once it has taken the model.
#[derive(Debug)]
struct Pending {
    outcome: Outcome,
    mode: Mode,
    why: Option<&'static str>,
    by_person: Option<(String, String)>,
}

/// A stored model in one run. `B` is the module's own record of a burst.
#[derive(Debug)]
pub struct Hold<B> {
    asked: Mode,
    in_force: Mode,
    why: Option<&'static str>,
    setup: SetupState,
    state: State,
    burst: Option<Asked>,
    bursts: u32,
    because: Option<(Vec<HoldReason>, String)>,
    /// The burst a person's acknowledgment is waited for on.
    kept: Option<B>,
    /// What is written once the run has taken the model.
    pending: Option<Pending>,
    acknowledged: Option<(String, String)>,
    after_due: bool,
}

fn action(kind: ActionKind) -> Action {
    Action {
        kind,
        child_model: None,
        person: None,
        note: None,
    }
}

impl<B> Hold<B> {
    /// A model loaded in `asked` onto a setup that stands as `setup`; `check_after`
    /// checks it once more after a run that completed.
    pub fn new(asked: Mode, setup: SetupState, check_after: bool) -> Self {
        Hold {
            asked,
            in_force: asked,
            why: None,
            setup,
            state: State::Loaded,
            burst: None,
            bursts: 0,
            because: None,
            kept: None,
            pending: None,
            acknowledged: None,
            after_due: check_after,
        }
    }

    pub fn state(&self) -> State {
        self.state
    }

    /// The mode in force, and why it is not the one asked for.
    pub fn mode(&self) -> (Mode, Option<&'static str>) {
        (self.in_force, self.why)
    }

    /// What the run waits for before it goes on: `check` or `acknowledge`. A run in
    /// compare mode waits for neither.
    pub fn waiting(&self) -> Option<&'static str> {
        match self.state {
            State::Loaded if self.asked != Mode::Compare => Some("check"),
            State::HeldForPerson => Some("acknowledge"),
            _ => None,
        }
    }

    /// Why the last check left the run holding, and in words.
    pub fn because(&self) -> Option<(&[HoldReason], &str)> {
        self.because.as_ref().map(|(r, m)| (&r[..], m.as_str()))
    }

    /// Bursts begun, and how many this run may still play.
    pub fn bursts(&self) -> (u32, u32) {
        (self.bursts, MOST_BURSTS.saturating_sub(self.bursts))
    }

    /// Who went on past a reading, and their reason.
    pub fn acknowledged(&self) -> Option<(&str, &str)> {
        let (by, reason) = self.acknowledged.as_ref()?;
        Some((by, reason))
    }

    /// Whether a check may be played now, before the run.
    pub fn may_check(&self) -> Result<(), Refusal> {
        if self.asked == Mode::Compare {
            return Err(refusal(
                "wrong_state",
                "In compare mode the test's own identification is what the model is compared \
                 with, so there is no check burst to play.",
            ));
        }
        match self.state {
            State::Loaded => self.one_left(),
            State::Checking => Err(refusal(
                "check_playing",
                "A check burst is already playing.",
            )),
            // A later burst would read the same article with other noise: near a gate,
            // some would pass.
            State::HeldForPerson => Err(refusal(
                "acknowledgment_awaited",
                "This check's reading waits for a person's acknowledgment, and another check does \
                 not take its place. Go on with a reason, or stop the run.",
            )),
            State::Taking | State::Adopted | State::Refused => Err(refusal(
                "wrong_state",
                "The model is checked before the run uses it, and this run is past that.",
            )),
        }
    }

    fn one_left(&self) -> Result<(), Refusal> {
        if self.bursts < MOST_BURSTS {
            return Ok(());
        }
        Err(refusal(
            "no_check_left",
            format!(
                "This run has played its {MOST_BURSTS} check bursts, and each one drives the test \
                 article. Stop the run and find out why the check gives no verdict."
            ),
        ))
    }

    /// The burst that [`Hold::may_check`] allowed, or the repeat [`Hold::judged`] asked
    /// for, has started.
    pub fn begun(&mut self) {
        let repeat = self.burst.take().is_some_and(|b| b.repeat);
        self.play(Asked {
            after: false,
            repeat,
        });
    }

    fn play(&mut self, asked: Asked) {
        self.bursts += 1;
        self.because = None;
        self.burst = Some(asked);
        self.state = State::Checking;
    }

    /// Whether the check after a run that completed is due. It is asked for once.
    pub fn after_due(&mut self) -> bool {
        let due = std::mem::take(&mut self.after_due);
        due && self.state == State::Adopted && self.one_left().is_ok()
    }

    /// The burst after the run has started.
    pub fn begun_after(&mut self) {
        self.play(Asked {
            after: true,
            repeat: false,
        });
    }

    /// The burst that was asked for could not be started or was not finished.
    pub fn not_played(&mut self) {
        if self.burst.take().is_some_and(|b| b.after) {
            self.state = State::Adopted;
        } else if self.state == State::Checking {
            self.state = State::Loaded;
        }
    }

    /// What the run does with a reading. `burst` is what the module needs to take the
    /// model by; without one the model is never taken.
    pub fn judged(&mut self, r: Reading, burst: Option<B>) -> Decision<B> {
        let asked = self.burst.take().unwrap_or(Asked {
            after: false,
            repeat: false,
        });
        let mut reasons = reasons(&r);
        if asked.after {
            // Nothing is left for the run to do with it.
            self.state = State::Adopted;
            return Decision::Write(Outcome {
                kind: CheckKind::AfterTest,
                action: action(ActionKind::Recorded),
                repeat: asked.repeat,
                message: with(
                    "Checked after the run and recorded.",
                    &r.gauges_short,
                    &reasons,
                ),
            });
        }
        let on = mode_after(self.asked, self.setup, r.verdict, r.alarms);
        let burst = match (on.filter(|_| reasons.is_empty()), burst) {
            (Some(mode), Some(burst)) => {
                let (kind, message, why) = goes_on(r.verdict, mode);
                self.state = State::Taking;
                self.pending = Some(Pending {
                    outcome: Outcome {
                        kind: CheckKind::BeforeTest,
                        action: action(kind),
                        repeat: asked.repeat,
                        message: with(message, &r.gauges_short, &reasons),
                    },
                    mode,
                    why: (mode != self.asked).then_some(why),
                    by_person: None,
                });
                return Decision::Take(burst);
            }
            (_, burst) => burst,
        };
        // The setup named in a verdict of not judged is corrected and checked again;
        // anything else to be looked at takes a person's word, on any setup.
        let not_judged = matches!(r.verdict, Verdict::NotJudgedSetup | Verdict::NotJudgedBurst);
        let left = self.bursts < MOST_BURSTS;
        let mut kind = ActionKind::StoppedForPerson;
        let mut again = false;
        let message = match r.verdict {
            Verdict::NotJudgedBurst if !asked.repeat && left => {
                (kind, again) = (ActionKind::BurstRepeated, true);
                "The burst could not be judged, so it is played once more."
            }
            Verdict::NotJudgedBurst => {
                "The burst could not be judged. Look at the setup and check again, or stop the run."
            }
            Verdict::NotJudgedSetup => {
                "The check points at the setup and not at the test article. Correct it and check \
                 again, or stop the run."
            }
            Verdict::ComparedOnly => {
                "The setup is not the model's own, so the reading is not judged, but it is not one \
                 to go on with unseen. The run holds until a person acknowledges it with a reason, \
                 or stops it."
            }
            Verdict::Current | Verdict::Drifted => {
                "The response has drifted from the model. The run holds until a person \
                 acknowledges it with a reason, or stops it."
            }
            Verdict::Changed => {
                "The response has changed from the model. The run holds until a person \
                 acknowledges it with a reason, or stops it."
            }
        };
        if reasons.is_empty() {
            reasons.push(match r.verdict {
                Verdict::NotJudgedSetup => ("setup_fault", "a gauge could not be used".into()),
                Verdict::NotJudgedBurst => (
                    "burst_not_judged",
                    r.not_judged
                        .clone()
                        .unwrap_or_else(|| "the burst was too short or too noisy".into()),
                ),
                _ => ("resonance", "a resonance came or went".into()),
            });
        }
        let mut message = with(message, &r.gauges_short, &reasons);
        if not_judged && !again && !left {
            message.push_str(" No check burst is left in this run.");
        }
        let words: Vec<&str> = reasons.iter().map(|r| r.1.as_str()).collect();
        let outcome = Outcome {
            kind: CheckKind::BeforeTest,
            action: Action {
                note: (!again).then(|| words.join(", and ")),
                ..action(kind)
            },
            repeat: asked.repeat,
            message: message.clone(),
        };
        if again {
            self.state = State::Loaded;
            self.burst = Some(Asked {
                after: false,
                repeat: true,
            });
            return Decision::Repeat(outcome);
        }
        self.because = Some((reasons, message));
        // A reading that was judged holds even when there is no burst to take the model
        // by: checking again never lowers it, and the run can then only be stopped.
        self.state = if not_judged {
            State::Loaded
        } else {
            self.kept = burst;
            State::HeldForPerson
        };
        Decision::Write(outcome)
    }

    /// A person goes on past the reading that waits for one. Answers the burst to take
    /// the model with, then [`Hold::taken`]. The run keeps its own schedule.
    pub fn acknowledge(&mut self, by: &str, reason: &str) -> Result<B, Refusal> {
        if self.state == State::Checking {
            return Err(refusal(
                "check_playing",
                "A check burst is playing, so there is no reading to acknowledge yet.",
            ));
        }
        let kept = self
            .kept
            .take()
            .filter(|_| self.state == State::HeldForPerson);
        let Some(burst) = kept else {
            return Err(refusal(
                "wrong_state",
                "Only a reading that waits for a person is acknowledged; a check that was not \
                 judged is played again, or the run is stopped.",
            ));
        };
        self.state = State::Taking;
        self.pending = Some(Pending {
            outcome: Outcome {
                kind: CheckKind::BeforeTest,
                action: Action {
                    person: Some(by.to_owned()),
                    note: Some(reason.to_owned()),
                    ..action(ActionKind::AcceptedByPerson)
                },
                repeat: false,
                message: format!("{by} went on after this reading: {reason}"),
            },
            mode: Mode::Step,
            why: (self.asked != Mode::Step).then_some("a person acknowledged the check's reading"),
            by_person: Some((by.to_owned(), reason.to_owned())),
        });
        Ok(burst)
    }

    /// The mode the run takes the model in, between [`Decision::Take`] or
    /// [`Hold::acknowledge`] and [`Hold::taken`].
    pub fn taking(&self) -> Option<Mode> {
        self.pending.as_ref().map(|p| p.mode)
    }

    /// Whether the run took the model it was told to take. The entry to write: that
    /// the model is used, or, for a check whose run ended first, the reading alone.
    /// `None` when there is nothing to write, an acknowledgment that came to nothing.
    pub fn taken(&mut self, took: bool) -> Option<Outcome> {
        let p = self.pending.take()?;
        self.because = None;
        if took {
            self.state = State::Adopted;
            (self.in_force, self.why) = (p.mode, p.why);
            self.acknowledged = p.by_person;
            return Some(p.outcome);
        }
        self.state = State::Refused;
        p.by_person.is_none().then(|| Outcome {
            action: action(ActionKind::Recorded),
            message: "The model was checked, and the run ended before it took the model.".into(),
            ..p.outcome
        })
    }

    /// The run is back on its own schedule: a person took the level over (`by_person`),
    /// or the response on the way up was not what the model predicts.
    pub fn start_given_up(&mut self, by_person: bool) {
        if self.in_force == Mode::StartAtLevel {
            self.in_force = Mode::Step;
            self.why = Some(if by_person {
                "a person took the level over"
            } else {
                "the response on the way up was not what the model predicts"
            });
        }
    }

    /// The run ended. One that never took its model is said to have refused it.
    pub fn ended(&mut self) {
        if self.state != State::Adopted {
            self.state = State::Refused;
        }
        (self.burst, self.kept, self.pending) = (None, None, None);
    }
}

/// The message with the gauges that could not be judged and the reasons.
fn with(message: &str, short: &Option<String>, reasons: &[HoldReason]) -> String {
    let mut out = message.to_owned();
    if let Some(names) = short {
        out.push_str(&format!(" Too few lines could be judged at {names}."));
    }
    if !reasons.is_empty() {
        let words: Vec<&str> = reasons.iter().map(|r| r.1.as_str()).collect();
        out.push_str(&format!(" Here, {}.", words.join(", and ")));
    }
    out
}

fn reasons(r: &Reading) -> Vec<HoldReason> {
    let mut out: Vec<HoldReason> = Vec::new();
    if r.alarms.over_upper_gate {
        out.push((
            "over_upper_gate",
            "the reading is over the upper gate".into(),
        ));
    }
    if r.alarms.common_gain {
        out.push((
            "common_gain",
            "a gain on the drives explains the whole change".into(),
        ));
    }
    if r.alarms.one_gauge {
        out.push((
            "one_gauge",
            format!("the change is at one gauge, {}", r.one_gauge),
        ));
    }
    if let Some(why) = &r.over_prediction {
        out.push(("over_prediction", why.clone()));
    }
    out
}

/// What is said and done of a reading that goes on, and why a mode asked for was put
/// down to `step`.
fn goes_on(verdict: Verdict, mode: Mode) -> (ActionKind, &'static str, &'static str) {
    match verdict {
        Verdict::Current if mode == Mode::StartAtLevel => (
            ActionKind::ModelUsed,
            "The model still describes the test article. It is held, and the start-up is shortened.",
            "",
        ),
        Verdict::Current => (
            ActionKind::ModelUsed,
            "The model still describes the test article. It is held, and the setup's own schedule \
             is kept.",
            "the setup is not the model's own",
        ),
        Verdict::ComparedOnly => (
            ActionKind::LadderRun,
            "The setup is not the model's own, so the reading is not judged. The model is held, \
             and the setup's own schedule is kept.",
            "the setup is not the model's own",
        ),
        _ => (
            ActionKind::LadderRun,
            "The response has drifted from the model. The model is held, and the setup's own \
             schedule is kept.",
            "the check read drifted",
        ),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    const NONE: Alarms = Alarms {
        over_upper_gate: false,
        common_gain: false,
        one_gauge: false,
    };
    const OVER: Alarms = Alarms {
        over_upper_gate: true,
        ..NONE
    };

    fn read(verdict: Verdict, alarms: Alarms) -> Reading {
        Reading {
            verdict,
            alarms,
            one_gauge: "channel 2 (Arm)".into(),
            gauges_short: None,
            over_prediction: None,
            not_judged: None,
        }
    }

    fn hold(mode: Mode, setup: SetupState) -> Hold<u8> {
        Hold::new(mode, setup, false)
    }

    /// Play a burst and judge it.
    fn check(h: &mut Hold<u8>, r: Reading) -> Decision<u8> {
        h.may_check().unwrap();
        h.begun();
        assert_eq!(h.state(), State::Checking);
        h.judged(r, Some(7))
    }

    #[test]
    fn start_at_level_needs_a_current_check_in_the_models_own_setup() {
        use SetupState::*;
        use Verdict::*;
        for setup in [Same, Remounted, OtherUnit, Partial] {
            for verdict in [
                Current,
                Drifted,
                Changed,
                NotJudgedSetup,
                NotJudgedBurst,
                ComparedOnly,
            ] {
                let on = mode_after(Mode::StartAtLevel, setup, verdict, NONE);
                let at_level = on == Some(Mode::StartAtLevel);
                assert_eq!(at_level, setup == Same && verdict == Current);
                let holds = matches!(verdict, Changed | NotJudgedSetup | NotJudgedBurst);
                assert_eq!(on.is_none(), holds, "{setup:?} {verdict:?}");
                assert_eq!(mode_after(Mode::Step, setup, verdict, OVER), None);
            }
        }
    }

    #[test]
    fn an_entry_that_the_model_was_used_exists_only_once_it_was_taken() {
        let mut h = hold(Mode::StartAtLevel, SetupState::Same);
        assert_eq!(h.waiting(), Some("check"));
        assert!(matches!(
            check(&mut h, read(Verdict::Current, NONE)),
            Decision::Take(7)
        ));
        assert_eq!((h.state(), h.waiting()), (State::Taking, None));
        assert_eq!(h.taking(), Some(Mode::StartAtLevel));
        let out = h.taken(true).unwrap();
        assert_eq!(out.action.kind, ActionKind::ModelUsed);
        assert_eq!(h.state(), State::Adopted);
        assert_eq!(h.mode(), (Mode::StartAtLevel, None));
        assert!(h.taken(true).is_none(), "once");
        h.start_given_up(false);
        assert_eq!(h.mode().0, Mode::Step);

        // A run that ended first: the reading is kept and no use of the model is said.
        let mut h = hold(Mode::Step, SetupState::Same);
        check(&mut h, read(Verdict::Drifted, NONE));
        let out = h.taken(false).unwrap();
        assert_eq!(out.action.kind, ActionKind::Recorded);
        assert_eq!(h.state(), State::Refused);

        // An acknowledgment that came to nothing leaves no entry.
        let mut h = hold(Mode::Step, SetupState::Same);
        check(&mut h, read(Verdict::Changed, OVER));
        assert_eq!(h.acknowledge("Kim", "looked at it"), Ok(7));
        assert!(h.taken(false).is_none());
        assert_eq!((h.state(), h.acknowledged()), (State::Refused, None));
    }

    #[test]
    fn a_reading_that_waits_for_a_person_is_not_checked_away() {
        for (setup, verdict, alarms) in [
            (SetupState::Same, Verdict::Changed, OVER),
            (SetupState::Same, Verdict::Changed, NONE),
            (SetupState::Remounted, Verdict::ComparedOnly, OVER),
            (
                SetupState::Same,
                Verdict::Drifted,
                Alarms {
                    one_gauge: true,
                    ..NONE
                },
            ),
        ] {
            let mut h = hold(Mode::StartAtLevel, setup);
            let Decision::Write(out) = check(&mut h, read(verdict, alarms)) else {
                panic!("{verdict:?} went on")
            };
            assert_eq!(out.action.kind, ActionKind::StoppedForPerson);
            assert!(out.action.note.is_some());
            assert_eq!(h.waiting(), Some("acknowledge"));
            assert_eq!(h.may_check().unwrap_err().name, "acknowledgment_awaited");
            let (because, _) = h.because().unwrap();
            assert!(!because.is_empty());
            assert_eq!(h.acknowledge("Kim", "looked at it"), Ok(7));
            let out = h.taken(true).unwrap();
            assert_eq!(out.action.kind, ActionKind::AcceptedByPerson);
            assert_eq!(out.action.person.as_deref(), Some("Kim"));
            assert_eq!(h.mode().0, Mode::Step, "never at level");
            assert_eq!(h.acknowledged(), Some(("Kim", "looked at it")));
        }
    }

    #[test]
    fn a_run_plays_three_bursts_and_no_reading_is_acknowledged_during_one() {
        let mut h = hold(Mode::Step, SetupState::Same);
        h.may_check().unwrap();
        h.begun();
        assert_eq!(h.acknowledge("Kim", "x").unwrap_err().name, "check_playing");
        assert_eq!(h.may_check().unwrap_err().name, "check_playing");
        let r = h.judged(read(Verdict::NotJudgedBurst, NONE), Some(1));
        assert!(matches!(r, Decision::Repeat(_)));
        h.begun();
        let r = h.judged(read(Verdict::NotJudgedBurst, NONE), Some(2));
        let Decision::Write(out) = r else {
            panic!("a second repeat")
        };
        assert!(out.repeat);
        assert_eq!(h.waiting(), Some("check"));
        assert_eq!(h.acknowledge("Kim", "x").unwrap_err().name, "wrong_state");
        let Decision::Write(out) = check(&mut h, read(Verdict::NotJudgedSetup, NONE)) else {
            panic!()
        };
        assert!(out.message.contains("No check burst is left"));
        assert_eq!(h.bursts(), (3, 0));
        assert_eq!(h.may_check().unwrap_err().name, "no_check_left");
        h.ended();
        assert_eq!(h.state(), State::Refused);
    }

    #[test]
    fn the_check_after_the_run_is_asked_for_once_and_changes_nothing() {
        let mut h: Hold<u8> = Hold::new(Mode::Step, SetupState::Same, true);
        assert!(matches!(
            check(&mut h, read(Verdict::Current, NONE)),
            Decision::Take(_)
        ));
        h.taken(true);
        assert!(h.after_due());
        h.begun_after();
        let Decision::Write(out) = h.judged(read(Verdict::Changed, OVER), Some(1)) else {
            panic!()
        };
        assert_eq!(out.kind, CheckKind::AfterTest);
        assert_eq!(out.action.kind, ActionKind::Recorded);
        assert_eq!((h.state(), h.waiting()), (State::Adopted, None));
        assert!(!h.after_due());
        let mut h: Hold<u8> = Hold::new(Mode::Step, SetupState::Same, true);
        assert!(!h.after_due(), "the model was never taken");
    }

    #[test]
    fn a_burst_ended_over_the_prediction_is_never_taken() {
        let mut h = hold(Mode::Step, SetupState::Same);
        h.may_check().unwrap();
        h.begun();
        let r = Reading {
            over_prediction: Some("channel 1 read 3 g where the model predicts 0.1".into()),
            ..read(Verdict::NotJudgedSetup, NONE)
        };
        let Decision::Write(_) = h.judged(r, None) else {
            panic!()
        };
        assert_eq!(h.because().unwrap().0[0].0, "over_prediction");
        assert_eq!(h.waiting(), Some("check"));
        // Nor is a judged one without a burst, and it is not checked away.
        let mut h = hold(Mode::Step, SetupState::Same);
        h.may_check().unwrap();
        h.begun();
        let r = h.judged(read(Verdict::Changed, OVER), None);
        assert!(matches!(r, Decision::Write(_)));
        assert_eq!(h.may_check().unwrap_err().name, "acknowledgment_awaited");
        assert_eq!(h.acknowledge("Kim", "x").unwrap_err().name, "wrong_state");
        // Compare mode has no burst.
        let h = hold(Mode::Compare, SetupState::Same);
        assert_eq!(h.waiting(), None);
        assert_eq!(h.may_check().unwrap_err().name, "wrong_state");
    }
}
