//! A long record under a watch: 131 072 frames on twelve drives on the simulator
//! plays whole, the watch sees every frame, and the fire holds what it is
//! expected to hold: the record once as f32 for the device, every input row as
//! f64, and the watch's pool. Its own test binary, because it counts every
//! allocation the process makes while the fire runs.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::{FrfPlant, MatrixStack, PlantModel, SimConfig, C64};
use hertzforge_module_abi::StationClass;
use hertzforge_shock_host::service::firer::{FireControl, InputWatch, WatchEnd, WatchVerdict};
use hertzforge_shock_host::{BackendPulseFirer, PulseFirer};
use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};

/// The system allocator, counting the bytes held now and the most held since
/// the last reset.
struct Counting;

static HELD: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        let p = unsafe { System.alloc(layout) };
        if !p.is_null() {
            let now = HELD.fetch_add(layout.size(), Ordering::SeqCst) + layout.size();
            PEAK.fetch_max(now, Ordering::SeqCst);
        }
        p
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        unsafe { System.dealloc(ptr, layout) };
        HELD.fetch_sub(layout.size(), Ordering::SeqCst);
    }
}

#[global_allocator]
static ALLOC: Counting = Counting;

const FS: f64 = 8192.0;
const QUIET: usize = 64;
const STRUCTURE_DELAY: usize = 32;
const BLOCK: usize = 128;

#[test]
fn mimo_twr_a_long_record_at_twelve_drives_plays_whole_under_a_watch() {
    let n = 12;
    let len = 131_072;

    // The table: twelve Control rows, then twelve Drive rows.
    let mut table = ChannelTable::new();
    for i in 0..n {
        let mut c = Channel::new(i as u32);
        c.role = ChannelRole::Control;
        table.channels.push(c);
    }
    for d in 0..n {
        let mut c = Channel::new((n + d) as u32);
        c.role = ChannelRole::Drive;
        c.units = Units::VoltageV;
        table.channels.push(c);
    }
    // A flat, unit-gain structure: drive d reaches input route[d] only, a pure
    // delay of the FRF's partition.
    let route: Vec<usize> = (0..n).map(|d| (d * 5 + 3) % n).collect();
    let lines = 257;
    let mut stack = MatrixStack::zeros(lines, n, n);
    for line in 0..lines {
        for (d, &i) in route.iter().enumerate() {
            stack.set(line, i, d, C64::new(1.0, 0.0));
        }
    }
    let mut frf = FrfPlant::new(stack, FS / 2.0 / (lines - 1) as f64);
    frf.block_frames = STRUCTURE_DELAY;
    let sim = SimConfig::new()
        .sample_rate_hz(FS)
        .noise_level(0.0)
        .shared_clock(true)
        .max_input_channels(64)
        .max_output_channels(64)
        .plant(PlantModel::Frf(frf))
        // The simulator's whole buffer as its declared cover, so the budget
        // below is the budget used.
        .min_lookahead_frames(4096)
        .build();
    let mut f = BackendPulseFirer::new(sim, table, StationClass::HertzforgeSim)
        .unwrap()
        .with_quiet_frames(QUIET);
    f.arm().unwrap();
    assert_eq!(f.block_frames(), BLOCK);

    let mut rec = vec![0.0; n * len];
    for k in 0..len {
        let t = k as f64 / FS;
        for d in 0..n {
            rec[k * n + d] =
                0.3 * (std::f64::consts::TAU * (37.0 + 11.0 * d as f64) * t).sin() + 0.05;
        }
    }

    let frames_seen = Arc::new(AtomicUsize::new(0));
    let count = Arc::clone(&frames_seen);
    let watch = InputWatch::new(STRUCTURE_DELAY, move |b| {
        count.fetch_add(b.frames(), Ordering::Relaxed);
        WatchVerdict::Continue
    })
    // 400 ms: the play may run 26 blocks ahead of the watch.
    .with_budget(Duration::from_millis(400));

    // What the fire is expected to hold at its peak: the record with its quiet
    // surrounds as f32 for the device, every input row as f64, and the watch's
    // pool (the 26 blocks the play may run ahead, and two more) and its one
    // de-interleaved block. The pool is the same for any record length.
    let frames = len + 2 * QUIET;
    let scratch = frames * n * 4;
    let rows = frames * n * 8;
    let pool = (26 + 2) * BLOCK * n * 4 + BLOCK * n * 8;
    let expected = scratch + rows + pool;

    let before = HELD.load(Ordering::SeqCst);
    PEAK.store(before, Ordering::SeqCst);
    let t0 = Instant::now();
    let shot = f
        .fire_rows_watched(&rec, n, &mut FireControl::none(), watch)
        .unwrap();
    let took = t0.elapsed().as_secs_f64();
    let peak = PEAK.load(Ordering::SeqCst) - before;
    println!(
        "{len} frames at {n} drives under a watch: {took:.2} s; the fire held at most {peak} \
         bytes ({:.2} MiB), expected {expected} ({:.2} MiB): scratch {scratch}, rows {rows}, \
         watch pool {pool}",
        peak as f64 / 1048576.0,
        expected as f64 / 1048576.0
    );

    assert_eq!(shot.end, WatchEnd::Played);
    assert_eq!(shot.ahead_blocks, 26);
    assert_eq!(shot.rows.frames, frames);
    assert_eq!(shot.rows.rows.len(), n);
    assert_eq!(frames_seen.load(Ordering::Relaxed), frames);
    // Each input is its drive, shifted by the structure's delay.
    for (d, &i) in route.iter().enumerate() {
        for k in (0..len - STRUCTURE_DELAY).step_by(997) {
            let seen = shot.rows.rows[i][QUIET + STRUCTURE_DELAY + k];
            assert!((seen - rec[k * n + d]).abs() < 1e-6, "drive {d} frame {k}");
        }
    }
    // The memory is the expected figure: no second copy of the record.
    assert!(peak >= rows + scratch, "{peak} < {}", rows + scratch);
    assert!(
        peak <= expected + expected / 20 + (1 << 20),
        "the fire held {peak} bytes, expected about {expected}"
    );
}
