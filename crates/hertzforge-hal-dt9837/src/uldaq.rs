//! The `uldaq` binding: the DT9837A's driver on macOS and Linux, loaded at run
//! time with `libloading`, so a host without the library builds and runs and
//! answers `DriverNotAvailable` instead.
//!
//! `uldaq` is MIT licensed. Only the entry points below are used. The library
//! is looked for at `HERTZFORGE_ULDAQ_PATH` when that is set, then under its
//! usual names (see [`candidates`]). On Windows the module's driver is
//! DT-Open Layers, and the native choice routes to [`crate::openlayers`].
//!
//! Input runs as one continuous `ulDaqInScan` of the analog inputs, plus the
//! output readback when the output is configured, in volts. Output runs as one
//! continuous `ulAOutScan` replaying the host ring. Both rings belong to the
//! backend and are kept alive here for as long as a scan runs.

use crate::driver::DtDriver;
use crate::error::DtError;

/// The environment variable naming the library file to load first.
pub const ULDAQ_PATH_ENV: &str = "HERTZFORGE_ULDAQ_PATH";

/// The library names tried, in order, after `HERTZFORGE_ULDAQ_PATH`.
pub fn candidates() -> Vec<String> {
    let names: &[&str] = if cfg!(target_os = "macos") {
        &[
            "libuldaq.1.dylib",
            "libuldaq.dylib",
            "/usr/local/lib/libuldaq.1.dylib",
            "/usr/local/lib/libuldaq.dylib",
            "/opt/homebrew/lib/libuldaq.1.dylib",
            "/opt/homebrew/lib/libuldaq.dylib",
        ]
    } else {
        &["libuldaq.so.1", "libuldaq.so"]
    };
    let mut out: Vec<String> = Vec::new();
    if let Ok(p) = std::env::var(ULDAQ_PATH_ENV) {
        if !p.trim().is_empty() {
            out.push(p);
        }
    }
    out.extend(names.iter().map(|s| s.to_string()));
    out
}

/// The native driver for this host.
#[cfg(windows)]
pub(crate) fn native_driver() -> Result<Box<dyn DtDriver>, DtError> {
    crate::openlayers::native_driver()
}

/// The native driver for this host.
#[cfg(not(windows))]
pub(crate) fn native_driver() -> Result<Box<dyn DtDriver>, DtError> {
    Ok(Box::new(imp::Uldaq::load()?))
}

#[cfg(not(windows))]
mod imp {
    use super::candidates;
    use crate::clock::{DriverBinding, START_SEPARATE_INPUT_FIRST};
    use crate::driver::{
        Coupling, DeviceDescriptor, DtDriver, InputRange, InputScanSpec, InputSetup, ScanBuffer,
        ScanState, ERR_DEV_NOT_FOUND, ERR_NO_ERROR, ERR_OVERRUN, ERR_UNDERRUN,
    };
    use crate::emulator::uldaq_output_lead_frames;
    use crate::error::DtError;
    use libloading::Library;
    use std::os::raw::{c_char, c_int, c_longlong, c_uint, c_ulonglong};
    use std::sync::Mutex;

    type Handle = c_longlong;

    // uldaq.h values.
    const USB_IFC: c_int = 1;
    const BIP10VOLTS: c_int = 5;
    const BIP1VOLTS: c_int = 11;
    const AI_CFG_CHAN_IEPE_MODE: c_int = 8;
    const AI_CFG_CHAN_COUPLING_MODE: c_int = 9;
    const IEPE_DISABLED: c_longlong = 1;
    const IEPE_ENABLED: c_longlong = 2;
    const CM_DC: c_longlong = 1;
    const CM_AC: c_longlong = 2;
    const DAQI_ANALOG_SE: c_int = 1 << 1;
    const DAQI_DAC: c_int = 1 << 7;
    const SO_CONTINUOUS: c_int = 1 << 3;
    const SS_RUNNING: c_int = 1;
    const DEV_CFG_VER_STR: c_int = 2000;
    const DEV_VER_FW_MAIN: c_uint = 0;
    const ERR_MSG_LEN: usize = 512;
    const MAX_DEVICES: usize = 16;

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct DaqDeviceDescriptor {
        product_name: [c_char; 64],
        product_id: c_uint,
        dev_interface: c_int,
        dev_string: [c_char; 64],
        unique_id: [c_char; 64],
        reserved: [c_char; 512],
    }

    #[repr(C)]
    struct DaqInChanDescriptor {
        channel: c_int,
        kind: c_int,
        range: c_int,
        reserved: [c_char; 64],
    }

    #[repr(C)]
    struct TransferStatus {
        current_scan_count: c_ulonglong,
        current_total_count: c_ulonglong,
        current_index: c_longlong,
        reserved: [c_char; 64],
    }

    impl Default for TransferStatus {
        fn default() -> Self {
            TransferStatus {
                current_scan_count: 0,
                current_total_count: 0,
                current_index: 0,
                reserved: [0; 64],
            }
        }
    }

    impl Default for DaqDeviceDescriptor {
        fn default() -> Self {
            DaqDeviceDescriptor {
                product_name: [0; 64],
                product_id: 0,
                dev_interface: 0,
                dev_string: [0; 64],
                unique_id: [0; 64],
                reserved: [0; 512],
            }
        }
    }

    type FnInventory = unsafe extern "C" fn(c_int, *mut DaqDeviceDescriptor, *mut c_uint) -> c_int;
    type FnCreate = unsafe extern "C" fn(*mut DaqDeviceDescriptor) -> Handle;
    type FnHandle = unsafe extern "C" fn(Handle) -> c_int;
    type FnConfigStr =
        unsafe extern "C" fn(Handle, c_int, c_uint, *mut c_char, *mut c_uint) -> c_int;
    type FnAiSetConfig = unsafe extern "C" fn(Handle, c_int, c_uint, c_longlong) -> c_int;
    type FnDaqInScan = unsafe extern "C" fn(
        Handle,
        *mut DaqInChanDescriptor,
        c_int,
        c_int,
        *mut f64,
        c_int,
        c_int,
        *mut f64,
    ) -> c_int;
    type FnStatus = unsafe extern "C" fn(Handle, *mut c_int, *mut TransferStatus) -> c_int;
    type FnAOutScan = unsafe extern "C" fn(
        Handle,
        c_int,
        c_int,
        c_int,
        c_int,
        *mut f64,
        c_int,
        c_int,
        *mut f64,
    ) -> c_int;
    type FnAOut = unsafe extern "C" fn(Handle, c_int, c_int, c_int, f64) -> c_int;
    type FnErrMsg = unsafe extern "C" fn(c_int, *mut c_char) -> c_int;

    struct Api {
        inventory: FnInventory,
        create: FnCreate,
        connect: FnHandle,
        disconnect: FnHandle,
        release: FnHandle,
        config_str: FnConfigStr,
        ai_set_config: FnAiSetConfig,
        daq_in_scan: FnDaqInScan,
        daq_in_status: FnStatus,
        daq_in_stop: FnHandle,
        aout_scan: FnAOutScan,
        aout_status: FnStatus,
        aout_stop: FnHandle,
        aout: FnAOut,
        err_msg: FnErrMsg,
        mute: Option<unsafe extern "C" fn(Handle, c_int) -> c_int>,
    }

    /// `uldaq`, loaded.
    pub(crate) struct Uldaq {
        api: Api,
        handle: Option<Handle>,
        descriptor: Option<DaqDeviceDescriptor>,
        in_ring: Option<ScanBuffer>,
        out_ring: Option<ScanBuffer>,
    }

    fn text(raw: &[c_char]) -> String {
        let bytes: Vec<u8> = raw
            .iter()
            .take_while(|c| **c != 0)
            .map(|c| *c as u8)
            .collect();
        String::from_utf8_lossy(&bytes).trim().to_string()
    }

    /// The library, loaded once for the process and never unloaded, with the name it was
    /// found under.
    ///
    /// Its first scan ties it to the thread that makes it: on macOS its USB HID part joins
    /// that thread's run loop, and leaves it when the library is unloaded or the process
    /// exits. With that thread gone, leaving ends the process. The control service opens a
    /// card on one thread and closes it on another, so the first scan is made here on a
    /// thread that stays, and nothing unloads the library.
    ///
    /// A host without the library is asked again each time, so installing it takes effect
    /// at the next scan.
    fn library() -> Result<(&'static Library, &'static str), DtError> {
        type Loaded = (&'static Library, &'static str);
        static LOADED: Mutex<Option<Loaded>> = Mutex::new(None);

        let mut loaded = LOADED.lock().unwrap_or_else(|e| e.into_inner());
        if let Some(l) = *loaded {
            return Ok(l);
        }
        let (tell, told) = std::sync::mpsc::channel::<Result<Loaded, DtError>>();
        let failed = |detail: String| DtError::DriverNotAvailable {
            tried: candidates().join(", "),
            detail,
        };
        std::thread::Builder::new()
            .name("hertzforge-uldaq".into())
            .spawn(move || {
                let found = first_load();
                let stay = found.is_ok();
                let _ = tell.send(found);
                if stay {
                    loop {
                        std::thread::park();
                    }
                }
            })
            .map_err(|e| failed(format!("its thread did not start: {e}")))?;
        let l = told
            .recv()
            .map_err(|_| failed("its thread ended while loading it".into()))??;
        *loaded = Some(l);
        Ok(l)
    }

    /// Load the library and make its first scan, on the calling thread.
    fn first_load() -> Result<(&'static Library, &'static str), DtError> {
        let names = candidates();
        let mut why = Vec::new();
        for name in &names {
            // SAFETY: loading runs the library's initialisers; uldaq's are its own
            // static setup.
            match unsafe { Library::new(name) } {
                Ok(lib) => {
                    // Kept for the life of the process: see `library`.
                    let lib: &'static Library = Box::leak(Box::new(lib));
                    let name: &'static str = Box::leak(name.clone().into_boxed_str());
                    // What it finds is nothing to this scan, and a failure is told by
                    // the caller's own.
                    let _ = Uldaq::bind(lib, name)?.inventory();
                    return Ok((lib, name));
                }
                Err(e) => why.push(format!("{name}: {e}")),
            }
        }
        Err(DtError::DriverNotAvailable {
            tried: names.join(", "),
            detail: why.join("; "),
        })
    }

    impl Uldaq {
        /// Load the library and resolve every entry point.
        pub fn load() -> Result<Self, DtError> {
            let (lib, name) = library()?;
            Self::bind(lib, name)
        }

        fn bind(lib: &'static Library, name: &str) -> Result<Self, DtError> {
            macro_rules! sym {
                ($s:literal) => {{
                    // SAFETY: the type is the prototype in uldaq.h 1.2.2.
                    let f = unsafe { lib.get(concat!($s, "\0").as_bytes()) }.map_err(|e| {
                        DtError::MissingSymbol {
                            symbol: $s,
                            detail: format!("{name}: {e}"),
                        }
                    })?;
                    *f
                }};
            }
            let api = Api {
                inventory: sym!("ulGetDaqDeviceInventory"),
                create: sym!("ulCreateDaqDevicePtr"),
                connect: sym!("ulConnectDaqDevice"),
                disconnect: sym!("ulDisconnectDaqDevice"),
                release: sym!("ulReleaseDaqDevice"),
                config_str: sym!("ulDevGetConfigStr"),
                ai_set_config: sym!("ulAISetConfig"),
                daq_in_scan: sym!("ulDaqInScan"),
                daq_in_status: sym!("ulDaqInScanStatus"),
                daq_in_stop: sym!("ulDaqInScanStop"),
                aout_scan: sym!("ulAOutScan"),
                aout_status: sym!("ulAOutScanStatus"),
                aout_stop: sym!("ulAOutScanStop"),
                aout: sym!("ulAOut"),
                err_msg: sym!("ulGetErrMsg"),
                // Not in uldaq itself: a library that has it can mute the output.
                // SAFETY: the type is the prototype the function is built with.
                mute: unsafe { lib.get(b"hertzforge_dt9837_mute\0") }
                    .ok()
                    .map(|f| *f),
            };
            Ok(Uldaq {
                api,
                handle: None,
                descriptor: None,
                in_ring: None,
                out_ring: None,
            })
        }

        fn err(&self, code: c_int, context: &str) -> DtError {
            let mut buf = [0 as c_char; ERR_MSG_LEN];
            // SAFETY: the buffer is ERR_MSG_LEN long, as the call requires.
            unsafe { (self.api.err_msg)(code, buf.as_mut_ptr()) };
            let text = text(&buf);
            match code {
                ERR_OVERRUN => DtError::Overrun(format!("{context}: {text}")),
                ERR_UNDERRUN => DtError::Underrun(format!("{context}: {text}")),
                _ => DtError::Driver {
                    code,
                    text,
                    context: context.to_string(),
                },
            }
        }

        fn check(&self, code: c_int, context: &str) -> Result<(), DtError> {
            if code == ERR_NO_ERROR {
                Ok(())
            } else {
                Err(self.err(code, context))
            }
        }

        fn handle(&self) -> Result<Handle, DtError> {
            self.handle
                .ok_or_else(|| DtError::Config("the module is not open".into()))
        }

        fn inventory(&self) -> Result<Vec<DaqDeviceDescriptor>, DtError> {
            let mut list = [DaqDeviceDescriptor::default(); MAX_DEVICES];
            let mut n = MAX_DEVICES as c_uint;
            // SAFETY: `list` holds `n` descriptors; the call writes at most `n`
            // and sets `n` to the count found.
            let code = unsafe { (self.api.inventory)(USB_IFC, list.as_mut_ptr(), &mut n) };
            self.check(code, "listing USB modules")?;
            Ok(list[..(n as usize).min(MAX_DEVICES)].to_vec())
        }

        fn status(&self, f: FnStatus, what: &str) -> Result<ScanState, DtError> {
            let h = self.handle()?;
            let mut status: c_int = 0;
            let mut x = TransferStatus::default();
            // SAFETY: both out-pointers are to live locals.
            let code = unsafe { f(h, &mut status, &mut x) };
            let error = if code == ERR_NO_ERROR {
                None
            } else {
                let e = self.err(code, what);
                if let DtError::Driver { code, .. } = &e {
                    if crate::driver::is_device_gone(*code) {
                        return Err(e);
                    }
                }
                Some(e)
            };
            let _ = x.current_scan_count;
            Ok(ScanState {
                running: status == SS_RUNNING,
                total_samples: x.current_total_count,
                current_index: x.current_index,
                error,
            })
        }

        fn range_code(r: InputRange) -> c_int {
            match r {
                InputRange::Bip10V => BIP10VOLTS,
                InputRange::Bip1V => BIP1VOLTS,
            }
        }

        fn in_scan(&mut self, spec: &InputScanSpec, ring: &ScanBuffer) -> Result<f64, DtError> {
            let h = self.handle()?;
            let mut chans: Vec<DaqInChanDescriptor> = spec
                .channels
                .iter()
                .map(|(c, r)| DaqInChanDescriptor {
                    channel: *c as c_int,
                    kind: DAQI_ANALOG_SE,
                    range: Self::range_code(*r),
                    reserved: [0; 64],
                })
                .collect();
            if spec.with_readback {
                chans.push(DaqInChanDescriptor {
                    channel: 0,
                    kind: DAQI_DAC,
                    range: BIP10VOLTS,
                    reserved: [0; 64],
                });
            }
            let cols = chans.len();
            if cols == 0 || !ring.len().is_multiple_of(cols) {
                return Err(DtError::config("the input ring does not hold whole frames"));
            }
            let mut rate = spec.rate_hz;
            // SAFETY: `chans` has `cols` descriptors; the ring holds
            // `ring.len() / cols` frames of `cols` doubles and is kept alive in
            // `self.in_ring` until the scan is stopped.
            let code = unsafe {
                (self.api.daq_in_scan)(
                    h,
                    chans.as_mut_ptr(),
                    cols as c_int,
                    (ring.len() / cols) as c_int,
                    &mut rate,
                    SO_CONTINUOUS,
                    0,
                    ring.as_mut_ptr(),
                )
            };
            self.check(code, "starting the input scan")?;
            leak_unstopped(self.in_ring.replace(ring.clone()));
            Ok(rate)
        }

        fn out_scan(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError> {
            let h = self.handle()?;
            let mut rate = rate_hz;
            // SAFETY: the ring holds `ring.len()` doubles for one channel and
            // is kept alive in `self.out_ring` until the scan is stopped.
            let code = unsafe {
                (self.api.aout_scan)(
                    h,
                    0,
                    0,
                    BIP10VOLTS,
                    ring.len() as c_int,
                    &mut rate,
                    SO_CONTINUOUS,
                    0,
                    ring.as_mut_ptr(),
                )
            };
            self.check(code, "starting the output scan")?;
            leak_unstopped(self.out_ring.replace(ring.clone()));
            Ok(rate)
        }
    }

    impl DtDriver for Uldaq {
        fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError> {
            Ok(self
                .inventory()?
                .iter()
                .map(|d| DeviceDescriptor {
                    id: format!("uldaq:{}", text(&d.unique_id)),
                    product: text(&d.product_name),
                    serial: text(&d.unique_id),
                    simulated: false,
                })
                .collect())
        }

        fn open(&mut self, id: &str) -> Result<(), DtError> {
            let want = id.strip_prefix("uldaq:").unwrap_or(id);
            let mut d = self
                .inventory()?
                .into_iter()
                .find(|d| text(&d.unique_id) == want)
                .ok_or_else(|| DtError::NoDevice(format!("no DT9837A found with id {id:?}")))?;
            // SAFETY: the descriptor is a live local the call only reads.
            let h = unsafe { (self.api.create)(&mut d) };
            if h == 0 {
                return Err(DtError::Driver {
                    code: ERR_DEV_NOT_FOUND,
                    text: "the library returned no handle".into(),
                    context: format!("creating a handle for {id}"),
                });
            }
            // SAFETY: `h` is the handle just created. It starts the thread that takes the samples.
            let code = crate::control_thread::raise_started_by(|| unsafe { (self.api.connect)(h) });
            if code != ERR_NO_ERROR {
                // SAFETY: release the handle created above.
                unsafe { (self.api.release)(h) };
                return Err(self.err(code, &format!("connecting to {id}")));
            }
            self.handle = Some(h);
            self.descriptor = Some(d);
            Ok(())
        }

        fn identity(&mut self) -> Result<(String, String, String), DtError> {
            let h = self.handle()?;
            let d = self
                .descriptor
                .ok_or_else(|| DtError::Config("the module is not open".into()))?;
            let mut buf = [0 as c_char; 64];
            let mut len = buf.len() as c_uint;
            // SAFETY: `buf` is `len` long; the call writes at most that.
            let code = unsafe {
                (self.api.config_str)(
                    h,
                    DEV_CFG_VER_STR,
                    DEV_VER_FW_MAIN,
                    buf.as_mut_ptr(),
                    &mut len,
                )
            };
            let firmware = if code == ERR_NO_ERROR {
                text(&buf)
            } else {
                String::new()
            };
            Ok((text(&d.product_name), text(&d.unique_id), firmware))
        }

        fn configure_input(&mut self, channel: u32, setup: InputSetup) -> Result<(), DtError> {
            let h = self.handle()?;
            let coupling = match setup.coupling {
                Coupling::Ac => CM_AC,
                Coupling::Dc => CM_DC,
            };
            let iepe = if setup.iepe {
                IEPE_ENABLED
            } else {
                IEPE_DISABLED
            };
            // SAFETY: plain value calls on an open handle.
            let code = unsafe {
                (self.api.ai_set_config)(h, AI_CFG_CHAN_COUPLING_MODE, channel, coupling)
            };
            self.check(code, &format!("setting input {channel}'s coupling"))?;
            // SAFETY: as above.
            let code = unsafe { (self.api.ai_set_config)(h, AI_CFG_CHAN_IEPE_MODE, channel, iepe) };
            self.check(code, &format!("setting input {channel}'s IEPE current"))
        }

        fn probe_rates(
            &mut self,
            rate_hz: f64,
            with_output: bool,
        ) -> Result<(f64, Option<f64>), DtError> {
            // A short input scan reports the rate the PLL gives.
            let spec = InputScanSpec {
                channels: vec![(0, InputRange::Bip10V)],
                with_readback: false,
                rate_hz,
                block_frames: 0,
            };
            let ring = ScanBuffer::zeros(((rate_hz.max(1000.0)) as usize).max(4096));
            let input = self.in_scan(&spec, &ring);
            let _ = self.stop_input_scan();
            let input = input?;
            // The output is not started to learn its rate: starting it again after
            // could pulse it. Its clock is the same kind of PLL, and the scan that
            // drives is refused if it starts at any other rate.
            Ok((input, with_output.then_some(input)))
        }

        fn start_input_scan(
            &mut self,
            spec: &InputScanSpec,
            ring: &ScanBuffer,
        ) -> Result<f64, DtError> {
            self.in_scan(spec, ring)
        }

        fn input_status(&mut self) -> Result<ScanState, DtError> {
            self.status(self.api.daq_in_status, "input scan status")
        }

        fn stop_input_scan(&mut self) -> Result<(), DtError> {
            let h = self.handle()?;
            // SAFETY: a plain call on an open handle.
            let code = unsafe { (self.api.daq_in_stop)(h) };
            // The buffer is released only once its scan has stopped: the
            // library's transfer thread may still be writing into it.
            self.check(
                code,
                "stopping the input scan (its buffer is kept until a stop succeeds)",
            )?;
            self.in_ring = None;
            Ok(())
        }

        fn start_output_scan(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError> {
            self.out_scan(rate_hz, ring)
        }

        fn output_status(&mut self) -> Result<ScanState, DtError> {
            self.status(self.api.aout_status, "output scan status")
        }

        fn stop_output_scan(&mut self) -> Result<(), DtError> {
            let h = self.handle()?;
            // SAFETY: a plain call on an open handle.
            let code = unsafe { (self.api.aout_stop)(h) };
            // The buffer is released only once its scan has stopped: the
            // library's transfer thread may still be reading it.
            self.check(
                code,
                "stopping the output scan (its buffer is kept until a stop succeeds)",
            )?;
            self.out_ring = None;
            Ok(())
        }

        fn write_output_value(&mut self, volts: f64) -> Result<(), DtError> {
            let h = self.handle()?;
            // SAFETY: a plain value call on an open handle.
            let code = unsafe { (self.api.aout)(h, 0, BIP10VOLTS, 0, volts.clamp(-10.0, 10.0)) };
            self.check(code, "writing the output")
        }

        fn output_lead_frames(&self, rate_hz: f64) -> usize {
            uldaq_output_lead_frames(rate_hz)
        }

        fn clock_binding(&self) -> (DriverBinding, &'static str) {
            (DriverBinding::Uldaq, START_SEPARATE_INPUT_FIRST)
        }

        /// On macOS, the worst of 3 to 19 stops at each rate, command to under 20 mV: 894 ms at
        /// 10 kHz, 698 at 12.8, 524 at 25.6, 490 at 46.875 and 445 at 51.2. The bound the
        /// backend states is 84 ms or more past each.
        fn abort_timed_hz(&self) -> Option<(f64, f64)> {
            cfg!(target_os = "macos").then_some((10_000.0, 51_200.0))
        }

        fn mute_output(&mut self, on: bool) -> Result<bool, DtError> {
            let h = self.handle()?;
            let Some(mute) = self.api.mute else {
                return Ok(false);
            };
            // SAFETY: a plain call on the open handle.
            let code = unsafe { mute(h, c_int::from(on)) };
            let what = if on {
                "muting the output"
            } else {
                "unmuting the output"
            };
            self.check(code, what).map(|()| true)
        }

        fn zero_after_stop(&self) -> std::time::Duration {
            crate::driver::ZERO_AFTER_STOP
        }

        /// Measured on a card: a second scan put -9.9 V on the output for 80 us as it
        /// started, playing silence.
        fn keeps_output(&self) -> bool {
            true
        }

        fn close(&mut self) {
            if let Some(h) = self.handle.take() {
                // SAFETY: plain calls on the open handle, which is then gone.
                let (in_code, out_code) = unsafe {
                    let i = (self.api.daq_in_stop)(h);
                    let o = (self.api.aout_stop)(h);
                    (self.api.disconnect)(h);
                    (self.api.release)(h);
                    (i, o)
                };
                // A scan whose stop failed may still be served by a library
                // thread; its buffer is leaked rather than freed under it.
                if in_code != ERR_NO_ERROR {
                    leak_unstopped(self.in_ring.take());
                }
                if out_code != ERR_NO_ERROR {
                    leak_unstopped(self.out_ring.take());
                }
            }
            self.in_ring = None;
            self.out_ring = None;
            self.descriptor = None;
        }
    }

    /// Leak a scan buffer the library may still use: one whose stop did not
    /// succeed. Freeing it could let the library's transfer thread read or
    /// write freed memory; a leak of one ring is the lesser harm.
    fn leak_unstopped(ring: Option<ScanBuffer>) {
        if let Some(r) = ring {
            std::mem::forget(r);
        }
    }

    impl Drop for Uldaq {
        fn drop(&mut self) {
            self.close();
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn the_override_is_tried_first_then_the_usual_names() {
        let c = candidates();
        assert!(c.iter().any(|n| n.contains("libuldaq")));
        if let Ok(p) = std::env::var(ULDAQ_PATH_ENV) {
            assert_eq!(c[0], p);
        }
    }

    #[test]
    #[cfg(not(windows))]
    fn a_missing_library_is_driver_not_available_naming_what_was_tried() {
        // Only meaningful where the library is absent; where it is present the
        // ignored smoke test covers the other side.
        match imp::Uldaq::load() {
            Err(DtError::DriverNotAvailable { tried, detail }) => {
                assert!(tried.contains("libuldaq"), "{tried}");
                assert!(!detail.is_empty());
            }
            Err(other) => panic!("unexpected: {other}"),
            Ok(_) => {}
        }
    }
}
