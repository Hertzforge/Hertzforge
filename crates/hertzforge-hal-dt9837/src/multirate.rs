//! A drive station at rates the module's output cannot run at, and with less
//! delay at the ones it can.
//!
//! The DT9837A's output runs at 10 kHz or more, and its driver holds a queue
//! counted in frames, so the slower it runs the later its output is heard and
//! the longer a stop takes. [`Multirate`] runs the module at a whole multiple
//! of the rate a run asks for, as near [`HARDWARE_MAX_HZ`] as it goes, and
//! filters between the two. Above this layer the station is one at the run's
//! rate; below it nothing changes: the output ring, its service thread, the
//! overload check, the calibration's corrections and every stop work on the
//! module's own samples at the module's own rate.
//!
//! # The filters
//!
//! One linear-phase low-pass serves both ways: `2 * HALF * m + 1` taps for a
//! multiple `m`, a Kaiser window for 80 dB, half its height at half the run's
//! rate. It passes up to the run's rate over 2.56 and stops what would fold
//! into that span. Each way takes [`HALF`] of the run's frames, a whole number,
//! so the delay a run measures is the module's plus `2 * HALF`.
//!
//! The run's frame `k` is the module's frame `k * m` in both directions, and
//! both filters begin again at every arm, so a delay measured once in a run
//! holds for its next play as it does on the module.
//!
//! A row's peak drive limit is held by the module's layer, on the samples that
//! are played.

use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead, Teds,
};

/// The highest rate the module is run at to serve a lower one, Hz: the highest its
/// stops were timed at.
pub const HARDWARE_MAX_HZ: f64 = 51_200.0;
/// Each filter's delay, frames at the run's rate.
pub const HALF: usize = 12;
/// Kaiser's shape for an 80 dB stopband.
const BETA: f64 = 7.857;

/// The whole multiple of `rate_hz` the module runs at. 1 without a drive (its
/// inputs run at any rate in their span) and where twice the rate is out of reach.
pub fn multiple(rate_hz: f64, drives: bool) -> usize {
    if !drives || !rate_hz.is_finite() || rate_hz <= 0.0 {
        return 1;
    }
    // A rate read back from the module's clock may stand a hair over the one asked.
    (((HARDWARE_MAX_HZ * 1.0005) / rate_hz).floor() as usize).max(1)
}

/// The modified Bessel function I0, by its series.
fn bessel_i0(x: f64) -> f64 {
    let q = x * x / 4.0;
    let (mut term, mut sum, mut k) = (1.0, 1.0, 1.0);
    while term > sum * 1e-16 {
        term *= q / (k * k);
        sum += term;
        k += 1.0;
    }
    sum
}

/// The low-pass for a multiple `m`, its taps summing to 1.
fn taps(m: usize) -> Vec<f64> {
    let mid = (HALF * m) as f64;
    let mut h: Vec<f64> = (0..=2 * HALF * m)
        .map(|n| {
            let d = n as f64 - mid;
            let x = std::f64::consts::PI * d / m as f64;
            let sinc = if d == 0.0 { 1.0 } else { x.sin() / x };
            let r = d / mid;
            sinc * bessel_i0(BETA * (1.0 - r * r).max(0.0).sqrt()) / bessel_i0(BETA)
        })
        .collect();
    let sum: f64 = h.iter().sum();
    h.iter_mut().for_each(|v| *v /= sum);
    h
}

/// The module's input frames down to the run's.
struct Down {
    m: usize,
    width: usize,
    h: Vec<f64>,
    /// The last `h.len()` frames, each channel's twice over so a window is one slice.
    past: Vec<f64>,
    at: usize,
    /// The module's frames until the next one kept.
    until: usize,
    primed: bool,
}

impl Down {
    fn new(m: usize, width: usize) -> Self {
        let h = taps(m);
        let past = vec![0.0; 2 * h.len() * width];
        Down {
            m,
            width,
            h,
            past,
            at: 0,
            until: 0,
            primed: false,
        }
    }

    fn begin(&mut self) {
        self.at = 0;
        self.until = 0;
        self.primed = false;
    }

    /// Filter `frames` (interleaved) into `out`; the frames written.
    fn run(&mut self, frames: &[f32], out: &mut [f32]) -> usize {
        let n = self.h.len();
        let mut kept = 0;
        for frame in frames.chunks_exact(self.width) {
            if !self.primed {
                // The record begins as if the first reading had always stood, so a resting
                // offset does not arrive as a step.
                for (c, v) in frame.iter().enumerate() {
                    self.past[2 * n * c..2 * n * (c + 1)].fill(f64::from(*v));
                }
                self.primed = true;
            }
            for (c, v) in frame.iter().enumerate() {
                let base = 2 * n * c;
                self.past[base + self.at] = f64::from(*v);
                self.past[base + self.at + n] = f64::from(*v);
            }
            self.at = (self.at + 1) % n;
            if self.until == 0 {
                for c in 0..self.width {
                    let base = 2 * n * c + self.at;
                    let window = &self.past[base..base + n];
                    let y: f64 = window.iter().zip(&self.h).map(|(x, h)| x * h).sum();
                    out[kept * self.width + c] = y as f32;
                }
                kept += 1;
                self.until = self.m;
            }
            self.until -= 1;
        }
        kept
    }
}

/// The run's drive frames up to the module's.
struct Up {
    m: usize,
    width: usize,
    /// One filter per module frame within a run's frame, each summing to 1, so a
    /// steady drive is played as asked.
    phases: Vec<Vec<f64>>,
    /// The last `2 * HALF + 1` frames, newest first per channel.
    past: Vec<f64>,
}

impl Up {
    fn new(m: usize, width: usize) -> Self {
        let h = taps(m);
        let phases = (0..m)
            .map(|p| {
                let mut b: Vec<f64> = (0..=2 * HALF)
                    .map(|i| h.get(i * m + p).copied().unwrap_or(0.0))
                    .collect();
                let sum: f64 = b.iter().sum();
                b.iter_mut().for_each(|v| *v /= sum);
                b
            })
            .collect();
        Up {
            m,
            width,
            phases,
            past: vec![0.0; (2 * HALF + 1) * width],
        }
    }

    /// Begin from silence.
    fn begin(&mut self) {
        self.past.fill(0.0);
    }

    fn run(&mut self, frames: &[f32], out: &mut Vec<f32>) {
        let n = 2 * HALF + 1;
        out.clear();
        out.reserve(frames.len() * self.m);
        for frame in frames.chunks_exact(self.width) {
            for (c, v) in frame.iter().enumerate() {
                let line = &mut self.past[n * c..n * (c + 1)];
                line.copy_within(0..n - 1, 1);
                line[0] = f64::from(*v);
            }
            for b in &self.phases {
                for c in 0..self.width {
                    let line = &self.past[n * c..n * (c + 1)];
                    let y: f64 = line.iter().zip(b).map(|(x, h)| x * h).sum();
                    out.push(y as f32);
                }
            }
        }
    }
}

/// A station that runs its module at a whole multiple of the run's rate. See the
/// module's notes.
pub struct Multirate<B: Backend> {
    inner: B,
    m: usize,
    block: usize,
    down: Option<Down>,
    up: Option<Up>,
    read: Vec<f32>,
    drive: Vec<f32>,
    frames_read: u64,
    notes: Vec<String>,
}

impl<B: Backend> Multirate<B> {
    pub fn new(inner: B) -> Self {
        Multirate {
            inner,
            m: 1,
            block: 1,
            down: None,
            up: None,
            read: Vec::new(),
            drive: Vec::new(),
            frames_read: 0,
            notes: Vec::new(),
        }
    }

    /// The module `make` builds for the rate it is to run at, already set for a run at `acq`'s:
    /// for a program that lays out the module itself and has no channel table.
    pub fn built(
        acq: &AcquisitionConfig,
        drives: bool,
        make: impl FnOnce(AcquisitionConfig) -> B,
    ) -> Self {
        let m = multiple(acq.requested_rate_hz, drives);
        let mut b = Self::new(make(Self::faster(acq, m)));
        b.set(m, acq.block_frames);
        b
    }

    /// `acq` at `m` times its rate, its blocks as long in time.
    fn faster(acq: &AcquisitionConfig, m: usize) -> AcquisitionConfig {
        AcquisitionConfig::new(
            acq.requested_rate_hz * m as f64,
            acq.block_frames.saturating_mul(m),
        )
    }

    /// Filters for a run at one part in `m` of the module's rate.
    fn set(&mut self, m: usize, block: usize) {
        self.m = m;
        self.block = block;
        self.frames_read = 0;
        (self.down, self.up) = (None, None);
        if m > 1 {
            let n_in = self.inner.caps().max_input_channels as usize;
            if n_in > 0 {
                self.down = Some(Down::new(m, n_in));
            }
            self.up = Some(Up::new(m, self.n_out()));
        }
    }

    /// The multiple the module runs at; 1 when the run's rate is the module's.
    pub fn multiple(&self) -> usize {
        self.m
    }

    pub fn inner(&self) -> &B {
        &self.inner
    }

    fn n_out(&self) -> usize {
        (self.inner.caps().max_output_channels as usize).max(1)
    }
}

impl<B: Backend> Backend for Multirate<B> {
    fn caps(&self) -> Caps {
        let mut caps = self.inner.caps();
        caps.sample_rate_hz /= self.m as f64;
        if let Some(b) = caps.output_buffer.as_mut() {
            b.min_lookahead_frames = b.min_lookahead_frames.div_ceil(self.m as u32);
        }
        caps
    }

    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }

    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }

    fn take_warnings(&mut self) -> Vec<String> {
        let mut all = std::mem::take(&mut self.notes);
        all.extend(self.inner.take_warnings());
        all
    }

    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        let drives = table
            .channels
            .iter()
            .any(|c| c.enabled && c.role == ChannelRole::Drive);
        let m = multiple(acq.requested_rate_hz, drives);
        let mut actual = self.inner.configure(table, &Self::faster(acq, m))?;
        let hardware_hz = actual.actual_rate_hz;
        actual.actual_rate_hz /= m as f64;
        actual.block_frames = acq.block_frames;
        actual.group_delay_frames = None;
        self.set(m, acq.block_frames);
        if m > 1 {
            let note = format!(
                "the card runs at {hardware_hz:.1} Hz, {m} times this test's rate, and its \
                 signals are filtered to {:.3} Hz",
                actual.actual_rate_hz
            );
            if !self.notes.contains(&note) {
                self.notes.push(note);
            }
        }
        Ok(actual)
    }

    fn arm(&mut self) -> Result<(), HalError> {
        // A run that goes on from window to window arms at each one and is refused
        // while the module plays: the filters begin again only where it does.
        self.inner.arm()?;
        if let Some(d) = self.down.as_mut() {
            d.begin();
        }
        if let Some(u) = self.up.as_mut() {
            u.begin();
        }
        Ok(())
    }

    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }

    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }

    fn pause(&mut self) -> Result<bool, HalError> {
        self.inner.pause()
    }

    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let Some(down) = self.down.as_mut() else {
            let r = self.inner.read_input(out)?;
            if let InputRead::Frames(n) = r {
                self.frames_read += n as u64;
            }
            return Ok(r);
        };
        let want = (out.len() / down.width).min(self.block);
        if want == 0 {
            return Err(HalError::Config(format!(
                "read_input buffer holds {} samples, smaller than one {}-channel frame",
                out.len(),
                down.width
            )));
        }
        self.read.resize(want * self.m * down.width, 0.0);
        match self.inner.read_input(&mut self.read)? {
            InputRead::Frames(n) => {
                let kept = down.run(&self.read[..n * down.width], out);
                self.frames_read += kept as u64;
                // Fewer than one of the run's frames came: the station is alive.
                Ok(if kept == 0 {
                    InputRead::NoDataYet
                } else {
                    InputRead::Frames(kept)
                })
            }
            other => Ok(other),
        }
    }

    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        if self.up.is_none() {
            return self.inner.write_drive(drive);
        }
        let space = self.inner.output_space();
        let Some(up) = self.up.as_mut() else {
            return Ok(0);
        };
        let offered = drive.len() / up.width;
        let n = space.map_or(offered, |s| offered.min(s / self.m));
        if n == 0 {
            // The module still says why it takes nothing, if it has stopped.
            self.inner.write_drive(&[])?;
            return Ok(0);
        }
        up.run(&drive[..n * up.width], &mut self.drive);
        let took = self.inner.write_drive(&self.drive)?;
        if took != n * self.m {
            // The filter has moved past what was not played: going on would play a jump.
            return Err(HalError::Io(format!(
                "the card took {took} of {} drive frames it had room for",
                n * self.m
            )));
        }
        Ok(n)
    }

    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space().map(|s| s / self.m)
    }

    fn reserve_frames(&self) -> usize {
        self.inner.reserve_frames().div_ceil(self.m)
    }

    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }

    fn poll_status(&mut self) -> BackendStatus {
        let mut s = self.inner.poll_status();
        if self.m > 1 {
            s.sample_counter = self.frames_read;
            s.message
                .push_str(&format!("; filtered to 1/{} of that rate", self.m));
        }
        s
    }

    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }

    fn take_stop_drive(&mut self) -> Vec<f32> {
        let taper = self.inner.take_stop_drive();
        if self.m == 1 {
            return taper;
        }
        // A taper over a quarter second is smooth at any rate a run uses. Its last
        // frame is the zero it ends on.
        let w = self.n_out();
        taper
            .chunks_exact(w)
            .skip(self.m - 1)
            .step_by(self.m)
            .flatten()
            .copied()
            .collect()
    }

    fn output_step_v(&self) -> Option<f64> {
        self.inner.output_step_v()
    }

    fn read_teds(&mut self, input: &str) -> Result<Option<Teds>, HalError> {
        self.inner.read_teds(input)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn gain_db(m: usize, f_over_rate: f64) -> f64 {
        let w = 2.0 * std::f64::consts::PI * f_over_rate / m as f64;
        let (re, im) = taps(m)
            .iter()
            .enumerate()
            .fold((0.0, 0.0), |(r, i), (n, h)| {
                (r + h * (w * n as f64).cos(), i + h * (w * n as f64).sin())
            });
        20.0 * f64::hypot(re, im).log10()
    }

    #[test]
    fn the_multiple_fits_under_the_highest_rate_timed() {
        for (rate, want) in [
            (1024.0, 50),
            (2048.0, 25),
            (4096.0, 12),
            (8192.0, 6),
            (10_000.0, 5),
            (12_800.0, 4),
            (16_384.0, 3),
            (25_600.0, 2),
            (25_600.4, 2),
            (25_700.0, 1),
            (51_200.0, 1),
            (52_734.0, 1),
        ] {
            assert_eq!(multiple(rate, true), want, "{rate}");
            assert_eq!(multiple(rate, false), 1, "{rate} without a drive");
        }
    }

    #[test]
    fn the_filter_passes_the_analysis_span_and_stops_what_folds_into_it() {
        for m in [2, 3, 6, 50] {
            for i in 0..=100 {
                let f = i as f64 / 100.0 / 2.56;
                assert!(gain_db(m, f).abs() < 0.01, "x{m} at {f}: {}", gain_db(m, f));
            }
            let top = m as f64 / 2.0;
            for i in 0..=400 {
                let f = 1.0 - 1.0 / 2.56 + (top - (1.0 - 1.0 / 2.56)) * i as f64 / 400.0;
                assert!(gain_db(m, f) < -78.0, "x{m} at {f}: {}", gain_db(m, f));
            }
        }
    }

    /// Up then down is a delay of `2 * HALF` frames, whatever sizes the blocks come in.
    #[test]
    fn there_and_back_is_a_whole_delay() {
        let m = 6;
        let x: Vec<f32> = (0..600)
            .map(|k| (2.0 * std::f64::consts::PI * 0.21 * k as f64).sin() as f32)
            .collect();
        let (mut up, mut down) = (Up::new(m, 1), Down::new(m, 1));
        let (mut high, mut fast) = (Vec::new(), Vec::new());
        for part in x.chunks(37) {
            up.run(part, &mut high);
            fast.extend_from_slice(&high);
        }
        assert_eq!(fast.len(), x.len() * m);
        let mut y = Vec::new();
        for part in fast.chunks(101) {
            let mut out = vec![0.0f32; part.len() / m + 1];
            let n = down.run(part, &mut out);
            y.extend_from_slice(&out[..n]);
        }
        assert_eq!(y.len(), x.len());
        for k in 4 * HALF..x.len() {
            let (got, want) = (y[k], x[k - 2 * HALF]);
            assert!((got - want).abs() < 2e-3, "{k}: {got} against {want}");
        }
    }

    #[test]
    fn a_steady_drive_is_played_as_asked_and_a_resting_offset_is_no_step() {
        let mut up = Up::new(25, 1);
        let mut out = Vec::new();
        up.run(&[0.5; 40], &mut out);
        for v in &out[(2 * HALF + 1) * 25..] {
            assert!((v - 0.5).abs() < 1e-6, "{v}");
        }
        let mut down = Down::new(25, 2);
        let frames: Vec<f32> = [0.3f32, -1.2].repeat(500);
        let mut low = vec![0.0; 2 * 21];
        let n = down.run(&frames, &mut low);
        assert_eq!(n, 20);
        for f in low[..2 * n].chunks(2) {
            assert!(
                (f[0] - 0.3).abs() < 1e-6 && (f[1] + 1.2).abs() < 1e-6,
                "{f:?}"
            );
        }
    }

    /// A module that reads a tone and keeps what it is given to play, and refuses an arm
    /// while it runs, as the module's layer does.
    struct Tone {
        running: bool,
        at: usize,
        played: std::sync::Arc<std::sync::Mutex<Vec<f32>>>,
    }

    impl Backend for Tone {
        fn caps(&self) -> Caps {
            Caps {
                loop_owner: hertzforge_hal::LoopOwner::HostClosesLoop,
                native_modes: vec![],
                clock: hertzforge_hal::ClockDomain::Unknown,
                max_input_channels: 1,
                max_output_channels: 1,
                abort_latency_bound: None,
                output_buffer: None,
                sample_rate_hz: 51_200.0,
                delegated_response_observable: false,
                clock_groups: vec![],
            }
        }
        fn open(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn close(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn configure(
            &mut self,
            _: &ChannelTable,
            _: &AcquisitionConfig,
        ) -> Result<ConfiguredActual, HalError> {
            Err(HalError::NotConnected)
        }
        fn arm(&mut self) -> Result<(), HalError> {
            if self.running {
                return Err(HalError::Config("running".into()));
            }
            Ok(())
        }
        fn start(&mut self) -> Result<(), HalError> {
            self.running = true;
            Ok(())
        }
        fn stop(&mut self) -> Result<(), HalError> {
            self.running = false;
            Ok(())
        }
        fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
            for v in out.iter_mut() {
                *v = (0.02 * self.at as f64).sin() as f32;
                self.at += 1;
            }
            Ok(InputRead::Frames(out.len()))
        }
        fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
            self.played.lock().unwrap().extend_from_slice(drive);
            Ok(drive.len())
        }
        fn input_overloads(&mut self) -> Vec<bool> {
            vec![false]
        }
        fn poll_status(&mut self) -> BackendStatus {
            BackendStatus::default()
        }
        fn emergency_stop(&mut self) -> Result<(), HalError> {
            Ok(())
        }
    }

    /// What is read and what is played over eight windows, arming before each where `arms`.
    fn windows(arms: bool) -> (Vec<f32>, Vec<f32>) {
        let played = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let acq = AcquisitionConfig::new(10_240.0, 64);
        let mut b = Multirate::built(&acq, true, |_| Tone {
            running: false,
            at: 0,
            played: played.clone(),
        });
        assert_eq!(b.multiple(), 5);
        b.arm().unwrap();
        b.start().unwrap();
        let mut read = Vec::new();
        for w in 0..8 {
            if arms && w > 0 {
                assert!(b.arm().is_err(), "the module runs: it refuses");
            }
            let drive: Vec<f32> = (0..64)
                .map(|k| (0.1 * (w * 64 + k) as f64).sin() as f32)
                .collect();
            assert_eq!(b.write_drive(&drive).unwrap(), 64);
            let mut x = vec![0.0; 64];
            assert!(matches!(
                b.read_input(&mut x).unwrap(),
                InputRead::Frames(64)
            ));
            read.extend_from_slice(&x);
        }
        let played = played.lock().unwrap().clone();
        (read, played)
    }

    /// A run that arms at every window and is refused plays and reads on without a break.
    /// Mutation: begin the filters before the module has answered the arm.
    #[test]
    fn an_arm_the_running_module_refuses_leaves_the_drive_and_the_record_whole() {
        let (read, played) = windows(true);
        let (whole, drive) = windows(false);
        assert_eq!(read, whole, "the record");
        assert_eq!(played, drive, "the drive");
    }

    /// A module armed again after a stop does begin from rest.
    #[test]
    fn an_arm_after_a_stop_begins_the_filters_again() {
        let played = std::sync::Arc::new(std::sync::Mutex::new(Vec::new()));
        let acq = AcquisitionConfig::new(10_240.0, 64);
        let mut b = Multirate::built(&acq, true, |_| Tone {
            running: false,
            at: 0,
            played: played.clone(),
        });
        let mut starts = Vec::new();
        for _ in 0..2 {
            b.arm().unwrap();
            b.start().unwrap();
            played.lock().unwrap().clear();
            b.write_drive(&[0.5; 64]).unwrap();
            starts.push(played.lock().unwrap().clone());
            b.stop().unwrap();
        }
        assert_eq!(starts[0], starts[1]);
    }
}
