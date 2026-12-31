//! The DT-Open Layers binding: the DT9837A's driver on Windows, through the
//! DataAcq SDK's `oldaapi64.dll` and `olmem64.dll`, loaded at run time.
//!
//! Two layers. [`api`] is the thinnest: the raw function table and nothing
//! else, so everything that decides anything is here, written against the
//! [`OlApi`] trait and tested on any host against a fake of the SDK's queue
//! model (`fake.rs`).
//!
//! # The queue model, adapted to the driver seam
//!
//! The SDK moves samples in buffers through three queues per subsystem: ready,
//! in process, done. The driver seam ([`crate::driver::DtDriver`]) speaks of a
//! circular host ring and a running sample count. [`OlDriver`] joins the two:
//!
//! - **Input.** A pool of buffers sized from the loop's block sits on the A/D's
//!   ready queue. Each buffer the A/D fills is taken off the done queue,
//!   converted from codes to volts and copied into the ring at the running
//!   count, and put back on the ready queue. Wrap mode is `OL_WRP_NONE`: if
//!   the ready queue runs dry the A/D stops, and that is reported as an
//!   overrun, never skipped.
//! - **Output.** A pool of [`OUT_BUFFERS`] buffers of about 10 ms each. Each is
//!   filled from the ring at the running count when it is handed to the D/A,
//!   so the ring's own rule holds: drive is copied when it is taken, and a
//!   slot the loop has not written holds zeros. Wrap mode is `OL_WRP_NONE`
//!   (`OL_WRP_MULTIPLE` and `OL_WRP_SINGLE` repeat a buffer, which would replay
//!   old drive). A ready queue that runs dry stops the D/A; that is reported
//!   as an underrun, and the backend's ring ends the run on it.
//!   A module takes [`CARD_HOLDS`] samples as it starts, so that much silence is
//!   queued ahead of the drive.
//! - **Start.** The input runs alone from arm, for the IEPE settle. When the
//!   output starts, the input is stopped, its buffers are returned, and both
//!   are started from one simultaneous-start list. `olDaStart` is never called
//!   on a subsystem on a list. The clock key records this start method
//!   ([`crate::clock::START_SIMULTANEOUS_LIST`]); no shared clock is claimed.
//! - **Stop.** A stopped D/A holds the last value it played, so zeros are
//!   queued until the last of the drive has left the module, and `olDaStop`
//!   ends the scan on them. An output that stopped under the binding is
//!   brought down by a scan of zeros. No single value is ever written: on the
//!   other binding that write, after a scan, put a 10 V pulse on the output.
//!
//! # Notification: polling
//!
//! The SDK's documented notification is window messages. This binding polls
//! instead, with no window and no callback: [`Core::service`] reads
//! `olDaGetQueueSize(OL_QUE_DONE)`, takes buffers with `olDaGetBuffer`, and
//! asks `olDaIsRunning`. It runs from every status call and from a keeper
//! thread every [`KEEPER_POLL`], so buffers keep moving between runs when the
//! backend is not reading. Overrun and underrun surface as a subsystem that
//! stopped with its ready queue empty; a removed module surfaces as a call
//! failing with a link-lost code ([`is_link_lost`]).
//!
//! Polling moves both queues on a DT9837A from a program with no window. That a
//! removed module answers the polled calls with a link-lost code is not
//! confirmed; the documented alternative is a message-only window registered
//! with `olDaSetWndHandle`.
//!
//! # Sample format
//!
//! Never assumed. Each buffer's container width and data bits are read with
//! `olDmGetDataWidth` and `olDmGetDataBits`; codes convert to volts from
//! `olDaGetRange`, `olDaGetResolution` and `olDaGetEncoding` (offset binary on
//! the DT9837A, per its manual), and the gain is applied here.

// The binding is reached from `DriverChoice::Native` on Windows only; on other
// hosts it compiles and is exercised by the tests.
#![cfg_attr(not(windows), allow(dead_code))]

pub(crate) mod api;
#[cfg(test)]
pub(crate) mod fake;

use crate::clock::{DriverBinding, START_SIMULTANEOUS_LIST};
use crate::driver::{
    Coupling, DeviceDescriptor, DtDriver, InputRange, InputScanSpec, InputSetup, OutputFrontier,
    ScanBuffer, ScanState,
};
use crate::error::DtError;
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex, MutexGuard};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};

/// The device-id prefix of every module this binding lists.
pub const OL_PREFIX: &str = "openlayers:";

/// An `ECODE`: the SDK's status, an unsigned 32-bit value.
pub(crate) type Ecode = u32;

/// A device handle (`HDEV`), pointer-sized and opaque.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct Hdev(pub usize);
/// A subsystem handle (`HDASS`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct Hdass(pub usize);
/// A buffer handle (`HBUF`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct Hbuf(pub usize);
/// A simultaneous-start list handle (`HSSLIST`).
#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub(crate) struct HssList(pub usize);

// Values from the SDK's headers (OLDADEFS.H, OLERRORS.H), restated here.
pub(crate) const OLSS_AD: u32 = 0;
pub(crate) const OLSS_DA: u32 = 1;
pub(crate) const OL_ENC_BINARY: u32 = 200;
pub(crate) const OL_ENC_2SCOMP: u32 = 201;
pub(crate) const OL_TRG_SOFT: u32 = 300;
pub(crate) const OL_CLK_INTERNAL: u32 = 400;
pub(crate) const OL_DF_CONTINUOUS: u32 = 800;
pub(crate) const OL_WRP_NONE: u32 = 1000;
pub(crate) const OL_QUE_READY: u32 = 1100;
pub(crate) const OL_QUE_DONE: u32 = 1101;
/// `COUPLING_TYPE`: DC, AC.
pub(crate) const COUPLING_DC: u32 = 0;
pub(crate) const COUPLING_AC: u32 = 1;
/// `EXCITATION_CURRENT_SRC`: internal, external, disabled.
pub(crate) const EXCITATION_INTERNAL: u32 = 0;
pub(crate) const EXCITATION_DISABLED: u32 = 2;
/// `OLSSC` capabilities, numbered as the V7 header counts them. Two header
/// versions number this enum differently, so the A/D's answer to
/// `OLSSC_SUP_CONTINUOUS` is checked at open before any other is trusted.
pub(crate) const OLSSC_SUP_CONTINUOUS: u32 = 35;
pub(crate) const OLSSC_SUP_SIMULTANEOUS_START: u32 = 51;
pub(crate) const OLSSC_SUP_AC_COUPLING: u32 = 103;
pub(crate) const OLSSC_SUP_DC_COUPLING: u32 = 104;
pub(crate) const OLSSC_SUP_INTERNAL_EXCITATION_CURRENT_SOURCE: u32 = 106;
pub(crate) const OLSSC_SUP_IEPE: u32 = 148;
/// Error codes the binding acts on.
pub(crate) const OLBADDEVHANDLE: Ecode = 39;
pub(crate) const OLNOTRUNNING: Ecode = 28;
pub(crate) const OLBADSSHANDLE: Ecode = 40;
pub(crate) const OLADOVRRN: Ecode = 61;
pub(crate) const OLDAUNDRRN: Ecode = 63;
pub(crate) const OLNOBOARDSINSTALLED: Ecode = 78;
pub(crate) const OLTOOMANYSAMPLES: Ecode = 218;

/// The A/D channel that reads the D/A back (the DT9837A's manual).
pub const READBACK_CHANNEL: u32 = 7;
/// The DT9837A's internal IEPE excitation current, amps.
pub const IEPE_CURRENT_A: f64 = 0.004;
/// Output buffers in the pool.
pub const OUT_BUFFERS: usize = 16;
/// Output samples the module holds beyond the queued buffers, at every rate from 10 to
/// 51.2 kHz: what a DT9837A took at each start, and stayed ahead by.
pub const CARD_HOLDS: usize = 4096;
/// Added to the bound stated for an emergency stop, so that none timed was longer: read back
/// through the input, 40 of them came up to 1,600 samples past the rest of the sum.
pub const ABORT_MARGIN: usize = 2048;
/// The keeper thread's poll period.
pub const KEEPER_POLL: Duration = Duration::from_millis(2);
/// Seconds of input the A/D's buffer pool holds.
pub const IN_POOL_S: f64 = 0.5;
/// The shortest input buffer, seconds. The SDK gives back one buffer every 15.6 ms at most,
/// however short it is: with shorter ones the input falls behind the module.
pub const IN_BUFFER_S: f64 = 0.020;
/// How late the SDK may give back a full input buffer: 31 ms was the most over blocks of 20 to
/// 80 ms on a module, and this is past it.
pub const INPUT_LATE_BY: Duration = Duration::from_millis(50);
/// The fewest input buffers (the SDK's manual asks for at least three).
pub const MIN_IN_BUFFERS: usize = 4;
const MAX_IN_BUFFERS: usize = 512;
const STOP_WAIT_EXTRA: Duration = Duration::from_millis(50);
/// Past the time the module's own samples take to play.
const EMPTY_EXTRA: Duration = Duration::from_millis(20);

/// True for the codes taken to mean the module is gone. The SDK has no
/// dedicated "device removed" code (removal is a window message); a handle the
/// driver no longer knows, or no board at all, is read as the link lost.
pub(crate) fn is_link_lost(code: Ecode) -> bool {
    matches!(code, OLBADDEVHANDLE | OLBADSSHANDLE | OLNOBOARDSINSTALLED)
}

/// Samples in one output buffer at `rate_hz`: about 10 ms, a power of two.
pub fn out_buffer_samples(rate_hz: f64) -> usize {
    ((rate_hz.max(1.0) * 0.010).ceil() as usize)
        .next_power_of_two()
        .clamp(128, 4096)
}

/// Samples the binding holds ahead of the output pin at `rate_hz`: the pool on
/// the D/A's queues plus what the module holds itself.
pub fn output_lead_frames(rate_hz: f64) -> usize {
    OUT_BUFFERS * out_buffer_samples(rate_hz) + CARD_HOLDS
}

/// What the binding needs from the SDK: exactly the calls it makes. The loaded
/// table implements it ([`api::OlLib`]), and so does the fake the tests run on.
pub(crate) trait OlApi: Send {
    /// The installed boards' names (`olDaEnumBoards`).
    fn enum_boards(&self) -> Result<Vec<String>, Ecode>;
    /// A board's model name (`olDaGetBoardInfo`).
    fn board_model(&self, name: &str) -> Result<String, Ecode>;
    fn initialize(&self, name: &str) -> Result<Hdev, Ecode>;
    fn terminate(&self, dev: Hdev) -> Result<(), Ecode>;
    /// The driver's version string (`olDaGetDriverVersion`).
    fn driver_version(&self, dev: Hdev) -> Result<String, Ecode>;
    /// The serial number (`olDaGetHardwareInfo`), when the SDK exports it.
    fn serial_number(&self, dev: Hdev) -> Option<u32>;
    fn get_dass(&self, dev: Hdev, ss: u32, element: u32) -> Result<Hdass, Ecode>;
    fn release_dass(&self, ss: Hdass) -> Result<(), Ecode>;
    fn ss_caps(&self, ss: Hdass, cap: u32) -> Result<u32, Ecode>;
    fn set_data_flow(&self, ss: Hdass, flow: u32) -> Result<(), Ecode>;
    fn set_channel_list_size(&self, ss: Hdass, n: u32) -> Result<(), Ecode>;
    fn set_channel_list_entry(&self, ss: Hdass, entry: u32, chan: u32) -> Result<(), Ecode>;
    fn set_gain_list_entry(&self, ss: Hdass, entry: u32, gain: f64) -> Result<(), Ecode>;
    fn set_trigger(&self, ss: Hdass, trigger: u32) -> Result<(), Ecode>;
    fn set_clock_source(&self, ss: Hdass, source: u32) -> Result<(), Ecode>;
    fn set_clock_frequency(&self, ss: Hdass, hz: f64) -> Result<(), Ecode>;
    fn clock_frequency(&self, ss: Hdass) -> Result<f64, Ecode>;
    fn set_wrap_mode(&self, ss: Hdass, mode: u32) -> Result<(), Ecode>;
    fn set_coupling(&self, ss: Hdass, chan: u32, coupling: u32) -> Result<(), Ecode>;
    fn set_excitation_source(&self, ss: Hdass, chan: u32, source: u32) -> Result<(), Ecode>;
    fn set_excitation_value(&self, ss: Hdass, chan: u32, amps: f64) -> Result<(), Ecode>;
    fn config(&self, ss: Hdass) -> Result<(), Ecode>;
    fn start(&self, ss: Hdass) -> Result<(), Ecode>;
    fn stop(&self, ss: Hdass) -> Result<(), Ecode>;
    fn abort(&self, ss: Hdass) -> Result<(), Ecode>;
    fn flush_buffers(&self, ss: Hdass) -> Result<(), Ecode>;
    fn is_running(&self, ss: Hdass) -> Result<bool, Ecode>;
    /// `(max, min)` volts (`olDaGetRange`).
    fn range(&self, ss: Hdass) -> Result<(f64, f64), Ecode>;
    fn resolution(&self, ss: Hdass) -> Result<u32, Ecode>;
    fn encoding(&self, ss: Hdass) -> Result<u32, Ecode>;
    fn put_buffer(&self, ss: Hdass, buf: Hbuf) -> Result<(), Ecode>;
    /// The next buffer off the done queue, or `None` when it is empty.
    fn get_buffer(&self, ss: Hdass) -> Result<Option<Hbuf>, Ecode>;
    fn queue_size(&self, ss: Hdass, queue: u32) -> Result<u32, Ecode>;
    fn ss_list(&self) -> Result<HssList, Ecode>;
    fn put_on_ss_list(&self, list: HssList, ss: Hdass) -> Result<(), Ecode>;
    fn ss_prestart(&self, list: HssList) -> Result<(), Ecode>;
    fn ss_start(&self, list: HssList) -> Result<(), Ecode>;
    fn release_ss_list(&self, list: HssList) -> Result<(), Ecode>;
    /// The SDK's text for a code (`olDaGetErrorString`).
    fn error_text(&self, code: Ecode) -> String;
    /// A buffer of `samples` samples of `sample_bytes` each (`olDmCallocBuffer`).
    fn alloc_buffer(&self, samples: u32, sample_bytes: u32) -> Result<Hbuf, Ecode>;
    fn free_buffer(&self, buf: Hbuf) -> Result<(), Ecode>;
    /// Bytes per sample in the buffer (`olDmGetDataWidth`).
    fn data_width(&self, buf: Hbuf) -> Result<u32, Ecode>;
    /// Data bits per sample (`olDmGetDataBits`).
    fn data_bits(&self, buf: Hbuf) -> Result<u32, Ecode>;
    fn valid_samples(&self, buf: Hbuf) -> Result<u32, Ecode>;
    fn set_valid_samples(&self, buf: Hbuf, n: u32) -> Result<(), Ecode>;
    /// Copy the first `n` samples of `width` bytes out of the buffer.
    fn read_samples(&self, buf: Hbuf, n: u32, width: u32, out: &mut Vec<u8>) -> Result<(), Ecode>;
    /// Copy `bytes` to the start of the buffer.
    fn write_samples(&self, buf: Hbuf, bytes: &[u8]) -> Result<(), Ecode>;
}

/// The conversion between codes and volts for one subsystem.
#[derive(Debug, Clone, Copy, PartialEq)]
pub(crate) struct Conv {
    pub max: f64,
    pub min: f64,
    pub resolution: u32,
    pub encoding: u32,
}

impl Conv {
    fn read(api: &dyn OlApi, ss: Hdass) -> Result<Conv, Ecode> {
        let (max, min) = api.range(ss)?;
        Ok(Conv {
            max,
            min,
            resolution: api.resolution(ss)?,
            encoding: api.encoding(ss)?,
        })
    }

    fn check(&self, what: &str) -> Result<(), DtError> {
        let ok_enc = matches!(self.encoding, OL_ENC_BINARY | OL_ENC_2SCOMP);
        if !(1..=32).contains(&self.resolution)
            || !ok_enc
            || self.max.partial_cmp(&self.min) != Some(std::cmp::Ordering::Greater)
        {
            return Err(DtError::config(format!(
                "the {what} reports resolution {} bits, encoding {} and range {}..{} V, which \
                 this binding does not convert",
                self.resolution, self.encoding, self.min, self.max
            )));
        }
        Ok(())
    }

    fn mask(&self) -> u64 {
        (1u64 << self.resolution) - 1
    }

    /// Volts at the input of a channel at `gain`, for a raw code.
    pub fn code_to_volts(&self, raw: u32, gain: f64) -> f64 {
        let mut code = u64::from(raw) & self.mask();
        if self.encoding == OL_ENC_2SCOMP {
            code ^= 1u64 << (self.resolution - 1);
        }
        let span = self.max - self.min;
        (self.min + span * code as f64 / (1u64 << self.resolution) as f64) / gain
    }

    /// The code for `volts` at `gain`, clamped to the converter's codes.
    pub fn volts_to_code(&self, volts: f64, gain: f64) -> u32 {
        let full = (1u64 << self.resolution) as f64;
        let x = ((volts * gain - self.min) / (self.max - self.min) * full).round();
        let mut code = x.clamp(0.0, full - 1.0) as u64;
        if self.encoding == OL_ENC_2SCOMP {
            code ^= 1u64 << (self.resolution - 1);
        }
        code as u32
    }
}

/// Bytes per sample to allocate for a converter of `resolution` bits.
fn alloc_bytes(resolution: u32) -> u32 {
    resolution.div_ceil(8).next_power_of_two()
}

/// One little-endian sample of `width` bytes.
pub(crate) fn decode(bytes: &[u8]) -> u32 {
    bytes
        .iter()
        .rev()
        .fold(0u32, |acc, b| (acc << 8) | u32::from(*b))
}

fn check_width(width: u32, bits: u32, conv: &Conv) -> Result<(), DtError> {
    if !(1..=4).contains(&width) || width * 8 < conv.resolution || bits < conv.resolution {
        return Err(DtError::config(format!(
            "a buffer reports {width}-byte samples with {bits} data bits for a {}-bit \
             converter; this binding does not read that layout",
            conv.resolution
        )));
    }
    Ok(())
}

fn gain_of(r: InputRange) -> f64 {
    match r {
        InputRange::Bip10V => 1.0,
        InputRange::Bip1V => 10.0,
    }
}

/// The input scan.
struct InScan {
    ring: ScanBuffer,
    /// Ring columns per frame.
    cols: usize,
    /// The analog columns' gains, in ring order.
    gains: Vec<f64>,
    /// The ring has a readback column.
    readback_wanted: bool,
    /// The A/D's channel list carries the readback.
    readback_live: bool,
    conv: Conv,
    pool: Vec<Hbuf>,
    buf_frames: usize,
    /// The A/D's clock, Hz.
    rate_hz: f64,
    total: u64,
    /// Frames still to drop: those taken while the output's silent lead-in plays, so that
    /// the first frame kept is the one the first frame of drive plays in.
    skip: usize,
    running: bool,
    error: Option<DtError>,
}

impl InScan {
    fn list_len(&self) -> usize {
        self.gains.len() + usize::from(self.readback_live)
    }
}

/// The output scan.
struct OutScan {
    ring: ScanBuffer,
    conv: Conv,
    pool: Vec<Hbuf>,
    buf_samples: usize,
    /// The D/A's clock, Hz.
    rate_hz: f64,
    total: u64,
    running: bool,
    error: Option<DtError>,
    /// One past the last sample handed over that was not 0 V; 0 when all were.
    drive_end: u64,
    /// Buffers of silence queued ahead of the first drive, each freed once played.
    lead_in: Vec<Hbuf>,
    /// Stopping: every further buffer is zeros, whatever the ring holds.
    closing: bool,
    /// The loop's write frontier, when the backend handed one over.
    frontier: Option<Arc<OutputFrontier>>,
}

impl OutScan {
    /// Every buffer the scan holds.
    fn buffers(&self) -> Vec<Hbuf> {
        self.pool.iter().chain(&self.lead_in).copied().collect()
    }
}

/// The open module.
struct Dev {
    model: String,
    hdev: Hdev,
    ad: Hdass,
    da: Hdass,
    input: Option<InScan>,
    output: Option<OutScan>,
    ss: Option<HssList>,
}

/// The binding's state, shared with the keeper thread.
pub(crate) struct Core {
    api: Box<dyn OlApi>,
    dev: Option<Dev>,
    notes: Vec<String>,
    raw: Vec<u8>,
    /// The frontier for the next output scan.
    frontier: Option<Arc<OutputFrontier>>,
    /// The rate of an output scan that stopped before its drive had played out: the pin holds
    /// the last value it played.
    held_hz: Option<f64>,
    /// The input's count when the last output start restarted it with the output.
    restarted_at: Option<u64>,
}

impl Core {
    fn err(&self, code: Ecode, context: &str) -> DtError {
        let text = self.api.error_text(code);
        ol_error(code, text, context)
    }

    fn dev(&self) -> Result<&Dev, DtError> {
        self.dev
            .as_ref()
            .ok_or_else(|| DtError::Config("the module is not open".into()))
    }

    /// The one place the queues are polled: move every finished input buffer
    /// into the ring, refill every finished output buffer from it, and notice
    /// a subsystem that stopped on its own. Called from every status call and
    /// by the keeper thread. Errors stay with their scan; only a lost link is
    /// returned.
    pub(crate) fn service(&mut self) -> Result<(), DtError> {
        let Core { api, dev, raw, .. } = self;
        let Some(dev) = dev.as_mut() else {
            return Ok(());
        };
        let api = api.as_ref();
        if let Some(inp) = dev.input.as_mut().filter(|i| i.running) {
            let r = (|| {
                let what = "polling the A/D";
                // Whether it runs, and what it had left, before any buffer is
                // handed back to it.
                if api.is_running(dev.ad).map_err(|c| ol(api, c, what))? {
                    return drain_input(api, dev.ad, inp, raw);
                }
                let ready = api
                    .queue_size(dev.ad, OL_QUE_READY)
                    .map_err(|c| ol(api, c, what))?;
                // Keep what finished before it stopped, then say why.
                drain_input(api, dev.ad, inp, raw)?;
                Err(if ready == 0 {
                    DtError::Overrun(
                        "the A/D stopped: its ready queue ran dry (OL_WRP_NONE), so the host \
                         did not return buffers in time and samples were lost"
                            .into(),
                    )
                } else {
                    DtError::Overrun(format!(
                        "the A/D stopped on its own with {ready} buffer(s) still ready"
                    ))
                })
            })();
            if let Err(e) = r {
                inp.running = false;
                inp.error = Some(e.clone());
                if matches!(e, DtError::Disconnected(_)) {
                    return Err(e);
                }
            }
        }
        if let Some(out) = dev.output.as_mut().filter(|o| o.running) {
            let r = (|| {
                let running = api
                    .is_running(dev.da)
                    .map_err(|c| ol(api, c, "polling the D/A"))?;
                refill_output(api, dev.da, out, raw)?;
                if running {
                    return Ok(());
                }
                Err(DtError::Underrun(
                    "the D/A stopped: its ready queue ran dry (OL_WRP_NONE), so the host did \
                     not hand it drive in time; the output was stopped"
                        .into(),
                ))
            })();
            if let Err(e) = r {
                out.running = false;
                out.error = Some(e.clone());
                if matches!(e, DtError::Disconnected(_)) {
                    return Err(e);
                }
            }
        }
        Ok(())
    }

    /// Stop a subsystem in order, abort it if it does not stop within `wait`,
    /// and move every buffer to its done queue. Whether it was still running.
    fn halt(&self, ss: Hdass, wait: Duration, what: &str) -> Result<bool, DtError> {
        let api = self.api.as_ref();
        let mut ran = true;
        match api.stop(ss) {
            // One that stopped by itself says so here.
            Ok(()) => {}
            Err(OLNOTRUNNING) => ran = false,
            Err(c) => return Err(self.err(c, &format!("stopping the {what}"))),
        }
        let until = Instant::now() + wait;
        while api
            .is_running(ss)
            .map_err(|c| self.err(c, &format!("stopping the {what}")))?
        {
            if Instant::now() >= until {
                api.abort(ss)
                    .map_err(|c| self.err(c, &format!("aborting the {what}")))?;
                break;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
        api.flush_buffers(ss)
            .map_err(|c| self.err(c, &format!("flushing the {what}'s buffers")))?;
        Ok(ran)
    }

    /// Take every buffer off the done queue and free the pool.
    fn release_pool(&self, ss: Hdass, pool: &[Hbuf]) {
        let api = self.api.as_ref();
        while let Ok(Some(_)) = api.get_buffer(ss) {}
        for b in pool {
            let _ = api.free_buffer(*b);
        }
    }

    fn release_ss(&mut self) {
        if let Some(l) = self.dev.as_mut().and_then(|d| d.ss.take()) {
            let _ = self.api.release_ss_list(l);
        }
    }

    fn stop_input(&mut self) -> Result<(), DtError> {
        let Some(dev) = self.dev.as_mut() else {
            return Ok(());
        };
        let ad = dev.ad;
        let Some(inp) = dev.input.take() else {
            return Ok(());
        };
        let wait = two_buffers(inp.buf_frames, inp.rate_hz);
        let r = self.halt(ad, wait, "A/D");
        if keep_on_failed_stop(&r) {
            // The driver may still fill these buffers: keep them, and the
            // scan, so the next stop tries again.
            self.dev.as_mut().expect("checked above").input = Some(inp);
            return r.map(|_| ());
        }
        self.release_pool(ad, &inp.pool);
        if !self
            .dev
            .as_ref()
            .and_then(|d| d.output.as_ref())
            .is_some_and(|o| o.running)
        {
            self.release_ss();
        }
        r.map(|_| ())
    }

    fn stop_output(&mut self) -> Result<(), DtError> {
        let Some(dev) = self.dev.as_mut() else {
            return Ok(());
        };
        let da = dev.da;
        if dev.output.is_none() {
            return Ok(());
        }
        let at_zero = self.play_out();
        let Some(out) = self.dev.as_mut().and_then(|d| d.output.take()) else {
            return Ok(());
        };
        self.held_hz = (!at_zero).then_some(out.rate_hz);
        let wait = two_buffers(out.buf_samples, out.rate_hz);
        let r = self.halt(da, wait, "D/A");
        if keep_on_failed_stop(&r) {
            // The D/A may still read these buffers: keep them, and keep
            // refilling them from the ring (zeros past the frontier), so the
            // next stop tries again.
            self.dev.as_mut().expect("checked above").output = Some(out);
            return r.map(|_| ());
        }
        self.release_pool(da, &out.buffers());
        if r? {
            self.empty_the_card(out.rate_hz);
        }
        Ok(())
    }

    /// Wait for the samples a stopped D/A still holds to play. It reports itself stopped at
    /// once and plays them all the same; programmed meanwhile, its next start dies.
    fn empty_the_card(&mut self, rate_hz: f64) {
        let held = Duration::from_secs_f64(CARD_HOLDS as f64 / rate_hz.max(1.0));
        self.serve_for(held + EMPTY_EXTRA);
    }

    /// Let `time` pass with the queues kept moving.
    fn serve_for(&mut self, time: Duration) {
        let until = Instant::now() + time;
        while Instant::now() < until {
            let _ = self.service();
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    /// Program the A/D for a continuous scan of `list` (channel, gain), with a
    /// pool of buffers, and configure it.
    fn program_input(
        &self,
        list: &[(u32, f64)],
        rate_hz: f64,
        buf_frames: usize,
        count: usize,
    ) -> Result<(Vec<Hbuf>, Conv), (DtError, Vec<Hbuf>)> {
        let api = self.api.as_ref();
        let ad = match self.dev() {
            Ok(d) => d.ad,
            Err(e) => return Err((e, Vec::new())),
        };
        let e = |c: Ecode, what: &str| self.err(c, what);
        let mut pool = Vec::new();
        let r = (|| -> Result<Conv, DtError> {
            api.set_data_flow(ad, OL_DF_CONTINUOUS)
                .map_err(|c| e(c, "setting the A/D's data flow"))?;
            api.set_channel_list_size(ad, list.len() as u32)
                .map_err(|c| e(c, "sizing the A/D's channel list"))?;
            for (k, (chan, gain)) in list.iter().enumerate() {
                api.set_channel_list_entry(ad, k as u32, *chan)
                    .map_err(|c| e(c, &format!("putting channel {chan} in the A/D's list")))?;
                api.set_gain_list_entry(ad, k as u32, *gain)
                    .map_err(|c| e(c, &format!("setting channel {chan}'s gain to {gain}")))?;
            }
            api.set_clock_source(ad, OL_CLK_INTERNAL)
                .map_err(|c| e(c, "selecting the A/D's internal clock"))?;
            api.set_clock_frequency(ad, rate_hz)
                .map_err(|c| e(c, "setting the A/D's clock"))?;
            api.set_trigger(ad, OL_TRG_SOFT)
                .map_err(|c| e(c, "setting the A/D's software trigger"))?;
            api.set_wrap_mode(ad, OL_WRP_NONE)
                .map_err(|c| e(c, "setting the A/D's wrap mode"))?;
            let res = api
                .resolution(ad)
                .map_err(|c| e(c, "reading the A/D's resolution"))?;
            let samples = (buf_frames * list.len()) as u32;
            for _ in 0..count {
                let b = api
                    .alloc_buffer(samples, alloc_bytes(res))
                    .map_err(|c| e(c, "allocating an input buffer"))?;
                pool.push(b);
                api.put_buffer(ad, b)
                    .map_err(|c| e(c, "queueing an input buffer"))?;
            }
            api.config(ad).map_err(|c| e(c, "configuring the A/D"))?;
            let conv = Conv::read(api, ad).map_err(|c| e(c, "reading the A/D's range"))?;
            conv.check("A/D")?;
            Ok(conv)
        })();
        match r {
            Ok(conv) => Ok((pool, conv)),
            Err(err) => Err((err, pool)),
        }
    }

    fn start_input(&mut self, spec: &InputScanSpec, ring: &ScanBuffer) -> Result<f64, DtError> {
        self.stop_input()?;
        let cols = spec.columns();
        if cols == 0 || !ring.len().is_multiple_of(cols) {
            return Err(DtError::config("the input ring does not hold whole frames"));
        }
        let rate = spec.rate_hz;
        let buf_frames = spec.block_frames.max((IN_BUFFER_S * rate).ceil() as usize);
        let count = ((IN_POOL_S * rate / buf_frames as f64).ceil() as usize)
            .clamp(MIN_IN_BUFFERS, MAX_IN_BUFFERS);
        let mut list: Vec<(u32, f64)> = spec
            .channels
            .iter()
            .map(|(c, r)| (*c, gain_of(*r)))
            .collect();
        let gains: Vec<f64> = list.iter().map(|x| x.1).collect();
        let mut readback_live = false;
        let programmed = if spec.with_readback {
            list.push((READBACK_CHANNEL, 1.0));
            match self.program_input(&list, rate, buf_frames, count) {
                Ok(p) => {
                    readback_live = true;
                    Ok(p)
                }
                Err((why, pool)) => {
                    if matches!(why, DtError::Disconnected(_)) {
                        self.discard_pool(&pool);
                        return Err(why);
                    }
                    self.discard_pool(&pool);
                    self.notes.push(format!(
                        "the A/D refused the output readback (channel {READBACK_CHANNEL}) in its \
                         channel list ({why}); the input runs without it, and the \
                         output-to-input offset is unmeasured"
                    ));
                    list.pop();
                    self.program_input(&list, rate, buf_frames, count)
                }
            }
        } else {
            self.program_input(&list, rate, buf_frames, count)
        };
        let (pool, conv) = match programmed {
            Ok(p) => p,
            Err((why, pool)) => {
                self.discard_pool(&pool);
                return Err(why);
            }
        };
        let api = self.api.as_ref();
        let ad = self.dev()?.ad;
        let started = api
            .clock_frequency(ad)
            .map_err(|c| self.err(c, "reading the A/D's clock"))
            .and_then(|hz| {
                api.start(ad)
                    .map_err(|c| self.err(c, "starting the A/D"))
                    .map(|()| hz)
            });
        let actual = match started {
            Ok(hz) => hz,
            Err(e) => {
                let _ = api.abort(ad);
                let _ = api.flush_buffers(ad);
                self.discard_pool(&pool);
                return Err(e);
            }
        };
        let dev = self.dev.as_mut().expect("checked above");
        dev.input = Some(InScan {
            ring: ring.clone(),
            cols,
            gains,
            readback_wanted: spec.with_readback,
            readback_live,
            conv,
            pool,
            buf_frames,
            rate_hz: actual,
            total: 0,
            skip: 0,
            running: true,
            error: None,
        });
        Ok(actual)
    }

    fn discard_pool(&self, pool: &[Hbuf]) {
        if let Ok(d) = self.dev() {
            let _ = self.api.flush_buffers(d.ad);
            self.release_pool(d.ad, pool);
        }
    }

    fn start_output(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError> {
        self.stop_output()?;
        if ring.is_empty() {
            return Err(DtError::config("the output ring is empty"));
        }
        let frontier = self.frontier.take();
        let api = self.api.as_ref();
        let (da, ad) = {
            let d = self.dev()?;
            (d.da, d.ad)
        };
        let e = |c: Ecode, what: &str| self.err(c, what);
        let n = out_buffer_samples(rate_hz);
        let mut out = OutScan {
            ring: ring.clone(),
            conv: Conv {
                max: 10.0,
                min: -10.0,
                resolution: 24,
                encoding: OL_ENC_BINARY,
            },
            pool: Vec::new(),
            buf_samples: n,
            rate_hz,
            total: 0,
            running: false,
            error: None,
            drive_end: 0,
            lead_in: Vec::new(),
            closing: false,
            frontier,
        };
        let programmed = (|| -> Result<f64, DtError> {
            api.set_data_flow(da, OL_DF_CONTINUOUS)
                .map_err(|c| e(c, "setting the D/A's data flow"))?;
            api.set_channel_list_size(da, 1)
                .map_err(|c| e(c, "sizing the D/A's channel list"))?;
            api.set_channel_list_entry(da, 0, 0)
                .map_err(|c| e(c, "putting the output in the D/A's list"))?;
            api.set_gain_list_entry(da, 0, 1.0)
                .map_err(|c| e(c, "setting the output's gain"))?;
            api.set_clock_source(da, OL_CLK_INTERNAL)
                .map_err(|c| e(c, "selecting the D/A's internal clock"))?;
            api.set_clock_frequency(da, rate_hz)
                .map_err(|c| e(c, "setting the D/A's clock"))?;
            api.set_trigger(da, OL_TRG_SOFT)
                .map_err(|c| e(c, "setting the D/A's software trigger"))?;
            // Never a wrap mode that repeats a buffer: that replays old drive.
            api.set_wrap_mode(da, OL_WRP_NONE)
                .map_err(|c| e(c, "setting the D/A's wrap mode"))?;
            out.conv = Conv::read(api, da).map_err(|c| e(c, "reading the D/A's range"))?;
            out.conv.check("D/A")?;
            for _ in 0..OUT_BUFFERS {
                let b = api
                    .alloc_buffer(n as u32, alloc_bytes(out.conv.resolution))
                    .map_err(|c| e(c, "allocating an output buffer"))?;
                out.pool.push(b);
            }
            let mut raw = Vec::new();
            // The module takes this much the moment it starts. Out of the drive's own
            // buffers, that empties the queue before the host can refill it.
            for _ in 0..CARD_HOLDS.div_ceil(n) {
                let b = api
                    .alloc_buffer(n as u32, alloc_bytes(out.conv.resolution))
                    .map_err(|c| e(c, "allocating an output buffer"))?;
                out.lead_in.push(b);
                fill_with(api, b, &out.conv, n, &mut raw, |_| 0.0)?;
                api.put_buffer(da, b)
                    .map_err(|c| e(c, "queueing an output buffer"))?;
            }
            for k in 0..OUT_BUFFERS {
                let b = out.pool[k];
                if fill_from_ring(api, b, &mut out, &mut raw)? > 0 {
                    return Err(unwritten_underrun(out.total));
                }
                api.put_buffer(da, b)
                    .map_err(|c| e(c, "queueing an output buffer"))?;
            }
            api.config(da).map_err(|c| e(c, "configuring the D/A"))?;
            api.clock_frequency(da)
                .map_err(|c| e(c, "reading the D/A's clock"))
        })();
        let actual = match programmed {
            Ok(hz) => hz,
            Err(why) => {
                let _ = api.flush_buffers(da);
                self.release_pool(da, &out.buffers());
                return Err(why);
            }
        };
        let input = self.dev()?.input.as_ref().filter(|i| i.running);
        let restarts_at = input.map(|i| i.total);
        let input_runs = restarts_at.is_some();
        let started = if input_runs {
            self.start_together(ad, da)
        } else {
            api.start(da).map_err(|c| e(c, "starting the D/A"))
        };
        if let Err(why) = started {
            let api = self.api.as_ref();
            let _ = api.abort(da);
            let _ = api.flush_buffers(da);
            self.release_pool(da, &out.buffers());
            return Err(why);
        }
        self.restarted_at = restarts_at;
        out.running = true;
        out.rate_hz = actual;
        let lead_in = out.lead_in.len() * n;
        let dev = self.dev.as_mut().expect("checked above");
        dev.output = Some(out);
        if let Some(inp) = dev.input.as_mut().filter(|_| input_runs) {
            inp.skip = lead_in;
        }
        Ok(actual)
    }

    /// Stop the running input, return its buffers, and start it and the
    /// output from one simultaneous-start list. Samples the input took
    /// between its last poll and the stop are dropped, not counted: the ring's
    /// count runs on from where the backend last read it.
    fn start_together(&mut self, ad: Hdass, da: Hdass) -> Result<(), DtError> {
        let (wait, pool) = {
            let inp = self
                .dev()?
                .input
                .as_ref()
                .ok_or_else(|| DtError::config("no input scan"))?;
            (two_buffers(inp.buf_frames, inp.rate_hz), inp.pool.clone())
        };
        let api = self.api.as_ref();
        let e = |c: Ecode, what: &str| self.err(c, what);
        let r = (|| -> Result<(), DtError> {
            self.halt(ad, wait, "A/D")?;
            while api
                .get_buffer(ad)
                .map_err(|c| e(c, "taking back the A/D's buffers"))?
                .is_some()
            {}
            for b in &pool {
                api.put_buffer(ad, *b)
                    .map_err(|c| e(c, "queueing an input buffer"))?;
            }
            api.config(ad).map_err(|c| e(c, "configuring the A/D"))?;
            Ok(())
        })();
        let r = r.and_then(|()| {
            self.release_ss();
            let list = self
                .api
                .ss_list()
                .map_err(|c| self.err(c, "getting a simultaneous-start list"))?;
            self.dev.as_mut().expect("open").ss = Some(list);
            let api = self.api.as_ref();
            let e = |c: Ecode, what: &str| self.err(c, what);
            api.put_on_ss_list(list, ad)
                .map_err(|c| e(c, "putting the A/D on the start list"))?;
            api.put_on_ss_list(list, da)
                .map_err(|c| e(c, "putting the D/A on the start list"))?;
            api.ss_prestart(list)
                .map_err(|c| e(c, "prestarting the start list"))?;
            api.ss_start(list)
                .map_err(|c| e(c, "starting the A/D and D/A together"))
        });
        if let Err(why) = &r {
            if let Some(inp) = self.dev.as_mut().and_then(|d| d.input.as_mut()) {
                inp.running = false;
                inp.error = Some(why.clone());
            }
        }
        r
    }

    /// Wait until the silent lead-in has played and the input counts again: a count that
    /// stands still that long is otherwise a module that is gone.
    fn play_lead_in(&mut self) {
        let left = |c: &Core| c.dev.as_ref()?.input.as_ref().map(|i| (i.skip, i.rate_hz));
        let Some((frames, hz)) = left(self) else {
            return;
        };
        let until = Instant::now() + two_buffers(frames, hz);
        while left(self).is_some_and(|(n, _)| n > 0) && Instant::now() < until {
            if self.service().is_err() {
                return;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    /// Bring a stopped output to 0 V. A scan that played its drive out ended there. One that
    /// stopped under the binding left the pin at the last sample it played, and a scan of
    /// zeros takes it down.
    fn rest_output(&mut self) -> Result<(), DtError> {
        self.stop_output()?;
        let Some(rate) = self.held_hz else {
            return Ok(());
        };
        self.start_output(rate, &ScanBuffer::zeros(out_buffer_samples(rate)))?;
        // The module takes the first of the zeros, and plays what it holds once stopped.
        self.serve_for(STOP_WAIT_EXTRA);
        let died = self
            .dev()?
            .output
            .as_ref()
            .and_then(|o| o.error.clone())
            .map_or(Ok(()), Err);
        self.stop_output()?;
        if died.is_err() {
            self.held_hz = Some(rate);
        }
        died
    }

    /// Play zeros until the last sample of drive has left the module: a stopped D/A holds the
    /// last value it played. False when it did not get there.
    fn play_out(&mut self) -> bool {
        let Some(out) = self.dev.as_mut().and_then(|d| d.output.as_mut()) else {
            return true;
        };
        out.closing = true;
        // One the binding gave up on may be playing still: the poll says.
        out.running = true;
        let lead = output_lead_frames(out.rate_hz) as u64;
        let until = Instant::now()
            + Duration::from_secs_f64(lead as f64 / out.rate_hz.max(1.0))
            + two_buffers(out.buf_samples, out.rate_hz);
        loop {
            let polled = self.service();
            let Some(out) = self.dev.as_ref().and_then(|d| d.output.as_ref()) else {
                return true;
            };
            if out.drive_end == 0 || out.total >= out.drive_end + lead {
                return true;
            }
            if polled.is_err() || Instant::now() >= until {
                return false;
            }
            if !out.running {
                // Run dry, it played all it was handed.
                let da = self.dev.as_ref().map(|d| d.da);
                let left = da.map(|da| self.api.queue_size(da, OL_QUE_READY));
                return left == Some(Ok(0)) && out.drive_end < out.total;
            }
            std::thread::sleep(Duration::from_millis(1));
        }
    }

    fn probe(&mut self, rate_hz: f64, with_output: bool) -> Result<(f64, Option<f64>), DtError> {
        let d = self.dev()?;
        if d.input.is_some() || d.output.is_some() {
            return Err(DtError::config(
                "the rates are probed only with no scan running",
            ));
        }
        let (ad, da) = (d.ad, d.da);
        let api = self.api.as_ref();
        let e = |c: Ecode, what: &str| self.err(c, what);
        // The rate the clock gives is read after configuration, as the SDK's
        // manual says; nothing is started.
        let rate_of = |ss: Hdass, what: &str| -> Result<f64, DtError> {
            api.set_data_flow(ss, OL_DF_CONTINUOUS)
                .map_err(|c| e(c, &format!("setting the {what}'s data flow")))?;
            api.set_channel_list_size(ss, 1)
                .map_err(|c| e(c, &format!("sizing the {what}'s channel list")))?;
            api.set_channel_list_entry(ss, 0, 0)
                .map_err(|c| e(c, &format!("setting the {what}'s channel list")))?;
            api.set_gain_list_entry(ss, 0, 1.0)
                .map_err(|c| e(c, &format!("setting the {what}'s gain")))?;
            api.set_clock_source(ss, OL_CLK_INTERNAL)
                .map_err(|c| e(c, &format!("selecting the {what}'s internal clock")))?;
            api.set_clock_frequency(ss, rate_hz)
                .map_err(|c| e(c, &format!("setting the {what}'s clock")))?;
            api.config(ss)
                .map_err(|c| e(c, &format!("configuring the {what}")))?;
            api.clock_frequency(ss)
                .map_err(|c| e(c, &format!("reading the {what}'s clock")))
        };
        let input = rate_of(ad, "A/D")?;
        let output = if with_output {
            Some(rate_of(da, "D/A")?)
        } else {
            None
        };
        Ok((input, output))
    }

    fn close(&mut self) {
        let _ = self.stop_output();
        let _ = self.stop_input();
        self.release_ss();
        if let Some(d) = self.dev.take() {
            let _ = self.api.release_dass(d.da);
            let _ = self.api.release_dass(d.ad);
            let _ = self.api.terminate(d.hdev);
        }
    }
}

/// How long a subsystem is given to stop in order: two of its buffers and a
/// margin.
fn two_buffers(frames: usize, rate_hz: f64) -> Duration {
    Duration::from_secs_f64(2.0 * frames as f64 / rate_hz.max(1.0)) + STOP_WAIT_EXTRA
}

fn ol_error(code: Ecode, text: String, context: &str) -> DtError {
    match code {
        OLADOVRRN => DtError::Overrun(format!("{context}: {text}")),
        OLDAUNDRRN => DtError::Underrun(format!("{context}: {text}")),
        c if is_link_lost(c) => {
            DtError::Disconnected(format!("{context}: DT-Open Layers error {c}: {text}"))
        }
        _ => DtError::OpenLayers {
            code,
            text,
            context: context.to_string(),
        },
    }
}

fn ol(api: &dyn OlApi, code: Ecode, context: &str) -> DtError {
    ol_error(code, api.error_text(code), context)
}

/// Move every finished input buffer into the ring and queue it again.
fn drain_input(
    api: &dyn OlApi,
    ad: Hdass,
    inp: &mut InScan,
    raw: &mut Vec<u8>,
) -> Result<(), DtError> {
    let what = "reading the A/D's buffers";
    let n = api
        .queue_size(ad, OL_QUE_DONE)
        .map_err(|c| ol(api, c, what))?;
    let list = inp.list_len();
    let len = inp.ring.len() as u64;
    let analog = inp.gains.len();
    for _ in 0..n {
        let Some(b) = api.get_buffer(ad).map_err(|c| ol(api, c, what))? else {
            break;
        };
        let width = api.data_width(b).map_err(|c| ol(api, c, what))?;
        let bits = api.data_bits(b).map_err(|c| ol(api, c, what))?;
        check_width(width, bits, &inp.conv)?;
        let valid = api.valid_samples(b).map_err(|c| ol(api, c, what))?;
        if !(valid as usize).is_multiple_of(list) {
            return Err(DtError::config(format!(
                "an input buffer holds {valid} samples, not whole frames of {list}"
            )));
        }
        api.read_samples(b, valid, width, raw)
            .map_err(|c| ol(api, c, what))?;
        let w = width as usize;
        let frames = valid as usize / list;
        let dropped = inp.skip.min(frames);
        inp.skip -= dropped;
        for f in dropped..frames {
            let base = inp.total + ((f - dropped) * inp.cols) as u64;
            let at = |k: usize| &raw[(f * list + k) * w..(f * list + k + 1) * w];
            for (k, gain) in inp.gains.iter().enumerate() {
                let v = inp.conv.code_to_volts(decode(at(k)), *gain);
                inp.ring.set(((base + k as u64) % len) as usize, v);
            }
            if inp.readback_wanted {
                let v = if inp.readback_live {
                    inp.conv.code_to_volts(decode(at(analog)), 1.0)
                } else {
                    0.0
                };
                inp.ring.set(((base + analog as u64) % len) as usize, v);
            }
        }
        inp.total += ((frames - dropped) * inp.cols) as u64;
        api.put_buffer(ad, b)
            .map_err(|c| ol(api, c, "returning an input buffer"))?;
    }
    Ok(())
}

/// A stop that failed while the module is still there leaves its scan (and
/// buffers) in place for the next try; a module that is gone frees them.
fn keep_on_failed_stop<T>(r: &Result<T, DtError>) -> bool {
    matches!(r, Err(e) if !matches!(e, DtError::Disconnected(_)))
}

/// Fill one output buffer from the ring at the running count. Slots the loop
/// has not written hold zeros (the ring zeroes what it hands over), so a
/// buffer is never old drive. The count returned is the slots taken past
/// the loop's write frontier: zeros the loop never wrote, which is an
/// underrun unless a stop's taper is draining (or no frontier was given).
fn fill_from_ring(
    api: &dyn OlApi,
    b: Hbuf,
    out: &mut OutScan,
    raw: &mut Vec<u8>,
) -> Result<u64, DtError> {
    // Read the frontier before the slots: a slot below it is written.
    let unwritten = match &out.frontier {
        Some(f) if !out.closing && !f.closing() => {
            let end = out.total + out.buf_samples as u64;
            end.saturating_sub(f.written().max(out.total))
        }
        _ => 0,
    };
    let len = out.ring.len() as u64;
    let (from, closing) = (out.total, out.closing);
    let ring = &out.ring;
    let last = fill_with(api, b, &out.conv, out.buf_samples, raw, |k| {
        if closing {
            0.0
        } else {
            ring.get(((from + k) % len) as usize)
        }
    })?;
    if let Some(k) = last {
        out.drive_end = from + k + 1;
    }
    out.total += out.buf_samples as u64;
    Ok(unwritten)
}

/// Fill an output buffer with `n` samples of `volts`. The last of them that is not 0 V.
fn fill_with(
    api: &dyn OlApi,
    b: Hbuf,
    conv: &Conv,
    n: usize,
    raw: &mut Vec<u8>,
    volts: impl Fn(u64) -> f64,
) -> Result<Option<u64>, DtError> {
    let what = "filling an output buffer";
    let width = api.data_width(b).map_err(|c| ol(api, c, what))?;
    check_width(width, conv.resolution, conv)?;
    let zero = conv.volts_to_code(0.0, 1.0);
    let mut last = None;
    raw.clear();
    for k in 0..n as u64 {
        let code = conv.volts_to_code(volts(k), 1.0);
        if code != zero {
            last = Some(k);
        }
        raw.extend_from_slice(&code.to_le_bytes()[..width as usize]);
    }
    api.write_samples(b, raw).map_err(|c| ol(api, c, what))?;
    api.set_valid_samples(b, n as u32)
        .map_err(|c| ol(api, c, what))?;
    Ok(last)
}

/// Refill every buffer the D/A has finished and queue it again.
fn refill_output(
    api: &dyn OlApi,
    da: Hdass,
    out: &mut OutScan,
    raw: &mut Vec<u8>,
) -> Result<(), DtError> {
    let what = "polling the D/A's buffers";
    let n = api
        .queue_size(da, OL_QUE_DONE)
        .map_err(|c| ol(api, c, what))?;
    let mut unwritten = 0;
    for _ in 0..n {
        let Some(b) = api.get_buffer(da).map_err(|c| ol(api, c, what))? else {
            break;
        };
        if let Some(k) = out.lead_in.iter().position(|x| *x == b) {
            out.lead_in.swap_remove(k);
            let _ = api.free_buffer(b);
            continue;
        }
        unwritten += fill_from_ring(api, b, out, raw)?;
        api.put_buffer(da, b)
            .map_err(|c| ol(api, c, "queueing an output buffer"))?;
    }
    if unwritten > 0 {
        // Zeros play, but the loop must hear it: a law that is not told
        // keeps raising the drive against a response that went quiet.
        return Err(unwritten_underrun(unwritten));
    }
    Ok(())
}

fn unwritten_underrun(frames: u64) -> DtError {
    DtError::Underrun(format!(
        "output underrun: the D/A was handed {frames} frame(s) the loop had not written \
         (zeros); the output was stopped and set to 0 V"
    ))
}

/// The keeper thread: [`Core::service`] every [`KEEPER_POLL`].
struct Keeper {
    stop: Arc<AtomicBool>,
    handle: Option<JoinHandle<()>>,
}

impl Keeper {
    fn spawn(core: Arc<Mutex<Core>>) -> std::io::Result<Self> {
        let stop = Arc::new(AtomicBool::new(false));
        let flag = Arc::clone(&stop);
        let handle = std::thread::Builder::new()
            .name("dt9837-openlayers-poll".into())
            .spawn(move || {
                // Refused, the reading thread is too, and says so.
                let _ = crate::control_thread::raise();
                while !flag.load(Ordering::Acquire) {
                    std::thread::sleep(KEEPER_POLL);
                    let mut c = core.lock().unwrap_or_else(|p| p.into_inner());
                    let _ = c.service();
                }
            })?;
        Ok(Keeper {
            stop,
            handle: Some(handle),
        })
    }

    fn shutdown(&mut self) {
        self.stop.store(true, Ordering::Release);
        if let Some(h) = self.handle.take() {
            let _ = h.join();
        }
    }
}

impl Drop for Keeper {
    fn drop(&mut self) {
        self.shutdown();
    }
}

/// The DT-Open Layers driver.
pub(crate) struct OlDriver {
    core: Arc<Mutex<Core>>,
    keeper: Option<Keeper>,
    /// Run the keeper thread while a module is open.
    keep: bool,
}

impl OlDriver {
    /// A driver over `api`. With `keep`, a keeper thread polls the queues
    /// while a module is open (the real binding always runs one; tests that
    /// place every sample by hand run without).
    pub(crate) fn new(api: Box<dyn OlApi>, keep: bool) -> Self {
        OlDriver {
            core: Arc::new(Mutex::new(Core {
                api,
                dev: None,
                notes: Vec::new(),
                raw: Vec::new(),
                frontier: None,
                held_hz: None,
                restarted_at: None,
            })),
            keeper: None,
            keep,
        }
    }

    fn core(&self) -> MutexGuard<'_, Core> {
        self.core.lock().unwrap_or_else(|p| p.into_inner())
    }

    fn status(&mut self, input: bool) -> Result<ScanState, DtError> {
        let mut c = self.core();
        c.dev()?;
        c.service()?;
        let d = c.dev()?;
        let st = if input {
            d.input
                .as_ref()
                .map(|i| (i.running, i.total, i.ring.len(), i.error.clone()))
        } else {
            d.output
                .as_ref()
                .map(|o| (o.running, o.total, o.ring.len(), o.error.clone()))
        };
        Ok(match st {
            Some((running, total, len, error)) => ScanState {
                running,
                total_samples: total,
                current_index: (total % len.max(1) as u64) as i64,
                error,
            },
            None => ScanState {
                running: false,
                total_samples: 0,
                current_index: 0,
                error: None,
            },
        })
    }
}

/// The native driver on Windows: the SDK's libraries, loaded.
pub(crate) fn native_driver() -> Result<Box<dyn DtDriver>, DtError> {
    Ok(Box::new(OlDriver::new(Box::new(api::OlLib::load()?), true)))
}

/// The board's product, as this backend names it. The SDK's 7.8.9 driver writes "DT9837-A".
fn product_of(api: &dyn OlApi, name: &str) -> Result<String, Ecode> {
    Ok(api.board_model(name)?.trim().replace('-', ""))
}

impl DtDriver for OlDriver {
    fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError> {
        let c = self.core();
        let names = match c.api.enum_boards() {
            Ok(n) => n,
            Err(OLNOBOARDSINSTALLED) => Vec::new(),
            Err(code) => return Err(c.err(code, "listing the installed boards")),
        };
        names
            .into_iter()
            .map(|name| {
                let product = product_of(c.api.as_ref(), &name)
                    .map_err(|code| c.err(code, &format!("reading board {name:?}'s model")))?;
                Ok(DeviceDescriptor {
                    id: format!("{OL_PREFIX}{name}"),
                    product,
                    serial: String::new(),
                    simulated: false,
                })
            })
            .collect()
    }

    fn open(&mut self, id: &str) -> Result<(), DtError> {
        self.close();
        let name = id.strip_prefix(OL_PREFIX).unwrap_or(id).to_string();
        {
            let mut c = self.core();
            let api = c.api.as_ref();
            let names = match api.enum_boards() {
                Ok(n) => n,
                Err(OLNOBOARDSINSTALLED) => Vec::new(),
                Err(code) => return Err(c.err(code, "listing the installed boards")),
            };
            if !names.contains(&name) {
                return Err(DtError::NoDevice(format!(
                    "no DT9837A found with id {id:?}"
                )));
            }
            let model = product_of(api, &name)
                .map_err(|code| c.err(code, &format!("reading board {name:?}'s model")))?;
            if model != crate::PRODUCT {
                return Err(DtError::config(format!(
                    "board {name:?} is a {model}; this binding drives the {} only",
                    crate::PRODUCT
                )));
            }
            let hdev = api
                .initialize(&name)
                .map_err(|code| c.err(code, &format!("initializing board {name:?}")))?;
            let subs = api.get_dass(hdev, OLSS_AD, 0).and_then(|ad| {
                api.get_dass(hdev, OLSS_DA, 0)
                    .map(|da| (ad, da))
                    .inspect_err(|_| {
                        let _ = api.release_dass(ad);
                    })
            });
            let (ad, da) = match subs {
                Ok(s) => s,
                Err(code) => {
                    let _ = api.terminate(hdev);
                    return Err(c.err(code, "opening the A/D and D/A subsystems"));
                }
            };
            c.dev = Some(Dev {
                model,
                hdev,
                ad,
                da,
                input: None,
                output: None,
                ss: None,
            });
            if let Err(e) = check_caps(&c, ad, da) {
                c.close();
                return Err(e);
            }
        }
        if self.keep {
            match Keeper::spawn(Arc::clone(&self.core)) {
                Ok(k) => self.keeper = Some(k),
                Err(e) => {
                    self.close();
                    return Err(DtError::config(format!(
                        "could not start the DT-Open Layers polling thread: {e}"
                    )));
                }
            }
        }
        Ok(())
    }

    fn identity(&mut self) -> Result<(String, String, String), DtError> {
        let c = self.core();
        let d = c.dev()?;
        let serial = c
            .api
            .serial_number(d.hdev)
            .map(|s| s.to_string())
            .unwrap_or_default();
        let version = c.api.driver_version(d.hdev).unwrap_or_default();
        Ok((d.model.clone(), serial, version))
    }

    fn configure_input(&mut self, channel: u32, setup: InputSetup) -> Result<(), DtError> {
        let c = self.core();
        let ad = c.dev()?.ad;
        let coupling = match setup.coupling {
            Coupling::Ac => COUPLING_AC,
            Coupling::Dc => COUPLING_DC,
        };
        c.api
            .set_coupling(ad, channel, coupling)
            .map_err(|code| c.err(code, &format!("setting input {channel}'s coupling")))?;
        let source = if setup.iepe {
            EXCITATION_INTERNAL
        } else {
            EXCITATION_DISABLED
        };
        c.api
            .set_excitation_source(ad, channel, source)
            .map_err(|code| c.err(code, &format!("setting input {channel}'s IEPE current")))?;
        if setup.iepe {
            c.api
                .set_excitation_value(ad, channel, IEPE_CURRENT_A)
                .map_err(|code| {
                    c.err(
                        code,
                        &format!("setting input {channel}'s IEPE current to 4 mA"),
                    )
                })?;
        }
        Ok(())
    }

    fn probe_rates(
        &mut self,
        rate_hz: f64,
        with_output: bool,
    ) -> Result<(f64, Option<f64>), DtError> {
        self.core().probe(rate_hz, with_output)
    }

    fn start_input_scan(
        &mut self,
        spec: &InputScanSpec,
        ring: &ScanBuffer,
    ) -> Result<f64, DtError> {
        self.core().start_input(spec, ring)
    }

    fn input_status(&mut self) -> Result<ScanState, DtError> {
        self.status(true)
    }

    fn stop_input_scan(&mut self) -> Result<(), DtError> {
        self.core().stop_input()
    }

    fn start_output_scan(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError> {
        let mut c = self.core();
        let rate = c.start_output(rate_hz, ring)?;
        if self.keep {
            c.play_lead_in();
        }
        Ok(rate)
    }

    fn input_restarted_at(&mut self) -> Result<Option<u64>, DtError> {
        Ok(self.core().restarted_at)
    }

    fn output_status(&mut self) -> Result<ScanState, DtError> {
        self.status(false)
    }

    fn stop_output_scan(&mut self) -> Result<(), DtError> {
        self.core().stop_output()
    }

    fn write_output_value(&mut self, volts: f64) -> Result<(), DtError> {
        if volts != 0.0 {
            return Err(DtError::config(
                "this binding puts only 0 V on a stopped output",
            ));
        }
        self.core().rest_output()
    }

    fn output_lead_frames(&self, rate_hz: f64) -> usize {
        output_lead_frames(rate_hz)
    }

    /// On Windows, the worst of 5 to 8 stops at each rate, command to the last of the tone in
    /// the readback, which reads late by up to an input buffer: 829 ms at 10 kHz, 667 at 12.8,
    /// 438 at 25.6, 352 at 46.875 and 326 at 51.2. The backend's bound is past each.
    fn abort_timed_hz(&self) -> Option<(f64, f64)> {
        cfg!(windows).then_some((10_000.0, 51_200.0))
    }

    fn input_late_by(&self) -> Duration {
        INPUT_LATE_BY
    }

    fn abort_margin_frames(&self) -> usize {
        ABORT_MARGIN
    }

    fn close(&mut self) {
        if let Some(mut k) = self.keeper.take() {
            k.shutdown();
        }
        self.core().close();
    }

    fn clock_binding(&self) -> (DriverBinding, &'static str) {
        (DriverBinding::OpenLayers, START_SIMULTANEOUS_LIST)
    }

    fn set_output_frontier(&mut self, frontier: Arc<OutputFrontier>) {
        self.core().frontier = Some(frontier);
    }

    fn readback_live(&self) -> bool {
        self.core()
            .dev
            .as_ref()
            .and_then(|d| d.input.as_ref())
            .is_none_or(|i| !i.readback_wanted || i.readback_live)
    }

    fn take_notes(&mut self) -> Vec<String> {
        std::mem::take(&mut self.core().notes)
    }
}

impl Drop for OlDriver {
    fn drop(&mut self) {
        self.close();
    }
}

/// Refuse a module whose answers do not match the SDK this binding was
/// written for, or that lacks what a DT9837A drive needs.
fn check_caps(c: &Core, ad: Hdass, da: Hdass) -> Result<(), DtError> {
    let api = c.api.as_ref();
    let cap = |ss: Hdass, k: u32| api.ss_caps(ss, k).unwrap_or(0);
    let continuous = cap(ad, OLSSC_SUP_CONTINUOUS);
    if continuous != 1 {
        return Err(DtError::config(format!(
            "the installed DataAcq SDK's capability constants do not match the ones this \
             binding was written for: OLSSC_SUP_CONTINUOUS ({OLSSC_SUP_CONTINUOUS}) answers \
             {continuous} for the A/D, which runs continuously. The module is not opened \
             rather than configured from guessed constants"
        )));
    }
    let need = [
        (da, OLSSC_SUP_CONTINUOUS, "continuous output"),
        (
            ad,
            OLSSC_SUP_SIMULTANEOUS_START,
            "simultaneous start on the A/D",
        ),
        (
            da,
            OLSSC_SUP_SIMULTANEOUS_START,
            "simultaneous start on the D/A",
        ),
        (ad, OLSSC_SUP_AC_COUPLING, "AC coupling"),
        (ad, OLSSC_SUP_DC_COUPLING, "DC coupling"),
        (ad, OLSSC_SUP_IEPE, "IEPE inputs"),
        (
            ad,
            OLSSC_SUP_INTERNAL_EXCITATION_CURRENT_SOURCE,
            "the internal excitation current",
        ),
    ];
    let missing: Vec<&str> = need
        .iter()
        .filter(|(ss, k, _)| cap(*ss, *k) == 0)
        .map(|x| x.2)
        .collect();
    if !missing.is_empty() {
        return Err(DtError::config(format!(
            "the module does not report {}; a DT9837A has each, so the module is not opened",
            missing.join(", ")
        )));
    }
    Ok(())
}

#[cfg(test)]
mod tests;
