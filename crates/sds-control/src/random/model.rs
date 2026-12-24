//! A stored article model in single-shaker Random: the test a model is read onto, a
//! model stored from a run's own identification, and what the check burst measured in
//! the form [`crate::stored_model`] judges.

use super::config::WireConfig;
use super::record::drive_rows;
use super::view::lines_on;
use crate::mimo::model::{ArmedRun, Exposure, Stated};
use crate::protocol::MethodError;
use crate::stored_model::{self, no_place, overall_db, refused, Loaded, Measured, Previewed, Test};
use hertzforge_article_model::adapt::ModuleGrid;
use hertzforge_article_model::header::*;
use hertzforge_article_model::{
    ArticleModel, Blocks, HermitianStack, MatrixStack, ModelError, C64,
};
use hertzforge_channel_table::ChannelTable;
use hertzforge_random::service::held::{
    CheckBurst, Identified, Spectra, StoredResponse, START_AT_LEVEL_DB,
};
use hertzforge_random::{LoopConfig, RunMode};
use serde_json::{Map, Value};
use std::path::Path;
use std::sync::Arc;

/// Whether a run on a hardware station may take a model in place of its own
/// identification. Off: this has been run on the simulator only.
pub const ON_HARDWARE: bool = false;

/// The spectra's frames overlap by half and are Hann windowed ([`Spectra::of`]).
const OVERLAP: f64 = 0.5;

/// The test a model is loaded onto, or a model is stored from.
pub fn test_of(
    run_id: &str,
    cfg: &WireConfig,
    lc: &LoopConfig,
    table: &ChannelTable,
    station: Station,
    stated: &Stated,
) -> Result<Test, String> {
    let controls = WireConfig::control_channels(table);
    let mut limits: Vec<u32> = Vec::new();
    for l in &cfg.limits {
        if !controls.contains(&l.channel) && !limits.contains(&l.channel) {
            limits.push(l.channel);
        }
    }
    let drives: Vec<u32> = drive_rows(table).iter().map(|c| c.index).collect();
    if drives.len() != 1 {
        return Err(
            "a stored model names the drive it was measured with, so the channel table needs one \
             drive row"
                .into(),
        );
    }
    let rows: Vec<(u32, Role)> = (controls.iter().map(|&c| (c, Role::Control)))
        .chain(limits.iter().map(|&c| (c, Role::Limit)))
        .chain(drives.iter().map(|&c| (c, Role::Drive)))
        .collect();
    let identity = stored_model::identity_of(&rows, table, station, stated)?;
    let df = lc.df();
    let rms = (lines_on(lc, cfg).reference.iter().sum::<f64>() * df).sqrt();
    let full = cfg.levels.last().map_or(0.0, |l| l.0);
    let no_short_start = if cfg.mode != RunMode::Auto {
        Some("the test's schedule is manual".to_owned())
    } else if full <= START_AT_LEVEL_DB {
        Some(format!(
            "the test's own full level, {full} dB, is no higher than the {START_AT_LEVEL_DB} dB \
             it would begin at"
        ))
    } else {
        None
    };
    Ok(Test {
        run_id: run_id.to_owned(),
        module: "random",
        reference_rms: vec![rms; controls.len()],
        controls,
        limits,
        drives,
        grid: ModuleGrid {
            df_hz: df,
            band: lc.band_bins(),
        },
        lines: lc.nbins(),
        window: Window::Hann,
        overlap: OVERLAP,
        no_short_start,
        on_hardware: ON_HARDWARE,
        identity,
    })
}

/// The station and channel table a model is compared with before the run is armed.
pub struct InFront {
    pub run_id: String,
    pub cfg: WireConfig,
    pub table: ChannelTable,
    /// The station as it is selected; its calibration is known once it is built, so
    /// it is compared again as the run arms.
    pub station: Result<Station, String>,
}

impl InFront {
    pub fn test(&self, stated: &Stated) -> Result<Arc<Test>, MethodError> {
        let test = self.station.clone().and_then(|station| {
            let lc = self.cfg.loop_config();
            test_of(&self.run_id, &self.cfg, &lc, &self.table, station, stated)
        });
        test.map(Arc::new).map_err(|e| {
            refused(
                "setup_invalid",
                format!("The setup could not be used: {e}."),
            )
        })
    }
}

/// What a stored model says of itself, and what loading it onto `front` would answer.
/// Nothing is driven and nothing is kept.
pub fn preview(
    params: &Map<String, Value>,
    by: &str,
    front: Result<(InFront, Option<MethodError>), MethodError>,
) -> Result<Value, MethodError> {
    let article = front.as_ref().map_or("", |(f, _)| f.cfg.article.as_str());
    let seen = Previewed::open(params, article, by)?;
    let (not_now, test) = match front {
        Ok((front, not_now)) => (not_now, seen.stated().and_then(|s| front.test(s))),
        Err(e) => (Some(e.clone()), Err(e)),
    };
    seen.json(not_now, test)
}

// ---- what was measured -------------------------------------------------------------------

/// Spectra as the comparison takes them.
fn measured(s: &Spectra, overloaded: Vec<u32>, exposure: Exposure) -> Measured {
    let n = s.channels.len();
    let mut frf = MatrixStack::zeros(s.lines, n, 1);
    let mut coherence = vec![0.0; s.lines * n];
    for i in 0..n {
        let (h, c) = s.response(i);
        for l in 0..s.lines {
            frf.set(l, i, 0, C64::new(h[l].0, h[l].1));
            coherence[l * n + i] = c[l];
        }
    }
    Measured {
        frf,
        coherence,
        frames: s.frames,
        overloaded,
        exposure,
    }
}

pub fn of_burst(b: &CheckBurst) -> Measured {
    let exposure = Exposure {
        seconds: b.seconds,
        drive_rms: vec![b.drive_rms],
        response_rms: b.response_rms.clone(),
    };
    measured(&b.spectra, b.overloaded.clone(), exposure)
}

/// The test's own identification. It is no check of its own, so it states no time.
pub fn of_identification(i: &Identified, band: (usize, usize)) -> Measured {
    let exposure = Exposure {
        seconds: 0.0,
        drive_rms: vec![i.spectra.drive_rms(band)],
        response_rms: i.spectra.response_rms(band),
    };
    measured(&i.spectra, Vec::new(), exposure)
}

/// The model's response in the form the controller takes.
pub fn response_of(m: &Loaded) -> StoredResponse {
    let (lines, n, _) = m.frf.dims();
    let of = |i: usize| (0..lines).map(move |l| (l, i));
    StoredResponse {
        channels: m
            .test
            .controls
            .iter()
            .chain(&m.test.limits)
            .copied()
            .collect(),
        h: (0..n)
            .map(|i| {
                let h = of(i).map(|(l, i)| m.frf.get(l, i, 0));
                h.map(|h| (h.re, h.im)).collect()
            })
            .collect(),
        coherence: (0..n)
            .map(|i| {
                let c: Vec<f64> = of(i).map(|(l, i)| m.coherence[l * n + i]).collect();
                c.iter().any(|c| c.is_finite()).then_some(c)
            })
            .collect(),
        drive_vrms: m.drive_vrms.first().copied().unwrap_or(0.0),
    }
}

// ---- store ---------------------------------------------------------------------------

/// A run's own identification and what a model states of where it was measured. Kept
/// from the identification on, so it can be stored during and after the run.
#[derive(Debug)]
pub struct Own {
    pub found: Arc<Identified>,
    pub run: ArmedRun,
    pub cfg: WireConfig,
    pub loop_cfg: LoopConfig,
}

fn incomplete(why: impl std::fmt::Display) -> MethodError {
    refused(
        "model_incomplete",
        format!("The model was not stored: {why}."),
    )
}

/// Write the run's identification in `dir` as a model. Nothing is driven.
pub fn store(dir: &Path, own: &Own, stated: &Stated) -> Result<ArticleModel, MethodError> {
    let (s, run, lc) = (&own.found.spectra, &own.run, &own.loop_cfg);
    let station = run.station.clone().map_err(incomplete)?;
    let test =
        test_of(&run.run_uid, &own.cfg, lc, &run.table, station, stated).map_err(incomplete)?;
    if let Some(words) = no_place(&test.identity.identity.setup.channels) {
        return Err(incomplete(words));
    }
    let gauges: Vec<u32> = test.controls.iter().chain(&test.limits).copied().collect();
    if gauges != s.channels {
        return Err(MethodError::internal(
            "the identification is of other channels than the setup",
        ));
    }
    let (band, n, nc) = (test.grid.band, s.channels.len(), s.controls);
    let lines = band.1 - band.0;
    let mut g_cc = HermitianStack::zeros(lines, nc);
    let mut g_dd = HermitianStack::zeros(lines, 1);
    let mut g_rd = MatrixStack::zeros(lines, n, 1);
    let mut limits = Vec::with_capacity(lines * (n - nc));
    let mut at = band.0 * nc * (nc + 1) / 2;
    for (k, l) in (band.0..band.1).enumerate() {
        for r in 0..nc {
            for c in r..nc {
                let g = s.g_cc[at];
                g_cc.set(k, r, c, C64::new(g.0, if r == c { 0.0 } else { g.1 }));
                at += 1;
            }
        }
        g_dd.set(k, 0, 0, C64::new(s.g_dd[l], 0.0));
        for i in 0..n {
            let g = s.g_rd[l * n + i];
            g_rd.set(k, i, 0, C64::new(g.0, g.1));
        }
        limits.extend_from_slice(&s.auto[l * n + nc..(l + 1) * n]);
    }
    let still = (band.0..band.1).filter(|&l| s.g_dd[l] <= 0.0).count();
    if still > 0 {
        return Err(incomplete(format!(
            "the identification drove nothing on {still} lines of the band, so the response is \
             not known there"
        )));
    }
    let rms = s.response_rms(band);
    let overall = overall_db(&rms[..nc], &test.reference_rms);
    let reached: Vec<Option<f64>> = rms.iter().copied().map(Some).collect();
    let mut blocks = Blocks::new();
    let matrices = Matrices {
        response: blocks.hermitian(&g_cc).map_err(incomplete)?,
        response_diagonal: if limits.is_empty() {
            None
        } else {
            let shape = [lines, n - nc];
            Some(blocks.f64s(&shape, &limits).map_err(incomplete)?)
        },
        drive: blocks.hermitian(&g_dd).map_err(incomplete)?,
        cross: blocks.matrix(&g_rd).map_err(incomplete)?,
        noise: None,
        noise_diagonal: None,
        directions: None,
        direction_source: None,
    };
    let frames = s.frames as f64;
    let played = (1.0 + (frames - 1.0) * (1.0 - OVERLAP)) * lc.nfft as f64 / lc.fs_hz;
    let header = Header {
        format: String::new(),
        format_minor: 0,
        content_hash: String::new(),
        binary: Binary::default(),
        convention: String::new(),
        provenance: Provenance {
            source: run.source,
            made_by: MadeBy::StoredFromTest,
            measured: Time {
                unix: run.armed_unix,
                utc_offset_s: run.utc_offset_s,
            },
            run: Some(Run {
                run_uid: run.run_uid.clone(),
                test: "random".into(),
                folder: run.folder.clone(),
            }),
            software: run.software.clone(),
            parent_model: None,
            seed_model: None,
            converted_from: None,
        },
        grid: Grid {
            df_hz: lc.df(),
            lines: lc.nbins(),
            band: [band.0, band.1],
            sample_rate_hz: lc.fs_hz,
            frame_length: lc.nfft,
        },
        storage: Storage {
            form: if test.limits.is_empty() {
                StorageForm::Full
            } else {
                StorageForm::Partial
            },
            full_gauges: test.controls.clone(),
            diagonal_gauges: test.limits.clone(),
            timing_level: 0,
        },
        level_reference: LevelReference {
            description: "The test's reference at full level".into(),
            rms: test.reference_rms.clone(),
            reference_sha256: None,
        },
        levels: vec![Level {
            reached: Reached {
                statistic: ReachedStatistic::BandRms,
                gauges: reached.clone(),
                overall_db: Some(overall),
            },
            asked_db: None,
            signal: Signal {
                kind: SignalKind::RandomSurvey,
                shaped_to: None,
                reference_sha256: None,
                spectrum: None,
                seed: None,
                peak_factor: None,
                ramp_s: None,
            },
            law: None,
            drive_rms_v: vec![s.drive_rms(band)],
            time_at_level_s: played,
            time_basis: TimeBasis::FromFrames,
            limit_mask: None,
            resonances: None,
            delay: None,
            random: Some(Random {
                frames: s.frames as u64,
                noise_frames: None,
                overlap: OVERLAP,
                window: Window::Hann,
                delay: Delay {
                    aligned_s: own.found.lag_frames as f64 / lc.fs_hz,
                    fitted_s: None,
                    strength: None,
                    applied_s: 0.0,
                },
                direction_floor: None,
                matrices,
            }),
            sine_windows: None,
            pulse: None,
        }],
        limits: None,
        station_limits: None,
        surveys: Surveys {
            reference_level: 0,
            opening: None,
            repeat_reading: None,
            gates: Gates::default(),
            closing: None,
            closing_reading: None,
        },
        validity: Validity {
            band: [band.0, band.1],
            highest: Highest {
                overall_db: overall,
                gauges: reached,
            },
        },
        identity: test.identity.identity,
    };
    hertzforge_article_model::write(dir, header, blocks).map_err(|e| match e {
        ModelError::Exists(_) => refused(
            "model_exists",
            format!(
                "The model was not stored: {e}. A stored model is never changed; choose a new \
                 folder."
            ),
        ),
        ModelError::File(_) => {
            MethodError::bad_params("path", format!("The model was not stored: {e}."))
        }
        e => incomplete(e),
    })
}
