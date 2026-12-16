//! The DataAcq SDK's raw function table, loaded at run time with
//! `libloading` from `oldaapi64.dll` and `olmem64.dll` (`oldaapi32.dll` and
//! `olmem32.dll` in a 32-bit build). Nothing here decides anything: each
//! method is one call, its status returned as the `ECODE` it is.
//!
//! The signatures are restated from the SDK's documented prototypes: every
//! entry point is `WINAPI` (`extern "system"`), returns an `ECODE` (an
//! unsigned 32-bit value), and takes handles that are pointer-sized and
//! opaque. Strings are ANSI. `olDaSimultaneousPrestart` is the export's real
//! spelling. `olDaMute`, `olDaUnMute` and `olDaGetHardwareInfo` are not
//! exported by every SDK version, so they are bound as optional.
//!
//! On a host without the libraries, loading answers `DriverNotAvailable`
//! naming each file tried.

use super::{Ecode, Hbuf, Hdass, Hdev, HssList, OlApi, OLTOOMANYSAMPLES};
use crate::error::DtError;
use libloading::Library;
use std::ffi::{c_char, c_void, CStr, CString};

/// The two libraries, in load order, for this build's pointer width.
pub fn library_names() -> [&'static str; 2] {
    if cfg!(target_pointer_width = "64") {
        ["oldaapi64.dll", "olmem64.dll"]
    } else {
        ["oldaapi32.dll", "olmem32.dll"]
    }
}

type H = *mut c_void;
type Bool = i32;
type LParam = isize;
type EnumProc = unsafe extern "system" fn(*mut c_char, *mut c_char, LParam) -> Bool;

type FnEnum = unsafe extern "system" fn(EnumProc, LParam) -> Ecode;
type FnBoardInfo =
    unsafe extern "system" fn(*const c_char, *mut c_char, *mut c_char, u32, *mut u32) -> Ecode;
type FnInit = unsafe extern "system" fn(*const c_char, *mut H) -> Ecode;
type FnH = unsafe extern "system" fn(H) -> Ecode;
type FnHStr = unsafe extern "system" fn(H, *mut c_char, u32) -> Ecode;
type FnHwInfo = unsafe extern "system" fn(
    H,
    *mut u32,
    *mut u16,
    *mut u16,
    *mut u16,
    *mut u32,
    *mut u32,
    *mut [u32; 32],
) -> Ecode;
type FnGetDass = unsafe extern "system" fn(H, u32, u32, *mut H) -> Ecode;
type FnHU = unsafe extern "system" fn(H, u32) -> Ecode;
type FnHUU = unsafe extern "system" fn(H, u32, u32) -> Ecode;
type FnHUD = unsafe extern "system" fn(H, u32, f64) -> Ecode;
type FnHUPu = unsafe extern "system" fn(H, u32, *mut u32) -> Ecode;
type FnHD = unsafe extern "system" fn(H, f64) -> Ecode;
type FnHPd = unsafe extern "system" fn(H, *mut f64) -> Ecode;
type FnHPdPd = unsafe extern "system" fn(H, *mut f64, *mut f64) -> Ecode;
type FnHPu = unsafe extern "system" fn(H, *mut u32) -> Ecode;
type FnHPb = unsafe extern "system" fn(H, *mut Bool) -> Ecode;
type FnHH = unsafe extern "system" fn(H, H) -> Ecode;
type FnHPh = unsafe extern "system" fn(H, *mut H) -> Ecode;
type FnPh = unsafe extern "system" fn(*mut H) -> Ecode;
type FnSingle = unsafe extern "system" fn(H, i32, u32, f64) -> Ecode;
type FnErrStr = unsafe extern "system" fn(Ecode, *mut c_char, u32) -> *mut c_char;
type FnCalloc = unsafe extern "system" fn(u32, u32, u32, u32, *mut H) -> Ecode;
type FnBufPtr = unsafe extern "system" fn(H, *mut *mut c_void) -> Ecode;

/// The loaded SDK.
pub(crate) struct OlLib {
    enum_boards: FnEnum,
    board_info: FnBoardInfo,
    initialize: FnInit,
    terminate: FnH,
    driver_version: FnHStr,
    hardware_info: Option<FnHwInfo>,
    get_dass: FnGetDass,
    release_dass: FnH,
    ss_caps: FnHUPu,
    set_data_flow: FnHU,
    set_list_size: FnHU,
    set_list_entry: FnHUU,
    set_gain_entry: FnHUD,
    set_trigger: FnHU,
    set_clock_source: FnHU,
    set_clock_freq: FnHD,
    get_clock_freq: FnHPd,
    set_wrap_mode: FnHU,
    set_coupling: FnHUU,
    set_excitation_source: FnHUU,
    set_excitation_value: FnHUD,
    config: FnH,
    start: FnH,
    stop: FnH,
    abort: FnH,
    flush: FnH,
    is_running: FnHPb,
    range: FnHPdPd,
    resolution: FnHPu,
    encoding: FnHPu,
    put_buffer: FnHH,
    get_buffer: FnHPh,
    queue_size: FnHUPu,
    put_single: FnSingle,
    get_ss_list: FnPh,
    put_ss: FnHH,
    prestart: FnH,
    ss_start: FnH,
    release_ss: FnH,
    error_string: FnErrStr,
    // Bound so a bench session can reach them; the binding does not mute.
    #[allow(dead_code)]
    mute: Option<FnH>,
    #[allow(dead_code)]
    unmute: Option<FnH>,
    calloc: FnCalloc,
    free: FnH,
    buf_ptr: FnBufPtr,
    buf_size: FnHPu,
    data_width: FnHPu,
    data_bits: FnHPu,
    valid: FnHPu,
    set_valid: FnHU,
    // Kept last so they unload after everything above.
    _mem: Library,
    _da: Library,
}

fn h(x: usize) -> H {
    x as H
}

fn cstr(buf: &[c_char]) -> String {
    let bytes: Vec<u8> = buf
        .iter()
        .take_while(|c| **c != 0)
        .map(|c| *c as u8)
        .collect();
    String::from_utf8_lossy(&bytes).trim().to_string()
}

fn ok(code: Ecode) -> Result<(), Ecode> {
    if code == 0 {
        Ok(())
    } else {
        Err(code)
    }
}

/// `olDaEnumBoards`' callback: push the board's name onto the `Vec<String>`
/// behind `lparam` and go on.
unsafe extern "system" fn collect_board(
    name: *mut c_char,
    _entry: *mut c_char,
    lp: LParam,
) -> Bool {
    if !name.is_null() && lp != 0 {
        // SAFETY: `lp` is the `&mut Vec<String>` `enum_boards` passed, alive
        // for the call; `name` is the driver's NUL-terminated string.
        let names = unsafe { &mut *(lp as *mut Vec<String>) };
        let s = unsafe { CStr::from_ptr(name) };
        names.push(s.to_string_lossy().trim().to_string());
    }
    1
}

impl OlLib {
    /// Load both libraries and resolve every entry point.
    pub fn load() -> Result<Self, DtError> {
        let names = library_names();
        let mut libs = Vec::new();
        let mut why = Vec::new();
        for name in names {
            // SAFETY: loading runs the library's initialisers, the vendor's
            // own setup. The library stays loaded for the life of this value.
            match unsafe { Library::new(name) } {
                Ok(l) => libs.push(l),
                Err(e) => why.push(format!("{name}: {e}")),
            }
        }
        if !why.is_empty() || libs.len() != 2 {
            return Err(DtError::DriverNotAvailable {
                tried: names.join(", "),
                detail: why.join("; "),
            });
        }
        let mem = libs.pop().expect("two loaded");
        let da = libs.pop().expect("two loaded");
        Self::bind(da, mem, names)
    }

    fn bind(da: Library, mem: Library, names: [&str; 2]) -> Result<Self, DtError> {
        macro_rules! sym {
            ($lib:expr, $file:expr, $s:literal) => {{
                // SAFETY: the type is the SDK's documented prototype.
                let f = unsafe { $lib.get(concat!($s, "\0").as_bytes()) }.map_err(|e| {
                    DtError::MissingSymbol {
                        symbol: $s,
                        detail: format!("{}: {e}", $file),
                    }
                })?;
                *f
            }};
        }
        macro_rules! opt {
            ($lib:expr, $s:literal) => {{
                // SAFETY: as above; absent in some SDK versions.
                unsafe { $lib.get(concat!($s, "\0").as_bytes()) }
                    .ok()
                    .map(|f| *f)
            }};
        }
        let (d, m) = (names[0], names[1]);
        Ok(OlLib {
            enum_boards: sym!(da, d, "olDaEnumBoards"),
            board_info: sym!(da, d, "olDaGetBoardInfo"),
            initialize: sym!(da, d, "olDaInitialize"),
            terminate: sym!(da, d, "olDaTerminate"),
            driver_version: sym!(da, d, "olDaGetDriverVersion"),
            hardware_info: opt!(da, "olDaGetHardwareInfo"),
            get_dass: sym!(da, d, "olDaGetDASS"),
            release_dass: sym!(da, d, "olDaReleaseDASS"),
            ss_caps: sym!(da, d, "olDaGetSSCaps"),
            set_data_flow: sym!(da, d, "olDaSetDataFlow"),
            set_list_size: sym!(da, d, "olDaSetChannelListSize"),
            set_list_entry: sym!(da, d, "olDaSetChannelListEntry"),
            set_gain_entry: sym!(da, d, "olDaSetGainListEntry"),
            set_trigger: sym!(da, d, "olDaSetTrigger"),
            set_clock_source: sym!(da, d, "olDaSetClockSource"),
            set_clock_freq: sym!(da, d, "olDaSetClockFrequency"),
            get_clock_freq: sym!(da, d, "olDaGetClockFrequency"),
            set_wrap_mode: sym!(da, d, "olDaSetWrapMode"),
            set_coupling: sym!(da, d, "olDaSetCouplingType"),
            set_excitation_source: sym!(da, d, "olDaSetExcitationCurrentSource"),
            set_excitation_value: sym!(da, d, "olDaSetExcitationCurrentValue"),
            config: sym!(da, d, "olDaConfig"),
            start: sym!(da, d, "olDaStart"),
            stop: sym!(da, d, "olDaStop"),
            abort: sym!(da, d, "olDaAbort"),
            flush: sym!(da, d, "olDaFlushBuffers"),
            is_running: sym!(da, d, "olDaIsRunning"),
            range: sym!(da, d, "olDaGetRange"),
            resolution: sym!(da, d, "olDaGetResolution"),
            encoding: sym!(da, d, "olDaGetEncoding"),
            put_buffer: sym!(da, d, "olDaPutBuffer"),
            get_buffer: sym!(da, d, "olDaGetBuffer"),
            queue_size: sym!(da, d, "olDaGetQueueSize"),
            put_single: sym!(da, d, "olDaPutSingleValue"),
            get_ss_list: sym!(da, d, "olDaGetSSList"),
            put_ss: sym!(da, d, "olDaPutDassToSSList"),
            prestart: sym!(da, d, "olDaSimultaneousPrestart"),
            ss_start: sym!(da, d, "olDaSimultaneousStart"),
            release_ss: sym!(da, d, "olDaReleaseSSList"),
            error_string: sym!(da, d, "olDaGetErrorString"),
            mute: opt!(da, "olDaMute"),
            unmute: opt!(da, "olDaUnMute"),
            calloc: sym!(mem, m, "olDmCallocBuffer"),
            free: sym!(mem, m, "olDmFreeBuffer"),
            buf_ptr: sym!(mem, m, "olDmGetBufferPtr"),
            buf_size: sym!(mem, m, "olDmGetBufferSize"),
            data_width: sym!(mem, m, "olDmGetDataWidth"),
            data_bits: sym!(mem, m, "olDmGetDataBits"),
            valid: sym!(mem, m, "olDmGetValidSamples"),
            set_valid: sym!(mem, m, "olDmSetValidSamples"),
            _mem: mem,
            _da: da,
        })
    }

    fn u32_of(&self, f: FnHPu, x: usize) -> Result<u32, Ecode> {
        let mut v = 0u32;
        // SAFETY: `x` is a handle the SDK gave; the out-pointer is a live local.
        ok(unsafe { f(h(x), &mut v) })?;
        Ok(v)
    }

    /// The buffer's memory and its size in bytes.
    fn memory(&self, b: Hbuf) -> Result<(*mut u8, usize), Ecode> {
        let mut p: *mut c_void = std::ptr::null_mut();
        // SAFETY: `b` is a buffer this binding allocated; out-pointer local.
        ok(unsafe { (self.buf_ptr)(h(b.0), &mut p) })?;
        let size = self.u32_of(self.buf_size, b.0)? as usize;
        if p.is_null() {
            return Err(OLTOOMANYSAMPLES);
        }
        Ok((p as *mut u8, size))
    }
}

impl OlApi for OlLib {
    fn enum_boards(&self) -> Result<Vec<String>, Ecode> {
        let mut names: Vec<String> = Vec::new();
        // SAFETY: the callback only touches `names`, which outlives the call.
        ok(unsafe { (self.enum_boards)(collect_board, &mut names as *mut Vec<String> as LParam) })?;
        Ok(names)
    }

    fn board_model(&self, name: &str) -> Result<String, Ecode> {
        let n = CString::new(name).map_err(|_| OLTOOMANYSAMPLES)?;
        let mut driver = [0 as c_char; 128];
        let mut model = [0 as c_char; 128];
        let mut instance = 0u32;
        // SAFETY: both buffers are 128 long, the length passed.
        ok(unsafe {
            (self.board_info)(
                n.as_ptr(),
                driver.as_mut_ptr(),
                model.as_mut_ptr(),
                128,
                &mut instance,
            )
        })?;
        Ok(cstr(&model))
    }

    fn initialize(&self, name: &str) -> Result<Hdev, Ecode> {
        let n = CString::new(name).map_err(|_| OLTOOMANYSAMPLES)?;
        let mut dev: H = std::ptr::null_mut();
        // SAFETY: the name is NUL-terminated; the out-pointer is local.
        ok(unsafe { (self.initialize)(n.as_ptr(), &mut dev) })?;
        Ok(Hdev(dev as usize))
    }

    fn terminate(&self, dev: Hdev) -> Result<(), Ecode> {
        // SAFETY: a handle from `initialize`.
        ok(unsafe { (self.terminate)(h(dev.0)) })
    }

    fn driver_version(&self, dev: Hdev) -> Result<String, Ecode> {
        let mut buf = [0 as c_char; 64];
        // SAFETY: the buffer is 64 long, the length passed.
        ok(unsafe { (self.driver_version)(h(dev.0), buf.as_mut_ptr(), 64) })?;
        Ok(cstr(&buf))
    }

    fn serial_number(&self, dev: Hdev) -> Option<u32> {
        let f = self.hardware_info?;
        let (mut bus, mut vendor, mut device, mut product) = (0u32, 0u16, 0u16, 0u16);
        let (mut serial, mut reserved) = (0u32, 0u32);
        let mut specific = [0u32; 32];
        // SAFETY: every out-pointer is a live local of the documented type.
        let code = unsafe {
            f(
                h(dev.0),
                &mut bus,
                &mut vendor,
                &mut device,
                &mut product,
                &mut serial,
                &mut reserved,
                &mut specific,
            )
        };
        (code == 0).then_some(serial)
    }

    fn get_dass(&self, dev: Hdev, ss: u32, element: u32) -> Result<Hdass, Ecode> {
        let mut s: H = std::ptr::null_mut();
        // SAFETY: a device handle; the out-pointer is local.
        ok(unsafe { (self.get_dass)(h(dev.0), ss, element, &mut s) })?;
        Ok(Hdass(s as usize))
    }

    fn release_dass(&self, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: a subsystem handle from `get_dass`.
        ok(unsafe { (self.release_dass)(h(ss.0)) })
    }

    fn ss_caps(&self, ss: Hdass, cap: u32) -> Result<u32, Ecode> {
        let mut v = 0u32;
        // SAFETY: a subsystem handle; the out-pointer is local.
        ok(unsafe { (self.ss_caps)(h(ss.0), cap, &mut v) })?;
        Ok(v)
    }

    fn set_data_flow(&self, ss: Hdass, flow: u32) -> Result<(), Ecode> {
        // SAFETY: plain value calls on a subsystem handle, here and below.
        ok(unsafe { (self.set_data_flow)(h(ss.0), flow) })
    }

    fn set_channel_list_size(&self, ss: Hdass, n: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_list_size)(h(ss.0), n) })
    }

    fn set_channel_list_entry(&self, ss: Hdass, entry: u32, chan: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_list_entry)(h(ss.0), entry, chan) })
    }

    fn set_gain_list_entry(&self, ss: Hdass, entry: u32, gain: f64) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_gain_entry)(h(ss.0), entry, gain) })
    }

    fn set_trigger(&self, ss: Hdass, trigger: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_trigger)(h(ss.0), trigger) })
    }

    fn set_clock_source(&self, ss: Hdass, source: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_clock_source)(h(ss.0), source) })
    }

    fn set_clock_frequency(&self, ss: Hdass, hz: f64) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_clock_freq)(h(ss.0), hz) })
    }

    fn clock_frequency(&self, ss: Hdass) -> Result<f64, Ecode> {
        let mut v = 0.0f64;
        // SAFETY: the out-pointer is local.
        ok(unsafe { (self.get_clock_freq)(h(ss.0), &mut v) })?;
        Ok(v)
    }

    fn set_wrap_mode(&self, ss: Hdass, mode: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_wrap_mode)(h(ss.0), mode) })
    }

    fn set_coupling(&self, ss: Hdass, chan: u32, coupling: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_coupling)(h(ss.0), chan, coupling) })
    }

    fn set_excitation_source(&self, ss: Hdass, chan: u32, source: u32) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_excitation_source)(h(ss.0), chan, source) })
    }

    fn set_excitation_value(&self, ss: Hdass, chan: u32, amps: f64) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.set_excitation_value)(h(ss.0), chan, amps) })
    }

    fn config(&self, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.config)(h(ss.0)) })
    }

    fn start(&self, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.start)(h(ss.0)) })
    }

    fn stop(&self, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.stop)(h(ss.0)) })
    }

    fn abort(&self, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.abort)(h(ss.0)) })
    }

    fn flush_buffers(&self, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: as above.
        ok(unsafe { (self.flush)(h(ss.0)) })
    }

    fn is_running(&self, ss: Hdass) -> Result<bool, Ecode> {
        let mut v: Bool = 0;
        // SAFETY: the out-pointer is local.
        ok(unsafe { (self.is_running)(h(ss.0), &mut v) })?;
        Ok(v != 0)
    }

    fn range(&self, ss: Hdass) -> Result<(f64, f64), Ecode> {
        let (mut max, mut min) = (0.0f64, 0.0f64);
        // SAFETY: both out-pointers are local; the SDK writes the maximum first.
        ok(unsafe { (self.range)(h(ss.0), &mut max, &mut min) })?;
        Ok((max, min))
    }

    fn resolution(&self, ss: Hdass) -> Result<u32, Ecode> {
        self.u32_of(self.resolution, ss.0)
    }

    fn encoding(&self, ss: Hdass) -> Result<u32, Ecode> {
        self.u32_of(self.encoding, ss.0)
    }

    fn put_buffer(&self, ss: Hdass, buf: Hbuf) -> Result<(), Ecode> {
        // SAFETY: a subsystem handle and a buffer this binding allocated.
        ok(unsafe { (self.put_buffer)(h(ss.0), h(buf.0)) })
    }

    fn get_buffer(&self, ss: Hdass) -> Result<Option<Hbuf>, Ecode> {
        let mut b: H = std::ptr::null_mut();
        // SAFETY: the out-pointer is local.
        ok(unsafe { (self.get_buffer)(h(ss.0), &mut b) })?;
        Ok((!b.is_null()).then_some(Hbuf(b as usize)))
    }

    fn queue_size(&self, ss: Hdass, queue: u32) -> Result<u32, Ecode> {
        let mut v = 0u32;
        // SAFETY: the out-pointer is local.
        ok(unsafe { (self.queue_size)(h(ss.0), queue, &mut v) })?;
        Ok(v)
    }

    fn put_single_value(&self, ss: Hdass, code: i32, chan: u32, gain: f64) -> Result<(), Ecode> {
        // SAFETY: plain values on a subsystem handle.
        ok(unsafe { (self.put_single)(h(ss.0), code, chan, gain) })
    }

    fn ss_list(&self) -> Result<HssList, Ecode> {
        let mut l: H = std::ptr::null_mut();
        // SAFETY: the out-pointer is local.
        ok(unsafe { (self.get_ss_list)(&mut l) })?;
        Ok(HssList(l as usize))
    }

    fn put_on_ss_list(&self, list: HssList, ss: Hdass) -> Result<(), Ecode> {
        // SAFETY: handles the SDK gave.
        ok(unsafe { (self.put_ss)(h(list.0), h(ss.0)) })
    }

    fn ss_prestart(&self, list: HssList) -> Result<(), Ecode> {
        // SAFETY: a list handle.
        ok(unsafe { (self.prestart)(h(list.0)) })
    }

    fn ss_start(&self, list: HssList) -> Result<(), Ecode> {
        // SAFETY: a list handle.
        ok(unsafe { (self.ss_start)(h(list.0)) })
    }

    fn release_ss_list(&self, list: HssList) -> Result<(), Ecode> {
        // SAFETY: a list handle.
        ok(unsafe { (self.release_ss)(h(list.0)) })
    }

    fn error_text(&self, code: Ecode) -> String {
        let mut buf = [0 as c_char; 256];
        // SAFETY: the buffer is 256 long, the length passed.
        unsafe { (self.error_string)(code, buf.as_mut_ptr(), 256) };
        cstr(&buf)
    }

    fn alloc_buffer(&self, samples: u32, sample_bytes: u32) -> Result<Hbuf, Ecode> {
        let mut b: H = std::ptr::null_mut();
        // SAFETY: the out-pointer is local. The first two arguments are 0, as
        // in the SDK manual's own example.
        ok(unsafe { (self.calloc)(0, 0, samples, sample_bytes, &mut b) })?;
        Ok(Hbuf(b as usize))
    }

    fn free_buffer(&self, buf: Hbuf) -> Result<(), Ecode> {
        // SAFETY: a buffer this binding allocated and no queue holds.
        ok(unsafe { (self.free)(h(buf.0)) })
    }

    fn data_width(&self, buf: Hbuf) -> Result<u32, Ecode> {
        self.u32_of(self.data_width, buf.0)
    }

    fn data_bits(&self, buf: Hbuf) -> Result<u32, Ecode> {
        self.u32_of(self.data_bits, buf.0)
    }

    fn valid_samples(&self, buf: Hbuf) -> Result<u32, Ecode> {
        self.u32_of(self.valid, buf.0)
    }

    fn set_valid_samples(&self, buf: Hbuf, n: u32) -> Result<(), Ecode> {
        // SAFETY: a buffer this binding allocated.
        ok(unsafe { (self.set_valid)(h(buf.0), n) })
    }

    fn read_samples(&self, buf: Hbuf, n: u32, width: u32, out: &mut Vec<u8>) -> Result<(), Ecode> {
        let (p, size) = self.memory(buf)?;
        let bytes = n as usize * width as usize;
        if bytes > size {
            return Err(OLTOOMANYSAMPLES);
        }
        out.clear();
        // SAFETY: `p` points at `size` bytes the SDK owns for the buffer's
        // life, and `bytes <= size`. The buffer is off every queue.
        out.extend_from_slice(unsafe { std::slice::from_raw_parts(p, bytes) });
        Ok(())
    }

    fn write_samples(&self, buf: Hbuf, bytes: &[u8]) -> Result<(), Ecode> {
        let (p, size) = self.memory(buf)?;
        if bytes.len() > size {
            return Err(OLTOOMANYSAMPLES);
        }
        // SAFETY: as above; the buffer is off every queue while it is filled.
        unsafe { std::ptr::copy_nonoverlapping(bytes.as_ptr(), p, bytes.len()) };
        Ok(())
    }
}
