//! The backend on the emulator: the safety properties end to end.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, HalError, InputRead};
use hertzforge_hal_dt9837::{
    plan_from_table, Dt9837Backend, DtConfig, Emulator, EmulatorParams, EmulatorProbe,
};
use std::time::{Duration, Instant};

const DEV: &str = "emulated:DT9837A-0";
const RATE: f64 = 10_000.0;
const BLOCK: usize = 200;

fn params(speed: f64, lead: usize) -> EmulatorParams {
    EmulatorParams {
        speed,
        output_lead_frames: Some(lead),
        ..EmulatorParams::default()
    }
}

fn backend(
    p: EmulatorParams,
    cfg: DtConfig,
    rate: f64,
    block: usize,
) -> (Dt9837Backend, EmulatorProbe) {
    let emu = Emulator::new(p);
    let probe = emu.probe();
    (
        Dt9837Backend::with_emulator(emu, cfg, AcquisitionConfig::new(rate, block)),
        probe,
    )
}

fn in_out() -> DtConfig {
    DtConfig::from_physical(&[format!("{DEV}/ai0")], &[format!("{DEV}/ao0")]).unwrap()
}

fn in_only() -> DtConfig {
    DtConfig::from_physical(&[format!("{DEV}/ai0")], &[]).unwrap()
}

/// Run like an engine for `seconds` of wall time: read a block, top the output
/// up with `level`.
fn pump(b: &mut Dt9837Backend, seconds: f64, level: f32) {
    let mut buf = vec![0.0f32; BLOCK];
    let until = Instant::now() + Duration::from_secs_f64(seconds);
    while Instant::now() < until {
        match b.read_input(&mut buf).unwrap() {
            InputRead::Frames(_) | InputRead::NoDataYet => {}
            InputRead::Ended => panic!("ended"),
        }
        let space = b.output_space().unwrap();
        if space > 0 {
            b.write_drive(&vec![level; space]).unwrap();
        }
    }
}

fn running(lead: usize) -> (Dt9837Backend, EmulatorProbe) {
    let (mut b, p) = backend(params(1.0, lead), in_out(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    (b, p)
}

#[test]
fn stop_tapers_the_drive_to_zero_over_250_ms() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.3, 1.0);
    b.stop().unwrap();
    let taper = b.take_stop_drive();
    let rate = b.caps().sample_rate_hz;
    assert_eq!(taper.len(), (0.25 * rate).round() as usize);
    assert_eq!(taper[0], 1.0);
    assert_eq!(*taper.last().unwrap(), 0.0);
    assert!(
        taper.windows(2).all(|w| w[1] <= w[0]),
        "the taper is not monotone"
    );
    // The pin played the whole taper and then nothing.
    let dac = p.dac_history();
    let at = dac
        .iter()
        .rposition(|v| *v == 1.0)
        .expect("the drive never played");
    let played: Vec<f32> = dac[at..at + taper.len()]
        .iter()
        .map(|v| *v as f32)
        .collect();
    assert_eq!(played, taper, "the pin did not play the taper");
    assert!(dac[at + taper.len()..].iter().all(|v| *v == 0.0));
    assert_eq!(p.pin_v(), 0.0);
    assert!(!p.output_running());
}

/// The taper starts from what the pin played, not from what the caller
/// asked for: drive past the ceiling is clipped before it is written, and a
/// non-finite sample is written as 0 V.
#[test]
fn the_stop_taper_starts_from_the_clipped_drive_and_is_what_played() {
    for (asked, from) in [(50.0f32, 2.0f32), (-50.0, -2.0), (f32::NAN, 0.0)] {
        let mut cfg = in_out();
        cfg.output.as_mut().unwrap().ceiling_v = 2.0;
        let (mut b, p) = backend(params(1.0, 256), cfg, RATE, BLOCK);
        b.open().unwrap();
        b.arm().unwrap();
        b.start().unwrap();
        pump(&mut b, 0.3, asked);
        b.stop().unwrap();
        let taper = b.take_stop_drive();
        let dac = p.dac_history();
        assert!(
            dac.iter().all(|v| v.abs() <= 2.0),
            "the pin went past the ceiling"
        );
        if from == 0.0 {
            assert!(taper.is_empty(), "a taper from 0 V: {:?}", &taper[..4]);
            continue;
        }
        assert_eq!(taper[0], from, "asked {asked}");
        assert!(taper.iter().all(|v| v.abs() <= 2.0));
        let at = dac
            .iter()
            .rposition(|v| *v == f64::from(from))
            .expect("the clipped drive never played");
        let played: Vec<f32> = dac[at..at + taper.len()]
            .iter()
            .map(|v| *v as f32)
            .collect();
        assert_eq!(played, taper, "the taper record is not what played");
    }
}

#[test]
fn abort_tapers_the_drive_to_zero_within_25_ms() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.3, -2.0);
    b.emergency_stop().unwrap();
    let taper = b.take_stop_drive();
    let rate = b.caps().sample_rate_hz;
    assert!(
        taper.len() as f64 / rate <= 0.025 + 1.0 / rate,
        "{} frames",
        taper.len()
    );
    assert_eq!(taper[0], -2.0);
    assert_eq!(*taper.last().unwrap(), 0.0);
    let dac = p.dac_history();
    let at = dac.iter().rposition(|v| *v == -2.0).unwrap();
    // From the taper's first frame the pin is at zero within 25 ms.
    let zero_by = at + (0.025 * rate).ceil() as usize;
    assert!(dac[zero_by..].iter().all(|v| *v == 0.0));
    assert_eq!(p.pin_v(), 0.0);
    assert!(!p.output_running() && !p.input_running());
}

/// An abort does not play out the queued drive: it replaces what the
/// driver has not taken, so the pin is at zero within the lead, the splice
/// margin and the 25 ms taper of the abort, however deep the queue.
#[test]
fn an_abort_replaces_the_queued_drive_instead_of_playing_it_out() {
    let lead = 256;
    let mut cfg = in_out();
    cfg.lookahead_blocks = 16; // 3200 frames queued: 320 ms
    let (mut b, p) = backend(params(1.0, lead), cfg, RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    pump(&mut b, 0.3, -2.0);
    let at = p.dac_history().len();
    b.emergency_stop().unwrap();
    let taper = b.take_stop_drive();
    assert_eq!(taper[0], -2.0);
    let dac = p.dac_history();
    let last = dac.iter().rposition(|v| *v != 0.0).unwrap();
    let frames = (last + 1 - at) as f64;
    let bound = lead as f64 + 0.025 * RATE + 0.025 * RATE + 0.005 * RATE;
    assert!(
        frames <= bound,
        "the pin reached zero {frames} frames after the abort; bound {bound}"
    );
    let played: Vec<f32> = dac[last + 2 - taper.len()..=last + 1]
        .iter()
        .map(|v| *v as f32)
        .collect();
    assert_eq!(played, taper, "the pin did not play the abort taper");
}

#[test]
fn a_stalled_writer_stops_the_output_at_zero_and_the_next_read_says_why() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.2, 0.75);
    // The loop stops calling.
    std::thread::sleep(Duration::from_millis(400));
    assert!(
        !p.output_running(),
        "the service thread did not stop the output"
    );
    assert_eq!(p.pin_v(), 0.0);
    let mut buf = vec![0.0f32; BLOCK];
    let e = b.read_input(&mut buf).unwrap_err();
    assert!(matches!(e, HalError::Io(_)), "{e:?}");
    assert!(
        e.to_string().contains("underrun") || e.to_string().contains("silent"),
        "{e}"
    );
    let e = b.write_drive(&[0.5]).unwrap_err();
    assert!(e.to_string().contains("0 V"), "{e}");
    assert!(b.poll_status().faulted);
}

/// A writer that comes back after the driver passed the last frame it wrote
/// hears the underrun at once, before the service thread's next look: the
/// run is faulted, and no drive lands in slots that have already played.
#[test]
fn a_writer_back_after_the_frontier_passed_hears_the_underrun() {
    let (mut b, p) = backend(params(0.0, 64), in_out(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    let space = b.output_space().unwrap();
    assert_eq!(b.write_drive(&vec![0.5; space]).unwrap(), space);
    // The driver takes everything queued and more, and the writer writes
    // again at once.
    p.advance(1.0);
    let e = b
        .write_drive(&vec![0.5; BLOCK])
        .expect_err("the underrun was hidden");
    assert!(e.to_string().contains("underrun"), "{e}");
    assert!(b.poll_status().faulted);
    assert_eq!(b.output_space(), Some(0));

    // The same when the writer first asks for space.
    let (mut b, p) = backend(params(0.0, 64), in_out(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    let space = b.output_space().unwrap();
    b.write_drive(&vec![0.5; space]).unwrap();
    p.advance(1.0);
    assert_eq!(b.output_space(), Some(0));
    assert!(b.poll_status().faulted, "output_space hid the underrun");
}

/// A stop the card refuses leaves the output scan running on a buffer of
/// zeros that is kept alive, faults the backend, refuses the next arm, and
/// is retried until it goes through.
#[test]
fn an_output_that_will_not_stop_plays_zeros_and_the_stop_is_retried() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.3, 1.0);
    p.fail_output_stops(u32::MAX);
    b.stop().unwrap();
    assert!(p.output_running(), "setup: the stop did not fail");
    assert!(b.poll_status().faulted);
    assert!(b.take_warnings().iter().any(|w| w.contains("did not stop")));
    let at = p.dac_history().len();
    // Long enough for the scan to come round the whole buffer.
    std::thread::sleep(Duration::from_millis(1500));
    let dac = p.dac_history();
    assert!(
        dac.len() > at + 12_000,
        "setup: the scan did not keep running"
    );
    assert!(
        dac[at..].iter().all(|v| *v == 0.0),
        "old drive came round after the failed stop"
    );
    assert!(b.arm().is_err(), "armed over a scan that never stopped");
    p.fail_output_stops(0);
    let t0 = Instant::now();
    while p.output_running() && t0.elapsed() < Duration::from_secs(1) {
        std::thread::sleep(Duration::from_millis(1));
    }
    assert!(!p.output_running(), "the stop was not retried");
    assert_eq!(p.pin_v(), 0.0);
    b.arm().unwrap();
}

/// A fault in the thread that watches the output stops the output at 0 V
/// and faults the run; it is never swallowed.
#[test]
fn a_panic_in_the_output_service_stops_the_output_and_faults_the_run() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.2, 1.0);
    p.panic_on_output_status();
    let t0 = Instant::now();
    while p.output_running() && t0.elapsed() < Duration::from_secs(1) {
        std::thread::sleep(Duration::from_millis(1));
    }
    assert!(!p.output_running(), "the output kept running unwatched");
    assert_eq!(p.pin_v(), 0.0);
    let st = b.poll_status();
    assert!(st.faulted, "{}", st.message);
    assert!(st.message.contains("panicked"), "{}", st.message);
}

#[test]
fn an_unplug_mid_run_is_disconnected() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.1, 0.5);
    p.unplug();
    let mut buf = vec![0.0f32; BLOCK];
    let e = b.read_input(&mut buf).unwrap_err();
    assert!(matches!(e, HalError::Disconnected(_)), "{e:?}");
    // The abort after it is safe and never panics.
    b.emergency_stop().unwrap();
    b.close().unwrap();
}

/// The library counts samples, and its transfers land part of a frame. A
/// reader exactly a ring behind has lost nothing; one sample more and the
/// first unread sample is gone, which is an overrun.
#[test]
fn a_reader_one_sample_past_a_ring_behind_is_an_overrun() {
    let two =
        || DtConfig::from_physical(&[format!("{DEV}/ai0"), format!("{DEV}/ai1")], &[]).unwrap();
    // The input ring holds 2 s.
    let ring_s = 2.0;
    for extra in [0usize, 1] {
        let (mut b, p) = backend(params(0.0, 64), two(), RATE, BLOCK);
        b.open().unwrap();
        b.arm().unwrap();
        b.start().unwrap();
        let from = p.input_frames();
        let ring = (ring_s * RATE) as u64;
        p.advance(ring_s - 5.0 / RATE);
        while p.input_frames() - from < ring {
            p.advance(0.1 / RATE);
        }
        assert_eq!(p.input_frames() - from, ring);
        if extra > 0 {
            p.land_partial_input_frame(extra);
        }
        let mut buf = vec![0.0f32; 2 * BLOCK];
        let r = b.read_input(&mut buf);
        if extra == 0 {
            assert!(matches!(r, Ok(InputRead::Frames(_))), "{r:?}");
        } else {
            let e = r.expect_err("a lost sample was read as data");
            assert!(e.to_string().contains("overwritten"), "{e}");
        }
    }
}

#[test]
fn an_input_overrun_is_an_error_not_skipped_data() {
    // The driver's own overrun.
    let (mut b, p) = backend(params(0.0, 64), in_only(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    p.advance(0.05);
    let mut buf = vec![0.0f32; BLOCK];
    assert!(matches!(
        b.read_input(&mut buf).unwrap(),
        InputRead::Frames(_)
    ));
    p.inject_input_overrun();
    let e = b.read_input(&mut buf).unwrap_err();
    assert!(e.to_string().contains("overran"), "{e}");

    // A reader that falls a ring behind.
    let (mut b, p) = backend(params(0.0, 64), in_only(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    p.advance(0.05);
    assert!(matches!(
        b.read_input(&mut buf).unwrap(),
        InputRead::Frames(_)
    ));
    p.advance(2.5);
    let e = b.read_input(&mut buf).unwrap_err();
    assert!(matches!(e, HalError::Io(_)), "{e:?}");
    assert!(e.to_string().contains("overwritten"), "{e}");
}

fn overload_at(volts: f64) -> Vec<bool> {
    let (mut b, p) = backend(params(0.0, 64), in_only(), RATE, BLOCK);
    p.set_plant(Box::new(move |_t, _drive, inputs| inputs[0] = volts));
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    p.advance(0.05);
    let mut buf = vec![0.0f32; BLOCK];
    assert!(matches!(
        b.read_input(&mut buf).unwrap(),
        InputRead::Frames(_)
    ));
    b.input_overloads()
}

#[test]
fn an_input_at_98_percent_of_its_range_latches_the_overload() {
    // The row is +/-10 V in volts.
    assert_eq!(overload_at(9.8), vec![true]);
    assert_eq!(overload_at(-9.85), vec![true]);
    assert_eq!(overload_at(9.7), vec![false]);
}

/// The overload latches from configure to configure: a new start does not
/// clear it, the next configure does.
#[test]
fn an_overload_stays_latched_across_starts_until_the_next_configure() {
    let level = std::sync::Arc::new(std::sync::Mutex::new(9.9f64));
    let (mut b, p) = backend(params(0.0, 64), in_only(), RATE, BLOCK);
    let l = std::sync::Arc::clone(&level);
    p.set_plant(Box::new(move |_t, _drive, inputs| {
        inputs[0] = *l.lock().unwrap()
    }));
    let mut buf = vec![0.0f32; BLOCK];
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    p.advance(0.05);
    assert!(matches!(
        b.read_input(&mut buf).unwrap(),
        InputRead::Frames(_)
    ));
    assert_eq!(b.input_overloads(), vec![true]);
    b.stop().unwrap();
    // A quiet second run: still latched.
    *level.lock().unwrap() = 0.1;
    b.arm().unwrap();
    b.start().unwrap();
    p.advance(0.05);
    assert!(matches!(
        b.read_input(&mut buf).unwrap(),
        InputRead::Frames(_)
    ));
    assert_eq!(b.input_overloads(), vec![true], "a start cleared the latch");
    b.stop().unwrap();
    let mut c = Channel::new(1);
    c.role = ChannelRole::Control;
    c.units = Units::VoltageV;
    c.sensitivity_mv_per_eu = 1000.0;
    c.range_max = 10.0;
    let table = ChannelTable {
        channels: vec![c],
        ..ChannelTable::default()
    };
    b.configure(&table, &AcquisitionConfig::new(RATE, BLOCK))
        .unwrap();
    assert_eq!(
        b.input_overloads(),
        vec![false],
        "configure did not clear it"
    );
}

fn iepe_table(sens: f64, range: f64) -> ChannelTable {
    let mut c = Channel::new(1);
    c.role = ChannelRole::Control;
    c.interface = Interface::Iepe;
    c.units = Units::AccelG;
    c.sensitivity_mv_per_eu = sens;
    c.range_max = range;
    ChannelTable {
        channels: vec![c],
        ..ChannelTable::default()
    }
}

#[test]
fn iepe_inputs_settle_before_arm_returns() {
    let table = iepe_table(100.0, 50.0);
    let cfg = plan_from_table(&table, &[format!("{DEV}/ai0")], &[]).unwrap();
    let (mut b, p) = backend(params(50.0, 64), cfg, 1000.0, 100);
    b.open().unwrap();
    assert_eq!(
        p.input_setup(0).map(|s| s.2),
        Some(true),
        "IEPE was not turned on"
    );
    b.arm().unwrap();
    let w = b.take_warnings();
    assert!(w.iter().any(|l| l.contains("settled")), "{w:?}");
    b.start().unwrap();
    let mut buf = vec![0.0f32; 100];
    let InputRead::Frames(n) = b.read_input(&mut buf).unwrap() else {
        panic!("no frames")
    };
    // The bias step (10 V, 100 g at 100 mV/g) has decayed: nothing near the
    // row's 50 g.
    let peak = buf[..n].iter().fold(0.0f32, |m, v| m.max(v.abs()));
    assert!(peak < 0.5, "the first block after arm peaked at {peak} g");
    assert_eq!(b.input_overloads(), vec![false]);
}

#[test]
fn another_variant_is_refused_by_name_and_a_missing_module_says_so() {
    let p = EmulatorParams {
        product: "DT9837B".into(),
        ..params(0.0, 64)
    };
    let cfg = DtConfig::from_physical(&["emulated:DT9837B-0/ai0".into()], &[]).unwrap();
    let (mut b, _) = backend(p, cfg, RATE, BLOCK);
    let e = b.open().unwrap_err().to_string();
    assert!(e.contains("DT9837B") && e.contains("DT9837A only"), "{e}");

    let cfg = DtConfig::from_physical(&["emulated:DT9837A-7/ai0".into()], &[]).unwrap();
    let (mut b, _) = backend(params(0.0, 64), cfg, RATE, BLOCK);
    let e = b.open().unwrap_err().to_string();
    assert!(e.contains("no DT9837A found"), "{e}");
}

#[test]
fn the_output_to_input_offset_is_measured_at_each_start_and_kept_steady() {
    let (mut b, p) = backend(params(0.0, 64), in_out(), RATE, BLOCK);
    b.open().unwrap();
    let rate = b.caps().sample_rate_hz;
    let mut offsets = Vec::new();
    for _ in 0..2 {
        b.arm().unwrap();
        b.start().unwrap();
        let mut phase = 0.0f64;
        let mut buf = vec![0.0f32; BLOCK];
        // The search runs off the loop thread: keep the loop going until it
        // answers.
        let until = Instant::now() + Duration::from_secs(60);
        let mut ticks = 0;
        while (ticks < 100 || b.output_to_input_offset_frames().is_none()) && Instant::now() < until
        {
            ticks += 1;
            p.advance(BLOCK as f64 / rate);
            let _ = b.read_input(&mut buf).unwrap();
            let space = b.output_space().unwrap();
            let d: Vec<f32> = (0..space)
                .map(|_| {
                    phase += 2.0 * std::f64::consts::PI * 237.0 / rate;
                    (0.5 * phase.sin()) as f32
                })
                .collect();
            b.write_drive(&d).unwrap();
        }
        offsets.push(b.output_to_input_offset_frames().expect("not measured"));
        // Let the stop's wait run on the simulated clock.
        let probe = p.clone();
        let ticker = std::thread::spawn(move || {
            for _ in 0..400 {
                probe.advance(0.005);
                std::thread::sleep(Duration::from_millis(1));
            }
        });
        b.stop().unwrap();
        ticker.join().unwrap();
    }
    let lead = b.output_lead_frames() as i64;
    let la = b.caps().output_buffer.unwrap().min_lookahead_frames as i64;
    // The converter's 29 frames, behind the lead and the lookahead silence the
    // start put ahead of the caller's drive.
    let past = offsets[0] - lead - la;
    assert!(
        (26..=31).contains(&past),
        "{offsets:?}, lead {lead}, lookahead {la}"
    );
    // The second start lands off the sample grid, so it may sit a frame
    // apart; a change is reported, never hidden.
    assert!((offsets[0] - offsets[1]).abs() <= 1, "{offsets:?}");
    let w = b.take_warnings();
    let moved = w.iter().any(|l| l.contains("moved"));
    assert_eq!(moved, offsets[0] != offsets[1], "{offsets:?} {w:?}");
}

#[test]
fn a_drive_configuration_below_10_khz_is_refused_with_its_reason() {
    let (mut b, _) = backend(params(0.0, 64), in_out(), 5_000.0, 100);
    let e = b.open().unwrap_err();
    assert!(matches!(e, HalError::Config(_)), "{e:?}");
    assert!(e.to_string().contains("10000 Hz or more"), "{e}");
}

#[test]
fn a_row_over_ten_volts_is_refused() {
    let table = iepe_table(100.0, 200.0);
    let e = plan_from_table(&table, &[format!("{DEV}/ai0")], &[]).unwrap_err();
    assert!(e.to_string().contains("20 V"), "{e}");
}
