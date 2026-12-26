//! A stored model's place in a one-drive run, from the load to the end: what the run
//! holds, what it answers, and what goes in its log. The run's thread owns a [`Seat`]
//! and keeps to itself the states of its run and the playing of the burst.

use super::{
    real_folder, refused, response_of, store, Burst, CheckDesk, Kept, Loaded, Measured, ModelRun,
    Own, Peaks, TestSetup, Written,
};
use crate::mimo::model::{station_of, ArmedRun, Exposure};
use crate::protocol::MethodError;
use hertzforge_article_model::header::{Software, Source, Station};
use hertzforge_article_model::hold::{Decision, Mode, Outcome, Refusal, Released};
use hertzforge_article_model::ledger::ActionKind;
use hertzforge_article_model::{refresh, ArticleModel};
use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::check_burst::{BurstEnd, BurstNow, CheckBurst, Identified, StoredResponse};
use serde_json::{json, Value};
use std::path::{Path, PathBuf};
use std::sync::Arc;
use std::time::Instant;
use tokio::sync::oneshot;

type Reply<T> = oneshot::Sender<Result<T, MethodError>>;

/// What a run's thread is asked about a stored model.
pub enum ModelCmd {
    /// Give the run a stored model, already read onto its setup.
    Load {
        loaded: Arc<Loaded>,
        /// Where the session keeps its last check.
        desk: Arc<CheckDesk>,
        reply: Reply<Value>,
    },
    /// Play the check burst; answered once it has begun. `recent`: take the check made a
    /// moment ago in its place, or refuse.
    Check {
        by: String,
        recent: bool,
        reply: Reply<()>,
    },
    /// Go on with the model though a check held it, or let the run identify when none
    /// could be judged.
    Acknowledge {
        reason: String,
        by: Signed,
        reply: Reply<()>,
    },
}

/// A burst that has just begun.
pub const BEGUN: BurstNow = BurstNow {
    part: 0,
    seconds: 0.0,
    response_rms: Vec::new(),
};

/// A person's word: the name they typed when they gave it, the seat they gave it from, and when.
#[derive(Debug, Clone, PartialEq)]
pub struct Signed {
    pub name: String,
    pub seat: String,
    pub at_unix: f64,
}

impl Signed {
    pub fn now(name: &str, seat: String) -> Signed {
        Signed {
            name: name.to_owned(),
            seat,
            at_unix: super::now_unix(),
        }
    }
}

impl std::fmt::Display for Signed {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "{} at {}", self.name, self.seat)
    }
}

/// The verb a load is refused by once the run is armed.
pub const LOAD_NOT_NOW: &str = "Loading a model (it is loaded before the run is armed)";

/// A run a stored model can be given to, as the service holds it.
pub trait ModelSlot: Send + Sync {
    fn id(&self) -> &str;
    fn setup(&self) -> Arc<dyn TestSetup>;
    /// The channel table as it was when the run was configured.
    fn table(&self) -> &ChannelTable;
    /// The run's own identification, once it has measured one.
    fn own(&self) -> Option<Arc<Own>>;
    /// The model as the run shows it.
    fn model(&self) -> Option<Arc<Value>>;
    /// Whether the run is still to be armed, so a model can be loaded.
    fn may_load(&self) -> bool;
    fn wrong_state(&self, verb: &str) -> MethodError;
    fn state_json(&self) -> Value;
    fn send_model(&self, cmd: ModelCmd) -> Result<(), MethodError>;
    fn log(&self) -> &dyn RunLog;
    /// Tell the clients of a new log entry when nothing else of the run changed.
    fn tell(&self);
}

/// Where the seat's lines go: the run's log, and so its record.
pub trait RunLog {
    fn line(&self, kind: &'static str, text: String, data: Option<Value>);
}

/// What a step of a check burst came to, as the module's controller says it.
pub enum Part<E> {
    /// The burst is over, and this is its result.
    Over(E),
    /// A protection of the test ended the run.
    Tripped,
    /// There is more to play.
    On,
    /// The step failed, in words. A stop or an abort that reached the station is one.
    Failed(String),
}

/// What the run does with it.
pub enum Do<E> {
    /// Judge the result and write it down ([`Seat::over`]), whoever asks for the run's end.
    Judge(E),
    /// End the run by its trip, whoever asks for its end.
    Trip,
    /// End the run as it was asked to.
    Leave,
    On,
    Fail(String),
}

impl<E> Part<E> {
    /// The order is the same in every module: a result and a trip come before a stop or an
    /// abort that arrived with them (`leaving`), so neither can take a hold away. Nothing is
    /// driven while a result is judged: the burst ended before it was given.
    pub fn then(self, leaving: bool) -> Do<E> {
        match self {
            Part::Over(end) => Do::Judge(end),
            Part::Tripped => Do::Trip,
            Part::On | Part::Failed(_) if leaving => Do::Leave,
            Part::On => Do::On,
            Part::Failed(words) => Do::Fail(words),
        }
    }
}

/// What the run does after a burst.
pub enum Next {
    /// Take the model by this burst.
    Take(Box<CheckBurst>),
    /// Play it again, for the repeat reading.
    Repeat,
    /// Wait for a person or for another check.
    Wait,
    /// It was the check after the run, and the run is over.
    Done,
    /// The reading is written, and the run ends as it was asked to while the burst played.
    Leave,
}

/// What a person's acknowledgment lets the run do.
pub enum GoOn {
    /// Take the model by this burst.
    Take(Box<CheckBurst>),
    /// Wait for another check: the burst that was answered for left no reading.
    CheckAgain,
    /// Identify in the test's own way.
    Identify,
    /// Go on with the identification the run has.
    GoOn,
}

/// The facts of an armed run a model or its ledger names.
pub struct Armed<'a> {
    pub run_uid: &'a str,
    /// The record's folder.
    pub folder: &'a Path,
    pub armed_unix: f64,
    pub utc_offset_s: Option<i64>,
    /// The source, as the record states it: `SIM` or not.
    pub source: &'a str,
    pub station: Result<Station, String>,
    /// The build, as the record states it.
    pub build: &'a Value,
    pub table: &'a ChannelTable,
}

impl Armed<'_> {
    pub fn run(self) -> ArmedRun {
        let word = |k: &str| self.build[k].as_str().map(str::to_owned);
        ArmedRun {
            run_uid: self.run_uid.to_owned(),
            folder: (self.folder.file_name()).map(|n| n.to_string_lossy().into_owned()),
            armed_unix: self.armed_unix,
            utc_offset_s: self.utc_offset_s,
            source: if self.source == "SIM" {
                Source::Sim
            } else {
                Source::Hardware
            },
            station: self.station,
            software: Software {
                version: word("version").unwrap_or_default(),
                commit: word("commit").filter(|c| !c.is_empty()),
                dirty: self.build["dirty"].as_bool(),
            },
            table: self.table.clone(),
        }
    }
}

/// The station as a model states it, from the record's own words for it.
pub fn as_model(member: &Value) -> Result<Station, String> {
    station_of(member)
}

pub fn no_model() -> MethodError {
    refused(
        "no_model",
        "This run was given no stored model; load one before it is armed.",
    )
}

pub fn refusal(r: Refusal) -> MethodError {
    refused(r.name, r.message)
}

/// The stored model of one run.
#[derive(Default)]
pub struct Seat {
    model: Option<ModelRun<Box<CheckBurst>>>,
    /// The model's response on the run's lines, once the run is armed.
    response: Option<Arc<StoredResponse>>,
    /// The run as a model or a ledger names it, from arm on.
    armed: Option<ArmedRun>,
    /// The setup on the grid the station was programmed to.
    grid: Option<Programmed>,
    desk: Arc<CheckDesk>,
}

/// A run's setup, sample rate and frame length once it is armed.
#[derive(Clone)]
pub struct Programmed {
    pub setup: Arc<dyn TestSetup>,
    pub fs_hz: f64,
    pub nfft: usize,
}

impl Seat {
    pub fn json(&self) -> Option<Arc<Value>> {
        self.model.as_ref().map(|m| Arc::new(m.json()))
    }

    /// Give the run a model. A second takes the first one's place.
    pub fn load(&mut self, loaded: Arc<Loaded>, desk: Arc<CheckDesk>, log: &dyn RunLog) -> Value {
        self.desk = desk;
        let run = ModelRun::new(loaded.clone());
        let shown = run.json();
        self.model = Some(run);
        let by = &loaded.request.by;
        log.line(
            "model",
            format!(
                "model {} loaded by {by} from {}, mode {}",
                loaded.content_hash,
                loaded.request.path.display(),
                loaded.request.mode.name()
            ),
            Some(json!({"action": "load_model", "by": by, "model": shown})),
        );
        shown
    }

    /// The model the run was given, read again onto the station as it was built.
    pub fn at_arm(
        &self,
        run_id: &str,
        setup: &dyn TestSetup,
        table: &ChannelTable,
        (station, structure): (&Result<Station, String>, Option<String>),
        channels: Vec<String>,
    ) -> Result<Option<Arc<Loaded>>, MethodError> {
        let Some(m) = self.model.as_ref() else {
            return Ok(None);
        };
        let stated = &m.loaded.request.stated;
        let mut armed = station
            .clone()
            .and_then(|s| setup.test(run_id, table, s, stated))
            .map_err(|e| {
                refused(
                    "arm_refused",
                    format!("The model could not be compared with this station: {e}."),
                )
            })?;
        armed.structure = structure;
        let loaded = m.loaded.at_arm(armed, channels)?;
        loaded.begin()?;
        Ok(Some(Arc::new(loaded)))
    }

    /// The run is armed as `run`, with the model [`Self::at_arm`] read.
    pub fn armed(&mut self, run: ArmedRun, grid: Programmed, judged: Option<Arc<Loaded>>) {
        self.armed = Some(run);
        self.grid = Some(grid);
        if let Some(loaded) = judged {
            self.response = Some(Arc::new(response_of(&loaded)));
            self.model = Some(ModelRun::new(loaded));
        }
    }

    pub fn run(&self) -> Option<&ArmedRun> {
        self.armed.as_ref()
    }

    /// Whether the model stands in for this run's identification.
    pub fn stands_in(&self) -> bool {
        let m = self.model.as_ref();
        m.is_some_and(|m| m.hold.mode().0 != Mode::Compare)
    }

    pub fn content_hash(&self) -> Option<&str> {
        self.model.as_ref().map(|m| m.loaded.content_hash.as_str())
    }

    pub fn response(&self) -> Result<Arc<StoredResponse>, MethodError> {
        self.response
            .clone()
            .ok_or_else(|| MethodError::internal("the run has no station to check on"))
    }

    /// Whether a check may be asked for now.
    pub fn may_check(&self) -> Result<(), MethodError> {
        let m = self.model.as_ref().ok_or_else(no_model)?;
        m.hold.may_check().map_err(refusal)
    }

    /// A check was asked for and its burst has begun.
    pub fn asked(&self, by: &str, log: &dyn RunLog) {
        log.line(
            "model",
            format!("check burst asked by {by}"),
            Some(json!({"action": "check_model", "by": by})),
        );
    }

    /// A burst has begun, asked for or repeated.
    pub fn begun(&mut self) {
        self.desk.drove();
        if let Some(m) = self.model.as_mut() {
            m.hold.begun();
            m.plays(Some(&BEGUN));
        }
    }

    /// The burst goes on: where it is, by the module.
    pub fn plays(&mut self, now: Option<BurstNow>) {
        if let Some(m) = self.model.as_mut() {
            m.plays(now.as_ref());
        }
    }

    /// The burst of the check made a moment ago, when it stands in for this run's own.
    pub fn rely_on_recent(
        &mut self,
        by: &str,
        log: &dyn RunLog,
    ) -> Result<Box<CheckBurst>, MethodError> {
        let m = self.model.as_mut().ok_or_else(no_model)?;
        let run = self.armed.as_ref();
        let run = run.ok_or_else(|| MethodError::internal("the run has no station to check on"))?;
        let no = |why: String| {
            refused(
                "no_recent_check",
                format!(
                    "No earlier check stands in for this run's: {why}. Check the model with a \
                     burst."
                ),
            )
        };
        let kept = self
            .desk
            .recent(&m.loaded, Instant::now())
            .and_then(|k| Ok((k.seq, m.rely_on(&k, k.burst.clone(), run)?)));
        let (seq, decision) = kept.map_err(no)?;
        let Decision::Take(burst) = decision else {
            return Err(MethodError::internal(
                "a check to go on by was not gone on by",
            ));
        };
        log.line(
            "model",
            format!("{by} took the check of ledger entry {seq} in place of a burst"),
            Some(json!({"action": "rely_on_check", "by": by, "ledger_seq": seq})),
        );
        Ok(burst)
    }

    /// Whether the check after the run is due, now that the run has completed. Asked once.
    pub fn after_due(&mut self) -> bool {
        let m = self.model.as_mut();
        m.is_some_and(|m| m.hold.after_due())
    }

    /// The burst after the run has begun.
    pub fn begun_after(&mut self) {
        self.desk.drove();
        if let Some(m) = self.model.as_mut() {
            m.hold.begun_after();
            m.plays(Some(&BEGUN));
        }
    }

    /// Whether the burst that is playing is the one after the run.
    pub fn checking_after(&self) -> bool {
        let m = self.model.as_ref();
        m.is_some_and(|m| m.hold.checking_after())
    }

    /// In a run that uses nothing of the model, compare its own identification with the
    /// model, once.
    /// `band` is the band's lines.
    pub fn compare(&mut self, found: Option<&Identified>, band: (usize, usize), log: &dyn RunLog) {
        let (Some(m), Some(run)) = (self.model.as_mut(), self.armed.as_ref()) else {
            return;
        };
        let found = found
            .map(|i| Measured::of_identification(i, band))
            .ok_or_else(|| "the run kept no identification".to_owned());
        written(m.compare(found, run), log);
    }

    /// Whether the run waits for a person after its identification was compared with the model.
    pub fn waits_compared(&self) -> bool {
        let m = self.model.as_ref();
        m.is_some_and(|m| m.hold.waits_compared())
    }

    /// Nothing but a person's acknowledgment takes a run past such a comparison.
    pub fn may_proceed(&self) -> Result<(), MethodError> {
        if !self.waits_compared() {
            return Ok(());
        }
        Err(refused(
            "acknowledgment_awaited",
            "The comparison with the stored model waits for a person's acknowledgment; \
             acknowledge it with a reason, or stop the run.",
        ))
    }

    /// Judge a burst that is over and write it down. `leaving`: a stop or an abort has been
    /// asked for, so nothing more is played and the model is not taken.
    pub fn over(&mut self, end: BurstEnd, leaving: bool, log: &dyn RunLog) -> Next {
        let (Some(m), Some(run)) = (self.model.as_mut(), self.armed.as_ref()) else {
            return if leaving { Next::Leave } else { Next::Wait };
        };
        if leaving {
            m.leave();
        }
        let ended = Instant::now();
        let after = m.hold.checking_after();
        let recorded = match &end {
            BurstEnd::Recorded(b) => Some(b.clone()),
            BurstEnd::OverPrediction { .. }
            | BurstEnd::LimitReached { .. }
            | BurstEnd::Unread { .. } => None,
        };
        let (burst, take) = match end {
            BurstEnd::Recorded(b) => (Burst::Measured(Measured::of_burst(&b)), Some(b)),
            BurstEnd::LimitReached {
                limit,
                drive_rms,
                response_rms,
                drive_peak,
                response_peak,
                seconds,
            } => {
                let exposure = Exposure {
                    seconds,
                    drive_rms: vec![drive_rms],
                    response_rms,
                };
                let peaks = Peaks {
                    drive: vec![drive_peak],
                    response: response_peak,
                };
                (
                    Burst::Over(m.loaded.limited_by(&limit), exposure, peaks),
                    None,
                )
            }
            BurstEnd::OverPrediction {
                channel_index,
                measured_rms,
                predicted_rms,
                drive_rms,
                response_rms,
                drive_peak,
                response_peak,
                seconds,
                ..
            } => {
                let finding = (m.loaded).ended_by(channel_index, measured_rms, predicted_rms);
                let exposure = Exposure {
                    seconds,
                    drive_rms: vec![drive_rms],
                    response_rms,
                };
                let peaks = Peaks {
                    drive: vec![drive_peak],
                    response: response_peak,
                };
                (Burst::Over(finding, exposure, peaks), None)
            }
            BurstEnd::Unread {
                why,
                drive_rms,
                response_rms,
                drive_peak,
                response_peak,
                seconds,
            } => {
                let exposure = Exposure {
                    seconds,
                    drive_rms: vec![drive_rms],
                    response_rms,
                };
                let peaks = Peaks {
                    drive: vec![drive_peak],
                    response: response_peak,
                };
                (Burst::Unread(why.into(), exposure, peaks), None)
            }
        };
        match m.over(burst, take, run) {
            Decision::Take(b) => Next::Take(b),
            Decision::Repeat(out) => {
                written(m.write(&out, run), log);
                Next::Repeat
            }
            Decision::Write(mut out) => {
                let held = out.action.kind == ActionKind::StoppedForPerson;
                if out.action.kind == ActionKind::BurstRefresh {
                    let own = self.grid.as_ref().zip(recorded.as_deref());
                    let own = own.map(|(g, b)| Own {
                        found: Arc::new(Identified {
                            spectra: b.spectra.clone(),
                            lag_frames: b.lag_frames,
                        }),
                        run: run.clone(),
                        setup: g.setup.clone(),
                        fs_hz: g.fs_hz,
                        nfft: g.nfft,
                    });
                    let stored = own.ok_or_else(|| "the burst was not kept".to_owned());
                    let l = m.loaded.clone();
                    let stored = stored.and_then(|own| {
                        let path = refresh::folder(&real_folder(&l.request.path), &own.run.run_uid);
                        let model = store(&path, &own, &l.request.stated, Some(&l.content_hash));
                        model.map(|m| (path, m)).map_err(|e| e.message)
                    });
                    renewed(m, stored, &mut out);
                }
                let shown = m.write(&out, run);
                let seq = shown.as_ref().and_then(|w| w.shown["ledger_seq"].as_u64());
                if let (Some(burst), Some(seq), false) = (recorded, seq, leaving) {
                    if let Some((verdict, at_unix)) = m.last_verdict(seq) {
                        let kept = Kept {
                            burst,
                            verdict,
                            seq,
                            run_uid: run.run_uid.clone(),
                            at_unix,
                            held,
                            model: m.loaded.content_hash.clone(),
                            level: m.loaded.level(),
                            checked: m.loaded.standing.checked.clone(),
                            test: m.loaded.test.clone(),
                        };
                        self.desk.keep(kept, ended);
                    }
                }
                written(shown, log);
                if leaving {
                    Next::Leave
                } else if after {
                    Next::Done
                } else {
                    Next::Wait
                }
            }
        }
    }

    /// Whether the model being taken starts the run at level.
    pub fn takes_at_level(&self) -> bool {
        let m = self.model.as_ref();
        m.is_some_and(|m| m.hold.taking() == Some(Mode::StartAtLevel))
    }

    /// Whether the controller took the model. `own_schedule`: a person keeps the
    /// levels, so a start at level is not made.
    pub fn taken(&mut self, took: bool, own_schedule: bool, log: &dyn RunLog) {
        let at_level = self.takes_at_level();
        // The run goes on to drive.
        self.desk.drove();
        let (Some(m), Some(run)) = (self.model.as_mut(), self.armed.as_ref()) else {
            return;
        };
        written(m.taken(took, run), log);
        if !took {
            if let Err(why) = m.take_back() {
                log.line("record", why, None);
            }
        }
        if at_level && own_schedule {
            m.hold.start_given_up(true);
        }
    }

    /// Leave out of `open` the holds that a person has just answered.
    pub fn leave_answered(&self, open: &mut Vec<Value>) {
        if let Some(m) = &self.model {
            open.retain(|h| m.closed().all(|run| h["run_uid"] != run));
        }
    }

    /// A person goes on with a model a check held, by the burst that is answered, or lets
    /// a run whose bursts are spent identify in its own way. `not_live` is why the run is
    /// past that, when it is.
    pub fn acknowledge(
        &mut self,
        by: &Signed,
        reason: &str,
        not_live: Option<MethodError>,
        log: &dyn RunLog,
    ) -> Result<GoOn, MethodError> {
        let m = self.model.as_mut().ok_or_else(no_model)?;
        if let Some(e) = not_live {
            return Err(e);
        }
        let run_uid = self.armed.as_ref().map_or("", |r| &r.run_uid);
        let released = m.acknowledge(by, reason, run_uid)?;
        let data = |action| {
            json!({"action": action, "by": by.name, "seat": by.seat, "at_unix": by.at_unix,
                   "reason": reason})
        };
        match released {
            Released::Take(burst) => Ok(GoOn::Take(burst)),
            Released::CheckAgain => {
                log.line(
                    "model",
                    format!("{by} answered for the burst that was ended early: {reason}"),
                    Some(data("acknowledge")),
                );
                Ok(GoOn::CheckAgain)
            }
            Released::GoOn => {
                log.line(
                    "model",
                    format!("{by} answered for how the identification compares: {reason}"),
                    Some(data("acknowledge")),
                );
                Ok(GoOn::GoOn)
            }
            Released::Identify => {
                self.desk.drove();
                log.line(
                    "model",
                    format!("{by} let the run identify in its own way: {reason}"),
                    Some(data("identify_instead")),
                );
                Ok(GoOn::Identify)
            }
        }
    }

    /// Follow a start at level: the comparisons it has made, `(level dB, share of
    /// lines out, passed)`, and whether the shortened start-up stands. Whether what is
    /// shown changed.
    pub fn follow_start(&mut self, made: &[(f64, f64, bool)], on: bool, log: &dyn RunLog) -> bool {
        let Some(m) = self.model.as_mut() else {
            return false;
        };
        let was = m.hold.mode().0;
        let new = m.starts(made, on);
        if new.is_none() && m.hold.mode().0 == was {
            return false;
        }
        if new.is_some() {
            log.line(
                "model",
                "the response was compared with the model's prediction on the way to full level"
                    .into(),
                new,
            );
        }
        true
    }

    /// A protection ended the run, in `words`: when a burst was playing, that is written and
    /// holds the next run.
    pub fn tripped(&mut self, words: &str, driven_s: f64, log: &dyn RunLog) {
        if let (Some(m), Some(run)) = (self.model.as_mut(), self.armed.as_ref()) {
            written(m.tripped(words, driven_s, run), log);
        }
    }

    /// The run has ended, and nothing is driven. `driven_s` is what the last burst begun has
    /// driven, for a run that ended while it played. Answers what the run's end says of the
    /// check, to be added to its words; empty when there is nothing.
    pub fn ended(&mut self, driven_s: f64, log: &dyn RunLog) -> String {
        let Some(m) = self.model.as_mut() else {
            return String::new();
        };
        if let Some(run) = self.armed.as_ref() {
            written(m.cut_short(driven_s, run), log);
        }
        m.hold.ended();
        m.plays(None);
        m.leaves()
    }
}

/// Name the refresh that was `stored` of the burst after a run in what is written. The model
/// is never changed. A refresh that could not be stored is said, and the check is then only
/// recorded.
pub fn renewed<B>(
    m: &mut ModelRun<B>,
    stored: Result<(PathBuf, ArticleModel), String>,
    out: &mut Outcome,
) {
    match stored {
        Ok((path, model)) => {
            let hash = model.content_hash().to_owned();
            out.message = format!("{} The refresh is in {}.", out.message, path.display());
            m.show_beside(
                "renewed",
                json!({"path": path.display().to_string(), "content_hash": hash}),
            );
            out.action.child_model = Some(hash);
        }
        Err(why) => {
            out.action.kind = ActionKind::Recorded;
            out.message = format!("{} It could not be: {why}", out.message);
        }
    }
}

/// Why a burst did not begin, in the controller's words without the kind of its error.
pub fn not_begun(e: impl std::fmt::Display) -> String {
    let e = e.to_string();
    let bare = ["random test config error: ", "not now: ", "state: "];
    let bare = bare.iter().find_map(|kind| e.strip_prefix(kind));
    bare.map(str::to_owned).unwrap_or(e)
}

/// The refusal for a check whose model the run did not take.
pub fn not_taken() -> MethodError {
    refused("wrong_state", "The run ended before it took the model.")
}

/// The refusal for an acknowledgment whose model the run did not take.
pub fn not_acknowledged() -> MethodError {
    refused(
        "wrong_state",
        "The run ended before it took the model, so nothing was acknowledged.",
    )
}

/// A check that was written down, in the log and the record.
fn written(w: Option<Written>, log: &dyn RunLog) {
    let Some(w) = w else { return };
    log.line(
        "model",
        format!("model check: {}", w.message),
        Some(w.shown),
    );
    if let Some(words) = w.problem {
        log.line("record", words, None);
    }
}
