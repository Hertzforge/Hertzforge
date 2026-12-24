//! A stored model's place in a one-drive run, from the load to the end: what the run
//! holds, what it answers, and what goes in its log. The run's thread owns a [`Seat`]
//! and keeps to itself the states of its run and the playing of the burst.

use super::{refused, response_of, Burst, Loaded, Measured, ModelRun, Own, TestSetup, Written};
use crate::mimo::model::{station_of, ArmedRun, Exposure};
use crate::protocol::MethodError;
use crate::station;
use hertzforge_article_model::header::{Software, Source, Station};
use hertzforge_article_model::hold::{Decision, Mode, Refusal};
use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::check_burst::{BurstEnd, CheckBurst, Identified, StoredResponse};
use hertzforge_module_abi::StationClass;
use serde_json::{json, Value};
use std::path::Path;
use std::sync::Arc;
use tokio::sync::oneshot;

type Reply<T> = oneshot::Sender<Result<T, MethodError>>;

/// What a run's thread is asked about a stored model.
pub enum ModelCmd {
    /// Give the run a stored model, already read onto its setup.
    Load {
        loaded: Arc<Loaded>,
        reply: Reply<Value>,
    },
    /// Play the check burst; answered once it has begun.
    Check { by: String, reply: Reply<()> },
    /// Go on with the model though a check held it.
    Acknowledge {
        reason: String,
        by: String,
        reply: Reply<()>,
    },
}

/// The verb a load is refused by once the run is armed.
pub const LOAD_NOT_NOW: &str = "Loading a model (it is loaded before the run is armed)";

/// A run a stored model can be given to, as the service holds it.
pub trait ModelSlot: Send + Sync {
    fn id(&self) -> &str;
    fn setup(&self) -> Arc<dyn TestSetup>;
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

/// What the run does after a burst.
pub enum Next {
    /// Take the model by this burst.
    Take(Box<CheckBurst>),
    /// Play it again, for the repeat reading.
    Repeat,
    /// Wait for a person or for another check.
    Wait,
}

/// The facts of an armed run a model or its ledger names.
pub struct Armed<'a> {
    pub run_uid: &'a str,
    /// The record's folder.
    pub folder: &'a Path,
    pub armed_unix: f64,
    pub utc_offset_s: Option<i64>,
    pub class: StationClass,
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
            source: if station::source_of(self.class) == "SIM" {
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

fn no_model() -> MethodError {
    refused(
        "no_model",
        "This run was given no stored model; load one before it is armed.",
    )
}

fn refusal(r: Refusal) -> MethodError {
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
}

impl Seat {
    pub fn json(&self) -> Option<Arc<Value>> {
        self.model.as_ref().map(|m| Arc::new(m.json()))
    }

    /// Give the run a model. A second takes the first one's place.
    pub fn load(&mut self, loaded: Arc<Loaded>, log: &dyn RunLog) -> Value {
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
        station: &Result<Station, String>,
    ) -> Result<Option<Arc<Loaded>>, MethodError> {
        let Some(m) = self.model.as_ref() else {
            return Ok(None);
        };
        let stated = &m.loaded.request.stated;
        let armed = station
            .clone()
            .and_then(|s| setup.test(run_id, table, s, stated))
            .map_err(|e| {
                refused(
                    "arm_refused",
                    format!("The model could not be compared with this station: {e}."),
                )
            })?;
        Ok(Some(Arc::new(m.loaded.at_arm(armed)?)))
    }

    /// The run is armed as `run`, with the model [`Self::at_arm`] read.
    pub fn armed(&mut self, run: ArmedRun, judged: Option<Arc<Loaded>>) {
        self.armed = Some(run);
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
        m.is_some_and(|m| m.loaded.mode() != Mode::Compare)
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
        if let Some(m) = self.model.as_mut() {
            m.hold.begun();
        }
    }

    /// In compare mode, compare the run's own identification with the model, once.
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

    /// Judge a burst that is over and write it down.
    pub fn over(&mut self, end: BurstEnd, log: &dyn RunLog) -> Next {
        let (Some(m), Some(run)) = (self.model.as_mut(), self.armed.as_ref()) else {
            return Next::Wait;
        };
        let (burst, take) = match end {
            BurstEnd::Recorded(b) => (Burst::Measured(Measured::of_burst(&b)), Some(b)),
            BurstEnd::OverPrediction {
                channel_index,
                measured_rms,
                predicted_rms,
                drive_rms,
                response_rms,
                seconds,
                ..
            } => {
                let words = format!(
                    "channel {channel_index} read {measured_rms:.4} rms where the model predicts \
                     {predicted_rms:.4}, so the burst was ended early"
                );
                let exposure = Exposure {
                    seconds,
                    drive_rms: vec![drive_rms],
                    response_rms,
                };
                (Burst::Over(words, exposure), None)
            }
        };
        match m.over(burst, take) {
            Decision::Take(b) => Next::Take(b),
            Decision::Repeat(out) => {
                written(m.write(&out, run), log);
                Next::Repeat
            }
            Decision::Write(out) => {
                written(m.write(&out, run), log);
                Next::Wait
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
        let (Some(m), Some(run)) = (self.model.as_mut(), self.armed.as_ref()) else {
            return;
        };
        written(m.taken(took, run), log);
        if at_level && own_schedule {
            m.hold.start_given_up(true);
        }
    }

    /// A person goes on with a model a check held: the burst it is taken by. `live`
    /// is why the run is past that, when it is.
    pub fn acknowledge(
        &mut self,
        by: &str,
        reason: &str,
        not_live: Option<MethodError>,
    ) -> Result<Box<CheckBurst>, MethodError> {
        let m = self.model.as_mut().ok_or_else(no_model)?;
        if let Some(e) = not_live {
            return Err(e);
        }
        m.hold.acknowledge(by, reason).map_err(refusal)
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

    /// The run has ended.
    pub fn ended(&mut self) {
        if let Some(m) = self.model.as_mut() {
            m.hold.ended();
        }
    }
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
