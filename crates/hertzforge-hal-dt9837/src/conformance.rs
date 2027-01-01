//! The backend's safety properties end to end, run over every driver the
//! tests can build: the emulator (the `uldaq` model) and the DT-Open Layers
//! binding on its fake SDK. Each scenario is written once, against [`Rig`],
//! and instantiated per driver at the bottom, so a property the backend
//! promises is checked through each binding's own queue and stop logic.
//!
//! `tests/emulated_backend.rs` keeps the emulator's copy through the public
//! API; this module is where a new binding joins.

use crate::backend::Dt9837Backend;
use crate::config::{plan_from_table, DtConfig};
use crate::emulator::{Emulator, EmulatorParams, EmulatorProbe, DAC_DELAY_FRAMES};
use crate::openlayers::fake::{Fake, FakeParams, FakeProbe, FAKE_READBACK_DELAY};
use crate::openlayers::OlDriver;
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, HalError, InputRead};
use std::time::{Duration, Instant};

const RATE: f64 = 10_000.0;
const BLOCK: usize = 200;
/// The emulator's lead in these scenarios (the binding's is its own).
const EMU_LEAD: usize = 256;

/// What a scenario needs from the device under a backend.
pub(crate) trait Probe: Send + Sync {
    fn advance(&self, seconds: f64);
    fn dac_history(&self) -> Vec<f64>;
    fn pin_v(&self) -> f64;
    fn output_running(&self) -> bool;
    fn input_running(&self) -> bool;
    fn unplug(&self);
    /// The device's own input overrun.
    fn force_input_overrun(&self);
    /// The device's own output underrun.
    fn force_output_underrun(&self);
    /// Input 0 at the connector, volts.
    fn set_input_v(&self, volts: f64);
    /// What the pin plays for a drive frame of `volts` (the converter's
    /// quantisation, if it has one).
    fn played(&self, volts: f32) -> f64;
    /// Break the call the output is watched by, or mend it.
    fn break_output_status(&self, broken: bool);
    /// Refuse the next `n` output stops.
    fn fail_output_stops(&self, n: u32);
}

/// One driver the scenarios run over.
pub(crate) trait Rig {
    /// The device id of its one module.
    const DEV: &'static str;
    /// Frames from the pin to the readback column.
    const READBACK_DELAY: i64;
    /// The driver keeps one output scan playing zeros between runs.
    const KEPT: bool;
    /// A backend on a fresh device; `speed` 0 is a clock moved by hand.
    fn make(speed: f64, cfg: DtConfig, rate: f64, block: usize) -> (Dt9837Backend, Box<dyn Probe>);
    /// A backend whose only module is a DT9837B, planned onto it.
    fn variant() -> Dt9837Backend;
}

impl Probe for EmulatorProbe {
    fn advance(&self, seconds: f64) {
        EmulatorProbe::advance(self, seconds)
    }
    fn dac_history(&self) -> Vec<f64> {
        EmulatorProbe::dac_history(self)
    }
    fn pin_v(&self) -> f64 {
        EmulatorProbe::pin_v(self)
    }
    fn output_running(&self) -> bool {
        EmulatorProbe::output_running(self)
    }
    fn input_running(&self) -> bool {
        EmulatorProbe::input_running(self)
    }
    fn unplug(&self) {
        EmulatorProbe::unplug(self)
    }
    fn force_input_overrun(&self) {
        self.inject_input_overrun()
    }
    fn force_output_underrun(&self) {
        self.inject_output_underrun()
    }
    fn set_input_v(&self, volts: f64) {
        self.set_plant(Box::new(move |_t, _drive, inputs| inputs[0] = volts));
    }
    fn played(&self, volts: f32) -> f64 {
        f64::from(volts)
    }
    fn break_output_status(&self, broken: bool) {
        if broken {
            self.panic_on_output_status()
        } else {
            self.mend_output_status()
        }
    }
    fn fail_output_stops(&self, n: u32) {
        EmulatorProbe::fail_output_stops(self, n)
    }
}

impl Probe for FakeProbe {
    fn advance(&self, seconds: f64) {
        FakeProbe::advance(self, seconds)
    }
    fn dac_history(&self) -> Vec<f64> {
        FakeProbe::dac_history(self)
    }
    fn pin_v(&self) -> f64 {
        FakeProbe::pin_v(self)
    }
    fn output_running(&self) -> bool {
        FakeProbe::output_running(self)
    }
    fn input_running(&self) -> bool {
        FakeProbe::input_running(self)
    }
    fn unplug(&self) {
        self.remove()
    }
    fn force_input_overrun(&self) {
        self.starve_input()
    }
    fn force_output_underrun(&self) {
        self.hold_done(true)
    }
    fn set_input_v(&self, volts: f64) {
        self.set_input(move |_, ch| if ch == 0 { volts } else { 0.0 })
    }
    fn played(&self, volts: f32) -> f64 {
        crate::openlayers::fake::played(f64::from(volts))
    }
    fn break_output_status(&self, _broken: bool) {
        unreachable!("only a kept output needs it")
    }
    fn fail_output_stops(&self, n: u32) {
        FakeProbe::fail_output_stops(self, n)
    }
}

pub(crate) struct Emu;

impl Rig for Emu {
    const DEV: &'static str = "emulated:DT9837A-0";
    const READBACK_DELAY: i64 = DAC_DELAY_FRAMES as i64;
    const KEPT: bool = true;
    fn make(speed: f64, cfg: DtConfig, rate: f64, block: usize) -> (Dt9837Backend, Box<dyn Probe>) {
        let emu = Emulator::new(EmulatorParams {
            speed,
            output_lead_frames: Some(EMU_LEAD),
            ..EmulatorParams::default()
        });
        let probe = emu.probe();
        (
            Dt9837Backend::with_emulator(emu, cfg, AcquisitionConfig::new(rate, block)),
            Box::new(probe),
        )
    }
    fn variant() -> Dt9837Backend {
        let emu = Emulator::new(EmulatorParams {
            product: "DT9837B".into(),
            speed: 0.0,
            ..EmulatorParams::default()
        });
        let cfg = DtConfig::from_physical(&["emulated:DT9837B-0/ai0".into()], &[]).unwrap();
        Dt9837Backend::with_emulator(emu, cfg, AcquisitionConfig::new(RATE, BLOCK))
    }
}

pub(crate) struct Ol;

impl Rig for Ol {
    const DEV: &'static str = "openlayers:DT9837A(00)";
    const READBACK_DELAY: i64 = FAKE_READBACK_DELAY as i64;
    const KEPT: bool = false;
    fn make(speed: f64, cfg: DtConfig, rate: f64, block: usize) -> (Dt9837Backend, Box<dyn Probe>) {
        let fake = Fake::new(FakeParams {
            speed,
            ..FakeParams::default()
        });
        let probe = fake.probe();
        (
            Dt9837Backend::with_driver(
                Box::new(OlDriver::new(Box::new(fake), true)),
                cfg,
                AcquisitionConfig::new(rate, block),
            ),
            Box::new(probe),
        )
    }
    fn variant() -> Dt9837Backend {
        let fake = Fake::new(FakeParams {
            boards: vec![("DT9837B(00)".into(), "DT9837B".into())],
            ..FakeParams::default()
        });
        let cfg = DtConfig::from_physical(&["openlayers:DT9837B(00)/ai0".into()], &[]).unwrap();
        Dt9837Backend::with_driver(
            Box::new(OlDriver::new(Box::new(fake), true)),
            cfg,
            AcquisitionConfig::new(RATE, BLOCK),
        )
    }
}

fn in_out<R: Rig>() -> DtConfig {
    DtConfig::from_physical(&[format!("{}/ai0", R::DEV)], &[format!("{}/ao0", R::DEV)]).unwrap()
}

fn in_only<R: Rig>() -> DtConfig {
    DtConfig::from_physical(&[format!("{}/ai0", R::DEV)], &[]).unwrap()
}

/// Run like an engine for `seconds` of wall time: read a block, top the
/// output up with `level`.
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

/// Where the stop's taper starts in the pin's history, found from its end:
/// the last frame the pin played off zero is the taper's last frame off zero.
fn taper_start(p: &dyn Probe, dac: &[f64], taper: &[f32]) -> usize {
    let end = dac.iter().rposition(|v| *v != 0.0).expect("nothing played");
    let last = taper
        .iter()
        .rposition(|v| p.played(*v) != 0.0)
        .expect("the taper is all zero");
    end.checked_sub(last)
        .expect("the taper is longer than the history")
}

fn running<R: Rig>() -> (Dt9837Backend, Box<dyn Probe>) {
    let (mut b, p) = R::make(1.0, in_out::<R>(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    (b, p)
}

pub(crate) fn stop_tapers_the_drive_to_zero_over_250_ms<R: Rig>() {
    let (mut b, p) = running::<R>();
    pump(&mut b, 0.3, 1.0);
    b.stop().unwrap();
    let taper = b.take_stop_drive();
    let rate = b.caps().sample_rate_hz;
    assert_eq!(taper.len(), (0.25 * rate).round() as usize);
    assert_eq!(taper[0], 1.0);
    assert_eq!(*taper.last().unwrap(), 0.0);
    assert!(taper.windows(2).all(|w| w[1] <= w[0]), "not monotone");
    // The pin played the drive, then the whole taper, then nothing.
    let dac = p.dac_history();
    let at = taper_start(p.as_ref(), &dac, &taper);
    assert_eq!(dac[at - 1], p.played(1.0), "the drive before the taper");
    for (k, want) in taper.iter().enumerate() {
        assert_eq!(dac[at + k], p.played(*want), "taper frame {k}");
    }
    assert!(dac[at + taper.len()..].iter().all(|v| *v == 0.0));
    assert_eq!(p.pin_v(), 0.0);
    assert_eq!(p.output_running(), R::KEPT);
    b.close().unwrap();
    assert!(!p.output_running());
    assert_eq!(p.pin_v(), 0.0);
}

pub(crate) fn abort_tapers_the_drive_to_zero_within_25_ms<R: Rig>() {
    let (mut b, p) = running::<R>();
    pump(&mut b, 0.3, -2.0);
    b.emergency_stop().unwrap();
    let taper = b.take_stop_drive();
    let rate = b.caps().sample_rate_hz;
    assert!(
        taper.len() as f64 / rate <= 0.025 + 1.0 / rate,
        "{}",
        taper.len()
    );
    assert_eq!(taper[0], -2.0);
    assert_eq!(*taper.last().unwrap(), 0.0);
    let dac = p.dac_history();
    let at = taper_start(p.as_ref(), &dac, &taper);
    assert_eq!(dac[at - 1], p.played(-2.0), "the drive before the taper");
    // From the taper's first frame the pin is at zero within 25 ms.
    let zero_by = at + (0.025 * rate).ceil() as usize;
    assert!(dac[zero_by..].iter().all(|v| *v == 0.0));
    assert_eq!(p.pin_v(), 0.0);
    assert!(!p.input_running());
    assert_eq!(p.output_running(), R::KEPT);
    b.close().unwrap();
    assert!(!p.output_running());
    assert_eq!(p.pin_v(), 0.0);
}

/// An abort does not play out the queued drive: it replaces what the
/// driver has not taken, so the pin is at zero within the driver's lead, the
/// splice margin and the 25 ms taper, however deep the queue.
pub(crate) fn an_abort_replaces_the_queued_drive_instead_of_playing_it_out<R: Rig>() {
    let mut cfg = in_out::<R>();
    cfg.lookahead_blocks = 16; // 3200 frames queued: 320 ms
    let (mut b, p) = R::make(1.0, cfg, RATE, BLOCK);
    b.open().unwrap();
    let rate = b.caps().sample_rate_hz;
    let lead = b.output_lead_frames() as f64;
    let la = b.caps().output_buffer.unwrap().min_lookahead_frames as f64;
    b.arm().unwrap();
    b.start().unwrap();
    // Past the start's silence (the lead and the queue), so the pin plays
    // the drive.
    pump(&mut b, 0.3 + (lead + la) / rate, -2.0);
    let at = p.dac_history().len();
    assert_eq!(
        p.dac_history().last().copied(),
        Some(p.played(-2.0)),
        "setup: the drive is not at the pin"
    );
    b.emergency_stop().unwrap();
    let taper = b.take_stop_drive();
    assert_eq!(taper[0], -2.0);
    let dac = p.dac_history();
    let last = dac.iter().rposition(|v| *v != 0.0).unwrap();
    let frames = (last + 1 - at) as f64;
    let bound = lead + 0.025 * rate + 0.025 * rate + 0.005 * rate;
    assert!(
        frames <= bound,
        "the pin reached zero {frames} frames after the abort; bound {bound}"
    );
    let first = taper_start(p.as_ref(), &dac, &taper);
    for (k, want) in taper.iter().enumerate() {
        assert_eq!(dac[first + k], p.played(*want), "abort taper frame {k}");
    }
}

/// A stop the device refuses leaves the output playing zeros, faults the
/// backend, refuses the next arm, and is retried until it goes through.
pub(crate) fn an_output_that_will_not_stop_plays_zeros_and_the_stop_is_retried<R: Rig>() {
    let (mut b, p) = running::<R>();
    let rate = b.caps().sample_rate_hz;
    pump(&mut b, 0.3, 1.0);
    p.fail_output_stops(u32::MAX);
    if R::KEPT {
        // A played-out stop leaves this scan running, and so does a stalled writer;
        // an output nothing can watch is stopped.
        p.break_output_status(true);
        std::thread::sleep(Duration::from_millis(400));
        p.break_output_status(false);
    }
    b.stop().unwrap();
    assert!(p.output_running(), "setup: the stop did not fail");
    assert!(b.poll_status().faulted);
    assert!(b.take_warnings().iter().any(|w| w.contains("did not stop")));
    let at = p.dac_history().len();
    std::thread::sleep(Duration::from_millis(1500));
    let dac = p.dac_history();
    assert!(
        dac.len() as f64 > at as f64 + 1.2 * rate,
        "setup: the scan did not keep running"
    );
    assert!(
        dac[at..].iter().all(|v| *v == 0.0),
        "old drive played after the failed stop"
    );
    assert!(b.arm().is_err(), "armed over a scan that never stopped");
    p.fail_output_stops(0);
    let t0 = Instant::now();
    while p.output_running() && t0.elapsed() < Duration::from_secs(2) {
        std::thread::sleep(Duration::from_millis(1));
    }
    assert!(!p.output_running(), "the stop was not retried");
    assert_eq!(p.pin_v(), 0.0);
    if R::KEPT {
        let e = b.arm().unwrap_err().to_string();
        assert!(e.contains("open it again"), "{e}");
        b.close().unwrap();
        b.open().unwrap();
    }
    b.arm().unwrap();
}

pub(crate) fn a_stalled_writer_stops_the_output_at_zero_and_the_next_read_says_why<R: Rig>() {
    let (mut b, p) = running::<R>();
    pump(&mut b, 0.2, 0.75);
    std::thread::sleep(Duration::from_millis(400));
    let t0 = Instant::now();
    while p.output_running() != R::KEPT {
        assert!(
            t0.elapsed() < Duration::from_secs(1),
            "neither stopped nor left at zero"
        );
        std::thread::sleep(Duration::from_millis(1));
    }
    // 0 V follows once a value may be written without a pulse.
    let t0 = Instant::now();
    while p.pin_v() != 0.0 && t0.elapsed() < crate::driver::ZERO_AFTER_STOP {
        std::thread::sleep(Duration::from_millis(1));
    }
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

pub(crate) fn a_device_underrun_ends_the_run_at_zero<R: Rig>() {
    let (mut b, p) = running::<R>();
    pump(&mut b, 0.2, 0.5);
    p.force_output_underrun();
    let until = Instant::now() + Duration::from_secs(2);
    let mut buf = vec![0.0f32; BLOCK];
    let e = loop {
        assert!(Instant::now() < until, "the run never ended");
        match b.read_input(&mut buf) {
            Err(e) => break e,
            Ok(_) => {
                let space = b.output_space().unwrap();
                if space > 0 {
                    let _ = b.write_drive(&vec![0.5; space]);
                }
            }
        }
    };
    assert!(e.to_string().contains("underrun"), "{e}");
    assert!(!p.output_running());
    assert_eq!(p.pin_v(), 0.0);
    assert!(b.poll_status().faulted);
}

pub(crate) fn an_unplug_mid_run_is_disconnected<R: Rig>() {
    let (mut b, p) = running::<R>();
    pump(&mut b, 0.1, 0.5);
    p.unplug();
    let mut buf = vec![0.0f32; BLOCK];
    let e = b.read_input(&mut buf).unwrap_err();
    assert!(matches!(e, HalError::Disconnected(_)), "{e:?}");
    b.emergency_stop().unwrap();
    b.close().unwrap();
}

pub(crate) fn an_input_overrun_is_an_error_not_skipped_data<R: Rig>() {
    let mut buf = vec![0.0f32; BLOCK];
    // The device's own overrun.
    let (mut b, p) = R::make(0.0, in_only::<R>(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    p.advance(0.05);
    assert!(matches!(
        b.read_input(&mut buf).unwrap(),
        InputRead::Frames(_)
    ));
    p.force_input_overrun();
    p.advance(0.05);
    let e = b.read_input(&mut buf).unwrap_err();
    assert!(e.to_string().contains("overr"), "{e}");

    // A reader that falls far behind: lost samples are an error, whether the
    // ring was lapped or the device ran out of buffers.
    let (mut b, p) = R::make(0.0, in_only::<R>(), RATE, BLOCK);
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
    let s = e.to_string();
    assert!(s.contains("overwritten") || s.contains("overrun"), "{s}");
}

fn overload_at<R: Rig>(volts: f64) -> Vec<bool> {
    let (mut b, p) = R::make(0.0, in_only::<R>(), RATE, BLOCK);
    p.set_input_v(volts);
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

pub(crate) fn an_input_at_98_percent_of_its_range_latches_the_overload<R: Rig>() {
    assert_eq!(overload_at::<R>(9.8), vec![true]);
    assert_eq!(overload_at::<R>(-9.85), vec![true]);
    assert_eq!(overload_at::<R>(9.7), vec![false]);
}

pub(crate) fn another_variant_is_refused_by_name<R: Rig>() {
    let mut b = R::variant();
    let e = b.open().unwrap_err().to_string();
    assert!(e.contains("DT9837B") && e.contains("DT9837A only"), "{e}");
}

pub(crate) fn a_row_over_ten_volts_is_refused<R: Rig>() {
    let mut c = Channel::new(1);
    c.role = ChannelRole::Control;
    c.interface = Interface::Iepe;
    c.units = Units::AccelG;
    c.sensitivity_mv_per_eu = 100.0;
    c.range_max = 200.0;
    let table = ChannelTable {
        channels: vec![c],
        ..ChannelTable::default()
    };
    let e = plan_from_table(&table, &[format!("{}/ai0", R::DEV)], &[]).unwrap_err();
    assert!(e.to_string().contains("20 V"), "{e}");
}

pub(crate) fn the_output_to_input_offset_is_measured_at_each_start_and_kept_steady<R: Rig>() {
    let (mut b, p) = R::make(0.0, in_out::<R>(), RATE, BLOCK);
    b.open().unwrap();
    let rate = b.caps().sample_rate_hz;
    let mut offsets = Vec::new();
    for _ in 0..2 {
        b.arm().unwrap();
        // The clock moves until the run's first frame plays.
        let done = std::sync::atomic::AtomicBool::new(false);
        std::thread::scope(|s| {
            s.spawn(|| {
                while !done.load(std::sync::atomic::Ordering::Acquire) {
                    p.advance(0.002);
                    std::thread::sleep(Duration::from_micros(500));
                }
            });
            let started = b.start();
            done.store(true, std::sync::atomic::Ordering::Release);
            started.unwrap();
        });
        let mut phase = 0.0f64;
        let mut buf = vec![0.0f32; BLOCK];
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
        let stop = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
        let flag = std::sync::Arc::clone(&stop);
        std::thread::scope(|s| {
            s.spawn(|| {
                for _ in 0..400 {
                    if flag.load(std::sync::atomic::Ordering::Acquire) {
                        break;
                    }
                    p.advance(0.005);
                    std::thread::sleep(Duration::from_millis(1));
                }
            });
            b.stop().unwrap();
            stop.store(true, std::sync::atomic::Ordering::Release);
        });
    }
    let la = b.caps().output_buffer.unwrap().min_lookahead_frames as i64;
    let past = offsets[0] - la;
    assert!(
        (R::READBACK_DELAY - 3..=R::READBACK_DELAY + 2).contains(&past),
        "{offsets:?}, lookahead {la}, expected about {} past them",
        R::READBACK_DELAY
    );
    assert!((offsets[0] - offsets[1]).abs() <= 1, "{offsets:?}");
}

// One test per scenario per rig, written out so each can be listed in
// tools/safety_tests.txt by module and name.

/// The scenarios over the emulated uldaq driver.
mod emulator {
    use super::*;

    #[test]
    fn stop_tapers_the_drive_to_zero_over_250_ms() {
        super::stop_tapers_the_drive_to_zero_over_250_ms::<Emu>()
    }
    #[test]
    fn abort_tapers_the_drive_to_zero_within_25_ms() {
        super::abort_tapers_the_drive_to_zero_within_25_ms::<Emu>()
    }
    #[test]
    fn an_abort_replaces_the_queued_drive_instead_of_playing_it_out() {
        super::an_abort_replaces_the_queued_drive_instead_of_playing_it_out::<Emu>()
    }
    #[test]
    fn an_output_that_will_not_stop_plays_zeros_and_the_stop_is_retried() {
        super::an_output_that_will_not_stop_plays_zeros_and_the_stop_is_retried::<Emu>()
    }
    #[test]
    fn a_stalled_writer_stops_the_output_at_zero_and_the_next_read_says_why() {
        super::a_stalled_writer_stops_the_output_at_zero_and_the_next_read_says_why::<Emu>()
    }
    #[test]
    fn a_device_underrun_ends_the_run_at_zero() {
        super::a_device_underrun_ends_the_run_at_zero::<Emu>()
    }
    #[test]
    fn an_unplug_mid_run_is_disconnected() {
        super::an_unplug_mid_run_is_disconnected::<Emu>()
    }
    #[test]
    fn an_input_overrun_is_an_error_not_skipped_data() {
        super::an_input_overrun_is_an_error_not_skipped_data::<Emu>()
    }
    #[test]
    fn an_input_at_98_percent_of_its_range_latches_the_overload() {
        super::an_input_at_98_percent_of_its_range_latches_the_overload::<Emu>()
    }
    #[test]
    fn another_variant_is_refused_by_name() {
        super::another_variant_is_refused_by_name::<Emu>()
    }
    #[test]
    fn a_row_over_ten_volts_is_refused() {
        super::a_row_over_ten_volts_is_refused::<Emu>()
    }
    #[test]
    fn the_output_to_input_offset_is_measured_at_each_start_and_kept_steady() {
        super::the_output_to_input_offset_is_measured_at_each_start_and_kept_steady::<Emu>()
    }
}

/// The scenarios over the DT-Open Layers binding and its fake SDK.
mod openlayers {
    use super::*;

    #[test]
    fn stop_tapers_the_drive_to_zero_over_250_ms() {
        super::stop_tapers_the_drive_to_zero_over_250_ms::<Ol>()
    }
    #[test]
    fn abort_tapers_the_drive_to_zero_within_25_ms() {
        super::abort_tapers_the_drive_to_zero_within_25_ms::<Ol>()
    }
    #[test]
    fn an_abort_replaces_the_queued_drive_instead_of_playing_it_out() {
        super::an_abort_replaces_the_queued_drive_instead_of_playing_it_out::<Ol>()
    }
    #[test]
    fn an_output_that_will_not_stop_plays_zeros_and_the_stop_is_retried() {
        super::an_output_that_will_not_stop_plays_zeros_and_the_stop_is_retried::<Ol>()
    }
    #[test]
    fn a_stalled_writer_stops_the_output_at_zero_and_the_next_read_says_why() {
        super::a_stalled_writer_stops_the_output_at_zero_and_the_next_read_says_why::<Ol>()
    }
    #[test]
    fn a_device_underrun_ends_the_run_at_zero() {
        super::a_device_underrun_ends_the_run_at_zero::<Ol>()
    }
    #[test]
    fn an_unplug_mid_run_is_disconnected() {
        super::an_unplug_mid_run_is_disconnected::<Ol>()
    }
    #[test]
    fn an_input_overrun_is_an_error_not_skipped_data() {
        super::an_input_overrun_is_an_error_not_skipped_data::<Ol>()
    }
    #[test]
    fn an_input_at_98_percent_of_its_range_latches_the_overload() {
        super::an_input_at_98_percent_of_its_range_latches_the_overload::<Ol>()
    }
    #[test]
    fn another_variant_is_refused_by_name() {
        super::another_variant_is_refused_by_name::<Ol>()
    }
    #[test]
    fn a_row_over_ten_volts_is_refused() {
        super::a_row_over_ten_volts_is_refused::<Ol>()
    }
    #[test]
    fn the_output_to_input_offset_is_measured_at_each_start_and_kept_steady() {
        super::the_output_to_input_offset_is_measured_at_each_start_and_kept_steady::<Ol>()
    }
}
