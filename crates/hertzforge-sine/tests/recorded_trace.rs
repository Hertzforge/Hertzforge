//! The recorded trace of the built-in control: what the control-law seam must
//! not move.
//!
//! On six closed-loop runs on the simulator it records every control tick's
//! drive decision through the run's tick observer: the drive committed, the
//! amplitude servo's step and its own level and fault latch, what the tick
//! measured, its frequency and level, and whether the limit channels held the
//! drive. The six: (a) a fast sweep through a Q 50 resonance, (b) the slow
//! accuracy bar (1 oct/min through Q 50), (c) a dwell at a resonance, (d) a
//! -12/-6/0 dB ladder moved by hand with a live blend-weight change, (e) a
//! limit channel that holds the drive down at a dwell on a resonance, (f) a
//! resonance search and phase-tracked dwell.
//!
//! Per run the trace holds a hash of every tick's bits (FNV-1a over the f64
//! bits), the tick count, every 512th tick in full, and how the run ended.
//! Object keys are written sorted, so the file reads the same whether
//! `serde_json` keeps insertion order (the workspace build) or not (the
//! package alone).
//!
//! On the platform it was recorded on (macOS on aarch64) the trace must match
//! byte for byte. Elsewhere a last bit may round differently in the maths
//! library and a closed loop carries it on, so the sampled ticks are held to
//! relative 1e-6 and the hashes are not compared. The servo's step is a
//! difference that passes through zero, so it is held to 1e-6 dB instead.
//!
//! Re-record (only when a change to the run is intended and said so):
//! `HERTZFORGE_RECORD_SINE_TRACE=1 cargo test -p hertzforge-sine --test recorded_trace`.
//!
//! Falsified once (session log 2026-11-08, Sine core): the servo's
//! proportional gain 0.3 changed to 0.31 in the service's servo build breaks
//! every run's hash.
//!
//! Re-recorded once for the build, not the run (session log 2026-11-08, Sine
//! integration): this crate is optimized in the workspace's dev profile, and
//! the optimized maths rounds a last bit differently, as the release build
//! always has. Two runs moved, the fast sweep and the slow bar, by at most
//! 5.7e-15 relative on any sampled value; every run's end, trip and tick and
//! notch counts are the same, and the other four runs byte for byte.
//!
//! Re-recorded for the identification's estimator: the plant gain the
//! feedforward starts from is the H1 estimate `|Gxy|/Gxx`, not `sqrt(Gyy/Gxx)`,
//! which response noise reads high. Every run's hash moved; on the sampled ticks
//! the drive and the measured value moved by at most 0.054 dB (the slow bar), and
//! every run's end, trip and tick and notch counts are the same.
//!
//! Re-recorded for an intended change to the run (2026-12-04): the
//! identification burst rises from rest and falls back to it over a quarter
//! second at each end. Every run's end, trip, tick and notch counts are the
//! same; on the sampled ticks the drive moved at most 0.05 % relative and the
//! servo's level at most 0.0044 dB; the first engaged tick's reading moved up
//! to 11 % (the burst's tail no longer rings into it).
//!
//! Re-recorded again the same day for the engage: the engine's device prefill
//! and its primed queue carry the tone after the lead-in instead of 0 V, in
//! the same places, so the loop's delay is unchanged. Every run's end, trip,
//! tick and notch counts are the same; the first engaged tick now reads the
//! tone (its reading moved up to 1.45 times), and the slow bar's servo level
//! is at most 0.16 dB and its drive at most 1.9 % from before on the sampled
//! ticks.
//!
//! Re-recorded a third time that day for the identification burst: noise
//! band-limited to the identification band (an octave of margin, at least a
//! tenth of the rate wide) at its level under the drive ceiling or 0.05 V, the
//! lower, and the feedforward offered only the bins the burst excited. Every
//! run's end, trip, tick and notch counts are the same; on the sampled ticks the
//! drive moved at most 0.24 %, the reading at most 0.39 % and the servo's level
//! at most 0.021 dB.
//!
//! Re-recorded a fourth time that day for the identification's lag: measured by
//! a phase transform over the bins the burst excited, which reads this plant's
//! lag as 0 frames where the window correlation read 1. Every run's end, trip,
//! tick and notch counts are the same; on the sampled ticks the drive and the
//! reading moved at most 0.082 % and the servo's level at most 0.0071 dB.
//!
//! Re-recorded a fifth time, 2026-12-05, when the burst's 0.05 V cap went (Kevin:
//! the level is under the drive ceiling alone). The fixtures' 1e4 V ceiling, which
//! would now put the burst at 1 kV, is a realistic 5 V (abort 10 V; the largest
//! drive any fixture asks is 2.01 V) with identification at -60 dB under it: the
//! same 5 mV burst as before. The drive differs by float rounding only (at most
//! 3e-13 %); every run's end, trip, tick and notch counts are the same.
//!
//! Re-recorded on merging `main`'s H1 identification (above) with this
//! branch's changes, both in the run. Every run's end, trip, tick and notch
//! counts are the same as on either side; on the sampled ticks, from this
//! branch's recording the drive moved at most 0.66 %, the reading at most
//! 0.68 % and the servo's level at most 0.097 dB, and from `main`'s the drive
//! at most 1.9 %, the reading at most 2.3 % and the servo's level at most
//! 0.16 dB.
//!
//! Re-recorded for an intended change to the run: a resonance search is driven
//! at its own level, where it ran at the schedule's. Only the search's run (f)
//! moved: its two sampled ticks are in the search and read -12 dB for 0 dB, at
//! 0.0454 V for 0.181 V. Its end, trip, tick and notch counts are the same, and
//! the other five runs are the same byte for byte.
//!
//! Re-recorded for an intended change to the run: without limit channels, a change
//! the law makes to the drive is spread over the tick that plays it, where it was
//! made in one sample, so it is heard half a tick later. Every run's end, trip, tick
//! and notch counts and every sampled frequency are the same; on the sampled ticks
//! the drive moved at most 0.22 % and the reading at most 0.26 % (the fast sweep),
//! and the servo's level at most 0.019 dB. The notch's run is the same byte for byte.

use hertzforge_channel_table::{Channel, ChannelRole, ChannelTable, Units};
use hertzforge_dsp::tracking::BandwidthMode;
use hertzforge_hal_sim::SimConfig;
use hertzforge_sine::service::config::{
    CaptureConfig, ColaConfig, ControlChannel, ControlSet, LimitProfile, SineMode, SineTestConfig,
};
use hertzforge_sine::service::engine::TickObservation;
use hertzforge_sine::{
    BidirSweepConfig, CompositeMode, CompressionPreset, DwellFor, DwellPlan, FeedforwardConfig,
    LadderConfig, NotchGovernorConfig, ProfileRow, RstdConfig, RstdDwellMode, RunMode, RunState,
    RungFor, SineProfile, SineService, SweepDirection, SweepRate, SweepTarget,
};
use std::collections::BTreeMap;
use std::sync::{Arc, Mutex};

const TRACE_PATH: &str = concat!(
    env!("CARGO_MANIFEST_DIR"),
    "/tests/data/sine_servo_trace.txt"
);

/// The platform the trace was recorded on.
const RECORDING_PLATFORM: bool = cfg!(all(target_os = "macos", target_arch = "aarch64"));

/// Every this-many ticks one is written out in full.
const SAMPLE_EVERY: u64 = 512;

fn flat(lo: f64, hi: f64, g: f64, alarm_db: f64, abort_db: f64) -> SineProfile {
    let mut p = SineProfile::new("flat");
    p.push(ProfileRow::accel(lo, g));
    p.push(ProfileRow::accel(hi, g));
    p.global_alarm_db = (alarm_db, alarm_db);
    p.global_abort_db = (abort_db, abort_db);
    p
}

fn table(limit: bool) -> ChannelTable {
    let mut t = ChannelTable::new();
    let mut c = Channel::new(1);
    c.role = ChannelRole::Control;
    c.units = Units::AccelG;
    t.channels.push(c);
    let mut d = Channel::new(2);
    d.role = ChannelRole::Drive;
    d.units = Units::VoltageV;
    t.channels.push(d);
    if limit {
        let mut l = Channel::new(3);
        l.role = ChannelRole::Monitor;
        l.units = Units::AccelG;
        t.channels.push(l);
    }
    t
}

fn base(band: (f64, f64), rate: SweepRate, profile: SineProfile) -> SineTestConfig {
    SineTestConfig {
        profile,
        mode: SineMode::Sweep(BidirSweepConfig {
            band,
            rate,
            start_hz: band.0,
            initial_direction: SweepDirection::Up,
            target: SweepTarget::Sweeps(1),
        }),
        control: ControlSet {
            channels: vec![ControlChannel {
                index: 1,
                weight: 1.0,
            }],
            mode: CompositeMode::WeightedAvg,
        },
        limit_profiles: Vec::new(),
        blend_w: 1.0,
        compression: CompressionPreset::Fast,
        tracking_bw: BandwidthMode::Proportional {
            pct: 10.0,
            max_hz: 100.0,
        },
        feedforward: FeedforwardConfig::default(),
        notch: NotchGovernorConfig::default(),
        ladder: LadderConfig {
            sysid_level_db: -60.0,
            start_db: 0.0,
            table_db: vec![0.0],
            per_rung: RungFor::Sweeps(1),
            full_for: RungFor::Sweeps(1),
        },
        sysid_level_db: -60.0,
        coherence_floor: 0.5,
        drive_vpk_ceiling: 5.0, // a realistic ceiling: the identification burst is under it (Kevin, 2026-12-05)
        drive_vpk_abort: 10.0,
        fault_debounce_ticks: 0,
        kinematic_monitor: false,
        capture: CaptureConfig::default(),
        cola: ColaConfig::default(),
        shaker: None,
        moving_mass: Default::default(),
        review_hold: false,
        control_tick_frames: 48,
        fs_hz: None,
        metadata: Vec::new(),
        law_guards: None,
        control_tick_s: None,
        schedule: Default::default(),
    }
}

fn sim(f_n: f64, q: f64) -> SimConfig {
    SimConfig::new()
        .sample_rate_hz(16_384.0)
        .resonance(f_n, q)
        .noise_level(1e-4)
        .feedthrough(0.35)
        .shared_clock(true)
        .max_output_channels(2)
        .seed(0x51E5_0001)
}

/// The fixtures, by name. Each is a configuration, a table, a plant and, for
/// the hand-moved ladder, the operator's moves (chunk index, move).
struct Fixture {
    name: &'static str,
    cfg: SineTestConfig,
    table: ChannelTable,
    sim: SimConfig,
    manual: bool,
    moves: Vec<(u64, Move)>,
    max_chunks: u64,
}

#[derive(Clone, Copy)]
enum Move {
    Level(usize),
    W(f64),
    Stop,
}

fn fixtures() -> Vec<Fixture> {
    let mut out = Vec::new();

    // (a) The fast sweep through Q 50.
    let mut a = base(
        (80.0, 500.0),
        SweepRate::LogOctPerMin(6.0),
        flat(80.0, 500.0, 1.0, 2.5, 5.0),
    );
    a.control_tick_frames = 48;
    out.push(Fixture {
        name: "a_fast_sweep_q50",
        cfg: a,
        table: table(false),
        sim: sim(250.0, 50.0),
        manual: false,
        moves: vec![],
        max_chunks: 800,
    });

    // (b) The slow accuracy bar.
    let mut b = base(
        (100.0, 800.0),
        SweepRate::LogOctPerMin(1.0),
        flat(100.0, 800.0, 1.0, 1.5, 3.0),
    );
    b.compression = CompressionPreset::Slow;
    b.control_tick_frames = 32;
    out.push(Fixture {
        name: "b_slow_accuracy_bar",
        cfg: b,
        table: table(false),
        sim: sim(250.0, 50.0),
        manual: false,
        moves: vec![],
        max_chunks: 20_000,
    });

    // (c) A dwell at a Q 20 resonance.
    let mut c = base(
        (60.0, 500.0),
        SweepRate::LogOctPerMin(8.0),
        flat(60.0, 500.0, 1.0, 3.0, 6.0),
    );
    c.mode = SineMode::Dwell(DwellPlan {
        freq_hz: 250.0,
        for_: DwellFor::Seconds(4.0),
    });
    c.blend_w = 0.5;
    c.control_tick_frames = 164;
    out.push(Fixture {
        name: "c_dwell_at_resonance",
        cfg: c,
        table: table(false),
        sim: sim(250.0, 20.0),
        manual: false,
        moves: vec![],
        max_chunks: 40,
    });

    // (d) The ladder by hand: -12 dB, then -6, a blend-weight change, then 0,
    // then stop. A chunk is 0.25 s of station time.
    let mut d = base(
        (60.0, 500.0),
        SweepRate::LogOctPerMin(8.0),
        flat(60.0, 500.0, 1.0, 3.0, 6.0),
    );
    d.mode = SineMode::Dwell(DwellPlan {
        freq_hz: 180.0,
        for_: DwellFor::Seconds(600.0),
    });
    d.blend_w = 0.5;
    d.ladder = LadderConfig {
        sysid_level_db: -20.0,
        start_db: -12.0,
        table_db: vec![-12.0, -6.0, 0.0],
        per_rung: RungFor::Seconds(600.0),
        full_for: RungFor::Seconds(600.0),
    };
    d.control_tick_frames = 164;
    out.push(Fixture {
        name: "d_ladder_by_hand",
        cfg: d,
        table: table(false),
        sim: sim(250.0, 20.0),
        manual: true,
        moves: vec![
            (8, Move::Level(1)),
            (12, Move::W(0.2)),
            (16, Move::Level(2)),
            (24, Move::Stop),
        ],
        max_chunks: 40,
    });

    // (e) A limit channel whose bound sits under the control target at a dwell
    // on the resonance: the notch holds the drive down.
    let mut e = base(
        (60.0, 500.0),
        SweepRate::LogOctPerMin(8.0),
        flat(60.0, 500.0, 1.0, 3.0, 20.0),
    );
    e.mode = SineMode::Dwell(DwellPlan {
        freq_hz: 250.0,
        for_: DwellFor::Seconds(4.0),
    });
    e.blend_w = 0.5;
    e.control_tick_frames = 164;
    e.limit_profiles = vec![LimitProfile {
        channel_index: 3,
        profile: flat(60.0, 500.0, 0.6, 1.0, 2.0),
        shared_name: None,
    }];
    out.push(Fixture {
        name: "e_notch",
        cfg: e,
        table: table(true),
        sim: sim(250.0, 20.0),
        manual: false,
        moves: vec![],
        max_chunks: 40,
    });

    // (f) A resonance search, then the phase-tracked dwell.
    let mut f = base(
        (150.0, 400.0),
        SweepRate::LogOctPerMin(30.0),
        flat(150.0, 400.0, 0.2, 6.0, 12.0),
    );
    f.mode = SineMode::Rstd(RstdConfig {
        band: (150.0, 400.0),
        level_db: -12.0,
        rate: SweepRate::LogOctPerMin(60.0),
        tracking_bw_hz: 25.0,
        settle_k: 5.0,
        dwell_mode: RstdDwellMode::PhaseTracked,
        dwell_for: DwellFor::Seconds(0.2),
    });
    f.control_tick_frames = 32;
    f.coherence_floor = 0.0;
    out.push(Fixture {
        name: "f_rstd_phase_hold",
        cfg: f,
        table: table(false),
        sim: sim(250.0, 20.0),
        manual: false,
        moves: vec![],
        max_chunks: 400,
    });
    out
}

/// FNV-1a over a stream of 64-bit words.
struct Fnv(u64);

impl Fnv {
    fn new() -> Self {
        Fnv(0xcbf2_9ce4_8422_2325)
    }
    fn word(&mut self, w: u64) {
        for b in w.to_le_bytes() {
            self.0 ^= b as u64;
            self.0 = self.0.wrapping_mul(0x0000_0100_0000_01b3);
        }
    }
}

fn bits(v: f64) -> String {
    format!("{:016x}", v.to_bits())
}

/// One line of JSON with its keys sorted.
fn line(fields: BTreeMap<&'static str, String>) -> String {
    let body: Vec<String> = fields.iter().map(|(k, v)| format!("\"{k}\":{v}")).collect();
    format!("{{{}}}", body.join(","))
}

fn quoted(s: &str) -> String {
    serde_json::to_string(s).unwrap()
}

/// The hash, the ticks seen, the sampled ticks and the ticks the notch held.
type Seen = (Fnv, u64, Vec<TickObservation>, u64);

/// Run one fixture and write its part of the trace.
fn run(fx: Fixture) -> Vec<String> {
    let seen: Arc<Mutex<Seen>> = Arc::new(Mutex::new((Fnv::new(), 0, Vec::new(), 0)));
    let sink = seen.clone();
    let seed = fx.sim.seed;
    let mut svc = SineService::new(
        fx.cfg,
        fx.table,
        Box::new(fx.sim.build()),
        hertzforge_module_abi::StationClass::HertzforgeSim,
        seed,
        None,
    )
    .expect("the fixture builds")
    .with_tick_observer(Box::new(move |o: &TickObservation| {
        let mut g = sink.lock().unwrap();
        let (h, n, samples, notched) = &mut *g;
        *notched += o.notch_binding as u64;
        h.word(o.tick);
        for v in [
            o.freq_hz,
            o.level_db,
            o.measured,
            o.drive,
            o.servo_step_db,
            o.servo_level_db,
        ] {
            h.word(v.to_bits());
        }
        h.word(o.servo_faulted as u64 | (o.notch_binding as u64) << 1);
        if *n % SAMPLE_EVERY == 0 {
            samples.push(*o);
        }
        *n += 1;
    }));
    if fx.manual {
        svc.set_run_mode(RunMode::Manual).unwrap();
    }
    svc.assess_feasibility().unwrap();
    svc.arm().unwrap();
    svc.run_sysid(4096).unwrap();
    assert!(
        svc.coherence_gate().unwrap(),
        "{}: the gate passes",
        fx.name
    );
    let mut chunk = 0u64;
    while matches!(svc.state(), RunState::Engaged | RunState::FullLevel) && chunk < fx.max_chunks {
        for (_, m) in fx.moves.iter().filter(|(at, _)| *at == chunk) {
            match *m {
                Move::Level(i) => svc.jump_to_level(i).unwrap(),
                Move::W(w) => svc.set_w(w).unwrap(),
                Move::Stop => svc.request_stop().unwrap(),
            }
        }
        if !svc.run_chunk().unwrap_or(false) {
            break;
        }
        chunk += 1;
    }
    if matches!(svc.state(), RunState::Engaged | RunState::FullLevel) {
        svc.stop().unwrap();
    }

    let g = seen.lock().unwrap();
    let (h, n, samples, notched) = &*g;
    let mut out = Vec::new();
    for o in samples {
        let mut m = BTreeMap::new();
        m.insert("fixture", quoted(fx.name));
        m.insert("tick", o.tick.to_string());
        m.insert("freq_hz", quoted(&bits(o.freq_hz)));
        m.insert("level_db", quoted(&bits(o.level_db)));
        m.insert("measured", quoted(&bits(o.measured)));
        m.insert("drive", quoted(&bits(o.drive)));
        m.insert("servo_step_db", quoted(&bits(o.servo_step_db)));
        m.insert("servo_level_db", quoted(&bits(o.servo_level_db)));
        m.insert("servo_faulted", o.servo_faulted.to_string());
        m.insert("notch", o.notch_binding.to_string());
        out.push(line(m));
    }
    let mut m = BTreeMap::new();
    m.insert("fixture", quoted(fx.name));
    m.insert("end", quoted(&format!("{:?}", svc.state())));
    m.insert(
        "trip",
        quoted(&format!("{:?}", svc.trip().map(|t| t.kind.clone()))),
    );
    m.insert("ticks", n.to_string());
    m.insert("hash", quoted(&format!("{:016x}", h.0)));
    // Whether the fixture that is meant to bind did: part of the record.
    m.insert("notch_ticks", notched.to_string());
    out.push(line(m));
    out
}

fn record() -> String {
    let mut lines = Vec::new();
    for fx in fixtures() {
        lines.extend(run(fx));
    }
    lines.join("\n") + "\n"
}

/// Compare two traces off the recording platform: every line by its keys,
/// numbers held to relative 1e-6 (the servo's step to 1e-6 dB), hashes not compared.
fn close_enough(got: &str, want: &str) -> Result<(), String> {
    let g: Vec<&str> = got.lines().collect();
    let w: Vec<&str> = want.lines().collect();
    if g.len() != w.len() {
        return Err(format!("{} lines, the trace has {}", g.len(), w.len()));
    }
    for (i, (a, b)) in g.iter().zip(&w).enumerate() {
        let a: serde_json::Value = serde_json::from_str(a).unwrap();
        let b: serde_json::Value = serde_json::from_str(b).unwrap();
        for (k, bv) in b.as_object().unwrap() {
            let av = &a[k];
            if k == "hash" {
                continue;
            }
            let same = match (av.as_str(), bv.as_str()) {
                (Some(x), Some(y)) if x.len() == 16 && y.len() == 16 && k != "fixture" => {
                    let fx = f64::from_bits(u64::from_str_radix(x, 16).unwrap());
                    let fy = f64::from_bits(u64::from_str_radix(y, 16).unwrap());
                    let least = if k == "servo_step_db" { 1.0 } else { 1e-12 };
                    (fx - fy).abs() <= 1e-6 * fy.abs().max(least)
                }
                _ => av == bv,
            };
            if !same {
                return Err(format!("line {}: {k} is {av}, the trace has {bv}", i + 1));
            }
        }
    }
    Ok(())
}

#[test]
fn the_builtin_control_matches_its_recorded_trace() {
    let got = record();
    if std::env::var_os("HERTZFORGE_RECORD_SINE_TRACE").is_some() {
        std::fs::create_dir_all(std::path::Path::new(TRACE_PATH).parent().unwrap()).unwrap();
        std::fs::write(TRACE_PATH, &got).unwrap();
        return;
    }
    let want = std::fs::read_to_string(TRACE_PATH).expect("the recorded trace");
    if RECORDING_PLATFORM {
        if got != want {
            let first = got
                .lines()
                .zip(want.lines())
                .position(|(a, b)| a != b)
                .map(|i| i + 1);
            panic!(
                "the run moved from its recorded trace (first differing line {first:?}):\n\
                 got  {:?}\nwant {:?}",
                first.and_then(|i| got.lines().nth(i - 1)),
                first.and_then(|i| want.lines().nth(i - 1))
            );
        }
    } else if let Err(e) = close_enough(&got, &want) {
        panic!("the run moved from its recorded trace: {e}");
    }
}
