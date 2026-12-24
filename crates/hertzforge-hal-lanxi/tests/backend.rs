//! The backend on the emulated module, over real sockets. This shows that the two agree
//! with the guide. It shows nothing about a module.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_engine::{Engine, EngineConfig, ProcessStep, StopReason, VecCaptureSink};
use hertzforge_hal::{
    AcquisitionConfig, Backend, ClockDomain, ConfiguredActual, HalError, InputRead, LoopOwner,
};
use hertzforge_hal_lanxi::{device_id, Emulator, EmulatorParams, Fault, LanXiBackend, Limits};
use hertzforge_lanxi_proto::Timeouts;
use std::sync::Arc;
use std::time::{Duration, Instant};

const RATE: f64 = 16_384.0;
const BLOCK: usize = 256;

/// A volt level that says which input and which sample it is, up to 100,000 samples.
fn marked(input: u32, sample: u64, _rate: f64) -> f64 {
    f64::from(input) + (sample % 100_000) as f64 * 1e-5
}

fn emulator(edit: impl Fn(&mut EmulatorParams)) -> Emulator {
    let mut p = EmulatorParams {
        signal: Arc::new(marked),
        ..EmulatorParams::default()
    };
    edit(&mut p);
    Emulator::start(p).unwrap()
}

fn limits() -> Limits {
    Limits {
        timeouts: Timeouts {
            connect: Duration::from_secs(5),
            answer: Duration::from_secs(5),
        },
        quiet: Duration::from_secs(5),
        settle_s: 45.0,
        ..Limits::default()
    }
}

fn backend_with(e: &Emulator, inputs: &[u32], limits: Limits) -> LanXiBackend {
    let device = device_id(e.addr());
    let physicals = inputs.iter().map(|n| format!("{device}/ai{n}")).collect();
    LanXiBackend::with_limits(e.addr(), physicals, limits)
}

fn backend(e: &Emulator, inputs: &[u32]) -> LanXiBackend {
    backend_with(e, inputs, limits())
}

/// A single-ended row in volts with a full scale of 10 V.
fn row(index: u32) -> Channel {
    let mut c = Channel::new(index);
    c.role = ChannelRole::Monitor;
    c.interface = Interface::SingleEnded;
    c.units = Units::VoltageV;
    c.sensitivity_mv_per_eu = 1000.0;
    c.range_max = 10.0;
    c
}

fn table(channels: Vec<Channel>) -> ChannelTable {
    ChannelTable {
        channels,
        ..ChannelTable::default()
    }
}

fn rows(n: u32) -> ChannelTable {
    table((1..=n).map(row).collect())
}

fn acq() -> AcquisitionConfig {
    AcquisitionConfig::new(RATE, BLOCK)
}

/// Open, configured, armed and started on `inputs`.
fn running(e: &Emulator, inputs: &[u32]) -> LanXiBackend {
    running_with(e, inputs, limits())
}

fn running_with(e: &Emulator, inputs: &[u32], limits: Limits) -> LanXiBackend {
    let mut b = backend_with(e, inputs, limits);
    b.open().unwrap();
    b.configure(&rows(inputs.len() as u32), &acq()).unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b
}

/// Read `frames` frames, or up to what ends the stream.
fn read(b: &mut dyn Backend, width: usize, frames: usize) -> Result<Vec<f32>, HalError> {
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

/// The error that ends the stream.
fn read_to_error(b: &mut LanXiBackend, width: usize) -> HalError {
    read(b, width, usize::MAX / width).unwrap_err()
}

/// Wait for the module to be in a state; the socket thread puts it there.
fn module_reaches(e: &Emulator, state: &str) {
    let until = Instant::now() + Duration::from_secs(10);
    while e.state() != state {
        assert!(Instant::now() < until, "still {}", e.state());
        std::thread::sleep(Duration::from_millis(5));
    }
}

#[test]
fn a_block_is_the_signal_in_each_rows_units() {
    let e = emulator(|_| {});
    let mut b = backend(&e, &[3, 1]);
    b.open().unwrap();
    // Row 1 is input 3 and row 2 is input 1: the module gives the streams in its order.
    let (mut one, mut two) = (row(1), row(2));
    one.sensitivity_mv_per_eu = 100.0;
    one.range_max = 50.0;
    two.sensitivity_mv_per_eu = 2000.0;
    two.range_max = 4.0;
    let actual = b.configure(&table(vec![one, two]), &acq()).unwrap();
    assert_eq!(
        actual,
        ConfiguredActual {
            actual_rate_hz: RATE,
            block_frames: BLOCK,
            group_delay_frames: None
        }
    );
    b.arm().unwrap();
    b.start().unwrap();
    let got = read(&mut b, 2, 8192).unwrap();
    // The first sample says where the run began; every one after it is the next.
    let first = ((f64::from(got[0]) / 10.0 - 3.0) * 1e5).round() as u64;
    for (k, frame) in got.chunks(2).enumerate() {
        let v3 = marked(3, first + k as u64, RATE);
        let v1 = marked(1, first + k as u64, RATE);
        // 24 bits of 11.9 V is 1.4 uV; a sample is 10 uV from the next.
        assert!(
            (f64::from(frame[0]) / 10.0 - v3).abs() < 3e-6,
            "{k}: {frame:?}"
        );
        assert!(
            (f64::from(frame[1]) * 2.0 - v1).abs() < 3e-6,
            "{k}: {frame:?}"
        );
    }
    assert_eq!(b.poll_status().sample_counter, 8192);
    assert!(b.poll_status().message.contains("EMULATED"));
    assert!(b.is_emulated());
}

#[test]
fn volts_become_units_as_everywhere_else() {
    let e = emulator(|_| {});
    let mut b = backend(&e, &[1]);
    b.open().unwrap();
    let mut c = row(1);
    c.sensitivity_mv_per_eu = 10.17;
    c.range_max = 100.0;
    b.configure(&table(vec![c]), &acq()).unwrap();
    for v in [0.0, 1.0, -0.123_456_789, 9.999_999] {
        let want = hertzforge_dsp::eu::volts_to_eu(v, 10.17);
        assert_eq!(b.plan()[0].to_eu(v).to_bits(), want.to_bits());
    }
}

#[test]
fn it_claims_no_output_no_shared_clock_and_no_abort_time() {
    let e = emulator(|p| p.outputs = 2);
    let mut b = running(&e, &[1]);
    let caps = b.caps();
    assert_eq!(caps.loop_owner, LoopOwner::HostClosesLoop);
    assert_eq!(caps.clock, ClockDomain::Unknown);
    assert_eq!(caps.max_input_channels, 1);
    assert_eq!(caps.max_output_channels, 0);
    assert_eq!(caps.abort_latency_bound, None);
    assert_eq!(caps.output_buffer, None);
    assert_eq!(caps.sample_rate_hz, RATE);
    assert!(matches!(
        b.write_drive(&[0.0]),
        Err(HalError::Unsupported(_))
    ));
}

#[test]
fn a_whole_run_sends_the_generator_nothing() {
    let e = emulator(|p| p.outputs = 2);
    let mut b = running(&e, &[1, 2]);
    read(&mut b, 2, 1024).unwrap();
    b.stop().unwrap();
    b.close().unwrap();
    let sent = e.commands();
    // The whole list, so a command nobody thought of shows up here.
    let commands: Vec<&str> = sent
        .iter()
        .filter(|c| !c.starts_with("GET"))
        .map(|c| c.as_str())
        .collect();
    assert_eq!(
        commands,
        [
            "PUT /rest/rec/open",
            "PUT /rest/rec/create",
            "PUT /rest/rec/channels/input",
            "POST /rest/rec/measurements",
            "PUT /rest/rec/measurements/stop",
            "PUT /rest/rec/finish",
            "PUT /rest/rec/close"
        ]
    );
    assert!(!sent.iter().any(|c| c.contains("generator")), "{sent:?}");
    assert_eq!(e.state(), "Idle");
}

#[test]
fn each_table_refusal_names_its_row() {
    let e = emulator(|_| {});
    let refused = |inputs: &[u32], channels: Vec<Channel>, says: &str| {
        let mut b = backend(&e, inputs);
        b.open().unwrap();
        let why = b.configure(&table(channels), &acq()).unwrap_err();
        assert!(matches!(why, HalError::Config(_)), "{why:?}");
        let why = why.to_string();
        assert!(why.contains("row 7") && why.contains(says), "{why}");
        assert_eq!(e.state(), "RecorderOpened");
    };
    let with = |edit: &dyn Fn(&mut Channel)| {
        let mut c = row(7);
        edit(&mut c);
        c
    };
    let drive = with(&|c| c.role = ChannelRole::Drive);
    refused(
        &[1, 2],
        vec![row(1), drive],
        "no LAN-XI output was assigned",
    );
    refused(&[1], vec![row(1), row(7)], "1 input(s) were assigned");
    refused(&[5], vec![row(7)], "no input 5");
    refused(&[2, 2], vec![row(1), row(7)], "already on row 1");
    refused(&[1], vec![with(&|c| c.range_max = 32.0)], "32 V full scale");
    let e2 = emulator(|p| p.filters = vec!["DC".into()]);
    let mut b = backend(&e2, &[1]);
    b.open().unwrap();
    let iepe = with(&|c| c.interface = Interface::Iepe);
    let why = b.configure(&table(vec![iepe]), &acq()).unwrap_err();
    let why = why.to_string();
    assert!(why.contains("row 7") && why.contains("0.7 Hz"), "{why}");
}

#[test]
fn a_physical_channel_of_another_device_is_refused() {
    let e = emulator(|_| {});
    let device = device_id(e.addr());
    let bad = [
        "192.0.2.1/ai1".to_string(),
        format!("{device}/ai0"),
        format!("{device}/ao1"),
        device,
    ];
    for physical in bad {
        let mut b = LanXiBackend::with_limits(e.addr(), vec![physical.clone()], limits());
        b.open().unwrap();
        let why = b.configure(&rows(1), &acq()).unwrap_err().to_string();
        assert!(
            why.contains(&format!("{physical:?} is not an input")),
            "{why}"
        );
    }
}

#[test]
fn the_smallest_range_that_covers_the_row_is_set() {
    let e = emulator(|_| {});
    for (mv_per_eu, max_eu, range) in [
        (10.0, 100.0, "1 Vpeak"),
        (10.0, 100.1, "10 Vpeak"),
        (1000.0, 10.0, "10 Vpeak"),
        (1000.0, 0.2, "0.316 Vpeak"),
    ] {
        let mut b = backend(&e, &[1]);
        b.open().unwrap();
        let mut c = row(1);
        c.sensitivity_mv_per_eu = mv_per_eu;
        c.range_max = max_eu;
        b.configure(&table(vec![c]), &acq()).unwrap();
        assert_eq!(b.plan()[0].setup.range, range, "{mv_per_eu} x {max_eu}");
    }
}

/// The module lists the filter and would take the setting. Nothing has shown that its
/// sensor current works, so the row is refused.
#[test]
fn an_iepe_row_on_a_module_with_no_shown_sensor_current_is_refused() {
    let e = emulator(|p| p.type_number = "3160".into());
    let mut b = backend(&e, &[1]);
    b.open().unwrap();
    assert!(!b.is_emulated());
    let mut c = row(1);
    c.interface = Interface::Iepe;
    let why = b.configure(&table(vec![c]), &acq()).unwrap_err();
    let why = why.to_string();
    assert!(
        why.contains("row 1") && why.contains("has not been shown to work on a type 3160"),
        "{why}"
    );
    b.configure(&rows(1), &acq()).unwrap();
}

#[test]
fn a_rate_the_module_does_not_list_is_refused() {
    let e = emulator(|_| {});
    let mut b = backend(&e, &[1]);
    b.open().unwrap();
    for rate in [16_000.0, 16_384.5, 51_200.0, 262_144.0, 0.0, f64::NAN] {
        let asked = AcquisitionConfig::new(rate, BLOCK);
        let why = b.configure(&rows(1), &asked).unwrap_err();
        assert!(matches!(why, HalError::Config(_)), "{why:?}");
        assert!(why.to_string().contains("16384"), "{why}");
    }
}

/// Each ends the read, says what it was and on which input, says it again when asked
/// again, and leaves the module stopped.
fn ends_the_read(fault: Fault, limits: Limits, lost: bool, says: &str) {
    let e = emulator(|_| {});
    let mut b = running_with(&e, &[1, 2], limits);
    read(&mut b, 2, 512).unwrap();
    e.inject(fault);
    let why = read_to_error(&mut b, 2);
    assert_eq!(matches!(why, HalError::Disconnected(_)), lost, "{why:?}");
    assert_eq!(matches!(why, HalError::Io(_)), !lost, "{why:?}");
    let text = why.to_string();
    assert!(text.contains("/ai2") && text.contains(says), "{text}");
    let again = b.read_input(&mut [0.0; 512]).unwrap_err().to_string();
    assert_eq!(again, text);
    let status = b.poll_status();
    assert!(
        status.faulted && status.message.contains(says),
        "{status:?}"
    );
    module_reaches(&e, "RecorderOpened");
}

#[test]
fn a_dropped_socket_is_a_lost_connection() {
    ends_the_read(Fault::DropStream(2), limits(), true, "closed the stream");
}

#[test]
fn an_overrun_ends_the_read() {
    ends_the_read(Fault::Overrun(2), limits(), false, "overrun");
}

#[test]
fn a_stalled_stream_ends_the_read_and_is_named() {
    let quick = Limits {
        quiet: Duration::from_millis(500),
        ..limits()
    };
    ends_the_read(Fault::StallStream(2), quick, false, "no samples for 0.5 s");
}

#[test]
fn samples_missing_with_no_word_from_the_module_end_the_read() {
    ends_the_read(Fault::Gap(2), limits(), false, "time stamps");
}

#[test]
fn bytes_that_are_not_the_protocol_end_the_read() {
    ends_the_read(Fault::Garbage(2), limits(), false, "de ad");
}

#[test]
fn a_scale_that_stops_fitting_the_range_ends_the_read() {
    ends_the_read(Fault::Rescale(2), limits(), false, "scale factor");
}

#[test]
fn streams_that_do_not_begin_together_are_refused_at_the_arm() {
    let e = emulator(|_| {});
    e.inject(Fault::StartLate(2, 1));
    let mut b = backend(&e, &[1, 2]);
    b.open().unwrap();
    b.configure(&rows(2), &acq()).unwrap();
    let why = b.arm().unwrap_err().to_string();
    // Which stream is heard first is the network's, so either may be the late one.
    assert!(why.contains("1.000 samples from the first"), "{why}");
    assert_eq!(e.state(), "RecorderOpened");
    assert!(b.start().is_err());
}

/// The engine ends a run after 4 blocks with no samples, and a message this long is the
/// only sample there is until the next.
#[test]
fn a_module_that_sends_too_much_at_a_time_for_the_loop_is_refused_at_the_arm() {
    for (samples, taken) in [(2 * BLOCK, true), (2 * BLOCK + 1, false)] {
        let e = emulator(|p| p.message_samples = samples);
        let mut b = backend(&e, &[1, 2]);
        b.open().unwrap();
        b.configure(&rows(2), &acq()).unwrap();
        match b.arm() {
            Ok(()) => assert!(taken, "{samples}"),
            Err(why) => {
                let why = why.to_string();
                assert!(!taken, "{samples}: {why}");
                assert!(why.contains("sends 513 samples at a time"), "{why}");
                assert_eq!(e.state(), "RecorderOpened");
            }
        }
    }
}

#[test]
fn a_loop_that_falls_behind_gets_an_overrun_not_a_gap() {
    let e = emulator(|_| {});
    let mut b = backend(&e, &[1]);
    b.open().unwrap();
    let fast = AcquisitionConfig::new(131_072.0, BLOCK);
    b.configure(&rows(1), &fast).unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    read(&mut b, 1, 1024).unwrap();
    // The ring holds 2 s.
    std::thread::sleep(Duration::from_millis(2300));
    let why = b.read_input(&mut [0.0; BLOCK]).unwrap_err();
    assert!(matches!(why, HalError::Io(_)), "{why:?}");
    assert!(why.to_string().contains("overrun"), "{why}");
}

#[test]
fn the_modules_clipped_and_invalid_flags_set_the_overload() {
    let e = emulator(|_| {});
    let mut b = running(&e, &[1, 2, 3]);
    read(&mut b, 3, 512).unwrap();
    assert_eq!(b.input_overloads(), [false; 3]);
    b.take_warnings();
    e.inject(Fault::Quality(2, 2));
    e.inject(Fault::Quality(3, 8));
    // Up and gone again between two reads: it was still an overload.
    e.inject(Fault::Quality(2, 0));
    std::thread::sleep(Duration::from_millis(100));
    read(&mut b, 3, 8192).unwrap();
    assert_eq!(b.input_overloads(), [false, true, true]);
    let said = b.take_warnings().join("\n");
    assert!(
        said.contains("/ai2: the module says it was clipped"),
        "{said}"
    );
    assert!(said.contains("/ai3: the module calls it invalid"), "{said}");
    // Latched across a stop and a start, and cleared by the next configure.
    b.stop().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    assert_eq!(b.input_overloads(), [false, true, true]);
    b.stop().unwrap();
    b.configure(&rows(3), &acq()).unwrap();
    assert_eq!(b.input_overloads(), [false; 3]);
}

#[test]
fn a_fault_the_module_reported_before_the_start_is_the_runs() {
    let e = emulator(|_| {});
    let mut b = backend(&e, &[1, 2]);
    b.open().unwrap();
    b.configure(&rows(2), &acq()).unwrap();
    b.arm().unwrap();
    // One that is over, and one that is not and will not be reported again.
    e.inject(Fault::Quality(1, 8));
    e.inject(Fault::Quality(1, 0));
    e.inject(Fault::Quality(2, 8));
    std::thread::sleep(Duration::from_millis(100));
    b.start().unwrap();
    read(&mut b, 2, 256).unwrap();
    assert_eq!(b.input_overloads(), [false, true]);
}

#[test]
fn a_sample_at_98_percent_of_the_rows_range_sets_the_overload() {
    // The module's own limit is 11.9 V, so only the row's range says so.
    for (volts, over) in [(9.79, false), (9.81, true)] {
        let e = emulator(|p| p.signal = Arc::new(move |_, _, _| -volts));
        let mut b = running(&e, &[1]);
        read(&mut b, 1, 256).unwrap();
        assert_eq!(b.input_overloads(), [over], "{volts} V");
    }
}

fn iepe_table() -> ChannelTable {
    let mut c = row(1);
    c.interface = Interface::Iepe;
    c.units = Units::AccelG;
    c.sensitivity_mv_per_eu = 100.0;
    c.range_max = 100.0;
    table(vec![c, row(2)])
}

#[test]
fn an_iepe_input_settles_before_the_arm_returns_and_keeps_its_current() {
    // The bias step of a sensor through the high-pass, gone in about a second.
    let step = |input, k, rate: f64| match input {
        1 => 10.0 * (-(k as f64) / rate / 0.1).exp(),
        _ => 0.0,
    };
    let e = emulator(move |p| p.signal = Arc::new(step));
    let mut b = backend(&e, &[1, 2]);
    b.open().unwrap();
    b.configure(&iepe_table(), &acq()).unwrap();
    assert!(e.setup().is_none(), "no current before the arm");
    b.arm().unwrap();
    let setup = e.setup().unwrap();
    let set = |k: usize, member: &str| setup["channels"][k][member].clone();
    assert_eq!(
        (set(0, "ccld"), set(0, "filter")),
        (true.into(), "0.7 Hz".into())
    );
    assert_eq!(
        (set(1, "ccld"), set(1, "filter")),
        (false.into(), "DC".into())
    );
    let report = b.take_warnings().join("\n");
    assert!(report.contains("settled; ready"), "{report}");
    b.start().unwrap();
    let g = read(&mut b, 2, 256).unwrap();
    assert!(g.iter().all(|v| v.abs() < 0.01), "{:?}", &g[..4]);
    // The next run of the test finds the current on, and does not wait again.
    b.stop().unwrap();
    let began = Instant::now();
    b.arm().unwrap();
    assert!(began.elapsed() < Duration::from_millis(400));
    b.start().unwrap();
    read(&mut b, 2, 256).unwrap();
    let starts = |c: &&String| c.ends_with("POST /rest/rec/measurements");
    assert_eq!(e.commands().iter().filter(starts).count(), 1);
}

#[test]
fn an_iepe_input_that_does_not_settle_refuses_the_arm() {
    let e = emulator(|p| p.signal = Arc::new(|_, _, _| 11.0));
    let quick = Limits {
        settle_s: 1.5,
        ..limits()
    };
    let mut b = backend_with(&e, &[1, 2], quick);
    b.open().unwrap();
    b.configure(&iepe_table(), &acq()).unwrap();
    let why = b.arm().unwrap_err().to_string();
    assert!(
        why.contains("did not settle") && why.contains("/ai1"),
        "{why}"
    );
    assert_eq!(e.state(), "RecorderOpened");
    assert!(b.start().is_err());
}

/// The loop's calls while the module takes three seconds to answer anything.
#[test]
fn no_call_from_the_loop_waits_for_the_module() {
    let e = emulator(|_| {});
    let mut b = backend(&e, &[1]);
    b.open().unwrap();
    b.configure(&rows(1), &acq()).unwrap();
    b.arm().unwrap();
    e.inject(Fault::SlowAnswers(Duration::from_secs(1)));
    let quick = |name: &str, began: Instant| {
        let took = began.elapsed();
        assert!(took < Duration::from_millis(300), "{name} took {took:?}");
    };
    let t = Instant::now();
    b.start().unwrap();
    quick("start", t);
    read(&mut b, 1, 512).unwrap();
    e.inject(Fault::StallStream(1));
    std::thread::sleep(Duration::from_millis(50));
    let t = Instant::now();
    while b.read_input(&mut [0.0; BLOCK]).unwrap() != InputRead::NoDataYet {}
    quick("a read with nothing to read", t);
    let t = Instant::now();
    b.stop().unwrap();
    quick("stop", t);
    assert_eq!(b.read_input(&mut [0.0; BLOCK]).unwrap(), InputRead::Ended);
    let t = Instant::now();
    b.emergency_stop().unwrap();
    quick("emergency_stop", t);
    module_reaches(&e, "RecorderOpened");
}

#[test]
fn an_abort_ends_the_recording_and_the_next_arm_begins_another() {
    let e = emulator(|_| {});
    let mut b = running(&e, &[1]);
    read(&mut b, 1, 512).unwrap();
    b.emergency_stop().unwrap();
    assert_eq!(b.read_input(&mut [0.0; BLOCK]).unwrap(), InputRead::Ended);
    assert!(!b.poll_status().faulted);
    b.arm().unwrap();
    b.start().unwrap();
    read(&mut b, 1, 512).unwrap();
    b.close().unwrap();
    assert_eq!(e.state(), "Idle");
    let starts = |c: &&String| c.ends_with("POST /rest/rec/measurements");
    assert_eq!(e.commands().iter().filter(starts).count(), 2);
}

#[test]
fn a_run_after_a_fault_begins_another_recording() {
    let e = emulator(|_| {});
    let mut b = running(&e, &[1]);
    e.inject(Fault::Overrun(1));
    read_to_error(&mut b, 1);
    b.stop().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    read(&mut b, 1, 512).unwrap();
    assert!(!b.poll_status().faulted);
}

/// The samples left in the ring from before are no sign that the stream is alive.
#[test]
fn an_arm_between_runs_waits_for_new_samples() {
    let e = emulator(|_| {});
    let quiet = Duration::from_millis(700);
    let mut b = running_with(&e, &[1], Limits { quiet, ..limits() });
    read(&mut b, 1, 512).unwrap();
    b.stop().unwrap();
    // Samples nobody reads, then none.
    std::thread::sleep(Duration::from_millis(200));
    e.inject(Fault::StallStream(1));
    std::thread::sleep(Duration::from_millis(200));
    let why = b.arm().unwrap_err().to_string();
    assert!(why.contains("/ai1"), "{why}");
}

/// Refused at any of its commands, an arm fails with the step's name, leaves the module
/// with nothing set, and can be tried again.
#[test]
fn an_arm_refused_part_way_puts_the_module_back() {
    for (command, says) in [
        ("create", "making a setup"),
        ("channels/input", "setting its inputs"),
        ("measurements", "starting"),
    ] {
        let e = emulator(|_| {});
        let mut b = backend(&e, &[1]);
        b.open().unwrap();
        b.configure(&rows(1), &acq()).unwrap();
        e.inject(Fault::Refuse(command));
        let why = b.arm().unwrap_err().to_string();
        assert!(why.contains(says), "{command}: {why}");
        assert_eq!(e.state(), "RecorderOpened", "{command}");
        assert_eq!(b.take_warnings(), Vec::<String>::new(), "{command}");
        b.arm().unwrap();
        b.start().unwrap();
        read(&mut b, 1, 512).unwrap();
    }
}

#[test]
fn a_backend_that_is_dropped_leaves_the_module_idle() {
    let e = emulator(|_| {});
    drop(running(&e, &[1]));
    assert_eq!(e.state(), "Idle");
}

#[test]
fn a_module_in_use_or_not_there_is_refused_and_left_alone() {
    let e = emulator(|_| {});
    let _first = running(&e, &[1]);
    let before = e.commands().len();
    let mut second = backend(&e, &[2]);
    let why = second.open().unwrap_err().to_string();
    assert!(why.contains("another client has it"), "{why}");
    drop(second);
    assert_eq!(e.commands()[before..], ["GET /rest/rec/module/info"]);
    assert_eq!(e.state(), "RecorderRecording");

    let gone = emulator(|_| {});
    let mut b = backend(&gone, &[1]);
    drop(gone);
    let why = b.open().unwrap_err();
    assert!(matches!(why, HalError::Io(_)), "{why:?}");
    assert!(
        why.to_string().contains("no LAN-XI module answers"),
        "{why}"
    );
}

/// The module may take a command and do it later (page 92).
#[test]
fn each_command_is_waited_for_until_it_is_done() {
    let e = emulator(|_| {});
    e.inject(Fault::AcceptOnly(Duration::from_millis(100)));
    let mut b = running(&e, &[1, 2]);
    read(&mut b, 2, 512).unwrap();
    b.stop().unwrap();
    b.close().unwrap();
    assert_eq!(e.state(), "Idle");
    assert_eq!(b.take_warnings(), Vec::<String>::new());
}

#[test]
fn a_boxed_backend_gives_its_warnings_and_overloads() {
    let e = emulator(|p| p.signal = Arc::new(|_, _, _| 9.9));
    let mut b: Box<dyn Backend> = Box::new(running(&e, &[1]));
    read(&mut *b, 1, 256).unwrap();
    assert_eq!(b.input_overloads(), [true]);
    assert!(b.take_warnings().join("").contains("input overload"));
}

struct Count(usize);

impl ProcessStep for Count {
    fn process(&mut self, _input: &[f32], n_frames: usize, _drive_out: &mut Vec<f32>) {
        self.0 += n_frames;
    }
}

/// A run through the engine: a lost module is its own stop reason, never a test that
/// finished.
#[test]
fn an_engine_run_ends_by_name_when_the_module_goes() {
    for (fault, lost) in [(Fault::DropStream(1), true), (Fault::Overrun(1), false)] {
        let e = emulator(|_| {});
        let mut b = backend(&e, &[1]);
        b.open().unwrap();
        let table = rows(1);
        let actual = b.configure(&table, &acq()).unwrap();
        b.arm().unwrap();
        let mut cfg = EngineConfig::with_block(1, 0, &actual);
        // The build machine's scheduling is not under test.
        cfg.jitter_frac = hertzforge_engine::TEST_DISABLE_JITTER_GUARD;
        cfg.compute_budget = Some(hertzforge_engine::block::TEST_RELAX_COMPUTE_BUDGET);
        cfg.stall_deadline = Some(Duration::from_secs(5));
        let mut engine = Engine::new(cfg, &table, &b);
        let mut count = Count(0);
        // An end to the run, so a loss that is never noticed fails here and does not hang.
        let ticks = 10 * actual.actual_rate_hz as u64 / actual.block_frames as u64;
        b.start().unwrap();
        let reason = std::thread::scope(|s| {
            s.spawn(|| {
                std::thread::sleep(Duration::from_millis(500));
                e.inject(fault);
            });
            let mut sink = VecCaptureSink::default();
            engine.run(&mut b, &mut count, &mut sink, ticks).reason
        });
        assert!(count.0 > 4096, "{} frames", count.0);
        match reason {
            StopReason::Disconnected(why) if lost => assert!(why.contains("closed"), "{why}"),
            StopReason::BackendError(why) if !lost => assert!(why.contains("overrun"), "{why}"),
            other => panic!("{fault:?}: {other:?}"),
        }
    }
}
