//! A station that logs what it was given and, when a test asks, changes
//! what one input reads from a chosen start and read on: the simulator
//! behind a shared handle.

use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::SimBackend;
use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

/// What an input reads from start `at_start` (1 the probe, 2 the
/// identification, 3 the first play), read `from_read` of it, on.
#[derive(Debug, Clone, Copy)]
pub enum Fault {
    /// `slot` reads `value` more.
    Offset { slot: usize, value: f32 },
    /// `slot` reads zero.
    Lost { slot: usize },
    /// The flag is raised (an operator's abort or stop, from the station's
    /// thread so it lands mid-play).
    Raise,
    /// Every input reads `frames` late.
    Delay { frames: usize },
    /// The read fails, as a station that has lost its device does.
    Fail,
}

#[derive(Debug, Default)]
pub struct StationLog {
    pub starts: usize,
    pub stops: usize,
    pub emergency_stops: usize,
    /// The frames read in the start when the flag was first raised.
    pub raised_at: Option<usize>,
    pub closes: usize,
    /// Frames read since the current start.
    pub frames_read: usize,
    /// Reads since the current start.
    pub reads: usize,
    /// At each emergency stop: the start it came in and the frames read in
    /// it so far.
    pub at_emergency_stop: Vec<(usize, usize)>,
    /// Drive frames written after an emergency stop and before the next
    /// start.
    pub written_after_emergency_stop: usize,
    stopped_hard: bool,
    /// The largest drive sample written in each start, volts (index 0 the
    /// first start).
    pub peak_written: Vec<f32>,
    /// Drive samples written that were not finite.
    pub non_finite_written: usize,
    /// The inputs held back by a delay.
    delayed: VecDeque<f32>,
    /// What happened, in order: `start`, `stop`, `emergency_stop`, `close`.
    pub events: Vec<&'static str>,
}

#[derive(Clone)]
pub struct Station {
    pub sim: Arc<Mutex<SimBackend>>,
    pub log: Arc<Mutex<StationLog>>,
    fault: Option<(usize, usize, Fault)>,
    flag: Option<Arc<AtomicBool>>,
    /// The station declares no output buffer contract.
    no_cover: bool,
}

impl Station {
    pub fn new(sim: SimBackend) -> Self {
        Station {
            sim: Arc::new(Mutex::new(sim)),
            log: Arc::new(Mutex::new(StationLog::default())),
            fault: None,
            flag: None,
            no_cover: false,
        }
    }

    pub fn with_fault(mut self, at_start: usize, from_read: usize, f: Fault) -> Self {
        self.fault = Some((at_start, from_read, f));
        self
    }

    pub fn raising(mut self, flag: Arc<AtomicBool>) -> Self {
        self.flag = Some(flag);
        self
    }

    /// A station that declares no output cover.
    pub fn without_cover(mut self) -> Self {
        self.no_cover = true;
        self
    }
}

impl Backend for Station {
    fn caps(&self) -> Caps {
        let mut c = self.sim.lock().unwrap().caps();
        if self.no_cover {
            c.output_buffer = None;
        }
        c
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.sim.lock().unwrap().open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        let mut l = self.log.lock().unwrap();
        l.closes += 1;
        l.events.push("close");
        self.sim.lock().unwrap().close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.sim.lock().unwrap().configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.sim.lock().unwrap().arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        let mut l = self.log.lock().unwrap();
        l.starts += 1;
        l.frames_read = 0;
        l.reads = 0;
        l.stopped_hard = false;
        l.peak_written.push(0.0);
        l.events.push("start");
        self.sim.lock().unwrap().start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        let mut l = self.log.lock().unwrap();
        l.stops += 1;
        l.events.push("stop");
        self.sim.lock().unwrap().stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        if let Some((at, from, Fault::Fail)) = self.fault {
            let l = self.log.lock().unwrap();
            if l.starts == at && l.reads + 1 >= from {
                return Err(HalError::Io("the station's read failed".into()));
            }
        }
        let r = self.sim.lock().unwrap().read_input(out)?;
        if let InputRead::Frames(n) = r {
            let mut l = self.log.lock().unwrap();
            l.reads += 1;
            l.frames_read += n;
            if let Some((at, from, f)) = self.fault {
                if l.starts == at && l.reads >= from {
                    let width = out.len() / n.max(1);
                    match f {
                        Fault::Offset { slot, value } => {
                            for k in 0..n {
                                out[k * width + slot] += value;
                            }
                        }
                        Fault::Lost { slot } => {
                            for k in 0..n {
                                out[k * width + slot] = 0.0;
                            }
                        }
                        Fault::Delay { frames } => {
                            if l.delayed.is_empty() {
                                l.delayed.extend(std::iter::repeat_n(0.0, frames * width));
                            }
                            l.delayed.extend(out[..n * width].iter().copied());
                            for v in out[..n * width].iter_mut() {
                                *v = l.delayed.pop_front().unwrap_or(0.0);
                            }
                        }
                        Fault::Fail => {}
                        Fault::Raise => {
                            if l.raised_at.is_none() {
                                l.raised_at = Some(l.frames_read);
                            }
                            if let Some(flag) = &self.flag {
                                flag.store(true, Ordering::SeqCst);
                            }
                        }
                    }
                }
            }
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n = self.sim.lock().unwrap().write_drive(drive)?;
        let mut l = self.log.lock().unwrap();
        if l.stopped_hard {
            l.written_after_emergency_stop += n;
        }
        l.non_finite_written += drive.iter().filter(|v| !v.is_finite()).count();
        let pk = drive.iter().fold(0.0f32, |m, v| m.max(v.abs()));
        if let Some(p) = l.peak_written.last_mut() {
            *p = p.max(pk);
        }
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.sim.lock().unwrap().output_space()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.sim.lock().unwrap().poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        let mut l = self.log.lock().unwrap();
        l.emergency_stops += 1;
        let at = (l.starts, l.frames_read);
        l.at_emergency_stop.push(at);
        l.stopped_hard = true;
        l.events.push("emergency_stop");
        self.sim.lock().unwrap().emergency_stop()
    }
}
