//! Test only: an input of a run on the simulator that goes quiet when the test says, as a
//! gauge that came off does, or loud, as one does on an article that changed. It changes what
//! is read and never what is driven. It is in debug builds only, and [`station`] gives any
//! station but the simulator back as it is.
//!
//! A browser script, which is not in the service's process, names a file in [`FAULT_FILE`]
//! and writes `{"input": 1, "gain": 0.1}` there while the input is to read so.

#[cfg(not(debug_assertions))]
compile_error!("a release build has no fault hook");

use hertzforge_channel_table::ChannelTable;
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_module_abi::StationClass;
use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicUsize, Ordering};
use std::sync::{Arc, Mutex};

struct Quiet {
    title: String,
    input: usize,
    gain: f32,
    on: Arc<AtomicBool>,
    /// Sample frames still to be driven before the change, whatever the flag.
    wait: usize,
    /// The largest drive written before the change.
    largest: f32,
    driven: Arc<AtomicUsize>,
}

/// The environment variable that names the file of a fault given from outside.
pub const FAULT_FILE: &str = "HERTZFORGE_SIM_FAULT_FILE";

/// The input and its gain, as `path` has them now. None while there is no such file.
fn given(path: &PathBuf) -> Option<(usize, f32)> {
    let said: serde_json::Value = serde_json::from_slice(&std::fs::read(path).ok()?).ok()?;
    Some((
        said["input"].as_u64()? as usize,
        said["gain"].as_f64()? as f32,
    ))
}

static QUIET: Mutex<Vec<Quiet>> = Mutex::new(Vec::new());

/// The next run titled `title` reads its input `input`, counted from zero, at `gain` of what
/// it gives while the flag returned is raised.
pub fn quiet_input(title: &str, input: usize, gain: f32) -> Arc<AtomicBool> {
    input_from(title, input, gain, 0).0
}

/// [`quiet_input`], raised, from the time the run has driven `wait` sample frames on.
/// Answers the sample frames written since then whose drive is over a twentieth of the
/// largest before.
pub fn input_after(title: &str, input: usize, gain: f32, wait: usize) -> Arc<AtomicUsize> {
    let (on, driven) = input_from(title, input, gain, wait);
    on.store(true, Ordering::SeqCst);
    driven
}

/// Its switch, and the count of what was driven after it: this one's own, though tests that
/// run beside each other ask at the same moment.
fn input_from(
    title: &str,
    input: usize,
    gain: f32,
    wait: usize,
) -> (Arc<AtomicBool>, Arc<AtomicUsize>) {
    let on = Arc::new(AtomicBool::new(false));
    let driven = Arc::new(AtomicUsize::new(0));
    let quiet = Quiet {
        title: title.to_owned(),
        input,
        gain,
        on: on.clone(),
        wait,
        largest: 0.0,
        driven: driven.clone(),
    };
    QUIET.lock().unwrap_or_else(|p| p.into_inner()).push(quiet);
    (on, driven)
}

/// The simulator, with the input asked for by the run titled `title`. Any other station is
/// given back untouched, whatever was asked.
pub(super) fn station(
    title: &str,
    class: StationClass,
    inner: Box<dyn Backend>,
) -> Box<dyn Backend> {
    if class != StationClass::HertzforgeSim {
        return inner;
    }
    let file = std::env::var_os(FAULT_FILE).map(PathBuf::from);
    if file.is_some() {
        return Box::new(QuietInput {
            inner,
            quiet: None,
            file,
            inputs: 1,
            outputs: 1,
        });
    }
    let mut asked = QUIET.lock().unwrap_or_else(|p| p.into_inner());
    match asked.iter().position(|q| q.title == title) {
        Some(i) => Box::new(QuietInput {
            inner,
            quiet: Some(asked.remove(i)),
            file: None,
            inputs: 1,
            outputs: 1,
        }),
        None => inner,
    }
}

struct QuietInput {
    inner: Box<dyn Backend>,
    quiet: Option<Quiet>,
    file: Option<PathBuf>,
    inputs: usize,
    outputs: usize,
}

impl QuietInput {
    fn now(&self) -> Option<(usize, f32)> {
        match (&self.quiet, &self.file) {
            (Some(q), _) => {
                let raised = q.wait == 0 && q.on.load(Ordering::SeqCst);
                raised.then_some((q.input, q.gain))
            }
            (None, Some(path)) => given(path).filter(|(input, _)| *input < self.inputs),
            _ => None,
        }
    }
}

impl Backend for QuietInput {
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
    fn configure(
        &mut self,
        table: &ChannelTable,
        acq: &AcquisitionConfig,
    ) -> Result<ConfiguredActual, HalError> {
        self.inputs = crate::random::record::input_rows(table).len().max(1);
        self.outputs = crate::random::record::drive_rows(table).len().max(1);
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
        let read = self.inner.read_input(out)?;
        if let (InputRead::Frames(n), Some((input, gain))) = (&read, self.now()) {
            for frame in out[..n * self.inputs].chunks_mut(self.inputs) {
                frame[input] *= gain;
            }
        }
        Ok(read)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let written = self.inner.write_drive(drive)?;
        let Some(q) = &mut self.quiet else {
            return Ok(written);
        };
        let frames = drive.chunks(self.outputs).take(written);
        for size in frames.map(|f| f.iter().fold(0f32, |a, x| a.max(x.abs()))) {
            if q.wait > 0 {
                q.largest = q.largest.max(size);
                q.wait -= usize::from(size > 0.0);
            } else if size > 0.05 * q.largest {
                q.driven.fetch_add(1, Ordering::SeqCst);
            }
        }
        Ok(written)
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
    fn output_step_v(&self) -> Option<f64> {
        self.inner.output_step_v()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_fault_file_is_read_as_it_stands_and_only_when_whole() {
        let path = std::env::temp_dir().join(format!("sds-fault-{}.json", std::process::id()));
        assert_eq!(given(&path), None);
        std::fs::write(&path, r#"{"input": 1, "gain": 0.5}"#).unwrap();
        assert_eq!(given(&path), Some((1, 0.5)));
        std::fs::write(&path, r#"{"input": 1"#).unwrap();
        assert_eq!(given(&path), None);
        std::fs::remove_file(&path).unwrap();
    }

    /// An input that reads one, and takes no drive.
    struct Ones;

    impl Backend for Ones {
        fn caps(&self) -> Caps {
            unimplemented!()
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
            unimplemented!()
        }
        fn arm(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn start(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn stop(&mut self) -> Result<(), HalError> {
            Ok(())
        }
        fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
            out.fill(1.0);
            Ok(InputRead::Frames(out.len()))
        }
        fn write_drive(&mut self, _: &[f32]) -> Result<usize, HalError> {
            Ok(0)
        }
        fn poll_status(&mut self) -> BackendStatus {
            unimplemented!()
        }
        fn emergency_stop(&mut self) -> Result<(), HalError> {
            Ok(())
        }
    }

    /// The hook takes hold of the simulator and of no other station, asked for or not.
    #[test]
    fn a_fault_is_given_to_the_simulator_and_to_no_other_station() {
        for class in [
            StationClass::NiReal,
            StationClass::NiSimulated,
            StationClass::Dt9837Real,
            StationClass::Dt9837Emulated,
            StationClass::LanxiReal,
            StationClass::LanxiEmulated,
            StationClass::HertzforgeSim,
        ] {
            let title = format!("a fault asked for on {class:?}");
            quiet_input(&title, 0, 0.5).store(true, Ordering::SeqCst);
            let mut built = station(&title, class, Box::new(Ones));
            let mut read = [0.0; 4];
            built.read_input(&mut read).unwrap();
            let expected = if class == StationClass::HertzforgeSim {
                0.5
            } else {
                1.0
            };
            assert_eq!(read, [expected; 4], "{class:?}");
        }
    }

    /// Everything that names the hook is out of a build without debug assertions, and no
    /// profile of a release puts those back. The compiler refuses this file in such a build.
    #[test]
    fn a_release_build_has_no_fault_hook() {
        let guard = "#[cfg(debug_assertions)]";
        let named = |text: &str, name: &str| {
            let lines: Vec<&str> = text.lines().map(str::trim).collect();
            let at: Vec<usize> = (0..lines.len())
                .filter(|&i| lines[i].contains(name))
                .collect();
            assert_eq!(at.len(), 1, "{name} is named in {at:?}");
            let from = at[0].saturating_sub(4);
            assert!(lines[from..at[0]].contains(&guard), "{name} has no guard");
        };
        named(include_str!("mod.rs"), "mod fault_injection");
        named(include_str!("run.rs"), "fault_injection::");
        assert!(include_str!("fault_injection.rs").contains("compile_error!"));
        let profiles = include_str!("../../../../Cargo.toml");
        let release = profiles.split("[profile.release").nth(1).unwrap_or("");
        let release = release.split("\n[").next().unwrap_or("");
        assert!(!release.contains("debug-assertions"), "{release}");
        assert!(!profiles.contains("debug-assertions = true"));
    }
}
