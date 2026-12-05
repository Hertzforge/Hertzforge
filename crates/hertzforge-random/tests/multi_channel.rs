//! Several inputs on one drive, against a simulated plant whose inputs read the
//! same structure at different gains:
//!
//! - the identification's composite transfer function follows the rule the loop
//!   composites the control PSDs with (weights and mode), so the first drive puts
//!   the composite on its target;
//! - a response limit on a channel other than the control holds THAT channel at
//!   its ceiling, through its own transfer function from the drive, and the log
//!   says when it binds;
//! - lines a limit holds down are judged against the limit-lowered target, so a
//!   limit deeper than the abort band does not abort its own run.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::{ModalPlant, Mode, PlantModel, SimConfig};
use hertzforge_random::service::config::{
    ControlChannel, LevelSchedule, LimitKind, LimitProfile, RandomTestConfig,
};
use hertzforge_random::service::report::{EventKind, RunState};
use hertzforge_random::service::RandomService;
use hertzforge_random::{CompositeMode, LoopConfig};

/// The demo plant's two modes and feedthrough, read by input `i` at `gains[i]`
/// times the first input's amplitude, each input with its own noise.
fn backend(gains: &[f64], cfg: &LoopConfig) -> Box<dyn hertzforge_hal::Backend> {
    let n = gains.len();
    let modes = [(200.0, 2.5), (550.0, 2.5)]
        .iter()
        .map(|&(f, q)| Mode::new(f, q, vec![1.0], gains.to_vec()))
        .collect();
    let mut plant = ModalPlant::new(n, 1, modes);
    plant.feedthrough = 0.0;
    plant.residual = gains.iter().map(|g| 0.35 * g).collect();
    Box::new(
        SimConfig::new()
            .sample_rate_hz(cfg.fs_hz)
            .plant(PlantModel::Modal(plant))
            .noise_level(2e-4)
            .shared_clock(true)
            .seed(0x5A5A_1234)
            .max_input_channels(n as u32)
            .max_output_channels(1)
            .build(),
    )
}

/// Inputs 1..=n with the given roles (accel g), then the drive.
fn table(roles: &[ChannelRole]) -> ChannelTable {
    let mut t = ChannelTable::new();
    for (i, &role) in roles.iter().enumerate() {
        let mut c = Channel::new(i as u32 + 1);
        c.role = role;
        c.units = Units::AccelG;
        c.range_max = 1000.0;
        c.abort.accel_g = Some(5000.0);
        t.channels.push(c);
    }
    let mut drv = Channel::new(roles.len() as u32 + 1);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(drv);
    t
}

fn flat_profile(level: f64) -> BreakpointTable {
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, level));
    bt.push(BreakpointRow::psd(2000.0, level));
    bt
}

/// A run at a single level, 0 dB, engaged straight after the identification.
fn config(controls: &[(u32, f64)], mode: CompositeMode) -> RandomTestConfig {
    let mut cfg = RandomTestConfig::siso(flat_profile(1.0e-2), controls[0].0);
    cfg.control.channels = controls
        .iter()
        .map(|&(channel_index, weight)| ControlChannel {
            channel_index,
            weight,
        })
        .collect();
    cfg.control.mode = mode;
    cfg.schedule = LevelSchedule::manual_default();
    cfg.schedule.start_db = 0.0;
    cfg.schedule.table_db = vec![0.0];
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg
}

fn service(
    cfg: RandomTestConfig,
    roles: &[ChannelRole],
    gains: &[f64],
    tag: &str,
) -> RandomService {
    let loop_cfg = LoopConfig::demo_default();
    let mut svc = RandomService::new(
        cfg,
        table(roles),
        loop_cfg.clone(),
        backend(gains, &loop_cfg),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join(format!("hertzforge-multi-channel-{tag}"))),
    )
    .expect("service builds");
    svc.set_review_after_sysid(false);
    svc.set_soft_start_db(0.0);
    svc.assess_feasibility().expect("feasibility");
    svc.arm().expect("arm");
    svc.run_sysid(3).expect("sysid");
    assert!(svc.coherence_gate().expect("gate"), "a clean plant passes");
    svc
}

/// The median over the band of `a[k] / b[k]`.
fn median_ratio(a: &[f64], b: &[f64]) -> f64 {
    let (lo, hi) = LoopConfig::demo_default().band_bins();
    let mut r: Vec<f64> = (lo..hi)
        .filter(|&k| b[k] > 0.0)
        .map(|k| a[k] / b[k])
        .collect();
    r.sort_by(|x, y| x.partial_cmp(y).unwrap());
    r[r.len() / 2]
}

fn mean_db(psd: &[f64], target: &[f64], lo: usize, hi: usize) -> f64 {
    let m: f64 = psd[lo..hi].iter().sum::<f64>() / (hi - lo) as f64;
    let t: f64 = target[lo..hi].iter().sum::<f64>() / (hi - lo) as f64;
    10.0 * (m / t).log10()
}

/// One input's PSD over the last loop, from the loop's own samples.
fn input_psd(svc: &RandomService, slot: usize) -> Vec<f64> {
    let (samples, n_ch, fs) = svc.last_segment().expect("a loop ran");
    let x: Vec<f64> = samples
        .iter()
        .skip(slot)
        .step_by(n_ch)
        .map(|&v| f64::from(v))
        .collect();
    let lc = svc.loop_config();
    hertzforge_dsp::spectrum::psd_welch(&x, fs, lc.nfft, lc.overlap).1
}

const CONTROL_MONITOR: [ChannelRole; 2] = [ChannelRole::Control, ChannelRole::Monitor];
const TWO_CONTROLS: [ChannelRole; 2] = [ChannelRole::Control, ChannelRole::Control];

#[test]
fn the_identification_composite_follows_the_control_composite_rule() {
    // Input 2 reads the structure 6 dB over input 1 (|H_2|^2 = 4 |H_1|^2).
    let gains = [1.0, 2.0];
    let single = service(
        config(&[(1, 1.0)], CompositeMode::WeightedAvg),
        &CONTROL_MONITOR,
        &gains,
        "id-single",
    );
    let base = single.frf_mag2().to_vec();
    for (weights, mode, want) in [
        ([1.0, 0.0], CompositeMode::WeightedAvg, 1.0),
        ([1.0, 1.0], CompositeMode::WeightedAvg, 2.5),
        ([1.0, 1.0], CompositeMode::Min, 1.0),
        ([1.0, 1.0], CompositeMode::Max, 4.0),
    ] {
        let svc = service(
            config(&[(1, weights[0]), (2, weights[1])], mode),
            &TWO_CONTROLS,
            &gains,
            "id-two",
        );
        let ratio = median_ratio(svc.frf_mag2(), &base);
        println!("weights {weights:?} {mode:?}: |H_c|^2 / |H_1|^2 = {ratio:.3} (want {want})");
        assert!(
            (ratio / want - 1.0).abs() < 0.05,
            "weights {weights:?} {mode:?}: the identification's |H|^2 is {ratio:.3} times the \
             first control's, the composite rule gives {want}"
        );
    }
}

#[test]
fn the_first_drive_puts_a_two_control_composite_on_its_target() {
    let gains = [1.0, 2.0];
    let mut svc = service(
        config(&[(1, 1.0), (2, 0.0)], CompositeMode::WeightedAvg),
        &TWO_CONTROLS,
        &gains,
        "first-drive",
    );
    // Two settle loops, then the first loop judged: still the seeded drive.
    for _ in 0..3 {
        assert!(svc.loop_tick().expect("tick"), "the run keeps going");
    }
    let rep = svc.report_data();
    let comp = rep.final_composite_psd.expect("a composite");
    let (lo, hi) = svc.loop_config().band_bins();
    let off = mean_db(&comp.psd, &rep.target_psd.psd, lo, hi);
    println!("first drive: composite {off:+.2} dB against the target");
    assert!(
        off.abs() < 1.0,
        "the first drive put the composite {off:+.2} dB off its target"
    );
}

#[test]
fn a_limit_on_another_channel_holds_that_channel_at_its_ceiling() {
    // The monitor reads 6 dB over the control; its limit is under the level the
    // control's target would give it, over 300 to 450 Hz.
    let gains = [1.0, 2.0];
    let lc = LoopConfig::demo_default();
    let (lo, hi) = (lc.bin_of(300.0), lc.bin_of(450.0));
    let ceiling_value = 5.0e-3;
    let mut ceiling = vec![f64::INFINITY; lc.nbins()];
    for c in ceiling[lo..hi].iter_mut() {
        *c = ceiling_value;
    }
    let mut cfg = config(&[(1, 1.0)], CompositeMode::WeightedAvg);
    cfg.abort_db = (24.0, 24.0); // the notch is under test here, not the envelope
    cfg.limit_profiles = vec![LimitProfile {
        channel_index: 2,
        kind: LimitKind::Response,
        resp_ceiling: ceiling.clone(),
    }];
    let mut svc = service(cfg, &CONTROL_MONITOR, &gains, "limit-other");
    let mut acc = vec![0.0; lc.nbins()];
    let mut n = 0;
    for i in 0..30 {
        assert!(svc.loop_tick().expect("tick"), "the run keeps going");
        if i >= 15 {
            for (a, p) in acc.iter_mut().zip(input_psd(&svc, 1)) {
                *a += p;
            }
            n += 1;
        }
    }
    let monitor: Vec<f64> = acc.iter().map(|a| a / f64::from(n)).collect();
    let flat = vec![ceiling_value; lc.nbins()];
    let at = mean_db(&monitor, &flat, lo + 1, hi - 1);
    println!("monitor in the limited band: {at:+.2} dB against its ceiling");
    assert!(
        (-2.0..=1.0).contains(&at),
        "the limited monitor sits {at:+.2} dB from its ceiling"
    );
    let said = svc.log().events().iter().any(|e| {
        matches!(&e.kind, EventKind::Note { text } if text.starts_with("limit on channel 2 binds"))
    });
    assert!(said, "the log says the limit on channel 2 binds");
}

#[test]
fn a_limit_deeper_than_the_abort_band_does_not_abort_its_own_run() {
    // The monitor reads the control's own level; its limit asks for 9 dB under
    // the reference over 300 to 450 Hz, with the default 6 dB abort band.
    let gains = [1.0, 1.0];
    let lc = LoopConfig::demo_default();
    let (lo, hi) = (lc.bin_of(300.0), lc.bin_of(450.0));
    let ceiling_value = 1.0e-2 / 10f64.powf(0.9);
    let mut ceiling = vec![f64::INFINITY; lc.nbins()];
    for c in ceiling[lo..hi].iter_mut() {
        *c = ceiling_value;
    }
    let mut cfg = config(&[(1, 1.0)], CompositeMode::WeightedAvg);
    assert_eq!(cfg.abort_db, (6.0, 6.0));
    cfg.limit_profiles = vec![LimitProfile {
        channel_index: 2,
        kind: LimitKind::Response,
        resp_ceiling: ceiling,
    }];
    let mut svc = service(cfg, &CONTROL_MONITOR, &gains, "limit-deep");
    let mut acc = vec![0.0; lc.nbins()];
    let mut n = 0;
    for i in 0..30 {
        let more = svc.loop_tick().expect("tick");
        assert!(
            more,
            "the run ended at loop {i}: {:?}",
            svc.report_data().trip
        );
        if i >= 15 {
            for (a, p) in acc.iter_mut().zip(input_psd(&svc, 1)) {
                *a += p;
            }
            n += 1;
        }
    }
    assert_ne!(svc.state(), RunState::Aborted);
    let monitor: Vec<f64> = acc.iter().map(|a| a / f64::from(n)).collect();
    let flat = vec![ceiling_value; lc.nbins()];
    let at = mean_db(&monitor, &flat, lo + 1, hi - 1);
    println!("monitor in the limited band: {at:+.2} dB against its ceiling");
    assert!(
        (-2.0..=1.0).contains(&at),
        "the limited monitor sits {at:+.2} dB from its ceiling"
    );
}
