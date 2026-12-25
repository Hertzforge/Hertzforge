//! The FRF updated during the run, on the simulator's 4 x 4 modal structure.
//!
//! With `FrfMode::Update` the controller hands the law each loop's own spectra and
//! averages nothing. On a linear structure measured with little noise, the FRF the
//! laws' shared routine makes of them (`FrfUpdater`) should agree with the
//! identification's: these tests take the spectra of a run, make the FRF as a law
//! does, and compare the two per band line.
mod common;

use common::*;
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_mimo_laws::{BuiltinMimoLaw, FrfUpdateSettings, FrfUpdater, PseudoInverseLaw};
use hertzforge_mimo_random::{FrfMode, MimoConfig, MimoError, MimoRandomService, MimoState};
use hertzforge_sdm::law::{MimoControlLaw, MimoSetup};
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use std::sync::Arc;

/// The band's lines of `h`, one row each.
fn band_rows(h: &MatrixStack, band: (usize, usize)) -> Vec<Vec<C64>> {
    (band.0..band.1).map(|l| h.line(l).to_vec()).collect()
}

/// Per band line, `||a - b||_F / ||b||_F`, sorted.
fn relative_distances(a: &[Vec<C64>], b: &[Vec<C64>]) -> Vec<f64> {
    let mut d: Vec<f64> = a
        .iter()
        .zip(b)
        .map(|(x, y)| {
            let n: f64 = x.iter().zip(y).map(|(p, q)| (p - q).norm_sqr()).sum();
            let s: f64 = y.iter().map(|q| q.norm_sqr()).sum();
            (n / s).sqrt()
        })
        .collect();
    d.sort_by(f64::total_cmp);
    d
}

/// Engage, then run loops until `full_loops` loops at full level. Returns the
/// identification's response and the one the laws' shared update makes of the spectra
/// the law was handed, replacing the identification's over as many loops as there
/// were.
fn engage_and_update(
    svc: &mut MimoRandomService,
    full_loops: u64,
) -> (Vec<Vec<C64>>, Vec<Vec<C64>>) {
    svc.keep_for_record(true);
    let st = svc.run_auto(0).expect("the run engages");
    assert_eq!(st, MimoState::Engaged, "{:?}", svc.log().events());
    let ident = svc.frf_law().expect("identified").clone();
    let mut at_full = 0;
    while svc.state().is_running() && at_full < full_loops {
        svc.loop_tick().expect("a loop");
        if svc.state() == MimoState::FullLevel {
            at_full += 1;
        }
        assert!(svc.loop_count() < full_loops + 30, "no full level reached");
    }
    assert!(
        svc.state().is_running(),
        "the run stopped: {:?}",
        svc.log().events()
    );
    let calls = svc.take_kept().law_calls;
    let loops: Vec<_> = calls
        .iter()
        .filter_map(|c| c.loop_spectra.as_ref())
        .collect();
    assert!(loops.len() as u64 >= full_loops, "{} loops", loops.len());
    assert!(
        calls.iter().all(|c| !c.seed || c.loop_spectra.is_none()),
        "the seed has no loop behind it"
    );
    let settings = FrfUpdateSettings {
        updates: loops.len() as u32,
        ..FrfUpdateSettings::default()
    };
    let mut u = FrfUpdater::new(&ident, svc.band(), settings);
    for l in loops {
        u.update(l).expect("the update");
    }
    (
        band_rows(&ident, svc.band()),
        band_rows(u.frf(), svc.band()),
    )
}

fn update_config(cfg: &mut MimoConfig) {
    cfg.frf_mode = FrfMode::Update;
}

/// Engaging suspends the backend and restarts it cold. The lag the drive records
/// are aligned by is measured once, at identification; if the restart changes
/// the drive-to-response timing, every loop's response carries a pure delay
/// against the identification's, and a response updated from them differs
/// from the identification by a phase that grows with frequency (an 8-sample
/// delay on the simulator before its stop discarded the queued drive).
#[test]
fn an_updated_response_keeps_the_identifications_timing_after_engaging() {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    update_config(&mut cfg);
    let mut svc = service(cfg, table, &p, &grid, "frf-update-timing");
    let (ident, updated) = engage_and_update(&mut svc, 4);
    let d = relative_distances(&updated, &ident);
    let median = d[d.len() / 2];
    let p90 = d[d.len() * 9 / 10];
    eprintln!(
        "updated against identified, {} band lines: median {median:.4}, 90th percentile \
         {p90:.4}, max {:.4}",
        d.len(),
        d[d.len() - 1]
    );
    assert!(median < 0.05, "median relative distance {median}");
    assert!(p90 < 0.15, "90th percentile relative distance {p90}");
}

/// A reference whose drive is nearly fully coherent: one strong drive direction
/// and three about 1e-5 of it on every band line, with loops of fewer frames than
/// drives. The updated response stays near the identification on every line and is
/// never singular where the identification is not: a direction the drive did not
/// excite keeps the response it had, not zero.
#[test]
fn an_updated_response_keeps_the_response_in_unexcited_drive_directions() {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    update_config(&mut cfg);
    let h = exact_frf(&p, &grid);
    let x = coherent_drive_sdm(4, &grid, 0.25 / grid_bandwidth(&grid), 1e-5);
    let r = response_of(&h, &x, &grid);
    cfg.reference = reference(r, &grid);
    let mut svc = service(cfg, table, &p, &grid, "frf-update-unexcited");
    let (ident, updated) = engage_and_update(&mut svc, 4);
    let d = relative_distances(&updated, &ident);
    let median = d[d.len() / 2];
    let p90 = d[d.len() * 9 / 10];
    let singular = smallest_over_largest(&updated)
        .iter()
        .filter(|&&r| r < 1e-6)
        .count();
    let singular_ident = smallest_over_largest(&ident)
        .iter()
        .filter(|&&r| r < 1e-6)
        .count();
    eprintln!(
        "updated against identified, {} band lines: median {median:.4}, 90th percentile \
         {p90:.4}; singular lines {singular} (identification {singular_ident})",
        d.len()
    );
    assert_eq!(singular_ident, 0);
    assert_eq!(singular, 0, "lines where the updated response is singular");
    assert!(median < 0.05, "median relative distance {median}");
    assert!(p90 < 0.15, "90th percentile relative distance {p90}");
}

/// The band's width, Hz.
fn grid_bandwidth(grid: &Grid) -> f64 {
    let (lo, hi) = grid.band();
    (hi - lo) as f64 * grid.df()
}

/// A drive SDM `psd (a a^H + eps I)` on the band, `a` a fixed complex vector of
/// unit norm: one direction at `psd`, the others at `eps` of it.
fn coherent_drive_sdm(n_d: usize, grid: &Grid, psd: f64, eps: f64) -> HermitianStack {
    let (lo, hi) = grid.band();
    let mut rng = Rng::new(0xC0_4E);
    let mut a: Vec<C64> = (0..n_d).map(|_| C64::new(rng.sym(), rng.sym())).collect();
    let norm = a.iter().map(|v| v.norm_sqr()).sum::<f64>().sqrt();
    for v in a.iter_mut() {
        *v /= norm;
    }
    let mut g = HermitianStack::zeros(grid.lines(), n_d);
    for line in lo..hi {
        for i in 0..n_d {
            for j in i..n_d {
                let mut v = a[i] * a[j].conj();
                if i == j {
                    v += C64::new(eps, 0.0);
                }
                g.set(line, i, j, v * psd);
            }
        }
    }
    g
}

/// Per line, the smallest singular value over the largest (one over the condition
/// number) of a square response.
fn smallest_over_largest(h: &[Vec<C64>]) -> Vec<f64> {
    let n = (h[0].len() as f64).sqrt() as usize;
    let mut m = MatrixStack::zeros(h.len(), n, n);
    for (l, row) in h.iter().enumerate() {
        m.line_mut(l).copy_from_slice(row);
    }
    hertzforge_sdm::linalg::condition_numbers(&m)
        .expect("condition numbers")
        .iter()
        .map(|c| 1.0 / c)
        .collect()
}

/// With the FRF held the law is handed no spectra, and a law that asked for them
/// runs all the same.
#[test]
fn a_held_response_hands_the_law_no_spectra() {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (cfg, table) = physical_config(&p, &grid, 0.5);
    let mut svc = service(cfg, table, &p, &grid, "frf-held");
    svc.keep_for_record(true);
    svc.run_auto(3).expect("the run engages");
    let calls = svc.take_kept().law_calls;
    assert!(
        calls.iter().filter(|c| !c.seed).count() >= 2,
        "{} calls",
        calls.len()
    );
    assert!(calls.iter().all(|c| c.loop_spectra.is_none()));
}

/// A law that does not take the loops' spectra.
struct Plain(Arc<dyn hertzforge_random_laws::MimoLawFactory>);

impl hertzforge_random_laws::MimoLawFactory for Plain {
    fn identity(&self) -> hertzforge_law_host::LawIdentity {
        self.0.identity()
    }
    fn params(&self) -> &[hertzforge_law_host::Param] {
        self.0.params()
    }
    fn build(
        &self,
        s: &MimoSetup,
        _: hertzforge_random_laws::LawBudgets,
    ) -> Result<Box<dyn MimoControlLaw + Send>, hertzforge_random_laws::ChoiceError> {
        Ok(Box::new(
            PseudoInverseLaw::with_params(s, &[]).expect("the law builds"),
        ))
    }
}

/// Run with the FRF updated, such a law would hold the identification's FRF while the
/// operator believed it was being updated, so the run is refused before any drive.
#[test]
fn an_update_is_refused_for_a_law_that_does_not_take_the_spectra() {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    update_config(&mut cfg);
    let inner = hertzforge_mimo_random::law::builtin_factory(&cfg.law, 4).unwrap();
    let mut svc =
        service(cfg, table, &p, &grid, "frf-refused").with_law_factory(Arc::new(Plain(inner)));
    match svc.run_auto(0) {
        Err(MimoError::Law(words)) => {
            assert!(words.contains("does not measure the FRF"), "{words}")
        }
        other => panic!("{other:?}"),
    }
}
