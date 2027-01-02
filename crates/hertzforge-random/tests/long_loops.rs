//! With few averages a loop, the level holds on target at full level while the
//! law corrects low-gain lines, and when held lines are released mid-run.
//!
//! The control estimate is an average over loops: at 4 averages a loop (8 DOF)
//! and the default 120 DOF it spans about 15 loops, a minute at 4 s loops. The
//! law steps the drive every loop on it. On a shaker whose gain at the bottom
//! of the band is about 1/50 of its peak, with those lines being corrected,
//! the control level climbed +2.5 dB in 16 s at full level while the estimate
//! read about -0.5 dB, and after a release fell to -4 dB. These runs measure
//! the true level the same way: the in-band power of each loop's own control
//! spectrum (the raw channel spectrum, not the estimate) against the
//! reference, per 4 s loop.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::{FrfPlant, MatrixStack, PlantModel, SimConfig, C64};
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig, RunMode};
use hertzforge_random::service::RandomService;
use hertzforge_random::LoopConfig;

fn table() -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    ctrl.range_max = 1000.0;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(ctrl);
    t.channels.push(drv);
    t
}

/// A second-order high-pass at `fc` Hz, Q 0.7, at `f` Hz.
fn high_pass(f: f64, fc: f64) -> C64 {
    let r = f / fc;
    C64::new(-r * r, 0.0) / C64::new(1.0 - r * r, r / 0.7)
}

/// What one run shows, per loop at full level.
struct Run {
    /// Seconds since full level began, at the end of each loop.
    t_s: Vec<f64>,
    /// The loop's own control spectrum's in-band power against the reference, dB.
    raw_db: Vec<f64>,
    /// The control estimate's (what the law and the record read), dB.
    est_db: Vec<f64>,
    /// The full-level loop after which the first held line was released.
    released_at: Option<usize>,
    /// Lines held after the identification, and released by the end.
    held: usize,
    released: usize,
}

/// Run `cfg` against `plant` on `lc` from the identification to the end of
/// its schedule, recording every loop at full level.
fn run(lc: LoopConfig, plant: FrfPlant, noise: f64, seed: u64, cfg: RandomTestConfig) -> Run {
    let backend = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .plant(PlantModel::Frf(plant))
        .noise_level(noise)
        .shared_clock(true)
        .seed(seed)
        .max_input_channels(1)
        .max_output_channels(1)
        .build();
    let mut s = RandomService::new(
        cfg,
        table(),
        lc,
        Box::new(backend),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-long-loops")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(3).expect("sysid");
    assert!(s.coherence_gate().expect("gate"), "the coherence gate held");
    let lc = s.loop_config().clone();
    let (lo, hi) = lc.band_bins();
    let held = s.untrusted_lines().len();
    let mut out = Run {
        t_s: Vec::new(),
        raw_db: Vec::new(),
        est_db: Vec::new(),
        released_at: None,
        held,
        released: 0,
    };
    let mut t = 0.0;
    loop {
        // The level the loop is measured at (a step to full level lands at the
        // end of a loop, after its measurement).
        let lvl = s.schedule_level_db();
        if !s.loop_tick().expect("tick") {
            assert!(s.trip().is_none(), "the run tripped: {:?}", s.trip());
            break;
        }
        if lvl.abs() > 1e-9 || s.schedule_level_db().abs() > 1e-9 {
            continue;
        }
        t += lc.segment_seconds();
        let rep = s.report_data();
        let est = rep.final_composite_psd.expect("an estimate").psd;
        let raw = s.last_loop_composite_psd().expect("a loop composite");
        let tgt = &rep.target_psd.psd;
        let db = |v: &[f64]| {
            let m: f64 = v[lo..hi].iter().sum();
            let r: f64 = tgt[lo..hi].iter().sum();
            10.0 * (m / r).log10()
        };
        out.t_s.push(t);
        out.raw_db.push(db(raw));
        out.est_db.push(db(&est));
        if out.released_at.is_none() && !s.trust_released_lines().is_empty() {
            out.released_at = Some(out.t_s.len());
        }
    }
    out.released = s.trust_released_lines().len();
    out
}

fn show(name: &str, r: &Run) {
    eprintln!("{name}: loop at full level (s) {:.0?}", r.t_s);
    eprintln!("{name}: true level (dB)   {:+.2?}", r.raw_db);
    eprintln!("{name}: estimate (dB)     {:+.2?}", r.est_db);
    eprintln!(
        "{name}: held {}, released {}, first release after full-level loop {:?}",
        r.held, r.released, r.released_at
    );
}

/// The true level's worst error over the loops from `from_s` on, the
/// spread of its 3-loop (12 s) means there (a level that drifts or swings
/// moves its 12 s mean, scatter does not), and the widest gap between the
/// estimate and the true level there.
fn judge(r: &Run, from_s: f64) -> (f64, f64, f64) {
    let idx: Vec<usize> = (0..r.t_s.len()).filter(|&i| r.t_s[i] > from_s).collect();
    let worst = idx.iter().map(|&i| r.raw_db[i].abs()).fold(0.0, f64::max);
    let gap = idx
        .iter()
        .map(|&i| (r.est_db[i] - r.raw_db[i]).abs())
        .fold(0.0, f64::max);
    let means: Vec<f64> = idx
        .windows(3)
        .map(|w| w.iter().map(|&i| r.raw_db[i]).sum::<f64>() / 3.0)
        .collect();
    let (mn, mx) = means
        .iter()
        .fold((f64::INFINITY, f64::NEG_INFINITY), |(a, b), &m| {
            (a.min(m), b.max(m))
        });
    (worst, mx - mn, gap)
}

/// A shaker-like plant on a 1 Hz grid at 2048 S/s with 4 averages a loop (4 s
/// loops, 8 DOF a loop, the default 120 DOF estimate): a mode at 110 Hz behind
/// a high-pass at 25 Hz, so the band's bottom lines (5 to 10 Hz) are 0.008 to
/// 0.03 of the peak gain and identify at coherence over 0.95. The operator's
/// Tikhonov inverse seeds those lines low, so the law corrects them over the
/// first minute at full level, at its per-loop clamp.
#[test]
fn the_level_holds_at_full_level_while_low_gain_lines_are_corrected() {
    let mut lc = LoopConfig::demo_default();
    lc.fs_hz = 2048.0;
    lc.nfft = 2048;
    lc.blocks_per_window = 4;
    lc.band_lo_hz = 5.0;
    lc.band_hi_hz = 500.0;
    let mut stack = MatrixStack::zeros(lc.nbins(), 1, 1);
    for k in 0..lc.nbins() {
        let f = k as f64 * lc.df();
        let q = f / 110.0;
        let mode = C64::new(1.0, 0.0) / C64::new(1.0 - q * q, q / 5.0);
        stack.set(k, 0, 0, high_pass(f, 25.0) * mode * 2.0);
    }
    let plant = FrfPlant::new(stack, lc.df());
    let mut bt = BreakpointTable::new("low band");
    bt.push(BreakpointRow::psd(5.0, 9.4e-4));
    bt.push(BreakpointRow::psd(40.0, 9.4e-4));
    bt.push(BreakpointRow::psd(500.0, 9.4e-6));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Auto,
        start_db: -6.0,
        table_db: vec![-6.0, 0.0],
        dwell_s: vec![10.0],
    };
    cfg.full_level_duration_s = 128.0;
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.divergence_loops = 1_000;
    cfg.alarm_db = (30.0, 30.0);
    cfg.abort_db = (40.0, 40.0);
    cfg.hinv.lambda = Some(0.01);
    assert_eq!(cfg.control_dof, 120.0, "the default estimate depth");
    let r = run(lc, plant, 2e-4, 0x0100_6100, cfg);
    show("low-gain lines", &r);
    let (worst, swing, gap) = judge(&r, 28.0);
    eprintln!(
        "low-gain lines: from 28 s at full level, worst {worst:.2} dB, 12 s means span \
         {swing:.2} dB, estimate off the true level by up to {gap:.2} dB"
    );
    assert!(
        r.t_s.last().copied().unwrap_or(0.0) >= 120.0,
        "too short a full level: {:?}",
        r.t_s.last()
    );
    assert!(worst < 1.0, "the true level strays {worst:.2} dB");
    assert!(swing < 1.0, "the true level drifts or swings {swing:.2} dB");
    assert!(
        gap < 1.0,
        "the estimate reads {gap:.2} dB off the true level"
    );
}

/// The release case, on the trust-release plant (the demo plant behind a
/// high-pass at 300 Hz, white response noise 0.15 g) at 2048 S/s, 1 Hz lines
/// and 4 averages a loop (4 s loops): the band's bottom lines identify at
/// -20 dB near the noise floor and are held, and are released at full level,
/// where they move to their new inverse.
#[test]
fn the_level_holds_when_held_lines_are_released_with_long_loops() {
    let mut lc = LoopConfig::demo_default();
    lc.fs_hz = 2048.0;
    lc.nfft = 2048;
    lc.blocks_per_window = 4;
    let base = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
        .feedthrough(0.35)
        .plant
        .analytic_frf(lc.nbins(), lc.df(), lc.fs_hz);
    let mut stack = MatrixStack::zeros(lc.nbins(), 1, 1);
    for k in 0..lc.nbins() {
        let f = k as f64 * lc.df();
        stack.set(k, 0, 0, base.get(k, 0, 0) * high_pass(f, 300.0));
    }
    let plant = FrfPlant::new(stack, lc.df());
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, 0.01));
    bt.push(BreakpointRow::psd(1000.0, 0.01));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Auto,
        start_db: -6.0,
        table_db: vec![-6.0, 0.0],
        dwell_s: vec![10.0],
    };
    cfg.pretest_reference_db = Some(-20.0);
    cfg.full_level_duration_s = 128.0;
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.divergence_loops = 1_000;
    cfg.alarm_db = (30.0, 30.0);
    cfg.abort_db = (40.0, 40.0);
    let r = run(lc, plant, 0.15, 0x7E_1EA5, cfg);
    show("release", &r);
    let (worst, swing, gap) = judge(&r, 28.0);
    eprintln!(
        "release: from 28 s at full level, worst {worst:.2} dB, 12 s means span \
         {swing:.2} dB, estimate off the true level by up to {gap:.2} dB"
    );
    assert!(r.released > 0, "no line was released");
    assert!(
        r.t_s.last().copied().unwrap_or(0.0) >= 120.0,
        "too short a full level"
    );
    assert!(worst < 1.0, "the true level strays {worst:.2} dB");
    assert!(swing < 1.0, "the true level drifts or swings {swing:.2} dB");
    assert!(
        gap < 1.0,
        "the estimate reads {gap:.2} dB off the true level"
    );
}

/// Short loops: on the demo plant at 8192 S/s with 1025 lines (4 averages a
/// loop is a 1 s loop) at steady full level with the default envelope (alarm
/// 3 dB, abort 6 dB), at 4 and at 12 averages a loop, the envelope does not
/// alarm, the true level holds, and the shape holds: few lines of the plant's
/// own response to each loop's drive stray over 1.5 dB. With the estimate
/// lagging the law's steps the level held here, but at 4 averages a loop
/// about 20 of the 496 lines strayed every loop as the per-line trim rang.
#[test]
fn short_loops_hold_the_level_and_keep_the_envelope_quiet() {
    for blocks in [4usize, 12] {
        let mut lc = LoopConfig::demo_default();
        lc.nfft = 2048;
        lc.band_lo_hz = 20.0;
        lc.band_hi_hz = 2000.0;
        lc.blocks_per_window = blocks;
        let plant = SimConfig::new()
            .sample_rate_hz(lc.fs_hz)
            .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
            .feedthrough(0.35)
            .plant
            .analytic_frf(lc.nbins(), lc.df(), lc.fs_hz);
        let plant = FrfPlant::new(plant, lc.df());
        let h2: Vec<f64> = plant.stack.data().iter().map(|h| h.norm_sqr()).collect();
        let mut bt = BreakpointTable::new("flat");
        bt.push(BreakpointRow::psd(20.0, 0.01));
        bt.push(BreakpointRow::psd(2000.0, 0.01));
        let mut cfg = RandomTestConfig::siso(bt, 1);
        cfg.schedule = LevelSchedule {
            mode: RunMode::Auto,
            start_db: -6.0,
            table_db: vec![-6.0, 0.0],
            dwell_s: vec![3.0],
        };
        cfg.full_level_duration_s = 60.0;
        cfg.max_lines_out = 1_000;
        let backend = SimConfig::new()
            .sample_rate_hz(lc.fs_hz)
            .plant(PlantModel::Frf(plant))
            .noise_level(1e-3)
            .shared_clock(true)
            .seed(0x5_7EAD)
            .max_input_channels(1)
            .max_output_channels(1)
            .build();
        let mut s = RandomService::new(
            cfg,
            table(),
            lc,
            Box::new(backend),
            hertzforge_module_abi::StationClass::HertzforgeSim,
            Some(std::env::temp_dir().join("hertzforge-long-loops")),
        )
        .expect("service builds");
        s.set_review_after_sysid(false);
        s.assess_feasibility().expect("feasibility");
        s.arm().expect("arm");
        s.run_sysid(3).expect("sysid");
        assert!(s.coherence_gate().expect("gate"));
        let lc = s.loop_config().clone();
        let (lo, hi) = lc.band_bins();
        let (mut t, mut alarms, mut raw_db) = (0.0, Vec::new(), Vec::new());
        let (mut est_off, mut true_off) = (Vec::new(), Vec::new());
        loop {
            let lvl = s.schedule_level_db();
            if !s.loop_tick().expect("tick") {
                assert!(
                    s.trip().is_none(),
                    "{blocks} blocks: tripped {:?}",
                    s.trip()
                );
                break;
            }
            if lvl.abs() > 1e-9 || s.schedule_level_db().abs() > 1e-9 {
                continue;
            }
            t += lc.segment_seconds();
            if t <= 15.0 {
                continue;
            }
            let rep = s.report_data();
            let raw = &rep.final_per_channel_psds[0].psd;
            let tgt = &rep.target_psd.psd;
            let m: f64 = raw[lo..hi].iter().sum();
            let r: f64 = tgt[lo..hi].iter().sum();
            raw_db.push(10.0 * (m / r).log10());
            alarms.push(rep.final_alarm_lines);
            // The estimate's lines more than 1.5 dB off the reference: the
            // scatter the envelope judges, on a scale fine enough to see it.
            let est = rep.final_composite_psd.expect("an estimate").psd;
            let off = (lo..hi)
                .filter(|&k| (10.0 * (est[k] / tgt[k]).log10()).abs() > 1.5)
                .count();
            est_off.push(off);
            // The plant's own response to the drive this loop ran on.
            let drive = s.last_drive_psd().expect("a drive");
            let off = (lo..hi)
                .filter(|&k| (10.0 * (drive[k] * h2[k] / tgt[k]).log10()).abs() > 1.5)
                .count();
            true_off.push(off);
        }
        let mean = |v: &[usize]| v.iter().sum::<usize>() as f64 / v.len() as f64;
        let max = |v: &[usize]| v.iter().copied().max().unwrap_or(0);
        let worst = raw_db.iter().map(|d| d.abs()).fold(0.0, f64::max);
        eprintln!(
            "short loops, {blocks} blocks ({} loops judged, {} lines): alarm lines per loop \
             mean {:.1} max {}; lines over 1.5 dB off per loop, estimate mean {:.1} max {}, \
             true mean {:.1} max {}; true level worst {worst:.2} dB",
            alarms.len(),
            hi - lo,
            mean(&alarms),
            max(&alarms),
            mean(&est_off),
            max(&est_off),
            mean(&true_off),
            max(&true_off),
        );
        assert!(
            worst < 1.0,
            "{blocks} blocks: true level strays {worst:.2} dB"
        );
        assert_eq!(max(&alarms), 0, "{blocks} blocks: the envelope alarmed");
        // The shape holds too: few lines of the plant's own response stray.
        assert!(
            mean(&true_off) < 5.0,
            "{blocks} blocks: {:.1} lines of the response over 1.5 dB off a loop",
            mean(&true_off)
        );
        assert!(
            mean(&est_off) < 0.05 * (hi - lo) as f64,
            "{blocks} blocks: the estimate scatters: {:.1} lines over 1.5 dB off a loop",
            mean(&est_off)
        );
    }
}

/// Lines the drive cannot bring down read what the article does, not what the law asked for.
/// The identification drives a flat spectrum, so every line identifies coherent; in the run the
/// lines from 600 to 800 Hz have a reference under the response's own floor, as an article's
/// distortion puts one under a shaker. The law cuts their drive every loop and the response
/// stays. Carried to each cut by the identification's coherence, the estimate read them falling
/// too and counted them in tolerance.
#[test]
fn lines_the_drive_cannot_bring_down_are_read_as_they_are() {
    let mut lc = LoopConfig::demo_default();
    lc.fs_hz = 2048.0;
    lc.nfft = 2048;
    lc.blocks_per_window = 4;
    let mut stack = MatrixStack::zeros(lc.nbins(), 1, 1);
    for k in 0..lc.nbins() {
        stack.set(k, 0, 0, high_pass(k as f64 * lc.df(), 10.0) * 5.0);
    }
    // White, 0.15 g RMS: 2.2e-5 g^2/Hz, 3.4 dB over the reference in the middle band.
    let plant = FrfPlant::new(stack, lc.df());
    let mut bt = BreakpointTable::new("a band under the floor");
    for (f, v) in [
        (20.0, 0.01),
        (590.0, 0.01),
        (600.0, 1e-5),
        (800.0, 1e-5),
        (810.0, 0.01),
    ] {
        bt.push(BreakpointRow::psd(f, v));
    }
    bt.push(BreakpointRow::psd(1000.0, 0.01));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Auto,
        start_db: 0.0,
        table_db: vec![0.0],
        dwell_s: vec![],
    };
    cfg.full_level_duration_s = 160.0;
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.divergence_loops = 1_000;
    cfg.alarm_db = (30.0, 30.0);
    cfg.abort_db = (40.0, 40.0);
    let backend = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .plant(PlantModel::Frf(plant))
        .noise_level(0.15)
        .shared_clock(true)
        .seed(0xC0_4E2E)
        .max_input_channels(1)
        .max_output_channels(1)
        .build();
    let mut s = RandomService::new(
        cfg,
        table(),
        lc,
        Box::new(backend),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-long-loops")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(3).expect("sysid");
    assert!(s.coherence_gate().expect("gate"));
    let df = s.loop_config().df();
    let band = (605.0 / df) as usize..(795.0 / df) as usize;
    let coherent = s.coherence_curve()[band.clone()].iter().sum::<f64>() / band.len() as f64;
    assert!(coherent > 0.9, "they identify coherent: {coherent:.2}");
    let (mut t, mut est, mut loops) = (0.0, vec![0.0; band.len()], 0u32);
    let mut raw = vec![0.0; band.len()];
    while s.loop_tick().expect("tick") {
        t += s.loop_config().segment_seconds();
        if t <= 60.0 {
            continue;
        }
        loops += 1;
        let rep = s.report_data();
        let e = rep.final_composite_psd.expect("an estimate").psd;
        let r = s.last_loop_composite_psd().expect("a loop composite");
        for (i, k) in band.clone().enumerate() {
            est[i] += e[k];
            raw[i] += r[k];
        }
    }
    assert!(s.trip().is_none(), "tripped: {:?}", s.trip());
    assert!(loops >= 20, "{loops} loops judged");
    let over = |v: &[f64]| {
        v.iter()
            .filter(|&&p| 10.0 * (p / f64::from(loops) / 1e-5).log10() > 3.0)
            .count()
    };
    let off = 10.0 * (est.iter().sum::<f64>() / raw.iter().sum::<f64>()).log10();
    eprintln!(
        "under the floor: identified coherence {coherent:.2}, estimate {off:+.2} dB off the \
         loops' own mean, lines over 3 dB {} of the {} there are",
        over(&est),
        over(&raw)
    );
    assert!(off.abs() < 0.3, "the estimate reads {off:+.2} dB off");
}
