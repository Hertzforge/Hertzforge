//! Lines the trust gate holds for low coherence at the identification level are
//! judged again at test level, and released once they are coherent there.
//!
//! On a quiet bench the bottom of the band sits near the noise floor during the
//! -20 dB identification: those lines read coherence under the trust floor and
//! are held at their starting drive, which the identification's noisy gain
//! sets several dB off on the lines nearest the floor. At test level the same
//! lines are well above the floor. Held for the whole run they stayed off;
//! released, they are corrected like any other line.
//!
//! The plant is the two-mode demo plant behind a second-order high-pass at 300
//! Hz, which rolls the bottom of the band off as a shaker's acceleration gain
//! does (the band's lowest line, 64 Hz, is about 0.05 of the peak gain), with
//! white response noise of 0.15 g rms. The identification runs at -20 dB of
//! the reference; the run at 0 dB.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::{FrfPlant, MatrixStack, PlantModel, SimConfig, C64};
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig, RunMode};
use hertzforge_random::service::RandomService;
use hertzforge_random::service::ReportEventKind;
use hertzforge_random::LoopConfig;

/// The high-pass corner (Hz) and the response noise (g rms per sample).
const FC: f64 = 300.0;
const NOISE: f64 = 0.15;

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
/// (corner [`FC`], Q 0.7).
fn plant(lc: &LoopConfig) -> FrfPlant {
    let base = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
        .feedthrough(0.35)
        .plant
        .analytic_frf(lc.nbins(), lc.df(), lc.fs_hz);
    let mut stack = MatrixStack::zeros(lc.nbins(), 1, 1);
    for k in 0..lc.nbins() {
        let r = k as f64 * lc.df() / FC;
        let hp = C64::new(-r * r, 0.0) / C64::new(1.0 - r * r, r / 0.7);
        stack.set(k, 0, 0, base.get(k, 0, 0) * hp);
    }
    FrfPlant::new(stack, lc.df())
}

/// What one run shows.
struct Run {
    /// The band's lines.
    band: (usize, usize),
    /// The lines the trust gate held after the identification.
    held: Vec<usize>,
    /// The identification's coherence on `held`.
    ident_coh: Vec<f64>,
    /// The held lines whose identified gain is under the trust gain floor.
    under_floor: Vec<usize>,
    /// Per judged loop, the mean error (dB) of the control PSD against the
    /// target over `held`.
    held_err: Vec<f64>,
    /// The same over the band's three lowest lines.
    bottom_err: Vec<f64>,
    /// The same over the band's lines the gate did not hold.
    others_err: Vec<f64>,
    /// Per held line, its error (dB) averaged over the last five loops.
    last5: Vec<f64>,
    /// The loop after which the first line was released, if any.
    released_at: Option<usize>,
    /// The lines released, and the lines the gate holds at the end.
    released: Vec<usize>,
    held_at_end: Vec<usize>,
    /// The run log's release notes.
    notes: Vec<String>,
    /// The coherence of the last window the release judged, per line.
    judged: Vec<f64>,
    /// The Welch blocks one loop holds after the pipeline lag.
    blocks_per_loop: usize,
}

/// Identify at -20 dB and run `loops` loops at `test_db`, with
/// `blocks_per_window` control windows a loop and a trust gain floor of
/// `h_floor`.
fn run(blocks_per_window: usize, test_db: f64, h_floor: f64, loops: usize) -> Run {
    let mut lc = LoopConfig::demo_default();
    lc.blocks_per_window = blocks_per_window;
    let backend = SimConfig::new()
        .sample_rate_hz(lc.fs_hz)
        .plant(PlantModel::Frf(plant(&lc)))
        .noise_level(NOISE)
        .shared_clock(true)
        .seed(0x7E_1EA5)
        .max_input_channels(1)
        .max_output_channels(1)
        .build();
    let mut cfg = RandomTestConfig::siso(flat_profile(), 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Manual,
        start_db: test_db,
        table_db: vec![test_db],
        dwell_s: vec![3.0],
    };
    cfg.pretest_reference_db = Some(-20.0);
    cfg.soft_start_db = 0.0;
    cfg.drive_ceiling_vrms = 1_000.0;
    cfg.divergence_loops = 1_000;
    cfg.alarm_db = (30.0, 30.0);
    cfg.abort_db = (40.0, 40.0);
    cfg.hinv.trust_h_floor_frac = h_floor;
    let mut s = RandomService::new(
        cfg,
        table(),
        lc.clone(),
        Box::new(backend),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-trust-release")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(3).expect("sysid");
    assert!(s.coherence_gate().expect("gate"), "the coherence gate held");
    let band = lc.band_bins();
    let (lo, hi) = band;
    let held = s.untrusted_lines();
    let ident_coh: Vec<f64> = held.iter().map(|&k| s.coherence_curve()[k]).collect();
    let peak = s.frf_mag2()[lo..hi].iter().copied().fold(0.0f64, f64::max);
    let under_floor: Vec<usize> = held
        .iter()
        .copied()
        .filter(|&k| s.frf_mag2()[k] < h_floor * h_floor * peak)
        .collect();
    let others: Vec<usize> = (lo..hi).filter(|k| !held.contains(k)).collect();
    let bottom: Vec<usize> = (lo..lo + 3).collect();
    let (mut held_err, mut bottom_err, mut others_err) = (Vec::new(), Vec::new(), Vec::new());
    let mut per_line: Vec<Vec<f64>> = Vec::new();
    let mut released_at = None;
    for i in 0..loops {
        assert!(
            s.loop_tick().expect("tick"),
            "the run stopped: {:?}",
            s.trip()
        );
        let rep = s.report_data();
        let comp = rep.final_composite_psd.expect("a measurement");
        let tgt = &rep.target_psd;
        let line_db = |k: usize| 10.0 * (comp.psd[k] / tgt.psd[k]).log10();
        let mean = |set: &[usize]| set.iter().map(|&k| line_db(k)).sum::<f64>() / set.len() as f64;
        held_err.push(mean(&held));
        bottom_err.push(mean(&bottom));
        others_err.push(mean(&others));
        per_line.push(held.iter().map(|&k| line_db(k)).collect());
        if released_at.is_none() && !s.trust_released_lines().is_empty() {
            released_at = Some(i + 1);
        }
    }
    let tail = &per_line[per_line.len().saturating_sub(5)..];
    let last5 = (0..held.len())
        .map(|j| tail.iter().map(|v| v[j]).sum::<f64>() / tail.len() as f64)
        .collect();
    let notes = s
        .log()
        .events()
        .iter()
        .filter_map(|e| match &e.kind {
            ReportEventKind::Note { text } if text.starts_with("trust gate: released") => {
                Some(text.clone())
            }
            _ => None,
        })
        .collect();
    Run {
        band,
        held,
        ident_coh,
        under_floor,
        held_err,
        bottom_err,
        others_err,
        last5,
        released_at,
        released: s.trust_released_lines().to_vec(),
        held_at_end: s.untrusted_lines(),
        notes,
        judged: s.trust_release_coherence().to_vec(),
        blocks_per_loop: (lc.window_len() - s.sysid_lag_frames() - lc.nfft) / (lc.nfft / 2) + 1,
    }
}

fn show(name: &str, r: &Run) {
    eprintln!("{name}: held after identification {:?}", r.held);
    eprintln!("{name}: their identification coherence {:.2?}", r.ident_coh);
    eprintln!("{name}: held under the gain floor {:?}", r.under_floor);
    eprintln!(
        "{name}: held lines' mean error by loop (dB) {:+.2?}",
        r.held_err
    );
    eprintln!(
        "{name}: three lowest lines' mean error by loop (dB) {:+.2?}",
        r.bottom_err
    );
    eprintln!(
        "{name}: other lines' mean error by loop (dB) {:+.2?}",
        r.others_err
    );
    eprintln!(
        "{name}: held lines' error over the last five loops (dB) {:+.1?}",
        r.last5
    );
    eprintln!("{name}: first release after loop {:?}", r.released_at);
    eprintln!(
        "{name}: released {:?}; held at the end {:?}",
        r.released, r.held_at_end
    );
    for t in &r.notes {
        eprintln!("{name}: {t}");
    }
}

/// The mean of the last five values.
fn last5_mean(v: &[f64]) -> f64 {
    let t = &v[v.len().saturating_sub(5)..];
    t.iter().sum::<f64>() / t.len() as f64
}

/// The band's bottom lines identify near the noise floor and are held; at test
/// level they are coherent, are released within a few loops, and end on target.
/// Held for the whole run, the three lowest stayed several dB low.
#[test]
fn held_low_edge_lines_are_released_once_coherent_at_test_level() {
    let r = run(12, 0.0, 0.0, 30);
    show("low edge", &r);
    let lo = r.band.0;
    assert!(
        (lo..lo + 3).all(|k| r.held.contains(&k)),
        "the band's three lowest lines are not held: {:?}",
        r.held
    );
    assert!(
        r.ident_coh.iter().take(3).all(|&c| c < 0.1),
        "the three lowest lines identify near the floor: {:.2?}",
        r.ident_coh
    );
    let at = r.released_at.expect("no line was released");
    assert!(at <= 6, "first release after loop {at}");
    assert!(r.held_at_end.is_empty(), "still held: {:?}", r.held_at_end);
    assert_eq!(
        r.notes.len(),
        1,
        "one note per release batch: {:?}",
        r.notes
    );
    assert!(
        r.notes[0].contains("released 10 lines (64.0 to 136.0 Hz), coherent at test level"),
        "{}",
        r.notes[0]
    );
    let bottom = last5_mean(&r.bottom_err);
    assert!(
        bottom.abs() < 1.0,
        "the three lowest lines end {bottom:+.2} dB off"
    );
    let held = last5_mean(&r.held_err);
    assert!(held.abs() < 1.0, "the held lines end {held:+.2} dB off");
    assert!(
        r.last5.iter().all(|e| e.abs() < 1.5),
        "a released line ends over 1.5 dB off: {:+.1?}",
        r.last5
    );
    // The release does not pull the rest of the band about.
    assert!(
        r.others_err.iter().all(|e| e.abs() < 1.0),
        "the other lines moved: {:+.2?}",
        r.others_err
    );
}

/// A line that is not coherent at test level stays held. The run here is at
/// -40 dB, where the reference is about 7 dB under the response noise, so the
/// held lines read no coherence with the drive however long they are judged.
/// Half the control windows a loop: a loop holds fewer blocks than a judgement
/// needs, so each window is gathered over two loops.
///
/// A line with no drive path did not serve: the gate holds a large drive on a
/// line whose identified gain is all noise, and on this simulator a line whose
/// grid gain is zero (five or 25 lines set to zero, or a smooth notch) still
/// read coherence about 0.3 to 0.7 at test level under that drive.
#[test]
fn a_line_that_stays_incoherent_stays_held() {
    let r = run(6, -40.0, 0.0, 24);
    show("under the noise", &r);
    let lo = r.band.0;
    eprintln!(
        "under the noise: {} blocks a loop; last judged coherence on the lowest \
         lines {:.2?}",
        r.blocks_per_loop,
        r.judged.get(lo..lo + 8)
    );
    assert!(
        r.blocks_per_loop < 16,
        "a loop holds {} blocks: the test does not gather a window over loops",
        r.blocks_per_loop
    );
    assert!(!r.judged.is_empty(), "no window was judged");
    for k in lo..lo + 3 {
        assert!(
            r.judged[k] < 0.5,
            "line {k} is coherent at test level: {:.2}",
            r.judged[k]
        );
        assert!(
            r.held_at_end.contains(&k) && !r.released.contains(&k),
            "line {k}, incoherent at test level, was released: {:?}",
            r.released
        );
    }
}

/// With the operator's trust gain floor set, the lines under it are held for
/// the whole run even when they read coherent at test level; lines over it
/// held for coherence only are released (unless the gain the loop measures for
/// them is under the floor too).
#[test]
fn lines_under_the_gain_floor_are_not_released() {
    let r = run(12, 0.0, 0.08, 20);
    show("gain floor", &r);
    assert!(
        r.under_floor.len() >= 3,
        "too few held lines under the floor: {:?}",
        r.under_floor
    );
    for k in &r.under_floor {
        assert!(
            r.held_at_end.contains(k) && !r.released.contains(k),
            "line {k}, under the gain floor, was released: {:?}",
            r.released
        );
    }
    assert!(
        r.held.iter().any(|k| !r.under_floor.contains(k)),
        "no held line is over the floor: the test does not show both"
    );
    assert!(
        r.released.iter().any(|k| !r.under_floor.contains(k)),
        "no line over the floor was released: the test does not show both"
    );
}
