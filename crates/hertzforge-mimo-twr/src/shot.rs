//! The station as the engine plays it: one whole record at a time on the
//! pulse rails, each under the watch (`fire_rows_watched`), as MIMO Shock
//! fires its pulses.

use hertzforge_hal::Backend;
use hertzforge_shock_host::service::firer::{FireControl, InputWatch, WatchedShot};
use hertzforge_shock_host::{BackendPulseFirer, PulseFirer};
use std::sync::atomic::AtomicBool;
use std::time::Duration;

/// What the station said at its arm.
#[derive(Debug, Clone, Copy, PartialEq, serde::Serialize, serde::Deserialize)]
pub struct StationFacts {
    /// The rate it programmed, Hz.
    pub fs_hz: f64,
    /// Its block, frames.
    pub block_frames: usize,
    /// The output it declares it keeps queued ahead of the play
    /// (`caps().output_buffer.min_lookahead_frames`), frames; `None` when it
    /// declares none (a watched fire is then refused).
    pub cover_frames: Option<usize>,
    /// The pipeline lag the station's own figures give, before anything is
    /// measured: its output lookahead plus its converter's group delay, as
    /// single-output TWR derives it.
    pub derived_lag_frames: usize,
}

/// The fire path a run plays on: the host firer, or a test's.
pub trait ShotPath: Send {
    /// Open and configure the station at `fs_hz`, park it, and say what it
    /// programmed.
    fn arm(&mut self, fs_hz: f64) -> Result<StationFacts, String>;
    /// Quiet frames played before and after every record.
    fn set_quiet_frames(&mut self, frames: usize);
    /// The budget a watch asking for `requested` is held to.
    fn watch_budget(&self, requested: Duration) -> Result<Duration, String>;
    /// Fire one record under `watch`; `n_drive` samples a frame, interleaved.
    fn fire(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        cancel: Option<&AtomicBool>,
        watch: InputWatch,
    ) -> Result<WatchedShot, String>;
    /// Park the station and release it.
    fn stop(&mut self) -> Result<(), String>;
    /// Take every drive to zero at once and release the station.
    fn emergency_stop(&mut self) -> Result<(), String>;
}

/// The host firer.
pub struct FirerShot<B: Backend + Send> {
    firer: Option<BackendPulseFirer<B>>,
    /// The emergency stop after a watch's stop spends the firer; the next
    /// fire arms it again.
    spent: bool,
}

impl<B: Backend + Send> FirerShot<B> {
    pub fn new(firer: BackendPulseFirer<B>) -> Self {
        FirerShot {
            firer: Some(firer),
            spent: false,
        }
    }
}

impl<B: Backend + Send> ShotPath for FirerShot<B> {
    fn arm(&mut self, fs_hz: f64) -> Result<StationFacts, String> {
        let f = self.firer.take().ok_or("the station is already armed")?;
        let mut f = f.with_requested_rate(fs_hz);
        f.arm().map_err(|e| e.to_string())?;
        let fs = f
            .actual_fs_hz()
            .ok_or("the station did not say what rate it runs at")?;
        let cover = f
            .backend()
            .caps()
            .output_buffer
            .map(|o| o.min_lookahead_frames as usize);
        let facts = StationFacts {
            fs_hz: fs,
            block_frames: f.block_frames(),
            cover_frames: cover,
            // The firer keeps no configure result, so the converter's group
            // delay is not known here: the lookahead alone (0 on a station
            // that reports none). The measurement on the probe replaces it.
            derived_lag_frames: cover.unwrap_or(0),
        };
        self.firer = Some(f);
        Ok(facts)
    }

    fn set_quiet_frames(&mut self, frames: usize) {
        if let Some(f) = self.firer.as_mut() {
            f.set_quiet_frames(frames);
        }
    }

    fn watch_budget(&self, requested: Duration) -> Result<Duration, String> {
        self.firer
            .as_ref()
            .ok_or("the station is not armed")?
            .watch_budget(requested)
            .map_err(|e| e.to_string())
    }

    fn fire(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        cancel: Option<&AtomicBool>,
        watch: InputWatch,
    ) -> Result<WatchedShot, String> {
        let f = self.firer.as_mut().ok_or("the station is not armed")?;
        if self.spent {
            f.arm().map_err(|e| e.to_string())?;
            self.spent = false;
        }
        let mut ctl = FireControl::with_cancel(cancel);
        let shot = f
            .fire_rows_watched(drive, n_drive, &mut ctl, watch)
            .map_err(|e| e.to_string())?;
        if shot.end.cut_short() {
            self.spent = true;
        }
        Ok(shot)
    }

    fn stop(&mut self) -> Result<(), String> {
        let r = match self.firer.as_mut() {
            Some(f) => f.stop().map_err(|e| e.to_string()),
            None => Ok(()),
        };
        self.firer = None;
        r
    }

    fn emergency_stop(&mut self) -> Result<(), String> {
        let r = match self.firer.as_mut() {
            Some(f) => f.emergency_stop().map_err(|e| e.to_string()),
            None => Ok(()),
        };
        self.firer = None;
        r
    }
}
