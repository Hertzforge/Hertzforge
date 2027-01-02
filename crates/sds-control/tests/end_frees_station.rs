//! A run reads `finished` only once its station is free: the devices let go and the lock
//! file gone, so a start sent on that word finds them. Explorer on the LAN-XI emulator, a
//! module played on this machine that takes the lock as hardware does; the pulse modules
//! and replication on their simulated engines, wrapped so that letting go of the station
//! takes [`LETTING_GO`] and is seen. **No module's output is driven.**

mod support;

use hertzforge_hal::DiscoveredDevice;
use hertzforge_station::lanxi_emulator::{Emulator, EmulatorParams, GeneratorParams};
use hertzforge_station::{lock, LanxiAnswer, StationBuildError};
use sds_control::server::Service;
use sds_control::station::{FixedScanner, NiScanner};
use serde_json::{json, Value};
use std::sync::atomic::{AtomicBool, Ordering};
use std::sync::Arc;
use std::time::{Duration, Instant};
use support::{options, serve, Client};

const LONG: Duration = Duration::from_secs(60);
/// How long a wrapped engine takes to let go of its station.
const LETTING_GO: Duration = Duration::from_millis(300);

/// Set once a wrapped engine has let go of its station.
#[derive(Clone, Default)]
pub struct Free(Arc<AtomicBool>);

impl Free {
    fn let_go(&self) {
        std::thread::sleep(LETTING_GO);
        self.0.store(true, Ordering::SeqCst);
    }
}

mod shock_slow {
    use super::Free;
    use sds_control::protocol::MethodError;
    use sds_control::shock::engine::{
        ArmOutcome, ArmPlan, Fired, Identified, LevelMove, LogLine, Position, Seeded, ShockEngine,
    };
    use sds_control::shock::record::StationFacts;
    use sds_control::shock::sim::SimulatedEngine;
    use sds_control::shock::view::{IdentFigures, LawReading};

    pub struct Slow {
        pub inner: SimulatedEngine,
        pub free: Free,
    }

    impl ShockEngine for Slow {
        fn arm(&mut self, plan: ArmPlan) -> Result<ArmOutcome, MethodError> {
            self.inner.arm(plan)
        }
        fn identify(&mut self) -> Result<Identified, MethodError> {
            self.inner.identify()
        }
        fn seed(&mut self) -> Result<Seeded, MethodError> {
            self.inner.seed()
        }
        fn fire(&mut self) -> Result<Fired, MethodError> {
            self.inner.fire()
        }
        fn law_values(&self) -> Vec<LawReading> {
            self.inner.law_values()
        }
        fn take_log(&mut self) -> Vec<LogLine> {
            self.inner.take_log()
        }
        fn train(&mut self, count: u32, spacing_s: f64) -> Result<Fired, MethodError> {
            self.inner.train(count, spacing_s)
        }
        fn burst(&mut self) -> Result<Fired, MethodError> {
            self.inner.burst()
        }
        fn stop(&mut self) {
            self.inner.stop()
        }
        fn abort(&mut self, reason: &str) {
            self.inner.abort(reason)
        }
        fn position(&self) -> Position {
            self.inner.position()
        }
        fn identification(&self) -> Option<IdentFigures> {
            self.inner.identification()
        }
        fn predicted_vpk_at(&self, level_db: f64) -> Option<f64> {
            self.inner.predicted_vpk_at(level_db)
        }
        fn set_level(&mut self, to: LevelMove) -> Result<f64, MethodError> {
            self.inner.set_level(to)
        }
        fn misses(&self) -> u32 {
            self.inner.misses()
        }
        fn take_station_facts(&mut self) -> Option<StationFacts> {
            self.inner.take_station_facts()
        }
        fn release(&mut self) {
            self.inner.release();
            self.free.let_go();
        }
    }
}

mod srs_slow {
    use super::Free;
    use sds_control::protocol::MethodError;
    use sds_control::shock::record::StationFacts;
    use sds_control::srs::engine::{
        ArmOutcome, ArmPlan, Fired, Identified, LevelMove, LogLine, Position, Seeded, SrsEngine,
    };
    use sds_control::srs::sim::SimulatedEngine;
    use sds_control::srs::view::{IdentFigures, LawReading, Notch};

    pub struct Slow {
        pub inner: SimulatedEngine,
        pub free: Free,
    }

    impl SrsEngine for Slow {
        fn arm(&mut self, plan: ArmPlan) -> Result<ArmOutcome, MethodError> {
            self.inner.arm(plan)
        }
        fn identify(&mut self) -> Result<Identified, MethodError> {
            self.inner.identify()
        }
        fn seed(&mut self) -> Result<Seeded, MethodError> {
            self.inner.seed()
        }
        fn fire(&mut self) -> Result<Fired, MethodError> {
            self.inner.fire()
        }
        fn law_values(&self) -> Vec<LawReading> {
            self.inner.law_values()
        }
        fn take_log(&mut self) -> Vec<LogLine> {
            self.inner.take_log()
        }
        fn notch(&self) -> Option<Notch> {
            self.inner.notch()
        }
        fn stop(&mut self) {
            self.inner.stop()
        }
        fn abort(&mut self, reason: &str) {
            self.inner.abort(reason)
        }
        fn position(&self) -> Position {
            self.inner.position()
        }
        fn identification(&self) -> Option<IdentFigures> {
            self.inner.identification()
        }
        fn predicted_vpk_at(&self, level_db: f64) -> Option<f64> {
            self.inner.predicted_vpk_at(level_db)
        }
        fn set_level(&mut self, to: LevelMove) -> Result<f64, MethodError> {
            self.inner.set_level(to)
        }
        fn misses(&self) -> u32 {
            self.inner.misses()
        }
        fn take_station_facts(&mut self) -> Option<StationFacts> {
            self.inner.take_station_facts()
        }
        fn release(&mut self) {
            self.inner.release();
            self.free.let_go();
        }
    }
}

mod twr_slow {
    use super::Free;
    use sds_control::protocol::MethodError;
    use sds_control::shock::record::StationFacts;
    use sds_control::twr::engine::{
        ArmOutcome, ArmPlan, Identified, LevelMove, Played, Position, Proceeded, TwrEngine,
    };
    use sds_control::twr::sim::SimulatedEngine;
    use sds_control::twr::view::{IdentFigures, MaskFigures, PlayRecords};

    pub struct Slow {
        pub inner: SimulatedEngine,
        pub free: Free,
    }

    impl TwrEngine for Slow {
        fn arm(&mut self, plan: ArmPlan) -> Result<ArmOutcome, MethodError> {
            self.inner.arm(plan)
        }
        fn identify(&mut self) -> Result<Identified, MethodError> {
            self.inner.identify()
        }
        fn proceed(&mut self) -> Result<Proceeded, MethodError> {
            self.inner.proceed()
        }
        fn play(&mut self) -> Result<Played, MethodError> {
            self.inner.play()
        }
        fn begin_playback(&mut self) -> Result<(), MethodError> {
            self.inner.begin_playback()
        }
        fn freeze(&mut self, frozen: bool) {
            self.inner.freeze(frozen)
        }
        fn mask(&self) -> Option<MaskFigures> {
            self.inner.mask()
        }
        fn level_target(&self) -> Option<PlayRecords> {
            self.inner.level_target()
        }
        fn frames_clocked(&self) -> u64 {
            self.inner.frames_clocked()
        }
        fn take_log(&mut self) -> Vec<(&'static str, String)> {
            self.inner.take_log()
        }
        fn stop(&mut self) {
            self.inner.stop()
        }
        fn abort(&mut self, reason: &str) {
            self.inner.abort(reason)
        }
        fn position(&self) -> Position {
            self.inner.position()
        }
        fn identification(&self) -> Option<IdentFigures> {
            self.inner.identification()
        }
        fn predicted_vpk_at(&self, level_db: f64) -> Option<f64> {
            self.inner.predicted_vpk_at(level_db)
        }
        fn set_level(&mut self, to: LevelMove) -> Result<f64, MethodError> {
            self.inner.set_level(to)
        }
        fn misses(&self) -> u32 {
            self.inner.misses()
        }
        fn take_station_facts(&mut self) -> Option<StationFacts> {
            self.inner.take_station_facts()
        }
        fn release(&mut self) {
            self.inner.release();
            self.free.let_go();
        }
    }
}

struct LanxiOnly;

impl NiScanner for LanxiOnly {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        Ok(Vec::new())
    }

    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        hertzforge_station::scan_lanxi(addresses)
    }
}

fn row(index: u32, role: &str, physical: Value) -> Value {
    let drive = role == "drive";
    json!({
        "index": index, "enabled": true, "description": role, "role": role,
        "physical": physical, "interface": "single_ended", "iepe_bias_v": null,
        "units": if drive { "V" } else { "g" },
        "sensitivity_mv_per_eu": if drive { 1000 } else { 100 },
        "range_max": if drive { 4 } else { 100 }, "polarity": "positive",
        "control_group": null,
        "abort": {"accel_g": null, "velocity_ips": null, "displacement_mil": null}
    })
}

async fn set_rows(c: &mut Client, rows: Value) {
    let rev = c.ok("channels.get", json!({})).await["revision"].clone();
    c.ok("channels.set", json!({"revision": rev, "channels": rows}))
        .await;
}

/// Stop the run and wait for it to read `finished` to somebody else: the stop itself is
/// answered only once the run has let go.
async fn stop(c: &mut Client, looker: &mut Client, module: &str) {
    c.send(&format!("{module}.stop"), json!({})).await;
    let state = format!("{module}.state");
    let asked = Instant::now();
    while looker.ok(&state, json!({})).await["state"] != "finished" {
        assert!(asked.elapsed() < LONG, "{module} did not end");
    }
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn explorer_frees_its_station_before_it_reads_finished() {
    let on = Emulator::start(EmulatorParams {
        outputs: 1,
        generator: Some(GeneratorParams::default()),
        ..EmulatorParams::default()
    })
    .unwrap();
    let at = on.addr().to_string();
    let o = options(LanxiOnly, 1.0, LONG, Duration::from_millis(500));
    let file = lock::lock_path(&o.data_root);
    let svc = Service::with_options(o);
    svc.start_background();
    let addr = serve(svc).await;
    let (mut c, mut looker) = (Client::connect(addr).await, Client::connect(addr).await);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    c.ok("station.select", json!({"kind": "lanxi", "devices": [at]}))
        .await;
    let rows = json!([
        row(1, "control", json!({"device": at, "channel": "ai1"})),
        row(2, "drive", json!({"device": at, "channel": "ao1"}))
    ]);
    set_rows(&mut c, rows).await;
    let config = json!({"acquisition": {"fs_hz": 65_536}, "band_hz": [20, 2000],
                        "start_hz": 250, "max_drive_vpk": 0.5});
    c.ok("explorer.configure", json!({ "config": config }))
        .await;
    c.ok("explorer.start", json!({})).await;
    assert!(file.exists(), "the run took no lock");
    stop(&mut c, &mut looker, "explorer").await;
    assert!(!file.exists(), "Explorer read finished with its lock held");
}

/// Arm `module` on its wrapped engine, stop it, and look at the engine the moment the run
/// reads `finished`.
async fn free_when_finished(module: &str, mut config: Value) {
    let free = Free::default();
    let none = FixedScanner(Err(StationBuildError::NiDriverUnavailable(
        "not installed on this test host".into(),
    )));
    let mut o = options(none, 0.0, LONG, Duration::from_secs(5));
    let f = free.clone();
    o.shock_engine = Some(Arc::new(move |ctx| {
        let inner = sds_control::shock::sim::SimulatedEngine::new(ctx.clone());
        let free = f.clone();
        Box::new(shock_slow::Slow { inner, free })
    }));
    let f = free.clone();
    o.srs_engine = Some(Arc::new(move |ctx| {
        let inner = sds_control::srs::sim::SimulatedEngine::new(ctx.clone());
        let free = f.clone();
        Box::new(srs_slow::Slow { inner, free })
    }));
    let f = free.clone();
    o.twr_engine = Some(Arc::new(move |ctx| {
        let inner = sds_control::twr::sim::SimulatedEngine::new(ctx.clone());
        let free = f.clone();
        Box::new(twr_slow::Slow { inner, free })
    }));
    let addr = serve(Service::with_options(o)).await;
    let (mut c, mut looker) = (Client::connect(addr).await, Client::connect(addr).await);
    c.ok("session.claim", json!({"name": "Shell"})).await;
    let rows = json!([row(1, "control", Value::Null), row(2, "drive", Value::Null)]);
    set_rows(&mut c, rows).await;
    if module == "twr" {
        let tone = |t: f64| (-t / 0.02).exp() * (942.5 * t).sin();
        let text: String = (0..12_800)
            .map(|i| format!("{}\n", tone(f64::from(i) / 12_800.0)))
            .collect();
        let asked = json!({"text": text, "fs_hz": 12_800, "name": "field"});
        let r = c.ok("twr.reference.import", asked).await;
        config["reference"] = json!({"sha256": r["reference"]["sha256"]});
    }
    c.ok(&format!("{module}.configure"), json!({ "config": config }))
        .await;
    c.ok(&format!("{module}.arm"), json!({})).await;
    stop(&mut c, &mut looker, module).await;
    assert!(
        free.0.load(Ordering::SeqCst),
        "{module} read finished before it let go of its station"
    );
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn classical_shock_frees_its_station_before_it_reads_finished() {
    let config = json!({"title": "Shock",
        "pulse": {"shape": "half_sine", "amplitude_g": 20, "duration_ms": 11},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "manual", "levels_db": [-6, 0], "pulses": [1, 1]},
        "identification": {"duration_s": 0.5, "nfft": 2048, "review": false},
        "limits": {"drive_vpk_ceiling": 0.5, "drive_vpk_abort": 0.8}});
    free_when_finished("shock", config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn srs_shock_frees_its_station_before_it_reads_finished() {
    let config = json!({"title": "SRS", "target": {"kind": "flat", "accel_g": 50},
        "bands": {"f_lo_hz": 100, "f_hi_hz": 2000},
        "acquisition": {"fs_hz": 20480},
        "schedule": {"mode": "manual", "levels_db": [-6, 0], "pulses": [1, 1]},
        "identification": {"nfft": 1024, "review": false},
        "limits": {"drive_vpk_ceiling": 5, "drive_vpk_abort": 8}});
    free_when_finished("srs", config).await;
}

#[tokio::test(flavor = "multi_thread", worker_threads = 4)]
async fn twr_frees_its_station_before_it_reads_finished() {
    let config = json!({"title": "TWR",
        "identification": {"drive_vrms": 0.1, "duration_s": 2, "nfft": 4096},
        "schedule": {"mode": "auto", "levels_db": [-6, 0]},
        "run": {"schedule": "loop", "count": 1}, "limits": {"drive_vpk_ceiling": 3}});
    free_when_finished("twr", config).await;
}
