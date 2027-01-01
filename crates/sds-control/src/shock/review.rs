//! Classical Shock's identification review: the controller's own prediction
//! ([`hertzforge_shock_host::service::review`]) as the rows, marks and sentences every
//! closed-loop test type's review has ([`crate::review`]).

use crate::pulse::review::{dead, drive, limit_line, over_range, row as blank, say, weak, BASIS};
use crate::review::{words, Mark, Review, Row};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_shock_host::service::review::{InputPrediction, ShockReview};

/// `r` for the enabled inputs of `table`.
pub fn review(r: &ShockReview, table: &ChannelTable) -> Review {
    let rows = table
        .channels
        .iter()
        .filter(|c| c.enabled && c.role != ChannelRole::Drive)
        .map(|c| {
            let found = r.inputs.iter().find(|p| p.channel == c.index);
            let control = found.map_or(c.role == ChannelRole::Control, |p| p.control);
            let limited = found.is_some_and(|p| p.limited);
            let mut row = blank(c, control, limited);
            match found {
                Some(p) => {
                    row.snr_db = p.snr_db;
                    row.peak = p.peak;
                    judge(&mut row, p, r);
                }
                None => say(
                    &mut row,
                    Mark::Check,
                    "Not predicted: the identification did not measure this channel long enough",
                ),
            }
            row
        })
        .collect();
    Review {
        level_db: r.level_db,
        drive: r.drive.map(|d| {
            drive(
                (d.vpk, d.vrms),
                d.asked_vpk,
                d.ceiling_vpk,
                // The run refuses on the drive before any limit holds it.
                (d.asked_vpk > d.abort_vpk).then_some(d.abort_vpk),
            )
        }),
        rows,
        basis: BASIS.into(),
    }
}

fn judge(row: &mut Row, p: &InputPrediction, r: &ShockReview) {
    if !p.heard {
        dead(row);
        return;
    }
    if let Some((limit, peak)) = r.overshoot.filter(|_| p.control) {
        say(
            row,
            Mark::Abort,
            format!(
                "Peaks to {} {u} predicted, past its {} {u} abort limit",
                words(peak),
                words(limit),
                u = row.unit.clone()
            ),
        );
    }
    if let Some(range) = p.over_range {
        over_range(row, range);
    }
    if p.limited {
        limit_line(row, p.limit.map(|l| (l.cut_db, l.under_db)));
    }
    if row.peak.is_some() || r.drive.is_some() {
        weak(row);
    } else if p.snr_db.is_none_or(|s| s < 0.0) {
        say(
            row,
            Mark::Check,
            "Weak signal: its noise is larger than its response",
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_shock_host::service::review::{DriveReview, LimitPrediction};

    fn table(n: u32) -> ChannelTable {
        let mut t = crate::table::Table::new().table;
        t.channels = (1..=n)
            .map(|k| {
                let mut c = crate::table::new_row(k);
                c.role = if k == 1 {
                    ChannelRole::Control
                } else {
                    ChannelRole::Monitor
                };
                c.enabled = true;
                c
            })
            .collect();
        t
    }

    fn input(channel: u32) -> InputPrediction {
        InputPrediction {
            channel,
            control: channel == 1,
            heard: true,
            snr_db: Some(30.0),
            peak: Some(10.0),
            limited: false,
            limit: None,
            over_range: None,
        }
    }

    fn limited(channel: u32, cut_db: f64, under_db: f64) -> InputPrediction {
        InputPrediction {
            limited: true,
            limit: Some(LimitPrediction {
                ceiling: 12.0,
                cut_db,
                under_db,
            }),
            ..input(channel)
        }
    }

    fn found(inputs: Vec<InputPrediction>) -> ShockReview {
        ShockReview {
            level_db: 0.0,
            drive: Some(DriveReview {
                vpk: 1.0,
                vrms: 0.2,
                asked_vpk: 1.0,
                ceiling_vpk: 2.0,
                abort_vpk: 3.0,
            }),
            inputs,
            overshoot: None,
        }
    }

    #[test]
    fn every_limited_channel_says_whether_its_limit_will_be_active_and_problems_come_first() {
        let dead = InputPrediction {
            heard: false,
            snr_db: None,
            peak: None,
            limit: None,
            ..limited(4, 0.0, 0.0)
        };
        let unknown = InputPrediction {
            peak: None,
            limit: None,
            ..limited(5, 0.0, 0.0)
        };
        let r = review(
            &found(vec![
                input(1),
                limited(2, 6.02, 0.0),
                limited(3, 0.0, 4.21),
                dead,
                unknown,
                input(6),
            ]),
            &table(7),
        );
        let marks: Vec<Mark> = r.rows.iter().map(|r| r.mark).collect();
        assert_eq!(
            marks,
            [
                Mark::Ok,
                Mark::Limiting,
                Mark::Ok,
                Mark::Dead,
                Mark::Check,
                Mark::Plain,
                Mark::Check
            ]
        );
        assert_eq!(r.controls_and_limits(), [4, 5, 2, 1, 3]);
        assert_eq!(
            r.rows[1].flags,
            ["Limit will be active: it holds the drive down, by up to 6.0 dB"]
        );
        assert_eq!(
            r.rows[2].flags,
            ["Limit will not be active: 4.2 dB under it at the nearest"]
        );
        assert_eq!(r.rows[3].flags[1], "Its limit cannot protect anything");
        assert_eq!(
            r.rows[4].flags[0],
            "Not known whether its limit will be active"
        );
        // A channel with no limit has no line about one.
        assert!(r.rows[5].flags.is_empty());
        assert!(r.rows[6].flags[0].starts_with("Not predicted"));
    }

    #[test]
    fn a_drive_over_its_ceiling_or_its_abort_says_so_in_volts_peak() {
        let mut f = found(vec![input(1)]);
        let d = f.drive.as_mut().unwrap();
        (d.asked_vpk, d.vpk) = (2.5, 2.0);
        let held = review(&f, &table(1)).drive.unwrap();
        assert_eq!(held.mark, Mark::Alarm);
        assert_eq!(held.peak_v, Some(2.0));
        assert_eq!(
            held.flags,
            ["The test asks for 2.5 V pk; the drive limit holds it at 2 V pk"]
        );
        f.drive.as_mut().unwrap().asked_vpk = 3.5;
        let stops = review(&f, &table(1)).drive.unwrap();
        assert_eq!(stops.mark, Mark::Abort);
        assert!(
            stops.flags[0].contains("its 3 V pk abort limit"),
            "{:?}",
            stops.flags
        );
    }
}
