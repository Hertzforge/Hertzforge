//! The output ring and the thread that keeps it safe.
//!
//! The library replays the output's host buffer CIRCULARLY for as long as the
//! scan runs: when the host stops writing, the card does not stop, it plays
//! whatever the buffer held one lap ago. On a shaker that is old drive at full
//! level with nothing closing the loop. Two things stand between that and the
//! table:
//!
//! 1. **Every slot the driver has taken is zeroed** before it can come round
//!    again, and the host may only write into zeroed slots. So past the last
//!    frame written (the frontier) the buffer holds silence, for at least
//!    [`zero_run_frames`] frames, never old drive.
//! 2. **A service thread** polls the output every [`SERVICE_POLL`]. When the
//!    driver has taken everything written (an underrun) or the writer has gone
//!    silent for [`writer_silence_limit`], it stops the output scan, puts 0 V
//!    on the output and records why. The next write or read returns that
//!    reason as an error.
//!
//! The ring is sized so the silence after the frontier outlasts the thread's
//! worst detection time, with margin (`zero_run_outlasts_detection` proves the
//! bound for every rate and block size the backend accepts).
//!
//! Positions are absolute sample counts since the scan started: `write` (the
//! frontier), `device` (samples the driver has taken, its status count) and
//! `zeroed` (every slot below it that was taken has been zeroed). The slot of
//! absolute index `a` is `a % capacity`.
//!
//! A stopped card holds its last sample until 0 V may be written, so an output the
//! driver keeps running is not stopped for a writer that stalls: behind the last
//! frame written the buffer always holds a [`FADE_MS`] fade from it to silence,
//! which the next write replaces. When no write comes, the driver plays the fade
//! and then zeros, with nothing left for the host to do in time. An output that is
//! not kept is cut to 0 V without a taper. Either is the last line, after the
//! engine's own underrun policy has failed to act.

use crate::driver::{DtDriver, OutputFrontier, ScanBuffer};
use crate::emulator::DAC_DELAY_FRAMES;
use crate::error::DtError;
use hertzforge_hal::raised_cosine;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

/// How often the service thread looks at the output.
pub const SERVICE_POLL: Duration = Duration::from_millis(2);
/// The fade kept behind the last frame written, milliseconds.
pub const FADE_MS: f64 = 25.0;
/// How far past the driver's position a fade may be put, seconds: the transfers it
/// may take while the fade is written.
pub const FADE_MARGIN_S: f64 = 0.025;
/// How late a poll may come (scheduling, a slow status call) in the sizing.
pub const SERVICE_LAG_ALLOWANCE: Duration = Duration::from_millis(50);
/// How long stopping the output scan may take in the sizing (a USB command).
pub const STOP_ALLOWANCE: Duration = Duration::from_millis(100);
/// The factor the silence run must beat detection by.
pub const ZERO_RUN_MARGIN: f64 = 2.0;
/// Seconds of silence the ring holds past the queue, beyond the driver's lead.
pub const ZERO_RUN_S: f64 = 0.5;
/// The shortest queue kept ahead of the driver, seconds. The driver takes whole
/// transfers (20 ms at 25.6 kHz), and a control loop writes nothing while it
/// works out an identification burst: with 40 ms queued a real module ran dry
/// there. An abort replaces the queue, so this adds nothing to its latency.
pub const MIN_QUEUE_S: f64 = 0.1;

/// How long the writer may go without delivering a frame before the service
/// thread stops the output: 200 ms, or three blocks if those are longer.
pub fn writer_silence_limit(block_frames: usize, rate_hz: f64) -> Duration {
    let blocks = 3.0 * block_frames as f64 / rate_hz.max(1.0);
    Duration::from_secs_f64(blocks.max(0.2))
}

/// The drive the caller must keep queued, frames: its lookahead blocks, but
/// never less than [`MIN_QUEUE_S`].
pub fn lookahead_frames(lookahead_blocks: usize, block_frames: usize, rate_hz: f64) -> usize {
    (lookahead_blocks * block_frames).max((MIN_QUEUE_S * rate_hz).ceil() as usize)
}

/// Frames the writer may queue ahead of the driver: the lookahead plus a block.
pub fn queue_limit_frames(lookahead: usize, block_frames: usize) -> usize {
    lookahead + block_frames
}

/// The ring's capacity, frames.
pub fn capacity_frames(lead: usize, queue_limit: usize, rate_hz: f64) -> usize {
    lead + queue_limit + (ZERO_RUN_S * rate_hz).ceil() as usize
}

/// The silence the ring guarantees past the frontier, frames, at its worst:
/// the capacity less the queue, the fade behind it and what the driver can take
/// between two zeroing passes.
pub fn zero_run_frames(capacity: usize, queue_limit: usize, rate_hz: f64) -> usize {
    let lag = ((SERVICE_POLL + SERVICE_LAG_ALLOWANCE).as_secs_f64() * rate_hz).ceil() as usize;
    let fade = (FADE_MS / 1000.0 * rate_hz).ceil() as usize + 1;
    capacity.saturating_sub(queue_limit + lag + fade)
}

/// The output ring. Lock order everywhere: the ring, then the driver.
pub(crate) struct OutputRing {
    pub buf: ScanBuffer,
    cap: u64,
    lead: u64,
    /// The scan already runs, playing zeros, when a run starts on it.
    kept: bool,
    /// A kept output is at 0 V: its scan has nothing but zeros to play, or has been
    /// stopped and 0 V written.
    at_zero: bool,
    /// The fade behind the last frame written, as fractions of it. Empty unless kept.
    fade: Vec<f64>,
    fade_margin: u64,
    rate_hz: f64,
    /// Frames the driver held under its stated lead as the run's first one played.
    short: u64,
    /// The run's drive ended at zero and the driver has taken the last of it: the kept
    /// scan plays silence until the run is stopped.
    over: bool,
    /// The writer stalled and the fade is playing.
    pub fading: bool,
    /// The fade has played: the scan runs on, playing zeros.
    pub faded: bool,
    /// The scan's sample at which this run's slot 0 plays (0 for a scan of its own).
    base: u64,
    /// Drive written before the start, held off a buffer that is already playing.
    staged: Vec<f64>,
    limit: u64,
    pub write: u64,
    pub device: u64,
    pub zeroed: u64,
    /// The output scan runs.
    pub started: bool,
    /// A stop's taper is draining: the end of the drive is expected.
    pub closing: bool,
    /// Why the service thread stopped the output, once it has.
    pub tripped: Option<DtError>,
    /// A stop of the output scan failed: the buffer is all zeros and is
    /// kept, and the service thread retries the stop.
    pub stop_pending: bool,
    pub last_write: Instant,
    silence: Duration,
    ceiling_v: f64,
    /// Samples clipped at the ceiling since the last report.
    pub clipped: u64,
    /// The last frame written, as written (after the clip).
    pub last_frame: f32,
    /// The write position and the closing flag, for the driver.
    pub frontier: Arc<OutputFrontier>,
}

impl OutputRing {
    pub fn new(
        lead: usize,
        queue_limit: usize,
        rate_hz: f64,
        silence: Duration,
        ceiling_v: f64,
    ) -> Self {
        let cap = capacity_frames(lead, queue_limit, rate_hz);
        OutputRing {
            buf: ScanBuffer::zeros(cap),
            cap: cap as u64,
            lead: lead as u64,
            kept: false,
            at_zero: false,
            fade: Vec::new(),
            fade_margin: (FADE_MARGIN_S * rate_hz).ceil() as u64,
            rate_hz,
            short: 0,
            over: false,
            fading: false,
            faded: false,
            base: 0,
            staged: Vec::new(),
            limit: queue_limit as u64,
            write: 0,
            device: 0,
            zeroed: 0,
            started: false,
            closing: false,
            tripped: None,
            stop_pending: false,
            last_write: Instant::now(),
            silence,
            ceiling_v,
            clipped: 0,
            last_frame: 0.0,
            frontier: Arc::new(OutputFrontier::default()),
        }
    }

    /// A run on `buf`, which a scan is already playing. Every slot in it is zero.
    pub fn on_kept(mut self, buf: ScanBuffer) -> Self {
        debug_assert_eq!(buf.len() as u64, self.cap);
        self.buf = buf;
        self.kept = true;
        self.at_zero = true;
        self.fade = raised_cosine(1.0, FADE_MS, self.rate_hz)
            .into_iter()
            .map(f64::from)
            .collect();
        self
    }

    /// Frames of the run the driver has taken once its first frame plays: its lead.
    pub fn taken_at_start(&self) -> u64 {
        self.lead
    }

    /// Start this run on the scan already playing zeros: its first frame goes
    /// `margin` frames past sample `ahead` of the scan, the furthest the driver
    /// can have taken by now. Returns how many frames after now it reaches the
    /// pin, by the driver's stated lead.
    pub fn begin_on_kept(
        &mut self,
        drv: &mut dyn DtDriver,
        ahead: u64,
        margin: u64,
    ) -> Result<u64, DtError> {
        let died = |e: Option<DtError>| {
            e.unwrap_or_else(|| {
                DtError::Underrun("the output scan stopped on its own between runs".into())
            })
        };
        let st = drv.output_status()?;
        if !st.running || st.error.is_some() {
            return Err(died(st.error));
        }
        // Behind the driver only if its two scans slipped against each other:
        // the run then starts later, and its measured offset says so.
        let from = ahead.max(st.total_samples);
        self.base = from + margin;
        self.at_zero = false;
        for (a, v) in std::mem::take(&mut self.staged).into_iter().enumerate() {
            self.buf.set(self.slot(a as u64), v);
        }
        self.lay_fade();
        let st = drv.output_status()?;
        if !st.running || st.error.is_some() {
            return Err(died(st.error));
        }
        if st.total_samples > self.base {
            return Err(DtError::Underrun(
                "the driver passed the run's first frame while it was written".into(),
            ));
        }
        self.started = true;
        let plays_in = from - ahead + margin + self.lead;
        // The writer is waited for from when its first frame plays.
        self.last_write = Instant::now() + Duration::from_secs_f64(plays_in as f64 / self.rate_hz);
        Ok(plays_in)
    }

    /// How many frames after input frame `now` this run's first frame is heard, on a scan
    /// whose frame zero was heard at input frame `offset`.
    pub fn heard_in(&mut self, offset: i64, now: u64) -> u64 {
        let frames = (self.base as i64 + offset - now as i64).max(0) as u64;
        self.last_write = Instant::now() + Duration::from_secs_f64(frames as f64 / self.rate_hz);
        frames
    }

    /// The run's first frame is playing. The queue is kept to the stated lead, so a driver that
    /// holds less leaves the writer room from the first block on.
    pub fn first_frame_plays(&mut self, drv: &mut dyn DtDriver) -> Result<(), DtError> {
        self.refresh(drv)?;
        self.short = self.lead.saturating_sub(self.device);
        self.last_write = Instant::now();
        Ok(())
    }

    /// End the run and leave the scan playing zeros. Only for a run whose drive
    /// has all been played.
    pub fn rest(&mut self) {
        for a in 0..self.cap {
            self.buf.set(a as usize, 0.0);
        }
        self.started = false;
        self.at_zero = true;
    }

    /// The buffer index of the run's slot `a`.
    fn slot(&self, a: u64) -> usize {
        ((a + self.base) % self.cap) as usize
    }

    #[cfg(test)]
    pub fn capacity(&self) -> usize {
        self.cap as usize
    }

    /// Learn the driver's position, zero what it has taken, and report a scan
    /// that stopped on its own.
    pub fn refresh(&mut self, drv: &mut dyn DtDriver) -> Result<(), DtError> {
        if !self.started {
            return Ok(());
        }
        let st = drv.output_status()?;
        if let Some(e) = st.error {
            return Err(e);
        }
        self.device = self.device.max(st.total_samples.saturating_sub(self.base));
        self.zero_consumed();
        if !st.running {
            return Err(DtError::Underrun(
                "the output scan stopped on its own while it was supposed to run".into(),
            ));
        }
        Ok(())
    }

    /// Zero every slot the driver has taken since the last pass.
    pub fn zero_consumed(&mut self) {
        let upto = self.device;
        if upto <= self.zeroed {
            return;
        }
        let from = self.zeroed.max(upto.saturating_sub(self.cap));
        for a in from..upto {
            self.buf.set(self.slot(a), 0.0);
        }
        self.zeroed = upto;
    }

    /// Frames the writer may add now. None once the driver has reached the
    /// write position: a slot it has passed is never written, and that state
    /// is an underrun for [`OutputRing::verdict`] to report.
    pub fn free(&self) -> usize {
        if self.tripped.is_some() || (self.closing && !self.started) {
            return 0;
        }
        if self.started && self.device >= self.write {
            return 0;
        }
        let by_zero = (self.zeroed + self.cap).saturating_sub(self.write + self.fade.len() as u64);
        let by_queue = ((self.device + self.short).max(self.taken_at_start()) + self.limit)
            .saturating_sub(self.write);
        by_zero.min(by_queue) as usize
    }

    /// Write as much of `frames` as fits; the count taken. Samples past the
    /// drive ceiling are clipped to it and counted.
    pub fn write(&mut self, frames: &[f32]) -> usize {
        let n = frames.len().min(self.free());
        let c = self.ceiling_v;
        let mut last = self.last_frame;
        for (k, &v) in frames[..n].iter().enumerate() {
            let mut x = f64::from(v);
            if !x.is_finite() {
                x = 0.0;
                self.clipped += 1;
            } else if x.abs() > c {
                x = x.clamp(-c, c);
                self.clipped += 1;
            }
            if self.kept && !self.started {
                self.staged.push(x);
            } else {
                self.buf.set(self.slot(self.write + k as u64), x);
            }
            last = x as f32;
        }
        if n > 0 {
            self.write += n as u64;
            // What was written, after the clip: a taper starts from what
            // the pin plays.
            self.last_frame = last;
            self.last_write = Instant::now();
            if self.started {
                self.lay_fade();
            }
            self.frontier.publish(self.write);
        }
        n
    }

    /// Put the fade behind the last frame written, over the one before it.
    fn lay_fade(&self) {
        for (k, w) in self.fade.iter().enumerate() {
            self.buf.set(
                self.slot(self.write + k as u64),
                f64::from(self.last_frame) * w,
            );
        }
    }

    /// Make the fade behind the last frame written part of the drive: nothing more is
    /// coming. False when this output has none.
    pub fn end_on_fade(&mut self) -> bool {
        if self.fade.is_empty() {
            return false;
        }
        self.write += self.fade.len() as u64;
        self.last_frame = 0.0;
        self.frontier.publish(self.write);
        true
    }

    /// The writer stalled: a kept output fades to zero and its scan runs on, any other
    /// is stopped. A queue longer than the margin is not played out first.
    fn run_out(&mut self, drv: &mut dyn DtDriver, why: DtError) {
        if self.fade.is_empty() {
            self.trip(drv, why);
            return;
        }
        // The fade is there either way: this only brings the end forward.
        let _ = drv.mute_output(true);
        let at = self.device + self.fade_margin;
        if at < self.write {
            let from = f64::from(self.value_at(at - 1));
            let ramp: Vec<f32> = self.fade.iter().map(|w| (from * w) as f32).collect();
            self.splice(at, &ramp);
        } else {
            self.end_on_fade();
        }
        self.tripped = Some(why);
        self.fading = true;
    }

    /// Follow a fade out; once it has reached the pin the scan is at rest on zeros.
    pub fn follow_fade(&mut self, drv: &mut dyn DtDriver) {
        if !self.fading {
            return;
        }
        if self.refresh(drv).is_err() {
            self.fading = false;
            let _ = self.stop_at_zero(drv);
        } else if self.device >= self.played_out() {
            self.rest();
            self.fading = false;
            self.faded = true;
        }
    }

    /// The driver's position once the last frame written has reached the pin.
    pub fn played_out(&self) -> u64 {
        // A scan left running is not cut at 0 V: what the converter still delays has
        // to come out as well.
        let delay = if self.kept {
            2 * DAC_DELAY_FRAMES as u64
        } else {
            0
        };
        self.write + self.lead + delay
    }

    /// Look at the output and end it if it must end; why, if so.
    pub fn check(&mut self, drv: &mut dyn DtDriver) -> Option<DtError> {
        if let Err(e) = self.refresh(drv) {
            self.trip(drv, e.clone());
            return Some(e);
        }
        if self.kept && self.started && self.last_frame == 0.0 {
            // Over rather than late: a test that plays a record writes the last of it and
            // then only reads, until the response is in.
            self.over |= self.device >= self.write;
            return None;
        }
        let why = self.verdict()?;
        self.run_out(drv, why.clone());
        Some(why)
    }

    /// Why drive written now would be heard later than the run counts it, if it would.
    pub fn too_late(&self) -> Option<DtError> {
        self.over.then(|| {
            DtError::Underrun(format!(
                "output underrun: the drive had ended at zero and the driver was past its {} \
                 frames when more was written",
                self.write
            ))
        })
    }

    /// A stop's taper is draining: the end of the drive is expected, here
    /// and at the driver.
    pub fn set_closing(&mut self) {
        self.closing = true;
        self.frontier.set_closing();
    }

    /// The sample in absolute slot `at` (one still in the ring).
    pub fn value_at(&self, at: u64) -> f32 {
        self.buf.get(self.slot(at)) as f32
    }

    /// Replace everything queued from absolute slot `at` on: `ramp` goes at
    /// `at`, the rest of the old queue becomes silence, and the write
    /// position moves to the ramp's end. `at` must be at or past the
    /// driver's position; slots it has taken are never touched.
    pub fn splice(&mut self, at: u64, ramp: &[f32]) {
        let at = at.max(self.device);
        let end = at + ramp.len() as u64;
        let old = self.write + self.fade.len() as u64;
        for (k, &v) in ramp.iter().enumerate() {
            self.buf.set(self.slot(at + k as u64), f64::from(v));
        }
        for a in end..old {
            self.buf.set(self.slot(a), 0.0);
        }
        self.write = end;
        self.frontier.publish(self.write);
        self.last_frame = ramp.last().copied().unwrap_or(0.0);
        self.last_write = Instant::now();
    }

    /// Why the output must be stopped now, if it must.
    pub fn verdict(&self) -> Option<DtError> {
        if !self.started || self.closing || self.tripped.is_some() {
            return None;
        }
        let ends = if self.fade.is_empty() {
            "was stopped and set to 0 V"
        } else {
            "fades out to 0 V"
        };
        if self.device >= self.write {
            return Some(DtError::Underrun(format!(
                "output underrun: the driver took every drive frame written ({}); the output \
                 {ends}",
                self.write
            )));
        }
        let quiet = self.last_write.elapsed();
        if quiet > self.silence {
            return Some(DtError::Underrun(format!(
                "the drive writer went silent for {} ms (limit {} ms); the output {ends}",
                quiet.as_millis(),
                self.silence.as_millis()
            )));
        }
        None
    }

    /// Zero every slot, then stop the output scan and put 0 V on the output,
    /// unless it is there already.
    ///
    /// Zeroing first means a scan that will not stop plays silence once the
    /// drive already in the library's transfers has played, never old drive
    /// coming round the ring. When the stop fails the ring stays started with
    /// [`OutputRing::stop_pending`] set, so the buffer is kept and the service
    /// thread retries.
    pub fn stop_at_zero(&mut self, drv: &mut dyn DtDriver) -> Result<(), DtError> {
        for a in 0..self.cap {
            self.buf.set(a as usize, 0.0);
        }
        if let Err(e) = drv.stop_output_scan() {
            self.stop_pending = true;
            return Err(e);
        }
        self.stop_pending = false;
        self.started = false;
        if self.at_zero {
            return Ok(());
        }
        drv.zero_stopped_output()?;
        self.at_zero = self.kept;
        Ok(())
    }

    /// Stop the output at 0 V (see [`OutputRing::stop_at_zero`]) and record
    /// `why`. Nothing more is written once tripped.
    pub fn trip(&mut self, drv: &mut dyn DtDriver, why: DtError) {
        self.tripped = Some(why);
        let _ = self.stop_at_zero(drv);
    }
}

/// The driver and the ring, shared by the loop thread and the service thread.
pub(crate) struct Shared {
    pub driver: Mutex<Box<dyn DtDriver>>,
    pub ring: Mutex<Option<OutputRing>>,
}

impl Shared {
    pub fn new(driver: Box<dyn DtDriver>) -> Self {
        Shared {
            driver: Mutex::new(driver),
            ring: Mutex::new(None),
        }
    }

    /// The driver. A panic elsewhere never makes the module unreachable.
    pub fn driver(&self) -> MutexGuard<'_, Box<dyn DtDriver>> {
        self.driver.lock().unwrap_or_else(|p| p.into_inner())
    }

    pub fn ring(&self) -> MutexGuard<'_, Option<OutputRing>> {
        self.ring.lock().unwrap_or_else(|p| p.into_inner())
    }
}

/// One look at the output: refresh, zero, and stop it if it must stop.
pub(crate) fn service_once(shared: &Shared) {
    let mut ring = shared.ring();
    let Some(r) = ring.as_mut() else {
        return;
    };
    if r.stop_pending {
        let mut drv = shared.driver();
        let _ = r.stop_at_zero(drv.as_mut());
        return;
    }
    if r.fading {
        let mut drv = shared.driver();
        r.follow_fade(drv.as_mut());
        return;
    }
    if !r.started || r.tripped.is_some() {
        return;
    }
    let mut drv = shared.driver();
    if r.closing {
        let _ = r.refresh(drv.as_mut());
    } else {
        r.check(drv.as_mut());
    }
}

fn panic_text(p: &(dyn std::any::Any + Send)) -> String {
    p.downcast_ref::<&str>()
        .map(|s| s.to_string())
        .or_else(|| p.downcast_ref::<String>().cloned())
        .unwrap_or_else(|| "no message".into())
}

/// A pass of the service panicked: whatever state the ring is in, nothing
/// watches the output any more, so it is stopped at 0 V.
fn trip_on_panic(shared: &Shared, what: String) {
    let _ = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
        let mut ring = shared.ring();
        let Some(r) = ring.as_mut() else {
            return;
        };
        if r.tripped.is_some() {
            return;
        }
        let mut drv = shared.driver();
        r.trip(
            drv.as_mut(),
            DtError::Underrun(format!(
                "the output service thread panicked ({what}); the output was stopped and set \
                 to 0 V"
            )),
        );
    }));
}

/// The service thread: [`service_once`] every [`SERVICE_POLL`] until told to
/// stop. A panic inside a pass trips the output (zeroed, stopped, 0 V) and is
/// recorded as the reason, so the run sees it; the thread goes on to retry a
/// stop that failed.
pub(crate) struct Service {
    stop: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

#[cfg(test)]
thread_local! {
    /// Tests only: the next spawn on this thread fails.
    pub(crate) static FAIL_NEXT_SPAWN: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

impl Service {
    pub fn spawn(shared: Arc<Shared>) -> std::io::Result<Self> {
        #[cfg(test)]
        if FAIL_NEXT_SPAWN.with(|f| f.replace(false)) {
            return Err(std::io::Error::other("injected spawn failure"));
        }
        let stop = Arc::new(AtomicBool::new(false));
        let flag = Arc::clone(&stop);
        let handle = std::thread::Builder::new()
            .name("dt9837-output-service".into())
            .spawn(move || {
                // Refused, the reading thread is too, and says so.
                let _ = crate::control_thread::raise();
                while !flag.load(Ordering::Acquire) {
                    std::thread::sleep(SERVICE_POLL);
                    let pass = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| {
                        service_once(&shared)
                    }));
                    if let Err(p) = pass {
                        trip_on_panic(&shared, panic_text(p.as_ref()));
                    }
                }
            })?;
        Ok(Service {
            stop,
            handle: Some(handle),
        })
    }

    pub fn shutdown(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
    }
}

impl Drop for Service {
    fn drop(&mut self) {
        self.shutdown();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::emulator::{Emulator, EmulatorParams, EmulatorProbe};

    const RATE: f64 = 10_000.0;

    fn emu(lead: usize) -> (Box<dyn DtDriver>, EmulatorProbe, f64) {
        let mut e = Emulator::new(EmulatorParams {
            speed: 0.0,
            output_lead_frames: Some(lead),
            ..EmulatorParams::default()
        });
        let p = e.probe();
        let id = e.list_devices().unwrap()[0].id.clone();
        e.open(&id).unwrap();
        let rate = e.probe_rates(RATE, true).unwrap().1.unwrap();
        (Box::new(e), p, rate)
    }

    fn start(ring: &mut OutputRing, drv: &mut dyn DtDriver, rate: f64) {
        drv.start_output_scan(rate, &ring.buf).unwrap();
        ring.started = true;
        ring.refresh(drv).unwrap();
    }

    #[test]
    fn zero_run_outlasts_detection_at_every_rate_and_block_the_backend_accepts() {
        let detect = (SERVICE_POLL + SERVICE_LAG_ALLOWANCE + STOP_ALLOWANCE).as_secs_f64();
        for rate in [10_000.0, 12_800.0, 25_600.0, 51_200.0, 52_734.0] {
            for block in [64, 256, 1024, 4096] {
                for blocks in [1, 2, 8] {
                    let lead = crate::emulator::uldaq_output_lead_frames(rate);
                    let la = lookahead_frames(blocks, block, rate);
                    let limit = queue_limit_frames(la, block);
                    let cap = capacity_frames(lead, limit, rate);
                    let run = zero_run_frames(cap, limit, rate) as f64;
                    assert!(
                        run >= rate * detect * ZERO_RUN_MARGIN,
                        "rate {rate} block {block}x{blocks}: {run} frames of silence against \
                         {} to detect",
                        rate * detect
                    );
                }
            }
        }
    }

    #[test]
    fn a_stalled_writer_hears_silence_past_the_frontier_never_old_drive() {
        let (mut drv, probe, rate) = emu(16);
        let mut ring = OutputRing::new(16, 64, rate, Duration::from_secs(60), 10.0);
        let cap = ring.capacity() as u64;
        // Prefill and run several laps of constant 1 V drive, the writer keeping
        // the queue topped up, so every slot has held drive at least once.
        ring.write(&vec![1.0; 80]);
        start(&mut ring, drv.as_mut(), rate);
        while ring.write < 3 * cap {
            probe.advance(32.0 / rate);
            ring.refresh(drv.as_mut()).unwrap();
            let n = ring.free();
            ring.write(&vec![1.0; n]);
        }
        let frontier = ring.write;
        // The writer stalls; nothing refreshes the ring any more. The driver
        // keeps taking.
        probe.advance((cap as f64 + 200.0) / rate);
        let dac = probe.dac_history();
        let silent = zero_run_frames(cap as usize, 64, rate) as u64;
        let tail = &dac[frontier as usize..(frontier + silent) as usize];
        assert!(dac[frontier as usize - 1] == 1.0);
        assert!(
            tail.iter().all(|v| *v == 0.0),
            "old drive came round again {} frames past the frontier",
            tail.iter().position(|v| *v != 0.0).unwrap_or(0)
        );
    }

    fn running_service(
        lead: usize,
        limit: usize,
        silence: Duration,
    ) -> (Arc<Shared>, EmulatorProbe, f64, Service) {
        let (drv, probe, rate) = emu(lead);
        let shared = Arc::new(Shared::new(drv));
        {
            let mut ring = OutputRing::new(lead, limit, rate, silence, 10.0);
            ring.write(&vec![0.5; lead + limit]);
            let mut d = shared.driver();
            start(&mut ring, d.as_mut(), rate);
            *shared.ring() = Some(ring);
        }
        let svc = Service::spawn(Arc::clone(&shared)).unwrap();
        (shared, probe, rate, svc)
    }

    fn wait_tripped(shared: &Shared) -> Option<DtError> {
        let t0 = Instant::now();
        while t0.elapsed() < Duration::from_secs(2) {
            if let Some(e) = shared.ring().as_ref().and_then(|r| r.tripped.clone()) {
                return Some(e);
            }
            std::thread::sleep(Duration::from_millis(1));
        }
        None
    }

    #[test]
    fn the_service_thread_stops_the_output_and_writes_zero_on_underrun() {
        let (shared, probe, rate, mut svc) = running_service(16, 64, Duration::from_secs(60));
        assert_eq!(probe.pin_v(), 0.0);
        // Let the device take past everything written.
        probe.advance(200.0 / rate);
        let why = wait_tripped(&shared).expect("the service never tripped");
        svc.shutdown();
        assert!(why.to_string().contains("underrun"), "{why}");
        assert!(!probe.output_running(), "the output scan still runs");
        assert_eq!(probe.pin_v(), 0.0, "the output was not set to 0 V");
    }

    #[test]
    fn the_service_thread_stops_the_output_and_writes_zero_on_a_silent_writer() {
        // A queue far longer than the silence limit: only the silence check
        // can fire.
        let (shared, probe, rate, mut svc) =
            running_service(16, 100_000, Duration::from_millis(50));
        probe.advance(100.0 / rate);
        let why = wait_tripped(&shared).expect("the service never tripped");
        svc.shutdown();
        assert!(why.to_string().contains("silent"), "{why}");
        assert!(probe.dac_history().contains(&0.5), "the drive never played");
        assert!(!probe.output_running());
        assert_eq!(probe.pin_v(), 0.0);
    }

    /// A trip whose stop fails zeroes the whole buffer first, so the scan
    /// that keeps running plays silence and never old drive coming round,
    /// and the service retries the stop until it goes through.
    #[test]
    fn a_trip_whose_stop_fails_plays_zeros_and_the_stop_is_retried() {
        let lead = 8;
        let (shared, probe, rate, mut svc) = running_service(lead, 32, Duration::from_millis(30));
        probe.fail_output_stops(u32::MAX);
        assert!(
            wait_tripped(&shared).is_some(),
            "the silent writer was not tripped"
        );
        assert!(probe.output_running(), "setup: the stop did not fail");
        let cap = shared.ring().as_ref().unwrap().capacity();
        let at = probe.dac_history().len();
        probe.advance(3.0 * cap as f64 / rate);
        let dac = probe.dac_history();
        let tail = &dac[at + lead + 1..];
        assert!(
            tail.iter().all(|v| *v == 0.0),
            "old drive came round {} frames after the trip",
            tail.iter().position(|v| *v != 0.0).unwrap_or(0)
        );
        probe.fail_output_stops(0);
        let t0 = Instant::now();
        while probe.output_running() && t0.elapsed() < Duration::from_secs(1) {
            std::thread::sleep(Duration::from_millis(1));
        }
        assert!(!probe.output_running(), "the stop was not retried");
        assert_eq!(probe.pin_v(), 0.0);
        assert!(!shared.ring().as_ref().unwrap().stop_pending);
        svc.shutdown();
    }

    #[test]
    fn the_writer_never_overwrites_a_slot_the_driver_has_not_taken() {
        let (mut drv, probe, rate) = emu(8);
        let mut ring = OutputRing::new(8, 32, rate, Duration::from_secs(60), 10.0);
        assert_eq!(ring.free(), 40, "before start: the lead plus the queue");
        assert_eq!(ring.write(&vec![0.25; 100]), 40);
        start(&mut ring, drv.as_mut(), rate);
        // The driver took its lead and the first frame went to the converter.
        assert_eq!(ring.free(), 1);
        probe.advance(9.5 / rate);
        ring.refresh(drv.as_mut()).unwrap();
        assert_eq!(ring.free(), 10);
    }

    /// The fade is in the buffer before it is needed: with no thread left to look at
    /// the output, the driver still plays it, whole and once, wherever the writer stopped.
    #[test]
    fn a_kept_output_fades_out_with_nobody_watching() {
        for writes in [1, 7, 60, 400] {
            let (mut drv, probe, rate) = emu(16);
            let buf = ScanBuffer::zeros(capacity_frames(16, 64, rate));
            drv.start_output_scan(rate, &buf).unwrap();
            let mut ring =
                OutputRing::new(16, 64, rate, Duration::from_secs(60), 10.0).on_kept(buf);
            ring.write(&[0.5; 40]);
            ring.begin_on_kept(drv.as_mut(), 0, 8).unwrap();
            for _ in 0..writes {
                ring.refresh(drv.as_mut()).unwrap();
                let n = ring.free();
                ring.write(&vec![0.5; n]);
                probe.advance(20.0 / rate);
            }
            let frames = ring.write as usize;
            probe.advance(3000.0 / rate);
            let dac = probe.dac_history();
            let first = dac.iter().position(|v| *v != 0.0).unwrap();
            let fade: Vec<f64> = raised_cosine(1.0, FADE_MS, rate)
                .into_iter()
                .map(|w| 0.5 * f64::from(w))
                .collect();
            assert!(dac[first..first + frames].iter().all(|v| *v == 0.5));
            let from = first + frames;
            assert_eq!(dac[from..from + fade.len()], fade[..], "{writes} writes");
            assert!(dac[from + fade.len()..].iter().all(|v| *v == 0.0));
        }
    }

    /// Once the driver has reached the write position, nothing more is
    /// written: those slots have played, and the state is an underrun.
    #[test]
    fn nothing_is_written_below_the_drivers_position_and_reaching_it_is_an_underrun() {
        let (mut drv, probe, rate) = emu(8);
        let mut ring = OutputRing::new(8, 32, rate, Duration::from_secs(60), 10.0);
        ring.write(&[0.25; 40]);
        start(&mut ring, drv.as_mut(), rate);
        probe.advance(100.0 / rate);
        ring.refresh(drv.as_mut()).unwrap();
        assert!(
            ring.device > ring.write,
            "setup: the driver did not pass the frontier"
        );
        assert_eq!(ring.free(), 0);
        assert_eq!(ring.write(&[0.5; 10]), 0);
        assert!(matches!(ring.verdict(), Some(DtError::Underrun(_))));
    }

    /// An abort's splice keeps what lies before it, puts its ramp at the
    /// splice point and silences the rest of the old queue.
    #[test]
    fn a_splice_replaces_the_queue_from_its_point_and_silences_the_rest() {
        let (mut drv, probe, rate) = emu(8);
        let mut ring = OutputRing::new(8, 64, rate, Duration::from_secs(60), 10.0);
        ring.write(&[0.25; 72]);
        start(&mut ring, drv.as_mut(), rate);
        probe.advance(10.0 / rate);
        ring.refresh(drv.as_mut()).unwrap();
        let old_write = ring.write;
        let at = ring.device + 5;
        ring.splice(at, &[0.2, 0.1, 0.0]);
        assert_eq!(ring.write, at + 3);
        assert_eq!(ring.value_at(at - 1), 0.25);
        assert_eq!(
            [
                ring.value_at(at),
                ring.value_at(at + 1),
                ring.value_at(at + 2)
            ],
            [0.2, 0.1, 0.0]
        );
        assert!((at + 3..old_write).all(|a| ring.value_at(a) == 0.0));
        probe.advance(200.0 / rate);
        let dac = probe.dac_history();
        assert!(dac.iter().filter(|v| **v == 0.25).count() as u64 <= at);
        assert!(dac.contains(&f64::from(0.2f32)) && dac.contains(&f64::from(0.1f32)));
    }

    #[test]
    fn drive_past_the_ceiling_is_clipped_and_counted() {
        let mut ring = OutputRing::new(8, 32, RATE, Duration::from_secs(1), 2.0);
        ring.write(&[1.0, 3.0, -5.0, f32::NAN]);
        assert_eq!(ring.buf.get(1), 2.0);
        assert_eq!(ring.buf.get(2), -2.0);
        assert_eq!(ring.buf.get(3), 0.0);
        assert_eq!(ring.clipped, 3);
    }
}
