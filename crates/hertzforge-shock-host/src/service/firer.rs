//! The fire-path seam the classical-shock service drives: one trait,
//! two honest implementations - the Path-B host firer over any `hertzforge_hal`
//! [`Backend`] (the Sim plant in tests; the real NI chassis today) and the
//! Path-A delegated firer that lives with the delegated backend (the
//! uncompensated-download + absolute-dB seam, tested over a mock transport).
//!
//! # This file is the hal-NEUTRAL half
//!
//! The trait, [`FireControl`], [`quiet_lead_frames`] and [`BackendPulseFirer`]
//! name no concrete backend, which is what lets them live in this crate at all.
//! `DelegatedPulseFirer` - the half that imports the private delegated backend -
//! is the reason the Path-A crate still exists separately; it sits in that
//! crate's `service::delegated_firer` and is re-exported from its
//! `service::firer`, so every pre-extraction path still resolves.
//!
//! # Why a trait and not two services
//!
//! The per-pulse pipeline (record -> tolerance -> limits -> ladder) is
//! path-independent; only HOW a pulse fires and WHETHER its response is
//! observable differ. The trait pins exactly that split:
//!
//! - [`PulseFirer::fire`] takes the ABSOLUTE commanded waveform (Path B plays
//!   it; the delegated path ignores it - its reference was downloaded at arm)
//!   plus the absolute commanded dB (the delegated setpoint;
//!   redundant on Path B).
//! - The return is `Option<Vec<f64>>`: `Some(record)` where the response is
//!   measurable (Path B), `None` where it is not (delegated - inbound telemetry
//!   is undecoded). The service records honesty accordingly instead
//!   of faking a measurement.
//!
//! # The rate is the DEVICE's
//!
//! [`PulseFirer::actual_fs_hz`] is the adoption seam. `ClassicalTestConfig::fs_hz`
//! is a REQUEST; what the device actually programmed comes back through
//! [`hertzforge_hal::ConfiguredActual`] and is what every Hz-denominated thing the
//! service owns must be built at. The firer stores it at arm and the service
//! reads it back BEFORE it synthesizes anything (see
//! `ClassicalShockService::arm_inner`). Before the 2026-08-08 rework the service
//! synthesized at 5120 Hz and the chassis played the record at 51 200 Hz, so an
//! 11 ms pulse went out ~1.1 ms wide and every downstream number described a
//! waveform that never existed.
//!
//! # Per-shot cold task
//!
//! [`BackendPulseFirer::arm`] verifies bring-up and then PARKS both tasks; no
//! task runs between arm and fire. Each [`BackendPulseFirer::fire`] is its own
//! cold arm -> commit -> start -> play -> stop cycle. See `fire`'s body for the
//! invariant that buys.

use crate::service::ServiceError;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{Backend, HalError, InputOverload, InputRanges, StreamError};
use hertzforge_shock_common::{DrivePath, Prepared, ShotHooks};
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

/// Quiet surround as a fraction of the MAIN pulse duration (see
/// [`quiet_lead_frames`]).
pub const QUIET_LEAD_FRACTION_OF_PULSE: f64 = 0.5;

/// Absolute floor on the quiet surround, seconds (see [`quiet_lead_frames`]).
pub const MIN_QUIET_LEAD_S: f64 = 0.005;

/// The quiet lead-in / lead-out each Path-B pulse is surrounded with, in FRAMES
/// at the rate the device is ACTUALLY running.
///
/// TIME-denominated, not sample-denominated. The retired
/// `DEFAULT_QUIET_SAMPLES = 200` meant 39 ms at the 5120 Hz records used to be
/// synthesized at and 3.9 ms at the 51 200 Hz this chassis really runs - one
/// constant standing for two different physical durations, and at the higher rate
/// too short for MIL-STD-810's `+/-0.4 T` quiet surround window on an 11 ms pulse
/// (4.4 ms each side). A tolerance window clipped by the record edge is not a
/// failure the checker reports; it silently checks FEWER samples
/// (`EnvelopeCheck::checked_samples`), which is a green earned by not looking.
///
/// The rule is `max(0.5 x T_pulse, 5 ms)`: half the pulse duration clears the
/// 0.4 T window with margin on both sides whatever the rate, and the 5 ms floor
/// keeps a very short pulse from being surrounded by almost nothing.
pub fn quiet_lead_frames(pulse_duration_s: f64, fs_hz: f64) -> usize {
    if !pulse_duration_s.is_finite() || !fs_hz.is_finite() || fs_hz <= 0.0 {
        return 0;
    }
    let seconds = (QUIET_LEAD_FRACTION_OF_PULSE * pulse_duration_s.max(0.0)).max(MIN_QUIET_LEAD_S);
    let frames = (seconds * fs_hz).ceil();
    if frames.is_finite() && frames >= 0.0 {
        frames as usize
    } else {
        0
    }
}

/// The closed loop's quiet margin either side of the compensated pulse, as a
/// fraction of one period of the control band's low edge (see
/// [`drive_margin_frames`]).
pub const DRIVE_MARGIN_PERIODS_OF_BAND_LO: f64 = 0.5;

/// The quiet margin a closed-loop record puts either side of the compensated
/// pulse, in frames at `fs_hz`: the larger of the quiet surround
/// ([`quiet_lead_frames`]) and half a period of the control band's low edge.
///
/// The drive a closed loop plays is the plant's inverse applied to the
/// reference, and below the shaker's suspension the inverse is large: the
/// drive carries slow content at the band's low edge that runs through the
/// quiet margins, not just the pulse. The core tapers the outer half of each
/// margin to zero so a record starts and ends at 0 V; on a margin a few
/// milliseconds long that taper cut a third of the drive's peak away in under
/// 3 ms, and the cut rang the shaker before its compensation began (2.6 g ahead
/// of a 5 g sawtooth on the bench). Half a period of the low edge leaves the
/// slow content time to fall before the taper, which then works on a few
/// percent of the peak.
///
/// The margin never grows the record (`composite_frames` plus a margin either
/// side) past twice the identification's block `ident_nfft`, nor shrinks it
/// under the quiet surround. A record longer than that has lines between DC
/// and the identification's first line, lines no identification line vouches
/// for: the law holds them, and the reference's slow content on them is error
/// no pulse corrects (a haversine's velocity change 10% short on a 51.2 kHz
/// station identified in 2048-sample blocks). `ident_nfft` 0 sets no cap.
pub fn drive_margin_frames(
    pulse_duration_s: f64,
    fs_hz: f64,
    band_lo_hz: f64,
    composite_frames: usize,
    ident_nfft: usize,
) -> usize {
    let quiet = quiet_lead_frames(pulse_duration_s, fs_hz);
    if !band_lo_hz.is_finite() || band_lo_hz <= 0.0 || !fs_hz.is_finite() || fs_hz <= 0.0 {
        return quiet;
    }
    let frames = (DRIVE_MARGIN_PERIODS_OF_BAND_LO / band_lo_hz * fs_hz).ceil();
    let wanted = if frames.is_finite() && frames >= 0.0 {
        quiet.max(frames as usize)
    } else {
        quiet
    };
    if ident_nfft == 0 {
        return wanted;
    }
    let room = ident_nfft
        .saturating_mul(2)
        .saturating_sub(composite_frames)
        / 2;
    wanted.min(room).max(quiet)
}

/// Live per-fire channels from the SERVICE into the fire path.
///
/// Grouped into one borrowed struct rather than added as two more positional
/// arguments, because both are host-owned taps that will grow (the daemon's
/// StatusCell attaches to `observer`) and a fire signature that grows a parameter
/// per tap is a signature nobody can read.
pub struct FireControl<'a> {
    /// Raised by the HOST to cancel the play at the next block boundary.
    ///
    /// **TRUE means STOP** - the opposite sense to the service's train-loop
    /// `should_continue` flag, which is TRUE to keep going. The two meet in this
    /// call path (`ClassicalShockService::fire_train_cancellable`) and are never
    /// interchangeable.
    ///
    /// What the device has already ACCEPTED keeps playing: mid-record preemption
    /// is refused by this chassis (`-200289`). See
    /// [`hertzforge_hal::StreamError::Cancelled`] and `ClassicalShockService::abort`.
    pub cancel: Option<&'a AtomicBool>,
    /// Called once per DELIVERED input block with
    /// `(frames_delivered_so_far, frames_expected)`, from INSIDE the play loop.
    ///
    /// The per-block observer seam: a watchdog beat, a StatusCell write and the
    /// display tap all need to advance DURING a fire, not after it, and a fire is
    /// the longest thing the service does without returning.
    ///
    /// `+ Send + 'static` matches what the service OWNS
    /// (`Box<dyn FnMut(usize, usize) + Send>`), and it has to be spelled out
    /// rather than elided: behind `&'a mut` a trait object is INVARIANT, so an
    /// elided object-lifetime bound of `'a` would force `'a = 'static` at the
    /// call site and the borrow could never be released.
    pub observer: Option<&'a mut (dyn FnMut(usize, usize) + Send + 'static)>,
    /// The service's pacing of the shot (`hertzforge_shock_common::shot`):
    /// [`ShotHooks::ready`] once the shot is brought up (armed, the whole record
    /// committed) and before the start, where the service waits out the time
    /// between pulses so only the start call lands on the deadline; and
    /// [`ShotHooks::started`] as soon as the start call has returned, where it
    /// stamps the pulse's start.
    ///
    /// A start call returns once the device's clock is running, so the record's
    /// first sample is out at or before `started`, and the service issues the
    /// next start call no sooner than the time between pulses after it: the floor
    /// holds between the device's own starts. A stamp taken before the shot's arm
    /// and commit let two physical starts come closer than the floor (4.984 s
    /// against 5 s, timed on the bench by an instrument on its own clock), and a
    /// bring-up done after the wait put its whole length, about 125 ms a shot on
    /// the NI bench, on every interval. `ready` returning `false` is
    /// [`ServiceError::Withheld`]: nothing started, and the device stays armed
    /// for the caller to park. A firer with no device beneath it calls `ready`
    /// and `started` first; one that never calls `started` is stamped when its
    /// fire returns, which is late but never early.
    pub hooks: Option<&'a mut dyn ShotHooks>,
}

impl<'a> FireControl<'a> {
    /// No cancel channel, no observer and no hooks - the plain synchronous fire.
    pub fn none() -> Self {
        FireControl {
            cancel: None,
            observer: None,
            hooks: None,
        }
    }

    /// Just a cancel flag.
    pub fn with_cancel(cancel: Option<&'a AtomicBool>) -> Self {
        FireControl {
            cancel,
            observer: None,
            hooks: None,
        }
    }
}

impl Default for FireControl<'_> {
    fn default() -> Self {
        FireControl::none()
    }
}

/// Every input row of one fired shot, de-interleaved.
///
/// Row `i` is input slot `i`: the enabled rows of the channel table that are not
/// Drive rows, in table order (the backend's configure mapping). Every row is
/// [`PulseRows::frames`] long and covers the whole record, quiet lead-in and
/// lead-out included.
#[derive(Debug, Clone, PartialEq)]
pub struct PulseRows {
    /// Frames in every row: the drive record plus both quiet surrounds.
    pub frames: usize,
    /// Quiet frames before (and after) the drive record.
    pub quiet_frames: usize,
    /// The table index of each row.
    pub channels: Vec<u32>,
    /// The role of each row (Control, Monitor or Reference).
    pub roles: Vec<ChannelRole>,
    /// One measured record per input slot.
    pub rows: Vec<Vec<f64>>,
}

impl PulseRows {
    /// The row measured on table channel `index`, if it is an input of the shot.
    pub fn row_of_channel(&self, index: u32) -> Option<&[f64]> {
        let slot = self.channels.iter().position(|&c| c == index)?;
        self.rows.get(slot).map(Vec::as_slice)
    }
}

/// How long a watch may fall behind the device before the play is ended, by
/// default (see [`InputWatch`]).
pub const DEFAULT_WATCH_BUDGET: Duration = Duration::from_millis(100);

/// Buffers the watch's pool is filled with before a shot, at most (see
/// [`InputWatch`]).
const MAX_WATCH_POOL_BLOCKS: usize = 64;

/// The most blocks a play may run ahead of its watch, whatever the budget: an
/// hour of blocks at 1 MHz and a one-frame block, so only a budget no station
/// could keep meets it.
const MAX_AHEAD_BLOCKS: usize = u32::MAX as usize;

/// How often a held play looks at the operator's cancel flag.
const HOLD_POLL: Duration = Duration::from_millis(1);

/// How long a watched play waits for its watch's thread to run before the play
/// is refused, with nothing armed. Not part of the watch's budget: no output is
/// running yet, so the wait holds nothing.
const WATCH_START_LIMIT: Duration = Duration::from_secs(5);

/// What a watch answers for each block of inputs.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum WatchVerdict {
    /// Play on.
    Continue,
    /// End the play now through the emergency stop, for this reason.
    Stop(String),
}

/// One block of input frames as the device delivered it, de-interleaved.
///
/// Slot `i` is input slot `i` of the shot ([`PulseRows`]'s row order). Frame
/// `j` of the block is record frame [`Self::first_frame`]` + j`: the index is
/// referred to the drive record, the quiet lead-in and the watch's stated lag
/// taken off, so record frame `k` of an input is the response to drive frame
/// `k`. Frames read before the record's response arrives (the lead-in and the
/// lag) have negative indices; frames after it (the lead-out) run past the
/// record's length.
#[derive(Debug, Clone, Copy)]
pub struct InputBlock<'a> {
    first_frame: i64,
    frames: usize,
    data: &'a [f64],
}

impl<'a> InputBlock<'a> {
    /// The record index of the block's first frame (see the type's docs).
    pub fn first_frame(&self) -> i64 {
        self.first_frame
    }

    /// Frames in the block.
    pub fn frames(&self) -> usize {
        self.frames
    }

    /// Input slots in the block.
    pub fn n_inputs(&self) -> usize {
        self.data.len().checked_div(self.frames).unwrap_or(0)
    }

    /// Input slot `slot`'s frames, or an empty slice past the last slot.
    pub fn row(&self, slot: usize) -> &'a [f64] {
        let start = slot.saturating_mul(self.frames);
        self.data
            .get(start..start.saturating_add(self.frames))
            .unwrap_or(&[])
    }
}

/// The watch's callback: given each block, it answers continue or stop.
pub type WatchFn = Box<dyn FnMut(&InputBlock<'_>) -> WatchVerdict + Send + 'static>;

/// A watch on a multi-drive play ([`BackendPulseFirer::fire_rows_watched`]):
/// a callback given each block of input frames as the device delivers it,
/// that can end the play through the emergency stop.
///
/// # Where it runs, and how long the output may wait on it
///
/// The callback runs on a thread of its own, which is running before the shot is
/// armed: a play whose watch does not start within 5 s is refused by name with
/// nothing armed. So the budget below never pays for the thread's start.
/// The play thread copies each delivered block into a buffer from a pool and
/// hands it over through a queue whose send never waits, then goes back to
/// feeding the device. The play may run a stated number of blocks ahead of
/// the blocks the watch has answered, the blocks the device plays in the
/// effective budget ([`WatchedShot::ahead_blocks`]); while that many wait for
/// an answer it holds its next write, never for longer than the effective
/// budget: the budget below, clamped to what the station's output can cover
/// ([`BackendPulseFirer::watch_budget`]), so a held write cannot leave the
/// output unfed. A watch can meet the hold on any station: on one that runs
/// faster than real time (the simulator) the hold is what keeps the play to
/// its watch, and on one that keeps real time a read backlog delivered at
/// once can put a watch that keeps up on average behind by the stated blocks
/// (see [`BackendPulseFirer::fire_rows_watched`]).
///
/// # Memory
///
/// The queue therefore holds at most the blocks the play may run ahead, and
/// the pool is that many buffers and two more (filled before the shot, at most
/// 64 of them; past that a buffer is made when needed): `(A + 2) x B x inputs x
/// 4` bytes, plus one de-interleaved block of `B x inputs x 8`, the same for a
/// record of any length. At the default budget, 8192 Hz and a 128-frame block,
/// `A` is 7: 9 buffers, 147 456 bytes at 32 inputs. Beside it the shot holds
/// what an unwatched shot holds, the record as f32 for the device (4 bytes a
/// drive a frame) and every input as f64 (8 bytes an input a frame).
///
/// # The time it may take
///
/// On average, less than one block of device time a block (at the default
/// block, about 15.6 ms at 8192 Hz), or it falls further behind with every
/// block. Any one block may be answered late by up to the watch's effective
/// budget, counted on the wall clock from the moment the block was handed
/// over: the budget asked for ([`DEFAULT_WATCH_BUDGET`], 100 ms, unless
/// [`Self::with_budget`] says otherwise), or less where the station's output
/// covers less ([`BackendPulseFirer::watch_budget`]).
///
/// # When it takes longer
///
/// At every block, and while the play is held, the play thread checks the
/// oldest block the watch has not answered. Once it has waited longer than
/// the budget, the play is ended exactly as a stop from the watch ends it,
/// through the emergency stop, and the shot ends [`WatchEnd::Late`] naming
/// that block. A watch still busy when the record has played whole is given
/// the budget to finish; past it the shot ends [`WatchEnd::Late`] with the
/// record played. A late thread is never joined, so a stuck callback cannot
/// hold the run thread; once the fire has returned it calls the callback no
/// more (a call already running finishes first). A callback that panics ends
/// the play the same way, [`WatchEnd::Failed`], and so does a watch thread
/// that ends without an answer.
///
/// # What a stop costs, in frames
///
/// A stop is seen at the play's next block boundary, the one place the device
/// can be told anything (`play_block_wise`'s cancel check before each write).
/// [`BackendPulseFirer::fire_rows_watched`] states the bound as a formula in
/// the budget, the block, the station's queue and its taper.
///
/// # The lag
///
/// [`InputBlock::first_frame`] is referred to the record with the lag stated
/// here: the frames the response trails the drive by on this station, which the
/// caller measures (this firer does not). Stated wrongly, every index is off by
/// the error, so record frame `k` of an input is no longer the response to drive
/// frame `k`. A lag longer than the quiet lead-out, or as long as the record,
/// is refused.
pub struct InputWatch {
    lag_frames: usize,
    budget: Duration,
    watch: WatchFn,
}

impl InputWatch {
    /// A watch referred to the record with `lag_frames` of pipeline lag, with
    /// the default budget.
    pub fn new(
        lag_frames: usize,
        watch: impl FnMut(&InputBlock<'_>) -> WatchVerdict + Send + 'static,
    ) -> Self {
        InputWatch {
            lag_frames,
            budget: DEFAULT_WATCH_BUDGET,
            watch: Box::new(watch),
        }
    }

    /// How long a block may wait for its answer before the play is ended.
    pub fn with_budget(mut self, budget: Duration) -> Self {
        self.budget = budget;
        self
    }

    /// The lag the blocks are referred to the record with, frames.
    pub fn lag_frames(&self) -> usize {
        self.lag_frames
    }

    /// How long a block may wait for its answer.
    pub fn budget(&self) -> Duration {
        self.budget
    }
}

impl std::fmt::Debug for InputWatch {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.debug_struct("InputWatch")
            .field("lag_frames", &self.lag_frames)
            .field("budget", &self.budget)
            .finish_non_exhaustive()
    }
}

/// How a watched play ended.
///
/// `at_frame` is a record index ([`InputBlock`]). `cut_short` says whether the
/// play was ended by it (the emergency stop) or had already played whole when
/// the answer came, on the last blocks; either way the answer is the watch's
/// and stands.
#[derive(Debug, Clone, PartialEq)]
pub enum WatchEnd {
    /// The record played whole and the watch answered continue on every block.
    Played,
    /// The watch said stop on the block whose last frame is `at_frame`.
    Stopped {
        at_frame: i64,
        reason: String,
        cut_short: bool,
    },
    /// The block starting at `at_frame` waited `waited` for its answer, longer
    /// than the budget.
    Late {
        at_frame: i64,
        waited: Duration,
        cut_short: bool,
    },
    /// The watch failed (it panicked, or its thread ended without an answer)
    /// on the block whose last frame is `at_frame`.
    Failed {
        at_frame: i64,
        reason: String,
        cut_short: bool,
    },
}

impl WatchEnd {
    /// `true` when the emergency stop ended the play.
    pub fn cut_short(&self) -> bool {
        match self {
            WatchEnd::Played => false,
            WatchEnd::Stopped { cut_short, .. }
            | WatchEnd::Late { cut_short, .. }
            | WatchEnd::Failed { cut_short, .. } => *cut_short,
        }
    }
}

/// A watched shot: what was captured and how it ended.
#[derive(Debug, Clone, PartialEq)]
pub struct WatchedShot {
    /// Every input row as far as it was read: [`PulseRows::frames`] is the
    /// frames captured, which is the whole record and its surrounds unless the
    /// watch cut the play short.
    pub rows: PulseRows,
    /// Frames the whole shot would have read: the drive record plus both quiet
    /// surrounds.
    pub record_frames: usize,
    /// How it ended.
    pub end: WatchEnd,
    /// Frames the device held that had not yet played when the play was cut
    /// short (0 when it was not): on a station that cannot preempt its queue,
    /// these still play before its emergency taper.
    pub queued_at_stop: usize,
    /// How many blocks the play may run ahead of the blocks the watch has
    /// answered (see [`BackendPulseFirer::fire_rows_watched`] for the bound
    /// it sets on a stop).
    pub ahead_blocks: usize,
    /// The budget the watch was held to: the caller's, or less where the
    /// station's output cannot cover it (see
    /// [`BackendPulseFirer::watch_budget`]).
    pub effective_budget: Duration,
    /// A failure of the station that came after the watch had already ended
    /// the play (the watch's end above still stands, and the play was still
    /// torn down through the emergency stop). `None` otherwise.
    pub fault: Option<String>,
}

/// The fire-path seam (see the module docs).
pub trait PulseFirer {
    /// Which drive path this firer drives - the ONE capability discriminant
    /// (the service greys features off
    /// `DrivePath::capabilities`).
    fn path(&self) -> DrivePath;

    /// Open the fire path (Path B: open/configure/gate/verify, then PARK both
    /// tasks; delegated: configure + overlay + UNCOMPENSATED reference
    /// download + arm). Called once by the service's arm step.
    fn arm(&mut self) -> Result<(), ServiceError>;

    /// The rate the fire path is ACTUALLY running at, Hz - the adoption seam
    /// (the device owns the rate). `None` before [`PulseFirer::arm`] has succeeded,
    /// because until the device has been configured the rate is a REQUEST, not a
    /// fact.
    ///
    /// The service REFUSES to arm on `None` after a successful `arm()`: a firer
    /// that cannot say what rate it runs at cannot have anything denominated
    /// against it, and defaulting to the requested rate is precisely the
    /// requested-rate defect this seam exists to prevent.
    fn actual_fs_hz(&self) -> Option<f64>;

    /// `true` when [`Self::fire`] calls [`FireControl::hooks`]: `ready` once the
    /// shot is brought up and before its start, `started` once it starts. The
    /// service then waits out the time between pulses inside `ready`, so the
    /// bring-up is done inside the floor. A firer that does not is waited for
    /// before its fire is called, which keeps the floor but puts its bring-up
    /// after it. The default is `false`, the safe side.
    fn paces_shots(&self) -> bool {
        false
    }

    /// Set the quiet lead-in / lead-out surrounding each pulse, in FRAMES at the
    /// adopted rate. The service computes it from the pulse duration through
    /// [`quiet_lead_frames`] once the rate is known; paths that do not play a
    /// host-side record ignore it.
    fn set_quiet_frames(&mut self, _frames: usize) {}

    /// How far back, in frames, the identification looks for the time a play is
    /// heard after it was written: 0 where the output and the input begin
    /// together, and a play's record is its response as it is read.
    fn delay_search_frames(&self) -> usize {
        0
    }

    /// Read every play from here on `frames` later, the delay the
    /// identification measured, so sample `k` of a response is the answer to
    /// sample `k` of its drive. At most [`Self::delay_search_frames`].
    fn set_delay_frames(&mut self, _frames: usize) {}

    /// Fire ONE pulse.
    ///
    /// - `drive_g`: the absolute commanded waveform, g (level + drive-limit
    ///   scaling already applied), synthesized at the ADOPTED rate. Path B plays
    ///   it into the DAC; the delegated path IGNORES it (the device holds the
    ///   downloaded reference and scales by the setpoint).
    /// - `commanded_db`: the absolute commanded level in dB (the delegated
    ///   `10^(dB/20)` setpoint).
    /// - `ctl`: the host's live channels - see [`FireControl`].
    ///
    /// Returns `Some(measured)` - the control-channel acceleration record at
    /// the fired level - where the response is observable, `None` where it is
    /// not (delegated path). A host cancel returns
    /// [`ServiceError::Cancelled`] carrying the committed-queue arithmetic.
    fn fire(
        &mut self,
        drive_g: &[f64],
        commanded_db: f64,
        ctl: &mut FireControl<'_>,
    ) -> Result<Option<Vec<f64>>, ServiceError>;

    /// Take any non-fatal DRIVER diagnostics accumulated since the last call
    /// (DAQmx underruns, rate coercions, late samples), draining them.
    ///
    /// A passthrough to [`Backend::take_warnings`], which no shock caller used to
    /// drain - the NI backend has always collected these and the whole shock path
    /// was structurally unable to see them. The default
    /// is empty so a path with no driver beneath it costs nothing.
    fn take_warnings(&mut self) -> Vec<String> {
        Vec::new()
    }

    /// The first input overload of the last fire, once: a sample at the end of its
    /// channel's range, so that record is not the response. `None` when no input
    /// reached it, and on a path that cannot see its inputs.
    fn take_input_overload(&mut self) -> Option<InputOverload> {
        None
    }

    /// Every input row of the last fire, once: what [`Self::fire`] kept of the
    /// control row, and the same record of each other input. `None` before a fire
    /// has measured one, and on a path that hears only its control row.
    fn take_rows(&mut self) -> Option<PulseRows> {
        None
    }

    /// Close the fire path cleanly: park the tasks, unreserve, drive off
    /// (backend stop / delegated shock_stop). Idempotent.
    fn stop(&mut self) -> Result<(), ServiceError>;

    /// EMERGENCY stop: the abort verb. Ramp the drive down and kill the tasks
    /// through [`Backend::emergency_stop`], which also unreserves them (so
    /// abort -> re-arm -> fire is not a zombie).
    ///
    /// NOT immediate, and the service's `abort` doc carries the arithmetic:
    /// the raised-cosine ramp plus the committed drive queue bound how long
    /// drive stays on the wire, because mid-record preemption is REFUSED by this
    /// chassis (`-200289`). It also stops the INPUT task, so abort evidence can
    /// never be AI-side.
    fn emergency_stop(&mut self) -> Result<(), ServiceError>;
}

fn hal_err(e: HalError) -> ServiceError {
    ServiceError::Fire(e.to_string())
}

/// Map a block-play failure onto the service's error type, keeping CANCELLED
/// typed (the service has to tell an operator Stop apart from a fault).
fn stream_err(e: StreamError) -> ServiceError {
    match e {
        StreamError::Cancelled {
            frames_done,
            frames_committed,
            frames_expected,
        } => ServiceError::Cancelled {
            frames_done,
            frames_committed,
            frames_expected,
        },
        other => ServiceError::Fire(other.to_string()),
    }
}

// ---------------------------------------------------------------------------
// Path B: the host firer over any hertzforge-hal Backend
// ---------------------------------------------------------------------------

/// The zeros behind a classical record for a station streaming in `block_frames`
/// (why four blocks: [`BackendPulseFirer::restart_tail_frames`]).
pub fn restart_tail_frames(block_frames: usize) -> usize {
    4 * block_frames.max(1)
}

/// The Path-B (HostDac) firer: plays the commanded waveform BLOCK-WISE into any
/// [`Backend`] and reads back the control channel. In tests the backend is the
/// hertzforge-hal-sim plant; on the bench it is the NI chassis.
///
/// It used to step ONE SAMPLE PER CALL, the shape the retired `SimBackend` drive
/// latch forced. Delivery now goes through [`hertzforge_hal::play_block_wise`]: a write
/// honors `write_drive`'s ACCEPTED count and re-offers the remainder, a
/// `NoDataYet` read is POLLED against a deadline rather than being an instant
/// fatal, and only frames the backend actually delivered are recorded. `Ended`
/// mid-fire stays fatal.
pub struct BackendPulseFirer<B: Backend> {
    /// The station class the arm gate is given. Supplied
    /// by whoever built the backend, because the class is a property of what the
    /// backend is bound to, not of `B`.
    station: hertzforge_module_abi::StationClass,
    backend: B,
    table: ChannelTable,
    /// Interleaved input frame width: enabled non-Drive channels, in table
    /// order (the backend's configure mapping).
    n_inputs: usize,
    /// The slot (within the input frame) of the first enabled Control channel.
    control_slot: usize,
    /// Enabled Drive rows of the table: the width of a drive frame the backend
    /// was configured for.
    n_drives: usize,
    /// The table index of each input slot, in slot order.
    input_channels: Vec<u32>,
    /// The role of each input slot, in slot order.
    input_roles: Vec<ChannelRole>,
    /// Each input slot's range, and the last fire's first overload.
    ranges: InputRanges,
    overload: Option<InputOverload>,
    /// The last fire's input rows, until [`PulseFirer::take_rows`] takes them.
    last_rows: Option<PulseRows>,
    /// Quiet frames driven before and after each pulse, at the ADOPTED rate.
    /// Set by the service at arm through [`PulseFirer::set_quiet_frames`].
    quiet_frames: usize,
    /// Frames a single-drive play is heard late, taken off what is read
    /// ([`PulseFirer::set_delay_frames`]).
    delay_frames: usize,
    /// Why the next play is not heard as late as the last one, when it is not: it is not
    /// played.
    delay_lost: Option<HalError>,
    /// Frames per write/read block, from what the backend CONFIGURED. Set in
    /// `arm()`; 1 until then.
    block_frames: usize,
    /// The block this firer REQUESTS at configure. `None` = derive it from the
    /// rate (`hertzforge_hal::default_block_frames`).
    requested_block: Option<usize>,
    /// The rate this firer REQUESTS at configure. `None` (every single-output
    /// path) = the station's caps rate, as before; a caller that runs at the
    /// rate its operator asked for sets it with [`Self::with_requested_rate`].
    /// What it actually runs at still comes from `ConfiguredActual`.
    requested_rate_hz: Option<f64>,
    /// The rate the device ACTUALLY programmed, from `ConfiguredActual`. The
    /// adoption seam; `None` until `arm()` succeeds.
    actual_fs_hz: Option<f64>,
    /// Reusable input scratch, sized at arm so a fire allocates nothing.
    in_scratch: Vec<f32>,
    /// Reusable f32 drive record (the pulse arrives as f64).
    drive_scratch: Vec<f32>,
    /// **DISCRIMINATOR HOOK.** An explicit ceiling, in frames, on how
    /// much of the record [`Self::commit_whole_record`] puts in front of the
    /// clock. `None` (the default, and the only value any product path uses) =
    /// the device's own reported space. Set by the alignment probe to
    /// sweep the commit depth while holding the record fixed, which is what
    /// separates a host-side accounting delay from a device-side one.
    ///
    /// Lowering it is always SAFE for correctness (`play_block_wise` feeds the
    /// remainder after `start()`), and always costs runway: the smaller the
    /// pre-start commit, the less margin the output has before the first
    /// post-start write lands.
    pre_start_cap: Option<usize>,
    /// Frames the device took before `start()` on the LAST fire - the number
    /// `play_block_wise` was seeded with. Read by the alignment probe; kept because
    /// "how much was actually in front of the clock" is the first question every
    /// alignment investigation asks and reconstructing it from a driver log is
    /// how the last two sittings were spent.
    last_committed: usize,
    /// Set when a watched play ended in the emergency stop: why the next fire
    /// is refused until [`PulseFirer::arm`] brings the station up again.
    /// `None` for a firer no watch has stopped, so an unwatched caller never
    /// sees it.
    spent: Option<String>,
}

impl<B: Backend> BackendPulseFirer<B> {
    /// Build a firer over `backend` with `table`, armed against `station`. The
    /// control channel is the FIRST enabled `Control`-role channel (slot 0
    /// fallback when none is marked). Fails on an invalid table before any
    /// backend traffic.
    pub fn new(
        backend: B,
        table: ChannelTable,
        station: hertzforge_module_abi::StationClass,
    ) -> Result<Self, ServiceError> {
        table
            .validate()
            .map_err(|e| ServiceError::Fire(format!("channel table: {e}")))?;
        let mut n_inputs = 0usize;
        let mut n_drives = 0usize;
        let mut control_slot = None;
        let mut input_channels = Vec::new();
        let mut input_roles = Vec::new();
        for ch in table.channels.iter().filter(|c| c.enabled) {
            if ch.role == ChannelRole::Drive {
                n_drives += 1;
                continue;
            }
            if ch.role == ChannelRole::Control && control_slot.is_none() {
                control_slot = Some(n_inputs);
            }
            input_channels.push(ch.index);
            input_roles.push(ch.role);
            n_inputs += 1;
        }
        if n_inputs == 0 {
            return Err(ServiceError::Fire(
                "channel table has no enabled input channels".into(),
            ));
        }
        let ranges = InputRanges::of(&table);
        Ok(BackendPulseFirer {
            ranges,
            overload: None,
            last_rows: None,
            station,
            backend,
            table,
            n_inputs,
            control_slot: control_slot.unwrap_or(0),
            n_drives,
            input_channels,
            input_roles,
            quiet_frames: 0,
            delay_frames: 0,
            delay_lost: None,
            block_frames: 1,
            requested_block: None,
            requested_rate_hz: None,
            actual_fs_hz: None,
            in_scratch: Vec::new(),
            drive_scratch: Vec::new(),
            pre_start_cap: None,
            last_committed: 0,
            spent: None,
        })
    }

    /// **DISCRIMINATOR HOOK.** Cap the pre-start commit at `frames`.
    /// See [`Self::pre_start_cap`]; `None` restores the device-space default.
    pub fn with_pre_start_cap(mut self, frames: Option<usize>) -> Self {
        self.pre_start_cap = frames;
        self
    }

    /// Frames committed in front of the clock on the last fire.
    pub fn last_committed_frames(&self) -> usize {
        self.last_committed
    }

    /// Override the acquisition block this firer REQUESTS at configure. What it
    /// actually runs still comes from `ConfiguredActual`.
    pub fn with_block_frames(mut self, frames: usize) -> Self {
        self.requested_block = Some(frames.max(1));
        self
    }

    /// Request `fs_hz` at configure instead of the station's caps rate. The
    /// rate the device programs is still adopted from `ConfiguredActual`.
    pub fn with_requested_rate(mut self, fs_hz: f64) -> Self {
        self.requested_rate_hz = Some(fs_hz);
        self
    }

    /// The block this firer is streaming at (valid after `arm()`).
    pub fn block_frames(&self) -> usize {
        self.block_frames
    }

    /// The zeros a classical record carries behind it: four blocks, which is the
    /// NI output buffer (three blocks) plus one.
    ///
    /// Found on the bench, not derived. On the NI cDAQ chassis a classical shot
    /// that ends with only the start-up top-up of silence behind it plays, but
    /// the third start of the output task (the bring-up arm, then the first
    /// pulse, then the second pulse) faults with an output underflow
    /// (`-200621`/`-200018`) before its record is through, so a train of more
    /// than one pulse never finished. With a full output buffer plus one block of
    /// zeros committed behind every record, every shot of the train played its
    /// whole record. The cause inside the driver is not known; the pad is what
    /// was shown to work, and the response is trimmed back to the record so
    /// nothing downstream sees it. The cost is a few tens of milliseconds of
    /// silence per shot at 51.2 kHz.
    pub fn restart_tail_frames(&self) -> usize {
        restart_tail_frames(self.block_frames)
    }

    /// Override the quiet lead-in/lead-out length, in frames. The service
    /// normally sets this from the pulse duration and the ADOPTED rate; this is
    /// the explicit override.
    pub fn with_quiet_frames(mut self, n: usize) -> Self {
        self.quiet_frames = n;
        self
    }

    /// The quiet lead-in/lead-out this firer is surrounding pulses with, frames.
    pub fn quiet_frames(&self) -> usize {
        self.quiet_frames
    }

    /// The wrapped backend (for post-run inspection in tests).
    pub fn backend(&self) -> &B {
        &self.backend
    }

    /// Commit as much of `self.drive_scratch` as the device will take while the
    /// task is NOT running, honoring the accepted count. Returns the frames the
    /// device took.
    ///
    /// It stops on the first zero-accept: nothing is draining the buffer (the
    /// task is parked), so a zero-accept means FULL, not slow. In the normal case
    /// a shock record is shorter than the output buffer and the whole thing goes
    /// in, which is what puts the backend's start-time silence top-up BEHIND the
    /// record instead of ahead of the leading edge.
    ///
    /// # `Some(0)` before the first write is NOT "full"
    ///
    /// `Backend::output_space` renders "I could not query the device" as
    /// `Some(0)` on purpose - for a RUNNING task the conservative answer is
    /// "do not top up". This function runs on a PARKED task whose buffer is
    /// empty by construction (`stop()` unreserved it, `arm()` re-committed it),
    /// so `Some(0)` here can only be the unknown, never the full. Reading it as
    /// full is what made this function a NO-OP for the life of the parked-task shape:
    /// nothing was committed, `start()` found an empty buffer and topped it up
    /// with a full lookahead of SILENCE, and every record played 2048 frames
    /// (40 ms) late behind it. Before anything has been accepted, the space
    /// query is therefore ADVISORY ONLY and the authority is `write_drive`'s own
    /// accept count - the same asymmetry `write_drive` already documents.
    fn commit_whole_record(&mut self, n_drive: usize) -> Result<usize, ServiceError> {
        // Pre-start, DAQmx ERRORS (-200293) on a write larger than the free
        // buffer rather than accepting a prefix - measured on the chassis in
        // the rate assay, 2026-08-08. So each write is capped at the
        // device's own reported space, and a record longer than the buffer
        // commits what fits; `play_block_wise` feeds the remainder AFTER
        // start() via the normal write loop (committed_frames pairs the read
        // side). A MIL-compliant compensated record routinely exceeds
        // the buffer - shallow shoulders inside the +/-15% surround band make
        // the composite ~10x the main-pulse duration - so this is the normal
        // shape, not an edge case.
        // Frames, not samples: the record is `n_drive` samples a frame, and the
        // backend's space and accept counts are frames.
        let n_drive = n_drive.max(1);
        let total = self.drive_scratch.len() / n_drive;
        let mut done = 0usize;
        let block = self.block_frames.max(1);
        let space_before = self.backend.output_space();
        // The ONE-BLOCK PRE-START RESERVE IS GONE (it landed as a
        // candidate fix for a "full buffer at start delays the output"
        // hypothesis). The commit-depth sweep REFUTED that hypothesis
        // outright: commit caps of 512 / 1024 / 2048 / uncapped all produced the
        // identical -2370 lag, because all four committed ZERO. A reserve kept
        // for a refuted reason is runway given away for nothing, so the design
        // intent is restored - the whole record goes in front of the clock, and
        // the only cap is the device's own reported space per write (pre-start,
        // DAQmx ERRORS -200293 on a write larger than the free buffer rather
        // than accepting a prefix; measured in the rate assay).
        let pre_start_cap = self.pre_start_cap;
        while done < total {
            if let Some(cap) = pre_start_cap {
                if done >= cap {
                    break;
                }
            }
            let space = match self.backend.output_space() {
                // No space report (Sim and mocks): the old shape - offer the
                // remainder, stop on a zero accept.
                None => total - done,
                // Nothing accepted yet: the query is the unknown, not the full.
                // Offer ONE block and let the accept count answer.
                Some(0) if done == 0 => block.min(total),
                Some(0) => break,
                Some(s) => s.min(total - done),
            };
            let space = match pre_start_cap {
                Some(cap) => space.min(cap.saturating_sub(done)),
                None => space,
            };
            if space == 0 {
                break;
            }
            let accepted = self
                .backend
                .write_drive(&self.drive_scratch[done * n_drive..(done + space) * n_drive])
                .map_err(hal_err)?;
            if accepted == 0 {
                break;
            }
            done += accepted.min(total - done);
        }
        self.last_committed = done;
        if std::env::var_os("HERTZFORGE_NI_DIAG").is_some() {
            eprintln!(
                "[shock-diag] commit_whole_record: record {total} frames, space-before {:?}, \
                 block {}, cap {pre_start_cap:?} -> COMMITTED {done} frames before start()",
                space_before, self.block_frames
            );
        }
        Ok(done)
    }
}

impl<B: Backend> BackendPulseFirer<B> {
    /// Park between two plays.
    fn pause(&mut self) -> Result<(), ServiceError> {
        let paused = self.backend.pause();
        self.delay_lost = hertzforge_hal::delay_lost(&self.backend, &paused);
        paused.map(drop).map_err(hal_err)
    }

    /// Enabled Drive rows of the table: the frame width [`Self::fire_rows`] takes.
    pub fn n_drives(&self) -> usize {
        self.n_drives
    }

    /// Input slots (every enabled row that is not a Drive row), the rows
    /// [`Self::fire_rows`] returns.
    pub fn n_inputs(&self) -> usize {
        self.n_inputs
    }

    /// Fire ONE pulse on every drive at once and return every input row.
    ///
    /// `drive` is interleaved, `n_drive` samples a frame in the table's Drive-row
    /// order, at the adopted rate, in the units the backend takes. `n_drive` must
    /// equal [`Self::n_drives`]: a record of another width would be split across
    /// the outputs as interleaved frames of the wrong size, so it is refused before
    /// anything is armed. The shot is the single-output shot, frame for frame: the
    /// quiet lead-in and lead-out (silence on every drive), the cold arm, the
    /// whole record committed before the clock runs, the `ready` and `started`
    /// hooks, the block-wise play with its cancel flag, and the park.
    pub fn fire_rows(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        ctl: &mut FireControl<'_>,
    ) -> Result<PulseRows, ServiceError> {
        self.check_width(drive, n_drive)?;
        self.shoot(drive, n_drive, 0, 0, ctl)
    }

    /// [`Self::fire_rows`] with a watch on the inputs as they arrive (see
    /// [`InputWatch`]): the same shot, frame for frame, with every delivered
    /// block also handed to the watch, which may end the play through the
    /// emergency stop.
    ///
    /// Returns what was captured and how the play ended ([`WatchedShot`]). A
    /// play the watch ended is `Ok`, with the rows as far as they were read;
    /// the operator's cancel flag is still [`ServiceError::Cancelled`] and a
    /// withheld shot still [`ServiceError::Withheld`], as from
    /// [`Self::fire_rows`].
    ///
    /// # The play is held to its watch
    ///
    /// The play runs at most `A` blocks ahead of the blocks the watch has
    /// answered, `A = max(1, ceil(b x rate / block))` ([`WatchedShot::ahead_blocks`]),
    /// where `b` is the effective budget ([`Self::watch_budget`],
    /// [`WatchedShot::effective_budget`]): the watch's budget, clamped to
    /// `(L - B) / rate`, the time the station's declared output lookahead `L`
    /// covers less one block `B`. With ample cover at the default budget,
    /// 8192 Hz and a 128-frame block, `A` is 7. While `A` blocks wait for an
    /// answer the play holds its next write, until the watch answers one, the
    /// operator cancels, or the oldest has waited `b`, which ends the play
    /// [`WatchEnd::Late`] through the emergency stop. So no write is held
    /// longer than `b`, and the output, which holds at least `L` frames when
    /// the station's contract is kept, is not left unfed: an answer slower
    /// than the cover ends the play late and at zero instead of underrunning
    /// it. A watch can meet the hold on any station. On a station that keeps
    /// real time and delivers its reads evenly, a watch that keeps up meets it
    /// for at most about one block; after a read backlog delivered at once it
    /// can meet it for up to `b`. On a station that runs faster than real time
    /// (the simulator) the hold is what keeps the play to its watch, so a stop
    /// there cuts the play short as it would on a real station.
    ///
    /// # What a stop costs, in frames
    ///
    /// From the input frame that trips the watch (record frame `k`, the
    /// response to drive frame `k`), the station clocks at most
    /// `A x B - 1 + Q + R` frames before every drive is at zero, with `A` from
    /// the effective budget `b`. `A x B - 1` is the rest of the tripping block
    /// and the `A - 1` blocks the play may read while the watch decides; it is
    /// under `b x rate + B`. `Q` is the frames the station still held at the
    /// stop and cannot preempt ([`WatchedShot::queued_at_stop`] on such a
    /// station; nothing on one whose emergency stop takes its queue down with
    /// it). `R` is the station's emergency taper. Counted from drive frame
    /// `k`, add the lag. On the simulator `Q` is 0 and `R` is 917 frames: at
    /// the default budget with ample cover, 8192 Hz and a 128-frame block, at
    /// most 895 + 917 = 1812 frames from the tripping frame (1685 from the
    /// last frame of its block); with three blocks of declared cover, `b` is
    /// 31.25 ms, `A` is 2, and the bound is 255 + 917 = 1172 (1045 from the
    /// last frame of the block). The safety tests measure both. The bound is
    /// computed from the code's contract (the hold, `play_block_wise`'s cancel
    /// check before every write, each station's declared lookahead and stated
    /// emergency stop) and is not measured on hardware.
    ///
    /// # The operator's cancel
    ///
    /// Seen at every block boundary and every millisecond of a hold, as on an
    /// unwatched play ([`ServiceError::Cancelled`], the ramped stop). After a
    /// whole play, while the watch is given its budget to answer what it
    /// holds, a cancel ends that wait at once: the drive is parked already,
    /// and the fire returns [`ServiceError::Cancelled`] without the answer.
    ///
    /// # The lag
    ///
    /// A lag longer than the quiet lead-out is refused by name before
    /// anything is armed: the play reads the record and its two quiet
    /// surrounds and no more, so the response to the record's last frames
    /// would come after the last read and never be judged. A lag as long as
    /// the record, or longer, is refused the same way. The fire does not
    /// lengthen the capture to cover a longer lag, because the watched shot is
    /// the unwatched shot frame for frame; a caller with a longer lag gives
    /// the service a longer quiet surround.
    ///
    /// # After an emergency stop
    ///
    /// A play that ended in the emergency stop leaves the firer as the
    /// single-drive player leaves its station after an abort: not brought up.
    /// Every later fire, watched or not, is refused by name until
    /// [`PulseFirer::arm`] has brought the station up again, on the simulator
    /// as on hardware. That arm closes the station first and then opens,
    /// configures and parks it as at the first arm; if the station cannot be
    /// brought up after its emergency stop the arm fails, and the firer is
    /// rebuilt. If the
    /// emergency stop itself fails, the ordinary stop is used in its place and
    /// the failure is returned. A station failure after the watch had already
    /// ended the play still ends in the emergency stop, and is reported beside
    /// the watch's end ([`WatchedShot::fault`]).
    pub fn fire_rows_watched(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        ctl: &mut FireControl<'_>,
        watch: InputWatch,
    ) -> Result<WatchedShot, ServiceError> {
        self.check_width(drive, n_drive)?;
        self.refuse_if_spent()?;
        self.check_lag(drive.len() / n_drive, watch.lag_frames)?;
        let budget = self.watch_budget(watch.budget)?;
        self.shoot_watched(drive, n_drive, ctl, watch, budget)
    }

    /// The budget a watch asking for `requested` is held to on this station:
    /// the smaller of `requested` and the time the station's output covers
    /// less one block, `(L - B) / rate` with `L` the lookahead the station
    /// declares it keeps queued (`caps().output_buffer.min_lookahead_frames`)
    /// and `B` the block. A play is never held longer than that, so a held
    /// write cannot leave the output unfed. A budget past the cover is
    /// clamped, as the rate and the block are (the firer adopts what the
    /// station grants), and the value used is returned here, before the fire,
    /// and in [`WatchedShot::effective_budget`]. A station that declares no
    /// output cover, or one of a block or less, is refused by name: no hold
    /// can be covered, so no watch can be given time to answer. Asked before
    /// the arm, refused (the rate and block are not known yet).
    pub fn watch_budget(&self, requested: Duration) -> Result<Duration, ServiceError> {
        let fs = self.actual_fs_hz.ok_or_else(|| {
            ServiceError::Fire(
                "the firer is not armed: a watch's budget is known only once the station's \
                 rate and block are"
                    .into(),
            )
        })?;
        let block = self.block_frames.max(1);
        let cover = self
            .backend
            .caps()
            .output_buffer
            .map(|o| o.min_lookahead_frames as usize);
        match cover {
            None => Err(ServiceError::Fire(
                "the station declares no output cover (no output buffer contract): a watched \
                 play cannot hold a write for its watch"
                    .into(),
            )),
            Some(c) if c <= block => Err(ServiceError::Fire(format!(
                "the station's output covers {c} frames, no more than one {block}-frame block: \
                 a watched play cannot hold a write, so no watch can be given time to answer"
            ))),
            Some(c) => Ok(requested.min(Duration::from_secs_f64((c - block) as f64 / fs))),
        }
    }

    /// A watched play's lag against the lead-out and the record (see
    /// [`Self::fire_rows_watched`]).
    fn check_lag(&self, record: usize, lag: usize) -> Result<(), ServiceError> {
        let q = self.quiet_frames;
        if lag > q {
            return Err(ServiceError::Fire(format!(
                "the watch's lag of {lag} frames is longer than the {q}-frame quiet lead-out: \
                 the response to the record's last {} frames would never be judged",
                lag - q
            )));
        }
        if lag >= record {
            return Err(ServiceError::Fire(format!(
                "the watch's lag of {lag} frames is as long as the {record}-frame record or \
                 longer: none of the record would be judged"
            )));
        }
        Ok(())
    }

    /// Refuse a fire after a watched play's emergency stop, until the firer is
    /// armed again (see [`Self::fire_rows_watched`]).
    fn refuse_if_spent(&self) -> Result<(), ServiceError> {
        match &self.spent {
            Some(why) => Err(ServiceError::Fire(format!(
                "{why}; arm the firer again (a fresh bring-up) before the next fire"
            ))),
            None => Ok(()),
        }
    }

    /// The emergency stop that ends a watched play, and the firer left needing
    /// a fresh bring-up. When the emergency stop fails, the ordinary stop
    /// takes its place and the failure is the answer.
    fn watched_emergency_stop(&mut self) -> Result<(), ServiceError> {
        self.spent = Some("a watched play ended in the emergency stop".into());
        match self.backend.emergency_stop() {
            Ok(()) => Ok(()),
            Err(e) => {
                let fallback = match self.backend.stop() {
                    Ok(()) => "the ordinary stop was used in its place".to_string(),
                    Err(s) => format!("the ordinary stop in its place failed too: {s}"),
                };
                Err(ServiceError::Fire(format!(
                    "the emergency stop that ends a watched play failed: {e}; {fallback}"
                )))
            }
        }
    }

    /// The width checks both multi-drive fires make before anything is armed.
    fn check_width(&self, drive: &[f64], n_drive: usize) -> Result<(), ServiceError> {
        if n_drive == 0 || n_drive != self.n_drives {
            return Err(ServiceError::Fire(format!(
                "the drive record is {n_drive} drives wide; the channel table has {} \
                 enabled drive rows",
                self.n_drives
            )));
        }
        if drive.is_empty() || !drive.len().is_multiple_of(n_drive) {
            return Err(ServiceError::Fire(format!(
                "the drive record holds {} samples, not a whole number of {n_drive}-drive \
                 frames",
                drive.len()
            )));
        }
        Ok(())
    }

    /// Steps 1 to 3 of every shot, watched or not (see [`PulseFirer::fire`]):
    /// the record with its quiet surrounds into the drive scratch, the cold
    /// arm, the whole record committed, the `ready` hook, the start and the
    /// `started` hook. Returns the shot's frames and the frames committed
    /// before the start. `n_drive` is at least 1.
    fn bring_up(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        tail: usize,
        ctl: &mut FireControl<'_>,
    ) -> Result<(usize, usize), ServiceError> {
        self.refuse_if_spent()?;
        let q = self.quiet_frames;
        let n_inputs = self.n_inputs;

        // THE RECORD: quiet lead-in, the pulse, quiet lead-out. This is what is
        // measured, and its length is what the play loop must read back.
        let record_frames = drive.len() / n_drive + 2 * q;
        if record_frames == 0 {
            return Err(ServiceError::Fire(
                "the commanded pulse is empty; there is nothing to fire".into(),
            ));
        }
        self.drive_scratch.clear();
        // `tail` zeros go out behind the record; the shot reads them back and
        // drops them (`BackendPulseFirer::restart_tail_frames`).
        self.drive_scratch.reserve((record_frames + tail) * n_drive);
        self.drive_scratch.resize(q * n_drive, 0.0);
        self.drive_scratch.extend(drive.iter().map(|&d| d as f32));
        self.drive_scratch
            .resize((record_frames + tail) * n_drive, 0.0);

        // Scratch is sized at arm; a firer used before arm has none.
        if self.in_scratch.is_empty() {
            self.in_scratch = vec![0.0f32; self.block_frames.max(1) * n_inputs];
        }

        // 1 + 2 + 3: cold task, the whole record in front of the clock, then
        // release.
        if let Some(lost) = &self.delay_lost {
            return Err(ServiceError::Fire(lost.to_string()));
        }
        let armed_at = Instant::now();
        self.backend.arm().map_err(hal_err)?;
        let committed_at = Instant::now();
        let committed = self.commit_whole_record(n_drive)?;
        // Brought up: armed, the record committed, nothing started. The service
        // waits out the time between pulses here (`FireControl::hooks`).
        let prepared = Prepared {
            arm_s: (committed_at - armed_at).as_secs_f64(),
            commit_s: committed_at.elapsed().as_secs_f64(),
        };
        if let Some(hooks) = ctl.hooks.as_mut() {
            if !hooks.ready(prepared) {
                return Err(ServiceError::Withheld);
            }
        }
        let start_at = Instant::now();
        self.backend.start().map_err(hal_err)?;
        // The clock is running, so the pulse has started (`FireControl::hooks`).
        if let Some(hooks) = ctl.hooks.as_mut() {
            hooks.started(start_at.elapsed().as_secs_f64());
        }
        Ok((record_frames, committed))
    }

    /// The shot both fires share: one record `n_drive` samples a frame (see
    /// [`PulseFirer::fire`] for the order and why each step is where it is).
    fn shoot(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        tail: usize,
        late: usize,
        ctl: &mut FireControl<'_>,
    ) -> Result<PulseRows, ServiceError> {
        let q = self.quiet_frames;
        let n_inputs = self.n_inputs;
        let n_drive = n_drive.max(1);
        let (record_frames, committed) = self.bring_up(drive, n_drive, tail, ctl)?;

        // 4: play the record and any tail behind it. Exactly `record_frames`
        // are kept and reported to the observer, from `late` on; what comes
        // before them and the rest of the tail are read and dropped.
        let mut early = late.min(tail);
        let mut rows: Vec<Vec<f64>> = (0..n_inputs)
            .map(|_| Vec::with_capacity(record_frames))
            .collect();
        let play = hertzforge_hal::BlockPlay::new(self.block_frames);
        let total = record_frames;
        let mut delivered = 0usize;
        let cancel = ctl.cancel;
        let observer = &mut ctl.observer;
        let ranges = &self.ranges;
        self.overload = None;
        let overload = &mut self.overload;
        let played = hertzforge_hal::play_block_wise(
            &mut self.backend,
            &self.drive_scratch,
            n_drive,
            n_inputs,
            &mut self.in_scratch,
            &play,
            committed,
            cancel,
            |block, frames| {
                let skip = early.min(frames);
                early -= skip;
                let frames = (frames - skip).min(total - delivered);
                if frames == 0 {
                    return;
                }
                // The frames kept, which follow the `skip` dropped ahead of the record.
                if overload.is_none() {
                    *overload = ranges
                        .in_block(&block[skip * n_inputs..(skip + frames) * n_inputs])
                        .map(|o| InputOverload {
                            at_frame: delivered + o.at_frame,
                            ..o
                        });
                }
                for f in skip..skip + frames {
                    let frame = &block[f * n_inputs..(f + 1) * n_inputs];
                    for (row, &v) in rows.iter_mut().zip(frame) {
                        row.push(v as f64);
                    }
                }
                delivered += frames;
                if let Some(obs) = observer.as_mut() {
                    obs(delivered, total);
                }
            },
        )
        .map_err(stream_err);

        // 5: park. It runs on the cancel path too - a cancelled fire must not
        // leave a started task behind it.
        let stopped = self.pause();
        played?;
        stopped?;
        Ok(PulseRows {
            frames: record_frames,
            quiet_frames: q,
            channels: self.input_channels.clone(),
            roles: self.input_roles.clone(),
            rows,
        })
    }

    /// [`Self::shoot`] with a watch (see [`InputWatch`] for where it runs and
    /// what it costs). The shot is the same, step for step: the same bring-up,
    /// the same play over the same record with the same commit, the same rows
    /// read. Four things are added. Before the bring-up, the watch's thread
    /// is started and its pool filled, and nothing is armed until that thread
    /// is running. In the play, each delivered block is
    /// also copied to the watch and the watch's lateness checked, and the next
    /// write is held while the play is its stated number of blocks ahead of
    /// the watch (see [`Self::fire_rows_watched`]). And the play
    /// reads a flag of the watch's own in place of the operator's: the
    /// operator's flag is copied into it at every block (and once before the
    /// play), so an operator's cancel is seen at the same block boundary as on
    /// an unwatched play, and still ends in the ramped stop and
    /// [`ServiceError::Cancelled`]. The one difference: while the output
    /// accepts nothing and no block arrives (the play waiting for room, up to
    /// its read deadline), the operator's flag is not copied until the next
    /// block or the deadline, where an unwatched play would see it on the next
    /// pass of that wait. Nothing new is being written then. When the watch
    /// and the operator both stopped the play, the watch's end is reported
    /// and the emergency stop used, the stronger of the two teardowns. A play
    /// the watch ended is torn down with the emergency stop instead of the
    /// stop, and so is one the station failed after the watch had ended it.
    /// While the play is held the operator's flag is looked at every
    /// millisecond.
    fn shoot_watched(
        &mut self,
        drive: &[f64],
        n_drive: usize,
        ctl: &mut FireControl<'_>,
        watch: InputWatch,
        budget: Duration,
    ) -> Result<WatchedShot, ServiceError> {
        let q = self.quiet_frames;
        let n_inputs = self.n_inputs;
        let n_drive = n_drive.max(1);
        // `budget` is the watch's own, clamped to what the station covers.
        let InputWatch {
            lag_frames, watch, ..
        } = watch;

        // The watch's thread and its pool, before anything is armed, so the
        // cost lands in the bring-up and never after the start.
        let block = self.block_frames.max(1);
        let ahead = watch_ahead_blocks(budget, self.actual_fs_hz, block);
        let (tx, rx) = mpsc::channel::<WatchMsg>();
        let (free_tx, free_rx) = mpsc::channel::<Vec<f32>>();
        let (done_tx, done_rx) = mpsc::channel::<()>();
        for _ in 0..watch_pool_blocks(ahead) {
            let _ = free_tx.send(Vec::with_capacity(block * n_inputs));
        }
        let shared = Arc::new(WatchShared {
            alive: AtomicBool::new(true),
            ..WatchShared::default()
        });
        let theirs = Arc::clone(&shared);
        let play_thread = std::thread::current();
        let (up_tx, up_rx) = mpsc::channel::<()>();
        #[cfg(test)]
        let before_up = tests::BEFORE_WATCH_UP.take();
        std::thread::Builder::new()
            .name("play-watch".into())
            .spawn(move || {
                #[cfg(test)]
                if let Some(f) = before_up {
                    f();
                }
                let _ = up_tx.send(());
                run_watch(watch, rx, free_tx, done_tx, theirs, play_thread, n_inputs)
            })
            .map_err(|e| ServiceError::Fire(format!("the play's watch could not start: {e}")))?;
        // `spawn` returns before the thread has run. A busy host can leave it
        // waiting for a core longer than the whole budget, and a station that
        // comes up at once (the simulator) then hands over its first block to
        // a watch that is not there, and the play ends late on that block.
        if up_rx.recv_timeout(WATCH_START_LIMIT).is_err() {
            return Err(ServiceError::Fire(format!(
                "the play's watch did not start within {} s; nothing was armed",
                WATCH_START_LIMIT.as_secs()
            )));
        }
        let lead = i64::try_from(q.saturating_add(lag_frames)).unwrap_or(i64::MAX);
        let mut feed = Feed {
            tx: Some(tx),
            free: free_rx,
            done: done_rx,
            shared,
            budget,
            ahead,
            pending: VecDeque::with_capacity(watch_pool_blocks(ahead)),
            popped: 0,
            next_first: -lead,
            late: None,
            gone: None,
        };

        // 1 to 3, as every shot. A refusal or a withheld shot drops the feed,
        // which closes the queue and lets the watch's thread end.
        let (record_frames, committed) = self.bring_up(drive, n_drive, 0, ctl)?;

        // 4: play the record, reading back exactly `record_frames`.
        let mut rows: Vec<Vec<f64>> = (0..n_inputs)
            .map(|_| Vec::with_capacity(record_frames))
            .collect();
        let play = hertzforge_hal::BlockPlay::new(self.block_frames);
        let total = record_frames;
        let mut delivered = 0usize;
        let cancel = ctl.cancel;
        let observer = &mut ctl.observer;
        let halt = Arc::clone(&feed.shared);
        feed.copy_cancel(cancel);
        let played = hertzforge_hal::play_block_wise(
            &mut self.backend,
            &self.drive_scratch,
            n_drive,
            n_inputs,
            &mut self.in_scratch,
            &play,
            committed,
            Some(&halt.halt),
            |block, frames| {
                for f in 0..frames {
                    let frame = &block[f * n_inputs..(f + 1) * n_inputs];
                    for (row, &v) in rows.iter_mut().zip(frame) {
                        row.push(v as f64);
                    }
                }
                delivered += frames;
                feed.hand_over(block, frames);
                feed.copy_cancel(cancel);
                if let Some(obs) = observer.as_mut() {
                    obs(delivered, total);
                }
                // The next write waits here while the play is `ahead` blocks
                // in front of its watch.
                feed.hold(cancel);
            },
        );

        let (channels, roles) = (self.input_channels.clone(), self.input_roles.clone());
        let captured = |rows: Vec<Vec<f64>>, frames: usize| PulseRows {
            frames,
            quiet_frames: q,
            channels,
            roles,
            rows,
        };
        match played {
            Err(StreamError::Cancelled {
                frames_done,
                frames_committed,
                frames_expected,
            }) => match feed.cut_short_end() {
                // 5, cut short by the watch: the immediate teardown, as an
                // abort. The HAL's emergency stop takes every drive down,
                // what the device still holds included.
                Some(end) => {
                    let rows = captured(rows, delivered);
                    self.watched_emergency_stop()?;
                    Ok(WatchedShot {
                        rows,
                        record_frames,
                        end,
                        queued_at_stop: frames_committed.saturating_sub(frames_done),
                        ahead_blocks: ahead,
                        effective_budget: budget,
                        fault: None,
                    })
                }
                // 5, the operator's cancel: the park, as on every shot.
                None => {
                    let _ = self.backend.stop();
                    Err(ServiceError::Cancelled {
                        frames_done,
                        frames_committed,
                        frames_expected,
                    })
                }
            },
            Err(e) => match feed.cut_short_end() {
                // 5, the station failed after the watch had ended the play:
                // the watch's end stands, and so does its teardown. What the
                // station still held is not known.
                Some(end) => {
                    let rows = captured(rows, delivered);
                    self.watched_emergency_stop()?;
                    Ok(WatchedShot {
                        rows,
                        record_frames,
                        end,
                        queued_at_stop: 0,
                        ahead_blocks: ahead,
                        effective_budget: budget,
                        fault: Some(stream_err(e).to_string()),
                    })
                }
                // 5: park, and the play's own failure is the answer.
                None => {
                    let _ = self.backend.stop();
                    Err(stream_err(e))
                }
            },
            // 5: park. The record played whole; the watch is given its budget
            // to answer the blocks it still holds, unless the operator cancels.
            Ok(_) => {
                self.pause()?;
                let Some(end) = feed.finish(cancel) else {
                    return Err(ServiceError::Cancelled {
                        frames_done: record_frames,
                        frames_committed: record_frames,
                        frames_expected: record_frames,
                    });
                };
                Ok(WatchedShot {
                    rows: captured(rows, record_frames),
                    record_frames,
                    end,
                    queued_at_stop: 0,
                    ahead_blocks: ahead,
                    effective_budget: budget,
                    fault: None,
                })
            }
        }
    }
}

/// The blocks a watched play may run ahead of its watch: the blocks the
/// station plays in the budget, at least one (see
/// [`BackendPulseFirer::fire_rows_watched`]). Before the rate is known, one.
fn watch_ahead_blocks(budget: Duration, fs_hz: Option<f64>, block: usize) -> usize {
    fs_hz
        .filter(|fs| fs.is_finite() && *fs > 0.0)
        .map(|fs| (budget.as_secs_f64() * fs / block.max(1) as f64).ceil())
        .filter(|n| n.is_finite() && *n >= 1.0)
        .map_or(1, |n| n.min(MAX_AHEAD_BLOCKS as f64) as usize)
}

/// The buffers a watched shot starts its pool with: the most it can need
/// (the blocks waiting for an answer, at most `ahead`, and one in hand), at
/// most [`MAX_WATCH_POOL_BLOCKS`]; past that a buffer is made when needed.
fn watch_pool_blocks(ahead: usize) -> usize {
    ahead.saturating_add(2).min(MAX_WATCH_POOL_BLOCKS)
}

/// What the play thread and the watch's thread share.
#[derive(Default)]
struct WatchShared {
    /// Raised to end the play: the flag the play reads at each block boundary.
    halt: AtomicBool,
    /// Blocks the watch has answered, in the order they were handed over.
    answered: AtomicUsize,
    /// The watch's own end (a stop, or a failure), once.
    end: Mutex<Option<WatchEnd>>,
    /// The watch's thread is running (it clears this however it ends).
    alive: AtomicBool,
    /// The fire has returned: the watch's thread calls the watch no more.
    closed: AtomicBool,
}

impl WatchShared {
    fn take_end(&self) -> Option<WatchEnd> {
        self.end.lock().unwrap_or_else(|e| e.into_inner()).take()
    }
}

/// One block handed to the watch: the device's interleaved frames.
struct WatchMsg {
    first: i64,
    frames: usize,
    buf: Vec<f32>,
}

/// The play thread's side of a watch. Everything here is a bounded step per
/// block: one copy of the block, one send that never waits, a clock read and a
/// few atomic loads.
struct Feed {
    tx: Option<mpsc::Sender<WatchMsg>>,
    free: mpsc::Receiver<Vec<f32>>,
    done: mpsc::Receiver<()>,
    shared: Arc<WatchShared>,
    budget: Duration,
    /// The play holds while this many blocks wait for an answer.
    ahead: usize,
    /// Blocks handed over and not yet answered: when, and their first frame.
    pending: VecDeque<(Instant, i64)>,
    /// Blocks taken off `pending` because the watch answered them.
    popped: usize,
    /// The record index of the next block's first frame.
    next_first: i64,
    /// The watch was late on a block.
    late: Option<WatchEnd>,
    /// The watch's thread was gone when a block was handed over, without an
    /// answer: the last frame of that block.
    gone: Option<i64>,
}

impl Feed {
    fn has_end(&self) -> bool {
        self.shared
            .end
            .lock()
            .unwrap_or_else(|e| e.into_inner())
            .is_some()
    }

    /// The operator's cancel, copied into the play's flag.
    fn copy_cancel(&self, cancel: Option<&AtomicBool>) {
        if cancel.is_some_and(|c| c.load(Ordering::Relaxed)) {
            self.shared.halt.store(true, Ordering::SeqCst);
        }
    }

    /// Hand a delivered block to the watch, then check how late it is.
    fn hand_over(&mut self, block: &[f32], frames: usize) {
        let first = self.next_first;
        self.next_first = first.saturating_add(frames as i64);
        // Once the play is ending nothing more is handed over: the watch has
        // answered, or the play is being cut short anyway.
        if !self.shared.halt.load(Ordering::SeqCst) {
            if let Some(tx) = self.tx.as_ref() {
                // From the pool; a new buffer only when the watch has fallen
                // further behind than the pool holds.
                let mut buf = self.free.try_recv().unwrap_or_default();
                buf.clear();
                buf.extend_from_slice(block);
                let msg = WatchMsg { first, frames, buf };
                if tx.send(msg).is_ok() {
                    self.pending.push_back((Instant::now(), first));
                } else if self.gone.is_none() {
                    self.gone = Some(self.next_first - 1);
                    self.shared.halt.store(true, Ordering::SeqCst);
                }
            }
        }
        self.check_late();
    }

    /// Hold the play while `ahead` blocks wait for an answer: until the watch
    /// answers one, the oldest has waited the budget (late), the operator
    /// cancels, or the watch's thread is gone. Returns at once when the play
    /// is ending.
    fn hold(&mut self, cancel: Option<&AtomicBool>) {
        loop {
            self.check_late();
            if self.shared.halt.load(Ordering::SeqCst) || self.pending.len() < self.ahead {
                return;
            }
            if !self.shared.alive.load(Ordering::SeqCst) {
                if self.gone.is_none() && !self.has_end() {
                    self.gone = Some(self.next_first - 1);
                }
                self.shared.halt.store(true, Ordering::SeqCst);
                return;
            }
            self.copy_cancel(cancel);
            if self.shared.halt.load(Ordering::SeqCst) {
                return;
            }
            let Some(&(handed, _)) = self.pending.front() else {
                return;
            };
            let left = self.budget.saturating_sub(handed.elapsed());
            // Woken by each answer and by the thread's end; the poll is for
            // the operator's flag, which wakes nobody.
            std::thread::park_timeout(left.min(HOLD_POLL));
        }
    }

    /// Drop the answered blocks from `pending`; end the play when the oldest
    /// still waiting has waited past the budget.
    fn check_late(&mut self) {
        let answered = self.shared.answered.load(Ordering::SeqCst);
        while self.popped < answered && self.pending.pop_front().is_some() {
            self.popped += 1;
        }
        if self.late.is_some() {
            return;
        }
        if let Some(&(handed, first)) = self.pending.front() {
            let waited = handed.elapsed();
            if waited > self.budget {
                self.late = Some(WatchEnd::Late {
                    at_frame: first,
                    waited,
                    cut_short: true,
                });
                self.shared.halt.store(true, Ordering::SeqCst);
            }
        }
    }

    /// Why the watch cut the play short, or `None` when it did not (the
    /// operator's cancel). The watch's own answer first, then lateness, then a
    /// thread gone without one.
    fn cut_short_end(&mut self) -> Option<WatchEnd> {
        self.shared
            .take_end()
            .or_else(|| self.late.take())
            .or_else(|| {
                self.gone.map(|at_frame| WatchEnd::Failed {
                    at_frame,
                    reason: "the watch's thread ended without an answer".into(),
                    cut_short: false,
                })
            })
            .map(|end| with_cut_short(end, true))
    }

    /// After a whole play: close the queue, give the watch what is left of its
    /// budget to answer what it holds, and say how it ended. A watch still
    /// busy past the budget is left to finish on its own thread. The
    /// operator's cancel ends the wait at once (`None`): the drive is already
    /// parked, so only the answer is given up.
    fn finish(mut self, cancel: Option<&AtomicBool>) -> Option<WatchEnd> {
        self.tx = None;
        loop {
            // Records the oldest block as late once it is past the budget.
            self.check_late();
            if self.has_end() || self.late.is_some() {
                break;
            }
            if cancel.is_some_and(|c| c.load(Ordering::Relaxed)) {
                return None;
            }
            let Some(&(handed, _)) = self.pending.front() else {
                break;
            };
            let left = self.budget.saturating_sub(handed.elapsed());
            // Woken by the watch's end; the poll is for the operator's flag.
            match self.done.recv_timeout(left.min(HOLD_POLL)) {
                Ok(()) | Err(mpsc::RecvTimeoutError::Disconnected) => {
                    self.check_late();
                    break;
                }
                Err(mpsc::RecvTimeoutError::Timeout) => {}
            }
        }
        let end = self
            .shared
            .take_end()
            .or_else(|| self.late.take())
            .or_else(|| {
                self.gone.map(|at_frame| WatchEnd::Failed {
                    at_frame,
                    reason: "the watch's thread ended without an answer".into(),
                    cut_short: false,
                })
            });
        Some(match end {
            Some(end) => with_cut_short(end, false),
            None => WatchEnd::Played,
        })
    }
}

impl Drop for Feed {
    /// The fire is returning: the watch is not called on its blocks again.
    fn drop(&mut self) {
        self.shared.closed.store(true, Ordering::SeqCst);
    }
}

fn with_cut_short(end: WatchEnd, cut: bool) -> WatchEnd {
    match end {
        WatchEnd::Played => WatchEnd::Played,
        WatchEnd::Stopped {
            at_frame, reason, ..
        } => WatchEnd::Stopped {
            at_frame,
            reason,
            cut_short: cut,
        },
        WatchEnd::Late {
            at_frame, waited, ..
        } => WatchEnd::Late {
            at_frame,
            waited,
            cut_short: cut,
        },
        WatchEnd::Failed {
            at_frame, reason, ..
        } => WatchEnd::Failed {
            at_frame,
            reason,
            cut_short: cut,
        },
    }
}

/// The watch's thread: de-interleave each block, ask the watch, and answer.
/// It ends on a stop, on a failure, when the play is ending, when the fire has
/// returned, or when the play closes the queue; a panic in the watch is caught
/// here and is the watch's failure. Each answer, and the thread's end, wakes
/// the play thread if it is held.
fn run_watch(
    mut watch: WatchFn,
    rx: mpsc::Receiver<WatchMsg>,
    free: mpsc::Sender<Vec<f32>>,
    done: mpsc::Sender<()>,
    shared: Arc<WatchShared>,
    play: std::thread::Thread,
    n_inputs: usize,
) {
    /// However the thread ends: no longer alive, and the play told.
    struct Ending<'a> {
        shared: &'a WatchShared,
        play: &'a std::thread::Thread,
    }
    impl Drop for Ending<'_> {
        fn drop(&mut self) {
            self.shared.alive.store(false, Ordering::SeqCst);
            if !self.shared.closed.load(Ordering::SeqCst) {
                self.play.unpark();
            }
        }
    }
    let _ending = Ending {
        shared: &shared,
        play: &play,
    };
    let mut data: Vec<f64> = Vec::new();
    while let Ok(msg) = rx.recv() {
        if shared.closed.load(Ordering::SeqCst) || shared.halt.load(Ordering::SeqCst) {
            break;
        }
        let frames = msg.frames;
        data.clear();
        data.resize(frames * n_inputs, 0.0);
        for (f, frame) in msg.buf.chunks_exact(n_inputs).take(frames).enumerate() {
            for (i, &v) in frame.iter().enumerate() {
                data[i * frames + f] = v as f64;
            }
        }
        let block = InputBlock {
            first_frame: msg.first,
            frames,
            data: &data,
        };
        let last = msg.first.saturating_add(frames as i64 - 1);
        let answer = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| (watch)(&block)));
        let end = match answer {
            Ok(WatchVerdict::Continue) => None,
            Ok(WatchVerdict::Stop(reason)) => Some(WatchEnd::Stopped {
                at_frame: last,
                reason,
                cut_short: true,
            }),
            Err(payload) => Some(WatchEnd::Failed {
                at_frame: last,
                reason: panic_text(payload.as_ref()),
                cut_short: true,
            }),
        };
        if let Some(end) = end {
            *shared.end.lock().unwrap_or_else(|e| e.into_inner()) = Some(end);
            shared.halt.store(true, Ordering::SeqCst);
            shared.answered.fetch_add(1, Ordering::SeqCst);
            break;
        }
        shared.answered.fetch_add(1, Ordering::SeqCst);
        if !shared.closed.load(Ordering::SeqCst) {
            play.unpark();
        }
        let _ = free.send(msg.buf);
    }
    let _ = done.send(());
}

fn panic_text(payload: &(dyn std::any::Any + Send)) -> String {
    let text = payload
        .downcast_ref::<&str>()
        .map(|s| (*s).to_string())
        .or_else(|| payload.downcast_ref::<String>().cloned())
        .unwrap_or_else(|| "no message".into());
    format!("the watch panicked: {text}")
}

impl<B: Backend> PulseFirer for BackendPulseFirer<B> {
    fn path(&self) -> DrivePath {
        DrivePath::HostDac
    }

    fn paces_shots(&self) -> bool {
        true
    }

    fn actual_fs_hz(&self) -> Option<f64> {
        self.actual_fs_hz
    }

    fn set_quiet_frames(&mut self, frames: usize) {
        self.quiet_frames = frames;
    }

    /// The tail, on a station that holds the drive itself: what is read late
    /// has to come out of it.
    fn delay_search_frames(&self) -> usize {
        match self.backend.held_ahead(self.block_frames) {
            0 => 0,
            _ => self.restart_tail_frames(),
        }
    }

    fn set_delay_frames(&mut self, frames: usize) {
        self.delay_frames = frames.min(self.delay_search_frames());
    }

    /// Open, configure, ADOPT the rate, consult the gate, verify bring-up, and
    /// PARK.
    ///
    /// **Nothing starts here.** The earlier shape called `start()` at arm, which
    /// bought two measured defects at once: `NiBackend::start()` prefills the
    /// output with SILENCE when the caller has queued less than one lookahead,
    /// so the arm-time start put 2048 frames of silence exactly where the first
    /// pulse's leading edge belonged (2026-08-08 baseline: the whole 624-frame
    /// record sat BEHIND it and the probe found no correlation peak at all); and
    /// the input task ran from arm with nothing draining it, so an operator who
    /// held armed for a few seconds hit a `-200279` overflow or the AO
    /// idle-starvation the baseline actually measured ("drive output accepted
    /// nothing after 0 frames"). Parked tasks cannot do either.
    fn arm(&mut self) -> Result<(), ServiceError> {
        // A run is read as it comes until its own delay has been measured.
        self.delay_frames = 0;
        self.delay_lost = None;
        // After a watched play's emergency stop, a fresh bring-up: closed
        // first (safe from any state on every backend), then opened as at the
        // first arm. A firer no watch has stopped never takes this branch.
        if self.spent.is_some() {
            self.backend.close().map_err(hal_err)?;
        }
        self.backend.open().map_err(hal_err)?;
        let requested = self
            .requested_rate_hz
            .unwrap_or_else(|| self.backend.caps().sample_rate_hz);
        let want_block = self
            .requested_block
            .unwrap_or_else(|| hertzforge_hal::default_block_frames(requested));
        let acq = hertzforge_hal::AcquisitionConfig::new(requested, want_block);
        let actual = self.backend.configure(&self.table, &acq).map_err(hal_err)?;

        // THE ADOPTION, and it happens BEFORE the gate on purpose (the arm
        // order is open -> configure -> ADOPT -> arm_gate(..., Some(fs_POST_adoption),
        // actual)). Everything
        // Hz-denominated in this crate reads back through `actual_fs_hz()`.
        if !(actual.actual_rate_hz.is_finite() && actual.actual_rate_hz > 0.0) {
            return Err(ServiceError::Fire(format!(
                "backend configured a non-usable rate ({} Hz); nothing can be denominated \
                 against it",
                actual.actual_rate_hz
            )));
        }
        self.actual_fs_hz = Some(actual.actual_rate_hz);

        // THE ARM GATE. Path B (HostDac) requests
        // `{HostSynthesized, HostBetweenRuns}`: the host plays the pulse and
        // its compensation law recomputes the drive BETWEEN shots. Note the
        // contrast with Path A (Delegated), which is `Device` adaptation -
        // there the host's level ladder is a SEQUENCER (it picks the next
        // setpoint but never recomputes the drive from the measured response),
        // and Path A deliberately downloads an UNCOMPENSATED reference so the
        // device's own compensation is not doubled. That line - "does the host
        // recompute the drive from the response" - is what separates `Device`
        // from `HostBetweenRuns`, and the two look identical from a distance.
        //
        // The factory supplies the class; it is held on the firer from
        // construction so the gate reads the SAME value the caller stated.
        //
        // WHAT THE RATE ARGUMENT IS, stated honestly: the profile side is the
        // rate this firer JUST ADOPTED, so post-adoption the two sides are the
        // same number and the rate band cannot red here. That is a
        // deliberate order and it still does work - `None` is what Random
        // shipped once, and it put every profile frequency 6.25x high on the
        // first chassis run (2026-07-30). The check that CAN red on a real
        // disagreement is the service's: it compares the operator's REQUESTED
        // `cfg.fs_hz` against this adopted rate and logs the coercion, because
        // refusing there would refuse this chassis outright (5120 requested,
        // 51 200 delivered).
        hertzforge_module_abi::arm_gate(
            &self.backend.caps(),
            self.station,
            hertzforge_module_abi::Resolution::host_iterative(),
            self.actual_fs_hz,
            actual.actual_rate_hz,
        )
        .map_err(|reason| ServiceError::Fire(format!("arm refused: {reason}")))?;

        self.block_frames = actual.block_frames.max(1);
        self.in_scratch = vec![0.0f32; self.block_frames * self.n_inputs];

        // Bring-up verification, then PARK. `arm()` is the driver-side "does
        // this configuration commit" check; `stop()` puts both tasks back down
        // and UNRESERVES them, which is the state every fire starts from.
        self.backend.arm().map_err(hal_err)?;
        self.backend.stop().map_err(hal_err)?;
        // Brought up afresh: a watched play's emergency stop no longer holds.
        self.spent = None;
        Ok(())
    }

    /// ONE pulse, on its own cold task.
    ///
    /// # The cold-task invariant
    ///
    /// **The AO write cursor and the AI read cursor are aligned by construction
    /// at every fire.** Both tasks are parked between shots, so `start()` is the
    /// single instant at which output and input begin, and the first clocked
    /// output sample is the first sample of this record. Nothing accumulates
    /// across shots: not a silence prefill in front of the pulse, not the
    /// inter-pulse wall time that used to slide the measured record away from
    /// the pulse by however long the operator took to press Fire.
    ///
    /// # The order, and why each step is where it is
    ///
    /// 1. `arm()` - commit the tasks from parked.
    /// 2. **Commit the WHOLE record** before the clock runs.
    ///    `NiBackend::start()` tops the output buffer up with SILENCE when less
    ///    than one lookahead is queued; anything it adds lands BEHIND what is
    ///    already there. Committing the record first is what makes the top-up a
    ///    tail pad instead of a head pad. A record SHORTER than the output buffer
    ///    is the normal case (an 11 ms pulse at 51.2 kHz with its compensation
    ///    shoulders is a few thousand frames) and a record LONGER than it needs no
    ///    special handling either: the device takes what it has room for and the
    ///    play loop re-offers the rest, in order.
    /// 3. `ctl.hooks`' `ready`: the shot is brought up and nothing runs; the
    ///    service waits out the time between pulses here (or withholds the shot,
    ///    and the tasks stay armed for it to park). Then `start()` - output and
    ///    input release together - and `started`: the clock is running, and the
    ///    service stamps the pulse's start there.
    /// 4. `play_block_wise` over the WHOLE record, told how many frames are
    ///    already at the device (`committed_frames`). It skips the
    ///    committed prefix on the write side and still reads back exactly the
    ///    record length, so nothing is re-sent and nothing falls out of the
    ///    response window.
    /// 5. `stop()` - park + unreserve. Its shutdown taper is a documented NO-OP
    ///    here: the record goes out with [`Self::restart_tail_frames`] zeros
    ///    behind it, so the last frame written is one of them, and the ramp
    ///    starts from 0.0 and ends at 0.0 ("Stop is ramped" is vacuous
    ///    for a transient producer, and saying so is the point).
    ///
    /// Until 2026-08-08 steps 2, 4 and 5 were a workaround for a missing input on
    /// the shared stream helper: preload only `min_lookahead_frames`, pad the
    /// record's tail by that much, play a WINDOW offset by the prefill, then read
    /// and discard the same number of input frames at the far end to rebalance the
    /// cursors. Every part of that existed because `play_block_wise` could not be
    /// told what the device already held. It now has that parameter; the
    /// workaround is gone and the shape is now the same as the SRS plant's.
    fn fire(
        &mut self,
        drive_g: &[f64],
        _commanded_db: f64,
        ctl: &mut FireControl<'_>,
    ) -> Result<Option<Vec<f64>>, ServiceError> {
        // One drive: the shared shot with a frame one sample wide, keeping the
        // first Control slot. Every input slot is read either way; the values kept
        // are the ones the single-output path has always kept.
        //
        // The record goes out with a tail of zeros one output buffer plus one
        // block long (see `restart_tail_frames`); the shot reads it back and
        // drops it, so the caller never sees the tail.
        let control_slot = self.control_slot;
        let tail = self.restart_tail_frames();
        self.last_rows = None;
        let shot = self.shoot(drive_g, 1, tail, self.delay_frames, ctl)?;
        let control = shot.rows[control_slot].clone();
        self.last_rows = Some(shot);
        Ok(Some(control))
    }

    fn take_rows(&mut self) -> Option<PulseRows> {
        self.last_rows.take()
    }

    fn take_warnings(&mut self) -> Vec<String> {
        self.backend.take_warnings()
    }

    fn take_input_overload(&mut self) -> Option<InputOverload> {
        self.overload.take()
    }

    fn stop(&mut self) -> Result<(), ServiceError> {
        self.backend.stop().map_err(hal_err)
    }

    fn emergency_stop(&mut self) -> Result<(), ServiceError> {
        self.backend.emergency_stop().map_err(hal_err)
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_channel_table::{Channel, Units};
    use hertzforge_hal::{
        AcquisitionConfig, BackendStatus, Caps, ClockDomain, ConfiguredActual, InputRead,
        LoopOwner, OutputBufferContract, UnderrunPolicy,
    };
    use hertzforge_module_abi::StationClass;
    use std::cell::Cell;

    type BeforeUp = Box<dyn FnOnce() + Send>;

    thread_local! {
        /// Run on the next watched play's watch thread before it says it is
        /// running: the thread a busy host has not given a core yet.
        pub(super) static BEFORE_WATCH_UP: Cell<Option<BeforeUp>> = const { Cell::new(None) };
    }

    const FS: f64 = 8192.0;
    const BLOCK: usize = 128;

    /// Each call and whether the watch's thread was running at it.
    type Calls = Arc<Mutex<Vec<(&'static str, bool)>>>;

    /// A station that comes up at once, takes every write and reads silence.
    /// It keeps each call that arms, starts or stops it, and whether the
    /// watch's thread was running at that call.
    struct Silent {
        watch_up: Arc<AtomicBool>,
        calls: Calls,
    }

    impl Silent {
        fn call(&self, name: &'static str) -> Result<(), HalError> {
            let up = self.watch_up.load(Ordering::SeqCst);
            self.calls.lock().unwrap().push((name, up));
            Ok(())
        }
    }

    impl Backend for Silent {
        fn caps(&self) -> Caps {
            Caps {
                loop_owner: LoopOwner::HostClosesLoop,
                native_modes: vec![],
                clock: ClockDomain::Shared,
                max_input_channels: 1,
                max_output_channels: 1,
                abort_latency_bound: None,
                output_buffer: Some(OutputBufferContract {
                    min_lookahead_frames: 4096,
                    underrun_policy: UnderrunPolicy::RampDownThenAbort,
                }),
                sample_rate_hz: FS,
                delegated_response_observable: false,
                clock_groups: vec![],
            }
        }
        fn open(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn close(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn configure(
            &mut self,
            _table: &ChannelTable,
            acq: &AcquisitionConfig,
        ) -> Result<ConfiguredActual, HalError> {
            Ok(ConfiguredActual {
                actual_rate_hz: acq.requested_rate_hz,
                block_frames: acq.block_frames,
                group_delay_frames: None,
            })
        }
        fn arm(&mut self) -> Result<(), HalError> {
            self.call("arm")
        }
        fn start(&mut self) -> Result<(), HalError> {
            self.call("start")
        }
        fn stop(&mut self) -> Result<(), HalError> {
            self.call("stop")
        }
        fn emergency_stop(&mut self) -> Result<(), HalError> {
            self.call("emergency_stop")
        }
        fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
            out.fill(0.0);
            Ok(InputRead::Frames(out.len()))
        }
        fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
            Ok(drive.len())
        }
        fn poll_status(&mut self) -> BackendStatus {
            BackendStatus::default()
        }
    }

    /// A one-drive, one-input firer on [`Silent`], armed, its calls cleared.
    fn armed(watch_up: &Arc<AtomicBool>) -> (BackendPulseFirer<Silent>, Calls) {
        let mut table = ChannelTable::new();
        let mut input = Channel::new(0);
        input.role = ChannelRole::Control;
        let mut drive = Channel::new(1);
        drive.role = ChannelRole::Drive;
        drive.units = Units::VoltageV;
        table.channels.extend([input, drive]);
        let calls = Calls::default();
        let station = Silent {
            watch_up: Arc::clone(watch_up),
            calls: Arc::clone(&calls),
        };
        let mut f = BackendPulseFirer::new(station, table, StationClass::HertzforgeSim)
            .unwrap()
            .with_quiet_frames(BLOCK);
        f.arm().unwrap();
        assert_eq!(f.block_frames(), BLOCK);
        calls.lock().unwrap().clear();
        (f, calls)
    }

    /// The watch's thread gets its first core half as long again after the
    /// spawn as the whole budget. Nothing is armed until it has, and the play
    /// is then whole.
    #[test]
    fn mimo_twr_a_watched_play_arms_nothing_until_its_watch_is_running() {
        let budget = Duration::from_millis(400);
        let up = Arc::new(AtomicBool::new(false));
        let (mut f, calls) = armed(&up);
        let theirs = Arc::clone(&up);
        BEFORE_WATCH_UP.set(Some(Box::new(move || {
            std::thread::sleep(budget * 3 / 2);
            theirs.store(true, Ordering::SeqCst);
        })));
        let watch = InputWatch::new(0, |_| WatchVerdict::Continue).with_budget(budget);
        // More blocks than the play may run ahead of its watch.
        let shot = f
            .fire_rows_watched(&vec![0.0; 64 * BLOCK], 1, &mut FireControl::none(), watch)
            .unwrap();
        assert_eq!(shot.effective_budget, budget);
        assert!(shot.ahead_blocks < 64, "{}", shot.ahead_blocks);
        assert_eq!(shot.end, WatchEnd::Played);
        assert_eq!(
            *calls.lock().unwrap(),
            [("arm", true), ("start", true), ("stop", true)],
            "each call, and whether the watch was running at it"
        );
    }

    /// A watch whose thread never runs: the play is refused by name, the
    /// station is not touched, and the callback is never called, not even when
    /// the thread runs at last.
    #[test]
    fn mimo_twr_a_play_whose_watch_never_starts_is_refused_with_nothing_armed() {
        let up = Arc::new(AtomicBool::new(false));
        let (mut f, calls) = armed(&up);
        let (release, held) = mpsc::channel::<()>();
        BEFORE_WATCH_UP.set(Some(Box::new(move || {
            let _ = held.recv();
        })));
        // The callback owns `gone_tx`, so `gone_rx` ends when the thread does.
        let (gone_tx, gone_rx) = mpsc::channel::<()>();
        let watch = InputWatch::new(0, move |_| {
            let _ = gone_tx.send(());
            WatchVerdict::Continue
        });
        let e = f
            .fire_rows_watched(&vec![0.0; 64 * BLOCK], 1, &mut FireControl::none(), watch)
            .map(|shot| shot.end)
            .unwrap_err()
            .to_string();
        assert!(e.contains("watch did not start within 5 s"), "{e}");
        assert!(calls.lock().unwrap().is_empty(), "{calls:?}");
        release.send(()).unwrap();
        assert_eq!(
            gone_rx.recv_timeout(Duration::from_secs(20)),
            Err(mpsc::RecvTimeoutError::Disconnected),
            "the watch was called for a play that was refused"
        );
    }
}
