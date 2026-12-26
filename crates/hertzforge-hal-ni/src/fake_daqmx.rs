//! A DAQmx for tests, on any host: the backend's real calls, answered from this thread's
//! [`Fake`]. One device, `Mod2`, for the outputs; every other name is an input device.

use std::cell::RefCell;
use std::collections::HashMap;
use std::ffi::{c_char, c_void, CStr};

use crate::ffi::{code, val, Driver, Status};

/// The driver's answer to a write with a sample over the output's range.
const OVER_RANGE: Status = -200561;

#[derive(Default)]
pub(crate) struct Fake {
    /// What the output device answers the range query with, `min, max` in turn; empty: a refusal.
    pub ao_ranges: Vec<f64>,
    /// Every task made, by name.
    pub tasks: Vec<String>,
    /// The range each output was opened with.
    pub opened: Vec<f64>,
    /// Every sample accepted.
    pub wrote: Vec<f64>,
    /// Writes the driver refuses from here on, whatever is in them.
    pub refuse: bool,
    /// Frames the device has room for in the next write, which times out after them.
    pub takes: Option<usize>,
    /// What the backend said to the service log.
    pub said: Vec<String>,
}

thread_local! {
    static FAKE: RefCell<Fake> = RefCell::default();
}

pub(crate) fn with<T>(f: impl FnOnce(&mut Fake) -> T) -> T {
    FAKE.with(|x| f(&mut x.borrow_mut()))
}

pub(crate) fn said(line: &str) {
    with(|f| f.said.push(line.into()));
}

/// A driver on a fresh fake whose output device offers `ao_ranges`.
pub(crate) fn driver(ao_ranges: &[f64]) -> Driver {
    with(|f| {
        *f = Fake {
            ao_ranges: ao_ranges.to_vec(),
            ..Fake::default()
        }
    });
    type H = *mut c_void;
    type S = *const c_char;
    fn text(p: S) -> String {
        // SAFETY: the bindings pass NUL-terminated strings.
        unsafe { CStr::from_ptr(p) }.to_string_lossy().into_owned()
    }
    /// SAFETY of every write through a pointer below: the bindings pass a live one, and
    /// arrays with their own length.
    unsafe extern "C" fn dev_bool(_: S, out: *mut u32) -> Status {
        *out = 0;
        0
    }
    unsafe extern "C" fn dev_text(_: S, out: *mut c_char, _: u32) -> Status {
        *out = 0;
        0
    }
    unsafe extern "C" fn error_text(out: *mut c_char, _: u32) -> Status {
        *out = 0;
        0
    }
    unsafe extern "C" fn ai_ranges(_: S, out: *mut f64, _: u32) -> Status {
        *out = -10.0;
        *out.add(1) = 10.0;
        0
    }
    unsafe extern "C" fn ao_ranges_of(_: S, out: *mut f64, _: u32) -> Status {
        with(|f| {
            for (i, v) in f.ao_ranges.iter().enumerate() {
                *out.add(i) = *v;
            }
            if f.ao_ranges.is_empty() {
                -200197
            } else {
                0
            }
        })
    }
    unsafe extern "C" fn create_task(name: S, out: *mut H) -> Status {
        with(|f| {
            f.tasks.push(text(name));
            *out = f.tasks.len() as H;
        });
        0
    }
    unsafe extern "C" fn task(_: H) -> Status {
        0
    }
    unsafe extern "C" fn task_i32(_: H, _: i32) -> Status {
        0
    }
    unsafe extern "C" fn task_u32(_: H, _: u32) -> Status {
        0
    }
    unsafe extern "C" fn chan_i32(_: H, _: S, _: i32) -> Status {
        0
    }
    unsafe extern "C" fn idle_refused(_: H, _: S, _: i32) -> Status {
        -200452
    }
    unsafe extern "C" fn coupling(_: H, _: S, out: *mut i32) -> Status {
        *out = val::COUPLING_DC;
        0
    }
    unsafe extern "C" fn ai_chan(_: H, _: S, _: S, _: i32, _: f64, _: f64, _: i32, _: S) -> Status {
        0
    }
    unsafe extern "C" fn ao_chan(_: H, _: S, _: S, _: f64, max: f64, _: i32, _: S) -> Status {
        with(|f| f.opened.push(max));
        0
    }
    unsafe extern "C" fn timing(_: H, _: S, _: f64, _: i32, _: i32, _: u64) -> Status {
        0
    }
    unsafe extern "C" fn rate(_: H, out: *mut f64) -> Status {
        *out = 1000.0;
        0
    }
    unsafe extern "C" fn regen(_: H, out: *mut i32) -> Status {
        *out = val::DO_NOT_ALLOW_REGEN;
        0
    }
    unsafe extern "C" fn space(_: H, out: *mut u32) -> Status {
        *out = 4096;
        0
    }
    unsafe extern "C" fn generated(_: H, out: *mut u64) -> Status {
        *out = u64::MAX;
        0
    }
    unsafe extern "C" fn write(
        _: H,
        frames: i32,
        _: u32,
        _: f64,
        _: u32,
        data: *const f64,
        written: *mut i32,
        _: *mut u32,
    ) -> Status {
        with(|f| {
            let width = f.opened.len();
            let data = std::slice::from_raw_parts(data, frames as usize * width);
            let over = |(i, v): (usize, &f64)| v.is_nan() || v.abs() > f.opened[i % width];
            if f.refuse || data.iter().enumerate().any(over) {
                *written = 0;
                return OVER_RANGE;
            }
            let takes = f.takes.take();
            let n = takes.unwrap_or(frames as usize).min(frames as usize);
            f.wrote.extend(&data[..n * width]);
            *written = n as i32;
            match takes {
                Some(_) => code::OPERATION_TIMED_OUT,
                None => 0,
            }
        })
    }
    let symbols: HashMap<&'static str, Option<usize>> = [
        ("DAQmxGetDevIsSimulated", dev_bool as *const () as usize),
        ("DAQmxGetDevProductType", dev_text as *const () as usize),
        ("DAQmxGetDevAIVoltageRngs", ai_ranges as *const () as usize),
        (
            "DAQmxGetDevAOVoltageRngs",
            ao_ranges_of as *const () as usize,
        ),
        ("DAQmxCreateTask", create_task as *const () as usize),
        ("DAQmxStartTask", task as *const () as usize),
        ("DAQmxStopTask", task as *const () as usize),
        ("DAQmxClearTask", task as *const () as usize),
        ("DAQmxTaskControl", task_i32 as *const () as usize),
        ("DAQmxCreateAIVoltageChan", ai_chan as *const () as usize),
        ("DAQmxCreateAOVoltageChan", ao_chan as *const () as usize),
        ("DAQmxSetAICoupling", chan_i32 as *const () as usize),
        ("DAQmxGetAICoupling", coupling as *const () as usize),
        (
            "DAQmxSetAOIdleOutputBehavior",
            idle_refused as *const () as usize,
        ),
        ("DAQmxCfgSampClkTiming", timing as *const () as usize),
        ("DAQmxGetSampClkRate", rate as *const () as usize),
        ("DAQmxCfgInputBuffer", task_u32 as *const () as usize),
        ("DAQmxCfgOutputBuffer", task_u32 as *const () as usize),
        ("DAQmxSetWriteRegenMode", task_i32 as *const () as usize),
        ("DAQmxGetWriteRegenMode", regen as *const () as usize),
        ("DAQmxGetWriteSpaceAvail", space as *const () as usize),
        (
            "DAQmxGetWriteTotalSampPerChanGenerated",
            generated as *const () as usize,
        ),
        ("DAQmxWriteAnalogF64", write as *const () as usize),
        (
            "DAQmxGetExtendedErrorInfo",
            error_text as *const () as usize,
        ),
    ]
    .into_iter()
    .map(|(name, at)| (name, Some(at)))
    .collect();
    Driver::with_symbols(symbols)
}
