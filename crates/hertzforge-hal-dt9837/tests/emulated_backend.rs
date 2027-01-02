//! The backend on the emulator: the safety properties end to end.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Interface, Units};
use hertzforge_hal::{AcquisitionConfig, Backend, HalError, InputRead};
use hertzforge_hal_dt9837::{
    plan_from_table, Dt9837Backend, DtConfig, EmulatedSensor, Emulator, EmulatorParams,
    EmulatorProbe,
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

/// Start on a clock that only moves when told: it is moved until the run's first frame plays.
fn start_by_hand(b: &mut Dt9837Backend, p: &EmulatorProbe) {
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
    // The scan plays zeros until the module is closed.
    assert!(p.output_running());
    b.close().unwrap();
    assert!(!p.output_running());
    assert_eq!(p.pin_v(), 0.0);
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
    assert!(p.output_running() && !p.input_running());
    b.close().unwrap();
    assert!(!p.output_running());
    assert_eq!(p.pin_v(), 0.0);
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
    // Past the start's silence, so the pin plays the drive.
    pump(&mut b, 0.7, -2.0);
    let at = p.dac_history().len();
    assert_eq!(p.dac_history().last(), Some(&-2.0), "setup: no drive yet");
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
    assert!(p.output_running(), "a stall stopped the kept output");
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

/// A stopped card holds its last sample, and one started again pulses. So when the
/// loop stalls the output is neither: it fades from the last drive to zero, stays there
/// and the next run goes out on the same scan.
#[test]
fn a_stalled_loop_fades_the_drive_out_and_the_next_run_needs_no_restart() {
    let (mut b, p) = running(256);
    for stall in 0..2 {
        pump(&mut b, 0.3, 0.8);
        let at = p.dac_history().len();
        std::thread::sleep(Duration::from_millis(500));
        assert_eq!(p.pin_v(), 0.0);
        let dac = p.dac_history();
        assert!(dac[at..].contains(&f64::from(0.8f32)), "setup: no drive");
        let step = dac[at..]
            .windows(2)
            .map(|w| (w[1] - w[0]).abs())
            .fold(0.0, f64::max);
        assert!(step < 0.01, "stall {stall}: the drive steps by {step} V");
        let end = at + dac[at..].iter().rposition(|v| *v != 0.0).unwrap();
        let ms = (end - at) as f64 / RATE * 1e3;
        // The queue (100 ms), a block, the fade and the emulator's own lead.
        assert!(ms < 225.0, "stall {stall}: zero only after {ms} ms");
        assert!(b.poll_status().faulted);
        b.stop().unwrap();
        assert!(b.take_warnings().iter().any(|w| w.contains("fades out")));
        b.arm().unwrap();
        b.start().unwrap();
    }
    b.close().unwrap();
    assert_eq!(p.scans_started().0, 1);
    assert_eq!(p.furthest_level_v(), 0.0);
}

/// Stopping or aborting in the middle of that fade lets it finish.
#[test]
fn ending_a_run_while_it_fades_lets_the_fade_finish() {
    for abort in [false, true] {
        let (mut b, p) = running(2048);
        pump(&mut b, 0.5, 0.8);
        let at = p.dac_history().len();
        let t0 = Instant::now();
        while !b.poll_status().faulted && t0.elapsed() < Duration::from_secs(1) {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert!(p.pin_v() != 0.0, "setup: the fade was over already");
        if abort {
            b.emergency_stop().unwrap();
        } else {
            b.stop().unwrap();
        }
        assert_eq!(p.pin_v(), 0.0);
        assert!(p.output_running());
        let dac = p.dac_history();
        let step = dac[at..]
            .windows(2)
            .map(|w| (w[1] - w[0]).abs())
            .fold(0.0, f64::max);
        assert!(step < 0.01, "abort {abort}: the drive steps by {step} V");
        b.close().unwrap();
        assert_eq!(p.furthest_level_v(), 0.0);
    }
}

/// A writer that comes back after the driver passed the last frame it wrote
/// hears the underrun at once, before the service thread's next look: the
/// run is faulted, and no drive lands in slots that have already played.
#[test]
fn a_writer_back_after_the_frontier_passed_hears_the_underrun() {
    let (mut b, p) = backend(params(0.0, 64), in_out(), RATE, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    start_by_hand(&mut b, &p);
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
    start_by_hand(&mut b, &p);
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
    // Nothing can watch the output any more, so the service thread stops it.
    p.panic_on_output_status();
    std::thread::sleep(Duration::from_millis(400));
    p.mend_output_status();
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
    // Stopped, it is not started again until the module is opened afresh.
    let e = b.arm().unwrap_err().to_string();
    assert!(e.contains("open it again"), "{e}");
    b.close().unwrap();
    b.open().unwrap();
    b.arm().unwrap();
}

/// A second output scan pulses the pin as it starts (a real card did, at
/// -9.9 V), so a stop or an abort leaves the one scan playing zeros and the next
/// run goes out on it.
#[test]
fn runs_after_the_first_never_restart_the_output_and_it_never_pulses() {
    let (mut b, p) = backend(EmulatorParams::default(), in_out(), 51_200.0, 1024);
    b.open().unwrap();
    let mut buf = vec![0.0f32; 1024];
    for run in 0..4 {
        b.arm().unwrap();
        std::thread::sleep(Duration::from_millis(20));
        b.start().unwrap();
        let mut peak = b
            .peak_before_start_v()
            .iter()
            .fold(0.0f64, |m, v| m.max(*v));
        let mut frames = 0;
        while frames < 8192 {
            if let InputRead::Frames(n) = b.read_input(&mut buf).unwrap() {
                frames += n;
                peak = buf[..n].iter().fold(peak, |m, v| m.max(f64::from(v.abs())));
            }
            let space = b.output_space().unwrap();
            b.write_drive(&vec![0.0; space]).unwrap();
        }
        assert!(
            // The 3 mV mark: at the opening, and once an emergency stop ended the input.
            peak < if run % 2 == 0 { 4.0e-3 } else { 1.0e-3 },
            "run {run}: the input read {peak} V of silence"
        );
        if run % 2 == 0 {
            b.stop().unwrap();
        } else {
            b.emergency_stop().unwrap();
        }
    }
    assert_eq!(p.scans_started().0, 1);
}

/// 0 V written the moment the output scan stops pulses the pin (a real card's did, at
/// -10 V), so an output already playing zeros is stopped and left, and one cut in its
/// drive is written only after a wait: closing after a stop or an emergency stop, closing
/// mid-run, or the drive running out.
#[test]
fn no_way_of_ending_the_output_pulses_it() {
    for how in ["stop", "abort", "close", "starve"] {
        let (mut b, p) = backend(EmulatorParams::default(), in_out(), 51_200.0, 1024);
        b.open().unwrap();
        b.arm().unwrap();
        b.start().unwrap();
        let mut buf = vec![0.0f32; 1024];
        let until = Instant::now() + Duration::from_millis(300);
        while Instant::now() < until {
            let _ = b.read_input(&mut buf).unwrap();
            let space = b.output_space().unwrap();
            b.write_drive(&vec![0.0; space]).unwrap();
        }
        match how {
            "stop" => b.stop().unwrap(),
            "abort" => b.emergency_stop().unwrap(),
            "starve" => std::thread::sleep(Duration::from_millis(800)),
            _ => {}
        }
        let t0 = Instant::now();
        b.close().unwrap();
        assert_eq!(p.furthest_level_v(), 0.0, "{how}");
        assert_eq!(p.pin_v(), 0.0, "{how}");
        if how == "stop" || how == "abort" {
            let took = t0.elapsed();
            assert!(
                took < Duration::from_millis(150),
                "{how}: closing took {took:?}"
            );
        }
    }
}

/// The library counts by whole transfers, output and input at different moments, so
/// where the counts stand at a start says nothing of when the start was. Every run on
/// one opening still comes back after the same delay.
#[test]
fn the_delay_is_the_same_at_every_start_though_the_counts_step_by_transfers() {
    let p = EmulatorParams {
        transfer_frames: 512,
        io_start_offset_frames: 200,
        ..EmulatorParams::default()
    };
    let (mut b, _) = backend(p, in_out(), 51_200.0, 1024);
    b.open().unwrap();
    let mut buf = vec![0.0f32; 1024];
    let mut offsets = Vec::new();
    for run in 0..6u64 {
        b.arm().unwrap();
        // Starts at moments spread over a transfer.
        std::thread::sleep(Duration::from_micros(1700 * run + 300));
        b.start().unwrap();
        let mut phase = 0.0f64;
        let until = Instant::now() + Duration::from_secs(10);
        while b.output_to_input_offset_frames().is_none() && Instant::now() < until {
            let _ = b.read_input(&mut buf).unwrap();
            let space = b.output_space().unwrap();
            let d: Vec<f32> = (0..space)
                .map(|_| {
                    phase += 0.03;
                    (0.5 * phase.sin()) as f32
                })
                .collect();
            b.write_drive(&d).unwrap();
        }
        offsets.push(b.output_to_input_offset_frames().expect("not measured"));
        b.stop().unwrap();
    }
    let (lo, hi) = (offsets.iter().min().unwrap(), offsets.iter().max().unwrap());
    assert!(hi - lo <= 1, "{offsets:?}");
}

/// Drive written before the start plays from the run's first frame on a scan
/// that was already running, with nothing lost or repeated.
#[test]
fn a_prefill_plays_whole_on_a_kept_output() {
    let (mut b, p) = running(256);
    pump(&mut b, 0.2, 0.0);
    b.stop().unwrap();
    let pre: Vec<f32> = (1..=200).map(|k| k as f32 / 1000.0).collect();
    b.arm().unwrap();
    assert_eq!(b.write_drive(&pre).unwrap(), pre.len());
    std::thread::sleep(Duration::from_millis(50));
    // Only the 3 mV mark the output opened with, long before.
    let mut dac = p.dac_history();
    let armed = dac.len();
    assert!(
        dac.iter().all(|v| v.abs() < 3.1e-3) && dac[armed - 1024..].iter().all(|v| *v == 0.0),
        "drive played before the start"
    );
    b.start().unwrap();
    pump(&mut b, 0.4, 0.0);
    b.stop().unwrap();
    dac = p.dac_history().split_off(armed);
    let at = dac.iter().position(|v| *v != 0.0).expect("never played");
    let played: Vec<f32> = dac[at..at + pre.len()].iter().map(|v| *v as f32).collect();
    assert_eq!(played, pre);
    assert!(dac[at + pre.len()..].iter().all(|v| *v == 0.0));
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
    // 0 V follows once a value may be written without a pulse.
    while p.pin_v() != 0.0 && t0.elapsed() < Duration::from_secs(1) {
        std::thread::sleep(Duration::from_millis(1));
    }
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

/// The library holds a status call for seconds once its module is gone. The run is told that
/// the module is gone, and long before that, whichever call it makes first; the writer that
/// was kept waiting is not blamed.
#[test]
fn a_card_that_stops_answering_is_disconnected_not_a_silent_writer() {
    for reads_first in [true, false] {
        let p = EmulatorParams {
            gone_after: Duration::from_secs(3),
            ..params(1.0, 256)
        };
        let (mut b, p) = backend(p, in_out(), RATE, BLOCK);
        b.open().unwrap();
        b.arm().unwrap();
        b.start().unwrap();
        pump(&mut b, 0.2, 0.5);
        p.unplug();
        let pulled = Instant::now();
        let mut buf = vec![0.0f32; BLOCK];
        let e = loop {
            if reads_first {
                if let Err(e) = b.read_input(&mut buf) {
                    break e;
                }
            }
            if let Err(e) = b.write_drive(&vec![0.5; BLOCK]) {
                break e;
            }
        };
        let took = pulled.elapsed();
        assert!(matches!(e, HalError::Disconnected(_)), "{e:?}");
        assert!(e.to_string().contains("unplugged"), "{e}");
        assert!(took < Duration::from_millis(1_000), "{took:?}");
        b.emergency_stop().unwrap();
        assert!(
            pulled.elapsed() < Duration::from_millis(1_500),
            "the stop waited"
        );
        let said = b.take_warnings().join("; ");
        assert!(!said.contains("went silent"), "{said}");
        b.close().unwrap();
    }
}

/// What the library does on a pull: every status call says that the scans run, at the count
/// they had. The run is told that the module is gone, in time and not that its writer went
/// silent, and the station lets go of it; so is a recording, which has no writer.
#[test]
fn a_card_whose_counts_stand_still_is_disconnected_not_a_silent_writer() {
    let inputs = DtConfig::from_physical(&[format!("{DEV}/ai0")], &[]).unwrap();
    for (cfg, rate) in [
        (in_out(), 51_200.0),
        (in_out(), 10_000.0),
        (inputs, 51_200.0),
    ] {
        let plays = cfg.output.is_some();
        let p = EmulatorParams {
            gone_unsaid: true,
            transfer_frames: 256,
            ..params(1.0, 4_096)
        };
        let (mut b, p) = backend(p, cfg, rate, BLOCK);
        b.open().unwrap();
        b.arm().unwrap();
        b.start().unwrap();
        let mut buf = vec![0.0f32; BLOCK];
        let began = Instant::now();
        let mut pulled = None;
        let e = loop {
            if pulled.is_none() && began.elapsed() > Duration::from_millis(1_500) {
                p.unplug();
                pulled = Some(Instant::now());
            }
            if let Err(e) = b.read_input(&mut buf) {
                break e;
            }
            let space = b.output_space().unwrap_or(0);
            if plays && space > 0 {
                if let Err(e) = b.write_drive(&vec![0.5; space]) {
                    break e;
                }
            }
        };
        let took = pulled
            .unwrap_or_else(|| panic!("{rate} Hz, before the pull: {e}"))
            .elapsed();
        assert!(matches!(e, HalError::Disconnected(_)), "{rate} Hz: {e:?}");
        assert!(e.to_string().contains("unplugged"), "{e}");
        assert!(took < Duration::from_millis(500), "{rate} Hz: {took:?}");
        b.emergency_stop().unwrap();
        b.close().unwrap();
        assert!(
            pulled.unwrap().elapsed() < Duration::from_millis(1_500),
            "{rate} Hz"
        );
    }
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
    let (mut b, p) = backend(params(20.0, 64), cfg, 1000.0, 100);
    b.open().unwrap();
    assert!(!powered(&p, 0), "IEPE came on before arm could watch it");
    b.arm().unwrap();
    assert!(powered(&p, 0), "IEPE was not turned on");
    let w = b.take_warnings();
    assert!(w.iter().any(|l| l.contains("settled")), "{w:?}");
    assert!(w.iter().any(|l| l.contains("sensor found")), "{w:?}");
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

fn powered(p: &EmulatorProbe, input: u32) -> bool {
    p.input_setup(input).unwrap().2
}

/// A backend with an IEPE row on each of the first `n` inputs, `range` g at 100 mV/g.
fn iepe_backend(n: u32, range: f64) -> (Dt9837Backend, EmulatorProbe) {
    let mut table = iepe_table(100.0, range);
    let row = table.channels[0].clone();
    table.channels = (1..=n)
        .map(|index| Channel {
            index,
            ..row.clone()
        })
        .collect();
    let ins: Vec<String> = (0..n).map(|k| format!("{DEV}/ai{k}")).collect();
    let cfg = plan_from_table(&table, &ins, &[]).unwrap();
    backend(params(20.0, 64), cfg, 1000.0, 100)
}

#[test]
fn an_open_or_shorted_sensor_refuses_the_arm_by_name_and_its_power_goes_off() {
    // 50 g needs the 10 V range, 5 g the 1 V one.
    for range in [50.0, 5.0] {
        let (mut b, p) = iepe_backend(3, range);
        p.set_sensor(1, EmulatedSensor::Open);
        p.set_sensor(2, EmulatedSensor::Shorted);
        b.open().unwrap();
        let e = b.arm().unwrap_err();
        assert!(matches!(e, HalError::Config(_)), "{e:?}");
        let e = e.to_string();
        assert!(
            e.contains("channel 2 (emulated:DT9837A-0/ai1) is OPEN"),
            "{e}"
        );
        assert!(
            e.contains("channel 3 (emulated:DT9837A-0/ai2) is SHORTED"),
            "{e}"
        );
        assert!(!e.contains("channel 1 "), "a good sensor was named: {e}");
        assert!(
            (0..3).all(|k| !powered(&p, k)),
            "power left on by a refusal"
        );
        // Put right, the same backend arms.
        p.set_sensor(1, EmulatedSensor::Fitted);
        p.set_sensor(2, EmulatedSensor::Fitted);
        b.arm().unwrap();
        assert!((0..3).all(|k| powered(&p, k)));
    }
}

#[test]
fn a_sensor_quick_to_its_bias_is_not_taken_for_an_open_cable() {
    // Its step fills the range as an open cable's does.
    for range in [50.0, 5.0] {
        let (mut b, p) = iepe_backend(2, range);
        p.set_sensor(0, EmulatedSensor::Quick);
        b.open().unwrap();
        b.arm().unwrap();
        let w = b.take_warnings();
        assert_eq!(
            w.iter().filter(|l| l.contains("sensor found")).count(),
            2,
            "{w:?}"
        );
    }
}

#[test]
fn a_cable_that_loses_its_sensor_between_runs_is_open_at_the_next_arm() {
    let (mut b, p) = iepe_backend(1, 50.0);
    b.open().unwrap();
    b.arm().unwrap();
    b.configure(
        &iepe_table(100.0, 50.0),
        &AcquisitionConfig::new(1000.0, 100),
    )
    .unwrap();
    // The coupling still holds the last run's charge, and now has nowhere to lose it.
    p.set_sensor(0, EmulatedSensor::Open);
    let e = b.arm().unwrap_err().to_string();
    assert!(e.contains("is OPEN"), "{e}");
}

#[test]
fn sensor_power_goes_off_when_an_input_never_settles() {
    let (mut b, p) = iepe_backend(1, 50.0);
    // Still through the sensor check, then a slow sway that never lets the offset rest.
    p.set_plant(Box::new(|t, _, x| {
        x[0] = if t > 5.0 { (2.0 * t).sin() } else { 0.0 };
    }));
    b.open().unwrap();
    let e = b.arm().unwrap_err().to_string();
    assert!(e.contains("did not settle"), "{e}");
    assert!(!powered(&p, 0), "power left on by a failed arm");
}

#[test]
fn sensors_are_judged_the_same_right_after_a_run() {
    // The last run's step is still in the coupling: against it a sensor's rise is smaller.
    let (mut b, p) = iepe_backend(2, 50.0);
    let table = {
        let mut t = iepe_table(100.0, 50.0);
        let second = Channel {
            index: 2,
            ..t.channels[0].clone()
        };
        t.channels.push(second);
        t
    };
    let acq = AcquisitionConfig::new(1000.0, 100);
    b.open().unwrap();
    for _ in 0..3 {
        b.arm().unwrap();
        b.configure(&table, &acq).unwrap();
        assert!(!powered(&p, 0) && !powered(&p, 1));
    }
    p.set_sensor(0, EmulatedSensor::Shorted);
    p.set_sensor(1, EmulatedSensor::Open);
    let e = b.arm().unwrap_err().to_string();
    assert!(
        e.contains("ai0) is SHORTED") && e.contains("ai1) is OPEN"),
        "{e}"
    );
}

#[test]
fn turning_sensor_power_off_at_close_never_pulses_the_output() {
    let mut table = iepe_table(100.0, 50.0);
    let mut out = Channel::new(2);
    out.role = ChannelRole::Drive;
    out.units = Units::VoltageV;
    out.range_max = 1.0;
    table.channels.push(out);
    let cfg = plan_from_table(&table, &[format!("{DEV}/ai0")], &[format!("{DEV}/ao0")]).unwrap();
    let (mut b, p) = backend(params(4.0, 256), cfg, RATE, BLOCK);
    p.set_loopback(false);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    let _ = b.stop();
    b.close().unwrap();
    assert!(!powered(&p, 0), "sensor power left on");
    assert_eq!(p.furthest_level_v(), 0.0, "the output was pulsed");
    assert_eq!(p.scans_started().0, 1, "the output was started again");
}

#[test]
fn sensor_power_is_off_after_close_drop_and_a_row_taken_away() {
    let (mut b, p) = iepe_backend(2, 50.0);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b.stop().unwrap();
    b.close().unwrap();
    assert!(!powered(&p, 0) && !powered(&p, 1), "left on by close");

    let (mut b, p) = iepe_backend(2, 50.0);
    b.open().unwrap();
    b.arm().unwrap();
    assert!(powered(&p, 1));
    let mut one = iepe_table(100.0, 50.0);
    one.channels[0].interface = Interface::SingleEnded;
    b.configure(&one, &AcquisitionConfig::new(1000.0, 100))
        .unwrap();
    assert!(!powered(&p, 0) && !powered(&p, 1), "left on by configure");

    let (mut b, p) = iepe_backend(1, 50.0);
    b.open().unwrap();
    b.arm().unwrap();
    drop(b);
    assert!(!powered(&p, 0), "left on by drop");
}

#[test]
fn a_sensor_lost_while_recording_is_named_as_a_likely_cause_of_the_overload() {
    let (mut b, p) = iepe_backend(1, 50.0);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b.take_warnings();
    p.set_sensor(0, EmulatedSensor::Open);
    let mut buf = vec![0.0f32; 100];
    for _ in 0..20 {
        let _ = b.read_input(&mut buf).unwrap();
    }
    assert_eq!(b.input_overloads(), vec![true]);
    let w = b.take_warnings();
    assert!(
        w.iter().any(|l| l.contains("came loose or shorted")),
        "{w:?}"
    );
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
        start_by_hand(&mut b, &p);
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
    let la = b.caps().output_buffer.unwrap().min_lookahead_frames as i64;
    // The converter's 29 frames, behind the silence the start put ahead of the caller's drive.
    let past = offsets[0] - la;
    assert!((26..=31).contains(&past), "{offsets:?}, lookahead {la}");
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

/// What a controller is told of the delay is the delay: drive written after `held_ahead`
/// frames of silence is heard that much later, at a real card's lead, and a pause keeps it
/// to the frame.
#[test]
fn the_delay_a_loop_is_told_is_the_delay_it_gets_and_a_pause_keeps_it() {
    let rate = 25_600.0;
    let lead = 16_384;
    // A card plays sooner than the driver's lead says, by an amount of its own at each
    // opening, and both counts step by whole transfers.
    for (short, apart) in [(0, 0), (3_060, 200), (2_040, 731)] {
        let p = EmulatorParams {
            lead_short_frames: short,
            io_start_offset_frames: apart,
            transfer_frames: 256,
            ..params(1.0, lead)
        };
        told_is_heard(p, lead, rate);
    }
}

/// A shock plays drive written before its start and a loop starts on silence, so the two are
/// read from different frames, on an output whose delay has not moved: nothing says it has.
#[test]
fn a_run_begun_another_way_is_no_change_of_the_delay() {
    let (mut b, _) = backend(params(1.0, 4_096), in_out(), 25_600.0, BLOCK);
    b.open().unwrap();
    let told = b.caps().output_buffer.unwrap().min_lookahead_frames as usize;
    let mut said = Vec::new();
    for silence in [0, told] {
        b.arm().unwrap();
        b.write_drive(&vec![0.0; silence]).unwrap();
        b.start().unwrap();
        let mut buf = vec![0.0f32; BLOCK];
        let (mut k, began) = (0u32, Instant::now());
        let mut heard: Vec<String> = Vec::new();
        // An unoptimized build takes seconds to find the delay.
        while !heard.iter().any(|w| w.contains("reaches the input "))
            && began.elapsed() < Duration::from_secs(20)
        {
            heard.extend(b.take_warnings());
            let _ = b.read_input(&mut buf).unwrap();
            let space = b.output_space().unwrap() as u32;
            let d: Vec<f32> = (k..k + space)
                .map(|i| 0.5 * (0.2 * i as f32).sin())
                .collect();
            k += b.write_drive(&d).unwrap() as u32;
            std::thread::sleep(Duration::from_millis(1));
        }
        heard.extend(b.take_warnings());
        said.push(heard.join("; "));
        b.stop().unwrap();
    }
    let at = |w: &String| {
        w.split("reaches the input ")
            .nth(1)
            .map(|t| t[..6].to_string())
    };
    assert!(
        at(&said[0]).is_some() && at(&said[0]) != at(&said[1]),
        "setup: {said:?}"
    );
    assert!(!said[1].contains("offset moved"), "{said:?}");
}

/// The mark the delay is found from has to come back through the card's own output filter,
/// 10 kHz and two poles, which leaves little of what is above it.
#[test]
fn the_delay_is_found_through_the_output_filter_at_every_rate() {
    for (rate, lead) in [(12_800.0, 12_288), (25_600.0, 16_384), (51_200.0, 24_576)] {
        let p = EmulatorParams {
            lead_short_frames: 3_060,
            transfer_frames: 256,
            output_corner_hz: Some(10_000.0),
            ..params(1.0, lead)
        };
        let (mut b, _) = backend(p, in_out(), rate, BLOCK);
        b.open().unwrap();
        b.arm().unwrap();
        let w = b.take_warnings().join("; ");
        assert!(!w.contains("delay was not measured"), "{rate} Hz: {w}");
        b.stop().unwrap();
    }
}

fn told_is_heard(p: EmulatorParams, lead: usize, rate: f64) {
    let (mut b, _) = backend(p, in_out(), rate, BLOCK);
    b.open().unwrap();
    let told = b.caps().output_buffer.unwrap().min_lookahead_frames as usize;
    assert!(told > lead + 2_000, "{told}");
    assert_eq!(b.reserve_frames(), 640);
    assert_eq!(b.held_ahead(BLOCK), told + BLOCK + 640);
    let mut heard = Vec::new();
    for _ in 0..3 {
        b.arm().unwrap();
        b.start().unwrap();
        let mut buf = vec![0.0f32; BLOCK];
        let (mut n, mut at) = (0, None);
        // The start queued `told` frames of silence; a step follows them.
        while at.is_none() && n < told + 20_000 {
            if let InputRead::Frames(k) = b.read_input(&mut buf).unwrap() {
                at = buf[..k].iter().position(|v| *v > 0.25).map(|i| n + i);
                n += k;
            }
            let space = b.output_space().unwrap();
            b.write_drive(&vec![0.5; space]).unwrap();
        }
        heard.push(at.expect("the step was never heard"));
        assert!(b.pause().unwrap(), "{:?}", b.take_warnings());
        assert!(b.pause().unwrap(), "a second pause");
    }
    assert!(
        heard.iter().all(|h| h.abs_diff(told) <= 1),
        "{heard:?}, told {told}"
    );
    b.stop().unwrap();
}

/// A run that stalled before a pause does not go on from it as if nothing happened.
#[test]
fn a_pause_after_a_stall_says_what_ended_the_output() {
    let (mut b, _) = running(256);
    pump(&mut b, 0.2, 0.5);
    std::thread::sleep(Duration::from_millis(400));
    assert!(b.poll_status().faulted, "setup: the writer did not stall");
    let e = b.pause().unwrap_err().to_string();
    assert!(e.contains("underrun"), "{e}");
}

/// A record that ends at zero is over, not late: a test writes the last of it and then only
/// reads until the response is in, for longer than a stalled writer is allowed. The output
/// stays at zero, the run ends clean, and drive written after the end is refused.
#[test]
fn a_record_that_ends_at_zero_is_heard_out_with_nothing_more_written() {
    let lead = 8_192;
    let (mut b, p) = backend(params(1.0, lead), in_out(), RATE, BLOCK);
    b.open().unwrap();
    for late_write in [false, true] {
        b.arm().unwrap();
        let mut record = vec![0.5f32; 600];
        record.extend(vec![0.0; BLOCK]);
        let mut wrote = 0;
        while wrote < record.len() {
            wrote += b.write_drive(&record[wrote..]).unwrap();
        }
        b.start().unwrap();
        let mut buf = vec![0.0f32; BLOCK];
        let (mut read, mut peak) = (0, 0.0f32);
        let until = Instant::now() + Duration::from_millis(1_200);
        while Instant::now() < until {
            if let InputRead::Frames(n) = b.read_input(&mut buf).unwrap() {
                read += n;
                peak = buf[..n].iter().fold(peak, |m, v| m.max(v.abs()));
            }
        }
        assert!(read > 10_000, "{read}");
        assert!((0.45..0.6).contains(&peak), "{peak}");
        assert!(!b.poll_status().faulted, "{:?}", b.take_warnings());
        assert_eq!(p.pin_v(), 0.0);
        if late_write {
            let e = b.write_drive(&[0.5; 8]).unwrap_err().to_string();
            assert!(e.contains("underrun"), "{e}");
        } else {
            assert!(b.pause().unwrap(), "{:?}", b.take_warnings());
        }
    }
    b.stop().unwrap();
    assert_eq!(p.pin_v(), 0.0);
}

/// A driver that holds less than its lead says still gives the writer room at once: the gap
/// is longer than a stalled writer is allowed at a low rate.
#[test]
fn a_driver_that_holds_less_than_it_says_leaves_the_writer_room() {
    let rate = 12_800.0;
    let p = EmulatorParams {
        lead_short_frames: 3_060,
        transfer_frames: 128,
        ..params(1.0, 12_288)
    };
    let (mut b, _) = backend(p, in_out(), rate, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    let began = Instant::now();
    let mut buf = vec![0.0f32; BLOCK];
    let mut wrote = 0;
    while began.elapsed() < Duration::from_millis(600) {
        let _ = b.read_input(&mut buf).unwrap();
        let space = b.output_space().unwrap();
        wrote += b.write_drive(&vec![0.1; space]).unwrap();
        if began.elapsed() > Duration::from_millis(200) {
            assert!(wrote > 1_800, "{wrote} frames in 200 ms");
        }
    }
    assert!(!b.poll_status().faulted, "{:?}", b.take_warnings());
    b.stop().unwrap();
}

/// The time from `end` until the pin has stayed under 20 mV, sampled as it goes.
fn quiet_after(p: &EmulatorProbe, limit: Duration, end: impl FnOnce() + Send) -> Duration {
    std::thread::scope(|s| {
        let began = Instant::now();
        s.spawn(end);
        let mut loud = began;
        while began.elapsed() < limit {
            if p.pin_v().abs() > 0.02 {
                loud = Instant::now();
            }
            std::thread::sleep(Duration::from_micros(500));
        }
        loud - began
    })
}

/// An emergency stop mutes the output rather than wait out what the driver holds, and the next
/// run is heard whole and on time. A driver that cannot mute still tapers.
#[test]
fn an_emergency_stop_mutes_the_output_and_the_next_run_undoes_it() {
    let rate = 25_600.0;
    for mutes in [true, false] {
        let p = EmulatorParams {
            mutes,
            lead_short_frames: 3_060,
            transfer_frames: 256,
            ..params(1.0, 16_384)
        };
        let (mut b, p) = backend(p, in_out(), rate, BLOCK);
        b.open().unwrap();
        let told = b.caps().output_buffer.unwrap().min_lookahead_frames as usize;
        for _ in 0..2 {
            b.arm().unwrap();
            b.start().unwrap();
            let mut buf = vec![0.0f32; BLOCK];
            let (mut n, mut at) = (0, None);
            while at.is_none() && n < told + 20_000 {
                if let InputRead::Frames(k) = b.read_input(&mut buf).unwrap() {
                    at = buf[..k].iter().position(|v| *v > 0.25).map(|i| n + i);
                    n += k;
                }
                let space = b.output_space().unwrap();
                b.write_drive(&vec![0.5; space]).unwrap();
            }
            let at = at.expect("the drive was not heard");
            assert!(at.abs_diff(told) <= 1, "heard at {at}, told {told}");
            pump(&mut b, 0.1, 0.5);
            assert!((p.pin_v() - 0.5).abs() < 1.0e-3, "{}", p.pin_v());
            let took = quiet_after(&p, Duration::from_millis(900), || {
                b.emergency_stop().unwrap();
            });
            if mutes {
                assert!(took < Duration::from_millis(20), "{took:?}");
            } else {
                assert!(took > Duration::from_millis(400), "{took:?}");
            }
            assert!(!b.poll_status().faulted, "{:?}", b.take_warnings());
        }
        b.close().unwrap();
        assert_eq!(p.furthest_level_v(), 0.0);
    }
}

/// A writer that stalls is muted as soon as it is found out, and the run after it plays.
#[test]
fn a_stalled_writer_is_muted_not_played_out() {
    let (mut b, p) = backend(params(1.0, 16_384), in_out(), 25_600.0, BLOCK);
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    pump(&mut b, 1.0, 0.5);
    assert!(p.pin_v() > 0.49);
    let took = quiet_after(&p, Duration::from_millis(900), || {});
    // The 200 ms a writer may be silent, a look every few ms, and the mute.
    assert!(took < Duration::from_millis(260), "{took:?}");
    assert!(b.poll_status().faulted);
    b.stop().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    pump(&mut b, 1.0, 0.5);
    assert!(p.pin_v() > 0.49, "still muted");
    b.stop().unwrap();
}

/// Between runs the output is muted at the converter, and the next arm undoes it: each run is
/// heard in full, and a run whose mute fails at its end is only told of it.
#[test]
fn the_output_is_muted_between_runs_and_heard_in_the_next() {
    let (mut b, p) = backend(params(1.0, 256), in_out(), RATE, BLOCK);
    b.open().unwrap();
    for run in 0..3 {
        b.arm().unwrap();
        assert!(!p.is_muted(), "run {run}: armed");
        b.start().unwrap();
        pump(&mut b, 0.5, 0.5);
        assert!(!p.is_muted(), "run {run}: playing");
        assert!(p.pin_v() > 0.49, "run {run}");
        b.stop().unwrap();
        assert!(p.is_muted(), "run {run}: at rest");
        assert!(b.take_warnings().is_empty(), "run {run}");
    }
}

/// A program that died with the output muted does not leave the next one silent.
#[test]
fn a_mute_left_behind_is_undone_at_the_next_open() {
    let (mut b, p) = backend(params(1.0, 256), in_out(), RATE, BLOCK);
    p.leave_muted();
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    pump(&mut b, 0.5, 0.5);
    assert!(p.pin_v() > 0.49);
    b.stop().unwrap();
}
