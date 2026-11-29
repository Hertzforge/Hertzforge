//! The watch on the multi-drive fire: each block of inputs handed to a callback
//! as the device delivers it, on its own thread, able to end the play through the
//! emergency stop.
//!
//! Every test runs on the simulator. The structure is a flat, unit-gain FRF structure
//! that routes each drive to one input and nothing else, so it is a pure delay
//! (the FRF's partition latency plus any transport delay) and each input row is
//! its drive, shifted: where a drive is, and when it reaches zero, is read
//! straight off the inputs, on every drive at once.
//!
//! The station is wrapped so a test can see what it was given (the frames written
//! after the start, the stops and emergency stops) and, where a test needs it,
//! can run its clock in step with the watch (a gate: a watch that keeps up, so
//! the stop latency is the firer's own) or at the wall clock (a device that keeps
//! real time, for the budget).

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::{FrfPlant, MatrixStack, PlantModel, SimBackend, SimConfig, C64};
use hertzforge_module_abi::StationClass;
use hertzforge_shock_host::service::firer::{
    FireControl, InputWatch, WatchEnd, WatchVerdict, WatchedShot,
};
use hertzforge_shock_host::{BackendPulseFirer, PulseFirer, ServiceError};
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};

const FS: f64 = 8192.0;
const QUIET: usize = 64;
/// The FRF structure's partition: its latency in frames.
const STRUCTURE_DELAY: usize = 32;
/// The firer's block at `FS` (`hertzforge_hal::default_block_frames`).
const BLOCK: usize = 128;
/// The simulator's emergency ramp: 0.99 a frame until under 1e-4, then exactly 0.
const RAMP_FRAMES: usize = 917;
/// The stop latency this firer states for a watch that keeps up: one block
/// more read while the watch decides, then the station's emergency ramp.
const STATED_STOP_FRAMES: usize = BLOCK + RAMP_FRAMES;
/// A drive below this is zero (the FRF's round-off is near 1e-16).
const ZERO: f64 = 1e-9;

/// A block as a watch saw it: its first record frame, and each slot's frames.
type SeenBlock = (i64, Vec<Vec<f64>>);
/// One input slot's frames as a watch saw them: (record frame, value).
type SlotFrames = Vec<(i64, f64)>;

// ---------------------------------------------------------------------------
// The station
// ---------------------------------------------------------------------------

/// Runs the station's clock in step with a watch: read `n` of a play waits until
/// the watch has answered `n` blocks. A watch that has said stop no longer
/// answers, so 50 ms after it does the gate opens for good, by which time the
/// firer has seen the stop.
#[derive(Default)]
struct Gate {
    answered: AtomicUsize,
    stopped_at: Mutex<Option<Instant>>,
}

impl Gate {
    fn answer(&self) {
        self.answered.fetch_add(1, Ordering::SeqCst);
    }

    fn said_stop(&self) {
        *self.stopped_at.lock().unwrap() = Some(Instant::now());
    }

    fn wait_for(&self, n: usize) {
        let t0 = Instant::now();
        loop {
            if self.answered.load(Ordering::SeqCst) >= n {
                return;
            }
            if let Some(at) = *self.stopped_at.lock().unwrap() {
                if at.elapsed() >= Duration::from_millis(50) {
                    return;
                }
            }
            // A safety net so a watch that never answers cannot hang the test:
            // the gate opens for good.
            if t0.elapsed() > Duration::from_secs(2) {
                self.answered.store(usize::MAX / 2, Ordering::SeqCst);
                return;
            }
            std::thread::yield_now();
        }
    }
}

#[derive(Default, Debug)]
struct Log {
    running: bool,
    reads: usize,
    frames_read: usize,
    written_after_start: usize,
    stops: usize,
    emergency_stops: usize,
    /// Every drive sample the station accepted, in order.
    accepted: Vec<f32>,
}

/// The simulator behind a shared handle, so a test can keep its clock running
/// after the fire has returned.
#[derive(Clone)]
struct Station {
    sim: Arc<Mutex<SimBackend>>,
    log: Arc<Mutex<Log>>,
    gate: Option<Arc<Gate>>,
    /// Keep the wall clock: a read returns no sooner than its frames' time.
    real_time: bool,
    started_at: Arc<Mutex<Option<Instant>>>,
}

impl Station {
    fn new(sim: SimBackend) -> Self {
        Station {
            sim: Arc::new(Mutex::new(sim)),
            log: Arc::new(Mutex::new(Log::default())),
            gate: None,
            real_time: false,
            started_at: Arc::new(Mutex::new(None)),
        }
    }

    fn gated(mut self, gate: Arc<Gate>) -> Self {
        self.gate = Some(gate);
        self
    }

    fn real_time(mut self) -> Self {
        self.real_time = true;
        self
    }

    /// Run the clock on for `frames` after the fire: what the inputs read.
    fn run_on(&self, frames: usize, n_inputs: usize) -> Vec<Vec<f64>> {
        let mut rows = vec![Vec::with_capacity(frames); n_inputs];
        let mut buf = vec![0.0f32; BLOCK * n_inputs];
        let mut sim = self.sim.lock().unwrap();
        let mut done = 0;
        while done < frames {
            match sim.read_input(&mut buf).unwrap() {
                InputRead::Frames(n) => {
                    for f in 0..n {
                        for (i, row) in rows.iter_mut().enumerate() {
                            row.push(buf[f * n_inputs + i] as f64);
                        }
                    }
                    done += n;
                }
                other => panic!("the simulator stopped answering: {other:?}"),
            }
        }
        rows
    }
}

impl Backend for Station {
    fn caps(&self) -> Caps {
        self.sim.lock().unwrap().caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.sim.lock().unwrap().open()
    }
    fn close(&mut self) -> Result<(), HalError> {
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
        let mut log = self.log.lock().unwrap();
        log.running = true;
        log.reads = 0;
        log.frames_read = 0;
        *self.started_at.lock().unwrap() = Some(Instant::now());
        self.sim.lock().unwrap().start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        let mut log = self.log.lock().unwrap();
        if log.running {
            log.stops += 1;
        }
        log.running = false;
        self.sim.lock().unwrap().stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let n = self.log.lock().unwrap().reads;
        if let Some(g) = self.gate.as_ref() {
            g.wait_for(n);
        }
        let r = self.sim.lock().unwrap().read_input(out)?;
        if let InputRead::Frames(f) = r {
            let mut log = self.log.lock().unwrap();
            log.reads += 1;
            log.frames_read += f;
            if self.real_time {
                let due = Duration::from_secs_f64(log.frames_read as f64 / FS);
                drop(log);
                if let Some(t0) = *self.started_at.lock().unwrap() {
                    let now = t0.elapsed();
                    if due > now {
                        std::thread::sleep(due - now);
                    }
                }
            }
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let mut sim = self.sim.lock().unwrap();
        let n_drive = sim.n_drive_channels().max(1);
        let accepted = sim.write_drive(drive)?;
        let mut log = self.log.lock().unwrap();
        if log.running {
            log.written_after_start += accepted;
        }
        log.accepted.extend_from_slice(&drive[..accepted * n_drive]);
        Ok(accepted)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.sim.lock().unwrap().output_space()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.sim.lock().unwrap().poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        let mut log = self.log.lock().unwrap();
        log.emergency_stops += 1;
        log.running = false;
        self.sim.lock().unwrap().emergency_stop()
    }
}

/// A table of `n` Control rows (indices 0..n) followed by `n` Drive rows.
fn table(n: usize) -> ChannelTable {
    let mut t = ChannelTable::new();
    for i in 0..n {
        let mut c = Channel::new(i as u32);
        c.role = ChannelRole::Control;
        t.channels.push(c);
    }
    for d in 0..n {
        let mut c = Channel::new((n + d) as u32);
        c.role = ChannelRole::Drive;
        c.units = Units::VoltageV;
        t.channels.push(c);
    }
    t
}

/// Drive `d` reaches input `route(n)[d]`: a fixed shuffle, so a row that is not
/// where it should be shows.
fn route(n: usize) -> Vec<usize> {
    (0..n).map(|d| (d * 5 + 3) % n).collect()
}

/// A flat, unit-gain structure where drive `d` reaches input `route[d]` and
/// nothing else, `transport` frames late on top of the FRF's own partition: a
/// pure delay of `STRUCTURE_DELAY + transport` frames.
fn structure(route: &[usize], transport: usize) -> SimBackend {
    let n = route.len();
    let lines = 257;
    let mut stack = MatrixStack::zeros(lines, n, n);
    for line in 0..lines {
        for (d, &i) in route.iter().enumerate() {
            stack.set(line, i, d, C64::new(1.0, 0.0));
        }
    }
    let mut frf = FrfPlant::new(stack, FS / 2.0 / (lines - 1) as f64);
    frf.block_frames = STRUCTURE_DELAY;
    frf.transport_delay_samples = transport;
    SimConfig::new()
        .sample_rate_hz(FS)
        .noise_level(0.0)
        .shared_clock(true)
        .max_input_channels(64)
        .max_output_channels(64)
        .plant(PlantModel::Frf(frf))
        .build()
}

fn armed(n: usize, station: Station) -> BackendPulseFirer<Station> {
    let mut f = BackendPulseFirer::new(station, table(n), StationClass::HertzforgeSim)
        .unwrap()
        .with_quiet_frames(QUIET);
    f.arm().unwrap();
    assert_eq!(f.block_frames(), BLOCK);
    f
}

/// `len` frames on `n` drives, interleaved, never at rest: two sines per drive,
/// at frequencies and levels of their own.
fn record(n: usize, len: usize) -> Vec<f64> {
    let mut rec = vec![0.0; n * len];
    for k in 0..len {
        let t = k as f64 / FS;
        for d in 0..n {
            let f1 = 37.0 + 11.0 * d as f64;
            let f2 = 301.0 + 23.0 * d as f64;
            rec[k * n + d] = 0.3 * (std::f64::consts::TAU * f1 * t).sin()
                + 0.2 * (std::f64::consts::TAU * f2 * t + 0.4).cos()
                + 0.05;
        }
    }
    rec
}

/// `len` frames on `n` drives of a fixed pseudo-random sequence, so a shift of
/// one frame is plain.
fn noise(n: usize, len: usize) -> Vec<f64> {
    let mut s: u64 = 0x9e37_79b9_7f4a_7c15;
    (0..n * len)
        .map(|_| {
            s = s
                .wrapping_mul(6_364_136_223_846_793_005)
                .wrapping_add(1_442_695_040_888_963_407);
            ((s >> 11) as f64 / (1u64 << 53) as f64) - 0.5
        })
        .collect()
}

/// Each drive's frames as its input row read them, delay taken off: the drive
/// the structure was given, frame by frame from the start of the shot.
fn drives_seen(rows: &[Vec<f64>], route: &[usize], delay: usize) -> Vec<Vec<f64>> {
    route
        .iter()
        .map(|&i| rows[i].iter().skip(delay).copied().collect())
        .collect()
}

/// The first shot frame from which every drive stays at zero.
fn zero_from(drives: &[Vec<f64>]) -> usize {
    drives
        .iter()
        .map(|d| d.iter().rposition(|v| v.abs() > ZERO).map_or(0, |p| p + 1))
        .max()
        .unwrap_or(0)
}

fn join(a: &[Vec<f64>], b: &[Vec<f64>]) -> Vec<Vec<f64>> {
    a.iter()
        .zip(b)
        .map(|(x, y)| x.iter().chain(y).copied().collect())
        .collect()
}

/// A watch that answers continue until the block holding record frame
/// `stop_at`, says stop there, and tells the gate as it goes.
fn stopping_at(stop_at: i64, gate: Arc<Gate>, lag: usize) -> InputWatch {
    InputWatch::new(lag, move |b| {
        let last = b.first_frame() + b.frames() as i64 - 1;
        if last >= stop_at {
            gate.said_stop();
            WatchVerdict::Stop(format!("envelope at frame {stop_at}"))
        } else {
            gate.answer();
            WatchVerdict::Continue
        }
    })
}

/// What a stop measured: the frame the watch last judged, and how many frames
/// the station clocked after it before every drive was at zero.
struct StopMeasure {
    judged_at: i64,
    latency: usize,
    drives_after_fire: usize,
}

/// Fire `rec` on `n` drives with a watch that stops at record frame `stop_at`,
/// run the clock on, and measure when every drive reached zero.
fn stop_mid_play(n: usize, rec: &[f64], stop_at: i64) -> (WatchedShot, StopMeasure, Log) {
    let gate = Arc::new(Gate::default());
    let r = route(n);
    let station = Station::new(structure(&r, 0)).gated(Arc::clone(&gate));
    let mut f = armed(n, station.clone());
    let shot = f
        .fire_rows_watched(
            rec,
            n,
            &mut FireControl::none(),
            stopping_at(stop_at, gate, STRUCTURE_DELAY),
        )
        .unwrap();
    let after = station.run_on(4 * RAMP_FRAMES, n);
    let rows = join(&shot.rows.rows, &after);
    let drives = drives_seen(&rows, &r, STRUCTURE_DELAY);
    let judged_at = match &shot.end {
        WatchEnd::Stopped { at_frame, .. } => *at_frame,
        other => panic!("the watch's stop did not end the play: {other:?}"),
    };
    // The station's clock when the watch last judged: the input frame it read.
    let judged_clock = (QUIET + STRUCTURE_DELAY) as i64 + judged_at;
    let z = zero_from(&drives);
    let latency = (z as i64 - (judged_clock + 1)).max(0) as usize;
    let log = std::mem::take(&mut *station.log.lock().unwrap());
    (
        shot,
        StopMeasure {
            judged_at,
            latency,
            drives_after_fire: z,
        },
        log,
    )
}

fn assert_stop_mid_play(n: usize) {
    let len = 16 * 1024;
    let rec = record(n, len);
    let stop_at = 6000;
    let (shot, m, log) = stop_mid_play(n, &rec, stop_at);
    println!(
        "{n} drives: the watch judged up to record frame {}; every drive at zero {} frames \
         later (stated {STATED_STOP_FRAMES}); {} frames captured of {}; {} queued at the stop",
        m.judged_at, m.latency, shot.rows.frames, shot.record_frames, shot.queued_at_stop
    );
    assert!(shot.end.cut_short(), "{:?}", shot.end);
    assert!(m.judged_at >= stop_at && m.judged_at < stop_at + BLOCK as i64);
    // Ended through the emergency stop, not the ramped stop.
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    // Every drive at zero within the stated frames, and long before the record
    // would have ended (the drive never rests on its own).
    assert!(
        m.latency <= STATED_STOP_FRAMES,
        "{n} drives: at zero {} frames after the stop, stated {STATED_STOP_FRAMES}",
        m.latency
    );
    assert!(m.drives_after_fire < QUIET + len / 2);
    // The rows stop where the play stopped, and each is what was read.
    assert!(shot.rows.frames < shot.record_frames);
    for row in &shot.rows.rows {
        assert_eq!(row.len(), shot.rows.frames);
    }
}

// ---------------------------------------------------------------------------
// The safety tests
// ---------------------------------------------------------------------------

#[test]
fn mimo_twr_a_watch_stop_mid_play_ends_two_drives_at_zero_within_the_stated_frames() {
    assert_stop_mid_play(2);
}

#[test]
fn mimo_twr_a_watch_stop_mid_play_ends_twelve_drives_at_zero_within_the_stated_frames() {
    assert_stop_mid_play(12);
}

#[test]
fn mimo_twr_a_watch_that_never_fires_changes_nothing_sample_for_sample() {
    for n in [2usize, 12] {
        let len = 10_000;
        let rec = record(n, len);
        let r = route(n);

        let plain = Station::new(structure(&r, 0));
        let mut f = armed(n, plain.clone());
        let unwatched = f.fire_rows(&rec, n, &mut FireControl::none()).unwrap();
        let plain_log = std::mem::take(&mut *plain.log.lock().unwrap());

        let watched_station = Station::new(structure(&r, 0));
        let mut f = armed(n, watched_station.clone());
        let seen: Arc<Mutex<Vec<SeenBlock>>> = Arc::default();
        let into = Arc::clone(&seen);
        let watch = InputWatch::new(STRUCTURE_DELAY, move |b| {
            let rows = (0..b.n_inputs()).map(|i| b.row(i).to_vec()).collect();
            into.lock().unwrap().push((b.first_frame(), rows));
            WatchVerdict::Continue
        })
        // The simulator runs faster than real time; a long budget keeps a
        // loaded test machine from ending this play late.
        .with_budget(Duration::from_secs(30));
        let watched = f
            .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
            .unwrap();
        let watched_log = std::mem::take(&mut *watched_station.log.lock().unwrap());

        // The same shot: every input row, bit for bit, and every drive sample
        // the station was given, in order, with the same teardown.
        assert_eq!(watched.end, WatchEnd::Played);
        assert_eq!(watched.rows, unwatched, "{n} drives");
        assert_eq!(watched.record_frames, unwatched.frames);
        assert_eq!(watched.queued_at_stop, 0);
        assert_eq!(watched_log.accepted, plain_log.accepted, "{n} drives");
        assert_eq!(
            watched_log.written_after_start,
            plain_log.written_after_start
        );
        assert_eq!(
            (watched_log.stops, watched_log.emergency_stops),
            (plain_log.stops, plain_log.emergency_stops)
        );
        assert_eq!((plain_log.stops, plain_log.emergency_stops), (1, 0));

        // And the watch saw every frame once, in order, as it was read, the
        // first at record frame -(lead-in + lag).
        let seen = seen.lock().unwrap();
        let mut next = -((QUIET + STRUCTURE_DELAY) as i64);
        let mut joined = vec![Vec::new(); n];
        for (first, rows) in seen.iter() {
            assert_eq!(*first, next, "{n} drives: a block out of order or missed");
            next += rows[0].len() as i64;
            for (j, row) in joined.iter_mut().zip(rows) {
                j.extend_from_slice(row);
            }
        }
        assert_eq!(
            joined, unwatched.rows,
            "{n} drives: the watch saw other frames"
        );
    }
}

#[test]
fn mimo_twr_a_stop_in_the_committed_part_before_streaming_still_ends_at_zero() {
    // A record the station takes whole before the start: nothing streams.
    let n = 4;
    let len = 3000;
    let rec = record(n, len);
    let gate = Arc::new(Gate::default());
    let r = route(n);
    let station = Station::new(structure(&r, 0)).gated(Arc::clone(&gate));
    let mut f = armed(n, station.clone());
    // Stop on the first block of the record's response.
    let shot = f
        .fire_rows_watched(
            &rec,
            n,
            &mut FireControl::none(),
            stopping_at(0, gate, STRUCTURE_DELAY),
        )
        .unwrap();
    let log = std::mem::take(&mut *station.log.lock().unwrap());
    assert_eq!(
        f.last_committed_frames(),
        len + 2 * QUIET,
        "the whole shot was committed before the start"
    );
    assert_eq!(log.written_after_start, 0, "nothing was streamed");
    let after = station.run_on(4 * RAMP_FRAMES, n);
    let drives = drives_seen(&join(&shot.rows.rows, &after), &r, STRUCTURE_DELAY);
    let judged_at = match &shot.end {
        WatchEnd::Stopped {
            at_frame,
            cut_short: true,
            ..
        } => *at_frame,
        other => panic!("{other:?}"),
    };
    let judged_clock = (QUIET + STRUCTURE_DELAY) as i64 + judged_at;
    let latency = zero_from(&drives) as i64 - (judged_clock + 1);
    println!(
        "stop in the committed part: judged up to record frame {judged_at}; every drive at \
         zero {latency} frames later; {} frames were still queued at the stop",
        shot.queued_at_stop
    );
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    assert!(latency <= STATED_STOP_FRAMES as i64, "{latency}");
    // The committed drive did not play out: most of it was still queued.
    assert!(shot.queued_at_stop > len / 2, "{}", shot.queued_at_stop);
    assert!((zero_from(&drives) as i64) < (QUIET + len / 2) as i64);
}

#[test]
fn mimo_twr_the_watch_sees_frame_k_of_each_input_as_drive_frame_k_on_a_pure_delay() {
    let n = 3;
    let transport = 7;
    let delay = STRUCTURE_DELAY + transport;
    let len = 2000;
    let rec = noise(n, len);
    let r = route(n);

    // Each record frame the watch is given, per input slot.
    let watch_with = |lag: usize| {
        let station = Station::new(structure(&r, transport));
        let mut f = armed(n, station);
        let by_frame: Arc<Mutex<Vec<SlotFrames>>> = Arc::new(Mutex::new(vec![vec![]; n]));
        let into = Arc::clone(&by_frame);
        let watch = InputWatch::new(lag, move |b| {
            let mut s = into.lock().unwrap();
            for (i, slot) in s.iter_mut().enumerate() {
                for (j, &v) in b.row(i).iter().enumerate() {
                    slot.push((b.first_frame() + j as i64, v));
                }
            }
            WatchVerdict::Continue
        })
        .with_budget(Duration::from_secs(30));
        let shot = f
            .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
            .unwrap();
        assert_eq!(shot.end, WatchEnd::Played);
        let s = by_frame.lock().unwrap().clone();
        s
    };
    // The largest |input at record frame k - drive at frame k| over the record.
    let worst = |seen: &[Vec<(i64, f64)>]| {
        let mut w = 0.0f64;
        let mut count = 0;
        for (d, &i) in r.iter().enumerate() {
            for &(k, v) in &seen[i] {
                if (0..len as i64).contains(&k) {
                    w = w.max((v - rec[k as usize * n + d]).abs());
                    count += 1;
                }
            }
        }
        assert_eq!(
            count,
            n * len,
            "every record frame of every input seen once"
        );
        w
    };

    let right = watch_with(delay);
    // The first frame handed over is the lead-in's first, at -(lead-in + lag).
    assert_eq!(right[0][0].0, -((QUIET + delay) as i64));
    let w = worst(&right);
    // f32 on the way out and back in: the drive is quantized to f32 twice.
    assert!(
        w < 1e-6,
        "with the lag stated, frame k is drive frame k: {w}"
    );
    for wrong in [delay - 1, delay + 1] {
        let w = worst(&watch_with(wrong));
        assert!(
            w > 0.1,
            "a lag stated one frame wrong ({wrong}) must not line up: {w}"
        );
    }
}

#[test]
fn mimo_twr_a_slow_watch_ends_the_play_late_without_stalling_the_output() {
    // A station that keeps real time, and a watch that takes 2 s on one block
    // against a 100 ms budget.
    let n = 2;
    let len = 2 * FS as usize;
    let rec = record(n, len);
    let r = route(n);
    let station = Station::new(structure(&r, 0)).real_time();
    let mut f = armed(n, station.clone());
    let slow_block = 5usize;
    let handed: Arc<Mutex<Option<(Instant, usize)>>> = Arc::default();
    let at_handover = Arc::clone(&handed);
    let log_handle = Arc::clone(&station.log);
    let mut blocks = 0usize;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        if blocks == slow_block {
            let read = log_handle.lock().unwrap().frames_read;
            *at_handover.lock().unwrap() = Some((Instant::now(), read));
            std::thread::sleep(Duration::from_secs(2));
        }
        blocks += 1;
        WatchVerdict::Continue
    })
    .with_budget(Duration::from_millis(100));
    let t0 = Instant::now();
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let fire_s = t0.elapsed().as_secs_f64();
    let log = std::mem::take(&mut *station.log.lock().unwrap());
    assert!(
        handed.lock().unwrap().is_some(),
        "the slow block was reached"
    );
    // The slow block is handed over as soon as it is read: after read 6.
    let read_after_slow = log.frames_read - (slow_block + 1) * BLOCK;
    println!(
        "slow watch: {:?}; the station read {read_after_slow} frames while the watch slept \
         (budget 100 ms = {} frames); fire returned after {fire_s:.3} s",
        shot.end,
        (0.1 * FS) as usize
    );
    match &shot.end {
        WatchEnd::Late {
            at_frame,
            waited,
            cut_short: true,
        } => {
            let first = -((QUIET + STRUCTURE_DELAY) as i64) + (slow_block * BLOCK) as i64;
            assert_eq!(*at_frame, first, "late on the slow block");
            assert!(*waited > Duration::from_millis(100));
        }
        other => panic!("a slow watch must end the play late: {other:?}"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    // The output was not held up. The fire returned long before the watch woke
    // (a watch on the play thread would have held it the whole 2 s); the
    // station read on after the slow block was handed over; and, since a paced
    // station never runs ahead of the wall clock, no more than the time the
    // block waited allows, so the late watch was caught at its budget.
    assert!(fire_s < 1.5, "the fire waited on the watch: {fire_s} s");
    let waited_s = match &shot.end {
        WatchEnd::Late { waited, .. } => waited.as_secs_f64(),
        _ => unreachable!(),
    };
    assert!(read_after_slow >= BLOCK, "{read_after_slow} frames");
    assert!(
        read_after_slow as f64 <= waited_s * FS + 2.0 * BLOCK as f64,
        "the station read {read_after_slow} frames in {waited_s} s"
    );
    // Every drive at zero within the ramp of the stop.
    let after = station.run_on(4 * RAMP_FRAMES, n);
    let drives = drives_seen(&join(&shot.rows.rows, &after), &r, STRUCTURE_DELAY);
    let z = zero_from(&drives);
    assert!(
        z <= shot.rows.frames + RAMP_FRAMES,
        "{z} {}",
        shot.rows.frames
    );
}

#[test]
fn mimo_twr_a_watch_late_after_the_record_has_played_is_reported_and_not_waited_out() {
    // The simulator plays this short record in far less than the budget; the
    // watch is still asleep on its first block when it ends.
    let n = 2;
    let rec = record(n, 512);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let mut first = true;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        if first {
            first = false;
            std::thread::sleep(Duration::from_secs(2));
        }
        WatchVerdict::Continue
    })
    .with_budget(Duration::from_millis(100));
    let t0 = Instant::now();
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let fire_s = t0.elapsed().as_secs_f64();
    let log = std::mem::take(&mut *station.log.lock().unwrap());
    match &shot.end {
        WatchEnd::Late {
            at_frame,
            cut_short: false,
            ..
        } => assert_eq!(*at_frame, -((QUIET + STRUCTURE_DELAY) as i64)),
        other => panic!("{other:?}"),
    }
    // The record played whole and was parked as an unwatched one is.
    assert_eq!(shot.rows.frames, shot.record_frames);
    assert_eq!((log.stops, log.emergency_stops), (1, 0));
    assert!(fire_s < 1.0, "the fire waited out the watch: {fire_s} s");
}

#[test]
fn mimo_twr_a_watch_that_panics_ends_the_play_through_the_emergency_stop() {
    let n = 2;
    let rec = record(n, 8000);
    let gate = Arc::new(Gate::default());
    let r = route(n);
    let station = Station::new(structure(&r, 0)).gated(Arc::clone(&gate));
    let mut f = armed(n, station.clone());
    let g = Arc::clone(&gate);
    let mut blocks = 0;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        blocks += 1;
        if blocks == 4 {
            g.said_stop();
            panic!("a watch fault");
        }
        g.answer();
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let log = std::mem::take(&mut *station.log.lock().unwrap());
    match &shot.end {
        WatchEnd::Failed {
            reason,
            cut_short: true,
            ..
        } => assert!(reason.contains("a watch fault"), "{reason}"),
        other => panic!("{other:?}"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    let after = station.run_on(4 * RAMP_FRAMES, n);
    let drives = drives_seen(&join(&shot.rows.rows, &after), &r, STRUCTURE_DELAY);
    assert!(zero_from(&drives) <= shot.rows.frames + RAMP_FRAMES);
}

#[test]
fn mimo_twr_the_operator_cancel_on_a_watched_play_is_the_unwatched_cancel() {
    let n = 2;
    let rec = record(n, 8000);
    let gate = Arc::new(Gate::default());
    let r = route(n);
    let station = Station::new(structure(&r, 0)).gated(Arc::clone(&gate));
    let mut f = armed(n, station.clone());
    let cancel = Arc::new(AtomicBool::new(false));
    let raise = Arc::clone(&cancel);
    let g = Arc::clone(&gate);
    let mut blocks = 0;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        blocks += 1;
        if blocks == 4 {
            raise.store(true, Ordering::SeqCst);
        }
        g.answer();
        WatchVerdict::Continue
    });
    let mut ctl = FireControl::with_cancel(Some(&cancel));
    match f.fire_rows_watched(&rec, n, &mut ctl, watch) {
        Err(ServiceError::Cancelled {
            frames_done,
            frames_expected,
            ..
        }) => {
            assert!(frames_done < frames_expected);
        }
        other => panic!("{other:?}"),
    }
    // The ramped stop, as an operator's cancel always was.
    let log = std::mem::take(&mut *station.log.lock().unwrap());
    assert_eq!((log.stops, log.emergency_stops), (1, 0), "{log:?}");
}

#[test]
fn mimo_twr_a_long_record_at_twelve_drives_plays_whole_under_a_watch() {
    let n = 12;
    let len = 131_072;
    let rec = record(n, len);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let frames_seen = Arc::new(AtomicUsize::new(0));
    let count = Arc::clone(&frames_seen);
    let watch = InputWatch::new(STRUCTURE_DELAY, move |b| {
        count.fetch_add(b.frames(), Ordering::Relaxed);
        WatchVerdict::Continue
    })
    .with_budget(Duration::from_secs(30));
    let t0 = Instant::now();
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    println!(
        "{len} frames at {n} drives under a watch: {:.2} s",
        t0.elapsed().as_secs_f64()
    );
    assert_eq!(shot.end, WatchEnd::Played);
    assert_eq!(shot.rows.frames, len + 2 * QUIET);
    assert_eq!(shot.rows.rows.len(), n);
    assert_eq!(frames_seen.load(Ordering::Relaxed), len + 2 * QUIET);
    // The structure is a pure delay: each input is its drive, shifted.
    let drives = drives_seen(&shot.rows.rows, &r, STRUCTURE_DELAY);
    for (d, seen) in drives.iter().enumerate() {
        for k in (0..len - STRUCTURE_DELAY).step_by(997) {
            let want = rec[k * n + d];
            assert!((seen[QUIET + k] - want).abs() < 1e-6, "drive {d} frame {k}");
        }
    }
}
