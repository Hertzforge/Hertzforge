//! The first loops after engage hold the bottom of the band on target where the
//! plant gain rolls off and the identification's coherence is poor.
//!
//! An electrodynamic shaker's acceleration gain falls toward the bottom of its
//! band, and its response SNR at identification level falls with it. The run
//! starts from `target / |H|^2` shaped from the identification, and lines the
//! trust gate holds keep that start. The plant here is the two-mode demo plant
//! behind a second-order high-pass at 120 Hz: the band's six lowest lines are
//! 0.06 to 0.2 of the peak gain, above the 0.05 trust gain floor, and response
//! noise leaves them at coherence about 0.1 to 0.85 at identification level (the
//! lowest under the 0.5 trust coherence floor, so the gate holds it). The run
//! engages at full level with no soft start, so the first judged loops show the
//! starting drive.
//!
//! The first judged loop reads the low edge about 1.3 dB low even on a plant
//! with no noise and no rolloff (the demo plant alone: -1.5 dB on loop 1, -0.9
//! on loop 2, within 0.3 dB after), a start transient of the measurement that
//! does not depend on the seed. So the first loop is held to 2 dB and the next
//! three to 1 dB. A seed from a Tikhonov inverse and the `Gyy/Gxx` gain read
//! -5.5, -4.7, -3.9 and -4.1 dB here.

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

fn flat_profile() -> BreakpointTable {
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, 0.01));
    bt.push(BreakpointRow::psd(2000.0, 0.01));
    bt
}

/// The demo plant's FRF on the loop grid times a second-order high-pass
/// (corner `fc` Hz, Q 0.7): the rolloff of a shaker's acceleration gain.
fn rolled_off_plant(lc: &LoopConfig, fc: f64) -> FrfPlant {
    let base = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
        .feedthrough(0.35)
        .plant
        .analytic_frf(lc.nbins(), lc.df(), lc.fs_hz);
    let mut stack = MatrixStack::zeros(lc.nbins(), 1, 1);
    for k in 0..lc.nbins() {
        let r = k as f64 * lc.df() / fc;
        let hp = C64::new(-r * r, 0.0) / C64::new(1.0 - r * r, r / 0.7);
        stack.set(k, 0, 0, base.get(k, 0, 0) * hp);
    }
    FrfPlant::new(stack, lc.df())
}

/// Per loop, the mean error (dB) of the control PSD against the target over the
/// band's first `edge` lines, for the first `loops` loops after engage.
fn low_edge_errors(edge: usize, loops: usize) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    rolled_off_errors(120.0, 0.1, edge, loops)
}

/// [`low_edge_errors`] on the demo plant behind a high-pass at `fc` Hz, with
/// response noise `noise` (g rms per sample).
fn rolled_off_errors(
    fc: f64,
    noise: f64,
    edge: usize,
    loops: usize,
) -> (Vec<f64>, Vec<f64>, Vec<f64>) {
    let lc = LoopConfig::demo_default();
    let plant = rolled_off_plant(&lc, fc);
    let exact: Vec<f64> = plant.stack.data().iter().map(|h| h.norm_sqr()).collect();
    let backend = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .plant(PlantModel::Frf(plant))
        .noise_level(noise)
        .shared_clock(true)
        .seed(0x10_ED_6E)
        .max_input_channels(1)
        .max_output_channels(1)
        .build();
    let mut cfg = RandomTestConfig::siso(flat_profile(), 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Manual,
        start_db: 0.0,
        table_db: vec![0.0],
        dwell_s: vec![3.0],
    };
    cfg.soft_start_db = 0.0;
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.divergence_loops = 1_000;
    cfg.alarm_db = (30.0, 30.0);
    cfg.abort_db = (40.0, 40.0);
    let mut s = RandomService::new(
        cfg,
        table(),
        lc.clone(),
        Box::new(backend),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-low-edge-start")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(3).expect("sysid");
    assert!(s.coherence_gate().expect("gate"));
    let (lo, hi) = lc.band_bins();
    let peak = exact[lo..hi].iter().copied().fold(0.0f64, f64::max);
    let gain: Vec<f64> = (lo..lo + edge).map(|k| (exact[k] / peak).sqrt()).collect();
    let coh: Vec<f64> = (lo..lo + edge).map(|k| s.coherence_curve()[k]).collect();
    let mut errs = Vec::new();
    for _ in 0..loops {
        assert!(
            s.loop_tick().expect("tick"),
            "the run stopped: {:?}",
            s.trip()
        );
        let rep = s.report_data();
        let comp = rep.final_composite_psd.expect("a measurement");
        let tgt = &rep.target_psd;
        let mean_db = |r: std::ops::Range<usize>| {
            let n = r.len() as f64;
            r.map(|k| 10.0 * (comp.psd[k] / tgt.psd[k]).log10())
                .sum::<f64>()
                / n
        };
        errs.push(mean_db(lo..lo + edge));
    }
    (errs, gain, coh)
}

#[test]
fn the_first_loops_hold_the_rolled_off_low_edge_on_target() {
    let (errs, gain, coh) = low_edge_errors(6, 4);
    eprintln!("low-edge |H|/Hmax {gain:.3?}");
    eprintln!("low-edge identification coherence {coh:.2?}");
    eprintln!("low-edge mean error by loop (dB) {errs:+.2?}");
    assert!(
        gain.iter().all(|&g| (0.05..0.3).contains(&g)),
        "the low edge is not rolled off as the test means: {gain:.3?}"
    );
    assert!(errs[0].abs() < 2.0, "loop 1: low edge {:+.2} dB", errs[0]);
    for (i, e) in errs.iter().enumerate().skip(1) {
        assert!(e.abs() < 1.0, "loop {}: low edge {e:+.2} dB", i + 1);
    }
}

/// A low edge whose gain is under 0.05 of the peak but which identifies
/// coherently is corrected like any other line.
///
/// The demo plant behind a high-pass at 250 Hz puts the band's lowest lines at
/// about 0.01 to 0.05 of the peak gain. With little response noise they
/// identify at coherence near 1, so the trust gate has no reason to hold them.
/// The gate held every line under 0.05 of the peak at its starting drive, and
/// that drive was seeded as if the line's gain were 0.05 of the peak, so these
/// lines started and stayed several dB low.
#[test]
fn a_coherent_low_gain_edge_is_corrected() {
    let edge = 5;
    let (errs, gain, coh) = rolled_off_errors(250.0, 2e-4, edge, 8);
    eprintln!("low-gain edge |H|/Hmax {gain:.4?}");
    eprintln!("low-gain edge identification coherence {coh:.3?}");
    eprintln!("low-gain edge mean error by loop (dB) {errs:+.2?}");
    assert!(
        gain.iter().all(|&g| g < 0.05),
        "the low edge is not under 0.05 of the peak gain: {gain:.4?}"
    );
    assert!(
        coh.iter().all(|&c| c > 0.9),
        "the low edge does not identify coherently: {coh:.3?}"
    );
    for (i, e) in errs.iter().enumerate().skip(3) {
        assert!(e.abs() < 1.0, "loop {}: low-gain edge {e:+.2} dB", i + 1);
    }
}
