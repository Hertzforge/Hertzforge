//! A stored model held through a run: the check burst, the model in place of the
//! identification, the update mode that must not touch it, and the shortened start.
mod common;

use common::*;
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_mimo_random::service::{CHECK_BURST_S, START_AT_LEVEL_DB};
use hertzforge_mimo_random::{BurstEnd, CheckBurst, FrfMode, MimoRandomService, MimoState};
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
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    cfg.frf_mode = frf;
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
