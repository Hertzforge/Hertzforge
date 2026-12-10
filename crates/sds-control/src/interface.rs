//! The control service's part of the protocol description file,
//! `schema/interface.json`: every method the service serves, with its seat class,
//! the level an agent needs, whether only a person may send it, whether it changes
//! anything, the schema definitions of its params and result where
//! `schema/protocol.schema.json` has them, and the reasons the seat refuses it to
//! an agent client.
//!
//! The file is generated, never edited by hand:
//! `cargo run -p sds-control --example interface` writes the control part from
//! [`crate::seat::TABLE`] and keeps the `analysis` part, which
//! `schema/make_interface.py` writes from the analysis service's operations. A test
//! fails when the committed file differs from what this module generates.

use crate::protocol::{INTERFACE, PROTOCOL};
use crate::seat::{self, Class, Level, Method, Standing, HOLD_CHANGES, TABLE};
use serde_json::{json, Map, Value};
use std::collections::BTreeSet;
use std::path::PathBuf;

/// The file's path in the repository.
pub fn path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/interface.json")
}

/// The protocol schema's path in the repository.
pub fn schema_path() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../../schema/protocol.schema.json")
}

/// The command that writes the control part of the file.
pub const REGENERATE: &str = "cargo run -p sds-control --example interface";

/// Where a method's params and result are named in the schema: its dotted name
/// in camel case, with `Params` or `Result`. MIMO Random's definitions are named
/// `mimo...`, not `mimoRandom...`.
fn def_stem(method: &str) -> String {
    let mut out = String::new();
    for (i, word) in method
        .replacen("mimo_random.", "mimo.", 1)
        .split(['.', '_'])
        .enumerate()
    {
        let mut chars = word.chars();
        if let Some(first) = chars.next() {
            if i == 0 {
                out.push(first);
            } else {
                out.extend(first.to_uppercase());
            }
            out.extend(chars);
        }
    }
    out
}

/// `{"$ref": "protocol.schema.json#/$defs/<name>"}`.
fn def_ref(name: &str) -> Value {
    json!({"$ref": format!("protocol.schema.json#/$defs/{name}")})
}

/// The members of a method's row that name a schema definition.
pub const MEMBERS: [&str; 2] = ["params", "result"];

/// Definitions the naming rule ([`def_stem`]) does not find: (method, member,
/// definitions). With more than one definition the member is one of them.
/// `dry_run_result` is the result of a call with `"dry_run": true`.
pub const NAMED: &[(&str, &str, &[&str])] = &[
    ("session.state", "result", &["sessionState"]),
    ("seat.hand_off", "result", &["sessionState"]),
    ("seat.take_back", "result", &["sessionClaimResult"]),
    ("seat.request", "result", &["seatRequest"]),
    ("seat.approve", "result", &["seatApproved"]),
    ("seat.decline", "result", &["seatDeclined"]),
    ("seat.why", "result", &["seatWhy"]),
    ("seat.answer", "result", &["seatAnswer"]),
    (
        "seat.setup_ready",
        "result",
        &["seatSetupReady", "seatSetupReadyUnchanged"],
    ),
    ("station.list", "result", &["stationList"]),
    ("station.select", "result", &["stationSelected"]),
    ("channels.get", "result", &["channelTable"]),
    (
        "random.configure",
        "dry_run_result",
        &["randomDryRunResult"],
    ),
    ("random.start", "result", &["randomState"]),
    ("random.stop", "result", &["randomState"]),
    ("random.clear", "result", &["randomState"]),
    ("random.state", "result", &["randomState"]),
    ("mimo_random.start", "result", &["mimoStatus"]),
    ("mimo_random.status", "result", &["mimoStatus"]),
    (
        "mimo_random.iterate_prediction",
        "params",
        &["mimoIterateParams"],
    ),
    (
        "mimo_random.iterate_prediction",
        "result",
        &["mimoPredictionResult"],
    ),
    (
        "mimo_random.identification.save",
        "params",
        &["mimoIdentificationParams"],
    ),
    (
        "mimo_random.identification.save",
        "result",
        &["mimoIdentificationResult"],
    ),
    (
        "mimo_random.identification.load",
        "params",
        &["mimoIdentificationParams"],
    ),
    (
        "mimo_random.identification.load",
        "result",
        &["mimoIdentificationResult"],
    ),
    (
        "mimo_random.reference.build_breakpoints",
        "params",
        &["mimoReferenceBuildParams"],
    ),
    (
        "mimo_random.reference.build_breakpoints",
        "result",
        &["mimoReferenceResult"],
    ),
    (
        "mimo_random.reference.build_rigid_body",
        "params",
        &["mimoRigidParams"],
    ),
    (
        "mimo_random.reference.build_rigid_body",
        "result",
        &["mimoRigidResult"],
    ),
    (
        "mimo_random.reference.validate",
        "result",
        &["mimoReferenceResult"],
    ),
    (
        "mimo_random.reference.import",
        "result",
        &["mimoReferenceResult"],
    ),
    // MIMO Mixed's reference verbs are MIMO Random's (`mimo_mixed_reference`).
    (
        "mimo_mixed.reference.build_breakpoints",
        "params",
        &["mimoReferenceBuildParams"],
    ),
    (
        "mimo_mixed.reference.build_breakpoints",
        "result",
        &["mimoReferenceResult"],
    ),
    (
        "mimo_mixed.reference.build_rigid_body",
        "params",
        &["mimoRigidParams"],
    ),
    (
        "mimo_mixed.reference.build_rigid_body",
        "result",
        &["mimoRigidResult"],
    ),
    (
        "mimo_mixed.reference.validate",
        "params",
        &["mimoReferenceValidateParams"],
    ),
    (
        "mimo_mixed.reference.validate",
        "result",
        &["mimoReferenceResult"],
    ),
    (
        "mimo_mixed.reference.import",
        "params",
        &["mimoReferenceImportParams"],
    ),
    (
        "mimo_mixed.reference.import",
        "result",
        &["mimoReferenceResult"],
    ),
    // The same acknowledgement and reason as MIMO Random's override.
    ("mimo_mixed.override", "params", &["mimoOverrideParams"]),
    ("mimo_mixed.state", "result", &["mimoMixedState"]),
    ("mimo_shock.state", "result", &["mimoShockState"]),
    ("mimo_twr.state", "result", &["mimoTwrState"]),
    ("shock.configure", "dry_run_result", &["shockDryRunResult"]),
    ("shock.start", "result", &["shockState"]),
    ("shock.state", "result", &["shockState"]),
    ("srs.configure", "dry_run_result", &["srsDryRunResult"]),
    ("srs.start", "result", &["srsState"]),
    ("srs.state", "result", &["srsState"]),
    ("sine.configure", "dry_run_result", &["sineDryRunResult"]),
    ("sine.jog", "result", &["sineFrequencyResult"]),
    ("sine.goto", "result", &["sineFrequencyResult"]),
    ("sine.clear", "result", &["sineState"]),
    ("sine.state", "result", &["sineState"]),
    ("mixed.clear", "result", &["mixedState"]),
    ("mixed.state", "result", &["mixedState"]),
    ("twr.configure", "dry_run_result", &["twrDryRunResult"]),
    ("twr.start", "result", &["twrState"]),
    ("twr.state", "result", &["twrState"]),
    (
        "explorer.configure",
        "dry_run_result",
        &["explorerDryRunResult"],
    ),
    ("explorer.start", "result", &["explorerState"]),
    ("explorer.state", "result", &["explorerState"]),
    (
        "recorder.configure",
        "dry_run_result",
        &["recorderDryRunResult"],
    ),
    ("recorder.start", "params", &["recorderEmptyParams"]),
    ("recorder.start", "result", &["recorderState"]),
    ("recorder.state", "result", &["recorderState"]),
    // `recorder_verb` refuses any params.
    ("recorder.arm", "params", &["recorderEmptyParams"]),
    ("recorder.disarm", "params", &["recorderEmptyParams"]),
    ("recorder.record", "params", &["recorderEmptyParams"]),
    ("recorder.cut", "params", &["recorderEmptyParams"]),
    // `since_param`.
    ("recorder.recordings", "params", &["recorderListParams"]),
    ("recorder.marks", "params", &["recorderListParams"]),
    ("recorder.log", "params", &["recorderListParams"]),
    (
        "playback.configure",
        "dry_run_result",
        &["playbackDryRunResult"],
    ),
    ("playback.start", "params", &["playbackEmptyParams"]),
    ("playback.state", "result", &["playbackState"]),
    (
        "modal_test.configure",
        "dry_run_result",
        &["modalTestDryRunResult"],
    ),
    ("modal_test.start", "params", &["modalTestEmptyParams"]),
    ("modal_test.state", "result", &["modalTestState"]),
    ("modal_test.end", "result", &["modalTestState"]),
    ("modal_test.abort", "result", &["modalTestState"]),
    // `modal_test_call`: the commands that take no params, and the result of every one.
    ("modal_test.next", "params", &["modalTestEmptyParams"]),
    ("modal_test.previous", "params", &["modalTestEmptyParams"]),
    ("modal_test.arm", "params", &["modalTestEmptyParams"]),
    ("modal_test.disarm", "params", &["modalTestEmptyParams"]),
    ("modal_test.accept", "params", &["modalTestEmptyParams"]),
    ("modal_test.reject", "params", &["modalTestEmptyParams"]),
    ("modal_test.undo", "params", &["modalTestEmptyParams"]),
    (
        "modal_test.clear_point",
        "params",
        &["modalTestEmptyParams"],
    ),
    (
        "modal_test.target_from_hit",
        "params",
        &["modalTestEmptyParams"],
    ),
    (
        "modal_test.drive_start",
        "params",
        &["modalTestEmptyParams"],
    ),
    ("modal_test.drive_stop", "params", &["modalTestEmptyParams"]),
    ("modal_test.select", "result", &["modalTestCallResult"]),
    ("modal_test.next", "result", &["modalTestCallResult"]),
    ("modal_test.previous", "result", &["modalTestCallResult"]),
    ("modal_test.arm", "result", &["modalTestCallResult"]),
    ("modal_test.disarm", "result", &["modalTestCallResult"]),
    ("modal_test.accept", "result", &["modalTestCallResult"]),
    ("modal_test.reject", "result", &["modalTestCallResult"]),
    ("modal_test.undo", "result", &["modalTestCallResult"]),
    ("modal_test.clear_point", "result", &["modalTestCallResult"]),
    (
        "modal_test.target_from_hit",
        "result",
        &["modalTestCallResult"],
    ),
    ("modal_test.drive_start", "result", &["modalTestCallResult"]),
    ("modal_test.drive_stop", "result", &["modalTestCallResult"]),
    ("modal_test.sim_hit", "result", &["modalTestCallResult"]),
    // A mixed check answers with its two roles.
    (
        "laws.check",
        "result",
        &["lawsCheckResult", "mixedLawsCheckResult"],
    ),
];

/// The methods that write files although their class only reads or plans: their
/// row says `"writes_files": true` and `"mutates": true`.
pub const WRITES_FILES: &[&str] = &[
    // The reference is stored in the data folder for the run to read.
    "twr.reference.import",
    "mimo_twr.reference.import",
    // The result of a law file's check is recorded against its hash.
    "laws.check",
];

/// Why a member has no definition: the schema does not define its shape.
const NO_SHAPE: &str = "protocol.schema.json has no definition for it";
/// Why a MIMO Sine member has no definition.
const MIMO_SINE: &str =
    "protocol.schema.json has no MIMO Sine definitions; PROTOCOL.md, \"MIMO Sine\", gives the shapes";

/// The params and results with no definition in the schema: (method, member,
/// reason). A served method's params and result are each on [`NAMED`], found by
/// the naming rule, or here; a test fails on any other.
pub const NO_DEFINITION: &[(&str, &str, &str)] = &[
    ("session.state", "params", NO_SHAPE),
    ("session.release", "params", NO_SHAPE),
    ("station.list", "params", NO_SHAPE),
    ("channels.get", "params", NO_SHAPE),
    ("random.arm", "result", NO_SHAPE),
    ("random.start", "params", NO_SHAPE),
    ("random.proceed", "params", NO_SHAPE),
    ("random.proceed", "result", NO_SHAPE),
    ("random.mode", "result", NO_SHAPE),
    ("random.stop", "params", NO_SHAPE),
    ("random.abort", "params", NO_SHAPE),
    ("random.abort", "result", NO_SHAPE),
    ("random.reset", "params", NO_SHAPE),
    ("random.reset", "result", NO_SHAPE),
    ("random.clear", "params", NO_SHAPE),
    ("random.state", "params", NO_SHAPE),
    ("random.config", "params", NO_SHAPE),
    ("mimo_random.start", "params", NO_SHAPE),
    ("mimo_random.proceed", "params", NO_SHAPE),
    ("mimo_random.proceed", "result", NO_SHAPE),
    ("mimo_random.override", "result", NO_SHAPE),
    ("mimo_random.exclude", "result", NO_SHAPE),
    ("mimo_random.stop", "params", NO_SHAPE),
    ("mimo_random.stop", "result", NO_SHAPE),
    ("mimo_random.abort", "params", NO_SHAPE),
    ("mimo_random.abort", "result", NO_SHAPE),
    ("mimo_random.status", "params", NO_SHAPE),
    ("mimo_random.report", "params", NO_SHAPE),
    ("shock.config", "params", NO_SHAPE),
    ("shock.arm", "result", NO_SHAPE),
    ("shock.start", "params", NO_SHAPE),
    ("shock.proceed", "params", NO_SHAPE),
    ("shock.proceed", "result", NO_SHAPE),
    ("shock.fire", "params", NO_SHAPE),
    ("shock.fire", "result", NO_SHAPE),
    ("shock.train", "result", NO_SHAPE),
    ("shock.burst", "params", NO_SHAPE),
    ("shock.burst", "result", NO_SHAPE),
    ("shock.stop", "params", NO_SHAPE),
    ("shock.stop", "result", NO_SHAPE),
    ("shock.abort", "params", NO_SHAPE),
    ("shock.abort", "result", NO_SHAPE),
    ("shock.reset", "params", NO_SHAPE),
    ("shock.reset", "result", NO_SHAPE),
    ("shock.clear", "params", NO_SHAPE),
    ("shock.clear", "result", NO_SHAPE),
    ("shock.state", "params", NO_SHAPE),
    ("shock.log", "params", NO_SHAPE),
    ("shock.log", "result", NO_SHAPE),
    ("srs.config", "params", NO_SHAPE),
    ("srs.arm", "result", NO_SHAPE),
    ("srs.start", "params", NO_SHAPE),
    ("srs.proceed", "params", NO_SHAPE),
    ("srs.proceed", "result", NO_SHAPE),
    ("srs.fire", "params", NO_SHAPE),
    ("srs.fire", "result", NO_SHAPE),
    ("srs.level", "result", NO_SHAPE),
    ("srs.stop", "params", NO_SHAPE),
    ("srs.stop", "result", NO_SHAPE),
    ("srs.abort", "params", NO_SHAPE),
    ("srs.abort", "result", NO_SHAPE),
    ("srs.reset", "params", NO_SHAPE),
    ("srs.reset", "result", NO_SHAPE),
    ("srs.clear", "params", NO_SHAPE),
    ("srs.clear", "result", NO_SHAPE),
    ("srs.state", "params", NO_SHAPE),
    ("srs.log", "params", NO_SHAPE),
    ("srs.log", "result", NO_SHAPE),
    ("srs.pulses", "params", NO_SHAPE),
    ("srs.pulse", "params", NO_SHAPE),
    ("mimo_shock.config", "params", NO_SHAPE),
    ("mimo_shock.config", "result", NO_SHAPE),
    ("mimo_shock.arm", "params", NO_SHAPE),
    ("mimo_shock.arm", "result", NO_SHAPE),
    ("mimo_shock.start", "params", NO_SHAPE),
    ("mimo_shock.start", "result", NO_SHAPE),
    ("mimo_shock.proceed", "result", NO_SHAPE),
    ("mimo_shock.fire", "params", NO_SHAPE),
    ("mimo_shock.fire", "result", NO_SHAPE),
    ("mimo_shock.stop", "params", NO_SHAPE),
    ("mimo_shock.stop", "result", NO_SHAPE),
    ("mimo_shock.abort", "params", NO_SHAPE),
    ("mimo_shock.abort", "result", NO_SHAPE),
    ("mimo_shock.reset", "params", NO_SHAPE),
    ("mimo_shock.reset", "result", NO_SHAPE),
    ("mimo_shock.clear", "params", NO_SHAPE),
    ("mimo_shock.clear", "result", NO_SHAPE),
    ("mimo_shock.state", "params", NO_SHAPE),
    ("mimo_shock.log", "params", NO_SHAPE),
    ("mimo_shock.log", "result", NO_SHAPE),
    ("mimo_shock.pulses", "params", NO_SHAPE),
    ("mimo_shock.pulses", "result", NO_SHAPE),
    ("mimo_shock.pulse", "params", NO_SHAPE),
    ("mimo_shock.pulse", "result", NO_SHAPE),
    ("mimo_sine.configure", "params", MIMO_SINE),
    ("mimo_sine.configure", "result", MIMO_SINE),
    ("mimo_sine.config", "params", MIMO_SINE),
    ("mimo_sine.config", "result", MIMO_SINE),
    ("mimo_sine.arm", "params", MIMO_SINE),
    ("mimo_sine.arm", "result", MIMO_SINE),
    ("mimo_sine.start", "params", MIMO_SINE),
    ("mimo_sine.start", "result", MIMO_SINE),
    ("mimo_sine.proceed", "params", MIMO_SINE),
    ("mimo_sine.proceed", "result", MIMO_SINE),
    ("mimo_sine.level", "params", MIMO_SINE),
    ("mimo_sine.level", "result", MIMO_SINE),
    ("mimo_sine.mode", "params", MIMO_SINE),
    ("mimo_sine.mode", "result", MIMO_SINE),
    ("mimo_sine.hold", "params", MIMO_SINE),
    ("mimo_sine.hold", "result", MIMO_SINE),
    ("mimo_sine.resume", "params", MIMO_SINE),
    ("mimo_sine.resume", "result", MIMO_SINE),
    ("mimo_sine.reverse", "params", MIMO_SINE),
    ("mimo_sine.reverse", "result", MIMO_SINE),
    ("mimo_sine.jog", "params", MIMO_SINE),
    ("mimo_sine.jog", "result", MIMO_SINE),
    ("mimo_sine.goto", "params", MIMO_SINE),
    ("mimo_sine.goto", "result", MIMO_SINE),
    ("mimo_sine.stop", "params", MIMO_SINE),
    ("mimo_sine.stop", "result", MIMO_SINE),
    ("mimo_sine.abort", "params", MIMO_SINE),
    ("mimo_sine.abort", "result", MIMO_SINE),
    ("mimo_sine.reset", "params", MIMO_SINE),
    ("mimo_sine.reset", "result", MIMO_SINE),
    ("mimo_sine.clear", "params", MIMO_SINE),
    ("mimo_sine.clear", "result", MIMO_SINE),
    ("mimo_sine.state", "params", MIMO_SINE),
    ("mimo_sine.state", "result", MIMO_SINE),
    ("mimo_sine.log", "params", MIMO_SINE),
    ("mimo_sine.log", "result", MIMO_SINE),
    ("mimo_sine.report", "params", MIMO_SINE),
    ("mimo_sine.report", "result", MIMO_SINE),
    ("mimo_sine.subscribe", "params", MIMO_SINE),
    ("mimo_sine.subscribe", "result", MIMO_SINE),
    ("mimo_twr.configure", "result", NO_SHAPE),
    ("mimo_twr.config", "params", NO_SHAPE),
    ("mimo_twr.config", "result", NO_SHAPE),
    ("mimo_twr.reference.import", "params", NO_SHAPE),
    ("mimo_twr.reference.import", "result", NO_SHAPE),
    ("mimo_twr.arm", "params", NO_SHAPE),
    ("mimo_twr.arm", "result", NO_SHAPE),
    ("mimo_twr.start", "params", NO_SHAPE),
    ("mimo_twr.start", "result", NO_SHAPE),
    ("mimo_twr.resolve_hold", "params", NO_SHAPE),
    ("mimo_twr.resolve_hold", "result", NO_SHAPE),
    ("mimo_twr.proceed", "params", NO_SHAPE),
    ("mimo_twr.proceed", "result", NO_SHAPE),
    ("mimo_twr.iterate", "params", NO_SHAPE),
    ("mimo_twr.iterate", "result", NO_SHAPE),
    ("mimo_twr.play", "params", NO_SHAPE),
    ("mimo_twr.play", "result", NO_SHAPE),
    ("mimo_twr.stop", "params", NO_SHAPE),
    ("mimo_twr.stop", "result", NO_SHAPE),
    ("mimo_twr.abort", "params", NO_SHAPE),
    ("mimo_twr.abort", "result", NO_SHAPE),
    ("mimo_twr.reset", "params", NO_SHAPE),
    ("mimo_twr.reset", "result", NO_SHAPE),
    ("mimo_twr.clear", "params", NO_SHAPE),
    ("mimo_twr.clear", "result", NO_SHAPE),
    ("mimo_twr.state", "params", NO_SHAPE),
    ("mimo_twr.log", "params", NO_SHAPE),
    ("mimo_twr.log", "result", NO_SHAPE),
    ("mimo_twr.plays", "params", NO_SHAPE),
    ("mimo_twr.plays", "result", NO_SHAPE),
    ("mimo_twr.record", "params", NO_SHAPE),
    ("mimo_twr.record", "result", NO_SHAPE),
    ("mimo_twr.report", "params", NO_SHAPE),
    ("mimo_twr.report", "result", NO_SHAPE),
    ("mimo_mixed.config", "params", NO_SHAPE),
    ("mimo_mixed.config", "result", NO_SHAPE),
    ("mimo_mixed.arm", "params", NO_SHAPE),
    ("mimo_mixed.arm", "result", NO_SHAPE),
    ("mimo_mixed.start", "params", NO_SHAPE),
    ("mimo_mixed.start", "result", NO_SHAPE),
    ("mimo_mixed.proceed", "params", NO_SHAPE),
    ("mimo_mixed.proceed", "result", NO_SHAPE),
    ("mimo_mixed.override", "result", NO_SHAPE),
    ("mimo_mixed.level", "result", NO_SHAPE),
    ("mimo_mixed.hold", "params", NO_SHAPE),
    ("mimo_mixed.hold", "result", NO_SHAPE),
    ("mimo_mixed.resume", "params", NO_SHAPE),
    ("mimo_mixed.resume", "result", NO_SHAPE),
    ("mimo_mixed.part", "result", NO_SHAPE),
    ("mimo_mixed.stop", "params", NO_SHAPE),
    ("mimo_mixed.stop", "result", NO_SHAPE),
    ("mimo_mixed.abort", "params", NO_SHAPE),
    ("mimo_mixed.abort", "result", NO_SHAPE),
    ("mimo_mixed.reset", "params", NO_SHAPE),
    ("mimo_mixed.reset", "result", NO_SHAPE),
    ("mimo_mixed.clear", "params", NO_SHAPE),
    ("mimo_mixed.clear", "result", NO_SHAPE),
    ("mimo_mixed.state", "params", NO_SHAPE),
    ("mimo_mixed.log", "params", NO_SHAPE),
    ("mimo_mixed.log", "result", NO_SHAPE),
    ("sine.config", "params", NO_SHAPE),
    ("sine.arm", "result", NO_SHAPE),
    ("sine.start", "params", NO_SHAPE),
    ("sine.start", "result", NO_SHAPE),
    ("sine.proceed", "params", NO_SHAPE),
    ("sine.proceed", "result", NO_SHAPE),
    ("sine.level", "result", NO_SHAPE),
    ("sine.mode", "result", NO_SHAPE),
    ("sine.hold", "params", NO_SHAPE),
    ("sine.hold", "result", NO_SHAPE),
    ("sine.resume", "params", NO_SHAPE),
    ("sine.resume", "result", NO_SHAPE),
    ("sine.reverse", "params", NO_SHAPE),
    ("sine.reverse", "result", NO_SHAPE),
    ("sine.stop", "params", NO_SHAPE),
    ("sine.stop", "result", NO_SHAPE),
    ("sine.abort", "params", NO_SHAPE),
    ("sine.abort", "result", NO_SHAPE),
    ("sine.reset", "params", NO_SHAPE),
    ("sine.reset", "result", NO_SHAPE),
    ("sine.clear", "params", NO_SHAPE),
    ("sine.state", "params", NO_SHAPE),
    ("sine.log", "params", NO_SHAPE),
    ("sine.log", "result", NO_SHAPE),
    ("mixed.config", "params", NO_SHAPE),
    ("mixed.config", "result", NO_SHAPE),
    ("mixed.arm", "params", NO_SHAPE),
    ("mixed.arm", "result", NO_SHAPE),
    ("mixed.start", "params", NO_SHAPE),
    ("mixed.start", "result", NO_SHAPE),
    ("mixed.proceed", "params", NO_SHAPE),
    ("mixed.proceed", "result", NO_SHAPE),
    ("mixed.level", "result", NO_SHAPE),
    ("mixed.mode", "params", NO_SHAPE),
    ("mixed.mode", "result", NO_SHAPE),
    ("mixed.hold", "params", NO_SHAPE),
    ("mixed.hold", "result", NO_SHAPE),
    ("mixed.resume", "params", NO_SHAPE),
    ("mixed.resume", "result", NO_SHAPE),
    ("mixed.part", "result", NO_SHAPE),
    ("mixed.adjust", "result", NO_SHAPE),
    ("mixed.stop", "params", NO_SHAPE),
    ("mixed.stop", "result", NO_SHAPE),
    ("mixed.abort", "params", NO_SHAPE),
    ("mixed.abort", "result", NO_SHAPE),
    ("mixed.reset", "params", NO_SHAPE),
    ("mixed.reset", "result", NO_SHAPE),
    ("mixed.clear", "params", NO_SHAPE),
    ("mixed.state", "params", NO_SHAPE),
    ("mixed.log", "params", NO_SHAPE),
    ("mixed.log", "result", NO_SHAPE),
    ("twr.config", "params", NO_SHAPE),
    ("twr.arm", "result", NO_SHAPE),
    ("twr.start", "params", NO_SHAPE),
    ("twr.proceed", "params", NO_SHAPE),
    ("twr.proceed", "result", NO_SHAPE),
    ("twr.iterate", "params", NO_SHAPE),
    ("twr.iterate", "result", NO_SHAPE),
    ("twr.play", "params", NO_SHAPE),
    ("twr.play", "result", NO_SHAPE),
    ("twr.stop", "params", NO_SHAPE),
    ("twr.stop", "result", NO_SHAPE),
    ("twr.abort", "params", NO_SHAPE),
    ("twr.abort", "result", NO_SHAPE),
    ("twr.reset", "params", NO_SHAPE),
    ("twr.reset", "result", NO_SHAPE),
    ("twr.clear", "params", NO_SHAPE),
    ("twr.clear", "result", NO_SHAPE),
    ("twr.state", "params", NO_SHAPE),
    ("twr.log", "params", NO_SHAPE),
    ("twr.log", "result", NO_SHAPE),
    ("explorer.config", "params", NO_SHAPE),
    ("explorer.hold", "params", NO_SHAPE),
    ("explorer.stop", "params", NO_SHAPE),
    ("explorer.stop", "result", NO_SHAPE),
    ("explorer.abort", "params", NO_SHAPE),
    ("explorer.abort", "result", NO_SHAPE),
    ("explorer.survey.clear", "params", NO_SHAPE),
    ("explorer.reset", "params", NO_SHAPE),
    ("explorer.reset", "result", NO_SHAPE),
    ("explorer.clear", "params", NO_SHAPE),
    ("explorer.clear", "result", NO_SHAPE),
    ("explorer.state", "params", NO_SHAPE),
    ("explorer.log", "params", NO_SHAPE),
    ("explorer.log", "result", NO_SHAPE),
    ("recorder.config", "params", NO_SHAPE),
    ("recorder.disarm", "result", NO_SHAPE),
    ("recorder.stop", "params", NO_SHAPE),
    ("recorder.stop", "result", NO_SHAPE),
    ("recorder.abort", "params", NO_SHAPE),
    ("recorder.abort", "result", NO_SHAPE),
    ("recorder.reset", "params", NO_SHAPE),
    ("recorder.reset", "result", NO_SHAPE),
    ("recorder.clear", "params", NO_SHAPE),
    ("recorder.clear", "result", NO_SHAPE),
    ("recorder.state", "params", NO_SHAPE),
    ("recorder.log", "result", NO_SHAPE),
    ("playback.config", "params", NO_SHAPE),
    ("playback.start", "result", NO_SHAPE),
    ("playback.stop", "params", NO_SHAPE),
    ("playback.stop", "result", NO_SHAPE),
    ("playback.abort", "params", NO_SHAPE),
    ("playback.abort", "result", NO_SHAPE),
    ("playback.reset", "params", NO_SHAPE),
    ("playback.reset", "result", NO_SHAPE),
    ("playback.clear", "params", NO_SHAPE),
    ("playback.clear", "result", NO_SHAPE),
    ("playback.state", "params", NO_SHAPE),
    ("modal_test.config", "params", NO_SHAPE),
    ("modal_test.start", "result", NO_SHAPE),
    ("modal_test.end", "params", NO_SHAPE),
    ("modal_test.abort", "params", NO_SHAPE),
    ("modal_test.reset", "params", NO_SHAPE),
    ("modal_test.reset", "result", NO_SHAPE),
    ("modal_test.clear", "params", NO_SHAPE),
    ("modal_test.clear", "result", NO_SHAPE),
    ("modal_test.state", "params", NO_SHAPE),
    ("sim.profiles", "params", NO_SHAPE),
    ("sim.profiles", "result", NO_SHAPE),
    ("sim.start", "params", NO_SHAPE),
    ("sim.start", "result", NO_SHAPE),
    ("sim.stop", "params", NO_SHAPE),
    ("sim.stop", "result", NO_SHAPE),
    ("sim.state", "params", NO_SHAPE),
    ("sim.state", "result", NO_SHAPE),
    ("mimo_mixed.adjust", "params", NO_SHAPE),
    ("mimo_mixed.adjust", "result", NO_SHAPE),
    ("mimo_mixed.exclude", "params", NO_SHAPE),
    ("mimo_mixed.exclude", "result", NO_SHAPE),
    ("mimo_mixed.identification.save", "params", NO_SHAPE),
    ("mimo_mixed.identification.save", "result", NO_SHAPE),
    ("mimo_mixed.identification.load", "params", NO_SHAPE),
    ("mimo_mixed.identification.load", "result", NO_SHAPE),
];

/// How a method's params or result is described.
#[derive(Debug, Clone, PartialEq)]
pub enum Described {
    /// One or more schema definitions.
    Refs(Vec<String>),
    /// On [`NO_DEFINITION`], with its reason.
    None(&'static str),
    /// Neither: a test fails.
    Missing,
}

/// Which definitions describe `method`'s `member`: [`NAMED`], then the naming
/// rule, then [`NO_DEFINITION`].
pub fn described(method: &str, member: &str, defs: &Map<String, Value>) -> Described {
    let named: Vec<String> = NAMED
        .iter()
        .filter(|(m, k, _)| *m == method && *k == member)
        .flat_map(|(_, _, d)| d.iter().map(|s| (*s).to_owned()))
        .collect();
    if !named.is_empty() {
        return Described::Refs(named);
    }
    let suffix = match member {
        "params" => Some("Params"),
        "result" => Some("Result"),
        _ => None,
    };
    if let Some(suffix) = suffix {
        let name = format!("{}{suffix}", def_stem(method));
        if defs.contains_key(&name) {
            return Described::Refs(vec![name]);
        }
    }
    match NO_DEFINITION
        .iter()
        .find(|(m, k, _)| *m == method && *k == member)
    {
        Some((_, _, why)) => Described::None(why),
        None => Described::Missing,
    }
}

/// Whether a call changes anything: everything but reads and plan checks, and the
/// methods on [`WRITES_FILES`]. A method with a dry run changes nothing when
/// called with `"dry_run": true`.
fn mutates(entry: &Method) -> bool {
    !matches!(entry.class, Class::Read | Class::Plan) || WRITES_FILES.contains(&entry.name)
}

/// The reasons the seat refuses `entry` to an agent client, found by asking
/// [`seat::decide`] at every standing (no seat, each level, a stop condition met,
/// Gate 2 cleared or not, an approval in force or not)
/// with the params that change its class or the test at a hold.
pub fn agent_refusals(entry: &Method) -> Vec<&'static str> {
    let mut found = BTreeSet::new();
    if entry.person_only {
        found.insert("person_only");
    }
    let mut probes = vec![Map::new()];
    if entry.dry_run_plan {
        let mut p = Map::new();
        p.insert("dry_run".into(), Value::Bool(true));
        probes.push(p);
    }
    for (_, param) in HOLD_CHANGES.iter().filter(|(m, _)| *m == entry.name) {
        let mut p = Map::new();
        p.insert((*param).into(), Value::Bool(true));
        probes.push(p);
    }
    let levels = std::iter::once(None).chain(Level::ALL.into_iter().map(Some));
    for level in levels {
        for suspended in [None, Some("probe")] {
            for (setup_ready, approved) in [(false, false), (true, false), (true, true)] {
                let standing = Standing {
                    level,
                    suspended,
                    setup_ready,
                    approved,
                };
                for params in &probes {
                    let class = seat::call_class(entry, params);
                    if let Err(e) = seat::decide(entry.name, class, params, standing) {
                        if let Some(reason) = e.reason {
                            found.insert(reason);
                        }
                    }
                }
            }
        }
    }
    found.into_iter().collect()
}

/// One method's row.
fn method_json(entry: &Method, defs: &Map<String, Value>) -> Value {
    let mut row = Map::new();
    row.insert("name".into(), json!(entry.name));
    row.insert("class".into(), json!(entry.class.name()));
    row.insert(
        "min_level".into(),
        json!(entry.min_level.map(Level::number)),
    );
    row.insert("person_only".into(), json!(entry.person_only));
    row.insert("mutates".into(), json!(mutates(entry)));
    if WRITES_FILES.contains(&entry.name) {
        row.insert("writes_files".into(), json!(true));
    }
    if entry.dry_run_plan {
        row.insert("dry_run_class".into(), json!(Class::Plan.name()));
    }
    let mut none = Map::new();
    for member in MEMBERS.into_iter().chain(["dry_run_result"]) {
        match described(entry.name, member, defs) {
            Described::Refs(r) if r.len() == 1 => {
                row.insert(member.into(), def_ref(&r[0]));
            }
            Described::Refs(r) => {
                let refs: Vec<Value> = r.iter().map(|d| def_ref(d)).collect();
                row.insert(member.into(), json!({"oneOf": refs}));
            }
            Described::None(why) => {
                none.insert(member.into(), json!(why));
            }
            Described::Missing => {}
        }
    }
    if !none.is_empty() {
        row.insert("no_definition".into(), Value::Object(none));
    }
    row.insert("agent_refusals".into(), json!(agent_refusals(entry)));
    Value::Object(row)
}

/// The file's members other than `analysis`, generated from the seat's table and
/// the protocol schema `schema` (the parsed `protocol.schema.json`).
pub fn control_part(schema: &Value) -> Map<String, Value> {
    let empty = Map::new();
    let defs = schema["$defs"].as_object().unwrap_or(&empty);
    let levels: Vec<Value> = Level::ALL
        .iter()
        .map(|l| json!({"level": l.number(), "name": l.name()}))
        .collect();
    let classes: Vec<Value> = Class::ALL
        .iter()
        .map(|c| json!({"class": c.name(), "min_level": c.min_level().map(Level::number)}))
        .collect();
    let mut out = Map::new();
    out.insert(
        "about".into(),
        json!(
            "The sds/1 protocol's methods, generated from the services' code; do not edit. \
             The control part: cargo run -p sds-control --example interface. The analysis \
             part: python schema/make_interface.py. Shapes are in protocol.schema.json."
        ),
    );
    out.insert("interface".into(), json!(INTERFACE));
    out.insert("protocol".into(), json!(PROTOCOL));
    out.insert(
        "control".into(),
        json!({
            "levels": levels,
            "classes": classes,
            "methods": TABLE.iter().map(|m| method_json(m, defs)).collect::<Vec<_>>(),
        }),
    );
    out
}

/// The whole file: the generated control part, with `analysis` kept from
/// `existing` (the file as it is) when it has one.
pub fn file(schema: &Value, existing: Option<&Value>) -> Value {
    let mut out = control_part(schema);
    if let Some(analysis) = existing.and_then(|e| e.get("analysis")) {
        out.insert("analysis".into(), analysis.clone());
    }
    Value::Object(out)
}

/// The file's text: pretty JSON with a final newline.
pub fn text(file: &Value) -> String {
    let mut s = serde_json::to_string_pretty(file).expect("JSON serializes");
    s.push('\n');
    s
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn definition_names_follow_the_schema() {
        assert_eq!(def_stem("random.configure"), "randomConfigure");
        assert_eq!(def_stem("mimo_random.setup"), "mimoSetup");
        assert_eq!(def_stem("mimo_shock.configure"), "mimoShockConfigure");
        assert_eq!(
            def_stem("mimo_random.reference.build_rigid_body"),
            "mimoReferenceBuildRigidBody"
        );
        assert_eq!(def_stem("srs.target.import"), "srsTargetImport");
    }

    #[test]
    fn every_listed_method_is_described() {
        let schema = json!({"$defs": {}});
        let part = control_part(&schema);
        let described: BTreeSet<&str> = part["control"]["methods"]
            .as_array()
            .unwrap()
            .iter()
            .map(|m| m["name"].as_str().unwrap())
            .collect();
        let missing: Vec<String> = crate::server::METHODS
            .replace(" and ", ", ")
            .split(',')
            .map(|s| s.trim().to_owned())
            .filter(|s| !s.is_empty() && !described.contains(s.as_str()))
            .collect();
        assert!(
            missing.is_empty(),
            "served (server::METHODS) but not in the description: {missing:?}"
        );
        for m in crate::server::DRIVE_METHODS {
            assert!(described.contains(m), "{m} drives but is not described");
        }
    }

    fn defs() -> Map<String, Value> {
        let text = std::fs::read_to_string(schema_path()).unwrap();
        let schema: Value = serde_json::from_str(&text).unwrap();
        schema["$defs"].as_object().unwrap().clone()
    }

    #[test]
    fn every_params_and_result_is_described_or_has_a_reason() {
        let defs = defs();
        let mut missing = Vec::new();
        for m in TABLE {
            for member in MEMBERS {
                if described(m.name, member, &defs) == Described::Missing {
                    missing.push(format!("{} {member}", m.name));
                }
            }
        }
        assert!(
            missing.is_empty(),
            "neither a schema definition (NAMED or by name) nor on NO_DEFINITION: {missing:?}"
        );
    }

    /// The no-definition list may only shrink: a new method needs its schema definitions, and an
    /// entry here must also be in `schema/no_definition_baseline.txt`, the list as it stood when
    /// the description was introduced.
    #[test]
    fn no_new_method_lands_without_its_definition() {
        let baseline = include_str!("../../../schema/no_definition_baseline.txt");
        let baseline: BTreeSet<&str> = baseline
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .collect();
        let now: BTreeSet<String> = NO_DEFINITION
            .iter()
            .map(|(m, k, _)| format!("{m} {k}"))
            .collect();
        let added: Vec<&String> = now
            .iter()
            .filter(|e| !baseline.contains(e.as_str()))
            .collect();
        assert!(
            added.is_empty(),
            "define these in schema/protocol.schema.json instead of listing them under \
             NO_DEFINITION (the list may only shrink): {added:?}"
        );
        let stale: Vec<&&str> = baseline.iter().filter(|e| !now.contains(**e)).collect();
        assert!(
            stale.is_empty(),
            "defined now; remove these lines from schema/no_definition_baseline.txt: {stale:?}"
        );
    }

    #[test]
    fn the_lists_name_served_methods_and_real_definitions() {
        let defs = defs();
        let served = |m: &str| seat::classify(m).is_some();
        for (m, k, d) in NAMED {
            assert!(served(m), "NAMED: {m} is not served");
            assert!(
                ["params", "result", "dry_run_result"].contains(k),
                "NAMED: {m} {k}"
            );
            for name in *d {
                assert!(
                    defs.contains_key(*name),
                    "NAMED: {m} {k}: no definition {name}"
                );
            }
        }
        let mut seen = BTreeSet::new();
        for (m, k, _) in NO_DEFINITION {
            assert!(served(m), "NO_DEFINITION: {m} is not served");
            assert!(MEMBERS.contains(k), "NO_DEFINITION: {m} {k}");
            assert!(seen.insert((*m, *k)), "NO_DEFINITION: {m} {k} twice");
            // An entry the schema has since gained a definition for is stale.
            assert!(
                !matches!(described(m, k, &defs), Described::Refs(_)),
                "NO_DEFINITION: {m} {k} has a definition now; remove the entry"
            );
        }
        for m in WRITES_FILES {
            assert!(served(m), "WRITES_FILES: {m} is not served");
        }
    }

    #[test]
    fn a_method_that_writes_files_mutates_whatever_its_class() {
        for name in [
            "twr.reference.import",
            "mimo_twr.reference.import",
            "laws.check",
        ] {
            let entry = seat::classify(name).unwrap();
            assert!(mutates(entry), "{name} writes files");
        }
        assert!(!mutates(seat::classify("random.state").unwrap()));
        assert!(!mutates(seat::classify("mimo_random.validate").unwrap()));
    }

    #[test]
    fn refusals_come_from_the_seat() {
        let refusals = |name: &str| agent_refusals(seat::classify(name).unwrap());
        assert_eq!(refusals("random.state"), Vec::<&str>::new());
        assert_eq!(refusals("random.abort"), vec!["not_controller"]);
        assert_eq!(
            refusals("random.configure"),
            vec!["level_too_low", "not_controller"]
        );
        assert_eq!(
            refusals("random.start"),
            vec!["level_too_low", "not_controller", "stop_condition"]
        );
        assert!(refusals("mimo_random.iterate_prediction").contains(&"hold_change"));
        assert_eq!(refusals("laws.import"), vec!["person_only"]);
    }
}
