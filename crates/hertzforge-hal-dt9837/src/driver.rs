//! The internal driver seam: what the backend needs from a DT9837A driver.
//!
//! Modelled on what `uldaq` offers, so the emulator and the real binding behave
//! alike: both scans run on CIRCULAR host buffers the caller allocates and keeps
//! alive for the scan's life, and both report progress as a status with a total
//! sample count and a current index. The backend reads the input ring behind the
//! input count and writes the output ring ahead of the output count; nothing else
//! moves samples.
//!
//! [`ScanBuffer`] is that host buffer. It is a slice of `AtomicU64` holding `f64`
//! bit patterns, so the host side reads and writes it without a data race while
//! the driver's own thread (the library's transfer thread, or the emulator)
//! touches other slots. Its memory is laid out exactly as a `double[]`, which is
//! what the library is handed.

use crate::clock::DriverBinding;
use crate::error::DtError;
use std::sync::atomic::{AtomicBool, AtomicU64, Ordering};
use std::sync::Arc;
use std::time::Duration;

/// How long the output is left alone between stopping its scan and writing a value to
/// it, under the library. A stopped card plays on from its own memory (85 ms, measured)
/// and then holds its last sample. Written up to 57 ms after the stop, 0 V put -10 V on
/// the output for 0.1 ms, every time; from 103 ms on, never. This is past the 160 ms the
/// memory holds when full.
pub const ZERO_AFTER_STOP: Duration = Duration::from_millis(200);

// The library's error codes this crate acts on (uldaq.h, `UlError`).
// Read only by the uldaq binding, which Windows does not build.
#[cfg_attr(windows, allow(dead_code))]
pub(crate) const ERR_NO_ERROR: i32 = 0;
pub(crate) const ERR_DEV_NOT_FOUND: i32 = 6;
pub(crate) const ERR_DEV_NOT_CONNECTED: i32 = 7;
pub(crate) const ERR_DEAD_DEV: i32 = 8;
pub(crate) const ERR_OVERRUN: i32 = 18;
pub(crate) const ERR_UNDERRUN: i32 = 19;
pub(crate) const ERR_BAD_RATE: i32 = 22;
/// The link to the module could not be made or was lost mid-call.
pub(crate) const ERR_NO_CONNECTION_ESTABLISHED: i32 = 73;

/// True for the codes that mean the module is gone (unplugged, powered off) as
/// opposed to a refusal: those map to `HalError::Disconnected`.
pub(crate) fn is_device_gone(code: i32) -> bool {
    matches!(
        code,
        ERR_DEV_NOT_CONNECTED | ERR_DEAD_DEV | ERR_DEV_NOT_FOUND | ERR_NO_CONNECTION_ESTABLISHED
    )
}

/// The product this backend drives. The B and C variants differ in rates, output
/// and IEPE current, and are refused by name rather than guessed at.
pub const PRODUCT: &str = "DT9837A";

/// One module the driver found.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct DeviceDescriptor {
    /// The backend-opaque device id, prefixed by the driver that made it.
    pub id: String,
    /// The product name as the driver reports it.
    pub product: String,
    /// The serial number (the driver's unique id), or empty.
    pub serial: String,
    /// True when no hardware stands behind it.
    pub simulated: bool,
}

/// An analog input range. The DT9837A has two.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum InputRange {
    /// +/-10 V (gain 1).
    Bip10V,
    /// +/-1 V (gain 10).
    Bip1V,
}

impl InputRange {
    /// The range's full scale in volts.
    pub fn volts(self) -> f64 {
        match self {
            InputRange::Bip10V => 10.0,
            InputRange::Bip1V => 1.0,
        }
    }
}

/// Input coupling.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Coupling {
    Ac,
    Dc,
}

/// The front end of one input channel.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct InputSetup {
    pub range: InputRange,
    pub coupling: Coupling,
    pub iepe: bool,
}

/// Where a scan stands.
#[derive(Debug, Clone, PartialEq, Eq)]
pub(crate) struct ScanState {
    /// The scan is running.
    pub running: bool,
    /// Samples (all channels) moved since the scan started: written into the
    /// input ring, or taken from the output ring.
    pub total_samples: u64,
    /// The library's current index into the ring (diagnostics only; the total
    /// count is what the backend computes positions from).
    pub current_index: i64,
    /// The error the scan stopped on, when it stopped on one.
    pub error: Option<DtError>,
}

/// What the input scan carries.
#[derive(Debug, Clone, PartialEq)]
pub(crate) struct InputScanSpec {
    /// The analog channels, ascending, each with its range.
    pub channels: Vec<(u32, InputRange)>,
    /// Append the output readback as the last column.
    pub with_readback: bool,
    /// Requested rate, Hz.
    pub rate_hz: f64,
    /// The loop's block, frames: a binding that moves input in buffers sizes
    /// them from it.
    pub block_frames: usize,
}

impl InputScanSpec {
    /// Columns per frame in the ring.
    pub fn columns(&self) -> usize {
        self.channels.len() + usize::from(self.with_readback)
    }
}

/// The driver seam. One implementation per driver binding, plus the emulator.
///
/// `&mut self` everywhere: the backend owns it behind one mutex, shared with
/// the output service thread, so a call is never concurrent with another.
pub(crate) trait DtDriver: Send {
    /// Every module the driver can see.
    fn list_devices(&mut self) -> Result<Vec<DeviceDescriptor>, DtError>;
    /// Open the module with id `id` (from [`DtDriver::list_devices`]).
    fn open(&mut self, id: &str) -> Result<(), DtError>;
    /// The open module's product, serial and firmware version.
    fn identity(&mut self) -> Result<(String, String, String), DtError>;
    /// Set one input's range, coupling and IEPE current.
    fn configure_input(&mut self, channel: u32, setup: InputSetup) -> Result<(), DtError>;
    /// The rate each scan would actually run at for `rate_hz`: `(input, output)`,
    /// the output `None` when `with_output` is false. Learned without driving
    /// anything but silence.
    fn probe_rates(
        &mut self,
        rate_hz: f64,
        with_output: bool,
    ) -> Result<(f64, Option<f64>), DtError>;
    /// Start a continuous input scan into `ring` (interleaved, `spec.columns()`
    /// per frame). Returns the actual rate.
    fn start_input_scan(&mut self, spec: &InputScanSpec, ring: &ScanBuffer)
        -> Result<f64, DtError>;
    /// The input scan's status.
    fn input_status(&mut self) -> Result<ScanState, DtError>;
    /// Stop the input scan. Safe when none runs.
    fn stop_input_scan(&mut self) -> Result<(), DtError>;
    /// Start a continuous output scan replaying `ring` circularly. Returns the
    /// actual rate.
    fn start_output_scan(&mut self, rate_hz: f64, ring: &ScanBuffer) -> Result<f64, DtError>;
    /// The output scan's status.
    /// Where the last output start restarted the input with the output from one trigger: the
    /// input's sample count at that moment. Drive is then heard as late at every start, to the
    /// sample. `None` when the input ran on, or none ran.
    fn input_restarted_at(&mut self) -> Result<Option<u64>, DtError> {
        Ok(None)
    }
    fn output_status(&mut self) -> Result<ScanState, DtError>;
    /// Stop the output scan. Safe when none runs.
    fn stop_output_scan(&mut self) -> Result<(), DtError>;
    /// Put one value on the output, outside any scan.
    fn write_output_value(&mut self, volts: f64) -> Result<(), DtError>;
    /// How many samples the driver takes from the output ring ahead of the
    /// output pin at `rate_hz`: its transfers in flight plus the module's FIFO.
    /// Drive inside this lead is committed and cannot be taken back.
    fn output_lead_frames(&self, rate_hz: f64) -> usize;
    /// Mute the output at its converter, or undo it: a few milliseconds, whatever the driver
    /// still holds. `Ok(false)` where the driver cannot. It outlasts the program that asked,
    /// until it is undone or the module loses power.
    fn mute_output(&mut self, _on: bool) -> Result<bool, DtError> {
        Ok(false)
    }
    /// Release the module. Safe from any state.
    fn close(&mut self);
    /// The binding and start method this driver runs a drive with: the key
    /// `clock.rs` looks a shared clock up by.
    fn clock_binding(&self) -> (DriverBinding, &'static str);
    /// The lowest and highest sample rates, Hz, between which emergency stops of a physical
    /// card on this driver have been timed at the output. Outside them, and on a driver where
    /// none has been, no abort bound is stated and no drive arms.
    fn abort_timed_hz(&self) -> Option<(f64, f64)> {
        None
    }
    /// Frames added to the abort bound: what the stops timed on this driver took past the lead
    /// and the taper.
    fn abort_margin_frames(&self) -> usize {
        0
    }
    /// How much later than its samples a block of input may reach the host.
    fn input_late_by(&self) -> Duration {
        Duration::ZERO
    }
    /// How long after a stopped output scan a value may be written without a pulse.
    fn zero_after_stop(&self) -> Duration {
        Duration::ZERO
    }
    /// Put the output at 0 V once its scan has been stopped. An output whose scan was
    /// playing zeros is there already and needs no value.
    fn zero_stopped_output(&mut self) -> Result<(), DtError> {
        std::thread::sleep(self.zero_after_stop());
        self.write_output_value(0.0)
    }
    /// True when starting an output scan after another has stopped can put a pulse on the
    /// output, whatever it plays. The backend then starts one scan while the module is
    /// open and keeps it playing zeros between runs.
    fn keeps_output(&self) -> bool {
        false
    }
    /// False when a running scan's count can rightly stand still: a clock moved by hand.
    fn counts_by_itself(&self) -> bool {
        true
    }
    /// False when the running input scan could not carry the output readback
    /// it was asked for (its column then holds zeros and measures nothing).
    fn readback_live(&self) -> bool {
        true
    }
    /// What the driver had to do differently from what it was asked, for the
    /// backend's warnings. Drained by the call.
    fn take_notes(&mut self) -> Vec<String> {
        Vec::new()
    }
    /// The output ring's write frontier, handed over before the output scan
    /// starts, for a driver that copies drive out of the ring itself and can
    /// tell when it takes slots the loop has not written.
    fn set_output_frontier(&mut self, _frontier: Arc<OutputFrontier>) {}
}

/// How far the loop has written the output ring, readable from a driver's
/// own thread without the ring's lock.
#[derive(Debug, Default)]
pub struct OutputFrontier {
    written: AtomicU64,
    closing: AtomicBool,
}

impl OutputFrontier {
    /// Frames written so far, counted from the ring's first slot.
    pub fn written(&self) -> u64 {
        self.written.load(Ordering::Acquire)
    }
    /// A stop's or abort's taper is draining: silence past the frontier is
    /// intended.
    pub fn closing(&self) -> bool {
        self.closing.load(Ordering::Acquire)
    }
    /// Publish the write position, after the slots before it are written.
    pub fn publish(&self, written: u64) {
        self.written.store(written, Ordering::Release);
    }
    pub fn set_closing(&self) {
        self.closing.store(true, Ordering::Release);
    }
}

/// A circular host buffer a scan runs on: `f64` samples stored as bit patterns
/// in atomics, so the host and the driver's thread can share it soundly.
#[derive(Clone)]
pub(crate) struct ScanBuffer(Arc<[AtomicU64]>);

// The library is handed this memory as a `double[]`: the two layouts must agree.
const _: () = assert!(std::mem::size_of::<AtomicU64>() == std::mem::size_of::<f64>());
const _: () = assert!(std::mem::align_of::<AtomicU64>() >= std::mem::align_of::<f64>());

impl std::fmt::Debug for ScanBuffer {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "ScanBuffer({} samples)", self.len())
    }
}

impl ScanBuffer {
    /// A buffer of `len` zeros.
    pub fn zeros(len: usize) -> Self {
        let zero = 0.0f64.to_bits();
        ScanBuffer((0..len).map(|_| AtomicU64::new(zero)).collect())
    }

    pub fn len(&self) -> usize {
        self.0.len()
    }

    pub fn is_empty(&self) -> bool {
        self.0.is_empty()
    }

    #[inline]
    pub fn get(&self, i: usize) -> f64 {
        f64::from_bits(self.0[i].load(Ordering::Relaxed))
    }

    #[inline]
    pub fn set(&self, i: usize, v: f64) {
        self.0[i].store(v.to_bits(), Ordering::Relaxed);
    }

    /// The buffer's memory as the library's `double*`. Valid for as long as a
    /// clone of this buffer is alive. Used by the uldaq binding only.
    #[cfg_attr(windows, allow(dead_code))]
    pub fn as_mut_ptr(&self) -> *mut f64 {
        self.0.as_ptr() as *mut f64
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_scan_buffer_reads_back_what_was_written_and_starts_at_zero() {
        let b = ScanBuffer::zeros(4);
        assert_eq!(b.len(), 4);
        assert!((0..4).all(|i| b.get(i) == 0.0));
        b.set(2, -1.25);
        assert_eq!(b.get(2), -1.25);
        // The pointer view is the same memory.
        // SAFETY: index 2 is inside the buffer, which is alive.
        let raw = unsafe { *b.as_mut_ptr().add(2) };
        assert_eq!(raw, -1.25);
    }

    #[test]
    fn only_the_link_lost_codes_count_as_device_gone() {
        assert!(is_device_gone(ERR_DEV_NOT_CONNECTED));
        assert!(is_device_gone(ERR_DEAD_DEV));
        assert!(is_device_gone(ERR_DEV_NOT_FOUND));
        assert!(is_device_gone(ERR_NO_CONNECTION_ESTABLISHED));
        assert_eq!(ERR_NO_CONNECTION_ESTABLISHED, 73, "uldaq.h");
        assert!(!is_device_gone(ERR_OVERRUN));
        assert!(!is_device_gone(ERR_BAD_RATE));
        assert!(!is_device_gone(ERR_NO_ERROR));
    }
}
