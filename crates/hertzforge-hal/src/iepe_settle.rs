//! IEPE settling before a run is ready.
//!
//! An IEPE input is a constant current into the sensor, and the sensor sits at a
//! DC bias (about 8 to 12 V) on top of which the signal rides. The input is AC
//! coupled to block that bias, so when the current comes on the coupling sees
//! a step of the full bias and takes time to recover. Until it does, the
//! channel reads its rail. The NI 9234 showed it on the first Explorer run with
//! an accelerometer (2026-11-22): every sample of the first block read
//! 512.37 g, 5.12 V at 10 mV/g, the top of the +/-5 V range, and the run
//! aborted on its 400 g limit 15 ms after start with the drive at 0 V.
//!
//! So an IEPE channel is not ready when its task is. [`IepeSettle`] watches the
//! input with nothing driving, block by block, and calls a channel settled once
//! its offset has decayed and stayed down. The NI backend runs it inside
//! `arm()`, which every module passes through on hardware, so no module sees
//! the transient and no module can start a drive before it is over. A channel
//! that never settles refuses the arm with what it was reading.
//!
//! It lives in `hertzforge-hal`, not in a backend crate, so every backend with IEPE
//! inputs runs the same gate (moved from `hertzforge-hal-ni`, 2026-12-16).
//!
//! The current comes on once and stays on for the whole test (Kevin,
//! 2026-11-23): identification, low-level and full-level shock pulses, every
//! play. The backend's `stop()` keeps an input task with IEPE inputs reserved,
//! so the settle runs at the test's first arm only, and a pulse module's arm
//! before every shot costs nothing. It runs again only after the input task is
//! cleared (a reconfigure, close, or the abort, which ends the test).
//!
//! # The criterion: the offset has stopped MOVING
//!
//! The input is watched in windows of [`SETTLE_WINDOW_S`]. A window is QUIET on
//! a channel when, as fractions of that channel's own `+/-` range in volts:
//!
//! - its mean differs from the previous window's mean by less than
//!   [`SETTLE_DRIFT_FRACTION`]: the decaying bias step is a slowly moving
//!   offset, and a window mean is where it shows. Ambient vibration averages
//!   out of a half-second mean, so it does not hold the channel back.
//! - no sample in it reached [`SETTLE_PEAK_FRACTION`]: nothing near the rail.
//!
//! The whole set is settled at the first window that is quiet on every channel.
//!
//! Why drift and not level. Every module's velocity and displacement aborts
//! high-pass the acceleration, then integrate twice, seeded on the first sample
//! of the run (`hertzforge_engine::limits`). A CONSTANT offset is therefore
//! harmless, and the 9234's own offset error is one. An offset still decaying
//! when the run starts is not: through a first-order high-pass at `hp` and two
//! integrations it leaves a lasting displacement of about
//! `tau^2 * delta_a` (`tau = 1 / (2 pi hp)`), 2450 mil per g of remaining
//! change at a 2 Hz corner. The bench showed it (2026-11-23, Explorer, 10 mV/g):
//! with the first criterion (block mean under 0.5 % of range, 25 mV) the
//! channel was called settled at 4.30 s, and the run then aborted on
//! displacement, 200.1 mil against a 200 mil limit, 0.46 s in, with the drive
//! at 0 V. A drift under 50 uV per half second on a +/-5 V channel leaves a
//! remaining change of about 0.1 mV, about 24 mil at 10 mV/g and 2 Hz.
//!
//! # What it does not claim
//!
//! These are starting values, not measured ones; the bench sets them. The
//! startup pulse each channel showed is reported so the bench can learn what an
//! open or a shorted circuit looks like on a given module. No open or short
//! verdict is given from it yet: whether the current comes on at the task's
//! commit or its start decides what a "no pulse" reading means, and that is
//! not measured. Nor is it measured that a reserved, stopped task keeps its
//! current on; the backend checks the first block after every later start for
//! an IEPE input at its rail and warns if it finds one.

/// How far a window's mean may move from the previous window's, as a fraction
/// of the channel's range, for the offset to count as no longer moving: 50 uV
/// on a +/-5 V channel.
pub const SETTLE_DRIFT_FRACTION: f64 = 1.0e-5;
/// The peak, as a fraction of the channel's range, below which no sample is
/// near the rail.
pub const SETTLE_PEAK_FRACTION: f64 = 0.5;
/// The window the offset is averaged over.
pub const SETTLE_WINDOW_S: f64 = 0.5;
/// How long the whole set may take before the arm is refused. Inside the
/// shell's 60 s wait on a request that arms (`ARM_REQUEST_TIMEOUT_MS`) with the
/// backend's 5 s of wall-clock margin.
pub const SETTLE_LIMIT_S: f64 = 45.0;

/// One IEPE input to watch.
#[derive(Debug, Clone, PartialEq)]
pub struct SettleChannel {
    /// The DAQmx physical channel, for messages.
    pub physical: String,
    /// The channel-table row, when there is one.
    pub table_index: Option<u32>,
    /// The channel's column in an interleaved block of the AI task.
    pub column: usize,
    /// The channel's `+/-` range in volts, as handed to DAQmx.
    pub range_v: f64,
}

impl SettleChannel {
    fn name(&self) -> String {
        match self.table_index {
            Some(i) => format!("channel {i} ({})", self.physical),
            None => self.physical.clone(),
        }
    }
}

/// Where a settle stands after a block.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum SettleState {
    /// Still watching.
    Pending,
    /// Every channel has been quiet for the hold.
    Settled,
    /// The limit passed with at least one channel unsettled.
    TimedOut,
}

#[derive(Debug, Clone)]
struct Watch {
    spec: SettleChannel,
    /// The open window: frames, sum and peak so far.
    win_frames: u64,
    win_sum: f64,
    win_peak: f64,
    /// The last closed window's mean, and how far it moved from the one before.
    last_mean_v: Option<f64>,
    last_drift_v: Option<f64>,
    last_peak_v: f64,
    /// Was the last closed window quiet?
    quiet: bool,
    /// The largest |volts| seen since the watch began: the startup pulse.
    pulse_v: f64,
}

/// Watches every IEPE input of one AI task until each has settled.
#[derive(Debug, Clone)]
pub struct IepeSettle {
    watches: Vec<Watch>,
    n_columns: usize,
    fs_hz: f64,
    window_frames: u64,
    limit_frames: u64,
    frames_seen: u64,
    /// A drift under this many volts counts as still on any range.
    drift_floor_v: f64,
    /// The frame the set was found settled at.
    settled_at: Option<u64>,
}

impl IepeSettle {
    /// Watch `channels` in blocks of `n_columns` interleaved columns at `fs_hz`,
    /// with the module's window and limit.
    pub fn new(channels: Vec<SettleChannel>, n_columns: usize, fs_hz: f64) -> Self {
        Self::with_times(channels, n_columns, fs_hz, SETTLE_WINDOW_S, SETTLE_LIMIT_S)
    }

    /// As [`IepeSettle::new`] with a stated window and limit, in seconds.
    pub fn with_times(
        channels: Vec<SettleChannel>,
        n_columns: usize,
        fs_hz: f64,
        window_s: f64,
        limit_s: f64,
    ) -> Self {
        let fs = if fs_hz > 0.0 { fs_hz } else { 1.0 };
        if !channels.is_empty() {
            crate::arming::tell(crate::arming::ArmStep::Settling);
        }
        IepeSettle {
            watches: channels
                .into_iter()
                .map(|spec| Watch {
                    spec,
                    win_frames: 0,
                    win_sum: 0.0,
                    win_peak: 0.0,
                    last_mean_v: None,
                    last_drift_v: None,
                    last_peak_v: 0.0,
                    quiet: false,
                    pulse_v: 0.0,
                })
                .collect(),
            n_columns: n_columns.max(1),
            fs_hz: fs,
            window_frames: (window_s * fs).ceil().max(1.0) as u64,
            limit_frames: (limit_s * fs).ceil().max(1.0) as u64,
            frames_seen: 0,
            drift_floor_v: 0.0,
            settled_at: None,
        }
    }

    /// Count a drift under `volts` as still, however small the channel's range. A sensor's own
    /// slow wander is the same in volts on every range, so a fraction of a small range can ask
    /// for less than the sensor ever gives.
    pub fn with_drift_floor(mut self, volts: f64) -> Self {
        self.drift_floor_v = volts;
        self
    }

    /// Nothing to watch: the task has no IEPE input.
    pub fn is_empty(&self) -> bool {
        self.watches.is_empty()
    }

    /// Seconds of input watched so far.
    pub fn elapsed_s(&self) -> f64 {
        self.frames_seen as f64 / self.fs_hz
    }

    /// Take one block of `frames` interleaved frames, in VOLTS, and say where the
    /// settle stands.
    pub fn feed(&mut self, block: &[f64], frames: usize) -> SettleState {
        let frames = frames.min(block.len() / self.n_columns);
        if frames == 0 || self.settled_at.is_some() {
            return self.state();
        }
        let mut closed = false;
        let floor = self.drift_floor_v;
        for w in &mut self.watches {
            let col = w.spec.column;
            if col >= self.n_columns {
                continue;
            }
            for f in 0..frames {
                let v = block[f * self.n_columns + col];
                w.win_sum += v;
                w.win_peak = w.win_peak.max(v.abs());
            }
            w.win_frames += frames as u64;
            w.pulse_v = w.pulse_v.max(w.win_peak);
            if w.win_frames < self.window_frames {
                continue;
            }
            // Close the window: its mean, how far that moved, and its peak.
            closed = true;
            let mean = w.win_sum / w.win_frames as f64;
            let drift = w.last_mean_v.map(|prev| (mean - prev).abs());
            let range = w.spec.range_v.abs();
            w.quiet = range > 0.0
                && drift.is_some_and(|d| d < (SETTLE_DRIFT_FRACTION * range).max(floor))
                && w.win_peak < SETTLE_PEAK_FRACTION * range;
            w.last_mean_v = Some(mean);
            w.last_drift_v = drift;
            w.last_peak_v = w.win_peak;
            w.win_frames = 0;
            w.win_sum = 0.0;
            w.win_peak = 0.0;
        }
        self.frames_seen += frames as u64;
        if closed && self.watches.iter().all(|w| w.quiet) {
            self.settled_at = Some(self.frames_seen);
        }
        self.state()
    }

    /// Where the settle stands, without feeding it.
    pub fn state(&self) -> SettleState {
        if self.settled_at.is_some() || self.watches.is_empty() {
            SettleState::Settled
        } else if self.frames_seen >= self.limit_frames {
            SettleState::TimedOut
        } else {
            SettleState::Pending
        }
    }

    /// One line per channel for the run log: the startup pulse, when the set was
    /// ready, and the offset and drift the channel was left at.
    pub fn report(&self) -> Vec<String> {
        self.watches
            .iter()
            .map(|w| {
                let when = match self.settled_at {
                    Some(f) => format!("settled; ready {:.2} s after its input started", f as f64 / self.fs_hz),
                    None => "did not settle".to_string(),
                };
                format!(
                    "IEPE {}: {when}; offset {}, moving {} per {:.2} s; the startup pulse peaked at \
                     {:.2} V of its +/-{} V range",
                    w.spec.name(),
                    volts(w.last_mean_v),
                    volts(w.last_drift_v),
                    self.window_frames as f64 / self.fs_hz,
                    w.pulse_v,
                    w.spec.range_v
                )
            })
            .collect()
    }

    /// The refusal for a settle that timed out, naming every channel that had
    /// not settled and what it was last reading.
    pub fn refusal(&self) -> String {
        let unsettled: Vec<String> = self
            .watches
            .iter()
            .filter(|w| !w.quiet)
            .map(|w| {
                format!(
                    "{} still reads an offset of {} moving {} per {:.2} s, and a {:.3} V peak, on \
                     its +/-{} V range",
                    w.spec.name(),
                    volts(w.last_mean_v),
                    volts(w.last_drift_v),
                    self.window_frames as f64 / self.fs_hz,
                    w.last_peak_v,
                    w.spec.range_v
                )
            })
            .collect();
        format!(
            "IEPE input did not settle within {:.0} s with nothing driving: {}. Check the \
             cable, the connector and the sensor, then arm again.",
            self.limit_frames as f64 / self.fs_hz,
            unsettled.join("; ")
        )
    }
}

/// A voltage for a message, in the unit that reads best; "unknown" before a
/// window has closed.
fn volts(v: Option<f64>) -> String {
    match v {
        None => "unknown".to_string(),
        Some(v) if v.abs() >= 0.1 => format!("{v:.3} V"),
        Some(v) if v.abs() >= 1e-4 => format!("{:.2} mV", v * 1e3),
        Some(v) => format!("{:.1} uV", v * 1e6),
    }
}
