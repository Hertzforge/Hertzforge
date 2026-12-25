//! How loud a check burst is and how long it takes, known before it is played: the levels
//! of `hertzforge_dsp::check_burst`, for several drives.

use super::held::{CHECK_BURST_FRAMES_PER_DRIVE, CHECK_BURST_MIN_FRAMES};
use super::*;
use hertzforge_dsp::check_burst::{
    noise_crest, over_ceiling, BurstCap, BurstLimit, BurstNoise, CheckTimes, Loudness,
    CHECK_BURST_S, CHECK_BURST_STEPS_DB, USUAL_LEVEL_STEPS,
};

/// A check burst before it is played.
#[derive(Debug, Clone, PartialEq)]
pub struct BurstPlan {
    /// Each drive, V rms, and the peak it is expected to reach.
    pub drives: Vec<Loudness>,
    /// Each response at the burst's level, by the model: the controls, then the limit
    /// channels.
    pub burst: Vec<Loudness>,
    /// The same responses in the test at full level, by the model.
    pub test: Vec<Loudness>,
    pub capped_by: BurstCap,
}

/// The loop a run of `cfg` closes at the settings `lc`.
fn loop_of(cfg: &MimoConfig, lc: &LoopConfig) -> LoopConfig {
    let mut lc = lc.clone();
    lc.overlap = 0.5;
    lc.blocks_per_window = cfg.estimation.blocks_per_loop(lc.nfft);
    lc
}

/// The segments that play before one is wholly a response to a change made now, for a lag
/// of `frames` and segments of `segment`. 0 for a lag under a segment: that segment's
/// response is mostly to its own drive, and the drive it is paired with is moved by the lag.
pub(super) fn segments_behind(frames: usize, segment: usize) -> usize {
    match frames / segment.max(1) {
        0 => 0,
        whole => whole + 1,
    }
}

/// The Welch frames a burst of `drives` drives records.
pub(super) fn burst_frames(drives: usize) -> usize {
    CHECK_BURST_MIN_FRAMES.max(CHECK_BURST_FRAMES_PER_DRIVE * drives)
}

/// What a check burst costs on a station that holds `held_frames` of drive ahead of its
/// inputs, beside the test's own identification: whole segments, as they are played.
pub fn check_times(cfg: &MimoConfig, lc: &LoopConfig, held_frames: usize) -> CheckTimes {
    let lc = loop_of(cfg, lc);
    let (segment, seconds) = (lc.window_len(), lc.segment_seconds());
    let hop = ((lc.nfft as f64) * (1.0 - cfg.estimation.overlap)).round();
    let frames = segment.saturating_sub(lc.nfft) / (hop as usize).max(1) + 1;
    let step = (1 + segments_behind(held_frames, segment)) as f64 * seconds;
    let record = burst_frames(cfg.n_drives())
        .div_ceil(frames)
        .max(((CHECK_BURST_S - 1e-6) / seconds).ceil() as usize) as f64
        * seconds;
    // Its last level step is the first segment of its record.
    let own = cfg.identification.frames.div_ceil(frames).max(1) - 1;
    CheckTimes {
        identification_s: USUAL_LEVEL_STEPS as f64 * step + own as f64 * seconds,
        burst_s: CHECK_BURST_STEPS_DB.len() as f64 * step + record,
        at_level_s: step + record,
    }
}

/// The densities the test's own limits are judged on: each controlled quantity against its
/// abort line, each limit channel, and each virtual limit.
struct Limits<'a> {
    cfg: &'a MimoConfig,
    virtual_rows: Option<MatrixStack>,
    band: (usize, usize),
}

/// One of them: the response's density per line, its ceiling, the lines that may be over it,
/// and the channel it is on, when it is on one.
struct Limited {
    density: Vec<f64>,
    ceiling: Vec<f64>,
    allowed: usize,
    channel: Option<u32>,
}

impl Limits<'_> {
    fn of(cfg: &MimoConfig) -> Limits<'_> {
        let lines = cfg.reference.sdm.lines();
        Limits {
            cfg,
            virtual_rows: stack_rows(&cfg.virtual_limits, lines),
            band: cfg.reference.band,
        }
    }

    /// Of the responses `auto` (line-major, the controls then the limit channels) and the
    /// controls' own matrix.
    fn on(&self, auto: &[f64], g_cc: &HermitianStack) -> Result<Vec<Limited>, MimoError> {
        let (cfg, band) = (self.cfg, self.band);
        let lines = cfg.reference.sdm.lines();
        let (n_c, n) = (cfg.n_controls(), cfg.n_controls() + cfg.limits.len());
        let column = |v: &[f64], cols: usize, i: usize| -> Vec<f64> {
            (0..lines).map(|l| v[l * cols + i]).collect()
        };
        let controlled = match &cfg.control_space {
            ControlSpace::Physical => g_cc.clone(),
            ControlSpace::Virtual { response } => la(pool::congruence(response, g_cc, band))?,
        };
        let controlled = hertzforge_sdm::linalg::diagonals(&controlled);
        let p = &cfg.protections;
        let allowed = abort_count(
            p.envelope_abort_lines,
            p.envelope_abort_percent,
            band.1 - band.0,
        );
        let n_r = cfg.n_reference();
        let upper = &cfg.reference.tolerances.abort_upper;
        let mut out: Vec<Limited> = (0..n_r)
            .map(|i| Limited {
                density: column(&controlled, n_r, i),
                ceiling: column(upper, n_r, i),
                allowed: allowed.max(1) - 1,
                channel: match cfg.control_space {
                    ControlSpace::Physical => cfg.controls.get(i).copied(),
                    ControlSpace::Virtual { .. } => None,
                },
            })
            .collect();
        out.extend(cfg.limits.iter().enumerate().map(|(i, l)| Limited {
            density: column(auto, n, n_c + i),
            ceiling: (0..lines).map(|k| l.ceiling(k)).collect(),
            allowed: 0,
            channel: Some(l.channel_index),
        }));
        if let Some(rows) = &self.virtual_rows {
            let g = la(pool::congruence(rows, g_cc, band))?;
            let g = hertzforge_sdm::linalg::diagonals(&g);
            let n_v = cfg.virtual_limits.len();
            out.extend(
                (cfg.virtual_limits.iter().enumerate()).map(|(i, l)| Limited {
                    density: column(&g, n_v, i),
                    ceiling: (0..lines).map(|k| l.ceiling(k)).collect(),
                    allowed: 0,
                    channel: None,
                }),
            );
        }
        Ok(out)
    }
}

/// The limit of the test that a burst's response has reached, by the estimate of its
/// present level so far.
pub(super) fn limit_reached(
    cfg: &MimoConfig,
    e: &Estimate,
    df_hz: f64,
) -> Result<Option<BurstLimit>, MimoError> {
    let band = cfg.reference.band;
    let on = Limits::of(cfg).on(&e.auto, &e.g_cc)?;
    Ok(on.iter().find_map(|l| {
        let (line, measured, limit) =
            over_ceiling(e.frames, &l.density, &l.ceiling, band, l.allowed)?;
        Some(BurstLimit {
            channel_index: l.channel,
            freq_hz: Some(line as f64 * df_hz),
            measured,
            limit,
        })
    }))
}

/// The matrix of the first `n` of `g`.
fn leading(g: &HermitianStack, n: usize, band: (usize, usize)) -> HermitianStack {
    let mut out = HermitianStack::zeros(g.lines(), n);
    for line in band.0..band.1 {
        for i in 0..n {
            for j in i..n {
                out.set(line, i, j, g.get(line, i, j));
            }
        }
    }
    out
}

/// Every response's density in the test at full level, by the model: the drives that bring
/// the controlled quantities to the reference, each line held down where a limit channel's
/// ceiling holds it, and the whole of it where a drive's ceiling does.
fn at_full_level(cfg: &MimoConfig, frf: &MatrixStack) -> Result<Vec<f64>, MimoError> {
    let (band, n_c) = (cfg.reference.band, cfg.n_controls());
    let controls = crate::estimate::rows(frf, 0..n_c);
    let one = identity1(n_c);
    let seen = match &cfg.control_space {
        ControlSpace::Physical => &one,
        ControlSpace::Virtual { response } => response,
    };
    let law = la(pool::frf_transform(
        seen,
        &controls,
        cfg.drive_transform.as_ref(),
        band,
    ))?;
    // A direction the test's own gate would call unseen asks for no drive here.
    let rcond = 1.0 / cfg.gates.condition_threshold.max(1.0);
    let back = la(pool::pinv(&law, Regularization::Truncated { rcond }, band))?;
    let mut g = la(pool::congruence(&back, &cfg.reference.sdm, band))?;
    if let Some(t) = &cfg.drive_transform {
        g = la(pool::congruence(t, &g, band))?;
    }
    let limits = crate::estimate::rows(frf, n_c..n_c + cfg.limits.len());
    crate::guards::limit_lines(&mut g, &limits, &|i, l| cfg.limits[i].ceiling(l), band);
    let of = hertzforge_sdm::linalg::diagonals(&g);
    let n_d = cfg.n_drives();
    let most = (cfg.drives.iter().enumerate())
        .map(|(k, d)| {
            let power: f64 = (band.0..band.1).map(|l| of[l * n_d + k].max(0.0)).sum();
            d.ceiling_vrms.powi(2) / (power * cfg.reference.df_hz)
        })
        .fold(1.0, f64::min);
    let g_rr = la(pool::response_from_drive(frf, &g, band))?;
    let mut auto = hertzforge_sdm::linalg::diagonals(&g_rr);
    auto.iter_mut().for_each(|v| *v *= most);
    Ok(auto)
}

/// Each column's rms over the band, from line-major spectral densities.
pub(super) fn band_rms(auto: &[f64], n: usize, band: (usize, usize), df_hz: f64) -> Vec<f64> {
    (0..n)
        .map(|i| {
            let p: f64 = (band.0..band.1).map(|l| auto[l * n + i].max(0.0)).sum();
            (p * df_hz).sqrt()
        })
        .collect()
}

/// How loud a check burst is from the model's response `frf` (the controls then the limit
/// channels, by the drives), measured with `vrms` on each drive. It plays that, or less: the
/// model predicts the controls no higher than the identification level, no response over its
/// peak in the test at full level or over a line that would cut the burst, and each drive is
/// within its identification limit.
pub fn burst_plan(
    cfg: &MimoConfig,
    lc: &LoopConfig,
    frf: &MatrixStack,
    vrms: &[f64],
) -> Result<BurstPlan, MimoError> {
    let (band, df_hz) = (cfg.reference.band, cfg.reference.df_hz);
    let lines = cfg.reference.sdm.lines();
    let (n_c, n_d) = (cfg.n_controls(), cfg.n_drives());
    let n = n_c + cfg.limits.len();
    if frf.dims() != (lines, n, n_d) || vrms.len() != n_d {
        return Err(MimoError::Blocked(
            "the model does not fit this test's grid or channels".into(),
        ));
    }
    let mut g_dd = HermitianStack::zeros(lines, n_d);
    let bw = (band.1 - band.0) as f64 * df_hz;
    for line in band.0..band.1 {
        for (k, v) in vrms.iter().enumerate() {
            g_dd.set(line, k, k, C64::new(v * v / bw, 0.0));
        }
    }
    let g_rr = la(pool::response_from_drive(frf, &g_dd, band))?;
    let auto = hertzforge_sdm::linalg::diagonals(&g_rr);
    let g_cc = leading(&g_rr, n_c, band);
    let limited = Limits::of(cfg).on(&auto, &g_cc)?;
    // The controls' level against the reference, as an identification reads it.
    let (mut m, mut r) = (0.0, 0.0);
    let n_r = cfg.n_reference();
    let reference = hertzforge_sdm::linalg::diagonals(&cfg.reference.sdm);
    for line in band.0..band.1 {
        for i in 0..n_r {
            m += limited[i].density[line].max(0.0);
            r += reference[line * n_r + i].max(0.0);
        }
    }
    let level = 10.0 * (m / r).log10();
    if !level.is_finite() {
        return Err(MimoError::Blocked(
            "the model predicts no response to its own drive, so no check burst can be made \
             from it"
                .into(),
        ));
    }
    let crest = noise_crest(band.1 as f64 * df_hz, check_times(cfg, lc, 0).at_level_s);
    let noise = BurstNoise {
        shape: vec![1.0; lines],
        band,
        df_hz,
        drive_crest: crest,
        response_crest: crest,
    };
    let loud = |rms: f64| Loudness {
        rms,
        peak: rms * crest,
    };
    // Every cap is a factor on the drives the model was measured with.
    let own = 10f64.powf((-cfg.identification.below_reference_db - level) / 20.0);
    let mut caps = vec![(1.0, BurstCap::Model), (own, BurstCap::Identification)];
    caps.extend(
        (vrms.iter().zip(&cfg.drives))
            .filter(|(v, _)| **v > 0.0)
            .map(|(v, d)| (d.pretest_max_vrms / v, BurstCap::DriveLimit)),
    );
    for l in &limited {
        // A line with no abort level (not a number) has nothing to be over.
        caps.extend(noise.under(&l.density, &l.ceiling, l.allowed));
    }
    let burst = band_rms(&auto, n, band, df_hz);
    let test = band_rms(&at_full_level(cfg, frf)?, n, band, df_hz);
    caps.extend(
        (burst.iter().zip(&test))
            .filter(|(b, t)| **b > 0.0 && t.is_finite())
            .map(|(b, t)| (t / b, BurstCap::Test)),
    );
    let (factor, capped_by) = caps
        .into_iter()
        .min_by(|a, b| a.0.total_cmp(&b.0))
        .unwrap_or((0.0, BurstCap::Model));
    if !(factor.is_finite() && factor > 0.0) {
        return Err(MimoError::Blocked(
            "the test leaves no level a check burst could be played at".into(),
        ));
    }
    Ok(BurstPlan {
        drives: vrms.iter().map(|v| loud(v * factor)).collect(),
        burst: burst.iter().map(|b| loud(b * factor)).collect(),
        test: test.into_iter().map(loud).collect(),
        capped_by,
    })
}
