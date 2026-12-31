//! The binding over the fake SDK. Each test names the break that turns it red.

use super::fake::{Fake, FakeParams, FakeProbe};
use super::*;
use crate::backend::Dt9837Backend;
use crate::config::DtConfig;
use crate::emulator::pll_rate;
use hertzforge_hal::{AcquisitionConfig, Backend, ClockDomain, HalError, InputRead};

const ID: &str = "openlayers:DT9837A(00)";
const RATE: f64 = 10_000.0;

fn driver(p: FakeParams) -> (OlDriver, FakeProbe) {
    let f = Fake::new(p);
    let probe = f.probe();
    (OlDriver::new(Box::new(f), false), probe)
}

fn opened(p: FakeParams) -> (OlDriver, FakeProbe, f64) {
    let (mut d, probe) = driver(p);
    d.open(ID).unwrap();
    let rate = d.probe_rates(RATE, true).unwrap().0;
    (d, probe, rate)
}

fn spec(readback: bool) -> InputScanSpec {
    InputScanSpec {
        channels: vec![(0, InputRange::Bip10V), (1, InputRange::Bip1V)],
        with_readback: readback,
        rate_hz: RATE,
        block_frames: 100,
    }
}

/// Step the clock by `seconds` in `dt` steps, polling both scans each step.
fn run(d: &mut OlDriver, p: &FakeProbe, seconds: f64, dt: f64) {
    let mut t = 0.0;
    while t < seconds {
        p.advance(dt);
        let _ = d.input_status();
        let _ = d.output_status();
        t += dt;
    }
}

/// RED-MUTATION: drop the model check in `open` and the B variant opens.
#[test]
fn lists_every_board_and_refuses_one_that_is_not_a_dt9837a_by_name() {
    let (mut d, probe) = driver(FakeParams {
        boards: vec![
            ("DT9837A(00)".into(), "DT9837-A".into()),
            ("DT9837B(00)".into(), "DT9837-B".into()),
        ],
        ..FakeParams::default()
    });
    let list = d.list_devices().unwrap();
    assert_eq!(list.len(), 2);
    assert_eq!(list[0].id, ID);
    assert_eq!(list[0].product, "DT9837A");
    assert_eq!(list[1].product, "DT9837B");
    assert!(list.iter().all(|x| !x.simulated));
    assert_eq!(crate::enumerate::discovered(&list[1]).channel_count(), 0);
    assert_eq!(crate::enumerate::discovered(&list[0]).channel_count(), 5);
    let e = d.open("openlayers:DT9837B(00)").unwrap_err().to_string();
    assert!(e.contains("DT9837B") && e.contains("DT9837A only"), "{e}");
    assert!(
        !probe.calls().iter().any(|c| c.contains("olDaInitialize")),
        "the B variant was initialized: {:?}",
        probe.calls()
    );
    d.open(ID).unwrap();
    let (product, serial, version) = d.identity().unwrap();
    assert_eq!(
        (product.as_str(), serial.as_str(), version.as_str()),
        ("DT9837A", "1234", "7.8.9")
    );
    assert!(matches!(
        d.open("openlayers:nothing"),
        Err(DtError::NoDevice(_))
    ));
}

/// RED-MUTATION: swap `COUPLING_AC` and `COUPLING_DC`, skip the 4 mA value, or
/// map `Bip1V` to gain 1, and an assertion below fails.
#[test]
fn configure_sets_coupling_excitation_and_gains_as_the_table_says() {
    let (mut d, p, _) = opened(FakeParams::default());
    d.configure_input(
        0,
        InputSetup {
            range: InputRange::Bip10V,
            coupling: Coupling::Ac,
            iepe: true,
        },
    )
    .unwrap();
    d.configure_input(
        1,
        InputSetup {
            range: InputRange::Bip1V,
            coupling: Coupling::Dc,
            iepe: false,
        },
    )
    .unwrap();
    assert_eq!(p.coupling(0), Some(COUPLING_AC));
    assert_eq!(p.excitation(0), Some(EXCITATION_INTERNAL));
    assert_eq!(p.excitation_a(0), Some(0.004));
    assert_eq!(p.coupling(1), Some(COUPLING_DC));
    assert_eq!(p.excitation(1), Some(EXCITATION_DISABLED));
    assert_eq!(p.excitation_a(1), None);
    let ring = ScanBuffer::zeros(2 * 4000);
    d.start_input_scan(&spec(false), &ring).unwrap();
    assert_eq!(p.ad_list(), vec![(0, 1.0), (1, 10.0)]);
    assert_eq!(p.wrap_modes().0, OL_WRP_NONE);
}

/// RED-MUTATION: return the requested rate instead of
/// `olDaGetClockFrequency`'s and the rates below are the request.
#[test]
fn the_actual_rate_comes_from_the_driver() {
    let want = 10_001.0;
    let pll = pll_rate(want);
    assert_ne!(pll, want, "the test needs a rate the clock does not hit");
    let (mut d, _) = driver(FakeParams::default());
    d.open(ID).unwrap();
    assert_eq!(d.probe_rates(want, true).unwrap(), (pll, Some(pll)));
    let ring = ScanBuffer::zeros(2 * 4000);
    let mut s = spec(false);
    s.rate_hz = want;
    assert_eq!(d.start_input_scan(&s, &ring).unwrap(), pll);
    let out = ScanBuffer::zeros(8192);
    assert_eq!(d.start_output_scan(want, &out).unwrap(), pll);
}

fn le(code: u32, width: usize) -> Vec<u8> {
    code.to_le_bytes()[..width].to_vec()
}

/// RED-MUTATION: read every sample as 4 bytes (or 2), drop the gain, or
/// read the code as two's complement, and the table below fails.
#[test]
fn codes_convert_to_volts_at_zero_mid_and_full_scale_for_both_gains_and_widths() {
    let conv = Conv {
        max: 10.0,
        min: -10.0,
        resolution: 24,
        encoding: OL_ENC_BINARY,
    };
    let lsb = 20.0 / 16_777_216.0;
    for width in [3usize, 4] {
        for (code, gain, volts) in [
            (0u32, 1.0, -10.0),
            (0x80_0000, 1.0, 0.0),
            (0xFF_FFFF, 1.0, 10.0 - lsb),
            (0, 10.0, -1.0),
            (0x80_0000, 10.0, 0.0),
            (0xFF_FFFF, 10.0, 1.0 - lsb / 10.0),
        ] {
            let got = conv.code_to_volts(decode(&le(code, width)), gain);
            assert!(
                (got - volts).abs() < 1e-12,
                "width {width} code {code:#x} gain {gain}: {got} V, expected {volts} V"
            );
            assert_eq!(conv.volts_to_code(volts, gain), code);
        }
    }
    // Two's complement on another SDK device: mid scale is code 0.
    let twos = Conv {
        encoding: OL_ENC_2SCOMP,
        ..conv
    };
    assert_eq!(twos.code_to_volts(0, 1.0), 0.0);
    assert_eq!(twos.code_to_volts(0x80_0000, 1.0), -10.0);

    // End to end through the fake at each container width: the buffers'
    // reported width is used, never assumed.
    for width in [3u32, 4] {
        let (mut d, p, _) = opened(FakeParams {
            width,
            ..FakeParams::default()
        });
        p.set_input(|_, ch| if ch == 0 { -10.0 } else { 0.5 });
        let ring = ScanBuffer::zeros(2 * 4000);
        d.start_input_scan(&spec(false), &ring).unwrap();
        run(&mut d, &p, 0.05, 0.01);
        let st = d.input_status().unwrap();
        assert!(st.total_samples >= 2 * 100, "width {width}: {st:?}");
        assert_eq!(ring.get(0), -10.0, "width {width}");
        assert!(
            (ring.get(1) - 0.5).abs() < 1e-6,
            "width {width}: {}",
            ring.get(1)
        );
    }
}

/// RED-MUTATION: skip the `olDaIsRunning` check in `Core::service`, and the
/// stopped A/D reads as a scan that runs with no data instead of an overrun.
#[test]
fn input_buffers_arrive_in_order_and_an_overrun_is_an_error() {
    let (mut d, p, _) = opened(FakeParams::default());
    p.set_input(|tick, ch| {
        let v = (tick % 1000) as f64 * 0.001;
        if ch == 0 {
            v
        } else {
            -v / 10.0
        }
    });
    let ring = ScanBuffer::zeros(2 * 4000);
    d.start_input_scan(&spec(false), &ring).unwrap();
    run(&mut d, &p, 0.3, 0.007);
    let st = d.input_status().unwrap();
    assert!(st.running && st.error.is_none(), "{st:?}");
    let frames = (st.total_samples / 2) as usize;
    assert!((2500..=4000).contains(&frames), "{frames} frames");
    for f in 1..frames {
        let (a, b) = (ring.get(2 * (f - 1)), ring.get(2 * f));
        let step = (b - a + 1.0).rem_euclid(1.0);
        assert!(
            (step - 0.001).abs() < 1e-5,
            "frame {f}: {a} then {b}: not the next sample"
        );
        assert!((ring.get(2 * f + 1) + b / 10.0).abs() < 1e-6, "frame {f}");
    }
    // Nobody polls for longer than the pool holds: the A/D runs dry.
    p.advance(IN_POOL_S * 2.0);
    let st = d.input_status().unwrap();
    assert!(!st.running);
    match st.error {
        Some(DtError::Overrun(why)) => assert!(why.contains("ran dry"), "{why}"),
        other => panic!("expected an overrun, got {other:?}"),
    }
}

/// RED-MUTATION: fill output buffers once at start and re-queue them without
/// refilling, or read the ring at the wrong position, and the pin's history
/// below is wrong.
#[test]
fn output_buffers_carry_the_rings_drive_and_zeros_where_unwritten() {
    let (mut d, p, rate) = opened(FakeParams::default());
    let ring = ScanBuffer::zeros(4096);
    let written = 300;
    for k in 0..written {
        ring.set(k, 0.001 * (k + 1) as f64);
    }
    d.start_output_scan(rate, &ring).unwrap();
    assert_eq!(p.wrap_modes().1, OL_WRP_NONE);
    // What the module takes at once is silence: every buffer of drive is still queued.
    {
        let c = d.core();
        let da = c.dev().unwrap().da;
        let ready = c.api.queue_size(da, OL_QUE_READY).unwrap();
        assert_eq!(ready as usize, OUT_BUFFERS);
    }
    let lap = ring.len() as u64;
    let mut zeroed = 0u64;
    // Two laps of the ring. As the ring module does, every slot the binding
    // has taken is zeroed; a lap later the pin must hear zeros there.
    while p.dac_history().len() < CARD_HOLDS + 2 * lap as usize + 100 {
        p.advance(0.005);
        let st = d.output_status().unwrap();
        assert!(st.running, "{st:?}");
        for a in zeroed..st.total_samples {
            ring.set((a % lap) as usize, 0.0);
        }
        zeroed = st.total_samples;
    }
    let played = p.dac_history();
    let (lead_in, dac) = played.split_at(CARD_HOLDS);
    assert!(lead_in.iter().all(|v| *v == 0.0));
    for (k, v) in dac.iter().enumerate().take(written) {
        assert!((v - 0.001 * (k + 1) as f64).abs() < 1e-6, "sample {k}: {v}");
    }
    assert!(
        dac[written..].iter().all(|v| *v == 0.0),
        "old drive came round again at sample {}",
        written + dac[written..].iter().position(|v| *v != 0.0).unwrap_or(0)
    );
}

/// The D/A takes whole buffers into its FIFO at once, so the binding can
/// hand over slots past the loop's frontier between two of the ring's
/// checks. Those slots play as zeros, and the binding reports them as an
/// underrun. It does not report the start's prefill, a writer that keeps
/// ahead, or a stop's taper draining past the frontier.
///
/// RED-MUTATION: drop the frontier check in `fill_from_ring` (return 0) and
/// the burst below reads as a running output with no error.
#[test]
fn a_buffer_handed_past_the_loops_frontier_is_an_underrun() {
    let lead = output_lead_frames(RATE) as u64;
    let start = |closing: bool| {
        let (mut d, p, rate) = opened(FakeParams::default());
        let ring = ScanBuffer::zeros(1 << 15);
        let f = Arc::new(OutputFrontier::default());
        // The prefill, as the backend writes it: the lead (pool and FIFO)
        // and a little more.
        f.publish(output_lead_frames(RATE) as u64 + 64);
        if closing {
            f.set_closing();
        }
        d.set_output_frontier(Arc::clone(&f));
        d.start_output_scan(rate, &ring).unwrap();
        (d, p, f)
    };

    // The polls go on with nothing more written.
    let burst = |d: &mut OlDriver, p: &FakeProbe| {
        let mut st = d.output_status().unwrap();
        for _ in 0..100 {
            if !st.running {
                break;
            }
            p.advance(0.01);
            st = d.output_status().unwrap();
        }
        assert!(st.total_samples > lead + 64 || !st.running, "setup: {st:?}");
        st
    };

    // A writer that keeps the lead ahead: no underrun.
    let (mut d, p, f) = start(false);
    for _ in 0..20 {
        let st = d.output_status().unwrap();
        f.publish(st.total_samples + lead);
        p.advance(0.005);
    }
    let st = d.output_status().unwrap();
    assert!(st.running && st.error.is_none(), "{st:?}");

    // The writer stalls, and the refill runs past the frontier before any
    // check of the ring.
    let (mut d, p, _f) = start(false);
    let st = burst(&mut d, &p);
    assert!(!st.running, "{st:?}");
    match st.error {
        Some(DtError::Underrun(m)) => {
            assert!(m.contains("had not written"), "{m}");
            assert!(m.contains("0 V"), "{m}");
        }
        other => panic!("not an underrun: {other:?}"),
    }

    // The same burst while a stop's taper drains is intended silence.
    let (mut d, p, _f) = start(true);
    let st = burst(&mut d, &p);
    assert!(st.running && st.error.is_none(), "{st:?}");
}

/// RED-MUTATION: skip the D/A's `olDaIsRunning` check and a dried-up output
/// reads as running.
#[test]
fn a_dry_ready_queue_is_an_underrun() {
    let (mut d, p, rate) = opened(FakeParams::default());
    let ring = ScanBuffer::zeros(8192);
    d.start_output_scan(rate, &ring).unwrap();
    run(&mut d, &p, 0.05, 0.01);
    assert!(d.output_status().unwrap().running);
    // The host stops getting buffers back: nothing is refilled.
    p.hold_done(true);
    // The FIFO plays out, then the D/A stops.
    run(&mut d, &p, 1.5, 0.01);
    let st = d.output_status().unwrap();
    assert!(!st.running);
    assert!(!p.output_running());
    match st.error {
        Some(DtError::Underrun(why)) => assert!(why.contains("ran dry"), "{why}"),
        other => panic!("expected an underrun, got {other:?}"),
    }
}

/// RED-MUTATION: start the D/A with `olDaStart` while the input runs, and the
/// fake refuses it (a listed subsystem) or the list is never used.
#[test]
fn both_directions_start_from_one_simultaneous_start_list() {
    let (mut d, p, rate) = opened(FakeParams::default());
    assert_eq!(
        d.clock_binding(),
        (DriverBinding::OpenLayers, START_SIMULTANEOUS_LIST)
    );
    let ring = ScanBuffer::zeros(3 * 4000);
    d.start_input_scan(&spec(true), &ring).unwrap();
    run(&mut d, &p, 0.1, 0.01);
    let before = d.input_status().unwrap().total_samples;
    for lap in 0..2 {
        let mark = p.calls().len();
        let out = ScanBuffer::zeros(8192);
        d.start_output_scan(rate, &out).unwrap();
        let calls = p.calls()[mark..].to_vec();
        let pos = |name: &str| {
            calls
                .iter()
                .position(|c| c == name)
                .unwrap_or_else(|| panic!("lap {lap}: no {name} in {calls:?}"))
        };
        assert!(pos("olDaStop(AD)") < pos("olDaGetSSList"), "{calls:?}");
        assert!(pos("olDaPutDassToSSList(AD)") < pos("olDaSimultaneousPrestart"));
        assert!(pos("olDaPutDassToSSList(DA)") < pos("olDaSimultaneousPrestart"));
        assert!(pos("olDaSimultaneousPrestart") < pos("olDaSimultaneousStart"));
        assert!(
            !calls
                .iter()
                .any(|c| c.starts_with("olDaStart") || c.contains("REFUSED")),
            "lap {lap}: {calls:?}"
        );
        assert!(p.input_running() && p.output_running());
        // The ring's count runs on from where it stood.
        if lap == 0 {
            assert_eq!(d.input_status().unwrap().total_samples, before);
        }
        run(&mut d, &p, 0.1, 0.01);
        assert!(d.input_status().unwrap().running);
        assert!(d.output_status().unwrap().running);
        d.stop_output_scan().unwrap();
        d.write_output_value(0.0).unwrap();
    }
    // The output alone starts with `olDaStart`.
    d.stop_input_scan().unwrap();
    let mark = p.calls().len();
    d.start_output_scan(rate, &ScanBuffer::zeros(8192)).unwrap();
    assert!(p.calls()[mark..].iter().any(|c| c == "olDaStart(DA)"));
}

/// The fake's clock at 4 times the wall's, for the stops, which wait on it. No faster: the
/// module holds a fraction of a second, and a busy machine has to come back within it.
fn fast() -> FakeParams {
    FakeParams {
        speed: 4.0,
        ..FakeParams::default()
    }
}

/// Play a steady 1.5 V until it is on the pin.
fn play_steady(d: &mut OlDriver, p: &FakeProbe, rate: f64) {
    let ring = ScanBuffer::zeros(8192);
    for k in 0..ring.len() {
        ring.set(k, 1.5);
    }
    d.start_output_scan(rate, &ring).unwrap();
    let until = std::time::Instant::now() + Duration::from_secs(5);
    while (p.pin_v() - 1.5).abs() > 1e-6 {
        assert!(std::time::Instant::now() < until, "the drive never played");
        d.output_status().unwrap();
        std::thread::sleep(Duration::from_millis(1));
    }
}

/// The caller's ring still holds drive, and none of it is left on the pin.
///
/// RED-MUTATION: stop without playing the drive out, or refill from the ring
/// while closing, and the pin holds 1.5 V.
#[test]
fn a_stop_in_the_middle_of_drive_ends_at_zero_volts() {
    let (mut d, p, rate) = opened(fast());
    play_steady(&mut d, &p, rate);
    d.stop_output_scan().unwrap();
    assert!(!p.output_running());
    assert_eq!(p.pin_v(), 0.0);
    assert_eq!(
        p.live_buffers(),
        0,
        "the output's buffers were not released"
    );
    // At 0 V already: nothing more is played.
    let mark = p.calls().len();
    d.write_output_value(0.0).unwrap();
    assert_eq!(p.calls().len(), mark, "{:?}", &p.calls()[mark..]);
    assert!(d.write_output_value(0.5).is_err());
}

/// RED-MUTATION: return from a stop while the module still plays what it
/// holds, and the next start dies.
#[test]
fn a_start_right_after_a_stop_plays() {
    let (mut d, p, rate) = opened(fast());
    d.start_input_scan(&spec(true), &ScanBuffer::zeros(3 * 8192))
        .unwrap();
    for lap in 0..3 {
        play_steady(&mut d, &p, rate);
        d.stop_output_scan().unwrap();
        assert!(
            !p.calls().iter().any(|c| c == "D/A died"),
            "lap {lap}: {:?}",
            p.calls()
        );
    }
}

/// RED-MUTATION: call a scan that stopped by itself at rest, and the pin
/// still holds 1.5 V after the 0 V it was asked for.
#[test]
fn an_output_that_stopped_by_itself_is_brought_down_by_zeros() {
    let (mut d, p, rate) = opened(fast());
    play_steady(&mut d, &p, rate);
    // Nobody returns its buffers, and it runs dry on the drive.
    let until = std::time::Instant::now() + Duration::from_secs(5);
    while p.output_running() {
        assert!(std::time::Instant::now() < until, "it never ran dry");
        std::thread::sleep(Duration::from_millis(5));
    }
    assert!((p.pin_v() - 1.5).abs() < 1e-6);
    d.stop_output_scan().unwrap();
    d.write_output_value(0.0).unwrap();
    assert_eq!(p.pin_v(), 0.0);
    assert!(!p.output_running());
}

/// RED-MUTATION: map `OLBADDEVHANDLE` to an ordinary error and the removal
/// below is `Io`, not `Disconnected`.
#[test]
fn device_removal_is_disconnected() {
    let (mut d, p, rate) = opened(FakeParams::default());
    let ring = ScanBuffer::zeros(2 * 4000);
    d.start_input_scan(&spec(false), &ring).unwrap();
    d.start_output_scan(rate, &ScanBuffer::zeros(8192)).unwrap();
    run(&mut d, &p, 0.05, 0.01);
    p.remove();
    let e = d.input_status().unwrap_err();
    assert!(matches!(e, DtError::Disconnected(_)), "{e:?}");
    assert!(matches!(HalError::from(e), HalError::Disconnected(_)));
    let e = d.output_status().unwrap_err();
    assert!(matches!(e, DtError::Disconnected(_)), "{e:?}");
    // Closing a vanished module is safe.
    d.close();
}

/// RED-MUTATION: drop the `OLSSC_SUP_CONTINUOUS` check in `check_caps` and
/// the module opens on guessed constants.
#[test]
fn an_sdk_whose_constants_do_not_match_refuses_to_open() {
    let (mut d, p) = driver(FakeParams {
        constants_mismatch: true,
        ..FakeParams::default()
    });
    let e = d.open(ID).unwrap_err();
    assert!(matches!(e, DtError::Config(_)), "{e:?}");
    assert!(e.to_string().contains("constants do not match"), "{e}");
    assert!(
        p.calls().iter().any(|c| c == "olDaTerminate"),
        "not released"
    );
    assert!(
        d.probe_rates(RATE, false).is_err(),
        "the module stayed open"
    );
}

/// RED-MUTATION: fail the scan when channel 7 is refused, or report the
/// readback live, and an assertion below fails.
#[test]
fn a_refused_readback_runs_without_it_and_says_so() {
    let (mut d, p, _) = opened(FakeParams::default());
    let ring = ScanBuffer::zeros(3 * 4000);
    d.start_input_scan(&spec(true), &ring).unwrap();
    assert_eq!(
        p.ad_list(),
        vec![(0, 1.0), (1, 10.0), (READBACK_CHANNEL, 1.0)]
    );
    assert!(d.readback_live());
    assert!(d.take_notes().is_empty());

    let (mut d, p, _) = opened(FakeParams {
        refuse_readback: true,
        ..FakeParams::default()
    });
    p.set_input(|_, _| 0.25);
    let ring = ScanBuffer::zeros(3 * 4000);
    d.start_input_scan(&spec(true), &ring).unwrap();
    assert_eq!(p.ad_list(), vec![(0, 1.0), (1, 10.0)]);
    assert!(!d.readback_live());
    let notes = d.take_notes();
    assert!(
        notes
            .iter()
            .any(|n| n.contains("refused the output readback")),
        "{notes:?}"
    );
    run(&mut d, &p, 0.05, 0.01);
    assert!(d.input_status().unwrap().total_samples >= 300);
    // Three columns in the ring, the readback's zeros.
    assert!((ring.get(0) - 0.25).abs() < 1e-6);
    assert!((ring.get(1) - 0.25).abs() < 1e-6);
    assert_eq!(ring.get(2), 0.0);
    assert!((ring.get(3) - 0.25).abs() < 1e-6);
}

/// RED-MUTATION: run without the keeper (`keep: false`) and the input
/// overruns while nobody reads.
#[test]
fn the_keeper_thread_keeps_the_input_moving_when_nobody_reads() {
    let f = Fake::new(FakeParams {
        speed: 1.0,
        ..FakeParams::default()
    });
    let p = f.probe();
    let mut d = OlDriver::new(Box::new(f), true);
    d.open(ID).unwrap();
    d.probe_rates(RATE, false).unwrap();
    let ring = ScanBuffer::zeros(2 * 4 * 10_000);
    d.start_input_scan(&spec(false), &ring).unwrap();
    // Twice the pool, with no call from the host.
    std::thread::sleep(Duration::from_secs_f64(IN_POOL_S * 2.0));
    let st = d.input_status().unwrap();
    assert!(st.running && st.error.is_none(), "{st:?}");
    assert!(p.input_running());
    d.close();
}

#[test]
fn the_output_lead_is_the_pool_plus_the_fifo() {
    assert_eq!(output_lead_frames(51_200.0), OUT_BUFFERS * 512 + 4096);
    assert_eq!(output_lead_frames(10_000.0), OUT_BUFFERS * 128 + 4096);
}

#[test]
#[cfg(not(windows))]
fn without_the_sdk_loading_is_driver_not_available_naming_each_file() {
    match api::OlLib::load() {
        Err(DtError::DriverNotAvailable { tried, detail }) => {
            for name in api::library_names() {
                assert!(tried.contains(name), "{tried}");
                assert!(detail.contains(name), "{detail}");
            }
        }
        Err(other) => panic!("unexpected: {other}"),
        Ok(_) => panic!("the DataAcq SDK loaded on a host that should not have it"),
    }
}

fn plan(with_output: bool) -> DtConfig {
    let out: Vec<String> = if with_output {
        vec![format!("{ID}/ao0")]
    } else {
        vec![]
    };
    DtConfig::from_physical(&[format!("{ID}/ai0")], &out).unwrap()
}

fn backend(p: FakeParams) -> (Dt9837Backend, FakeProbe) {
    let f = Fake::new(p);
    let probe = f.probe();
    let b = Dt9837Backend::with_driver(
        Box::new(OlDriver::new(Box::new(f), true)),
        plan(true),
        AcquisitionConfig::new(RATE, 200),
    );
    (b, probe)
}

/// RED-MUTATION: key the clock with `uldaq`'s binding in `Dt9837Backend::open`
/// and the reason names the wrong binding.
#[test]
fn a_real_card_on_open_layers_is_keyed_by_its_binding_and_not_shared_untested() {
    let (mut b, _) = backend(FakeParams::default());
    b.open().unwrap();
    assert_eq!(b.caps().clock, ClockDomain::Unknown);
    let why = b.clock_reason().to_string();
    assert!(
        why.contains("binding=open-layers") && why.contains(START_SIMULTANEOUS_LIST),
        "{why}"
    );
    assert_eq!(
        b.output_lead_frames(),
        output_lead_frames(b.caps().sample_rate_hz)
    );
    b.close().unwrap();
}

/// RED-MUTATION: drop the `readback_live` check in `arm` and the backend
/// measures an offset from a column of zeros.
#[test]
fn the_backend_says_the_offset_is_unmeasured_when_the_readback_is_refused() {
    let (mut b, _) = backend(FakeParams {
        refuse_readback: true,
        ..FakeParams::default()
    });
    b.open().unwrap();
    b.arm().unwrap();
    let w = b.take_warnings();
    assert!(
        w.iter().any(|l| l.contains("refused the output readback")),
        "{w:?}"
    );
    assert!(w.iter().any(|l| l.contains("offset not measured")), "{w:?}");
    b.close().unwrap();
}

/// RED-MUTATION: leave [`ABORT_MARGIN`] out of the bound, and at 10 kHz it is
/// shorter than a stop that was timed.
#[test]
fn the_abort_bound_is_past_every_stop_timed_on_a_card() {
    for (hz, timed_ms) in [
        (51_200.0, 326),
        (46_875.0, 352),
        (25_600.0, 438),
        (12_800.0, 667),
        (10_000.0, 829),
    ] {
        let mut b = Dt9837Backend::with_driver(
            Box::new(OlDriver::new(
                Box::new(Fake::new(FakeParams::default())),
                true,
            )),
            plan(true),
            AcquisitionConfig::new(hz, 1024),
        );
        b.open().unwrap();
        let bound = b.caps().abort_latency_bound;
        if cfg!(windows) {
            let bound = bound.expect("timed there").as_millis();
            assert!(bound > timed_ms, "{hz} Hz: {bound} ms");
        } else {
            assert_eq!(bound, None, "no stop was timed on this binding here");
        }
    }
}

/// A block the SDK gives back two of its 15.6 ms steps late is waited for: an empty read
/// costs a Random segment a block, and the segment is then refused.
///
/// RED-MUTATION: leave `input_late_by` out of `read_input`'s wait and the read is empty.
#[test]
fn a_block_the_sdk_gives_back_late_is_waited_for() {
    let fake = Fake::new(FakeParams {
        speed: 1.0,
        ..FakeParams::default()
    });
    let p = fake.probe();
    let cfg = DtConfig::from_physical(&["openlayers:DT9837A(00)/ai0".into()], &[]).unwrap();
    let mut b = Dt9837Backend::with_driver(
        Box::new(OlDriver::new(Box::new(fake), true)),
        cfg,
        AcquisitionConfig::new(12_800.0, 256),
    );
    b.open().unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    let mut out = vec![0f32; 256];
    let mut read = |b: &mut Dt9837Backend| b.read_input(&mut out).unwrap();
    while !matches!(read(&mut b), InputRead::Frames(256)) {}
    p.hold_input(true);
    let q = p.clone();
    let late = std::thread::spawn(move || {
        std::thread::sleep(Duration::from_millis(62));
        q.hold_input(false);
    });
    let mut reads = Vec::new();
    while !late.is_finished() || reads.is_empty() {
        reads.push(read(&mut b));
    }
    late.join().unwrap();
    assert!(
        reads.iter().all(|r| matches!(r, InputRead::Frames(256))),
        "{reads:?}"
    );
    b.stop().unwrap();
}

/// The SDK gives back one buffer every 15.6 ms at most, so none is shorter than that.
///
/// RED-MUTATION: give the input the caller's block as its buffer and the first line reds.
#[test]
fn no_input_buffer_is_shorter_than_the_sdk_gives_them_back() {
    for (rate, block) in [(36_000.0, 512), (51_200.0, 64), (12_800.0, 0)] {
        let (mut d, _p, _r) = opened(FakeParams::default());
        let s = InputScanSpec {
            rate_hz: rate,
            block_frames: block,
            ..spec(false)
        };
        d.start_input_scan(&s, &ScanBuffer::zeros(s.columns() * 65_536))
            .unwrap();
        let frames = d.core().dev().unwrap().input.as_ref().unwrap().buf_frames;
        assert!(frames as f64 / rate > 0.0157, "{rate} Hz: {frames} frames");
    }
}

/// The binding with a block of input landing just as the backend starts the output.
struct LandsAsItStarts(OlDriver);

impl DtDriver for LandsAsItStarts {
    fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError> {
        self.0.list_devices()
    }
    fn open(&mut self, id: &str) -> Result<(), DtError> {
        self.0.open(id)
    }
    fn identity(&mut self) -> Result<(String, String, String), DtError> {
        self.0.identity()
    }
    fn configure_input(&mut self, c: u32, s: InputSetup) -> Result<(), DtError> {
        self.0.configure_input(c, s)
    }
    fn probe_rates(&mut self, r: f64, o: bool) -> Result<(f64, Option<f64>), DtError> {
        self.0.probe_rates(r, o)
    }
    fn start_input_scan(&mut self, s: &InputScanSpec, b: &ScanBuffer) -> Result<f64, DtError> {
        self.0.start_input_scan(s, b)
    }
    fn input_status(&mut self) -> Result<ScanState, DtError> {
        self.0.input_status()
    }
    fn stop_input_scan(&mut self) -> Result<(), DtError> {
        self.0.stop_input_scan()
    }
    fn start_output_scan(&mut self, r: f64, b: &ScanBuffer) -> Result<f64, DtError> {
        std::thread::sleep(Duration::from_millis(45));
        self.0.input_status()?;
        self.0.start_output_scan(r, b)
    }
    fn input_restarted_at(&mut self) -> Result<Option<u64>, DtError> {
        self.0.input_restarted_at()
    }
    fn output_status(&mut self) -> Result<ScanState, DtError> {
        self.0.output_status()
    }
    fn stop_output_scan(&mut self) -> Result<(), DtError> {
        self.0.stop_output_scan()
    }
    fn write_output_value(&mut self, v: f64) -> Result<(), DtError> {
        self.0.write_output_value(v)
    }
    fn output_lead_frames(&self, r: f64) -> usize {
        self.0.output_lead_frames(r)
    }
    fn close(&mut self) {
        self.0.close()
    }
    fn clock_binding(&self) -> (DriverBinding, &'static str) {
        self.0.clock_binding()
    }
    fn readback_live(&self) -> bool {
        self.0.readback_live()
    }
}

/// Every start of the output is heard as late as the one before it, so a pause keeps the
/// delay a loop measured, whatever lands while the output is being started.
///
/// RED-MUTATION: count the run's input from where it was read before the start and the two
/// delays differ by a block; leave `started_as_one` out of `pause` and it says the delay is lost.
#[test]
fn a_pause_keeps_the_delay_and_a_block_landing_at_the_start_does_not_move_it() {
    let delays = |lands: bool| {
        let d = OlDriver::new(
            Box::new(Fake::new(FakeParams {
                speed: 1.0,
                ..FakeParams::default()
            })),
            true,
        );
        let d: Box<dyn DtDriver> = if lands {
            Box::new(LandsAsItStarts(d))
        } else {
            Box::new(d)
        };
        let id = |c: &str| vec![format!("openlayers:DT9837A(00)/{c}")];
        let cfg = DtConfig::from_physical(&id("ai0"), &id("ao0")).unwrap();
        let mut b = Dt9837Backend::with_driver(d, cfg, AcquisitionConfig::new(51_200.0, 1024));
        b.open().unwrap();
        let mut got = Vec::new();
        for _ in 0..2 {
            b.arm().unwrap();
            b.start().unwrap();
            let mut x = 0x2545_F491u32;
            let mut block = vec![0f32; 1024];
            let from = Instant::now();
            while b.output_to_input_offset_frames().is_none() && from.elapsed().as_secs() < 5 {
                b.read_input(&mut block).unwrap();
                let n = b.output_space().unwrap().min(4096);
                let noise: Vec<f32> = (0..n)
                    .map(|_| {
                        x ^= x << 13;
                        x ^= x >> 17;
                        x ^= x << 5;
                        x as f32 / u32::MAX as f32 - 0.5
                    })
                    .collect();
                b.write_drive(&noise).unwrap();
            }
            got.push(b.output_to_input_offset_frames().expect("measured"));
            assert!(b.pause().unwrap(), "{:?}", b.take_warnings());
        }
        b.stop().unwrap();
        got
    };
    let (plain, landing) = (delays(false), delays(true));
    assert_eq!(plain[0], plain[1]);
    assert_eq!(plain, landing);
}
