//! What the review after identification says of each limited channel: whether its limit will hold
//! the drive down. Every closed-loop test type says it in the words of [`said`], so they read the
//! same.

use crate::review::{words, Mark};
use hertzforge_random::service::review::LimitPrediction;
use serde_json::{json, Value};

pub const NOT_KNOWN: &str = "Not known whether its limit will be active";

/// The part of a limit's lines without a prediction from which it is not known whether the limit
/// will be active, where no line says it will.
const UNKNOWN_PART: f64 = 0.1;

/// The mark and the sentence for a limit's prediction.
pub fn said(l: &LimitPrediction) -> (Mark, String) {
    match (l.band_hz, l.nearest) {
        (Some((lo, hi)), _) => (
            Mark::Limiting,
            format!(
                "Limit will be active {}: it holds the drive down on {} line{}, by up to {:.1} dB",
                if lo < hi {
                    format!("from {} to {} Hz", words(lo), words(hi))
                } else {
                    format!("at {} Hz", words(lo))
                },
                l.lines,
                if l.lines == 1 { "" } else { "s" },
                l.cut_db
            ),
        ),
        (None, Some((hz, db))) => (
            Mark::Plain,
            format!(
                "Limit will not be active: {db:.1} dB under it at the nearest, {} Hz",
                words(hz)
            ),
        ),
        // No drive was predicted on any line the limit covers.
        (None, None) => (Mark::Plain, "Limit will not be active".into()),
    }
}

/// How far under its limit a channel is predicted on each line (hertz and dB; negative over it, NaN
/// not known) as the limit's prediction; `None` when too little of it is known to say.
pub fn prediction(margins: &[(f64, f64)]) -> Option<LimitPrediction> {
    let mut held = LimitPrediction {
        lines: 0,
        cut_db: 0.0,
        band_hz: None,
        nearest: None,
    };
    for &(hz, under_db) in margins.iter().filter(|m| !m.1.is_nan()) {
        if under_db < 0.0 {
            held.lines += 1;
            held.cut_db = held.cut_db.max(-under_db);
            held.band_hz = Some((held.band_hz.map_or(hz, |b| b.0), hz));
        } else if held.nearest.is_none_or(|(_, db)| under_db < db) {
            held.nearest = Some((hz, under_db));
        }
    }
    if held.lines > 0 {
        held.nearest = None;
        return Some(held);
    }
    let unknown = margins.iter().filter(|m| m.1.is_nan()).count();
    (unknown as f64 <= UNKNOWN_PART * margins.len() as f64).then_some(held)
}

/// One limited channel of a review on the wire. `channel` is `None` for a virtual limit, which
/// `description` then names.
pub fn row(channel: Option<u32>, description: &str, margins: &[(f64, f64)]) -> Value {
    let (mark, words) = prediction(margins)
        .as_ref()
        .map_or_else(|| (Mark::Check, NOT_KNOWN.to_string()), said);
    json!({"channel": channel, "description": description, "mark": mark.name(), "words": words})
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_limits_margins_become_randoms_words() {
        let says = |m: &[(f64, f64)]| {
            let r = row(Some(3), "Bracket", m);
            (
                r["mark"].as_str().unwrap().to_string(),
                r["words"].as_str().unwrap().to_string(),
            )
        };
        let is = |mark: &str, words: &str| (mark.to_string(), words.to_string());
        assert_eq!(
            says(&[(300.0, 1.0), (310.0, -2.0), (320.0, -6.0), (330.0, f64::NAN)]),
            is("limiting", "Limit will be active from 310 to 320 Hz: it holds the drive down on 2 lines, by up to 6.0 dB")
        );
        assert_eq!(
            says(&[(300.0, 9.0), (440.0, 4.2), (450.0, 5.0)]),
            is(
                "plain",
                "Limit will not be active: 4.2 dB under it at the nearest, 440 Hz"
            )
        );
        assert_eq!(says(&[]), is("plain", "Limit will not be active"));
        // A third of it unknown and the rest under: nothing says the limit stays off.
        assert_eq!(
            says(&[(300.0, 9.0), (440.0, 4.2), (450.0, f64::NAN)]),
            is("check", NOT_KNOWN)
        );
    }
}
