//! Shared helpers of the laws crate's tests: the built law files, a setup on
//! a coupled model, a structure the laws do not know exactly, and a run of
//! seed and plays through the whole-record call.

#![allow(dead_code)]

use hertzforge_law_host::{HostConfig, LawHost, LoadedTwrMimoLaw, Param, ParamValue};
use hertzforge_mimo_twr::{
    LimitBound, MimoShape, MimoTwrLaw, Model, PlayInputs, PlayKind, PlayVerdict, Segmenting, Setup,
    Tolerance,
};
use hertzforge_mimo_twr_law_math::model::ModelGrid;
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft};
use hertzforge_mimo_twr_laws::native::law_model;
use hertzforge_mimo_twr_laws::{call_whole, SegmentMiss, WholeAnswer};
use hertzforge_sdm::{MatrixStack, C64};
use std::path::PathBuf;

/// The built law file `name` (its crate name with underscores).
pub fn law_bytes(name: &str) -> Vec<u8> {
    std::fs::read(law_path(name)).unwrap()
}

/// Where the built law file `name` is.
pub fn law_path(name: &str) -> PathBuf {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().expect("the test binary knows its own path");
    for dir in exe.ancestors().skip(1) {
        let p: PathBuf = dir.join("wasm32-wasip2").join("release").join(&file);
        if p.is_file() {
            return p;
        }
    }
    panic!("the law file {file} is not built. Run `bash scripts/build_laws.sh`.");
}

/// The law files of the built-in laws, by id.
pub fn file_of(id: &str) -> &'static str {
    match id {
        "matrix" => "hertzforge_law_twr_mimo_matrix",
        "gradient" => "hertzforge_law_twr_mimo_gradient",
        "paired" => "hertzforge_law_twr_mimo_paired",
        "followed" => "hertzforge_law_twr_mimo_followed",
        "tempered" => "hertzforge_law_twr_mimo_tempered",
        _ => unreachable!(),
    }
}

/// A law host at its defaults.
pub fn host() -> LawHost {
    LawHost::new(HostConfig::default()).unwrap()
}

/// The built law file of the built-in law `id`, loaded.
pub fn load(id: &str) -> LoadedTwrMimoLaw {
    host().load_twr_mimo(&law_bytes(file_of(id))).unwrap()
}

/// A number parameter.
pub fn number(key: &str, v: f64) -> Param {
    Param {
        key: key.into(),
        value: ParamValue::Number(v),
    }
}

/// A choice parameter.
pub fn choice(key: &str, v: &str) -> Param {
    Param {
        key: key.into(),
        value: ParamValue::Choice(v.into()),
    }
}

/// The shape of `n` controls on `m` drives.
pub fn shape(n: usize, m: usize) -> MimoShape {
    match n.cmp(&m) {
        std::cmp::Ordering::Equal => MimoShape::Square,
        std::cmp::Ordering::Greater => MimoShape::MoreControlsThanDrives,
        std::cmp::Ordering::Less => MimoShape::FewerControlsThanDrives,
    }
}

/// A setup of `n` controls, one limit channel and `m` drives at 1024 Hz over
/// `record_len` frames, on a coupled model of 33 lines 16 Hz apart with one
/// untrusted line, split into half-overlapped segments of `segment_len` when
/// given.
pub fn setup(n: usize, m: usize, record_len: usize, segment_len: Option<usize>) -> Setup {
    let lines = 33;
    let df = 16.0;
    let nl = 1;
    let mut data = Vec::with_capacity(lines * n * m);
    for k in 0..lines {
        let f = k as f64 * df;
        for i in 0..n {
            for j in 0..m {
                let near = if i == j {
                    1.0
                } else {
                    0.35 / (1 + i + j) as f64
                };
                let ph = -2.0 * std::f64::consts::PI * f * 1e-3 * (1 + i + j) as f64;
                data.push(C64::from_polar(near * (1.0 + 0.002 * f), ph));
            }
        }
    }
    let mut trusted = vec![true; n * lines];
    trusted[lines + 7] = false;
    Setup {
        controls: n,
        drives: m,
        limits: nl,
        fs_hz: 1024.0,
        record_len,
        section_start: 0,
        section_len: record_len,
        shape: shape(n, m),
        band_lo_hz: 20.0,
        band_hi_hz: 400.0,
        drive_ceiling_v: vec![10.0; m],
        model: Model {
            grid_df_hz: df,
            response: MatrixStack::from_vec(lines, n, m, data).unwrap(),
            limit_response: MatrixStack::from_vec(
                lines,
                nl,
                m,
                vec![C64::new(0.5, 0.1); lines * nl * m],
            )
            .unwrap(),
            coherence: vec![0.95; n * lines],
            limit_coherence: vec![0.95; nl * lines],
            trusted,
            coherence_floor: Some(0.8),
            condition: vec![2.0; lines],
        },
        identification_level_db: Some(-20.0),
        weights: (0..n).map(|c| 1.0 + 0.25 * c as f64).collect(),
        limit_bounds: vec![LimitBound {
            peak: Some(50.0),
            running_rms: None,
            rms_window_s: 0.1,
        }],
        tolerance: Tolerance {
            gate_pct: vec![10.0; n],
            envelope_alarm_frac: 0.2,
            envelope_abort_frac: 0.4,
        },
        ladder_db: vec![-6.0, -3.0, 0.0],
        segmenting: segment_len.map(|l| Segmenting {
            segment_len: l,
            overlap: l / 2,
            count: 2 * record_len / l - 1,
        }),
    }
}

/// A reference of `n` controls over `len` frames at 1024 Hz: two tones and a
/// burst per control.
pub fn reference(n: usize, len: usize) -> Vec<f64> {
    (0..n * len)
        .map(|x| {
            let (c, k) = (x / len, x % len);
            let t = k as f64 / 1024.0;
            let burst = if (len / 3..len / 3 + 40).contains(&k) {
                0.8
            } else {
                0.0
            };
            (2.0 * std::f64::consts::PI * (60.0 + 37.0 * c as f64) * t).sin()
                + 0.4 * (2.0 * std::f64::consts::PI * 210.0 * t + c as f64).cos()
                + burst
        })
        .collect()
}

/// A structure the laws do not know exactly: the model's response scaled by
/// 0.8 and turned 10 degrees, the cross terms doubled. Returns the controls'
/// and the limit channel's responses to drive `d` over the record.
pub fn respond(s: &Setup, d: &[f64]) -> (Vec<f64>, Vec<f64>) {
    let (n, m, len) = (s.controls, s.drives, s.record_len);
    let lines = len / 2 + 1;
    let ds = channels_rfft(d, m, len).unwrap();
    let grid = ModelGrid::new(&law_model(s)).unwrap();
    let mut h = vec![C64::new(0.0, 0.0); n * m];
    let mut y = vec![C64::new(0.0, 0.0); n * lines];
    let mut z = vec![C64::new(0.0, 0.0); lines];
    for k in 0..lines {
        grid.response_at(k as f64 * s.fs_hz / len as f64, &mut h);
        for i in 0..n {
            for j in 0..m {
                let t = if i == j { 1.0 } else { 2.0 };
                y[i * lines + k] +=
                    h[i * m + j] * C64::from_polar(0.8 * t, 0.17) * ds[j * lines + k];
            }
        }
        for j in 0..m {
            z[k] += C64::new(0.5, 0.1) * ds[j * lines + k];
        }
    }
    (
        channels_irfft(&y, n, len).unwrap(),
        channels_irfft(&z, 1, len).unwrap(),
    )
}

/// A verdict of `n` controls, failed.
pub fn verdict(n: usize) -> PlayVerdict {
    PlayVerdict {
        passed: false,
        global_rms_error_pct: 30.0,
        controls: (0..n)
            .map(|_| hertzforge_mimo_twr::ControlVerdict {
                passed: false,
                rms_error_pct: 30.0,
                peak_error_pct: 40.0,
                spectral_error_db: 2.0,
            })
            .collect(),
    }
}

/// The rungs of the three plays after the seed: two at -6 dB, then a rung
/// change to -3 dB.
pub const PLAYS: [(f64, u32); 3] = [(-6.0, 1), (-6.0, 2), (-3.0, 1)];

/// The seed and three plays of `law` on `s` through the whole-record call,
/// each play's response from [`respond`] to the drive the last call gave.
/// Returns every call's answer.
pub fn run(
    law: &mut dyn MimoTwrLaw,
    s: &Setup,
    declared: &[String],
) -> Result<Vec<WholeAnswer>, SegmentMiss> {
    let r = reference(s.controls, s.record_len);
    let v = verdict(s.controls);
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
    let mut out = vec![call_whole(law, s, declared, &seed)?];
    for (k, (rung_db, at)) in PLAYS.iter().enumerate() {
        let d = out.last().unwrap().drive.clone();
        let (y, z) = respond(s, &d);
        let inputs = PlayInputs {
            play_index: k as u64 + 1,
            rung_db: *rung_db,
            plays_at_rung: *at,
            kind: PlayKind::Play,
            segment_index: 0,
            reference: &r,
            response: &y,
            limits: &z,
            drive_in_force: &d,
            limited: k == 1,
            verdict: Some(&v),
        };
        out.push(call_whole(law, s, declared, &inputs)?);
    }
    Ok(out)
}

/// The largest difference between two records.
pub fn diff(a: &[f64], b: &[f64]) -> f64 {
    assert_eq!(a.len(), b.len());
    a.iter()
        .zip(b)
        .map(|(x, y)| (x - y).abs())
        .fold(0.0, f64::max)
}
