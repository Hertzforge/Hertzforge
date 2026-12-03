//! The identification's plant gain is not biased by response noise.
//!
//! The control law seeds the drive from `target / |H|^2`, with `|H|^2` from the
//! system identification. Estimated as `Gyy/Gxx`, response noise reads it high
//! by 1/coherence: about +2 dB at coherence 0.6, so the drive starts that much
//! low wherever the response SNR is poor. That is the bottom of the band on an
//! electrodynamic shaker. The H1 estimate `|Gxy|^2/Gxx^2` is not biased by it.
//! These tests drive the simulator with additive response noise sized so some
//! of the band's lines identify at coherence 0.45 to 0.75, and hold the gain the
//! law receives to the plant's exact FRF.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::SimConfig;
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig};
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

/// Identify the two-mode demo plant with response noise `sigma` (g rms per
/// sample). Returns the law's `|H|^2`, the coherence and the plant's exact
/// `|H|^2` on the line grid, and the band.
fn identify(sigma: f64) -> (Vec<f64>, Vec<f64>, Vec<f64>, (usize, usize)) {
    let lc = LoopConfig::demo_default();
    let sim = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
        .noise_level(sigma)
        .feedthrough(0.35)
        .shared_clock(true)
        .seed(0x1D_E5_7A)
        .max_input_channels(1)
        .max_output_channels(1);
    let exact: Vec<f64> = {
        let stack = sim.plant.analytic_frf(lc.nbins(), lc.df(), lc.fs_hz);
        (0..lc.nbins())
            .map(|k| stack.get(k, 0, 0).norm_sqr())
            .collect()
    };
    let mut cfg = RandomTestConfig::siso(flat_profile(), 1);
    cfg.schedule = LevelSchedule::manual_default();
    cfg.drive_ceiling_vrms = 1_000.0;
    let mut s = RandomService::new(
        cfg,
        table(),
        lc.clone(),
        Box::new(sim.build()),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-identification-noise")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(3).expect("sysid");
    (
        s.frf_mag2().to_vec(),
        s.coherence_curve().to_vec(),
        exact,
        lc.band_bins(),
    )
}

/// The mean error, dB, of the identified `|H|^2` against the exact one over the
/// band's lines whose coherence is in `coh`, and how many there were.
fn mean_err_db(
    (h2, coh, exact, (lo, hi)): &(Vec<f64>, Vec<f64>, Vec<f64>, (usize, usize)),
    coh_range: std::ops::RangeInclusive<f64>,
) -> (f64, usize) {
    let errs: Vec<f64> = (*lo..*hi)
        .filter(|&k| coh_range.contains(&coh[k]))
        .map(|k| 10.0 * (h2[k] / exact[k]).log10())
        .collect();
    let n = errs.len();
    (errs.iter().sum::<f64>() / n.max(1) as f64, n)
}

#[test]
fn a_clean_identification_matches_the_plant() {
    let id = identify(2e-4);
    let (err, n) = mean_err_db(&id, 0.0..=1.0);
    eprintln!("clean: {n} lines, |H|^2 {err:+.2} dB");
    assert!(n > 20, "{n} lines in band");
    assert!(err.abs() < 0.3, "clean |H|^2 off by {err:+.2} dB");
}

#[test]
fn response_noise_does_not_bias_the_plant_gain_the_law_receives() {
    // 0.3 g rms of response noise against the identification's drive brings
    // about a third of the band's lines to coherence 0.45 to 0.75.
    let id = identify(0.3);
    let (err, n) = mean_err_db(&id, 0.45..=0.75);
    eprintln!("noisy: {n} lines at coherence 0.45 to 0.75, |H|^2 {err:+.2} dB");
    assert!(n >= 10, "only {n} lines at coherence 0.45 to 0.75");
    assert!(err.abs() < 0.5, "noisy |H|^2 off the plant by {err:+.2} dB");
}
