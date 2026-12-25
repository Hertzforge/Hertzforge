//! Single-shaker Mixed Mode as the test a stored article model is read onto
//! ([`crate::stored_model`]): the random part's identification. The tones and the
//! narrow bands take nothing else from it.

use crate::mimo::model::Stated;
use crate::random::model::short_start;
use crate::stored_model::{self, one_drive, response_of, Bursts, Test};
use hertzforge_article_model::adapt::ModuleGrid;
use hertzforge_article_model::header::{Station, Window};
use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::check_burst::SPECTRA_OVERLAP;
use hertzforge_mixed::{burst_plan, check_times, line_grid, MixedConfig};
use std::sync::Arc;

/// Whether a run on a hardware station may take a model in place of its own
/// identification. Off: this has been run on the simulator only.
pub const ON_HARDWARE: bool = false;

/// A Mixed Mode setup at its rate: as asked for, or once armed as programmed.
#[derive(Debug)]
pub struct Setup {
    pub article: String,
    pub core: Arc<MixedConfig>,
    pub fs_hz: f64,
}

impl stored_model::TestSetup for Setup {
    fn article(&self) -> &str {
        &self.article
    }

    fn test(
        &self,
        run_id: &str,
        table: &ChannelTable,
        station: Station,
        stated: &Stated,
    ) -> Result<Test, String> {
        let cfg = &self.core;
        let channels = cfg.control.channels.iter();
        let controls: Vec<u32> = channels.map(|c| c.channel_index).collect();
        let profiles = cfg.limits.limit_profiles.iter();
        let on = one_drive(&controls, profiles.map(|l| l.channel_index), table)?;
        let identity = stored_model::identity_of(&on.rows, table, station, stated)?;
        let (nfft, band) = line_grid(cfg, self.fs_hz);
        let rms = (cfg.floor())
            .and_then(|f| f.breakpoints.grms_of_table().ok())
            .ok_or("the test has no background profile to read the model onto")?;
        let (core, fs_hz) = (cfg.clone(), self.fs_hz);
        let full_db = cfg.schedule.table_db.last().copied().unwrap_or(0.0);
        Ok(Test {
            structure: None,
            run_id: run_id.to_owned(),
            module: "mixed",
            reference_rms: vec![rms; controls.len()],
            controls,
            limits: on.limits,
            monitors: on.monitors,
            drives: on.drives,
            grid: ModuleGrid {
                df_hz: self.fs_hz / nfft as f64,
                band,
            },
            lines: nfft / 2 + 1,
            window: Window::Hann,
            overlap: SPECTRA_OVERLAP,
            short_start: short_start(cfg.schedule.mode, full_db),
            on_hardware: ON_HARDWARE,
            times: check_times(cfg, self.fs_hz),
            bursts: Bursts::new(move |m| burst_plan(&core, fs_hz, &response_of(m)), None),
            identity,
            physical: true,
        })
    }
}
