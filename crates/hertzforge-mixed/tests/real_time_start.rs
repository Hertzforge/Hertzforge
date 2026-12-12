//! Identification on a station whose output runs on its own clock.
//!
//! The simulator steps in lockstep with the service, so it cannot show what a
//! non-regenerating hardware output does when it is started and then not fed:
//! it plays its start silence, runs dry, and accepts nothing from then on. On
//! the bench (an NI cDAQ chassis) Mixed Mode started its station when it armed
//! and fed it only when identification began, after the rest of the arm; every
//! identification ended "drive output stalled ... the device accepted 0". The
//! double here is MIMO Sine's (`hertzforge-mimo-sine/tests/real_time_start.rs`),
//! with its measured buffer, lookahead and dry-output behaviour; time between
//! the arm and identification passes on the double's own clock.

mod common;
use common::*;

/// A station double that runs in real time.
mod double {
    use hertzforge_channel_table::{ChannelRole, ChannelTable};
    use hertzforge_hal::{
        AcquisitionConfig, Backend, BackendStatus, Caps, ClockDomain, ConfiguredActual, HalError,
        InputRead, LoopOwner, OutputBufferContract, UnderrunPolicy,
    };
    use std::collections::VecDeque;
    use std::sync::{Arc, Mutex, MutexGuard};

    /// The chassis as measured: the rate, a 768 frame output buffer, a 512
    /// frame lookahead, 127 frames taken into the output module's own store at
    /// the start, and the loop's physical delay.
    #[derive(Debug, Clone, Copy)]
    pub struct Params {
        pub fs_hz: f64,
        pub buffer_frames: usize,
        pub lookahead_frames: usize,
        pub store_frames: usize,
        pub delay_frames: usize,
    }

    impl Default for Params {
        fn default() -> Self {
            Params {
                fs_hz: 12_800.0,
                buffer_frames: 768,
                lookahead_frames: 512,
                store_frames: 127,
                delay_frames: 41,
            }
        }
    }

    /// What happens at one start.
    #[derive(Debug, Clone, Copy, Default)]
    pub struct StartScript {
        /// Frames of the station's clock that pass between the start and the
        /// next call made on the station.
        pub first_call_after: u64,
        /// The first read after the start finds no input yet.
        pub first_read_empty: bool,
        /// Before the start the output holds at most this many frames (its
        /// room is reported and taken to that).
        pub prestart_cap: Option<usize>,
    }

    /// What the double saw at one start.
    #[derive(Debug, Clone, Copy, PartialEq)]
    pub struct StartSeen {
        /// Frames the caller wrote before the start.
        pub written_before: usize,
        /// Silence the start added to reach the lookahead.
        pub silence_added: usize,
        /// Whether this start's output ran dry.
        pub went_dry: bool,
    }

    #[derive(Debug, Clone, Copy, PartialEq)]
    enum Task {
        Closed,
        Open,
        Configured,
        Armed,
        Running,
        Stopped,
    }

    struct State {
        p: Params,
        task: Task,
        block: usize,
        n_in: usize,
        n_out: usize,
        buffer: VecDeque<f32>,
        store: VecDeque<f32>,
        hold: Vec<f32>,
        dry: bool,
        line: VecDeque<Vec<f32>>,
        acquired: VecDeque<f32>,
        clock: u64,
        counter: u64,
        next_script: Option<StartScript>,
        first_call: Option<u64>,
        first_read_empty: bool,
        written_before: usize,
        starts: Vec<StartSeen>,
    }

    impl State {
        fn buffered(&self) -> usize {
            self.buffer.len() / self.n_out.max(1)
        }

        fn refill_store(&mut self) {
            let n = self.n_out;
            while self.store.len() < self.p.store_frames * n && self.buffer.len() >= n {
                for _ in 0..n {
                    let v = self.buffer.pop_front().expect("checked");
                    self.store.push_back(v);
                }
            }
        }

        /// Let the station's clock run `frames` frames.
        fn advance(&mut self, frames: u64) {
            if self.task != Task::Running {
                return;
            }
            let n = self.n_out;
            for _ in 0..frames {
                let frame: Vec<f32> = if self.dry {
                    self.hold.clone()
                } else if self.store.len() >= n && n > 0 {
                    let f: Vec<f32> = self.store.drain(..n).collect();
                    self.refill_store();
                    f
                } else {
                    self.dry = true;
                    if let Some(s) = self.starts.last_mut() {
                        s.went_dry = true;
                    }
                    self.hold.clone()
                };
                self.hold.clone_from(&frame);
                self.line.push_back(frame);
                let out = self.line.pop_front().expect("the line holds its delay");
                for i in 0..self.n_in {
                    self.acquired.push_back(out.get(i).copied().unwrap_or(0.0));
                }
                self.clock += 1;
            }
        }

        fn on_call(&mut self) {
            if let Some(f) = self.first_call.take() {
                self.advance(f);
            }
        }

        fn clear_output(&mut self) {
            self.buffer.clear();
            self.store.clear();
            self.acquired.clear();
            self.dry = false;
            self.hold = vec![0.0; self.n_out];
        }
    }

    /// The test's side of the double: its clock and what it saw.
    #[derive(Clone)]
    pub struct Handle(Arc<Mutex<State>>);

    impl Handle {
        fn lock(&self) -> MutexGuard<'_, State> {
            self.0.lock().expect("the double's lock")
        }

        /// Let `ms` of the station's time pass (the caller's own work).
        pub fn pass_ms(&self, ms: f64) {
            let mut s = self.lock();
            let frames = (ms * 1e-3 * s.p.fs_hz).round() as u64;
            s.advance(frames);
        }

        /// Every start so far.
        pub fn starts(&self) -> Vec<StartSeen> {
            self.lock().starts.clone()
        }
    }

    /// The station's side.
    pub struct Station(Arc<Mutex<State>>);

    /// A double with `p`, and its handle.
    pub fn station(p: Params) -> (Box<dyn Backend>, Handle) {
        let s = Arc::new(Mutex::new(State {
            p,
            task: Task::Closed,
            block: 256,
            n_in: 0,
            n_out: 0,
            buffer: VecDeque::new(),
            store: VecDeque::new(),
            hold: Vec::new(),
            dry: false,
            line: VecDeque::new(),
            acquired: VecDeque::new(),
            clock: 0,
            counter: 0,
            next_script: None,
            first_call: None,
            first_read_empty: false,
            written_before: 0,
            starts: Vec::new(),
        }));
        (Box::new(Station(s.clone())), Handle(s))
    }

    impl Station {
        fn lock(&self) -> MutexGuard<'_, State> {
            self.0.lock().expect("the double's lock")
        }
    }

    fn wrong(what: &str, task: Task) -> HalError {
        HalError::Config(format!("{what} in {task:?}"))
    }

    impl Backend for Station {
        fn caps(&self) -> Caps {
            let s = self.lock();
            Caps {
                loop_owner: LoopOwner::HostClosesLoop,
                native_modes: vec![],
                clock: ClockDomain::Shared,
                max_input_channels: 32,
                max_output_channels: 32,
                abort_latency_bound: None,
                output_buffer: Some(OutputBufferContract {
                    min_lookahead_frames: s.p.lookahead_frames as u32,
                    underrun_policy: UnderrunPolicy::RampDownThenAbort,
                }),
                sample_rate_hz: s.p.fs_hz,
                delegated_response_observable: false,
                clock_groups: vec![],
            }
        }

        fn open(&mut self) -> Result<(), HalError> {
            let mut s = self.lock();
            if s.task != Task::Closed {
                return Err(wrong("open", s.task));
            }
            s.task = Task::Open;
            Ok(())
        }

        fn close(&mut self) -> Result<(), HalError> {
            let mut s = self.lock();
            s.clear_output();
            s.task = Task::Closed;
            Ok(())
        }

        fn configure(
            &mut self,
            table: &ChannelTable,
            acq: &AcquisitionConfig,
        ) -> Result<ConfiguredActual, HalError> {
            let mut s = self.lock();
            if !matches!(s.task, Task::Open | Task::Configured | Task::Stopped) {
                return Err(wrong("configure", s.task));
            }
            let on = table.channels.iter().filter(|c| c.enabled);
            s.n_in = on.clone().filter(|c| c.role != ChannelRole::Drive).count();
            s.n_out = on.filter(|c| c.role == ChannelRole::Drive).count();
            s.block = acq.block_frames.max(1);
            s.clear_output();
            s.task = Task::Configured;
            Ok(ConfiguredActual {
                actual_rate_hz: s.p.fs_hz,
                block_frames: s.block,
                group_delay_frames: None,
            })
        }

        fn arm(&mut self) -> Result<(), HalError> {
            let mut s = self.lock();
            if !matches!(s.task, Task::Open | Task::Configured | Task::Stopped) {
                return Err(wrong("arm", s.task));
            }
            s.task = Task::Armed;
            Ok(())
        }

        fn start(&mut self) -> Result<(), HalError> {
            let mut s = self.lock();
            if s.task != Task::Armed {
                return Err(wrong("start", s.task));
            }
            let script = s.next_script.take().unwrap_or_default();
            let queued = s.buffered();
            let want = s.p.lookahead_frames;
            let silence = want.saturating_sub(queued);
            let n = s.n_out;
            s.buffer.extend(std::iter::repeat_n(0.0f32, silence * n));
            let written_before = std::mem::take(&mut s.written_before);
            s.starts.push(StartSeen {
                written_before,
                silence_added: silence,
                went_dry: false,
            });
            s.dry = false;
            s.hold = vec![0.0; n];
            let delay = s.p.delay_frames;
            s.line = std::iter::repeat_n(vec![0.0f32; n], delay).collect();
            s.acquired.clear();
            s.task = Task::Running;
            s.refill_store();
            s.first_call = Some(script.first_call_after);
            s.first_read_empty = script.first_read_empty;
            Ok(())
        }

        fn stop(&mut self) -> Result<(), HalError> {
            let mut s = self.lock();
            s.on_call();
            if matches!(s.task, Task::Running | Task::Armed) {
                s.clear_output();
                s.task = Task::Stopped;
            }
            Ok(())
        }

        fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
            let mut s = self.lock();
            s.on_call();
            match s.task {
                Task::Running => {}
                Task::Stopped => return Ok(InputRead::NoDataYet),
                other => return Err(wrong("read", other)),
            }
            if std::mem::take(&mut s.first_read_empty) {
                return Ok(InputRead::NoDataYet);
            }
            let n_in = s.n_in.max(1);
            let frames = (out.len() / n_in).min(s.block);
            let have = s.acquired.len() / n_in;
            if have < frames {
                s.advance((frames - have) as u64);
            }
            for v in out.iter_mut().take(frames * n_in) {
                *v = s.acquired.pop_front().expect("acquired");
            }
            s.counter += frames as u64;
            Ok(InputRead::Frames(frames))
        }

        fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
            let mut s = self.lock();
            s.on_call();
            if matches!(s.task, Task::Closed | Task::Open) {
                return Err(HalError::NotConnected);
            }
            let n = s.n_out.max(1);
            if s.dry {
                return Ok(0);
            }
            let offered = drive.len() / n;
            let space = s.p.buffer_frames.saturating_sub(s.buffered());
            let mut accepted = offered.min(space);
            if s.task != Task::Running {
                let cap = s
                    .next_script
                    .and_then(|x| x.prestart_cap)
                    .unwrap_or(usize::MAX);
                accepted = accepted.min(cap.saturating_sub(s.buffered()));
                s.written_before += accepted;
            }
            s.buffer.extend(&drive[..accepted * n]);
            Ok(accepted)
        }

        fn output_space(&mut self) -> Option<usize> {
            let mut s = self.lock();
            s.on_call();
            if s.dry {
                return Some(0);
            }
            let mut room = s.p.buffer_frames.saturating_sub(s.buffered());
            if s.task != Task::Running {
                if let Some(cap) = s.next_script.and_then(|x| x.prestart_cap) {
                    room = room.min(cap.saturating_sub(s.buffered()));
                }
            }
            Some(room)
        }

        fn poll_status(&mut self) -> BackendStatus {
            let s = self.lock();
            BackendStatus {
                connected: s.task != Task::Closed,
                faulted: false,
                message: format!("{:?}", s.task),
                sample_counter: s.counter,
                epoch: 0,
            }
        }

        fn emergency_stop(&mut self) -> Result<(), HalError> {
            let mut s = self.lock();
            if matches!(s.task, Task::Running | Task::Armed) {
                s.clear_output();
                s.task = Task::Stopped;
            }
            Ok(())
        }
    }
}

use double::Params;

fn on_the_double() -> (hertzforge_mixed::MixedService, double::Handle) {
    let (backend, handle) = double::station(Params {
        fs_hz: FS,
        ..Params::default()
    });
    let s = hertzforge_mixed::MixedService::new(
        config(vec![floor(0.01), tone("t1", fixed(250.0), 0.5)]),
        table(),
        backend,
        hertzforge_module_abi::StationClass::HertzforgeSim,
        1,
        None,
    )
    .unwrap()
    .with_block_frames(BLOCK);
    (s, handle)
}

/// Half a second passes between the arm and identification (the service's own
/// arm work did take that, and more, on the bench): identification still plays
/// to its end, and the station's output never ran dry.
#[test]
fn identification_plays_however_long_the_arm_took() {
    let (mut s, h) = on_the_double();
    s.arm().unwrap();
    h.pass_ms(500.0);
    s.run_sysid(0)
        .unwrap_or_else(|e| panic!("identification failed: {e}; starts {:?}", h.starts()));
    let starts = h.starts();
    assert!(!starts.is_empty(), "the station was never started");
    assert!(
        starts.iter().all(|x| !x.went_dry),
        "an output ran dry: {starts:?}"
    );
}
