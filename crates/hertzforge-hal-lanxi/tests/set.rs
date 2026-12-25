//! Several emulated modules kept in step, over real sockets. This shows that the backend
//! and the emulator agree with the guide's order. It shows nothing about how close real
//! modules' clocks keep.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, ClockDomain, HalError, InputRead};
use hertzforge_hal_lanxi::{
    device_id, Emulator, EmulatorParams, Fault, LanXiBackend, Limits, Sync, Wire,
};
use hertzforge_lanxi_proto::{PtpSwitch, Timeouts};
use std::sync::Arc;
use std::time::{Duration, Instant};

const RATE: f64 = 16_384.0;
const BLOCK: usize = 256;
const LOCK_AFTER: Duration = Duration::from_millis(300);

/// `n` modules on one wire. Each input's volts say the module, the input and the sample.
fn modules(n: u32, edit: impl Fn(u32, &mut EmulatorParams)) -> (Wire, Vec<Emulator>) {
    let wire = Wire::default();
    let all = (0..n)
        .map(|m| {
            let mut p = EmulatorParams {
                wire: wire.clone(),
                lock_after: LOCK_AFTER,
                signal: Arc::new(move |input, sample, _| {
                    f64::from(4 * m + input) / 2.0 + (sample % 40_000) as f64 * 1e-5
                }),
                ..EmulatorParams::default()
            };
            edit(m, &mut p);
            Emulator::start(p).unwrap()
        })
        .collect();
    (wire, all)
}

fn limits() -> Limits {
    Limits {
        timeouts: Timeouts {
            connect: Duration::from_secs(5),
            answer: Duration::from_secs(5),
        },
        ..Limits::default()
    }
}

/// A backend on `inputs`, each a module's place and its input.
fn backend(on: &[Emulator], inputs: &[(usize, u32)], limits: Limits) -> LanXiBackend {
    let at = |(m, n): &(usize, u32)| format!("{}/ai{n}", device_id(on[*m].addr()));
    LanXiBackend::for_set(
        on.iter().map(Emulator::addr).collect(),
        inputs.iter().map(at).collect(),
        Sync::default(),
        limits,
    )
}

fn rows(n: usize) -> ChannelTable {
    let row = |index| {
        let mut c = Channel::new(index);
        c.role = ChannelRole::Monitor;
        c.interface = Interface::SingleEnded;
        c.units = Units::VoltageV;
        c.sensitivity_mv_per_eu = 1000.0;
        c.range_max = 10.0;
        c
    };
    ChannelTable {
        channels: (1..=n as u32).map(row).collect(),
        ..ChannelTable::default()
    }
}

fn configured(on: &[Emulator], inputs: &[(usize, u32)], limits: Limits) -> LanXiBackend {
    let mut b = backend(on, inputs, limits);
    b.open().unwrap();
    b.configure(&rows(inputs.len()), &AcquisitionConfig::new(RATE, BLOCK))
        .unwrap();
    b
}

fn running(on: &[Emulator], inputs: &[(usize, u32)], limits: Limits) -> LanXiBackend {
    let mut b = configured(on, inputs, limits);
    b.arm().unwrap();
    b.start().unwrap();
    b
}

fn read(b: &mut LanXiBackend, width: usize, frames: usize) -> Result<Vec<f32>, HalError> {
    let mut out = Vec::new();
    let mut block = vec![0.0; BLOCK * width];
    let until = Instant::now() + Duration::from_secs(20);
    while out.len() < frames * width {
        assert!(Instant::now() < until, "no end in 20 s");
        match b.read_input(&mut block)? {
            InputRead::Frames(n) => out.extend(&block[..n * width]),
            InputRead::NoDataYet => {}
            InputRead::Ended => panic!("ended"),
        }
    }
    Ok(out)
}

fn all_reach(on: &[Emulator], state: &str) {
    let until = Instant::now() + Duration::from_secs(10);
    while on.iter().any(|e| e.state() != state) {
        let now: Vec<_> = on.iter().map(Emulator::state).collect();
        assert!(Instant::now() < until, "still {now:?}");
        std::thread::sleep(Duration::from_millis(5));
    }
}

fn put(wire: &Wire, e: &Emulator, command: &str) -> usize {
    let line = format!("PUT /rest/rec/{command}");
    let said = wire.commands();
    said.iter()
        .filter(|(a, c)| (*a, c) == (e.addr(), &line))
        .count()
}

/// Every column of every frame is the same sample of its own input, with the rows in an
/// order of their own across three modules.
#[test]
fn a_block_of_a_set_is_one_instant_on_every_module() {
    let (_w, on) = modules(3, |_, _| {});
    let inputs = [(2, 3), (0, 1), (1, 4), (0, 2)];
    let mut b = running(&on, &inputs, limits());
    let got = read(&mut b, inputs.len(), 8 * BLOCK).unwrap();
    let mut last = None;
    for frame in got.chunks(inputs.len()) {
        let samples: Vec<i64> = frame
            .iter()
            .zip(&inputs)
            .map(|(v, (m, n))| {
                let base = f64::from(4 * *m as u32 + n) / 2.0;
                ((f64::from(*v) - base) / 1e-5).round() as i64
            })
            .collect();
        assert!(samples.iter().all(|s| *s == samples[0]), "{samples:?}");
        assert!(
            last.is_none_or(|l| samples[0] == l + 1),
            "{last:?} {samples:?}"
        );
        last = Some(samples[0]);
    }
    b.close().unwrap();
    all_reach(&on, "Idle");
}

/// The order of pages 51 and 52: the clocks master first, all that readies or starts
/// master last, all that ends master first.
#[test]
fn a_set_is_told_in_the_guides_order() {
    let (wire, on) = modules(3, |_, _| {});
    let mut b = running(&on, &[(0, 1), (1, 1), (2, 1)], limits());
    read(&mut b, 3, BLOCK).unwrap();
    b.stop().unwrap();
    b.close().unwrap();
    let said: Vec<(usize, String)> = wire
        .commands()
        .into_iter()
        .filter(|(_, c)| !c.starts_with("GET"))
        .map(|(a, c)| {
            let k = on.iter().position(|e| e.addr() == a).unwrap();
            (k, c.split("/rest/rec/").nth(1).unwrap().to_string())
        })
        .collect();
    let mut want: Vec<(usize, String)> = Vec::new();
    let mut each = |order: [usize; 3], commands: &[&str]| {
        for k in order {
            want.extend(commands.iter().map(|c| (k, c.to_string())));
        }
    };
    each([0, 1, 2], &["syncmode"]);
    each([1, 2, 0], &["open"]);
    each([1, 2, 0], &["create", "channels/input"]);
    each([1, 2, 0], &["synchronize"]);
    each([1, 2, 0], &["startstreaming"]);
    each([1, 2, 0], &["measurements"]);
    each([0, 1, 2], &["measurements/stop"]);
    each([0, 1, 2], &["finish"]);
    each([0, 1, 2], &["close"]);
    assert_eq!(said, want);
}

#[test]
fn a_set_whose_clocks_are_not_locked_is_refused_and_goes_on_locking() {
    let (wire, on) = modules(2, |_, p| p.lock_after = Duration::from_secs(2));
    let short = Limits {
        lock: Duration::from_millis(100),
        ..limits()
    };
    let mut b = backend(&on, &[(0, 1), (1, 1)], short);
    let why = b.open().unwrap_err().to_string();
    assert!(why.contains("not locked to each other yet"), "{why}");
    let device = device_id(on[1].addr());
    assert!(why.contains(&format!("{device} says Settling")), "{why}");
    all_reach(&on, "Idle");
    // The next try sets nothing again, or they would never get there.
    let mut b = backend(&on, &[(0, 1), (1, 1)], limits());
    b.open().unwrap();
    b.close().unwrap();
    // Nor does a run after one that ended.
    b.open().unwrap();
    b.close().unwrap();
    for e in &on {
        assert_eq!(put(&wire, e, "syncmode"), 1);
    }
}

#[test]
fn a_set_that_is_to_keep_time_another_way_is_set_again() {
    let (wire, on) = modules(2, |_, _| {});
    let addrs: Vec<_> = on.iter().map(Emulator::addr).collect();
    let mut times = 0;
    for sync in [
        Sync::default(),
        Sync {
            domain: 7,
            ..Sync::default()
        },
        Sync {
            domain: 7,
            switch: PtpSwitch::NonPtp,
        },
    ] {
        let mut b = LanXiBackend::for_set(addrs.clone(), vec![], sync, limits());
        b.open().unwrap();
        b.close().unwrap();
        times += 1;
        assert_eq!(put(&wire, &on[1], "syncmode"), times, "{sync:?}");
    }
    // The other module as master is another way too.
    let turned = addrs.iter().rev().copied().collect();
    let sync = Sync {
        domain: 7,
        switch: PtpSwitch::NonPtp,
    };
    LanXiBackend::for_set(turned, vec![], sync, limits())
        .open()
        .unwrap();
    assert_eq!(put(&wire, &on[1], "syncmode"), times + 1);
}

/// A module left in a set by an earlier run would wait for a master that is not there.
#[test]
fn a_module_on_its_own_is_taken_out_of_its_set() {
    let (wire, on) = modules(2, |_, _| {});
    let mut b = backend(&on, &[(0, 1), (1, 1)], limits());
    b.open().unwrap();
    b.close().unwrap();
    let mut one = running(&on[1..], &[(0, 1)], limits());
    read(&mut one, 1, BLOCK).unwrap();
    one.close().unwrap();
    assert_eq!(put(&wire, &on[1], "syncmode"), 2);
    // And only when it was in one.
    one.open().unwrap();
    assert_eq!(put(&wire, &on[1], "syncmode"), 2);
}

#[test]
fn a_module_that_falls_out_of_step_ends_the_read_and_is_named() {
    let (_w, on) = modules(2, |_, _| {});
    let mut b = running(&on, &[(0, 1), (1, 1)], limits());
    read(&mut b, 2, BLOCK).unwrap();
    on[1].inject(Fault::LoseLock);
    let why = read(&mut b, 2, usize::MAX / 2).unwrap_err().to_string();
    assert!(why.contains("no longer in step"), "{why}");
    assert!(why.contains(&device_id(on[1].addr())), "{why}");
    assert!(b.poll_status().faulted);
    all_reach(&on, "RecorderOpened");
}

#[test]
fn a_module_that_does_not_say_whether_it_is_in_step_ends_the_read() {
    let (_w, on) = modules(2, |_, _| {});
    let impatient = Limits {
        timeouts: Timeouts {
            connect: Duration::from_secs(5),
            answer: Duration::from_millis(400),
        },
        unsure: Duration::from_millis(1500),
        ..limits()
    };
    let mut b = running(&on, &[(0, 1), (1, 1)], impatient);
    on[1].inject(Fault::SlowAnswers(Duration::from_millis(800)));
    let from = Instant::now();
    let why = read(&mut b, 2, usize::MAX / 2).unwrap_err().to_string();
    assert!(why.contains("has not said for 1.5 s"), "{why}");
    assert!(
        from.elapsed() > Duration::from_millis(1400),
        "one miss is not enough"
    );
    on[1].inject(Fault::SlowAnswers(Duration::ZERO));
}

/// 256 ticks to a sample at this rate, so 1 % of one is between 2 ticks and 3.
#[test]
fn time_stamps_that_do_not_agree_are_refused_at_the_arm() {
    for (ticks, taken) in [(2, true), (3, false), (-3, false), (256, false)] {
        let (_w, on) = modules(2, |_, _| {});
        on[1].inject(Fault::ClockOff(ticks));
        let mut b = configured(&on, &[(0, 1), (1, 1)], limits());
        match b.arm() {
            Ok(()) => assert!(taken, "{ticks} ticks"),
            Err(e) => {
                assert!(!taken, "{ticks} ticks: {e}");
                assert!(e.to_string().contains("same instant"), "{e}");
                all_reach(&on, "RecorderOpened");
            }
        }
    }
}

#[test]
fn each_refusal_of_a_set_names_the_module() {
    let refused = |on: &[Emulator], inputs: &[(usize, u32)], rate: f64| {
        let mut b = backend(on, inputs, limits());
        let e = match b.open() {
            Err(e) => e,
            Ok(()) => b
                .configure(&rows(inputs.len()), &AcquisitionConfig::new(rate, BLOCK))
                .unwrap_err(),
        };
        e.to_string()
    };
    let says = |why: String, e: &Emulator, what: &str| {
        assert!(why.contains(&device_id(e.addr())), "{why}");
        assert!(why.contains(what), "{why}");
    };
    // A type that works alone (page 3), whichever place it has.
    for light in ["3676", "3677"] {
        for place in [0, 1] {
            let (wire, on) = modules(2, |m, p| {
                if m == place {
                    p.type_number = light.into();
                }
            });
            let why = refused(&on, &[(0, 1), (1, 1)], RATE);
            says(why, &on[place as usize], "works alone");
            assert!(wire.commands().iter().all(|(_, c)| c.starts_with("GET")));
        }
    }
    let (_w, on) = modules(2, |m, p| {
        if m == 1 {
            p.sample_rates.retain(|r| *r != 16_384);
        }
    });
    says(
        refused(&on, &[(0, 1), (1, 1)], RATE),
        &on[1],
        "does not sample at 16384",
    );
    says(
        refused(&on, &[(0, 1), (0, 2)], 8192.0),
        &on[1],
        "no enabled input row is on",
    );
    let mut held = backend(&on[1..], &[(0, 1)], limits());
    held.open().unwrap();
    says(
        refused(&on, &[(0, 1), (1, 1)], 8192.0),
        &on[1],
        "RecorderOpened",
    );
    assert_eq!(on[0].state(), "Idle", "the other is left alone");
}

/// Wherever the arm stops, every module is put back.
#[test]
fn an_arm_of_a_set_refused_part_way_puts_every_module_back() {
    for (module, command) in [
        (1, "create"),
        (0, "channels/input"),
        (1, "synchronize"),
        (0, "synchronize"),
        (0, "startstreaming"),
        (1, "measurements"),
        (0, "measurements"),
    ] {
        let (_w, on) = modules(2, |_, _| {});
        let mut b = configured(&on, &[(0, 1), (1, 1)], limits());
        on[module].inject(Fault::Refuse(command));
        let why = b.arm().unwrap_err().to_string();
        assert!(why.contains("refused by the test"), "{command}: {why}");
        assert!(
            why.contains(&device_id(on[module].addr())),
            "{command}: {why}"
        );
        all_reach(&on, "RecorderOpened");
        assert_eq!(b.take_warnings(), Vec::<String>::new(), "{command}");
        b.arm().unwrap_or_else(|e| panic!("after {command}: {e}"));
    }
}

#[test]
fn a_set_part_of_which_does_not_open_is_not_left_open() {
    let (_w, on) = modules(3, |_, _| {});
    on[0].inject(Fault::Refuse("open"));
    let mut b = backend(&on, &[(0, 1), (1, 1), (2, 1)], limits());
    assert!(b.open().is_err());
    all_reach(&on, "Idle");
}

#[test]
fn inputs_that_do_not_settle_or_synchronize_refuse_the_arm() {
    let short = Limits {
        sync: Duration::from_millis(300),
        ..limits()
    };
    let (_w, on) = modules(2, |m, p| {
        p.settle_after = Duration::from_secs(if m == 1 { 60 } else { 0 });
    });
    let why = configured(&on, &[(0, 1), (1, 1)], short)
        .arm()
        .unwrap_err()
        .to_string();
    assert!(why.contains("did not settle"), "{why}");
    let device = device_id(on[1].addr());
    assert!(why.contains(&format!("{device} says Settling")), "{why}");

    // One whose clock went astray after the set was opened never synchronizes.
    let (_w, on) = modules(2, |_, _| {});
    let mut b = configured(&on, &[(0, 1), (1, 1)], short);
    on[1].inject(Fault::LoseLock);
    let why = b.arm().unwrap_err().to_string();
    assert!(why.contains("did not synchronize"), "{why}");
    let device = device_id(on[1].addr());
    assert!(why.contains(&format!("{device} says Settled")), "{why}");
    all_reach(&on, "RecorderOpened");
}

#[test]
fn a_lost_stream_of_one_module_ends_the_whole_set() {
    let (_w, on) = modules(2, |_, _| {});
    let mut b = running(&on, &[(0, 1), (1, 1)], limits());
    read(&mut b, 2, BLOCK).unwrap();
    on[1].inject(Fault::DropStream(1));
    let e = read(&mut b, 2, usize::MAX / 2).unwrap_err();
    assert!(matches!(e, HalError::Disconnected(_)), "{e}");
    all_reach(&on, "RecorderOpened");
}

#[test]
fn an_abort_of_a_set_does_not_wait_and_ends_it_on_every_module() {
    let (_w, on) = modules(2, |_, _| {});
    let mut b = running(&on, &[(0, 1), (1, 1)], limits());
    read(&mut b, 2, BLOCK).unwrap();
    for e in &on {
        e.inject(Fault::SlowAnswers(Duration::from_millis(500)));
    }
    let from = Instant::now();
    b.read_input(&mut [0.0; 2 * BLOCK]).unwrap();
    b.emergency_stop().unwrap();
    assert!(
        from.elapsed() < Duration::from_millis(250),
        "{:?}",
        from.elapsed()
    );
    all_reach(&on, "RecorderOpened");
}

/// PTP is what the modules say they do. Nothing has shown how well.
#[test]
fn a_set_claims_no_shared_clock() {
    let (_w, on) = modules(2, |_, _| {});
    let b = configured(&on, &[(0, 1), (1, 1)], limits());
    let caps = b.caps();
    assert_eq!(caps.clock, ClockDomain::Unknown);
    assert_eq!(caps.abort_latency_bound, None);
    assert_eq!((caps.max_input_channels, caps.max_output_channels), (2, 0));
    assert_eq!(b.infos().len(), 2);
}
