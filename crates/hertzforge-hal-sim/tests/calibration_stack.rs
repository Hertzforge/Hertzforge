//! The calibration stack gives what it was told to: the ratio of its two channels is the
//! gauges' sensitivity ratio times their response ratio, every injected channel error
//! shows up as itself, the swap exchanges the readings, a rigid stack adds nothing that
//! changes with frequency, and the side motion reaches the triaxial channel as set.
//!
//! The expected values are written here from the transfer functions in the module docs,
//! not taken from the plant; the plant's own `response_at` is checked against them too.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable};
use hertzforge_hal::{AcquisitionConfig, Backend};
use hertzforge_hal_sim::calibration_stack::{
    Gauge, InputPath, SecondOrder, SideMotion, TriaxSide, CHANNEL_LATENCY_SAMPLES,
};
use hertzforge_hal_sim::{CalibrationStack, PlantModel, SimBackend, SimConfig, C64};
use std::f64::consts::{PI, TAU};

/// The rate of a typical simultaneous-sampling IEPE input module.
const FS: f64 = 51_200.0;
/// Drive amplitude, volts.
const DRIVE_V: f64 = 0.5;
/// Seconds before the estimate: the suspension and any high-pass corner settle.
const SETTLE_S: usize = 3;
/// The estimate's window: one second, so every whole-hertz tone has whole cycles in it.
const WINDOW: usize = FS as usize;
/// How closely two readings of an exact relation can agree: the backend hands readings
/// over as `f32`, whose rounding (3e-8 of the value) repeats cycle after cycle on a
/// settled tone and so does not average away. Measured: up to 7.4e-9.
const F32_FLOOR: f64 = 1e-7;

fn table(n_in: usize) -> ChannelTable {
    let mut t = ChannelTable::new();
    for k in 0..=n_in {
        let mut c = Channel::new(k as u32 + 1);
        c.role = if k < n_in {
            ChannelRole::Control
        } else {
            ChannelRole::Drive
        };
        c.range_max = 1e9;
        t.channels.push(c);
    }
    t
}

fn backend(stack: CalibrationStack) -> SimBackend {
    let n_in = stack.n_inputs();
    let mut b = SimConfig::new()
        .sample_rate_hz(FS)
        .plant(PlantModel::CalibrationStack(stack))
        .shared_clock(true)
        .build();
    b.open().unwrap();
    b.configure(&table(n_in), &AcquisitionConfig::new(FS, 512))
        .unwrap();
    b.arm().unwrap();
    b.start().unwrap();
    b
}

/// A sine drive of `f_hz` from sample `*n`, `frames` long; returns the readings, one
/// vector per input. Advances `*n`.
fn run(b: &mut SimBackend, f_hz: f64, n: &mut usize, frames: usize) -> Vec<Vec<f64>> {
    let n_in = b.n_input_channels();
    let mut out = vec![Vec::with_capacity(frames); n_in];
    let block = 512;
    let mut drive = vec![0.0f32; block];
    let mut buf = vec![0.0f32; block * n_in];
    let mut done = 0;
    while done < frames {
        let m = block.min(frames - done);
        for (k, d) in drive[..m].iter_mut().enumerate() {
            *d = (DRIVE_V * (TAU * f_hz * (*n + k) as f64 / FS).sin()) as f32;
        }
        assert_eq!(b.write_drive(&drive[..m]).unwrap(), m);
        b.read_input(&mut buf[..m * n_in]).unwrap();
        for frame in buf[..m * n_in].chunks(n_in) {
            for (o, &v) in out.iter_mut().zip(frame) {
                o.push(v as f64);
            }
        }
        *n += m;
        done += m;
    }
    out
}

/// The complex amplitude of the `f_hz` tone in `x`, whose first sample is sample `n0`
/// of the drive: a single-bin DFT over whole cycles (`x.len()` is one second), phase
/// relative to the drive's sine.
fn tone(x: &[f64], f_hz: f64, n0: usize) -> C64 {
    let mut acc = C64::new(0.0, 0.0);
    for (k, &v) in x.iter().enumerate() {
        let ph = TAU * f_hz * (n0 + k) as f64 / FS;
        // sin(ph) = Re(-j e^{j ph}), so the drive itself estimates as 1.
        acc += C64::new(v * ph.sin(), v * ph.cos());
    }
    acc * (2.0 / x.len() as f64)
}

/// The settled complex amplitude of every input at `f_hz`, per drive volt.
fn measure(stack: &CalibrationStack, f_hz: f64) -> Vec<C64> {
    let mut b = backend(stack.clone());
    let mut n = 0;
    run(&mut b, f_hz, &mut n, SETTLE_S * WINDOW);
    let n0 = n;
    run(&mut b, f_hz, &mut n, WINDOW)
        .iter()
        .map(|x| tone(x, f_hz, n0) / DRIVE_V)
        .collect()
}

fn mag(c: C64) -> f64 {
    c.norm()
}

/// The closeness of two complex values, relative to the second.
fn rel(a: C64, b: C64) -> f64 {
    mag(a - b) / mag(b)
}

// ---------------------------------------------------------------------------------------
// The model, written from the module docs.
// ---------------------------------------------------------------------------------------

/// The bilinear map's analog frequency, as `s`.
fn s_of(f_hz: f64) -> C64 {
    C64::new(0.0, 2.0 * FS * (PI * f_hz / FS).tan())
}

fn wq(m: SecondOrder) -> (f64, f64) {
    let w = TAU * m.f_hz;
    (w * w, w / m.q)
}

fn low_pass(m: SecondOrder, s: C64) -> C64 {
    let (w2, q) = wq(m);
    C64::new(w2, 0.0) / (s * s + s * q + w2)
}

fn base_driven(m: SecondOrder, s: C64) -> C64 {
    let (w2, q) = wq(m);
    (s * q + w2) / (s * s + s * q + w2)
}

/// Volts per g along the gauge's axis.
fn gauge(g: &Gauge, s: C64) -> C64 {
    let hp = match g.high_pass_hz {
        Some(fc) => s / (s + TAU * fc),
        None => C64::new(1.0, 0.0),
    };
    low_pass(g.resonance, s) * hp * (g.sensitivity_mv_per_g / 1000.0)
}

/// What the test gauge reads over what the reference reads (no channel errors). The
/// table's own motion cancels: per unit axial motion the reference sees `1 + t_r sigma`,
/// the test gauge `T + t_t sigma`.
fn expected_test_over_reference(st: &CalibrationStack, f_hz: f64) -> C64 {
    let s = s_of(f_hz);
    let sigma = side_ratio(st, s);
    let t_stack = st
        .stack_mode
        .map_or(C64::new(1.0, 0.0), |m| base_driven(m, s));
    let r = gauge(&st.reference, s) * (sigma * (st.reference.transverse_percent / 100.0) + 1.0);
    let t = gauge(&st.test, s) * (t_stack + sigma * (st.test.transverse_percent / 100.0));
    t / r
}

fn side_ratio(st: &CalibrationStack, s: C64) -> C64 {
    match st.side_motion.mode {
        Some(m) => low_pass(m, s) * st.side_motion.ratio,
        None => C64::new(st.side_motion.ratio, 0.0),
    }
}

/// A stack with no noise and no channel errors.
fn quiet(n_inputs: usize) -> CalibrationStack {
    CalibrationStack {
        channels: vec![InputPath::ideal(); n_inputs],
        ..CalibrationStack::default()
    }
}

// ---------------------------------------------------------------------------------------
// The tests.
// ---------------------------------------------------------------------------------------

#[test]
fn the_channel_ratio_is_the_sensitivity_ratio_times_the_response_ratio() {
    // Only the gauges: a rigid stack, no side motion. The ratio is then exactly
    // S_t H_t / (S_r H_r).
    let gauges_only = CalibrationStack {
        stack_mode: None,
        side_motion: SideMotion {
            ratio: 0.0,
            mode: None,
        },
        ..quiet(2)
    };
    // Every term at once: the stack mode, side motion with a rocking mode, both gauges'
    // transverse sensitivity, the test gauge's high-pass corner, a transport delay.
    let everything = CalibrationStack {
        stack_mode: Some(SecondOrder::new(18_000.0, 40.0)),
        side_motion: SideMotion {
            ratio: 0.03,
            mode: Some(SecondOrder::new(1_300.0, 12.0)),
        },
        test: Gauge {
            sensitivity_mv_per_g: 97.3,
            resonance: SecondOrder::new(26_000.0, 25.0),
            high_pass_hz: Some(2.0),
            transverse_percent: 4.0,
        },
        transport_delay_samples: 7,
        ..quiet(2)
    };
    for (name, st) in [("gauges only", gauges_only), ("every term", everything)] {
        for f in [20.0, 160.0, 1_000.0, 1_300.0, 4_000.0] {
            let v = measure(&st, f);
            let got = v[1] / v[0];
            let want = expected_test_over_reference(&st, f);
            assert!(
                rel(got, want) < 1e-6,
                "{name} at {f} Hz: ratio {got} against {want} ({:.2e} apart)",
                rel(got, want)
            );
            // The plant's own exact response says the same, per channel.
            let exact = st.response_at(f, FS);
            for (i, (g, e)) in v.iter().zip(&exact).enumerate() {
                assert!(
                    rel(*g, *e) < 1e-6,
                    "{name} at {f} Hz, input {i}: measured {g}, the plant reports {e}"
                );
            }
        }
    }
}

#[test]
fn a_channel_gain_mismatch_shows_up_exactly() {
    let base = CalibrationStack {
        side_motion: SideMotion {
            ratio: 0.02,
            mode: Some(SecondOrder::new(900.0, 10.0)),
        },
        ..quiet(2)
    };
    let mut mismatched = base.clone();
    mismatched.channels[0].gain = 0.9962;
    mismatched.channels[1].gain = 1.0047;
    for f in [160.0, 2_500.0] {
        let a = measure(&base, f);
        let b = measure(&mismatched, f);
        for (i, g) in [0.9962, 1.0047].into_iter().enumerate() {
            let r = b[i] / a[i];
            assert!(
                rel(r, C64::new(g, 0.0)) < F32_FLOOR,
                "input {i} at {f} Hz: the reading changed by {r}, the gain by {g}"
            );
        }
        let ratio_change = (b[1] / b[0]) / (a[1] / a[0]);
        assert!(rel(ratio_change, C64::new(1.0047 / 0.9962, 0.0)) < F32_FLOOR);
    }
}

#[test]
fn a_channel_delay_mismatch_shows_up_as_its_phase() {
    let base = quiet(2);
    for tau in [3e-6, -5e-6, 20e-6] {
        let mut late = base.clone();
        late.channels[1].delay_s = tau;
        for f in [160.0, 1_000.0, 4_000.0] {
            let a = measure(&base, f);
            let b = measure(&late, f);
            let r = (b[1] / b[0]) / (a[1] / a[0]);
            // An all-pass: the magnitude is untouched.
            assert!(
                (mag(r) - 1.0).abs() < F32_FLOOR,
                "tau {tau} at {f} Hz: |r| = {}",
                mag(r)
            );
            // Its phase is the delay's to a part in ten thousand (module docs).
            let want = -TAU * f * tau;
            let err = (r.arg() - want).abs();
            assert!(
                err < 1e-4 * want.abs(),
                "tau {tau} at {f} Hz: phase {} rad, the delay's {want} rad",
                r.arg()
            );
            // And exactly what the plant reports for the channel.
            let p = late.channels[1].response_at(f, FS) / base.channels[1].response_at(f, FS);
            assert!(
                rel(r, p) < F32_FLOOR,
                "tau {tau} at {f} Hz: {r} against {p}"
            );
        }
    }
    // With no delay the channel is the common latency exactly.
    let p = InputPath::ideal().response_at(1_234.0, FS);
    let want = C64::from_polar(1.0, -TAU * 1_234.0 * CHANNEL_LATENCY_SAMPLES as f64 / FS);
    assert!(rel(p, want) < 1e-12);
}

#[test]
fn swapping_the_channels_swaps_the_readings() {
    let st = quiet(2);
    let f = 315.0;
    let mut n = 0;
    let a = run(&mut backend(st.clone()), f, &mut n, 20_000);
    n = 0;
    let b = run(&mut backend(st.clone().swapped()), f, &mut n, 20_000);
    // Ideal channels: sample for sample.
    assert_eq!(a[0], b[1]);
    assert_eq!(a[1], b[0]);
    assert!(
        a[1].iter().any(|&v| v.abs() > 0.01),
        "the test gauge read nothing"
    );

    // With mismatched channels each gauge takes the other channel's gain and delay,
    // and the geometric mean of the two ratios is the true one.
    let mut bad = st.clone();
    bad.channels[0] = InputPath {
        gain: 0.995,
        delay_s: 2e-6,
        noise_v_rms: 0.0,
    };
    bad.channels[1].gain = 1.006;
    let truth = expected_test_over_reference(&bad, f);
    let before = measure(&bad, f);
    let after = measure(&bad.clone().swapped(), f);
    let r1 = before[1] / before[0];
    let r2 = after[0] / after[1];
    assert!(rel(r1, truth) > 1e-3, "the mismatch did not show");
    let mean_mag = (mag(r1) * mag(r2)).sqrt();
    let mean_phase = 0.5 * (r1.arg() + r2.arg());
    assert!(rel(C64::from_polar(mean_mag, mean_phase), truth) < 1e-6);

    // On a running simulator: the exchange takes effect at once and is kept.
    let mut sim = backend(bad.clone());
    let mut n = 0;
    run(&mut sim, f, &mut n, SETTLE_S * WINDOW);
    sim.swap_calibration_channels().unwrap();
    // The channels' delay lines hold a few samples of the other gauge; let them pass.
    run(&mut sim, f, &mut n, 64);
    let n0 = n;
    let live: Vec<C64> = run(&mut sim, f, &mut n, WINDOW)
        .iter()
        .map(|x| tone(x, f, n0) / DRIVE_V)
        .collect();
    for i in 0..2 {
        assert!(
            rel(live[i], after[i]) < 1e-6,
            "input {i}: {} against {}",
            live[i],
            after[i]
        );
    }
    match sim.plant_model() {
        PlantModel::CalibrationStack(s) => assert_eq!((s.reference_input, s.test_input), (1, 0)),
        other => panic!("the plant became {}", other.kind()),
    }
    // Any other plant refuses.
    assert!(SimBackend::new().swap_calibration_channels().is_err());
}

#[test]
fn a_rigid_stack_gives_no_frequency_dependent_ratio() {
    // Two gauges of one response, no side motion: only the stack could make the ratio
    // move with frequency.
    let same = Gauge {
        resonance: SecondOrder::new(32_000.0, 30.0),
        ..Gauge::default()
    };
    let rigid = CalibrationStack {
        reference: same,
        test: Gauge {
            sensitivity_mv_per_g: 102.4,
            ..same
        },
        stack_mode: None,
        side_motion: SideMotion {
            ratio: 0.0,
            mode: None,
        },
        ..quiet(2)
    };
    let nominal = C64::new(102.4 / 10.0, 0.0);
    let freqs = [20.0, 160.0, 1_000.0, 4_000.0, 8_000.0];
    for f in freqs {
        let v = measure(&rigid, f);
        let r = v[1] / v[0];
        assert!(
            rel(r, nominal) < F32_FLOOR,
            "rigid stack at {f} Hz: ratio {r}"
        );
    }
    // The stack mode makes it rise with frequency, as its transfer function says.
    let mode = SecondOrder::new(25_000.0, 50.0);
    let compliant = CalibrationStack {
        stack_mode: Some(mode),
        ..rigid
    };
    let mut last = 0.0;
    for f in freqs {
        let v = measure(&compliant, f);
        let r = v[1] / v[0] / nominal;
        let want = base_driven(mode, s_of(f));
        assert!(
            rel(r, want) < 1e-6,
            "compliant stack at {f} Hz: {r} against {want}"
        );
        let dev = mag(r) - 1.0;
        assert!(dev > last, "the deviation at {f} Hz, {dev}, did not rise");
        last = dev;
    }
    assert!(
        last > 0.05,
        "the stack mode moved the ratio by only {last} at 8 kHz"
    );
}

#[test]
fn side_motion_appears_on_the_triax_channel_as_configured() {
    let triax = Gauge {
        sensitivity_mv_per_g: 10.2,
        resonance: SecondOrder::new(45_000.0, 30.0),
        high_pass_hz: Some(0.3),
        transverse_percent: 0.0,
    };
    let st = CalibrationStack {
        side_motion: SideMotion {
            ratio: 0.02,
            mode: Some(SecondOrder::new(900.0, 10.0)),
        },
        triax: Some(TriaxSide {
            gauge: triax,
            input: 2,
        }),
        ..quiet(3)
    };
    for f in [160.0, 900.0, 2_000.0] {
        let v = measure(&st, f);
        let s = s_of(f);
        let sigma = side_ratio(&st, s);
        // Triax over reference: its side axis reads the side motion, the reference the
        // axial motion plus its transverse share of the side motion.
        let want = gauge(&triax, s) * sigma
            / (gauge(&st.reference, s) * (sigma * (st.reference.transverse_percent / 100.0) + 1.0));
        let got = v[2] / v[0];
        assert!(rel(got, want) < 1e-6, "at {f} Hz: {got} against {want}");
    }
    // The rocking mode is where the side motion peaks.
    let at = |f| {
        let v = measure(&st, f);
        mag(v[2] / v[0])
    };
    assert!(at(900.0) > 5.0 * at(160.0));

    // No side motion and no cross-axis sensitivity: the triax channel reads nothing.
    let still = CalibrationStack {
        side_motion: SideMotion {
            ratio: 0.0,
            mode: None,
        },
        ..st.clone()
    };
    let mut n = 0;
    let r = run(&mut backend(still.clone()), 500.0, &mut n, 10_000);
    assert!(r[2].iter().all(|&v| v == 0.0));
    assert!(r[0].iter().any(|&v| v.abs() > 1e-3));

    // Its cross-axis sensitivity alone: it reads that share of the axial motion.
    let mut cross = still;
    cross.triax.as_mut().unwrap().gauge.transverse_percent = 3.0;
    let f = 400.0;
    let v = measure(&cross, f);
    let s = s_of(f);
    let want = gauge(&triax, s) * 0.03 / gauge(&cross.reference, s);
    assert!(rel(v[2] / v[0], want) < 1e-6);
}

#[test]
fn the_noise_is_seeded_and_at_its_level() {
    let noisy = |seed: u64| CalibrationStack {
        channels: vec![
            InputPath {
                noise_v_rms: 5e-5,
                ..InputPath::ideal()
            },
            InputPath {
                noise_v_rms: 2e-4,
                ..InputPath::ideal()
            },
        ],
        seed,
        ..CalibrationStack::default()
    };
    // No drive: the readings are the noise.
    let read = |st: CalibrationStack| {
        let mut b = backend(st);
        let mut buf = vec![0.0f32; 2 * WINDOW];
        b.read_input(&mut buf).unwrap();
        buf
    };
    let a = read(noisy(7));
    assert_eq!(a, read(noisy(7)), "one seed gave two noises");
    assert_ne!(a, read(noisy(8)), "two seeds gave one noise");
    for (i, want) in [5e-5, 2e-4].into_iter().enumerate() {
        let rms = (a
            .iter()
            .skip(i)
            .step_by(2)
            .map(|&v| (v as f64).powi(2))
            .sum::<f64>()
            / WINDOW as f64)
            .sqrt();
        assert!(
            (rms / want - 1.0).abs() < 0.03,
            "input {i}: {rms} V RMS, set {want}"
        );
    }
    // The simulator's own noise level does not reach the stack.
    let mut b = SimConfig::new()
        .sample_rate_hz(FS)
        .noise_level(0.5)
        .plant(PlantModel::CalibrationStack(quiet(2)))
        .build();
    b.open().unwrap();
    b.configure(&table(2), &AcquisitionConfig::new(FS, 512))
        .unwrap();
    let mut buf = vec![1.0f32; 2 * 1000];
    b.read_input(&mut buf).unwrap();
    assert!(buf.iter().all(|&v| v == 0.0));
}

#[test]
fn the_configuration_is_serde_data_with_defaults() {
    let d = CalibrationStack::default();
    let json = serde_json::to_string(&d).unwrap();
    assert_eq!(serde_json::from_str::<CalibrationStack>(&json).unwrap(), d);
    // Every field has a default, so a partial configuration fills the rest.
    assert_eq!(serde_json::from_str::<CalibrationStack>("{}").unwrap(), d);
    let swapped: CalibrationStack =
        serde_json::from_str(r#"{"reference_input": 1, "test_input": 0, "stack_mode": null}"#)
            .unwrap();
    assert_eq!(
        swapped,
        CalibrationStack {
            stack_mode: None,
            ..d.clone().swapped()
        }
    );
    let g: Gauge = serde_json::from_str(r#"{"sensitivity_mv_per_g": 100.0}"#).unwrap();
    assert_eq!(g.resonance, Gauge::default().resonance);
    // A misspelt field is refused rather than ignored.
    assert!(serde_json::from_str::<CalibrationStack>(r#"{"test_imput": 0}"#).is_err());
    // The defaults run.
    assert!(d.validate(FS).is_ok());
}

#[test]
fn the_stack_is_selected_as_a_plant_and_refuses_what_it_cannot_be() {
    let model = PlantModel::CalibrationStack(CalibrationStack::default());
    assert_eq!(model.kind(), "calibration-stack");
    assert_eq!(model.dims(), Some((2, 1)));
    // Its exact FRF is the channels' responses.
    let h = model.analytic_frf_at(&[160.0], FS);
    let r = CalibrationStack::default().response_at(160.0, FS);
    assert_eq!((h.get(0, 0, 0), h.get(0, 1, 0)), (r[0], r[1]));

    // A table of the wrong size is refused at configure.
    let mut b = SimConfig::new().sample_rate_hz(FS).plant(model).build();
    b.open().unwrap();
    assert!(b
        .configure(&table(3), &AcquisitionConfig::new(FS, 512))
        .is_err());

    let bad = |f: fn(&mut CalibrationStack)| {
        let mut s = CalibrationStack {
            channels: vec![InputPath::default(); 3],
            ..CalibrationStack::default()
        };
        f(&mut s);
        s.validate(FS)
    };
    assert!(bad(|_| {}).is_ok());
    assert!(
        bad(|s| s.test_input = 0).is_err(),
        "both gauges on one input"
    );
    assert!(
        bad(|s| s.test_input = 3).is_err(),
        "an input the stack has not"
    );
    assert!(bad(|s| s.channels.truncate(1)).is_err(), "one channel");
    assert!(bad(|s| s.reference.sensitivity_mv_per_g = 0.0).is_err());
    assert!(bad(|s| s.test.high_pass_hz = Some(-1.0)).is_err());
    assert!(bad(|s| s.table.armature.q = 0.0).is_err());
    assert!(
        bad(|s| s.channels[1].delay_s = -1.0 / FS).is_err(),
        "a whole sample early"
    );
    assert!(bad(|s| s.channels[1].noise_v_rms = -1e-6).is_err());
    assert!(
        bad(|s| s.triax = Some(TriaxSide {
            gauge: Gauge::default(),
            input: 1
        }))
        .is_err(),
        "the triax on the test gauge's input"
    );
    assert!(bad(|s| s.triax = Some(TriaxSide::default())).is_ok());
}

#[test]
fn a_gauges_teds_is_on_its_input_and_follows_it_through_a_swap() {
    let s = CalibrationStack {
        reference_teds: Some(0x1111),
        test_teds: Some(0x2222),
        ..CalibrationStack::default()
    };
    assert_eq!(
        (s.teds_on(0), s.teds_on(1), s.teds_on(2)),
        (Some(0x1111), Some(0x2222), None)
    );
    let w = s.clone().swapped();
    assert_eq!((w.teds_on(0), w.teds_on(1)), (Some(0x2222), Some(0x1111)));
    // A stack with none says nothing of TEDS in its parameters.
    let json = serde_json::to_string(&CalibrationStack::default()).unwrap();
    assert!(!json.contains("teds"), "{json}");
    let read: CalibrationStack = serde_json::from_str(r#"{"test_teds": 8738}"#).unwrap();
    assert_eq!(read.test_teds, Some(0x2222));
}
