//! Random's identification review: the controller's own prediction
//! ([`hertzforge_random::service::review`]) as the rows, marks and sentences every
//! closed-loop test type's review has ([`crate::review`]).

use super::view::LiveChannel;
use crate::limit_review;
use crate::review::{words, Drive, Mark, Review, Row};
use hertzforge_random::service::review::{
    Answer, ChannelPrediction, ControlPrediction, SysidReview,
};

/// The part of the control lines without a prediction from which a control is one to
/// check, not one with nothing wrong.
const UNKNOWN_TO_CHECK: f64 = 0.1;

/// `r` for the run's `channels`, some of them `limited`. `held_model`: the run controls
/// on a stored model, so it measured no channel itself.
pub fn review(
    r: &SysidReview,
    channels: &[LiveChannel],
    limited: &[u32],
    held_model: bool,
) -> Review {
    let controls = r.channels.iter().filter(|c| c.control).count();
    let mut drive = Drive {
        vrms: r.drive.vrms,
        peak_v: None,
        ceiling_v: Some(r.drive.ceiling_vrms),
        flags: Vec::new(),
        mark: Mark::Plain,
    };
    if let Some(at) = r.drive.abort_vrms.filter(|at| r.drive.vrms >= *at) {
        drive.mark = Mark::Abort;
        drive.flags.push(format!(
            "The drive is predicted to reach its {} V rms abort limit",
            words(at)
        ));
    }
    if r.drive.at_ceiling {
        drive.mark = drive.mark.min(Mark::Alarm);
        drive.flags.push(format!(
            "The test asks for {} V rms; the drive limit holds it at {} V rms",
            words(r.drive.asked_vrms),
            words(r.drive.ceiling_vrms)
        ));
    }
    let rows = channels
        .iter()
        .map(|c| {
            let mut row = Row {
                channel: c.index,
                description: c.description.clone(),
                control: c.role == "control",
                limited: limited.contains(&c.index),
                unit: c.unit.clone(),
                snr_db: None,
                rms: None,
                peak: None,
                flags: Vec::new(),
                mark: if c.role == "control" || limited.contains(&c.index) {
                    Mark::Ok
                } else {
                    Mark::Plain
                },
            };
            match r.channels.iter().find(|p| p.channel == c.index) {
                Some(p) => {
                    row.snr_db = p.snr_db;
                    row.rms = p.rms;
                    row.peak = p.peak;
                    judge(&mut row, p, &r.control, controls, held_model);
                }
                None => say(&mut row, Mark::Check, not_measured(held_model)),
            }
            row
        })
        .collect();
    Review {
        level_db: r.level_db,
        drive: Some(drive),
        rows,
        basis: if held_model {
            "Predicted from the stored model, taking the article to respond in proportion to the \
             drive."
        } else {
            "Predicted from this identification, taking the article to respond in proportion to \
             the drive."
        }
        .into(),
    }
}

/// Add a sentence, and its mark when that is worse than the row's. The worst sentence
/// comes first.
fn say(row: &mut Row, mark: Mark, words: impl Into<String>) {
    if mark < row.mark {
        row.mark = mark;
        row.flags.insert(0, words.into());
    } else {
        row.flags.push(words.into());
    }
}

fn not_measured(held_model: bool) -> &'static str {
    if held_model {
        "Not predicted: the stored model does not have this channel"
    } else {
        "Not predicted: the identification did not measure this channel long enough"
    }
}

fn judge(
    row: &mut Row,
    p: &ChannelPrediction,
    control: &ControlPrediction,
    controls: usize,
    held_model: bool,
) {
    if p.answer == Answer::Dead {
        say(
            row,
            Mark::Dead,
            "No response to the drive. Check the gauge and its cable",
        );
        if p.limit.is_some() {
            say(row, Mark::Dead, "Its limit cannot protect anything");
        }
        return;
    }
    if row.control {
        judge_control(row, control, controls);
    }
    for l in &p.limits_reached {
        if l.likely {
            say(
                row,
                Mark::Abort,
                format!(
                    "Peaks to {} {} predicted, past its {} {} abort limit",
                    words(l.peak),
                    l.unit,
                    words(l.limit),
                    l.unit
                ),
            );
        } else {
            say(
                row,
                Mark::Alarm,
                format!(
                    "Peaks may reach its {} {} abort limit",
                    words(l.limit),
                    l.unit
                ),
            );
        }
    }
    if let Some(range) = p.over_range {
        say(
            row,
            Mark::Alarm,
            format!(
                "Peaks past its {} {} input range predicted",
                words(range),
                row.unit
            ),
        );
    }
    if p.overloaded {
        say(
            row,
            Mark::Alarm,
            "Reached its input range during identification",
        );
    }
    if p.limit.is_some() && p.rms.is_none() {
        say(row, Mark::Check, limit_review::NOT_KNOWN);
    } else if let Some(l) = p.limit {
        let (mark, words) = limit_review::said(&l);
        say(row, mark, words);
    }
    if p.rms.is_none() {
        say(row, Mark::Check, not_measured(held_model));
    } else if p.answer == Answer::Heard && p.snr_db.is_none_or(|s| s < 0.0) {
        say(
            row,
            Mark::Check,
            "Weak signal: its noise is larger than its response",
        );
    }
}

fn judge_control(row: &mut Row, c: &ControlPrediction, controls: usize) {
    // The bands judge the controls together, so each of several says so.
    let who = if controls > 1 {
        "The controls together: "
    } else {
        ""
    };
    let worst = c.worst.map_or(String::new(), |(hz, db)| {
        format!(", worst {db:+.1} dB at {} Hz", words(hz))
    });
    if c.aborts() {
        say(
            row,
            Mark::Abort,
            format!(
                "{who}{} of {} predicted outside the abort band{worst}",
                c.abort_lines,
                lines(c.lines)
            ),
        );
    } else if c.alarm_lines > 0 {
        say(
            row,
            Mark::Alarm,
            format!(
                "{who}{} of {} predicted outside the alarm band{worst}",
                c.alarm_lines,
                lines(c.lines)
            ),
        );
    }
    if c.unknown_lines > 0 {
        let many = c.unknown_lines as f64 > UNKNOWN_TO_CHECK * c.lines as f64;
        say(
            row,
            if many { Mark::Check } else { Mark::Plain },
            format!(
                "{who}{} of {} cannot be predicted: too little coherence",
                c.unknown_lines,
                lines(c.lines)
            ),
        );
    }
}

fn lines(n: usize) -> String {
    format!("{n} line{}", if n == 1 { "" } else { "s" })
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_random::service::review::{DrivePrediction, LimitPrediction, PeakLimit};

    fn heard(channel: u32, control: bool) -> ChannelPrediction {
        ChannelPrediction {
            channel,
            control,
            limit: None,
            answer: Answer::Heard,
            snr_db: Some(30.0),
            rms: Some(2.0),
            peak: Some(10.0),
            limits_reached: Vec::new(),
            over_range: None,
            overloaded: false,
        }
    }

    fn prediction(channels: Vec<ChannelPrediction>) -> SysidReview {
        SysidReview {
            level_db: 0.0,
            drive: DrivePrediction {
                vrms: 1.0,
                asked_vrms: 1.0,
                ceiling_vrms: 3.0,
                at_ceiling: false,
                abort_vrms: None,
            },
            control: ControlPrediction {
                lines: 800,
                unknown_lines: 0,
                alarm_lines: 0,
                abort_lines: 0,
                abort_at: 5,
                worst: None,
            },
            channels,
        }
    }

    fn inputs(n: u32) -> Vec<LiveChannel> {
        (1..=n)
            .map(|index| LiveChannel {
                index,
                description: format!("Gauge {index}"),
                role: if index == 1 { "control" } else { "monitor" },
                rms: None,
                unit: "g".into(),
                overload: false,
            })
            .collect()
    }

    fn marks(r: &Review) -> Vec<Mark> {
        r.rows.iter().map(|r| r.mark).collect()
    }

    #[test]
    fn every_mark_comes_from_its_own_finding_and_the_worst_wins() {
        let mut dead = heard(2, false);
        dead.answer = Answer::Dead;
        (dead.snr_db, dead.rms) = (None, None);
        let limiting = ChannelPrediction {
            limit: Some(LimitPrediction {
                lines: 12,
                cut_db: 6.04,
                band_hz: Some((310.0, 354.0)),
                nearest: None,
            }),
            ..heard(3, false)
        };
        let abort = ChannelPrediction {
            limits_reached: vec![PeakLimit {
                unit: "g",
                peak: 31.26,
                limit: 30.0,
                likely: true,
            }],
            ..limiting.clone()
        };
        let p = prediction(vec![
            heard(1, true),
            limiting,
            ChannelPrediction {
                channel: 4,
                ..abort
            },
            dead,
            heard(5, false),
        ]);
        let r = review(&p, &inputs(6), &[3, 4], false);
        assert_eq!(
            marks(&r),
            [
                Mark::Ok,
                Mark::Dead,
                Mark::Limiting,
                Mark::Abort,
                Mark::Plain,
                Mark::Check
            ]
        );
        assert_eq!(r.controls_and_limits(), [4, 3, 1]);
        assert_eq!(
            r.rows[2].flags,
            ["Limit will be active from 310 to 354 Hz: it holds the drive down on 12 lines, by up to 6.0 dB"]
        );
        assert_eq!(
            r.rows[3].flags[0],
            "Peaks to 31.3 g predicted, past its 30 g abort limit"
        );
        assert_eq!(r.rows[3].flags.len(), 2);
        assert!(r.rows[5].flags[0].starts_with("Not predicted"));
    }

    #[test]
    fn every_limit_channel_says_whether_its_limit_will_be_active() {
        let with = |limit: LimitPrediction, rms: Option<f64>| {
            let p = prediction(vec![ChannelPrediction {
                limit: Some(limit),
                rms,
                ..heard(2, false)
            }]);
            review(&p, &inputs(2), &[2], false).rows.remove(1)
        };
        let far = LimitPrediction {
            lines: 0,
            cut_db: 0.0,
            band_hz: None,
            nearest: Some((440.0, 4.21)),
        };
        let r = with(far, Some(2.0));
        assert_eq!(r.mark, Mark::Ok);
        assert_eq!(
            r.flags,
            ["Limit will not be active: 4.2 dB under it at the nearest, 440 Hz"]
        );
        let one = LimitPrediction {
            lines: 1,
            cut_db: 0.5,
            band_hz: Some((440.0, 440.0)),
            nearest: None,
        };
        let r = with(one, Some(2.0));
        assert_eq!(r.mark, Mark::Limiting);
        assert_eq!(
            r.flags,
            ["Limit will be active at 440 Hz: it holds the drive down on 1 line, by up to 0.5 dB"]
        );
        let r = with(far, None);
        assert_eq!(r.mark, Mark::Check);
        assert_eq!(r.flags[0], "Not known whether its limit will be active");
    }

    #[test]
    fn the_control_is_judged_on_its_bands_and_on_what_can_be_known() {
        let with = |c: ControlPrediction| {
            let mut p = prediction(vec![heard(1, true)]);
            p.control = c;
            review(&p, &inputs(1), &[], false).rows.remove(0)
        };
        let base = prediction(Vec::new()).control;
        let alarm = with(ControlPrediction {
            alarm_lines: 9,
            abort_lines: 4,
            worst: Some((512.0, -9.04)),
            ..base.clone()
        });
        assert_eq!(alarm.mark, Mark::Alarm);
        assert_eq!(
            alarm.flags[0],
            "9 of 800 lines predicted outside the alarm band, worst -9.0 dB at 512 Hz"
        );
        let abort = with(ControlPrediction {
            alarm_lines: 9,
            abort_lines: 5,
            ..base.clone()
        });
        assert_eq!(abort.mark, Mark::Abort);
        let few = with(ControlPrediction {
            unknown_lines: 80,
            ..base.clone()
        });
        assert_eq!((few.mark, few.flags.len()), (Mark::Ok, 1));
        let many = with(ControlPrediction {
            unknown_lines: 81,
            ..base
        });
        assert_eq!(many.mark, Mark::Check);
    }

    #[test]
    fn the_drive_says_when_its_limit_holds_it_or_stops_the_run() {
        let mut p = prediction(vec![heard(1, true)]);
        p.drive.at_ceiling = true;
        p.drive.asked_vrms = 4.0;
        let d = review(&p, &inputs(1), &[], false).drive.unwrap();
        assert_eq!(d.mark, Mark::Alarm);
        assert_eq!(
            d.flags,
            ["The test asks for 4 V rms; the drive limit holds it at 3 V rms"]
        );
        p.drive.abort_vrms = Some(1.0);
        assert_eq!(
            review(&p, &inputs(1), &[], false).drive.unwrap().mark,
            Mark::Abort
        );
    }

    #[test]
    fn a_weak_or_overloaded_gauge_is_not_passed_over() {
        let weak = ChannelPrediction {
            snr_db: Some(-3.0),
            ..heard(2, false)
        };
        let over = ChannelPrediction {
            channel: 3,
            overloaded: true,
            ..heard(3, false)
        };
        let r = review(
            &prediction(vec![heard(1, true), weak, over]),
            &inputs(3),
            &[],
            false,
        );
        assert_eq!(marks(&r), [Mark::Ok, Mark::Check, Mark::Alarm]);
    }
}
