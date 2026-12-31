//! A station's calibration: the corrections a record sets are applied around
//! any backend, a zero commanded stays zero, overload marks are the
//! converter's, and the station's policy decides what an out-of-calibration
//! station may do.
//!
//! The backend here is a loopback with a known error on its output and its
//! input, the case the corrections exist for: uncorrected, a commanded volt
//! reads back wrong by that error; under a record that holds the matching
//! corrections, it reads back as commanded.

use hertzforge_calibration::correction::Correction;
use hertzforge_calibration::date::Date;
use hertzforge_calibration::record::*;
use hertzforge_calibration::spec::Coupling;
use hertzforge_calibration::status::State;
use hertzforge_calibration::uncertainty::{DecisionRule, Term, Tolerance, Verdict};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ClockDomain, ConfiguredActual, HalError,
    InputRead, LoopOwner,
};
use hertzforge_station::calibration::{
    resolve_at, CalibratedBackend, CorrectionPlan, Enforce, InForce, POLICY_FILE,
};
use hertzforge_station::StationBuildError;

/// The loopback's own error: what the output makes of a command, and what the
/// input makes of a voltage, both in volts.
const OUT: Correction = Correction {
    gain: 0.9985,
    offset_v: 0.0021,
};
const IN: Correction = Correction {
    gain: 1.0012,
    offset_v: -0.0008,
};

/// One output looped to two inputs, each with `OUT` and `IN` applied. Readings
/// are in engineering units at the table's sensitivity (100 mV per unit).
struct Loopback {
    last: f32,
    sent: Vec<f32>,
    overloads: Vec<bool>,
}

impl Loopback {
    fn new() -> Loopback {
        Loopback {
            last: 0.0,
            sent: Vec::new(),
            overloads: vec![true, false],
        }
    }
}

const VOLTS_PER_EU: f64 = 0.1;

impl Backend for Loopback {
    fn caps(&self) -> Caps {
        Caps {
            loop_owner: LoopOwner::HostClosesLoop,
            native_modes: vec![],
            clock: ClockDomain::Shared,
            max_input_channels: 2,
            max_output_channels: 1,
            abort_latency_bound: None,
            output_buffer: None,
            sample_rate_hz: 1000.0,
            delegated_response_observable: false,
            clock_groups: vec![],
        }
    }
    fn open(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn close(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn configure(
        &mut self,
        _t: &ChannelTable,
        a: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        Ok(ConfiguredActual {
            actual_rate_hz: a.requested_rate_hz,
            block_frames: a.block_frames,
            group_delay_frames: None,
        })
    }
    fn arm(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn start(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn stop(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let at_node = OUT.apply_model(f64::from(self.last));
        let read = IN.apply_model(at_node) / VOLTS_PER_EU;
        out[0] = read as f32;
        out[1] = read as f32;
        Ok(InputRead::Frames(1))
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.sent.extend_from_slice(drive);
        if let Some(v) = drive.last() {
            self.last = *v;
        }
        Ok(drive.len())
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.overloads.clone()
    }
    fn poll_status(&mut self) -> BackendStatus {
        BackendStatus::default()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        Ok(())
    }
}

/// Inputs on rows 1 and 2, the drive on row 3.
fn table() -> ChannelTable {
    let mut t = ChannelTable::default_with_channels(3);
    t.channels[2].role = ChannelRole::Drive;
    t
}

fn ch(dev: &str, name: &str, direction: Direction) -> ChannelRef {
    ChannelRef {
        device_id: dev.into(),
        channel: name.into(),
        direction,
    }
}

fn plan(with_input_correction_on: &[&str]) -> CorrectionPlan {
    let mut corrections = vec![InForce {
        channel: ch("Out1", "ao0", Direction::Output),
        range_v: 10.0,
        coupling: None,
        gain: OUT.gain,
        offset_v: OUT.offset_v,
        rate_hz: None,
        gain_per_hz: None,
    }];
    for name in with_input_correction_on {
        corrections.push(InForce {
            channel: ch("In1", name, Direction::Input),
            range_v: 5.0,
            coupling: Some(Coupling::Dc),
            gain: IN.gain,
            offset_v: IN.offset_v,
            rate_hz: None,
            gain_per_hz: None,
        });
    }
    CorrectionPlan {
        inputs: vec![
            ch("In1", "ai0", Direction::Input),
            ch("In1", "ai1", Direction::Input),
        ],
        outputs: vec![ch("Out1", "ao0", Direction::Output)],
        corrections,
    }
}

fn read_back(b: &mut dyn Backend, volts: f32) -> [f64; 2] {
    b.write_drive(&[volts]).unwrap();
    let mut buf = [0f32; 2];
    b.read_input(&mut buf).unwrap();
    [
        f64::from(buf[0]) * VOLTS_PER_EU,
        f64::from(buf[1]) * VOLTS_PER_EU,
    ]
}

#[test]
fn a_loopback_with_a_known_error_reads_back_true_under_its_corrections() {
    // Uncorrected: the loopback's error is there to see.
    let mut raw = Loopback::new();
    let [r, _] = read_back(&mut raw, 0.8);
    assert!((r - 0.8).abs() > 1e-3, "the uncorrected loopback reads {r}");

    // Corrected: the drive is commanded so 0.8 V appears, and the input reports it.
    let mut b = CalibratedBackend::new(Box::new(Loopback::new()), plan(&["ai0", "ai1"]));
    b.configure(&table(), &AcquisitionConfig::new(1000.0, 1))
        .unwrap();
    for v in [-0.9f32, -0.25, 0.1, 0.8] {
        let [a, c] = read_back(&mut b, v);
        assert!((a - f64::from(v)).abs() < 2e-6, "{v} V read back as {a}");
        assert!((c - f64::from(v)).abs() < 2e-6, "{v} V read back as {c}");
    }
}

/// A record made at one sample rate corrects a run at another by the gain there.
#[test]
fn a_correction_is_carried_to_the_rate_the_run_has() {
    let slope = -2.0e-6;
    let mut p = plan(&["ai0", "ai1"]);
    for c in &mut p.corrections[1..] {
        c.gain = IN.gain - slope * (1000.0 - 5000.0);
        c.rate_hz = Some(5000.0);
        c.gain_per_hz = Some(slope);
    }
    let mut b = CalibratedBackend::new(Box::new(Loopback::new()), p);
    b.configure(&table(), &AcquisitionConfig::new(1000.0, 1))
        .unwrap();
    let [a, _] = read_back(&mut b, 0.8);
    assert!((a - 0.8).abs() < 2e-6, "0.8 V read back as {a}");
}

#[test]
fn an_input_the_record_does_not_correct_is_left_alone() {
    let mut b = CalibratedBackend::new(Box::new(Loopback::new()), plan(&["ai0"]));
    b.configure(&table(), &AcquisitionConfig::new(1000.0, 1))
        .unwrap();
    let [a, c] = read_back(&mut b, 0.5);
    assert!((a - 0.5).abs() < 2e-6);
    let only_output_corrected = IN.apply_model(0.5);
    assert!((c - only_output_corrected).abs() < 2e-6, "ai1 read {c}");
}

#[test]
fn a_zero_commanded_is_written_as_zero() {
    let mut b = CalibratedBackend::new(Box::new(Recorder), plan(&[]));
    b.configure(&table(), &AcquisitionConfig::new(1000.0, 1))
        .unwrap();
    b.write_drive(&[0.0, 0.5, -0.0, -0.5]).unwrap();
    let written = WRITTEN.with(|w| w.borrow().clone());
    assert_eq!(written[0], 0.0);
    assert_eq!(written[2], 0.0);
    assert_eq!(written[1], OUT.invert(0.5) as f32);
    assert_eq!(written[3], OUT.invert(-0.5) as f32);
}

#[test]
fn overload_marks_are_the_converters_not_the_corrected_values() {
    let mut b = CalibratedBackend::new(Box::new(Loopback::new()), plan(&["ai0", "ai1"]));
    b.configure(&table(), &AcquisitionConfig::new(1000.0, 1))
        .unwrap();
    assert_eq!(b.input_overloads(), vec![true, false]);
}

#[test]
fn an_output_with_a_correction_per_range_and_no_stated_range_is_refused() {
    let mut p = plan(&[]);
    p.corrections.push(InForce {
        range_v: 1.0,
        ..p.corrections[0].clone()
    });
    let mut b = CalibratedBackend::new(Box::new(Loopback::new()), p);
    let e = b
        .configure(&table(), &AcquisitionConfig::new(1000.0, 1))
        .unwrap_err();
    assert!(e.to_string().contains("one per range"), "{e}");
}

thread_local! {
    static WRITTEN: std::cell::RefCell<Vec<f32>> = const { std::cell::RefCell::new(Vec::new()) };
}

/// A backend that keeps what it was given to write.
struct Recorder;

impl Backend for Recorder {
    fn caps(&self) -> Caps {
        Loopback::new().caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn close(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn configure(
        &mut self,
        t: &ChannelTable,
        a: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        Loopback::new().configure(t, a)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn start(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn stop(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn read_input(&mut self, _out: &mut [f32]) -> Result<InputRead, HalError> {
        Ok(InputRead::NoDataYet)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        WRITTEN.with(|w| *w.borrow_mut() = drive.to_vec());
        Ok(drive.len())
    }
    fn poll_status(&mut self) -> BackendStatus {
        BackendStatus::default()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        Ok(())
    }
    fn read_teds(&mut self, input: &str) -> Result<Option<hertzforge_hal::Teds>, HalError> {
        Ok((input == "In1/ai0").then(|| hertzforge_hal::Teds::decode(43 | 3021 << 14).unwrap()))
    }
}

#[test]
fn the_corrected_station_forwards_a_sensors_teds() {
    let mut b = CalibratedBackend::new(Box::new(Recorder), plan(&[]));
    assert_eq!(
        b.read_teds("In1/ai0").unwrap().map(|t| t.model_number),
        Some(3021),
        "the corrected station swallowed the sensor's TEDS"
    );
    assert_eq!(b.read_teds("In1/ai1").unwrap(), None);
}

// ---------------------------------------------------------------------------
// The station's records and policy
// ---------------------------------------------------------------------------

fn devices() -> Vec<Device> {
    vec![
        Device {
            device_id: "Out1".into(),
            product: "NI 9263".into(),
            serial: "1A".into(),
        },
        Device {
            device_id: "In1".into(),
            product: "NI 9234".into(),
            serial: "2B".into(),
        },
    ]
}

fn d(s: &str) -> Date {
    Date::parse(s).unwrap()
}

fn record(gain: f64) -> Record {
    let m = Measurement {
        reference: Some(4.0),
        station: 4.0,
        error: 0.0,
        terms: vec![Term::rectangular("meter", 0.00015)],
        expanded: 0.000_17,
        tur: Some(28.0),
        verdict: Verdict::Pass,
    };
    Record {
        format: RECORD_FORMAT.into(),
        record_id: "cal-1".into(),
        kind: Kind::Calibration,
        date: d("2026-12-15"),
        written_at: "2026-12-15T12:00:00Z".into(),
        operator: String::new(),
        ambient_c: None,
        warm_up_min: None,
        procedure: Procedure {
            name: "p".into(),
            version: "1".into(),
            software: "t".into(),
        },
        station: Station {
            backend: "hertzforge-hal-ni".into(),
            devices: devices(),
            rate_hz: None,
            driver: String::new(),
        },
        references: vec![],
        acknowledgment: None,
        decision_rule: DecisionRule::default(),
        points: vec![Point {
            channel: ch("In1", "ai0", Direction::Input),
            quantity: Quantity::DcVoltage,
            range_v: 5.0,
            coupling: Some(Coupling::Dc),
            hz: None,
            nominal: 4.0,
            tolerance: Some(Tolerance::symmetric(0.0048, "spec")),
            as_found: m,
            as_left: None,
        }],
        corrections: vec![ChannelCorrection {
            channel: ch("In1", "ai0", Direction::Input),
            range_v: 5.0,
            coupling: Some(Coupling::Dc),
            correction: Correction {
                gain,
                offset_v: 0.0005,
            },
            rate_hz: None,
            gain_per_hz: None,
            replaces: None,
        }],
        interval_days: 365,
        due_on: Some(d("2027-12-15")),
        statements: vec![],
    }
}

fn folder(name: &str, policy: Option<&str>, records: &[Record]) -> std::path::PathBuf {
    let root = std::env::temp_dir().join(format!("hf-station-cal-{}-{name}", std::process::id()));
    let _ = std::fs::remove_dir_all(&root);
    std::fs::create_dir_all(&root).unwrap();
    if let Some(p) = policy {
        std::fs::write(root.join(POLICY_FILE), p).unwrap();
    }
    for r in records {
        hertzforge_calibration::store::write_new(&hertzforge_calibration::store::dir(&root), r)
            .unwrap();
    }
    root
}

const INPUTS: [&str; 2] = ["In1/ai0", "In1/ai1"];
const OUTPUTS: [&str; 1] = ["Out1/ao0"];

fn resolve(
    root: &std::path::Path,
    today: &str,
) -> Result<
    (
        hertzforge_station::calibration::CalibrationStamp,
        Option<CorrectionPlan>,
    ),
    StationBuildError,
> {
    let i: Vec<String> = INPUTS.iter().map(|s| s.to_string()).collect();
    let o: Vec<String> = OUTPUTS.iter().map(|s| s.to_string()).collect();
    resolve_at(root, &devices(), &i, &o, d(today))
}

#[test]
fn a_matching_record_puts_its_corrections_in_force() {
    let root = folder("match", None, &[record(1.0004)]);
    let (stamp, plan) = resolve(&root, "2027-01-10").unwrap();
    assert_eq!(stamp.assessment.state, State::Current);
    assert!(stamp.corrections_applied);
    assert_eq!(stamp.corrections.len(), 1);
    assert_eq!(stamp.sha256.as_ref().map(String::len), Some(64));
    assert!(plan.is_some());
    let json = serde_json::to_value(&stamp).unwrap();
    assert_eq!(json["state"], "current");
    assert_eq!(json["record_id"], "cal-1");
    assert_eq!(json["enforce"], "warn");
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn with_no_records_a_station_warns_and_is_built_uncorrected() {
    let root = folder("none", None, &[]);
    let (stamp, plan) = resolve(&root, "2027-01-10").unwrap();
    assert_eq!(stamp.assessment.state, State::NotCalibrated);
    assert!(!stamp.corrections_applied && plan.is_none());
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn a_policy_that_refuses_refuses_an_expired_station_and_names_why() {
    let root = folder(
        "refuse",
        Some(r#"{"enforce": "refuse"}"#),
        &[record(1.0004)],
    );
    resolve(&root, "2027-12-15").expect("in date through its due date");
    match resolve(&root, "2027-12-16") {
        Err(StationBuildError::Calibration(why)) => assert!(why.contains("expired"), "{why}"),
        other => panic!(
            "an expired station was not refused: {:?}",
            other.map(|r| r.0.words)
        ),
    }
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn a_policy_file_that_cannot_be_read_refuses_the_station_rather_than_defaulting() {
    let root = folder("badpolicy", Some(r#"{"enforce": "sometimes"}"#), &[]);
    assert!(matches!(
        resolve(&root, "2027-01-10"),
        Err(StationBuildError::Calibration(_))
    ));
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn a_record_with_a_correction_too_large_is_not_applied_and_the_station_is_refused() {
    let root = folder("toolarge", None, &[record(1.05)]);
    match resolve(&root, "2027-01-10") {
        Err(StationBuildError::Calibration(why)) => {
            assert!(why.contains("beyond what a correction may be"), "{why}")
        }
        other => panic!("a 5 % correction was taken: {:?}", other.map(|r| r.0.words)),
    }
    std::fs::remove_dir_all(root).unwrap();
}

#[test]
fn corrections_can_be_switched_off_and_the_stamp_says_so() {
    let root = folder(
        "off",
        Some(r#"{"apply_corrections": false}"#),
        &[record(1.0004)],
    );
    let (stamp, plan) = resolve(&root, "2027-01-10").unwrap();
    assert!(!stamp.corrections_applied && plan.is_none());
    assert_eq!(
        stamp.corrections.len(),
        1,
        "the record's corrections are still listed"
    );
    assert_eq!(stamp.enforce, Enforce::Warn);
    std::fs::remove_dir_all(root).unwrap();
}

/// A station built for its own calibration is raw: an expired station under a
/// refusing policy is built, its stamp still says expired and carries the
/// corrections the record set, and none is applied. Outside `build_raw` the same
/// station is refused again.
#[test]
fn a_station_built_for_its_own_calibration_is_raw_and_not_refused() {
    let root = folder("raw", Some(r#"{"enforce": "refuse"}"#), &[record(1.0004)]);
    let (stamp, plan) =
        hertzforge_station::calibration::build_raw(|| resolve(&root, "2027-12-16")).unwrap();
    assert_eq!(stamp.assessment.state, State::Expired);
    assert!(!stamp.corrections_applied && plan.is_none());
    assert_eq!(
        stamp.corrections.len(),
        1,
        "the corrections in force are named"
    );
    assert!(
        resolve(&root, "2027-12-16").is_err(),
        "raw only inside build_raw"
    );
    let big = folder("raw-big", None, &[record(1.05)]);
    assert!(hertzforge_station::calibration::build_raw(|| resolve(&big, "2027-01-10")).is_ok());
    std::fs::remove_dir_all(root).unwrap();
    std::fs::remove_dir_all(big).unwrap();
}
