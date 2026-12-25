//! MIMO Random as the test a stored article model is read onto ([`crate::stored_model`]):
//! its setup, what its burst and its own identification measured, and the refresh its check
//! after a run leaves.

use super::adapter::{config_of, reference_on_grid};
use super::model::{self, ArmedRun, Exposure, Stated};
use super::setup::{ControlSpace, MimoSetup};
use crate::protocol::MethodError;
use crate::random::model::short_start;
use crate::stored_model::{self, BurstPlan, Bursts, Loaded, Measured, Peaks, Test};
use hertzforge_article_model::adapt::ModuleGrid;
use hertzforge_article_model::header::{Station, Window};
use hertzforge_article_model::{refresh, ArticleModel, Blocks};
use hertzforge_channel_table::ChannelTable;
use hertzforge_mimo_random::service::{BurstEnd, CheckBurst};
use hertzforge_mimo_random::{burst_plan, check_times, IdentificationSet};
use hertzforge_random_laws::LawChoice;
use hertzforge_sdm::linalg;
use std::path::PathBuf;
use std::sync::Arc;

/// Whether a run on a hardware station may take a model in place of its own identification,
/// or play a burst made from one. Off: this has been run on the simulator only.
pub const ON_HARDWARE: bool = false;

/// A MIMO Random setup, on a station that holds `held_frames` of drive ahead of its inputs.
#[derive(Debug, Clone)]
pub struct Setup {
    pub setup: Arc<MimoSetup>,
    pub held_frames: usize,
}

fn band_rms(power: impl Iterator<Item = f64>, df: f64) -> f64 {
    (power.map(|p| p.max(0.0)).sum::<f64>() * df).sqrt()
}

impl stored_model::TestSetup for Setup {
    fn article(&self) -> &str {
        &self.setup.record.article
    }

    fn test(
        &self,
        run_id: &str,
        table: &ChannelTable,
        station: Station,
        stated: &Stated,
    ) -> Result<Test, String> {
        let setup = &*self.setup;
        let reference = reference_on_grid(setup)?;
        // A burst is not shaped by the law.
        let law = LawChoice::new(setup.law.id.clone(), Vec::new());
        let (cfg, lc) = config_of(setup, &reference, law)?;
        let mut blocks = Blocks::new();
        let identity = model::identity_of(setup, table, station, stated, &mut blocks)?;
        let spec = &reference.spec;
        let full_db = setup.schedule.levels.last().map_or(0.0, |l| l.0);
        Ok(Test {
            structure: None,
            run_id: run_id.to_owned(),
            module: "mimo_random",
            controls: setup.controls.iter().map(|c| c.channel).collect(),
            limits: setup.limits.iter().map(|l| l.channel).collect(),
            monitors: Vec::new(),
            drives: setup.drives.iter().map(|d| d.channel).collect(),
            physical: matches!(setup.space, ControlSpace::Physical),
            grid: ModuleGrid {
                df_hz: spec.df_hz,
                band: spec.band,
            },
            lines: spec.sdm.lines(),
            reference_rms: model::reference_rms(spec),
            window: if setup.estimation.window == "rectangular" {
                Window::Boxcar
            } else {
                Window::Hann
            },
            overlap: setup.estimation.overlap,
            short_start: short_start(setup.schedule.mode, full_db),
            on_hardware: ON_HARDWARE,
            times: check_times(&cfg, &lc, self.held_frames),
            bursts: Bursts::new(
                move |m| burst_plan(&cfg, &lc, &m.frf, &m.drive_vrms).map(BurstPlan::from),
                None,
            ),
            identity,
        })
    }
}

/// A burst that is over, as the run judges it.
pub fn burst_over(end: &BurstEnd, loaded: &Loaded) -> stored_model::Burst {
    use stored_model::Burst;
    match end {
        BurstEnd::Recorded(b) => Burst::Measured(Measured {
            frf: b.frf.clone(),
            coherence: b.coherence.clone(),
            frames: b.estimate.frames,
            overloaded: b.overloaded.clone(),
            exposure: Exposure {
                seconds: b.seconds,
                drive_rms: b.drive_rms.clone(),
                response_rms: b.response_rms.clone(),
            },
            peaks: Some(Peaks {
                drive: b.drive_peak.clone(),
                response: b.response_peak.clone(),
            }),
        }),
        BurstEnd::OverPrediction {
            channel_index,
            measured_rms,
            predicted_rms,
            drive_rms,
            response_rms,
            drive_peak,
            response_peak,
            seconds,
            ..
        } => Burst::Over(
            loaded.ended_by(*channel_index, *measured_rms, *predicted_rms),
            Exposure {
                seconds: *seconds,
                drive_rms: drive_rms.clone(),
                response_rms: response_rms.clone(),
            },
            Peaks {
                drive: drive_peak.clone(),
                response: response_peak.clone(),
            },
        ),
        BurstEnd::LimitReached {
            limit,
            drive_rms,
            response_rms,
            drive_peak,
            response_peak,
            seconds,
        } => Burst::Over(
            loaded.limited_by(limit),
            Exposure {
                seconds: *seconds,
                drive_rms: drive_rms.clone(),
                response_rms: response_rms.clone(),
            },
            Peaks {
                drive: drive_peak.clone(),
                response: response_peak.clone(),
            },
        ),
    }
}

/// The test's own identification. It keeps no autospectrum of a limit channel, so those are
/// left out of the comparison, and it is no check of its own, so it states no time.
pub fn identified(
    set: &IdentificationSet,
    band: (usize, usize),
    df: f64,
) -> Result<Measured, String> {
    let explained = linalg::response_from_drive(&set.frf, &set.g_dd).map_err(|e| e.to_string())?;
    let (lines, n, _) = set.frf.dims();
    let nc = set.g_cc.n();
    let mut coherence = vec![f64::NAN; lines * n];
    for l in band.0..band.1 {
        for i in 0..nc {
            let auto = set.g_cc.get(l, i, i).re;
            if auto > 0.0 {
                coherence[l * n + i] = (explained.get(l, i, i).re / auto).clamp(0.0, 1.0);
            }
        }
    }
    let rms = |i: usize| {
        if i < nc {
            band_rms((band.0..band.1).map(|l| set.g_cc.get(l, i, i).re), df)
        } else {
            f64::NAN
        }
    };
    Ok(Measured {
        frf: set.frf.clone(),
        coherence,
        frames: set.frames,
        overloaded: Vec::new(),
        exposure: Exposure {
            seconds: 0.0,
            drive_rms: set.drive_vrms.clone(),
            response_rms: (0..n).map(rms).collect(),
        },
        peaks: None,
    })
}

/// The coherence of each control alone, line-major, as the controller takes it.
pub fn control_coherence(m: &Loaded) -> Vec<f64> {
    let n = m.test.controls.len() + m.test.limits.len();
    let of_controls = |row: &[f64]| row[..m.test.controls.len()].to_vec();
    m.coherence.chunks(n).flat_map(of_controls).collect()
}

/// Keep the burst after a run beside the model that drifted, as its refresh.
pub fn renew(
    burst: &CheckBurst,
    of: &Loaded,
    setup: &MimoSetup,
    run: &ArmedRun,
) -> Result<(PathBuf, ArticleModel), String> {
    let path = refresh::folder(&model::real_folder(&of.request.path), &run.run_uid);
    let reference = reference_on_grid(setup)?;
    let (stated, parent) = (&of.request.stated, Some(&*of.content_hash));
    let stored = model::store(
        &path,
        setup,
        run,
        burst.into(),
        &reference.spec,
        stated,
        parent,
    );
    stored
        .map(|m| (path, m))
        .map_err(|e: MethodError| e.message)
}
