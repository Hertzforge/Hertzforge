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
    ("seat.clients", "params", &["ignoredParams"]),
    ("seat.request", "result", &["seatRequest"]),
    ("seat.approve", "result", &["seatApproved"]),
    ("seat.decline", "result", &["seatDeclined"]),
    ("seat.why", "result", &["seatWhy"]),
    ("seat.answer", "result", &["seatAnswer"]),
    ("series.load", "result", &["seriesStatus"]),
    ("series.sign", "result", &["seriesStatus"]),
    ("series.decline", "result", &["seriesStatus"]),
    ("series.unload", "result", &["seriesStatus"]),
    ("series.start", "params", &["ignoredParams"]),
    ("series.start", "result", &["seriesStatus"]),
    ("series.status", "params", &["ignoredParams"]),
    ("series.status", "result", &["seriesStatus"]),
    ("series.stop", "params", &["ignoredParams"]),
    ("series.stop", "result", &["seriesStatus"]),
    ("series.release", "result", &["seriesStatus"]),
    ("series.propose", "result", &["seriesStatus"]),
    ("series.put_aside", "result", &["seriesStatus"]),
    ("sequence.start", "params", &["ignoredParams"]),
    ("sequence.start", "result", &["sequenceStatus"]),
    ("sequence.status", "params", &["ignoredParams"]),
    ("sequence.status", "result", &["sequenceStatus"]),
    ("sequence.stop", "params", &["ignoredParams"]),
    ("sequence.stop", "result", &["sequenceStatus"]),
    ("instrument.list", "params", &["ignoredParams"]),
    ("calibrate.choices", "params", &["ignoredParams"]),
    ("calibrate.configure", "result", &["calibrateState"]),
    ("calibrate.start", "params", &["ignoredParams"]),
    ("calibrate.start", "result", &["calibrateState"]),
    ("calibrate.acknowledge", "result", &["calibrateState"]),
    ("calibrate.confirm", "params", &["ignoredParams"]),
    ("calibrate.confirm", "result", &["calibrateState"]),
    ("calibrate.limits", "result", &["calibrateState"]),
    ("calibrate.review", "result", &["calibrateState"]),
    ("calibrate.stop", "params", &["ignoredParams"]),
    ("calibrate.stop", "result", &["calibrateState"]),
    ("calibrate.abort", "params", &["ignoredParams"]),
    ("calibrate.abort", "result", &["calibrateState"]),
    ("calibrate.state", "params", &["ignoredParams"]),
    ("calibrate.state", "result", &["calibrateState"]),
    ("calibrate.wait", "result", &["calibrateState"]),
    ("calibrate.clear", "params", &["ignoredParams"]),
    ("calibrate.clear", "result", &["calibrateState"]),
    ("calibrate.records", "params", &["ignoredParams"]),
    (
        "calibrate.sensor.configure",
        "result",
        &["calibrateSensorState"],
    ),
    ("calibrate.sensor.state", "params", &["ignoredParams"]),
    (
        "calibrate.sensor.state",
        "result",
        &["calibrateSensorState"],
    ),
    (
        "calibrate.sensor.acknowledge",
        "result",
        &["calibrateSensorState"],
    ),
    ("calibrate.sensor.confirm", "params", &["ignoredParams"]),
    (
        "calibrate.sensor.confirm",
        "result",
        &["calibrateSensorState"],
    ),
    ("calibrate.sensor.run", "result", &["calibrateSensorState"]),
    ("calibrate.sensor.interrupt", "params", &["ignoredParams"]),
    (
        "calibrate.sensor.interrupt",
        "result",
        &["calibrateSensorState"],
    ),
    ("calibrate.sensor.abort", "params", &["ignoredParams"]),
    (
        "calibrate.sensor.abort",
        "result",
        &["calibrateSensorState"],
    ),
    (
        "calibrate.sensor.review",
        "result",
        &["calibrateSensorState"],
    ),
    ("calibrate.sensor.results", "params", &["ignoredParams"]),
    ("calibrate.sensor.library", "params", &["ignoredParams"]),
    (
        "seat.setup_ready",
        "result",
        &["seatSetupReady", "seatSetupReadyUnchanged"],
    ),
    ("station.list", "result", &["stationList"]),
    ("station.addresses", "result", &["stationList"]),
    ("station.select", "result", &["stationSelectResult"]),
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
        "mimo_random.model.store",
        "params",
        &["mimoModelStoreParams"],
    ),
    (
        "mimo_random.model.store",
        "result",
        &["mimoModelStoreResult"],
    ),
    ("mimo_random.model.load", "params", &["mimoModelLoadParams"]),
    ("mimo_random.model.load", "result", &["mimoModelResult"]),
    (
        "mimo_random.model.preview",
        "params",
        &["mimoModelPreviewParams"],
    ),
    (
        "mimo_random.model.preview",
        "result",
        &["mimoModelPreviewResult"],
    ),
    (
        "mimo_random.model.check",
        "params",
        &["mimoModelCheckParams"],
    ),
    ("mimo_random.model.check", "result", &["mimoStatus"]),
    (
        "mimo_random.model.acknowledge",
        "params",
        &["mimoModelAcknowledgeParams"],
    ),
    ("mimo_random.model.acknowledge", "result", &["mimoStatus"]),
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
    ("model_finder.arm", "params", &["modelFinderEmptyParams"]),
    ("model_finder.start", "params", &["modelFinderEmptyParams"]),
    (
        "model_finder.survey_again",
        "params",
        &["modelFinderSurveyAgainParams"],
    ),
    ("model_finder.stop", "params", &["modelFinderEmptyParams"]),
    ("model_finder.abort", "params", &["modelFinderEmptyParams"]),
    ("model_finder.reset", "params", &["modelFinderEmptyParams"]),
    ("model_finder.clear", "params", &["modelFinderEmptyParams"]),
    ("model_finder.status", "params", &["modelFinderEmptyParams"]),
    ("model_finder.config", "params", &["modelFinderEmptyParams"]),
    ("model_finder.arm", "result", &["modelFinderStatus"]),
    ("model_finder.start", "result", &["modelFinderStatus"]),
    ("model_finder.release", "result", &["modelFinderStatus"]),
    (
        "model_finder.survey_again",
        "result",
        &["modelFinderStatus"],
    ),
    ("model_finder.stop", "result", &["modelFinderStatus"]),
    ("model_finder.abort", "result", &["modelFinderStatus"]),
    ("model_finder.reset", "result", &["modelFinderStatus"]),
    ("model_finder.clear", "result", &["modelFinderStatus"]),
    ("model_finder.status", "result", &["modelFinderStatus"]),
    (
        "model_finder.configure",
        "dry_run_result",
        &["modelFinderCheckResult"],
    ),
    (
        "model_finder.validate",
        "result",
        &["modelFinderCheckResult"],
    ),
    (
        "model_finder.set_ceiling",
        "result",
        &["modelFinderConfigureResult"],
    ),
    (
        "model_finder.set_protection",
        "result",
        &["modelFinderConfigureResult"],
    ),
    // A check may name the law's world, or its role in a Mixed or MIMO Mixed test.
    (
        "laws.check",
        "params",
        &["lawsCheckParams", "lawsCheckRoleParams"],
    ),
    // A mixed check answers with its two roles.
    (
        "laws.check",
        "result",
        &["lawsCheckResult", "mixedLawsCheckResult"],
    ),
    // The schema backfill: verbs whose params the service ignores, the family's state
    // as the result of its run verbs, and the shapes shared between families.
    ("channels.get", "params", &["ignoredParams"]),
    ("explorer.abort", "params", &["ignoredParams"]),
    ("explorer.abort", "result", &["explorerState"]),
    ("explorer.clear", "params", &["ignoredParams"]),
    ("explorer.clear", "result", &["explorerState"]),
    ("explorer.config", "params", &["ignoredParams"]),
    ("explorer.hold", "params", &["ignoredParams"]),
    ("explorer.log", "params", &["runLogParams"]),
    ("explorer.log", "result", &["runLogResult"]),
    ("explorer.reset", "params", &["ignoredParams"]),
    ("explorer.reset", "result", &["explorerState"]),
    ("explorer.state", "params", &["ignoredParams"]),
    ("explorer.stop", "params", &["ignoredParams"]),
    ("explorer.stop", "result", &["explorerState"]),
    ("explorer.survey.clear", "params", &["ignoredParams"]),
    ("mimo_mixed.abort", "params", &["ignoredParams"]),
    ("mimo_mixed.abort", "result", &["mimoMixedState"]),
    ("mimo_mixed.adjust", "params", &["ignoredParams"]),
    ("mimo_mixed.adjust", "result", &["mimoMixedNotBuiltResult"]),
    ("mimo_mixed.arm", "params", &["ignoredParams"]),
    ("mimo_mixed.arm", "result", &["mimoMixedState"]),
    ("mimo_mixed.clear", "params", &["ignoredParams"]),
    ("mimo_mixed.clear", "result", &["mimoMixedState"]),
    ("mimo_mixed.config", "params", &["ignoredParams"]),
    ("mimo_mixed.exclude", "params", &["ignoredParams"]),
    ("mimo_mixed.exclude", "result", &["mimoMixedNotBuiltResult"]),
    ("mimo_mixed.hold", "params", &["ignoredParams"]),
    ("mimo_mixed.hold", "result", &["mimoMixedState"]),
    (
        "mimo_mixed.identification.load",
        "params",
        &["ignoredParams"],
    ),
    (
        "mimo_mixed.identification.load",
        "result",
        &["mimoMixedNotBuiltResult"],
    ),
    (
        "mimo_mixed.identification.save",
        "params",
        &["ignoredParams"],
    ),
    (
        "mimo_mixed.identification.save",
        "result",
        &["mimoMixedNotBuiltResult"],
    ),
    ("mimo_mixed.level", "result", &["randomLevelResult"]),
    ("mimo_mixed.log", "params", &["runLogParams"]),
    ("mimo_mixed.log", "result", &["runLogResult"]),
    ("mimo_mixed.override", "result", &["mimoMixedState"]),
    ("mimo_mixed.part", "result", &["mixedPartResult"]),
    ("mimo_mixed.proceed", "params", &["ignoredParams"]),
    ("mimo_mixed.proceed", "result", &["mimoMixedState"]),
    ("mimo_mixed.reset", "params", &["ignoredParams"]),
    ("mimo_mixed.reset", "result", &["mimoMixedState"]),
    ("mimo_mixed.resume", "params", &["ignoredParams"]),
    ("mimo_mixed.resume", "result", &["mimoMixedState"]),
    ("mimo_mixed.start", "params", &["ignoredParams"]),
    ("mimo_mixed.start", "result", &["mimoMixedState"]),
    ("mimo_mixed.state", "params", &["ignoredParams"]),
    ("mimo_mixed.stop", "params", &["ignoredParams"]),
    ("mimo_mixed.stop", "result", &["mimoMixedState"]),
    ("mimo_random.abort", "params", &["ignoredParams"]),
    ("mimo_random.abort", "result", &["mimoStatus"]),
    ("mimo_random.exclude", "result", &["mimoStatus"]),
    ("mimo_random.override", "result", &["mimoStatus"]),
    ("mimo_random.proceed", "params", &["ignoredParams"]),
    ("mimo_random.proceed", "result", &["mimoStatus"]),
    ("mimo_random.report", "params", &["ignoredParams"]),
    ("mimo_random.start", "params", &["ignoredParams"]),
    ("mimo_random.status", "params", &["ignoredParams"]),
    ("mimo_random.stop", "params", &["ignoredParams"]),
    ("mimo_random.stop", "result", &["mimoStatus"]),
    ("mimo_shock.abort", "params", &["ignoredParams"]),
    ("mimo_shock.abort", "result", &["mimoShockState"]),
    ("mimo_shock.arm", "params", &["ignoredParams"]),
    ("mimo_shock.arm", "result", &["mimoShockState"]),
    ("mimo_shock.clear", "params", &["ignoredParams"]),
    ("mimo_shock.clear", "result", &["mimoShockState"]),
    ("mimo_shock.config", "params", &["ignoredParams"]),
    ("mimo_shock.fire", "params", &["ignoredParams"]),
    ("mimo_shock.fire", "result", &["mimoShockState"]),
    ("mimo_shock.log", "params", &["runLogParams"]),
    ("mimo_shock.log", "result", &["runLogResult"]),
    ("mimo_shock.proceed", "result", &["mimoShockState"]),
    ("mimo_shock.pulse", "params", &["shockPulseParams"]),
    ("mimo_shock.pulses", "params", &["shockPulsesParams"]),
    ("mimo_shock.reset", "params", &["ignoredParams"]),
    ("mimo_shock.reset", "result", &["mimoShockState"]),
    ("mimo_shock.start", "params", &["ignoredParams"]),
    ("mimo_shock.start", "result", &["mimoShockState"]),
    ("mimo_shock.state", "params", &["ignoredParams"]),
    ("mimo_shock.stop", "params", &["ignoredParams"]),
    ("mimo_shock.stop", "result", &["mimoShockState"]),
    ("mimo_sine.abort", "params", &["ignoredParams"]),
    ("mimo_sine.abort", "result", &["mimoSineState"]),
    ("mimo_sine.arm", "params", &["shockArmParams"]),
    ("mimo_sine.arm", "result", &["mimoSineState"]),
    ("mimo_sine.clear", "params", &["ignoredParams"]),
    ("mimo_sine.clear", "result", &["mimoSineState"]),
    ("mimo_sine.config", "params", &["ignoredParams"]),
    ("mimo_sine.goto", "params", &["sineGotoParams"]),
    ("mimo_sine.goto", "result", &["sineFrequencyResult"]),
    ("mimo_sine.hold", "params", &["ignoredParams"]),
    ("mimo_sine.hold", "result", &["mimoSineState"]),
    ("mimo_sine.jog", "params", &["sineJogParams"]),
    ("mimo_sine.jog", "result", &["sineFrequencyResult"]),
    ("mimo_sine.level", "params", &["sineLevelParams"]),
    ("mimo_sine.level", "result", &["randomLevelResult"]),
    ("mimo_sine.log", "params", &["runLogParams"]),
    ("mimo_sine.log", "result", &["runLogResult"]),
    ("mimo_sine.mode", "params", &["sineModeParams"]),
    ("mimo_sine.mode", "result", &["mimoMixedModeResult"]),
    ("mimo_sine.proceed", "result", &["mimoSineState"]),
    ("mimo_sine.report", "params", &["ignoredParams"]),
    ("mimo_sine.reset", "params", &["ignoredParams"]),
    ("mimo_sine.reset", "result", &["mimoSineState"]),
    ("mimo_sine.resume", "params", &["ignoredParams"]),
    ("mimo_sine.resume", "result", &["mimoSineState"]),
    ("mimo_sine.reverse", "params", &["ignoredParams"]),
    ("mimo_sine.start", "params", &["ignoredParams"]),
    ("mimo_sine.start", "result", &["mimoSineState"]),
    ("mimo_sine.state", "params", &["ignoredParams"]),
    ("mimo_sine.state", "result", &["mimoSineState"]),
    ("mimo_sine.stop", "params", &["ignoredParams"]),
    ("mimo_sine.stop", "result", &["mimoSineState"]),
    ("mimo_twr.abort", "params", &["ignoredParams"]),
    ("mimo_twr.abort", "result", &["mimoTwrState"]),
    ("mimo_twr.arm", "params", &["ignoredParams"]),
    ("mimo_twr.arm", "result", &["mimoTwrState"]),
    ("mimo_twr.clear", "params", &["ignoredParams"]),
    ("mimo_twr.clear", "result", &["mimoTwrState"]),
    ("mimo_twr.config", "params", &["ignoredParams"]),
    ("mimo_twr.iterate", "params", &["ignoredParams"]),
    ("mimo_twr.iterate", "result", &["mimoTwrState"]),
    ("mimo_twr.log", "params", &["runLogParams"]),
    ("mimo_twr.log", "result", &["runLogResult"]),
    ("mimo_twr.play", "params", &["ignoredParams"]),
    ("mimo_twr.play", "result", &["mimoTwrState"]),
    ("mimo_twr.plays", "params", &["twrPlaysParams"]),
    ("mimo_twr.proceed", "params", &["ignoredParams"]),
    ("mimo_twr.proceed", "result", &["mimoTwrState"]),
    ("mimo_twr.report", "params", &["ignoredParams"]),
    ("mimo_twr.reset", "params", &["ignoredParams"]),
    ("mimo_twr.reset", "result", &["mimoTwrState"]),
    ("mimo_twr.resolve_hold", "result", &["mimoTwrState"]),
    ("mimo_twr.start", "params", &["ignoredParams"]),
    ("mimo_twr.start", "result", &["mimoTwrState"]),
    ("mimo_twr.state", "params", &["ignoredParams"]),
    ("mimo_twr.stop", "params", &["ignoredParams"]),
    ("mimo_twr.stop", "result", &["mimoTwrState"]),
    ("mixed.abort", "params", &["ignoredParams"]),
    ("mixed.abort", "result", &["mixedState"]),
    ("mixed.adjust", "result", &["sineAdjustResult"]),
    ("mixed.arm", "params", &["randomArmParams"]),
    ("mixed.arm", "result", &["mixedState"]),
    ("mixed.clear", "params", &["ignoredParams"]),
    ("mixed.config", "params", &["ignoredParams"]),
    ("mixed.hold", "params", &["ignoredParams"]),
    ("mixed.hold", "result", &["mixedState"]),
    ("mixed.level", "result", &["randomLevelResult"]),
    ("mixed.log", "params", &["runLogParams"]),
    ("mixed.log", "result", &["runLogResult"]),
    ("mixed.mode", "params", &["ignoredParams"]),
    ("mixed.mode", "result", &["mimoMixedModeResult"]),
    (
        "mixed.model.acknowledge",
        "params",
        &["randomModelAcknowledgeParams"],
    ),
    ("mixed.model.acknowledge", "result", &["mixedState"]),
    ("mixed.model.check", "params", &["randomModelCheckParams"]),
    ("mixed.model.check", "result", &["mixedState"]),
    ("mixed.model.load", "params", &["randomModelLoadParams"]),
    ("mixed.model.load", "result", &["mimoModelResult"]),
    ("mixed.model.preview", "params", &["mimoModelPreviewParams"]),
    ("mixed.model.preview", "result", &["mimoModelPreviewResult"]),
    ("mixed.model.store", "params", &["mimoModelStoreParams"]),
    ("mixed.model.store", "result", &["mimoModelStoreResult"]),
    ("mixed.proceed", "params", &["ignoredParams"]),
    ("mixed.proceed", "result", &["mixedState"]),
    ("mixed.reset", "params", &["ignoredParams"]),
    ("mixed.reset", "result", &["mixedState"]),
    ("mixed.resume", "params", &["ignoredParams"]),
    ("mixed.resume", "result", &["mixedState"]),
    ("mixed.start", "params", &["ignoredParams"]),
    ("mixed.start", "result", &["mixedState"]),
    ("mixed.state", "params", &["ignoredParams"]),
    ("mixed.stop", "params", &["ignoredParams"]),
    ("mixed.stop", "result", &["mixedState"]),
    ("modal_test.abort", "params", &["ignoredParams"]),
    ("modal_test.clear", "params", &["ignoredParams"]),
    ("modal_test.clear", "result", &["modalTestState"]),
    ("modal_test.config", "params", &["ignoredParams"]),
    ("modal_test.end", "params", &["ignoredParams"]),
    ("modal_test.reset", "params", &["ignoredParams"]),
    ("modal_test.reset", "result", &["modalTestState"]),
    ("modal_test.start", "result", &["modalTestState"]),
    ("modal_test.state", "params", &["ignoredParams"]),
    ("playback.abort", "params", &["ignoredParams"]),
    ("playback.abort", "result", &["playbackState"]),
    ("playback.clear", "params", &["ignoredParams"]),
    ("playback.clear", "result", &["playbackState"]),
    ("playback.config", "params", &["ignoredParams"]),
    ("playback.reset", "params", &["ignoredParams"]),
    ("playback.reset", "result", &["playbackState"]),
    ("playback.start", "result", &["playbackState"]),
    ("playback.state", "params", &["ignoredParams"]),
    ("playback.stop", "params", &["ignoredParams"]),
    ("playback.stop", "result", &["playbackState"]),
    ("random.abort", "params", &["ignoredParams"]),
    ("random.abort", "result", &["randomState"]),
    ("random.arm", "result", &["randomState"]),
    ("random.clear", "params", &["ignoredParams"]),
    ("random.config", "params", &["ignoredParams"]),
    ("random.mode", "result", &["mimoMixedModeResult"]),
    (
        "random.model.acknowledge",
        "params",
        &["randomModelAcknowledgeParams"],
    ),
    ("random.model.acknowledge", "result", &["randomState"]),
    ("random.model.check", "params", &["randomModelCheckParams"]),
    ("random.model.check", "result", &["randomState"]),
    ("random.model.load", "params", &["randomModelLoadParams"]),
    ("random.model.load", "result", &["mimoModelResult"]),
    (
        "random.model.preview",
        "params",
        &["mimoModelPreviewParams"],
    ),
    (
        "random.model.preview",
        "result",
        &["mimoModelPreviewResult"],
    ),
    ("random.model.store", "params", &["mimoModelStoreParams"]),
    ("random.model.store", "result", &["mimoModelStoreResult"]),
    ("random.proceed", "params", &["ignoredParams"]),
    ("random.proceed", "result", &["randomState"]),
    ("random.reset", "params", &["ignoredParams"]),
    ("random.reset", "result", &["randomState"]),
    ("random.start", "params", &["ignoredParams"]),
    ("random.state", "params", &["ignoredParams"]),
    ("random.stop", "params", &["ignoredParams"]),
    ("recorder.abort", "params", &["ignoredParams"]),
    ("recorder.abort", "result", &["recorderState"]),
    ("recorder.clear", "params", &["ignoredParams"]),
    ("recorder.clear", "result", &["recorderState"]),
    ("recorder.config", "params", &["ignoredParams"]),
    ("recorder.disarm", "result", &["recorderState"]),
    ("recorder.log", "result", &["runLogResult"]),
    ("recorder.reset", "params", &["ignoredParams"]),
    ("recorder.reset", "result", &["recorderState"]),
    ("recorder.state", "params", &["ignoredParams"]),
    ("recorder.stop", "params", &["ignoredParams"]),
    ("recorder.stop", "result", &["recorderState"]),
    ("session.release", "params", &["ignoredParams"]),
    ("session.state", "params", &["ignoredParams"]),
    ("shock.abort", "params", &["ignoredParams"]),
    ("shock.abort", "result", &["shockState"]),
    ("shock.arm", "result", &["shockState"]),
    ("shock.burst", "params", &["ignoredParams"]),
    ("shock.burst", "result", &["shockState"]),
    ("shock.clear", "params", &["ignoredParams"]),
    ("shock.clear", "result", &["shockState"]),
    ("shock.config", "params", &["ignoredParams"]),
    ("shock.fire", "params", &["ignoredParams"]),
    ("shock.fire", "result", &["shockState"]),
    ("shock.log", "params", &["runLogParams"]),
    ("shock.log", "result", &["runLogResult"]),
    ("shock.proceed", "params", &["ignoredParams"]),
    ("shock.proceed", "result", &["shockState"]),
    ("shock.reset", "params", &["ignoredParams"]),
    ("shock.reset", "result", &["shockState"]),
    ("shock.start", "params", &["ignoredParams"]),
    ("shock.state", "params", &["ignoredParams"]),
    ("shock.stop", "params", &["ignoredParams"]),
    ("shock.stop", "result", &["shockState"]),
    ("shock.train", "result", &["shockState"]),
    ("sim.profiles", "params", &["ignoredParams"]),
    ("sim.state", "params", &["ignoredParams"]),
    ("sim.stop", "params", &["ignoredParams"]),
    ("sine.abort", "params", &["ignoredParams"]),
    ("sine.abort", "result", &["sineState"]),
    ("sine.arm", "result", &["sineState"]),
    ("sine.clear", "params", &["ignoredParams"]),
    ("sine.config", "params", &["ignoredParams"]),
    ("sine.hold", "params", &["ignoredParams"]),
    ("sine.hold", "result", &["sineState"]),
    ("sine.level", "result", &["randomLevelResult"]),
    ("sine.log", "params", &["runLogParams"]),
    ("sine.log", "result", &["runLogResult"]),
    ("sine.mode", "result", &["mimoMixedModeResult"]),
    ("sine.proceed", "params", &["ignoredParams"]),
    ("sine.proceed", "result", &["sineState"]),
    ("sine.reset", "params", &["ignoredParams"]),
    ("sine.reset", "result", &["sineState"]),
    ("sine.resume", "params", &["ignoredParams"]),
    ("sine.resume", "result", &["sineState"]),
    ("sine.reverse", "params", &["ignoredParams"]),
    ("sine.reverse", "result", &["sineState"]),
    ("sine.start", "params", &["ignoredParams"]),
    ("sine.start", "result", &["sineState"]),
    ("sine.state", "params", &["ignoredParams"]),
    ("sine.stop", "params", &["ignoredParams"]),
    ("sine.stop", "result", &["sineState"]),
    ("srs.abort", "params", &["ignoredParams"]),
    ("srs.abort", "result", &["srsState"]),
    ("srs.arm", "result", &["srsState"]),
    ("srs.clear", "params", &["ignoredParams"]),
    ("srs.clear", "result", &["srsState"]),
    ("srs.config", "params", &["ignoredParams"]),
    ("srs.fire", "params", &["ignoredParams"]),
    ("srs.fire", "result", &["srsState"]),
    ("srs.level", "result", &["shockLevelResult"]),
    ("srs.log", "params", &["runLogParams"]),
    ("srs.log", "result", &["runLogResult"]),
    ("srs.proceed", "params", &["ignoredParams"]),
    ("srs.proceed", "result", &["srsState"]),
    ("srs.pulse", "params", &["shockPulseParams"]),
    ("srs.pulses", "params", &["shockPulsesParams"]),
    ("srs.reset", "params", &["ignoredParams"]),
    ("srs.reset", "result", &["srsState"]),
    ("srs.start", "params", &["ignoredParams"]),
    ("srs.state", "params", &["ignoredParams"]),
    ("srs.stop", "params", &["ignoredParams"]),
    ("srs.stop", "result", &["srsState"]),
    ("twr.abort", "params", &["ignoredParams"]),
    ("twr.abort", "result", &["twrState"]),
    ("twr.arm", "result", &["twrState"]),
    ("twr.clear", "params", &["ignoredParams"]),
    ("twr.clear", "result", &["twrState"]),
    ("twr.config", "params", &["ignoredParams"]),
    ("twr.iterate", "params", &["ignoredParams"]),
    ("twr.iterate", "result", &["twrState"]),
    ("twr.log", "params", &["runLogParams"]),
    ("twr.log", "result", &["runLogResult"]),
    (
        "twr.model.acknowledge",
        "params",
        &["randomModelAcknowledgeParams"],
    ),
    ("twr.model.acknowledge", "result", &["twrState"]),
    ("twr.model.check", "params", &["randomModelCheckParams"]),
    ("twr.model.check", "result", &["twrState"]),
    ("twr.model.load", "params", &["randomModelLoadParams"]),
    ("twr.model.load", "result", &["mimoModelResult"]),
    ("twr.model.preview", "params", &["mimoModelPreviewParams"]),
    ("twr.model.preview", "result", &["mimoModelPreviewResult"]),
    ("twr.model.store", "params", &["mimoModelStoreParams"]),
    ("twr.model.store", "result", &["mimoModelStoreResult"]),
    ("twr.play", "params", &["ignoredParams"]),
    ("twr.play", "result", &["twrState"]),
    ("twr.proceed", "params", &["ignoredParams"]),
    ("twr.proceed", "result", &["twrState"]),
    ("twr.reset", "params", &["ignoredParams"]),
    ("twr.reset", "result", &["twrState"]),
    ("twr.start", "params", &["ignoredParams"]),
    ("twr.state", "params", &["ignoredParams"]),
    ("twr.stop", "params", &["ignoredParams"]),
    ("twr.stop", "result", &["twrState"]),
    (
        "mimo_random.setup",
        "dry_run_result",
        &["mimoSetupDryRunResult"],
    ),
    (
        "mimo_twr.configure",
        "dry_run_result",
        &["mimoTwrDryRunResult"],
    ),
    (
        "mimo_sine.configure",
        "dry_run_result",
        &["mimoSineDryRunResult"],
    ),
];

/// Every event topic the control service emits, with the schema definitions of its
/// `data`, or [`NO_EVENT_DATA`] for a topic whose data has no definition (only a
/// topic on `schema/no_event_definition_baseline.txt` may say so). A test fails when
/// the code emits a topic that is not here, or this lists one it never emits.
pub const EVENT_TOPICS: &[(&str, &[&str])] = &[
    ("session.changed", &["sessionChanged"]),
    ("station.changed", &["stationList"]),
    ("station.arming", &["stationArming"]),
    ("channels.changed", &["channelTable"]),
    ("laws.check", &["lawsCheckProgressEvent"]),
    ("seat.refused", &["seatRefused"]),
    ("seat.attention", &["seatAttention"]),
    ("seat.request", &["seatRequestEvent"]),
    ("seat.approved", &["seatApproved"]),
    ("seat.declined", &["seatDeclined"]),
    ("sequence.changed", &["sequenceStatus"]),
    ("series.changed", &["seriesStatus"]),
    ("instrument.limit", &["instrumentLimitEvent"]),
    ("calibrate.state", &["calibrateState"]),
    ("calibrate.sensor.state", &["calibrateSensorState"]),
    ("seat.why", &["seatWhy"]),
    ("seat.answer", &["seatAnswer"]),
    ("seat.setup_ready", &["seatSetupReady"]),
    ("seat.approval_used", &["seatApprovalUsed"]),
    ("seat.approval_void", &["seatApprovalVoid"]),
    ("seat.notify_dropped", &["seatNotifyDropped"]),
    ("seat.setting", &["seatSettingEvent"]),
    ("random.state", &["randomState"]),
    ("random.live", &["randomLive"]),
    ("random.data", &["randomData"]),
    ("random.log", &["randomLogEvent"]),
    ("random.display", &["displayEvent"]),
    ("random.model", &["mimoModelEvent"]),
    ("mimo_random.status", &["mimoStatus"]),
    ("mimo_random.validate", &["mimoRandomValidateEvent"]),
    ("mimo_random.data", &["mimoData"]),
    ("mimo_random.report", &["mimoReportResult"]),
    ("mimo_random.model", &["mimoModelEvent"]),
    ("shock.state", &["shockState"]),
    ("shock.live", &["shockLive"]),
    ("shock.data", &["shockData"]),
    ("shock.log", &["runLogEvent"]),
    ("shock.pulse", &["shockPulseEvent"]),
    ("srs.state", &["srsState"]),
    ("srs.live", &["srsLive"]),
    ("srs.data", &["srsData"]),
    ("srs.log", &["runLogEvent"]),
    ("srs.pulse", &["srsPulseEvent"]),
    ("mimo_shock.state", &["mimoShockState"]),
    ("mimo_shock.live", &["mimoShockLive"]),
    ("mimo_shock.data", &["mimoShockData"]),
    ("mimo_shock.log", &["runLogEvent"]),
    ("mimo_shock.pulse", &["mimoShockPulseEvent"]),
    ("sine.state", &["sineState"]),
    ("sine.live", &["sineLive"]),
    ("sine.data", &["sineData"]),
    ("sine.log", &["runLogEvent"]),
    ("mimo_sine.state", &["mimoSineState"]),
    ("mimo_sine.live", &["mimoSineLive"]),
    ("mimo_sine.data", &["mimoSineData"]),
    ("mimo_sine.sweep", &["mimoSineSweepEvent"]),
    ("mimo_sine.log", &["runLogEvent"]),
    ("mimo_sine.report", &["mimoSineReportResult"]),
    ("mixed.state", &["mixedState"]),
    ("mixed.live", &["mixedLive"]),
    ("mixed.data", &["mixedData"]),
    ("mixed.log", &["runLogEvent"]),
    ("mixed.model", &["mimoModelEvent"]),
    ("mimo_mixed.state", &["mimoMixedState"]),
    ("mimo_mixed.live", &["mimoMixedLive"]),
    ("mimo_mixed.data", &["mimoMixedData"]),
    ("mimo_mixed.log", &["runLogEvent"]),
    ("twr.state", &["twrState"]),
    ("twr.live", &["twrLive"]),
    ("twr.data", &["twrData"]),
    ("twr.log", &["runLogEvent"]),
    ("twr.model", &["mimoModelEvent"]),
    ("mimo_twr.state", &["mimoTwrState"]),
    ("mimo_twr.live", &["mimoTwrLive"]),
    ("mimo_twr.data", &["mimoTwrData"]),
    ("mimo_twr.log", &["runLogEvent"]),
    ("mimo_twr.play", &["mimoTwrPlayEvent"]),
    ("explorer.state", &["explorerState"]),
    ("explorer.live", &["explorerLive"]),
    ("explorer.data", &["explorerData"]),
    ("explorer.log", &["runLogEvent"]),
    ("recorder.state", &["recorderState"]),
    ("recorder.live", &["recorderLive"]),
    ("recorder.data", &["recorderData"]),
    ("recorder.log", &["runLogEvent"]),
    ("playback.state", &["playbackState"]),
    ("playback.live", &["playbackLive"]),
    ("playback.log", &["playbackLogEvent"]),
    ("modal_test.state", &["modalTestState"]),
    ("modal_test.live", &["modalTestLive"]),
    ("modal_test.log", &["modalTestLogEvent"]),
    ("model_finder.status", &["modelFinderStatus"]),
    ("model_finder.log", &["runLogEvent"]),
];

/// The marker an [`EVENT_TOPICS`] row names in place of definitions when its data
/// has none; never a definition's name.
pub const NO_EVENT_DATA: &str = "(no definition)";

/// Why an event topic's data has no definition.
pub const NO_EVENT_DEFINITION: &str =
    "protocol.schema.json has no definition for its data; PROTOCOL.md describes it";

/// One event topic's row: its topic, and its data's definitions or why it has none.
fn event_json(topic: &str, defs: &[&str]) -> Value {
    match defs {
        [NO_EVENT_DATA] => {
            json!({"topic": topic, "no_definition": {"data": NO_EVENT_DEFINITION}})
        }
        [] => panic!("{topic}: name its data's definitions, or NO_EVENT_DATA"),
        [one] => json!({"topic": topic, "data": def_ref(one)}),
        many => {
            let refs: Vec<Value> = many.iter().map(|d| def_ref(d)).collect();
            json!({"topic": topic, "data": {"oneOf": refs}})
        }
    }
}

/// The methods that write files although their class only reads or plans: their
/// row says `"writes_files": true` and `"mutates": true`.
pub const WRITES_FILES: &[&str] = &[
    // The reference is stored in the data folder for the run to read.
    "twr.reference.import",
    "mimo_twr.reference.import",
    // The result of a law file's check is recorded against its hash.
    "laws.check",
];

/// The params and results with no definition in the schema: (method, member,
/// reason). A served method's params and result are each on [`NAMED`], found by
/// the naming rule, or here; a test fails on any other.
pub const NO_DEFINITION: &[(&str, &str, &str)] = &[];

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

/// The refusals a method gives an agent client of its own, past the seat's: each
/// method's own reasons, as its code names them.
pub const OWN_REFUSALS: &[(&str, &[&str])] = &[
    (
        "run.note",
        &[
            "no_live_run",
            "no_run_folder",
            "record_open",
            "note_too_large",
            "note_limit",
            "not_participant",
        ],
    ),
    (
        "sequence.load",
        &["sequence_running", "bad_sequence", "sequence_unreadable"],
    ),
    ("sequence.validate", &["no_sequence", "sequence_unreadable"]),
    (
        "sequence.start",
        &[
            "sequence_running",
            "no_sequence",
            "sequence_invalid",
            "not_approved",
            "not_controller",
        ],
    ),
    ("sequence.stop", &["not_running"]),
    ("series.stop", &["no_series", "not_running"]),
    ("series.record", &["no_series"]),
    ("series.read", &["no_series", "no_such_test"]),
    (
        "series.propose",
        &[
            "no_series",
            "not_stopped",
            "not_offered",
            "no_reason",
            "reason_too_long",
            "already_proposed",
            "proposal_limit",
            "record_not_written",
            "stopped_meanwhile",
        ],
    ),
    ("run.judge", &["no_run"]),
    // The approval's: a request with nothing configured to ask for, or one bound to
    // a sequence that is not loaded or cannot run here; an answer about a request
    // that is not there or is another agent's.
    (
        "seat.request",
        &[
            "not_configured",
            "no_sequence",
            "not_proposable",
            "sequence_invalid",
        ],
    ),
    ("seat.answer", &["no_such_request", "not_your_request"]),
    // An agent's claim, other than resuming its own seat with its lease.
    ("session.claim", &["agent_cannot_claim"]),
];

/// Where each of [`OWN_REFUSALS`] is made, for the test that each is a code.
#[cfg(test)]
const OWN_REFUSAL_SOURCES: &[(&str, &str)] = &[
    ("run.note", include_str!("server_notes.rs")),
    (
        "seat.request",
        concat!(
            include_str!("server_approvals.rs"),
            include_str!("server_sequence.rs")
        ),
    ),
    ("seat.answer", include_str!("approvals.rs")),
    ("session.claim", include_str!("session.rs")),
    ("series.stop", include_str!("server_series.rs")),
    ("series.record", include_str!("server_series.rs")),
    ("series.read", include_str!("server_series.rs")),
    (
        "series.propose",
        concat!(
            include_str!("server_series.rs"),
            include_str!("series/runner.rs")
        ),
    ),
    ("run.judge", include_str!("server_series.rs")),
];

/// The reasons the seat refuses `entry` to an agent client, found by asking
/// [`seat::decide`] at every standing (no seat, each level, a stop condition met,
/// Gate 2 cleared or not, an approval in force or not) with the params that change
/// its class or the test at a hold; with the method's own ([`OWN_REFUSALS`]), and
/// on each drive verb the approval's (`not_approved`, and `sequence_bound`: an
/// approval bound to a sequence is its runner's alone).
pub fn agent_refusals(entry: &Method) -> Vec<&'static str> {
    let mut found = BTreeSet::new();
    for (_, reasons) in OWN_REFUSALS.iter().filter(|(m, _)| *m == entry.name) {
        found.extend(reasons.iter().copied());
    }
    if entry.person_only {
        found.insert("person_only");
    }
    let mut probes = vec![Map::new()];
    if entry.dry_run_plan {
        let mut p = Map::new();
        p.insert("dry_run".into(), Value::Bool(true));
        probes.push(p);
    }
    // A call a person alone may make in one form (`laws.check` with a `path`).
    for (_, param) in seat::PERSON_PARAMS.iter().filter(|(m, _)| *m == entry.name) {
        let mut p = Map::new();
        p.insert((*param).into(), Value::Bool(true));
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
    if crate::server::DRIVE_METHODS.contains(&entry.name) {
        found.insert("not_approved");
        found.insert("sequence_bound");
        // A start's approval voided while the station was made ready.
        if entry.name.ends_with(".arm") || entry.name.ends_with(".start") {
            found.insert("approval_void");
            // The next run of a series whose hand-off's terms no longer hold.
            found.insert("person_absent");
            found.insert("walk_away_lapsed");
        }
    }
    if !entry.person_only {
        // While an agent's start waits for the station, a call that changes what it
        // starts from or drives waits too.
        if probes
            .iter()
            .any(|p| crate::seat_protected::serialized(entry.name, p))
        {
            found.insert("start_pending");
        }
        // A change of a protected setting (abort limits, drive ceilings and the
        // rest) in a setup or the channel table, without a person's approval.
        if entry.class == Class::Prepare
            && (crate::seat_protected::of(entry.name).is_some() || entry.name == "channels.set")
        {
            found.insert("protected_setting");
        }
    }
    found.into_iter().collect()
}

/// [`agent_refusals`], with the refusals a method's params decide: a method whose
/// params name a file or folder (a member of
/// [`crate::seat_protected::PATH_KEYS`] anywhere in its params' definition) is
/// refused `path_outside_data_root` for a path outside the data folders and
/// `station_folder` for one in what a person keeps there, and any
/// method that reads params and is not a stop or abort
/// ([`crate::server::PATHLESS_METHODS`]) is refused `seat_folder` for a string that
/// reaches the seat setting's folder.
pub fn agent_refusals_with(entry: &Method, defs: &Map<String, Value>) -> Vec<&'static str> {
    let mut found: BTreeSet<&'static str> = agent_refusals(entry).into_iter().collect();
    if entry.person_only {
        return found.into_iter().collect();
    }
    let params: Vec<String> = match described(entry.name, "params", defs) {
        Described::Refs(names) => names,
        _ => Vec::new(),
    };
    let reads_params = params.iter().any(|d| d != "ignoredParams");
    if reads_params && !crate::server::PATHLESS_METHODS.contains(&entry.name) {
        found.insert("seat_folder");
    }
    let mut seen = BTreeSet::new();
    if params.iter().any(|d| names_a_path(d, defs, &mut seen)) {
        found.insert("path_outside_data_root");
        found.insert("station_folder");
    }
    found.into_iter().collect()
}

/// Whether the definition `name` has, at any depth, a property named in
/// [`crate::seat_protected::PATH_KEYS`].
fn names_a_path(name: &str, defs: &Map<String, Value>, seen: &mut BTreeSet<String>) -> bool {
    fn walk(v: &Value, defs: &Map<String, Value>, seen: &mut BTreeSet<String>) -> bool {
        match v {
            Value::Object(m) => {
                if let Some(Value::Object(props)) = m.get("properties") {
                    if props
                        .keys()
                        .any(|k| crate::seat_protected::PATH_KEYS.contains(&k.as_str()))
                    {
                        return true;
                    }
                }
                if let Some(r) = m.get("$ref").and_then(Value::as_str) {
                    if let Some(d) = r.strip_prefix("#/$defs/") {
                        if names_a_path(d, defs, seen) {
                            return true;
                        }
                    }
                }
                m.values().any(|x| walk(x, defs, seen))
            }
            Value::Array(a) => a.iter().any(|x| walk(x, defs, seen)),
            _ => false,
        }
    }
    if !seen.insert(name.to_owned()) {
        return false;
    }
    defs.get(name).is_some_and(|d| walk(d, defs, seen))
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
    row.insert(
        "agent_refusals".into(),
        json!(agent_refusals_with(entry, defs)),
    );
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
            "events": EVENT_TOPICS.iter().map(|(t, d)| event_json(t, d)).collect::<Vec<_>>(),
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

    /// Each of a method's own refusals is named in its code, and a sequence-bound
    /// approval's refusal is listed where an approval is needed.
    #[test]
    fn own_refusals_are_the_codes() {
        let seq = include_str!("server_sequence.rs");
        for (method, reasons) in OWN_REFUSALS {
            assert!(seat::classify(method).is_some(), "{method}");
            let code = OWN_REFUSAL_SOURCES
                .iter()
                .find(|(m, _)| m == method)
                .map_or(seq, |(_, c)| *c);
            for r in *reasons {
                assert!(code.contains(&format!("\"{r}\"")), "{method}: {r}");
            }
            let listed = agent_refusals(seat::classify(method).unwrap());
            assert!(reasons.iter().all(|r| listed.contains(r)), "{method}");
        }
        let start = agent_refusals(seat::classify("random.start").unwrap());
        assert!(start.contains(&"sequence_bound"), "{start:?}");
        assert!(include_str!("server_approvals.rs").contains("\"sequence_bound\""));
    }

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

    /// The topics the service's code emits: the first argument of every `emit`,
    /// `emit_binary` and `event` call that is a string literal or a `&str` constant,
    /// and, where a call takes its topic from a variable (`topic`, in the files that
    /// choose one), each string literal handed on with a `json!` payload. Test code
    /// is not read. A call whose topic cannot be told this way is returned apart.
    fn emitted_topics() -> (BTreeSet<String>, Vec<String>) {
        let src = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("src");
        let mut files = Vec::new();
        let mut dirs = vec![src];
        while let Some(d) = dirs.pop() {
            for e in std::fs::read_dir(d).unwrap() {
                let p = e.unwrap().path();
                if p.is_dir() {
                    dirs.push(p);
                } else if p.extension().is_some_and(|x| x == "rs") {
                    // A Windows checkout has CRLF line ends; the test module is found by "\n".
                    let text = std::fs::read_to_string(&p).unwrap().replace("\r\n", "\n");
                    let code = match text.find("#[cfg(test)]\nmod tests") {
                        Some(i) => text[..i].to_owned(),
                        None => text,
                    };
                    files.push((p, code));
                }
            }
        }
        let literal = |s: &str| -> Option<String> {
            let s = s.strip_prefix('"')?;
            let end = s.find('"')?;
            Some(s[..end].to_owned())
        };
        let constant = |name: &str| -> Option<String> {
            let decl = format!("const {name}: &str = ");
            files.iter().find_map(|(_, code)| {
                let i = code.find(&decl)?;
                literal(&code[i + decl.len()..])
            })
        };
        let mut topics = BTreeSet::new();
        let mut unknown = Vec::new();
        for (path, code) in &files {
            let file = path.file_name().unwrap().to_string_lossy().into_owned();
            let mut forwards = false;
            for call in ["emit(", "emit_binary(", "event("] {
                for (i, _) in code.match_indices(call) {
                    let before = code[..i].chars().next_back().unwrap_or(' ');
                    if before.is_alphanumeric() || before == '_' || code[..i].ends_with("fn ") {
                        continue;
                    }
                    let arg = code[i + call.len()..].trim_start();
                    if let Some(t) = literal(arg) {
                        topics.insert(t);
                        continue;
                    }
                    let name: String = arg
                        .chars()
                        .take_while(|c| c.is_alphanumeric() || *c == '_')
                        .collect();
                    if name.chars().all(|c| c.is_ascii_uppercase() || c == '_') && !name.is_empty()
                    {
                        match constant(&name) {
                            Some(t) => {
                                topics.insert(t);
                            }
                            None => unknown.push(format!("{file}: {name}")),
                        }
                    } else if name == "topic" {
                        forwards = true;
                    } else {
                        unknown.push(format!("{file}: {name}"));
                    }
                }
            }
            if forwards && file != "server.rs" {
                // The topic is chosen beside its payload: `"family.event", json!(...)`.
                for (i, _) in code.match_indices("json!(") {
                    let head = code[..i].trim_end();
                    let Some(head) = head.strip_suffix(',') else {
                        continue;
                    };
                    let head = head.trim_end();
                    if let Some(open) = head.strip_suffix('"').and_then(|h| h.rfind('"')) {
                        let t = &head[open + 1..head.len() - 1];
                        if t.contains('.')
                            && t.chars()
                                .all(|c| c.is_ascii_lowercase() || c == '.' || c == '_')
                        {
                            topics.insert(t.to_owned());
                        }
                    }
                }
            } else if forwards && file == "server.rs" {
                // `emit` and `emit_binary` hand their own `topic` on.
            }
        }
        (topics, unknown)
    }

    #[test]
    fn every_emitted_event_topic_is_listed() {
        let (emitted, unknown) = emitted_topics();
        assert!(
            unknown.is_empty(),
            "events whose topic the test cannot read; name it with a literal or a constant: \
             {unknown:?}"
        );
        assert!(emitted.len() > 40, "only {} topics found", emitted.len());
        let listed: BTreeSet<&str> = EVENT_TOPICS.iter().map(|(t, _)| *t).collect();
        let missing: Vec<&String> = emitted
            .iter()
            .filter(|t| !listed.contains(t.as_str()))
            .collect();
        assert!(
            missing.is_empty(),
            "emitted but not on EVENT_TOPICS (add them, with their data's definitions): \
             {missing:?}"
        );
        let stale: Vec<&&str> = listed.iter().filter(|t| !emitted.contains(**t)).collect();
        assert!(
            stale.is_empty(),
            "on EVENT_TOPICS but never emitted: {stale:?}"
        );
        assert_eq!(listed.len(), EVENT_TOPICS.len(), "a topic is listed twice");
    }

    #[test]
    fn event_data_definitions_exist() {
        let defs = defs();
        for (topic, names) in EVENT_TOPICS {
            for name in names.iter().filter(|n| **n != NO_EVENT_DATA) {
                assert!(defs.contains_key(*name), "{topic}: no definition {name}");
            }
        }
    }

    /// The topics without a data definition may only shrink: a new topic needs its
    /// data's definition, or the explicit [`NO_EVENT_DATA`] marker and a line in
    /// `schema/no_event_definition_baseline.txt`, the list as it stood when the
    /// events were described.
    #[test]
    fn no_new_event_lands_without_its_definition() {
        let baseline = include_str!("../../../schema/no_event_definition_baseline.txt");
        let baseline: BTreeSet<&str> = baseline
            .lines()
            .map(str::trim)
            .filter(|l| !l.is_empty() && !l.starts_with('#'))
            .collect();
        let mut now = BTreeSet::new();
        for (topic, names) in EVENT_TOPICS {
            assert!(
                !names.is_empty(),
                "{topic}: name its data's definitions, or the NO_EVENT_DATA marker"
            );
            if names.contains(&NO_EVENT_DATA) {
                assert_eq!(names.len(), 1, "{topic}: NO_EVENT_DATA beside definitions");
                now.insert(*topic);
            }
        }
        let added: Vec<&&str> = now.iter().filter(|t| !baseline.contains(**t)).collect();
        assert!(
            added.is_empty(),
            "define these topics' data in schema/protocol.schema.json instead of marking \
             them NO_EVENT_DATA (the list may only shrink): {added:?}"
        );
        let stale: Vec<&&str> = baseline.iter().filter(|t| !now.contains(**t)).collect();
        assert!(
            stale.is_empty(),
            "defined now; remove these lines from schema/no_event_definition_baseline.txt: \
             {stale:?}"
        );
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
            vec![
                "level_too_low",
                "not_controller",
                "protected_setting",
                "start_pending"
            ]
        );
        assert_eq!(
            refusals("random.start"),
            vec![
                "approval_void",
                "level_too_low",
                "not_approved",
                "not_controller",
                "person_absent",
                "sequence_bound",
                "start_pending",
                "stop_condition",
                "walk_away_lapsed"
            ]
        );
        assert!(refusals("mimo_random.iterate_prediction").contains(&"hold_change"));
        assert_eq!(refusals("laws.import"), vec!["person_only"]);
        assert_eq!(refusals("seat.clients"), vec!["person_only"]);
    }

    /// The description lists every reason the service refuses an agent's call
    /// with: the approval's and the claim's own, a start's, the protected
    /// settings', and the params' (a path outside the data folders, the seat
    /// setting's folder), each where the method can meet it.
    #[test]
    fn the_description_lists_the_approval_claim_and_path_refusals() {
        let schema: Value =
            serde_json::from_str(&std::fs::read_to_string(schema_path()).unwrap()).unwrap();
        let defs = schema["$defs"].as_object().unwrap();
        let refusals = |name: &str| agent_refusals_with(seat::classify(name).unwrap(), defs);
        let has = |name: &str, want: &[&str]| {
            let got = refusals(name);
            for w in want {
                assert!(got.contains(w), "{name} lacks {w}: {got:?}");
            }
        };
        has(
            "seat.request",
            &[
                "not_configured",
                "no_sequence",
                "sequence_invalid",
                "level_too_low",
            ],
        );
        has("seat.answer", &["no_such_request", "not_your_request"]);
        has("session.claim", &["agent_cannot_claim"]);
        has(
            "random.start",
            &["approval_void", "start_pending", "not_approved"],
        );
        has("channels.set", &["protected_setting"]);
        has(
            "laws.check",
            &[
                "person_only",
                "path_outside_data_root",
                "seat_folder",
                "station_folder",
            ],
        );
        // A stop names no file, and a read with no params is never refused.
        assert!(!refusals("random.abort").contains(&"seat_folder"));
        assert_eq!(refusals("random.state"), Vec::<&str>::new());
        assert_eq!(refusals("seat.clients"), vec!["person_only"]);
        // Every reason a refusal in the service's code names, outside the seat's
        // gate, is listed on some method (or is one no agent can meet).
        let listed: BTreeSet<&str> = seat::TABLE
            .iter()
            .flat_map(|m| agent_refusals_with(m, defs))
            .collect();
        for reason in [
            "agent_cannot_claim",
            "approval_void",
            "start_pending",
            "protected_setting",
            "path_outside_data_root",
            "seat_folder",
            "station_folder",
            "not_your_request",
            "no_such_request",
        ] {
            assert!(listed.contains(reason), "{reason}");
        }
    }
}
