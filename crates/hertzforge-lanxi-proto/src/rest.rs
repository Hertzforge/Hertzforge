//! The module's commands for recording inputs, as typed calls (pages 15 to 49).
//!
//! A recording goes through the module's states in order (pages 16 and 17): open,
//! create, set the inputs, ask for the streams' ports, connect to them all, start, stop,
//! finish, close. The module refuses a command out of order, and this file does not
//! keep a second copy of its state.
//!
//! What a module can do is read from the module. A list it does not send is empty
//! here, so what depends on it is refused.

use crate::http::{Client, HttpError};
use serde::de::DeserializeOwned;
use serde::Deserialize;
use serde_json::{json, Map, Value};
use std::fmt;

/// The bandwidths a setup may name, with the sample rate each one gives, which is 2.56
/// times it (page 28).
pub const BANDWIDTHS: [(u32, &str); 13] = [
    (128, "50 Hz"),
    (256, "100 Hz"),
    (512, "200 Hz"),
    (1_024, "400 Hz"),
    (2_048, "800 Hz"),
    (4_096, "1.6 kHz"),
    (8_192, "3.2 kHz"),
    (16_384, "6.4 kHz"),
    (32_768, "12.8 kHz"),
    (65_536, "25.6 kHz"),
    (131_072, "51.2 kHz"),
    (262_144, "102.4 kHz"),
    (524_288, "204.8 kHz"),
];

/// Where the module is in its state machine (pages 16 and 19).
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(from = "String")]
pub enum ModuleState {
    Idle,
    RecorderOpened,
    RecorderConfiguring,
    RecorderStreaming,
    RecorderRecording,
    /// Any other, a firmware update for one (page 96), by the module's name for it.
    Other(String),
}

impl From<String> for ModuleState {
    fn from(s: String) -> Self {
        match s.as_str() {
            "Idle" => ModuleState::Idle,
            "RecorderOpened" => ModuleState::RecorderOpened,
            "RecorderConfiguring" => ModuleState::RecorderConfiguring,
            "RecorderStreaming" => ModuleState::RecorderStreaming,
            "RecorderRecording" => ModuleState::RecorderRecording,
            _ => ModuleState::Other(s),
        }
    }
}

/// `module/info` (pages 23 to 25), the members a backend needs.
#[derive(Debug, Clone, PartialEq, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct ModuleInfo {
    pub module: ModuleIdentity,
    pub module_state: ModuleState,
    /// `permanentLicense` or `noLicense`.
    pub license: Option<String>,
    #[serde(default)]
    pub number_of_input_channels: u32,
    #[serde(default)]
    pub number_of_output_channels: u32,
    #[serde(default)]
    pub supported_sample_rates: Vec<u32>,
    #[serde(default)]
    pub supported_ranges: Vec<String>,
    #[serde(default)]
    pub supported_filters: Vec<String>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct ModuleIdentity {
    pub serial: u64,
    #[serde(rename = "type")]
    pub kind: ModuleType,
    pub version: ModuleVersion,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct ModuleType {
    /// The type number, such as `3160`.
    pub number: String,
    #[serde(default)]
    pub model: String,
    #[serde(default)]
    pub variant: String,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct ModuleVersion {
    pub firmware: String,
}

impl ModuleInfo {
    /// The smallest input range that covers `volts`, by the module's name for it, with
    /// its size in volts. `None` when no range does.
    pub fn range_for(&self, volts: f64) -> Option<(&str, f64)> {
        self.supported_ranges
            .iter()
            .filter_map(|name| Some((name.as_str(), range_volts(name)?)))
            .filter(|(_, v)| *v >= volts)
            .min_by(|a, b| a.1.total_cmp(&b.1))
    }
}

/// The volts of a range such as `10 Vpeak` (page 30). A name in any other form has
/// none, and is not used.
fn range_volts(name: &str) -> Option<f64> {
    let v: f64 = name.strip_suffix("Vpeak")?.trim().parse().ok()?;
    (v.is_finite() && v > 0.0).then_some(v)
}

/// `onchange` (pages 45 to 47), the members a backend needs.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "camelCase")]
pub struct Status {
    pub module_state: ModuleState,
    /// Goes up when anything reported here changes.
    pub last_update_tag: u64,
    pub input_status: Option<String>,
}

#[derive(Deserialize)]
#[serde(rename_all = "camelCase")]
struct SocketPorts {
    tcp_ports: Vec<u16>,
}

/// How one enabled input is set.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct InputChannel {
    /// 1 is the first (page 29).
    pub channel: u32,
    /// One of [`ModuleInfo::supported_ranges`].
    pub range: String,
    /// The high-pass filter, one of [`ModuleInfo::supported_filters`].
    pub filter: String,
    /// The constant-current supply for an IEPE sensor.
    pub ccld: bool,
    /// The connector's shell is not tied to ground.
    pub floating: bool,
}

/// Why a setup was not made. The module was not asked.
#[derive(Debug, Clone, PartialEq, Eq)]
pub enum SetupError {
    NoChannels,
    Rate {
        asked: u32,
        has: Vec<u32>,
    },
    Channel {
        asked: u32,
        has: u32,
    },
    ChannelTwice(u32),
    Range {
        channel: u32,
        asked: String,
        has: Vec<String>,
    },
    Filter {
        channel: u32,
        asked: String,
        has: Vec<String>,
    },
    /// The module's own default setup is not in the guide's form.
    Default(&'static str),
}

impl fmt::Display for SetupError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            SetupError::NoChannels => write!(f, "no LAN-XI input is enabled"),
            SetupError::Rate { asked, has } => write!(
                f,
                "the LAN-XI module does not sample at {asked} S/s; it has {has:?}"
            ),
            SetupError::Channel { asked, has } => write!(
                f,
                "the LAN-XI module has no input {asked}; it has {has}, counted from 1"
            ),
            SetupError::ChannelTwice(c) => write!(f, "LAN-XI input {c} is set twice"),
            SetupError::Range {
                channel,
                asked,
                has,
            } => write!(
                f,
                "LAN-XI input {channel} has no range {asked:?}; the module has {has:?}"
            ),
            SetupError::Filter {
                channel,
                asked,
                has,
            } => write!(
                f,
                "LAN-XI input {channel} has no filter {asked:?}; the module has {has:?}"
            ),
            SetupError::Default(what) => {
                write!(f, "the LAN-XI module's default setup has no {what}")
            }
        }
    }
}

impl std::error::Error for SetupError {}

/// The body that sets the inputs (pages 26 to 32), streamed in volts, each to a socket
/// of its own.
///
/// One socket for all of them would leave a guess: the guide does not say which input a
/// signal id is. With one for each, it says which is whose ([`Recorder::stream_ports`]).
///
/// It starts from the module's own default setup, because the guide does not say which
/// members may be left out and they differ between modules. Every input the caller did
/// not name is switched off. The 200 V polarization supply and the bridge excitation
/// are switched off on all of them, so no input is sent a voltage nobody asked for.
pub fn input_setup(
    default: &Value,
    info: &ModuleInfo,
    sample_rate: u32,
    inputs: &[InputChannel],
) -> Result<Value, SetupError> {
    if inputs.is_empty() {
        return Err(SetupError::NoChannels);
    }
    let bandwidth = BANDWIDTHS
        .iter()
        .find(|(rate, _)| *rate == sample_rate && info.supported_sample_rates.contains(rate))
        .map(|(_, name)| *name)
        .ok_or_else(|| SetupError::Rate {
            asked: sample_rate,
            has: info.supported_sample_rates.clone(),
        })?;
    for (i, input) in inputs.iter().enumerate() {
        let channel = input.channel;
        if channel == 0 || channel > info.number_of_input_channels {
            return Err(SetupError::Channel {
                asked: channel,
                has: info.number_of_input_channels,
            });
        }
        if inputs[..i].iter().any(|c| c.channel == channel) {
            return Err(SetupError::ChannelTwice(channel));
        }
        if !info.supported_ranges.contains(&input.range) {
            return Err(SetupError::Range {
                channel,
                asked: input.range.clone(),
                has: info.supported_ranges.clone(),
            });
        }
        if !info.supported_filters.contains(&input.filter) {
            return Err(SetupError::Filter {
                channel,
                asked: input.filter.clone(),
                has: info.supported_filters.clone(),
            });
        }
    }
    let mut setup = default.clone();
    let mut set = 0;
    for c in objects(&mut setup, "channels").ok_or(SetupError::Default("channels"))? {
        let c = c.ok_or(SetupError::Default("channels"))?;
        let number = c
            .get("channel")
            .and_then(Value::as_u64)
            .ok_or(SetupError::Default("channel number"))?;
        let input = inputs.iter().find(|i| u64::from(i.channel) == number);
        c.insert("enabled".into(), json!(input.is_some()));
        // These have to be the same on every channel (pages 28 to 30).
        c.insert("bandwidth".into(), json!(bandwidth));
        c.insert("destinations".into(), json!(["multiSocket"]));
        c.insert("polVolt".into(), json!(false));
        // Only a bridge module has it.
        if c.contains_key("bridgeExcOn") {
            c.insert("bridgeExcOn".into(), json!(false));
        }
        let Some(input) = input else {
            c.insert("ccld".into(), json!(false));
            continue;
        };
        c.insert("ccld".into(), json!(input.ccld));
        c.insert("range".into(), json!(input.range));
        c.insert("filter".into(), json!(input.filter));
        c.insert("floating".into(), json!(input.floating));
        // Volts from the module: the channel table's sensitivity is applied once, by
        // the code every other station uses.
        let transducer = c
            .get_mut("transducer")
            .and_then(Value::as_object_mut)
            .ok_or(SetupError::Default("transducer"))?;
        transducer.insert("sensitivity".into(), json!(1));
        transducer.insert("unit".into(), json!("V"));
        set += 1;
    }
    if set != inputs.len() {
        return Err(SetupError::Default("entry for every input, once each"));
    }
    for c in objects(&mut setup, "canChannels").into_iter().flatten() {
        let c = c.ok_or(SetupError::Default("canChannels"))?;
        c.insert("enabled".into(), json!(false));
        c.insert("destinations".into(), json!(["multiSocket"]));
    }
    Ok(setup)
}

fn objects<'a>(
    setup: &'a mut Value,
    member: &str,
) -> Option<impl Iterator<Item = Option<&'a mut Map<String, Value>>>> {
    let list = setup.get_mut(member)?.as_array_mut()?;
    Some(list.iter_mut().map(Value::as_object_mut))
}

/// Whether a command the module took is done.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
#[must_use]
pub enum Done {
    /// The module is in its new state (page 92).
    Yes,
    /// The module will do it later. Its state says when.
    Pending,
}

/// The recorder of one module.
#[derive(Debug, Clone, Copy)]
pub struct Recorder {
    client: Client,
}

impl Recorder {
    pub fn new(client: Client) -> Self {
        Recorder { client }
    }

    pub fn info(&self) -> Result<ModuleInfo, HttpError> {
        self.read("/rest/rec/module/info")
    }

    /// The state now. The form of this request that waits up to 30 s for a change
    /// (page 46) is not offered: a caller that has to stop a run must not be in it.
    pub fn status(&self) -> Result<Status, HttpError> {
        self.read("/rest/rec/onchange")
    }

    /// Open the recorder on this module alone. Sensor detection is off: the channel
    /// table says what is connected, and the recorder opens faster (page 20).
    pub fn open(&self) -> Result<Done, HttpError> {
        self.put(
            "/rest/rec/open",
            &json!({"performTransducerDetection": false, "singleModule": true}),
        )
    }

    pub fn create(&self) -> Result<Done, HttpError> {
        self.command("PUT", "/rest/rec/create")
    }

    /// Drop a configuration that was created and not set.
    pub fn cancel(&self) -> Result<Done, HttpError> {
        self.command("PUT", "/rest/rec/cancel")
    }

    /// The module's own setup, for [`input_setup`] to start from.
    pub fn default_inputs(&self) -> Result<Value, HttpError> {
        self.read("/rest/rec/channels/input/default")
    }

    /// Set the inputs to a body [`input_setup`] made.
    pub fn set_inputs(&self, setup: &Value) -> Result<Done, HttpError> {
        self.put("/rest/rec/channels/input", setup)
    }

    /// The port of each enabled input's stream, the first enabled input first (page 48).
    /// All of them have to be connected before [`start`](Self::start) (page 17).
    pub fn stream_ports(&self) -> Result<Vec<u16>, HttpError> {
        let ports: SocketPorts = self.read("/rest/rec/destination/sockets")?;
        if ports.tcp_ports.contains(&0) {
            return Err(HttpError::Malformed("a stream port of 0"));
        }
        Ok(ports.tcp_ports)
    }

    pub fn start(&self) -> Result<Done, HttpError> {
        self.command("POST", "/rest/rec/measurements")
    }

    /// Stop streaming. The inputs may end at different samples (page 48).
    pub fn stop(&self) -> Result<Done, HttpError> {
        self.command("PUT", "/rest/rec/measurements/stop")
    }

    pub fn finish(&self) -> Result<Done, HttpError> {
        self.command("PUT", "/rest/rec/finish")
    }

    pub fn close(&self) -> Result<Done, HttpError> {
        self.command("PUT", "/rest/rec/close")
    }

    fn read<T: DeserializeOwned>(&self, path: &'static str) -> Result<T, HttpError> {
        let answer = self.client.request("GET", path, b"")?;
        serde_json::from_slice(&answer.body)
            .map_err(|_| HttpError::Malformed("its JSON is not in the guide's form"))
    }

    fn put(&self, path: &'static str, body: &Value) -> Result<Done, HttpError> {
        self.send("PUT", path, body.to_string().as_bytes())
    }

    fn command(&self, method: &'static str, path: &'static str) -> Result<Done, HttpError> {
        self.send(method, path, b"")
    }

    fn send(
        &self,
        method: &'static str,
        path: &'static str,
        body: &[u8],
    ) -> Result<Done, HttpError> {
        let answer = self.client.request(method, path, body)?;
        Ok(if answer.pending {
            Done::Pending
        } else {
            Done::Yes
        })
    }
}
