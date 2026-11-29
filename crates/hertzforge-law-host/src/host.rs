//! [`LawHost`] loads law files; [`LoadedLaw`] is one compiled law;
//! [`LawInstance`] is one law built for a run.

use crate::bindings::{RandomSingle, RandomSinglePre};
use crate::convert;
use crate::error::LawError;
use crate::mimo::LoadedMimoLaw;
use crate::mimo_bindings::RandomMimoPre;
use crate::sandbox::{self, HostState, Sandbox};
use crate::shock_classical::{LoadedClassicalLaw, ShockClassicalPre};
use crate::shock_mimo::{LoadedShockMimoLaw, ShockMimoPre};
use crate::shock_srs::{LoadedSrsLaw, ShockSrsPre};
use crate::sine::{LoadedSineLaw, SineSinglePre};
use crate::sine_mimo::{LoadedSineMimoLaw, SineMimoPre};
use crate::ticker::Ticker;
use crate::twr::{LoadedTwrLaw, TwrSinglePre};
use crate::twr_mimo_bindings::TwrMimoPre;
use crate::types::{
    DiagnosticSpec, GuestOutput, LawIdentity, LoopInputs, LoopOutputs, Manifest, Param, Setup,
};
use crate::validate;
use sha2::{Digest, Sha256};
use std::sync::Arc;
use std::time::Duration;
use wasmtime::component::{Component, InstancePre, Linker, ResourceAny};
use wasmtime::{Config, Engine};

/// How a [`LawHost`] contains the laws it runs.
#[derive(Debug, Clone, PartialEq)]
pub struct HostConfig {
    /// Cap on a law's total linear memory, bytes. Default 256 MiB.
    pub memory_limit_bytes: usize,
    /// How often the deadline is checked while a call runs. A call is
    /// stopped within about one tick of its budget. Default 1 ms.
    pub epoch_tick: Duration,
    /// Budget for instantiating a law and reading its manifest at load.
    /// Default 1 s.
    pub describe_budget: Duration,
    /// How much of each of stdout and stderr is kept (the last bytes).
    /// Default 16 KiB.
    pub capture_bytes: usize,
}

impl Default for HostConfig {
    fn default() -> Self {
        HostConfig {
            memory_limit_bytes: 256 * 1024 * 1024,
            epoch_tick: Duration::from_millis(1),
            describe_budget: Duration::from_secs(1),
            capture_bytes: 16 * 1024,
        }
    }
}

impl HostConfig {
    fn validate(&self) -> Result<(), LawError> {
        // A law needs at least one 64 KiB page of memory to run at all.
        if self.memory_limit_bytes < 64 * 1024 {
            return Err(LawError::Host(format!(
                "a memory cap of {} bytes is below one WebAssembly page",
                self.memory_limit_bytes
            )));
        }
        if self.epoch_tick.is_zero() || self.epoch_tick > Duration::from_millis(100) {
            return Err(LawError::Host(format!(
                "an epoch tick of {:?} is outside (0, 100 ms]",
                self.epoch_tick
            )));
        }
        if self.capture_bytes > 1024 * 1024 {
            return Err(LawError::Host(format!(
                "a capture of {} bytes is over the 1 MiB allowed",
                self.capture_bytes
            )));
        }
        Ok(())
    }
}

/// The refusal of a MIMO TWR law file by this version of the host.
fn twr_mimo_not_loadable() -> LawError {
    LawError::NotALaw(format!(
        "it is a MIMO TWR law (the {} world), which this version of the controller cannot \
         load yet",
        crate::TWR_MIMO_WORLD
    ))
}

pub(crate) fn chain(e: &wasmtime::Error) -> String {
    e.chain()
        .map(|c| c.to_string())
        .collect::<Vec<_>>()
        .join(": ")
}

fn hex(bytes: &[u8]) -> String {
    const DIGITS: &[u8; 16] = b"0123456789abcdef";
    let mut s = String::with_capacity(bytes.len() * 2);
    for b in bytes {
        s.push(char::from(DIGITS[usize::from(b >> 4)]));
        s.push(char::from(DIGITS[usize::from(b & 0x0f)]));
    }
    s
}

/// The SHA-256 of a law file as 64 lower-case hex digits: the hash
/// [`LawIdentity::sha256`] carries.
pub fn law_file_sha256(bytes: &[u8]) -> String {
    hex(&Sha256::digest(bytes))
}

/// Loads and compiles law files. One per process is enough; it owns the
/// Wasmtime engine, the linker and the deadline ticker thread.
pub struct LawHost {
    pub(crate) engine: Engine,
    linker: Linker<HostState>,
    pub(crate) config: HostConfig,
    pub(crate) ticker: Arc<Ticker>,
}

/// A law file of either kind, as [`LawHost::load_any`] found it.
#[derive(Clone)]
pub enum AnyLaw {
    /// A single-output Random law (the `random-single` world).
    Single(LoadedLaw),
    /// A multiple-output Random law (the `random-mimo` world).
    Mimo(LoadedMimoLaw),
    /// A classical shock law (the `shock-classical` world).
    ShockClassical(LoadedClassicalLaw),
    /// An SRS shock law (the `shock-srs` world).
    ShockSrs(LoadedSrsLaw),
    /// A single-output Sine law (the `sine-single` world).
    Sine(LoadedSineLaw),
    /// A time waveform replication law (the `twr-single` world).
    Twr(LoadedTwrLaw),
    /// A MIMO Shock law (the `shock-mimo` world).
    ShockMimo(LoadedShockMimoLaw),
    /// A MIMO Sine law (the `sine-mimo` world).
    SineMimo(LoadedSineMimoLaw),
}

impl AnyLaw {
    /// Name, version, author and file hash.
    pub fn identity(&self) -> &LawIdentity {
        match self {
            AnyLaw::Single(l) => l.identity(),
            AnyLaw::Mimo(l) => l.identity(),
            AnyLaw::ShockClassical(l) => l.identity(),
            AnyLaw::ShockSrs(l) => l.identity(),
            AnyLaw::Sine(l) => l.identity(),
            AnyLaw::Twr(l) => l.identity(),
            AnyLaw::ShockMimo(l) => l.identity(),
            AnyLaw::SineMimo(l) => l.identity(),
        }
    }

    /// The world the file implements: `random-single`, `random-mimo`,
    /// `shock-classical`, `shock-srs`, `sine-single`, `twr-single`,
    /// `shock-mimo` or `sine-mimo`.
    pub fn world(&self) -> &'static str {
        match self {
            AnyLaw::Single(_) => crate::WORLD,
            AnyLaw::Mimo(_) => crate::MIMO_WORLD,
            AnyLaw::ShockClassical(_) => crate::CLASSICAL_WORLD,
            AnyLaw::ShockSrs(_) => crate::SRS_WORLD,
            AnyLaw::Sine(_) => crate::SINE_WORLD,
            AnyLaw::Twr(_) => crate::TWR_WORLD,
            AnyLaw::ShockMimo(_) => crate::SHOCK_MIMO_WORLD,
            AnyLaw::SineMimo(_) => crate::SINE_MIMO_WORLD,
        }
    }
}

impl LawHost {
    /// A host with `config`. Fails on a config out of range or when the
    /// ticker thread cannot start.
    pub fn new(config: HostConfig) -> Result<Self, LawError> {
        config.validate()?;
        let mut cfg = Config::new();
        cfg.wasm_component_model(true)
            .epoch_interruption(true)
            // Determinism: NaN bit patterns and relaxed-SIMD results are
            // otherwise allowed to differ between machines.
            .cranelift_nan_canonicalization(true)
            .relaxed_simd_deterministic(true);
        let engine =
            Engine::new(&cfg).map_err(|e| LawError::Host(format!("engine: {}", chain(&e))))?;
        let linker = sandbox::linker(&engine)
            .map_err(|e| LawError::Host(format!("linker: {}", chain(&e))))?;
        let ticker = Arc::new(Ticker::start(engine.clone(), config.epoch_tick)?);
        Ok(LawHost {
            engine,
            linker,
            config,
            ticker,
        })
    }

    /// The configuration this host runs laws under.
    pub fn config(&self) -> &HostConfig {
        &self.config
    }

    /// Compile a single-output law file and read its manifest. Loading is the
    /// only place a law is compiled; instantiating it later for a run
    /// compiles nothing.
    ///
    /// Fails with [`LawError::Compile`] when the bytes are not a component,
    /// [`LawError::NotALaw`] when the component is not a `random-single` law
    /// (saying so when it is a `random-mimo` one) or imports more than WASI
    /// 0.2, [`LawError::ManifestInvalid`] when the
    /// manifest breaks a rule, and a trap, deadline or memory error when the
    /// law fails while being read.
    pub fn load(&self, bytes: &[u8]) -> Result<LoadedLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match RandomSinglePre::new(pre.clone()) {
            Ok(single) => self.read_single(sha256, single),
            Err(e) => Err(LawError::NotALaw(match RandomMimoPre::new(pre) {
                Ok(_) => "it is a multiple-output Random law (the random-mimo world), not a \
                          single-output one"
                    .into(),
                Err(_) => chain(&e),
            })),
        }
    }

    /// Compile a multiple-output law file and read its manifest: as
    /// [`Self::load`], for the `random-mimo` world. Fails with
    /// [`LawError::NotALaw`] when the component is not a `random-mimo` law,
    /// and [`LawError::ManifestInvalid`] when the manifest breaks a rule
    /// (including the MIMO rules: at least one shape, no repeated shape or
    /// need, a layout for every declared diagnostic).
    pub fn load_mimo(&self, bytes: &[u8]) -> Result<LoadedMimoLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match RandomMimoPre::new(pre.clone()) {
            Ok(mimo) => LoadedMimoLaw::read(self, sha256, mimo),
            Err(e) => Err(LawError::NotALaw(match RandomSinglePre::new(pre) {
                Ok(_) => "it is a single-output Random law (the random-single world), not a \
                          multiple-output one"
                    .into(),
                Err(_) => chain(&e),
            })),
        }
    }

    /// Compile a classical shock law file and read its manifest: as
    /// [`Self::load`], for the `shock-classical` world. Fails with
    /// [`LawError::NotALaw`] when the component is not a `shock-classical`
    /// law, and [`LawError::ManifestInvalid`] when the manifest breaks a rule
    /// (including declaring more values than a classical law may report).
    pub fn load_classical(&self, bytes: &[u8]) -> Result<LoadedClassicalLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match ShockClassicalPre::new(pre.clone()) {
            Ok(c) => LoadedClassicalLaw::read(self, sha256, c),
            Err(e) => Err(LawError::NotALaw(
                if RandomSinglePre::new(pre.clone()).is_ok() || RandomMimoPre::new(pre).is_ok() {
                    "it is a Random law, not a classical shock law (the shock-classical world)"
                        .into()
                } else {
                    chain(&e)
                },
            )),
        }
    }

    /// Compile an SRS shock law file and read its manifest: as
    /// [`Self::load`], for the `shock-srs` world. Fails with
    /// [`LawError::NotALaw`] when the component is not a `shock-srs` law, and
    /// [`LawError::ManifestInvalid`] when the manifest breaks a rule
    /// (including declaring more values than an SRS law may report).
    pub fn load_srs(&self, bytes: &[u8]) -> Result<LoadedSrsLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match ShockSrsPre::new(pre.clone()) {
            Ok(c) => LoadedSrsLaw::read(self, sha256, c),
            Err(e) => Err(LawError::NotALaw(
                if ShockClassicalPre::new(pre.clone()).is_ok() {
                    "it is a classical shock law, not an SRS shock law (the shock-srs world)".into()
                } else if RandomSinglePre::new(pre.clone()).is_ok()
                    || RandomMimoPre::new(pre).is_ok()
                {
                    "it is a Random law, not an SRS shock law (the shock-srs world)".into()
                } else {
                    chain(&e)
                },
            )),
        }
    }

    /// Compile a law file of any kind and read its manifest: the world it
    /// implements decides which. Fails with [`LawError::NotALaw`] when it
    /// implements none, naming why for each.
    pub fn load_any(&self, bytes: &[u8]) -> Result<AnyLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        let single_err = match RandomSinglePre::new(pre.clone()) {
            Ok(single) => return self.read_single(sha256, single).map(AnyLaw::Single),
            Err(e) => chain(&e),
        };
        let mimo_err = match RandomMimoPre::new(pre.clone()) {
            Ok(mimo) => return LoadedMimoLaw::read(self, sha256, mimo).map(AnyLaw::Mimo),
            Err(e) => chain(&e),
        };
        let classical_err = match ShockClassicalPre::new(pre.clone()) {
            Ok(c) => return LoadedClassicalLaw::read(self, sha256, c).map(AnyLaw::ShockClassical),
            Err(e) => chain(&e),
        };
        let srs_err = match ShockSrsPre::new(pre.clone()) {
            Ok(c) => return LoadedSrsLaw::read(self, sha256, c).map(AnyLaw::ShockSrs),
            Err(e) => chain(&e),
        };
        let sine_err = match SineSinglePre::new(pre.clone()) {
            Ok(c) => return LoadedSineLaw::read(self, sha256, c).map(AnyLaw::Sine),
            Err(e) => chain(&e),
        };
        let twr_err = match TwrSinglePre::new(pre.clone()) {
            Ok(c) => return LoadedTwrLaw::read(self, sha256, c).map(AnyLaw::Twr),
            Err(e) => chain(&e),
        };
        let shock_mimo_err = match ShockMimoPre::new(pre.clone()) {
            Ok(c) => return LoadedShockMimoLaw::read(self, sha256, c).map(AnyLaw::ShockMimo),
            Err(e) => chain(&e),
        };
        let sine_mimo_err = match SineMimoPre::new(pre.clone()) {
            Ok(c) => return LoadedSineMimoLaw::read(self, sha256, c).map(AnyLaw::SineMimo),
            Err(e) => chain(&e),
        };
        // Tried last: a MIMO TWR law file is recognized and refused by name.
        match TwrMimoPre::new(pre) {
            Ok(_) => Err(twr_mimo_not_loadable()),
            Err(e) => Err(LawError::NotALaw(format!(
                "not a single-output law ({single_err}), not a multiple-output law ({mimo_err}), \
                 not a classical shock law ({classical_err}), not an SRS shock law ({srs_err}), \
                 not a Sine law ({sine_err}), not a time waveform replication law \
                 ({twr_err}), not a MIMO Shock law ({shock_mimo_err}), not a MIMO Sine law \
                 ({sine_mimo_err}) and not a MIMO TWR law ({})",
                chain(&e)
            ))),
        }
    }

    /// Load a MIMO time waveform replication law file (the `twr-mimo`
    /// world). This version of the host cannot run one: a file of that
    /// world is refused with [`LawError::NotALaw`] saying so, and a file of
    /// another world is refused as not a MIMO TWR law.
    pub fn load_twr_mimo(&self, bytes: &[u8]) -> Result<std::convert::Infallible, LawError> {
        let (_, pre) = self.compile(bytes)?;
        match TwrMimoPre::new(pre) {
            Ok(_) => Err(twr_mimo_not_loadable()),
            Err(e) => Err(LawError::NotALaw(format!(
                "not a MIMO TWR law (the twr-mimo world): {}",
                chain(&e)
            ))),
        }
    }

    /// Compile a MIMO Shock law file and read its manifest: as [`Self::load`],
    /// for the `shock-mimo` world. Fails with [`LawError::NotALaw`] when the
    /// component is not a `shock-mimo` law (naming the world it is, when it is
    /// another law), and [`LawError::ManifestInvalid`] when the manifest breaks
    /// a rule (including no target kind, or more values than eight).
    pub fn load_shock_mimo(&self, bytes: &[u8]) -> Result<LoadedShockMimoLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match ShockMimoPre::new(pre.clone()) {
            Ok(c) => LoadedShockMimoLaw::read(self, sha256, c),
            Err(e) => Err(LawError::NotALaw(
                if RandomMimoPre::new(pre.clone()).is_ok() {
                    "it is a multiple-output Random law, not a MIMO Shock law (the shock-mimo \
                     world)"
                        .into()
                } else if ShockClassicalPre::new(pre.clone()).is_ok()
                    || ShockSrsPre::new(pre.clone()).is_ok()
                {
                    "it is a single-output shock law, not a MIMO Shock law (the shock-mimo \
                     world)"
                        .into()
                } else if SineMimoPre::new(pre.clone()).is_ok() {
                    "it is a MIMO Sine law (the sine-mimo world), not a MIMO Shock law (the \
                     shock-mimo world)"
                        .into()
                } else if RandomSinglePre::new(pre.clone()).is_ok()
                    || SineSinglePre::new(pre.clone()).is_ok()
                    || TwrSinglePre::new(pre).is_ok()
                {
                    "it is a law of another test type, not a MIMO Shock law (the shock-mimo \
                     world)"
                        .into()
                } else {
                    chain(&e)
                },
            )),
        }
    }

    /// Compile a MIMO Sine law file and read its manifest: as [`Self::load`],
    /// for the `sine-mimo` world. Fails with [`LawError::NotALaw`] when the
    /// component is not a `sine-mimo` law, naming the world it is when it is
    /// another law, and [`LawError::ManifestInvalid`] when the manifest breaks
    /// a rule (including no shape or no test type, or more values than eight).
    pub fn load_sine_mimo(&self, bytes: &[u8]) -> Result<LoadedSineMimoLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match SineMimoPre::new(pre.clone()) {
            Ok(c) => LoadedSineMimoLaw::read(self, sha256, c),
            Err(e) => Err(LawError::NotALaw(
                if SineSinglePre::new(pre.clone()).is_ok() {
                    "it is a single-output Sine law (the sine-single world), not a MIMO Sine law \
                     (the sine-mimo world)"
                        .into()
                } else if ShockMimoPre::new(pre.clone()).is_ok() {
                    "it is a MIMO Shock law (the shock-mimo world), not a MIMO Sine law (the \
                     sine-mimo world)"
                        .into()
                } else if RandomMimoPre::new(pre.clone()).is_ok() {
                    "it is a multiple-output Random law (the random-mimo world), not a MIMO Sine \
                     law (the sine-mimo world)"
                        .into()
                } else if RandomSinglePre::new(pre.clone()).is_ok()
                    || ShockClassicalPre::new(pre.clone()).is_ok()
                    || ShockSrsPre::new(pre.clone()).is_ok()
                    || TwrSinglePre::new(pre).is_ok()
                {
                    "it is a law of another test type, not a MIMO Sine law (the sine-mimo world)"
                        .into()
                } else {
                    chain(&e)
                },
            )),
        }
    }

    /// Load a time waveform replication law file (the `twr-single` world).
    pub fn load_twr(&self, bytes: &[u8]) -> Result<LoadedTwrLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match TwrSinglePre::new(pre.clone()) {
            Ok(c) => LoadedTwrLaw::read(self, sha256, c),
            Err(e) => Err(LawError::NotALaw(
                if RandomSinglePre::new(pre.clone()).is_ok()
                    || RandomMimoPre::new(pre.clone()).is_ok()
                {
                    "it is a Random law, not a time waveform replication law (the twr-single \
                     world)"
                        .into()
                } else if ShockClassicalPre::new(pre.clone()).is_ok()
                    || ShockSrsPre::new(pre.clone()).is_ok()
                {
                    "it is a shock law, not a time waveform replication law (the twr-single \
                     world)"
                        .into()
                } else if SineSinglePre::new(pre).is_ok() {
                    "it is a Sine law, not a time waveform replication law (the twr-single \
                     world)"
                        .into()
                } else {
                    chain(&e)
                },
            )),
        }
    }

    /// Load a single-output Sine law file (the `sine-single` world).
    pub fn load_sine(&self, bytes: &[u8]) -> Result<LoadedSineLaw, LawError> {
        let (sha256, pre) = self.compile(bytes)?;
        match SineSinglePre::new(pre.clone()) {
            Ok(c) => LoadedSineLaw::read(self, sha256, c),
            Err(e) => Err(LawError::NotALaw(
                if RandomSinglePre::new(pre.clone()).is_ok()
                    || RandomMimoPre::new(pre.clone()).is_ok()
                {
                    "it is a Random law, not a Sine law (the sine-single world)".into()
                } else if ShockClassicalPre::new(pre.clone()).is_ok()
                    || ShockSrsPre::new(pre.clone()).is_ok()
                {
                    "it is a shock law, not a Sine law (the sine-single world)".into()
                } else if SineMimoPre::new(pre).is_ok() {
                    "it is a MIMO Sine law (the sine-mimo world), not a single-output Sine law \
                     (the sine-single world)"
                        .into()
                } else {
                    chain(&e)
                },
            )),
        }
    }

    fn compile(&self, bytes: &[u8]) -> Result<(String, InstancePre<HostState>), LawError> {
        let sha256 = law_file_sha256(bytes);
        let component =
            Component::new(&self.engine, bytes).map_err(|e| LawError::Compile(chain(&e)))?;
        let pre = self
            .linker
            .instantiate_pre(&component)
            .map_err(|e| LawError::NotALaw(chain(&e)))?;
        Ok((sha256, pre))
    }

    /// A fresh sandbox on this host's settings.
    pub(crate) fn sandbox(&self) -> Sandbox {
        Sandbox::new(
            &self.engine,
            self.config.memory_limit_bytes,
            self.config.capture_bytes,
        )
    }

    fn read_single(
        &self,
        sha256: String,
        pre: RandomSinglePre<HostState>,
    ) -> Result<LoadedLaw, LawError> {
        let mut sb = self.sandbox();
        let _active = self.ticker.active();
        sb.arm(self.config.describe_budget);
        let bindings = pre
            .instantiate(&mut sb.store)
            .map_err(|e| sb.classify(&e))?;
        let manifest = bindings
            .call_describe(&mut sb.store)
            .map_err(|e| sb.classify(&e))?;
        let manifest = convert::manifest(manifest);
        validate::validate_manifest(&manifest)?;
        Ok(LoadedLaw {
            identity: LawIdentity {
                name: manifest.name.clone(),
                version: manifest.version.clone(),
                author: manifest.author.clone(),
                sha256,
            },
            manifest,
            pre,
            engine: self.engine.clone(),
            config: self.config.clone(),
            ticker: Arc::clone(&self.ticker),
        })
    }
}

/// A compiled law with a checked manifest. Cheap to instantiate as often as
/// needed; each instance has its own memory and state.
#[derive(Clone)]
pub struct LoadedLaw {
    identity: LawIdentity,
    manifest: Manifest,
    pre: RandomSinglePre<HostState>,
    engine: Engine,
    config: HostConfig,
    ticker: Arc<Ticker>,
}

impl LoadedLaw {
    /// Name, version, author and file hash.
    pub fn identity(&self) -> &LawIdentity {
        &self.identity
    }

    /// The law's checked manifest.
    pub fn manifest(&self) -> &Manifest {
        &self.manifest
    }

    /// Check `supplied` parameter values against the manifest and complete
    /// them with defaults: the list [`Self::instantiate`] hands the law.
    pub fn resolve_params(
        &self,
        supplied: &[Param],
        control_channels: usize,
    ) -> Result<Vec<Param>, LawError> {
        validate::resolve_params(&self.manifest, supplied, control_channels)
    }

    /// Build the law for a run: check the setup and parameter values,
    /// instantiate the law in a fresh sandbox and call its constructor, all
    /// within `budget`.
    pub fn instantiate(
        &self,
        setup: &Setup<'_>,
        params: &[Param],
        budget: Duration,
    ) -> Result<LawInstance, LawError> {
        validate::validate_setup(setup)?;
        let params = self.resolve_params(params, setup.control_channels)?;
        let wit_setup = convert::setup(setup)?;
        let wit_params = convert::params(&params);

        let mut sb = Sandbox::new(
            &self.engine,
            self.config.memory_limit_bytes,
            self.config.capture_bytes,
        );
        let ticker = Arc::clone(&self.ticker);
        let _active = ticker.active();
        sb.arm(budget);
        let bindings = self
            .pre
            .instantiate(&mut sb.store)
            .map_err(|e| sb.classify(&e))?;
        let law = bindings
            .hertzforge_control_law_random_single_law()
            .law()
            .call_constructor(&mut sb.store, &wit_setup, &wit_params)
            .map_err(|e| sb.classify(&e))?
            .map_err(LawError::Law)?;
        Ok(LawInstance {
            identity: self.identity.clone(),
            diagnostics: self.manifest.diagnostics.clone(),
            params,
            nbins: setup.target_psd.len(),
            sandbox: sb,
            bindings,
            law,
            ticker,
            poisoned: None,
        })
    }
}

#[derive(Clone, Copy)]
pub(crate) enum LoopCall {
    Seed,
    Iterate,
}

/// One law built for one run, with its own sandbox. Every call takes a
/// wall-clock budget; a call that traps, runs past its budget or exceeds the
/// memory cap leaves the instance unusable ([`LawError::Poisoned`] from then
/// on), and the caller holds its last good drive.
pub struct LawInstance {
    identity: LawIdentity,
    diagnostics: Vec<DiagnosticSpec>,
    params: Vec<Param>,
    nbins: usize,
    sandbox: Sandbox,
    bindings: RandomSingle,
    law: ResourceAny,
    ticker: Arc<Ticker>,
    poisoned: Option<String>,
}

impl LawInstance {
    /// Which law this is.
    pub fn identity(&self) -> &LawIdentity {
        &self.identity
    }

    /// The complete parameter values the law was built with, in manifest
    /// order (for the run record).
    pub fn params(&self) -> &[Param] {
        &self.params
    }

    /// Lines on the grid the law was built for.
    pub fn nbins(&self) -> usize {
        self.nbins
    }

    /// Whether an earlier failure left this instance unusable.
    pub fn is_poisoned(&self) -> bool {
        self.poisoned.is_some()
    }

    /// The kept tail of what the law wrote to stdout and stderr.
    pub fn guest_output(&self) -> GuestOutput {
        self.sandbox.output()
    }

    /// The first loop, from the system-identification measurement.
    pub fn seed(
        &mut self,
        inputs: &LoopInputs<'_>,
        budget: Duration,
    ) -> Result<LoopOutputs, LawError> {
        self.loop_call(LoopCall::Seed, inputs, budget)
    }

    /// One control loop.
    pub fn iterate(
        &mut self,
        inputs: &LoopInputs<'_>,
        budget: Duration,
    ) -> Result<LoopOutputs, LawError> {
        self.loop_call(LoopCall::Iterate, inputs, budget)
    }

    /// Tell the law the scheduled level moved, and get the drive at the new
    /// level: `level_db` is the new level in dB relative to the full target,
    /// `target_rms` the target's in-band RMS at that level. The output is
    /// checked like a loop's.
    pub fn retarget_level(
        &mut self,
        level_db: f64,
        target_rms: f64,
        budget: Duration,
    ) -> Result<LoopOutputs, LawError> {
        self.check_usable()?;
        if !level_db.is_finite() || !target_rms.is_finite() || target_rms < 0.0 {
            return Err(LawError::InputsInvalid(format!(
                "retarget to {level_db} dB at {target_rms} RMS: the level must be finite and \
                 the RMS finite and non-negative"
            )));
        }
        let ticker = Arc::clone(&self.ticker);
        let _active = ticker.active();
        self.sandbox.arm(budget);
        let r = self
            .bindings
            .hertzforge_control_law_random_single_law()
            .law()
            .call_retarget_level(&mut self.sandbox.store, self.law, level_db, target_rms);
        self.finish(r)
    }

    fn check_usable(&self) -> Result<(), LawError> {
        match &self.poisoned {
            Some(first) => Err(LawError::Poisoned(first.clone())),
            None => Ok(()),
        }
    }

    fn poison(&mut self, e: &wasmtime::Error) -> LawError {
        let err = self.sandbox.classify(e);
        self.poisoned = Some(err.to_string());
        err
    }

    fn loop_call(
        &mut self,
        which: LoopCall,
        inputs: &LoopInputs<'_>,
        budget: Duration,
    ) -> Result<LoopOutputs, LawError> {
        self.check_usable()?;
        validate::validate_inputs(inputs, self.nbins)?;
        let wit_inputs = convert::inputs(inputs)?;
        let ticker = Arc::clone(&self.ticker);
        let _active = ticker.active();
        self.sandbox.arm(budget);
        let guest = self
            .bindings
            .hertzforge_control_law_random_single_law()
            .law();
        let r = match which {
            LoopCall::Seed => guest.call_seed(&mut self.sandbox.store, self.law, &wit_inputs),
            LoopCall::Iterate => guest.call_iterate(&mut self.sandbox.store, self.law, &wit_inputs),
        };
        self.finish(r)
    }

    /// A call's result as the caller sees it: a failure of the call itself
    /// poisons the instance, the law's own error is passed on, and an output is
    /// converted and checked.
    fn finish(
        &mut self,
        r: wasmtime::Result<
            Result<crate::bindings::hertzforge::control_law::types::LoopOutputs, String>,
        >,
    ) -> Result<LoopOutputs, LawError> {
        let out = r.map_err(|e| self.poison(&e))?.map_err(LawError::Law)?;
        let out = convert::outputs(out);
        validate::validate_outputs(&out, self.nbins, &self.diagnostics)?;
        Ok(out)
    }
}
