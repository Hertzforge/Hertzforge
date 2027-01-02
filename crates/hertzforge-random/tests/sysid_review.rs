//! What the identification predicts of the test, against what the run then does on
//! the simulated article: the drive, every channel's response, a limit that acts, a
//! drive ceiling that stops the run, a channel's own abort, a dead gauge and lines
//! with too little coherence to predict.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::{ModalPlant, Mode, PlantModel, SimConfig};
use hertzforge_random::service::config::{
    LevelSchedule, LimitKind, LimitProfile, RandomTestConfig,
};
use hertzforge_random::service::report::RunState;
use hertzforge_random::service::review::{Answer, ChannelPrediction, SysidReview};
use hertzforge_random::service::{RandomService, SysidPreview};
use hertzforge_random::LoopConfig;
use std::sync::{Arc, Mutex};

/// The two-mode article, each input reading it at its own gain (0: reads noise alone).
fn backend(gains: &[f64], noise: f64) -> Box<dyn hertzforge_hal::Backend> {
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
            .sample_rate_hz(LoopConfig::demo_default().fs_hz)
            .plant(PlantModel::Modal(plant))
            .noise_level(noise)
            .shared_clock(true)
            .seed(0x5A5A_1234)
            .max_input_channels(n as u32)
            .max_output_channels(1)
            .build(),
    )
}

/// Input 1 controls, the others are watched; then the drive.
fn table(inputs: usize) -> ChannelTable {
    let mut t = ChannelTable::new();
    for i in 0..inputs {
        let mut c = Channel::new(i as u32 + 1);
        c.role = if i == 0 {
            ChannelRole::Control
        } else {
            ChannelRole::Monitor
        };
        c.units = Units::AccelG;
        c.range_max = 1000.0;
        t.channels.push(c);
    }
    let mut drive = Channel::new(inputs as u32 + 1);
    drive.role = ChannelRole::Drive;
    drive.units = Units::VoltageV;
    t.channels.push(drive);
    t
}

fn config() -> RandomTestConfig {
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, 1.0e-2));
    bt.push(BreakpointRow::psd(2000.0, 1.0e-2));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule::manual_default();
    cfg.schedule.start_db = 0.0;
    cfg.schedule.table_db = vec![0.0];
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.pretest_reference_db = Some(-12.0);
    cfg
}

/// Identified and holding for review.
fn held(cfg: RandomTestConfig, table: ChannelTable, gains: &[f64], noise: f64) -> RandomService {
    let mut svc = RandomService::new(
        cfg,
        table,
        LoopConfig::demo_default(),
        backend(gains, noise),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-sysid-review")),
    )
    .expect("service builds");
    svc.set_review_after_sysid(true);
    svc.set_soft_start_db(0.0);
    svc.assess_feasibility().expect("feasibility");
    svc.arm().expect("arm");
    svc.run_sysid(3).expect("sysid");
    assert_eq!(
        svc.state(),
        RunState::CoherenceGate,
        "{:?}",
        svc.report_data().trip
    );
    svc.coherence_gate().expect("gate");
    svc
}

fn channel(r: &SysidReview, i: u32) -> &ChannelPrediction {
    r.channels.iter().find(|c| c.channel == i).expect("a row")
}

/// Each input's band rms and the drive's rms, over the mean of loops 15 to 30.
fn measured(svc: &mut RandomService, inputs: usize) -> (Vec<f64>, f64) {
    svc.proceed_after_review().expect("proceeds");
    let lc = svc.loop_config().clone();
    let (lo, hi) = lc.band_bins();
    let (mut power, mut drive, mut n) = (vec![0.0; inputs], 0.0, 0.0);
    for i in 0..30 {
        assert!(
            svc.loop_tick().expect("tick"),
            "loop {i}: {:?}",
            svc.report_data().trip
        );
        if i < 15 {
            continue;
        }
        n += 1.0;
        let (samples, n_ch, fs) = svc.last_segment().expect("a loop ran");
        for (slot, p) in power.iter_mut().enumerate() {
            let x: Vec<f64> = samples
                .iter()
                .skip(slot)
                .step_by(n_ch)
                .map(|&v| f64::from(v))
                .collect();
            let psd = hertzforge_dsp::spectrum::psd_welch(&x, fs, lc.nfft, lc.overlap).1;
            *p += psd[lo..hi].iter().sum::<f64>() * lc.df();
        }
        let d = svc.report_data().final_drive_psd.expect("a drive");
        drive += d.psd.iter().sum::<f64>() * d.df_hz;
    }
    (
        power.iter().map(|p| (p / n).sqrt()).collect(),
        (drive / n).sqrt(),
    )
}

fn db(a: f64, b: f64) -> f64 {
    20.0 * (a / b).log10()
}

#[test]
fn the_prediction_is_what_the_run_then_measures() {
    let mut svc = held(config(), table(4), &[1.0, 2.0, 0.0, 0.3], 0.02);
    let r = svc.sysid_review().expect("a review");
    assert_eq!(r.level_db, 0.0);
    assert_eq!(r.channels.len(), 4);
    assert_eq!(
        (r.control.alarm_lines, r.control.unknown_lines),
        (0, 0),
        "{:?}",
        r.control
    );
    assert!(!r.drive.at_ceiling);
    // The gauge that reads noise alone, and nothing invented for it.
    let dead = channel(&r, 3);
    assert_eq!(
        (dead.answer, dead.snr_db, dead.rms),
        (Answer::Dead, None, None)
    );
    let (rms, drive) = measured(&mut svc, 4);
    println!("drive {:.4} predicted, {drive:.4} V rms", r.drive.vrms);
    assert!(
        db(r.drive.vrms, drive).abs() < 0.5,
        "drive {} against {drive}",
        r.drive.vrms
    );
    for (i, got) in rms.iter().enumerate().filter(|(i, _)| *i != 2) {
        let c = channel(&r, i as u32 + 1);
        let want = c.rms.expect("predicted");
        println!(
            "channel {}: {want:.4} predicted, {got:.4} g rms, SNR {:?}",
            i + 1,
            c.snr_db
        );
        assert_eq!(c.answer, Answer::Heard);
        assert!(
            db(want, *got).abs() < 0.5,
            "channel {}: {want} against {got}",
            i + 1
        );
        assert!(c.limits_reached.is_empty() && c.over_range.is_none() && !c.overloaded);
    }
    let snr = |i| channel(&r, i).snr_db.expect("a ratio");
    assert!(
        snr(2) > snr(1) && snr(1) > snr(4),
        "a larger response stands higher over the same noise"
    );
}

#[test]
fn noise_in_a_small_response_is_not_predicted_to_grow_with_the_level() {
    let mut svc = held(config(), table(2), &[1.0, 0.01], 0.02);
    let r = svc.sysid_review().expect("a review");
    let small = channel(&r, 2);
    let (snr, want) = (
        small.snr_db.expect("a ratio"),
        small.rms.expect("predicted"),
    );
    assert!(snr < 6.0, "the noise must matter here: SNR {snr:.1} dB");
    let (rms, _) = measured(&mut svc, 2);
    println!("{want:.4} predicted, {:.4} g rms, SNR {snr:.1} dB", rms[1]);
    assert!(
        db(want, rms[1]).abs() < 1.0,
        "{want} predicted against {}",
        rms[1]
    );
}

/// A limit on input 2 at `ceiling` g²/Hz from `from` to `to` Hz.
fn limited(from: f64, to: f64, ceiling: f64) -> RandomTestConfig {
    let lc = LoopConfig::demo_default();
    let mut resp_ceiling = vec![f64::INFINITY; lc.nbins()];
    resp_ceiling[lc.bin_of(from)..lc.bin_of(to)].fill(ceiling);
    let mut cfg = config();
    cfg.limit_profiles = vec![LimitProfile {
        channel_index: 2,
        kind: LimitKind::Response,
        resp_ceiling,
    }];
    cfg
}

#[test]
fn a_limit_predicted_to_act_holds_its_channel_where_the_run_does() {
    let lc = LoopConfig::demo_default();
    let mut svc = held(limited(150.0, 300.0, 5.0e-3), table(2), &[1.0, 2.0], 2e-4);
    let r = svc.sysid_review().expect("a review");
    let limit = channel(&r, 2).limit.expect("limited");
    let lines = lc.bin_of(300.0) - lc.bin_of(150.0);
    assert_eq!(
        limit.lines, lines,
        "every line of the limit holds the drive"
    );
    // 4 times the control's 0.01 against 0.005: 9 dB.
    assert!((limit.cut_db - 9.0).abs() < 1.0, "cut {}", limit.cut_db);
    let (from, to) = limit.band_hz.expect("active");
    assert!((from - 150.0).abs() <= lc.df() && (to - 300.0).abs() <= lc.df() * 1.01);
    assert_eq!(limit.nearest, None);
    assert_eq!(channel(&r, 1).limit, None);
    // The low side follows the limit, so the control is not predicted to abort on it.
    assert_eq!(r.control.alarm_lines, 0, "{:?}", r.control);
    let (rms, _) = measured(&mut svc, 2);
    for (i, got) in rms.iter().enumerate() {
        let want = channel(&r, i as u32 + 1).rms.expect("predicted");
        println!("channel {}: {want:.4} predicted, {got:.4} g rms", i + 1);
        assert!(
            db(want, *got).abs() < 0.5,
            "channel {}: {want} against {got}",
            i + 1
        );
    }
}

/// The same limit at 0.08, over the 0.04 the channel is predicted to reach: it says it will not
/// act, and by how much.
#[test]
fn a_limit_predicted_not_to_act_says_how_far_under_it_the_channel_stays() {
    let svc = held(limited(150.0, 300.0, 8.0e-2), table(2), &[1.0, 2.0], 2e-4);
    let r = svc.sysid_review().expect("a review");
    let limit = channel(&r, 2).limit.expect("limited");
    assert_eq!((limit.lines, limit.band_hz), (0, None));
    let (hz, db) = limit.nearest.expect("a nearest line");
    assert!((150.0..=300.0).contains(&hz), "{hz} Hz");
    assert!((db - 3.0).abs() < 1.0, "{db} dB under it");
}

/// Three quarters of the band held 11 dB down. The level is not made up on the rest: the
/// control's rms falls by what the limit took, the other lines stay on their target, and the
/// run goes on. Before, they climbed past the abort band within 25 loops.
#[test]
fn a_limit_only_ever_lowers_the_level_and_the_other_lines_stay_on_target() {
    let lc = LoopConfig::demo_default();
    let (from, to) = (lc.bin_of(150.0), lc.bin_of(700.0));
    let mut svc = held(limited(150.0, 700.0, 3.2e-3), table(2), &[1.0, 2.0], 2e-4);
    let r = svc.sysid_review().expect("a review");
    assert!(!r.control.aborts(), "{:?}", r.control);
    svc.proceed_after_review().expect("proceeds");
    let (lo, hi) = lc.band_bins();
    let free: Vec<usize> = (lo..hi).filter(|k| !(from..to).contains(k)).collect();
    let mut free_db = Vec::new();
    let mut all = 0.0;
    for i in 0..80 {
        assert!(
            svc.loop_tick().expect("tick"),
            "loop {i}: {:?}",
            svc.report_data().trip
        );
        if i < 40 {
            continue;
        }
        let (samples, n_ch, fs) = svc.last_segment().expect("a loop ran");
        let x: Vec<f64> = samples
            .iter()
            .step_by(n_ch)
            .map(|&v| f64::from(v))
            .collect();
        let psd = hertzforge_dsp::spectrum::psd_welch(&x, fs, lc.nfft, lc.overlap).1;
        let mean = free.iter().map(|&k| psd[k]).sum::<f64>() / free.len() as f64;
        free_db.push(mean / 1.0e-2);
        all += psd[lo..hi].iter().sum::<f64>() * lc.df() / 40.0;
    }
    let over = 10.0 * (free_db.iter().sum::<f64>() / free_db.len() as f64).log10();
    let full = (1.0e-2 * (hi - lo) as f64 * lc.df()).sqrt();
    let want = channel(&r, 1).rms.expect("predicted");
    println!(
        "the free lines {over:+.2} dB, {:.4} of {full:.4} g rms",
        all.sqrt()
    );
    assert!(
        over.abs() < 0.3,
        "the free lines are {over:+.2} dB off target"
    );
    assert!(
        db(all.sqrt(), full) < -3.0,
        "the level falls with the limit"
    );
    assert!(db(want, all.sqrt()).abs() < 0.5, "{want} predicted");
}

#[test]
fn a_drive_ceiling_too_low_for_the_test_is_predicted_to_abort_and_does() {
    let asked = held(config(), table(1), &[1.0], 2e-4)
        .sysid_review()
        .expect("a review")
        .drive
        .vrms;
    // 9 dB short, past the 6 dB abort band.
    let mut cfg = config();
    cfg.drive_ceiling_vrms = asked / 10f64.powf(9.0 / 20.0);
    let mut svc = held(cfg, table(1), &[1.0], 2e-4);
    let r = svc.sysid_review().expect("a review");
    assert!(r.drive.at_ceiling && db(r.drive.asked_vrms, asked).abs() < 0.3);
    assert!((r.drive.vrms / r.drive.ceiling_vrms - 1.0).abs() < 1e-9);
    assert!(r.control.aborts(), "{:?}", r.control);
    assert_eq!(r.control.abort_lines, r.control.lines);
    let (_, worst) = r.control.worst.expect("a worst line");
    assert!((worst + 9.0).abs() < 1.0, "worst {worst}");
    svc.proceed_after_review().expect("proceeds");
    let ran = (0..60)
        .take_while(|_| svc.loop_tick().expect("tick"))
        .count();
    assert!(ran < 60, "the run was to abort");
    assert_eq!(svc.state(), RunState::Aborted);
}

#[test]
fn a_channel_predicted_past_its_own_abort_trips_it() {
    let rms = channel(
        &held(config(), table(2), &[1.0, 2.0], 2e-4)
            .sysid_review()
            .expect("a review"),
        2,
    )
    .rms
    .expect("predicted");
    let run = |limit: f64| {
        let mut t = table(2);
        t.channels[1].abort.accel_g = Some(limit);
        let svc = held(config(), t, &[1.0, 2.0], 2e-4);
        let r = svc.sysid_review().expect("a review");
        (svc, channel(&r, 2).clone())
    };
    let (_, far) = run(20.0 * rms);
    assert!(far.limits_reached.is_empty(), "{:?}", far.limits_reached);
    let (mut svc, near) = run(2.5 * rms);
    let hit = &near.limits_reached[0];
    assert!(
        hit.likely && hit.unit == "g" && hit.peak > hit.limit,
        "{hit:?}"
    );
    svc.proceed_after_review().expect("proceeds");
    let ran = (0..60)
        .take_while(|_| svc.loop_tick().expect("tick"))
        .count();
    assert!(ran < 60, "the run was to trip");
    assert_eq!(svc.state(), RunState::Aborted);
}

#[test]
fn a_response_past_its_input_range_is_predicted() {
    let mut t = table(2);
    t.channels[1].range_max = 20.0;
    let r = held(config(), t, &[1.0, 2.0], 2e-4)
        .sysid_review()
        .expect("a review");
    assert_eq!(
        channel(&r, 2).over_range,
        Some(20.0),
        "{:?}",
        channel(&r, 2)
    );
    assert_eq!(channel(&r, 1).over_range, None);
}

#[test]
fn lines_with_too_little_coherence_are_counted_and_not_judged() {
    let mut cfg = config();
    cfg.coherence_floor = 0.1;
    let r = held(cfg, table(1), &[1.0], 1.0)
        .sysid_review()
        .expect("a review");
    println!("{:?}", r.control);
    assert!(r.control.unknown_lines > 0 && r.control.unknown_lines < r.control.lines);
}

#[test]
fn the_identification_is_shown_from_its_first_segment() {
    let mut svc = RandomService::new(
        config(),
        table(2),
        LoopConfig::demo_default(),
        backend(&[1.0, 2.0], 2e-4),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-sysid-shown")),
    )
    .expect("service builds");
    svc.assess_feasibility().expect("feasibility");
    svc.arm().expect("arm");
    #[derive(Default)]
    struct Seen {
        drives: Vec<f64>,
        frames: usize,
        estimates: usize,
        last: Vec<f64>,
    }
    let seen = Arc::new(Mutex::new(Seen::default()));
    let to = seen.clone();
    svc.set_sysid_preview(Box::new(move |p| {
        let mut s = to.lock().unwrap();
        match p {
            SysidPreview::Segment {
                drive_psd,
                drive_vrms,
                samples,
                n_ch,
                fs_hz,
            } => {
                assert_eq!((n_ch, samples.len() % 2), (2, 0));
                let rms = (drive_psd.iter().sum::<f64>() * fs_hz
                    / LoopConfig::demo_default().nfft as f64)
                    .sqrt();
                assert!((rms / drive_vrms - 1.0).abs() < 1e-9);
                s.drives.push(drive_vrms);
                s.frames += samples.len() / n_ch;
            }
            SysidPreview::Estimate { gain, coherence } => {
                assert_eq!(gain.len(), coherence.len());
                s.estimates += 1;
                s.last = gain.to_vec();
            }
        }
    }));
    svc.run_sysid(3).expect("sysid");
    let steps = svc.identification_level_readings().len();
    let s = seen.lock().unwrap();
    println!(
        "{} segments, {} estimates, {steps} level steps",
        s.drives.len(),
        s.estimates
    );
    // The level steps are shown too, not only the measurement at the end.
    assert!(steps > 1 && s.drives.len() >= steps + 3 && s.estimates >= steps + 3);
    assert!(s.drives[0] < *s.drives.last().unwrap());
    // The last estimate is the response the run controls on.
    let (lo, _) = svc.loop_config().band_bins();
    let off = s.last.iter().enumerate().map(|(i, g)| {
        let (re, im) = svc.frf_complex()[lo + i];
        db(*g, re.hypot(im)).abs()
    });
    assert!(off.fold(0.0, f64::max) < 0.5);
}
