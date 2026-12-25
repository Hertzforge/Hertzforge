//! Test only: an input of a run on the simulator that goes quiet when the test says, as a
//! gauge that came off does, or loud, as one does on an article that changed. Built into debug builds only, never a release.

use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

struct Quiet {
    title: String,
    input: usize,
    gain: f32,
    on: Arc<AtomicBool>,
    /// Sample frames still to be driven before the change, whatever the flag.
    wait: usize,
    /// The largest drive written before the change.
    largest: f32,
    driven: Arc<AtomicUsize>,
}

static QUIET: Mutex<Vec<Quiet>> = Mutex::new(Vec::new());

/// The next run titled `title` reads its input `input`, counted from zero, at `gain` of what
/// it gives while the flag returned is raised.
pub fn quiet_input(title: &str, input: usize, gain: f32) -> Arc<AtomicBool> {
    input_from(title, input, gain, 0)
}

/// [`quiet_input`], raised, from the time the run has driven `wait` sample frames on.
/// Answers the sample frames written since then whose drive is over a twentieth of the
/// largest before.
pub fn input_after(title: &str, input: usize, gain: f32, wait: usize) -> Arc<AtomicUsize> {
    let on = input_from(title, input, gain, wait);
    on.store(true, Ordering::SeqCst);
    let asked = QUIET.lock().unwrap_or_else(|p| p.into_inner());
    asked.last().expect("one was just asked for").driven.clone()
}

fn input_from(title: &str, input: usize, gain: f32, wait: usize) -> Arc<AtomicBool> {
    let on = Arc::new(AtomicBool::new(false));
    let quiet = Quiet {
        title: title.to_owned(),
        input,
        gain,
        on: on.clone(),
        wait,
        largest: 0.0,
        driven: Arc::default(),
    };
    QUIET.lock().unwrap_or_else(|p| p.into_inner()).push(quiet);
    on
}

/// The simulator, with the input asked for by the run titled `title`.
pub(super) fn station(title: &str, inner: Box<dyn Backend>) -> Box<dyn Backend> {
    let mut asked = QUIET.lock().unwrap_or_else(|p| p.into_inner());
    match asked.iter().position(|q| q.title == title) {
        Some(i) => Box::new(QuietInput {
            inner,
            quiet: asked.remove(i),
            inputs: 1,
            outputs: 1,
        }),
        None => inner,
    }
}

struct QuietInput {
    inner: Box<dyn Backend>,
    quiet: Quiet,
    inputs: usize,
    outputs: usize,
}

impl Backend for QuietInput {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.inner.take_warnings()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inputs = crate::random::record::input_rows(table).len().max(1);
        self.outputs = crate::random::record::drive_rows(table).len().max(1);
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let read = self.inner.read_input(out)?;
        let raised = self.quiet.wait == 0 && self.quiet.on.load(Ordering::SeqCst);
        if let (InputRead::Frames(n), true) = (&read, raised) {
            for frame in out[..n * self.inputs].chunks_mut(self.inputs) {
                frame[self.quiet.input] *= self.quiet.gain;
            }
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let written = self.inner.write_drive(drive)?;
        let q = &mut self.quiet;
        let frames = drive.chunks(self.outputs).take(written);
        for size in frames.map(|f| f.iter().fold(0f32, |a, x| a.max(x.abs()))) {
            if q.wait > 0 {
                q.largest = q.largest.max(size);
                q.wait -= usize::from(size > 0.0);
            } else if size > 0.05 * q.largest {
                q.driven.fetch_add(1, Ordering::SeqCst);
            }
        }
        Ok(written)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
    fn output_step_v(&self) -> Option<f64> {
        self.inner.output_step_v()
    }
}
