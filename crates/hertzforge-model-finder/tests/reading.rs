//! How a resonance reads against level: a structure that does not change reads no change, and
//! one that softens or hardens reads its own.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_hal_sim::{
    Discretization, ModalPlant, ModalSoftening, Mode, ModeResponse, PlantModel, SimConfig,
};
use hertzforge_mimo_random::{DriveSpec, LimitSpec, ReferenceSpec};
use hertzforge_model_finder::{FinderConfig, ModelFinder, SeriesReference};
use hertzforge_module_abi::StationClass;
use hertzforge_random::LoopConfig;
use hertzforge_sdm::law::Tolerances;
use hertzforge_sdm::{HermitianStack, C64};
use std::path::{Path, PathBuf};

const SEEDS: u64 = 8;
const FS: f64 = 4096.0;
const NFFT: usize = 2048;
/// Samples between two updates of a mode that moves with level.
const READ: usize = 512;
const MODES_HZ: [f64; 2] = [300.0, 800.0];
const Q: f64 = 10.0;

/// The one-drive structure the simulator plays when it is given none, which is linear.
fn bank(seed: u64) -> SimConfig {
    on(seed)
        .resonances(vec![(200.0, 2.5), (550.0, 2.5)])
        .feedthrough(0.35)
}

fn on(seed: u64) -> SimConfig {
    SimConfig::new()
        .sample_rate_hz(FS)
        .noise_level(2e-4)
        .shared_clock(true)
        .seed(0x5A5A_1234 + 977 * seed)
}

/// Two modes that lose up to `fraction` of their frequency as they respond (gain it, when it
/// is negative), and write the frequency they are at to `log`.
fn moving(seed: u64, fraction: f64, log: &Path) -> SimConfig {
    let mode = |f_hz| Mode {
        f_hz,
        q: Q,
        input_shape: vec![1.0],
        output_shape: vec![1.0, 1.0],
        response: ModeResponse::Bandpass,
    };
    let mut p = ModalPlant::new(2, 1, MODES_HZ.map(mode).to_vec());
    p.discretization = Discretization::fitted(1600.0);
    let displacement = |f: f64| {
        let w = std::f64::consts::TAU * f;
        0.3 * (1e-3 * std::f64::consts::FRAC_PI_2 * f / Q).sqrt() / (w * w)
    };
    p.softening = Some(ModalSoftening {
        modes: vec![0, 1],
        reference_rms: MODES_HZ.map(displacement).to_vec(),
        fraction,
        smoothing: 1.0,
        read_samples: READ,
        log: Some(log.to_path_buf()),
    });
    on(seed).plant(PlantModel::Modal(p))
}

fn finder(sim: SimConfig, seed: u64) -> ModelFinder {
    let row = |(index, role)| {
        let mut c = Channel::new(index);
        c.role = role;
        if role == ChannelRole::Drive {
            c.units = Units::VoltageV;
        } else {
            c.units = Units::AccelG;
            c.range_max = 1e6;
        }
        c
    };
    let mut table = ChannelTable::new();
    table.channels = [
        (1, ChannelRole::Control),
        (2, ChannelRole::Monitor),
        (3, ChannelRole::Drive),
    ]
    .map(row)
    .to_vec();
    let df = FS / NFFT as f64;
    let lines = NFFT / 2 + 1;
    let band = ((160.0 / df).ceil() as usize, (1500.0 / df) as usize + 1);
    let mut sdm = HermitianStack::zeros(lines, 1);
    for line in band.0..band.1 {
        sdm.set(line, 0, 0, C64::new(1e-3, 0.0));
    }
    let spec = ReferenceSpec {
        sdm,
        tolerances: Tolerances::none(lines, 1),
        band,
        df_hz: df,
    };
    let mut drive = DriveSpec::new(3, 5.0);
    drive.pretest_max_vrms = 5.0;
    let series = SeriesReference {
        name: "Qualification".into(),
        spec,
        sha256: None,
    };
    let mut cfg = FinderConfig::new(vec![1], vec![drive], vec![series]);
    cfg.limits = vec![LimitSpec {
        channel_index: 2,
        ceiling_psd: vec![10.0],
        abort_margin_db: 6.0,
    }];
    cfg.burst.stop_ramp_s = 0.1;
    cfg.ladder_db = vec![-12.0, -6.0, 0.0];
    cfg.seed = 0x4D46_0000 ^ (seed * 7919);
    let mut lc = LoopConfig::demo_default();
    (lc.fs_hz, lc.nfft, lc.block_frames) = (FS, NFFT, 256);
    (lc.band_lo_hz, lc.band_hi_hz) = (band.0 as f64 * df, (band.1 - 1) as f64 * df);
    let station = StationClass::HertzforgeSim;
    let mut f = ModelFinder::new(cfg, table, lc, Box::new(sim.build()), station).unwrap();
    f.start().unwrap();
    f
}

/// Each resonance's change from the survey at every level, `(mode, level, Hz, least told, Hz)`.
fn changes(f: &ModelFinder) -> Vec<(u32, usize, f64, f64)> {
    let survey = f.levels()[0].resonances();
    let mut out = Vec::new();
    for (k, l) in f.levels().iter().enumerate().skip(1) {
        for r in l.resonances() {
            let s = survey.iter().find(|s| s.mode == r.mode).unwrap();
            out.push((r.mode, k, r.f_hz - s.f_hz, r.told_from_hz(s)));
        }
    }
    out
}

#[test]
fn a_structure_that_does_not_change_reads_no_change_with_level() {
    for seed in 0..SEEDS {
        let mut f = finder(bank(seed), seed);
        f.run(|| 1.7e9).unwrap();
        let read = changes(&f);
        assert_eq!(read.len(), 3, "seed {seed}: {read:?}");
        for (mode, level, hz, least) in read {
            println!("seed {seed} resonance {mode} level {level}: {hz:+.2} of {least:.2} Hz");
            assert!(
                hz.abs() < least,
                "seed {seed} level {level}: {hz} of {least} Hz"
            );
            // Nor is it hidden by a measurement that can tell nothing: 5% is what the chain
            // of figures from level to level made of it.
            assert!(
                least < 0.05 * 450.0,
                "seed {seed} level {level}: {least} Hz"
            );
        }
    }
}

/// The frequencies the modes really were at in each level, from the log of the simulator, each
/// the mean over the second half of the level.
fn run_and_log(f: &mut ModelFinder, log: &Path) -> Vec<Vec<f64>> {
    let mut at = Vec::new();
    let mut from = 0;
    while !f.idle() {
        f.step(1.7e9).unwrap();
        if f.levels().len() > at.len() {
            let text = std::fs::read_to_string(log).unwrap();
            let rows: Vec<Vec<f64>> = text
                .lines()
                .map(|l| l.split(',').skip(1).map(|v| v.parse().unwrap()).collect())
                .collect();
            // The drives are down again when a level is worked out: only its driven reads.
            let took = (f.levels()[at.len()].time_s * FS / READ as f64) as usize;
            let end = rows.len();
            let level = &rows[from.max(end.saturating_sub(took))..end];
            let level = &level[level.len() / 2..];
            let mean = |m: usize| level.iter().map(|r| r[m]).sum::<f64>() / level.len() as f64;
            at.push((0..MODES_HZ.len()).map(mean).collect());
            from = end;
        }
    }
    at
}

/// A folder of its own for one test, removed when it goes.
struct Folder(PathBuf);

impl Drop for Folder {
    fn drop(&mut self) {
        let _ = std::fs::remove_dir_all(&self.0);
    }
}

fn reads_its_own_change(fraction: f64, tag: &str) {
    let dir = std::env::temp_dir().join(format!("mf-reading-{tag}-{}", std::process::id()));
    std::fs::create_dir_all(&dir).unwrap();
    let dir = Folder(dir);
    for seed in 0..SEEDS {
        let log = dir.0.join(format!("{seed}.csv"));
        let mut f = finder(moving(seed, fraction, &log), seed);
        let truth = run_and_log(&mut f, &log);
        let top = f.levels().len() - 1;
        let read = changes(&f);
        for (m, f0) in MODES_HZ.iter().enumerate() {
            let survey = f.levels()[0].resonances();
            let near = |s: &&hertzforge_model_finder::level::ResonanceReading| {
                (s.f_hz / f0 - 1.0).abs() < 0.05
            };
            let mode = survey.iter().find(near).unwrap().mode;
            let row = read.iter().find(|r| (r.0, r.1) == (mode, top)).unwrap();
            let (hz, least, real) = (row.2, row.3, truth[top][m] - truth[0][m]);
            println!("seed {seed} {f0} Hz: read {hz:+.2}, was {real:+.2}, least {least:.2} Hz");
            assert!(hz.abs() >= least, "seed {seed} {f0} Hz: {hz} of {least} Hz");
            assert!(
                (hz / real - 1.0).abs() < 0.15,
                "seed {seed} {f0} Hz: read {hz} Hz, was {real} Hz"
            );
        }
    }
}

#[test]
fn a_softening_structure_reads_its_fall() {
    reads_its_own_change(0.06, "softening");
}

#[test]
fn a_hardening_structure_reads_its_rise() {
    reads_its_own_change(-0.04, "hardening");
}
