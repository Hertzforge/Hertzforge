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
//!    ledger never holds one for a run that did not take it;
//! 4. after a run that completed, [`Hold::after_due`], [`Hold::begun_after`] and
//!    [`Hold::judged_after`].

use crate::check::Alarms;
use crate::ledger::{Action, ActionKind, CheckKind, SetupState, Verdict};
use crate::refresh::Named;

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

/// The reason of a run that holds because the model's ledger cannot be used.
pub const NO_LEDGER: &str = "ledger_unusable";

/// What a burst came to.
#[derive(Debug, Clone)]
pub struct Reading {
    pub verdict: Verdict,
    pub alarms: Alarms,
    /// The gauge or gauges behind `alarms.one_gauge`, by the test's own names.
    pub one_gauge: String,
    /// The gauges judged on too few lines, by name, when there are any.
    pub gauges_short: Option<String>,
    /// The bands that could not be judged, in words, when there are any. The verdict is of the
    /// others, and a model is not renewed from a burst that has them.
    pub bands_aside: Option<String>,
    /// The resonance that moved, in words, when the bands alone would have read current.
    pub moved: Option<String>,
    /// A response read far over the model's prediction and ended the burst, in words.
    pub over_prediction: Option<String>,
    /// A limit of the test that a response reached and that ended the burst, in words.
    pub limit_reached: Option<String>,
    /// Why the burst could not be judged, in words, when it could not.
    pub not_judged: Option<String>,
    /// The burst could not be judged because it may be no louder, so another reads no
    /// better.
    pub too_quiet: bool,
    /// What a reading that was only compared would have read on the model's own setup.
    pub would_read: Option<Verdict>,
    /// Nothing that was judged is over the lower gate, so only a gauge that could not be
    /// judged keeps the reading from current.
    pub as_the_model: bool,
    /// What earlier runs left for a person: `earlier_hold`, those that nobody has answered, and
    /// `ledger_unusable`, when the records cannot say whether there is another.
    pub earlier_hold: Vec<HoldReason>,
    /// The channels that state another polarity than the model's, in words, when the reading
    /// has something to be looked at.
    pub polarity: Option<String>,
    /// What the burst reads against the model as it was measured and against its newest
    /// refresh, when it has one: [`Reading::by_both`] says it.
    pub both: Option<Both>,
}

/// One burst against a model that has been refreshed.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Both {
    pub words: String,
    /// The ledger entry of the refresh, when the run goes by the reading against it.
    pub decides: Option<u64>,
    /// The article is no longer the one that was measured, and the refresh does not show
    /// it: small changes have added up.
    pub added_up: bool,
    /// The article changed since the refresh, and the reading against the measurement does
    /// not show it: the refresh's `content_hash`.
    pub since: Option<String>,
}

impl Reading {
    /// The reading a run goes by when the model has a refresh.
    /// `self` compares the burst with the model as it was measured. While that is not
    /// changed, the refresh says what is new since; once it is, no refresh excuses it.
    pub fn by_both(self, refresh: Option<(&Named, Reading)>) -> Reading {
        let Some((named, refresh)) = refresh else {
            return self;
        };
        let by_measured = self.changed() || !self.judged();
        let both = Both {
            words: format!(
                "against the model as it was measured this reads {}, and against its refresh \
                 (entry {} of the ledger) {}",
                self.word(),
                named.seq,
                refresh.word()
            ),
            decides: (!by_measured).then_some(named.seq),
            added_up: self.changed() && refresh.judged() && !refresh.changed(),
            since: (!self.changed() && refresh.changed()).then(|| named.content_hash.clone()),
        };
        // One burst, whichever it is read against.
        let (mut used, other) = match by_measured {
            true => (self, refresh),
            false => (refresh, self),
        };
        used.bands_aside = used.bands_aside.or(other.bands_aside);
        Reading {
            both: Some(both),
            ..used
        }
    }

    /// The refresh a stop is because of, when the model's own reading shows no reason.
    fn stopped_by(&self) -> Option<String> {
        self.both.as_ref().and_then(|b| b.since.clone())
    }

    /// What a person looks at in this reading before the run goes on, whatever the setup is;
    /// empty when there is nothing.
    pub fn reasons(&self) -> Vec<HoldReason> {
        reasons(self)
    }

    fn judged(&self) -> bool {
        !matches!(
            self.verdict,
            Verdict::NotJudgedSetup | Verdict::NotJudgedBurst
        )
    }

    /// Whether the reading is of a changed article, whatever setup it was made on.
    fn changed(&self) -> bool {
        self.alarms.any()
            || self.verdict == Verdict::Changed
            || self.would_read == Some(Verdict::Changed)
    }

    /// The verdict on the model's own setup, in words.
    fn word(&self) -> &'static str {
        word(self.would_read.unwrap_or(self.verdict))
    }
}

fn word(v: Verdict) -> &'static str {
    match v {
        Verdict::Current => "Current",
        Verdict::Drifted => "Drifted",
        Verdict::Changed => "Changed",
        Verdict::NotJudgedSetup => "Not Judged (Setup)",
        Verdict::NotJudgedBurst => "Not Judged (Burst)",
        Verdict::ComparedOnly => "Compared Only",
    }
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

/// What a person's acknowledgment lets the run do.
#[derive(Debug, PartialEq, Eq)]
pub enum Released<B> {
    /// Take the model with this burst, then [`Hold::taken`].
    Take(B),
    /// Wait for another check: the burst that was answered for was ended early, and left no
    /// reading to take the model by.
    CheckAgain,
    /// Identify in the test's own way: no check could be judged, and the model is only
    /// compared.
    Identify,
    /// Go on with the test's own identification: the reading was of that one, and the model
    /// is only compared.
    GoOn,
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
    /// What waits for a person is a burst that was ended early, so there is no reading to go
    /// on by.
    ended_early: bool,
    /// What waits for a person is how the run's own identification compared with the model.
    compared: bool,
    /// Who answered for such a burst, and the reason: written once the run takes the model.
    answered: Option<(String, String)>,
    /// What is written once the run has taken the model.
    pending: Option<Pending>,
    acknowledged: Option<(String, String)>,
    after_due: bool,
    /// No burst is left and none was judged: a person may let the run identify.
    spent: bool,
    /// Where the run stood when the check after it began.
    before_after: State,
    /// Somebody has asked for the run's end while its burst played.
    leaving: bool,
}

fn action(kind: ActionKind) -> Action {
    Action {
        kind,
        child_model: None,
        person: None,
        note: None,
    }
}

fn accepted(by: &str, reason: &str) -> Action {
    Action {
        person: Some(by.to_owned()),
        note: Some(reason.to_owned()),
        ..action(ActionKind::AcceptedByPerson)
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
            ended_early: false,
            compared: false,
            answered: None,
            pending: None,
            acknowledged: None,
            after_due: check_after,
            spent: false,
            before_after: State::Adopted,
            leaving: false,
        }
    }

    /// A stop or an abort has been asked for, so nothing more is played and the model is not
    /// taken. A reading that is there is judged and written all the same: a hold is raised by
    /// what was measured, and no way of ending the run takes it away.
    pub fn leave(&mut self) {
        self.leaving = true;
    }

    /// Whether the run ends once its last reading is written.
    pub fn leaves(&self) -> bool {
        self.leaving
    }

    pub fn state(&self) -> State {
        self.state
    }

    /// The mode in force, and why it is not the one asked for.
    pub fn mode(&self) -> (Mode, Option<&'static str>) {
        (self.in_force, self.why)
    }

    /// What the run waits for before it goes on: `check`, `acknowledge`, or `identify` once
    /// its bursts are spent without a reading that could be judged. A run in compare mode
    /// waits for none.
    pub fn waiting(&self) -> Option<&'static str> {
        match self.state {
            State::Loaded if self.spent => Some("identify"),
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
                 article. A person may let the run identify in its own way, with a reason; or stop \
                 the run and find out why the check gives no verdict."
            ),
        ))
    }

    /// The burst that [`Hold::may_check`] allowed, or the repeat [`Hold::judged`] asked
    /// for, has started.
    pub fn begun(&mut self) {
        let asked = self.burst.take().unwrap_or(Asked {
            after: false,
            repeat: false,
        });
        self.play(asked);
    }

    /// The burst of a check made a moment ago stands in for this run's own: nothing is
    /// played, and [`Hold::judged`] is asked as it is after a burst.
    pub fn reused(&mut self) {
        self.burst = None;
        self.because = None;
        self.state = State::Checking;
    }

    fn play(&mut self, asked: Asked) {
        self.bursts += 1;
        self.because = None;
        self.burst = Some(asked);
        self.state = State::Checking;
    }

    /// Whether the check after a run that completed is due: one that held the model, or
    /// that compared it with its own identification. It is asked for once.
    pub fn after_due(&mut self) -> bool {
        let due = std::mem::take(&mut self.after_due);
        let ran = self.state == State::Adopted || self.in_force == Mode::Compare;
        due && ran && self.one_left().is_ok()
    }

    /// The burst after the run has started.
    pub fn begun_after(&mut self) {
        self.before_after = self.state;
        self.play(Asked {
            after: true,
            repeat: false,
        });
    }

    /// The burst that was asked for could not be started or was not finished.
    pub fn not_played(&mut self) {
        if self.burst.take().is_some_and(|b| b.after) {
            self.state = self.before_after;
        } else if self.state == State::Checking {
            self.state = State::Loaded;
        }
    }

    /// The run's own identification reads otherwise than the model at a place the
    /// identification was measured through too, so it waits for a person before it drives by
    /// it: `reasons`, and the whole in words.
    pub fn compared(&mut self, reasons: Vec<HoldReason>, message: String) {
        self.because = Some((reasons, message));
        self.compared = true;
        self.state = State::HeldForPerson;
    }

    /// Whether the run waits for a person after such a comparison.
    pub fn waits_compared(&self) -> bool {
        self.compared && self.state == State::HeldForPerson
    }

    /// The mode the run would go on in by this reading, without a person.
    pub fn goes_on(&self, r: &Reading) -> Option<Mode> {
        let quiet = reasons(r).is_empty() && r.earlier_hold.is_empty() && !r.changed();
        mode_after(self.asked, self.setup, r.verdict, r.alarms).filter(|_| quiet)
    }

    /// Whether the burst that is playing is the one after the run.
    pub fn checking_after(&self) -> bool {
        self.burst.as_ref().is_some_and(|b| b.after)
    }

    /// What the run does with a reading. `burst` is what the module needs to take the
    /// model by; without one the model is never taken.
    pub fn judged(&mut self, r: Reading, burst: Option<B>) -> Decision<B> {
        let asked = self.burst.take().unwrap_or(Asked {
            after: false,
            repeat: false,
        });
        let next = self.goes_on(&r);
        let mut reasons = reasons(&r);
        // The setup named in a verdict of not judged is corrected and checked again;
        // anything else to be looked at takes a person's word, on any setup.
        let not_judged = !r.judged();
        let own = !reasons.is_empty();
        let both = r.both.as_ref().map(|b| b.words.clone());
        let ended_early = r.over_prediction.is_some() || r.limit_reached.is_some();
        if !not_judged || ended_early {
            reasons.extend(r.earlier_hold.iter().cloned());
        }
        let no_ledger = r.earlier_hold.iter().any(|e| e.0 == NO_LEDGER);
        let only_earlier = !own && !reasons.is_empty() && !r.changed();
        let burst = match (next, burst) {
            (Some(_), _) if self.leaving => {
                self.state = State::Refused;
                let words = "The model was checked, and the run ended before it took the model.";
                return Decision::Write(Outcome {
                    kind: CheckKind::BeforeTest,
                    message: and_both(with(words, &r, &reasons), &both),
                    action: Action {
                        note: both,
                        ..action(ActionKind::Recorded)
                    },
                    repeat: asked.repeat,
                });
            }
            (Some(mode), Some(burst)) => {
                let (kind, message, why) = goes_on(r.verdict, mode, r.as_the_model);
                self.state = State::Taking;
                let mut message = and_both(with(message, &r, &reasons), &both);
                // The answer to an earlier burst of this run is written now that the model is
                // used, and closes the hold that burst left.
                let by_person = self.answered.take();
                let action = match &by_person {
                    Some((by, reason)) => {
                        message.push_str(&format!(
                            " {by} had answered for the burst that was ended early: {reason}"
                        ));
                        accepted(by, reason)
                    }
                    None => Action {
                        note: both,
                        ..action(kind)
                    },
                };
                self.pending = Some(Pending {
                    outcome: Outcome {
                        kind: CheckKind::BeforeTest,
                        message,
                        action,
                        repeat: asked.repeat,
                    },
                    mode,
                    why: (mode != self.asked).then_some(why),
                    by_person,
                });
                return Decision::Take(burst);
            }
            (_, burst) => burst,
        };
        let left = self.bursts < MOST_BURSTS;
        let mut kind = ActionKind::StoppedForPerson;
        let mut again = false;
        let message = match r.verdict {
            Verdict::NotJudgedBurst if r.too_quiet => {
                "The burst could not be judged, and it is not played louder than the test. Another \
                 would read no better."
            }
            Verdict::NotJudgedBurst if self.leaving => {
                "The burst could not be judged, and the run ended before another was played."
            }
            Verdict::NotJudgedBurst if !asked.repeat && left => {
                (kind, again) = (ActionKind::BurstRepeated, true);
                "The burst could not be judged, so it is played once more."
            }
            Verdict::NotJudgedBurst => {
                "The burst could not be judged. Look at the setup and check again, or stop the run."
            }
            Verdict::NotJudgedSetup if r.limit_reached.is_some() => {
                "A response reached a limit of the test, so the burst was cut there and nothing \
                 was judged. Look at that gauge, the setup and the limit. The run holds until a \
                 person acknowledges it with a reason, or stops it."
            }
            Verdict::NotJudgedSetup if ended_early => {
                "The burst was ended early. Look at that gauge first: its sensitivity in the \
                 channel table, then its cable and its mounting. The run holds until a person \
                 acknowledges it with a reason, or stops it."
            }
            Verdict::NotJudgedSetup => {
                "The check points at the setup and not at the test article. Correct it and check \
                 again, or stop the run."
            }
            Verdict::ComparedOnly if only_earlier && no_ledger => {
                "The setup is not the model's own, so the reading is not judged, and the record of \
                 the model's earlier checks cannot be used. The run holds until a person \
                 acknowledges it with a reason, or stops it."
            }
            Verdict::Current if no_ledger => {
                "The response reads as the model does, but the record of the model's earlier \
                 checks cannot be used. The run holds until a person acknowledges it with a \
                 reason, or stops it."
            }
            Verdict::ComparedOnly if only_earlier => {
                "The setup is not the model's own, so the reading is not judged, and an earlier \
                 hold is still open. The run holds until a person acknowledges it with a reason, \
                 or stops it."
            }
            Verdict::ComparedOnly => {
                "The setup is not the model's own, so the reading is not judged, but it is not one \
                 to go on with unseen. The run holds until a person acknowledges it with a reason, \
                 or stops it."
            }
            Verdict::Current => {
                "The response reads as the model does, but an earlier hold is still open. The run \
                 holds until a person acknowledges it with a reason, or stops it."
            }
            Verdict::Drifted if r.as_the_model => {
                "What could be judged reads as the model does, but not every gauge could be. The \
                 run holds until a person acknowledges it with a reason, or stops it."
            }
            Verdict::Drifted => {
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
                Verdict::NotJudgedSetup | Verdict::NotJudgedBurst => unjudged(&r),
                _ => resonance(),
            });
        }
        let mut message = with(message, &r, &reasons);
        let mut note = in_words(&reasons);
        // With a refresh, the words of both readings say it.
        if let Some(v) = r.would_read.filter(|_| !not_judged && both.is_none()) {
            let v = word(v);
            message.push_str(&format!(
                " On the model's own setup it would have read {v}."
            ));
            note.push_str(&format!(
                "; on the model's own setup it would have read {v}"
            ));
        }
        if let Some(b) = &both {
            message = and_both(message, &both);
            note.push_str(&format!("; {b}"));
        }
        self.spent =
            not_judged && !again && !ended_early && !self.leaving && (!left || r.too_quiet);
        if ended_early && !self.leaving {
            message.push_str(if left {
                " After that the check can be played again."
            } else {
                " No check burst is left in this run, so after that the run identifies in its own \
                 way, and the model is only compared."
            });
        }
        if self.spent && r.too_quiet {
            message.push_str(
                " A person may let the run identify in its own way, with a reason; the model is \
                 then only compared, as it is when it is loaded in compare. Or stop the run.",
            );
        } else if self.spent {
            message.push_str(
                " No check burst is left in this run. A person may let the run identify in its \
                 own way, with a reason; the model is then only compared.",
            );
        }
        let outcome = Outcome {
            kind: CheckKind::BeforeTest,
            action: Action {
                note: (!again).then_some(note),
                child_model: r.stopped_by().filter(|_| !again),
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
        self.ended_early = ended_early;
        // A reading that was judged holds even when there is no burst to take the model
        // by: checking again never lowers it, and the run can then only be stopped.
        self.state = if ended_early {
            State::HeldForPerson
        } else if not_judged {
            State::Loaded
        } else {
            self.kept = burst;
            State::HeldForPerson
        };
        Decision::Write(outcome)
    }

    /// What is written of the burst after the run. `r` compares it with the model, and
    /// `before` with what was measured before the run, on the same setup; `None` when
    /// that could not be. A small drift renews the model
    /// ([`ActionKind::BurstRefresh`]: the caller stores the burst as a new model); a
    /// change, against either, is left for a person, and holds the next run through the
    /// ledger. The run itself is over.
    pub fn judged_after(&mut self, r: Reading, before: Option<Reading>) -> Decision<B> {
        let repeat = self.burst.take().is_some_and(|b| b.repeat);
        self.state = self.before_after;
        let across = before.as_ref().filter(|b| b.judged());
        let since = match across {
            Some(b) => format!("against the check before the run it reads {}", b.word()),
            None => "it could not be compared with the check before the run".into(),
        };
        let since = match &r.both {
            Some(b) => format!("{since}; {}", b.words),
            None => since,
        };
        let mut found = reasons(&r);
        let stopped_by = r.stopped_by();
        let outcome = |kind: ActionKind, message: String, note: String| Outcome {
            kind: CheckKind::AfterTest,
            action: Action {
                note: Some(note),
                child_model: stopped_by
                    .clone()
                    .filter(|_| kind == ActionKind::StoppedForPerson),
                ..action(kind)
            },
            repeat,
            message,
        };
        if !r.judged() {
            if found.is_empty() {
                found.push(unjudged(&r));
            }
            let note = in_words(&found);
            if r.verdict == Verdict::NotJudgedBurst
                && !r.too_quiet
                && !repeat
                && !self.leaving
                && self.one_left().is_ok()
            {
                self.burst = Some(Asked {
                    after: true,
                    repeat: true,
                });
                let words = "The burst after the run could not be judged, so it is played once \
                             more.";
                let message = with(words, &r, &found);
                return Decision::Repeat(outcome(ActionKind::BurstRepeated, message, note));
            }
            let words =
                "The check after the run could not be judged. Look at the setup before the \
                         next run.";
            let message = with(words, &r, &found);
            self.because = Some((found, message.clone()));
            return Decision::Write(outcome(ActionKind::StoppedForPerson, message, note));
        }
        let moved = across.is_some_and(Reading::changed);
        // A change a person went on past before the run is not news after it.
        let known = self.acknowledged.is_some() && across.is_some() && !moved;
        if moved || (r.changed() && !known) {
            if found.is_empty() && r.changed() {
                found.push(resonance());
            }
            if let Some(b) = across.filter(|_| moved) {
                let words: Vec<String> = reasons(b).into_iter().map(|r| r.1).collect();
                let more = if words.is_empty() {
                    String::new()
                } else {
                    format!(" ({})", words.join(", and "))
                };
                found.push((
                    "changed_in_run",
                    format!(
                        "the response changed between the check before the run and this one{more}"
                    ),
                ));
            }
            let message = with(
                "The run is complete, and the check after it found a change. The model is not \
                 renewed, and the next run that would use it holds until a person acknowledges \
                 this with a reason.",
                &r,
                &found,
            );
            let note = format!("{}; {since}", in_words(&found));
            self.because = Some((found, message.clone()));
            return Decision::Write(outcome(ActionKind::StoppedForPerson, message, note));
        }
        // Only a drift that every gauge and band was judged for is a new state of the article: a
        // refresh is one measurement, so it cannot keep the stored response in some bands.
        // A renewed model has a ledger of its own, and would leave behind a hold that no
        // person has answered.
        let open = !r.earlier_hold.is_empty() && self.acknowledged.is_none();
        let drifted =
            r.verdict == Verdict::Drifted && !r.as_the_model && r.gauges_short.is_none() && !open;
        let renew = drifted && r.bands_aside.is_none();
        let (kind, words) = if renew {
            (
                ActionKind::BurstRefresh,
                "Checked after the run. The response has drifted from the model by a little, so \
                 this burst is kept beside the model as its refresh.",
            )
        } else if drifted {
            (
                ActionKind::Recorded,
                "Checked after the run. The response has drifted from the model by a little, and \
                 not every band could be judged, so no refresh of the model is made of this burst.",
            )
        } else {
            (ActionKind::Recorded, "Checked after the run and recorded.")
        };
        let words = with(words, &r, &found);
        let message = match &r.both {
            Some(_) => format!("{words} Here, {since}."),
            None => format!(
                "{words} Against the model it reads {}, and {since}.",
                r.word()
            ),
        };
        Decision::Write(outcome(kind, message, since))
    }

    /// Whether there is something for a person to answer now.
    pub fn may_acknowledge(&self) -> Result<(), Refusal> {
        if self.state == State::Checking {
            return Err(refusal(
                "check_playing",
                "A check burst is playing, so there is no reading to acknowledge yet.",
            ));
        }
        let held = self.state == State::HeldForPerson
            && (self.kept.is_some() || self.ended_early || self.compared);
        if held || self.waiting() == Some("identify") {
            return Ok(());
        }
        Err(refusal(
            "wrong_state",
            "Only a reading that waits for a person is acknowledged; a check that was not judged \
             is played again, or the run is stopped.",
        ))
    }

    /// A person goes on past the reading that waits for one, or lets a run whose bursts
    /// are spent identify in its own way. A run that takes the model keeps its own
    /// schedule.
    pub fn acknowledge(&mut self, by: &str, reason: &str) -> Result<Released<B>, Refusal> {
        self.may_acknowledge()?;
        if std::mem::take(&mut self.compared) {
            self.because = None;
            self.state = State::Loaded;
            self.acknowledged = Some((by.to_owned(), reason.to_owned()));
            return Ok(Released::GoOn);
        }
        let ended_early = std::mem::take(&mut self.ended_early);
        if ended_early && self.bursts < MOST_BURSTS {
            self.because = None;
            self.state = State::Loaded;
            self.acknowledged = Some((by.to_owned(), reason.to_owned()));
            self.answered = self.acknowledged.clone();
            return Ok(Released::CheckAgain);
        }
        if ended_early || self.waiting() == Some("identify") {
            // The model stands in for nothing, so nobody has accepted it: no entry is
            // written, and an earlier hold stays open.
            (self.spent, self.because) = (false, None);
            self.state = State::Refused;
            self.in_force = Mode::Compare;
            self.why =
                Some("no check could be judged, and a person let the run identify in its own way");
            self.acknowledged = Some((by.to_owned(), reason.to_owned()));
            return Ok(Released::Identify);
        }
        let Some(burst) = self.kept.take() else {
            return Err(refusal(
                "wrong_state",
                "The check left no burst to go on by.",
            ));
        };
        self.state = State::Taking;
        self.pending = Some(Pending {
            outcome: Outcome {
                kind: CheckKind::BeforeTest,
                action: accepted(by, reason),
                repeat: false,
                message: format!("{by} went on after this reading: {reason}"),
            },
            mode: Mode::Step,
            why: (self.asked != Mode::Step).then_some("a person acknowledged the check's reading"),
            by_person: Some((by.to_owned(), reason.to_owned())),
        });
        Ok(Released::Take(burst))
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

/// The message with the resonance that moved, the gauges that could not be judged and the
/// reasons.
fn with(message: &str, r: &Reading, reasons: &[HoldReason]) -> String {
    let mut out = message.to_owned();
    if let Some(moved) = &r.moved {
        out.push_str(&format!(" {moved}."));
    }
    if let Some(names) = &r.gauges_short {
        out.push_str(&format!(" Too few lines could be judged at {names}."));
    }
    // Of a check that was not judged it is the reason, and is said there.
    if let Some(bands) = r.bands_aside.as_ref().filter(|_| r.judged()) {
        let (first, rest) = bands.split_at(1);
        out.push_str(&format!(" {}{rest}.", first.to_uppercase()));
    }
    if !reasons.is_empty() {
        out.push_str(&format!(" Here, {}.", in_words(reasons)));
    }
    out
}

fn and_both(message: String, both: &Option<String>) -> String {
    match both {
        Some(b) => format!("{message} Here, {b}."),
        None => message,
    }
}

fn in_words(reasons: &[HoldReason]) -> String {
    let words: Vec<&str> = reasons.iter().map(|r| r.1.as_str()).collect();
    words.join(", and ")
}

fn resonance() -> HoldReason {
    ("resonance", "a resonance came or went".into())
}

/// Why a reading was not judged, when it names no reason of its own.
fn unjudged(r: &Reading) -> HoldReason {
    if r.verdict == Verdict::NotJudgedSetup {
        let words = r.not_judged.clone();
        return (
            "setup_fault",
            words.unwrap_or_else(|| "a gauge could not be used".into()),
        );
    }
    let words = r.not_judged.clone().or_else(|| r.bands_aside.clone());
    (
        "burst_not_judged",
        words.unwrap_or_else(|| "the burst was too short or too noisy".into()),
    )
}

fn reasons(r: &Reading) -> Vec<HoldReason> {
    let mut out: Vec<HoldReason> = Vec::new();
    if r.too_quiet {
        // What noise alone reads like is no sign of anything.
        return vec![unjudged(r)];
    }
    if r.alarms.over_upper_gate {
        let words = match r.verdict {
            Verdict::NotJudgedBurst | Verdict::NotJudgedSetup => {
                "the difference read is over the upper gate, but it could not be judged"
            }
            _ => "the reading is over the upper gate",
        };
        out.push(("over_upper_gate", words.into()));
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
    if r.alarms.resonance {
        out.push(resonance());
    }
    if let Some(rows) = &r.polarity {
        out.push(("polarity", format!("the polarity stated for {rows}")));
    }
    if let Some(why) = &r.limit_reached {
        out.push(("limit_reached", why.clone()));
    }
    if let Some(why) = &r.over_prediction {
        out.push(("over_prediction", why.clone()));
    }
    if r.both.as_ref().is_some_and(|b| b.added_up) {
        out.push((
            "added_up",
            "small changes have added up since the model was measured".into(),
        ));
    }
    // The other reading says something else, so it is said which one these are of.
    let decides = r.both.as_ref().and_then(|b| b.decides);
    if let (Some(seq), Some(last)) = (decides, out.last_mut()) {
        let words = format!(", compared with the model's refresh (entry {seq} of the ledger)");
        last.1.push_str(&words);
    }
    out
}

/// What is said and done of a reading that goes on, and why a mode asked for was put
/// down to `step`.
fn goes_on(
    verdict: Verdict,
    mode: Mode,
    as_the_model: bool,
) -> (ActionKind, &'static str, &'static str) {
    match verdict {
        Verdict::Drifted if as_the_model => (
            ActionKind::LadderRun,
            "What could be judged reads as the model does, but not every gauge could be. The model \
             is held, and the setup's own schedule is kept.",
            "a gauge could not be judged",
        ),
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
        resonance: false,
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
            bands_aside: None,
            moved: None,
            over_prediction: None,
            limit_reached: None,
            not_judged: None,
            too_quiet: false,
            would_read: None,
            as_the_model: false,
            earlier_hold: Vec::new(),
            polarity: None,
            both: None,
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
        assert_eq!(h.acknowledge("Kim", "looked at it"), Ok(Released::Take(7)));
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
            assert_eq!(h.acknowledge("Kim", "looked at it"), Ok(Released::Take(7)));
            let out = h.taken(true).unwrap();
            assert_eq!(out.action.kind, ActionKind::AcceptedByPerson);
            assert_eq!(out.action.person.as_deref(), Some("Kim"));
            assert_eq!(h.mode().0, Mode::Step, "never at level");
            assert_eq!(h.acknowledged(), Some(("Kim", "looked at it")));
        }
    }

    #[test]
    fn a_difference_that_could_not_be_judged_is_not_said_to_be_over_the_gate_alone() {
        let said = |verdict| reasons(&read(verdict, OVER));
        for verdict in [Verdict::NotJudgedBurst, Verdict::NotJudgedSetup] {
            let r = said(verdict);
            assert_eq!(r[0].0, "over_upper_gate");
            assert!(r[0].1.ends_with("but it could not be judged"), "{r:?}");
        }
        assert_eq!(
            said(Verdict::Changed)[0].1,
            "the reading is over the upper gate"
        );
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
        assert_eq!(h.waiting(), Some("identify"));
        assert_eq!(h.bursts(), (3, 0));
        assert_eq!(h.may_check().unwrap_err().name, "no_check_left");
        h.ended();
        assert_eq!(h.state(), State::Refused);
    }

    /// A run that took its model, with the check after it begun.
    fn after(accepted: bool) -> Hold<u8> {
        let mut h: Hold<u8> = Hold::new(Mode::Step, SetupState::Same, true);
        assert!(
            !h.after_due() && !h.after_due(),
            "the model was never taken"
        );
        let mut h = Hold {
            after_due: true,
            ..h
        };
        if accepted {
            check(&mut h, read(Verdict::Changed, OVER));
            h.acknowledge("Kim", "a new bracket").unwrap();
        } else {
            check(&mut h, read(Verdict::Current, NONE));
        }
        h.taken(true);
        assert!(h.after_due());
        assert!(!h.after_due(), "once");
        h.begun_after();
        h
    }

    fn written(d: Decision<u8>) -> Outcome {
        let Decision::Write(out) = d else {
            panic!("{d:?}")
        };
        assert_eq!(out.kind, CheckKind::AfterTest);
        out
    }

    #[test]
    fn a_burst_that_had_to_be_too_quiet_is_not_played_again() {
        let mut h: Hold<u8> = Hold::new(Mode::Step, SetupState::Same, false);
        h.begun();
        // Noise alone reads over a gate, which says nothing of the article.
        let over = Alarms {
            over_upper_gate: true,
            ..NONE
        };
        let quiet = Reading {
            too_quiet: true,
            ..read(Verdict::NotJudgedBurst, over)
        };
        let Decision::Write(out) = h.judged(quiet, Some(1)) else {
            panic!("it is not repeated")
        };
        assert_eq!(out.action.kind, ActionKind::StoppedForPerson);
        assert!(out.message.contains("not played louder than the test"));
        assert_eq!(h.waiting(), Some("identify"));
        assert_eq!(h.bursts(), (1, 2));
        assert_eq!(h.because().unwrap().0[0].0, "burst_not_judged");
    }

    #[test]
    fn the_check_after_the_run_is_graded_against_the_model_and_the_check_before() {
        use ActionKind::*;
        use Verdict::*;
        let as_the_model = Reading {
            as_the_model: true,
            ..read(Drifted, NONE)
        };
        let still_held = Reading {
            earlier_hold: vec![("earlier_hold", "an earlier check held its run".into())],
            ..read(Drifted, NONE)
        };
        for (accepted, r, before, kind) in [
            (
                false,
                read(Current, NONE),
                Some(read(Current, NONE)),
                Recorded,
            ),
            (
                false,
                read(Drifted, NONE),
                Some(read(Current, NONE)),
                BurstRefresh,
            ),
            (false, read(Drifted, NONE), None, BurstRefresh),
            (false, still_held, Some(read(Current, NONE)), Recorded),
            (false, as_the_model, Some(read(Current, NONE)), Recorded),
            // Still inside the model's gates, and not what it was before the run.
            (
                false,
                read(Current, NONE),
                Some(read(Drifted, NONE)),
                Recorded,
            ),
            (
                false,
                read(Current, NONE),
                Some(read(Changed, OVER)),
                StoppedForPerson,
            ),
            (
                false,
                read(Changed, NONE),
                Some(read(Current, NONE)),
                StoppedForPerson,
            ),
            (
                false,
                read(ComparedOnly, OVER),
                Some(read(Current, NONE)),
                StoppedForPerson,
            ),
            // What a person went on past before the run, and nothing more.
            (
                true,
                read(Changed, OVER),
                Some(read(Current, NONE)),
                Recorded,
            ),
            (
                true,
                read(Changed, OVER),
                Some(read(Changed, OVER)),
                StoppedForPerson,
            ),
            (true, read(Changed, OVER), None, StoppedForPerson),
            (false, read(NotJudgedSetup, NONE), None, StoppedForPerson),
        ] {
            let words = format!("{r:?} after {before:?}");
            let mut h = after(accepted);
            let out = written(h.judged_after(r, before));
            assert_eq!(out.action.kind, kind, "{words}");
            assert!(out.action.note.is_some());
            assert_eq!((h.state(), h.waiting()), (State::Adopted, None));
            assert_eq!(h.because().is_some(), kind == StoppedForPerson, "{words}");
        }
    }

    #[test]
    fn a_burst_after_the_run_is_repeated_once() {
        let mut h = after(false);
        let r = h.judged_after(read(Verdict::NotJudgedBurst, NONE), None);
        assert!(matches!(r, Decision::Repeat(_)));
        h.begun();
        let out = written(h.judged_after(read(Verdict::NotJudgedBurst, NONE), None));
        assert!(out.repeat);
        assert_eq!(out.action.kind, ActionKind::StoppedForPerson);
        assert_eq!(h.bursts(), (3, 0));
        // One that could not be played changes nothing.
        let mut h = after(false);
        h.not_played();
        assert_eq!(h.state(), State::Adopted);
    }

    #[test]
    fn a_reading_that_would_be_changed_holds_on_any_setup() {
        let r = Reading {
            would_read: Some(Verdict::Changed),
            ..read(
                Verdict::ComparedOnly,
                Alarms {
                    resonance: true,
                    ..NONE
                },
            )
        };
        let mut h = hold(Mode::Step, SetupState::Partial);
        let Decision::Write(out) = check(&mut h, r.clone()) else {
            panic!("it went on")
        };
        assert_eq!(h.waiting(), Some("acknowledge"));
        assert_eq!(h.because().unwrap().0[0].0, "resonance");
        assert!(out.message.contains("it would have read Changed"));
        // Whatever the alarms say.
        let mut h = hold(Mode::Step, SetupState::Partial);
        let r = Reading { alarms: NONE, ..r };
        assert!(matches!(check(&mut h, r), Decision::Write(_)));
        assert_eq!(h.waiting(), Some("acknowledge"));
    }

    #[test]
    fn an_earlier_hold_holds_this_run_whatever_it_reads() {
        for (setup, verdict) in [
            (SetupState::Same, Verdict::Current),
            (SetupState::Same, Verdict::Drifted),
            (SetupState::Remounted, Verdict::ComparedOnly),
        ] {
            let mut h = hold(Mode::StartAtLevel, setup);
            let r = Reading {
                earlier_hold: vec![("earlier_hold", "an earlier check held its run".into())],
                ..read(verdict, NONE)
            };
            let Decision::Write(out) = check(&mut h, r) else {
                panic!("{verdict:?} went on")
            };
            assert_eq!(out.action.kind, ActionKind::StoppedForPerson);
            assert_eq!(h.because().unwrap().0[0].0, "earlier_hold");
            assert_eq!(h.acknowledge("Kim", "seen"), Ok(Released::Take(7)));
        }
        // A burst that was not judged is corrected first.
        let mut h = hold(Mode::Step, SetupState::Same);
        let r = Reading {
            earlier_hold: vec![("earlier_hold", "an earlier check held its run".into())],
            ..read(Verdict::NotJudgedSetup, NONE)
        };
        check(&mut h, r);
        assert_eq!(h.waiting(), Some("check"));
    }

    #[test]
    fn every_earlier_hold_is_named_beside_the_readings_own() {
        let earlier = |words: &str| ("earlier_hold", words.to_owned());
        let mut h = hold(Mode::Step, SetupState::Same);
        let r = Reading {
            earlier_hold: vec![earlier("the first"), earlier("the second")],
            ..read(Verdict::Changed, OVER)
        };
        assert!(h.goes_on(&r).is_none());
        check(&mut h, r);
        let (because, _) = h.because().unwrap();
        let both = because.iter().filter(|b| b.0 == "earlier_hold");
        let both: Vec<&str> = both.map(|b| b.1.as_str()).collect();
        assert_eq!(both, ["the first", "the second"]);
        assert!(because.len() > 2, "its own reading too: {because:?}");
    }

    #[test]
    fn a_comparison_that_holds_waits_for_a_person_and_keeps_the_identification() {
        let mut h = hold(Mode::Compare, SetupState::Same);
        assert_eq!(h.may_acknowledge().unwrap_err().name, "wrong_state");
        let reading = read(Verdict::Changed, OVER);
        h.compared(reading.reasons(), "one gauge reads apart".into());
        assert!(h.waits_compared());
        assert_eq!(h.waiting(), Some("acknowledge"));
        assert_eq!(h.may_acknowledge(), Ok(()));
        assert_eq!(h.acknowledge("Kim", "a new gauge"), Ok(Released::GoOn));
        assert!(!h.waits_compared());
        assert_eq!((h.state(), h.because()), (State::Loaded, None));
        assert_eq!(h.acknowledged(), Some(("Kim", "a new gauge")));
        assert_eq!(h.mode(), (Mode::Compare, None));
    }

    #[test]
    fn a_run_whose_bursts_are_spent_may_identify_on_a_persons_word() {
        let mut h: Hold<u8> = Hold::new(Mode::StartAtLevel, SetupState::Same, true);
        for k in 0..3 {
            assert_eq!(h.waiting(), Some("check"), "{k}");
            check(&mut h, read(Verdict::NotJudgedSetup, NONE));
        }
        assert_eq!(h.waiting(), Some("identify"));
        assert_eq!(h.may_check().unwrap_err().name, "no_check_left");
        assert_eq!(h.acknowledge("Kim", "a dead gauge"), Ok(Released::Identify));
        assert_eq!((h.waiting(), h.mode().0), (None, Mode::Compare));
        assert_eq!(h.acknowledged(), Some(("Kim", "a dead gauge")));
        assert!(h.taking().is_none() && h.taken(true).is_none(), "no entry");
        assert!(!h.after_due(), "no burst is left");
    }

    #[test]
    fn a_reused_check_plays_no_burst() {
        let mut h = hold(Mode::StartAtLevel, SetupState::Same);
        h.may_check().unwrap();
        h.reused();
        let d = h.judged(read(Verdict::Current, NONE), Some(3));
        assert!(matches!(d, Decision::Take(3)));
        assert_eq!(h.bursts(), (0, 3));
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
        // A person looks at the setup first, and then the check may be played again.
        let (because, words) = h.because().unwrap();
        assert_eq!(because[0].0, "over_prediction");
        let look = "its sensitivity in the channel table, then its cable and its mounting";
        assert!(words.contains(look), "{words}");
        assert_eq!(h.waiting(), Some("acknowledge"));
        assert_eq!(h.may_check().unwrap_err().name, "acknowledgment_awaited");
        assert_eq!(h.acknowledge("Kim", "cables"), Ok(Released::CheckAgain));
        assert_eq!(h.waiting(), Some("check"));
        // The reading after it decides, and the person's word is what the entry carries.
        let d = check(&mut h, read(Verdict::Current, NONE));
        assert!(matches!(d, Decision::Take(7)));
        let out = h.taken(true).unwrap();
        assert_eq!(out.action.kind, ActionKind::AcceptedByPerson);
        assert_eq!(out.action.person.as_deref(), Some("Kim"));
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

    #[test]
    fn a_refresh_says_what_is_new_and_the_measurement_how_far_it_has_gone() {
        let named = Named {
            seq: 3,
            run_uid: "run".into(),
            at_unix: 0.0,
            content_hash: "sha256:3".into(),
            folder: "bracket-after-run".into(),
        };
        let by = |measured: Reading, refresh: Reading| measured.by_both(Some((&named, refresh)));
        let quiet = |v| read(v, NONE);

        // Drifted from the measurement and as the refresh: it goes on as asked.
        let r = by(quiet(Verdict::Drifted), quiet(Verdict::Current));
        let mut h = hold(Mode::StartAtLevel, SetupState::Same);
        assert!(matches!(check(&mut h, r.clone()), Decision::Take(7)));
        let out = h.taken(true).unwrap();
        assert_eq!(h.mode().0, Mode::StartAtLevel);
        let note = out.action.note.unwrap();
        assert!(note.contains("measured this reads Drifted"), "{note}");
        assert!(note.contains("(entry 3 of the ledger) Current"), "{note}");
        // After a run nothing is new, so nothing is stored again.
        let mut h: Hold<u8> = Hold::new(Mode::Compare, SetupState::Same, true);
        h.begun_after();
        let Decision::Write(out) = h.judged_after(r, None) else {
            panic!()
        };
        assert_eq!(out.action.kind, ActionKind::Recorded);

        // Near the refresh and far from the measurement: a change, however small the last
        // step was. The same after a run, and no refresh is made of it.
        for last in [Verdict::Current, Verdict::Drifted] {
            let r = by(read(Verdict::Changed, OVER), quiet(last));
            let mut h = hold(Mode::Step, SetupState::Same);
            let Decision::Write(out) = check(&mut h, r.clone()) else {
                panic!("it went on")
            };
            assert_eq!(out.action.kind, ActionKind::StoppedForPerson);
            assert_eq!(h.waiting(), Some("acknowledge"));
            let why: Vec<&str> = h.because().unwrap().0.iter().map(|r| r.0).collect();
            assert_eq!(why, ["over_upper_gate", "added_up"]);
            let mut h: Hold<u8> = Hold::new(Mode::Compare, SetupState::Same, true);
            h.begun_after();
            let Decision::Write(out) = h.judged_after(r, None) else {
                panic!()
            };
            assert_eq!(out.action.kind, ActionKind::StoppedForPerson);
        }

        // Near the measurement and far from the refresh: something changed since.
        let r = by(quiet(Verdict::Drifted), read(Verdict::Changed, OVER));
        let mut h = hold(Mode::Step, SetupState::Same);
        let Decision::Write(out) = check(&mut h, r) else {
            panic!("it went on")
        };
        assert_eq!(out.action.child_model.as_deref(), Some("sha256:3"));
        // The hold says which of the two readings it goes by, and only here is it the refresh's.
        let of_the_refresh = "compared with the model's refresh (entry 3 of the ledger)";
        let note = out.action.note.unwrap();
        assert!(note.contains(of_the_refresh), "{note}");
        let r = by(read(Verdict::Changed, OVER), quiet(Verdict::Current));
        assert_eq!(r.both.as_ref().unwrap().decides, None);
        let Decision::Write(out) = check(&mut hold(Mode::Step, SetupState::Same), r) else {
            panic!("it went on")
        };
        let note = out.action.note.unwrap();
        assert!(!note.contains(of_the_refresh), "{note}");
        // On another setup too, by what each would have read.
        let far = Reading {
            would_read: Some(Verdict::Changed),
            ..read(Verdict::ComparedOnly, NONE)
        };
        let r = by(far, quiet(Verdict::ComparedOnly));
        assert_eq!(hold(Mode::Step, SetupState::OtherUnit).goes_on(&r), None);
    }

    /// A refresh is one measurement, so it cannot keep the stored response in the bands noise
    /// could make: nothing is refreshed, and the words say why and name them.
    #[test]
    fn a_drift_with_bands_that_could_not_be_judged_refreshes_nothing() {
        let bands = "the 40 Hz band could not be judged: noise alone could make it";
        let aside = |verdict| Reading {
            bands_aside: Some(bands.into()),
            ..read(verdict, NONE)
        };
        let named = Named {
            seq: 1,
            run_uid: "run-1".into(),
            at_unix: 0.0,
            content_hash: "sha256:1".into(),
            folder: "bracket-after-run-1".into(),
        };
        let against_a_refresh =
            aside(Verdict::Drifted).by_both(Some((&named, read(Verdict::Drifted, NONE))));
        for r in [aside(Verdict::Drifted), against_a_refresh] {
            let mut h: Hold<u8> = Hold::new(Mode::Compare, SetupState::Same, true);
            h.begun_after();
            let Decision::Write(out) = h.judged_after(r, None) else {
                panic!("nothing was written")
            };
            assert_eq!(out.action.kind, ActionKind::Recorded);
            assert!(out.message.contains("no refresh"), "{}", out.message);
            assert!(
                out.message.contains("The 40 Hz band could not"),
                "{}",
                out.message
            );
        }
        // A check that goes on says it, and one that was not judged gives it as the reason.
        let mut h = hold(Mode::Step, SetupState::Same);
        assert!(matches!(
            check(&mut h, aside(Verdict::Current)),
            Decision::Take(7)
        ));
        let said = h.taken(true).unwrap().message;
        assert!(said.contains("The 40 Hz band could not"), "{said}");
        let mut h = hold(Mode::Step, SetupState::Same);
        let Decision::Repeat(out) = check(&mut h, aside(Verdict::NotJudgedBurst)) else {
            panic!("a burst that was not judged is repeated")
        };
        assert!(out.message.contains(bands), "{}", out.message);
    }

    /// Every test ends 0.06 from the refresh before it and 0.013 further from the
    /// measurement, against gates of 0.05 and 0.1.
    #[test]
    fn a_walk_of_refreshes_ends_where_the_measurement_is_a_change_away() {
        let at = |departure: f64| match departure {
            d if d > 0.1 => read(Verdict::Changed, OVER),
            d if d > 0.05 => read(Verdict::Drifted, NONE),
            _ => read(Verdict::Current, NONE),
        };
        let mut kinds = Vec::new();
        for test in 1..=10 {
            let refresh = Named {
                seq: test,
                run_uid: format!("run-{test}"),
                at_unix: 0.0,
                content_hash: format!("sha256:{test}"),
                folder: format!("bracket-after-run-{test}").into(),
            };
            let r = at(0.013 * test as f64).by_both(Some((&refresh, at(0.06))));
            let mut h: Hold<u8> = Hold::new(Mode::Compare, SetupState::Same, true);
            h.begun_after();
            let Decision::Write(out) = h.judged_after(r, None) else {
                panic!("test {test} wrote nothing")
            };
            kinds.push(out.action.kind);
        }
        assert_eq!(kinds[..7], [ActionKind::BurstRefresh; 7]);
        assert_eq!(kinds[7..], [ActionKind::StoppedForPerson; 3]);
    }
}
