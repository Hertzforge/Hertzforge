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
//! An underrun on this path cuts the drive to 0 V without a taper. It is the
//! last line, after the engine's own underrun policy has failed to act.

use crate::driver::{DtDriver, OutputFrontier, ScanBuffer};
use crate::error::DtError;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

/// How often the service thread looks at the output.
pub const SERVICE_POLL: Duration = Duration::from_millis(2);
/// How late a poll may come (scheduling, a slow status call) in the sizing.
pub const SERVICE_LAG_ALLOWANCE: Duration = Duration::from_millis(50);
/// How long stopping the output scan may take in the sizing (a USB command).
pub const STOP_ALLOWANCE: Duration = Duration::from_millis(100);
/// The factor the silence run must beat detection by.
pub const ZERO_RUN_MARGIN: f64 = 2.0;
/// Seconds of silence the ring holds past the queue, beyond the driver's lead.
pub const ZERO_RUN_S: f64 = 0.5;
/// The shortest queue kept ahead of the driver, seconds: more than two of the
/// library's 10 ms transfers, which it takes whole.
pub const MIN_QUEUE_S: f64 = 0.025;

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
/// the capacity less the queue less what the driver can take between two
/// zeroing passes.
pub fn zero_run_frames(capacity: usize, queue_limit: usize, rate_hz: f64) -> usize {
    let lag = ((SERVICE_POLL + SERVICE_LAG_ALLOWANCE).as_secs_f64() * rate_hz).ceil() as usize;
    capacity.saturating_sub(queue_limit + lag)
}

/// The output ring. Lock order everywhere: the ring, then the driver.
pub(crate) struct OutputRing {
    pub buf: ScanBuffer,
    cap: u64,
    lead: u64,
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

    #[cfg(test)]
    pub fn capacity(&self) -> usize {
        self.cap as usize
    }

    pub fn lead(&self) -> usize {
        self.lead as usize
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
        self.device = self.device.max(st.total_samples);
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
            self.buf.set((a % self.cap) as usize, 0.0);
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
        let by_zero = (self.zeroed + self.cap).saturating_sub(self.write);
        let by_queue = (self.device.max(self.lead) + self.limit).saturating_sub(self.write);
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
            self.buf
                .set(((self.write + k as u64) % self.cap) as usize, x);
            last = x as f32;
        }
        if n > 0 {
            self.write += n as u64;
            // What was written, after the clip: a taper starts from what
            // the pin plays.
            self.last_frame = last;
            self.last_write = Instant::now();
            self.frontier.publish(self.write);
        }
        n
    }

    /// A stop's taper is draining: the end of the drive is expected, here
    /// and at the driver.
    pub fn set_closing(&mut self) {
        self.closing = true;
        self.frontier.set_closing();
    }

    /// The sample in absolute slot `at` (one still in the ring).
    pub fn value_at(&self, at: u64) -> f32 {
        self.buf.get((at % self.cap) as usize) as f32
    }

    /// Replace everything queued from absolute slot `at` on: `ramp` goes at
    /// `at`, the rest of the old queue becomes silence, and the write
    /// position moves to the ramp's end. `at` must be at or past the
    /// driver's position; slots it has taken are never touched.
    pub fn splice(&mut self, at: u64, ramp: &[f32]) {
        let at = at.max(self.device);
        let end = at + ramp.len() as u64;
        for (k, &v) in ramp.iter().enumerate() {
            self.buf
                .set(((at + k as u64) % self.cap) as usize, f64::from(v));
        }
        for a in end..self.write {
            self.buf.set((a % self.cap) as usize, 0.0);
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
        if self.device >= self.write {
            return Some(DtError::Underrun(format!(
                "output underrun: the driver took every drive frame written ({}); the output \
                 was stopped and set to 0 V",
                self.write
            )));
        }
        let quiet = self.last_write.elapsed();
        if quiet > self.silence {
            return Some(DtError::Underrun(format!(
                "the drive writer went silent for {} ms (limit {} ms); the output was stopped \
                 and set to 0 V",
                quiet.as_millis(),
                self.silence.as_millis()
            )));
        }
        None
    }

    /// Zero every slot, then stop the output scan and put 0 V on the output.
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
        drv.write_output_value(0.0)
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
    if !r.started || r.tripped.is_some() {
        return;
    }
    let mut drv = shared.driver();
    match r.refresh(drv.as_mut()) {
        Ok(()) => {
            if let Some(why) = r.verdict() {
                r.trip(drv.as_mut(), why);
            }
        }
        Err(e) => {
            if !r.closing {
                r.trip(drv.as_mut(), e);
            }
        }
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
