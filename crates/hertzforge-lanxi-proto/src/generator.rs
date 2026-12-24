//! A module's generator, playing samples sent to it (pages 57 to 68): the words they are
//! sent as, and the commands.
//!
//! The guide gives no figure for the volts at full scale, so nothing here is in volts. A
//! sample is a fraction of the generator's digital full scale, and what that is worth at
//! the connector has to be measured.

use crate::http::{Client, HttpError, Refusal};
use crate::rest::Done;
use serde_json::{json, Value};
use std::fmt;

/// At a gain below this the module switches a 30 dB attenuator in (page 61), so a gain
/// that is changed across it changes more than the level.
pub const ATTENUATOR_GAIN: f64 = 0.0316227766;
/// The highest gain (page 61).
pub const GAIN_MAX: f64 = 0.999999;
/// Samples each generator is sent before it is started, three times 6,000 (page 58).
pub const FILL_SAMPLES: usize = 18_000;
/// The rates a Type 3160 takes samples at, each with its `samplingRate` (page 62). It is
/// the only type the guide gives figures for.
pub const STREAM_RATES: [(u32, u32); 4] = [(131_072, 0), (65_536, 1), (32_768, 2), (16_384, 3)];

/// Full scale of the 24 bits used.
const FULL_SCALE: f64 = 8_388_608.0;

/// A sample that cannot be sent. It is refused, never limited: a limited sample is a
/// different signal.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct NotASample(pub f64);

impl fmt::Display for NotASample {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(
            f,
            "{} of full scale is not a sample a LAN-XI generator can play",
            self.0
        )
    }
}

impl std::error::Error for NotASample {}

/// One sample as it is sent: a little-endian 32-bit word whose upper 24 bits are used
/// (page 62). `fraction` is of digital full scale, over -1 to 1 without the ends.
pub fn word(fraction: f64) -> Result<[u8; 4], NotASample> {
    let count = (fraction * FULL_SCALE).round();
    if count.is_nan() || count.abs() >= FULL_SCALE {
        return Err(NotASample(fraction));
    }
    Ok(((count as i32) << 8).to_le_bytes())
}

/// One output, playing one stream.
#[derive(Debug, Clone, Copy, PartialEq)]
pub struct StreamedOutput {
    /// 1 is the first.
    pub number: u32,
    /// [`ATTENUATOR_GAIN`] to [`GAIN_MAX`].
    pub gain: f64,
    /// One of [`STREAM_RATES`].
    pub rate: u32,
}

/// Why an output was not set up.
#[derive(Debug, Clone, PartialEq)]
pub enum OutputError {
    Gain(f64),
    Rate(u32),
    /// The module took the setup and says this output's stream has this error code.
    Code(u64),
    Http(HttpError),
}

impl fmt::Display for OutputError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            OutputError::Gain(g) => write!(
                f,
                "a LAN-XI generator gain is {ATTENUATOR_GAIN} to {GAIN_MAX} here, not {g}"
            ),
            OutputError::Rate(r) => write!(
                f,
                "a LAN-XI generator is not sent samples at {r} S/s; it takes {:?}",
                STREAM_RATES.map(|(rate, _)| rate)
            ),
            OutputError::Code(c) => write!(
                f,
                "the LAN-XI module gives error code {c} for the output's stream"
            ),
            OutputError::Http(e) => e.fmt(f),
        }
    }
}

impl std::error::Error for OutputError {}

impl From<HttpError> for OutputError {
    fn from(e: HttpError) -> Self {
        OutputError::Http(e)
    }
}

/// The path of the setup. The guide gives it both ways on one page (page 59).
const OUTPUT_PATHS: [&str; 2] = ["/rest/rec/generator/output", "/rest/generator/output"];

/// The generators of one module.
#[derive(Debug, Clone, Copy)]
pub struct Generator {
    client: Client,
}

/// Where an output's samples go.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct OutputPort {
    pub port: u16,
    /// Which of the guide's two paths the module took.
    pub path: &'static str,
}

impl Generator {
    pub fn new(client: Client) -> Self {
        Generator { client }
    }

    /// Start the clock if it is not running, and stop and reset these outputs (page 66).
    pub fn prepare(&self, numbers: &[u32]) -> Result<Done, HttpError> {
        self.put("/rest/rec/generator/prepare", &outputs(numbers))
    }

    /// Set each output to play a stream of its own, and learn where to send it, in the
    /// order given. No offset is added and the second input is off.
    pub fn set_up(&self, all: &[StreamedOutput]) -> Result<Vec<OutputPort>, OutputError> {
        let setup = all.iter().map(setup).collect::<Result<Vec<_>, _>>()?;
        let body = json!({ "outputs": setup }).to_string();
        let ports = |body: &[u8]| -> Result<Option<Vec<u16>>, OutputError> {
            all.iter().map(|o| port_of(body, o.number)).collect()
        };
        let mut missing = None;
        for path in OUTPUT_PATHS {
            let answer = match self.client.request("PUT", path, body.as_bytes()) {
                Err(
                    e @ HttpError::Refused {
                        refusal: Refusal::NoSuchCommand,
                        ..
                    },
                ) => {
                    missing = Some(e);
                    continue;
                }
                other => other?,
            };
            // The ports are in the answer to either method (page 62).
            let found = match ports(&answer.body)? {
                Some(found) => Some(found),
                None => ports(&self.client.request("GET", path, b"")?.body)?,
            };
            let found = found.ok_or(OutputError::Http(HttpError::Malformed(
                "it has no port for the output's stream",
            )))?;
            let at = |port| OutputPort { port, path };
            return Ok(found.into_iter().map(at).collect());
        }
        Err(missing.map_or(
            OutputError::Http(HttpError::Malformed("no path for the output")),
            OutputError::Http,
        ))
    }

    /// Start these outputs, in sync with each other. On a module by itself that is all; the
    /// outputs of a set wait for [`Self::apply`] (page 67).
    pub fn start(&self, numbers: &[u32]) -> Result<Done, HttpError> {
        self.put("/rest/rec/generator/start", &outputs(numbers))
    }

    /// Start every output of a set that has been sent its start command, in sync. For the
    /// set's trigger master, and only in a set (page 67).
    pub fn apply(&self) -> Result<Done, HttpError> {
        self.send("/rest/rec/apply", b"")
    }

    pub fn stop(&self, numbers: &[u32]) -> Result<Done, HttpError> {
        self.put("/rest/rec/generator/stop", &outputs(numbers))
    }

    fn put(&self, path: &'static str, body: &Value) -> Result<Done, HttpError> {
        self.send(path, body.to_string().as_bytes())
    }

    fn send(&self, path: &'static str, body: &[u8]) -> Result<Done, HttpError> {
        let answer = self.client.request("PUT", path, body)?;
        Ok(if answer.pending {
            Done::Pending
        } else {
            Done::Yes
        })
    }
}

fn outputs(numbers: &[u32]) -> Value {
    let all: Vec<Value> = numbers.iter().map(|n| json!({ "number": n })).collect();
    json!({ "outputs": all })
}

fn setup(output: &StreamedOutput) -> Result<Value, OutputError> {
    if !(ATTENUATOR_GAIN..=GAIN_MAX).contains(&output.gain) {
        return Err(OutputError::Gain(output.gain));
    }
    let code = STREAM_RATES
        .iter()
        .find(|(rate, _)| *rate == output.rate)
        .ok_or(OutputError::Rate(output.rate))?
        .1;
    Ok(json!({
        "number": output.number,
        "gain": output.gain,
        "offset": 0.0,
        "floating": false,
        "inputs": [
            {"number": 1, "signalType": "stream", "gain": 1.0, "offset": 0.0,
             "samplingRate": code},
            {"number": 2, "signalType": "none"},
        ],
    }))
}

/// The port in an answer of the guide's form (page 60). An answer in another form, an
/// empty one included, has none.
fn port_of(body: &[u8], output: u32) -> Result<Option<u16>, OutputError> {
    let answer: Value = serde_json::from_slice(body).unwrap_or(Value::Null);
    let numbered = |list: &Value, n: u32| {
        let all = list.as_array()?;
        all.iter().find(|o| o["number"] == json!(n)).cloned()
    };
    let Some(input) = numbered(&answer["outputs"], output).and_then(|o| numbered(&o["inputs"], 1))
    else {
        return Ok(None);
    };
    match input["errorcode"].as_u64() {
        None | Some(0) => {}
        Some(code) => return Err(OutputError::Code(code)),
    }
    let port = input["port"].as_u64().and_then(|p| u16::try_from(p).ok());
    Ok(port.filter(|p| *p != 0))
}

#[cfg(test)]
mod tests {
    use super::*;

    /// RED-MUTATION: drop the shift, flip the sign or write big-endian, and this reds.
    #[test]
    fn a_word_is_the_sample_in_the_upper_24_bits_low_byte_first() {
        assert_eq!(word(0.0), Ok([0, 0, 0, 0]));
        assert_eq!(word(0.5), Ok([0, 0, 0, 0x40]));
        assert_eq!(word(-0.5), Ok([0, 0, 0, 0xC0]));
        // One count of the 24 bits, either way.
        assert_eq!(word(1.0 / FULL_SCALE), Ok([0, 1, 0, 0]));
        assert_eq!(word(-1.0 / FULL_SCALE), Ok([0, 0xFF, 0xFF, 0xFF]));
        let top = (FULL_SCALE - 1.0) / FULL_SCALE;
        assert_eq!(word(top), Ok([0, 0xFF, 0xFF, 0x7F]));
        assert_eq!(word(-top), Ok([0, 0x01, 0x00, 0x80]));
    }

    #[test]
    fn a_sample_past_full_scale_is_refused_and_never_limited() {
        for bad in [1.0, -1.0, 1.5, -3.0, f64::INFINITY, f64::NEG_INFINITY] {
            assert_eq!(word(bad), Err(NotASample(bad)));
        }
        assert!(word(f64::NAN).is_err());
    }

    #[test]
    fn the_port_is_the_one_of_the_output_asked_for() {
        let answer = json!({"outputs": [
            {"number": 1, "inputs": [{"number": 1, "port": 1001, "errorcode": 0}]},
            {"number": 2, "inputs": [{"number": 2, "signalType": "none"},
                                     {"number": 1, "port": 1002}]},
            {"number": 3, "inputs": [{"number": 1, "port": 1003, "errorcode": 7}]},
        ]})
        .to_string();
        let port = |n| port_of(answer.as_bytes(), n);
        assert_eq!(port(1), Ok(Some(1001)));
        assert_eq!(port(2), Ok(Some(1002)));
        assert_eq!(port(3), Err(OutputError::Code(7)));
        assert_eq!(port(4), Ok(None));
        assert_eq!(port_of(b"", 1), Ok(None));
    }
}
