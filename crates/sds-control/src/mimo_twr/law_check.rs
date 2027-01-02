//! `laws.check` of a MIMO TWR law: the laws crate's cases
//! (`hertzforge_mimo_twr_laws::check`), each run as a whole run through the
//! MIMO TWR engine on the simulator structure it names, changed as the case
//! says, and judged by that crate's `judge`; one `laws.check` event as each
//! case starts and as it ends, and the report on the wire. A law file's scored
//! verdicts are recorded against its exact file by the caller; the hardware
//! arming gate ([`crate::mimo_twr::laws::hardware_refusal`]) reads that
//! record at this world's check version.
//!
//! What the runner builds for a case, beyond the structure: the reference
//! (band-limited random at the structure's full level, a burst added for the
//! transient case), the setup at the protocol's defaults with the case's
//! ladder, gate and envelope, and the station (the structure's own noise and
//! seed, or the case's noise; an added light mode; the case's output lag).
//! The model error and the delay after identification are the engine's own
//! check changes ([`CheckPerturbation`]), so a case so changed can never arm
//! on hardware.

use crate::protocol::num;
use hertzforge_channel_table::{Channel, ChannelRole as TableRole, ChannelTable, Units};
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_hal_sim::{PlantModel, SimBackend, SimConfig};
use hertzforge_mimo_twr::{
    ChannelRole, ChannelUse, CheckPerturbation, ColumnAssignment, Conditioning, DriveLimits,
    HoldAnswer, HoldChoice, IdentificationSettings, LadderMode, LadderSettings, LawChoice,
    LimitBound, MimoTwrConfig, MimoTwrEngine, MimoTwrLawFactory, Outcome, PlayKind, PlayRecord,
    PredictionSettings, ReferenceColumn, ReferenceSelection, ReferenceSet, Repeats, Tolerances,
    DEFAULT_LEVEL_RULE, DEFAULT_RUNG_RULE,
};
use hertzforge_mimo_twr_laws::check::{
    self as tcheck, CaseRequirement, CaseRun, CaseSpec, CaseVerdict, Perturbation, CHECK_LEAD_S,
    MIMO_TWR_CHECK_VERSION,
};
use hertzforge_module_abi::StationClass;
use hertzforge_sdm::C64;
use serde_json::{json, Value};
use std::sync::Arc;
use std::time::Instant;

/// The output a check station declares it keeps queued ahead of the play,
/// frames: the service's simulator station's.
pub const CHECK_COVER_FRAMES: u32 = crate::station::TWR_SIM_COVER_FRAMES;

/// The highest drive the identification may use, V rms (the protocol's
/// default).
const IDENTIFICATION_MAX_VRMS: f64 = 1.0;

/// The structure a case names.
pub fn structure(spec: &CaseSpec) -> Result<TwrStructure, String> {
    TwrStructure::from_name(spec.structure)
        .ok_or_else(|| format!("the simulator has no structure {}", spec.structure))
}

/// The reference section of a case's record, frames: the record less its
/// lead-in and lead-out.
pub fn section_len(spec: &CaseSpec, fs_hz: f64) -> usize {
    let lead = (CHECK_LEAD_S * fs_hz).round() as usize;
    spec.record_len.saturating_sub(2 * lead)
}

fn xorshift(state: &mut u64) -> f64 {
    *state ^= *state << 13;
    *state ^= *state >> 7;
    *state ^= *state << 17;
    (*state >> 11) as f64 / (1u64 << 53) as f64
}

/// The real signal of `half` (lines `0..=n/2` of a spectrum under the
/// negative-exponent transform), `n` frames. The shared transform is the
/// positive-exponent one, so the spectrum goes in conjugated.
fn irfft(half: &[C64], n: usize) -> Vec<f64> {
    let mut full = vec![(0.0, 0.0); n];
    for (k, z) in half.iter().enumerate().take(n / 2 + 1) {
        full[k] = (z.re, -z.im);
        if k > 0 && k < n - k {
            full[n - k] = (z.re, z.im);
        }
    }
    hertzforge_dsp::fft::ifft(&full)
        .into_iter()
        .map(|c| c.0)
        .collect()
}

/// Lines `0..=n/2` of `x` (`n` frames, a power of two) under the
/// negative-exponent transform.
fn rfft(x: &[f64]) -> Vec<C64> {
    let n = x.len();
    let buf: Vec<(f64, f64)> = x.iter().map(|v| (*v, 0.0)).collect();
    hertzforge_dsp::fft::fft(&buf)
        .into_iter()
        .take(n / 2 + 1)
        .map(|(re, im)| C64::new(re, -im))
        .collect()
}

/// Band-limited random over `band` at `rms` about the mean, `len` frames,
/// faded in and out over 50 ms so it starts and ends at rest.
pub fn random(len: usize, fs: f64, band: (f64, f64), rms: f64, seed: u64) -> Vec<f64> {
    let n = len.next_power_of_two();
    let mut st = seed.max(1);
    let df = fs / n as f64;
    let half: Vec<C64> = (0..=n / 2)
        .map(|k| {
            let f = k as f64 * df;
            let ph = std::f64::consts::TAU * xorshift(&mut st);
            if f >= band.0 && f <= band.1 {
                C64::new(ph.cos(), ph.sin())
            } else {
                C64::new(0.0, 0.0)
            }
        })
        .collect();
    let mut x = irfft(&half, n);
    x.truncate(len);
    let fade = ((0.05 * fs) as usize).min(len / 2);
    for i in 0..fade {
        let w = 0.5 - 0.5 * (std::f64::consts::PI * i as f64 / fade as f64).cos();
        x[i] *= w;
        x[len - 1 - i] *= w;
    }
    x[0] = 0.0;
    x[len - 1] = 0.0;
    let m = x.iter().sum::<f64>() / len as f64;
    let r = (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / len as f64).sqrt();
    x.iter().map(|v| (v - m) * rms / r).collect()
}

/// Lift `x` around `at_s` over `burst_s` by a Hann-shaped gain that reaches
/// `burst_rel` at its middle: a transient at `burst_rel` times the record's
/// level.
pub fn add_burst(x: &mut [f64], fs: f64, at_s: f64, burst_s: f64, burst_rel: f64) {
    let start = (at_s * fs).round() as usize;
    let len = ((burst_s * fs).round() as usize).max(2);
    for i in 0..len {
        let Some(v) = x.get_mut(start + i) else {
            break;
        };
        let w = 0.5 - 0.5 * (std::f64::consts::TAU * i as f64 / (len - 1) as f64).cos();
        *v *= 1.0 + (burst_rel - 1.0) * w;
    }
}

/// The band of a case on `s`, Hz: the case's own where it limits the
/// reference's ([`CaseSpec::band_hz`]), the structure's otherwise. The
/// reference and the run's band are both this.
pub fn band(spec: &CaseSpec, s: TwrStructure) -> (f64, f64) {
    spec.band_hz.unwrap_or_else(|| s.band_hz())
}

/// For a case judged on a band's spectral error
/// ([`CaseRequirement::SpectralError`]): the worst control's worst
/// third-octave level error in those bands of the play `rec` against the
/// reference at full level `reference_full` (`controls x record_len`), on
/// the reference section, dB, signed. `None` for any other case, or a play
/// not at full level.
pub fn band_spectral_error(
    spec: &CaseSpec,
    reference_full: &[f64],
    rec: &PlayRecord,
) -> Option<f64> {
    let CaseRequirement::SpectralError { from_hz, to_hz, .. } = spec.requirement else {
        return None;
    };
    if rec.rung_db < -1e-9 || rec.kind != PlayKind::Play {
        return None;
    }
    let n = rec.record_len;
    let lead = ((CHECK_LEAD_S * rec.fs_hz).round() as usize).min(n / 2);
    let (a, b) = (lead, n - lead);
    let nc = rec.control_ids.len();
    if reference_full.len() != nc * n || rec.controls.len() != nc * n {
        return None;
    }
    (0..nc)
        .map(|c| {
            tcheck::third_octave_error_db(
                &reference_full[c * n + a..c * n + b],
                &rec.controls[c * n + a..c * n + b],
                rec.fs_hz,
                from_hz,
                to_hz,
            )
        })
        .fold(None, |m: Option<f64>, e| match m {
            // A NaN, once met, stays: it is never passed.
            Some(w) if w.is_nan() || (!e.is_nan() && e.abs() <= w.abs()) => Some(w),
            _ => Some(e),
        })
}

/// The reference of a case: one column per control of `s`, independent,
/// at the structure's full level, with the case's transient.
pub fn reference(spec: &CaseSpec, s: TwrStructure) -> ReferenceSet {
    let fs = s.rate_hz();
    let section = section_len(spec, fs);
    let columns = (0..s.n_controls())
        .map(|c| {
            let mut samples = random(
                section,
                fs,
                band(spec, s),
                s.full_level_g_rms(),
                spec.seed + 7919 * c as u64,
            );
            if let Perturbation::Transient {
                at_s,
                burst_s,
                burst_rel,
            } = spec.perturbation
            {
                add_burst(&mut samples, fs, at_s, burst_s, burst_rel);
            }
            ReferenceColumn {
                name: format!("c{c}"),
                units: "g".into(),
                samples,
            }
        })
        .collect();
    ReferenceSet {
        sha256: format!("{:064x}", spec.seed),
        fs_hz: fs,
        frames: section,
        columns,
    }
}

/// The station's table for `s`: every response a row (the controls as
/// control rows, the limit responses as monitor rows), then the drives;
/// each row's index its place.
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

/// The setup of a case on `s` over `r` for the law `law_id` at its
/// defaults: the protocol's defaults, the case's ladder, gate, envelope and
/// switch, and the limit channels at `limit_peak` (a structure with none
/// ignores it).
pub fn config(
    spec: &CaseSpec,
    s: TwrStructure,
    r: &ReferenceSet,
    law_id: &str,
    limit_peak: f64,
) -> MimoTwrConfig {
    let (no, nd) = s.dims();
    let nc = s.n_controls();
    let plain = |channel: String, role: ChannelRole| ChannelUse {
        channel,
        role,
        weight: None,
        gate_pct: None,
        ceiling_vpk: None,
        limit: None,
    };
    let mut channels: Vec<ChannelUse> = (0..nc)
        .map(|c| plain(c.to_string(), ChannelRole::Control))
        .collect();
    for l in s.limit_outputs() {
        channels.push(ChannelUse {
            limit: Some(LimitBound {
                peak: Some(limit_peak),
                running_rms: None,
                rms_window_s: 0.1,
            }),
            ..plain(l.to_string(), ChannelRole::Limit)
        });
    }
    for d in 0..nd {
        channels.push(plain((no + d).to_string(), ChannelRole::Drive));
    }
    MimoTwrConfig {
        title: format!("Law check: {}", spec.case.name()),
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
            highpass_hz: None,
            fix_ends: true,
            lead_in_s: CHECK_LEAD_S,
            lead_out_s: CHECK_LEAD_S,
        },
        identification: IdentificationSettings {
            // A row on a finer grid states its points; the default grid is
            // the engine's own.
            grid_points: (spec.grid_multiple > 1).then(|| {
                hertzforge_mimo_twr::ident::grid_points(None, s.rate_hz()).unwrap_or(0)
                    * spec.grid_multiple
            }),
            coherence_floor: hertzforge_mimo_twr::limits::DEFAULT_COHERENCE_FLOOR,
            level_db: hertzforge_mimo_twr::limits::DEFAULT_IDENTIFICATION_LEVEL_DB,
            max_drive_vrms: IDENTIFICATION_MAX_VRMS,
            level_rule: DEFAULT_LEVEL_RULE,
        },
        prediction: PredictionSettings {
            judge_reachable: spec.judge_reachable,
            peak_velocity: None,
            displacement_pkpk: None,
        },
        ladder: LadderSettings {
            rungs_db: spec.ladder_db.clone(),
            mode: LadderMode::Auto,
            max_plays_per_rung: spec.plays_per_rung,
            repeats: Repeats::Once,
            correct_between_repeats: false,
            end_on_repeat_miss: false,
            rung_rule: DEFAULT_RUNG_RULE,
            alarms_off_db: Vec::new(),
            aborts_off_db: Vec::new(),
        },
        law: LawChoice {
            id: law_id.into(),
            params: json!({}),
        },
        tolerances: Tolerances {
            gate_pct: spec.gate_pct,
            envelope_alarm_frac: spec.envelope.alarm_frac,
            envelope_abort_frac: spec.envelope.abort_frac,
            envelope_points_out: spec.envelope.points_out,
        },
        limits: DriveLimits {
            max_peak_rise_db: 10.0,
            max_line_rise_db: 10.0,
            first_drive_ratio: hertzforge_mimo_twr::limits::DEFAULT_FIRST_DRIVE_RATIO,
            divergence_plays: 3,
            law_misses: 3,
            unseen_share_alarm_pct: Some(
                hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_SHARE_ALARM_PCT,
            ),
            unseen_share_stop_pct: Some(hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_SHARE_STOP_PCT),
            unseen_peak_alarm_pct: Some(hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_PEAK_ALARM_PCT),
            unseen_peak_stop_pct: Some(hertzforge_mimo_twr::limits::DEFAULT_UNSEEN_PEAK_STOP_PCT),
        },
        band_hz: Some([band(spec, s).0, band(spec, s).1]),
    }
}

/// The structure's model as the case changes it: a light mode added, or
/// the station's output lag on every path.
pub fn model(spec: &CaseSpec, s: TwrStructure) -> Result<PlantModel, String> {
    let mut model = s.build().model;
    let PlantModel::Jointed(p) = &mut model else {
        return Err(format!("{} is not a modal structure", spec.structure));
    };
    match spec.perturbation {
        Perturbation::LightMode { hz, zeta, like_hz } => {
            let like = p
                .modes
                .iter()
                .min_by(|a, b| {
                    (a.f_hz - like_hz)
                        .abs()
                        .total_cmp(&(b.f_hz - like_hz).abs())
                })
                .ok_or("the structure has no mode")?
                .clone();
            // An acceleration-shaped mode peaks at its participation over
            // twice its damping, whatever its frequency: scaled by the ratio
            // of dampings, the added mode peaks as the one it copies.
            let scale = zeta / like.zeta;
            let mut m = like;
            m.f_hz = hz;
            m.zeta = zeta;
            m.input_shape.iter_mut().for_each(|v| *v *= scale);
            p.modes.push(m);
        }
        Perturbation::OutputLag { frames } => p.transport_delay_samples += frames,
        Perturbation::OpposedMode {
            hz,
            zeta,
            input_g_per_v,
        } => {
            let sign = |i: usize| if i.is_multiple_of(2) { 1.0 } else { -1.0 };
            p.modes.push(hertzforge_hal_sim::JointedMode {
                f_hz: hz,
                zeta,
                input_shape: (0..p.n_drives).map(|j| sign(j) * input_g_per_v).collect(),
                output_shape: (0..p.n_inputs).map(sign).collect(),
                reference_amplitude: 1.0,
                level: None,
            });
        }
        _ => {}
    }
    Ok(model)
}

/// The station of a case on `s` with `model`: the structure's rate, its own
/// noise (or the case's) and seed, the cover a watched play needs.
pub fn station(spec: &CaseSpec, s: TwrStructure, model: PlantModel) -> SimBackend {
    let noise = match spec.perturbation {
        Perturbation::Noise { rms_rel } => rms_rel * s.full_level_g_rms(),
        _ => s.noise_level(),
    };
    let (no, nd) = s.dims();
    SimConfig::new()
        .sample_rate_hz(s.rate_hz())
        .noise_level(noise)
        .seed(s.noise_seed())
        .shared_clock(true)
        .max_input_channels(no as u32)
        .max_output_channels(nd as u32)
        .plant(model)
        .min_lookahead_frames(CHECK_COVER_FRAMES)
        .build()
}

/// Every response of `s` (`outputs x n`, controls first) when the
/// structure plays `reference_full` (`controls x n`, at full level, as the
/// engine plays it) exactly: on each line of the band the drives that make
/// the structure's control rows give the reference (the least-squares
/// inverse, line by line, at small signal), through every row, back in time.
pub fn responses_when_reached(
    s: TwrStructure,
    model: &PlantModel,
    reference_full: &[f64],
    n: usize,
) -> Result<Vec<f64>, String> {
    use hertzforge_sdm::linalg::{pinv, Regularization};
    use hertzforge_sdm::MatrixStack;
    let PlantModel::Jointed(p) = model else {
        return Err(format!("{} is not a modal structure", s.name()));
    };
    let (no, nd) = s.dims();
    let nc = s.n_controls();
    let fs = s.rate_hz();
    let df = fs / n as f64;
    let (lo, hi) = s.band_hz();
    let lines: Vec<usize> = (0..=n / 2)
        .filter(|&k| {
            let f = k as f64 * df;
            f >= lo && f <= hi
        })
        .collect();
    let freqs: Vec<f64> = lines.iter().map(|&k| k as f64 * df).collect();
    let h = p.frf_at_envelope(&freqs, fs, &vec![0.0; p.modes.len()]);
    let mut hc = MatrixStack::zeros(lines.len(), nc, nd);
    for l in 0..lines.len() {
        for r in 0..nc {
            for c in 0..nd {
                hc.data_mut()[(l * nc + r) * nd + c] = h.get(l, r, c);
            }
        }
    }
    let (inv, _) = pinv(&hc, Regularization::None).map_err(|e| format!("{e:?}"))?;
    let spectra: Vec<Vec<C64>> = (0..nc)
        .map(|c| rfft(&reference_full[c * n..(c + 1) * n]))
        .collect();
    let mut out = Vec::with_capacity(no * n);
    for row in 0..no {
        let mut half = vec![C64::new(0.0, 0.0); n / 2 + 1];
        for (l, &k) in lines.iter().enumerate() {
            let mut y = C64::new(0.0, 0.0);
            for d in 0..nd {
                let mut drive = C64::new(0.0, 0.0);
                for (c, spec) in spectra.iter().enumerate() {
                    drive += inv.get(l, d, c) * spec[k];
                }
                y += h.get(l, row, d) * drive;
            }
            half[k] = y;
        }
        out.extend(irfft(&half, n));
    }
    Ok(out)
}

/// The largest peak of `s`'s limit responses when the structure plays
/// `reference_full` exactly ([`responses_when_reached`]).
pub fn limit_peak_when_reached(
    s: TwrStructure,
    model: &PlantModel,
    reference_full: &[f64],
    n: usize,
) -> Result<f64, String> {
    let y = responses_when_reached(s, model, reference_full, n)?;
    Ok(y[s.n_controls() * n..]
        .iter()
        .fold(0.0f64, |m, v| m.max(v.abs())))
}

/// What a case's run measured beyond its plays, for its line in the report.
#[derive(Debug, Clone, PartialEq)]
pub struct CaseMeasure {
    /// Plays in all, and at full level.
    pub plays: usize,
    pub full_level_plays: usize,
    /// How the run ended, the engine's stable reason, and its words.
    pub outcome: Outcome,
    pub reason: String,
    pub end_detail: String,
    /// The last full-level play's global and worst control rms error,
    /// percent, when there was one.
    pub global_rms_error_pct: Option<f64>,
    pub worst_rms_error_pct: Option<f64>,
    /// Plays a guard changed the law's drive on.
    pub limited_plays: usize,
    /// The limit channel's peak bound, when the case has one.
    pub limit_peak: Option<f64>,
    /// For a case judged on a band's spectral error, the last full-level
    /// play's ([`band_spectral_error`]), dB.
    pub band_spectral_error_db: Option<f64>,
    /// The largest first or last sample of any drive the station played, in
    /// percent of that drive's peak in its play, over every play; 0 with no
    /// play.
    pub worst_end_pct: f64,
    /// The law's slowest call and its budget, s.
    pub slowest_call_s: f64,
    pub budget_s: f64,
    /// The wall-clock time the case took, s.
    pub took_s: f64,
    /// The identification's grid, points, and the station's time it plans
    /// for the probe, its check plays and the identification, s.
    pub grid_points: usize,
    pub identification_s: f64,
    /// The wall-clock time identification and the prediction took, s.
    pub identify_took_s: f64,
    /// Per control, the prediction's untrusted share and its part
    /// unreachable on trusted lines, percent of the reference's rms.
    pub untrusted_share_pct: Vec<f64>,
    pub unreachable_pct: Vec<f64>,
}

fn outcome_name(o: Outcome) -> &'static str {
    match o {
        Outcome::Completed => "completed",
        Outcome::OperatorStop => "operator_stop",
        Outcome::OperatorAbort => "operator_abort",
        Outcome::SafeStop => "safe_stop",
        Outcome::Aborted => "aborted",
        Outcome::NotConverged => "not_converged",
        Outcome::LawFault => "law_fault",
        Outcome::Fault => "fault",
    }
}

/// Play `spec` through the engine on the simulator under `factory`'s law
/// (catalog id `law_id`): the run's plays and how it ended, and what was
/// measured. `Err` when the case could not be set up or the run could not
/// start.
pub fn run_case(
    spec: &CaseSpec,
    law_id: &str,
    factory: Arc<dyn MimoTwrLawFactory>,
) -> Result<(CaseRun, CaseMeasure), String> {
    run_case_on_grid(spec, law_id, factory, None)
}

/// [`run_case`] with the identification's grid set to `grid_points` (`None`:
/// the case's own, [`CaseSpec::grid_multiple`] times the engine's default),
/// for measuring the grid's effect on a case. The check itself runs every
/// case on its own grid.
pub fn run_case_on_grid(
    spec: &CaseSpec,
    law_id: &str,
    factory: Arc<dyn MimoTwrLawFactory>,
    grid_points: Option<usize>,
) -> Result<(CaseRun, CaseMeasure), String> {
    let started = Instant::now();
    let s = structure(spec)?;
    let model = model(spec, s)?;
    let r = Arc::new(reference(spec, s));
    let has_limits = !s.limit_outputs().is_empty();
    let whole = crate::mimo_twr::run::whole_call;
    // The limit channel's bound needs the reference as the engine conditions
    // it: an engine built (nothing opened) gives it.
    let limit_peak = match spec.perturbation {
        Perturbation::LimitChannel { bound_rel } if has_limits => {
            let probe = MimoTwrEngine::new(
                config(spec, s, &r, law_id, f64::MAX),
                r.clone(),
                factory.clone(),
                whole,
            )
            .map_err(|e| format!("the run could not be built: {e}"))?;
            let full = probe.reference_full();
            let n = full.len() / s.n_controls();
            Some(bound_rel * limit_peak_when_reached(s, &model, full, n)?)
        }
        _ => None,
    };
    // The unseen drive probe's case: the law under check, its drive carrying
    // drive the controls do not see, growing every play.
    let factory: Arc<dyn MimoTwrLawFactory> = match spec.perturbation {
        Perturbation::UnseenDrive {
            from_hz,
            lines,
            first_v,
            growth,
        } => Arc::new(hertzforge_mimo_twr_laws::UnseenProbeFactory::new(
            factory,
            hertzforge_mimo_twr_laws::UnseenProbe {
                from_hz,
                lines,
                first_v,
                growth,
            },
        )),
        _ => factory,
    };
    let mut cfg = config(spec, s, &r, law_id, limit_peak.unwrap_or(f64::MAX));
    if grid_points.is_some() {
        cfg.identification.grid_points = grid_points;
    }
    let mut e = MimoTwrEngine::new(cfg, r, factory, whole)
        .map_err(|e| format!("the run could not be built: {e}"))?;
    let perturbation = match spec.perturbation {
        Perturbation::TransportDelay { delay_s } => CheckPerturbation {
            model_gain_db: 0.0,
            play_delay_s: delay_s,
        },
        Perturbation::ModelGain { gain_db } => CheckPerturbation {
            model_gain_db: gain_db,
            play_delay_s: 0.0,
        },
        _ => CheckPerturbation::default(),
    };
    e.set_check_perturbation(perturbation)
        .map_err(|e| format!("the case's change was refused: {e}"))?;
    e.arm(
        Box::new(station(spec, s, model)),
        table(s),
        StationClass::HertzforgeSim,
    )
    .map_err(|e| format!("the run could not arm: {e}"))?;
    let plan = e
        .identification_plan()
        .map_err(|e| format!("the identification could not be planned: {e}"))?;
    let identify_started = Instant::now();
    let shares: (Vec<f64>, Vec<f64>);
    let (held, why): (Vec<String>, Vec<String>) = {
        let p = e
            .identify()
            .map_err(|e| format!("the identification ended the run: {e}"))?;
        shares = (
            p.controls.iter().map(|c| c.not_judged_pct).collect(),
            p.controls.iter().map(|c| c.unreachable_pct).collect(),
        );
        p.controls
            .iter()
            .filter(|c| c.held)
            .map(|c| {
                (
                    c.channel.clone(),
                    format!(
                        "{} ({:.1} % unreachable on trusted lines, {:.1} % on untrusted lines, \
                         {:.1} % together against {} %)",
                        c.channel,
                        c.unreachable_pct,
                        c.not_judged_pct,
                        c.out_of_reach_pct(),
                        c.gate_pct
                    ),
                )
            })
            .unzip()
    };
    let identify_took_s = identify_started.elapsed().as_secs_f64();
    if !held.is_empty() {
        if !spec.judge_reachable {
            return Err(format!(
                "the prediction held the run on controls {}: the drives cannot reach their \
                 references within the gate, or the identification cannot see enough of them",
                why.join(", ")
            ));
        }
        let answers: Vec<HoldAnswer> = held
            .into_iter()
            .map(|channel| HoldAnswer {
                channel,
                choice: HoldChoice::JudgeReachable,
            })
            .collect();
        e.resolve_hold(&answers)
            .map_err(|e| format!("the hold's answer was refused: {e}"))?;
    }
    // The run to its end, as `run_to_end` plays it, each play's record taken
    // as it is made: the last full-level play's for a case judged on a
    // band's spectral error.
    let reference_full = e.reference_full().to_vec();
    let mut band_spectral_error_db = None;
    let mut worst_end_pct = 0.0f64;
    let end = loop {
        let (state, phase) = e.state();
        if state == hertzforge_mimo_twr::RunState::Finished {
            break e.end().cloned().expect("finished implies an end");
        }
        let step = match phase {
            hertzforge_mimo_twr::Phase::Holding => e.advance(),
            _ => e.play().map(|_| ()),
        };
        for rec in e.take_play_records() {
            worst_end_pct = worst_end_pct.max(end_pct(&rec));
            if let Some(v) = band_spectral_error(spec, &reference_full, &rec) {
                band_spectral_error_db = Some(v);
            }
        }
        if let Err(err) = step {
            if e.state().0 != hertzforge_mimo_twr::RunState::Finished {
                return Err(format!("the run could not go on: {err}"));
            }
        }
    };
    let plays = e.reports().to_vec();
    let full: Vec<_> = plays
        .iter()
        .filter(|p| p.rung_db >= -1e-9 && p.kind == PlayKind::Play)
        .collect();
    let last = full.last();
    let calls: Vec<_> = plays.iter().filter_map(|p| p.law_call.as_ref()).collect();
    let measure = CaseMeasure {
        plays: plays.len(),
        full_level_plays: full.len(),
        outcome: end.outcome,
        reason: end.reason.clone(),
        end_detail: end.detail.clone(),
        global_rms_error_pct: last.map(|p| p.verdict.global_rms_error_pct),
        worst_rms_error_pct: last.map(|p| {
            p.verdict
                .controls
                .iter()
                .fold(0.0f64, |m, c| m.max(c.rms_error_pct))
        }),
        limited_plays: plays.iter().filter(|p| p.limited).count(),
        limit_peak,
        band_spectral_error_db,
        worst_end_pct,
        slowest_call_s: calls.iter().fold(0.0f64, |m, c| m.max(c.took_s)),
        budget_s: calls.iter().fold(0.0f64, |m, c| m.max(c.budget_s)),
        took_s: started.elapsed().as_secs_f64(),
        grid_points: plan.grid_points,
        identification_s: plan.seconds,
        identify_took_s,
        untrusted_share_pct: shares.0,
        unreachable_pct: shares.1,
    };
    Ok((
        CaseRun {
            plays,
            outcome: end.outcome,
            band_spectral_error_db,
            end_trip: end.trip.clone(),
        },
        measure,
    ))
}

/// The largest first or last sample of any of `rec`'s drives, in percent of
/// that drive's peak; 0 for a drive that is all zero.
pub fn end_pct(rec: &hertzforge_mimo_twr::PlayRecord) -> f64 {
    let n = rec.record_len;
    rec.drives
        .chunks(n.max(1))
        .filter(|x| x.len() == n && n > 0)
        .map(|x| {
            let pk = x.iter().fold(0.0f64, |m, v| m.max(v.abs()));
            if pk > 0.0 {
                100.0 * x[0].abs().max(x[n - 1].abs()) / pk
            } else {
                0.0
            }
        })
        .fold(0.0f64, f64::max)
}

fn round(v: f64) -> Value {
    num(crate::views::round_to(v, 3))
}

/// One case's line in the check report: its verdict, the number that
/// decided it, and with the case's measure `m` the run's plays, how it ended,
/// its last full-level errors, the plays a guard limited, the limit bound
/// where there is one, the band's spectral error where the case is judged on
/// one, and the law's slowest call against its budget;
/// without one (the case could not run) those are null.
pub fn case_json(v: &CaseVerdict, m: Option<&CaseMeasure>) -> Value {
    json!({
        "case": v.case.name(),
        "structure": v.case.structure(),
        "description": v.case.describe(),
        "scored": v.scored,
        "passed": v.passed,
        "failed": v.failed,
        "number": round(v.number),
        "detail": v.detail,
        "plays": m.map(|m| m.plays),
        "full_level_plays": m.map(|m| m.full_level_plays),
        "outcome": m.map(|m| outcome_name(m.outcome)),
        "reason": m.map(|m| m.reason.clone()),
        "end_detail": m.map(|m| m.end_detail.clone()),
        "global_rms_error_pct": m.and_then(|m| m.global_rms_error_pct).map(round),
        "worst_rms_error_pct": m.and_then(|m| m.worst_rms_error_pct).map(round),
        "limited_plays": m.map(|m| m.limited_plays),
        "limit_peak": m.and_then(|m| m.limit_peak).map(round),
        "band_spectral_error_db": m.and_then(|m| m.band_spectral_error_db).map(round),
        "worst_call_ms": m.map(|m| round(m.slowest_call_s * 1e3)),
        "budget_ms": m.map(|m| round(m.budget_s * 1e3)),
        "took_s": m.map(|m| round(m.took_s)),
    })
}

/// Run the check of `factory`'s law (catalog id `law_id`): every case its
/// manifest accepts, telling `progress` as each starts and ends. Returns the
/// verdicts and each case's line in the report.
pub fn run_check(
    law_id: &str,
    factory: Arc<dyn MimoTwrLawFactory>,
    progress: &mut dyn FnMut(Value),
) -> (Vec<CaseVerdict>, Vec<Value>) {
    let cases = tcheck::cases_for(&factory.manifest());
    let of = cases.len();
    let mut verdicts = Vec::with_capacity(of);
    let mut lines = Vec::with_capacity(of);
    for (index, spec) in cases.iter().enumerate() {
        progress(
            json!({"law_id": law_id, "index": index, "of": of, "case": spec.case.name(),
                        "state": "running", "result": null}),
        );
        let mut measure = None;
        let v = tcheck::run_check_case(spec, |spec| {
            let (run, m) = run_case(spec, law_id, factory.clone())?;
            measure = Some(m);
            Ok(run)
        });
        let line = case_json(&v, measure.as_ref());
        progress(
            json!({"law_id": law_id, "index": index, "of": of, "case": spec.case.name(),
                        "state": "done", "result": line.clone()}),
        );
        verdicts.push(v);
        lines.push(line);
    }
    (verdicts, lines)
}

/// The `laws.check` report: passed when every scored case passed.
pub fn report_json(verdicts: &[CaseVerdict], lines: Vec<Value>, recorded: bool) -> Value {
    json!({
        "passed": tcheck::check_passed(verdicts),
        "recorded": recorded,
        "tool_version": MIMO_TWR_CHECK_VERSION,
        "cases": lines,
    })
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_mimo_twr_laws::check::MimoTwrCheckCase;

    #[test]
    fn mimo_twr_the_check_s_transforms_use_the_negative_exponent_and_invert() {
        let n = 16;
        let mut x = vec![0.0; n];
        x[1] = 1.0;
        let spectrum = rfft(&x);
        let w = -std::f64::consts::TAU / n as f64;
        assert!(
            (spectrum[1] - C64::new(w.cos(), w.sin())).norm() < 1e-12,
            "{:?}",
            spectrum[1]
        );
        let y: Vec<f64> = (0..n)
            .map(|k| (k as f64 * 0.7).sin() + 0.1 * k as f64)
            .collect();
        let back = irfft(&rfft(&y), n);
        for (a, b) in y.iter().zip(&back) {
            assert!((a - b).abs() < 1e-12);
        }
    }

    #[test]
    fn mimo_twr_the_check_s_reference_is_at_full_level_and_carries_its_transient() {
        let spec = MimoTwrCheckCase::Linear4x4.spec();
        let s = structure(&spec).unwrap();
        let r = reference(&spec, s);
        assert_eq!(r.columns.len(), s.n_controls());
        assert_eq!(r.frames, section_len(&spec, s.rate_hz()));
        assert_eq!(
            r.frames + (2.0 * CHECK_LEAD_S * s.rate_hz()) as usize,
            spec.record_len
        );
        r.validate().unwrap();
        let rms = |x: &[f64]| (x.iter().map(|v| v * v).sum::<f64>() / x.len() as f64).sqrt();
        for c in &r.columns {
            assert!((rms(&c.samples) / s.full_level_g_rms() - 1.0).abs() < 1e-9);
        }
        let spec = MimoTwrCheckCase::ShortTransient.spec();
        let Perturbation::Transient {
            at_s,
            burst_s,
            burst_rel,
        } = spec.perturbation
        else {
            panic!("the transient case has a transient");
        };
        let t = reference(&spec, s);
        assert_eq!(t.frames, 8192, "a 1 s reference");
        let mut plain = MimoTwrCheckCase::ShortTransient.spec();
        plain.perturbation = Perturbation::None;
        let p = reference(&plain, s);
        let fs = s.rate_hz();
        let mid = ((at_s + burst_s / 2.0) * fs).round() as usize;
        let ratio = t.columns[0].samples[mid] / p.columns[0].samples[mid];
        assert!((ratio - burst_rel).abs() < 0.01, "{ratio}");
        let before = (at_s * fs) as usize - 1;
        assert_eq!(t.columns[0].samples[before], p.columns[0].samples[before]);
    }

    #[test]
    fn mimo_twr_the_check_s_reached_responses_give_back_the_reference_at_the_controls() {
        let spec = MimoTwrCheckCase::LimitChannel.spec();
        let s = structure(&spec).unwrap();
        let m = model(&spec, s).unwrap();
        let r = reference(&spec, s);
        let e = MimoTwrEngine::new(
            config(&spec, s, &r, "matrix", 1.0),
            Arc::new(r),
            hertzforge_mimo_twr_laws::resolve_builtin("matrix").unwrap(),
            crate::mimo_twr::run::whole_call,
        )
        .unwrap();
        let full = e.reference_full();
        let n = full.len() / s.n_controls();
        let y = responses_when_reached(s, &m, full, n).unwrap();
        for c in 0..s.n_controls() {
            let (a, b) = (&full[c * n..(c + 1) * n], &y[c * n..(c + 1) * n]);
            let err = a.iter().zip(b).map(|(x, y)| (x - y).powi(2)).sum::<f64>();
            let tot = a.iter().map(|x| x * x).sum::<f64>();
            assert!(
                (err / tot).sqrt() < 0.02,
                "control {c}: {}",
                (err / tot).sqrt()
            );
        }
        let peak = limit_peak_when_reached(s, &m, full, n).unwrap();
        assert!(peak.is_finite() && peak > 0.0);
    }

    /// Every case is set up with the protocol's first-drive bound.
    #[test]
    fn mimo_twr_the_check_s_setup_takes_the_protocol_s_first_drive_bound() {
        let want = crate::mimo_twr::config::parse(&json!({
            "fs_hz": 8192, "channels": [
                {"channel": "0", "role": "control"}, {"channel": "1", "role": "drive"}],
            "reference": {"sha256": "a".repeat(64),
                          "columns": [{"column": "c0", "channel": "0"}]}}))
        .unwrap()
        .config
        .limits
        .first_drive_ratio;
        for case in MimoTwrCheckCase::ALL {
            let spec = case.spec();
            let s = structure(&spec).unwrap();
            let r = reference(&spec, s);
            let c = config(&spec, s, &r, "matrix", 1.0);
            assert_eq!(c.limits.first_drive_ratio, want, "{}", case.name());
            assert_eq!(c.limits.first_drive_ratio, 2.0, "{}", case.name());
        }
    }

    #[test]
    fn mimo_twr_the_check_s_light_mode_and_output_lag_change_only_the_structure_they_name() {
        let s = TwrStructure::Linear4x4;
        let PlantModel::Jointed(plain) = s.build().model else {
            panic!("jointed");
        };
        let PlantModel::Jointed(light) = model(&MimoTwrCheckCase::LightMode.spec(), s).unwrap()
        else {
            panic!("jointed");
        };
        assert_eq!(light.modes.len(), plain.modes.len() + 1);
        let added = light.modes.last().unwrap();
        assert_eq!((added.f_hz, added.zeta), (250.0, 5e-4));
        assert!(
            2.0 * added.zeta * added.f_hz < 1.0,
            "narrower than the 1 Hz grid"
        );
        let PlantModel::Jointed(lag) = model(&MimoTwrCheckCase::OutputLag.spec(), s).unwrap()
        else {
            panic!("jointed");
        };
        assert_eq!(
            lag.transport_delay_samples,
            plain.transport_delay_samples + 64
        );
        assert_eq!(lag.modes.len(), plain.modes.len());
    }

    /// Row 9a (the third amendment): the linear structure with one mode at
    /// 600 Hz the drives act on in opposition. The structure's own
    /// condition number across the band, at 1 Hz lines, is printed with
    /// where its largest falls: lines about the mode are near-singular
    /// (over 31.6) where the plain structure has none, and few lines are.
    #[test]
    fn mimo_twr_the_near_singular_lines_row_adds_one_opposed_mode_near_singular_about_it() {
        use hertzforge_sdm::linalg::condition_numbers;
        use hertzforge_sdm::MatrixStack;
        let s = TwrStructure::Linear4x4;
        let PlantModel::Jointed(plain) = s.build().model else {
            panic!("jointed");
        };
        let spec = MimoTwrCheckCase::NearSingularLines.spec();
        let PlantModel::Jointed(p) = model(&spec, s).unwrap() else {
            panic!("jointed");
        };
        assert_eq!(p.modes.len(), plain.modes.len() + 1);
        assert_eq!(p.modes[..plain.modes.len()], plain.modes[..]);
        assert_eq!(p.transport_delay_samples, plain.transport_delay_samples);
        let m = p.modes.last().unwrap();
        assert_eq!((m.f_hz, m.zeta), (600.0, 0.02));
        let g = 0.15 * 6.0;
        assert_eq!(m.input_shape, vec![g, -g, g, -g]);
        assert_eq!(m.output_shape, vec![1.0, -1.0, 1.0, -1.0]);
        let (lo, hi) = s.band_hz();
        let freqs: Vec<f64> = (lo.ceil() as usize..=hi.floor() as usize)
            .map(|k| k as f64)
            .collect();
        let nc = s.n_controls();
        let (_, nd) = s.dims();
        let cond = |p: &hertzforge_hal_sim::JointedPlant| {
            let h = p.frf_at_envelope(&freqs, s.rate_hz(), &vec![0.0; p.modes.len()]);
            let mut hc = MatrixStack::zeros(freqs.len(), nc, nd);
            for l in 0..freqs.len() {
                for r in 0..nc {
                    for c in 0..nd {
                        hc.data_mut()[(l * nc + r) * nd + c] = h.get(l, r, c);
                    }
                }
            }
            condition_numbers(&hc).unwrap()
        };
        let (c0, c1) = (cond(&plain), cond(&p));
        let top = |c: &[f64]| {
            c.iter()
                .enumerate()
                .fold((0, 0.0f64), |a, (i, &v)| if v > a.1 { (i, v) } else { a })
        };
        let (i0, m0) = top(&c0);
        let (i1, m1) = top(&c1);
        let over = c1.iter().filter(|&&v| v > 31.6).count();
        eprintln!(
            "the structure's condition: plain at most {m0:.1} at {} Hz; with the opposed \
             mode at most {m1:.1} at {} Hz, {over} lines over 31.6",
            freqs[i0], freqs[i1]
        );
        // About the mode the plain structure is well conditioned and the
        // opposed mode makes lines near-singular; few lines are.
        let about = |c: &[f64]| {
            freqs
                .iter()
                .zip(c)
                .filter(|(f, &v)| (400.0..=800.0).contains(*f) && v > 31.6)
                .count()
        };
        assert_eq!(about(&c0), 0);
        assert!(about(&c1) > 0);
        assert!(m1 > 2.0 * m0, "{m1} against {m0}");
        assert!((400.0..=800.0).contains(&freqs[i1]), "{}", freqs[i1]);
        assert!(over < freqs.len() / 10, "{over}");
    }

    /// Row 5a (the amendment of 2026-11-30): the band-limited one-frame
    /// delay's reference has nothing above 500 Hz, and the run's band is the
    /// same; every other case keeps the structure's.
    #[test]
    fn mimo_twr_the_band_limited_delay_s_reference_and_band_stop_at_500_hz() {
        let spec = MimoTwrCheckCase::TransportDelayOneFrame.spec();
        let s = structure(&spec).unwrap();
        assert_eq!(band(&spec, s), (10.0, 500.0));
        let r = reference(&spec, s);
        let c = config(&spec, s, &r, "matrix", 1.0);
        assert_eq!(c.band_hz, Some([10.0, 500.0]));
        let fs = s.rate_hz();
        for col in &r.columns {
            let n = col.samples.len().next_power_of_two();
            let mut x = col.samples.clone();
            x.resize(n, 0.0);
            let sp = rfft(&x);
            let df = fs / n as f64;
            let (mut inside, mut above) = (0.0, 0.0);
            for (k, z) in sp.iter().enumerate() {
                if k as f64 * df <= 500.0 {
                    inside += z.norm_sqr();
                } else if k as f64 * df >= 600.0 {
                    above += z.norm_sqr();
                }
            }
            // The fades leak a little past the band's edge, nothing more.
            assert!(above < 1e-4 * inside, "{} above 600 Hz", above / inside);
        }
        for case in MimoTwrCheckCase::ALL {
            if case == MimoTwrCheckCase::TransportDelayOneFrame {
                continue;
            }
            let spec = case.spec();
            let s = structure(&spec).unwrap();
            assert_eq!(band(&spec, s), s.band_hz(), "{}", case.name());
        }
    }

    /// Row 5a (the ruling of 2026-11-30, check version 6): the row's setup
    /// states a grid of twice the default's points, half its spacing (16 384
    /// points, 0.5 Hz at 8192 Hz); every other row leaves the grid to the
    /// engine's default.
    #[test]
    fn mimo_twr_the_band_limited_delay_s_setup_states_the_finer_grid() {
        let spec = MimoTwrCheckCase::TransportDelayOneFrame.spec();
        let s = structure(&spec).unwrap();
        let r = reference(&spec, s);
        let c = config(&spec, s, &r, "matrix", 1.0);
        let default = hertzforge_mimo_twr::ident::grid_points(None, s.rate_hz()).unwrap();
        assert_eq!(default, 8192);
        assert_eq!(c.identification.grid_points, Some(16_384));
        assert_eq!(s.rate_hz() / 16_384.0, 0.5);
        for case in MimoTwrCheckCase::ALL {
            if case == MimoTwrCheckCase::TransportDelayOneFrame {
                continue;
            }
            let spec = case.spec();
            let s = structure(&spec).unwrap();
            let r = reference(&spec, s);
            let c = config(&spec, s, &r, "matrix", 1.0);
            assert_eq!(c.identification.grid_points, None, "{}", case.name());
        }
    }

    /// Row 10 (the amendment of 2026-11-30): the runner measures the worst
    /// control's error in the third-octave bands from 200 to 315 Hz on the
    /// reference section; content outside them does not count.
    #[test]
    fn mimo_twr_the_runner_measures_the_light_mode_s_bands_on_the_section() {
        let spec = MimoTwrCheckCase::LightMode.spec();
        let s = structure(&spec).unwrap();
        let fs = s.rate_hz();
        let n = spec.record_len;
        let lead = (CHECK_LEAD_S * fs).round() as usize;
        let tone = |hz: f64, a: f64| -> Vec<f64> {
            (0..n)
                .map(|i| {
                    if i < lead || i >= n - lead {
                        0.0
                    } else {
                        a * (std::f64::consts::TAU * hz * i as f64 / fs).sin()
                    }
                })
                .collect()
        };
        let add = |a: Vec<f64>, b: Vec<f64>| -> Vec<f64> {
            a.iter().zip(&b).map(|(x, y)| x + y).collect()
        };
        // Two controls; the reference has a tone in each judged band (200,
        // 250 and 315 Hz) and one at 1000 Hz, in each.
        let rest = add(tone(200.0, 1.0), tone(315.0, 1.0));
        let r0 = add(add(tone(250.0, 1.0), tone(1000.0, 1.0)), rest.clone());
        let reference_full: Vec<f64> = [r0.clone(), r0.clone()].concat();
        // Control 1 at twice the reference at 250 Hz, control 0 off at 1000
        // Hz only.
        let y0 = add(add(tone(250.0, 1.0), tone(1000.0, 5.0)), rest.clone());
        let y1 = add(add(tone(250.0, 2.0), tone(1000.0, 1.0)), rest);
        let rec = PlayRecord {
            play_index: 9,
            kind: PlayKind::Play,
            rung_db: 0.0,
            fs_hz: fs,
            record_len: n,
            lag_frames: 0,
            control_ids: vec!["0".into(), "1".into()],
            controls: [y0, y1].concat(),
            limit_ids: Vec::new(),
            limits: Vec::new(),
            drive_ids: Vec::new(),
            drives: Vec::new(),
        };
        let e = band_spectral_error(&spec, &reference_full, &rec).unwrap();
        assert!((e - 20.0 * 2f64.log10()).abs() < 0.05, "{e}");
        // Another case is not judged on a band's error.
        let other = MimoTwrCheckCase::Linear4x4.spec();
        assert_eq!(band_spectral_error(&other, &reference_full, &rec), None);
        // Nor a play below full level.
        let mut low = rec.clone();
        low.rung_db = -3.0;
        assert_eq!(band_spectral_error(&spec, &reference_full, &low), None);
    }

    /// rms about the mean.
    fn rms_about_mean(x: &[f64]) -> f64 {
        let m = x.iter().sum::<f64>() / x.len().max(1) as f64;
        (x.iter().map(|v| (v - m) * (v - m)).sum::<f64>() / x.len().max(1) as f64).sqrt()
    }

    /// Row 3 through the engine, as the check plays it (the tall 6 x 3, each
    /// control judged against its reachable reference): every control's
    /// error by play at full level and the run's end, and the law's fixed
    /// point against the reachable reference. The fixed point is computed
    /// per record line of the band from the model the law gets (interpolated
    /// as the law interpolates it, with its mask) and the structure's own
    /// small-signal response aligned to the model, `D = (Hm' W Hs)+ Hm' W R`
    /// (the tall `matrix` law's settled drive, whatever its regularization),
    /// and judged on the section about the mean as the engine judges. Against
    /// a reachable reference that is zero on each control's untrusted lines
    /// the fixed point was over the gate on three controls; against the
    /// model's response held to the reference there it is under it.
    #[test]
    fn mimo_twr_the_tall_6x3_row_s_fixed_point_is_within_the_gate_of_its_reachable_reference() {
        use hertzforge_mimo_twr::law_math::inverse::{line_inverse, Regularization};
        use hertzforge_mimo_twr::law_math::model::ModelGrid;
        let spec = MimoTwrCheckCase::Tall6x3.spec();
        let s = structure(&spec).unwrap();
        let m = model(&spec, s).unwrap();
        let r = Arc::new(reference(&spec, s));
        let factory = hertzforge_mimo_twr_laws::resolve_builtin("matrix").unwrap();
        let mut e = MimoTwrEngine::new(
            config(&spec, s, &r, "matrix", f64::MAX),
            r,
            factory,
            crate::mimo_twr::run::whole_call,
        )
        .unwrap();
        e.arm(
            Box::new(station(&spec, s, m.clone())),
            table(s),
            StationClass::HertzforgeSim,
        )
        .unwrap();
        let p = e.identify().unwrap().clone();
        let answers: Vec<HoldAnswer> = p
            .controls
            .iter()
            .filter(|c| c.held)
            .map(|c| HoldAnswer {
                channel: c.channel.clone(),
                choice: HoldChoice::JudgeReachable,
            })
            .collect();
        if !answers.is_empty() {
            e.resolve_hold(&answers).unwrap();
        }
        let end = e.run_to_end().unwrap();
        for p in e.reports().iter().filter(|p| p.rung_db >= -1e-9) {
            eprintln!(
                "play {} at full level: {:.2?} %",
                p.play_index,
                p.verdict
                    .controls
                    .iter()
                    .map(|c| c.rms_error_pct)
                    .collect::<Vec<_>>()
            );
        }
        eprintln!(
            "row 3 ended {:?} ({}: {}) after {} plays",
            end.outcome,
            end.reason,
            end.detail,
            e.reports().len()
        );

        // The law's fixed point.
        let setup = e.setup().unwrap().clone();
        let (nc, nd, n, fs) = (setup.controls, setup.drives, setup.record_len, setup.fs_hz);
        let lm = hertzforge_mimo_twr::law_math::Model {
            df_hz: setup.model.grid_df_hz,
            lines: setup.model.lines(),
            controls: nc,
            drives: nd,
            response: setup.model.response.data().to_vec(),
            trusted: setup.model.trusted.clone(),
        };
        let grid = ModelGrid::new(&lm).unwrap();
        let PlantModel::Jointed(jp) = &m else {
            panic!("jointed");
        };
        let true_at = |freqs: &[f64]| jp.frf_at_envelope(freqs, fs, &vec![0.0; jp.modes.len()]);
        // The structure's response aligned to the model: the whole frames'
        // delay that brings it closest on the trusted entries.
        let probe: Vec<f64> = (1..setup.model.lines())
            .step_by(7)
            .map(|l| l as f64 * lm.df_hz)
            .filter(|f| *f >= setup.band_lo_hz && *f <= setup.band_hi_hz)
            .collect();
        let ht = true_at(&probe);
        let mut hm = vec![C64::new(0.0, 0.0); nc * nd];
        let mismatch = |lag: f64| -> f64 {
            let (mut num, mut den) = (0.0, 0.0);
            let mut hm = vec![C64::new(0.0, 0.0); nc * nd];
            for (l, &f) in probe.iter().enumerate() {
                grid.response_at(f, &mut hm);
                let turn = C64::from_polar(1.0, std::f64::consts::TAU * f * lag / fs);
                for c in 0..nc {
                    if !grid.trusted_at(f, c) {
                        continue;
                    }
                    for d in 0..nd {
                        num += (hm[c * nd + d] - ht.get(l, c, d) * turn).norm_sqr();
                        den += hm[c * nd + d].norm_sqr();
                    }
                }
            }
            (num / den).sqrt()
        };
        let lag = (-256..=256)
            .map(|l| l as f64)
            .min_by(|a, b| mismatch(*a).total_cmp(&mismatch(*b)))
            .unwrap();
        let fit = mismatch(lag);
        eprintln!("the model against the structure on trusted entries: {fit:.4} at {lag} frames");
        assert!(
            fit < 0.1,
            "the structure's response does not line up with the model"
        );
        let reach = e.reachable_reference().unwrap().to_vec();
        let full = e.reference_full().to_vec();
        let spectra: Vec<Vec<C64>> = (0..nc).map(|c| rfft(&full[c * n..(c + 1) * n])).collect();
        let lines: Vec<usize> = (0..=n / 2)
            .filter(|&k| {
                let f = k as f64 * fs / n as f64;
                f >= setup.band_lo_hz && f <= setup.band_hi_hz
            })
            .collect();
        let freqs: Vec<f64> = lines.iter().map(|&k| k as f64 * fs / n as f64).collect();
        let hs = true_at(&freqs);
        let mut y = vec![vec![C64::new(0.0, 0.0); n / 2 + 1]; nc];
        let exact = Regularization::Truncate {
            condition_limit: f64::INFINITY,
        };
        for (l, (&k, &f)) in lines.iter().zip(&freqs).enumerate() {
            grid.response_at(f, &mut hm);
            let w: Vec<f64> = (0..nc)
                .map(|c| {
                    if grid.trusted_at(f, c) {
                        setup.weights[c]
                    } else {
                        0.0
                    }
                })
                .collect();
            if w.iter().all(|v| *v == 0.0) {
                continue;
            }
            let turn = C64::from_polar(1.0, std::f64::consts::TAU * f * lag / fs);
            let hsl: Vec<C64> = (0..nc * nd)
                .map(|i| hs.get(l, i / nd, i % nd) * turn)
                .collect();
            // A = Hm' W Hs (drives x drives), b = Hm' W R.
            let mut a = vec![C64::new(0.0, 0.0); nd * nd];
            let mut b = vec![C64::new(0.0, 0.0); nd];
            for c in 0..nc {
                for i in 0..nd {
                    let g = hm[c * nd + i].conj() * w[c];
                    b[i] += g * spectra[c][k];
                    for j in 0..nd {
                        a[i * nd + j] += g * hsl[c * nd + j];
                    }
                }
            }
            let inv = line_inverse(&a, nd, nd, &vec![1.0; nd], exact, 0.0).unwrap();
            let dv: Vec<C64> = (0..nd)
                .map(|i| (0..nd).fold(C64::new(0.0, 0.0), |acc, j| acc + inv.z[i * nd + j] * b[j]))
                .collect();
            for (c, yc) in y.iter_mut().enumerate() {
                yc[k] = (0..nd).fold(C64::new(0.0, 0.0), |acc, d| acc + hsl[c * nd + d] * dv[d]);
            }
        }
        let (a, b) = (setup.section_start, setup.section_start + setup.section_len);
        let fixed: Vec<f64> = (0..nc)
            .map(|c| {
                let yc = irfft(&y[c], n);
                let rc = &reach[c * n..(c + 1) * n];
                let diff: Vec<f64> = (a..b).map(|i| yc[i] - rc[i]).collect();
                100.0 * rms_about_mean(&diff) / rms_about_mean(&rc[a..b])
            })
            .collect();
        eprintln!("the law's fixed point against the reachable reference: {fixed:.2?} %");
        for (c, v) in fixed.iter().enumerate() {
            assert!(*v <= CHECK_GATE_PCT_FOR_TEST, "control {c}: {v:.2} %");
        }
    }

    /// The identification's grid on every case of the check for `matrix`:
    /// the default (the smallest power of two at or over the rate, 8192
    /// points at 8192 Hz, 1 Hz) against half its spacing (16 384 points,
    /// 0.5 Hz). For each, the case's verdict, each control's untrusted share
    /// and unreachable part, and the identification's planned station time
    /// and its wall-clock time; then the planned time at 12 800 Hz and the
    /// law file's figure at the largest setup on each grid. A measurement,
    /// run by hand: `cargo test -p sds-control --lib
    /// mimo_twr_measure_the_identification_grid -- --ignored --nocapture`.
    #[test]
    #[ignore = "a measurement, minutes long"]
    fn mimo_twr_measure_the_identification_grid_on_every_row() {
        use hertzforge_mimo_twr::limits::{
            law_file_lowered_bytes, LAW_FILE_MEMORY_BYTES, MAX_CONTROLS, MAX_DRIVES, MAX_LIMITS,
            MAX_RECORD_LEN,
        };
        let factory = hertzforge_mimo_twr_laws::resolve_builtin("matrix").unwrap();
        for spec in tcheck::cases_for(&factory.manifest()) {
            let default = structure(&spec)
                .ok()
                .and_then(|s| hertzforge_mimo_twr::ident::grid_points(None, s.rate_hz()).ok());
            for grid in [default, Some(16_384usize)] {
                let v = tcheck::run_check_case(&spec, |sp| {
                    run_case_on_grid(sp, "matrix", factory.clone(), grid).map(|(run, m)| {
                        eprintln!(
                            "{} grid {}: identification {:.2} s planned, {:.2} s to compute; \
                             untrusted share {:.2?} %; unreachable on trusted lines {:.2?} %; \
                             {} plays ({} at full level), ended {:?}, last full-level {:?} \
                             (worst {:?}); took {:.1} s",
                            sp.case.name(),
                            m.grid_points,
                            m.identification_s,
                            m.identify_took_s,
                            m.untrusted_share_pct,
                            m.unreachable_pct,
                            m.plays,
                            m.full_level_plays,
                            m.outcome,
                            m.global_rms_error_pct,
                            m.worst_rms_error_pct,
                            m.took_s
                        );
                        run
                    })
                });
                eprintln!(
                    "{} grid {grid:?}: passed {}, failed {:?}, {:.3}: {}",
                    spec.case.name(),
                    v.passed,
                    v.failed,
                    v.number,
                    v.detail
                );
            }
        }
        // The station's time identification plans at 12 800 Hz.
        for case in [
            MimoTwrCheckCase::Linear4x4,
            MimoTwrCheckCase::Tall6x3,
            MimoTwrCheckCase::Wide3x6,
            MimoTwrCheckCase::LimitChannel,
        ] {
            let spec = case.spec();
            let s = structure(&spec).unwrap();
            for fs in [8192.0, 12_800.0] {
                let section = (2.0 * fs) as usize;
                let r = ReferenceSet {
                    sha256: "b".repeat(64),
                    fs_hz: fs,
                    frames: section,
                    columns: (0..s.n_controls())
                        .map(|c| ReferenceColumn {
                            name: format!("c{c}"),
                            units: "g".into(),
                            samples: random(section, fs, (10.0, 2000.0), 1.0, 3 + c as u64),
                        })
                        .collect(),
                };
                for grid in [None, Some(16_384usize), Some(32_768)] {
                    let mut cfg = config(&spec, s, &r, "matrix", f64::MAX);
                    cfg.fs_hz = fs;
                    cfg.identification.grid_points = grid;
                    let e = MimoTwrEngine::new(
                        cfg,
                        Arc::new(r.clone()),
                        factory.clone(),
                        crate::mimo_twr::run::whole_call,
                    );
                    let plan = e
                        .map_err(|e| e.to_string())
                        .and_then(|e| e.identification_plan().map_err(|e| e.to_string()));
                    match plan {
                        Ok(p) => eprintln!(
                            "{} at {fs} Hz, grid {grid:?}: {} points, {} blocks, {} frames, \
                             {:.2} s planned (quiet {} frames before arming)",
                            case.name(),
                            p.grid_points,
                            p.blocks,
                            p.frames,
                            p.seconds,
                            p.quiet_frames
                        ),
                        Err(why) => {
                            eprintln!("{} at {fs} Hz, grid {grid:?}: refused: {why}", case.name())
                        }
                    }
                }
            }
        }
        // The law file's figure at the largest setup on each grid.
        let seg = hertzforge_mimo_twr::Segmenting::for_law_file(
            MAX_CONTROLS,
            MAX_LIMITS,
            MAX_DRIVES,
            MAX_RECORD_LEN,
        )
        .map(|s| s.segment_len)
        .unwrap_or(MAX_RECORD_LEN);
        for points in [8192usize, 16_384, 32_768] {
            let bytes =
                law_file_lowered_bytes(MAX_CONTROLS, MAX_LIMITS, MAX_DRIVES, points / 2 + 1, seg);
            eprintln!(
                "largest setup, grid {points}: {bytes} bytes ({:.1} MiB) against the cap of {} \
                 MiB, one call {seg} frames",
                bytes as f64 / (1 << 20) as f64,
                LAW_FILE_MEMORY_BYTES >> 20
            );
        }
    }

    /// The unseen drive's two readings, read before every play, on every
    /// check row with more drives than controls, at the check's own seed and
    /// at the engine tests' seed (11), on the default grid and on half its
    /// spacing, for each built-in law: the largest share and the largest
    /// peak against its ceiling over every play. A measurement, run by hand:
    /// `cargo test -p sds-control --lib mimo_twr_measure_the_unseen_drive --
    /// --ignored --nocapture`.
    #[test]
    #[ignore = "a measurement, minutes long"]
    fn mimo_twr_measure_the_unseen_drive_of_the_built_in_laws_on_wide_rows() {
        for id in hertzforge_mimo_twr::BUILTIN_LAW_IDS {
            let factory = hertzforge_mimo_twr_laws::resolve_builtin(id).unwrap();
            for case in wide_rows() {
                if !factory.manifest().shapes.contains(&case.shape()) {
                    eprintln!(
                        "UNSEEN {id} {}: not run, the law takes no wide setup",
                        case.name()
                    );
                    continue;
                }
                let base = case.spec();
                for seed in [base.seed, 11] {
                    let mut spec = base.clone();
                    spec.seed = seed;
                    let default = structure(&spec)
                        .ok()
                        .and_then(|s| {
                            hertzforge_mimo_twr::ident::grid_points(None, s.rate_hz()).ok()
                        })
                        .unwrap();
                    for grid in [default, 2 * default] {
                        match run_case_on_grid(&spec, id, factory.clone(), Some(grid)) {
                            Ok((run, m)) => {
                                let (mut share, mut pct, mut volts) = (0.0f64, 0.0f64, 0.0f64);
                                let (mut at_share, mut at_pct) = (0u64, 0u64);
                                for p in &run.plays {
                                    let Some(u) = &p.unseen_drive else { continue };
                                    if u.share_pct > share {
                                        share = u.share_pct;
                                        at_share = p.play_index;
                                    }
                                    let (w, d) = u.worst_peak();
                                    if w > pct {
                                        pct = w;
                                        volts = u.peak_v[d];
                                        at_pct = p.play_index;
                                    }
                                }
                                eprintln!(
                                    "UNSEEN {id} {} seed {seed:#x} grid {grid}: share max \
                                     {share:.4} % (play {at_share}); peak max {pct:.4} % of \
                                     ceiling, {volts:.5} V (play {at_pct}); {} plays ({} at full \
                                     level), ended {:?} {}",
                                    case.name(),
                                    m.plays,
                                    m.full_level_plays,
                                    m.outcome,
                                    m.reason
                                );
                            }
                            Err(why) => eprintln!(
                                "UNSEEN {id} {} seed {seed:#x} grid {grid}: not run: {why}",
                                case.name()
                            ),
                        }
                    }
                }
            }
        }
    }

    /// The check's rows with more drives than controls, but the unseen
    /// drive probe's, whose drive is not the law's alone.
    fn wide_rows() -> Vec<MimoTwrCheckCase> {
        MimoTwrCheckCase::ALL
            .into_iter()
            .filter(|c| c.shape() == hertzforge_mimo_twr::MimoShape::FewerControlsThanDrives)
            .filter(|c| !matches!(c.perturbation(), Perturbation::UnseenDrive { .. }))
            .collect()
    }

    /// No built-in law raises the unseen drive's alarm, let alone its stop,
    /// on any row of the check (but the probe's, whose drive is not the
    /// law's alone): on a wide row, where in-band drive the controls do not
    /// see is judged with drive outside the band, at the row's own seed and
    /// at the engine tests' seed (11); on a square or tall row, where drive
    /// outside the band alone is judged, at the row's seed. Each on its own
    /// grid: every play is read and reads under both alarms at their
    /// defaults.
    #[test]
    fn mimo_twr_no_built_in_law_raises_the_unseen_drive_alarm_on_any_row() {
        use hertzforge_mimo_twr::limits::{
            DEFAULT_UNSEEN_PEAK_ALARM_PCT, DEFAULT_UNSEEN_SHARE_ALARM_PCT,
        };
        use hertzforge_mimo_twr::{MimoShape, TripKind};
        let (mut runs, mut wide_runs, mut played) = (0, 0, 0);
        for id in hertzforge_mimo_twr::BUILTIN_LAW_IDS {
            let factory = hertzforge_mimo_twr_laws::resolve_builtin(id).unwrap();
            for case in MimoTwrCheckCase::ALL {
                if matches!(case.perturbation(), Perturbation::UnseenDrive { .. })
                    || !factory.manifest().shapes.contains(&case.shape())
                {
                    continue;
                }
                let wide = case.shape() == MimoShape::FewerControlsThanDrives;
                let seeds = if wide {
                    vec![case.spec().seed, 11]
                } else {
                    vec![case.spec().seed]
                };
                for seed in seeds {
                    let mut spec = case.spec();
                    spec.seed = seed;
                    let (run, m) = run_case(&spec, id, factory.clone())
                        .unwrap_or_else(|e| panic!("{id} {} {seed:#x}: {e}", case.name()));
                    let mut top = (0.0f64, 0.0f64);
                    for p in &run.plays {
                        let u = p.unseen_drive.as_ref().expect("every play is read");
                        top = (top.0.max(u.share_pct), top.1.max(u.worst_peak().0));
                        let unseen = |t: &hertzforge_mimo_twr::Trip| {
                            matches!(t.kind, TripKind::UnseenShare | TripKind::UnseenPeak)
                        };
                        assert!(
                            !p.alarms.iter().chain(p.trip.iter()).any(unseen),
                            "{id} {} {seed:#x} play {}: {:?} {:?}",
                            case.name(),
                            p.play_index,
                            p.trip,
                            p.alarms
                        );
                    }
                    assert_ne!(m.reason, "unseen_drive", "{id} {} {seed:#x}", case.name());
                    eprintln!(
                        "{id} {} {seed:#x}: {} plays, ended {}; largest share {:.4e} %, \
                         peak {:.4e} % of a ceiling",
                        case.name(),
                        m.plays,
                        m.reason,
                        top.0,
                        top.1
                    );
                    assert!(top.0 < DEFAULT_UNSEEN_SHARE_ALARM_PCT, "{top:?}");
                    assert!(top.1 < DEFAULT_UNSEEN_PEAK_ALARM_PCT, "{top:?}");
                    played += run.plays.len();
                    runs += 1;
                    if wide {
                        wide_runs += 1;
                    }
                }
            }
        }
        // matrix, gradient, followed and tempered on the wide row, each at
        // two seeds; paired takes no wide setup.
        assert_eq!(wide_runs, 8);
        assert!(runs > 40 && played > runs, "{runs} runs, {played} plays");
    }

    const CHECK_GATE_PCT_FOR_TEST: f64 = hertzforge_mimo_twr_laws::check::CHECK_GATE_PCT;
}
