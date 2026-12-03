//! Evidence, not a requirement: the drive of a record played in segments,
//! through the engine. A law file's record is split into half-overlapped
//! segments once one call would carry more than the per-call cap; the law
//! answers each segment on that segment's lines and the core joins the
//! answers by a cross-fade. These runs play such a record on the simulator's
//! 24 x 12 structure (the smallest record that segments there, 65 536 frames
//! in three segments of 32 768) and read, on every play: the drive outside
//! the band (every record line outside it, and DC), the drive's first and
//! last samples, and, on the seed, how far the segmented drive is from the
//! unsplit one in the band. Three ways: the `matrix` law file (split by the
//! engine), the native `matrix` split as its law file is, and the native
//! `matrix` whole. Two references: band-limited noise at the structure's
//! full level, and the same noise with a decaying burst at 14 Hz (4 Hz over
//! the band's lower edge) from mid-record. Two ladders: automatic, and
//! manual with every rung played its eight plays.
//!
//! The law clock here does not move, so no call misses its budget and every
//! play is the law's: a segmented law-file call on this structure takes
//! seconds (see the law files' timing evidence in the laws crate).
//!
//! `cargo test --release -p hertzforge-mimo-twr --test mimo_twr_segmented_drive -- --ignored --nocapture`.

mod common;

use common::*;
use hertzforge_hal_sim::plants::TwrStructure;
use hertzforge_mimo_twr::{
    HoldAnswer, HoldChoice, LadderMode, LawDescriptor, LawFault, LawKind, LawManifest, MimoTwrLaw,
    MimoTwrLawFactory, Phase, PlayRecord, ReferenceSet, RunState, Setup,
};
use hertzforge_mimo_twr_law_math::spectrum::{channels_irfft, channels_rfft};
use hertzforge_mimo_twr_laws::WasmTwrMimoLawFactory;
use hertzforge_sdm::C64;
use hertzforge_shock_common::law_guard::LawClock;
use std::sync::Arc;
use std::time::Duration;

const S: TwrStructure = TwrStructure::Linear24x12;

/// The smallest record of the 24 x 12 a law file plays in segments.
const RECORD: usize = 65_536;

/// The plays a rung allows (the design's default).
const MAX_PLAYS_AT_RUNG: u32 = 8;

/// The most plays a run is taken to.
const PLAYS: usize = 40;

fn section() -> usize {
    RECORD - (2.0 * LEAD_S * S.rate_hz()) as usize
}

/// A native law the engine treats as a law file: split into segments
/// whenever its law-file form would be.
struct AsLawFile(Arc<dyn MimoTwrLawFactory>);

impl MimoTwrLawFactory for AsLawFile {
    fn build(&self, setup: &Setup) -> Result<Box<dyn MimoTwrLaw + Send>, LawFault> {
        let whole = Setup {
            segmenting: None,
            ..setup.clone()
        };
        self.0.build(&whole)
    }
    fn describe(&self) -> LawDescriptor {
        self.0.describe()
    }
    fn manifest(&self) -> LawManifest {
        self.0.manifest()
    }
    fn kind(&self) -> LawKind {
        LawKind::LawFile
    }
}

/// A law clock that never moves: no law call here misses its budget.
struct Unhurried;

impl LawClock for Unhurried {
    fn now_s(&self) -> f64 {
        0.0
    }
}

/// The three ways `matrix` is run here.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Way {
    /// The law file, split by the engine.
    LawFile,
    /// The native law, split by the engine as its law file is.
    NativeSplit,
    /// The native law, the whole record in one call.
    NativeWhole,
}

impl Way {
    fn name(self) -> &'static str {
        match self {
            Way::LawFile => "law file, segmented",
            Way::NativeSplit => "native, segmented",
            Way::NativeWhole => "native, unsplit",
        }
    }

    fn factory(self) -> Arc<dyn MimoTwrLawFactory> {
        match self {
            Way::LawFile => {
                let loaded = law_host()
                    .load_twr_mimo(&law_file("hertzforge_law_twr_mimo_matrix"))
                    .unwrap();
                Arc::new(WasmTwrMimoLawFactory::new(
                    loaded,
                    vec![],
                    Duration::from_secs(60),
                ))
            }
            Way::NativeSplit => Arc::new(AsLawFile(builtin("matrix"))),
            Way::NativeWhole => builtin("matrix"),
        }
    }
}

/// The references.
#[derive(Clone, Copy, Debug, PartialEq)]
enum Refs {
    /// Band-limited random over the band with a decaying burst at 14 Hz.
    Burst,
    /// Band-limited random over the band, faded in and out.
    Noise,
}

impl Refs {
    fn name(self) -> &'static str {
        match self {
            Refs::Burst => "14 Hz burst",
            Refs::Noise => "noise",
        }
    }

    fn set(self) -> ReferenceSet {
        match self {
            Refs::Noise => reference(S, section(), 5),
            Refs::Burst => burst_reference(14.0),
        }
    }
}

/// The noise reference with a burst at `hz` from the middle of the section
/// on every control (its phase turned control to control): a 50 ms rise,
/// then a decay of 0.4 s, peaking at twice the structure's full level.
fn burst_reference(hz: f64) -> ReferenceSet {
    let mut r = reference(S, section(), 5);
    let n = section();
    let fs = S.rate_hz();
    let t0 = n / 2;
    let rise = (0.05 * fs) as usize;
    for (c, col) in r.columns.iter_mut().enumerate() {
        let ph = std::f64::consts::TAU * c as f64 / S.n_controls() as f64;
        for (k, v) in col.samples[t0..].iter_mut().enumerate() {
            let t = k as f64 / fs;
            let on = if k < rise {
                0.5 - 0.5 * (std::f64::consts::PI * k as f64 / rise as f64).cos()
            } else {
                1.0
            };
            *v += 2.0
                * S.full_level_g_rms()
                * on
                * (-t / 0.4).exp()
                * (std::f64::consts::TAU * hz * t + ph).sin();
        }
    }
    r.sha256 = format!("{:064x}", 0xb0u64);
    r
}

/// One play's readings.
#[derive(Clone, Debug)]
struct Reading {
    play: u64,
    rung_db: f64,
    /// The drive's energy outside the band (and at DC), percent of all of it.
    share_pct: f64,
    /// The largest peak of any drive's part outside the band, percent of the
    /// largest drive peak.
    outside_peak_pct: f64,
    /// The largest first or last sample of any drive, percent of the
    /// largest drive peak, and in volts as played.
    ends_pct: f64,
    ends_v: f64,
    /// The largest drive peak as played, volts.
    peak_v: f64,
    /// The play's trip, if any.
    trip: Option<String>,
}

fn peak(x: &[f64]) -> f64 {
    x.iter().fold(0.0f64, |m, v| m.max(v.abs()))
}

fn rms(x: &[f64]) -> f64 {
    (x.iter().map(|v| v * v).sum::<f64>() / x.len().max(1) as f64).sqrt()
}

/// `x` (`channels x n`) split into its part on the band's lines and its part
/// on every other line and DC.
fn by_band(x: &[f64], channels: usize, n: usize, fs: f64, band: (f64, f64)) -> [Vec<f64>; 2] {
    let lines = n / 2 + 1;
    let spec = channels_rfft(x, channels, n).unwrap();
    let mut inside = spec.clone();
    let mut outside = spec;
    for c in 0..channels {
        for k in 0..lines {
            let f = k as f64 * fs / n as f64;
            if k > 0 && f >= band.0 && f <= band.1 {
                outside[c * lines + k] = C64::new(0.0, 0.0);
            } else {
                inside[c * lines + k] = C64::new(0.0, 0.0);
            }
        }
    }
    [
        channels_irfft(&inside, channels, n).unwrap(),
        channels_irfft(&outside, channels, n).unwrap(),
    ]
}

fn read(rec: &PlayRecord, band: (f64, f64)) -> (f64, f64, f64, f64, f64) {
    let (nd, n) = (rec.drive_ids.len(), rec.record_len);
    let [_, out] = by_band(&rec.drives, nd, n, rec.fs_hz, band);
    let all: f64 = rec.drives.iter().map(|v| v * v).sum();
    let share = 100.0 * out.iter().map(|v| v * v).sum::<f64>() / all;
    let top = peak(&rec.drives);
    let ends = rec
        .drives
        .chunks(n)
        .fold(0.0f64, |m, d| m.max(d[0].abs()).max(d[n - 1].abs()));
    (
        share,
        100.0 * peak(&out) / top,
        100.0 * ends / top,
        ends,
        top,
    )
}

/// The run of `way` on `refs` on the ladder `mode`, at most [`PLAYS`] plays:
/// each play's reading, the seed's drives as played and how the run ended.
fn run(way: Way, refs: Refs, mode: LadderMode) -> (Vec<Reading>, Vec<f64>, String, Setup) {
    let r = refs.set();
    let mut cfg = config(S, &r, "matrix");
    cfg.ladder.mode = mode;
    let mut e = armed(S, cfg, r, way.factory()).with_clock(Arc::new(Unhurried));
    let p = e.identify().unwrap().clone();
    if p.held {
        let answers: Vec<HoldAnswer> = p
            .controls
            .iter()
            .filter(|c| c.held)
            .map(|c| HoldAnswer {
                channel: c.channel.clone(),
                choice: HoldChoice::WidenTolerance {
                    gate_pct: c.out_of_reach_pct() + 0.5,
                },
            })
            .collect();
        e.resolve_hold(&answers).unwrap();
    }
    let mut out = Vec::new();
    let mut seed = Vec::new();
    let mut ended = String::new();
    while e.state().0 != RunState::Finished && out.len() < PLAYS {
        // On the manual ladder every rung is played its eight plays before
        // the next is taken.
        let rung_full = e
            .reports()
            .last()
            .is_none_or(|r| r.plays_at_rung >= MAX_PLAYS_AT_RUNG);
        match e.state().1 {
            Phase::Holding if mode == LadderMode::Auto || rung_full => {
                if let Err(err) = e.advance() {
                    ended = format!("advance refused: {err}");
                    break;
                }
                continue;
            }
            _ => {
                if let Err(err) = e.play() {
                    if e.state().0 != RunState::Finished {
                        ended = format!("play refused: {err}");
                        break;
                    }
                }
            }
        }
        let setup = e.setup().unwrap().clone();
        let band = (setup.band_lo_hz, setup.band_hi_hz);
        let records = e.take_play_records();
        for rep in e.reports().iter().skip(out.len()) {
            let rec = records.iter().find(|r| r.play_index == rep.play_index);
            let (share_pct, outside_peak_pct, ends_pct, ends_v, peak_v) = rec
                .map_or((f64::NAN, f64::NAN, f64::NAN, f64::NAN, f64::NAN), |rec| {
                    read(rec, band)
                });
            if rep.play_index == 1 {
                seed = rec.map(|r| r.drives.clone()).unwrap_or_default();
            }
            out.push(Reading {
                play: rep.play_index,
                rung_db: rep.rung_db,
                share_pct,
                outside_peak_pct,
                ends_pct,
                ends_v,
                peak_v,
                trip: rep.trip.as_ref().map(|t| t.kind.as_str().to_string()),
            });
        }
    }
    if ended.is_empty() {
        ended = match e.end() {
            Some(end) => format!("{:?} {}: {}", end.outcome, end.reason, end.detail),
            None => format!("stopped after {} plays", out.len()),
        };
    }
    let setup = e.setup().unwrap().clone();
    (out, seed, ended, setup)
}

/// The segmented seed against the unsplit seed in the band: the rms and the
/// worst sample of the difference, percent of the unsplit seed's rms.
fn seam(seg: &[f64], whole: &[f64], setup: &Setup) -> (f64, f64) {
    let (nd, n) = (setup.drives, setup.record_len);
    let band = (setup.band_lo_hz, setup.band_hi_hz);
    let d: Vec<f64> = seg.iter().zip(whole).map(|(a, b)| a - b).collect();
    let [inside, _] = by_band(&d, nd, n, setup.fs_hz, band);
    let r = rms(whole);
    (100.0 * rms(&inside) / r, 100.0 * peak(&inside) / r)
}

fn summary(way: Way, refs: Refs, mode: LadderMode, readings: &[Reading], ended: &str) {
    for r in readings {
        eprintln!(
            "SEGMENTED | {} | {} | {mode:?} | {} | {} dB | share {:.3e} % | outside peak {:.3e} % \
             | ends {:.3e} % ({:.3e} V of {:.3e} V) | {} |",
            way.name(),
            refs.name(),
            r.play,
            r.rung_db,
            r.share_pct,
            r.outside_peak_pct,
            r.ends_pct,
            r.ends_v,
            r.peak_v,
            r.trip.as_deref().unwrap_or("-")
        );
    }
    let max = |f: fn(&Reading) -> f64| readings.iter().map(f).fold(f64::NAN, f64::max);
    let (first, last) = (readings.first(), readings.last());
    eprintln!(
        "SEGMENTED ROW | {} | {} | {mode:?} | {} plays | share {:.2e} / {:.2e} / {:.2e} % | \
         outside peak {:.2e} / {:.2e} / {:.2e} % | ends {:.2} / {:.2} % | {ended} |",
        refs.name(),
        way.name(),
        readings.len(),
        first.map_or(f64::NAN, |r| r.share_pct),
        last.map_or(f64::NAN, |r| r.share_pct),
        max(|r| r.share_pct),
        first.map_or(f64::NAN, |r| r.outside_peak_pct),
        last.map_or(f64::NAN, |r| r.outside_peak_pct),
        max(|r| r.outside_peak_pct),
        first.map_or(f64::NAN, |r| r.ends_pct),
        max(|r| r.ends_pct),
    );
}

#[test]
#[ignore = "evidence, minutes long"]
fn mimo_twr_segmented_drive_evidence() {
    for refs in [Refs::Burst, Refs::Noise] {
        for mode in [LadderMode::Auto, LadderMode::Manual] {
            let mut unsplit_seed = None;
            for way in [Way::NativeWhole, Way::LawFile, Way::NativeSplit] {
                let (readings, seed, ended, setup) = run(way, refs, mode);
                eprintln!(
                    "SEGMENTED SETUP {}: record {}, segmenting {:?}, band {:?}",
                    way.name(),
                    setup.record_len,
                    setup.segmenting,
                    (setup.band_lo_hz, setup.band_hi_hz)
                );
                summary(way, refs, mode, &readings, &ended);
                match &unsplit_seed {
                    None => unsplit_seed = Some(seed),
                    Some(whole) => {
                        let (r, w) = seam(&seed, whole, &setup);
                        eprintln!(
                            "SEGMENTED SEAM | {} | {} | {mode:?} | seed in band: rms {r:.3e} %, \
                             worst sample {w:.3e} % of the unsplit seed's rms |",
                            refs.name(),
                            way.name()
                        );
                    }
                }
            }
        }
    }
}
