//! No matrix is held per record line: the memory a law call takes at the
//! largest built-in size, measured by a counting allocator.
//!
//! The size: 24 controls by 12 drives (design D8's largest), a record of
//! 262 144 frames (the largest power of two with (24 controls + 8 limits +
//! 12 drives) x frames within the built-in cap of 16 777 216), the model on
//! the default 1 Hz grid at 8 192 Hz (4 097 lines). One stack of the
//! model's matrices on the record's 131 073 lines would take 131 073 x 288
//! x 16 bytes, 604 MB; the bound asserted on every call is 3 x (controls +
//! drives) x frames x 8 bytes, 226 MB, which holds the call's spectra, the
//! error and the new drive and cannot hold such a stack. Building a law is
//! bounded by 3 x the model's own size.
//!
//! One test, so the allocator's readings are not mixed between threads.

mod common;

use common::*;
use hertzforge_mimo_twr_law_math::gradient::{GradientLaw, GradientParams};
use hertzforge_mimo_twr_law_math::matrix::{MatrixLaw, MatrixParams};
use hertzforge_mimo_twr_law_math::paired::{PairedLaw, PairedParams};
use hertzforge_mimo_twr_law_math::predict::predict;
use hertzforge_mimo_twr_law_math::{Context, RecordLaw};
use std::alloc::{GlobalAlloc, Layout, System};
use std::sync::atomic::{AtomicUsize, Ordering};

struct Counting;

static CURRENT: AtomicUsize = AtomicUsize::new(0);
static PEAK: AtomicUsize = AtomicUsize::new(0);

fn grow(by: usize) {
    let now = CURRENT.fetch_add(by, Ordering::Relaxed) + by;
    PEAK.fetch_max(now, Ordering::Relaxed);
}

unsafe impl GlobalAlloc for Counting {
    unsafe fn alloc(&self, layout: Layout) -> *mut u8 {
        grow(layout.size());
        unsafe { System.alloc(layout) }
    }
    unsafe fn dealloc(&self, ptr: *mut u8, layout: Layout) {
        CURRENT.fetch_sub(layout.size(), Ordering::Relaxed);
        unsafe { System.dealloc(ptr, layout) }
    }
    unsafe fn realloc(&self, ptr: *mut u8, layout: Layout, new_size: usize) -> *mut u8 {
        if new_size >= layout.size() {
            grow(new_size - layout.size());
        } else {
            CURRENT.fetch_sub(layout.size() - new_size, Ordering::Relaxed);
        }
        unsafe { System.realloc(ptr, layout, new_size) }
    }
}

#[global_allocator]
static GLOBAL: Counting = Counting;

/// The peak bytes allocated over what was held when `f` started.
fn peak_of<T>(f: impl FnOnce() -> T) -> (T, usize) {
    let base = CURRENT.load(Ordering::Relaxed);
    PEAK.store(base, Ordering::Relaxed);
    let out = f();
    (out, PEAK.load(Ordering::Relaxed) - base)
}

const NC: usize = 24;
const ND: usize = 12;
const NR: usize = 262_144;
const FS: f64 = 8192.0;

#[test]
fn mimo_twr_no_matrix_is_held_per_record_line_at_the_largest_size() {
    let s = Structure::seeded(101, NC, ND, 6, 30.0, 800.0, 0.002);
    let model = s.model(1.0, 4097);
    let model_bytes = model.response.len() * 16;
    let ctx = Context {
        fs_hz: FS,
        band_hz: (20.0, 2000.0),
        weights: vec![1.0; NC],
    };
    let reference = reference(102, NC, NR, FS, (20.0, 1000.0), 2048, 512);
    let mut rng = Rng::new(103);
    let response: Vec<f64> = (0..NC * NR).map(|_| rng.normal()).collect();
    let drive: Vec<f64> = (0..ND * NR).map(|_| 0.1 * rng.normal()).collect();
    let call_bound = 3 * (NC + ND) * NR * 8;
    let stack = (NR / 2 + 1) * NC * ND * 16;
    eprintln!(
        "model {model_bytes} bytes; call bound {call_bound} bytes; one stack per record line \
         {stack} bytes"
    );

    let (matrix, build) =
        peak_of(|| MatrixLaw::new(&model, &ctx, MatrixParams::default()).unwrap());
    let (gradient, build_g) =
        peak_of(|| GradientLaw::new(&model, &ctx, GradientParams::default()).unwrap());
    let pairing: Vec<usize> = (0..ND).map(|j| 2 * j).collect();
    let (paired, build_p) =
        peak_of(|| PairedLaw::new(&model, &ctx, PairedParams::with_pairing(pairing)).unwrap());
    for (what, b) in [
        ("matrix", build),
        ("gradient", build_g),
        ("paired", build_p),
    ] {
        eprintln!("{what} build: {b} bytes");
        assert!(b <= 3 * model_bytes, "{what} build took {b} bytes");
    }

    let laws: [&dyn RecordLaw; 3] = [&matrix, &gradient, &paired];
    for law in laws {
        let (st, used) = peak_of(|| law.iterate(&reference, &response, &drive).unwrap());
        eprintln!("{} iterate: {used} bytes", law.id());
        assert_eq!(st.drive.len(), ND * NR);
        assert!(used <= call_bound, "{} iterate took {used} bytes", law.id());
    }
    let (_, used) = peak_of(|| matrix.seed(&reference).unwrap());
    eprintln!("matrix seed: {used} bytes");
    assert!(used <= call_bound, "matrix seed took {used} bytes");
    let (_, used) = peak_of(|| predict(&model, &ctx, MatrixParams::default(), &reference).unwrap());
    eprintln!("prediction: {used} bytes");
    assert!(
        used <= call_bound + 3 * model_bytes,
        "the prediction took {used} bytes"
    );
}
