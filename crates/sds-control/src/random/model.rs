//! Single-shaker Random as the test a stored article model is read onto
//! ([`crate::stored_model`]).

use super::config::WireConfig;
use super::view::lines_on;
use crate::mimo::model::Stated;
use crate::stored_model::{self, one_drive, response_of, Bursts, ShortStart, Test};
use hertzforge_article_model::adapt::ModuleGrid;
use hertzforge_article_model::header::{Station, Window};
use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::check_burst::{SPECTRA_OVERLAP, START_AT_LEVEL_DB};
use hertzforge_random::service::held::{burst_plan, check_times};
use hertzforge_random::{LoopConfig, RunMode};

/// Whether a run on a hardware station may take a model in place of its own
/// identification. Off: this has been run on the simulator only.
pub const ON_HARDWARE: bool = false;

/// A Random setup on its line grid: as asked for, or once armed as programmed.
#[derive(Debug)]
pub struct Setup {
    pub cfg: WireConfig,
    pub loop_cfg: LoopConfig,
}

impl Setup {
    pub fn asked(cfg: &WireConfig) -> Setup {
        Setup {
            cfg: cfg.clone(),
            loop_cfg: cfg.loop_config(),
        }
    }
}

/// Whether a test at these levels has a start-up to shorten.
pub fn short_start(mode: RunMode, full_db: f64) -> ShortStart {
    if mode != RunMode::Auto {
        ShortStart::NothingToShorten("the test's schedule is manual".to_owned())
    } else if full_db <= START_AT_LEVEL_DB {
        ShortStart::NothingToShorten(format!(
            "the test's own full level, {full_db} dB, is no higher than the {START_AT_LEVEL_DB} dB \
             it would begin at"
        ))
    } else {
        ShortStart::Offered
    }
}

impl stored_model::TestSetup for Setup {
    fn article(&self) -> &str {
        &self.cfg.article
    }

    fn test(
        &self,
        run_id: &str,
        table: &ChannelTable,
        station: Station,
        stated: &Stated,
    ) -> Result<Test, String> {
        let (cfg, lc) = (&self.cfg, &self.loop_cfg);
        let controls = WireConfig::control_channels(table);
        let on = one_drive(&controls, cfg.limits.iter().map(|l| l.channel), table)?;
        let identity = stored_model::identity_of(&on.rows, table, station, stated)?;
        let df = lc.df();
        // The setup's own faults are configure's to name.
        let built = cfg.build(table).map_err(|e| e.message)?.test;
        let on_grid = lc.clone();
        let rms = (lines_on(lc, cfg).reference.iter().sum::<f64>() * df).sqrt();
        Ok(Test {
            structure: None,
            run_id: run_id.to_owned(),
            module: "random",
            reference_rms: vec![rms; controls.len()],
            controls,
            limits: on.limits,
            monitors: on.monitors,
            drives: on.drives,
            grid: ModuleGrid {
                df_hz: df,
                band: lc.band_bins(),
            },
            lines: lc.nbins(),
            window: Window::Hann,
            overlap: SPECTRA_OVERLAP,
            short_start: short_start(cfg.mode, cfg.levels.last().map_or(0.0, |l| l.0)),
            on_hardware: ON_HARDWARE,
            times: check_times(lc, true, cfg.control.pretest_averages.max(1) as usize),
            bursts: Bursts::new(move |m| burst_plan(&built, &on_grid, &response_of(m)), None),
            identity,
            physical: true,
        })
    }
}
