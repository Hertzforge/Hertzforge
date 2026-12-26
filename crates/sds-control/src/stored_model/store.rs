//! One drive's identification as a stored model holds it, for the single-shaker
//! modules: what a module's setup is to a model, what was measured in the form a
//! model is judged by, the model's response in the form a controller takes, and the
//! run's own identification written as a model.

use super::{no_place, overall_db, refused, Loaded, Measured, Previewed, Test};
use crate::mimo::holds::Holds;
use crate::mimo::model::{ArmedRun, Exposure, Stated};
use crate::protocol::MethodError;
use hertzforge_article_model::header::*;
use hertzforge_article_model::{
    ArticleModel, Blocks, HermitianStack, MatrixStack, ModelError, C64,
};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_dsp::check_burst::{
    CheckBurst, Identified, Spectra, StoredResponse, SPECTRA_OVERLAP,
};
use serde_json::{json, Map, Value};
use std::path::Path;
use std::sync::Arc;

/// A module's setup, as the test a model is read onto.
pub trait TestSetup: Send + Sync + std::fmt::Debug {
    /// The article as the setup names it.
    fn article(&self) -> &str;
    fn test(
        &self,
        run_id: &str,
        table: &ChannelTable,
        station: Station,
        stated: &Stated,
    ) -> Result<Test, String>;
}

/// The channels a one-drive test compares: its controls, `limits` that are not
/// controls, and the drive; and the identity's rows for them.
#[derive(Debug, Clone)]
pub struct OneDrive {
    /// The enabled monitors that are neither controls nor limits.
    pub monitors: Vec<u32>,
    pub limits: Vec<u32>,
    pub drives: Vec<u32>,
    pub rows: Vec<(u32, Role)>,
}

pub fn one_drive(
    controls: &[u32],
    limited: impl IntoIterator<Item = u32>,
    table: &ChannelTable,
) -> Result<OneDrive, String> {
    let mut limits: Vec<u32> = Vec::new();
    for channel in limited {
        if !controls.contains(&channel) && !limits.contains(&channel) {
            limits.push(channel);
        }
    }
    let drives: Vec<u32> = table
        .channels
        .iter()
        .filter(|c| c.enabled && c.role == ChannelRole::Drive)
        .map(|c| c.index)
        .collect();
    if drives.len() != 1 {
        return Err(
            "a stored model names the drive it was measured with, so the channel table needs one \
             drive row"
                .into(),
        );
    }
    let monitors = table.monitors_beyond(&[controls, &limits].concat());
    let rows = (controls.iter().map(|&c| (c, Role::Control)))
        .chain(limits.iter().map(|&c| (c, Role::Limit)))
        .chain(monitors.iter().map(|&c| (c, Role::Monitor)))
        .chain(drives.iter().map(|&c| (c, Role::Drive)))
        .collect();
    Ok(OneDrive {
        monitors,
        limits,
        drives,
        rows,
    })
}

/// The setup, station and channel table a model is compared with before the run is
/// armed.
pub struct InFront {
    pub run_id: String,
    pub setup: Arc<dyn TestSetup>,
    pub table: ChannelTable,
    /// The table is not the one the run was configured on any more.
    pub table_changed: bool,
    /// The station as it is selected; its calibration is known once it is built, so
    /// it is compared again as the run arms.
    pub station: Result<Station, String>,
    /// What the simulator would play the test on ([`Test::structure`]).
    pub structure: Option<String>,
}

impl InFront {
    pub fn test(&self, stated: &Stated) -> Result<Arc<Test>, MethodError> {
        let test = self.station.clone().and_then(|station| {
            let table = &self.table;
            self.setup.test(&self.run_id, table, station, stated)
        });
        let on = |mut test: Test| {
            test.structure = self.structure.clone();
            Arc::new(test)
        };
        test.map(on).map_err(|e| {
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
    place: &Holds,
    front: Result<(InFront, Option<MethodError>), MethodError>,
) -> Result<Value, MethodError> {
    let article = front.as_ref().map_or("", |(f, _)| f.setup.article());
    let seen = Previewed::open(params, article, by)?;
    let older = matches!(&front, Ok((f, _)) if f.table_changed);
    let (not_now, test) = match front {
        Ok((front, not_now)) => (not_now, seen.stated().and_then(|s| front.test(s))),
        Err(e) => (Some(e.clone()), Err(e)),
    };
    let mut said = seen.json(not_now, place, test)?;
    if older && said["comparison"].is_object() {
        said["comparison"]["table_changed"] = json!(true);
    }
    Ok(said)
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
        peaks: None,
    }
}

impl Measured {
    pub fn of_burst(b: &CheckBurst) -> Measured {
        let exposure = Exposure {
            seconds: b.seconds,
            drive_rms: vec![b.drive_rms],
            response_rms: b.response_rms.clone(),
        };
        measured(&b.spectra, b.overloaded.clone(), exposure)
            .with_peaks(vec![b.drive_peak], &b.response_peak)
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
}

/// The response a run starts from, in the form the controller takes: the model's newest
/// refresh, or the model's own.
pub fn response_of(m: &Loaded) -> StoredResponse {
    let m = m.newest();
    let (lines, n, _) = m.frf.dims();
    let of = |i: usize| (0..lines).map(move |l| (l, i));
    StoredResponse {
        channels: m.test.gauges(),
        known: m.left_out.iter().map(|out| !out).collect(),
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
    /// The setup on the grid the station was programmed to.
    pub setup: Arc<dyn TestSetup>,
    pub fs_hz: f64,
    pub nfft: usize,
}

pub fn incomplete(why: impl std::fmt::Display) -> MethodError {
    refused(
        "model_incomplete",
        format!("The model was not stored: {why}."),
    )
}

/// Why a model could not be written.
pub fn not_written(e: ModelError) -> MethodError {
    match e {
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
    }
}

/// Write what a run measured in `dir`: its identification as a model of its own, or its
/// check after the test as a refresh of the model `refreshes`. Nothing is driven.
pub fn store(
    dir: &Path,
    own: &Own,
    stated: &Stated,
    refreshes: Option<&str>,
) -> Result<ArticleModel, MethodError> {
    let (s, run) = (&own.found.spectra, &own.run);
    let station = run.station.clone().map_err(incomplete)?;
    let test = own.setup.test(&run.run_uid, &run.table, station, stated);
    let test = test.map_err(incomplete)?;
    if test.gauges() != s.channels {
        return Err(MethodError::internal(
            "the identification is of other channels than the setup",
        ));
    }
    // A monitor that a model has no place for, or that read nothing, is left out of it.
    let heard = s.response_rms(test.grid.band);
    let kept = test.places(|i, _| heard[i] > 0.0 && heard[i].is_finite());
    let test = test.of_gauges(&kept);
    if let Some(words) = no_place(&test.identity.identity.setup.channels) {
        return Err(incomplete(words));
    }
    let kept: Vec<usize> = (0..kept.len()).filter(|&i| kept[i]).collect();
    let (band, all, n, nc) = (test.grid.band, s.channels.len(), kept.len(), s.controls);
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
        for (i, from) in kept.iter().enumerate() {
            let g = s.g_rd[l * all + from];
            g_rd.set(k, i, 0, C64::new(g.0, g.1));
        }
        limits.extend(kept[nc..].iter().map(|from| s.auto[l * all + from]));
    }
    let still = (band.0..band.1).filter(|&l| s.g_dd[l] <= 0.0).count();
    if still > 0 {
        return Err(incomplete(format!(
            "the identification drove nothing on {still} lines of the band, so the response is \
             not known there"
        )));
    }
    let rms: Vec<f64> = kept.iter().map(|&i| heard[i]).collect();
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
    let played = (1.0 + (frames - 1.0) * (1.0 - SPECTRA_OVERLAP)) * own.nfft as f64 / own.fs_hz;
    let header = Header {
        format: String::new(),
        format_minor: 0,
        content_hash: String::new(),
        binary: Binary::default(),
        convention: String::new(),
        provenance: Provenance {
            source: run.source,
            made_by: match refreshes {
                Some(_) => MadeBy::Refreshed,
                None => MadeBy::StoredFromTest,
            },
            measured: Time {
                unix: run.armed_unix,
                utc_offset_s: run.utc_offset_s,
            },
            run: Some(Run {
                run_uid: run.run_uid.clone(),
                test: test.module.into(),
                folder: run.folder.clone(),
            }),
            software: run.software.clone(),
            parent_model: refreshes.map(str::to_owned),
            seed_model: None,
            converted_from: None,
        },
        grid: Grid {
            df_hz: test.grid.df_hz,
            lines: test.lines,
            band: [band.0, band.1],
            sample_rate_hz: own.fs_hz,
            frame_length: own.nfft,
        },
        storage: Storage {
            form: if n == nc {
                StorageForm::Full
            } else {
                StorageForm::Partial
            },
            full_gauges: test.controls.clone(),
            diagonal_gauges: test.gauges().split_off(nc),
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
                overlap: SPECTRA_OVERLAP,
                window: Window::Hann,
                delay: Delay {
                    aligned_s: own.found.lag_frames as f64 / own.fs_hz,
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
        climb: None,
    };
    hertzforge_article_model::write(dir, header, blocks).map_err(not_written)
}
