//! Several outputs at once, on one emulated module and on a set of them. They are one
//! drive: they start on one sample, end on one sample, and what goes wrong with one of them
//! ends them all.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, ClockDomain, HalError, InputRead};
use hertzforge_hal_lanxi::{
    device_id, Emulator, EmulatorParams, Fault, GeneratorParams, LanXiBackend, Limits, Sync, Wire,
};
use hertzforge_lanxi_proto::Timeouts;
use std::time::{Duration, Instant};

const RATE: f64 = 65_536.0;
const BLOCK: usize = 512;
/// The most a taper of 250 ms from 1 V changes in a sample, with room for its rounding.
const STOP_STEP: f32 = 1.2e-4;
/// The same for the taper of an abort, 25 ms.
const ABORT_STEP: f32 = 1.2e-3;

/// `n` modules on one wire, each with two outputs, wired to its inputs 1 and 2.
fn modules(n: usize, edit: impl Fn(&mut EmulatorParams)) -> (Wire, Vec<Emulator>) {
    let wire = Wire::default();
    let one = |_| {
        let mut p = EmulatorParams {
            outputs: 2,
            generator: Some(GeneratorParams::default()),
            wire: wire.clone(),
            ..EmulatorParams::default()
        };
        edit(&mut p);
        Emulator::start(p).unwrap()
    };
    let all = (0..n).map(one).collect();
    (wire, all)
}

fn row(index: usize, role: ChannelRole, limit: f64) -> Channel {
    let mut c = Channel::new(index as u32);
    c.role = role;
    c.interface = Interface::SingleEnded;
    c.units = Units::VoltageV;
    c.sensitivity_mv_per_eu = 1000.0;
    c.range_max = limit;
    c
}

/// A module's place and the number of its channel.
type At = (usize, u32);

/// A backend with an input row for each of `ins` and then a drive row for each of `outs`,
/// the drive rows' limits 2 V, 3 V and so on.
fn configured(on: &[Emulator], ins: &[At], outs: &[At]) -> Result<LanXiBackend, HalError> {
    let named = |kind: &str, all: &[At]| {
        let name = |(m, n): &At| format!("{}/{kind}{n}", device_id(on[*m].addr()));
        all.iter().map(name).collect::<Vec<_>>()
    };
    let short = |ms| Timeouts {
        connect: Duration::from_millis(ms),
        answer: Duration::from_millis(ms),
    };
    let limits = Limits {
        timeouts: short(5000),
        stop: short(500),
        ..Limits::default()
    };
    let addrs = on.iter().map(Emulator::addr).collect();
    let mut b = LanXiBackend::for_set(addrs, named("ai", ins), Sync::default(), limits)
        .with_outputs(named("ao", outs));
    b.open().unwrap();
    let inputs = (0..ins.len()).map(|k| row(1 + k, ChannelRole::Control, 10.0));
    let drives =
        (0..outs.len()).map(|k| row(1 + ins.len() + k, ChannelRole::Drive, 2.0 + k as f64));
    let table = ChannelTable {
        channels: inputs.chain(drives).collect(),
        ..ChannelTable::default()
    };
    b.configure(&table, &AcquisitionConfig::new(RATE, BLOCK))?;
    Ok(b)
}

/// Read `frames` frames and keep the drive filled, `next` giving each frame.
fn drive(
    b: &mut LanXiBackend,
    width: usize,
    frames: usize,
    mut next: impl FnMut() -> Vec<f32>,
) -> Result<Vec<f32>, HalError> {
    let mut heard = Vec::new();
    let mut block = vec![0.0; BLOCK * width];
    let until = Instant::now() + Duration::from_secs(20);
    while heard.len() < frames * width {
        assert!(Instant::now() < until, "no end in 20 s");
        let space = b.output_space().unwrap();
        let ahead: Vec<f32> = (0..space).flat_map(|_| next()).collect();
        assert_eq!(b.write_drive(&ahead)?, space);
        if let InputRead::Frames(n) = b.read_input(&mut block)? {
            heard.extend(&block[..n * width]);
        }
    }
    Ok(heard)
}

fn running(on: &[Emulator], ins: &[At], outs: &[At], volts: &[f32]) -> LanXiBackend {
    let mut b = configured(on, ins, outs).unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    drive(&mut b, ins.len(), RATE as usize, || volts.to_vec()).unwrap();
    for ((m, n), v) in outs.iter().zip(volts) {
        let out = on[*m].output_of(*n);
        assert!((out.last().unwrap() - v).abs() < 1e-3, "{m}/{n}");
    }
    b
}

fn largest_step(v: &[f32]) -> f32 {
    v.windows(2).fold(0.0, |m, w| m.max((w[1] - w[0]).abs()))
}

/// The input sample from which an output is at zero for good.
fn quiet_from(e: &Emulator, number: u32) -> u64 {
    let out = e.output_of(number);
    assert_eq!(out.last(), Some(&0.0), "output {number} is still on");
    let last = out.iter().rposition(|v| *v != 0.0).map_or(0, |k| k + 1);
    // The emulator starts an output 40 samples after its command, and keeps it from there.
    e.output_from(number).unwrap() - 40 + last as u64
}

fn now(e: &Emulator, number: u32) -> u64 {
    e.output_from(number).unwrap() - 40 + e.output_of(number).len() as u64
}

fn wait_for_stops(on: &[Emulator]) {
    let until = Instant::now() + Duration::from_secs(10);
    let told = |e: &Emulator| e.commands().iter().any(|c| c.ends_with("generator/stop"));
    while !on.iter().all(told) {
        assert!(Instant::now() < until, "one was never told to stop");
        std::thread::sleep(Duration::from_millis(5));
    }
    // Long enough for anything still queued to come out.
    std::thread::sleep(Duration::from_millis(600));
}

/// A ramp that goes up a millivolt a frame on output `k`, `k` tenths of a volt higher.
fn ramps(width: usize) -> impl FnMut() -> Vec<f32> {
    let mut frame = 0u32;
    move || {
        frame += 1;
        let v = (frame % 1000) as f32 * 1e-3;
        (0..width).map(|k| v + k as f32 * 0.1).collect()
    }
}

/// Every output of every module, in an order of the rows' own: each carries its own row's
/// drive, sample for sample, and they begin on one input frame.
#[test]
fn the_outputs_of_one_module_and_of_a_set_play_their_own_rows_in_step() {
    let cases: [(usize, &[At]); 3] = [
        (1, &[(0, 2), (0, 1)]),
        (3, &[(2, 1), (0, 2), (1, 1), (2, 2)]),
        // One output in a set, and not on its master.
        (2, &[(1, 1)]),
    ];
    std::thread::scope(|s| {
        for (count, outs) in cases {
            // How soon they begin is this machine's doing too, so a late start is tried again.
            // What is played is checked on every one.
            s.spawn(move || {
                let mut firsts: Vec<usize> = Vec::new();
                let on_time = (0..4).any(|_| {
                    firsts.push(plays_in_step(count, outs));
                    (40..4000).contains(firsts.last().unwrap())
                });
                assert!(on_time, "{count}: frames {firsts:?}");
            });
        }
    });
}

/// Play ramps on `outs` of `count` modules and hear every one, sample for sample, from one
/// input frame on. That frame.
fn plays_in_step(count: usize, outs: &[At]) -> usize {
    let (_w, on) = modules(count, |_| {});
    // An input for each output, the one it is wired to, and one for each module.
    let mut ins = outs.to_vec();
    ins.extend(
        (0..count)
            .filter(|m| !outs.iter().any(|o| o.0 == *m))
            .map(|m| (m, 1)),
    );
    let mut b = configured(&on, &ins, outs).unwrap();
    let caps = b.caps();
    assert_eq!(caps.clock, ClockDomain::Shared);
    assert_eq!(caps.max_output_channels as usize, outs.len());
    b.arm().unwrap();
    let mut next = ramps(outs.len());
    let space = b.output_space().unwrap();
    let ahead: Vec<f32> = (0..space).flat_map(|_| next()).collect();
    b.write_drive(&ahead).unwrap();
    b.start().unwrap();
    let heard = drive(&mut b, ins.len(), RATE as usize, next).unwrap();
    b.stop().unwrap();
    assert!(b.take_warnings().is_empty());
    let first = heard
        .iter()
        .step_by(ins.len())
        .position(|v| *v > 5e-4)
        .unwrap();
    for (k, frame) in heard.chunks(ins.len()).skip(first).enumerate() {
        for (n, v) in frame[..outs.len()].iter().enumerate() {
            let want = ((k + 1) % 1000) as f32 * 1e-3 + n as f32 * 0.1;
            assert!((v - want).abs() < 1e-5, "{count}: {k}, {n}: {v} for {want}");
        }
    }
    first
}

/// Pages 58, 66 and 67: one command for all the outputs of a module, and in a set one more
/// to the master once every module has had it.
#[test]
fn a_set_is_started_by_one_command_to_its_master_after_every_module_has_its_own() {
    let (wire, on) = modules(3, |_| {});
    let ins = [(0, 1), (1, 1), (2, 1)];
    let mut b = running(&on, &ins, &[(1, 1), (0, 1), (1, 2)], &[0.5, 0.25, 1.0]);
    b.stop().unwrap();
    let mut said: Vec<(usize, String)> = wire
        .commands()
        .into_iter()
        .filter(|(_, c)| c.contains("generator") || c.ends_with("apply"))
        .map(|(a, c)| {
            let of = on.iter().position(|e| e.addr() == a).unwrap();
            (of, c.trim_start_matches("PUT /rest/rec/").to_string())
        })
        .collect();
    // A start is refused until the module has read its samples.
    said.dedup();
    let (stops, before): (Vec<_>, Vec<_>) = said.into_iter().partition(|s| s.1.ends_with("stop"));
    let want = [
        (1, "generator/prepare"),
        (1, "generator/output"),
        (0, "generator/prepare"),
        (0, "generator/output"),
        (1, "generator/start"),
        (0, "generator/start"),
        (0, "apply"),
    ];
    assert_eq!(before, want.map(|(m, c)| (m, c.to_string())));
    // One stop to each module that drove, in either order, and none to the one that did not.
    let mut stopped: Vec<usize> = stops.iter().map(|s| s.0).collect();
    stopped.sort_unstable();
    assert_eq!(stopped, [0, 1]);
}

#[test]
fn a_stop_ramps_every_output_to_zero_on_the_same_sample() {
    let (_w, on) = modules(2, |_| {});
    let outs = [(0, 1), (1, 1), (1, 2)];
    let mut b = running(&on, &[(0, 1), (1, 1)], &outs, &[1.0, -0.5, 0.0]);
    b.stop().unwrap();
    let taper = b.take_stop_drive();
    assert_eq!(taper.len(), 3 * (0.25 * RATE) as usize);
    assert_eq!(taper[..3], [1.0, -0.5, 0.0]);
    assert_eq!(taper[taper.len() - 3..], [0.0, 0.0, 0.0]);
    for (m, n) in outs {
        let out = on[m].output_of(n);
        assert!(largest_step(&out[out.len() / 2..]) < STOP_STEP);
    }
    // To a count of the converter: half as high, it is under one a little sooner.
    let (a, b) = (quiet_from(&on[0], 1), quiet_from(&on[1], 1));
    assert!(a.abs_diff(b) < 20, "{a} and {b}");
}

/// A module that will not take the stop command does not hold up another's.
#[test]
fn an_abort_stops_each_module_without_waiting_for_another() {
    let faults = [
        Fault::SlowAnswers(Duration::from_millis(700)),
        Fault::Refuse("generator/stop"),
    ];
    std::thread::scope(|s| {
        for fault in faults {
            s.spawn(move || {
                // The command does nothing at the slow one, so its samples have to end it.
                let (_w, on) = modules(2, |_| {});
                let outs = [(1, 1), (0, 1), (0, 2)];
                let mut b = running(&on, &[(0, 1), (1, 1)], &outs, &[1.0, 1.0, 0.5]);
                let bound = b.caps().abort_latency_bound.unwrap();
                on[1].inject(fault);
                let from = [now(&on[1], 1), now(&on[0], 1), now(&on[0], 2)];
                let said = b.emergency_stop();
                // The slow one never answers in time, and the other takes it when asked again.
                assert_eq!(
                    said.is_err(),
                    matches!(fault, Fault::SlowAnswers(_)),
                    "{said:?}"
                );
                if let Err(e) = said {
                    let e = e.to_string();
                    assert!(e.contains(&on[1].addr().to_string()), "{e}");
                    assert!(!e.contains(&on[0].addr().to_string()), "{e}");
                }
                std::thread::sleep(Duration::from_millis(300));
                // One that was not stopped is still sent its samples down to zero.
                if matches!(fault, Fault::SlowAnswers(_)) {
                    let out = on[1].output_of(1);
                    let step = largest_step(&out[out.len() / 2..]);
                    assert!(step < ABORT_STEP, "a step of {step} V");
                }
                for ((m, n), from) in outs.into_iter().zip(from) {
                    let took = quiet_from(&on[m], n).saturating_sub(from) as f64 / RATE;
                    assert!(took < bound.as_secs_f64(), "{fault:?} {m}/{n}: {took} s");
                    if m == 0 {
                        assert!(took < 0.1, "{fault:?} {m}/{n}: {took} s");
                    }
                }
                assert!(b.write_drive(&[1.0; 3]).is_err());
            });
        }
    });
}

/// RED-MUTATION: abort only the module that failed, and this reds.
#[test]
fn whatever_is_lost_on_one_module_ends_every_output() {
    let faults = [
        Fault::DropGenerator(2),
        Fault::DropStream(1),
        Fault::StallStream(1),
        Fault::LoseLock,
    ];
    std::thread::scope(|s| {
        for fault in faults {
            s.spawn(move || {
                let (_w, on) = modules(2, |_| {});
                let outs = [(0, 1), (0, 2), (1, 1), (1, 2)];
                let mut b = running(&on, &[(0, 1), (1, 1)], &outs, &[1.0, 0.5, 0.5, 1.0]);
                on[1].inject(fault);
                let ones = || vec![1.0; 4];
                assert!(
                    drive(&mut b, 2, 10 * RATE as usize, ones).is_err(),
                    "{fault:?}"
                );
                // Nobody asks the backend for anything more.
                wait_for_stops(&on);
                outs.iter().for_each(|(m, n)| {
                    quiet_from(&on[*m], *n);
                });
                assert!(b.write_drive(&[1.0; 4]).is_err());
            });
        }
    });
}

#[test]
fn each_output_is_held_to_its_own_rows_limit() {
    let (_w, on) = modules(1, |_| {});
    let mut b = configured(&on, &[(0, 1)], &[(0, 1), (0, 2)]).unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    drive(&mut b, 1, RATE as usize, || vec![9.0, -9.0]).unwrap();
    assert!((on[0].output_of(1).last().unwrap() - 2.0).abs() < 1e-3);
    assert!((on[0].output_of(2).last().unwrap() + 3.0).abs() < 1e-3);
    let said = b.take_warnings().join("; ");
    for limit in ["2 V limit of row 2", "3 V limit of row 3"] {
        assert!(said.contains(limit), "{said}");
    }
    drive(&mut b, 1, BLOCK, || vec![1.0, -2.5]).unwrap();
    assert!(b.take_warnings().is_empty());
    b.stop().unwrap();
}

/// What was measured on a module by itself says nothing of it in a set, or of an output
/// that was not measured.
#[test]
fn a_module_measured_by_itself_is_not_driven_in_a_set() {
    let (_w, on) = modules(2, |p| p.firmware = "emulated, alone".into());
    let refused = |b: Result<LanXiBackend, HalError>, says: &str| {
        let why = b.err().unwrap().to_string();
        assert!(why.contains(says), "{why}");
    };
    let both = [(0, 1), (1, 1)];
    refused(configured(&on, &both, &[(1, 1)]), "row 3");
    refused(configured(&on, &both, &[(1, 1)]), "drives by itself only");
    refused(
        configured(&on[..1], &[(0, 1)], &[(0, 2)]),
        "output 2 of a type EMULATED",
    );
    let mut b = configured(&on[..1], &[(0, 1)], &[(0, 1)]).unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b.stop().unwrap();
}

#[test]
fn a_set_drives_again_after_a_stop_and_after_an_abort() {
    let (_w, on) = modules(2, |_| {});
    let outs = [(0, 1), (1, 1)];
    let mut b = running(&on, &outs, &outs, &[1.0, 0.5]);
    for abort in [false, true] {
        if abort {
            b.emergency_stop().unwrap();
        } else {
            b.stop().unwrap();
        }
        b.arm().unwrap();
        b.start().unwrap();
        drive(&mut b, 2, RATE as usize, || vec![0.25, 0.75]).unwrap();
        for ((m, n), v) in outs.into_iter().zip([0.25, 0.75]) {
            assert!((on[m].output_of(n).last().unwrap() - v).abs() < 1e-3);
        }
        assert_eq!(on[0].output_from(1), on[1].output_from(1));
    }
    b.close().unwrap();
    outs.iter().for_each(|(m, n)| {
        quiet_from(&on[*m], *n);
    });
}

/// Play half a second on output 1 and hear it, writing what the output has no room for as it
/// takes it: a pulse of 0.5 V and then silence. The frame it is heard from.
fn pulse(b: &mut LanXiBackend) -> usize {
    b.arm().unwrap();
    let record: Vec<f32> = (0..RATE as usize / 2)
        .map(|k| if k < 10_000 { 0.5 } else { 0.0 })
        .collect();
    let mut written = b.write_drive(&record).unwrap();
    b.start().unwrap();
    let (mut heard, mut block) = (Vec::<f32>::new(), vec![0.0; BLOCK]);
    while heard.len() < record.len() {
        if written < record.len() {
            written += b.write_drive(&record[written..]).unwrap();
        }
        if let InputRead::Frames(n) = b.read_input(&mut block).unwrap() {
            heard.extend(&block[..n]);
        }
    }
    heard.iter().position(|v| *v > 0.25).unwrap()
}

/// A test that plays, computes and plays again measures once how late it hears itself. An
/// output that is stopped and started is late by another amount each time.
///
/// RED-MUTATION: have `pause` stop the output, and this reds.
#[test]
fn every_play_after_a_pause_is_heard_as_late_as_the_first() {
    let (_w, on) = modules(1, |_| {});
    let mut b = configured(&on, &[(0, 1)], &[(0, 1)]).unwrap();
    let mut late = Vec::new();
    for _ in 0..5 {
        late.push(pulse(&mut b));
        assert!(b.pause().unwrap());
        assert_eq!(on[0].output_of(1).last(), Some(&0.0));
    }
    assert!(late.iter().all(|l| *l == late[0]), "{late:?}");
    // The end of the run is still a stop, with nothing of the pause left.
    b.stop().unwrap();
    wait_for_stops(&on);
    quiet_from(&on[0], 1);
}

/// An output between two plays is on. It can still be ended, and what ended while nobody was
/// playing is not played on: the next play is refused by name.
///
/// RED-MUTATION: leave `held` out of `stop` or `emergency_stop`, or have `arm` of a pause
/// always succeed, and this reds.
#[test]
fn a_paused_output_is_ended_by_a_stop_an_abort_and_a_lost_module() {
    let told = |e: &Emulator| {
        let all = e.commands();
        all.iter().filter(|c| c.ends_with("generator/stop")).count()
    };
    let paused = || {
        let (w, on) = modules(1, |_| {});
        let mut b = configured(&on, &[(0, 1)], &[(0, 1)]).unwrap();
        pulse(&mut b);
        assert!(b.pause().unwrap());
        assert_eq!(told(&on[0]), 0);
        (w, on, b)
    };
    let ended = |e: &Emulator, how: &str| {
        let until = Instant::now() + Duration::from_secs(10);
        while told(e) == 0 {
            assert!(Instant::now() < until, "{how}: left on");
            std::thread::sleep(Duration::from_millis(5));
        }
        assert_eq!(e.output_of(1).last(), Some(&0.0), "{how}");
    };
    std::thread::scope(|s| {
        for abort in [false, true] {
            s.spawn(move || {
                let (_w, on, mut b) = paused();
                let how = if abort { "abort" } else { "stop" };
                match abort {
                    true => b.emergency_stop().unwrap(),
                    false => b.stop().unwrap(),
                }
                ended(&on[0], how);
                // It is over, and what comes next is a run of its own.
                pulse(&mut b);
            });
        }
        for lost in [Fault::DropGenerator(1), Fault::DropStream(1)] {
            s.spawn(move || {
                let (_w, on, mut b) = paused();
                on[0].inject(lost);
                std::thread::sleep(Duration::from_millis(700));
                let why = b.arm().and_then(|()| b.start()).unwrap_err().to_string();
                assert!(why.contains("stopped between two plays"), "{lost:?}: {why}");
                ended(&on[0], &format!("{lost:?}"));
            });
        }
    });
}

/// An output that ends after a play's last block has been read has ended before the pause. The
/// pause names what ended it: taken for a stop, the station would be started anew, and heard
/// after another delay than the run has measured.
///
/// RED-MUTATION: have `pause` answer `Ok(false)` for an output that was not playing.
#[test]
fn a_pause_of_an_output_that_was_lost_names_what_ended_it() {
    for (lost, says) in [
        (Fault::DropGenerator(1), "ao1"),
        (Fault::DropStream(1), "ai1"),
    ] {
        let (_w, on) = modules(1, |_| {});
        let mut b = configured(&on, &[(0, 1)], &[(0, 1)]).unwrap();
        pulse(&mut b);
        on[0].inject(lost);
        wait_for_stops(&on);
        let why = b.pause().unwrap_err().to_string();
        assert!(why.contains(says), "{lost:?}: {why}");
        assert!(b.poll_status().faulted, "{lost:?}");
        assert_eq!(on[0].output_of(1).last(), Some(&0.0), "{lost:?}");
    }
}

/// A record that has been written to its end, and ends at zero, is over and not late. What
/// comes after its silence has begun would be heard later than the run counts it.
///
/// RED-MUTATION: take the check of `rested` out of `write_drive`, and this reds.
#[test]
fn a_drive_that_ended_at_zero_is_silence_and_takes_no_more() {
    let (_w, on) = modules(1, |_| {});
    let mut b = configured(&on, &[(0, 1)], &[(0, 1)]).unwrap();
    pulse(&mut b);
    // The response is read to its end with nothing more written.
    let mut block = vec![0.0; BLOCK];
    let mut read = 0;
    while read < RATE as usize {
        if let InputRead::Frames(n) = b.read_input(&mut block).unwrap() {
            read += n;
        }
    }
    let why = b.write_drive(&[0.5; 64]).unwrap_err().to_string();
    assert!(why.contains("more of it came after"), "{why}");
    wait_for_stops(&on);
    quiet_from(&on[0], 1);
}
