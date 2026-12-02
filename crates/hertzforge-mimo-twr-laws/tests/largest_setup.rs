//! A law file at the module's largest setup: 24 controls, 8 limit channels
//! and 12 drives on a record of 1 048 576 frames at 8192 Hz, the model on a
//! 0.5 Hz grid (8193 lines). One call of the whole record would carry
//! 80 x 1 048 576 samples, twenty times the per-call cap, so the record is
//! split into 63 half-overlapped segments of 32 768 frames and each seed and
//! iterate is 63 calls.
//!
//! The law's linear memory is measured (the law host's count of the
//! instance's memory, which only grows, so each reading is the most held so
//! far) against the figure the contracts state, `law_file_lowered_bytes`:
//! the model once and one call's records, about 70 MiB.
//!
//! - **Per call**: the largest call (80 x 32 768 samples) on a model of a few
//!   lines, so what is measured is the call's records and the law's working
//!   memory. It is held to the figure.
//! - **The whole setup**: the full model as well. The most is reached when
//!   the law is built, not on a call: the setup as the law reads it and the
//!   law math's own copy of the response (each law takes the model by
//!   reference and keeps its own) are held together while it is built. The
//!   calls after it add nothing. It is held to the figure plus that copy.

mod common;

use common::*;
use hertzforge_mimo_twr::limits::law_file_lowered_bytes;
use hertzforge_mimo_twr::{
    LimitBound, MimoShape, MimoTwrLawFactory, Model, PlayInputs, PlayKind, Segmenting, Setup,
    Tolerance, LAW_FILE_SAMPLE_CAP,
};
use hertzforge_mimo_twr_laws::call_whole;
use hertzforge_mimo_twr_laws::choice::builtin_factory;
use hertzforge_mimo_twr_laws::wasm::WasmTwrMimoLawFactory;
use hertzforge_sdm::{MatrixStack, C64};
use std::time::{Duration, Instant};

const N: usize = 24;
const L: usize = 8;
const M: usize = 12;
const RECORD: usize = 1 << 20;
const LINES: usize = 8193;
const SEGMENT: usize = 32_768;
const FS: f64 = 8192.0;

/// The largest sizes on a model of `lines` lines over a record of `record`
/// frames in segments of [`SEGMENT`], the band 20 Hz to `band_hi_hz`.
fn largest(lines: usize, record: usize, band_hi_hz: f64) -> Setup {
    let df = FS / (2 * (lines - 1)) as f64;
    let mut data = Vec::with_capacity(lines * N * M);
    for k in 0..lines {
        let f = k as f64 * df;
        for i in 0..N {
            for j in 0..M {
                let near = if i % M == j { 1.0 } else { 0.2 };
                let ph = -2.0 * std::f64::consts::PI * f * 1e-3 * (1 + (i + j) % 5) as f64;
                data.push(C64::from_polar(near, ph));
            }
        }
    }
    let seg = Segmenting {
        segment_len: SEGMENT,
        overlap: SEGMENT / 2,
        count: 2 * record / SEGMENT - 1,
    };
    Setup {
        controls: N,
        drives: M,
        limits: L,
        fs_hz: FS,
        record_len: record,
        section_start: 0,
        section_len: record,
        shape: MimoShape::MoreControlsThanDrives,
        // A narrow band keeps the run short; the memory does not depend on
        // it (the records and the model are whole either way).
        band_lo_hz: 20.0,
        band_hi_hz,
        drive_ceiling_v: vec![10.0; M],
        model: Model {
            grid_df_hz: df,
            response: MatrixStack::from_vec(lines, N, M, data).unwrap(),
            limit_response: MatrixStack::from_vec(
                lines,
                L,
                M,
                vec![C64::new(0.3, 0.0); lines * L * M],
            )
            .unwrap(),
            coherence: vec![0.95; N * lines],
            limit_coherence: vec![0.95; L * lines],
            trusted: vec![true; N * lines],
            coherence_floor: Some(0.8),
            condition: vec![2.0; lines],
        },
        identification_level_db: Some(-20.0),
        weights: vec![1.0; N],
        limit_bounds: vec![
            LimitBound {
                peak: Some(50.0),
                running_rms: None,
                rms_window_s: 0.1,
            };
            L
        ],
        tolerance: Tolerance {
            gate_pct: vec![10.0; N],
            envelope_alarm_frac: 0.2,
            envelope_abort_frac: 0.4,
        },
        ladder_db: vec![-6.0, 0.0],
        segmenting: Some(seg),
    }
}

fn tone(channels: usize, record: usize, hz: f64, amp: f64) -> Vec<f64> {
    (0..channels * record)
        .map(|x| {
            let (c, k) = (x / record, x % record);
            amp * (2.0 * std::f64::consts::PI * (hz + c as f64) * k as f64 / FS).sin()
        })
        .collect()
}

fn mib(b: usize) -> f64 {
    b as f64 / (1u64 << 20) as f64
}

/// The memory of law `id` on `s`: built, after a seed, after an iterate,
/// bytes, each of the whole record through the segmented call.
fn measure(id: &str, s: &Setup) -> [usize; 3] {
    let record = s.record_len;
    let r = tone(N, record, 30.0, 1.0);
    let y = tone(N, record, 30.0, 0.7);
    let z = tone(L, record, 30.0, 0.2);
    let d = tone(M, record, 30.0, 0.05);
    let v = verdict(N);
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
    let play = PlayInputs {
        play_index: 1,
        plays_at_rung: 1,
        kind: PlayKind::Play,
        response: &y,
        limits: &z,
        drive_in_force: &d,
        verdict: Some(&v),
        ..seed
    };
    let f = WasmTwrMimoLawFactory::new(load(id), Vec::new(), Duration::from_secs(60));
    let keys = f.manifest().values;
    let t0 = Instant::now();
    let mut law = f.build_file(s).unwrap();
    let built = law.instance().memory_bytes();
    let t1 = Instant::now();
    let a = call_whole(&mut law, s, &keys, &seed).unwrap();
    let after_seed = law.instance().memory_bytes();
    let t2 = Instant::now();
    let b = call_whole(&mut law, s, &keys, &play).unwrap();
    let after_iterate = law.instance().memory_bytes();
    let t3 = Instant::now();
    let count = s.segment_count();
    assert_eq!((a.segments.len(), b.drive.len()), (count, M * record));
    assert!(b.drive.iter().all(|x| x.is_finite()));
    println!(
        "{id}, {} lines, {count} calls of {SEGMENT} frames: linear memory {:.1} MiB built, \
         {:.1} MiB after the seed, {:.1} MiB after an iterate; build {:.2} s, seed {:.2} s, \
         iterate {:.2} s",
        s.lines(),
        mib(built),
        mib(after_seed),
        mib(after_iterate),
        (t1 - t0).as_secs_f64(),
        (t2 - t1).as_secs_f64(),
        (t3 - t2).as_secs_f64(),
    );
    [built, after_seed, after_iterate]
}

#[test]
fn mimo_twr_a_law_file_at_the_largest_setup_stays_within_its_memory_figure() {
    assert_eq!(
        Segmenting::for_law_file(N, L, M, RECORD),
        Some(Segmenting {
            segment_len: SEGMENT,
            overlap: SEGMENT / 2,
            count: 63
        })
    );
    const _: () = assert!(80 * SEGMENT <= LAW_FILE_SAMPLE_CAP);
    let figure = law_file_lowered_bytes(N, L, M, LINES, SEGMENT);
    println!(
        "the contracts' figure: {figure} bytes ({:.1} MiB), the model and one call",
        mib(figure)
    );
    // Per call: the largest call, three of them, on a model of 17 lines (the
    // band holds one of its lines, which `paired` needs for its floor).
    for id in ["matrix", "gradient", "paired"] {
        let [_, _, most] = measure(id, &largest(17, 1 << 16, 300.0));
        assert!(
            most <= figure,
            "{id}: {most} bytes over the figure of {figure}"
        );
    }
    // The whole setup, with the default law.
    let s = largest(LINES, RECORD, 60.0);
    assert_eq!(s.segment_count(), 63);
    let [built, _, most] = measure("matrix", &s);
    let law_copy = N * M * LINES * 16;
    println!(
        "matrix at the whole setup: {most} bytes ({:.1} MiB) against the figure plus the law's \
         copy of the response, {} bytes ({:.1} MiB)",
        mib(most),
        figure + law_copy,
        mib(figure + law_copy)
    );
    assert_eq!(most, built, "the calls add nothing over the build");
    assert!(most <= figure + law_copy);
}

/// The value `key` of a whole-record call, summed over its segments.
fn summed(a: &hertzforge_mimo_twr_laws::segment::WholeAnswer, key: &str) -> f64 {
    a.segments
        .iter()
        .flat_map(|s| s.values.iter())
        .filter(|v| v.key == key)
        .map(|v| v.value)
        .sum()
}

/// `matrix` on the regular model over 20 to 2000 Hz, where the record lines
/// fall on 0.25 Hz and so take in 1317.75 Hz, a line whose matrix the shared
/// decomposition takes natively only on its second try: natively and as its
/// law file, one call of 32 768 frames gives the same drive on a seed and an
/// iterate with every line of the band corrected; natively, the whole setup
/// (1 048 576 frames in 63 segments) seeds and iterates.
#[test]
fn mimo_twr_matrix_takes_every_line_of_the_regular_model_natively_and_as_a_law_file() {
    let run = |law: &mut dyn hertzforge_mimo_twr::MimoTwrLaw, s: &Setup, keys: &[String]| {
        let record = s.record_len;
        let r = tone(N, record, 1317.75, 1.0);
        let y = tone(N, record, 1317.75, 0.7);
        let z = tone(L, record, 1317.75, 0.2);
        let d = tone(M, record, 1317.75, 0.05);
        let v = verdict(N);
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
        let play = PlayInputs {
            play_index: 1,
            plays_at_rung: 1,
            kind: PlayKind::Play,
            response: &y,
            limits: &z,
            drive_in_force: &d,
            verdict: Some(&v),
            ..seed
        };
        let a = call_whole(law, s, keys, &seed).unwrap_or_else(|e| panic!("the seed: {e}"));
        let b = call_whole(law, s, keys, &play).unwrap_or_else(|e| panic!("the iterate: {e}"));
        [a, b]
    };
    // 20 to 2000 Hz on 0.25 Hz lines.
    let band_lines = 7921.0;
    let mut one = largest(LINES, SEGMENT, 2000.0);
    one.segmenting = None;
    let native = builtin_factory("matrix", &[]).unwrap();
    let keys = native.manifest().values;
    let mut law = native.build(&one).unwrap();
    let n = run(law.as_mut(), &one, &keys);
    let file = WasmTwrMimoLawFactory::new(load("matrix"), Vec::new(), Duration::from_secs(600));
    let mut law = file.build_file(&one).unwrap();
    let f = run(&mut law, &one, &keys);
    for (k, (a, b)) in ["seed", "iterate"].iter().zip(n.iter().zip(&f)) {
        let worst = diff(&a.drive, &b.drive);
        println!(
            "{k}: native and law file drives within {worst:e} V; lines corrected {} and {}",
            summed(a, "corrected_lines"),
            summed(b, "corrected_lines")
        );
        assert!(worst <= 1e-12, "{k}: {worst:e}");
        assert_eq!(summed(a, "corrected_lines"), band_lines, "{k}");
        assert_eq!(summed(b, "corrected_lines"), band_lines, "{k}");
    }
    let whole = largest(LINES, RECORD, 2000.0);
    assert_eq!(whole.segment_count(), 63);
    let mut law = native.build(&whole).unwrap();
    let t0 = Instant::now();
    let w = run(law.as_mut(), &whole, &keys);
    println!(
        "native, the whole setup: seed and iterate of 63 segments in {:.1} s, lines corrected {} \
         and {}",
        t0.elapsed().as_secs_f64(),
        summed(&w[0], "corrected_lines"),
        summed(&w[1], "corrected_lines")
    );
    assert_eq!(summed(&w[0], "corrected_lines"), 63.0 * band_lines);
    assert!(w[1].drive.iter().all(|x| x.is_finite()));
}

/// `followed` at the largest sizes with the band 20 to 2 000 Hz (3 961 grid
/// lines; what it holds between plays grows with the band): the seed and two
/// plays at one rung, so the second forms the two-play sums over the
/// segments whose last-play spectra it keeps. It holds its moved model, the
/// last play's spectra of at most 8 segments and the play's sums, which the
/// law math states as `held_bytes`; the law file's linear memory must stay
/// under the 256 MiB cap.
///
/// The record is 262 144 frames (15 segments), not 1 048 576 (63): past 8
/// segments what the law holds does not grow with the record (asserted
/// below) and each call's records are one segment's either way, so the
/// memory is the same at a quarter of the time. Measured once at 1 048 576
/// frames on the regular model: 182.4 MiB, as here, in 324 s.
#[test]
fn mimo_twr_followed_s_law_file_at_the_largest_setup_stays_under_the_memory_cap() {
    use hertzforge_law_sdk::twr_mimo::math::followed::{held_bytes, HOLD_BUDGET_BYTES};
    const CAP: usize = 256 << 20;
    const RECORD: usize = 1 << 18;
    let s = largest(LINES, RECORD, 2000.0);
    let count = s.segment_count();
    assert_eq!(count, 15);
    let held_at = |count: usize| {
        held_bytes(
            N,
            M,
            LINES,
            s.model.grid_df_hz,
            FS,
            (20.0, 2000.0),
            SEGMENT,
            count,
        )
    };
    let held = held_at(count);
    assert_eq!(held, held_at(63), "the same hold as at 1 048 576 frames");
    assert!(held <= HOLD_BUDGET_BYTES);
    let figure = law_file_lowered_bytes(N, L, M, LINES, SEGMENT);
    let r = tone(N, RECORD, 30.0, 1.0);
    let y = tone(N, RECORD, 30.0, 0.7);
    let z = tone(L, RECORD, 30.0, 0.2);
    let d = tone(M, RECORD, 30.0, 0.05);
    let v = verdict(N);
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
    let f = WasmTwrMimoLawFactory::new(load("followed"), Vec::new(), Duration::from_secs(120));
    let keys = f.manifest().values;
    let t0 = Instant::now();
    let mut law = f.build_file(&s).unwrap();
    let built = law.instance().memory_bytes();
    let mut readings = vec![built];
    let mut out = call_whole(&mut law, &s, &keys, &seed).unwrap();
    readings.push(law.instance().memory_bytes());
    for k in 0..2u32 {
        // The second play's drive differs from the first's, so the two-play
        // sums are formed.
        let dk: Vec<f64> = d.iter().map(|x| x * (1.0 + 0.5 * k as f64)).collect();
        let play = PlayInputs {
            play_index: k as u64 + 1,
            plays_at_rung: k + 1,
            kind: PlayKind::Play,
            response: &y,
            limits: &z,
            drive_in_force: &dk,
            verdict: Some(&v),
            ..seed
        };
        out = call_whole(&mut law, &s, &keys, &play).unwrap();
        readings.push(law.instance().memory_bytes());
    }
    let secs = t0.elapsed().as_secs_f64();
    assert_eq!(out.segments.len(), count);
    assert!(out.drive.iter().all(|x| x.is_finite()));
    let moved: Vec<_> = out
        .segments
        .last()
        .unwrap()
        .values
        .iter()
        .filter(|v| v.key.ends_with("_play_lines"))
        .map(|v| format!("{} {}", v.key, v.value))
        .collect();
    let most = *readings.iter().max().unwrap();
    println!(
        "followed, 24 x 12 x 8, {RECORD} frames in {count} calls of {SEGMENT}, band 20 to 2000 Hz: \
         holds {:.1} MiB between plays (budget {} MiB); linear memory {} MiB built, after the \
         seed and two plays; the most {:.1} MiB against the cap of 256 MiB; {:.1} s in all; \
         the last play moved: {}",
        mib(held),
        HOLD_BUDGET_BYTES >> 20,
        readings
            .iter()
            .map(|b| format!("{:.1}", mib(*b)))
            .collect::<Vec<_>>()
            .join(", "),
        mib(most),
        secs,
        moved.join(", ")
    );
    println!(
        "the contracts' figure {:.1} MiB plus the hold {:.1} MiB: {:.1} MiB",
        mib(figure),
        mib(held),
        mib(figure + held)
    );
    assert!(most <= CAP, "{most} bytes over the cap");
}

/// `tempered` at the largest setup with the band 20 to 2 000 Hz: the seed
/// and three plays at one rung, the third a worse drive than the second so
/// bands step back. Each of the 63 segments keeps its own rule (the step
/// factor and last error of each grid line, the best error and best drive of
/// each third-octave band), which the law math states as `held_bytes`; the
/// law file's linear memory must stay under the 256 MiB cap. Unlike
/// `followed`'s, its hold grows with the count of segments, so it is run at
/// the whole record of 1 048 576 frames. Measured once at `followed`'s
/// quarter record (262 144 frames, 15 segments): it holds 23.6 MiB and its
/// most is 101.2 MiB, 70.5 MiB under the whole record's, so the quarter
/// would not test the cap.
#[test]
fn mimo_twr_tempered_s_law_file_at_the_largest_setup_stays_under_the_memory_cap() {
    use hertzforge_law_sdk::twr_mimo::math::tempered::{held_bytes, HOLD_BUDGET_BYTES};
    const CAP: usize = 256 << 20;
    let mut s = largest(LINES, RECORD, 2000.0);
    // Each element moved by up to 5 percent, as for `followed`: the regular
    // model has a line on which the shared singular value decomposition does
    // not converge in the native build.
    let mut data = s.model.response.data().to_vec();
    for (x, v) in data.iter_mut().enumerate() {
        *v *= 1.0 + 0.05 * (0.7 * x as f64).sin();
    }
    s.model.response = MatrixStack::from_vec(LINES, N, M, data).unwrap();
    let count = s.segment_count();
    assert_eq!(count, 63);
    let held = held_bytes(M, LINES, FS, (20.0, 2000.0), SEGMENT, count);
    assert!(held <= HOLD_BUDGET_BYTES);
    let figure = law_file_lowered_bytes(N, L, M, LINES, SEGMENT);
    let r = tone(N, RECORD, 30.0, 1.0);
    let z = tone(L, RECORD, 30.0, 0.2);
    let d = tone(M, RECORD, 30.0, 0.05);
    let v = verdict(N);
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
    let f = WasmTwrMimoLawFactory::new(load("tempered"), Vec::new(), Duration::from_secs(120));
    let keys = f.manifest().values;
    let t0 = Instant::now();
    let mut law = f.build_file(&s).unwrap();
    let built = law.instance().memory_bytes();
    let mut readings = vec![built];
    let mut out = call_whole(&mut law, &s, &keys, &seed).unwrap();
    readings.push(law.instance().memory_bytes());
    // The response 0.7, 0.9 and 0.4 of the reference: the error falls, then
    // rises past the step back.
    for (k, a) in [0.7, 0.9, 0.4].into_iter().enumerate() {
        let y = tone(N, RECORD, 30.0, a);
        let play = PlayInputs {
            play_index: k as u64 + 1,
            plays_at_rung: k as u32 + 1,
            kind: PlayKind::Play,
            response: &y,
            limits: &z,
            drive_in_force: &d,
            verdict: Some(&v),
            ..seed
        };
        out = call_whole(&mut law, &s, &keys, &play).unwrap();
        readings.push(law.instance().memory_bytes());
    }
    let secs = t0.elapsed().as_secs_f64();
    assert_eq!(out.segments.len(), count);
    assert!(out.drive.iter().all(|x| x.is_finite()));
    let back: f64 = out
        .segments
        .iter()
        .flat_map(|g| g.values.iter())
        .filter(|v| v.key == "step_back_bands")
        .map(|v| v.value)
        .sum();
    let most = *readings.iter().max().unwrap();
    println!(
        "tempered, 24 x 12 x 8, {RECORD} frames in {count} calls of {SEGMENT}, band 20 to 2000 \
         Hz: holds {:.1} MiB between plays (budget {} MiB); linear memory {} MiB built, after \
         the seed and three plays; the most {:.1} MiB against the cap of 256 MiB; {:.1} s in \
         all; bands stepped back on the last play, over all segments: {back}",
        mib(held),
        HOLD_BUDGET_BYTES >> 20,
        readings
            .iter()
            .map(|b| format!("{:.1}", mib(*b)))
            .collect::<Vec<_>>()
            .join(", "),
        mib(most),
        secs,
    );
    println!(
        "the contracts' figure {:.1} MiB plus the law's copy of the response {:.1} MiB plus the \
         hold {:.1} MiB: {:.1} MiB",
        mib(figure),
        mib(N * M * LINES * 16),
        mib(held),
        mib(figure + N * M * LINES * 16 + held)
    );
    assert!(back > 0.0, "bands stepped back");
    assert!(most <= CAP, "{most} bytes over the cap");
}
