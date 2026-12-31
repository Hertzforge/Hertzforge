//! The procedure against a simulated station whose outputs and inputs carry a
//! known gain and offset error, and a simulated meter on the node: the errors are
//! found within their uncertainty, corrected, and left inside tolerance; nothing is
//! driven before the acknowledgment; an interruption zeroes the drive and asks for
//! the acknowledgment again; a broken channel is not corrected; a device with no
//! specification asks for limits; a quick check stays at or under 1.0 V.

mod common;

use common::{d, meter};
use hertzforge_calibration::correction::Correction;
use hertzforge_calibration::procedure::*;
use hertzforge_calibration::record::{
    ChannelCorrection, ChannelRef, Device, Direction, Kind, Quantity, Reference, Station,
};
use hertzforge_calibration::spec::{self, Coupling, Function, Spec};
use hertzforge_calibration::uncertainty::Verdict;
use std::collections::HashMap;

fn ch(dev: &str, name: &str, direction: Direction) -> ChannelRef {
    ChannelRef {
        device_id: dev.into(),
        channel: name.into(),
        direction,
    }
}

fn ao(n: u32) -> ChannelRef {
    ch("Mod2", &format!("ao{n}"), Direction::Output)
}

fn ai(n: u32) -> ChannelRef {
    ch("Mod1", &format!("ai{n}"), Direction::Input)
}

/// A station with a true gain and offset on every channel. Every input is on the
/// node of the output driven, and so is the meter.
struct Sim {
    truth: HashMap<ChannelRef, (f64, f64)>,
    driven: Option<(ChannelRef, Drive)>,
    /// Every drive asked for, in order, with the acknowledgment state at the time.
    log: Vec<(ChannelRef, Drive)>,
    zeros: usize,
    fail_on_drive: Option<usize>,
    /// The range each input is on.
    ranges: HashMap<ChannelRef, f64>,
    /// Added to every input's gain on a range under 5 V.
    small_range_gain: f64,
}

impl Sim {
    fn new(truth: &[(ChannelRef, f64, f64)]) -> Sim {
        Sim {
            truth: truth
                .iter()
                .map(|(c, g, o)| (c.clone(), (*g, *o)))
                .collect(),
            driven: None,
            log: Vec::new(),
            zeros: 0,
            fail_on_drive: None,
            ranges: HashMap::new(),
            small_range_gain: 0.0,
        }
    }

    fn gain_offset(&self, c: &ChannelRef) -> (f64, f64) {
        self.truth.get(c).copied().unwrap_or((1.0, 0.0))
    }

    /// The node: DC volts, or AC volts rms, and the DC under the sine.
    fn node(&self) -> (f64, f64) {
        match &self.driven {
            None => (0.0, 0.0),
            Some((o, Drive::Dc { volts })) => {
                let (g, off) = self.gain_offset(o);
                (g * volts + off, 0.0)
            }
            Some((o, Drive::Sine { peak_v, .. })) => {
                let (g, off) = self.gain_offset(o);
                (off, g * peak_v / std::f64::consts::SQRT_2)
            }
        }
    }
}

impl StationIo for Sim {
    fn set_ranges(&mut self, ranges: &[(ChannelRef, f64)]) -> Result<(), String> {
        self.ranges = ranges.iter().cloned().collect();
        Ok(())
    }

    fn drive(&mut self, output: &ChannelRef, drive: Drive, _settle_s: f64) -> Result<(), String> {
        if self.fail_on_drive == Some(self.log.len()) {
            self.fail_on_drive = None;
            return Err("the station stopped".into());
        }
        self.log.push((output.clone(), drive));
        self.driven = Some((output.clone(), drive));
        Ok(())
    }

    fn zero(&mut self) -> Result<(), String> {
        self.zeros += 1;
        self.driven = None;
        Ok(())
    }

    fn read_inputs(&mut self, inputs: &[ChannelRef], _w: f64) -> Result<Vec<InputStats>, String> {
        let (dc, ac) = self.node();
        Ok(inputs
            .iter()
            .map(|i| {
                let (mut g, o) = self.gain_offset(i);
                if self.ranges.get(i).is_some_and(|r| *r < 5.0) {
                    g += self.small_range_gain;
                }
                let mean = g * dc + o;
                let rms = g * ac;
                InputStats {
                    mean,
                    rms_ac: rms,
                    block_means: vec![mean; 8],
                    block_rms: vec![rms; 8],
                }
            })
            .collect())
    }
}

/// A meter that reads the node exactly (its own error is its specification's).
struct Meter<'a> {
    station: &'a std::cell::RefCell<Sim>,
    function: Option<Function>,
}

impl MeterIo for Meter<'_> {
    fn configure(&mut self, function: Function, _range: Option<f64>) -> Result<(), String> {
        self.function = Some(function);
        Ok(())
    }

    fn read(&mut self) -> Result<f64, String> {
        let (dc, ac) = self.station.borrow().node();
        match self.function {
            Some(Function::DcVoltage) => Ok(dc),
            Some(Function::AcVoltage) => Ok(ac),
            _ => Err("not configured".into()),
        }
    }
}

/// The station's handles, shared between the station and the meter.
struct Bench {
    sim: std::cell::RefCell<Sim>,
}

struct StationHandle<'a>(&'a std::cell::RefCell<Sim>);

impl StationIo for StationHandle<'_> {
    fn set_ranges(&mut self, r: &[(ChannelRef, f64)]) -> Result<(), String> {
        self.0.borrow_mut().set_ranges(r)
    }
    fn drive(&mut self, o: &ChannelRef, d: Drive, s: f64) -> Result<(), String> {
        self.0.borrow_mut().drive(o, d, s)
    }
    fn zero(&mut self) -> Result<(), String> {
        self.0.borrow_mut().zero()
    }
    fn read_inputs(&mut self, i: &[ChannelRef], w: f64) -> Result<Vec<InputStats>, String> {
        self.0.borrow_mut().read_inputs(i, w)
    }
}

fn input(mode: Mode, inputs: Vec<PlanChannel>) -> PlanInput {
    PlanInput {
        mode,
        outputs: vec![
            PlanChannel {
                channel: ao(0),
                product: "NI 9263".into(),
                range_v: 10.0,
                coupling: None,
            },
            PlanChannel {
                channel: ao(1),
                product: "NI 9263".into(),
                range_v: 10.0,
                coupling: None,
            },
        ],
        inputs,
        specs: spec::built_in(),
        meter_spec: Some(meter()),
        source: None,
        rate_hz: None,
    }
}

fn dc_inputs(n: u32) -> Vec<PlanChannel> {
    (0..n)
        .map(|i| PlanChannel {
            channel: ai(i),
            product: "NI 9234".into(),
            range_v: 5.0,
            coupling: Some(Coupling::Dc),
        })
        .collect()
}

/// Walk the session to its end, answering each step as an operator would.
fn walk(s: &mut Session, bench: &Bench, accept: bool) {
    let mut station = StationHandle(&bench.sim);
    let mut meter = Meter {
        station: &bench.sim,
        function: None,
    };
    for _ in 0..10_000 {
        match s.waiting() {
            Waiting::Finished => return,
            Waiting::Acknowledgment { statements } => s
                .acknowledge("operator", "2026-12-15T10:00:00Z", &statements)
                .unwrap(),
            Waiting::Limits { product } => s.enter_limits(&product, 0.1, 0.1).unwrap(),
            Waiting::Connection { .. } => s.confirm().unwrap(),
            Waiting::Review { .. } => {
                s.review(accept).unwrap();
            }
            Waiting::Nothing => {
                s.run_next(&mut station, &mut meter).unwrap();
            }
        }
    }
    panic!("the session never finished");
}

fn meta() -> RecordMeta {
    RecordMeta {
        record_id: "2026-12-15_cal".into(),
        date: d("2026-12-15"),
        written_at: "2026-12-15T12:00:00Z".into(),
        operator: "operator".into(),
        ambient_c: Some(22.0),
        warm_up_min: Some(30.0),
        software: "test".into(),
        station: Station {
            backend: "sim".into(),
            devices: vec![
                Device {
                    device_id: "Mod1".into(),
                    product: "NI 9234".into(),
                    serial: "A".into(),
                },
                Device {
                    device_id: "Mod2".into(),
                    product: "NI 9263".into(),
                    serial: "B".into(),
                },
            ],
            rate_hz: None,
            driver: String::new(),
        },
        reference: Reference {
            identity: "EXAMPLE,METER,1,1".into(),
            model: "Example 6.5-digit meter".into(),
            serial: "1".into(),
            calibrated_on: Some(d("2026-06-01")),
            due_on: Some(d("2027-06-01")),
            certificate: "C-1".into(),
        },
        interval_days: 365,
    }
}

/// Two outputs and three inputs miscalibrated: each error found within its
/// uncertainty, corrected on acceptance, and left inside tolerance.
#[test]
fn a_known_miscalibration_is_found_corrected_and_left_in_tolerance() {
    let truth = [
        (ao(0), 1.003, 0.004),
        (ao(1), 0.9975, -0.006),
        (ai(0), 1.002, 0.002),
        (ai(1), 0.997, -0.003),
        (ai(2), 1.0015, 0.0015),
    ];
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&truth)),
    };
    let mut s = Session::new(input(Mode::Calibrate, dc_inputs(3)), &[], Timing::default()).unwrap();
    walk(&mut s, &bench, true);
    let rec = s.record(meta()).unwrap();
    assert_eq!(rec.kind, Kind::Calibration);
    // Each found error matches the truth at its nominal, within the expanded U.
    for p in rec
        .points
        .iter()
        .filter(|p| p.quantity == Quantity::DcVoltage)
    {
        let (g, o) = truth
            .iter()
            .find(|t| t.0 == p.channel)
            .map(|t| (t.1, t.2))
            .unwrap();
        let want = match p.channel.direction {
            Direction::Output => (g - 1.0) * p.nominal + o,
            Direction::Input => (g - 1.0) * p.nominal + o,
        };
        let got = p.as_found.error;
        let slack = p.as_found.expanded + 1e-3 * want.abs();
        assert!(
            (got - want).abs() <= slack + 2e-3,
            "{}/{} at {}: found {got}, true {want}",
            p.channel.device_id,
            p.channel.channel,
            p.nominal
        );
    }
    // Corrected and left inside tolerance.
    assert_eq!(rec.corrections.len(), 5, "{:?}", rec.corrections);
    for c in &rec.corrections {
        let (g, o) = truth
            .iter()
            .find(|t| t.0 == c.channel)
            .map(|t| (t.1, t.2))
            .unwrap();
        assert!((c.correction.gain - g).abs() < 2e-4, "{:?} {g}", c);
        assert!((c.correction.offset_v - o).abs() < 2e-3, "{:?} {o}", c);
    }
    let dc: Vec<_> = rec
        .points
        .iter()
        .filter(|p| p.quantity == Quantity::DcVoltage)
        .collect();
    assert!(!dc.is_empty());
    for p in dc {
        let left = p.as_left.as_ref().expect("an as-left on every DC point");
        assert!(left.verdict.is_pass(), "{p:?}");
        assert!(left.error.abs() < p.as_found.error.abs() + 1e-9, "{p:?}");
    }
    assert!(rec.due_on.is_some());
    assert_eq!(
        rec.acknowledgment.as_ref().unwrap().statements,
        ACKNOWLEDGMENT
    );
}

/// Before the acknowledgment the station is never driven: not by the session's
/// own steps, and not by asking it to measure early.
#[test]
fn nothing_is_driven_before_the_acknowledgment() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[])),
    };
    let mut s = Session::new(input(Mode::Calibrate, dc_inputs(1)), &[], Timing::default()).unwrap();
    let mut station = StationHandle(&bench.sim);
    let mut meter = Meter {
        station: &bench.sim,
        function: None,
    };
    assert!(matches!(s.waiting(), Waiting::Acknowledgment { .. }));
    assert!(s.run_next(&mut station, &mut meter).is_err());
    assert!(
        s.confirm().is_err(),
        "no connection before the acknowledgment"
    );
    // A wrong or partial acknowledgment is refused.
    assert!(s
        .acknowledge("operator", "t", &[ACKNOWLEDGMENT[0].to_owned()])
        .is_err());
    assert!(s
        .acknowledge(
            "operator",
            "t",
            &[
                ACKNOWLEDGMENT[0].to_owned(),
                "The amplifier is on.".to_owned()
            ]
        )
        .is_err());
    assert!(
        bench.sim.borrow().log.is_empty(),
        "driven before the acknowledgment"
    );
}

/// An interruption zeroes the drive, goes back to the start of the channel it was
/// on, and asks for the acknowledgment again before driving.
#[test]
fn an_interruption_zeroes_the_drive_and_asks_for_the_acknowledgment_again() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[])),
    };
    let mut s = Session::new(input(Mode::Verify, dc_inputs(1)), &[], Timing::default()).unwrap();
    let mut station = StationHandle(&bench.sim);
    let mut meter = Meter {
        station: &bench.sim,
        function: None,
    };
    s.acknowledge("operator", "t", &ACKNOWLEDGMENT.map(String::from))
        .unwrap();
    s.confirm().unwrap();
    s.run_next(&mut station, &mut meter).unwrap();
    s.run_next(&mut station, &mut meter).unwrap();
    assert_eq!(s.points().len(), 2);
    s.interrupt(&mut station).unwrap();
    assert_eq!(bench.sim.borrow().zeros, 1);
    assert!(bench.sim.borrow().driven.is_none());
    assert!(matches!(s.waiting(), Waiting::Acknowledgment { .. }));
    assert!(
        s.points().is_empty(),
        "the channel's points are taken again"
    );
    let before = bench.sim.borrow().log.len();
    assert!(s.run_next(&mut station, &mut meter).is_err());
    assert_eq!(bench.sim.borrow().log.len(), before);
    s.acknowledge("operator", "t", &ACKNOWLEDGMENT.map(String::from))
        .unwrap();
    assert!(matches!(s.waiting(), Waiting::Connection { .. }));
}

/// A station failure in a step is an interruption too.
#[test]
fn a_failed_step_zeroes_the_drive_and_needs_the_acknowledgment() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[])),
    };
    bench.sim.borrow_mut().fail_on_drive = Some(1);
    let mut s = Session::new(input(Mode::Verify, vec![]), &[], Timing::default()).unwrap();
    let mut station = StationHandle(&bench.sim);
    let mut meter = Meter {
        station: &bench.sim,
        function: None,
    };
    s.acknowledge("operator", "t", &ACKNOWLEDGMENT.map(String::from))
        .unwrap();
    s.confirm().unwrap();
    s.run_next(&mut station, &mut meter).unwrap();
    assert!(s.run_next(&mut station, &mut meter).is_err());
    assert_eq!(bench.sim.borrow().zeros, 1);
    assert!(!s.acknowledged());
}

/// An error past the tolerance fails, and a channel past the correction bounds is
/// not corrected: a correction cannot fix a broken channel.
#[test]
fn a_broken_channel_fails_and_is_not_corrected() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[(ao(0), 1.05, 0.0), (ao(1), 1.0, 0.0)])),
    };
    let mut s = Session::new(input(Mode::Calibrate, vec![]), &[], Timing::default()).unwrap();
    walk(&mut s, &bench, true);
    let rec = s.record(meta()).unwrap();
    assert!(rec
        .points
        .iter()
        .filter(|p| p.channel == ao(0)
            && p.nominal.abs() > 1.0
            && p.quantity == Quantity::DcVoltage)
        .all(|p| p.verdict() == Verdict::Fail));
    assert!(rec.corrections.iter().all(|c| c.channel != ao(0)));
    let refused = s.proposals().iter().find(|p| p.channel == ao(0)).unwrap();
    assert!(refused.correction.is_none());
    assert!(
        refused.reason.contains("not corrected"),
        "{}",
        refused.reason
    );
    assert!(!rec.passed());
}

/// A channel well inside tolerance gets no correction proposed.
#[test]
fn a_good_channel_is_left_alone() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[(ao(0), 1.00001, 0.00002)])),
    };
    let mut s = Session::new(input(Mode::Calibrate, vec![]), &[], Timing::default()).unwrap();
    walk(&mut s, &bench, true);
    let p = s.proposals().iter().find(|p| p.channel == ao(0)).unwrap();
    assert!(p.correction.is_none(), "{p:?}");
    assert!(p.reason.contains("no correction proposed"), "{}", p.reason);
}

/// Declined corrections are not written, and the as-left equals the as-found.
#[test]
fn declined_corrections_change_nothing() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[(ao(0), 1.003, 0.004)])),
    };
    let mut s = Session::new(input(Mode::Calibrate, vec![]), &[], Timing::default()).unwrap();
    walk(&mut s, &bench, false);
    let rec = s.record(meta()).unwrap();
    assert!(rec.corrections.is_empty());
    for p in rec
        .points
        .iter()
        .filter(|p| p.channel == ao(0) && p.as_left.is_some())
    {
        assert!((p.as_left.as_ref().unwrap().error - p.as_found.error).abs() < 1e-12);
    }
}

/// The corrections in force are used for the as-found: a station already
/// corrected is found in tolerance.
#[test]
fn the_corrections_in_force_shape_the_as_found() {
    let truth = [(ao(0), 1.003, 0.004)];
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&truth)),
    };
    let in_force = [ChannelCorrection {
        channel: ao(0),
        range_v: 10.0,
        coupling: None,
        correction: Correction {
            gain: 1.003,
            offset_v: 0.004,
        },
        rate_hz: None,
        gain_per_hz: None,
        replaces: None,
    }];
    let mut s = Session::new(input(Mode::Verify, vec![]), &in_force, Timing::default()).unwrap();
    walk(&mut s, &bench, true);
    let rec = s.record(meta()).unwrap();
    assert_eq!(rec.kind, Kind::Verification);
    assert!(rec.corrections.is_empty(), "a verification changes nothing");
    for p in rec
        .points
        .iter()
        .filter(|p| p.channel == ao(0) && p.quantity == Quantity::DcVoltage)
    {
        assert!(p.as_found.error.abs() < 1e-9, "{p:?}");
    }
}

/// An input that takes only AC is calibrated for gain at 1 kHz, with its TUR stated.
#[test]
fn an_ac_only_input_takes_the_1_khz_gain_path() {
    let mut iepe = Spec::from_json(
        r#"{"format": "hertzforge-spec/1", "model": "Example IEPE input", "role": "input",
            "source": "test", "interval_days": 365,
            "lines": [{"function": "ac_voltage", "range_v": 5, "f_lo_hz": 10, "f_hi_hz": 20000,
                       "pct_reading": 0.1, "pct_range": 0.0}]}"#,
    )
    .unwrap();
    iepe.input_impedance_ohm = Some(300e3);
    let mut inp = input(
        Mode::Calibrate,
        vec![PlanChannel {
            channel: ai(0),
            product: "Example IEPE input".into(),
            range_v: 5.0,
            coupling: Some(Coupling::Ac),
        }],
    );
    inp.specs.push(iepe);
    let truth = [(ai(0), 1.004, 0.0)];
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&truth)),
    };
    let mut s = Session::new(inp, &[], Timing::default()).unwrap();
    assert!(s.plan().notes.iter().any(|n| n.contains("gain only")));
    walk(&mut s, &bench, true);
    let rec = s.record(meta()).unwrap();
    let pts: Vec<_> = rec.points.iter().filter(|p| p.channel == ai(0)).collect();
    assert!(pts
        .iter()
        .all(|p| p.quantity == Quantity::AcVoltage && p.hz == Some(1000.0)));
    let tur = pts[0].as_found.tur.unwrap();
    assert!(tur < 4.0, "the AC TUR is stated, and low: {tur}");
    let c = rec.corrections.iter().find(|c| c.channel == ai(0)).unwrap();
    assert!((c.correction.gain - 1.004).abs() < 1e-6, "{c:?}");
    assert_eq!(c.correction.offset_v, 0.0);
}

/// A device with no specification file asks for limits first, and the record says
/// they were entered.
#[test]
fn a_device_with_no_specification_asks_for_limits() {
    let mut inp = input(Mode::Verify, vec![]);
    inp.specs.retain(|s| s.model != "NI 9263");
    let mut s = Session::new(inp, &[], Timing::default()).unwrap();
    assert_eq!(s.plan().missing_specs, ["NI 9263"]);
    assert!(matches!(s.waiting(), Waiting::Limits { .. }));
    assert!(s.enter_limits("NI 9234", 0.1, 0.1).is_err());
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[])),
    };
    walk(&mut s, &bench, true);
    let rec = s.record(meta()).unwrap();
    let t = rec.points[0].tolerance.as_ref().unwrap();
    assert!(t.source.contains("entered by the operator"), "{}", t.source);
    assert!(rec.statements.iter().any(|s| s.contains("Limits entered")));
}

/// A quick check never drives past 1.0 V, needs no acknowledgment, judges nothing
/// and writes no record.
#[test]
fn a_quick_check_stays_at_or_under_one_volt() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[(ao(0), 1.003, 0.004)])),
    };
    let mut s = Session::new(
        input(Mode::QuickCheck, dc_inputs(2)),
        &[],
        Timing::default(),
    )
    .unwrap();
    assert!(!s
        .plan()
        .steps
        .iter()
        .any(|st| matches!(st, Step::Acknowledge)));
    walk(&mut s, &bench, true);
    let log = &bench.sim.borrow().log;
    assert!(!log.is_empty());
    assert!(
        log.iter().all(|(_, d)| d.peak() <= QUICK_LIMIT_V + 1e-12),
        "{log:?}"
    );
    assert!(s
        .points()
        .iter()
        .all(|p| p.verdict() == Verdict::Indication));
    assert!(s.record(meta()).is_err());
}

/// The plan asks for the meter's specification for a calibration, and orders
/// outputs before inputs with the acknowledgment first.
#[test]
fn the_plan_has_its_order_and_needs() {
    let mut inp = input(Mode::Calibrate, dc_inputs(4));
    let p = plan(&inp).unwrap();
    assert_eq!(p.steps[0], Step::Acknowledge);
    let first_input = p
        .steps
        .iter()
        .position(|s| matches!(s, Step::Connect { inputs, .. } if !inputs.is_empty()))
        .unwrap();
    let last_output = p
        .steps
        .iter()
        .rposition(|s| matches!(s, Step::Connect { inputs, .. } if inputs.is_empty()))
        .unwrap();
    assert!(last_output < first_input);
    // One group of four on one node.
    match &p.steps[first_input] {
        Step::Connect { inputs, .. } => assert_eq!(inputs.len(), 4),
        _ => unreachable!(),
    }
    inp.meter_spec = None;
    assert!(plan(&inp).unwrap_err().contains("specification"));
    inp.mode = Mode::QuickCheck;
    assert!(plan(&inp).is_ok());
}

/// An output with a rated current feeds only as many inputs as it can.
#[test]
fn the_fan_out_follows_the_output_current() {
    let mut inp = input(Mode::Verify, dc_inputs(4));
    for s in &mut inp.specs {
        if s.model == "NI 9263" {
            s.output_current_a = Some(1e-5);
        }
        if s.model == "NI 9234" {
            s.input_impedance_ohm = Some(305e3);
        }
    }
    // 10 µA into 305 kΩ at 4 V feeds 0.76 inputs: one at a time.
    let p = plan(&inp).unwrap();
    let groups: Vec<usize> = p
        .steps
        .iter()
        .filter_map(|s| match s {
            Step::Connect { inputs, .. } if !inputs.is_empty() => Some(inputs.len()),
            _ => None,
        })
        .collect();
    assert_eq!(groups, [1, 1, 1, 1]);
    assert!(p.notes.iter().any(|n| n.contains("at a time")));
}

#[test]
fn every_output_point_is_measured_again_as_left_ac_too() {
    let p = plan(&input(Mode::Calibrate, dc_inputs(2))).unwrap();
    for o in [ao(0), ao(1)] {
        let levels = |pass: Pass| -> Vec<(Quantity, String)> {
            p.steps
                .iter()
                .filter_map(|s| match s {
                    Step::Measure(l) if l.pass == pass && l.targets == vec![o.clone()] => {
                        Some((l.quantity, format!("{:.6}", l.nominal)))
                    }
                    _ => None,
                })
                .collect()
        };
        let found = levels(Pass::AsFound);
        assert!(
            found.iter().any(|(q, _)| *q == Quantity::AcVoltage),
            "{found:?}"
        );
        assert_eq!(found, levels(Pass::AsLeft), "{o:?}");
    }
}

/// A meter that goes on reading its last function's level for a while after a change.
struct SlowMeter<'a> {
    meter: Meter<'a>,
    /// How much of the old level is left, halved at each reading; `1.0` never settles.
    left: f64,
    keeps: f64,
}

impl MeterIo for SlowMeter<'_> {
    fn configure(&mut self, function: Function, range: Option<f64>) -> Result<(), String> {
        if self.meter.function != Some(function) {
            self.left = 9.0;
        }
        self.meter.configure(function, range)
    }

    fn read(&mut self) -> Result<f64, String> {
        self.left *= -self.keeps;
        Ok(self.meter.read()? + self.left)
    }
}

fn walk_slowly(keeps: f64) -> Result<Session, String> {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[])),
    };
    let mut station = StationHandle(&bench.sim);
    let mut meter = SlowMeter {
        meter: Meter {
            station: &bench.sim,
            function: None,
        },
        left: 0.0,
        keeps,
    };
    let mut s = Session::new(input(Mode::Verify, vec![]), &[], Timing::default())?;
    loop {
        match s.waiting() {
            Waiting::Finished => return Ok(s),
            Waiting::Acknowledgment { statements } => {
                s.acknowledge("operator", "2026-12-15T10:00:00Z", &statements)?;
            }
            Waiting::Connection { .. } => s.confirm()?,
            Waiting::Nothing => {
                s.run_next(&mut station, &mut meter)?;
            }
            w => panic!("{w:?}"),
        }
    }
}

/// A meter still settling after a change from DC to AC is waited for, and one that never
/// settles is named rather than averaged.
#[test]
fn a_point_waits_for_the_meter_to_settle() {
    let s = walk_slowly(0.5).unwrap();
    for p in s.points() {
        assert!(p.as_found.error.abs() < 2e-3, "{p:?}");
    }
    let e = walk_slowly(1.0).err().unwrap();
    assert!(e.contains("did not settle"), "{e}");
}

fn two_ranges() -> PlanInput {
    let mut inp = input(Mode::Calibrate, Vec::new());
    for range_v in [10.0, 1.0] {
        for i in 0..2 {
            inp.inputs.push(PlanChannel {
                channel: ai(i),
                product: "DT9837A".into(),
                range_v,
                coupling: Some(Coupling::Dc),
            });
        }
    }
    inp
}

/// Each range is calibrated on its own, on the one connection, and the inputs are on their
/// largest range for every level not meant for them.
#[test]
fn an_input_with_two_ranges_is_corrected_on_each() {
    let mut sim = Sim::new(&[(ai(0), 0.994, 0.0), (ai(1), 0.994, 0.0)]);
    sim.small_range_gain = 0.002;
    let bench = Bench {
        sim: std::cell::RefCell::new(sim),
    };
    let mut s = Session::new(two_ranges(), &[], Timing::default()).unwrap();
    let connections = s
        .plan()
        .steps
        .iter()
        .filter(|s| matches!(s, Step::Connect { .. }))
        .count();
    assert_eq!(connections, 3, "two outputs, then the inputs once");
    walk(&mut s, &bench, true);
    let rec = s.record(meta()).unwrap();
    for (range, gain) in [(10.0, 0.994), (1.0, 0.996)] {
        for i in 0..2 {
            let c = rec
                .correction_for(&ai(i), range, Some(Coupling::Dc))
                .unwrap();
            assert!((c.gain - gain).abs() < 1e-6, "{range} V: {c:?}");
        }
    }
    let of = |r: f64| {
        rec.points
            .iter()
            .filter(move |p| p.range_v == r && p.channel == ai(0))
    };
    assert_eq!((of(10.0).count(), of(1.0).count()), (5, 5));
    for p in rec
        .points
        .iter()
        .filter(|p| p.channel.direction == Direction::Input)
    {
        assert!(p.as_left.as_ref().unwrap().verdict.is_pass(), "{p:?}");
    }

    let mut quick = two_ranges();
    quick.mode = Mode::QuickCheck;
    let q = plan(&quick).unwrap();
    assert!(q.steps.iter().all(|s| match s {
        Step::Measure(l) => l.range_v == 10.0,
        _ => true,
    }));
}

#[test]
fn an_output_level_leaves_the_inputs_on_their_largest_range() {
    let bench = Bench {
        sim: std::cell::RefCell::new(Sim::new(&[])),
    };
    let mut s = Session::new(two_ranges(), &[], Timing::default()).unwrap();
    let mut station = StationHandle(&bench.sim);
    let mut meter = Meter {
        station: &bench.sim,
        function: None,
    };
    if let Waiting::Acknowledgment { statements } = s.waiting() {
        s.acknowledge("operator", "2026-12-15T10:00:00Z", &statements)
            .unwrap();
    }
    s.confirm().unwrap();
    s.run_next(&mut station, &mut meter).unwrap();
    assert_eq!(bench.sim.borrow().ranges[&ai(0)], 10.0);
}

/// A gain measured at one sample rate is carried to another by the device's own figure, and
/// the record keeps both, with the rate its points were measured at.
#[test]
fn a_correction_keeps_its_rate_and_follows_the_gain_to_another() {
    let truth = |hz: f64| 1.0 - 0.00543 - 2.42e-7 * (hz - 46_875.0);
    let at = |hz: f64, mode: Mode, in_force: &[ChannelCorrection]| {
        let bench = Bench {
            sim: std::cell::RefCell::new(Sim::new(&[(ai(0), truth(hz), 0.0)])),
        };
        let mut inp = two_ranges();
        inp.inputs.truncate(1);
        inp.mode = mode;
        inp.rate_hz = Some(hz);
        let mut s = Session::new(inp, in_force, Timing::default()).unwrap();
        walk(&mut s, &bench, true);
        s.record(meta()).unwrap()
    };
    let cal = at(46_875.0, Mode::Calibrate, &[]);
    assert_eq!(cal.station.rate_hz, Some(46_875.0));
    assert_eq!(cal.corrections[0].rate_hz, Some(46_875.0));
    assert_eq!(cal.corrections[0].gain_per_hz, Some(-2.42e-7));
    for hz in [12_800.0, 51_200.0] {
        let v = at(hz, Mode::Verify, &cal.corrections);
        for p in v.points.iter().filter(|p| p.channel == ai(0)) {
            assert!(p.as_found.error.abs() < 1e-6, "{hz} Hz: {p:?}");
        }
    }

    let mut wrong = cal.clone();
    wrong.corrections[0].rate_hz = None;
    assert!(wrong.check().unwrap_err().contains("sample rate"));
}

/// A record is all a run is corrected by, so a calibration that finds a channel good, or
/// whose new correction is declined, writes the correction it was good with, at the rate it
/// was measured at now.
#[test]
fn a_correction_that_is_still_good_is_kept_in_the_new_record() {
    let hz = 46_875.0;
    let old = |c: ChannelRef, range_v: f64, coupling, gain| ChannelCorrection {
        channel: c,
        range_v,
        coupling,
        correction: Correction {
            gain,
            offset_v: 0.0,
        },
        rate_hz: None,
        gain_per_hz: None,
        replaces: None,
    };
    let dc = Some(Coupling::Dc);
    // The output and the 10 V range are as they were; the 1 V range was never corrected.
    let in_force = [old(ao(0), 10.0, None, 1.002), old(ai(0), 10.0, dc, 0.994)];
    let run = |accept: bool, in_force: &[ChannelCorrection]| {
        let mut sim = Sim::new(&[(ao(0), 1.002, 0.0), (ai(0), 0.994, 0.0)]);
        sim.small_range_gain = 0.002;
        let bench = Bench {
            sim: std::cell::RefCell::new(sim),
        };
        let mut inp = two_ranges();
        inp.inputs.retain(|c| c.channel == ai(0));
        inp.rate_hz = Some(hz);
        let mut s = Session::new(inp, in_force, Timing::default()).unwrap();
        walk(&mut s, &bench, accept);
        s.record(meta()).unwrap()
    };
    let first = run(true, &in_force);
    // Again from the record just written, and with everything declined.
    for (rec, small) in [
        (run(true, &first.corrections), true),
        (run(false, &in_force), false),
        (first, true),
    ] {
        let gain = |c: &ChannelRef, r: f64| rec.correction_for(c, r, dc).map(|c| c.gain);
        assert!((gain(&ao(0), 10.0).unwrap() - 1.002).abs() < 1e-6);
        assert!((gain(&ai(0), 10.0).unwrap() - 0.994).abs() < 1e-6);
        assert_eq!(gain(&ai(0), 1.0).is_some(), small);
        for c in &rec.corrections {
            assert_eq!(c.rate_hz, Some(hz), "{c:?}");
            let moves = c.channel.direction == Direction::Input;
            assert_eq!(c.gain_per_hz, moves.then_some(-2.42e-7), "{c:?}");
        }
    }
}
