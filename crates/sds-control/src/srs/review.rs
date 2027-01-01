//! SRS Shock's identification review: the controller's own prediction
//! ([`hertzforge_srs::service::review`]) as the rows, marks and sentences every closed-loop
//! test type's review has ([`crate::review`]).

use crate::pulse::review::{dead, drive, limit_line, over_range, row as blank, say, weak, BASIS};
use crate::review::{words, Mark, Review, Row};
use hertzforge_channel_table::{ChannelRole, ChannelTable};
use hertzforge_srs::service::review::{BandLimitPrediction, InputPrediction, SrsReview};

/// `r` for the enabled inputs of `table`.
pub fn review(r: &SrsReview, table: &ChannelTable) -> Review {
    let rows = table
        .channels
        .iter()
        .filter(|c| c.enabled && c.role != ChannelRole::Drive)
        .map(|c| {
            let found = r.inputs.iter().find(|p| p.channel == c.index);
            let control = found.map_or(c.role == ChannelRole::Control, |p| p.control);
            let limited = found.is_some_and(|p| p.peak_limited || p.srs_limited);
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
                    "Not predicted: the identification did not measure this channel",
                ),
            }
            row
        })
        .collect();
    let d = &r.drive;
    Review {
        level_db: r.level_db,
        drive: Some(drive(
            (d.vpk, d.vrms),
            d.asked_vpk,
            d.ceiling_vpk,
            // The run refuses on the drive before any limit holds it.
            (d.asked_vpk > d.abort_vpk).then_some(d.abort_vpk),
        )),
        rows,
        basis: BASIS.into(),
    }
}

fn judge(row: &mut Row, p: &InputPrediction, r: &SrsReview) {
    if !p.heard {
        dead(row);
        return;
    }
    if let Some(a) = r.abort.as_ref().filter(|_| p.control) {
        let (what, unit) = match a.axis.as_str() {
            "accel" => ("peak", "g"),
            "velocity" => ("velocity", "in/s"),
            _ => ("displacement", "in pk-pk"),
        };
        say(
            row,
            Mark::Abort,
            format!(
                "Its {what} is predicted to reach {} {unit}, past the {} {unit} abort limit",
                words(a.value),
                words(a.limit)
            ),
        );
    }
    if let Some(range) = p.over_range {
        over_range(row, range);
    }
    let both = p.srs_limited && p.peak_limited;
    if p.srs_limited {
        named(row, both.then_some("SRS limit"), |row| {
            srs_line(row, p.srs_limit)
        });
    }
    if p.peak_limited {
        named(row, both.then_some("Peak limit"), |row| {
            limit_line(row, p.peak_limit.map(|l| (l.cut_db, l.under_db)))
        });
    }
    weak(row);
}

/// Say `line`, calling its limit `name`: on an input with two limits a line says which.
fn named(row: &mut Row, name: Option<&str>, line: impl FnOnce(&mut Row)) {
    let before = row.flags.clone();
    line(row);
    let Some(name) = name else { return };
    for f in row.flags.iter_mut().filter(|f| !before.contains(f)) {
        *f = f.replacen("Limit", name, 1).replacen(
            "its limit",
            &format!("its {}{}", name[..1].to_lowercase(), &name[1..]),
            1,
        );
    }
}

/// The line of a limit on an input's SRS: the bands it cuts, or the nearest.
fn srs_line(row: &mut Row, limit: Option<BandLimitPrediction>) {
    let Some(l) = limit else {
        return limit_line(row, None);
    };
    if l.bands == 0 {
        return say(
            row,
            Mark::Plain,
            format!(
                "Limit will not be active: {:.1} dB under it at the nearest, {:.0} Hz",
                l.limit.under_db, l.nearest_hz
            ),
        );
    }
    let (lo, hi) = (l.from_hz, l.to_hz);
    let place = if l.bands == 1 {
        format!("at {lo:.0} Hz")
    } else {
        format!("from {lo:.0} to {hi:.0} Hz")
    };
    let bands = if l.bands == 1 {
        "1 band".to_owned()
    } else {
        format!("{} bands", l.bands)
    };
    say(
        row,
        Mark::Limiting,
        format!(
            "Limit will be active {place}: it holds the drive down on {bands}, by up to {:.1} dB",
            l.limit.cut_db
        ),
    );
}

#[cfg(test)]
mod tests {
    use super::*;
    use hertzforge_srs::service::review::{AbortPrediction, DriveReview, LimitPrediction};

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
            peak_limited: false,
            peak_limit: None,
            srs_limited: false,
            srs_limit: None,
            over_range: None,
        }
    }

    fn srs_limited(channel: u32, bands: usize, cut_db: f64, under_db: f64) -> InputPrediction {
        InputPrediction {
            srs_limited: true,
            srs_limit: Some(BandLimitPrediction {
                limit: LimitPrediction { cut_db, under_db },
                bands,
                from_hz: 200.0,
                to_hz: if bands > 1 { 400.0 } else { 200.0 },
                nearest_hz: 317.48,
            }),
            ..input(channel)
        }
    }

    fn found(inputs: Vec<InputPrediction>) -> SrsReview {
        SrsReview {
            level_db: 0.0,
            drive: DriveReview {
                vpk: 1.0,
                vrms: 0.2,
                asked_vpk: 1.0,
                ceiling_vpk: 2.0,
                abort_vpk: 3.0,
            },
            inputs,
            abort: None,
        }
    }

    #[test]
    fn every_limited_channel_says_whether_its_limit_will_be_active_and_problems_come_first() {
        let dead = InputPrediction {
            heard: false,
            snr_db: None,
            peak: None,
            ..srs_limited(5, 0, 0.0, 0.0)
        };
        let both = InputPrediction {
            peak_limited: true,
            peak_limit: Some(LimitPrediction {
                cut_db: 0.0,
                under_db: 3.0,
            }),
            ..srs_limited(6, 1, 1.0, 0.0)
        };
        let r = review(
            &found(vec![
                input(1),
                srs_limited(2, 4, 6.02, 0.0),
                srs_limited(3, 0, 0.0, 4.21),
                input(4),
                dead,
                both,
            ]),
            &table(6),
        );
        let flags = |k: usize| r.rows[k].flags.clone();
        assert_eq!(
            flags(1),
            [
                "Limit will be active from 200 to 400 Hz: it holds the drive down on 4 bands, by \
              up to 6.0 dB"
            ]
        );
        assert_eq!(
            flags(2),
            ["Limit will not be active: 4.2 dB under it at the nearest, 317 Hz"]
        );
        // A channel with no limit has no line about one.
        assert!(flags(0).is_empty() && flags(3).is_empty());
        assert_eq!(flags(4)[1], "Its limit cannot protect anything");
        assert_eq!(
            flags(5),
            [
                "SRS limit will be active at 200 Hz: it holds the drive down on 1 band, by up to \
                 1.0 dB",
                "Peak limit will not be active: 3.0 dB under it at the nearest"
            ]
        );
        assert_eq!(r.controls_and_limits(), [5, 2, 6, 1, 3]);
        assert_eq!(r.rows[1].mark, Mark::Limiting);
    }

    #[test]
    fn a_figure_that_stops_the_run_is_marked_on_the_control() {
        let mut f = found(vec![input(1)]);
        f.abort = Some(AbortPrediction {
            axis: "velocity".into(),
            value: 120.0,
            limit: 100.0,
        });
        let r = review(&f, &table(1));
        assert_eq!(r.rows[0].mark, Mark::Abort);
        assert_eq!(
            r.rows[0].flags,
            ["Its velocity is predicted to reach 120 in/s, past the 100 in/s abort limit"]
        );
    }
}
