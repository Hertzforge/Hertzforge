//! Shared helpers of the engine's tests: a station on a named simulator
//! structure, its table, a reference at the structure's full level, a run's
//! configuration, the whole-record law call, and a run taken to its end.

#![allow(dead_code)]

pub mod station;

use hertzforge_channel_table::{Channel, ChannelRole as TableRole, ChannelTable, Units};
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_mimo_twr::{
    ChannelRole, ChannelUse, ColumnAssignment, Conditioning, DriveLimits, IdentificationSettings,
    LadderMode, LadderSettings, LawChoice, LawFault, LimitBound, MimoTwrConfig, MimoTwrEngine,
    MimoTwrLaw, MimoTwrLawFactory, PlayInputs, PlayOutputs, PredictionSettings, ReferenceColumn,
    ReferenceSelection, ReferenceSet, Repeats, Setup, Tolerances, DEFAULT_LEVEL_RULE,
    DEFAULT_RUNG_RULE,
};
use hertzforge_mimo_twr_law_math::spectrum::irfft;
use hertzforge_mimo_twr_laws::call_whole;
use hertzforge_module_abi::StationClass;
use hertzforge_sdm::C64;
use std::sync::Arc;

/// The output lookahead every test station declares, frames.
pub const COVER: u32 = 4096;

/// The record's section, frames, and the lead-in and lead-out: a record of
/// 16 384 frames, 2 s at the structures' 8192 Hz.
pub const SECTION: usize = 12_288;
pub const LEAD_S: f64 = 0.25;

/// The whole-record call the engine is given: the laws crate's.
pub fn whole(
    law: &mut dyn MimoTwrLaw,
    setup: &Setup,
    declared: &[String],
    inputs: &PlayInputs<'_>,
) -> Result<(Vec<f64>, Vec<PlayOutputs>), (usize, LawFault)> {
    call_whole(law, setup, declared, inputs)
        .map(|w| (w.drive, w.segments))
        .map_err(|m| (m.segment, m.fault))
}

/// A station on `s`, its noise at the structure's level and seed.
pub fn station(s: TwrStructure) -> SimBackend {
    SimConfig::new()
        .sample_rate_hz(s.rate_hz())
        .noise_level(s.noise_level())
        .seed(s.noise_seed())
        .shared_clock(true)
        .max_input_channels(64)
        .max_output_channels(64)
        .plant(s.build().model)
        .min_lookahead_frames(COVER)
        .build()
}

/// The table for `s`: every output a row (the controls as Control rows, the
/// limit responses as Monitor rows), then the drives; each row's index its
/// place.
pub fn table(s: TwrStructure) -> ChannelTable {
    let (no, nd) = s.dims();
    let mut t = ChannelTable::new();
    for i in 0..no {
        let mut c = Channel::new(i as u32);
        c.role = if i < s.n_controls() {
            TableRole::Control
        } else {
            TableRole::Monitor
        };
        c.units = Units::AccelG;
        t.channels.push(c);
    }
    for d in 0..nd {
        let mut c = Channel::new((no + d) as u32);
        c.role = TableRole::Drive;
        c.units = Units::VoltageV;
        t.channels.push(c);
    }
    t
}

fn xorshift(state: &mut u64) -> f64 {
    *state ^= *state << 13;
    *state ^= *state >> 7;
    *state ^= *state << 17;
    (*state >> 11) as f64 / (1u64 << 53) as f64
}

/// Band-limited random over the structure's band at `rms`, `len` frames,
/// faded in and out over 50 ms so it starts and ends at rest.
pub fn random(len: usize, fs: f64, band: (f64, f64), rms: f64, seed: u64) -> Vec<f64> {
    let n = len.next_power_of_two();
    let mut st = seed.max(1);
    let df = fs / n as f64;
    let mut half = vec![C64::new(0.0, 0.0); n / 2 + 1];
    for (k, h) in half.iter_mut().enumerate() {
        let f = k as f64 * df;
        let ph = std::f64::consts::TAU * xorshift(&mut st);
        if f >= band.0 && f <= band.1 {
            *h = C64::new(ph.cos(), ph.sin());
        }
    }
    let mut x = irfft(&half, n).unwrap();
    x.truncate(len);
    let fade = (0.05 * fs) as usize;
    for i in 0..fade {
        let w = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
        x[i] *= w;
        x[len - 1 - i] *= w;
    }
    x[0] = 0.0;
    x[len - 1] = 0.0;
    let m = x.iter().sum::<f64>() / len as f64;
    let r = (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / len as f64).sqrt();
    x.iter().map(|v| v * rms / r).collect()
}

/// A reference for every control of `s` at its full level, independent from
/// control to control, `section` frames.
pub fn reference(s: TwrStructure, section: usize, seed: u64) -> ReferenceSet {
    let columns = (0..s.n_controls())
        .map(|c| ReferenceColumn {
            name: format!("c{c}"),
            units: "g".into(),
            samples: random(
                section,
                s.rate_hz(),
                s.band_hz(),
                s.full_level_g_rms(),
                seed + 7919 * c as u64,
            ),
        })
        .collect();
    ReferenceSet {
        sha256: format!("{:064x}", seed),
        fs_hz: s.rate_hz(),
        frames: section,
        columns,
    }
}

/// A run of `s` over `r` under the law `law`, every setting at the design's
/// values.
pub fn config(s: TwrStructure, r: &ReferenceSet, law: &str) -> MimoTwrConfig {
    let (no, nd) = s.dims();
    let nc = s.n_controls();
    let mut channels: Vec<ChannelUse> = (0..nc)
        .map(|c| ChannelUse {
            channel: c.to_string(),
            role: ChannelRole::Control,
            weight: None,
            gate_pct: None,
            ceiling_vpk: None,
            limit: None,
        })
        .collect();
    for l in s.limit_outputs() {
        channels.push(ChannelUse {
            channel: l.to_string(),
            role: ChannelRole::Limit,
            weight: None,
            gate_pct: None,
            ceiling_vpk: None,
            limit: Some(LimitBound {
                peak: Some(1e3),
                running_rms: None,
                rms_window_s: 0.1,
            }),
        });
    }
    for d in 0..nd {
        channels.push(ChannelUse {
            channel: (no + d).to_string(),
            role: ChannelRole::Drive,
            weight: None,
            gate_pct: None,
            ceiling_vpk: None,
            limit: None,
        });
    }
    MimoTwrConfig {
        title: s.name().into(),
        fs_hz: s.rate_hz(),
        channels,
        reference: ReferenceSelection {
            sha256: r.sha256.clone(),
            columns: (0..nc)
                .map(|c| ColumnAssignment {
                    column: format!("c{c}"),
                    channel: Some(c.to_string()),
                })
                .collect(),
        },
        conditioning: Conditioning {
            remove_mean: true,
            highpass_hz: Some(5.0),
            fix_ends: true,
            lead_in_s: LEAD_S,
            lead_out_s: LEAD_S,
        },
        identification: IdentificationSettings {
            grid_points: None,
            coherence_floor: 0.8,
            level_db: -20.0,
            max_drive_vrms: 2.0,
            level_rule: DEFAULT_LEVEL_RULE,
        },
        prediction: PredictionSettings {
            judge_reachable: false,
            peak_velocity: None,
            displacement_pkpk: None,
        },
        ladder: LadderSettings {
            rungs_db: vec![-12.0, -9.0, -6.0, -3.0, 0.0],
            mode: LadderMode::Auto,
            max_plays_per_rung: 8,
            repeats: Repeats::Once,
            correct_between_repeats: false,
            end_on_repeat_miss: false,
            rung_rule: DEFAULT_RUNG_RULE,
            alarms_off_db: Vec::new(),
            aborts_off_db: Vec::new(),
        },
        law: LawChoice {
            id: law.into(),
            params: serde_json::json!({}),
        },
        tolerances: Tolerances::default(),
        limits: DriveLimits {
            max_peak_rise_db: 6.0,
            max_line_rise_db: 10.0,
            first_drive_ratio: 2.0,
            divergence_plays: 3,
            law_misses: 3,
            unseen_share_alarm_pct: Some(
                hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_SHARE_ALARM_PCT,
            ),
            unseen_share_stop_pct: Some(hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_SHARE_STOP_PCT),
            unseen_peak_alarm_pct: Some(hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_PEAK_ALARM_PCT),
            unseen_peak_stop_pct: Some(hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_PEAK_STOP_PCT),
        },
        band_hz: Some([s.band_hz().0, s.band_hz().1]),
    }
}

/// A built-in law by name.
pub fn builtin(id: &str) -> Arc<dyn MimoTwrLawFactory> {
    hertzforge_mimo_twr_laws::resolve_builtin(id).unwrap()
}

/// An engine for `cfg` over `r` under `law`, armed on a station on `s`.
pub fn armed(
    s: TwrStructure,
    cfg: MimoTwrConfig,
    r: ReferenceSet,
    law: Arc<dyn MimoTwrLawFactory>,
) -> MimoTwrEngine {
    let mut e = MimoTwrEngine::new(cfg, Arc::new(r), law, whole).unwrap();
    e.arm(Box::new(station(s)), table(s), StationClass::HertzforgeSim)
        .unwrap();
    e
}

/// One line per play: the rung, the global and worst control error, the
/// trip.
pub fn plays_line(e: &MimoTwrEngine) -> String {
    e.reports()
        .iter()
        .map(|r| {
            let worst = r
                .verdict
                .controls
                .iter()
                .fold(0.0f64, |m, c| m.max(c.rms_error_pct));
            format!(
                "#{} {} dB: global {:.1} % worst {:.1} %{}{}",
                r.play_index,
                r.rung_db,
                r.verdict.global_rms_error_pct,
                worst,
                if r.limited { " limited" } else { "" },
                r.trip
                    .as_ref()
                    .map(|t| format!(" trip {}", t.kind.as_str()))
                    .unwrap_or_default()
            )
        })
        .collect::<Vec<_>>()
        .join("\n")
}

/// A law host with its defaults.
pub fn law_host() -> hertzforge_law_host::LawHost {
    hertzforge_law_host::LawHost::new(hertzforge_law_host::HostConfig::default()).unwrap()
}

/// The built law file `name` (`bash scripts/build_laws.sh` builds them).
pub fn law_file(name: &str) -> Vec<u8> {
    let file = format!("{name}.wasm");
    let exe = std::env::current_exe().expect("the test binary knows its own path");
    for dir in exe.ancestors().skip(1) {
        let p = dir.join("wasm32-wasip2").join("release").join(&file);
        if p.is_file() {
            return std::fs::read(p).unwrap();
        }
    }
    panic!("{file} is not built: run `bash scripts/build_laws.sh`");
}

/// The station start the first play is under `cfg` on `s`: after the probe,
/// identification's check plays and the identification. The simulator is
/// deterministic, so a dry identification on a station of its own counts
/// them, once per structure and identification setup in a test binary.
pub fn first_play(s: TwrStructure, cfg: &MimoTwrConfig) -> usize {
    let key = serde_json::to_string(&(
        s.name(),
        &cfg.channels,
        &cfg.identification,
        &cfg.ladder.rungs_db,
    ))
    .unwrap();
    once_per_key(key, || {
        let mut e = armed(s, cfg.clone(), reference(s, SECTION, 11), builtin("matrix"));
        e.identify().expect("the dry identification");
        played_before_runs(&e) + 1
    })
}

/// `compute`'s answer for `key`, computed once per test binary. A
/// `compute` that panics (a dry identification whose watch ran late under
/// load) fails the test that called it, as it should, and leaves no answer;
/// the lock it held is taken back by the next caller, so one failure does
/// not fail every later test that asks.
pub fn once_per_key(key: String, compute: impl FnOnce() -> usize) -> usize {
    use std::collections::HashMap;
    use std::sync::{Mutex, OnceLock, PoisonError};
    static SEEN: OnceLock<Mutex<HashMap<String, usize>>> = OnceLock::new();
    let mut seen = SEEN
        .get_or_init(Default::default)
        .lock()
        .unwrap_or_else(PoisonError::into_inner);
    *seen.entry(key).or_insert_with(compute)
}

/// The starts before the run's first play: the probe, each check play and
/// the identification.
pub fn played_before_runs(e: &MimoTwrEngine) -> usize {
    2 + e.record().identification.expect("identified").steps.len()
}
