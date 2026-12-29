//! A station that holds the drive itself and may lose it in a pause, for the tests of the
//! crates that run on one. They include this file by its path.
//!
//! What is written waits in a queue and comes out on the sample clock of the simulator behind
//! it, which steps with the reads: a run on it is the same run every time. In a pause such a
//! station goes on playing silence, and the next play is heard as late as the last one, unless
//! the test's script says that it was stopped or lost there.
#![allow(dead_code)]

use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    OutputBufferContract, UnderrunPolicy,
};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};

pub const LOST: &str = "the stream of input 1 was closed";

/// What a pause comes to.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Pause {
    Held,
    /// The station answers that it was stopped.
    Stopped,
    /// It answers [`LOST`].
    Lost,
}

/// What the test sets and sees.
#[derive(Default)]
pub struct Seen {
    /// For each pause to come, in order. [`Pause::Held`] after the last.
    pub pauses: VecDeque<Pause>,
    pub paused: usize,
    /// Starts of the output, and those of them after any pause that was not held.
    pub starts: usize,
    pub starts_after_a_loss: usize,
    lost: bool,
}

pub struct HoldsOutput {
    inner: Box<dyn Backend>,
    lookahead: usize,
    /// Its whole lookahead on a station that does not hold the drive.
    reserve: usize,
    block: usize,
    n_in: usize,
    n_out: usize,
    queue: VecDeque<f32>,
    seen: Arc<Mutex<Seen>>,
}

/// `inner` behind a queue of `lookahead` frames, of which a run keeps `reserve`, and the script
/// of its pauses.
pub fn station(
    inner: Box<dyn Backend>,
    lookahead: usize,
    reserve: usize,
    pauses: &[Pause],
) -> (Box<dyn Backend>, Arc<Mutex<Seen>>) {
    let seen = Arc::new(Mutex::new(Seen {
        pauses: pauses.iter().copied().collect(),
        ..Seen::default()
    }));
    let holds = HoldsOutput {
        inner,
        lookahead,
        reserve,
        block: 1,
        n_in: 1,
        n_out: 1,
        queue: VecDeque::new(),
        seen: Arc::clone(&seen),
    };
    (Box::new(holds), seen)
}

impl Backend for HoldsOutput {
    fn caps(&self) -> Caps {
        let mut c = self.inner.caps();
        c.output_buffer = Some(OutputBufferContract {
            min_lookahead_frames: self.lookahead as u32,
            underrun_policy: UnderrunPolicy::RampDownThenAbort,
        });
        c
    }
    fn reserve_frames(&self) -> usize {
        self.reserve
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        let on = |c: &&hertzforge_channel_table::Channel| c.enabled;
        let drives = |c: &&hertzforge_channel_table::Channel| c.role == ChannelRole::Drive;
        let n_out = table.channels.iter().filter(on).filter(drives).count();
        self.n_in = table.channels.iter().filter(on).count() - n_out;
        // The simulator plays one drive on a table that names none.
        self.n_out = n_out.max(1);
        self.queue.clear();
        let actual = self.inner.configure(table, acq)?;
        self.block = actual.block_frames.max(1);
        Ok(actual)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        let mut seen = self.seen.lock().unwrap();
        seen.starts += 1;
        seen.starts_after_a_loss += usize::from(seen.lost);
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.inner.stop()
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.stop()?;
        let mut seen = self.seen.lock().unwrap();
        seen.paused += 1;
        let came_to = seen.pauses.pop_front().unwrap_or(Pause::Held);
        // A play is heard as late as the first only if every pause since then was held.
        seen.lost |= came_to != Pause::Held;
        match came_to {
            Pause::Held => Ok(self.reserve < self.lookahead),
            Pause::Stopped => Ok(false),
            Pause::Lost => Err(HalError::Disconnected(LOST.into())),
        }
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let n = out.len() / self.n_in * self.n_out;
        let mut due: Vec<f32> = self.queue.drain(..n.min(self.queue.len())).collect();
        due.resize(n, 0.0);
        self.inner.write_drive(&due)?;
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n = (drive.len() / self.n_out).min(self.room());
        self.queue.extend(&drive[..n * self.n_out]);
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        Some(self.room())
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.queue.clear();
        self.inner.emergency_stop()
    }
}

impl HoldsOutput {
    fn room(&self) -> usize {
        (self.lookahead + self.block).saturating_sub(self.queue.len() / self.n_out)
    }
}
