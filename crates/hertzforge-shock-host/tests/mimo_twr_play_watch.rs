//! The watch on the multi-drive fire: each block of inputs handed to a callback
//! as the device delivers it, on its own thread, able to end the play through the
//! emergency stop.
//!
//! Every test runs on the plain simulator, which runs faster than real time:
//! the firer itself holds the play to its watch, so no test paces the station.
//! The structure is a flat, unit-gain FRF structure that routes each drive to
//! one input and nothing else, so it is a pure delay (the FRF's partition
//! latency plus any transport delay) and each input row is its drive, shifted:
//! where a drive is, and when it reaches zero, is read straight off the inputs,
//! on every drive at once.
//!
//! The station is wrapped so a test can see what it was given (the frames
//! written after the start, the stops and emergency stops) and, where a test
//! needs it, can fail a read or its emergency stop.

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
use std::sync::{mpsc, Arc, Mutex};
use std::time::{Duration, Instant};

const FS: f64 = 8192.0;
const QUIET: usize = 64;
/// The FRF structure's partition: its latency in frames.
const STRUCTURE_DELAY: usize = 32;
/// The firer's block at `FS` (`hertzforge_hal::default_block_frames`).
const BLOCK: usize = 128;
/// The simulator's emergency ramp: 0.99 a frame until under 1e-4, then exactly 0.
const RAMP_FRAMES: usize = 917;
/// The blocks a play may run ahead of its watch at the default budget:
/// ceil(100 ms x 8192 Hz / 128).
const DEFAULT_AHEAD: usize = 7;
/// A drive below this is zero (the FRF's round-off is near 1e-16).
const ZERO: f64 = 1e-9;
/// How long a test waits on another thread before it gives up, so a defect
/// fails the test instead of hanging it.
const SAFETY: Duration = Duration::from_secs(20);
/// What the stopping watches cost a block: sixteen times faster than a real
/// station at `FS` needs (15.6 ms a block), and slower than the simulator
/// delivers, so a play the firer did not hold to its watch would outrun it.
const WATCH_COST: Duration = Duration::from_millis(1);
/// The output cover most tests declare: the simulator's whole 4096-frame
/// buffer, so the station can cover any hold up to (4096 - 128) / 8192 s,
/// 484 ms, and the default budget is the budget used.
const AMPLE_COVER: u32 = 4096;
/// A small output cover, three blocks (as a station that keeps two blocks of
/// lookahead and one in flight): a hold of at most (384 - 128) / 8192 s,
/// 31.25 ms.
const SMALL_COVER: u32 = 384;

/// The frames the firer states a stop may cost on the simulator, counted from
/// the last frame of the block the watch stopped on: the blocks read ahead
/// while the watch decided, then the simulator's emergency ramp (its queue is
/// ramped with it, so it adds nothing).
fn stated_stop_frames(ahead_blocks: usize) -> usize {
    (ahead_blocks - 1) * BLOCK + RAMP_FRAMES
}

/// A block as a watch saw it: its first record frame, and each slot's frames.
type SeenBlock = (i64, Vec<Vec<f64>>);
/// One input slot's frames as a watch saw them: (record frame, value).
type SlotFrames = Vec<(i64, f64)>;

// ---------------------------------------------------------------------------
// The station
// ---------------------------------------------------------------------------

#[derive(Default, Debug)]
struct Log {
    running: bool,
    reads: usize,
    frames_read: usize,
    starts: usize,
    written_after_start: usize,
    stops: usize,
    emergency_stops: usize,
    /// Every drive sample the station accepted, in order.
    accepted: Vec<f32>,
    /// When, after the start, each write was offered and the play was
    /// stopped: the gaps between them are how long the output went unfed.
    drive_times: Vec<Instant>,
}

impl Log {
    /// The longest the output went without a write after the start.
    fn longest_unfed(&self) -> Duration {
        self.drive_times
            .windows(2)
            .map(|w| w[1] - w[0])
            .max()
            .unwrap_or_default()
    }
}

/// A read that fails: on read `at` of a play, the station says it has entered
/// the read, waits for `release`, then fails the read.
struct ReadFault {
    at: usize,
    entered: Arc<AtomicBool>,
    release: Arc<AtomicBool>,
}

/// The simulator behind a shared handle, so a test can keep its clock running
/// after the fire has returned.
#[derive(Clone)]
struct Station {
    sim: Arc<Mutex<SimBackend>>,
    log: Arc<Mutex<Log>>,
    read_fault: Option<Arc<ReadFault>>,
    /// The emergency stop fails, without touching the simulator.
    fail_emergency_stop: bool,
    /// The station declares no output cover (no output buffer contract).
    no_cover: bool,
}

impl Station {
    fn new(sim: SimBackend) -> Self {
        Station {
            sim: Arc::new(Mutex::new(sim)),
            log: Arc::new(Mutex::new(Log::default())),
            read_fault: None,
            fail_emergency_stop: false,
            no_cover: false,
        }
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

    fn take_log(&self) -> Log {
        std::mem::take(&mut *self.log.lock().unwrap())
    }
}

/// Wait for `flag`, at most [`SAFETY`].
fn wait_for(flag: &AtomicBool) {
    let t0 = Instant::now();
    while !flag.load(Ordering::SeqCst) && t0.elapsed() < SAFETY {
        std::thread::sleep(Duration::from_micros(200));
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
        log.starts += 1;
        log.drive_times = vec![Instant::now()];
        log.reads = 0;
        log.frames_read = 0;
        self.sim.lock().unwrap().start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        let mut log = self.log.lock().unwrap();
        if log.running {
            log.stops += 1;
            log.drive_times.push(Instant::now());
        }
        log.running = false;
        self.sim.lock().unwrap().stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let n = self.log.lock().unwrap().reads;
        if let Some(fault) = self.read_fault.as_ref() {
            if n == fault.at {
                fault.entered.store(true, Ordering::SeqCst);
                wait_for(&fault.release);
                // Long enough for the watch's answer, given the moment before
                // this, to be recorded.
                std::thread::sleep(Duration::from_millis(100));
                return Err(HalError::Io("a read fault, injected by the test".into()));
            }
        }
        let r = self.sim.lock().unwrap().read_input(out)?;
        if let InputRead::Frames(f) = r {
            let mut log = self.log.lock().unwrap();
            log.reads += 1;
            log.frames_read += f;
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
            log.drive_times.push(Instant::now());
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
        if log.running {
            log.drive_times.push(Instant::now());
        }
        if self.fail_emergency_stop {
            return Err(HalError::Io(
                "an emergency stop fault, injected by the test".into(),
            ));
        }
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
    structure_with_cover(route, transport, AMPLE_COVER)
}

/// [`structure`] on a station that declares `cover` frames of output
/// lookahead.
fn structure_with_cover(route: &[usize], transport: usize, cover: u32) -> SimBackend {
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
        .min_lookahead_frames(cover)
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
/// `stop_at`, and says stop there.
fn stopping_at(stop_at: i64, lag: usize) -> InputWatch {
    InputWatch::new(lag, move |b| {
        std::thread::sleep(WATCH_COST);
        let last = b.first_frame() + b.frames() as i64 - 1;
        if last >= stop_at {
            WatchVerdict::Stop(format!("envelope at frame {stop_at}"))
        } else {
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

/// Run the clock on after a shot the watch stopped, and measure when every
/// drive reached zero.
fn measure_stop(station: &Station, shot: &WatchedShot, r: &[usize]) -> StopMeasure {
    let after = station.run_on(4 * RAMP_FRAMES, r.len());
    let rows = join(&shot.rows.rows, &after);
    let drives = drives_seen(&rows, r, STRUCTURE_DELAY);
    let judged_at = match &shot.end {
        WatchEnd::Stopped { at_frame, .. } | WatchEnd::Failed { at_frame, .. } => *at_frame,
        other => panic!("the watch did not end the play: {other:?}"),
    };
    // The station's clock when the watch last judged: the input frame it read.
    let judged_clock = (QUIET + STRUCTURE_DELAY) as i64 + judged_at;
    let z = zero_from(&drives);
    StopMeasure {
        judged_at,
        latency: (z as i64 - (judged_clock + 1)).max(0) as usize,
        drives_after_fire: z,
    }
}

/// A watch stop past frame 1000 of an 8000-frame record, on `n` drives.
fn assert_stop_mid_play(n: usize) {
    let len = 8000;
    let rec = record(n, len);
    let stop_at = 1000;
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let shot = f
        .fire_rows_watched(
            &rec,
            n,
            &mut FireControl::none(),
            stopping_at(stop_at, STRUCTURE_DELAY),
        )
        .unwrap();
    let log = station.take_log();
    let m = measure_stop(&station, &shot, &r);
    let stated = stated_stop_frames(shot.ahead_blocks);
    println!(
        "{n} drives: the watch judged up to record frame {}; every drive at zero {} frames \
         later (stated {stated}, {} blocks ahead); {} frames captured of {}; {} queued at the \
         stop",
        m.judged_at,
        m.latency,
        shot.ahead_blocks,
        shot.rows.frames,
        shot.record_frames,
        shot.queued_at_stop
    );
    // On ample cover, the caller's budget is the budget used, as before.
    assert_eq!(shot.effective_budget, Duration::from_millis(100));
    assert_eq!(shot.ahead_blocks, DEFAULT_AHEAD);
    assert!(shot.end.cut_short(), "{:?}", shot.end);
    assert!(m.judged_at >= stop_at && m.judged_at < stop_at + BLOCK as i64);
    // Ended through the emergency stop, not the ramped stop.
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    assert_eq!(shot.fault, None);
    // Every drive at zero within the stated frames, and long before the record
    // would have ended (the drive never rests on its own).
    assert!(
        m.latency <= stated,
        "{n} drives: at zero {} frames after the stop, stated {stated}",
        m.latency
    );
    assert!(m.drives_after_fire < QUIET + len / 2);
    // The rows stop where the play stopped, and each is what was read.
    assert!(shot.rows.frames < shot.record_frames);
    for row in &shot.rows.rows {
        assert_eq!(row.len(), shot.rows.frames);
    }
}

/// Sent when dropped: a watch that holds one says when its thread has let it go.
struct Gone(mpsc::Sender<()>);

impl Drop for Gone {
    fn drop(&mut self) {
        let _ = self.0.send(());
    }
}

/// A panic payload whose own drop panics: the watch's thread catches the
/// first panic, and the second, when it lets the payload go, ends the thread
/// with no answer recorded.
struct Bomb;

impl Drop for Bomb {
    fn drop(&mut self) {
        panic!("the panic payload's own drop panicked");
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
        let plain_log = plain.take_log();

        let watched_station = Station::new(structure(&r, 0));
        let mut f = armed(n, watched_station.clone());
        let seen: Arc<Mutex<Vec<SeenBlock>>> = Arc::default();
        let into = Arc::clone(&seen);
        let watch = InputWatch::new(STRUCTURE_DELAY, move |b| {
            let rows = (0..b.n_inputs()).map(|i| b.row(i).to_vec()).collect();
            into.lock().unwrap().push((b.first_frame(), rows));
            WatchVerdict::Continue
        })
        // Only a guard against a hang: the watch never stops this play, and
        // the hold keeps the play to it, so the budget decides nothing here.
        .with_budget(Duration::from_secs(30));
        let watched = f
            .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
            .unwrap();
        let watched_log = watched_station.take_log();

        // The same shot: every input row, bit for bit, and every drive sample
        // the station was given, in order, with the same teardown.
        assert_eq!(watched.end, WatchEnd::Played);
        assert_eq!(watched.rows, unwatched, "{n} drives");
        assert_eq!(watched.record_frames, unwatched.frames);
        assert_eq!(watched.queued_at_stop, 0);
        assert_eq!(watched.fault, None);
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
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    // Stop on the first block of the record's response.
    let shot = f
        .fire_rows_watched(
            &rec,
            n,
            &mut FireControl::none(),
            stopping_at(0, STRUCTURE_DELAY),
        )
        .unwrap();
    let log = station.take_log();
    assert_eq!(
        f.last_committed_frames(),
        len + 2 * QUIET,
        "the whole shot was committed before the start"
    );
    assert_eq!(log.written_after_start, 0, "nothing was streamed");
    assert!(shot.end.cut_short(), "{:?}", shot.end);
    let m = measure_stop(&station, &shot, &r);
    let stated = stated_stop_frames(shot.ahead_blocks);
    println!(
        "stop in the committed part: judged up to record frame {}; every drive at zero {} \
         frames later (stated {stated}); {} frames were still queued at the stop",
        m.judged_at, m.latency, shot.queued_at_stop
    );
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    assert!(m.latency <= stated, "{} > {stated}", m.latency);
    // The committed drive did not play out: most of it was still queued, and
    // every drive was at zero long before the record's end.
    assert!(shot.queued_at_stop > len / 2, "{}", shot.queued_at_stop);
    assert!(
        m.drives_after_fire < QUIET + len - 1000,
        "{}",
        m.drives_after_fire
    );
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
        // Only a guard against a hang, as above.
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
fn mimo_twr_a_lag_that_leaves_record_frames_unjudged_is_refused_by_name() {
    let n = 2;
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let calls = Arc::new(AtomicUsize::new(0));
    let last_judged = Arc::new(Mutex::new(i64::MIN));
    let watch = |lag: usize| {
        let c = Arc::clone(&calls);
        let last = Arc::clone(&last_judged);
        InputWatch::new(lag, move |b| {
            c.fetch_add(1, Ordering::SeqCst);
            let mut l = last.lock().unwrap();
            *l = (*l).max(b.first_frame() + b.frames() as i64 - 1);
            WatchVerdict::Continue
        })
    };
    let len = 2000;
    let rec = record(n, len);

    // Longer than the quiet lead-out: the response to the record's last frames
    // would arrive after the play has read its last frame.
    match f.fire_rows_watched(&rec, n, &mut FireControl::none(), watch(QUIET + 1)) {
        Err(ServiceError::Fire(m)) => {
            assert!(m.contains("lag") && m.contains("lead-out"), "{m}")
        }
        other => panic!("a lag past the lead-out must be refused: {other:?}"),
    }
    // As long as the record, even inside the lead-out: none of it is judged.
    let short = record(n, 40);
    match f.fire_rows_watched(&short, n, &mut FireControl::none(), watch(40)) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("lag") && m.contains("record"), "{m}"),
        other => panic!("a lag as long as the record must be refused: {other:?}"),
    }
    // Refused before anything was armed or written, and the watch never ran.
    let log = station.take_log();
    assert_eq!((log.starts, log.accepted.len()), (0, 0), "{log:?}");
    assert_eq!(calls.load(Ordering::SeqCst), 0);

    // A lag the length of the lead-out is the longest taken: the watch judges
    // the record's last frame and no frame past it.
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch(QUIET))
        .unwrap();
    assert_eq!(shot.end, WatchEnd::Played);
    assert_eq!(*last_judged.lock().unwrap(), len as i64 - 1);
}

#[test]
fn mimo_twr_a_fast_watch_is_never_late_on_the_plain_simulator() {
    // A watch that takes 1 ms a block, far inside the 15.6 ms a real station
    // takes to deliver one, on a simulator that delivers as fast as it is read:
    // 128 blocks, longer in all than the budget.
    let n = 2;
    let rec = record(n, 2 * FS as usize);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let calls = Arc::new(AtomicUsize::new(0));
    let c = Arc::clone(&calls);
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        std::thread::sleep(WATCH_COST);
        c.fetch_add(1, Ordering::SeqCst);
        WatchVerdict::Continue
    })
    // This tests the hold, not the budget: as long a budget as the station
    // covers (484 ms), so a loaded machine's late wake is not a late watch.
    .with_budget(Duration::from_secs(30));
    let t0 = Instant::now();
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    println!(
        "a 1 ms watch on the plain simulator: {:?} after {:.3} s, {} blocks judged",
        shot.end,
        t0.elapsed().as_secs_f64(),
        calls.load(Ordering::SeqCst)
    );
    let log = station.take_log();
    assert_eq!(shot.end, WatchEnd::Played);
    assert_eq!(shot.rows.frames, shot.record_frames);
    assert_eq!(
        calls.load(Ordering::SeqCst),
        shot.record_frames.div_ceil(BLOCK)
    );
    assert_eq!((log.stops, log.emergency_stops), (1, 0));
}

#[test]
fn mimo_twr_a_slow_watch_ends_the_play_late_holding_the_output_no_longer_than_its_budget() {
    // A watch that never answers one block until the test lets it, against a
    // 400 ms budget: 26 blocks of station time at 8192 Hz.
    let n = 2;
    let rec = record(n, 2 * FS as usize);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let slow_block = 5usize;
    let release = Arc::new(AtomicBool::new(false));
    let held = Arc::clone(&release);
    let mut blocks = 0usize;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        if blocks == slow_block {
            wait_for(&held);
        }
        blocks += 1;
        WatchVerdict::Continue
    })
    .with_budget(Duration::from_millis(400));
    let t0 = Instant::now();
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let fire_s = t0.elapsed().as_secs_f64();
    // The watch is still held: the fire returned without its answer.
    release.store(true, Ordering::SeqCst);
    let log = station.take_log();
    println!(
        "slow watch: {:?}; the station read {} frames ({} blocks ahead); the fire returned \
         after {fire_s:.3} s",
        shot.end, log.frames_read, shot.ahead_blocks
    );
    assert_eq!(shot.ahead_blocks, 26);
    assert_eq!(shot.effective_budget, Duration::from_millis(400));
    match &shot.end {
        WatchEnd::Late {
            at_frame,
            waited,
            cut_short: true,
        } => {
            let first = -((QUIET + STRUCTURE_DELAY) as i64) + (slow_block * BLOCK) as i64;
            assert_eq!(*at_frame, first, "late on the slow block");
            assert!(*waited > Duration::from_millis(400));
        }
        other => panic!("a slow watch must end the play late: {other:?}"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    // The play read on past the slow block until it was the stated number of
    // blocks ahead of it, then held the output there until the budget ended
    // the play: not one block more.
    assert_eq!(shot.rows.frames, (slow_block + shot.ahead_blocks) * BLOCK);
    assert_eq!(log.frames_read, shot.rows.frames);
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
    // A record shorter than the blocks the play may run ahead, and a watch
    // that does not answer its first block until the test lets it.
    let n = 2;
    let rec = record(n, 512);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let release = Arc::new(AtomicBool::new(false));
    let held = Arc::clone(&release);
    let mut first = true;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        if first {
            first = false;
            wait_for(&held);
        }
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    // Returned with the watch still held: it was not waited out.
    release.store(true, Ordering::SeqCst);
    let log = station.take_log();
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
}

#[test]
fn mimo_twr_a_late_watch_is_not_called_again_once_the_fire_has_returned() {
    let n = 2;
    let rec = record(n, 512);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let release = Arc::new(AtomicBool::new(false));
    let held = Arc::clone(&release);
    let calls = Arc::new(AtomicUsize::new(0));
    let counted = Arc::clone(&calls);
    let (gone_tx, gone_rx) = mpsc::channel();
    let gone = Gone(gone_tx);
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        let _held_until_the_thread_lets_go = &gone;
        if counted.fetch_add(1, Ordering::SeqCst) == 0 {
            wait_for(&held);
        }
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    assert!(matches!(shot.end, WatchEnd::Late { .. }), "{:?}", shot.end);
    // Four more blocks were queued for the watch when the fire returned.
    assert!(shot.record_frames.div_ceil(BLOCK) > 1);
    release.store(true, Ordering::SeqCst);
    gone_rx
        .recv_timeout(SAFETY)
        .expect("the watch's thread let its callback go");
    assert_eq!(
        calls.load(Ordering::SeqCst),
        1,
        "the watch was called on the old play's blocks after the fire returned"
    );
}

#[test]
fn mimo_twr_a_watch_that_panics_ends_the_play_through_the_emergency_stop() {
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let mut blocks = 0;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        std::thread::sleep(WATCH_COST);
        blocks += 1;
        if blocks == 4 {
            panic!("a watch fault");
        }
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let log = station.take_log();
    match &shot.end {
        WatchEnd::Failed {
            reason,
            cut_short: true,
            ..
        } => assert!(reason.contains("a watch fault"), "{reason}"),
        other => panic!("{other:?}"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    let m = measure_stop(&station, &shot, &r);
    assert!(m.latency <= stated_stop_frames(shot.ahead_blocks));
}

#[test]
fn mimo_twr_a_watch_thread_gone_without_an_answer_ends_the_play_through_the_emergency_stop() {
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let mut blocks = 0;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        std::thread::sleep(WATCH_COST);
        blocks += 1;
        if blocks == 4 {
            std::panic::panic_any(Bomb);
        }
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let log = station.take_log();
    match &shot.end {
        WatchEnd::Failed {
            reason,
            cut_short: true,
            ..
        } => assert!(reason.contains("without an answer"), "{reason}"),
        other => panic!("a watch thread gone must end the play: {other:?}"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    let m = measure_stop(&station, &shot, &r);
    assert!(m.drives_after_fire < QUIET + 4000);
}

#[test]
fn mimo_twr_the_operator_cancel_on_a_watched_play_is_the_unwatched_cancel() {
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let cancel = Arc::new(AtomicBool::new(false));
    let raise = Arc::clone(&cancel);
    let mut blocks = 0;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        std::thread::sleep(WATCH_COST);
        blocks += 1;
        if blocks == 4 {
            raise.store(true, Ordering::SeqCst);
        }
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
    let log = station.take_log();
    assert_eq!((log.stops, log.emergency_stops), (1, 0), "{log:?}");
}

#[test]
fn mimo_twr_a_fire_after_a_watch_stop_is_refused_until_the_firer_is_armed_again() {
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let shot = f
        .fire_rows_watched(
            &rec,
            n,
            &mut FireControl::none(),
            stopping_at(1000, STRUCTURE_DELAY),
        )
        .unwrap();
    assert!(shot.end.cut_short(), "{:?}", shot.end);
    station.take_log();

    // The next fire, watched or not, is refused by name before the station is
    // touched.
    let refused = |e: Result<(), ServiceError>| match e {
        Err(ServiceError::Fire(m)) => assert!(m.contains("arm"), "{m}"),
        other => panic!("a fire after a watch stop must be refused: {other:?}"),
    };
    refused(f.fire_rows(&rec, n, &mut FireControl::none()).map(|_| ()));
    refused(
        f.fire_rows_watched(
            &rec,
            n,
            &mut FireControl::none(),
            stopping_at(i64::MAX, STRUCTURE_DELAY),
        )
        .map(|_| ()),
    );
    let log = station.take_log();
    assert_eq!((log.starts, log.accepted.len()), (0, 0), "{log:?}");

    // A fresh bring-up, and the firer fires again, whole.
    f.arm().unwrap();
    let rows = f.fire_rows(&rec, n, &mut FireControl::none()).unwrap();
    assert_eq!(rows.frames, 8000 + 2 * QUIET);
    let peak = rows
        .rows
        .iter()
        .flatten()
        .fold(0.0f64, |m, v| m.max(v.abs()));
    assert!(peak > 0.3, "{peak}");
}

#[test]
fn mimo_twr_a_station_fault_after_a_watch_stop_keeps_the_watch_end_and_the_emergency_stop() {
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let mut station = Station::new(structure(&r, 0));
    // Read 20 of the play waits for the watch's stop, then fails.
    let fault = Arc::new(ReadFault {
        at: 20,
        entered: Arc::new(AtomicBool::new(false)),
        release: Arc::new(AtomicBool::new(false)),
    });
    station.read_fault = Some(Arc::clone(&fault));
    let mut f = armed(n, station.clone());
    let stop_block = 17usize;
    let mut blocks = 0usize;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        let this = blocks;
        blocks += 1;
        if this == stop_block {
            // The play is in read 20, three blocks ahead.
            wait_for(&fault.entered);
            fault.release.store(true, Ordering::SeqCst);
            return WatchVerdict::Stop("an envelope, with the station failing".into());
        }
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let log = station.take_log();
    match &shot.end {
        WatchEnd::Stopped {
            at_frame,
            cut_short: true,
            ..
        } => {
            let last = -((QUIET + STRUCTURE_DELAY) as i64) + ((stop_block + 1) * BLOCK) as i64 - 1;
            assert_eq!(*at_frame, last);
        }
        other => panic!("the watch's stop was lost: {other:?}"),
    }
    match &shot.fault {
        Some(m) => assert!(m.contains("injected"), "{m}"),
        None => panic!("the station's fault was not reported"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
}

#[test]
fn mimo_twr_an_emergency_stop_that_fails_falls_back_to_the_stop_and_returns_its_error() {
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let mut station = Station::new(structure(&r, 0));
    station.fail_emergency_stop = true;
    let mut f = armed(n, station.clone());
    match f.fire_rows_watched(
        &rec,
        n,
        &mut FireControl::none(),
        stopping_at(1000, STRUCTURE_DELAY),
    ) {
        Err(ServiceError::Fire(m)) => {
            assert!(
                m.contains("emergency stop") && m.contains("injected"),
                "{m}"
            )
        }
        other => panic!("a failed emergency stop must be returned: {other:?}"),
    }
    // The emergency stop was tried, then the ordinary stop in its place.
    let log = station.take_log();
    assert_eq!((log.emergency_stops, log.stops), (1, 1), "{log:?}");
    // And the firer is left needing a fresh bring-up.
    match f.fire_rows(&rec, n, &mut FireControl::none()) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("arm"), "{m}"),
        other => panic!("{other:?}"),
    }
}

#[test]
fn mimo_twr_the_watch_budget_is_clamped_to_the_station_cover_and_refused_without_one() {
    let n = 2;
    let r = route(n);
    let budget = Duration::from_millis(100);
    // Ample cover: the caller's budget.
    let f = armed(n, Station::new(structure(&r, 0)));
    assert_eq!(f.watch_budget(budget).unwrap(), budget);
    // Three blocks of cover, less one block of margin: 31.25 ms.
    let f = armed(n, Station::new(structure_with_cover(&r, 0, SMALL_COVER)));
    assert_eq!(
        f.watch_budget(budget).unwrap(),
        Duration::from_secs_f64(256.0 / FS)
    );
    assert_eq!(
        f.watch_budget(Duration::from_millis(10)).unwrap(),
        Duration::from_millis(10)
    );
    // One block of cover or less: no hold can be covered, so no watch can be
    // given time to answer; refused by name, before anything is armed.
    let station = Station::new(structure_with_cover(&r, 0, BLOCK as u32));
    let mut f = armed(n, station.clone());
    match f.watch_budget(budget) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("covers"), "{m}"),
        other => panic!("{other:?}"),
    }
    let rec = record(n, 2000);
    match f.fire_rows_watched(
        &rec,
        n,
        &mut FireControl::none(),
        stopping_at(i64::MAX, STRUCTURE_DELAY),
    ) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("covers"), "{m}"),
        other => panic!("a station that covers no hold must be refused: {other:?}"),
    }
    let log = station.take_log();
    assert_eq!((log.starts, log.accepted.len()), (0, 0), "{log:?}");
}

/// A station that declares no output cover at all (no output buffer
/// contract) gives a watch no time to answer: the firer's own budget and
/// its watched fire refuse it by name, and nothing starts or is written.
#[test]
fn mimo_twr_a_station_with_no_output_cover_is_refused_by_the_firer_and_plays_nothing() {
    let n = 2;
    let r = route(n);
    let mut station = Station::new(structure(&r, 0));
    station.no_cover = true;
    let mut f = armed(n, station.clone());
    match f.watch_budget(Duration::from_millis(100)) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("no output cover"), "{m}"),
        other => panic!("a station with no output cover must be refused: {other:?}"),
    }
    let rec = record(n, 2000);
    match f.fire_rows_watched(
        &rec,
        n,
        &mut FireControl::none(),
        stopping_at(i64::MAX, STRUCTURE_DELAY),
    ) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("no output cover"), "{m}"),
        other => panic!("a station with no output cover must be refused: {other:?}"),
    }
    let log = station.take_log();
    assert_eq!((log.starts, log.accepted.len()), (0, 0), "{log:?}");
}

#[test]
fn mimo_twr_a_slow_answer_on_a_small_cover_ends_late_and_at_zero_without_starving_the_output() {
    // An answer of 60 ms, inside the caller's 100 ms budget, on a station
    // whose output covers 46.9 ms: held that long, the output would run dry.
    let n = 2;
    let r = route(n);
    let station = Station::new(structure_with_cover(&r, 0, SMALL_COVER));
    let mut f = armed(n, station.clone());
    let rec = record(n, 8000);
    let slow_block = 10usize;
    let mut blocks = 0usize;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        if blocks == slow_block {
            std::thread::sleep(Duration::from_millis(60));
        }
        blocks += 1;
        WatchVerdict::Continue
    });
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let log = station.take_log();
    let cover = Duration::from_secs_f64(SMALL_COVER as f64 / FS);
    println!(
        "slow answer on a small cover: {:?}; effective budget {:?}, {} blocks ahead; the \
         output went at most {:?} unfed (cover {cover:?})",
        shot.end,
        shot.effective_budget,
        shot.ahead_blocks,
        log.longest_unfed()
    );
    assert_eq!(shot.effective_budget, Duration::from_secs_f64(256.0 / FS));
    assert_eq!(shot.ahead_blocks, 2);
    match &shot.end {
        WatchEnd::Late {
            at_frame,
            cut_short: true,
            ..
        } => {
            let first = -((QUIET + STRUCTURE_DELAY) as i64) + (slow_block * BLOCK) as i64;
            assert_eq!(*at_frame, first, "late on the slow block");
        }
        other => panic!("an answer slower than the cover must end the play late: {other:?}"),
    }
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    // The output was never left unfed for as long as the station covers.
    assert!(
        log.longest_unfed() < cover,
        "the output went {:?} unfed against a {cover:?} cover",
        log.longest_unfed()
    );
    // Every drive at zero within the stated frames.
    let after = station.run_on(4 * RAMP_FRAMES, n);
    let drives = drives_seen(&join(&shot.rows.rows, &after), &r, STRUCTURE_DELAY);
    assert!(zero_from(&drives) <= shot.rows.frames + RAMP_FRAMES);
}

#[test]
fn mimo_twr_the_stop_bound_holds_with_the_effective_budget_on_a_small_cover() {
    let n = 2;
    let r = route(n);
    let station = Station::new(structure_with_cover(&r, 0, SMALL_COVER));
    let mut f = armed(n, station.clone());
    let rec = record(n, 8000);
    let shot = f
        .fire_rows_watched(
            &rec,
            n,
            &mut FireControl::none(),
            stopping_at(1000, STRUCTURE_DELAY),
        )
        .unwrap();
    let log = station.take_log();
    let m = measure_stop(&station, &shot, &r);
    let stated = stated_stop_frames(shot.ahead_blocks);
    println!(
        "small cover: the watch judged up to record frame {}; every drive at zero {} frames \
         later (stated {stated}, {} blocks ahead)",
        m.judged_at, m.latency, shot.ahead_blocks
    );
    // ceil(31.25 ms x 8192 Hz / 128) = 2 blocks: the bound is 128 + 917.
    assert_eq!(shot.ahead_blocks, 2);
    assert_eq!(stated, BLOCK + RAMP_FRAMES);
    assert!(shot.end.cut_short(), "{:?}", shot.end);
    assert_eq!((log.emergency_stops, log.stops), (1, 0), "{log:?}");
    assert!(m.latency <= stated, "{} > {stated}", m.latency);
}

#[test]
fn mimo_twr_an_operator_cancel_ends_the_wait_for_answers_after_a_whole_play() {
    // A short record that plays whole while the watch is held on its first
    // block; the operator cancels as the last block is read.
    let n = 2;
    let rec = record(n, 512);
    let r = route(n);
    let station = Station::new(structure(&r, 0));
    let mut f = armed(n, station.clone());
    let release = Arc::new(AtomicBool::new(false));
    let held = Arc::clone(&release);
    let mut first = true;
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        if first {
            first = false;
            wait_for(&held);
        }
        WatchVerdict::Continue
    })
    .with_budget(Duration::from_secs(30));
    let cancel = Arc::new(AtomicBool::new(false));
    let raise = Arc::clone(&cancel);
    let mut observer = move |done: usize, total: usize| {
        if done == total {
            raise.store(true, Ordering::SeqCst);
        }
    };
    let mut ctl = FireControl::with_cancel(Some(&cancel));
    ctl.observer = Some(&mut observer);
    let t0 = Instant::now();
    let answer = f.fire_rows_watched(&rec, n, &mut ctl, watch);
    let fire_s = t0.elapsed().as_secs_f64();
    release.store(true, Ordering::SeqCst);
    let log = station.take_log();
    println!("cancel after a whole play: returned after {fire_s:.3} s");
    match answer {
        Err(ServiceError::Cancelled { .. }) => {}
        other => panic!("the operator's cancel must end the wait: {other:?}"),
    }
    // The play had parked already; the cancel adds no stop.
    assert_eq!((log.stops, log.emergency_stops), (1, 0), "{log:?}");
}

#[test]
fn mimo_twr_a_watch_is_not_called_after_a_fire_its_station_failed_has_returned() {
    // The station fails a read while the watch is held three blocks behind,
    // with no answer from the watch: the fire returns the station's failure
    // with blocks still queued for the watch and nothing to halt it.
    let n = 2;
    let rec = record(n, 8000);
    let r = route(n);
    let mut station = Station::new(structure(&r, 0));
    let held_block = 5usize;
    station.read_fault = Some(Arc::new(ReadFault {
        at: held_block + 3,
        entered: Arc::new(AtomicBool::new(false)),
        release: Arc::new(AtomicBool::new(true)),
    }));
    let mut f = armed(n, station.clone());
    let release = Arc::new(AtomicBool::new(false));
    let held = Arc::clone(&release);
    let calls = Arc::new(AtomicUsize::new(0));
    let counted = Arc::clone(&calls);
    let (gone_tx, gone_rx) = mpsc::channel();
    let gone = Gone(gone_tx);
    let watch = InputWatch::new(STRUCTURE_DELAY, move |_b| {
        let _held_until_the_thread_lets_go = &gone;
        if counted.fetch_add(1, Ordering::SeqCst) == held_block {
            wait_for(&held);
        }
        WatchVerdict::Continue
    })
    .with_budget(Duration::from_secs(30));
    match f.fire_rows_watched(&rec, n, &mut FireControl::none(), watch) {
        Err(ServiceError::Fire(m)) => assert!(m.contains("injected"), "{m}"),
        other => panic!("the station's failure must be returned: {other:?}"),
    }
    release.store(true, Ordering::SeqCst);
    gone_rx
        .recv_timeout(SAFETY)
        .expect("the watch's thread let its callback go");
    assert_eq!(
        calls.load(Ordering::SeqCst),
        held_block + 1,
        "the watch was called on the failed play's blocks after the fire returned"
    );
}
