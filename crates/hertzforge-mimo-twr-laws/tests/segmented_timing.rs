//! Evidence, not a requirement: where the time of a segmented law-file call
//! goes, on this machine. A 24 x 12 setup with one limit channel at 8192 Hz,
//! the model on the design's default grid (1 Hz, 4097 lines), the band 10 to
//! 2000 Hz, records of 65 536 to 262 144 frames in segments of 32 768 (the
//! law-file cap's segment at that size). For each record, one iterate of
//! `matrix` through the whole-record call, against the engine's budget for
//! that record, and its parts timed one by one: the split, the copy of each
//! segment's inputs into the law world's form, the law file's call per
//! segment, the same call on a law file that does no work (what crossing the
//! law boundary costs), the native law per segment, the answer checks and
//! the join.
//!
//! `cargo test --release -p hertzforge-mimo-twr-laws --test segmented_timing -- --ignored --nocapture`.

mod common;

use common::*;
use hertzforge_mimo_twr::limits::{LAW_BUDGET_FRACTION, MIN_BUDGET_BASIS_S};
use hertzforge_mimo_twr::{
    check_outputs, LimitBound, MimoShape, MimoTwrLaw, MimoTwrLawFactory, Model, PlayInputs,
    PlayKind, PlayOutputs, Segmenting, Setup, Tolerance,
};
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft};
use hertzforge_mimo_twr_laws::call_whole;
use hertzforge_mimo_twr_laws::choice::builtin_factory;
use hertzforge_mimo_twr_laws::segment::plan_of;
use hertzforge_mimo_twr_laws::wasm::{host_inputs, WasmTwrMimoLawFactory};
use hertzforge_sdm::{MatrixStack, C64};
use std::time::{Duration, Instant};

const N: usize = 24;
const L: usize = 1;
const M: usize = 12;
const LINES: usize = 4097;
const SEGMENT: usize = 32_768;
const FS: f64 = 8192.0;

fn setup(record: usize, segmented: bool) -> Setup {
    let df = FS / (2 * (LINES - 1)) as f64;
    let mut data = Vec::with_capacity(LINES * N * M);
    for k in 0..LINES {
        let f = k as f64 * df;
        for i in 0..N {
            for j in 0..M {
                let near = if i % M == j { 1.0 } else { 0.2 };
                let ph = -2.0 * std::f64::consts::PI * f * 1e-3 * (1 + (i + j) % 5) as f64;
                data.push(C64::from_polar(near, ph));
            }
        }
    }
    Setup {
        controls: N,
        drives: M,
        limits: L,
        fs_hz: FS,
        record_len: record,
        section_start: 0,
        section_len: record,
        shape: MimoShape::MoreControlsThanDrives,
        band_lo_hz: 10.0,
        band_hi_hz: 2000.0,
        drive_ceiling_v: vec![10.0; M],
        model: Model {
            grid_df_hz: df,
            response: MatrixStack::from_vec(LINES, N, M, data).unwrap(),
            limit_response: MatrixStack::from_vec(
                LINES,
                L,
                M,
                vec![C64::new(0.3, 0.0); LINES * L * M],
            )
            .unwrap(),
            coherence: vec![0.95; N * LINES],
            limit_coherence: vec![0.95; L * LINES],
            trusted: vec![true; N * LINES],
            coherence_floor: Some(0.8),
            condition: vec![2.0; LINES],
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
        segmenting: segmented.then(|| Segmenting {
            segment_len: SEGMENT,
            overlap: SEGMENT / 2,
            count: 2 * record / SEGMENT - 1,
        }),
    }
}

fn tones(channels: usize, record: usize, amp: f64) -> Vec<f64> {
    (0..channels * record)
        .map(|x| {
            let (c, k) = (x / record, x % record);
            let t = k as f64 / FS;
            amp * ((2.0 * std::f64::consts::PI * (40.0 + 13.0 * c as f64) * t).sin()
                + 0.5 * (2.0 * std::f64::consts::PI * (700.0 + 31.0 * c as f64) * t).sin())
        })
        .collect()
}

fn ms(t: Instant) -> f64 {
    t.elapsed().as_secs_f64() * 1e3
}

/// Each segment's inputs, cut from `whole`.
struct Cut {
    reference: Vec<f64>,
    response: Vec<f64>,
    limits: Vec<f64>,
    drive: Vec<f64>,
}

#[test]
#[ignore = "evidence, timed on the machine it runs on"]
fn mimo_twr_segmented_law_file_call_timing_evidence() {
    let host = host();
    let matrix_file = WasmTwrMimoLawFactory::new(load("matrix"), vec![], Duration::from_secs(600));
    let minimal = WasmTwrMimoLawFactory::new(
        host.load_twr_mimo(&law_bytes("law_fixture_twr_mimo_minimal"))
            .unwrap(),
        vec![],
        Duration::from_secs(600),
    );
    let native = builtin_factory("matrix", &[]).unwrap();
    let keys = native.manifest().values;
    let minimal_keys = minimal.manifest().values;
    for record in [65_536usize, 131_072, 262_144] {
        let s = setup(record, true);
        let plan = plan_of(&s).unwrap();
        let count = plan.count();
        let budget_ms = 1e3 * LAW_BUDGET_FRACTION * (record as f64 / FS).max(MIN_BUDGET_BASIS_S);
        let r = tones(N, record, 1.0);
        let y = tones(N, record, 0.7);
        let z = tones(L, record, 0.2);
        let d = tones(M, record, 0.05);
        let v = verdict(N);
        let play = PlayInputs {
            play_index: 1,
            rung_db: -6.0,
            plays_at_rung: 1,
            kind: PlayKind::Play,
            segment_index: 0,
            reference: &r,
            response: &y,
            limits: &z,
            drive_in_force: &d,
            limited: false,
            verdict: Some(&v),
        };
        let mut file = matrix_file.build_file(&s).unwrap();
        let mut fixture = minimal.build_file(&s).unwrap();
        let mut nat = native.build(&s).unwrap();
        // One call first, so the timings below are of a warm instance.
        call_whole(&mut file, &s, &keys, &play).unwrap();

        let t = Instant::now();
        let whole_file = call_whole(&mut file, &s, &keys, &play).unwrap();
        let whole_ms = ms(t);
        let t = Instant::now();
        let whole_native = call_whole(nat.as_mut(), &s, &keys, &play).unwrap();
        let whole_native_ms = ms(t);

        let t = Instant::now();
        let cuts: Vec<Cut> = (0..count)
            .map(|k| Cut {
                reference: plan.split(&r, N, k).unwrap(),
                response: plan.split(&y, N, k).unwrap(),
                limits: plan.split(&z, L, k).unwrap(),
                drive: plan.split(&d, M, k).unwrap(),
            })
            .collect();
        let split_ms = ms(t);
        let inputs: Vec<PlayInputs<'_>> = cuts
            .iter()
            .enumerate()
            .map(|(k, c)| PlayInputs {
                segment_index: k,
                reference: &c.reference,
                response: &c.response,
                limits: &c.limits,
                drive_in_force: &c.drive,
                ..play
            })
            .collect();
        let t = Instant::now();
        let lowered: Vec<_> = inputs.iter().map(host_inputs).collect();
        let copy_ms = ms(t);
        drop(lowered);
        let each = |law: &mut dyn MimoTwrLaw, keys: &[String]| -> (f64, Vec<PlayOutputs>) {
            let t = Instant::now();
            let outs: Vec<PlayOutputs> = inputs
                .iter()
                .map(|i| {
                    let mut o = PlayOutputs::new(M, SEGMENT);
                    law.iterate(i, &mut o).unwrap();
                    o
                })
                .collect();
            let took = ms(t);
            for o in &outs {
                check_outputs(o, &s, keys).unwrap();
            }
            (took, outs)
        };
        let (file_ms, outs) = each(&mut file, &keys);
        let (fixture_ms, _) = each(&mut fixture, &minimal_keys);
        let (native_ms, _) = each(nat.as_mut(), &keys);
        let t = Instant::now();
        for o in &outs {
            check_outputs(o, &s, &keys).unwrap();
        }
        let check_ms = ms(t);
        let drives: Vec<Vec<f64>> = outs.iter().map(|o| o.drive.clone()).collect();
        let t = Instant::now();
        let joined = plan.join(&drives, M).unwrap();
        let join_ms = ms(t);
        let t = Instant::now();
        let kept = plan
            .join_in_band(&drives, M, FS, (s.band_lo_hz, s.band_hi_hz))
            .unwrap();
        let keep_ms = ms(t);
        assert_eq!(joined.len(), kept.len());
        assert_eq!(kept, whole_file.drive);
        // The transforms one segment's matrix iterate needs, natively: the
        // reference, the response and the drive in force forward, the drive
        // back.
        let c = &cuts[0];
        let t = Instant::now();
        let a = channels_rfft(&c.reference, N, SEGMENT).unwrap();
        let b = channels_rfft(&c.response, N, SEGMENT).unwrap();
        let dd = channels_rfft(&c.drive, M, SEGMENT).unwrap();
        let back = channels_irfft(&dd, M, SEGMENT).unwrap();
        let fft_ms = ms(t) * count as f64;
        assert_eq!(
            a.len() + b.len() + back.len(),
            2 * N * (SEGMENT / 2 + 1) + M * SEGMENT
        );

        let mut unsplit = native.build(&setup(record, false)).unwrap();
        let t = Instant::now();
        call_whole(unsplit.as_mut(), &setup(record, false), &keys, &play).unwrap();
        let unsplit_ms = ms(t);
        assert_eq!(whole_native.drive.len(), M * record);
        eprintln!(
            "TIMING | {record} | {count} | {budget_ms:.0} | {whole_ms:.0} | {whole_native_ms:.0} | \
             {unsplit_ms:.0} | {split_ms:.1} | {copy_ms:.1} | {file_ms:.0} | {fixture_ms:.1} | \
             {native_ms:.0} | {fft_ms:.0} | {check_ms:.1} | {join_ms:.1} | {keep_ms:.1} |"
        );
    }
    eprintln!(
        "TIMING columns: record frames | segments | budget ms | law file call_whole ms | native \
         segmented call_whole ms | native unsplit ms | split ms | input copy ms | law file \
         per-segment calls ms | no-work law file calls ms | native per-segment calls ms | \
         native transforms those calls need ms | answer checks ms | plain join ms | join \
         keeping the band ms"
    );
}
