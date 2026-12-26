//! A stored model held through a run: the check burst, the model in place of the
//! identification, the update mode that must not touch it, and the shortened start.
mod common;

use common::*;
use hertzforge_dsp::check_burst::{BurstCap, Loudness};
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_mimo_random::service::{CHECK_BURST_S, START_AT_LEVEL_DB};
use hertzforge_mimo_random::{
    burst_plan, check_times, BurstEnd, CheckBurst, FrfMode, MimoRandomService, MimoState,
    VirtualLimit,
};
use hertzforge_sdm::{MatrixStack, C64};

/// The exact response, zero outside the band as an identification's is.
fn model(p: &hertzforge_hal_sim::plants::NamedPlant, grid: &Grid, gain: f64) -> MatrixStack {
    let h = exact_frf(p, grid);
    let (lo, hi) = grid.band();
    let (lines, r, c) = h.dims();
    let mut out = MatrixStack::zeros(lines, r, c);
    for l in lo..hi {
        for i in 0..r {
            for j in 0..c {
                out.set(l, i, j, h.get(l, i, j) * C64::new(gain, 0.0));
            }
        }
    }
    out
}

fn at_sysid(tag: &str, frf: FrfMode) -> (MimoRandomService, MatrixStack) {
    limited_at_sysid(tag, frf, None)
}

/// With control 1 held under a density as a virtual limit.
fn limited_at_sysid(
    tag: &str,
    frf: FrfMode,
    ceiling: Option<f64>,
) -> (MimoRandomService, MatrixStack) {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    cfg.frf_mode = frf;
    cfg.virtual_limits = ceiling
        .map(|c| {
            let mut weights = MatrixStack::zeros(1, 1, 4);
            weights.set(0, 0, 0, C64::new(1.0, 0.0));
            VirtualLimit {
                label: "corner".into(),
                weights,
                ceiling_psd: vec![c],
                abort_margin_db: 6.0,
            }
        })
        .into_iter()
        .collect();
    let h = model(&p, &grid, 1.0);
    let mut svc = service(cfg, table, &p, &grid, tag);
    svc.start().unwrap();
    svc.run_noise_floor().unwrap();
    (svc, h)
}

fn burst(svc: &mut MimoRandomService) -> BurstEnd {
    loop {
        if let Some(end) = svc.check_burst_step().unwrap() {
            return end;
        }
        assert!(svc.check_burst_running(), "{:?}", svc.trip());
    }
}

fn recorded(end: BurstEnd) -> CheckBurst {
    match end {
        BurstEnd::Recorded(b) => *b,
        other => panic!("{other:?}"),
    }
}

/// How far apart two responses are in magnitude over the band, relative to `b`.
fn apart(a: &MatrixStack, b: &MatrixStack, band: (usize, usize)) -> f64 {
    let (_, rows, cols) = b.dims();
    let (mut d, mut s) = (0.0, 0.0);
    for l in band.0..band.1 {
        for i in 0..rows {
            for j in 0..cols {
                d += (a.get(l, i, j).norm() - b.get(l, i, j).norm()).powi(2);
                s += b.get(l, i, j).norm_sqr();
            }
        }
    }
    (d / s).sqrt()
}

fn run_to_full(svc: &mut MimoRandomService) -> Vec<f64> {
    svc.proceed().unwrap();
    svc.proceed().unwrap();
    let mut levels = Vec::new();
    for _ in 0..60 {
        svc.loop_tick().unwrap();
        levels.push(svc.level_db());
        if svc.state() == MimoState::FullLevel {
            break;
        }
    }
    assert_eq!(svc.state(), MimoState::FullLevel, "{:?}", svc.trip());
    levels
}

#[test]
fn the_burst_sits_at_the_identification_level_and_measures_the_model() {
    let (mut svc, h) = at_sysid("held-burst", FrfMode::Hold);
    // Asked with far more drive than the identification level needs, and more than a
    // drive's identification limit.
    svc.begin_check_burst(&h, &[3.0; 4]).unwrap();
    let b = recorded(burst(&mut svc));
    assert!(b.level_db <= -19.0, "{} dB", b.level_db);
    assert!(b.drive_rms.iter().all(|v| *v < 1.0), "{:?}", b.drive_rms);
    assert!(b.seconds >= CHECK_BURST_S);
    assert_eq!(b.response_rms.len(), 4);
    assert_eq!(
        svc.state(),
        MimoState::SysId,
        "the burst alone adopts nothing"
    );
    // The estimate is biased at a narrow resonance at this line spacing, for the
    // identification as for the burst: the burst measures no worse than it does.
    svc.run_identification().unwrap();
    let band = svc.band();
    let own = &svc.identification().unwrap().frf;
    let (by_burst, by_ident) = (apart(&b.frf, &h, band), apart(own, &h, band));
    assert!(
        by_burst <= by_ident,
        "burst {by_burst}, identification {by_ident}"
    );
    assert!(by_burst < 0.1, "{by_burst}");
}

/// What is said of a burst before it is played is what it does.
///
/// RED-MUTATION: leave a rising step out of the time.
#[test]
fn a_burst_is_as_loud_and_as_long_as_it_was_said() {
    let (mut svc, h) = at_sysid("held-said", FrfMode::Hold);
    let plan = svc.check_burst_plan(&h, &[3.0; 4]).unwrap();
    for (b, t) in plan.burst.iter().zip(&plan.test) {
        assert!(b.peak <= t.peak * (1.0 + 1e-9), "{b:?} over {t:?}");
        assert!(b.peak > 3.0 * b.rms);
    }
    let times = check_times(svc.config(), svc.loop_config(), svc.held_frames());
    svc.begin_check_burst(&h, &[3.0; 4]).unwrap();
    assert_eq!(svc.burst_now().unwrap().part, 0);
    let b = recorded(burst(&mut svc));
    assert!(
        (b.seconds - times.burst_s).abs() < 1e-6,
        "{} {times:?}",
        b.seconds
    );
    assert_eq!(svc.check_burst_seconds(), b.seconds);
    let near = |got: f64, said: f64, by: f64| (got / said - 1.0).abs() < by;
    for (k, d) in plan.drives.iter().enumerate() {
        assert!(
            near(b.drive_rms[k], d.rms, 0.1),
            "{} of {d:?}",
            b.drive_rms[k]
        );
        assert!(b.drive_peak[k] > 2.5 * d.rms && b.drive_peak[k] < 1.1 * d.peak);
    }
    for (i, r) in plan.burst.iter().enumerate() {
        assert!(
            near(b.response_rms[i], r.rms, 0.15),
            "{} of {r:?}",
            b.response_rms[i]
        );
        assert!(b.response_peak[i] > 2.0 * r.rms && b.response_peak[i] < 1.3 * r.peak);
    }
}

/// A test that a drive's ceiling keeps under its reference is quieter than the identification
/// level, so the burst goes down to the test's own.
///
/// RED-MUTATION: leave the test's own level out of the caps.
#[test]
fn a_burst_is_no_louder_than_a_test_its_drives_hold_down() {
    let (svc, h) = at_sysid("held-quiet-test", FrfMode::Hold);
    let mut cfg = svc.config().clone();
    let free = burst_plan(&cfg, svc.loop_config(), &h, &[3.0; 4]).unwrap();
    assert_ne!(free.capped_by, BurstCap::Test);
    let least = (free.drives.iter()).fold(f64::MAX, |a, d| a.min(d.rms));
    for d in &mut cfg.drives {
        d.ceiling_vrms = least / 10.0;
    }
    let plan = burst_plan(&cfg, svc.loop_config(), &h, &[3.0; 4]).unwrap();
    assert_eq!(plan.capped_by, BurstCap::Test);
    let over = |(b, t): (&Loudness, &Loudness)| b.rms / t.rms;
    let most = plan.burst.iter().zip(&plan.test).map(over);
    let most = most.fold(0.0, f64::max);
    assert!((most - 1.0).abs() < 1e-9, "{most}");
}

/// A model of what is still there is judged under a limit; an article that answers more than
/// its model is cut there, and the run is not ended by it.
///
/// RED-MUTATION: do not look at the limits in a burst.
#[test]
fn a_burst_is_cut_at_a_limit_of_the_test() {
    let (svc, h) = at_sysid("held-limit-free", FrfMode::Hold);
    let free = svc.check_burst_plan(&h, &[0.05; 4]).unwrap();
    let (lo, hi) = svc.band();
    let bw = (hi - lo) as f64 * Grid::standard().df();
    let most = (lo..hi)
        .map(|l| {
            (0..4)
                .map(|k| h.get(l, 0, k).norm_sqr() * free.drives[k].rms.powi(2) / bw)
                .sum::<f64>()
        })
        .fold(0.0, f64::max);
    let ceiling = Some(most / 2.0);

    let (mut svc, h) = limited_at_sysid("held-limit", FrfMode::Hold, ceiling);
    let plan = svc.check_burst_plan(&h, &[0.05; 4]).unwrap();
    assert_eq!(plan.capped_by, BurstCap::Test);
    assert!(plan.drives[0].rms < free.drives[0].rms);
    svc.begin_check_burst(&h, &[0.05; 4]).unwrap();
    recorded(burst(&mut svc));

    let (mut svc, h) = limited_at_sysid("held-limit-cut", FrfMode::Hold, ceiling);
    let mut less = h.clone();
    less.data_mut().iter_mut().for_each(|v| *v *= 0.33);
    svc.begin_check_burst(&less, &[0.05; 4]).unwrap();
    match burst(&mut svc) {
        BurstEnd::LimitReached {
            limit,
            seconds,
            response_peak,
            ..
        } => {
            assert_eq!(limit.channel_index, None);
            assert!(limit.measured > limit.limit && limit.limit == most / 2.0);
            assert!(limit.freq_hz.is_some());
            let whole = check_times(svc.config(), svc.loop_config(), 0).burst_s;
            assert!(seconds < whole, "{seconds} of {whole}");
            assert!(response_peak.iter().all(|p| *p > 0.0));
        }
        other => panic!("{other:?}"),
    }
    assert_eq!(svc.state(), MimoState::SysId);
    assert!(!svc.check_burst_running() && svc.trip().is_none());
}

#[test]
fn a_response_far_over_the_prediction_ends_the_burst_at_its_first_step() {
    let (mut svc, h) = at_sysid("held-over", FrfMode::Hold);
    let mut small = h.clone();
    for v in small.data_mut() {
        *v *= 0.05;
    }
    svc.begin_check_burst(&small, &[0.05; 4]).unwrap();
    match burst(&mut svc) {
        BurstEnd::OverPrediction {
            step_db,
            measured_rms,
            predicted_rms,
            ..
        } => {
            assert_eq!(step_db, -20.0);
            assert!(measured_rms > 3.0 * predicted_rms);
        }
        other => panic!("{other:?}"),
    }
}

#[test]
fn the_update_mode_never_touches_a_held_model() {
    let (mut svc, h) = at_sysid("held-bits", FrfMode::Update);
    svc.begin_check_burst(&h, &[0.05; 4]).unwrap();
    let b = recorded(burst(&mut svc));
    svc.adopt_model(h, None, &b).unwrap();
    assert!(svc.model_held());
    let before = svc.frf_law().unwrap().clone();
    svc.keep_for_record(true);
    run_to_full(&mut svc);
    for _ in 0..3 {
        svc.loop_tick().unwrap();
    }
    // The law measures the FRF from the spectra it is handed; a held model hands it none.
    let calls = svc.take_kept().law_calls;
    assert!(calls.iter().filter(|c| !c.seed).count() >= 3);
    assert!(calls.iter().all(|c| c.loop_spectra.is_none()));
    let after = svc.frf_law().unwrap();
    let bits = |m: &MatrixStack| -> Vec<(u64, u64)> {
        m.data()
            .iter()
            .map(|c| (c.re.to_bits(), c.im.to_bits()))
            .collect()
    };
    assert!(bits(&before) == bits(after), "the held model changed");
    assert!(svc.exclude_controls(&[0], "x").is_err());
}

#[test]
fn a_start_at_level_goes_by_the_start_level_to_full_level() {
    let (mut svc, h) = at_sysid("held-start", FrfMode::Hold);
    assert!(svc.start_at_level().is_err(), "nothing is held yet");
    svc.begin_check_burst(&h, &[0.05; 4]).unwrap();
    let b = recorded(burst(&mut svc));
    svc.adopt_model(h, None, &b).unwrap();
    svc.start_at_level().unwrap();
    let levels = run_to_full(&mut svc);
    assert!(!levels.contains(&-3.0), "no rung between: {levels:?}");
    let checks = svc.start_checks();
    assert_eq!(checks.len(), 2, "{checks:?}");
    assert_eq!(checks[0].level_db, START_AT_LEVEL_DB);
    assert_eq!(checks[1].level_db, 0.0);
    assert!(svc.starts_at_level());
}

#[test]
fn one_control_that_is_not_the_model_s_puts_the_own_schedule_back() {
    let (mut svc, h) = at_sysid("held-one", FrfMode::Hold);
    svc.begin_check_burst(&h, &[0.05; 4]).unwrap();
    let b = recorded(burst(&mut svc));
    // The model is 4 dB low at one control of four, on a twelfth of the lines: 2 percent
    // of the lines of all the controls together.
    let mut low = h;
    let (lo, hi) = svc.band();
    let cols = low.dims().2;
    for l in lo..lo + (hi - lo) / 12 {
        for j in 0..cols {
            let v = low.get(l, 2, j) * C64::new(0.63, 0.0);
            low.set(l, 2, j, v);
        }
    }
    svc.adopt_model(low, None, &b).unwrap();
    svc.start_at_level().unwrap();
    let levels = run_to_full(&mut svc);
    assert!(levels.contains(&-3.0), "the setup's own rungs: {levels:?}");
    let checks = svc.start_checks();
    assert_eq!(checks.len(), 1);
    assert!(
        !checks[0].passed && checks[0].lines_out > 0.08,
        "{checks:?}"
    );
}

#[test]
fn a_response_that_is_not_the_model_s_puts_the_own_schedule_back() {
    let (mut svc, h) = at_sysid("held-drop", FrfMode::Hold);
    svc.begin_check_burst(&h, &[0.05; 4]).unwrap();
    let b = recorded(burst(&mut svc));
    // A model 4 dB low: the loop corrects its drive, and the comparison still sees it.
    let mut low = h;
    for v in low.data_mut() {
        *v *= 0.63;
    }
    svc.adopt_model(low, None, &b).unwrap();
    svc.start_at_level().unwrap();
    let levels = run_to_full(&mut svc);
    assert!(levels.contains(&-3.0), "the setup's own rungs: {levels:?}");
    assert_eq!(svc.start_checks().len(), 1);
    assert!(!svc.start_checks()[0].passed);
    assert!(!svc.starts_at_level());
}
