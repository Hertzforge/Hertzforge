//! The envelope abort's count: a fixed number of lines, or a percent of the lines
//! judged on a control.
//!
//! The runs are on the 4 x 4 modal plant to a reference it can reach, with abort
//! lines 0.05 dB about the reference: the estimate's own scatter puts most lines
//! outside them from the first judged loop, so the count alone decides whether the
//! envelope stops the run.
mod common;

use common::*;
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_mimo_random::{MimoConfig, MimoState, MimoTripKind};

fn tight() -> (MimoConfig, hertzforge_channel_table::ChannelTable, Grid) {
    let grid = Grid::standard();
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    cfg.reference.tolerances = tolerances(&cfg.reference.sdm, &grid, 0.03, 0.05);
    (cfg, table, grid)
}

fn run(
    cfg: MimoConfig,
    table: hertzforge_channel_table::ChannelTable,
    grid: &Grid,
    tag: &str,
) -> Option<MimoTripKind> {
    let p = StandardPlant::Modal4x4.build();
    let mut svc = service(cfg, table, &p, grid, tag);
    let st = svc.run_auto(0).expect("the run engages");
    assert_eq!(st, MimoState::Engaged, "{:?}", svc.log().events());
    while svc.state().is_running() && svc.loop_count() < 30 {
        svc.loop_tick().expect("a loop");
    }
    svc.trip().map(|t| t.kind.clone())
}

/// Mutation: judge against `envelope_abort_lines` whatever `envelope_abort_percent`
/// says (in `check_envelope`). The run at 100 % is then stopped by the default
/// count of 10 lines, which most of the lines are past.
#[test]
fn a_percent_of_the_judged_lines_stops_the_run_where_a_count_would_not() {
    let (mut cfg, table, grid) = tight();
    cfg.protections.envelope_abort_percent = Some(100.0);
    let trip = run(cfg, table, &grid, "env-all");
    assert!(
        !matches!(trip, Some(MimoTripKind::Envelope { .. })),
        "100 % stopped the run with some lines inside their abort lines: {trip:?}"
    );

    let (mut cfg, table, grid) = tight();
    cfg.protections.envelope_abort_lines = 1_000_000;
    let trip = run(cfg, table, &grid, "env-count");
    assert!(
        !matches!(trip, Some(MimoTripKind::Envelope { .. })),
        "a count no run reaches stopped it: {trip:?}"
    );

    let (mut cfg, table, grid) = tight();
    cfg.protections.envelope_abort_percent = Some(1.0);
    match run(cfg, table, &grid, "env-percent") {
        Some(MimoTripKind::Envelope {
            abort_lines,
            judged,
            ..
        }) => {
            let (lo, hi) = grid.band();
            // every in-band line has abort lines, and only those are judged
            assert_eq!(judged, hi - lo);
            assert!(abort_lines * 100 >= judged, "{abort_lines} of {judged}");
        }
        other => panic!("1 % of the lines out did not stop the run: {other:?}"),
    }
}

/// Mutation: drop the percent's range check or the both-given check in
/// `MimoConfig::validate`.
#[test]
fn a_percent_is_above_0_and_at_most_100_and_not_given_with_a_count() {
    let grid = Grid::standard();
    let check = |pct: f64, lines: Option<usize>| {
        let (mut cfg, _, _) = tight();
        cfg.protections.envelope_abort_percent = Some(pct);
        if let Some(n) = lines {
            cfg.protections.envelope_abort_lines = n;
        }
        cfg.validate(grid.lines(), grid.df())
            .map_err(|e| e.to_string())
    };
    assert!(check(10.0, None).is_ok());
    assert!(check(100.0, None).is_ok());
    for bad in [0.0, -5.0, 100.5, f64::NAN] {
        let e = check(bad, None).unwrap_err();
        assert!(e.contains("percent"), "{bad}: {e}");
    }
    let e = check(10.0, Some(20)).unwrap_err();
    assert!(e.contains("not both"), "{e}");
}
