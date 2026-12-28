//! The drive on the emulated module. What came out is read at its connector, which goes
//! on after the backend, its connections or the recording have ended.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_engine::{Engine, EngineConfig, ProcessStep, StopReason, VecCaptureSink};
use hertzforge_hal::{AcquisitionConfig, Backend, ClockDomain, HalError, InputRead};
use hertzforge_hal_lanxi::{
    device_id, Emulator, EmulatorParams, Fault, GeneratorParams, LanXiBackend, Limits,
};
use hertzforge_lanxi_proto::Timeouts;
use std::time::{Duration, Instant};

const RATE: f64 = 65_536.0;
const BLOCK: usize = 512;
/// The most a taper of 25 ms from 1 V changes in a sample, with room for its rounding.
const ABORT_STEP: f32 = 1.2e-3;
/// And one of 250 ms.
const STOP_STEP: f32 = 1.2e-4;

fn emulator(edit: impl Fn(&mut EmulatorParams)) -> Emulator {
    let mut p = EmulatorParams {
        outputs: 1,
        generator: Some(GeneratorParams::default()),
        ..EmulatorParams::default()
    };
    edit(&mut p);
    Emulator::start(p).unwrap()
}

fn row(index: u32, role: ChannelRole, limit: f64) -> Channel {
    let mut c = Channel::new(index);
    c.role = role;
    c.interface = Interface::SingleEnded;
    c.units = Units::VoltageV;
    c.sensitivity_mv_per_eu = 1000.0;
    c.range_max = limit;
    c
}

fn table() -> ChannelTable {
    ChannelTable {
        channels: vec![
            row(1, ChannelRole::Control, 10.0),
            row(2, ChannelRole::Drive, 2.0),
        ],
        ..ChannelTable::default()
    }
}

fn unconfigured(e: &Emulator) -> LanXiBackend {
    let device = device_id(e.addr());
    let short = |ms| Timeouts {
        connect: Duration::from_millis(ms),
        answer: Duration::from_millis(ms),
    };
    let limits = Limits {
        timeouts: short(5000),
        stop: short(500),
        ..Limits::default()
    };
    let mut b = LanXiBackend::with_limits(e.addr(), vec![format!("{device}/ai1")], limits)
        .with_outputs(vec![format!("{device}/ao1")]);
    b.open().unwrap();
    b
}

fn configured(e: &Emulator) -> LanXiBackend {
    let mut b = unconfigured(e);
    b.configure(&table(), &AcquisitionConfig::new(RATE, BLOCK))
        .unwrap();
    b
}

/// Read and keep the drive filled with `volts` for `frames` frames. What was read.
fn drive(b: &mut dyn Backend, volts: f32, frames: usize) -> Result<Vec<f32>, HalError> {
    let mut heard = Vec::new();
    let mut block = [0.0; BLOCK];
    let until = Instant::now() + Duration::from_secs(20);
    while heard.len() < frames {
        assert!(Instant::now() < until, "no end in 20 s");
        let space = b.output_space().unwrap();
        b.write_drive(&vec![volts; space])?;
        if let InputRead::Frames(n) = b.read_input(&mut block)? {
            heard.extend(&block[..n]);
        }
    }
    Ok(heard)
}

/// Running with 1 V out of the connector.
fn at_one_volt(e: &Emulator) -> LanXiBackend {
    let mut b = configured(e);
    b.arm().unwrap();
    b.start().unwrap();
    drive(&mut b, 1.0, RATE as usize).unwrap();
    assert!((e.output().last().unwrap() - 1.0).abs() < 1e-3);
    b
}

/// What the generator was sent. A start is refused until the module has read its samples,
/// so that one command may be there again.
fn commands(e: &Emulator) -> Vec<String> {
    let mut all = e.commands();
    all.retain(|c| c.contains("generator"));
    all.dedup_by(|a, b| a == b && a.ends_with("start"));
    all
}

const WHOLE_RUN: [&str; 4] = [
    "PUT /rest/rec/generator/prepare",
    "PUT /rest/rec/generator/output",
    "PUT /rest/rec/generator/start",
    "PUT /rest/rec/generator/stop",
];

fn largest_step(v: &[f32]) -> f32 {
    v.windows(2).fold(0.0, |m, w| m.max((w[1] - w[0]).abs()))
}

/// Samples from `v[from]` until it is at zero and stays there. Panics if it does not.
fn quiet_after(v: &[f32], from: usize) -> usize {
    assert_eq!(v.last(), Some(&0.0), "still on");
    let last = v.iter().rposition(|x| *x != 0.0).map_or(0, |k| k + 1);
    last.saturating_sub(from)
}

fn wait_for_stop(e: &Emulator) {
    let until = Instant::now() + Duration::from_secs(10);
    while !commands(e).iter().any(|c| c.ends_with("stop")) {
        assert!(Instant::now() < until, "never told to stop");
        std::thread::sleep(Duration::from_millis(5));
    }
    // Long enough for anything still queued to come out.
    std::thread::sleep(Duration::from_millis(600));
}

#[test]
fn the_drive_comes_out_from_the_start_in_volts_and_in_step_with_the_inputs() {
    let e = emulator(|_| {});
    let mut b = configured(&e);
    let caps = b.caps();
    assert_eq!(caps.clock, ClockDomain::Shared);
    assert_eq!(caps.max_output_channels, 1);
    let ahead = caps.output_buffer.unwrap().min_lookahead_frames as usize;
    assert!(ahead >= 18_000, "{ahead}");
    b.arm().unwrap();
    // A ramp, so that a sample lost or played twice shows.
    let mut next = 0u32;
    let mut heard = Vec::new();
    let mut block = [0.0; BLOCK];
    let mut write = |b: &mut LanXiBackend| {
        let space = b.output_space().unwrap();
        let ramp: Vec<f32> = (next..next + space as u32)
            .map(|k| (k % 1000) as f32 * 1e-3)
            .collect();
        next += b.write_drive(&ramp).unwrap() as u32;
        space
    };
    let space = write(&mut b);
    assert!(space >= ahead, "{space} of {ahead} before the start");
    b.start().unwrap();
    while heard.len() < 2 * RATE as usize {
        write(&mut b);
        if let InputRead::Frames(n) = b.read_input(&mut block).unwrap() {
            heard.extend(&block[..n]);
        }
    }
    b.stop().unwrap();
    let first = heard.iter().position(|v| *v > 5e-4).unwrap();
    // The output starts 40 samples after the command here, and never before it.
    assert!((40..4000).contains(&first), "sample {first}");
    for (k, v) in heard[first..].iter().enumerate() {
        let want = ((k + 1) % 1000) as f32 * 1e-3;
        assert!((v - want).abs() < 1e-5, "sample {k}: {v} for {want}");
    }
    assert!(b.take_warnings().is_empty());
}

#[test]
fn a_stop_ramps_the_drive_to_zero_before_the_generator_is_stopped() {
    let e = emulator(|_| {});
    let mut b = at_one_volt(&e);
    b.stop().unwrap();
    let out = e.output();
    assert!(largest_step(&out[out.len() / 2..]) < STOP_STEP);
    let full = out.iter().rposition(|v| *v > 0.999).unwrap();
    let ms = 1e3 * quiet_after(&out, full) as f64 / RATE;
    assert!((200.0..260.0).contains(&ms), "{ms} ms");
    // The record of the drive has the taper that was played.
    let taper = b.take_stop_drive();
    assert_eq!(taper.len(), (0.25 * RATE) as usize);
    assert_eq!((taper[0], *taper.last().unwrap()), (1.0, 0.0));
    assert_eq!(commands(&e), WHOLE_RUN);
}

#[test]
fn an_abort_takes_the_drive_to_zero_within_its_bound() {
    // The module takes the stop command, answers it too late, and refuses it once.
    let faults = [
        None,
        Some(Fault::SlowAnswers(Duration::from_millis(700))),
        Some(Fault::Refuse("generator/stop")),
    ];
    std::thread::scope(|s| {
        for fault in faults {
            s.spawn(move || {
                let e = emulator(|_| {});
                let mut b = at_one_volt(&e);
                let bound = b.caps().abort_latency_bound.unwrap();
                fault.into_iter().for_each(|f| e.inject(f));
                let from = e.output().len();
                let _ = b.emergency_stop();
                std::thread::sleep(Duration::from_millis(200));
                let out = e.output();
                let took = Duration::from_secs_f64(quiet_after(&out, from) as f64 / RATE);
                assert!(took < bound, "{fault:?}: {took:?} of {bound:?}");
                if fault.is_none() {
                    assert!(took < Duration::from_millis(100), "{took:?}");
                }
                assert!(b.write_drive(&[1.0]).is_err());
            });
        }
    });
}

/// The module never does what the stop command says, so the samples have to end it.
#[test]
fn an_abort_the_module_does_not_carry_out_ends_in_silence_within_its_bound() {
    let e = emulator(|p| {
        p.generator = Some(GeneratorParams {
            stop_after: u64::MAX / 2,
            ..GeneratorParams::default()
        });
    });
    let mut b = at_one_volt(&e);
    let bound = b.caps().abort_latency_bound.unwrap();
    let from = e.output().len();
    // What waits here behind the module's own samples is dropped, and is not played first.
    drive(&mut b, 1.5, BLOCK).unwrap();
    // Its answer would end the samples, so it is late.
    e.inject(Fault::SlowAnswers(Duration::from_secs(1)));
    let _ = b.emergency_stop();
    std::thread::sleep(Duration::from_millis(500));
    let out = e.output();
    let took = Duration::from_secs_f64(quiet_after(&out, from) as f64 / RATE);
    assert!(took < bound, "{took:?} of {bound:?}");
    assert!(took > Duration::from_millis(200), "the command did it");
    assert!(largest_step(&out[from..]) < ABORT_STEP);
    assert!(out.iter().all(|v| *v < 1.01), "it played what was waiting");
}

#[test]
fn a_drive_that_runs_dry_ramps_down_and_ends_the_run() {
    let e = emulator(|_| {});
    let mut b = at_one_volt(&e);
    let mut block = [0.0; BLOCK];
    let until = Instant::now() + Duration::from_secs(10);
    let why = loop {
        assert!(Instant::now() < until, "it went on");
        if let Err(e) = b.read_input(&mut block) {
            break e.to_string();
        }
    };
    assert!(why.contains("underrun"), "{why}");
    wait_for_stop(&e);
    let out = e.output();
    quiet_after(&out, 0);
    assert!(b.write_drive(&[1.0]).is_err());
}

#[test]
fn a_lost_link_ends_in_the_emergency_stop() {
    let faults = [
        Fault::DropGenerator(1),
        Fault::DropStream(1),
        Fault::StallStream(1),
    ];
    std::thread::scope(|s| {
        for fault in faults {
            s.spawn(move || {
                let e = emulator(|_| {});
                let mut b = at_one_volt(&e);
                e.inject(fault);
                assert!(drive(&mut b, 1.0, usize::MAX).is_err(), "{fault:?}");
                // Nobody asks the backend for anything more.
                wait_for_stop(&e);
                quiet_after(&e.output(), 0);
                assert!(b.write_drive(&[1.0]).is_err());
            });
        }
    });
}

#[test]
fn a_backend_that_is_dropped_mid_run_leaves_the_output_at_zero() {
    let e = emulator(|_| {});
    drop(at_one_volt(&e));
    let out = e.output();
    quiet_after(&out, 0);
    assert!(largest_step(&out[out.len() / 2..]) < STOP_STEP);
    assert_eq!(commands(&e), WHOLE_RUN);
    assert_eq!(e.state(), "Idle");
}

/// Answers 1 V, and from its 100th block takes far too long about it.
struct Slow(usize);

impl ProcessStep for Slow {
    fn process(&mut self, _input: &[f32], n_frames: usize, drive_out: &mut Vec<f32>) {
        self.0 += 1;
        if self.0 > 100 {
            std::thread::sleep(Duration::from_millis(40));
        }
        drive_out.extend(std::iter::repeat_n(1.0, n_frames));
    }
}

#[test]
fn a_loop_that_falls_behind_is_stopped_with_the_output_at_zero() {
    let e = emulator(|_| {});
    let mut b = unconfigured(&e);
    let table = table();
    let actual = b
        .configure(&table, &AcquisitionConfig::new(RATE, BLOCK))
        .unwrap();
    b.arm().unwrap();
    let mut cfg = EngineConfig::with_block(1, 1, &actual);
    // It is the slow step that has to end it, and not the build machine.
    cfg.jitter_frac = hertzforge_engine::TEST_DISABLE_JITTER_GUARD;
    let mut engine = Engine::new(cfg, &table, &b);
    b.start().unwrap();
    let ticks = 20 * actual.actual_rate_hz as u64 / BLOCK as u64;
    let mut slow = Slow(0);
    let mut sink = VecCaptureSink::default();
    let reason = engine.run(&mut b, &mut slow, &mut sink, ticks).reason;
    assert!(slow.0 > 100, "it ended before it was slow: {reason:?}");
    assert!(
        !matches!(reason, StopReason::InputEnded | StopReason::BackendError(_)),
        "{reason:?}"
    );
    quiet_after(&e.output(), 0);
    assert!(commands(&e).last().unwrap().ends_with("stop"));
}

/// Drives nothing, and keeps when each tick came.
struct Ticks(Vec<Instant>);

impl ProcessStep for Ticks {
    fn process(&mut self, _input: &[f32], n_frames: usize, drive_out: &mut Vec<f32>) {
        self.0.push(Instant::now());
        drive_out.resize(n_frames, 0.0);
    }
}

/// A message may hold more than a block, and the loop is still ticked evenly: what comes
/// in bursts is not taken for a thread that is late. The engine stops a run for one tick
/// that is late by half a block. The build machine makes some late itself, so its guard is
/// off here and they are counted.
///
/// RED-MUTATION: read what is there as soon as it is there (`Pace::due` answers now).
#[test]
fn a_module_that_sends_two_blocks_at_a_time_ticks_the_loop_evenly() {
    let e = emulator(|p| p.message_samples = 2 * BLOCK);
    let mut b = unconfigured(&e);
    let table = table();
    let actual = b
        .configure(&table, &AcquisitionConfig::new(RATE, BLOCK))
        .unwrap();
    b.arm().unwrap();
    let mut cfg = EngineConfig::with_block(1, 1, &actual);
    let late = Duration::from_secs_f64((1.0 + cfg.jitter_frac) * BLOCK as f64 / RATE);
    cfg.jitter_frac = hertzforge_engine::TEST_DISABLE_JITTER_GUARD;
    let mut engine = Engine::new(cfg, &table, &b);
    b.start().unwrap();
    let ticks = 2 * actual.actual_rate_hz as u64 / BLOCK as u64;
    let mut sink = VecCaptureSink::default();
    let mut came = Ticks(Vec::new());
    let report = engine.run(&mut b, &mut came, &mut sink, ticks);
    assert_eq!(report.reason, StopReason::InputEnded);
    // Not one tick without its whole block, which a run counted in ticks would be short of.
    assert_eq!(report.frames_in, ticks * BLOCK as u64);
    // Every second one is, as the samples come.
    let late = came.0.windows(2).filter(|w| w[1] - w[0] > late).count();
    assert!(late < came.0.len() / 8, "{late} of {} ticks", came.0.len());
}

#[test]
fn a_second_client_is_refused_and_the_running_output_plays_on() {
    let e = emulator(|_| {});
    let mut b = at_one_volt(&e);
    let mut second = LanXiBackend::new(e.addr(), vec![format!("{}/ai1", device_id(e.addr()))])
        .with_outputs(vec![format!("{}/ao1", device_id(e.addr()))]);
    let why = second.open().unwrap_err().to_string();
    assert!(why.contains(&device_id(e.addr())), "{why}");
    drop(second);
    drive(&mut b, 1.0, 8192).unwrap();
    assert!((e.output().last().unwrap() - 1.0).abs() < 1e-3);
    assert_eq!(commands(&e), WHOLE_RUN[..3]);
    b.stop().unwrap();
}

#[test]
fn a_command_refused_at_the_arm_ends_it_and_is_not_sent_again() {
    for (refused, sent) in [("generator/prepare", 1), ("generator/output", 2)] {
        let e = emulator(|_| {});
        let mut b = configured(&e);
        e.inject(Fault::Refuse(refused));
        let why = b.arm().unwrap_err().to_string();
        assert!(why.contains("refused"), "{why}");
        assert_eq!(commands(&e), WHOLE_RUN[..sent]);
        assert!(b.start().is_err());
        assert!(e.output().iter().all(|v| *v == 0.0));
    }
}

#[test]
fn the_gain_is_set_once_and_never_while_the_output_is_on() {
    let e = emulator(|_| {});
    let mut b = configured(&e);
    b.arm().unwrap();
    b.start().unwrap();
    for volts in [0.1, 1.5, 0.5] {
        drive(&mut b, volts, 16_384).unwrap();
    }
    b.stop().unwrap();
    assert_eq!(commands(&e), WHOLE_RUN);
}

#[test]
fn a_drive_past_its_limit_is_held_to_it() {
    let e = emulator(|_| {});
    let mut b = configured(&e);
    b.arm().unwrap();
    b.start().unwrap();
    for (volts, out) in [
        (3.0, 2.0),
        (f32::INFINITY, 2.0),
        (-9.0, -2.0),
        (f32::NAN, 0.0),
    ] {
        drive(&mut b, volts, RATE as usize).unwrap();
        let last = *e.output().last().unwrap();
        assert!((last - out).abs() < 1e-3, "{last} for {volts}");
        let said = b.take_warnings();
        assert!(
            said.iter().any(|w| w.contains("2 V limit of row 2")),
            "{said:?}"
        );
    }
    b.stop().unwrap();
    assert!(e.output().iter().all(|v| v.abs() <= 2.0));
}

#[test]
fn a_real_module_has_no_output_to_drive() {
    let e = emulator(|p| {
        p.type_number = "3160".into();
        p.firmware = "2.11.0.505".into();
    });
    let mut b = unconfigured(&e);
    let why = b
        .configure(&table(), &AcquisitionConfig::new(RATE, BLOCK))
        .unwrap_err()
        .to_string();
    assert!(
        why.contains("row 2") && why.contains("has not been measured"),
        "{why}"
    );
    let caps = b.caps();
    assert_eq!(
        (caps.clock, caps.abort_latency_bound),
        (ClockDomain::Unknown, None)
    );
    assert_eq!(caps.max_output_channels, 0);
    assert!(b.arm().is_err());
    assert!(commands(&e).is_empty());
}

#[test]
fn each_drive_row_refusal_names_its_row() {
    let e = emulator(|_| {});
    let device = device_id(e.addr());
    let refused = |outputs: &[&str], limits: &[f64], rate: f64, says: &str| {
        let outputs = outputs.iter().map(|o| format!("{device}/{o}")).collect();
        let mut b =
            LanXiBackend::new(e.addr(), vec![format!("{device}/ai1")]).with_outputs(outputs);
        b.open().unwrap();
        let mut t = table();
        t.channels.truncate(1);
        for (k, limit) in limits.iter().enumerate() {
            t.channels
                .push(row(2 + k as u32, ChannelRole::Drive, *limit));
        }
        let why = b.configure(&t, &AcquisitionConfig::new(rate, BLOCK));
        let why = why.unwrap_err().to_string();
        assert!(why.contains(says), "{why}");
        assert!(why.contains(&format!("row {}", 1 + limits.len())), "{why}");
    };
    refused(&[], &[2.0], RATE, "no LAN-XI output was assigned");
    refused(&["ao2"], &[2.0], RATE, "no output 2");
    refused(&["ao1"], &[5.1], RATE, "up to 5 V");
    refused(&["ao1"], &[0.0], RATE, "above zero");
    refused(&["ao1", "ao1"], &[2.0, 2.0], RATE, "already on row 2");
    refused(&["ao1"], &[2.0], 8192.0, "does not play at 8192 Hz");
    assert!(commands(&e).is_empty());
}

#[test]
fn a_second_run_drives_again_on_the_same_recording() {
    let e = emulator(|_| {});
    let mut b = at_one_volt(&e);
    b.stop().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    drive(&mut b, 0.5, RATE as usize).unwrap();
    assert!((e.output().last().unwrap() - 0.5).abs() < 1e-3);
    // And after an abort, on a new one.
    b.emergency_stop().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    drive(&mut b, 0.25, RATE as usize).unwrap();
    assert!((e.output().last().unwrap() - 0.25).abs() < 1e-3);
    b.close().unwrap();
    quiet_after(&e.output(), 0);
}

/// Start with 1 V written, and lose the input `after` the first start command is seen, or
/// after the call if none is by then. What the start said.
fn lose_the_input_while_starting(e: &Emulator, after: Duration) -> Result<(), HalError> {
    let mut b = configured(e);
    b.arm().unwrap();
    while b.write_drive(&[1.0; BLOCK]).unwrap() > 0 {}
    let said = std::thread::scope(|s| {
        s.spawn(|| {
            let until = Instant::now() + Duration::from_millis(100);
            while !commands(e).iter().any(|c| c.ends_with("start")) && Instant::now() < until {
                std::thread::sleep(Duration::from_micros(100));
            }
            std::thread::sleep(after);
            e.inject(Fault::DropStream(1));
        });
        b.start()
    });
    // As the engine does with a start that failed.
    b.emergency_stop().unwrap();
    std::thread::sleep(Duration::from_millis(100));
    assert_eq!(e.output().last().copied().unwrap_or(0.0), 0.0, "still on");
    said
}

/// The generator starts and stops the module carried out, in order.
fn starts_and_stops(e: &Emulator) -> Vec<&'static str> {
    let named = |c: &String| {
        ["start", "stop"]
            .into_iter()
            .find(|n| c.ends_with(&format!("generator/{n}")))
    };
    e.obeyed().iter().filter_map(named).collect()
}

/// The start is refused and sent again until the module has read its samples, and the input
/// can be lost in between. The stop that follows is the last word, and the run is told of
/// the input rather than of the output.
///
/// RED-MUTATION: send a start whatever the phase (`Output::send_start`), or return the
/// start's own error (`LanXiBackend::start`).
#[test]
fn an_input_lost_while_the_output_starts_leaves_it_stopped_and_is_named() {
    let mut failed = 0;
    for ms in [0, 2, 5, 10, 15] {
        let e = emulator(|_| {});
        let said = lose_the_input_while_starting(&e, Duration::from_millis(ms));
        let told = starts_and_stops(&e);
        assert_eq!(told.last(), Some(&"stop"), "{ms} ms: {told:?}");
        if let Err(why) = said {
            failed += 1;
            assert!(matches!(why, HalError::Disconnected(_)), "{ms} ms: {why}");
            assert!(why.to_string().contains("ai1"), "{ms} ms: {why}");
        }
    }
    assert!(failed > 0, "no start was caught by the loss");
}

/// A stop can overtake a start that is on its way: the module is told to stop, and then
/// starts. It is told again.
///
/// RED-MUTATION: count the first stop it takes, whatever start is open
/// (`Output::stop_when_asked`).
#[test]
fn a_start_carried_out_after_the_stop_is_stopped_again() {
    let e = emulator(|_| {});
    e.inject(Fault::LateStart(Duration::from_millis(400)));
    let why = lose_the_input_while_starting(&e, Duration::ZERO).unwrap_err();
    assert!(why.to_string().contains("ai1"), "{why}");
    let told = starts_and_stops(&e);
    let start = told.iter().position(|c| *c == "start").expect("no start");
    assert!(start > 0, "the stop did not come first: {told:?}");
    assert_eq!(told.last(), Some(&"stop"), "{told:?}");
}
