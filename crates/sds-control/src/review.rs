//! The review of a system identification (schema/PROTOCOL.md, "Identification
//! Review"): what each channel gave and what the test is predicted to do to it, for
//! the operator to read before the test drives. The closed-loop test types fill the
//! same [`Review`], so one screen draws them all: the marks, their order and the
//! words are decided here and the screen adds nothing.

use crate::protocol::{num, opt_num};
use serde_json::{json, Map, Value};

/// What a row says at a glance, the worst that applies. In this order, worst first.
#[derive(Debug, Clone, Copy, PartialEq, Eq, PartialOrd, Ord)]
pub enum Mark {
    /// The channel did not answer the drive.
    Dead,
    /// The test is predicted to abort on it.
    Abort,
    /// It is predicted to alarm.
    Alarm,
    /// Something a person should look at: too little is known, or its signal is weak.
    Check,
    /// Its limit is predicted to hold the drive down.
    Limiting,
    /// A control or a limit channel with nothing wrong.
    Ok,
    /// Any other channel with nothing wrong.
    Plain,
}

impl Mark {
    pub const ALL: [Mark; 7] = [
        Mark::Dead,
        Mark::Abort,
        Mark::Alarm,
        Mark::Check,
        Mark::Limiting,
        Mark::Ok,
        Mark::Plain,
    ];

    pub fn name(self) -> &'static str {
        match self {
            Mark::Dead => "dead",
            Mark::Abort => "abort",
            Mark::Alarm => "alarm",
            Mark::Check => "check",
            Mark::Limiting => "limiting",
            Mark::Ok => "ok",
            Mark::Plain => "plain",
        }
    }

    /// `n` channels with this mark, in words.
    fn counted(self, n: usize) -> String {
        match self {
            Mark::Dead => format!("{n} dead"),
            Mark::Abort => format!("{n} predicted to abort"),
            Mark::Alarm => format!("{n} predicted to alarm"),
            Mark::Check => format!("{n} to check"),
            Mark::Limiting => format!("{n} limiting"),
            Mark::Ok | Mark::Plain => format!("{n} with nothing wrong"),
        }
    }
}

/// One channel of the review.
#[derive(Debug, Clone, PartialEq)]
pub struct Row {
    pub channel: u32,
    pub description: String,
    pub control: bool,
    pub limited: bool,
    pub unit: String,
    /// The response the drive explains over the rest, dB.
    pub snr_db: Option<f64>,
    /// The response predicted at the review's level, rms, and its highest peak.
    pub rms: Option<f64>,
    pub peak: Option<f64>,
    /// What is wrong or worth knowing, each a sentence; the first is the worst.
    pub flags: Vec<String>,
    pub mark: Mark,
}

/// The drive predicted at the review's level.
#[derive(Debug, Clone, PartialEq)]
pub struct Drive {
    pub vrms: f64,
    /// The drive's peak, V, for a test whose drive limit is a peak: the ceiling is then one too.
    pub peak_v: Option<f64>,
    /// The drive limit, V rms, or V peak where `peak_v` is given.
    pub ceiling_v: Option<f64>,
    pub flags: Vec<String>,
    /// [`Mark::Plain`] when nothing is wrong.
    pub mark: Mark,
}

#[derive(Debug, Clone, PartialEq)]
pub struct Review {
    /// The level the predictions are for, dB against the reference.
    pub level_db: f64,
    pub drive: Option<Drive>,
    /// Every channel, in channel order.
    pub rows: Vec<Row>,
    /// What the predictions rest on.
    pub basis: String,
}

impl Review {
    /// The controls and the limited channels, problems first, else in channel order.
    pub fn controls_and_limits(&self) -> Vec<u32> {
        let mut rows: Vec<&Row> = (self.rows.iter())
            .filter(|r| r.control || r.limited)
            .collect();
        rows.sort_by_key(|r| r.mark);
        rows.iter().map(|r| r.channel).collect()
    }

    fn count(&self, m: Mark) -> usize {
        self.rows.iter().filter(|r| r.mark == m).count()
    }

    /// The count line over every channel, response gauges included.
    pub fn summary(&self) -> String {
        let n = self.rows.len();
        let channels = format!("{n} channel{}", if n == 1 { "" } else { "s" });
        let mut parts: Vec<String> = Mark::ALL[..5]
            .iter()
            .filter_map(|&m| Some(self.count(m)).filter(|n| *n > 0).map(|n| m.counted(n)))
            .collect();
        let fine = self.count(Mark::Ok) + self.count(Mark::Plain);
        if parts.is_empty() {
            return format!("{channels}, nothing wrong");
        }
        if fine > 0 {
            parts.push(Mark::Ok.counted(fine));
        }
        format!("{channels}: {}", parts.join(", "))
    }

    pub fn to_json(&self) -> Value {
        let counts: Map<String, Value> = Mark::ALL
            .iter()
            .map(|&m| (m.name().into(), Value::from(self.count(m))))
            .collect();
        json!({
            "level_db": num(self.level_db),
            "summary": self.summary(),
            "counts": counts,
            "drive": self.drive.as_ref().map(Drive::to_json),
            "controls": self.controls_and_limits(),
            "rows": self.rows.iter().map(Row::to_json).collect::<Vec<_>>(),
            "basis": self.basis,
        })
    }
}

impl Drive {
    fn to_json(&self) -> Value {
        let mut m = json!({
            "rms_v": sig(Some(self.vrms)), "ceiling_v": sig(self.ceiling_v),
            "mark": self.mark.name(), "flags": self.flags,
        });
        if self.peak_v.is_some() {
            m["peak_v"] = sig(self.peak_v);
        }
        m
    }
}

impl Row {
    fn to_json(&self) -> Value {
        json!({
            "channel": self.channel, "description": self.description,
            "control": self.control, "limited": self.limited, "unit": self.unit,
            "snr_db": opt_num(self.snr_db.map(|x| (10.0 * x).round() / 10.0)),
            "rms": sig(self.rms), "peak": sig(self.peak),
            "mark": self.mark.name(), "flags": self.flags,
        })
    }
}

/// Four significant digits; null for what is not known or not finite.
fn sig(x: Option<f64>) -> Value {
    opt_num(x.map(|x| {
        if x == 0.0 || !x.is_finite() {
            return x;
        }
        let k = 10f64.powi(3 - x.abs().log10().floor() as i32);
        (x * k).round() / k
    }))
}

/// Three significant digits, for a sentence.
pub fn words(x: f64) -> String {
    if x == 0.0 || !x.is_finite() {
        return x.to_string();
    }
    let k = 10f64.powi(2 - x.abs().log10().floor() as i32);
    ((x * k).round() / k).to_string()
}

#[cfg(test)]
pub mod tests {
    use super::*;

    pub fn row(channel: u32, control: bool, limited: bool, mark: Mark) -> Row {
        Row {
            channel,
            description: String::new(),
            control,
            limited,
            unit: "g".into(),
            snr_db: Some(31.26),
            rms: Some(1.23456),
            peak: None,
            flags: Vec::new(),
            mark,
        }
    }

    fn review(rows: Vec<Row>) -> Review {
        Review {
            level_db: 0.0,
            drive: None,
            rows,
            basis: String::new(),
        }
    }

    #[test]
    fn the_count_line_covers_every_channel_and_the_first_table_puts_problems_first() {
        let r = review(vec![
            row(1, true, false, Mark::Ok),
            row(2, false, true, Mark::Limiting),
            row(3, false, false, Mark::Plain),
            row(4, true, false, Mark::Abort),
            row(5, true, false, Mark::Ok),
            row(6, false, false, Mark::Dead),
        ]);
        // The dead gauge is in neither of the first table's roles; the count line has it.
        assert_eq!(r.controls_and_limits(), [4, 2, 1, 5]);
        assert_eq!(
            r.summary(),
            "6 channels: 1 dead, 1 predicted to abort, 1 limiting, 3 with nothing wrong"
        );
        let j = r.to_json();
        assert_eq!(j["rows"][0]["snr_db"], json!(31.3));
        assert_eq!(j["rows"][0]["rms"], json!(1.235));
        assert_eq!(j["rows"][0]["peak"], Value::Null);
        assert_eq!(j["counts"]["dead"], json!(1));
    }

    #[test]
    fn a_review_with_nothing_wrong_says_so() {
        let r = review(vec![
            row(1, true, false, Mark::Ok),
            row(2, false, false, Mark::Plain),
        ]);
        assert_eq!(r.summary(), "2 channels, nothing wrong");
        assert_eq!(review(Vec::new()).summary(), "0 channels, nothing wrong");
    }
}
