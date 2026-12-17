//! A fake of the DataAcq SDK, for tests: the queue model its manual describes,
//! behind [`OlApi`].
//!
//! - Each subsystem has a ready queue, one buffer in process (the front of
//!   ready, `pos` samples in) and a done queue. A running A/D fills buffers at
//!   its clock rate, a running D/A drains them; a finished buffer moves to
//!   done.
//! - `OL_WRP_NONE`: a running subsystem whose ready queue is empty when a
//!   sample is due stops (the A/D's overrun, the D/A's underrun).
//! - The D/A pulls buffers into its 8192-sample FIFO as fast as there is room
//!   and plays the FIFO at its clock: that FIFO and the queued buffers are the
//!   binding's lead.
//! - `olDaStop` stops the A/D at once (its part-filled buffer goes to done)
//!   and lets the D/A play out its FIFO; `olDaAbort` drops the FIFO.
//! - The simultaneous-start list: members must be configured and prestarted;
//!   `olDaStart` on a member is refused and logged.
//! - Single-value output only in single-value data flow, configured, stopped.
//! - Removal: every call answers `OLBADDEVHANDLE`, both subsystems stop and the
//!   pin goes to 0 V.
//! - The pin holds its last value when the D/A stops (the real card's level
//!   after a stop is not documented; holding is the pessimistic guess).
//!
//! The fake's own code conversion is written separately from the binding's,
//! so a conversion error is not mirrored.

use super::*;
use crate::emulator::{pll_rate, OUTPUT_FIFO_SAMPLES};
use std::collections::{HashMap, VecDeque};

const AD: usize = 0;
const DA: usize = 1;
const DEV: usize = 1;
const H_AD: usize = 10;
const H_DA: usize = 11;
/// Ticks between the pin and its readback on channel 7.
pub(crate) const FAKE_READBACK_DELAY: usize = 5;
const RES: u32 = 24;
const OLNOTSUPPORTED: Ecode = 36;
const OLALREADYRUNNING: Ecode = 22;
const OLNOTCONFIGURED: Ecode = 26;
const OLNOREADYBUFFERS: Ecode = 64;
const OLNOTPRESTARTED: Ecode = 107;
const OLSSHANDLEALREADYONLIST: Ecode = 114;
const OLBADSAMPLESIZE: Ecode = 208;
const OLBADBUFFERHANDLE: Ecode = 202;
/// The fake's answer to a D/A stop it was told to refuse.
const FAKE_STOP_REFUSED: Ecode = 1;

/// What the fake SDK looks like.
pub(crate) struct FakeParams {
    /// Installed boards: (name, model).
    pub boards: Vec<(String, String)>,
    /// Bytes per sample in every buffer.
    pub width: u32,
    /// Simulated seconds per wall second; 0 for a clock moved by hand only.
    pub speed: f64,
    /// The SDK's capability numbering differs from the binding's.
    pub constants_mismatch: bool,
    /// The A/D refuses channel 7 in its list.
    pub refuse_readback: bool,
}

impl Default for FakeParams {
    fn default() -> Self {
        FakeParams {
            boards: vec![("DT9837A(00)".into(), "DT9837A".into())],
            width: 4,
            speed: 0.0,
            constants_mismatch: false,
            refuse_readback: false,
        }
    }
}

#[derive(Default)]
struct Sub {
    flow: u32,
    list: Vec<u32>,
    gains: Vec<f64>,
    req_hz: f64,
    hz: f64,
    wrap: u32,
    configured: bool,
    running: bool,
    stopping: bool,
    ready: VecDeque<usize>,
    done: VecDeque<usize>,
    pos: usize,
    /// The D/A's FIFO, codes.
    fifo: VecDeque<u32>,
    on_list: Option<usize>,
    prestarted: bool,
}

struct Buf {
    bytes: Vec<u8>,
    max: usize,
    valid: usize,
}

type InputFn = Box<dyn Fn(u64, u32) -> f64 + Send>;

struct St {
    p: FakeParams,
    wall0: std::time::Instant,
    manual: f64,
    t_done: f64,
    tick: u64,
    removed: bool,
    subs: [Sub; 2],
    bufs: HashMap<usize, Buf>,
    next: usize,
    lists: HashMap<usize, Vec<usize>>,
    coupling: HashMap<u32, u32>,
    excitation: HashMap<u32, u32>,
    excitation_a: HashMap<u32, f64>,
    calls: Vec<String>,
    pin: f64,
    pins: VecDeque<f64>,
    dac: Vec<f64>,
    input: InputFn,
    hold_done: bool,
    /// D/A stops and aborts still to refuse.
    failing_stops: u32,
}

fn name(s: usize) -> &'static str {
    if s == AD {
        "AD"
    } else {
        "DA"
    }
}

/// The fake's own conversion: offset binary, 24 bits, +/-10 V.
fn to_code(volts: f64) -> u32 {
    let full = (1u64 << RES) as f64;
    ((volts + 10.0) / 20.0 * full)
        .round()
        .clamp(0.0, full - 1.0) as u32
}

fn to_volts(code: u32) -> f64 {
    -10.0 + 20.0 * f64::from(code & 0xFF_FFFF) / (1u64 << RES) as f64
}

impl St {
    fn now(&self) -> f64 {
        self.wall0.elapsed().as_secs_f64() * self.p.speed + self.manual
    }

    fn rate(&self) -> f64 {
        if self.subs[AD].hz > 0.0 {
            self.subs[AD].hz
        } else {
            self.subs[DA].hz
        }
    }

    fn catch_up(&mut self) {
        let t = self.now();
        let rate = self.rate();
        if rate <= 0.0 {
            self.t_done = t;
            return;
        }
        let dt = 1.0 / rate;
        while self.t_done + dt <= t {
            self.t_done += dt;
            self.step();
        }
    }

    /// The module pulls queued buffers into its FIFO as fast as there is
    /// room: the transfer is fast next to the sample clock.
    fn pull_fifo(&mut self) {
        let w = self.p.width as usize;
        let da = &mut self.subs[DA];
        if !da.running {
            return;
        }
        while !da.stopping && da.fifo.len() < OUTPUT_FIFO_SAMPLES {
            let Some(b) = da.ready.front().copied() else {
                break;
            };
            let buf = &self.bufs[&b];
            let at = da.pos * w;
            da.fifo.push_back(decode(&buf.bytes[at..at + w]));
            da.pos += 1;
            if da.pos >= buf.valid {
                da.pos = 0;
                da.ready.pop_front();
                da.done.push_back(b);
            }
        }
    }

    /// Whether to refuse this D/A stop or abort.
    fn refuse_stop(&mut self) -> bool {
        if self.failing_stops == 0 || !self.subs[DA].running {
            return false;
        }
        if self.failing_stops != u32::MAX {
            self.failing_stops -= 1;
        }
        true
    }

    fn step(&mut self) {
        let w = self.p.width as usize;
        // The D/A first, so the readback sees this tick's pin.
        self.pull_fifo();
        let da = &mut self.subs[DA];
        if da.running {
            match da.fifo.pop_front() {
                None => {
                    da.running = false;
                    if !std::mem::take(&mut da.stopping) {
                        self.calls.push("D/A ran dry".into());
                    }
                }
                Some(code) => {
                    self.pin = to_volts(code);
                    self.dac.push(self.pin);
                    if da.stopping && da.fifo.is_empty() {
                        da.running = false;
                        da.stopping = false;
                    }
                }
            }
        }
        self.pins.push_back(self.pin);
        while self.pins.len() > 64 {
            self.pins.pop_front();
        }
        let readback = self
            .pins
            .get(self.pins.len().saturating_sub(1 + FAKE_READBACK_DELAY))
            .copied()
            .unwrap_or(0.0);
        let tick = self.tick;
        self.tick += 1;
        let ad = &mut self.subs[AD];
        if ad.running {
            match ad.ready.front().copied() {
                None => {
                    ad.running = false;
                    self.calls.push("A/D ran dry".into());
                }
                Some(b) => {
                    let buf = self.bufs.get_mut(&b).expect("queued buffer");
                    for (k, ch) in ad.list.iter().enumerate() {
                        let v = if *ch == READBACK_CHANNEL {
                            readback
                        } else {
                            (self.input)(tick, *ch)
                        };
                        let code = to_code(v * ad.gains[k]);
                        let at = (ad.pos + k) * w;
                        buf.bytes[at..at + w].copy_from_slice(&code.to_le_bytes()[..w]);
                    }
                    ad.pos += ad.list.len();
                    if ad.pos + ad.list.len() > buf.max {
                        buf.valid = ad.pos;
                        ad.pos = 0;
                        ad.ready.pop_front();
                        ad.done.push_back(b);
                    }
                }
            }
        }
    }

    fn sub(&self, ss: Hdass) -> Result<usize, Ecode> {
        match ss.0 {
            H_AD => Ok(AD),
            H_DA => Ok(DA),
            _ => Err(OLBADSSHANDLE),
        }
    }

    fn idle(&self, s: usize) -> Result<(), Ecode> {
        if self.subs[s].running {
            Err(OLALREADYRUNNING)
        } else {
            Ok(())
        }
    }

    fn start_sub(&mut self, s: usize) -> Result<(), Ecode> {
        let sub = &mut self.subs[s];
        if !sub.configured {
            return Err(OLNOTCONFIGURED);
        }
        if sub.running {
            return Err(OLALREADYRUNNING);
        }
        if sub.flow == OL_DF_CONTINUOUS && sub.ready.is_empty() {
            return Err(OLNOREADYBUFFERS);
        }
        sub.running = true;
        sub.stopping = false;
        sub.pos = 0;
        sub.fifo.clear();
        self.pull_fifo();
        Ok(())
    }
}

/// The fake SDK.
pub(crate) struct Fake(Arc<Mutex<St>>);

/// A handle on the fake for the test to look and poke.
#[derive(Clone)]
pub(crate) struct FakeProbe(Arc<Mutex<St>>);

impl Fake {
    pub fn new(p: FakeParams) -> Self {
        Fake(Arc::new(Mutex::new(St {
            p,
            wall0: std::time::Instant::now(),
            manual: 0.0,
            t_done: 0.0,
            tick: 0,
            removed: false,
            subs: [Sub::default(), Sub::default()],
            bufs: HashMap::new(),
            next: 100,
            lists: HashMap::new(),
            coupling: HashMap::new(),
            excitation: HashMap::new(),
            excitation_a: HashMap::new(),
            calls: Vec::new(),
            pin: 0.0,
            pins: VecDeque::new(),
            dac: Vec::new(),
            input: Box::new(|_, _| 0.0),
            hold_done: false,
            failing_stops: 0,
        })))
    }

    pub fn probe(&self) -> FakeProbe {
        FakeProbe(Arc::clone(&self.0))
    }

    /// Lock, catch the clock up, refuse after removal.
    fn live(&self) -> Result<MutexGuard<'_, St>, Ecode> {
        let mut s = self.0.lock().unwrap_or_else(|p| p.into_inner());
        if s.removed {
            return Err(OLBADDEVHANDLE);
        }
        s.catch_up();
        Ok(s)
    }

    fn with_sub<T>(
        &self,
        ss: Hdass,
        f: impl FnOnce(&mut St, usize) -> Result<T, Ecode>,
    ) -> Result<T, Ecode> {
        let mut s = self.live()?;
        let i = s.sub(ss)?;
        f(&mut s, i)
    }

    fn set_idle(&self, ss: Hdass, f: impl FnOnce(&mut Sub)) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.idle(i)?;
            f(&mut s.subs[i]);
            Ok(())
        })
    }
}

/// What the pin plays for `volts` handed to the fake's D/A.
pub(crate) fn played(volts: f64) -> f64 {
    to_volts(to_code(volts))
}

impl FakeProbe {
    fn st(&self) -> MutexGuard<'_, St> {
        let mut s = self.0.lock().unwrap_or_else(|p| p.into_inner());
        if !s.removed {
            s.catch_up();
        }
        s
    }

    pub fn advance(&self, seconds: f64) {
        let mut s = self.0.lock().unwrap_or_else(|p| p.into_inner());
        s.manual += seconds;
        if !s.removed {
            s.catch_up();
        }
    }

    pub fn dac_history(&self) -> Vec<f64> {
        self.st().dac.clone()
    }

    pub fn pin_v(&self) -> f64 {
        self.st().pin
    }

    pub fn output_running(&self) -> bool {
        self.st().subs[DA].running
    }

    pub fn input_running(&self) -> bool {
        self.st().subs[AD].running
    }

    /// Unplug the module.
    pub fn remove(&self) {
        let mut s = self.st();
        s.removed = true;
        s.subs[AD].running = false;
        s.subs[DA].running = false;
        s.pin = 0.0;
    }

    /// The analog inputs, volts at the connector: `f(tick, channel)`.
    pub fn set_input(&self, f: impl Fn(u64, u32) -> f64 + Send + 'static) {
        self.st().input = Box::new(f);
    }

    /// The host stops getting finished buffers back: the done queue looks
    /// empty, so nothing is returned to ready.
    pub fn hold_done(&self, on: bool) {
        self.st().hold_done = on;
    }

    /// Refuse the next `n` D/A stops and aborts.
    pub fn fail_output_stops(&self, n: u32) {
        self.st().failing_stops = n;
    }

    /// Take every buffer off the A/D's ready queue (as if the host never
    /// returned them): the A/D runs dry at its next sample.
    pub fn starve_input(&self) {
        let mut s = self.st();
        let keep = if s.subs[AD].pos > 0 { 1 } else { 0 };
        let ad = &mut s.subs[AD];
        ad.ready.truncate(keep);
        if keep == 0 {
            ad.pos = 0;
        }
    }

    /// The calls logged so far.
    pub fn calls(&self) -> Vec<String> {
        self.st().calls.clone()
    }

    pub fn coupling(&self, ch: u32) -> Option<u32> {
        self.st().coupling.get(&ch).copied()
    }

    pub fn excitation(&self, ch: u32) -> Option<u32> {
        self.st().excitation.get(&ch).copied()
    }

    pub fn excitation_a(&self, ch: u32) -> Option<f64> {
        self.st().excitation_a.get(&ch).copied()
    }

    /// The A/D's channel list: (channel, gain).
    pub fn ad_list(&self) -> Vec<(u32, f64)> {
        let s = self.st();
        s.subs[AD]
            .list
            .iter()
            .copied()
            .zip(s.subs[AD].gains.iter().copied())
            .collect()
    }

    pub fn da_flow(&self) -> u32 {
        self.st().subs[DA].flow
    }

    pub fn wrap_modes(&self) -> (u32, u32) {
        let s = self.st();
        (s.subs[AD].wrap, s.subs[DA].wrap)
    }

    /// Buffers allocated and not freed.
    pub fn live_buffers(&self) -> usize {
        self.st().bufs.len()
    }
}

impl OlApi for Fake {
    fn enum_boards(&self) -> Result<Vec<String>, Ecode> {
        let s = self.live()?;
        Ok(s.p.boards.iter().map(|b| b.0.clone()).collect())
    }

    fn board_model(&self, name: &str) -> Result<String, Ecode> {
        let s = self.live()?;
        s.p.boards
            .iter()
            .find(|b| b.0 == name)
            .map(|b| b.1.clone())
            .ok_or(OLBADDEVHANDLE)
    }

    fn initialize(&self, name: &str) -> Result<Hdev, Ecode> {
        let mut s = self.live()?;
        s.calls.push(format!("olDaInitialize({name})"));
        Ok(Hdev(DEV))
    }

    fn terminate(&self, _dev: Hdev) -> Result<(), Ecode> {
        let mut s = self.live()?;
        s.calls.push("olDaTerminate".into());
        Ok(())
    }

    fn driver_version(&self, _dev: Hdev) -> Result<String, Ecode> {
        let _live = self.live()?;
        Ok("7.8.9".into())
    }

    fn serial_number(&self, _dev: Hdev) -> Option<u32> {
        self.live().ok().map(|_| 1234)
    }

    fn get_dass(&self, _dev: Hdev, ss: u32, element: u32) -> Result<Hdass, Ecode> {
        let _live = self.live()?;
        match (ss, element) {
            (OLSS_AD, 0) => Ok(Hdass(H_AD)),
            (OLSS_DA, 0) => Ok(Hdass(H_DA)),
            _ => Err(OLNOTSUPPORTED),
        }
    }

    fn release_dass(&self, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.calls.push(format!("olDaReleaseDASS({})", name(i)));
            Ok(())
        })
    }

    fn ss_caps(&self, ss: Hdass, cap: u32) -> Result<u32, Ecode> {
        self.with_sub(ss, |s, i| {
            let on = match (i, cap) {
                (AD, OLSSC_SUP_CONTINUOUS) => !s.p.constants_mismatch,
                (_, OLSSC_SUP_CONTINUOUS | OLSSC_SUP_SIMULTANEOUS_START) => true,
                (
                    AD,
                    OLSSC_SUP_AC_COUPLING
                    | OLSSC_SUP_DC_COUPLING
                    | OLSSC_SUP_IEPE
                    | OLSSC_SUP_INTERNAL_EXCITATION_CURRENT_SOURCE,
                ) => true,
                _ => false,
            };
            Ok(u32::from(on))
        })
    }

    fn set_data_flow(&self, ss: Hdass, flow: u32) -> Result<(), Ecode> {
        self.set_idle(ss, |x| {
            x.flow = flow;
            x.configured = false;
        })
    }

    fn set_channel_list_size(&self, ss: Hdass, n: u32) -> Result<(), Ecode> {
        self.set_idle(ss, |x| {
            x.list = vec![0; n as usize];
            x.gains = vec![1.0; n as usize];
            x.configured = false;
        })
    }

    fn set_channel_list_entry(&self, ss: Hdass, entry: u32, chan: u32) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.idle(i)?;
            if i == AD && chan == READBACK_CHANNEL && s.p.refuse_readback {
                return Err(OLNOTSUPPORTED);
            }
            let x = &mut s.subs[i];
            *x.list.get_mut(entry as usize).ok_or(OLNOTSUPPORTED)? = chan;
            x.configured = false;
            Ok(())
        })
    }

    fn set_gain_list_entry(&self, ss: Hdass, entry: u32, gain: f64) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.idle(i)?;
            if gain != 1.0 && gain != 10.0 {
                return Err(OLNOTSUPPORTED);
            }
            let x = &mut s.subs[i];
            *x.gains.get_mut(entry as usize).ok_or(OLNOTSUPPORTED)? = gain;
            Ok(())
        })
    }

    fn set_trigger(&self, ss: Hdass, trigger: u32) -> Result<(), Ecode> {
        if trigger != OL_TRG_SOFT {
            return Err(OLNOTSUPPORTED);
        }
        self.set_idle(ss, |_| {})
    }

    fn set_clock_source(&self, ss: Hdass, source: u32) -> Result<(), Ecode> {
        if source != OL_CLK_INTERNAL {
            return Err(OLNOTSUPPORTED);
        }
        self.set_idle(ss, |_| {})
    }

    fn set_clock_frequency(&self, ss: Hdass, hz: f64) -> Result<(), Ecode> {
        self.set_idle(ss, |x| x.req_hz = hz)
    }

    fn clock_frequency(&self, ss: Hdass) -> Result<f64, Ecode> {
        self.with_sub(ss, |s, i| Ok(s.subs[i].hz))
    }

    fn set_wrap_mode(&self, ss: Hdass, mode: u32) -> Result<(), Ecode> {
        self.set_idle(ss, |x| x.wrap = mode)
    }

    fn set_coupling(&self, ss: Hdass, chan: u32, coupling: u32) -> Result<(), Ecode> {
        self.with_sub(ss, |s, _| {
            s.coupling.insert(chan, coupling);
            Ok(())
        })
    }

    fn set_excitation_source(&self, ss: Hdass, chan: u32, source: u32) -> Result<(), Ecode> {
        self.with_sub(ss, |s, _| {
            s.excitation.insert(chan, source);
            Ok(())
        })
    }

    fn set_excitation_value(&self, ss: Hdass, chan: u32, amps: f64) -> Result<(), Ecode> {
        self.with_sub(ss, |s, _| {
            s.excitation_a.insert(chan, amps);
            Ok(())
        })
    }

    fn config(&self, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.idle(i)?;
            let x = &mut s.subs[i];
            if x.list.is_empty() && x.flow == OL_DF_CONTINUOUS {
                return Err(OLNOTCONFIGURED);
            }
            // The actual rate is known after configuration, as the SDK's
            // manual says; the PLL model is the emulator's.
            x.hz = pll_rate(x.req_hz.max(1.0));
            x.configured = true;
            s.calls.push(format!("olDaConfig({})", name(i)));
            Ok(())
        })
    }

    fn start(&self, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            if s.subs[i].on_list.is_some() {
                s.calls.push(format!(
                    "REFUSED olDaStart({}) on a listed subsystem",
                    name(i)
                ));
                return Err(OLSSHANDLEALREADYONLIST);
            }
            s.start_sub(i)?;
            s.calls.push(format!("olDaStart({})", name(i)));
            Ok(())
        })
    }

    fn stop(&self, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.calls.push(format!("olDaStop({})", name(i)));
            if i == DA && s.refuse_stop() {
                return Err(FAKE_STOP_REFUSED);
            }
            let x = &mut s.subs[i];
            if !x.running {
                return Ok(());
            }
            if i == AD {
                x.running = false;
                if x.pos > 0 {
                    let b = x.ready.pop_front().expect("in process");
                    let pos = x.pos;
                    x.pos = 0;
                    x.done.push_back(b);
                    s.bufs.get_mut(&b).expect("buffer").valid = pos;
                }
            } else {
                x.stopping = true;
            }
            Ok(())
        })
    }

    fn abort(&self, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.calls.push(format!("olDaAbort({})", name(i)));
            if i == DA && s.refuse_stop() {
                return Err(FAKE_STOP_REFUSED);
            }
            let x = &mut s.subs[i];
            x.running = false;
            x.stopping = false;
            x.pos = 0;
            x.fifo.clear();
            Ok(())
        })
    }

    fn flush_buffers(&self, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            s.idle(i)?;
            let x = &mut s.subs[i];
            while let Some(b) = x.ready.pop_front() {
                x.done.push_back(b);
            }
            x.pos = 0;
            Ok(())
        })
    }

    fn is_running(&self, ss: Hdass) -> Result<bool, Ecode> {
        self.with_sub(ss, |s, i| Ok(s.subs[i].running))
    }

    fn range(&self, ss: Hdass) -> Result<(f64, f64), Ecode> {
        self.with_sub(ss, |_, _| Ok((10.0, -10.0)))
    }

    fn resolution(&self, ss: Hdass) -> Result<u32, Ecode> {
        self.with_sub(ss, |_, _| Ok(RES))
    }

    fn encoding(&self, ss: Hdass) -> Result<u32, Ecode> {
        self.with_sub(ss, |_, _| Ok(OL_ENC_BINARY))
    }

    fn put_buffer(&self, ss: Hdass, buf: Hbuf) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            if !s.bufs.contains_key(&buf.0) {
                return Err(OLBADBUFFERHANDLE);
            }
            let x = &mut s.subs[i];
            if x.ready.contains(&buf.0) || x.done.contains(&buf.0) {
                return Err(OLBADBUFFERHANDLE);
            }
            x.ready.push_back(buf.0);
            s.pull_fifo();
            Ok(())
        })
    }

    fn get_buffer(&self, ss: Hdass) -> Result<Option<Hbuf>, Ecode> {
        self.with_sub(ss, |s, i| {
            if s.hold_done {
                return Ok(None);
            }
            Ok(s.subs[i].done.pop_front().map(Hbuf))
        })
    }

    fn queue_size(&self, ss: Hdass, queue: u32) -> Result<u32, Ecode> {
        self.with_sub(ss, |s, i| {
            let x = &s.subs[i];
            Ok(match queue {
                OL_QUE_READY => x.ready.len() as u32,
                OL_QUE_DONE if s.hold_done => 0,
                OL_QUE_DONE => x.done.len() as u32,
                _ => return Err(OLNOTSUPPORTED),
            })
        })
    }

    fn put_single_value(&self, ss: Hdass, code: i32, chan: u32, gain: f64) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            let x = &s.subs[i];
            if i != DA || x.flow != OL_DF_SINGLEVALUE || !x.configured || x.running {
                return Err(OLNOTCONFIGURED);
            }
            if chan != 0 || gain != 1.0 {
                return Err(OLNOTSUPPORTED);
            }
            s.pin = to_volts(code as u32);
            s.calls.push(format!("olDaPutSingleValue(DA, {code:#x})"));
            Ok(())
        })
    }

    fn ss_list(&self) -> Result<HssList, Ecode> {
        let mut s = self.live()?;
        s.next += 1;
        let id = s.next;
        s.lists.insert(id, Vec::new());
        s.calls.push("olDaGetSSList".into());
        Ok(HssList(id))
    }

    fn put_on_ss_list(&self, list: HssList, ss: Hdass) -> Result<(), Ecode> {
        self.with_sub(ss, |s, i| {
            if s.subs[i].on_list.is_some() {
                return Err(OLSSHANDLEALREADYONLIST);
            }
            s.lists.get_mut(&list.0).ok_or(OLBADSSHANDLE)?.push(i);
            s.subs[i].on_list = Some(list.0);
            s.subs[i].prestarted = false;
            s.calls.push(format!("olDaPutDassToSSList({})", name(i)));
            Ok(())
        })
    }

    fn ss_prestart(&self, list: HssList) -> Result<(), Ecode> {
        let mut s = self.live()?;
        let members = s.lists.get(&list.0).cloned().ok_or(OLBADSSHANDLE)?;
        for i in &members {
            if !s.subs[*i].configured || s.subs[*i].running {
                return Err(OLNOTCONFIGURED);
            }
        }
        for i in members {
            s.subs[i].prestarted = true;
        }
        s.calls.push("olDaSimultaneousPrestart".into());
        Ok(())
    }

    fn ss_start(&self, list: HssList) -> Result<(), Ecode> {
        let mut s = self.live()?;
        let members = s.lists.get(&list.0).cloned().ok_or(OLBADSSHANDLE)?;
        if members.iter().any(|i| !s.subs[*i].prestarted) {
            return Err(OLNOTPRESTARTED);
        }
        for i in &members {
            s.start_sub(*i)?;
            s.subs[*i].prestarted = false;
        }
        s.calls.push("olDaSimultaneousStart".into());
        Ok(())
    }

    fn release_ss_list(&self, list: HssList) -> Result<(), Ecode> {
        let mut s = self.live()?;
        let members = s.lists.remove(&list.0).ok_or(OLBADSSHANDLE)?;
        for i in members {
            s.subs[i].on_list = None;
            s.subs[i].prestarted = false;
        }
        s.calls.push("olDaReleaseSSList".into());
        Ok(())
    }

    fn error_text(&self, code: Ecode) -> String {
        format!("fake SDK error {code}")
    }

    fn alloc_buffer(&self, samples: u32, sample_bytes: u32) -> Result<Hbuf, Ecode> {
        let mut s = self.live()?;
        if sample_bytes < s.p.width {
            return Err(OLBADSAMPLESIZE);
        }
        s.next += 1;
        let id = s.next;
        let w = s.p.width as usize;
        s.bufs.insert(
            id,
            Buf {
                bytes: vec![0; samples as usize * w],
                max: samples as usize,
                valid: 0,
            },
        );
        Ok(Hbuf(id))
    }

    fn free_buffer(&self, buf: Hbuf) -> Result<(), Ecode> {
        let mut s = self.live()?;
        if s.subs
            .iter()
            .any(|x| x.ready.contains(&buf.0) || x.done.contains(&buf.0))
        {
            return Err(OLBADBUFFERHANDLE);
        }
        s.bufs.remove(&buf.0).map(|_| ()).ok_or(OLBADBUFFERHANDLE)
    }

    fn data_width(&self, buf: Hbuf) -> Result<u32, Ecode> {
        let s = self.live()?;
        s.bufs.get(&buf.0).ok_or(OLBADBUFFERHANDLE)?;
        Ok(s.p.width)
    }

    fn data_bits(&self, buf: Hbuf) -> Result<u32, Ecode> {
        let s = self.live()?;
        s.bufs.get(&buf.0).ok_or(OLBADBUFFERHANDLE)?;
        Ok(RES)
    }

    fn valid_samples(&self, buf: Hbuf) -> Result<u32, Ecode> {
        let s = self.live()?;
        Ok(s.bufs.get(&buf.0).ok_or(OLBADBUFFERHANDLE)?.valid as u32)
    }

    fn set_valid_samples(&self, buf: Hbuf, n: u32) -> Result<(), Ecode> {
        let mut s = self.live()?;
        let b = s.bufs.get_mut(&buf.0).ok_or(OLBADBUFFERHANDLE)?;
        if n as usize > b.max {
            return Err(OLTOOMANYSAMPLES);
        }
        b.valid = n as usize;
        Ok(())
    }

    fn read_samples(&self, buf: Hbuf, n: u32, width: u32, out: &mut Vec<u8>) -> Result<(), Ecode> {
        let s = self.live()?;
        let b = s.bufs.get(&buf.0).ok_or(OLBADBUFFERHANDLE)?;
        let bytes = n as usize * width as usize;
        if bytes > b.bytes.len() {
            return Err(OLTOOMANYSAMPLES);
        }
        out.clear();
        out.extend_from_slice(&b.bytes[..bytes]);
        Ok(())
    }

    fn write_samples(&self, buf: Hbuf, bytes: &[u8]) -> Result<(), Ecode> {
        let mut s = self.live()?;
        let b = s.bufs.get_mut(&buf.0).ok_or(OLBADBUFFERHANDLE)?;
        if bytes.len() > b.bytes.len() {
            return Err(OLTOOMANYSAMPLES);
        }
        b.bytes[..bytes.len()].copy_from_slice(bytes);
        Ok(())
    }
}
