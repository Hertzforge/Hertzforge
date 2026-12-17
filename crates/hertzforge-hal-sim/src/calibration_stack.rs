//! A back-to-back accelerometer calibration stack: one drive to a shaker table, a
//! reference gauge and a test gauge on the table, and the station's input channels that
//! read them.
//!
//! It is the plant a comparison calibration runs on (ISO 16063-21's back-to-back method):
//! the procedure drives the table, reads both gauges, and works from the ratio of the two
//! channels. Every term a comparison's uncertainty budget names can be set here, so a
//! procedure can be checked against a stack whose truth is known.
//!
//! # The model
//!
//! Each element is a continuous-time transfer function, written below in the Laplace
//! variable `s`. `w = 2 pi f` for a stated frequency `f`; [`SecondOrder`] is a mode of
//! frequency `f` and quality factor `Q`.
//!
//! | Element | Transfer function | Units |
//! |---|---|---|
//! | Table axial motion `A` | `G * s^2 / (s^2 + s w_s / Q_s + w_s^2) * w_a^2 / (s^2 + s w_a / Q_a + w_a^2)`: the suspension mode `w_s` (flat above it) times the armature mode `w_a` (flat below it) | g per drive volt |
//! | Test gauge's base `A_top` | `A * T`, with the stack mode `T = (s w_r / Q_r + w_r^2) / (s^2 + s w_r / Q_r + w_r^2)` (a base-driven mode: one at low frequency, rising as `(f / f_r)^2`), or `T = 1` with no stack mode | g per drive volt |
//! | Side motion `L` | `A * r * w_m^2 / (s^2 + s w_m / Q_m + w_m^2)` with a side mode, `A * r` without | g per drive volt |
//! | A gauge's output | `S / 1000 * w_g^2 / (s^2 + s w_g / Q_g + w_g^2) * HP(s) * (primary + t / 100 * cross)`, `HP(s) = s / (s + w_c)` with a high-pass corner, 1 without | volts |
//!
//! The reference gauge's primary motion is `A`, the test gauge's `A_top`, and both feel the
//! side motion `L` through their transverse sensitivity `t`. The optional triaxial gauge's
//! side axis ([`TriaxSide`]) has the side motion as its primary motion and the axial
//! motion `A` as its cross motion.
//!
//! Each input channel ([`InputPath`]) then multiplies what reaches it by its gain, delays
//! it by its time delay, and adds its own Gaussian noise. A channel no gauge is on reads
//! its noise only. The channels read VOLTS at the gauges' outputs, the quantity a
//! comparison works on: the channel table's sensitivities are not applied.
//!
//! # The exact response
//!
//! The plant steps every transfer function above discretized by the bilinear transform
//! at the configured rate, so its response at frequency `f` is the continuous-time one at
//! `W(f) = 2 fs tan(pi f / fs)` (the bilinear map's frequency). In the band of a
//! comparison this differs from the continuous response at `f` only through the gauges'
//! and the armature's resonances, by a fraction of order `(f / f_n)^2 (pi f / fs)^2`. A
//! gauge resonance above the Nyquist frequency is kept (the map folds it below).
//!
//! Each channel's time delay is played as [`CHANNEL_LATENCY_SAMPLES`] samples of latency,
//! common to every channel, plus the channel's own delay `tau`: whole samples by a delay
//! line, the rest by a Thiran all-pass of that order (maximally flat group delay). A
//! delay of zero is the common latency exactly. The all-pass has unit gain at every
//! frequency; its phase departs from `-2 pi f tau` by an error that grows as `f^9`, under
//! a part in ten thousand of the delay's own phase at `fs / 12.8` (4 kHz at 51.2 kHz) for
//! delays of a few microseconds (this crate's tests check it).
//! [`CalibrationStack::response_at`] gives the exact complex response of every channel,
//! all-pass included, and [`CalibrationStack::motion_at`], [`Gauge::response_at`] and
//! [`InputPath::response_at`] its parts.
//!
//! # Noise
//!
//! The stack states its own noise ([`InputPath::noise_v_rms`], volts) and the noise's
//! seed ([`CalibrationStack::seed`]); the simulator's own noise level and seed
//! ([`crate::SimConfig`]) do not apply to it. Every channel draws one value each frame
//! from one stream, so a channel's noise depends on the seed and its own level only.
//!
//! # The channel swap
//!
//! [`CalibrationStack::swap_channels`] exchanges the channels the two gauges are on, as an
//! operator exchanging the two cables at the acquisition chassis does: each channel keeps
//! its own gain, delay and noise, and each gauge its own response. On a running simulator
//! [`crate::SimBackend::swap_calibration_channels`] makes the same exchange without
//! stopping the table.
//!
//! # Selecting it
//!
//! It is [`crate::PlantModel::CalibrationStack`]:
//! `SimConfig::new().plant(PlantModel::CalibrationStack(stack))`. Its measurement inputs
//! are the table's Control and Monitor rows in table order, one per [`InputPath`]; it takes
//! one drive row.

use crate::{DelayLine, Xorshift64};
use hertzforge_sdm::C64;
use serde::{Deserialize, Serialize};
use std::f64::consts::{PI, TAU};

/// Default seed of the stack's noise.
pub const DEFAULT_STACK_SEED: u64 = 0x5EED_CA1B_0057_AC4D;

/// The latency every input channel has before its own delay, samples; also the order of
/// the all-pass that plays a channel's fractional delay.
pub const CHANNEL_LATENCY_SAMPLES: usize = 4;

/// A second-order mode: natural frequency and quality factor (`1 / (2 zeta)`).
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(deny_unknown_fields)]
pub struct SecondOrder {
    /// Natural frequency, Hz. Above zero; it may lie above the Nyquist frequency.
    pub f_hz: f64,
    /// Quality factor, above zero.
    pub q: f64,
}

impl SecondOrder {
    pub const fn new(f_hz: f64, q: f64) -> Self {
        SecondOrder { f_hz, q }
    }

    fn validate(&self, what: &str) -> Result<(), String> {
        if !(self.f_hz.is_finite() && self.f_hz > 0.0) {
            return Err(format!(
                "{what}: frequency {} Hz is not above zero",
                self.f_hz
            ));
        }
        if !(self.q.is_finite() && self.q > 0.0) {
            return Err(format!("{what}: Q {} is not above zero", self.q));
        }
        Ok(())
    }

    /// `(w_n^2, w_n / Q)`.
    fn coefficients(&self) -> (f64, f64) {
        let w = TAU * self.f_hz;
        (w * w, w / self.q)
    }

    /// `w_n^2 / (s^2 + s w_n / Q + w_n^2)`: one at low frequency, the mass line above.
    fn low_pass_at(&self, s: C64) -> C64 {
        let (w2, wq) = self.coefficients();
        C64::new(w2, 0.0) / (s * s + s * wq + w2)
    }

    /// `s^2 / (s^2 + s w_n / Q + w_n^2)`: zero at low frequency, one above.
    fn high_pass_at(&self, s: C64) -> C64 {
        let (w2, wq) = self.coefficients();
        (s * s) / (s * s + s * wq + w2)
    }

    /// `(s w_n / Q + w_n^2) / (s^2 + s w_n / Q + w_n^2)`: a base-driven mode.
    fn base_driven_at(&self, s: C64) -> C64 {
        let (w2, wq) = self.coefficients();
        (s * wq + w2) / (s * s + s * wq + w2)
    }

    fn low_pass(&self, fs_hz: f64) -> Biquad {
        let (w2, wq) = self.coefficients();
        Biquad::bilinear([w2, 0.0, 0.0], [w2, wq, 1.0], fs_hz)
    }

    fn high_pass(&self, fs_hz: f64) -> Biquad {
        let (w2, wq) = self.coefficients();
        Biquad::bilinear([0.0, 0.0, 1.0], [w2, wq, 1.0], fs_hz)
    }

    fn base_driven(&self, fs_hz: f64) -> Biquad {
        let (w2, wq) = self.coefficients();
        Biquad::bilinear([w2, wq, 0.0], [w2, wq, 1.0], fs_hz)
    }
}

/// The shaker table: drive volts to the table's axial acceleration.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct ShakerTable {
    /// Axial acceleration per drive volt between the two modes, g/V. Default 1.
    pub gain_g_per_v: f64,
    /// The low-frequency suspension mode (the armature on its flexures). Default
    /// 3 Hz, Q 2.
    pub suspension: SecondOrder,
    /// The armature's first axial mode, well above the band. Default 8 kHz, Q 25.
    pub armature: SecondOrder,
}

impl Default for ShakerTable {
    fn default() -> Self {
        ShakerTable {
            gain_g_per_v: 1.0,
            suspension: SecondOrder::new(3.0, 2.0),
            armature: SecondOrder::new(8000.0, 25.0),
        }
    }
}

/// An accelerometer on the stack.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct Gauge {
    /// Sensitivity along its axis, mV/g. Not zero. Default 10.
    pub sensitivity_mv_per_g: f64,
    /// Its mounted resonance. Default 40 kHz, Q 30.
    pub resonance: SecondOrder,
    /// First-order high-pass corner, Hz (an IEPE sensor's coupling); `None` is DC
    /// coupled. Default `None`.
    pub high_pass_hz: Option<f64>,
    /// Transverse sensitivity along the side motion's direction, percent of the axial
    /// sensitivity. Default 0.
    pub transverse_percent: f64,
}

impl Default for Gauge {
    fn default() -> Self {
        Gauge {
            sensitivity_mv_per_g: 10.0,
            resonance: SecondOrder::new(40_000.0, 30.0),
            high_pass_hz: None,
            transverse_percent: 0.0,
        }
    }
}

impl Gauge {
    fn validate(&self, what: &str) -> Result<(), String> {
        if !(self.sensitivity_mv_per_g.is_finite() && self.sensitivity_mv_per_g != 0.0) {
            return Err(format!(
                "{what}: sensitivity {} mV/g is not a finite non-zero value",
                self.sensitivity_mv_per_g
            ));
        }
        self.resonance.validate(&format!("{what} resonance"))?;
        if let Some(hp) = self.high_pass_hz {
            if !(hp.is_finite() && hp > 0.0) {
                return Err(format!(
                    "{what}: high-pass corner {hp} Hz is not above zero"
                ));
            }
        }
        if !self.transverse_percent.is_finite() {
            return Err(format!("{what}: transverse sensitivity is not finite"));
        }
        Ok(())
    }

    /// Its exact response at `f_hz` on a plant run at `fs_hz`: volts per g along its axis,
    /// sensitivity, resonance and high-pass included.
    pub fn response_at(&self, f_hz: f64, fs_hz: f64) -> C64 {
        self.response_at_s(warped_s(f_hz, fs_hz))
    }

    fn response_at_s(&self, s: C64) -> C64 {
        let mut h = self.resonance.low_pass_at(s) * (self.sensitivity_mv_per_g * 1e-3);
        if let Some(hp) = self.high_pass_hz {
            h = h * s / (s + TAU * hp);
        }
        h
    }
}

/// The table's side (transverse) motion, as a fraction of its axial motion.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct SideMotion {
    /// Side motion per unit axial motion below any side mode. Default 0.01 (1 percent).
    pub ratio: f64,
    /// A side (rocking) mode the ratio rises to and falls beyond; `None` keeps the
    /// ratio the same at every frequency. Default `None`.
    pub mode: Option<SecondOrder>,
}

impl Default for SideMotion {
    fn default() -> Self {
        SideMotion {
            ratio: 0.01,
            mode: None,
        }
    }
}

/// The side axis of a triaxial gauge on the table, read on its own input, for a check of
/// the shaker's side motion.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct TriaxSide {
    /// The side axis as a gauge: its primary motion is the side motion, its transverse
    /// sensitivity sees the axial motion. Default 10 mV/g, 40 kHz, no transverse.
    pub gauge: Gauge,
    /// The input (an index into [`CalibrationStack::channels`]) it is read on. Default 2.
    pub input: usize,
}

impl Default for TriaxSide {
    fn default() -> Self {
        TriaxSide {
            gauge: Gauge::default(),
            input: 2,
        }
    }
}

/// One input channel of the station.
#[derive(Debug, Clone, Copy, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct InputPath {
    /// Gain from the gauge's volts to the reading. Default 1.
    pub gain: f64,
    /// Time delay relative to the other channels, seconds; at least half a sample
    /// below zero. Default 0.
    pub delay_s: f64,
    /// Additive Gaussian noise, volts RMS. Default 20 microvolts.
    pub noise_v_rms: f64,
}

impl Default for InputPath {
    fn default() -> Self {
        InputPath {
            gain: 1.0,
            delay_s: 0.0,
            noise_v_rms: 2e-5,
        }
    }
}

impl InputPath {
    /// A channel with no gain or delay error and no noise.
    pub const fn ideal() -> Self {
        InputPath {
            gain: 1.0,
            delay_s: 0.0,
            noise_v_rms: 0.0,
        }
    }

    /// Its exact response at `f_hz` on a plant run at `fs_hz`, the common latency
    /// ([`CHANNEL_LATENCY_SAMPLES`]) included.
    pub fn response_at(&self, f_hz: f64, fs_hz: f64) -> C64 {
        let (whole, a) = thiran(self.delay_s, fs_hz);
        let w = TAU * f_hz / fs_hz;
        let zk = |k: usize| C64::new((w * k as f64).cos(), -(w * k as f64).sin());
        let n = CHANNEL_LATENCY_SAMPLES;
        let mut num = C64::new(0.0, 0.0);
        let mut den = C64::new(0.0, 0.0);
        for k in 0..=n {
            num += zk(k) * a[n - k];
            den += zk(k) * a[k];
        }
        num / den * zk(whole) * self.gain
    }
}

/// The table's motions at one frequency, g per drive volt.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct TableMotion {
    /// Axial motion at the reference gauge.
    pub axial: C64,
    /// Axial motion at the test gauge's base, the top of the stack.
    pub top: C64,
    /// Side motion.
    pub side: C64,
}

/// The calibration stack. See the module docs; every field has a default.
#[derive(Debug, Clone, PartialEq, Serialize, Deserialize)]
#[serde(default, deny_unknown_fields)]
pub struct CalibrationStack {
    /// The shaker table.
    pub table: ShakerTable,
    /// The reference gauge, on the table. Default 10 mV/g, 40 kHz, transverse 1 percent.
    pub reference: Gauge,
    /// The test gauge, on top of the reference. Default 100 mV/g, 30 kHz, a 0.5 Hz
    /// high-pass, transverse 2 percent.
    pub test: Gauge,
    /// The stack's mode between the reference's top face and the test gauge: the relative
    /// motion between the two gauges, rising with frequency. `None` is a rigid stack.
    /// Default 40 kHz, Q 50.
    pub stack_mode: Option<SecondOrder>,
    /// The table's side motion. Default 1 percent at every frequency.
    pub side_motion: SideMotion,
    /// A triaxial gauge's side axis on its own input. Default `None`.
    pub triax: Option<TriaxSide>,
    /// The station's input channels, one per measurement input of the plant. Default two
    /// channels, unit gain, no delay, 20 microvolts of noise.
    pub channels: Vec<InputPath>,
    /// The input the reference gauge is on. Default 0.
    pub reference_input: usize,
    /// The input the test gauge is on. Default 1.
    pub test_input: usize,
    /// Seed of the channels' noise. Default [`DEFAULT_STACK_SEED`].
    pub seed: u64,
    /// Transport delay from drive to table, whole samples. Default 0.
    pub transport_delay_samples: usize,
    /// The reference gauge's basic TEDS (IEEE 1451.4), the 64-bit word its memory
    /// holds, read on the input it is on. Default `None`, a gauge without TEDS.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub reference_teds: Option<u64>,
    /// The test gauge's basic TEDS, likewise. Default `None`.
    #[serde(skip_serializing_if = "Option::is_none")]
    pub test_teds: Option<u64>,
}

impl Default for CalibrationStack {
    fn default() -> Self {
        CalibrationStack {
            table: ShakerTable::default(),
            reference: Gauge {
                transverse_percent: 1.0,
                ..Gauge::default()
            },
            test: Gauge {
                sensitivity_mv_per_g: 100.0,
                resonance: SecondOrder::new(30_000.0, 30.0),
                high_pass_hz: Some(0.5),
                transverse_percent: 2.0,
            },
            stack_mode: Some(SecondOrder::new(40_000.0, 50.0)),
            side_motion: SideMotion::default(),
            triax: None,
            channels: vec![InputPath::default(); 2],
            reference_input: 0,
            test_input: 1,
            seed: DEFAULT_STACK_SEED,
            transport_delay_samples: 0,
            reference_teds: None,
            test_teds: None,
        }
    }
}

impl CalibrationStack {
    /// Measurement inputs the plant has: one per channel.
    pub fn n_inputs(&self) -> usize {
        self.channels.len()
    }

    /// The basic TEDS word of the gauge on `input`, where that gauge has one: a
    /// gauge's TEDS goes with it through a swap.
    pub fn teds_on(&self, input: usize) -> Option<u64> {
        if input == self.test_input {
            self.test_teds
        } else if input == self.reference_input {
            self.reference_teds
        } else {
            None
        }
    }

    /// Exchange the inputs the reference and the test gauge are on.
    pub fn swap_channels(&mut self) {
        std::mem::swap(&mut self.reference_input, &mut self.test_input);
    }

    /// This stack with the two gauges' inputs exchanged.
    pub fn swapped(mut self) -> Self {
        self.swap_channels();
        self
    }

    /// Check the stack can run at `fs_hz`; the message says what is wrong.
    pub fn validate(&self, fs_hz: f64) -> Result<(), String> {
        let n = self.channels.len();
        let t = &self.table;
        if !(t.gain_g_per_v.is_finite()) {
            return Err("the table's gain is not finite".into());
        }
        t.suspension.validate("the table's suspension mode")?;
        t.armature.validate("the table's armature mode")?;
        self.reference.validate("the reference gauge")?;
        self.test.validate("the test gauge")?;
        if let Some(m) = &self.stack_mode {
            m.validate("the stack mode")?;
        }
        if !self.side_motion.ratio.is_finite() {
            return Err("the side motion ratio is not finite".into());
        }
        if let Some(m) = &self.side_motion.mode {
            m.validate("the side mode")?;
        }
        if n < 2 {
            return Err(format!(
                "a calibration stack needs two input channels, has {n}"
            ));
        }
        if self.reference_input >= n || self.test_input >= n {
            return Err(format!(
                "the gauges are on inputs {} and {}; the stack has {n}",
                self.reference_input, self.test_input
            ));
        }
        if self.reference_input == self.test_input {
            return Err("the reference and the test gauge are on the same input".into());
        }
        if let Some(x) = &self.triax {
            x.gauge.validate("the triaxial gauge's side axis")?;
            if x.input >= n || x.input == self.reference_input || x.input == self.test_input {
                return Err(format!(
                    "the triaxial gauge is on input {}, which is not a free input of {n}",
                    x.input
                ));
            }
        }
        for (k, c) in self.channels.iter().enumerate() {
            if !c.gain.is_finite() {
                return Err(format!("input {k}: the gain is not finite"));
            }
            if !(c.noise_v_rms.is_finite() && c.noise_v_rms >= 0.0) {
                return Err(format!("input {k}: noise {} V is not valid", c.noise_v_rms));
            }
            if !(c.delay_s.is_finite() && c.delay_s * fs_hz >= -0.5 && c.delay_s * fs_hz < 1e6) {
                return Err(format!(
                    "input {k}: delay {} s is not between half a sample early and a million \
                     samples late",
                    c.delay_s
                ));
            }
        }
        Ok(())
    }

    /// The table's exact motions at `f_hz` on a plant run at `fs_hz` (transport delay
    /// included), g per drive volt.
    pub fn motion_at(&self, f_hz: f64, fs_hz: f64) -> TableMotion {
        let s = warped_s(f_hz, fs_hz);
        let t = &self.table;
        let ph = -TAU * f_hz * self.transport_delay_samples as f64 / fs_hz;
        let axial = t.suspension.high_pass_at(s)
            * t.armature.low_pass_at(s)
            * t.gain_g_per_v
            * C64::new(ph.cos(), ph.sin());
        let top = match &self.stack_mode {
            Some(m) => axial * m.base_driven_at(s),
            None => axial,
        };
        let side = match &self.side_motion.mode {
            Some(m) => axial * m.low_pass_at(s) * self.side_motion.ratio,
            None => axial * self.side_motion.ratio,
        };
        TableMotion { axial, top, side }
    }

    /// The exact response of every input at `f_hz` on a plant run at `fs_hz`: volts per
    /// drive volt, one per channel.
    pub fn response_at(&self, f_hz: f64, fs_hz: f64) -> Vec<C64> {
        let m = self.motion_at(f_hz, fs_hz);
        let tr = |g: &Gauge| g.transverse_percent / 100.0;
        let mut v = vec![C64::new(0.0, 0.0); self.channels.len()];
        v[self.reference_input] =
            self.reference.response_at(f_hz, fs_hz) * (m.axial + m.side * tr(&self.reference));
        v[self.test_input] = self.test.response_at(f_hz, fs_hz) * (m.top + m.side * tr(&self.test));
        if let Some(x) = &self.triax {
            v[x.input] = x.gauge.response_at(f_hz, fs_hz) * (m.side + m.axial * tr(&x.gauge));
        }
        for (h, c) in v.iter_mut().zip(&self.channels) {
            *h *= c.response_at(f_hz, fs_hz);
        }
        v
    }
}

/// `s = j W(f)`, the bilinear map's analog frequency for `f` at `fs`.
fn warped_s(f_hz: f64, fs_hz: f64) -> C64 {
    C64::new(0.0, 2.0 * fs_hz * (PI * f_hz / fs_hz).tan())
}

/// The order of the all-pass, and the common latency.
const N: usize = CHANNEL_LATENCY_SAMPLES;

/// A channel's delay as whole samples plus a Thiran all-pass of order `N`: the total, `N`
/// samples of common latency plus `delay_s`, split so the all-pass's own delay `d` lies
/// in `[N - 0.5, N + 0.5)` samples (where it is stable and its error smallest). The
/// all-pass is `z^-N A(1/z) / A(z)` with `A(z) = sum a_k z^-k`,
/// `a_k = (-1)^k C(N, k) prod_{n=0..N} (d - N + n) / (d - N + k + n)`; at `d = N` it is
/// `z^-N` exactly.
fn thiran(delay_s: f64, fs_hz: f64) -> (usize, [f64; N + 1]) {
    let extra = delay_s * fs_hz;
    let whole = if extra < 0.5 {
        0
    } else {
        (extra + 0.5).floor() as usize
    };
    let d = N as f64 + extra - whole as f64;
    let mut a = [0.0; N + 1];
    let mut binom = 1.0;
    for (k, ak) in a.iter_mut().enumerate() {
        if k > 0 {
            binom = binom * (N - k + 1) as f64 / k as f64;
        }
        let mut p = 1.0;
        for n in 0..=N {
            p *= (d - N as f64 + n as f64) / (d - N as f64 + (k + n) as f64);
        }
        *ak = if k % 2 == 0 { binom * p } else { -binom * p };
    }
    a[0] = 1.0;
    (whole, a)
}

// ---------------------------------------------------------------------------------------
// The running plant (crate-private).
// ---------------------------------------------------------------------------------------

/// A second-order section, direct form II transposed.
#[derive(Debug, Clone)]
struct Biquad {
    b: [f64; 3],
    a: [f64; 2],
    z: [f64; 2],
}

impl Biquad {
    /// The bilinear transform (`s = 2 fs (1 - z^-1) / (1 + z^-1)`) of
    /// `(b0 + b1 s + b2 s^2) / (a0 + a1 s + a2 s^2)`.
    fn bilinear(b: [f64; 3], a: [f64; 3], fs_hz: f64) -> Self {
        let k = 2.0 * fs_hz;
        let k2 = k * k;
        let num = [
            b[0] + b[1] * k + b[2] * k2,
            2.0 * (b[0] - b[2] * k2),
            b[0] - b[1] * k + b[2] * k2,
        ];
        let den = [
            a[0] + a[1] * k + a[2] * k2,
            2.0 * (a[0] - a[2] * k2),
            a[0] - a[1] * k + a[2] * k2,
        ];
        Biquad {
            b: [num[0] / den[0], num[1] / den[0], num[2] / den[0]],
            a: [den[1] / den[0], den[2] / den[0]],
            z: [0.0; 2],
        }
    }

    /// The bilinear transform of the first-order `(b0 + b1 s) / (a0 + a1 s)`.
    fn bilinear_first(b: [f64; 2], a: [f64; 2], fs_hz: f64) -> Self {
        let k = 2.0 * fs_hz;
        let num = [b[0] + b[1] * k, b[0] - b[1] * k];
        let den = [a[0] + a[1] * k, a[0] - a[1] * k];
        Biquad {
            b: [num[0] / den[0], num[1] / den[0], 0.0],
            a: [den[1] / den[0], 0.0],
            z: [0.0; 2],
        }
    }

    #[inline]
    fn process(&mut self, x: f64) -> f64 {
        let y = self.b[0] * x + self.z[0];
        self.z[0] = self.b[1] * x - self.a[0] * y + self.z[1];
        self.z[1] = self.b[2] * x - self.a[1] * y;
        y
    }

    fn reset(&mut self) {
        self.z = [0.0; 2];
    }
}

#[derive(Debug, Clone)]
struct GaugeRun {
    resonance: Biquad,
    high_pass: Option<Biquad>,
    volts_per_g: f64,
    transverse: f64,
}

impl GaugeRun {
    fn new(g: &Gauge, fs_hz: f64) -> Self {
        GaugeRun {
            resonance: g.resonance.low_pass(fs_hz),
            high_pass: g
                .high_pass_hz
                .map(|hp| Biquad::bilinear_first([0.0, 1.0], [TAU * hp, 1.0], fs_hz)),
            volts_per_g: g.sensitivity_mv_per_g * 1e-3,
            transverse: g.transverse_percent / 100.0,
        }
    }

    #[inline]
    fn process(&mut self, primary: f64, cross: f64) -> f64 {
        let mut y = self.resonance.process(primary + self.transverse * cross);
        if let Some(hp) = &mut self.high_pass {
            y = hp.process(y);
        }
        self.volts_per_g * y
    }

    fn reset(&mut self) {
        self.resonance.reset();
        if let Some(hp) = &mut self.high_pass {
            hp.reset();
        }
    }
}

#[derive(Debug, Clone)]
struct PathRun {
    gain: f64,
    whole: DelayLine,
    /// The all-pass's denominator `a_0..a_N` (its numerator is the same, reversed).
    a: [f64; N + 1],
    /// Its last `N` inputs and outputs, newest first.
    x: [f64; N],
    y: [f64; N],
    noise: f64,
}

impl PathRun {
    fn new(c: &InputPath, fs_hz: f64) -> Self {
        let (whole, a) = thiran(c.delay_s, fs_hz);
        PathRun {
            gain: c.gain,
            whole: DelayLine::new(whole),
            a,
            x: [0.0; N],
            y: [0.0; N],
            noise: c.noise_v_rms,
        }
    }

    #[inline]
    fn process(&mut self, x: f64) -> f64 {
        let x = self.whole.process(self.gain * x);
        // y[n] = sum_k a_{N-k} x[n-k] - sum_{k>=1} a_k y[n-k].
        let mut y = self.a[N] * x;
        for k in 1..=N {
            y += self.a[N - k] * self.x[k - 1] - self.a[k] * self.y[k - 1];
        }
        self.x.copy_within(0..N - 1, 1);
        self.x[0] = x;
        self.y.copy_within(0..N - 1, 1);
        self.y[0] = y;
        y
    }

    fn reset(&mut self) {
        self.whole.reset();
        self.x = [0.0; N];
        self.y = [0.0; N];
    }
}

/// A [`CalibrationStack`] built at one sample rate.
#[derive(Debug, Clone)]
pub(crate) struct StackRun {
    pub(crate) n_out: usize,
    transport: DelayLine,
    gain: f64,
    suspension: Biquad,
    armature: Biquad,
    stack: Option<Biquad>,
    side_ratio: f64,
    side: Option<Biquad>,
    reference: GaugeRun,
    test: GaugeRun,
    triax: Option<(GaugeRun, usize)>,
    reference_input: usize,
    test_input: usize,
    paths: Vec<PathRun>,
    noisy: bool,
    rng: Xorshift64,
}

impl StackRun {
    pub(crate) fn new(s: &CalibrationStack, fs_hz: f64) -> Self {
        StackRun {
            n_out: s.channels.len(),
            transport: DelayLine::new(s.transport_delay_samples),
            gain: s.table.gain_g_per_v,
            suspension: s.table.suspension.high_pass(fs_hz),
            armature: s.table.armature.low_pass(fs_hz),
            stack: s.stack_mode.map(|m| m.base_driven(fs_hz)),
            side_ratio: s.side_motion.ratio,
            side: s.side_motion.mode.map(|m| m.low_pass(fs_hz)),
            reference: GaugeRun::new(&s.reference, fs_hz),
            test: GaugeRun::new(&s.test, fs_hz),
            triax: s.triax.map(|x| (GaugeRun::new(&x.gauge, fs_hz), x.input)),
            reference_input: s.reference_input,
            test_input: s.test_input,
            paths: s.channels.iter().map(|c| PathRun::new(c, fs_hz)).collect(),
            noisy: s.channels.iter().any(|c| c.noise_v_rms > 0.0),
            rng: Xorshift64::new(s.seed),
        }
    }

    /// Exchange the inputs the two gauges are on; every filter keeps its state.
    pub(crate) fn swap_channels(&mut self) {
        std::mem::swap(&mut self.reference_input, &mut self.test_input);
    }

    #[inline]
    pub(crate) fn step(&mut self, drive: &[f64], out: &mut [f64]) {
        let u = self
            .transport
            .process(drive.first().copied().unwrap_or(0.0));
        let axial = self.gain * self.armature.process(self.suspension.process(u));
        let top = match &mut self.stack {
            Some(m) => m.process(axial),
            None => axial,
        };
        let side = self.side_ratio
            * match &mut self.side {
                Some(m) => m.process(axial),
                None => axial,
            };
        out.fill(0.0);
        out[self.reference_input] = self.reference.process(axial, side);
        out[self.test_input] = self.test.process(top, side);
        if let Some((g, input)) = &mut self.triax {
            out[*input] = g.process(side, axial);
        }
        for (o, p) in out.iter_mut().zip(&mut self.paths) {
            *o = p.process(*o);
        }
        if self.noisy {
            for (o, p) in out.iter_mut().zip(&self.paths) {
                *o += p.noise * self.rng.next_gaussian();
            }
        }
    }

    pub(crate) fn reset(&mut self) {
        self.transport.reset();
        self.suspension.reset();
        self.armature.reset();
        if let Some(m) = &mut self.stack {
            m.reset();
        }
        if let Some(m) = &mut self.side {
            m.reset();
        }
        self.reference.reset();
        self.test.reset();
        if let Some((g, _)) = &mut self.triax {
            g.reset();
        }
        self.paths.iter_mut().for_each(PathRun::reset);
    }
}
