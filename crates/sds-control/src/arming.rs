//! Says what a station waits on while it arms on sensors.
//!
//! The wait is long (a sensor check, then up to 45 s of IEPE settle) and nothing drives
//! during it, so a screen that says only "set up" reads as a start that was lost.
//! [`crate::station::build`] puts [`announced`] round the station of every test type;
//! while an arm waits, the service sends `station.arming` once a second with the step
//! and the time so far, and once more when the arm is over. An arm that is done at once
//! (no sensors, or sensors already settled) sends nothing.

use crate::station::NiScanner;
use hertzforge_channel_table::{ChannelTable, Interface};
use hertzforge_hal::arming::{watched, ArmStep};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, DiscoveredDevice, HalError,
    InputRead, Teds,
};
use hertzforge_station::{LanxiAnswer, StationBackend, StationBuildError};
use serde_json::{json, Value};
use std::sync::mpsc::{channel, RecvTimeoutError, Sender};
use std::sync::{Arc, Mutex};
use std::thread::JoinHandle;
use std::time::{Duration, Instant};
use tokio::sync::mpsc::UnboundedSender;

/// How long an arm runs before it is worth a word.
const QUIET: Duration = Duration::from_millis(500);
/// How often the time so far is sent.
const EVERY: Duration = Duration::from_secs(1);

/// Where the service hears of an arm that waits.
#[derive(Clone)]
pub struct ArmingWatch {
    to: UnboundedSender<Value>,
    quiet: Duration,
    every: Duration,
}

impl ArmingWatch {
    pub fn new(to: UnboundedSender<Value>) -> Self {
        ArmingWatch {
            to,
            quiet: QUIET,
            every: EVERY,
        }
    }

    fn send(&self, active: bool, step: Option<ArmStep>, since: Instant) {
        let step = step.map(|s| match s {
            ArmStep::Checking => "checking",
            ArmStep::Settling => "settling",
        });
        // Nobody left to tell is not the arm's concern.
        let _ = self.to.send(json!({
            "active": active,
            "step": step,
            "elapsed_s": since.elapsed().as_secs_f64(),
        }));
    }
}

/// A scanner whose stations say what they wait on while they arm.
pub struct Watched {
    inner: Arc<dyn NiScanner>,
    watch: ArmingWatch,
}

impl Watched {
    pub fn new(inner: Arc<dyn NiScanner>, watch: ArmingWatch) -> Self {
        Watched { inner, watch }
    }
}

impl NiScanner for Watched {
    fn scan(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        self.inner.scan()
    }
    fn scan_dt9837(&self) -> Result<Vec<DiscoveredDevice>, StationBuildError> {
        self.inner.scan_dt9837()
    }
    fn scan_lanxi(&self, addresses: &[String]) -> Vec<LanxiAnswer> {
        self.inner.scan_lanxi(addresses)
    }
    fn arming_watch(&self) -> Option<ArmingWatch> {
        Some(self.watch.clone())
    }
}

/// `station`, whose arm tells `watch` while it waits on sensors. `first` is the step the
/// arm begins with, where that is known before it says one.
pub fn announced(
    station: StationBackend,
    first: Option<ArmStep>,
    watch: ArmingWatch,
) -> StationBackend {
    StationBackend {
        backend: Box::new(Announced {
            inner: station.backend,
            first,
            watch,
            sensors: false,
        }),
        ..station
    }
}

/// One arm being told: a thread sends the time so far until this is dropped.
struct Telling {
    step: Arc<Mutex<Option<ArmStep>>>,
    over: Option<Sender<()>>,
    thread: Option<JoinHandle<()>>,
}

impl Telling {
    fn start(watch: ArmingWatch, first: Option<ArmStep>) -> Self {
        let step = Arc::new(Mutex::new(first));
        let now = step.clone();
        let (over, ended) = channel::<()>();
        let since = Instant::now();
        let tell = move || {
            let mut wait = watch.quiet;
            let mut said = false;
            while let Err(RecvTimeoutError::Timeout) = ended.recv_timeout(wait) {
                let step = now.lock().map_or(None, |s| *s);
                watch.send(true, step, since);
                said = true;
                wait = watch.every;
            }
            if said {
                watch.send(false, None, since);
            }
        };
        Telling {
            step,
            over: Some(over),
            // An arm that cannot be told of still arms.
            thread: std::thread::Builder::new()
                .name("arming-watch".into())
                .spawn(tell)
                .ok(),
        }
    }
}

impl Drop for Telling {
    fn drop(&mut self) {
        self.over.take();
        if let Some(t) = self.thread.take() {
            let _ = t.join();
        }
    }
}

/// Forwards every [`Backend`] method, the defaulted ones too: a default left out here
/// would win over the station's own answer.
struct Announced {
    inner: Box<dyn Backend>,
    first: Option<ArmStep>,
    watch: ArmingWatch,
    /// The configured table has an input that powers its sensor.
    sensors: bool,
}

impl Backend for Announced {
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.sensors = table
            .channels
            .iter()
            .any(|c| c.enabled && c.interface == Interface::Iepe);
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        if !self.sensors {
            return self.inner.arm();
        }
        let telling = Telling::start(self.watch.clone(), self.first);
        let step = telling.step.clone();
        let inner = &mut self.inner;
        watched(
            move |s| {
                if let Ok(mut now) = step.lock() {
                    *now = Some(s);
                }
            },
            || inner.arm(),
        )
    }

    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.inner.close()
    }
    fn take_warnings(&mut self) -> Vec<String> {
        self.inner.take_warnings()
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
        self.inner.read_input(out)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        self.inner.write_drive(drive)
    }
    fn output_space(&mut self) -> Option<usize> {
        self.inner.output_space()
    }
    fn reserve_frames(&self) -> usize {
        self.inner.reserve_frames()
    }
    fn held_ahead(&self, block: usize) -> usize {
        self.inner.held_ahead(block)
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
    use crate::station::{build, FixedScanner, StationPlan};
    use tokio::sync::mpsc::unbounded_channel;

    /// A station whose arm checks its sensors, then lets them settle, `ms` each, and
    /// then ends as told.
    struct Slow {
        inner: Box<dyn Backend>,
        ms: u64,
        fails: bool,
    }

    impl Backend for Slow {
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
            std::thread::sleep(Duration::from_millis(self.ms));
            hertzforge_hal::arming::tell(ArmStep::Settling);
            std::thread::sleep(Duration::from_millis(self.ms));
            if self.fails {
                return Err(HalError::Config("sensor check failed".into()));
            }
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
        fn poll_status(&mut self) -> BackendStatus {
            self.inner.poll_status()
        }
        fn emergency_stop(&mut self) -> Result<(), HalError> {
            self.inner.emergency_stop()
        }
        fn reserve_frames(&self) -> usize {
            77
        }
        fn output_step_v(&self) -> Option<f64> {
            Some(0.125)
        }
        fn take_warnings(&mut self) -> Vec<String> {
            vec!["said".into()]
        }
    }

    fn sim() -> StationPlan {
        StationPlan::Sim {
            fs_hz: 8192.0,
            plant: None,
            outputs: Some(1),
        }
    }

    fn quick(to: UnboundedSender<Value>) -> ArmingWatch {
        ArmingWatch {
            to,
            quiet: Duration::from_millis(20),
            every: Duration::from_millis(20),
        }
    }

    /// Everything told of one arm of a slow station: `gauges` says whether its input
    /// powers its sensor.
    fn told(
        ms: u64,
        fails: bool,
        gauges: bool,
        quiet_ms: u64,
    ) -> (Result<(), HalError>, Vec<Value>) {
        let mut st = build(&sim(), &FixedScanner(Ok(Vec::new()))).unwrap();
        st.backend = Box::new(Slow {
            inner: st.backend,
            ms,
            fails,
        });
        let (to, mut heard) = unbounded_channel();
        let watch = ArmingWatch {
            quiet: Duration::from_millis(quiet_ms),
            ..quick(to)
        };
        let mut st = announced(st, Some(ArmStep::Checking), watch);
        let mut table = crate::sim::channel_table();
        for c in &mut table.channels {
            c.interface = if gauges {
                Interface::Iepe
            } else {
                Interface::SingleEnded
            };
        }
        st.backend.open().unwrap();
        st.backend
            .configure(&table, &AcquisitionConfig::new(8192.0, 256))
            .unwrap();
        let armed = st.backend.arm();
        let mut said = Vec::new();
        while let Ok(v) = heard.try_recv() {
            said.push(v);
        }
        (armed, said)
    }

    #[test]
    fn an_arm_that_waits_for_its_sensors_says_which_step_it_is_in_and_for_how_long() {
        for fails in [false, true] {
            let (armed, said) = told(200, fails, true, 20);
            assert_eq!(armed.is_err(), fails);
            let (last, waiting) = said.split_last().expect("something was said");
            let steps: Vec<&str> = waiting.iter().filter_map(|v| v["step"].as_str()).collect();
            assert_eq!(steps.first(), Some(&"checking"), "{said:?}");
            assert_eq!(steps.last(), Some(&"settling"), "{said:?}");
            assert!(waiting.iter().all(|v| v["active"] == true), "{said:?}");
            let times: Vec<f64> = said
                .iter()
                .map(|v| v["elapsed_s"].as_f64().unwrap())
                .collect();
            assert!(times.windows(2).all(|w| w[1] >= w[0]), "{times:?}");
            assert!(*times.last().unwrap() >= 0.4, "{times:?}");
            // The wait is over whether the arm took or was refused, and is said once.
            assert_eq!(last["active"], false);
            assert_eq!(last["step"], Value::Null);
        }
    }

    #[test]
    fn an_arm_done_at_once_or_without_sensors_says_nothing() {
        assert!(told(100, false, true, 5000).1.is_empty());
        assert!(told(100, false, false, 20).1.is_empty());
    }

    /// Every test type builds its station in one place, so this is where the watch is
    /// put on, and the station's own answers must come through it.
    #[test]
    fn every_built_station_is_watched_and_answers_as_itself() {
        let (to, mut heard) = unbounded_channel();
        let scanner = Watched::new(Arc::new(FixedScanner(Ok(Vec::new()))), quick(to));
        assert!(build(&sim(), &scanner).is_ok());
        scanner
            .arming_watch()
            .unwrap()
            .send(true, None, Instant::now());
        assert_eq!(heard.try_recv().unwrap()["active"], true);

        let st = build(&sim(), &FixedScanner(Ok(Vec::new()))).unwrap();
        let slow = StationBackend {
            backend: Box::new(Slow {
                inner: st.backend,
                ms: 0,
                fails: false,
            }),
            station: st.station,
            provenance: st.provenance,
        };
        let mut st = announced(slow, None, scanner.arming_watch().unwrap());
        assert_eq!(st.backend.reserve_frames(), 77);
        assert_eq!(st.backend.output_step_v(), Some(0.125));
        assert_eq!(st.backend.take_warnings(), ["said"]);
    }
}
