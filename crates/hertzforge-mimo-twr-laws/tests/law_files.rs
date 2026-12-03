//! The three built-in laws as law files against their native forms: the
//! same setup and plays give the same drives within 1e-12 V, for each law
//! and each option that changes the mathematics, square, tall and wide where
//! the law accepts the shape, over a seed and three plays with a rung change,
//! and on a record split into segments; both forms agree with the law math's
//! parity vectors; the segmented call joins by the law math's own join, and
//! `followed`'s and `tempered`'s, which are not the law math's, keep the band
//! as well; a
//! fault in any segment is a miss for the whole call.

mod common;

use common::*;
use hertzforge_law_host::Param;
use hertzforge_law_sdk::twr_mimo::builtin;
use hertzforge_law_sdk::Params as SdkParams;
use hertzforge_mimo_twr::{
    check_law_accepts, LawFault, LawKind, LawRule, MimoTwrLaw, MimoTwrLawFactory, OutputRule,
    PlayInputs, PlayKind, PlayOutputs, Setup,
};
use hertzforge_mimo_twr_law_math::segment::{
    iterate_segmented, keep_band, seed_segmented, SegmentPlan,
};
use hertzforge_mimo_twr_laws::native::{law_context, law_model};
use hertzforge_mimo_twr_laws::segment::{plan_of, WholeAnswer};
use hertzforge_mimo_twr_laws::wasm::WasmTwrMimoLawFactory;
use hertzforge_mimo_twr_laws::{builtin_id, call_whole, choice::builtin_factory};
use std::time::Duration;

const BUDGET: Duration = Duration::from_secs(30);

/// Every option of each law that changes the mathematics, with a tuned set
/// of its numbers.
fn options(id: &str) -> Vec<(&'static str, Vec<Param>)> {
    let tuned = || {
        vec![
            number("gain", 0.8),
            number("start_scale_db", -3.0),
            number("max_db_per_play", 3.0),
            number("max_peak_db_per_play", 2.0),
            number("growth_floor_db", 30.0),
        ]
    };
    match id {
        "matrix" => vec![
            ("tikhonov", vec![]),
            (
                "truncate",
                vec![
                    choice("regularization", "truncate"),
                    number("condition_limit", 10.0),
                ],
            ),
            ("tikhonov tuned", {
                let mut p = tuned();
                p.push(number("floor", 0.2));
                p
            }),
        ],
        "gradient" => vec![("default", vec![]), ("tuned", tuned())],
        "paired" => vec![
            ("spread", vec![]),
            ("in_order", vec![choice("pairing", "in_order")]),
            ("tuned", {
                let mut p = tuned();
                p.push(number("floor", 0.2));
                p
            }),
        ],
        _ => unreachable!(),
    }
}

fn declared(f: &dyn MimoTwrLawFactory) -> Vec<String> {
    f.manifest().values
}

/// Both forms of `id` with `params` on `s`: the worst drive difference over
/// every call, and the values of both, or the refusal of both.
fn both(id: &str, params: &[Param], s: &Setup) -> Result<f64, (LawFault, LawFault)> {
    let native = builtin_factory(id, params).unwrap();
    let file = WasmTwrMimoLawFactory::new(load(id), params.to_vec(), BUDGET);
    let (n, w) = (native.build(s), file.build(s));
    let (mut n, mut w) = match (n, w) {
        (Ok(n), Ok(w)) => (n, w),
        (Err(a), Err(b)) => return Err((a, b)),
        (n, w) => panic!(
            "{id}: one form built and the other did not: native {:?}, file {:?}",
            n.err(),
            w.err()
        ),
    };
    let keys = declared(&native);
    assert_eq!(keys, declared(&file));
    let a = run(n.as_mut(), s, &keys).unwrap();
    let b = run(w.as_mut(), s, &keys).unwrap();
    let mut worst = 0.0f64;
    for (x, y) in a.iter().zip(&b) {
        worst = worst.max(diff(&x.drive, &y.drive));
        assert_eq!(x.segments.len(), y.segments.len());
        for (p, q) in x.segments.iter().zip(&y.segments) {
            assert_eq!(p.values, q.values, "{id}: the values differ");
        }
    }
    // The laws did something on every play.
    assert!(a[3].drive.iter().any(|v| v.abs() > 1e-3));
    assert!(diff(&a[3].drive, &a[2].drive) > 0.0);
    Ok(worst)
}

#[test]
fn mimo_twr_each_law_file_gives_its_native_drive_on_each_shape_and_option() {
    let mut worst = 0.0f64;
    let mut runs = 0;
    for id in ["matrix", "gradient", "paired"] {
        for (n, m) in [(3, 3), (5, 2), (2, 4)] {
            let s = setup(n, m, 256, None);
            for (name, p) in options(id) {
                match both(id, &p, &s) {
                    Ok(w) => {
                        println!("{id} {name} {n}x{m}: worst difference {w:e} V");
                        worst = worst.max(w);
                        runs += 1;
                    }
                    Err((a, b)) => {
                        // Only paired refuses, and only the wide setup, both
                        // forms by the manifest.
                        assert_eq!((id, n < m), ("paired", true), "{a} / {b}");
                        assert!(a.to_string().contains("law_shape_not_accepted"), "{a}");
                        assert!(b.to_string().contains("law_shape_not_accepted"), "{b}");
                    }
                }
            }
        }
    }
    println!("{runs} runs of seed and three plays: worst difference {worst:e} V");
    assert_eq!(runs, 3 * 3 + 2 * 3 + 3 * 2);
    assert!(worst <= 1e-12, "{worst:e}");
}

#[test]
fn mimo_twr_each_law_file_gives_its_native_drive_on_a_segmented_record() {
    let s = setup(3, 2, 1024, Some(256));
    assert_eq!(s.segment_count(), 7);
    let mut worst = 0.0f64;
    for id in ["matrix", "gradient", "paired"] {
        let w = both(id, &[], &s).unwrap();
        println!("{id} 3x2 segmented, 7 segments of 256: worst difference {w:e} V");
        worst = worst.max(w);
    }
    assert!(worst <= 1e-12, "{worst:e}");
}

/// The SDK's defaults of `id`.
fn sdk_defaults(id: &str) -> SdkParams {
    builtin::defaults(builtin::decl(id).unwrap())
}

#[test]
fn mimo_twr_the_segmented_call_joins_by_the_law_maths_own_join() {
    let s = setup(3, 3, 1024, Some(256));
    let plan = plan_of(&s).unwrap();
    assert_eq!(plan, SegmentPlan::new(1024, 256).unwrap());
    let r = reference(3, 1024);
    for id in ["matrix", "gradient", "paired"] {
        let law = builtin::config(id, &sdk_defaults(id))
            .unwrap()
            .build(&law_model(&s), &law_context(&s))
            .unwrap();
        let f = builtin_factory(id, &[]).unwrap();
        let keys = f.manifest().values;
        let mut native = f.build(&s).unwrap();
        let seed = PlayInputs {
            play_index: 0,
            rung_db: -6.0,
            plays_at_rung: 0,
            kind: PlayKind::Seed,
            segment_index: 0,
            reference: &r,
            response: &[],
            limits: &[],
            drive_in_force: &[],
            limited: false,
            verdict: None,
        };
        let ours = call_whole(native.as_mut(), &s, &keys, &seed).unwrap();
        let maths = seed_segmented(&law, &law_context(&s), &plan, &r).unwrap();
        assert_eq!(ours.drive, maths.drive, "{id}: the seed's join");
        let corrected: f64 = ours.segments.iter().map(|o| o.values[0].value).sum();
        assert_eq!(corrected, maths.corrected_lines as f64);
        let d = ours.drive.clone();
        let (y, z) = respond(&s, &d);
        let v = verdict(3);
        let play = PlayInputs {
            play_index: 1,
            kind: PlayKind::Play,
            plays_at_rung: 1,
            response: &y,
            limits: &z,
            drive_in_force: &d,
            verdict: Some(&v),
            ..seed
        };
        let ours = call_whole(native.as_mut(), &s, &keys, &play).unwrap();
        let maths = iterate_segmented(&law, &law_context(&s), &plan, &r, &y, &d).unwrap();
        assert_eq!(ours.drive, maths.drive, "{id}: the iterate's join");
    }
}

/// The share of `x`'s energy outside the band of `s` and at DC, as a
/// fraction.
fn outside_share(s: &Setup, x: &[f64]) -> f64 {
    let band = (s.band_lo_hz, s.band_hi_hz);
    let kept = keep_band(x, s.drives, s.record_len, s.fs_hz, band).unwrap();
    let off: f64 = x.iter().zip(&kept).map(|(a, b)| (a - b) * (a - b)).sum();
    off / x.iter().map(|v| v * v).sum::<f64>().max(f64::MIN_POSITIVE)
}

/// `followed` carries its model from segment to segment, so its segmented
/// call is not the law math's `iterate_segmented`; it is still joined by the
/// same band-keeping join, seed and iterate: the drive is the band-kept join
/// of its segments, and carries nothing outside the band or at DC beyond
/// rounding, where the plain cross-fade of the same segments does.
#[test]
fn mimo_twr_followed_s_segmented_call_keeps_the_band() {
    segmented_call_keeps_the_band("followed");
}

/// `tempered` keeps its step factors per segment, so its segmented call is
/// not the law math's `iterate_segmented` either; it is joined by the same
/// band-keeping join, seed and iterate, as `followed`'s is.
#[test]
fn mimo_twr_tempered_s_segmented_call_keeps_the_band() {
    segmented_call_keeps_the_band("tempered");
}

/// The built-in `id`'s segmented seed and iterate are the band-kept join of
/// their segments and carry nothing outside the band or at DC beyond
/// rounding, where the plain cross-fade of the same segments does.
fn segmented_call_keeps_the_band(id: &str) {
    let s = setup(3, 3, 1024, Some(256));
    let plan = plan_of(&s).unwrap();
    let band = (s.band_lo_hz, s.band_hi_hz);
    let r = reference(3, 1024);
    let f = builtin_factory(id, &[]).unwrap();
    let keys = f.manifest().values;
    let mut native = f.build(&s).unwrap();
    let seed = PlayInputs {
        play_index: 0,
        rung_db: -6.0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        segment_index: 0,
        reference: &r,
        response: &[],
        limits: &[],
        drive_in_force: &[],
        limited: false,
        verdict: None,
    };
    let check = |what: &str, ours: &WholeAnswer| {
        let parts: Vec<Vec<f64>> = ours.segments.iter().map(|o| o.drive.clone()).collect();
        let kept = plan.join_in_band(&parts, s.drives, s.fs_hz, band).unwrap();
        assert_eq!(ours.drive, kept, "{id}: the {what}'s join");
        let plain = plan.join(&parts, s.drives).unwrap();
        let (k, p) = (outside_share(&s, &ours.drive), outside_share(&s, &plain));
        println!("{id} {what}: outside the band {k:e} joined, {p:e} cross-faded");
        assert!(k <= 1e-20, "{id} {what}: {k:e}");
        assert!(p > 1e-8, "{id} {what}: the cross-fade alone leaves {p:e}");
    };
    let ours = call_whole(native.as_mut(), &s, &keys, &seed).unwrap();
    check("seed", &ours);
    let d = ours.drive.clone();
    let (y, z) = respond(&s, &d);
    let v = verdict(3);
    let play = PlayInputs {
        play_index: 1,
        kind: PlayKind::Play,
        plays_at_rung: 1,
        response: &y,
        limits: &z,
        drive_in_force: &d,
        verdict: Some(&v),
        ..seed
    };
    let ours = call_whole(native.as_mut(), &s, &keys, &play).unwrap();
    check("iterate", &ours);
}

/// A law that answers every segment but `bad`, where it faults. Its answer
/// is 0.1 V on every drive plus [`TONE`] at the segment's own frames (`hop`
/// frames from one segment's start to the next).
struct FaultsIn {
    bad: usize,
    calls: Vec<usize>,
    hop: usize,
}

/// A tone of 0.2 V at 100 Hz on the 1024 Hz setups here, on a record line of
/// a 1024-frame record and in its band, at record frame `k`.
fn tone(k: usize) -> f64 {
    0.2 * (2.0 * std::f64::consts::PI * 100.0 * k as f64 / 1024.0).sin()
}

impl MimoTwrLaw for FaultsIn {
    fn name(&self) -> &str {
        "faults in one segment"
    }

    fn seed(&mut self, i: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.iterate(i, out)
    }

    fn iterate(&mut self, i: &PlayInputs<'_>, out: &mut PlayOutputs) -> Result<(), LawFault> {
        self.calls.push(i.segment_index);
        if i.segment_index == self.bad {
            return Err(LawFault::Failed("segment refused on purpose".into()));
        }
        let len = out.drive.len() / 2;
        let start = i.segment_index * self.hop;
        for (j, v) in out.drive.iter_mut().enumerate() {
            *v = 0.1 + tone(start + j % len);
        }
        Ok(())
    }
}

#[test]
fn mimo_twr_a_fault_in_any_segment_is_a_miss_for_the_whole_call() {
    let s = setup(2, 2, 1024, Some(256));
    let r = reference(2, 1024);
    let seed = PlayInputs {
        play_index: 0,
        rung_db: -6.0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        segment_index: 0,
        reference: &r,
        response: &[],
        limits: &[],
        drive_in_force: &[],
        limited: false,
        verdict: None,
    };
    for bad in [0, 3, 6] {
        let mut law = FaultsIn {
            bad,
            calls: Vec::new(),
            hop: 128,
        };
        let miss = call_whole(&mut law, &s, &[], &seed).unwrap_err();
        assert_eq!(miss.segment, bad);
        assert_eq!(miss.fault.reason(), "error");
        // Called in index order, up to the segment that faulted.
        assert_eq!(law.calls, (0..=bad).collect::<Vec<_>>());
    }
    // A segment's answer is checked on its own: the misbehaving law file
    // that keeps state between segments wrongly is refused on segment 1.
    let file = WasmTwrMimoLawFactory::new(
        host()
            .load_twr_mimo(&law_bytes("law_fixture_twr_mimo_misbehave"))
            .unwrap(),
        vec![choice("mode", "segment_state")],
        BUDGET,
    );
    let mut law = file.build(&s).unwrap();
    let keys = ["calls".to_string()];
    let d = call_whole(law.as_mut(), &s, &keys, &seed).unwrap().drive;
    let (y, z) = respond(&s, &d);
    let v = verdict(2);
    let play = PlayInputs {
        play_index: 1,
        kind: PlayKind::Play,
        plays_at_rung: 1,
        response: &y,
        limits: &z,
        drive_in_force: &d,
        verdict: Some(&v),
        ..seed
    };
    let miss = call_whole(law.as_mut(), &s, &keys, &play).unwrap_err();
    // Two whole records per drive where one is due: the wrong drive count.
    assert_eq!(miss.segment, 1);
    assert_eq!(miss.fault, LawFault::BadOutput(OutputRule::WrongDriveCount));
    // A whole record unsplit is the one-segment case.
    let whole = setup(2, 2, 1024, None);
    let mut ok = FaultsIn {
        bad: usize::MAX,
        calls: Vec::new(),
        hop: 128,
    };
    let a = call_whole(&mut ok, &whole, &[], &seed).unwrap();
    assert_eq!((a.segments.len(), a.drive.len()), (1, 2 * 1024));
    // The one-segment case is the law's answer as it gave it, DC and all.
    assert!(a
        .drive
        .iter()
        .enumerate()
        .all(|(k, v)| (v - 0.1 - tone(k % 1024)).abs() < 1e-15));
    // Joined from seven segments, the tone in the band comes back frame for
    // frame (the windows sum to one) and the 0.1 V at DC does not (the join
    // keeps the band, and DC is never in it).
    let mut ok = FaultsIn {
        bad: usize::MAX,
        calls: Vec::new(),
        hop: 128,
    };
    let a = call_whole(&mut ok, &s, &[], &seed).unwrap();
    let worst = a
        .drive
        .iter()
        .enumerate()
        .fold(0.0f64, |m, (k, v)| m.max((v - tone(k % 1024)).abs()));
    assert!(worst < 1e-12, "{worst:e}");
}

#[test]
fn mimo_twr_a_law_file_with_the_wrong_drive_count_is_refused_by_its_own_name() {
    let s = setup(2, 2, 1024, None);
    let r = reference(2, 1024);
    let seed = PlayInputs {
        play_index: 0,
        rung_db: -6.0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        segment_index: 0,
        reference: &r,
        response: &[],
        limits: &[],
        drive_in_force: &[],
        limited: false,
        verdict: None,
    };
    let keys = ["calls".to_string()];
    for (mode, rule) in [
        ("wrong_drive_count", OutputRule::WrongDriveCount),
        ("wrong_length", OutputRule::WrongLength),
    ] {
        let file = WasmTwrMimoLawFactory::new(
            host()
                .load_twr_mimo(&law_bytes("law_fixture_twr_mimo_misbehave"))
                .unwrap(),
            vec![choice("mode", mode)],
            BUDGET,
        );
        let mut law = file.build(&s).unwrap();
        // The fixture misbehaves on a play, not on the seed.
        let d = call_whole(law.as_mut(), &s, &keys, &seed).unwrap().drive;
        let (y, z) = respond(&s, &d);
        let v = verdict(2);
        let play = PlayInputs {
            play_index: 1,
            kind: PlayKind::Play,
            plays_at_rung: 1,
            response: &y,
            limits: &z,
            drive_in_force: &d,
            verdict: Some(&v),
            ..seed
        };
        let miss = call_whole(law.as_mut(), &s, &keys, &play).unwrap_err();
        assert_eq!(miss.fault, LawFault::BadOutput(rule), "{mode}");
        assert_eq!(miss.fault.reason(), mode);
    }
}

#[test]
fn mimo_twr_a_law_that_needs_the_whole_record_is_refused_a_split_one_and_a_call_over_the_cap() {
    // The built-in laws all accept a segmented call; a law that does not is
    // refused a split record by its manifest, with that reason.
    let file = WasmTwrMimoLawFactory::new(load("paired"), Vec::new(), BUDGET);
    let mut whole_only = file.manifest();
    assert!(whole_only.segmented);
    whole_only.segmented = false;
    let split = setup(2, 2, 1024, Some(256));
    let e = check_law_accepts(&whole_only, &split, LawKind::LawFile).unwrap_err();
    assert_eq!(e.rule, LawRule::LawSegmentingNotAccepted);
    assert!(e.message.contains("needs the whole record"), "{e}");
    // The same law unsplit is accepted.
    check_law_accepts(&whole_only, &setup(2, 2, 1024, None), LawKind::LawFile).unwrap();
    // A law file whose one call would carry more than the cap is refused
    // when the record is not split: 24 x 8 x 12 is 80 samples a frame, and
    // 2 x 32768 frames is over 4 194 304.
    let mut big = setup(2, 2, 1024, None);
    big.controls = 24;
    big.limits = 8;
    big.drives = 12;
    big.record_len = 1 << 16;
    big.shape = hertzforge_mimo_twr::MimoShape::MoreControlsThanDrives;
    let e = check_law_accepts(&file.manifest(), &big, LawKind::LawFile).unwrap_err();
    assert_eq!(e.rule, LawRule::LawFileOverCap);
    // The built-in is not held to the law-file cap.
    let builtin_manifest = builtin_factory("paired", &[]).unwrap().manifest();
    check_law_accepts(&builtin_manifest, &big, LawKind::Builtin).unwrap();
    // The factory refuses before anything is built.
    let e = file.build(&big).err().unwrap();
    assert!(e.to_string().contains("law_file_over_cap"), "{e}");
}

#[test]
fn mimo_twr_built_in_ids_resolve_only_in_this_world() {
    for id in ["matrix", "gradient", "paired"] {
        assert_eq!(builtin_id(id), Some(id));
        let f = hertzforge_mimo_twr_laws::resolve_builtin(id).unwrap();
        assert_eq!(f.kind(), LawKind::Builtin);
        assert_eq!(f.describe().id, id);
        assert!(f.describe().sha256.is_none());
    }
    let e = hertzforge_mimo_twr_laws::resolve_builtin("twr_correct")
        .err()
        .unwrap();
    assert!(e.to_string().contains("no MIMO TWR law"), "{e}");
    let e = hertzforge_mimo_twr_laws::resolve_builtin_with("matrix", &[number("gain", 5.0)])
        .err()
        .unwrap();
    assert!(e.to_string().contains("gain"), "{e}");
    // A law file is a law file: its factory's kind and descriptor say so.
    let f = WasmTwrMimoLawFactory::new(load("matrix"), Vec::new(), BUDGET);
    assert_eq!(f.kind(), LawKind::LawFile);
    let d = f.describe();
    assert_eq!(d.sha256.as_deref(), Some(d.id.as_str()));
    assert_eq!(d.params["gain"], 0.25);
    assert_eq!(
        hertzforge_mimo_twr_laws::resolve_builtin("matrix")
            .unwrap()
            .describe()
            .params,
        d.params,
        "the law file and the built-in state the same parameters and defaults"
    );
}

#[test]
fn mimo_twr_a_law_file_builds_for_a_setup_with_no_limit_channels() {
    // The core states a setup without limit channels with a limit response
    // of no lines; the law world needs the model's lines of 0 by drives.
    let mut s = setup(2, 2, 1024, None);
    s.limits = 0;
    s.model.limit_response = hertzforge_sdm::MatrixStack::zeros(0, 0, 2);
    s.model.limit_coherence.clear();
    s.limit_bounds.clear();
    s.validate().unwrap();
    let file = WasmTwrMimoLawFactory::new(load("matrix").clone(), vec![], BUDGET);
    let native = builtin_factory("matrix", &[]).unwrap();
    let r = reference(2, 1024);
    let seed = PlayInputs {
        play_index: 0,
        rung_db: -6.0,
        plays_at_rung: 0,
        kind: PlayKind::Seed,
        segment_index: 0,
        reference: &r,
        response: &[],
        limits: &[],
        drive_in_force: &[],
        limited: false,
        verdict: None,
    };
    let mut a = file.build(&s).unwrap();
    let mut b = native.build(&s).unwrap();
    let da = call_whole(a.as_mut(), &s, &declared(&file), &seed)
        .unwrap()
        .drive;
    let db = call_whole(b.as_mut(), &s, &declared(&native), &seed)
        .unwrap()
        .drive;
    let worst = da
        .iter()
        .zip(&db)
        .fold(0.0f64, |m, (x, y)| m.max((x - y).abs()));
    assert!(worst <= 1e-12, "{worst}");
}
