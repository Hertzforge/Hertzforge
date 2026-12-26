//! Single-shaker TWR as the test a stored article model is read onto
//! ([`crate::stored_model`]): its identification, and so its first drive. The plays that
//! follow take nothing from it.

use super::config::WireTwr;
use super::reference::Prepared;
use crate::mimo::model::Stated;
use crate::stored_model::{self, one_drive, response_of, Bursts, ShortStart, Test};
use hertzforge_article_model::adapt::ModuleGrid;
use hertzforge_article_model::header::{Station, Window};
use hertzforge_channel_table::ChannelTable;
use hertzforge_dsp::check_burst::{peak_of, Loudness, SPECTRA_OVERLAP};
use hertzforge_twr::{burst_plan, check_times, identification_drive, identification_lines};
use std::sync::Arc;

/// Whether a run on a hardware station may take a model in place of its own
/// identification. Off: this has been run on the simulator only.
pub const ON_HARDWARE: bool = false;

/// Why no TWR test starts at level.
const NO_START_AT_LEVEL: &str =
    "TWR has no start at level: each of its levels is passed by a play that meets the gate, and \
     what a model could stand in for there is not settled.";

/// A TWR setup at its rate: as asked for, or once armed as the station runs.
#[derive(Debug, Clone)]
pub struct Setup {
    pub wire: Arc<WireTwr>,
    pub fs_hz: f64,
    /// The section at 0 dB, and how long it is, seconds.
    pub section: Loudness,
    pub section_s: f64,
}

impl Setup {
    pub fn asked(wire: Arc<WireTwr>, prepared: &Prepared) -> Setup {
        let s = &prepared.section;
        Setup {
            wire,
            fs_hz: prepared.grid.fs_hz,
            section: Loudness {
                rms: (s.iter().map(|v| v * v).sum::<f64>() / s.len().max(1) as f64).sqrt(),
                peak: peak_of(s),
            },
            section_s: s.len() as f64 / prepared.grid.fs_hz,
        }
    }

    /// The identification's band on its lines, the end left out.
    pub fn band(&self) -> (usize, usize) {
        identification_lines(&self.wire.sysid(), self.fs_hz)
    }

    /// The section at the last level of the schedule.
    pub fn full_level(&self) -> Loudness {
        let gain = 10f64.powf(self.wire.levels_db.last().copied().unwrap_or(0.0) / 20.0);
        Loudness {
            rms: gain * self.section.rms,
            peak: gain * self.section.peak,
        }
    }

    pub fn nfft(&self) -> usize {
        self.wire.nfft as usize
    }
}

impl stored_model::TestSetup for Setup {
    fn article(&self) -> &str {
        &self.wire.article
    }

    fn test(
        &self,
        run_id: &str,
        table: &ChannelTable,
        station: Station,
        stated: &Stated,
    ) -> Result<Test, String> {
        let (control, _) =
            WireTwr::control_row(table).ok_or("the channel table names no control channel")?;
        let controls = vec![control];
        let on = one_drive(&controls, None, table)?;
        let identity = stored_model::identity_of(&on.rows, table, station, stated)?;
        let (sysid, fs_hz) = (self.wire.sysid(), self.fs_hz);
        let (full, rms_limit) = (self.full_level(), self.wire.response_rms_limit);
        let plan = move |m: &_| burst_plan(&sysid, fs_hz, full, rms_limit, &response_of(m));
        Ok(Test {
            structure: None,
            run_id: run_id.to_owned(),
            module: "twr",
            controls,
            limits: on.limits,
            monitors: on.monitors,
            drives: on.drives,
            grid: ModuleGrid {
                df_hz: self.fs_hz / self.nfft() as f64,
                band: self.band(),
            },
            lines: self.nfft() / 2 + 1,
            reference_rms: vec![self.section.rms],
            window: Window::Hann,
            overlap: SPECTRA_OVERLAP,
            short_start: ShortStart::NotOffered(NO_START_AT_LEVEL),
            on_hardware: ON_HARDWARE,
            times: check_times(&self.wire.sysid(), self.fs_hz),
            bursts: Bursts::new(plan, Some(self.section_s))
                .beside_own(identification_drive(&self.wire.sysid(), self.fs_hz)),
            identity,
            physical: true,
        })
    }
}
