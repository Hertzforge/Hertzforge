//! What the two shock tests' identification reviews say alike: the drive in volts peak,
//! and whether a limit on a channel's peak will be active, in the words every closed-loop
//! test type uses ([`crate::review`]).

use crate::review::{words, Drive, Mark, Row};
use hertzforge_channel_table::Channel;

/// What the predictions rest on.
pub const BASIS: &str = "Predicted from this identification, taking the article to respond in \
                         proportion to the drive.";

/// The row of channel `c` with nothing predicted or said yet.
pub fn row(c: &Channel, control: bool, limited: bool) -> Row {
    Row {
        channel: c.index,
        description: c.description.clone(),
        control,
        limited,
        unit: crate::table::unit_name(&c.units),
        snr_db: None,
        rms: None,
        peak: None,
        flags: Vec::new(),
        mark: if control || limited {
            Mark::Ok
        } else {
            Mark::Plain
        },
    }
}

/// The sentences of an input that did not answer the drive.
pub fn dead(row: &mut Row) {
    say(
        row,
        Mark::Dead,
        "No response to the drive. Check the gauge and its cable",
    );
    if row.limited {
        say(row, Mark::Dead, "Its limit cannot protect anything");
    }
}

/// The sentence of an input predicted to pass its range.
pub fn over_range(row: &mut Row, range: f64) {
    let said = format!(
        "Peaks past its {} {} input range predicted",
        words(range),
        row.unit
    );
    say(row, Mark::Alarm, said);
}

/// The sentence of an input with no peak to show, or with more noise than response.
pub fn weak(row: &mut Row) {
    if row.peak.is_none() {
        say(
            row,
            Mark::Check,
            "Not predicted: too little of its response follows the drive",
        );
    } else if row.snr_db.is_none_or(|s| s < 0.0) {
        say(
            row,
            Mark::Check,
            "Weak signal: its noise is larger than its response",
        );
    }
}

/// Add a sentence, and its mark when that is worse than the row's. The worst sentence
/// comes first.
pub fn say(row: &mut Row, mark: Mark, words: impl Into<String>) {
    if mark < row.mark {
        row.mark = mark;
        row.flags.insert(0, words.into());
    } else {
        row.flags.push(words.into());
    }
}

/// The line every limited channel has: `limit` is how far its limit holds the drive down
/// and how far under it the channel stays, dB; `None` where its peak is not known.
pub fn limit_line(row: &mut Row, limit: Option<(f64, f64)>) {
    match limit {
        None => say(
            row,
            Mark::Check,
            "Not known whether its limit will be active",
        ),
        Some((cut, _)) if cut > 0.0 => say(
            row,
            Mark::Limiting,
            format!("Limit will be active: it holds the drive down, by up to {cut:.1} dB"),
        ),
        Some((_, under)) => say(
            row,
            Mark::Plain,
            format!("Limit will not be active: {under:.1} dB under it at the nearest"),
        ),
    }
}

/// The drive predicted to play (V peak, V rms) against what the test asks for and its
/// ceiling; `abort` is the abort limit it is predicted to reach.
pub fn drive((vpk, vrms): (f64, f64), asked: f64, ceiling: f64, abort: Option<f64>) -> Drive {
    let mut d = Drive {
        vrms,
        peak_v: Some(vpk),
        ceiling_v: Some(ceiling),
        flags: Vec::new(),
        mark: Mark::Plain,
    };
    if let Some(at) = abort {
        d.mark = Mark::Abort;
        d.flags.push(format!(
            "The drive is predicted to reach its {} V pk abort limit",
            words(at)
        ));
    }
    if asked > ceiling {
        d.mark = d.mark.min(Mark::Alarm);
        d.flags.push(format!(
            "The test asks for {} V pk; the drive limit holds it at {} V pk",
            words(asked),
            words(ceiling)
        ));
    }
    d
}
