//! `followed` as a law file against its native form: the same setup and
//! plays give the same drives within [`BOUND`] and the same values (every
//! count exactly, among them the grid lines each estimate moved, and the
//! peak scale within [`PEAK_BOUND`]), square, tall and wide, at its
//! defaults and with every number moved, over a seed and three plays with a
//! rung change, whole and on a record split into segments. The model moves
//! inside the law file's instance between calls exactly as it does natively.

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

/// `followed` with every number moved from its default.
fn tuned() -> Vec<Param> {
    vec![
        number("gain", 0.5),
        number("floor", 0.05),
        number("update_ratio", 0.5),
        number("condition_limit", 100.0),
        number("noise_multiple", 3.0),
        number("noise_db", -80.0),
        number("start_scale_db", -3.0),
        number("max_db_per_play", 3.0),
        number("max_peak_db_per_play", 2.0),
        number("growth_floor_db", 30.0),
    ]
}

/// Both forms on `s`: the worst drive difference over the seed and three
/// plays, and the model's moves on each play as the values report them.
fn both(params: &[Param], s: &Setup) -> (f64, Vec<String>) {
    let native = builtin_factory("followed", params).unwrap();
    let file = WasmTwrMimoLawFactory::new(load("followed"), params.to_vec(), BUDGET);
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
                    // A ratio of two peaks: the model's last bits differ
                    // between the two builds of the transcendental functions
                    // (measured 4.3e-12 relative), so it is held to
                    // PEAK_BOUND. Every count is exact.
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
        moves.push(format!(
            "{}/{}",
            get("one_play_lines"),
            get("two_play_lines")
        ));
    }
    // The law did something on every play, and moved its model.
    assert!(a[3].drive.iter().any(|v| v.abs() > 1e-3));
    assert!(diff(&a[3].drive, &a[2].drive) > 0.0);
    assert_eq!(moves[0], "-/-", "the seed moves nothing");
    assert!(moves[1..].iter().all(|m| m != "-/-"), "{moves:?}");
    (worst, moves)
}

#[test]
fn mimo_twr_followed_s_law_file_gives_its_native_drive_whole_and_segmented() {
    let mut worst = 0.0f64;
    let mut runs = 0;
    for (n, m) in [(3, 3), (5, 2), (2, 4)] {
        for seg in [None, Some(256)] {
            let s = setup(n, m, 1024, seg);
            for (name, p) in [("default", vec![]), ("tuned", tuned())] {
                let (w, moves) = both(&p, &s);
                println!(
                    "followed {name} {n}x{m} {}: worst difference {w:e} V; lines moved by one \
                     play / two plays on each play: {}",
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
/// law: the drives of the seed and three plays are the same with no floor
/// stated and at 0.8, and a floor near 1 leaves rows out of the one-play
/// estimate that 0.8 uses, so the later plays' drives differ; the law file
/// gives the native drive at every floor.
#[test]
fn mimo_twr_followed_s_law_file_reads_the_setup_s_coherence_floor() {
    let mut drives = Vec::new();
    for floor in [None, Some(0.8), Some(0.999)] {
        let mut s = setup(3, 3, 1024, None);
        s.model.coherence_floor = floor;
        let (w, moves) = both(&[], &s);
        let native = builtin_factory("followed", &[]).unwrap();
        let keys = native.manifest().values;
        let a = run(native.build(&s).unwrap().as_mut(), &s, &keys).unwrap();
        let last = a.last().unwrap().drive.clone();
        println!(
            "followed 3x3, coherence floor {floor:?}: worst difference {w:e} V; lines moved by \
             one play / two plays: {}",
            moves[1..].join(", ")
        );
        assert!(w <= BOUND, "{w:e}");
        drives.push(last);
    }
    assert_eq!(drives[0], drives[1], "no floor stated is 0.8");
    let d = diff(&drives[2], &drives[1]);
    println!("the last play's drive, floor 0.999 against 0.8: {d:e} V");
    assert!(d > 1e-9, "{d:e}");
}
