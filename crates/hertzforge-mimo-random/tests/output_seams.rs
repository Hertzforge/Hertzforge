//! The drive across segment seams on a station that keeps real time.
//!
//! A DAQ card's output is a non-regenerating buffer drained by the sample clock.
//! Between two segments nothing feeds it, so the host's work at the seam (the
//! estimate, the level search, the next record's synthesis) must finish before the
//! buffer runs dry. If it does not, the generation stops for good: the buffer then
//! reports no free space, accepts nothing, and the next segment ends on the
//! engine's stuck-output fault. On the 4 by 4 loopback bench that fault ended
//! identification at the seam after the level search's first step.
//!
//! The station here models exactly that on top of the simulator: inputs arrive on
//! the wall clock at the sample rate, the output buffer holds what a DAQ card's
//! buffer holds at the bench's rate and block (two blocks of lookahead plus one,
//! 768 frames at 12 800 Hz and a 256-frame block, 60 ms), and a buffer that ever
//! runs dry stops generating and refuses every later write.
//!
//! Release builds only (a debug build's seams measure the build, not the module):
//! `cargo test --release -p hertzforge-mimo-random --test output_seams`. Listed in
//! `scripts/rust_timing_tests.txt`.
mod common;

use common::*;
use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
    OutputBufferContract, UnderrunPolicy,
};
use hertzforge_hal_sim::plants::StandardPlant;
use hertzforge_hal_sim::SimConfig;
use hertzforge_mimo_random::{MimoRandomService, MimoState};
use hertzforge_module_abi::StationClass;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

/// The bench's rate and block.
const FS_HZ: f64 = 12_800.0;
const BLOCK: usize = 256;
/// The NI backend's default lookahead, in blocks; its buffer is one block more.
const LOOKAHEAD_BLOCKS: usize = 2;

/// What the station saw.
#[derive(Debug, Default, Clone)]
struct Seen {
    /// The longest time between two accepted writes while generating, ms.
    longest_gap_ms: f64,
    /// When the output ran dry and stopped, if it did: the frames it had generated
    /// and the ms since the last accepted write. Kept across a stop.
    ran_dry: Option<(u64, f64)>,
}

/// The simulator behind a real-time, non-regenerating output buffer.
struct RealTimeStation {
    inner: Box<dyn Backend>,
    n_in: usize,
    n_out: usize,
    buffer_frames: u64,
    started: Option<Instant>,
    written: u64,
    read: u64,
    last_write: Option<Instant>,
    dry: bool,
    seen: Arc<Mutex<Seen>>,
}

impl RealTimeStation {
    fn new(inner: Box<dyn Backend>, n_in: usize, n_out: usize, seen: Arc<Mutex<Seen>>) -> Self {
        RealTimeStation {
            inner,
            n_in,
            n_out,
            buffer_frames: (BLOCK * (LOOKAHEAD_BLOCKS + 1)) as u64,
            started: None,
            written: 0,
            read: 0,
            last_write: None,
            dry: false,
            seen,
        }
    }

    fn elapsed_frames(&self, now: Instant) -> u64 {
        self.started
            .map(|t| (now.duration_since(t).as_secs_f64() * FS_HZ) as u64)
            .unwrap_or(0)
    }

    /// A clock that has run past everything written has run the buffer dry: the
    /// generation stops there and never resumes.
    fn check(&mut self, now: Instant) {
        if self.started.is_some() && !self.dry && self.elapsed_frames(now) > self.written {
            self.dry = true;
            let since = self
                .last_write
                .map(|t| now.duration_since(t).as_secs_f64() * 1e3)
                .unwrap_or(f64::NAN);
            self.seen
                .lock()
                .unwrap()
                .ran_dry
                .get_or_insert((self.written, since));
        }
    }

    fn queued(&self, now: Instant) -> u64 {
        self.written - self.elapsed_frames(now).min(self.written)
    }

    fn reset(&mut self) {
        self.started = None;
        self.written = 0;
        self.read = 0;
        self.last_write = None;
        self.dry = false;
    }
}

impl Backend for RealTimeStation {
    fn caps(&self) -> Caps {
        let mut c = self.inner.caps();
        c.output_buffer = Some(OutputBufferContract {
            min_lookahead_frames: (BLOCK * LOOKAHEAD_BLOCKS) as u32,
            underrun_policy: UnderrunPolicy::RampDownThenAbort,
        });
        c
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()?;
        self.started = Some(Instant::now());
        self.read = 0;
        Ok(())
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.reset();
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        if let Some(t0) = self.started {
            // The block is there when the clock has acquired it.
            let frames = (out.len() / self.n_in.max(1)).min(BLOCK) as u64;
            let due = t0 + Duration::from_secs_f64((self.read + frames) as f64 / FS_HZ);
            let now = Instant::now();
            if due > now {
                std::thread::sleep(due - now);
            }
        }
        let r = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = r {
            self.read += n as u64;
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let now = Instant::now();
        self.check(now);
        if self.dry {
            return Ok(0);
        }
        let space = self.buffer_frames - self.queued(now).min(self.buffer_frames);
        let n = (drive.len() / self.n_out).min(space as usize);
        if n == 0 {
            return Ok(0);
        }
        let took = self.inner.write_drive(&drive[..n * self.n_out])?;
        assert_eq!(took, n, "the simulator's queue is sized never to refuse");
        if self.started.is_some() {
            if let Some(last) = self.last_write {
                let gap = now.duration_since(last).as_secs_f64() * 1e3;
                let mut s = self.seen.lock().unwrap();
                s.longest_gap_ms = s.longest_gap_ms.max(gap);
            }
        }
        self.last_write = Some(now);
        self.written += n as u64;
        Ok(n)
    }
    fn output_space(&mut self) -> Option<usize> {
        let now = Instant::now();
        self.check(now);
        if self.dry {
            return Some(0);
        }
        Some((self.buffer_frames - self.queued(now).min(self.buffer_frames)) as usize)
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.reset();
        self.inner.emergency_stop()
    }
}

/// The bench's 4 by 4 test: 2048 points, 16 frames a loop at 50% overlap.
fn bench_service(seen: Arc<Mutex<Seen>>) -> MimoRandomService {
    let grid = Grid {
        fs_hz: FS_HZ,
        nfft: 2048,
        band_hz: (160.0, 1600.0),
    };
    let p = StandardPlant::Modal4x4.build();
    let (mut cfg, table) = physical_config(&p, &grid, 0.5);
    cfg.estimation.frames_per_loop = 16;
    cfg.estimation.overlap = 0.5;
    cfg.identification.noise_frames = 16;
    cfg.identification.frames = 32;
    let sim = SimConfig::new()
        .sample_rate_hz(FS_HZ)
        .plant(p.model.clone())
        .noise_level(1e-4)
        .shared_clock(true)
        .seed(0x51_4D_00)
        // Deep enough that the simulator never refuses what the modelled buffer took.
        .output_buffer_frames(1 << 16)
        .build();
    let station = RealTimeStation::new(Box::new(sim), 4, 4, seen);
    let mut loop_cfg = grid.loop_config();
    loop_cfg.block_frames = BLOCK;
    MimoRandomService::new(
        cfg,
        table,
        loop_cfg,
        Box::new(station),
        StationClass::HertzforgeSim,
        data_root("output-seams"),
    )
    .expect("the service builds")
}

#[test]
#[cfg_attr(debug_assertions, ignore)]
fn identification_keeps_a_real_time_output_fed_across_every_seam() {
    let seen = Arc::new(Mutex::new(Seen::default()));
    let mut svc = bench_service(seen.clone());
    svc.start().expect("feasibility and arm");
    svc.run_noise_floor().expect("the noise floor");
    assert_eq!(svc.state(), MimoState::SysId, "{:?}", svc.trip());
    let r = svc.run_identification();
    let s = seen.lock().unwrap().clone();
    let coverage_ms = (BLOCK * (LOOKAHEAD_BLOCKS + 1)) as f64 / FS_HZ * 1e3;
    eprintln!(
        "longest host gap between accepted drive writes {:.1} ms against a {coverage_ms:.0} ms \
         buffer; ran dry (frames generated, ms since the last write): {:?}",
        s.longest_gap_ms, s.ran_dry
    );
    assert!(
        r.is_ok() && svc.trip().is_none() && svc.state() == MimoState::Gate,
        "identification ended {:?} in {:?} with trip {:?}; the output ran dry (frames \
         generated, ms since the last write): {:?}",
        r,
        svc.state(),
        svc.trip(),
        s.ran_dry
    );
    assert!(s.ran_dry.is_none(), "{:?}", s.ran_dry);
}

/// Run the closed loop on the real-time station with `host_ms` of extra work
/// between loops (the bench laptop's 4 by 4 loop took 60 to 400 ms there), and
/// say what the output did.
fn closed_loop_with_slow_host(feed: bool, host_ms: u64) -> (MimoRandomService, Seen) {
    let seen = Arc::new(Mutex::new(Seen::default()));
    let mut svc = bench_service(seen.clone());
    svc.set_gap_feed(Some(feed));
    svc.start().expect("feasibility and arm");
    svc.run_noise_floor().expect("the noise floor");
    svc.run_identification().expect("the identification");
    assert_eq!(svc.state(), MimoState::Gate, "{:?}", svc.trip());
    svc.proceed().expect("past the gate");
    assert_eq!(svc.state(), MimoState::Predict, "{:?}", svc.trip());
    svc.proceed().expect("past the prediction");
    let mut loops = 0;
    while svc.state().is_running() && loops < 6 {
        if svc.loop_tick().is_err() {
            break;
        }
        loops += 1;
        std::thread::sleep(Duration::from_millis(host_ms));
    }
    let s = seen.lock().unwrap().clone();
    (svc, s)
}

/// The defect this guards (cDAQ loopback, 2026-12-13): the work between two
/// control loops outlasts the output buffer and the generation stops. With the
/// gap feed the output is written through the whole of that work.
#[test]
#[cfg_attr(debug_assertions, ignore)]
fn the_closed_loop_keeps_a_real_time_output_fed_through_slow_loops() {
    let (svc, s) = closed_loop_with_slow_host(true, 250);
    eprintln!(
        "fed: longest host gap between accepted drive writes {:.1} ms; ran dry: {:?}; \
         {} loops",
        s.longest_gap_ms,
        s.ran_dry,
        svc.loop_count()
    );
    assert!(svc.trip().is_none(), "{:?}", svc.trip());
    assert!(svc.loop_count() >= 6, "six loops ran: {}", svc.loop_count());
    assert!(s.ran_dry.is_none(), "the output ran dry: {:?}", s.ran_dry);
    let coverage_ms = (BLOCK * (LOOKAHEAD_BLOCKS + 1)) as f64 / FS_HZ * 1e3;
    assert!(
        s.longest_gap_ms < coverage_ms,
        "no write gap reaches the {coverage_ms:.0} ms buffer: {:.1} ms",
        s.longest_gap_ms
    );
    assert!(
        !svc.log()
            .events()
            .iter()
            .any(|e| format!("{e:?}").contains("outlasted the drive fed")),
        "no silence was played between loops"
    );
}

/// The same run without the feed runs the output dry: the test above can fail.
#[test]
#[cfg_attr(debug_assertions, ignore)]
fn without_the_gap_feed_a_slow_loop_runs_the_output_dry() {
    let (_svc, s) = closed_loop_with_slow_host(false, 250);
    assert!(
        s.ran_dry.is_some(),
        "250 ms between loops with nothing feeding a 60 ms buffer must run it dry"
    );
}
