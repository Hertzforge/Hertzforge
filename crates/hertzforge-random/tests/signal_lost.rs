//! An amplifier that cuts out for a couple of seconds with the drive on: the run ends about half
//! a second in, the station is stopped, and the article never comes back into a full drive.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable};
use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::{SimBackend, SimConfig};
use hertzforge_random::service::config::{LevelSchedule, RandomTestConfig, RunMode};
use hertzforge_random::service::report::RunState;
use hertzforge_random::service::RandomService;
use hertzforge_random::{LoopConfig, TripKind};
use std::sync::atomic::{AtomicU64, AtomicUsize, Ordering};
use std::sync::Arc;

/// What the test sets and reads on the station: the input frames delivered, the frame the
/// response goes quiet at and the one it comes back at, and the emergency stops.
struct Wire {
    frames: AtomicU64,
    from: AtomicU64,
    to: AtomicU64,
    stops: AtomicUsize,
}

struct CutsOut {
    inner: SimBackend,
    wire: Arc<Wire>,
}

impl Backend for CutsOut {
    fn caps(&self) -> Caps {
        self.inner.caps()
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
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let r = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = r {
            let (w, ch) = (
                &self.wire,
                self.inner.caps().max_input_channels.max(1) as usize,
            );
            let at = w.frames.fetch_add(n as u64, Ordering::Relaxed);
            let quiet = w.from.load(Ordering::Relaxed)..w.to.load(Ordering::Relaxed);
            for (i, frame) in out.chunks_mut(ch).take(n).enumerate() {
                if quiet.contains(&(at + i as u64)) {
                    frame.iter_mut().for_each(|x| *x *= 2e-4);
                }
            }
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.wire.stops.fetch_add(1, Ordering::Relaxed);
        self.inner.emergency_stop()
    }
}

/// A run at full level on a response that cuts out for `quiet_s`; the service at its end, the
/// seconds from the cut to the end of the input, and the emergency stops.
fn run(quiet_s: f64) -> (RandomService, f64, usize) {
    let mut table = ChannelTable::new();
    let mut ctrl = Channel::new(1);
    ctrl.role = ChannelRole::Control;
    ctrl.units = Units::AccelG;
    ctrl.range_max = 1000.0;
    let mut drv = Channel::new(2);
    drv.role = ChannelRole::Drive;
    drv.units = Units::VoltageV;
    table.channels.extend([ctrl, drv]);
    let lc = LoopConfig::demo_default();
    let fs = lc.fs_hz;
    let wire = Arc::new(Wire {
        frames: AtomicU64::new(0),
        from: AtomicU64::new(u64::MAX),
        to: AtomicU64::new(u64::MAX),
        stops: AtomicUsize::new(0),
    });
    let backend = CutsOut {
        inner: SimConfig::new()
            .sample_rate_hz(fs)
            .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
            .noise_level(2e-4)
            .feedthrough(0.35)
            .shared_clock(true)
            .seed(0x105_7516)
            .max_input_channels(1)
            .max_output_channels(1)
            .build(),
        wire: Arc::clone(&wire),
    };
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(20.0, 0.01));
    bt.push(BreakpointRow::psd(2000.0, 0.01));
    let mut cfg = RandomTestConfig::siso(bt, 1);
    cfg.schedule = LevelSchedule {
        mode: RunMode::Auto,
        start_db: -6.0,
        table_db: vec![-6.0, 0.0],
        dwell_s: vec![2.0, 0.0],
    };
    cfg.full_level_duration_s = 10.0;
    cfg.level_ramp_s = 1.0;
    cfg.shutdown_ramp_s = 1.0;
    let mut s = RandomService::new(
        cfg,
        table,
        lc,
        Box::new(backend),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        Some(std::env::temp_dir().join("hertzforge-signal-lost")),
    )
    .expect("service builds");
    s.set_review_after_sysid(false);
    s.assess_feasibility().expect("feasibility");
    s.arm().expect("arm");
    s.run_sysid(3).expect("sysid");
    assert!(s.coherence_gate().expect("gate"));
    let (mut full, mut cut) = (0, None);
    while s.loop_tick().expect("tick") {
        full += u32::from(s.schedule_level_db().abs() < 1e-9);
        if full == 4 && cut.is_none() {
            // In the middle of a loop.
            let from = wire.frames.load(Ordering::Relaxed) + (0.3 * fs) as u64;
            wire.to
                .store(from + (quiet_s * fs) as u64, Ordering::Relaxed);
            wire.from.store(from, Ordering::Relaxed);
            cut = Some(from);
        }
    }
    let heard = wire.frames.load(Ordering::Relaxed) - cut.expect("it reached full level");
    let stops = wire.stops.load(Ordering::Relaxed);
    (s, heard as f64 / fs, stops)
}

#[test]
fn a_control_signal_lost_with_the_drive_on_ends_the_run_in_about_half_a_second() {
    let (s, after_s, stops) = run(2.0);
    assert_eq!(s.state(), RunState::Aborted);
    let trip = s.trip().expect("a trip");
    let TripKind::SignalLost {
        channel_index,
        level_db,
        seconds,
    } = trip.kind
    else {
        panic!("{trip:?}");
    };
    assert_eq!(channel_index, 1);
    assert!(level_db < -20.0, "{level_db}");
    assert!((seconds - 0.5).abs() < 0.01, "{seconds}");
    assert!(
        (0.45..0.65).contains(&after_s),
        "stopped {after_s:.2} s after the cut"
    );
    assert!(stops >= 1, "the station was stopped at once");
}

#[test]
fn a_signal_that_blinks_and_a_run_that_ends_by_itself_are_not_lost() {
    let (s, _, stops) = run(0.2);
    assert!(s.trip().is_none(), "{:?}", s.trip());
    assert_eq!(stops, 0);
}
