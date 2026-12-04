//! The referenced identification's level search: where its first drive starts
//! and what each of its steps reads.
//!
//! Two bench findings on a real NI station:
//!
//! - The first probe was the operator's start drive, unbounded by anything the
//!   article had said yet. At the default 0.01 V it put 1.09 g rms on a profile
//!   whose full level is 0.147 g rms; a 0.2 V start, held to the 0.05 V drive
//!   ceiling, put 4.28 g rms on a 0.445 g rms profile. The search now starts
//!   40 dB under the start drive and steps up on the gain each step measured,
//!   so no step's response passes the identification target by more than the
//!   level tolerance and noise.
//! - Each step was measured on the segment that drove it, while the station's
//!   pipeline still carried the previous drive: on short frames the readings
//!   trailed the drive by a step and the search settled 20 dB low. Each step
//!   now waits out the pipeline before it is read.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig};
use hertzforge_random::service::engine::BlockObserver;
use hertzforge_random::service::report::{EventKind, RunState};
use hertzforge_random::service::RandomService;
use hertzforge_random::LoopConfig;
use std::sync::{Arc, Mutex};

/// The demo Sim plant (two in-band modes), one input, one output, with a
/// transport delay of `delay` frames.
fn backend(cfg: &LoopConfig, delay: usize) -> Box<dyn hertzforge_hal::Backend> {
    Box::new(
        hertzforge_hal_sim::SimConfig::new()
            .sample_rate_hz(cfg.fs_hz)
            .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
            .noise_level(2e-4)
            .feedthrough(0.35)
            .transport_delay_samples(delay)
            .shared_clock(true)
            .seed(0x5A5A_1234)
            .max_input_channels(1)
            .max_output_channels(1)
            .build(),
    )
}

fn table() -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    ctrl.range_max = 100.0;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    t.channels.push(ctrl);
    t.channels.push(drv);
    t
}

fn flat(level: f64) -> BreakpointTable {
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, level));
    bt.push(BreakpointRow::psd(2000.0, level));
    bt
}

fn armed(cfg: RandomTestConfig, lc: LoopConfig, delay: usize) -> RandomService {
    let b = backend(&lc, delay);
    let mut s = RandomService::new(
        cfg,
        table(),
        lc,
        b,
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-sysid-level-search")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    assert_eq!(s.state(), RunState::SysId);
    s
}

/// Every control sample the engine acquired, through the per-tick display tap.
fn tap(s: &mut RandomService) -> Arc<Mutex<Vec<f64>>> {
    let seen: Arc<Mutex<Vec<f64>>> = Arc::new(Mutex::new(Vec::new()));
    let sink = seen.clone();
    let obs: BlockObserver = Arc::new(move |input: &[f32], n: usize| {
        let mut v = sink.lock().unwrap();
        let ch = input.len().checked_div(n).unwrap_or(1).max(1);
        v.extend((0..n).map(|f| f64::from(input[f * ch])));
    });
    s.set_block_observer(Some(obs));
    seen
}

/// The in-band rms of `samples` on the loop's grid (estimated here from the
/// acquired samples, not by the controller).
fn inband_rms(samples: &[f64], lc: &LoopConfig) -> f64 {
    let (_f, psd) = hertzforge_dsp::spectrum::psd_welch(samples, lc.fs_hz, lc.nfft, lc.overlap);
    let (lo, hi) = lc.band_bins();
    (psd[lo..hi].iter().sum::<f64>() * lc.df()).sqrt()
}

fn notes(s: &RandomService) -> Vec<String> {
    s.log()
        .events()
        .iter()
        .filter_map(|e| match &e.kind {
            EventKind::Note { text } => Some(text.clone()),
            _ => None,
        })
        .collect()
}

#[test]
fn no_identification_step_overshoots_its_target_on_a_high_gain_plant() {
    // A profile far under what the start drive puts on this plant: the start
    // drive (0.2 V, held to the 0.05 V ceiling as on the bench) would drive the
    // control well past the profile's FULL level, let alone its -20 dB target.
    let lc = LoopConfig::demo_default();
    let mut cfg = RandomTestConfig::siso(flat(1.0e-6), 1);
    cfg.schedule = LevelSchedule::manual_default();
    cfg.drive_ceiling_vrms = 0.05;
    cfg.pretest_reference_db = Some(-20.0);
    cfg.pretest_start_vrms = Some(0.2);
    let segments = 3;
    let mut s = armed(cfg, lc.clone(), 0);
    let seen = tap(&mut s);
    let full = s.full_target_grms();
    let target = full * 0.1;
    s.run_sysid(segments).expect("sysid");
    assert_eq!(s.state(), RunState::CoherenceGate);

    // Everything acquired before the identification record is the level
    // search. Judge it a window at a time, measured from the samples.
    let all = seen.lock().unwrap().clone();
    let w = lc.window_len();
    let search = &all[..all.len().saturating_sub(segments * w)];
    assert!(search.len() >= w, "{} frames of search", search.len());
    let margin_db = hertzforge_random::service::config::PRETEST_LEVEL_TOLERANCE_DB + 2.0;
    let mut worst = f64::NEG_INFINITY;
    for chunk in search.chunks_exact(w) {
        let db = 20.0 * (inband_rms(chunk, &lc) / target).log10();
        worst = worst.max(db);
    }
    println!("full {full:.5} target {target:.5}; worst search window {worst:+.1} dB");
    assert!(
        worst <= margin_db,
        "a level step drove the control {worst:+.1} dB over the identification target \
         ({:+.1} dB against the full level)",
        worst - 20.0
    );
    // And the steps the controller measured agree.
    for (v, reached) in s.identification_level_steps() {
        let db = 20.0 * (reached / target).log10();
        assert!(db <= margin_db, "step at {v} V read {db:+.1} dB");
    }
    // The start drive was over the ceiling: the log says so and to what.
    let ns = notes(&s);
    assert!(
        ns.iter()
            .any(|n| n.contains("start drive") && n.contains("200 mV") && n.contains("50.0 mV")),
        "the clamp of the start drive is logged: {ns:#?}"
    );
}

#[test]
fn level_steps_read_their_own_drive_through_a_pipeline_longer_than_a_window() {
    // Short frames (256 points, four blocks: a 1024-frame window, an eighth of
    // a second) against a pipeline three windows long. The delay is the
    // plant's own and the station declares none of it.
    let mut lc = LoopConfig::demo_default();
    lc.nfft = 256;
    lc.blocks_per_window = 4;
    let delay = 3_000;
    assert!(delay > lc.window_len());
    let mut cfg = RandomTestConfig::siso(flat(1.0e-4), 1);
    cfg.schedule = LevelSchedule::manual_default();
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.pretest_max_vrms = Some(5.0);
    cfg.pretest_reference_db = Some(-20.0);
    cfg.pretest_start_vrms = Some(0.01);
    let segments = 8;
    let mut s = armed(cfg, lc.clone(), delay);
    let seen = tap(&mut s);
    let target = s.full_target_grms() * 0.1;
    s.run_sysid(segments).expect("sysid");
    assert_eq!(s.state(), RunState::CoherenceGate);

    // Each step's reading is its own drive's response: above the noise, the
    // gain it implies is the same at every step.
    let steps = s.identification_level_steps().to_vec();
    println!("steps (V, rms): {steps:?}");
    let &(v_last, r_last) = steps.last().expect("steps");
    let g_last = r_last / v_last;
    for &(v, r) in &steps {
        if r < target * 0.1 {
            continue; // in the noise
        }
        let db = 20.0 * ((r / v) / g_last).log10();
        assert!(
            db.abs() <= 1.5,
            "the step at {v} V read {r} rms, a gain {db:+.1} dB off the last step's"
        );
    }
    // It settled on the target, measured from the samples the record holds
    // (skipping its first window and the pipeline).
    let all = seen.lock().unwrap().clone();
    let w = lc.window_len();
    let tail = (segments - 1) * w - delay;
    let measured = inband_rms(&all[all.len() - tail..], &lc);
    let err_db = 20.0 * (measured / target).log10();
    println!("target {target:.5} measured {measured:.5} ({err_db:+.2} dB)");
    assert!(
        err_db.abs() <= 1.5,
        "the identification response is {err_db:+.2} dB from its target"
    );
}

#[test]
fn a_response_the_drive_cannot_explain_is_judged_on_its_total() {
    // A transport delay over a second is past the identification's lag search,
    // so a step's record cannot be aligned and its coherence reads near 0 at
    // every drive: the response the drive does not explain grows with the
    // drive. Judged on the coherence alone, the search would read every step
    // short and step the drive up 20 dB at a time to the ceiling. It judges the
    // total instead once that part grows, so no step overshoots the target by
    // more than it did when every step was judged on the total.
    let lc = LoopConfig::demo_default();
    let delay = (1.5 * lc.fs_hz) as usize;
    let mut cfg = RandomTestConfig::siso(flat(1.0e-4), 1);
    cfg.schedule = LevelSchedule::manual_default();
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.pretest_max_vrms = Some(50.0);
    cfg.pretest_reference_db = Some(-20.0);
    cfg.pretest_start_vrms = Some(0.5);
    let mut s = armed(cfg, lc.clone(), delay);
    let target = s.full_target_grms() * 0.1;
    let _ = s.run_sysid(3);
    let readings = s.identification_level_readings().to_vec();
    for r in &readings {
        println!(
            "drive {:.4e} V: total {:+.1} dB, correlated {:+.1} dB",
            r.drive_vrms,
            20.0 * (r.total_rms / target).log10(),
            20.0 * (r.correlated_rms / target).log10()
        );
    }
    let worst = readings
        .iter()
        .map(|r| 20.0 * (r.total_rms / target).log10())
        .fold(f64::NEG_INFINITY, f64::max);
    let margin_db = hertzforge_random::service::config::PRETEST_LEVEL_TOLERANCE_DB + 2.0;
    assert!(
        worst <= margin_db,
        "a step drove the control {worst:+.1} dB over the identification target"
    );
    assert!(
        notes(&s)
            .iter()
            .any(|n| n.contains("the response the drive does not explain grew with the drive")),
        "the switch to the total is logged"
    );
}
