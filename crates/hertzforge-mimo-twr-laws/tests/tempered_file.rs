//! `tempered` as a law file against its native form: the same setup and
//! plays give the same drives within [`BOUND`] and the same values (every
//! count exactly, among them the bands stepped back, the mean gain exactly,
//! and the peak scale within [`PEAK_BOUND`]), square, tall and wide, at its
//! defaults and with every number moved, over a seed and three plays with a
//! rung change, whole and on a record split into segments. The rule is kept
//! inside the law file's instance between calls exactly as it is natively,
//! and the coherence reaches it through the law world.

mod common;

use common::*;
use hertzforge_law_host::Param;
use hertzforge_mimo_twr::{MimoTwrLawFactory, Setup};
use hertzforge_mimo_twr_laws::choice::builtin_factory;
use hertzforge_mimo_twr_laws::wasm::WasmTwrMimoLawFactory;
use std::time::Duration;

const BUDGET: Duration = Duration::from_secs(30);

/// The largest drive difference allowed, volts. The two forms are one
/// implementation compiled twice; the fixed-model laws are held to the same.
const BOUND: f64 = 1e-12;

/// The largest relative difference allowed in the peak scale value.
const PEAK_BOUND: f64 = 1e-9;

/// `tempered` with every number moved from its default. With the full-gain
/// coherence over the setup's (0.95), every line's gain is tempered.
fn tuned() -> Vec<Param> {
    vec![
        number("gain", 0.5),
        number("floor", 0.05),
        number("margin_full", 0.99),
        number("step_back_db", 0.5),
        number("start_scale_db", -3.0),
        number("max_db_per_play", 3.0),
        number("max_peak_db_per_play", 2.0),
        number("growth_floor_db", 30.0),
    ]
}

/// Both forms on `s`: the worst drive difference over the seed and three
/// plays, and the rule on each play as the values report it.
fn both(params: &[Param], s: &Setup) -> (f64, Vec<String>) {
    let native = builtin_factory("tempered", params).unwrap();
    let file = WasmTwrMimoLawFactory::new(load("tempered"), params.to_vec(), BUDGET);
    let keys = native.manifest().values;
    assert_eq!(keys, file.manifest().values);
    let mut n = native.build(s).unwrap();
    let mut w = file.build(s).unwrap();
    let a = run(n.as_mut(), s, &keys).unwrap();
    let b = run(w.as_mut(), s, &keys).unwrap();
    let mut worst = 0.0f64;
    let mut moves = Vec::new();
    for (x, y) in a.iter().zip(&b) {
        worst = worst.max(diff(&x.drive, &y.drive));
        assert_eq!(x.segments.len(), y.segments.len());
        for (p, q) in x.segments.iter().zip(&y.segments) {
            assert_eq!(p.values.len(), q.values.len());
            for (u, v) in p.values.iter().zip(&q.values) {
                assert_eq!(u.key, v.key);
                if u.key == "peak_scale" {
                    // A ratio of two peaks: the last bits may differ
                    // between the two builds of the transcendental functions,
                    // so it is held to PEAK_BOUND. Every count is exact.
                    let d = (u.value - v.value).abs() / v.value.abs().max(1e-300);
                    assert!(
                        d <= PEAK_BOUND,
                        "peak scale {} against {}",
                        u.value,
                        v.value
                    );
                } else {
                    assert_eq!(u.value, v.value, "{}", u.key);
                }
            }
        }
        let last = x.segments.last().unwrap();
        let get = |k: &str| {
            last.values
                .iter()
                .find(|v| v.key == k)
                .map(|v| format!("{}", v.value))
                .unwrap_or_else(|| "-".into())
        };
        moves.push(format!("{}/{}", get("step_back_bands"), get("mean_gain")));
    }
    // The law did something on every play and reported its rule.
    assert!(a[3].drive.iter().any(|v| v.abs() > 1e-3));
    assert!(diff(&a[3].drive, &a[2].drive) > 0.0);
    assert_eq!(moves[0], "-/-", "the seed has no rule");
    assert!(moves[1..].iter().all(|m| !m.contains('-')), "{moves:?}");
    (worst, moves)
}

#[test]
fn mimo_twr_tempered_s_law_file_gives_its_native_drive_whole_and_segmented() {
    let mut worst = 0.0f64;
    let mut runs = 0;
    for (n, m) in [(3, 3), (5, 2), (2, 4)] {
        for seg in [None, Some(256)] {
            let s = setup(n, m, 1024, seg);
            for (name, p) in [("default", vec![]), ("tuned", tuned())] {
                let (w, moves) = both(&p, &s);
                println!(
                    "tempered {name} {n}x{m} {}: worst difference {w:e} V; bands stepped back / \
                     mean gain on the last call of each play: {}",
                    if seg.is_some() {
                        "in 7 segments"
                    } else {
                        "whole"
                    },
                    moves[1..].join(", ")
                );
                worst = worst.max(w);
                runs += 1;
            }
        }
    }
    println!("{runs} runs of seed and three plays: worst difference {worst:e} V");
    assert_eq!(runs, 12);
    assert!(worst <= BOUND, "{worst:e}");
}

/// The setup's coherence floor reaches the law file as it reaches the native
/// law: at the tuned full-gain coherence 0.99 and every line at 0.95, the mean
/// gain is 0.5 x (0.95 - floor) / (0.99 - floor): 0.3947 at the floor 0.8
/// (and when the setup states none), 0.4310 at 0.7 and 0.2778 at 0.9.
#[test]
fn mimo_twr_tempered_s_law_file_reads_the_setup_s_coherence_floor() {
    let mut gains = Vec::new();
    for floor in [None, Some(0.8), Some(0.7), Some(0.9)] {
        let mut s = setup(3, 3, 1024, None);
        s.model.coherence_floor = floor;
        let (w, moves) = both(&tuned(), &s);
        let g: f64 = moves[1].split('/').nth(1).unwrap().parse().unwrap();
        let want = floor.map_or(0.5 * 0.15 / 0.19, |f| 0.5 * (0.95 - f) / (0.99 - f));
        println!(
            "tempered tuned 3x3, coherence floor {floor:?}: mean gain {g}, worst difference \
             {w:e} V"
        );
        assert!(w <= BOUND, "{w:e}");
        assert!((g - want).abs() < 1e-12, "{floor:?}: {g} against {want}");
        gains.push(g);
    }
    assert_eq!(gains[0], gains[1], "no floor stated is 0.8");
    assert!(gains[2] > gains[1] && gains[3] < gains[1], "{gains:?}");
}
