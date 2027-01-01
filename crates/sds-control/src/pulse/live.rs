//! What a transient run's plots show while the station plays: every input's samples, for the
//! time histories and the spectrograms, and the running gain and coherence of an
//! identification, estimated again and again from what has been heard so far.
//!
//! The samples are taken where the station's blocks pass ([`Watched`]). The play hands them
//! over and goes on; the transforms are made on threads of their own, and nothing here changes
//! a sample, a refusal or an order of calls.

use crate::history::{self, History, Level};
use crate::protocol::MethodError;
use crate::table::unit_name;
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_hal::{
    AcquisitionConfig, Backend, BackendStatus, Caps, ConfiguredActual, HalError, InputRead,
};
use hertzforge_twr::player::measure_lag_xcorr;
use hertzforge_twr::sysid::SysIdConfig;
use serde_json::{json, Value};
use std::sync::{Arc, Condvar, Mutex, MutexGuard};
use std::time::{Duration, Instant};

/// The least time between two estimates. One that takes longer to make is followed by as
/// long a rest.
const ESTIMATE_EVERY: Duration = Duration::from_millis(300);
/// Points per time history when a plot does not say.
const DEFAULT_POINTS: usize = 1024;

/// The estimate of a drive and its response, as long as each other; `None` of too little.
type Estimating = Box<dyn Fn(&[f64], &[f64]) -> Option<Estimate> + Send>;

/// How an identification is estimated from what has been heard of one play of it.
pub struct Estimator {
    pub estimate: Estimating,
    /// The fewest frames an estimate says anything of.
    pub least: usize,
    /// The frames the station's delay is measured on, past the most it may be.
    pub block: usize,
    /// The most frames the response may be heard after the drive.
    pub late: usize,
}

impl Estimator {
    /// The estimate of a drive that is always on, by averaged blocks.
    pub fn blocks(how: SysIdConfig, fs_hz: f64, late: usize) -> Estimator {
        let how = SysIdConfig {
            min_mean_coherence: 0.0,
            ..how
        };
        Estimator {
            // Two half-overlapped blocks at least: one alone reads a coherence of one.
            least: how.nfft + how.nfft / 2,
            block: how.nfft,
            late,
            estimate: Box::new(move |drive, response| {
                let s = how.estimate(drive, response, fs_hz).ok()?;
                let mut e = Estimate::default();
                for (k, (&(re, im), &c)) in s.h.iter().zip(&s.coherence).enumerate().skip(1) {
                    let f = k as f64 * s.df();
                    if f >= how.f_lo_hz && f <= how.f_hi_hz {
                        e.freqs_hz.push(f);
                        e.gain.push(re.hypot(im));
                        e.phase_deg.push(im.atan2(re).to_degrees());
                        e.coherence.push(c);
                    }
                }
                Some(e)
            }),
        }
    }
}

/// The identified system as heard so far, on the identification's lines inside its band.
#[derive(Debug, Clone, PartialEq, Default)]
pub struct Estimate {
    pub freqs_hz: Vec<f64>,
    pub gain: Vec<f64>,
    pub phase_deg: Vec<f64>,
    pub coherence: Vec<f64>,
}

/// An input a plot can show.
#[derive(Debug, Clone, PartialEq)]
struct Input {
    index: u32,
    title: String,
    unit: String,
    control: bool,
    limited: bool,
}

#[derive(Default)]
struct Shown {
    history: Option<Arc<History>>,
    inputs: Vec<Input>,
    /// The control's place in the acquired frame.
    control: usize,
    band: Option<(f64, f64)>,
}

/// The play's samples the estimate has not taken yet.
#[derive(Default)]
struct Heard {
    /// Which identification is playing, from 1; 0 when none is.
    identifying: u64,
    identified: u64,
    /// Which play the samples are of.
    play: u64,
    drive: Vec<f32>,
    response: Vec<f32>,
    /// The station's frames handed to the history.
    frames: u64,
}

/// Why a subscription's frame may be due.
#[derive(Clone, Copy, PartialEq, Eq)]
pub enum Due {
    /// The run is over: every subscription gets the last of it.
    Last,
    /// A pulse or an identification ended.
    New,
    /// The identification is playing: its estimate and its samples move.
    Identifying,
    /// The samples move.
    Samples,
}

impl Due {
    /// Whether to send a frame now. `in_time` says the last one is long enough ago, `live`
    /// that a plot moves with the samples, and `owed` keeps what was too soon to send.
    pub fn now(self, owed: &mut bool, live: bool, in_time: bool) -> bool {
        *owed |= self == Due::New;
        let wanted = *owed || live || self == Due::Identifying;
        let send = self == Due::Last || (wanted && in_time);
        *owed &= !send;
        send
    }
}

/// One run's samples for its plots.
#[derive(Default)]
pub struct Live {
    shown: Mutex<Shown>,
    heard: Mutex<Heard>,
    wake: Condvar,
    estimate: Mutex<Option<Arc<Estimate>>>,
}

fn lock<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|e| e.into_inner())
}

impl Live {
    /// Begin keeping `table`'s inputs at `fs_hz`. `limited` are the channels with a limit, and
    /// `band` is what a spectrogram opens on.
    pub fn arm(&self, table: &ChannelTable, limited: &[u32], fs_hz: f64, band: (f64, f64)) {
        let rows = crate::random::record::input_rows(table);
        let inputs: Vec<Input> = rows
            .iter()
            .map(|c| Input {
                index: c.index,
                title: match c.description.trim() {
                    "" => format!("Channel {}", c.index),
                    what => format!("Channel {}: {what}", c.index),
                },
                unit: unit_name(&c.units),
                control: c.role == ChannelRole::Control,
                limited: limited.contains(&c.index),
            })
            .collect();
        *lock(&self.shown) = Shown {
            history: Some(History::new(
                fs_hz,
                inputs.iter().map(|i| i.index).collect(),
                Level::Density,
            )),
            control: inputs.iter().position(|i| i.control).unwrap_or(0),
            inputs,
            band: Some(band),
        };
    }

    /// The identification heard so far; the last one heard once it has ended.
    pub fn estimate(&self) -> Option<Arc<Estimate>> {
        lock(&self.estimate).clone()
    }

    /// The control input's unit, once armed.
    pub fn control_unit(&self) -> Option<String> {
        let s = lock(&self.shown);
        s.inputs.get(s.control).map(|i| i.unit.clone())
    }

    /// An identification is about to play: estimate it as it does, until what this returns is
    /// dropped.
    pub fn identify(self: &Arc<Self>, how: Estimator) -> Identifying {
        let n = {
            let mut h = lock(&self.heard);
            h.identified += 1;
            h.identifying = h.identified;
            (h.drive, h.response) = (Vec::new(), Vec::new());
            h.identified
        };
        *lock(&self.estimate) = None;
        let live = self.clone();
        let spawned = std::thread::Builder::new()
            .name("live-identification".into())
            .spawn(move || live.estimate_until_done(n, &how));
        if let Err(e) = spawned {
            eprintln!("sds-control: the identification is not drawn as it plays: {e}");
        }
        Identifying(self.clone())
    }

    fn estimate_until_done(&self, n: u64, how: &Estimator) {
        let (mut play, mut drive, mut response) = (0, Vec::<f64>::new(), Vec::<f64>::new());
        let mut lag = None;
        let mut rest = ESTIMATE_EVERY;
        loop {
            let due = Instant::now() + rest;
            {
                let mut h = lock(&self.heard);
                while h.identifying == n {
                    let left = due.saturating_duration_since(Instant::now());
                    if left.is_zero() {
                        break;
                    }
                    h = self
                        .wake
                        .wait_timeout(h, left)
                        .unwrap_or_else(|e| e.into_inner())
                        .0;
                }
                if h.identifying != n {
                    return;
                }
                if h.play != play {
                    play = h.play;
                    drive.clear();
                    response.clear();
                    lag = None;
                }
                let (d, r) = (
                    std::mem::take(&mut h.drive),
                    std::mem::take(&mut h.response),
                );
                drop(h);
                drive.extend(d.into_iter().map(f64::from));
                response.extend(r.into_iter().map(f64::from));
            }
            let began = Instant::now();
            let heard = drive.len().min(response.len());
            if how.late > 0 && lag.is_none() && heard > how.block + how.late {
                lag = measure_lag_xcorr(&drive[..heard], &response[..heard], how.late)
                    .map(|(l, _)| l);
            }
            let by = lag.unwrap_or(0);
            let found = (heard >= by + how.least)
                .then(|| (how.estimate)(&drive[..heard - by], &response[by..heard]))
                .flatten()
                .map(Arc::new);
            if found.is_some() {
                // Under the lock, so an estimate never follows the identification's own.
                let h = lock(&self.heard);
                if h.identifying == n {
                    *lock(&self.estimate) = found;
                }
            }
            rest = ESTIMATE_EVERY.max(began.elapsed());
        }
    }

    fn began(&self) {
        let mut h = lock(&self.heard);
        h.play += 1;
        (h.drive, h.response) = (Vec::new(), Vec::new());
    }

    fn played(&self, drive: &[f32], stride: usize) {
        let mut h = lock(&self.heard);
        if h.identifying != 0 {
            h.drive.extend(drive.iter().step_by(stride.max(1)));
        }
    }

    fn heard(&self, block: &[f32], stride: usize) {
        let (history, control) = {
            let s = lock(&self.shown);
            (s.history.clone(), s.control)
        };
        let Some(history) = history else { return };
        let stride = stride.max(1);
        let mut h = lock(&self.heard);
        if h.identifying != 0 {
            h.response
                .extend(block.iter().skip(control).step_by(stride));
        }
        history.follow(&mut h.frames, block, stride);
    }

    /// The `time` or `spectrogram` views of the inputs `of` names, and their channels.
    pub fn views(
        &self,
        spectrogram: bool,
        of: &Inputs,
        window_s: Option<f64>,
        points: Option<usize>,
        arrays: &mut crate::codec::Arrays,
    ) -> (Value, Vec<Value>) {
        let s = lock(&self.shown);
        let picked: Vec<&Input> = s.inputs.iter().filter(|i| of.holds(i)).collect();
        let views = picked
            .iter()
            .map(|i| {
                let history = s.history.as_deref();
                if spectrogram {
                    history::plot(
                        history, i.index, &i.title, &i.unit, window_s, s.band, arrays,
                    )
                } else {
                    let points = points.unwrap_or(DEFAULT_POINTS);
                    history::time(
                        history, i.index, &i.title, &i.unit, window_s, points, arrays,
                    )
                }
            })
            .collect();
        (picked.iter().map(|i| Value::from(i.index)).collect(), views)
    }
}

/// An identification being heard ([`Live::identify`]); dropped, it has ended.
pub struct Identifying(Arc<Live>);

impl Drop for Identifying {
    fn drop(&mut self) {
        lock(&self.0.heard).identifying = 0;
        self.0.wake.notify_all();
    }
}

/// Which inputs a `time` plot or a `spectrogram` shows.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Inputs {
    All,
    Control,
    Limited,
    Ids(Vec<u32>),
}

impl Inputs {
    fn holds(&self, i: &Input) -> bool {
        match self {
            Inputs::All => true,
            Inputs::Control => i.control,
            Inputs::Limited => i.limited,
            Inputs::Ids(ids) => ids.contains(&i.index),
        }
    }

    pub fn to_json(&self) -> Value {
        match self {
            Inputs::All => "all".into(),
            Inputs::Control => "control".into(),
            Inputs::Limited => "limited".into(),
            Inputs::Ids(ids) => json!(ids),
        }
    }

    /// A plot's `channels`, every input when it says nothing; `None` for a plot that is not
    /// of the inputs (`takes`), which refuses them.
    pub fn parse(
        takes: bool,
        v: Option<&Value>,
        param: &str,
    ) -> Result<Option<Inputs>, MethodError> {
        let bad = |m: &str| MethodError::bad_params(param, m);
        let v = v.filter(|v| !v.is_null());
        if !takes {
            return match v {
                None => Ok(None),
                Some(_) => Err(bad(
                    "\"channels\" applies to time and spectrogram plots only",
                )),
            };
        }
        let words = "\"channels\" is a list of channel indexes, or \"all\", \"control\" or \
                     \"limited\"";
        Ok(Some(match v {
            None => Inputs::All,
            Some(Value::String(s)) => match s.as_str() {
                "all" => Inputs::All,
                "control" => Inputs::Control,
                "limited" => Inputs::Limited,
                _ => return Err(bad(words)),
            },
            Some(Value::Array(a)) => {
                let mut ids = Vec::with_capacity(a.len());
                for x in a {
                    let id = x
                        .as_u64()
                        .and_then(|n| u32::try_from(n).ok())
                        .ok_or_else(|| bad("a channel index is a whole number from 0"))?;
                    if !ids.contains(&id) {
                        ids.push(id);
                    }
                }
                Inputs::Ids(ids)
            }
            Some(_) => return Err(bad(words)),
        }))
    }
}

/// The station's backend with its blocks handed to a [`Live`].
pub struct Watched {
    inner: Box<dyn Backend>,
    live: Arc<Live>,
    inputs: usize,
    drives: usize,
    /// The next block begins a play.
    fresh: bool,
}

impl Watched {
    pub fn wrap(inner: Box<dyn Backend>, live: Arc<Live>) -> Box<dyn Backend> {
        Box::new(Watched {
            inner,
            live,
            inputs: 1,
            drives: 1,
            fresh: true,
        })
    }

    fn block(&mut self) {
        if std::mem::take(&mut self.fresh) {
            self.live.began();
        }
    }
}

impl Backend for Watched {
    fn caps(&self) -> Caps {
        self.inner.caps()
    }
    fn open(&mut self) -> Result<(), HalError> {
        self.inner.open()
    }
    fn close(&mut self) -> Result<(), HalError> {
        self.fresh = true;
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
        self.inputs = crate::random::record::input_rows(table).len();
        self.drives = crate::random::record::drive_rows(table).len();
        self.inner.configure(table, acq)
    }
    fn arm(&mut self) -> Result<(), HalError> {
        self.inner.arm()
    }
    fn start(&mut self) -> Result<(), HalError> {
        self.inner.start()
    }
    fn stop(&mut self) -> Result<(), HalError> {
        self.fresh = true;
        self.inner.stop()
    }
    fn pause(&mut self) -> Result<bool, HalError> {
        self.fresh = true;
        self.inner.pause()
    }
    fn read_input(&mut self, out: &mut [f32]) -> Result<InputRead, HalError> {
        let r = self.inner.read_input(out)?;
        if let InputRead::Frames(n) = r {
            self.block();
            let held = (n * self.inputs).min(out.len());
            self.live.heard(&out[..held], self.inputs);
        }
        Ok(r)
    }
    fn write_drive(&mut self, drive: &[f32]) -> Result<usize, HalError> {
        let n = self.inner.write_drive(drive)?;
        if n > 0 {
            self.block();
            let held = (n * self.drives).min(drive.len());
            self.live.played(&drive[..held], self.drives);
        }
        Ok(n)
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
        self.fresh = true;
        self.inner.emergency_stop()
    }
    fn take_stop_drive(&mut self) -> Vec<f32> {
        self.inner.take_stop_drive()
    }
    fn output_step_v(&self) -> Option<f64> {
        self.inner.output_step_v()
    }
    fn read_teds(&mut self, input: &str) -> Result<Option<hertzforge_hal::Teds>, HalError> {
        self.inner.read_teds(input)
    }
}
