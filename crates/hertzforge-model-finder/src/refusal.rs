//! What a run or a burst is refused for, and what ended a climb, each as a type of its own.
//! The words are made from the type; nothing reads them back.

use crate::engine::{FinderError, GaugeFell, WorstMeasured};
use crate::words;
use std::fmt;

/// Why a run cannot go on to its climb.
#[derive(Debug, Clone, PartialEq)]
pub enum Refusal {
    /// A gauge's noise is too near its limit for the limit to be watched.
    LimitInNoise {
        channel: u32,
        over_db: f64,
        hz: f64,
        margin_db: f64,
    },
    /// Another gauge comes to its limit while this control is far under the survey's level.
    ControlUnderLimit {
        control: u32,
        share_db: f64,
        channel: u32,
        hz: f64,
    },
    /// One reading of the search has a line over its full-level limit, with the controls
    /// at or over the survey's level: no control is weak.
    SurveyLineOver {
        channel: u32,
        hz: f64,
        over_db: f64,
        level_db: f64,
        target_db: f64,
        ceiling_db: f64,
    },
    /// A control reads its noise floor while the drives rise.
    ControlSilent { control: u32, rise_db: f64 },
    /// A gauge with a response limit reads its noise floor in an opening survey.
    LimitGaugeSilent { channel: u32 },
    /// A control reads far under the others.
    ControlLow { control: u32, under_db: f64 },
    /// The survey did not come to its level.
    SurveyTooLow {
        level_db: f64,
        target_db: f64,
        tolerance_db: f64,
        steps: usize,
        rise_db: f64,
    },
    /// The gauges do not follow the drives.
    PoorCoherence { median: f64 },
}

impl fmt::Display for Refusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Refusal::LimitInNoise {
                channel, over_db, ..
            } if !over_db.is_finite() => write!(
                f,
                "Gauge {channel} gives readings that are not numbers with the drives at zero. \
                 Check the gauge, its cable and its input."
            ),
            Refusal::LimitInNoise {
                channel,
                over_db,
                hz,
                margin_db,
            } => write!(
                f,
                "Gauge {channel} reads {over_db:.0} dB against its limit at {hz:.1} Hz with the \
                 drives at zero. A limit within {margin_db:.0} dB of the noise can not be watched. \
                 Raise the limit or the reference there, or lower the gauge's noise."
            ),
            Refusal::ControlUnderLimit {
                control,
                share_db,
                channel,
                hz,
            } => write!(
                f,
                "Control gauge {control} reads {share_db:.0} dB against its reference while gauge \
                 {channel} is near its limit at {hz:.1} Hz. The survey search stopped. Check the \
                 control's sensitivity and wiring, and the limit."
            ),
            Refusal::SurveyLineOver {
                channel,
                hz,
                over_db,
                level_db,
                target_db,
                ceiling_db,
            } => {
                write!(
                    f,
                    "Gauge {channel} read {over_db:.1} dB over its full-level limit at {hz:.1} Hz \
                     with the survey at {level_db:.1} dB against the reference; it looks for \
                     {target_db:.1} dB. The survey search stopped. "
                )?;
                if level_db >= ceiling_db {
                    f.write_str(
                        "The survey starts over the climb's own ceiling: lower the level it \
                         starts at or the amplifier's gain, or check the sensitivities.",
                    )
                } else {
                    f.write_str(
                        "If the gauge is sound, a sharp resonance there is the likely cause. The \
                         same setup plays the same signal again. Another frame length or another \
                         seed plays another.",
                    )
                }
            }
            Refusal::ControlSilent { control, rise_db } if *rise_db <= 0.0 => write!(
                f,
                "Control gauge {control} reads only its noise floor at the survey's level. Raise \
                 the ceiling, which the survey stands under, or lower the gauge's noise."
            ),
            Refusal::ControlSilent { control, rise_db } => write!(
                f,
                "Control gauge {control} does not respond to the drives: it reads its noise floor \
                 after a rise of {rise_db:.0} dB. The survey search stopped. Check the gauge, its \
                 cable and its input."
            ),
            Refusal::LimitGaugeSilent { channel } => write!(
                f,
                "Limit gauge {channel} reads only its noise floor in the opening survey while \
                 the controls respond, so its limit can not protect anything. Check the gauge, \
                 its cable and its input and run the surveys again. If little moves where it \
                 stands, a person takes it out of the limits and configures again; the record \
                 keeps that."
            ),
            Refusal::ControlLow { control, under_db } => write!(
                f,
                "Control gauge {control} reads {under_db:.0} dB under the other controls against \
                 its reference. The survey search stopped. Check its sensitivity and its input."
            ),
            Refusal::SurveyTooLow {
                level_db,
                target_db,
                tolerance_db,
                steps,
                rise_db,
            } => write!(
                f,
                "The survey reached {level_db:.1} dB against the reference after {} and \
                 a rise of {rise_db:.0} dB, not {target_db:.1} dB within {tolerance_db:.1} dB. \
                 Raise the level it starts at or the drives' survey limits, or check the wiring \
                 and the sensitivities.",
                words::count(*steps, "step")
            ),
            Refusal::PoorCoherence { median } => write!(
                f,
                "The gauges do not follow the drives: the survey's median coherence is \
                 {median:.2}. The survey may be too near the noise, or the station's delay longer \
                 than can be found. Check the wiring and the sensitivities, or raise the survey."
            ),
        }
    }
}

/// Why a burst is not played.
#[derive(Debug, Clone, PartialEq)]
pub enum BurstRefusal {
    /// A drive is predicted over its ceiling.
    DriveCeiling {
        channel: u32,
        vrms: f64,
        ceiling_vrms: f64,
    },
    /// A gauge is predicted over its limit.
    ResponseLimit { channel: u32, over_db: f64, hz: f64 },
    /// A shaker is predicted past one of its ratings.
    ShakerRating { channel: u32, label: String },
}

impl fmt::Display for BurstRefusal {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            BurstRefusal::DriveCeiling {
                channel,
                vrms,
                ceiling_vrms,
            } => write!(
                f,
                "Drive {channel} is predicted at {vrms:.3} V rms and its ceiling is \
                 {ceiling_vrms:.3} V rms."
            ),
            BurstRefusal::ResponseLimit {
                channel,
                over_db,
                hz,
            } => write!(
                f,
                "Gauge {channel} is predicted {over_db:.1} dB over its limit at {hz:.2} Hz."
            ),
            BurstRefusal::ShakerRating { channel, label } => write!(
                f,
                "The shaker on drive {channel} is predicted past its rating: {label}."
            ),
        }
    }
}

/// The refusals of a burst as one text.
pub fn words(why: &[BurstRefusal]) -> String {
    let all: Vec<String> = why.iter().map(ToString::to_string).collect();
    all.join(" ")
}

/// What ended the climb, or the run before it.
#[derive(Debug, Clone, PartialEq)]
pub enum Ending {
    /// Every level still asked for was played.
    Completed,
    /// The next burst would have passed the exposure budget, seconds at the ceiling.
    Budget { asked_db: f64, would_s: f64 },
    /// The climb had played the most bursts it may.
    MostBursts { asked_db: f64, bursts: usize },
    /// The next burst was refused before it was played.
    Refused(Vec<BurstRefusal>),
    /// A person went on from a level that was tried as often as allowed.
    NotReached { asked_db: f64 },
    /// A person went on from a burst that read far over a limit.
    FarOver(WorstMeasured),
    /// A control or a limit gauge fell far under its prediction.
    GaugeFell(GaugeFell),
    /// A person ended the climb at a hold.
    EndedAtHold,
    /// A person lowered the ceiling, and every level left is over it.
    CeilingLowered,
    /// A stop or an abort, or a protection of the station, ended the run.
    Stopped,
    /// The run could not go on.
    Failed(FinderError),
}
