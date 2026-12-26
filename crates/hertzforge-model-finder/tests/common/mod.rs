//! Simulated structures whose resonances follow the level in stated ways, the
//! references made from them, and the run loop the tests and the study share.
#![allow(dead_code)]

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_hal_sim::jointed::{JointedMode, JointedPlant, LevelRule};
use hertzforge_hal_sim::{
    Discretization, ModalPlant, ModalSoftening, Mode, ModeResponse, PlantModel, SimConfig,
};
use hertzforge_mimo_random::estimate::{Estimate, SdmEstimator};
use hertzforge_mimo_random::{pool, DriveSpec, LimitSpec, ReferenceSpec};
use hertzforge_model_finder::level::{InHand, Measured};
use hertzforge_model_finder::{FinderConfig, ModelFinder, SeriesReference};
use hertzforge_module_abi::StationClass;
use hertzforge_random::service::engine::{DriveFactor, DriveSynth};
use hertzforge_random::service::ramp::DriveRamp;
use hertzforge_random::LoopConfig;
use hertzforge_sdm::law::Tolerances;
use hertzforge_sdm::{HermitianStack, MatrixStack, C64};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::{Arc, Mutex};

/// A small deterministic generator (SplitMix64).
pub struct Rng(u64);

impl Rng {
    pub fn new(seed: u64) -> Self {
        Rng(seed)
    }
    fn next(&mut self) -> u64 {
        self.0 = self.0.wrapping_add(0x9E37_79B9_7F4A_7C15);
        let mut z = self.0;
        z = (z ^ (z >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        z = (z ^ (z >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        z ^ (z >> 31)
    }
    /// Uniform in `[lo, hi)`.
    pub fn within(&mut self, lo: f64, hi: f64) -> f64 {
        lo + (hi - lo) * ((self.next() >> 11) as f64 / (1u64 << 53) as f64)
    }
    fn signed(&mut self, lo: f64, hi: f64) -> f64 {
        let x = self.within(lo, hi);
        if self.next() & 1 == 0 {
            x
        } else {
            -x
        }
    }
}

#[derive(Debug, Clone, Copy)]
pub struct Grid {
    pub fs_hz: f64,
    pub nfft: usize,
    pub band_hz: (f64, f64),
}

impl Grid {
    /// One-second frames: quick, for the tests.
    pub fn quick() -> Self {
        Grid {
            fs_hz: 2048.0,
            nfft: 2048,
            band_hz: (30.0, 600.0),
        }
    }
    /// Two-second frames, as a station would run a structure of these frequencies.
    pub fn study() -> Self {
        Grid {
            fs_hz: 4096.0,
            nfft: 8192,
            band_hz: (30.0, 1000.0),
        }
    }
    pub fn lines(&self) -> usize {
        self.nfft / 2 + 1
    }
    pub fn df(&self) -> f64 {
        self.fs_hz / self.nfft as f64
    }
    pub fn band(&self) -> (usize, usize) {
        let line = |hz: f64| (hz / self.df()).round() as usize;
        (line(self.band_hz.0), line(self.band_hz.1) + 1)
    }
    pub fn loop_config(&self) -> LoopConfig {
        let mut c = LoopConfig::demo_default();
        c.fs_hz = self.fs_hz;
        c.nfft = self.nfft;
        c.band_lo_hz = self.band_hz.0;
        c.band_hi_hz = self.band_hz.1;
        c.block_frames = 256;
        c
    }
}

/// How a structure's resonances follow the level. The first mode moves by the first
/// figure given, the others by about half of it.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Family {
    Unchanged,
    /// 7 percent down at full level, as the square root of the level.
    PowerLaw,
    /// 6 percent down, all of it at low level.
    KinkLow,
    /// 4 percent down, nearly all of it near full level.
    KinkHigh,
    /// 6 percent down at 40 percent of full level, a third of it back at full.
    Reversal,
    /// 4 percent up at full level, as the square of the level.
    Hardening,
    /// Unchanged until a level is first passed, then 5 percent down for good.
    BreakIn,
    /// 10 percent up at full level, nearly all of it near full level, the damping as it was.
    SteepRise,
    /// The same with a quarter of the damping.
    SteepRiseLight,
    /// The same the other way: 10 percent down, with a quarter of the damping.
    SteepDropLight,
    /// Near the top of the climb a lightly damped mode is there that was not.
    NewMode,
    /// Near the top every resonance is 8 percent lower at once.
    JumpDown,
    /// Near the top every resonance is 5 percent higher at once, with a quarter of the
    /// damping throughout.
    JumpUpLight,
    /// Near the top the response is twice as large at once.
    Doubles,
    /// The same, three times.
    Triples,
}

impl Family {
    pub const ALL: [Family; 7] = [
        Family::Unchanged,
        Family::PowerLaw,
        Family::KinkLow,
        Family::KinkHigh,
        Family::Reversal,
        Family::Hardening,
        Family::BreakIn,
    ];
    /// Structures that change more sharply than the protections were set for.
    pub const HARD: [Family; 8] = [
        Family::SteepRise,
        Family::SteepRiseLight,
        Family::SteepDropLight,
        Family::NewMode,
        Family::JumpDown,
        Family::JumpUpLight,
        Family::Doubles,
        Family::Triples,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Family::Unchanged => "unchanged",
            Family::PowerLaw => "power_law",
            Family::KinkLow => "kink_low",
            Family::KinkHigh => "kink_high",
            Family::Reversal => "reversal",
            Family::Hardening => "hardening",
            Family::BreakIn => "break_in",
            Family::SteepRise => "steep_rise",
            Family::SteepRiseLight => "steep_rise_light",
            Family::SteepDropLight => "steep_drop_light",
            Family::NewMode => "new_mode",
            Family::JumpDown => "jump_down",
            Family::JumpUpLight => "jump_up_light",
            Family::Doubles => "doubles",
            Family::Triples => "triples",
        }
    }

    fn light(self) -> bool {
        use Family::{JumpUpLight, SteepDropLight, SteepRiseLight};
        matches!(self, SteepRiseLight | SteepDropLight | JumpUpLight)
    }

    /// What a hard structure is once it has changed at once near the top.
    fn jumped(self, s: &JointedPlant) -> Option<JointedPlant> {
        let mut out = s.clone();
        match self {
            Family::JumpDown => out.modes.iter_mut().for_each(|m| m.f_hz *= 0.92),
            Family::JumpUpLight => out.modes.iter_mut().for_each(|m| m.f_hz *= 1.05),
            Family::Doubles | Family::Triples => {
                let gain = if self == Family::Doubles { 2.0 } else { 3.0 };
                let shapes = out.modes.iter_mut().flat_map(|m| &mut m.output_shape);
                shapes.for_each(|v| *v *= gain);
            }
            Family::NewMode => {
                // Half way between the first resonance and the next above it.
                let first = &s.modes[0];
                let above = |m: &&JointedMode| m.f_hz > 1.01 * first.f_hz;
                let next = s.modes.iter().filter(above).map(|m| m.f_hz);
                let next = next.fold(f64::INFINITY, f64::min).min(1.5 * first.f_hz);
                out.modes.push(JointedMode {
                    f_hz: (first.f_hz * next).sqrt(),
                    zeta: 0.002,
                    ..first.clone()
                });
            }
            _ => return None,
        }
        Some(out)
    }

    /// The rule of the first mode or of another, and the amplitude at which the rule's
    /// reference sits, as a share of the amplitude at full level.
    fn rule(self, first: bool) -> (Option<LevelRule>, f64) {
        let linear = LevelRule::linear();
        let of = |a: f64, b: f64| if first { a } else { b };
        match self {
            Family::Unchanged
            | Family::BreakIn
            | Family::NewMode
            | Family::JumpDown
            | Family::JumpUpLight
            | Family::Doubles
            | Family::Triples => (None, 1.0),
            Family::SteepRise | Family::SteepRiseLight => (
                Some(LevelRule {
                    rise: of(0.10, 0.05),
                    rise_exponent: 4.0,
                    ..linear
                }),
                1.0,
            ),
            Family::SteepDropLight => (
                Some(LevelRule {
                    drop: of(0.10, 0.05),
                    drop_exponent: 4.0,
                    ..linear
                }),
                1.0,
            ),
            Family::PowerLaw => (
                Some(LevelRule {
                    drop: of(0.07, 0.035),
                    drop_exponent: 0.5,
                    damping_gain: of(3.0, 1.0),
                    damping_exponent: 0.5,
                    ..linear
                }),
                1.0,
            ),
            Family::KinkLow => (
                Some(LevelRule {
                    drop: of(0.06, 0.03),
                    drop_exponent: 2.0,
                    damping_gain: of(2.0, 0.8),
                    damping_exponent: 2.0,
                    ..linear
                }),
                0.3,
            ),
            Family::KinkHigh => (
                Some(LevelRule {
                    drop: of(0.04, 0.02),
                    drop_exponent: 4.0,
                    damping_gain: of(1.5, 0.6),
                    damping_exponent: 4.0,
                    ..linear
                }),
                1.0,
            ),
            Family::Reversal => (
                Some(LevelRule {
                    drop: of(0.06, 0.03),
                    drop_exponent: 1.0,
                    rise: of(0.0032, 0.0016),
                    rise_exponent: 2.0,
                    rise_cap: 2.5,
                    damping_gain: of(2.0, 0.8),
                    ..linear
                }),
                0.4,
            ),
            Family::Hardening => (Some(LevelRule::hardening(of(0.04, 0.02), 1.0)), 1.0),
        }
    }
}

/// What the reference is made from.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Target {
    /// The structure's own response at full level to an even drive, so that the
    /// reference's peaks sit where the resonances are at full level.
    Own,
    /// The same rms on every control, spread evenly over the band and uncorrelated.
    Even,
    /// The full spectral matrix of another unit of the design in service: each mode up
    /// to 3 percent away in frequency, its gauges a little different, driven through
    /// other points. No drive of the structure reaches it exactly at the dips.
    Service,
}

/// One structure with its reference.
#[derive(Clone)]
pub struct Case {
    pub name: String,
    pub grid: Grid,
    pub family: Family,
    pub target: Target,
    pub controls: usize,
    /// Limit gauges after the controls.
    pub limits: Vec<LimitSpec>,
    pub drives: usize,
    pub structure: JointedPlant,
    /// The structure from the first time the response passes the level given, V peak
    /// of the first drive.
    pub after: Option<(JointedPlant, f64)>,
    pub reference: HermitianStack,
    pub noise_rms: f64,
    pub seed: u64,
}

/// What to make a case from.
#[derive(Debug, Clone, Copy)]
pub struct Recipe {
    pub family: Family,
    pub target: Target,
    pub controls: usize,
    pub drives: usize,
    pub limit_gauge: bool,
    pub modes: usize,
    pub seed: u64,
}

fn shuffled_modes(r: &Recipe, grid: &Grid, rng: &mut Rng) -> Vec<JointedMode> {
    // Resonances spread over the band in ratio, each away from its slot's edges.
    let (lo, hi) = (1.6 * grid.band_hz.0, 0.85 * grid.band_hz.1);
    let slot = (hi / lo).powf(1.0 / r.modes as f64);
    let outputs = r.controls + usize::from(r.limit_gauge);
    (0..r.modes)
        .map(|k| JointedMode {
            f_hz: lo * slot.powf(k as f64 + rng.within(0.2, 0.8)),
            // Many modes are a built-up frame's, more lightly damped.
            zeta: if r.modes > 12 {
                rng.within(0.004, 0.01)
            } else {
                rng.within(0.008, 0.02)
            },
            input_shape: (0..r.drives).map(|_| rng.signed(0.3, 1.0)).collect(),
            output_shape: (0..outputs).map(|_| rng.signed(0.3, 1.0)).collect(),
            reference_amplitude: 1.0,
            level: r.family.rule(k == 0).0,
        })
        .collect()
}

/// The averages of `frames` half-overlapping frames of the noise-free structure
/// playing the drive matrix `g`, from rest.
pub fn play(
    structure: &JointedPlant,
    g: &HermitianStack,
    grid: &Grid,
    frames: usize,
    seed: u64,
) -> (Estimate, Vec<f64>) {
    let mut lc = grid.loop_config();
    lc.cola_seed = seed;
    let n = g.n();
    let l = pool::sqrt_factor(g, grid.band()).unwrap();
    let mut f = DriveFactor::zeros(g.lines(), n, n);
    for line in grid.band().0..grid.band().1 {
        for (to, v) in f.data[line * n * n..].iter_mut().zip(l.line(line)) {
            *to = (v.re, v.im);
        }
    }
    let settle = 2 * grid.nfft;
    let length = settle + (frames + 1) * grid.nfft / 2;
    let made = DriveSynth::with_outputs(&lc, n)
        .frames_factored(length, &f)
        .unwrap();
    let drives: Vec<Vec<f64>> = (0..n)
        .map(|k| made.iter().skip(k).step_by(n).copied().collect())
        .collect();
    let run = structure.simulate(grid.fs_hz, &drives).unwrap();
    // The simulator answers within a sample or two; nothing is taken out.
    let r: Vec<&[f64]> = run.outputs.iter().map(|x| &x[settle..]).collect();
    let d: Vec<&[f64]> = drives.iter().map(|x| &x[settle..]).collect();
    let e = SdmEstimator::new(grid.nfft, grid.fs_hz, 0.5, grid.band()).estimate(&r, r.len(), &d);
    (e, run.peak_envelope)
}

/// The averages of the structure on `g` at each level in turn, dB and frames, in one
/// signal, as a burst goes through its levels: a structure that can stand in more than one
/// state on a drive stands in the one its own way up leads to.
pub fn play_levels(
    structure: &JointedPlant,
    g: &HermitianStack,
    grid: &Grid,
    levels: &[(f64, usize)],
    seed: u64,
) -> Vec<Estimate> {
    let mut lc = grid.loop_config();
    lc.cola_seed = seed;
    let n = g.n();
    let l = pool::sqrt_factor(g, grid.band()).unwrap();
    let mut synth = DriveSynth::with_outputs(&lc, n);
    let mut drives: Vec<Vec<f64>> = vec![Vec::new(); n];
    let settle = 2 * grid.nfft;
    let mut from = Vec::new();
    for (db, frames) in levels {
        let gain = 10f64.powf(db / 20.0);
        let mut f = DriveFactor::zeros(g.lines(), n, n);
        for line in grid.band().0..grid.band().1 {
            for (to, v) in f.data[line * n * n..].iter_mut().zip(l.line(line)) {
                *to = (gain * v.re, gain * v.im);
            }
        }
        from.push(drives[0].len() + settle);
        let length = settle + (frames + 1) * grid.nfft / 2;
        let made = synth.frames_factored(length, &f).unwrap();
        for (k, d) in drives.iter_mut().enumerate() {
            d.extend(made.iter().skip(k).step_by(n));
        }
    }
    let run = structure.simulate(grid.fs_hz, &drives).unwrap();
    let ends = from.iter().skip(1).map(|f| f - settle);
    let ends: Vec<usize> = ends.chain([drives[0].len()]).collect();
    let estimator = SdmEstimator::new(grid.nfft, grid.fs_hz, 0.5, grid.band());
    let part = |(a, b): (&usize, &usize)| {
        let r: Vec<&[f64]> = run.outputs.iter().map(|x| &x[*a..*b]).collect();
        let d: Vec<&[f64]> = drives.iter().map(|x| &x[*a..*b]).collect();
        estimator.estimate(&r, r.len(), &d)
    };
    from.iter().zip(&ends).map(part).collect()
}

/// Where a mode stood: its frequency and damping.
pub type State = Vec<(f64, f64)>;

/// The state `drive` puts a structure's modes in, over the time an average takes. Each
/// mode's own acceleration is recorded without noise, and its response to its own force
/// gives where it stood: `-w^2 / H = w0^2 - w^2 + 2 j z w0 w` on every line. The same with
/// every mode held at its small-signal values takes out what the averaging itself does.
pub fn state(s: &JointedPlant, grid: &Grid, drive: &HermitianStack, seed: u64) -> State {
    let mut still = s.clone();
    still.modes.iter_mut().for_each(|m| m.level = None);
    let (read, held) = (
        stood(s, grid, drive, seed),
        stood(&still, grid, drive, seed),
    );
    s.modes
        .iter()
        .zip(read.iter().zip(&held))
        .map(|(m, (r, h))| (m.f_hz * r.0 / h.0, m.zeta * r.1 / h.1))
        .collect()
}

fn stood(s: &JointedPlant, grid: &Grid, drive: &HermitianStack, seed: u64) -> State {
    let count = s.modes.len();
    let mut modes = s.modes.clone();
    for (k, m) in modes.iter_mut().enumerate() {
        m.output_shape = (0..count).map(|i| f64::from(u8::from(i == k))).collect();
    }
    let seen = JointedPlant {
        n_inputs: count,
        modes,
        feedthrough: 0.0,
        residual: Vec::new(),
        output_delays_s: Vec::new(),
        delayed_paths: Vec::new(),
        ..s.clone()
    };
    let (e, _) = play(&seen, drive, grid, 32, seed);
    let band = grid.band();
    let one = |(k, m): (usize, &JointedMode)| {
        let (mut weight, mut square, mut cross) = (0.0, 0.0, 0.0);
        for l in band.0..band.1 {
            let w = std::f64::consts::TAU * l as f64 * grid.df();
            let (mut force, mut both) = (0.0, C64::new(0.0, 0.0));
            for i in 0..s.n_drives {
                both += e.g_rd.get(l, k, i) * m.input_shape[i];
                for j in 0..s.n_drives {
                    force += m.input_shape[i] * e.g_dd.get(l, i, j).re * m.input_shape[j];
                }
            }
            if force <= 0.0 || both.norm_sqr() == 0.0 {
                continue;
            }
            let h = both / force;
            let p = -w * w / h;
            // The response's own power, so the lines at the resonance decide.
            let at = h.norm_sqr() * force;
            weight += at;
            square += at * (p.re + w * w);
            cross += at * (p.im.abs() / (2.0 * w));
        }
        if weight <= 0.0 || square <= 0.0 {
            return (m.f_hz, m.zeta);
        }
        let w0 = (square / weight).sqrt();
        (w0 / std::f64::consts::TAU, cross / weight / w0)
    };
    s.modes.iter().enumerate().map(one).collect()
}

fn even_drive(grid: &Grid, n: usize) -> HermitianStack {
    let (lo, hi) = grid.band();
    let mut g = HermitianStack::zeros(grid.lines(), n);
    for l in lo..hi {
        for k in 0..n {
            g.set(l, k, k, C64::new(1.0 / ((hi - lo) as f64 * grid.df()), 0.0));
        }
    }
    g
}

/// `H G H^H` on the band.
pub fn response_of(h: &MatrixStack, g: &HermitianStack, band: (usize, usize)) -> HermitianStack {
    let mut out = HermitianStack::zeros(h.lines(), h.rows());
    for l in band.0..band.1 {
        for i in 0..h.rows() {
            for j in i..h.rows() {
                let mut sum = C64::new(0.0, 0.0);
                for a in 0..h.cols() {
                    for b in 0..h.cols() {
                        sum += h.get(l, i, a) * g.get(l, a, b) * h.get(l, j, b).conj();
                    }
                }
                if i == j {
                    sum.im = 0.0;
                }
                out.set(l, i, j, sum);
            }
        }
    }
    out
}

/// The structure with its resonances where a permanent change leaves them.
pub fn changed(s: &JointedPlant, first: f64, others: f64) -> JointedPlant {
    let mut out = s.clone();
    for (k, m) in out.modes.iter_mut().enumerate() {
        m.f_hz *= 1.0 - if k == 0 { first } else { others };
        m.zeta *= if k == 0 { 3.0 } else { 1.7 };
    }
    out
}

impl Case {
    pub fn new(r: Recipe, grid: Grid) -> Case {
        let mut rng = Rng::new(r.seed);
        let outputs = r.controls + usize::from(r.limit_gauge);
        let mut s = JointedPlant::new(outputs, r.drives, shuffled_modes(&r, &grid, &mut rng));
        if r.family.light() {
            s.modes.iter_mut().for_each(|m| m.zeta *= 0.25);
        }
        let full = even_drive(&grid, r.drives);
        // Full level is an even drive of 1 V rms on every output. Each mode's typical
        // amplitude there, half its largest, is where its rule's full level is put.
        let at = r.family.rule(true).1;
        for _ in 0..4 {
            let (_, peaks) = play(&s, &full, &grid, 32, r.seed ^ 0xA5);
            for (m, p) in s.modes.iter_mut().zip(&peaks) {
                m.reference_amplitude = 0.5 * at * p;
            }
        }
        let after = (r.family == Family::BreakIn).then(|| changed(&s, 0.05, 0.025));
        let other = (r.target == Target::Service).then(|| {
            let mut unit = after.clone().unwrap_or_else(|| s.clone());
            for m in &mut unit.modes {
                m.f_hz *= 1.0 + rng.within(-0.03, 0.03);
                m.output_shape
                    .iter_mut()
                    .for_each(|v| *v *= rng.within(0.85, 1.15));
                m.input_shape
                    .iter_mut()
                    .for_each(|v| *v = rng.signed(0.3, 1.0));
            }
            unit
        });
        let end = other.as_ref().or(after.as_ref()).unwrap_or(&s);
        let (e, _) = play(end, &full, &grid, 128, r.seed ^ 0x5A);
        let band = grid.band();
        let m = Measured::new(e, band).unwrap();
        let (hand, _) = InHand::with(None, &m, 1e-6, 0.0, grid.df()).unwrap();
        let own = response_of(&hand.response, &full, band);
        let lines = band.0..band.1;
        let mut reference = HermitianStack::zeros(grid.lines(), r.controls);
        for i in 0..r.controls {
            let even = lines.clone().map(|l| own.get(l, i, i).re).sum::<f64>() / lines.len() as f64;
            for l in lines.clone() {
                for j in i..r.controls {
                    let v = match r.target {
                        Target::Own | Target::Service => own.get(l, i, j),
                        Target::Even if i == j => C64::new(even, 0.0),
                        Target::Even => C64::new(0.0, 0.0),
                    };
                    reference.set(l, i, j, v);
                }
            }
        }
        // A limit gauge may reach half the power of its highest full-level peak.
        let limits = (r.controls..outputs)
            .map(|i| LimitSpec {
                channel_index: 1 + i as u32,
                ceiling_psd: vec![
                    0.5 * lines
                        .clone()
                        .map(|l| own.get(l, i, i).re)
                        .fold(0.0, f64::max),
                ],
                abort_margin_db: 6.0,
            })
            .collect();
        let mut on: Vec<f64> = lines.map(|l| reference.get(l, 0, 0).re).collect();
        on.sort_by(f64::total_cmp);
        let noise_rms = (1e-6 * on[on.len() / 2] * grid.fs_hz / 2.0).sqrt();
        let ends = match r.target {
            Target::Own => "own",
            Target::Even => "even",
            Target::Service => "service",
        };
        let gauge = if r.limit_gauge { "_limit" } else { "" };
        // A break-in comes at about 40 percent of full level by the first drive's peak, a
        // hard structure's change near the top of the climb. The reference knows nothing of
        // the second.
        let jumped = r.family.jumped(&s).map(|a| (a, 2.2));
        let after = after.map(|a| (a, 1.6)).or(jumped);
        Case {
            name: format!(
                "{}_{}x{}_{ends}{gauge}_{}",
                r.family.name(),
                r.controls,
                r.drives,
                r.seed
            ),
            grid,
            family: r.family,
            target: r.target,
            controls: r.controls,
            limits,
            drives: r.drives,
            structure: s,
            after,
            reference,
            noise_rms,
            seed: r.seed,
        }
    }

    /// The structure as a full-level test finds it.
    pub fn at_full(&self) -> &JointedPlant {
        self.after.as_ref().map_or(&self.structure, |a| &a.0)
    }

    pub fn table(&self) -> ChannelTable {
        let mut t = ChannelTable::new();
        for i in 0..self.controls + self.limits.len() {
            let mut c = Channel::new(1 + i as u32);
            c.role = if i < self.controls {
                ChannelRole::Control
            } else {
                ChannelRole::Monitor
            };
            c.units = Units::AccelG;
            c.range_max = 1.0e6;
            t.channels.push(c);
        }
        for k in 0..self.drives {
            let mut d = Channel::new(101 + k as u32);
            d.role = ChannelRole::Drive;
            d.units = Units::VoltageV;
            t.channels.push(d);
        }
        t
    }

    pub fn sim(&self, s: &JointedPlant) -> Box<dyn Backend> {
        Box::new(
            SimConfig::new()
                .sample_rate_hz(self.grid.fs_hz)
                .plant(PlantModel::Jointed(s.clone()))
                .noise_level(self.noise_rms)
                .shared_clock(true)
                .seed(self.seed)
                .build(),
        )
    }

    pub fn backend(&self) -> Box<dyn Backend> {
        self.watched_backend().0
    }

    /// The backend, and whether its structure has changed for good yet.
    pub fn watched_backend(&self) -> (Box<dyn Backend>, Arc<AtomicBool>) {
        match &self.after {
            None => (self.sim(&self.structure), Arc::default()),
            Some((after, peak_v)) => {
                let both = Changing::new(self.sim(&self.structure), self.sim(after), *peak_v);
                let changed = both.switch.clone();
                (Box::new(both), changed)
            }
        }
    }

    /// The default setup on this structure, with drive ceilings well out of the way.
    pub fn config(&self) -> FinderConfig {
        let drives = (0..self.drives).map(|k| {
            let mut d = DriveSpec::new(101 + k as u32, 1000.0);
            d.pretest_max_vrms = 100.0;
            d
        });
        let spec = ReferenceSpec {
            sdm: self.reference.clone(),
            tolerances: Tolerances::none(self.grid.lines(), self.controls),
            band: self.grid.band(),
            df_hz: self.grid.df(),
        };
        let series = SeriesReference {
            name: "Acceptance Random".into(),
            spec,
            sha256: None,
        };
        let controls = (1..=self.controls as u32).collect();
        let mut cfg = FinderConfig::new(controls, drives.collect(), vec![series]);
        cfg.limits = self.limits.clone();
        cfg.seed = 0x4D46_0000 ^ self.seed;
        cfg
    }

    pub fn finder(&self, cfg: FinderConfig) -> ModelFinder {
        self.finder_on(cfg, self.backend())
    }

    pub fn finder_on(&self, cfg: FinderConfig, backend: Box<dyn Backend>) -> ModelFinder {
        let mut f = ModelFinder::new(
            cfg,
            self.table(),
            self.grid.loop_config(),
            backend,
            StationClass::HertzforgeSim,
        )
        .unwrap();
        f.start().unwrap();
        f
    }
}

/// Run until the run is over or held, on a clock that counts steps.
pub fn run(f: &mut ModelFinder) {
    let mut t = 1.7e9;
    f.run(|| {
        t += 1.0;
        t
    })
    .unwrap();
}

/// A station with the modes of `case` that soften with level by up to `drop`, and that take
/// a time to come back: the memory of their amplitude falls to a third in `memory_s`. Half
/// the softening is there at `from` times the full level's amplitude. The
/// reference, the limits and the noise of `case` are made to fit it.
pub fn with_memory(case: &mut Case, drop: f64, memory_s: f64, from: f64) -> Box<dyn Backend> {
    let grid = case.grid;
    let (lo, hi) = grid.band_hz;
    let outputs = case.controls + case.limits.len();
    let modes = case.structure.modes.iter();
    let modes: Vec<Mode> = modes
        .map(|m| Mode {
            f_hz: m.f_hz,
            q: 0.5 / m.zeta,
            input_shape: m.input_shape.clone(),
            output_shape: m.output_shape.clone(),
            response: ModeResponse::Acceleration,
        })
        .collect();
    let read_samples = (0.1 * grid.fs_hz) as usize;
    // An even drive of 1 V rms on every output is full level.
    let psd = 1.0 / (hi - lo);
    let reference_rms = modes.iter().map(|m| {
        let shape: f64 = m.input_shape.iter().map(|s| s * s).sum();
        let w = std::f64::consts::TAU * m.f_hz;
        from * (psd * shape * m.q * std::f64::consts::PI * m.f_hz / (2.0 * w.powi(4))).sqrt()
    });
    let reference_rms = reference_rms.collect();
    let mut p = ModalPlant::new(outputs, case.drives, modes);
    p.feedthrough = 0.0;
    p.discretization = Discretization::fitted(1.2 * hi);
    let h = PlantModel::Modal(p.clone()).analytic_frf(grid.lines(), grid.df(), grid.fs_hz);
    let band = grid.band();
    let power = |line: usize, i: usize, j: usize| -> C64 {
        let of = |k| h.get(line, i, k) * h.get(line, j, k).conj() * psd;
        (0..case.drives).map(of).sum()
    };
    let mut reference = HermitianStack::zeros(grid.lines(), case.controls);
    for line in band.0..band.1 {
        for i in 0..case.controls {
            for j in i..case.controls {
                reference.set(line, i, j, power(line, i, j));
            }
        }
    }
    for l in &mut case.limits {
        let i = l.channel_index as usize - 1;
        let peak = (band.0..band.1).map(|line| power(line, i, i).re);
        l.ceiling_psd[0] = 0.5 * peak.fold(0.0, f64::max);
    }
    let mut on: Vec<f64> = (band.0..band.1)
        .map(|l| reference.get(l, 0, 0).re)
        .collect();
    on.sort_by(f64::total_cmp);
    case.noise_rms = (1e-6 * on[on.len() / 2] * grid.fs_hz / 2.0).sqrt();
    case.reference = reference;
    p.softening = Some(ModalSoftening {
        modes: (0..p.modes.len()).collect(),
        reference_rms,
        fraction: drop,
        smoothing: 1.0 - (-(read_samples as f64) / grid.fs_hz / memory_s).exp(),
        read_samples,
        log: None,
    });
    Box::new(
        SimConfig::new()
            .sample_rate_hz(grid.fs_hz)
            .plant(PlantModel::Modal(p))
            .noise_level(case.noise_rms)
            .shared_clock(true)
            .seed(case.seed)
            .build(),
    )
}

/// Two simulators on the same drive. Its inputs are the first's until the first drive
/// passes a voltage or the switch is set, and the second's from then on: a structure
/// that changes at once and for good.
pub struct Changing {
    before: Box<dyn Backend>,
    after: Box<dyn Backend>,
    peak_v: f32,
    outputs: usize,
    inputs: usize,
    /// The largest reading of each input so far, then the largest drive.
    pub peaks: Arc<Mutex<Vec<f32>>>,
    /// The largest drive of the latest block, and of the play so far.
    latest: (f32, f32),
    /// The two of them at each stop of the station.
    pub stops: Arc<Mutex<Vec<(f32, f32)>>>,
    /// Whether the station is playing.
    pub running: Arc<AtomicBool>,
    /// Set when the change is made. A runner may set it to make the change whatever the
    /// drive.
    pub switch: Arc<AtomicBool>,
}

impl Changing {
    pub fn new(before: Box<dyn Backend>, after: Box<dyn Backend>, peak_v: f64) -> Self {
        Changing {
            before,
            after,
            peak_v: peak_v as f32,
            outputs: 1,
            inputs: 1,
            peaks: Arc::default(),
            latest: (0.0, 0.0),
            stops: Arc::default(),
            running: Arc::default(),
            switch: Arc::default(),
        }
    }
}

impl Backend for Changing {
    fn caps(&self) -> Caps {
        self.before.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.after.open()?;
        self.before.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.after.close()?;
        self.before.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        let drives = |c: &&Channel| c.enabled && c.role == ChannelRole::Drive;
        self.outputs = table.channels.iter().filter(drives).count().max(1);
        let enabled = table.channels.iter().filter(|c| c.enabled).count();
        self.inputs = (enabled - self.outputs).max(1);
        *self.peaks.lock().unwrap() = vec![0.0; self.inputs + 1];
        self.after.configure(table, acq)?;
        self.before.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.after.arm()?;
        self.before.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.running.store(true, Ordering::Relaxed);
        self.after.start()?;
        self.before.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.running.store(false, Ordering::Relaxed);
        let ended = std::mem::take(&mut self.latest);
        self.stops.lock().unwrap().push(ended);
        self.after.stop()?;
        self.before.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let mut other = vec![0.0; out.len()];
        let read = self.before.read_input(out)?;
        let second = self.after.read_input(&mut other)?;
        assert_eq!(
            format!("{read:?}"),
            format!("{second:?}"),
            "the two ran apart"
        );
        if self.switch.load(Ordering::Relaxed) {
            out.copy_from_slice(&other);
        }
        let mut peaks = self.peaks.lock().unwrap();
        let heard = match read {
            InputRead::Frames(n) => n * self.inputs,
            _ => 0,
        };
        for (i, v) in out.iter().take(heard).enumerate() {
            let most = &mut peaks[i % self.inputs];
            *most = most.max(v.abs());
        }
        drop(peaks);
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let first = drive.iter().step_by(self.outputs);
        if first.into_iter().any(|v| v.abs() > self.peak_v) {
            self.switch.store(true, Ordering::Relaxed);
        }
        let block = drive.iter().fold(0.0f32, |m, v| m.max(v.abs()));
        self.latest = (block, self.latest.1.max(block));
        if let Some(most) = self.peaks.lock().unwrap().last_mut() {
            *most = drive.iter().fold(*most, |m, v| m.max(v.abs()));
        }
        self.after.write_drive(drive)?;
        self.before.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.before.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.before.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.before.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.after.emergency_stop()?;
        self.before.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.before.take_stop_drive()
    }
}

/// A station a host aborts in the middle of a frame: once `ask` is set it plays `after`
/// more samples, stops the drives by its own emergency stop, and refuses everything.
pub struct Aborting {
    pub inner: Box<dyn Backend>,
    pub ask: Arc<AtomicBool>,
    pub after: usize,
    /// The largest drive written after the stop.
    pub driven_after: Arc<Mutex<f32>>,
    pub stopped: Arc<AtomicBool>,
    /// Asked for a controlled stop on this ramp instead, when there is one.
    pub ramp: Arc<Mutex<Option<Arc<DriveRamp>>>>,
}

impl Aborting {
    fn refused<T>(&self) -> Option<Result<T, HalError>> {
        let stopped = self.stopped.load(Ordering::SeqCst);
        stopped.then(|| Err(HalError::Io("the host aborted the run".into())))
    }
}

impl Backend for Aborting {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.refused().unwrap_or_else(|| self.inner.arm())
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.refused().unwrap_or_else(|| self.inner.start())
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        if let Some(refused) = self.refused() {
            return refused;
        }
        if self.ask.load(Ordering::SeqCst) && self.after == 0 {
            if let Some(ramp) = self.ramp.lock().unwrap().as_ref() {
                ramp.request_stop();
                return self.inner.read_input(out);
            }
            self.stopped.store(true, Ordering::SeqCst);
            self.inner.emergency_stop()?;
            return self.refused().expect("just stopped");
        }
        let read = self.inner.read_input(out)?;
        if let (true, InputRead::Frames(n)) = (self.ask.load(Ordering::SeqCst), &read) {
            self.after = self.after.saturating_sub(*n);
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        if let Some(refused) = self.refused() {
            let mut most = self.driven_after.lock().unwrap();
            *most = drive.iter().fold(*most, |m, v| m.max(v.abs()));
            return refused;
        }
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        self.inner.input_overloads()
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
}

/// A station whose first input reads over its range while `now` is set.
pub struct Overloading {
    pub inner: Box<dyn Backend>,
    pub now: Arc<AtomicBool>,
}

impl Backend for Overloading {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.inner.stop()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn input_overloads(&mut self) -> Vec<bool> {
        let mut o = self.inner.input_overloads();
        o.resize(o.len().max(1), false);
        o[0] |= self.now.load(Ordering::SeqCst);
        o
    }
    fn poll_status(&mut self) -> BackendStatus {
        self.inner.poll_status()
    }
    fn emergency_stop(&mut self) -> Result<(), HalError> {
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
}
