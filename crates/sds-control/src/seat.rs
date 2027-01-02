//! The agent seat: levels, the class of every method the service serves, and the
//! decision whether an agent connection may call one.
//!
//! A person's connection is never checked here: what a person may do is what the
//! seat ([`crate::session`]) and each method already say. An agent connection (one
//! that arrived as an agent client, [`crate::agent_client`]) is checked against
//! [`TABLE`] before its call is dispatched. A method that is not in the table is
//! refused to an agent (default deny), and a test fails if any served method is
//! missing from it.

use crate::protocol::{ErrorCode, MethodError};
use serde_json::{json, Map, Value};

/// How far an agent holding the seat may go. Each level includes the ones below it.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord, Hash)]
pub enum Level {
    /// Read state, events and run records; watch a run a person drives.
    Observe = 0,
    /// Run the dry-run configure checks and the other checks that change nothing.
    Plan = 1,
    /// Save setups and channel tables.
    Prepare = 2,
    /// Run, with a person's confirmation: arm, start, proceed, change the level.
    Run = 3,
}

impl Level {
    pub const ALL: [Level; 4] = [Level::Observe, Level::Plan, Level::Prepare, Level::Run];

    pub fn number(self) -> u8 {
        self as u8
    }

    pub fn from_number(n: u64) -> Option<Level> {
        Level::ALL.into_iter().find(|l| u64::from(l.number()) == n)
    }

    pub fn name(self) -> &'static str {
        match self {
            Level::Observe => "observe",
            Level::Plan => "plan",
            Level::Prepare => "prepare",
            Level::Run => "run",
        }
    }
}

/// What a method does, for the seat's purposes.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum Class {
    /// Only reads: state, configuration, logs, records, subscriptions.
    Read,
    /// Adds a note to the record (`run.note`, an agent's note).
    Note,
    /// A check that changes nothing: a dry run, a preview, an import that only parses.
    Plan,
    /// Changes the setup: configure, the channel table, the station, saved sets.
    Prepare,
    /// Drives or changes a drive: arm, start, proceed, level, mode and the like.
    Run,
    /// Ends a run or a drive: stop, abort, end, disarm.
    Stop,
    /// The seat's own verbs: claim, release, hand-off, take-back.
    Seat,
    /// A decision only a person makes: overrides at a review hold, a law brought
    /// into the controller, a restored table applied.
    PersonOnly,
    /// Switching amplifier power. No method serves it yet; the class is kept so a
    /// future method is refused before Gate 2.
    AmplifierPower,
}

impl Class {
    pub const ALL: [Class; 9] = [
        Class::Read,
        Class::Note,
        Class::Plan,
        Class::Prepare,
        Class::Run,
        Class::Stop,
        Class::Seat,
        Class::PersonOnly,
        Class::AmplifierPower,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Class::Read => "read",
            Class::Note => "note",
            Class::Plan => "plan",
            Class::Prepare => "prepare",
            Class::Run => "run",
            Class::Stop => "stop",
            Class::Seat => "seat",
            Class::PersonOnly => "person_only",
            Class::AmplifierPower => "amplifier_power",
        }
    }

    /// The lowest level an agent holding the seat needs for this class; `None`: no
    /// agent at any level.
    pub const fn min_level(self) -> Option<Level> {
        match self {
            Class::Read | Class::Note | Class::Stop | Class::Seat => Some(Level::Observe),
            Class::Plan => Some(Level::Plan),
            Class::Prepare => Some(Level::Prepare),
            Class::Run | Class::AmplifierPower => Some(Level::Run),
            Class::PersonOnly => None,
        }
    }
}

/// One row of [`TABLE`].
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Method {
    pub name: &'static str,
    pub class: Class,
    /// The lowest level an agent holding the seat needs; `None`: never an agent.
    pub min_level: Option<Level>,
    /// Refused to every agent connection, at every level.
    pub person_only: bool,
    /// A call with `"dry_run": true` only checks, so it is the plan class. Set only
    /// on the methods that honour `dry_run`.
    pub dry_run_plan: bool,
}

const fn m(name: &'static str, class: Class) -> Method {
    Method {
        name,
        class,
        min_level: class.min_level(),
        person_only: matches!(class, Class::PersonOnly),
        dry_run_plan: false,
    }
}

/// A setup method that honours `dry_run`.
const fn dry(name: &'static str) -> Method {
    Method {
        dry_run_plan: true,
        ..m(name, Class::Prepare)
    }
}

/// A seat verb only a person may send.
const fn person_seat(name: &'static str) -> Method {
    Method {
        person_only: true,
        min_level: None,
        ..m(name, Class::Seat)
    }
}

/// A read only a person may send: what it shows is for a person's screen.
const fn person_read(name: &'static str) -> Method {
    Method {
        person_only: true,
        min_level: None,
        ..m(name, Class::Read)
    }
}

use Class::{Note, PersonOnly, Plan, Prepare, Read, Run, Seat, Stop};

/// Every method the control service serves, with its class. Kept in the order of
/// the service's method list (`server::METHODS`), then the verbs the service
/// refuses by name, then the seat verbs.
pub const TABLE: &[Method] = &[
    // The seat, the station and the channel table.
    m("session.state", Read),
    m("session.claim", Seat),
    m("session.release", Seat),
    m("station.list", Read),
    // Which machines on the network the service talks to is a person's choice.
    m("station.addresses", PersonOnly),
    // Moving between the simulator and hardware is a person's choice.
    m("station.select", PersonOnly),
    m("channels.get", Read),
    dry("channels.set"),
    // Applying a restored table is the operator's confirmation of what they were shown.
    m("channels.apply", PersonOnly),
    // Random.
    dry("random.configure"),
    m("random.arm", Run),
    m("random.start", Run),
    m("random.proceed", Run),
    m("random.level", Run),
    m("random.mode", Run),
    m("random.stop", Stop),
    m("random.abort", Stop),
    m("random.reset", Prepare),
    m("random.clear", Prepare),
    m("random.state", Read),
    m("random.config", Read),
    m("random.log", Read),
    m("random.subscribe", Read),
    m("random.model.store", Prepare),
    m("random.model.load", Prepare),
    m("random.model.preview", Plan),
    m("random.model.check", Run),
    m("random.model.acknowledge", PersonOnly),
    // MIMO Random.
    dry("mimo_random.setup"),
    m("mimo_random.validate", Plan),
    m("mimo_random.start", Run),
    m("mimo_random.proceed", Run),
    // Going on past a failed gate, or taking a control out of control at the gate,
    // is a person's decision at the review hold.
    m("mimo_random.override", PersonOnly),
    m("mimo_random.exclude", PersonOnly),
    // Run class; with another law it changes the setup at the hold (see HOLD_CHANGES).
    m("mimo_random.iterate_prediction", Run),
    m("mimo_random.stop", Stop),
    m("mimo_random.abort", Stop),
    m("mimo_random.status", Read),
    m("mimo_random.report", Read),
    m("mimo_random.subscribe", Read),
    m("mimo_random.identification.save", Prepare),
    m("mimo_random.identification.load", Prepare),
    m("mimo_random.model.store", Prepare),
    m("mimo_random.model.load", Prepare),
    // Reads the folder it names, as `mimo_random.reference.validate` does.
    m("mimo_random.model.preview", Plan),
    m("mimo_random.model.check", Run),
    // Going on with a model whose check read changed is a person's decision.
    m("mimo_random.model.acknowledge", PersonOnly),
    m("mimo_random.reference.build_breakpoints", Plan),
    m("mimo_random.reference.build_rigid_body", Plan),
    m("mimo_random.reference.validate", Plan),
    m("mimo_random.reference.import", Plan),
    // Classical shock.
    dry("shock.configure"),
    m("shock.config", Read),
    m("shock.preview", Plan),
    m("shock.arm", Run),
    m("shock.start", Run),
    m("shock.proceed", Run),
    m("shock.fire", Run),
    m("shock.level", Run),
    m("shock.train", Run),
    m("shock.burst", Run),
    m("shock.stop", Stop),
    m("shock.abort", Stop),
    m("shock.reset", Prepare),
    m("shock.clear", Prepare),
    m("shock.state", Read),
    m("shock.log", Read),
    m("shock.subscribe", Read),
    m("shock.pulses", Read),
    m("shock.pulse", Read),
    // SRS shock.
    dry("srs.configure"),
    m("srs.config", Read),
    m("srs.preview", Plan),
    m("srs.target.import", Plan),
    m("srs.table.import", Plan),
    m("srs.arm", Run),
    m("srs.start", Run),
    m("srs.proceed", Run),
    m("srs.fire", Run),
    m("srs.level", Run),
    m("srs.stop", Stop),
    m("srs.abort", Stop),
    m("srs.reset", Prepare),
    m("srs.clear", Prepare),
    m("srs.state", Read),
    m("srs.log", Read),
    m("srs.subscribe", Read),
    m("srs.pulses", Read),
    m("srs.pulse", Read),
    // MIMO Shock.
    dry("mimo_shock.configure"),
    m("mimo_shock.config", Read),
    m("mimo_shock.arm", Run),
    m("mimo_shock.start", Run),
    // Run class; with an acknowledgement it goes on past warnings (see HOLD_CHANGES).
    m("mimo_shock.proceed", Run),
    m("mimo_shock.fire", Run),
    m("mimo_shock.stop", Stop),
    m("mimo_shock.abort", Stop),
    m("mimo_shock.reset", Prepare),
    m("mimo_shock.clear", Prepare),
    m("mimo_shock.state", Read),
    m("mimo_shock.log", Read),
    m("mimo_shock.subscribe", Read),
    m("mimo_shock.pulses", Read),
    m("mimo_shock.pulse", Read),
    // MIMO Sine.
    dry("mimo_sine.configure"),
    m("mimo_sine.config", Read),
    m("mimo_sine.arm", Run),
    m("mimo_sine.start", Run),
    // Run class; with an acknowledgement it goes on past warnings (see HOLD_CHANGES).
    m("mimo_sine.proceed", Run),
    m("mimo_sine.level", Run),
    m("mimo_sine.mode", Run),
    m("mimo_sine.hold", Run),
    m("mimo_sine.resume", Run),
    m("mimo_sine.reverse", Run),
    m("mimo_sine.jog", Run),
    m("mimo_sine.goto", Run),
    m("mimo_sine.stop", Stop),
    m("mimo_sine.abort", Stop),
    m("mimo_sine.reset", Prepare),
    m("mimo_sine.clear", Prepare),
    m("mimo_sine.state", Read),
    m("mimo_sine.log", Read),
    m("mimo_sine.report", Read),
    m("mimo_sine.subscribe", Read),
    // MIMO TWR.
    dry("mimo_twr.configure"),
    m("mimo_twr.config", Read),
    // Writes the reference into the store under the data root.
    m("mimo_twr.reference.import", Prepare),
    m("mimo_twr.arm", Run),
    m("mimo_twr.start", Run),
    // Answering a hold (replay the last drive, step down, or end) is a person's call.
    m("mimo_twr.resolve_hold", PersonOnly),
    m("mimo_twr.proceed", Run),
    m("mimo_twr.iterate", Run),
    m("mimo_twr.play", Run),
    m("mimo_twr.level", Run),
    m("mimo_twr.stop", Stop),
    m("mimo_twr.abort", Stop),
    m("mimo_twr.reset", Prepare),
    m("mimo_twr.clear", Prepare),
    m("mimo_twr.state", Read),
    m("mimo_twr.log", Read),
    m("mimo_twr.plays", Read),
    m("mimo_twr.record", Read),
    m("mimo_twr.report", Read),
    m("mimo_twr.subscribe", Read),
    // MIMO Mixed Mode.
    dry("mimo_mixed.configure"),
    m("mimo_mixed.config", Read),
    m("mimo_mixed.arm", Run),
    m("mimo_mixed.start", Run),
    m("mimo_mixed.proceed", Run),
    m("mimo_mixed.override", PersonOnly),
    m("mimo_mixed.level", Run),
    m("mimo_mixed.mode", Run),
    m("mimo_mixed.hold", Run),
    m("mimo_mixed.resume", Run),
    m("mimo_mixed.part", Run),
    m("mimo_mixed.stop", Stop),
    m("mimo_mixed.abort", Stop),
    m("mimo_mixed.reset", Prepare),
    m("mimo_mixed.clear", Prepare),
    m("mimo_mixed.state", Read),
    m("mimo_mixed.log", Read),
    m("mimo_mixed.subscribe", Read),
    m("mimo_mixed.reference.build_breakpoints", Plan),
    m("mimo_mixed.reference.build_rigid_body", Plan),
    m("mimo_mixed.reference.validate", Plan),
    m("mimo_mixed.reference.import", Plan),
    // Sine.
    dry("sine.configure"),
    m("sine.config", Read),
    m("sine.profile.import", Plan),
    m("sine.profile.validate", Plan),
    m("sine.arm", Run),
    m("sine.start", Run),
    m("sine.proceed", Run),
    m("sine.level", Run),
    m("sine.mode", Run),
    m("sine.hold", Run),
    m("sine.resume", Run),
    m("sine.reverse", Run),
    m("sine.jog", Run),
    m("sine.goto", Run),
    m("sine.adjust", Run),
    m("sine.stop", Stop),
    m("sine.abort", Stop),
    m("sine.reset", Prepare),
    m("sine.clear", Prepare),
    m("sine.state", Read),
    m("sine.log", Read),
    m("sine.subscribe", Read),
    // Mixed Mode.
    dry("mixed.configure"),
    m("mixed.config", Read),
    m("mixed.arm", Run),
    m("mixed.start", Run),
    m("mixed.proceed", Run),
    m("mixed.level", Run),
    m("mixed.mode", Run),
    m("mixed.hold", Run),
    m("mixed.resume", Run),
    m("mixed.part", Run),
    m("mixed.adjust", Run),
    m("mixed.stop", Stop),
    m("mixed.abort", Stop),
    m("mixed.reset", Prepare),
    m("mixed.clear", Prepare),
    m("mixed.state", Read),
    m("mixed.log", Read),
    m("mixed.subscribe", Read),
    m("mixed.model.store", Prepare),
    m("mixed.model.load", Prepare),
    m("mixed.model.preview", Plan),
    m("mixed.model.check", Run),
    m("mixed.model.acknowledge", PersonOnly),
    // TWR.
    dry("twr.configure"),
    m("twr.config", Read),
    // Writes the reference into the store under the data root.
    m("twr.reference.import", Prepare),
    m("twr.reference.preview", Plan),
    m("twr.arm", Run),
    m("twr.start", Run),
    m("twr.proceed", Run),
    m("twr.iterate", Run),
    m("twr.play", Run),
    m("twr.level", Run),
    m("twr.freeze", Run),
    m("twr.stop", Stop),
    m("twr.abort", Stop),
    m("twr.reset", Prepare),
    m("twr.clear", Prepare),
    m("twr.state", Read),
    m("twr.log", Read),
    m("twr.subscribe", Read),
    m("twr.plays", Read),
    m("twr.record", Read),
    m("twr.model.store", Prepare),
    m("twr.model.load", Prepare),
    m("twr.model.preview", Plan),
    m("twr.model.check", Run),
    m("twr.model.acknowledge", PersonOnly),
    // Explorer.
    dry("explorer.configure"),
    m("explorer.config", Read),
    m("explorer.start", Run),
    m("explorer.steer", Run),
    m("explorer.sweep", Run),
    m("explorer.hold", Run),
    m("explorer.stop", Stop),
    m("explorer.abort", Stop),
    m("explorer.survey", Read),
    m("explorer.survey.clear", Prepare),
    m("explorer.reset", Prepare),
    m("explorer.clear", Prepare),
    m("explorer.state", Read),
    m("explorer.log", Read),
    m("explorer.subscribe", Read),
    // Recorder.
    dry("recorder.configure"),
    m("recorder.config", Read),
    m("recorder.start", Run),
    m("recorder.arm", Run),
    m("recorder.disarm", Stop),
    m("recorder.record", Run),
    m("recorder.cut", Run),
    m("recorder.stop", Stop),
    m("recorder.abort", Stop),
    m("recorder.recordings", Read),
    m("recorder.marks", Read),
    m("recorder.reset", Prepare),
    m("recorder.clear", Prepare),
    m("recorder.state", Read),
    m("recorder.log", Read),
    m("recorder.subscribe", Read),
    // Playback.
    dry("playback.configure"),
    m("playback.config", Read),
    m("playback.start", Run),
    m("playback.stop", Stop),
    m("playback.abort", Stop),
    m("playback.reset", Prepare),
    m("playback.clear", Prepare),
    m("playback.state", Read),
    m("playback.log", Read),
    // Modal Test.
    dry("modal_test.configure"),
    m("modal_test.config", Read),
    m("modal_test.start", Run),
    m("modal_test.select", Run),
    m("modal_test.next", Run),
    m("modal_test.previous", Run),
    m("modal_test.arm", Run),
    m("modal_test.disarm", Stop),
    m("modal_test.accept", Run),
    m("modal_test.reject", Run),
    m("modal_test.undo", Run),
    m("modal_test.clear_point", Run),
    m("modal_test.target_from_hit", Run),
    m("modal_test.drive_start", Run),
    m("modal_test.drive_stop", Stop),
    m("modal_test.sim_hit", Run),
    m("modal_test.end", Stop),
    m("modal_test.abort", Stop),
    m("modal_test.reset", Prepare),
    m("modal_test.clear", Prepare),
    m("modal_test.state", Read),
    m("modal_test.log", Read),
    // Model Finder (`server_model_finder.rs`).
    dry("model_finder.configure"),
    m("model_finder.validate", Plan),
    m("model_finder.config", Read),
    // How hard and how safely the climb drives: a person's, with a reason.
    m("model_finder.set_ceiling", PersonOnly),
    m("model_finder.set_protection", PersonOnly),
    m("model_finder.arm", Run),
    m("model_finder.start", Run),
    // Going on after an abrupt step, or any other hold.
    m("model_finder.release", PersonOnly),
    // Another survey of an article that was different at the end of its run.
    m("model_finder.survey_again", PersonOnly),
    m("model_finder.stop", Stop),
    m("model_finder.abort", Stop),
    m("model_finder.reset", Prepare),
    m("model_finder.clear", Prepare),
    m("model_finder.status", Read),
    m("model_finder.log", Read),
    m("model_finder.frf", Read),
    m("model_finder.burst", Read),
    m("model_finder.live", Read),
    m("model_finder.frf_matrix", Read),
    // Control laws: a law brought into the controller is a person's choice.
    m("laws.list", Read),
    m("laws.import", PersonOnly),
    m("laws.check", Plan),
    // The simulator's demonstration runs.
    m("sim.profiles", Read),
    // The station's simulated source is a person's choice, as the station is.
    m("sim.start", PersonOnly),
    m("sim.stop", PersonOnly),
    m("sim.state", Read),
    // The verbs MIMO Mixed Mode refuses by name (`mimo_mixed::NOT_BUILT`), classed
    // as their MIMO Random counterparts.
    m("mimo_mixed.adjust", Run),
    m("mimo_mixed.exclude", PersonOnly),
    m("mimo_mixed.identification.save", Prepare),
    m("mimo_mixed.identification.load", Prepare),
    // The seat's hand-off and take-back: a person's verbs.
    person_seat("seat.hand_off"),
    person_seat("seat.take_back"),
    // The installed agent clients, their ceilings and whether each is connected,
    // and the agent listener's address: for the hand-off dialog and the admin page.
    person_read("seat.clients"),
    // Approvals: an agent at level 3 asks; any person connection decides.
    m("seat.request", Run),
    m("seat.answer", Note),
    person_seat("seat.approve"),
    person_seat("seat.decline"),
    person_seat("seat.why"),
    person_seat("seat.setup_ready"),
    // A run's end and folder, for an agent on another computer.
    m("run.outcome", Read),
    // Whether a finished run met its pass conditions: read from its record.
    m("run.judge", Read),
    // An agent's note in a run's log or its folder's: at any level.
    m("run.note", Note),
    // Sequences: loading one queues a series for approval; checking one changes
    // nothing; its series runs under an approval; reading and stopping as any run.
    m("sequence.load", Prepare),
    m("sequence.validate", Plan),
    m("sequence.start", Run),
    m("sequence.status", Read),
    m("sequence.stop", Stop),
    // A test series run by rules: every act that moves it on is a person's. Anybody
    // may read it and ask for a stop.
    m("series.build", PersonOnly),
    m("series.load", PersonOnly),
    m("series.sign", PersonOnly),
    m("series.decline", PersonOnly),
    m("series.unload", PersonOnly),
    m("series.start", PersonOnly),
    m("series.status", Read),
    m("series.stop", Stop),
    m("series.release", PersonOnly),
    m("series.record", Read),
    m("series.read", Read),
    m("series.list", Read),
    // An agent's proposal at a stop is words for the person who decides, so any agent may
    // make one at any level. Accepting it is the person's release.
    m("series.propose", Note),
    m("series.put_aside", PersonOnly),
    // The station's instruments: reading them is observing; a command to one acts
    // on the test, so it is run level (and a person's needs the seat).
    m("instrument.list", Read),
    m("instrument.read", Read),
    m("instrument.action", Run),
    // Station calibration: the plan changes nothing; a run is set up, started and
    // walked by whoever holds the seat. The acknowledgment that calibration is about
    // to start with the drive outputs disconnected from the amplifier, and the
    // acceptance of corrections, are a person's alone. A connection made and a
    // device's limits entered are run level, so an agent can walk a run with a
    // person at the bench.
    m("calibrate.choices", Read),
    m("calibrate.plan", Plan),
    m("calibrate.configure", Prepare),
    m("calibrate.start", Run),
    m("calibrate.acknowledge", PersonOnly),
    m("calibrate.confirm", PersonOnly),
    m("calibrate.limits", Run),
    m("calibrate.review", PersonOnly),
    m("calibrate.stop", Stop),
    m("calibrate.abort", Stop),
    m("calibrate.state", Read),
    m("calibrate.wait", Read),
    m("calibrate.log", Read),
    m("calibrate.clear", Prepare),
    m("calibrate.records", Read),
    m("calibrate.record", Read),
    // Sensor calibration, likewise: the acknowledgment and the acceptance of a
    // sensitivity are a person's alone; a connection, swap or remount confirmed and
    // a measuring step run are run level; an interrupt and an abort are any seat's.
    m("calibrate.sensor.configure", Prepare),
    m("calibrate.sensor.state", Read),
    m("calibrate.sensor.acknowledge", PersonOnly),
    m("calibrate.sensor.confirm", PersonOnly),
    m("calibrate.sensor.run", Run),
    m("calibrate.sensor.interrupt", Stop),
    m("calibrate.sensor.abort", Stop),
    m("calibrate.sensor.review", PersonOnly),
    m("calibrate.sensor.results", Read),
    m("calibrate.sensor.library", Read),
];

/// Calls a person alone may make in one form: the method with this member set
/// (not null) is refused to every agent connection, at every level, whatever the
/// method's class. `laws.check` with `path` imports the law file into the catalog
/// first, as `laws.import` does, in every module's route. `untouched` is a person's
/// word that nobody touched the setup since a model was measured, and
/// `above_spec_confirmed` a person's word that a run is to go above its test spec (a person
/// who approves a request that shows it gives that word for the agent's start), and
/// `override_ack` a person's acceptance of a run past the shaker's ratings.
pub const PERSON_PARAMS: &[(&str, &str)] = &[
    ("random.arm", "above_spec_confirmed"),
    ("sine.arm", "above_spec_confirmed"),
    ("shock.arm", "above_spec_confirmed"),
    ("srs.arm", "above_spec_confirmed"),
    ("random.arm", "override_ack"),
    ("sine.arm", "override_ack"),
    ("shock.arm", "override_ack"),
    ("srs.arm", "override_ack"),
    ("twr.arm", "override_ack"),
    ("mixed.arm", "override_ack"),
    ("mimo_sine.arm", "override_ack"),
    ("mimo_twr.arm", "override_ack"),
    ("laws.check", "path"),
    ("random.model.load", "untouched"),
    ("random.model.preview", "untouched"),
    ("mixed.model.load", "untouched"),
    ("mixed.model.preview", "untouched"),
    ("twr.model.load", "untouched"),
    ("twr.model.preview", "untouched"),
    ("mimo_random.model.load", "untouched"),
    ("mimo_random.model.preview", "untouched"),
];

/// A run-class call that changes the setup at a review hold when it carries the
/// named parameter (not null): going on past warnings with an acknowledgement, or
/// another law. Refused to an agent at every level, `hold_change`.
pub const HOLD_CHANGES: &[(&str, &str)] = &[
    ("mimo_shock.proceed", "acknowledge"),
    ("mimo_sine.proceed", "acknowledge"),
    ("mimo_random.iterate_prediction", "law"),
];

/// Warnings of a setup's answer that are no pre-run check: `drive_channel_present`
/// says a channel table row is a drive output, which every MIMO Random setup has
/// (its validation lists it for each drive); the recorder drops it the same way.
pub const NOT_A_CHECK: &[&str] = &["drive_channel_present"];

/// The module's pre-run checks have warnings: the last setup's answer
/// (`warnings`, `validation.warnings`), or the module's state now (its top-level
/// `warnings`, the feasibility verdict `advisory` or `exceeded`, a feasibility check
/// of severity `warning`, as at arm and at a review hold; a MIMO Random
/// prediction's feasibility verdict `advisory` or `exceeded`; a MIMO Shock review's
/// control not `reachable_ok`, or its `hold`).
pub fn has_warnings(answer: &Value, state: &Value) -> bool {
    let listed = |v: &Value| {
        v.as_array().is_some_and(|a| {
            a.iter().any(|w| {
                !w["reason"]
                    .as_str()
                    .is_some_and(|r| NOT_A_CHECK.contains(&r))
            })
        })
    };
    let f = &state["feasibility"];
    let review = &state["review"];
    listed(&answer["warnings"])
        || listed(&answer["validation"]["warnings"])
        || listed(&answer["check"]["warnings"])
        || listed(&state["warnings"])
        || matches!(f["verdict"].as_str(), Some("advisory" | "exceeded"))
        || f["checks"]
            .as_array()
            .is_some_and(|c| c.iter().any(|c| c["severity"] == "warning"))
        || state["prediction"]["feasibility"]
            .as_array()
            .is_some_and(|v| {
                v.iter()
                    .any(|v| matches!(v["verdict"].as_str(), Some("advisory" | "exceeded")))
            })
        || review["controls"]
            .as_array()
            .is_some_and(|c| c.iter().any(|c| c["reachable_ok"] == false))
        || review["hold"].is_object()
}

/// What warns at `module`'s review hold, read from its state there, one line per
/// finding; empty when nothing does. Each family's hold is read in its own shape
/// (schema/protocol.schema.json), and fails closed: a member missing or of another
/// shape than the schema's is a finding, as is a module without a reading.
pub fn hold_warnings(module: &str, state: &Value) -> Vec<String> {
    let mut out = Vec::new();
    if state["warnings"].as_array().is_some_and(|a| !a.is_empty()) {
        out.push("its state lists warnings".to_owned());
    }
    // A verdict object (`pass`, `advisory`, `exceeded`, `not_evaluated`), or null
    // where the schema allows one.
    let verdict = |out: &mut Vec<String>, what: &str, v: &Value, null_ok: bool| match v {
        Value::Null if null_ok => {}
        Value::Object(_) => match v["verdict"].as_str() {
            Some("pass" | "not_evaluated") => {}
            Some(w @ ("advisory" | "exceeded")) => {
                let m = v["message"].as_str().unwrap_or("");
                out.push(format!("{what} {w}: {m}"));
            }
            _ => out.push(format!("{what} has no verdict that can be read")),
        },
        _ => out.push(format!("{what} cannot be read")),
    };
    let flags =
        |out: &mut Vec<String>, what: &str, list: &Value, member: &str, bad: bool| match list
            .as_array()
        {
            Some(items) => {
                for (k, item) in items.iter().enumerate() {
                    match item[member].as_bool() {
                        Some(b) if b == bad => out.push(format!("{what} {k}: {member} is {b}")),
                        Some(_) => {}
                        None => out.push(format!("{what} {k}: {member} cannot be read")),
                    }
                }
            }
            None => out.push(format!("{what} cannot be read")),
        };
    match module {
        "random" | "sine" | "shock" | "srs" | "mixed" | "twr" => {
            let f = &state["feasibility"];
            verdict(&mut out, "feasibility", f, true);
            match &f["checks"] {
                Value::Null => {}
                Value::Array(c) => {
                    for c in c {
                        match c["severity"].as_str() {
                            Some("warning") => out.push(format!(
                                "pre-run check {} warns: {}",
                                c["code"].as_str().unwrap_or("?"),
                                c["message"].as_str().unwrap_or("")
                            )),
                            Some(_) => {}
                            None => out.push("a pre-run check cannot be read".to_owned()),
                        }
                    }
                }
                _ => out.push("the pre-run checks cannot be read".to_owned()),
            }
            if state["identification"]["passed"] == false {
                out.push("identification did not pass".to_owned());
            }
            // a channel that is dead or predicted past its alarm or an abort at full level
            let found = [&state["review"]["drive"]]
                .into_iter()
                .chain(state["review"]["rows"].as_array().into_iter().flatten());
            for row in found {
                let mark = row["mark"].as_str().unwrap_or("");
                if matches!(mark, "dead" | "abort" | "alarm") {
                    let who = match row["channel"].as_u64() {
                        Some(c) => format!("channel {c}"),
                        None => "the drive".to_owned(),
                    };
                    out.push(format!("the identification review marks {who} {mark}"));
                }
            }
        }
        "mimo_random" => {
            let p = &state["prediction"];
            if !p.is_object() {
                out.push("the prediction cannot be read".to_owned());
            } else {
                if p["drives_pass"] != true {
                    out.push("the predicted drives do not pass".to_owned());
                }
                match p["feasibility"].as_array() {
                    Some(v) => {
                        for (k, v) in v.iter().enumerate() {
                            verdict(&mut out, &format!("feasibility {k}"), v, false);
                        }
                    }
                    None => out.push("the prediction's feasibility cannot be read".to_owned()),
                }
            }
        }
        "mimo_shock" => {
            let r = &state["review"];
            if !r.is_object() {
                out.push("the review cannot be read".to_owned());
            } else {
                flags(&mut out, "control", &r["controls"], "reachable_ok", false);
                match &r["hold"] {
                    Value::Null => {}
                    h => out.push(format!(
                        "hold: {}",
                        h["message"].as_str().unwrap_or("cannot be read")
                    )),
                }
            }
            if state["identification"]["passed"] == false {
                out.push("identification did not pass".to_owned());
            }
        }
        "mimo_sine" => {
            let r = &state["review"];
            if !r.is_object() {
                out.push("the review cannot be read".to_owned());
            } else {
                flags(&mut out, "resonance", &r["resonances"], "flagged", true);
            }
            verdict(&mut out, "feasibility", &state["feasibility"], true);
        }
        "mimo_twr" => {
            let p = &state["prediction"];
            if !p.is_object() {
                out.push("the prediction cannot be read".to_owned());
            } else {
                if p["held"] != false {
                    out.push("the prediction is held".to_owned());
                }
                flags(&mut out, "control", &p["controls"], "held", true);
            }
            if !state["unseen_hold"].is_null() {
                out.push("a hold for an unseen part of the reference".to_owned());
            }
        }
        "mimo_mixed" => {
            let p = &state["prediction"];
            if !p.is_object() {
                out.push("the prediction cannot be read".to_owned());
            } else {
                if p["within"] != true {
                    out.push("the prediction is not within its ceilings".to_owned());
                }
                flags(&mut out, "drive", &p["drives"], "within", false);
                let f = &p["forecast"];
                if !f.is_object() {
                    out.push("the forecast cannot be read".to_owned());
                } else {
                    for k in ["cannot_fit", "refused"] {
                        if !f[k].is_null() {
                            out.push(format!("the forecast's {k} is set"));
                        }
                    }
                }
            }
        }
        m => out.push(format!("{m} has no reading of its review hold")),
    }
    out
}

/// The row for `method`, if the table has one.
pub fn classify(method: &str) -> Option<&'static Method> {
    TABLE.iter().find(|m| m.name == method)
}

/// The table as data: one object per method, for a protocol description.
pub fn table_json() -> Value {
    Value::Array(
        TABLE
            .iter()
            .map(|m| {
                json!({
                    "name": m.name,
                    "class": m.class.name(),
                    "min_level": m.min_level.map(Level::number),
                    "person_only": m.person_only,
                    "dry_run_class": if m.dry_run_plan { Some(Class::Plan.name()) } else { None },
                })
            })
            .collect(),
    )
}

/// A refusal of an agent's call, by its reason.
pub fn refuse(reason: &'static str, message: impl Into<String>, detail: Value) -> MethodError {
    MethodError::named(ErrorCode::Refused, reason, message).with_detail(detail)
}

/// The class a call is taken as: a dry run of a method that honours it is a plan.
pub fn call_class(entry: &Method, params: &Map<String, Value>) -> Class {
    if entry.dry_run_plan && params.get("dry_run") == Some(&Value::Bool(true)) {
        Class::Plan
    } else if entry.name == "seat.request"
        && matches!(
            params.get("kind").and_then(Value::as_str),
            Some("table" | "act")
        )
    {
        // A table for a person to verify, or an act for a person to carry out, starts nothing
        // of the agent's: each is asked for where a table is set, a met stop condition or not.
        Class::Prepare
    } else {
        entry.class
    }
}

/// What the gate knows about the agent's seat when it decides.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Standing<'a> {
    /// The level the agent holds the seat at (already the lowest of the hand-off's,
    /// the site's and the client's own), or `None` while it does not hold it.
    pub level: Option<Level>,
    /// The stop condition that suspended the agent's run-class verbs, if one has.
    pub suspended: Option<&'a str>,
    /// Gate 2 ("Setup is ready") stands.
    pub setup_ready: bool,
    /// A person's approval is in force (a run under one, or one approved and not
    /// used up).
    pub approved: bool,
}

/// A person-only verb's refusal, with how to put it to a person where that can be done.
pub fn person_only_words(method: &str, params: &Map<String, Value>) -> String {
    format!(
        "{method} is a person's decision; an agent client cannot send it.{}",
        crate::proposals::remedy(method, params)
    )
}

/// Decide an agent's call of `method` in class `class` (from [`call_class`]; the
/// amplifier-power class has no method yet and is passed as itself). The refusals
/// that hold at every level come first, so each forbidden call is refused with its
/// own reason whatever the agent's level: a person-only verb, amplifier power, and
/// a change at a hold. Then the seat, then the level, then a stop condition.
pub fn decide(
    method: &str,
    class: Class,
    params: &Map<String, Value>,
    standing: Standing<'_>,
) -> Result<(), MethodError> {
    let level_json = standing.level.map(Level::number);
    match class {
        Class::PersonOnly => {
            return Err(refuse(
                "person_only",
                person_only_words(method, params),
                json!({"method": method, "class": class.name()}),
            ))
        }
        Class::AmplifierPower if !standing.setup_ready => {
            return Err(refuse(
                "amplifier_before_gate_2",
                "An agent may not switch amplifier power before a person has cleared Gate 2 \
                 (Setup is ready).",
                json!({"method": method, "class": class.name()}),
            ));
        }
        _ => {}
    }
    if let Some((_, param)) = PERSON_PARAMS
        .iter()
        .find(|(m, p)| *m == method && params.get(*p).is_some_and(|v| !v.is_null()))
    {
        return Err(refuse(
            "person_only",
            format!(
                "{method} with \"{param}\" is a person's; an agent client cannot send it.{}",
                match *param {
                    "above_spec_confirmed" =>
                        " Ask for the run with seat.request: a person who approves it, its level \
                         above spec shown to them, confirms it for your start.",
                    "override_ack" =>
                        " Going past the shaker's ratings is accepted by a person who takes the \
                         seat and arms the run themselves.",
                    _ => "",
                }
            ),
            json!({"method": method, "param": param}),
        ));
    }
    if let Some((_, param)) = HOLD_CHANGES
        .iter()
        .find(|(m, p)| *m == method && params.get(*p).is_some_and(|v| !v.is_null()))
    {
        return Err(refuse(
            "hold_change",
            format!(
                "{method} with \"{param}\" changes the test at a review hold; only a person \
                 may do that.{}",
                crate::proposals::remedy(method, params)
            ),
            json!({"method": method, "param": param}),
        ));
    }
    if matches!(class, Class::Read | Class::Note | Class::Seat) {
        return Ok(());
    }
    // A person holds the seat while a series runs, so an agent that sees something wrong
    // never does. It may still ask for the stop, which nothing but a person releases.
    if method == "series.stop" {
        return Ok(());
    }
    let Some(level) = standing.level else {
        return Err(refuse(
            "not_controller",
            "This agent client does not hold the seat; a person hands it the seat.",
            json!({"method": method, "class": class.name(), "holder": Value::Null}),
        ));
    };
    if class == Class::Stop {
        return Ok(());
    }
    let need = class.min_level().unwrap_or(Level::Run);
    if level < need {
        return Err(refuse(
            "level_too_low",
            format!(
                "{method} needs the seat at level {} ({}); this agent holds it at level {} ({}).",
                need.number(),
                need.name(),
                level.number(),
                level.name()
            ),
            json!({"method": method, "class": class.name(), "needs": need.number(),
                   "level": level_json}),
        ));
    }
    if matches!(class, Class::Run | Class::AmplifierPower) {
        if let Some(condition) = standing.suspended {
            return Err(refuse(
                "stop_condition",
                format!(
                    "A stop condition of the hand-off was met ({condition}); a person decides \
                     what happens next."
                ),
                json!({"method": method, "condition": condition}),
            ));
        }
    }
    if class == Class::AmplifierPower && !standing.approved {
        return Err(refuse(
            "not_approved",
            "Amplifier power needs a person's approval in force (seat.request, seat.approve).",
            json!({"method": method, "class": class.name()}),
        ));
    }
    Ok(())
}

/// How long a hand-off lasts.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Scope {
    /// Until the run that is live, or the next one, ends: the seat then returns to
    /// the person who handed it off.
    Run,
    /// A series of runs: it ends when the last run of an approved series ends, or
    /// as `until_taken_back` while no series is approved.
    Series,
    /// Until a person takes it back or the agent releases it.
    UntilTakenBack,
}

impl Scope {
    pub fn name(self) -> &'static str {
        match self {
            Scope::Run => "run",
            Scope::Series => "series",
            Scope::UntilTakenBack => "until_taken_back",
        }
    }

    pub fn from_name(s: &str) -> Option<Scope> {
        [Scope::Run, Scope::Series, Scope::UntilTakenBack]
            .into_iter()
            .find(|x| x.name() == s)
    }
}

/// The stop conditions of a hand-off: when one is met, the agent's run-class verbs
/// are suspended and the person is called (`seat.attention`); the run stays as it is.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub struct StopOn {
    /// A warning in what the agent's configure, setup, arm or start returned.
    pub warning: bool,
    /// The run reaching a review hold.
    pub hold: bool,
}

impl StopOn {
    pub const WARNING: &'static str = "warning";
    pub const HOLD: &'static str = "hold";

    pub fn names(self) -> Vec<&'static str> {
        let mut v = Vec::new();
        if self.warning {
            v.push(Self::WARNING);
        }
        if self.hold {
            v.push(Self::HOLD);
        }
        v
    }
}

/// The person who handed the seat off, to whom it returns.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Hander {
    pub conn: crate::session::ConnId,
    pub name: String,
    pub lease: String,
}

/// The seat while an agent client holds it.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct AgentSeat {
    pub client: crate::agent_client::AgentClient,
    /// The level handed off (at most the site's and the client's ceilings then).
    pub level: Level,
    pub scope: Scope,
    pub stop_on: StopOn,
    pub handed_by: Hander,
    /// A run has been live under this hand-off (a run scope ends when it ends):
    /// set at the hand-off when a run is live, and when the agent's start is carried
    /// out.
    pub saw_run: bool,
    /// The module of that run, for the note when the scope ends.
    pub run_module: Option<String>,
    /// The stop condition that has been met, if one has.
    pub suspended: Option<&'static str>,
    /// A walk-away hand-off: a series with no person present, accepted only when
    /// the site allows it and a notification channel's last test succeeded.
    pub walk_away: bool,
}

impl AgentSeat {
    /// The members `session.state` and `session.changed` add while an agent holds
    /// the seat.
    pub fn members(&self) -> Value {
        json!({
            "holder_kind": "agent",
            "level": self.level.number(),
            "scope": self.scope.name(),
            "handed_by": self.handed_by.name,
            "stop_on": self.stop_on.names(),
            "suspended": self.suspended,
            "walk_away": self.walk_away,
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::collections::BTreeSet;

    /// The methods the service names in its method list.
    fn listed() -> Vec<String> {
        crate::server::METHODS
            .replace(" and ", ", ")
            .split(',')
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty())
            .collect()
    }

    /// Every method name a match arm of `Service::call` or `Service::call_plain`
    /// dispatches, read from the source, so an arm added without a table row fails.
    fn dispatched() -> BTreeSet<String> {
        let src = include_str!("server.rs");
        let start = src
            .find("pub async fn call(")
            .expect("call_with is in server.rs");
        let end = src[start..]
            .find("// ---- session")
            .map(|e| start + e)
            .expect("the session section follows the dispatch");
        let mut out = BTreeSet::new();
        for piece in src[start..end].split('"').skip(1).step_by(2) {
            let dotted = piece.contains('.')
                && piece.split('.').all(|p| {
                    !p.is_empty() && p.chars().all(|c| c.is_ascii_lowercase() || c == '_')
                });
            if dotted {
                out.insert(piece.to_owned());
            }
        }
        out
    }

    #[test]
    fn every_served_method_is_in_the_table_once() {
        let mut names = BTreeSet::new();
        for m in TABLE {
            assert!(names.insert(m.name), "{} is in the table twice", m.name);
        }
        let mut missing = Vec::new();
        for name in listed()
            .into_iter()
            .chain(dispatched())
            .chain(
                crate::mimo_mixed::NOT_BUILT
                    .iter()
                    .map(|(m, _)| (*m).to_owned()),
            )
            .chain(crate::server::DRIVE_METHODS.iter().map(|m| (*m).to_owned()))
        {
            if classify(&name).is_none() {
                missing.push(name);
            }
        }
        assert!(
            missing.is_empty(),
            "served but not in the seat table: {missing:?}"
        );
    }

    #[test]
    fn every_table_row_is_served() {
        let served: BTreeSet<String> = listed()
            .into_iter()
            .chain(dispatched())
            .chain(
                crate::mimo_mixed::NOT_BUILT
                    .iter()
                    .map(|(m, _)| (*m).to_owned()),
            )
            .collect();
        for m in TABLE {
            assert!(
                served.contains(m.name),
                "{} is in the table but not served",
                m.name
            );
        }
    }

    #[test]
    fn every_drive_method_needs_the_run_level_or_a_person() {
        for name in crate::server::DRIVE_METHODS {
            let m = classify(name).expect("classified");
            assert!(
                matches!(m.class, Class::Run | Class::PersonOnly),
                "{name} starts or raises a drive but is {:?}",
                m.class
            );
        }
    }

    /// The run-level and person-only methods that start no drive and raise none, each
    /// with why. A method of those classes is here, in [`crate::server::DRIVE_METHODS`],
    /// or refused by name as not built.
    const DRIVES_NOTHING: [(&str, &str); 38] = [
        ("station.select", "names the station; nothing plays"),
        ("channels.apply", "sets the channel table while idle"),
        ("mimo_random.iterate_prediction", "computes at a hold"),
        ("mimo_sine.hold", "holds the sweep where it is"),
        ("mimo_mixed.hold", "holds the tones where they are"),
        ("sine.hold", "holds the sweep where it is"),
        ("mixed.hold", "holds the tones where they are"),
        ("explorer.hold", "ends a sweep; the tone holds"),
        (
            "twr.freeze",
            "stops the law's corrections, or lets them go on",
        ),
        ("recorder.cut", "splits a recording"),
        ("modal_test.select", "chooses a point"),
        ("modal_test.next", "chooses a point"),
        ("modal_test.previous", "chooses a point"),
        ("modal_test.accept", "judges the latest hit"),
        ("modal_test.reject", "judges the latest hit"),
        ("modal_test.undo", "judges the latest hit"),
        ("modal_test.clear_point", "drops a point's hits"),
        ("modal_test.target_from_hit", "reads a hit already taken"),
        (
            "modal_test.sim_hit",
            "a hit on the simulated structure only",
        ),
        ("laws.import", "reads a file"),
        ("sim.stop", "stops"),
        ("station.addresses", "says where to look for modules"),
        ("seat.request", "asks a person"),
        (
            "sequence.start",
            "each run it makes starts by its own module's methods",
        ),
        ("series.build", "writes a series to be read and signed"),
        ("series.load", "reads a series to be signed"),
        (
            "series.sign",
            "each run it lets begin starts by its own module's methods",
        ),
        ("series.decline", "no signature, and nothing goes on"),
        ("series.unload", "puts a series down"),
        (
            "series.start",
            "each run it makes starts by its own module's methods",
        ),
        (
            "series.release",
            "a step it lets go on drives by its own module's methods",
        ),
        ("series.put_aside", "answers a proposal; the stop stays"),
        ("instrument.action", "commands an instrument, not a drive"),
        ("calibrate.limits", "states a device's limits"),
        ("calibrate.review", "judges the corrections proposed"),
        ("calibrate.sensor.review", "judges the sensitivity proposed"),
        ("model_finder.set_ceiling", "a limit of a run not armed yet"),
        (
            "model_finder.set_protection",
            "a protection of a run not armed yet",
        ),
    ];

    /// A run verb left out of the drive list could be called with no approval, and
    /// while the service shuts down. A new one fails here until someone says which it is.
    #[test]
    fn every_run_verb_is_a_drive_method_or_says_why_not() {
        let drives = |n: &str| crate::server::DRIVE_METHODS.contains(&n);
        let excused = |n: &str| DRIVES_NOTHING.iter().any(|(e, _)| *e == n);
        let not_built = |n: &str| crate::mimo_mixed::NOT_BUILT.iter().any(|(b, _)| *b == n);
        let unsaid: Vec<&str> = TABLE
            .iter()
            .filter(|m| matches!(m.class, Class::Run | Class::PersonOnly))
            .map(|m| m.name)
            .filter(|n| !drives(n) && !excused(n) && !not_built(n))
            .collect();
        assert!(
            unsaid.is_empty(),
            "run verbs in neither DRIVE_METHODS nor DRIVES_NOTHING: {unsaid:?}"
        );
        for (name, _) in DRIVES_NOTHING {
            assert!(classify(name).is_some(), "{name} is no longer served");
            assert!(!drives(name), "{name} is on both lists");
        }
    }

    /// The same movement of a sweep is a drive in both sine modules.
    #[test]
    fn a_reversal_is_a_drive_in_both_sine_modules() {
        for name in ["sine.reverse", "mimo_sine.reverse"] {
            assert!(
                crate::server::DRIVE_METHODS.contains(&name),
                "{name} needs an approval and is refused at shutdown"
            );
        }
    }

    /// A check of a stored model plays a burst, and an acknowledgment lets the run go
    /// on to its levels.
    #[test]
    fn a_stored_models_check_and_acknowledgment_are_drive_methods() {
        for name in ["mimo_random.model.check", "mimo_random.model.acknowledge"] {
            assert!(crate::server::DRIVE_METHODS.contains(&name), "{name}");
        }
    }

    #[test]
    fn the_rows_agree_with_their_class() {
        for m in TABLE {
            assert_eq!(m.person_only, m.min_level.is_none(), "{}", m.name);
            // A seat verb's level is its own; a person's read has none.
            if m.class != Class::Seat && !(m.class == Class::Read && m.person_only) {
                assert_eq!(m.min_level, m.class.min_level(), "{}", m.name);
            }
            if m.dry_run_plan {
                assert_eq!(m.class, Class::Prepare, "{}", m.name);
            }
        }
        assert!(
            classify("no.such_method").is_none(),
            "unknown methods are not classed"
        );
    }

    #[test]
    fn the_table_is_data() {
        let t = table_json();
        let rows = t.as_array().unwrap();
        assert_eq!(rows.len(), TABLE.len());
        let claim = rows
            .iter()
            .find(|r| r["name"] == "random.configure")
            .unwrap();
        assert_eq!(claim["class"], "prepare");
        assert_eq!(claim["min_level"], 2);
        assert_eq!(claim["dry_run_class"], "plan");
        let take = rows.iter().find(|r| r["name"] == "seat.take_back").unwrap();
        assert_eq!(take["person_only"], true);
        assert_eq!(take["min_level"], Value::Null);
    }

    fn at(level: Level) -> Standing<'static> {
        Standing {
            level: Some(level),
            suspended: None,
            setup_ready: false,
            approved: false,
        }
    }

    #[test]
    fn each_class_opens_at_its_level() {
        let none = Map::new();
        for level in Level::ALL {
            for class in [Class::Plan, Class::Prepare, Class::Run] {
                let r = decide("x.y", class, &none, at(level));
                let need = class.min_level().unwrap();
                assert_eq!(r.is_ok(), level >= need, "{class:?} at {level:?}");
                if level < need {
                    assert_eq!(r.unwrap_err().reason, Some("level_too_low"));
                }
            }
            for class in [Class::Read, Class::Stop, Class::Seat] {
                assert!(decide("x.y", class, &none, at(level)).is_ok());
            }
        }
    }

    #[test]
    fn the_forbidden_classes_are_refused_at_every_level_with_their_reason() {
        let none = Map::new();
        let mut ack = Map::new();
        ack.insert("acknowledge".into(), json!("go on"));
        for level in Level::ALL {
            let e = decide("amp.on", Class::AmplifierPower, &none, at(level)).unwrap_err();
            assert_eq!(e.reason, Some("amplifier_before_gate_2"), "{level:?}");
            let e =
                decide("mimo_random.override", Class::PersonOnly, &none, at(level)).unwrap_err();
            assert_eq!(e.reason, Some("person_only"), "{level:?}");
            let e = decide("mimo_sine.proceed", Class::Run, &ack, at(level)).unwrap_err();
            assert_eq!(e.reason, Some("hold_change"), "{level:?}");
        }
    }

    #[test]
    fn amplifier_power_waits_for_gate_2_then_needs_level_3_and_an_approval() {
        let none = Map::new();
        let amp = |level, setup_ready, approved| {
            decide(
                "amp.on",
                Class::AmplifierPower,
                &none,
                Standing {
                    level,
                    suspended: None,
                    setup_ready,
                    approved,
                },
            )
            .map_err(|e| e.reason.unwrap())
        };
        for level in Level::ALL {
            // Before Gate 2: refused at every level, approved or not.
            assert_eq!(
                amp(Some(level), false, true),
                Err("amplifier_before_gate_2")
            );
            assert_eq!(
                amp(Some(level), false, false),
                Err("amplifier_before_gate_2")
            );
            // After Gate 2: level 3 and an approval in force.
            let want = match level {
                Level::Run => Ok(()),
                _ => Err("level_too_low"),
            };
            assert_eq!(amp(Some(level), true, true), want, "{level:?}");
        }
        assert_eq!(amp(Some(Level::Run), true, false), Err("not_approved"));
        assert_eq!(amp(None, true, true), Err("not_controller"));
    }

    #[test]
    fn an_agent_without_the_seat_only_reads_and_a_stop_condition_suspends_run_verbs() {
        let none = Map::new();
        let away = Standing {
            level: None,
            suspended: None,
            setup_ready: false,
            approved: false,
        };
        assert!(decide("random.state", Class::Read, &none, away).is_ok());
        let e = decide("random.abort", Class::Stop, &none, away).unwrap_err();
        assert_eq!(e.reason, Some("not_controller"));
        let held = Standing {
            level: Some(Level::Run),
            suspended: Some("hold"),
            setup_ready: false,
            approved: false,
        };
        let e = decide("random.level", Class::Run, &none, held).unwrap_err();
        assert_eq!(e.reason, Some("stop_condition"));
        assert!(decide("random.abort", Class::Stop, &none, held).is_ok());
        assert!(decide("random.configure", Class::Prepare, &none, held).is_ok());
    }

    #[test]
    fn a_dry_run_is_a_plan_only_where_the_method_honours_it() {
        let mut p = Map::new();
        p.insert("dry_run".into(), json!(true));
        assert_eq!(
            call_class(classify("random.configure").unwrap(), &p),
            Class::Plan
        );
        assert_eq!(
            call_class(classify("random.start").unwrap(), &p),
            Class::Run
        );
        p.insert("dry_run".into(), json!("yes"));
        assert_eq!(
            call_class(classify("random.configure").unwrap(), &p),
            Class::Prepare
        );
    }

    #[test]
    fn a_law_import_through_laws_check_and_the_station_are_a_persons() {
        let mut path = Map::new();
        path.insert("path".into(), json!("/tmp/law.wasm"));
        for level in Level::ALL {
            let e = decide("laws.check", Class::Plan, &path, at(level)).unwrap_err();
            assert_eq!(e.reason, Some("person_only"), "{level:?}");
            assert!(
                decide("laws.check", Class::Plan, &Map::new(), at(level)).is_ok()
                    || level < Level::Plan
            );
        }
        assert_eq!(classify("station.select").unwrap().class, Class::PersonOnly);
        for m in ["twr.reference.import", "mimo_twr.reference.import"] {
            assert_eq!(
                classify(m).unwrap().class,
                Class::Prepare,
                "{m} writes a store"
            );
        }
    }

    #[test]
    fn pre_run_warnings_are_read_from_the_setup_and_the_state() {
        let none = Value::Null;
        assert!(!has_warnings(&none, &none));
        assert!(has_warnings(&json!({"warnings": [{"code": "x"}]}), &none));
        assert!(has_warnings(
            &json!({"validation": {"warnings": [1]}}),
            &none
        ));
        assert!(!has_warnings(
            &json!({"warnings": []}),
            &json!({"feasibility": {"verdict": "pass"}})
        ));
        for v in ["advisory", "exceeded"] {
            assert!(
                has_warnings(&none, &json!({"feasibility": {"verdict": v}})),
                "{v}"
            );
        }
        let checks =
            json!({"feasibility": {"verdict": "pass", "checks": [{"severity": "warning"}]}});
        assert!(has_warnings(&none, &checks));
        assert!(!has_warnings(
            &none,
            &json!({"feasibility": {"verdict": "pass", "checks": [{"severity": "info"}]}})
        ));
    }

    #[test]
    fn every_family_hold_is_read_and_fails_closed() {
        let quiet = json!({"feasibility": {"verdict": "pass", "message": "ok",
            "checks": [{"code": "none_apply", "severity": "info", "message": "m", "values": {}}]}});
        assert!(hold_warnings("random", &quiet).is_empty());
        let warned = json!({"feasibility": {"verdict": "pass", "message": "ok",
            "checks": [{"code": "drive_headroom", "severity": "warning", "message": "m", "values": {}}]}});
        assert_eq!(hold_warnings("random", &warned).len(), 1);
        assert_eq!(
            hold_warnings("random", &json!({})).len(),
            0,
            "null is not evaluated"
        );
        assert_eq!(hold_warnings("random", &json!({"feasibility": 3})).len(), 1);
        let reviewed = |drive: &str, row: &str| {
            json!({"review": {"drive": {"mark": drive, "flags": []},
                "rows": [{"channel": 4, "mark": row, "flags": []}]}})
        };
        for calm in ["plain", "ok", "limiting", "check"] {
            assert!(hold_warnings("random", &reviewed("plain", calm)).is_empty());
        }
        for bad in ["dead", "abort", "alarm"] {
            assert_eq!(hold_warnings("random", &reviewed("plain", bad)).len(), 1);
            assert_eq!(hold_warnings("random", &reviewed(bad, bad)).len(), 2);
        }
        assert_eq!(
            hold_warnings("random", &json!({"feasibility": {"verdict": "odd"}})).len(),
            1
        );

        let pred = |verdict: &str, pass: bool| {
            json!({"prediction": {"drives_pass": pass,
            "feasibility": [{"verdict": "pass", "message": ""}, {"verdict": verdict, "message": "m"}]}})
        };
        assert!(hold_warnings("mimo_random", &pred("pass", true)).is_empty());
        assert_eq!(
            hold_warnings("mimo_random", &pred("advisory", true)).len(),
            1
        );
        assert_eq!(hold_warnings("mimo_random", &pred("pass", false)).len(), 1);
        assert_eq!(
            hold_warnings("mimo_random", &json!({"prediction": null})).len(),
            1
        );
        assert!(has_warnings(&json!({}), &pred("exceeded", true)));
        assert!(!has_warnings(&json!({}), &pred("pass", true)));

        let shock = |ok: bool, hold: Value| {
            json!({"identification": {"passed": true},
            "review": {"controls": [{"reachable_ok": true}, {"reachable_ok": ok}], "hold": hold}})
        };
        assert!(hold_warnings("mimo_shock", &shock(true, Value::Null)).is_empty());
        assert_eq!(
            hold_warnings("mimo_shock", &shock(false, Value::Null)).len(),
            1
        );
        let held = json!({"reason": "unreachable_target", "message": "m"});
        assert_eq!(
            hold_warnings("mimo_shock", &shock(true, held.clone())).len(),
            1
        );
        assert!(has_warnings(&json!({}), &shock(false, Value::Null)));
        assert!(has_warnings(&json!({}), &shock(true, held)));
        assert!(!has_warnings(&json!({}), &shock(true, Value::Null)));
        assert_eq!(
            hold_warnings(
                "mimo_shock",
                &json!({"review": {"controls": [{}], "hold": null}})
            )
            .len(),
            1
        );

        let sine = |flag: bool| {
            json!({"feasibility": null,
            "review": {"resonances": [{"flagged": flag}], "acknowledged": null}})
        };
        assert!(hold_warnings("mimo_sine", &sine(false)).is_empty());
        assert_eq!(hold_warnings("mimo_sine", &sine(true)).len(), 1);

        let twr = |held: bool| {
            json!({"unseen_hold": null,
            "prediction": {"held": held, "controls": [{"held": held}]}})
        };
        assert!(hold_warnings("mimo_twr", &twr(false)).is_empty());
        assert_eq!(hold_warnings("mimo_twr", &twr(true)).len(), 2);

        let mixed = |within: bool| {
            json!({"prediction": {"within": within,
            "drives": [{"within": within}], "forecast": {"cannot_fit": null, "refused": null}}})
        };
        assert!(hold_warnings("mimo_mixed", &mixed(true)).is_empty());
        assert_eq!(hold_warnings("mimo_mixed", &mixed(false)).len(), 2);

        assert_eq!(
            hold_warnings("modal", &json!({})).len(),
            1,
            "no reading: a finding"
        );
    }
}
