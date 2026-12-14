//! Whole runs of `followed` on the simulator's linear 4 by 4 and the two
//! softening plates, natively and as a law file: each run is printed play by
//! play with the grid lines its model moved, and must end under a named
//! outcome; the law file must give the native run's plays. How far it gets
//! is a result, not asserted.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{MimoTwrEngine, Outcome, Phase, RunEnd, RunState};
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use std::sync::Arc;
use std::time::Duration;

/// The largest relative difference allowed between a play's error under the
/// law file and natively. The fixed-model `matrix` is held to 1e-9; a law
/// whose model moves carries the last bits of each play into the next
/// model, through the two-play estimate's division by the drive's change,
/// so they grow over a run: measured 0 on the linear 4 by 4 and the mild
/// plate, 2.5e-9 by the sixth play of the moderate plate and 5.0e-6 by its
/// twentieth. The two builds' sine, cosine and arctangent differ in their
/// last bits, and the model is held as magnitude and phase.
const ERROR_BOUND: f64 = 1e-4;

fn ended_cleanly(e: &MimoTwrEngine, end: &RunEnd) {
    let phase = match end.outcome {
        Outcome::Aborted | Outcome::OperatorAbort | Outcome::Fault => Phase::Aborted,
        _ => Phase::Stopped,
    };
    assert_eq!(e.state(), (RunState::Finished, phase));
    assert!(!end.reason.is_empty());
    assert!(!e.reports().is_empty());
}

/// The grid lines the model moved on each play, one play and two plays, as
/// the law reported them.
fn moves(e: &MimoTwrEngine) -> String {
    e.reports()
        .iter()
        .map(|r| {
            let v = r
                .law_call
                .as_ref()
                .map(|c| c.values.as_slice())
                .unwrap_or(&[]);
            let get = |k: &str| {
                let mut got = v.iter().filter(|x| x.key == k).peekable();
                if got.peek().is_none() {
                    return "-".to_string();
                }
                format!("{}", got.map(|x| x.value).sum::<f64>())
            };
            format!("{}/{}", get("one_play_lines"), get("two_play_lines"))
        })
        .collect::<Vec<_>>()
        .join(" ")
}

fn run_with(s: TwrStructure, file: bool) -> (MimoTwrEngine, RunEnd) {
    let r = reference(s, SECTION, 11);
    let cfg = config(s, &r, "followed");
    let law = if file {
        let loaded = law_host()
            .load_twr_mimo(&law_file("hertzforge_law_twr_mimo_followed"))
            .unwrap();
        Arc::new(WasmTwrMimoLawFactory::new(
            loaded,
            vec![],
            Duration::from_secs(30),
        )) as Arc<dyn hertzforge_mimo_twr::MimoTwrLawFactory>
    } else {
        builtin("followed")
    };
    let mut e = armed(s, cfg, r, law);
    e.identify().unwrap();
    let end = e.run_to_end().unwrap();
    (e, end)
}

#[test]
fn mimo_twr_followed_runs_on_the_linear_4x4_and_the_softening_plates_natively_and_as_a_law_file() {
    for s in [
        TwrStructure::Linear4x4,
        TwrStructure::SofteningMild4x4,
        TwrStructure::SofteningModerate4x4,
    ] {
        let (native, a) = run_with(s, false);
        let (file, b) = run_with(s, true);
        for (form, e, end) in [("native", &native, &a), ("law file", &file, &b)] {
            let last = e.reports().last().unwrap();
            eprintln!(
                "followed, {}, {form}: {} plays, last {:.2} % at {} dB, {:?} ({}: {})\n{}\n  \
                 grid lines moved by one play / two plays, per play: {}",
                s.name(),
                e.reports().len(),
                last.verdict.global_rms_error_pct,
                last.rung_db,
                end.outcome,
                end.reason,
                end.detail,
                plays_line(e),
                moves(e)
            );
            ended_cleanly(e, end);
        }
        assert_eq!(a.outcome, b.outcome, "{}", s.name());
        assert_eq!(file.reports().len(), native.reports().len());
        let mut worst = 0.0f64;
        for (x, y) in file.reports().iter().zip(native.reports()) {
            assert_eq!(x.rung_db, y.rung_db);
            let (p, q) = (
                x.verdict.global_rms_error_pct,
                y.verdict.global_rms_error_pct,
            );
            worst = worst.max((p - q).abs() / q.abs().max(1.0));
        }
        eprintln!(
            "followed, {}: law file against native, worst relative difference in a play's \
             error {worst:e}",
            s.name()
        );
        assert!(worst <= ERROR_BOUND, "{}: {worst:e}", s.name());
        assert_eq!(moves(&file), moves(&native), "{}", s.name());
    }
}
