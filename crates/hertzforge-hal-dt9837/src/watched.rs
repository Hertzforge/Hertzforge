//! A driver on a thread of its own, so that a call it does not return from is noticed.
//!
//! When a card is unplugged the library can hold a call for seconds, waiting on transfers
//! that will never finish. Made here, the caller waits [`ANSWERS_WITHIN`] and is told that
//! the card is gone; so is every call after it, at once. The library's status calls do not
//! say so either: they go on answering that the scan runs, at the count it had. A running
//! scan whose count stands still is a card that is gone too ([`Count`]).

use std::panic::{catch_unwind, resume_unwind, AssertUnwindSafe};
use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::Arc;
use std::time::{Duration, Instant};

use crate::clock::DriverBinding;
use crate::driver::{
    DeviceDescriptor, DtDriver, InputScanSpec, InputSetup, OutputFrontier, ScanBuffer, ScanState,
};
use crate::error::DtError;

/// How long a status call may take: they are answered from memory in microseconds.
pub const ANSWERS_WITHIN: Duration = Duration::from_millis(400);
/// How long the module's release is waited for: longer than the library held a dead one.
const CLOSES_WITHIN: Duration = Duration::from_secs(8);

/// The least time a scan's count may stand still.
const STANDS_STILL_S: f64 = 0.15;
/// The library moves this many samples at a time, and the count with them.
const TRANSFER_SAMPLES: f64 = 512.0;
/// The most one look adds to the time a count has stood still: a program that was itself held
/// up has not been watching.
const LOOK: Duration = Duration::from_millis(50);

/// A running scan's count, as last seen.
struct Count {
    at: u64,
    seen: Instant,
    still: Duration,
    limit: Duration,
}

impl Count {
    /// The count of a scan of `samples_per_s`. Three transfers may be missed.
    fn new(samples_per_s: f64) -> Self {
        let transfers = 3.0 * TRANSFER_SAMPLES / samples_per_s.max(1.0);
        Count {
            at: 0,
            seen: Instant::now(),
            still: Duration::ZERO,
            limit: Duration::from_secs_f64(transfers.max(STANDS_STILL_S)),
        }
    }

    /// Look at `s`: how long it has stood still, if that is too long. A scan that has not
    /// counted yet is only starting.
    fn stands_still(&mut self, s: &ScanState) -> Option<Duration> {
        let since = self.seen.elapsed().min(LOOK);
        self.seen = Instant::now();
        if s.total_samples != self.at || self.at == 0 || !s.running || s.error.is_some() {
            self.at = s.total_samples;
            self.still = Duration::ZERO;
            return None;
        }
        self.still += since;
        (self.still > self.limit).then_some(self.still)
    }
}

type Job = Box<dyn FnOnce(&mut dyn DtDriver) + Send>;

/// See the module's notes.
pub(crate) struct Watched {
    jobs: Sender<Job>,
    /// Why the card is taken for gone.
    gone: Option<DtError>,
    input: Option<Count>,
    output: Option<Count>,
    // What a driver says of itself never changes.
    zero_after_stop: Duration,
    keeps_output: bool,
    counts_by_itself: bool,
    abort_timed_hz: Option<(f64, f64)>,
    abort_margin_frames: usize,
    input_late_by: Duration,
    clock_binding: (DriverBinding, &'static str),
}

impl Watched {
    pub fn new(mut driver: Box<dyn DtDriver>) -> Result<Self, DtError> {
        let (zero_after_stop, keeps_output) = (driver.zero_after_stop(), driver.keeps_output());
        let counts_by_itself = driver.counts_by_itself();
        let (abort_timed_hz, clock_binding) = (driver.abort_timed_hz(), driver.clock_binding());
        let abort_margin_frames = driver.abort_margin_frames();
        let input_late_by = driver.input_late_by();
        let (jobs, todo) = channel::<Job>();
        std::thread::Builder::new()
            .name("dt9837-driver".into())
            .spawn(move || {
                // Refused, the reading thread is too, and says so.
                let _ = crate::control_thread::raise();
                for job in todo {
                    job(driver.as_mut());
                }
            })
            .map_err(|e| DtError::Config(format!("the driver's thread did not start: {e}")))?;
        Ok(Watched {
            jobs,
            gone: None,
            input: None,
            output: None,
            zero_after_stop,
            keeps_output,
            counts_by_itself,
            abort_timed_hz,
            abort_margin_frames,
            input_late_by,
            clock_binding,
        })
    }

    /// Make a call on the driver's thread and wait for its answer, `within` a time if one is
    /// given. A call that panics does so here.
    fn call<T: Send + 'static>(
        &mut self,
        within: Option<Duration>,
        f: impl FnOnce(&mut dyn DtDriver) -> T + Send + 'static,
    ) -> Result<T, DtError> {
        let (tell, told) = channel();
        let job: Job = Box::new(move |d| {
            let _ = tell.send(catch_unwind(AssertUnwindSafe(|| f(d))));
        });
        let ended = || DtError::Disconnected("the driver's thread has ended".into());
        self.jobs.send(job).map_err(|_| ended())?;
        let answer = match within {
            None => told.recv().map_err(|_| ended())?,
            Some(limit) => match told.recv_timeout(limit) {
                Ok(a) => a,
                Err(RecvTimeoutError::Disconnected) => return Err(ended()),
                Err(RecvTimeoutError::Timeout) => {
                    let e = DtError::Disconnected(format!(
                        "the {} has not answered for {} ms: it was unplugged or lost its power",
                        crate::PRODUCT,
                        limit.as_millis()
                    ));
                    self.gone = Some(e.clone());
                    return Err(e);
                }
            },
        };
        answer.or_else(|p| resume_unwind(p))
    }

    /// [`Self::call`] for one that can fail, refused at once when the card is gone.
    fn ask<T: Send + 'static>(
        &mut self,
        within: Option<Duration>,
        f: impl FnOnce(&mut dyn DtDriver) -> Result<T, DtError> + Send + 'static,
    ) -> Result<T, DtError> {
        match &self.gone {
            Some(e) => Err(e.clone()),
            None => self.call(within, f)?,
        }
    }

    /// The card is gone when the count of a scan it runs has stood still too long.
    fn moves(
        &mut self,
        s: ScanState,
        count: impl FnOnce(&mut Self) -> &mut Option<Count>,
    ) -> Result<ScanState, DtError> {
        if !self.counts_by_itself {
            return Ok(s);
        }
        let still = count(self).as_mut().and_then(|c| c.stands_still(&s));
        let Some(t) = still else {
            return Ok(s);
        };
        let e = DtError::Disconnected(format!(
            "the {} has moved no samples for {} ms: it was unplugged or lost its power",
            crate::PRODUCT,
            t.as_millis()
        ));
        self.gone = Some(e.clone());
        Err(e)
    }
}

impl DtDriver for Watched {
    fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError> {
        self.ask(None, |d| d.list_devices())
    }

    fn open(&mut self, id: &str) -> Result<(), DtError> {
        let id = id.to_string();
        self.ask(None, move |d| d.open(&id))
    }

    fn identity(&mut self) -> Result<(String, String, String), DtError> {
        self.ask(None, |d| d.identity())
    }

    fn configure_input(&mut self, channel: u32, setup: InputSetup) -> Result<(), DtError> {
        self.ask(None, move |d| d.configure_input(channel, setup))
    }

    fn probe_rates(
        &mut self,
        rate_hz: f64,
        with_output: bool,
    ) -> Result<(f64, Option<f64>), DtError> {
        self.ask(None, move |d| d.probe_rates(rate_hz, with_output))
    }

    fn start_input_scan(
        &mut self,
        spec: &InputScanSpec,
        ring: &ScanBuffer,
    ) -> Result<f64, DtError> {
        let (spec, ring, cols) = (spec.clone(), ring.clone(), spec.columns());
        let rate = self.ask(None, move |d| d.start_input_scan(&spec, &ring))?;
        self.input = Some(Count::new(rate * cols as f64));
        Ok(rate)
    }

    fn input_status(&mut self) -> Result<ScanState, DtError> {
        let s = self.ask(Some(ANSWERS_WITHIN), |d| d.input_status())?;
        self.moves(s, |w| &mut w.input)
    }

    fn stop_input_scan(&mut self) -> Result<(), DtError> {
        self.input = None;
        self.ask(None, |d| d.stop_input_scan())
    }

    fn start_output_scan(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError> {
        let ring = ring.clone();
        let rate = self.ask(None, move |d| d.start_output_scan(rate_hz, &ring))?;
        self.output = Some(Count::new(rate));
        Ok(rate)
    }

    fn output_status(&mut self) -> Result<ScanState, DtError> {
        let s = self.ask(Some(ANSWERS_WITHIN), |d| d.output_status())?;
        self.moves(s, |w| &mut w.output)
    }

    fn stop_output_scan(&mut self) -> Result<(), DtError> {
        self.output = None;
        self.ask(None, |d| d.stop_output_scan())
    }

    fn write_output_value(&mut self, volts: f64) -> Result<(), DtError> {
        self.ask(None, move |d| d.write_output_value(volts))
    }

    fn output_lead_frames(&self, rate_hz: f64) -> usize {
        // Asked of a driver at rest, and answered from its own figures.
        let (tell, told) = channel();
        let job: Job = Box::new(move |d| {
            let _ = tell.send(d.output_lead_frames(rate_hz));
        });
        let _ = self.jobs.send(job);
        told.recv().unwrap_or(0)
    }

    fn mute_output(&mut self, on: bool) -> Result<bool, DtError> {
        self.ask(Some(ANSWERS_WITHIN), move |d| d.mute_output(on))
    }

    /// Waited for even when the card is gone: the scans' buffers are the library's until it
    /// has let go of them, and the next opening must not meet the last one's end.
    fn close(&mut self) {
        let _ = self.call(Some(CLOSES_WITHIN), |d| d.close());
    }

    fn clock_binding(&self) -> (DriverBinding, &'static str) {
        self.clock_binding
    }

    fn abort_timed_hz(&self) -> Option<(f64, f64)> {
        self.abort_timed_hz
    }

    fn abort_margin_frames(&self) -> usize {
        self.abort_margin_frames
    }

    fn input_late_by(&self) -> Duration {
        self.input_late_by
    }

    fn zero_after_stop(&self) -> Duration {
        self.zero_after_stop
    }

    fn zero_stopped_output(&mut self) -> Result<(), DtError> {
        self.ask(None, |d| d.zero_stopped_output())
    }

    fn keeps_output(&self) -> bool {
        self.keeps_output
    }

    fn input_restarted_at(&mut self) -> Result<Option<u64>, DtError> {
        self.ask(None, |d| d.input_restarted_at())
    }

    fn counts_by_itself(&self) -> bool {
        self.counts_by_itself
    }

    fn readback_live(&self) -> bool {
        let (tell, told) = channel();
        let job: Job = Box::new(move |d| {
            let _ = tell.send(d.readback_live());
        });
        self.gone.is_none() && self.jobs.send(job).is_ok() && told.recv().unwrap_or(false)
    }

    fn take_notes(&mut self) -> Vec<String> {
        self.ask(None, |d| Ok(d.take_notes())).unwrap_or_default()
    }

    fn set_output_frontier(&mut self, frontier: Arc<OutputFrontier>) {
        let _ = self.ask(None, move |d| {
            d.set_output_frontier(frontier);
            Ok(())
        });
    }
}

#[cfg(all(test, target_os = "macos"))]
mod tests {
    use super::*;
    use crate::emulator::{Emulator, EmulatorParams};

    /// Every look at the module waits on this thread, so it is woken on time too.
    #[test]
    fn the_drivers_thread_is_woken_on_time() {
        let emu = Emulator::new(EmulatorParams::default());
        let mut w = Watched::new(Box::new(emu)).unwrap();
        assert!(w.call(None, |_| crate::control_thread::raised()).unwrap());
    }
}
