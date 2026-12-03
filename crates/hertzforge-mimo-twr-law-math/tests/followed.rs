//! `followed` beside `matrix`: at an update ratio of 0 it is `matrix`, whole
//! and segmented; under a segmented call it moves its model once per play,
//! after the last segment; its noise base is the whole reference's however
//! the record is split; on a structure softer than its identification it is
//! run beside `matrix` for eight plays, whole and segmented, and the errors
//! printed; and it refuses a setup it could not hold.

mod common;

use common::*;
use hertzforge_mimo_twr_law_math::followed::{
    check_hold, held_bytes, pairs_segment, FollowedLaw, FollowedParams, Span, HOLD_BUDGET_BYTES,
    PAIR_SEGMENTS,
};
use hertzforge_mimo_twr_law_math::matrix::MatrixLaw;
use hertzforge_mimo_twr_law_math::segment::SegmentPlan;
use hertzforge_mimo_twr_law_math::{Context, Model, RecordLaw, Step};
use std::f64::consts::TAU;

const FS: f64 = 2048.0;
const NR: usize = 16_384;
const BAND: (f64, f64) = (20.0, 900.0);

fn ctx(n: usize) -> Context {
    Context {
        fs_hz: FS,
        band_hz: BAND,
        weights: vec![1.0; n],
    }
}

/// The identification: the nominal structure on a 1 Hz grid.
fn nominal() -> Structure {
    Structure::seeded(41, 4, 4, 6, 40.0, 700.0, 0.0)
}

/// The structure under test: every mode 2 percent lower than identified.
fn softer() -> Structure {
    let mut s = nominal();
    for md in &mut s.modes {
        md.f_hz *= 0.98;
    }
    s
}

fn model() -> Model {
    nominal().model(1.0, 1025)
}

fn whole_seed(law: &mut FollowedLaw, r: &[f64]) -> Step {
    law.seed(r, Span::WHOLE).unwrap()
}

/// One seed or iterate of `law` over `plan`'s segments, joined as the law
/// host joins them, keeping the band ([`SegmentPlan::join_in_band`]).
fn segmented(
    law: &mut FollowedLaw,
    plan: &SegmentPlan,
    r: &[f64],
    play: Option<(&[f64], &[f64], f64)>,
) -> (Vec<f64>, Vec<bool>) {
    let (n, m) = (law.controls(), law.drives());
    let count = plan.count();
    let mut parts = Vec::new();
    let mut moved = Vec::new();
    for s in 0..count {
        let span = Span { index: s, count };
        let rs = plan.split(r, n, s).unwrap();
        match play {
            None => parts.push(law.seed(&rs, span).unwrap().drive),
            Some((y, d, rung)) => {
                let out = law
                    .iterate(
                        &rs,
                        &plan.split(y, n, s).unwrap(),
                        &plan.split(d, m, s).unwrap(),
                        rung,
                        span,
                    )
                    .unwrap();
                moved.push(out.update.moved);
                parts.push(out.step.drive);
            }
        }
    }
    (plan.join_in_band(&parts, m, FS, BAND).unwrap(), moved)
}

#[test]
fn mimo_twr_followed_at_an_update_ratio_of_zero_is_matrix() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(5, 4, NR, FS, (30.0, 800.0), 256, 512);
    let params = FollowedParams {
        update_ratio: 0.0,
        ..FollowedParams::default()
    };
    let matrix = MatrixLaw::new(&model, &ctx, params.matrix()).unwrap();
    let mut law = FollowedLaw::new(&model, &ctx, params).unwrap();
    let d0 = whole_seed(&mut law, &r);
    assert_eq!(d0, matrix.seed(&r).unwrap());
    let y = softer().respond(FS, &d0.drive, NR);
    let out = law.iterate(&r, &y, &d0.drive, -6.0, Span::WHOLE).unwrap();
    assert_eq!(out.step, matrix.iterate(&r, &y, &d0.drive).unwrap());
    assert!(!out.update.moved);
    let plan = SegmentPlan::new(NR, 4096).unwrap();
    let (seg, moved) = segmented(&mut law, &plan, &r, Some((&y, &d0.drive, -6.0)));
    let theirs = hertzforge_mimo_twr_law_math::segment::iterate_segmented(
        &matrix, &ctx, &plan, &r, &y, &d0.drive,
    )
    .unwrap();
    assert_eq!(seg, theirs.drive);
    assert!(moved.iter().all(|m| !m));
}

#[test]
fn mimo_twr_followed_moves_its_model_after_the_last_segment_of_a_play() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(6, 4, NR, FS, (30.0, 800.0), 256, 512);
    let plan = SegmentPlan::new(NR, 4096).unwrap();
    let mut law = FollowedLaw::new(&model, &ctx, FollowedParams::default()).unwrap();
    let matrix = MatrixLaw::new(&model, &ctx, FollowedParams::default().matrix()).unwrap();
    let (d0, _) = segmented(&mut law, &plan, &r, None);
    let y = softer().respond(FS, &d0, NR);
    let before = law.band_model().1.to_vec();
    let (d1, moved) = segmented(&mut law, &plan, &r, Some((&y, &d0, -6.0)));
    let count = plan.count();
    assert_eq!(moved.len(), count);
    assert_eq!(
        moved,
        (0..count).map(|s| s + 1 == count).collect::<Vec<_>>(),
        "moved after the last segment only"
    );
    // Every segment of the first play was corrected through the
    // identification: the joined drive is `matrix`'s.
    let theirs =
        hertzforge_mimo_twr_law_math::segment::iterate_segmented(&matrix, &ctx, &plan, &r, &y, &d0)
            .unwrap();
    assert_eq!(d1, theirs.drive);
    let changed = law
        .band_model()
        .1
        .iter()
        .zip(&before)
        .filter(|(a, b)| a != b)
        .count();
    println!("segmented: {changed} model elements moved after the first play");
    assert!(changed > 0);
}

#[test]
fn mimo_twr_followed_takes_its_noise_from_the_whole_reference_however_it_is_split() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(7, 4, NR, FS, (30.0, 800.0), 256, 512);
    let mut whole = FollowedLaw::new(&model, &ctx, FollowedParams::default()).unwrap();
    whole_seed(&mut whole, &r);
    let want = 1e-3 * rms(&r);
    assert!((whole.noise_sigma() - want).abs() <= 1e-15 * want);
    let mut split = FollowedLaw::new(&model, &ctx, FollowedParams::default()).unwrap();
    segmented(&mut split, &SegmentPlan::new(NR, 2048).unwrap(), &r, None);
    let d = (split.noise_sigma() - want).abs() / want;
    println!("noise sigma, 15 segments against whole: {d:e}");
    assert!(d < 1e-12, "{d:e}");
}

/// One drive from the law: the seed with none, else from the play of a
/// response and a drive.
type Call<'a> = dyn FnMut(Option<(&[f64], &[f64])>) -> Vec<f64> + 'a;

/// Eight plays at full level on the softer structure; the worst control's
/// error after each, percent.
fn eight_plays(law: &mut Call, r: &[f64]) -> Vec<f64> {
    let s = softer();
    let mut d = law(None);
    let mut worst = Vec::new();
    for _ in 0..8 {
        let y = s.respond(FS, &d, NR);
        worst.push(error_pct(r, &y, 4).into_iter().fold(0.0, f64::max));
        d = law(Some((&y, &d)));
    }
    worst
}

#[test]
fn mimo_twr_followed_beside_matrix_on_a_structure_softer_than_identified() {
    let (model, ctx) = (model(), ctx(4));
    let r = reference(8, 4, NR, FS, (30.0, 800.0), 256, 512);
    let p = FollowedParams::default();
    let matrix = MatrixLaw::new(&model, &ctx, p.matrix()).unwrap();
    let m_err = eight_plays(
        &mut |play| match play {
            None => matrix.seed(&r).unwrap().drive,
            Some((y, d)) => matrix.iterate(&r, y, d).unwrap().drive,
        },
        &r,
    );
    let mut law = FollowedLaw::new(&model, &ctx, p).unwrap();
    let f_err = eight_plays(
        &mut |play| match play {
            None => law.seed(&r, Span::WHOLE).unwrap().drive,
            Some((y, d)) => law.iterate(&r, y, d, 0.0, Span::WHOLE).unwrap().step.drive,
        },
        &r,
    );
    let plan = SegmentPlan::new(NR, 4096).unwrap();
    let mut seg = FollowedLaw::new(&model, &ctx, p).unwrap();
    let s_err = eight_plays(
        &mut |play| match play {
            None => segmented(&mut seg, &plan, &r, None).0,
            Some((y, d)) => segmented(&mut seg, &plan, &r, Some((y, d, 0.0))).0,
        },
        &r,
    );
    let show = |v: &[f64]| {
        v.iter()
            .map(|x| format!("{x:.2}"))
            .collect::<Vec<_>>()
            .join(" ")
    };
    println!("worst control's error by play, percent, modes 2 % under the identification:");
    println!("  matrix:               {}", show(&m_err));
    println!("  followed, whole:      {}", show(&f_err));
    println!("  followed, 7 segments: {}", show(&s_err));
    assert_eq!(m_err[0], f_err[0], "the same first drive");
    assert!(f_err.iter().chain(&s_err).all(|e| e.is_finite()));
}

#[test]
fn mimo_twr_followed_refuses_a_setup_it_cannot_hold() {
    // The largest setup: 24 controls by 12 drives, a 0.5 Hz grid at
    // 8 192 Hz (8 193 lines), the band 20 to 2 000 Hz, segments of 32 768
    // frames as the law-file cap gives at 8 limit channels.
    let band = (20.0, 2000.0);
    let at = |record: usize| {
        let count = 2 * record / 32_768 - 1;
        (
            held_bytes(24, 12, 8193, 0.5, 8192.0, band, 32_768, count),
            check_hold(24, 12, 8193, 0.5, 8192.0, band, 32_768, count),
        )
    };
    let mib = |b: usize| b as f64 / (1u64 << 20) as f64;
    for record in [131_072, 262_144, 524_288, 1_048_576] {
        let (b, ok) = at(record);
        println!(
            "24 x 12, {record} frames in segments: holds {:.1} MiB between plays ({})",
            mib(b),
            if ok.is_ok() { "accepted" } else { "refused" }
        );
        assert!(ok.is_ok(), "{record} frames in segments");
    }
    // What is held stops growing once the record has more segments than
    // the two-play estimate keeps.
    assert_eq!(at(262_144).0, at(1_048_576).0);
    // The whole record of 1 048 576 frames in one call (a native law could
    // be asked for it) would hold every band line of the last play.
    let whole = held_bytes(24, 12, 8193, 0.5, 8192.0, band, 1 << 20, 1);
    println!(
        "24 x 12, 1048576 frames in one call: holds {:.1} MiB",
        mib(whole)
    );
    assert!(whole > HOLD_BUDGET_BYTES);
    let refused = check_hold(24, 12, 8193, 0.5, 8192.0, band, 1 << 20, 1).unwrap_err();
    assert_eq!(refused.name(), "segment");
    assert!(refused.to_string().contains("followed would hold"));
}

#[test]
fn mimo_twr_followed_holds_the_spectra_of_at_most_eight_segments_spread_over_the_record() {
    for count in 1..=PAIR_SEGMENTS {
        assert!((0..count).all(|s| pairs_segment(s, count)));
    }
    for count in [9, 15, 31, 63] {
        let held: Vec<usize> = (0..count).filter(|&s| pairs_segment(s, count)).collect();
        println!("{count} segments: {held:?}");
        assert_eq!(held.len(), PAIR_SEGMENTS);
        assert_eq!(held[0], 0);
        assert!(*held.last().unwrap() >= count - count / PAIR_SEGMENTS - 1);
    }
}

#[test]
fn mimo_twr_followed_puts_new_lines_on_the_model_and_refuses_values_not_finite() {
    use hertzforge_mimo_twr_law_math::model::ModelGrid;
    let model = nominal().model(4.0, 257);
    let other = softer().model(4.0, 257);
    let size = 16;
    let mut grid = ModelGrid::new(&model).unwrap();
    let at = |g: &ModelGrid, k: usize| {
        let mut out = vec![hertzforge_mimo_twr_law_math::C64::new(0.0, 0.0); size];
        g.response_on_grid(k, &mut out);
        out
    };
    let before: Vec<_> = (0..257).map(|k| at(&grid, k)).collect();
    let new = &other.response[10 * size..20 * size];
    let mut bad = new.to_vec();
    bad[3].re = f64::NAN;
    assert_eq!(
        grid.replace_lines(10, &bad).unwrap_err().name(),
        "non_finite"
    );
    assert!(grid.replace_lines(250, new).is_err(), "past the grid's end");
    assert!((0..257).all(|k| at(&grid, k) == before[k]), "unchanged");
    grid.replace_lines(10, new).unwrap();
    let mut worst = 0.0f64;
    for k in 0..257 {
        let want: &[_] = if (10..20).contains(&k) {
            &new[(k - 10) * size..(k - 9) * size]
        } else {
            &before[k]
        };
        for (a, b) in at(&grid, k).iter().zip(want) {
            worst = worst.max((a - b).norm() / b.norm().max(1e-300));
        }
    }
    println!("lines put on the grid, worst relative difference: {worst:e}");
    assert!(worst < 1e-12, "{worst:e}");
}

#[test]
fn mimo_twr_followed_does_not_move_its_model_where_the_play_has_no_drive() {
    // A reference of three tones per control: most grid lines in the band
    // carry no drive, so the play's spectra there are rounding alone.
    let (model, ctx) = (model(), ctx(4));
    let r: Vec<f64> = (0..4 * NR)
        .map(|x| {
            let (c, k) = (x / NR, x % NR);
            let t = k as f64 / FS;
            [101.0, 333.0, 517.0]
                .iter()
                .map(|f| (TAU * (f + 7.0 * c as f64) * t).sin())
                .sum::<f64>()
        })
        .collect();
    let mut law = FollowedLaw::new(&model, &ctx, FollowedParams::default()).unwrap();
    let (g0, before) = law.band_model();
    let before = before.to_vec();
    let largest =
        |h: &[hertzforge_mimo_twr_law_math::C64]| h.iter().fold(0.0f64, |a, v| a.max(v.norm()));
    let d = law.seed(&r, Span::WHOLE).unwrap().drive;
    let y = softer().respond(FS, &d, NR);
    let out = law.iterate(&r, &y, &d, -6.0, Span::WHOLE).unwrap();
    let after = law.band_model().1;
    println!(
        "tones only: one-play estimate on {} of {} band grid lines (from grid line {g0}); the \
         model's largest element {:.3e} before, {:.3e} after",
        out.update.one_play_lines,
        before.len() / 16,
        largest(&before),
        largest(after)
    );
    assert!(out.update.one_play_lines < 20, "{:?}", out.update);
    assert!(largest(after) <= 2.0 * largest(&before));
}

/// The one-play estimate leaves out a control's row on a grid line where
/// that control's coherence in the play is under the trust floor, and the
/// floor is the setup's coherence floor where the setup states one: noise on
/// the response spreads the controls' coherence in the play, so a lower
/// floor moves more of the model and a higher one less. Unstated, the floor
/// is 0.8 and the law is the one built at 0.8; a floor that is not a number
/// from 0 up to under 1 is refused by name.
#[test]
fn mimo_twr_followed_s_one_play_estimate_follows_the_setup_s_coherence_floor() {
    use hertzforge_mimo_twr_law_math::followed::DEFAULT_TRUST_FLOOR;
    let (model, ctx) = (model(), ctx(4));
    let (n, m) = (4, 4);
    let r = reference(9, n, NR, FS, (30.0, 800.0), 256, 512);
    let build = |floor: Option<f64>| {
        let law = FollowedLaw::new(&model, &ctx, FollowedParams::default()).unwrap();
        match floor {
            Some(f) => law.with_trust_floor(f).unwrap(),
            None => law,
        }
    };
    let probe = build(None);
    assert_eq!(probe.trust_floor(), DEFAULT_TRUST_FLOOR);
    assert_eq!(DEFAULT_TRUST_FLOOR, 0.8);
    let before = probe.band_model().1.to_vec();
    let d = build(None).seed(&r, Span::WHOLE).unwrap().drive;
    let mut y = softer().respond(FS, &d, NR);
    let mut rng = Rng::new(17);
    let sigma = 0.3 * rms(&y);
    for v in &mut y {
        *v += sigma * rng.normal();
    }
    // The model after one play at the floor, and which (grid line, control)
    // rows moved.
    let play = |floor: Option<f64>| {
        let mut law = build(floor);
        law.seed(&r, Span::WHOLE).unwrap();
        let out = law.iterate(&r, &y, &d, -6.0, Span::WHOLE).unwrap();
        assert!(out.update.moved);
        let after = law.band_model().1.to_vec();
        let rows: Vec<bool> = after
            .chunks(m)
            .zip(before.chunks(m))
            .map(|(a, b)| a != b)
            .collect();
        (after, rows, out.step.drive)
    };
    let (unstated, _, drive_unstated) = play(None);
    let (at_08, rows_08, drive_08) = play(Some(0.8));
    assert_eq!(unstated, at_08, "unstated is 0.8");
    assert_eq!(drive_unstated, drive_08);
    let count = |rows: &[bool]| rows.iter().filter(|x| **x).count();
    let (low, rows_low, drive_low) = play(Some(0.5));
    let (high, rows_high, drive_high) = play(Some(0.95));
    // The step is taken through the moved model, so the drive changes too.
    assert_ne!(drive_low, drive_08);
    assert_ne!(drive_high, drive_08);
    println!(
        "rows of the band's model moved by one play (of {}): floor 0.5 {}, 0.8 {}, 0.95 {}",
        rows_08.len(),
        count(&rows_low),
        count(&rows_08),
        count(&rows_high)
    );
    assert!(
        count(&rows_low) > count(&rows_08),
        "a lower floor moves more"
    );
    assert!(
        count(&rows_08) > count(&rows_high),
        "a higher floor moves less"
    );
    // A row moved at a floor is moved, by the same amount, at every lower
    // floor; one not moved keeps the identification's value.
    for (lo, hi, a, b) in [
        (&rows_low, &rows_08, &low, &at_08),
        (&rows_08, &rows_high, &at_08, &high),
    ] {
        for (i, (l, h)) in lo.iter().zip(hi.iter()).enumerate() {
            assert!(!h || *l, "row {i}");
            if *h {
                assert_eq!(a[i * m..(i + 1) * m], b[i * m..(i + 1) * m], "row {i}");
            }
        }
    }
    assert_eq!(n * (before.len() / (n * m)), rows_08.len());
    for bad in [f64::NAN, -0.1, 1.0, 1.5] {
        let e = FollowedLaw::new(&model, &ctx, FollowedParams::default())
            .unwrap()
            .with_trust_floor(bad)
            .err()
            .unwrap();
        assert_eq!(e.name(), "model", "{bad}");
    }
}
