//! Sine's identification review: the drive and the responses the identification predicts at
//! the schedule's last level, frequency by frequency, as the rows, marks and sentences every
//! closed-loop test type's review has ([`crate::review`], in Random's words).
//!
//! The article is taken to be linear: each response is its identified gain times the drive.
//! Nothing here changes what the run does.

use super::config::{WireSine, WireTest};
use super::view::LiveChannel;
use crate::random::review as words_of;
use crate::random::view::LiveChannel as ReviewChannel;
use crate::review::{words, Drive, Mark, Review};
use hertzforge_channel_table::{Channel, ChannelRole, Units};
use hertzforge_random::service::review::{
    Answer, ChannelPrediction, ControlPrediction, DrivePrediction, LimitPrediction, PeakLimit,
    SysidReview,
};
use hertzforge_sine::control::composite_amplitude;
use hertzforge_sine::scheduler::{StepSine, StepSineConfig};
use hertzforge_sine::service::IdentifiedChannel;
use hertzforge_sine::G_TO_IN_S2;

/// The part of its range a channel's peak may take before the range is said to be too small.
const RANGE_FRACTION: f64 = 0.9;
/// The part of an abort limit from which a predicted peak may reach it: 1 dB under.
const MAY_REACH: f64 = 0.89;

/// The identification's lines, and whether the controller trusts each.
#[derive(Debug, Clone, Copy)]
pub struct Lines<'a> {
    pub freqs: &'a [f64],
    pub trusted: &'a [bool],
}

/// The lines the test plays its tone at, by their place in the grid.
fn played(test: &WireTest, freqs: &[f64]) -> Vec<usize> {
    let nearest = |f: f64| {
        let p = freqs.partition_point(|&x| x < f);
        [p.saturating_sub(1), p]
            .into_iter()
            .filter(|&k| k < freqs.len())
            .min_by(|&a, &b| (freqs[a] - f).abs().total_cmp(&(freqs[b] - f).abs()))
    };
    let at: Vec<f64> = match test {
        WireTest::Dwell { freq_hz, .. } => vec![*freq_hz],
        WireTest::Step {
            band,
            steps_per_octave,
            spacing,
            dwell,
        } => StepSine::new(StepSineConfig {
            band: *band,
            steps_per_octave: *steps_per_octave,
            spacing: *spacing,
            dwell: *dwell,
        })
        .map(|s| s.ladder().to_vec())
        .unwrap_or_default(),
        WireTest::Sweep { band, .. } | WireTest::Rstd { band, .. } => {
            return (0..freqs.len())
                .filter(|&k| freqs[k] >= band.0 && freqs[k] <= band.1)
                .collect()
        }
    };
    let mut lines: Vec<usize> = at.into_iter().filter_map(nearest).collect();
    lines.sort_unstable();
    lines.dedup();
    lines
}

/// The review of `heard`, what each input gave, for the test `cfg` describes on the channel
/// table's `rows`; `None` when the identification has no line the test plays at.
pub fn review(
    cfg: &WireSine,
    rows: &[Channel],
    channels: &[LiveChannel],
    lines: Lines<'_>,
    heard: &[IdentifiedChannel],
) -> Option<Review> {
    let level_db = cfg.levels_db.last().copied().unwrap_or(0.0);
    let scale = 10f64.powf(level_db / 20.0);
    let n = lines.freqs.len().min(lines.trusted.len());
    let at = played(&cfg.test, &lines.freqs[..n]);
    if at.is_empty() {
        return None;
    }
    let of = |channel: u32| heard.iter().find(|h| h.channel_index == channel);
    let gain = |channel: u32, k: usize| {
        of(channel)
            .and_then(|h| h.gain.get(k))
            .copied()
            .filter(|g| g.is_finite() && *g > 0.0)
    };
    let controls: Vec<u32> = rows
        .iter()
        .filter(|r| r.enabled && r.role == ChannelRole::Control)
        .map(|r| r.index)
        .collect();
    let weights: Vec<f64> = controls.iter().map(|c| cfg.weight_of(*c)).collect();
    // The control point's response to a volt, as the controller combines its channels.
    let control_gain = |k: usize| {
        let each: Vec<f64> = controls
            .iter()
            .map(|c| gain(*c, k).unwrap_or(0.0))
            .collect();
        composite_amplitude(&each, &weights, cfg.composite)
            .ok()
            .filter(|g| g.is_finite() && *g > 0.0 && lines.trusted[k])
    };

    let mut limits: Vec<(u32, LimitPrediction)> = cfg
        .limit_channels
        .iter()
        .map(|l| {
            let none = LimitPrediction {
                lines: 0,
                cut_db: 0.0,
                band_hz: None,
                nearest: None,
            };
            (l.channel, none)
        })
        .collect();
    let mut control = ControlPrediction {
        lines: at.len(),
        unknown_lines: 0,
        alarm_lines: 0,
        abort_lines: 0,
        // the control is judged at the tone alone, so one line past its band ends the run
        abort_at: 1,
        worst: None,
    };
    let (mut asked_v, mut drive_v) = (0.0f64, 0.0f64);
    // The drive at each line that can be predicted.
    let mut drive: Vec<(usize, f64)> = Vec::with_capacity(at.len());
    for &k in &at {
        let hz = lines.freqs[k];
        let Some((target, g)) = cfg
            .profile
            .target_accel_g_pk(hz)
            .filter(|t| *t > 0.0)
            .zip(control_gain(k))
        else {
            control.unknown_lines += 1;
            continue;
        };
        let target = target * scale;
        let wanted = target / g;
        // Every limit acts on the drive the control asks for; the lowest holds it.
        let mut held = wanted;
        for (l, (channel, p)) in cfg.limit_channels.iter().zip(&mut limits) {
            let Some(most) = l
                .profile
                .target_accel_g_pk(hz)
                .zip(gain(*channel, k))
                .map(|(bound, g)| bound * scale / g)
            else {
                continue;
            };
            let under_db = 20.0 * (most / wanted).log10();
            if most < wanted {
                p.lines += 1;
                p.cut_db = p.cut_db.max(-under_db);
                p.band_hz = Some((p.band_hz.map_or(hz, |b| b.0), hz));
            } else if p.nearest.is_none_or(|(_, db)| under_db < db) {
                p.nearest = Some((hz, under_db));
            }
            held = held.min(most);
        }
        let limited = held < wanted;
        asked_v = asked_v.max(held);
        let v = held.min(cfg.drive_vpk_ceiling);
        drive_v = drive_v.max(v);
        drive.push((k, v));

        // A limit that holds the control down never ends the run on the control's low side.
        let reads = v * g;
        let out = |b: Option<(f64, f64)>| {
            b.map_or((false, false), |(lo, hi)| {
                (reads < lo * scale, reads > hi * scale)
            })
        };
        let (low, high) = out(cfg.profile.abort_bounds(hz));
        let aborts = high || (low && !limited);
        let (low, high) = out(cfg.profile.alarm_bounds(hz));
        if aborts || low || high {
            control.alarm_lines += 1;
            control.abort_lines += usize::from(aborts);
            let db = 20.0 * (reads / target).log10();
            if control.worst.is_none_or(|(_, w)| db.abs() > w.abs()) {
                control.worst = Some((hz, db));
            }
        }
    }
    for (_, p) in &mut limits {
        if p.lines > 0 {
            p.nearest = None;
        }
    }

    let predicted = channels
        .iter()
        .filter_map(|c| {
            let h = of(c.index)?;
            let row = rows.iter().find(|r| r.index == c.index);
            Some(channel(
                c,
                h,
                row,
                limits.iter().find(|(i, _)| *i == c.index).map(|(_, l)| *l),
                lines.freqs,
                &drive,
            ))
        })
        .collect();
    let found = SysidReview {
        level_db,
        // said below, in volts peak
        drive: DrivePrediction {
            vrms: 0.0,
            asked_vrms: 0.0,
            ceiling_vrms: f64::INFINITY,
            at_ceiling: false,
            abort_vrms: None,
        },
        control,
        channels: predicted,
    };
    let inputs: Vec<ReviewChannel> = channels
        .iter()
        .map(|c| ReviewChannel {
            index: c.index,
            description: c.description.clone(),
            role: c.role,
            rms: None,
            unit: c.unit.clone(),
            overload: false,
        })
        .collect();
    let limited: Vec<u32> = cfg.limit_channels.iter().map(|l| l.channel).collect();
    let mut review = words_of::review(&found, &inputs, &limited, false);
    review.drive = (!drive.is_empty()).then(|| predicted_drive(asked_v, drive_v, cfg));
    if drive.is_empty() {
        // These channels answered: it is the drive that is not known, and the responses with it.
        for row in &mut review.rows {
            if of(row.channel).is_some_and(|h| h.heard) {
                for flag in row
                    .flags
                    .iter_mut()
                    .filter(|f| f.starts_with("Not predicted"))
                {
                    *flag = "Not predicted: the drive the test needs is not known".into();
                }
            }
        }
    }
    Some(review)
}

fn predicted_drive(asked_v: f64, drive_v: f64, cfg: &WireSine) -> Drive {
    let held = asked_v > cfg.drive_vpk_ceiling;
    Drive {
        vrms: drive_v / std::f64::consts::SQRT_2,
        peak_v: Some(drive_v),
        ceiling_v: Some(cfg.drive_vpk_ceiling),
        mark: if held { Mark::Alarm } else { Mark::Plain },
        flags: if held {
            vec![format!(
                "The test asks for {} V peak; the drive limit holds it at {} V peak",
                words(asked_v),
                words(cfg.drive_vpk_ceiling)
            )]
        } else {
            Vec::new()
        },
    }
}

/// One input at the predicted `drive`: its largest tone over the test, against its own abort
/// limits and its range.
fn channel(
    c: &LiveChannel,
    h: &IdentifiedChannel,
    row: Option<&Channel>,
    limit: Option<LimitPrediction>,
    freqs: &[f64],
    drive: &[(usize, f64)],
) -> ChannelPrediction {
    let over = |part: f64| {
        row.map(|r| r.range_max)
            .filter(|range| *range > 0.0 && h.largest >= part * range)
    };
    let mut out = ChannelPrediction {
        channel: c.index,
        control: c.role == "control",
        limit,
        answer: if h.heard { Answer::Heard } else { Answer::Dead },
        snr_db: h.snr_db,
        rms: None,
        peak: None,
        limits_reached: Vec::new(),
        over_range: None,
        overloaded: over(RANGE_FRACTION).is_some(),
    };
    if !h.heard || drive.is_empty() {
        return out;
    }
    // The largest of the tone's amplitude, and of it integrated once and twice.
    let largest = |order: i32| {
        drive
            .iter()
            .map(|&(k, v)| {
                let w = std::f64::consts::TAU * freqs[k];
                h.gain.get(k).copied().unwrap_or(0.0) * v / w.powi(order)
            })
            .fold(0.0f64, f64::max)
    };
    let peak = largest(0);
    out.rms = Some(peak / std::f64::consts::SQRT_2);
    out.peak = Some(peak);
    let Some(row) = row else { return out };
    if row.units == Units::AccelG {
        for (unit, limit, peak) in [
            ("g", row.abort.accel_g, peak),
            ("in/s", row.abort.velocity_ips, largest(1) * G_TO_IN_S2),
            (
                "mil",
                row.abort.displacement_mil,
                largest(2) * G_TO_IN_S2 * 1000.0,
            ),
        ] {
            if let Some(limit) = limit.filter(|l| peak >= MAY_REACH * l) {
                out.limits_reached.push(PeakLimit {
                    unit,
                    peak,
                    limit,
                    likely: peak >= limit,
                });
            }
        }
    }
    out.over_range =
        (row.range_max > 0.0 && peak >= RANGE_FRACTION * row.range_max).then_some(row.range_max);
    out
}

#[cfg(test)]
mod tests {
    use super::*;
    use serde_json::json;

    /// 1 g flat, 20 to 1000 Hz, with a limit of `limit_g` on channel 2 and the drive held to
    /// `ceiling` V peak; the last level is `last_db`.
    fn config(limit_g: f64, ceiling: f64, last_db: f64, test: serde_json::Value) -> WireSine {
        let flat = |g: f64| {
            json!({"rows": [{"freq_hz": 20, "quantity": "accel_g", "value": g},
                            {"freq_hz": 1000, "quantity": "accel_g", "value": g}]})
        };
        super::super::config::parse(&json!({
            "title": "Review", "profile": flat(1.0), "test": test,
            "schedule": {"mode": "auto", "levels_db": [-12, last_db]},
            "limits": {"drive_vpk_ceiling": ceiling, "drive_vpk_abort": 9.5,
                       "channels": [{"channel": 2, "profile": flat(limit_g)}]},
        }))
        .expect("the configuration")
    }

    fn sweep() -> serde_json::Value {
        json!({"kind": "sweep", "band_hz": [20, 1000],
               "rate": {"law": "log", "oct_per_min": 2}, "end": {"sweeps": 2}})
    }

    fn table() -> Vec<Channel> {
        [
            ChannelRole::Control,
            ChannelRole::Monitor,
            ChannelRole::Monitor,
        ]
        .into_iter()
        .zip(1..)
        .map(|(role, index)| {
            let mut c = Channel::new(index);
            (c.role, c.range_max, c.units) = (role, 100.0, Units::AccelG);
            c
        })
        .collect()
    }

    fn live(rows: &[Channel]) -> Vec<LiveChannel> {
        rows.iter()
            .map(|r| LiveChannel {
                index: r.index,
                description: format!("Gauge {}", r.index),
                role: if r.role == ChannelRole::Control {
                    "control"
                } else {
                    "monitor"
                },
                amplitude: None,
                phase_deg: None,
                rms: None,
                unit: "g".into(),
                overload: false,
                range_overload: false,
            })
            .collect()
    }

    fn grid() -> Vec<f64> {
        (1..=200).map(|k| k as f64 * 10.0).collect()
    }

    /// The control gives 2 g a volt everywhere; channel 2 gives 1, and 8 from 300 to 350 Hz;
    /// channel 3 gives 1.
    fn heard() -> Vec<IdentifiedChannel> {
        let of = |channel_index, g: &dyn Fn(f64) -> f64| IdentifiedChannel {
            channel_index,
            heard: true,
            snr_db: Some(30.0),
            gain: grid().into_iter().map(g).collect(),
            largest: 1.0,
        };
        vec![
            of(1, &|_| 2.0),
            of(2, &|f| {
                if (300.0..=350.0).contains(&f) {
                    8.0
                } else {
                    1.0
                }
            }),
            of(3, &|_| 1.0),
        ]
    }

    fn found(cfg: &WireSine, rows: &[Channel], heard: &[IdentifiedChannel]) -> Review {
        let freqs = grid();
        let trusted = vec![true; freqs.len()];
        let lines = Lines {
            freqs: &freqs,
            trusted: &trusted,
        };
        review(cfg, rows, &live(rows), lines, heard).expect("a review")
    }

    fn flags(r: &Review, channel: u32) -> Vec<String> {
        let row = r.rows.iter().find(|r| r.channel == channel).unwrap();
        row.flags.clone()
    }

    #[test]
    fn a_limit_says_where_it_holds_the_drive_or_how_far_under_it_the_channel_stays() {
        // 0.5 V asked for; channel 2 would read 4 g on its resonance, 6.0 dB over 2 g.
        let r = found(&config(2.0, 5.0, 0.0, sweep()), &table(), &heard());
        assert_eq!(
            flags(&r, 2),
            ["Limit will be active from 300 to 350 Hz: it holds the drive down on 6 lines, by up to 6.0 dB"]
        );
        // The control drops past its bands where the limit holds it: an alarm, never an abort.
        let control = r.rows.iter().find(|r| r.channel == 1).unwrap();
        assert_eq!(control.mark, Mark::Alarm, "{:?}", control.flags);
        assert_eq!(r.rows[1].peak, Some(2.0), "held at its limit");

        let r = found(&config(8.0, 5.0, 0.0, sweep()), &table(), &heard());
        assert_eq!(
            flags(&r, 2),
            ["Limit will not be active: 6.0 dB under it at the nearest, 300 Hz"]
        );
        let drive = r.drive.unwrap();
        assert_eq!((drive.peak_v, drive.ceiling_v), (Some(0.5), Some(5.0)));
        assert!((drive.vrms - 0.5 / 2f64.sqrt()).abs() < 1e-12);
    }

    #[test]
    fn the_prediction_and_the_limit_are_both_at_the_last_level() {
        // 6.02 dB under full level the resonance reads half as much, 2 g, and the limit stands at
        // half of 2.5 g: as far over it as at full level, 4.1 dB.
        let r = found(
            &config(2.5, 5.0, 20.0 * 0.5f64.log10(), sweep()),
            &table(),
            &heard(),
        );
        let said = flags(&r, 2);
        assert!(
            said[0].starts_with("Limit will be active from 300 to ")
                && said[0].ends_with("by up to 4.1 dB"),
            "{said:?}"
        );
        assert_eq!(
            r.rows[1].peak,
            Some(1.25),
            "held at its limit at that level"
        );
        assert!((r.drive.unwrap().peak_v.unwrap() - 0.25).abs() < 1e-9);
    }

    #[test]
    fn a_dwell_is_judged_at_its_own_frequency_alone() {
        let dwell = |hz: f64| json!({"kind": "dwell", "freq_hz": hz, "end": {"seconds": 10}});
        let r = found(&config(2.0, 5.0, 0.0, dwell(321.0)), &table(), &heard());
        assert_eq!(
            flags(&r, 2),
            ["Limit will be active at 320 Hz: it holds the drive down on 1 line, by up to 6.0 dB"]
        );
        let r = found(&config(2.0, 5.0, 0.0, dwell(700.0)), &table(), &heard());
        assert!(flags(&r, 2)[0].starts_with("Limit will not be active"));
    }

    #[test]
    fn the_drive_limit_says_what_it_holds_back() {
        let r = found(&config(50.0, 0.4, 0.0, sweep()), &table(), &heard());
        let drive = r.drive.as_ref().unwrap();
        assert_eq!((drive.mark, drive.peak_v), (Mark::Alarm, Some(0.4)));
        assert_eq!(
            drive.flags,
            ["The test asks for 0.5 V peak; the drive limit holds it at 0.4 V peak"]
        );
    }

    #[test]
    fn a_channels_own_limits_and_range_are_held_against_its_predicted_peak() {
        let mut rows = table();
        rows[2].abort.accel_g = Some(0.4);
        rows[1].range_max = 4.0;
        let r = found(&config(50.0, 5.0, 0.0, sweep()), &rows, &heard());
        assert!(flags(&r, 3)[0].starts_with("Peaks to 0.5 g predicted, past its 0.4 g abort limit"));
        assert!(flags(&r, 2).contains(&"Peaks past its 4 g input range predicted".to_owned()));
    }

    #[test]
    fn a_dead_control_or_limited_channel_is_never_predicted() {
        let mut dead = heard();
        for h in &mut dead[..2] {
            (h.heard, h.snr_db, h.gain) = (false, None, Vec::new());
        }
        let r = found(&config(2.0, 5.0, 0.0, sweep()), &table(), &dead);
        assert_eq!(r.rows[0].mark, Mark::Dead);
        assert_eq!(r.rows[1].mark, Mark::Dead);
        assert!(r.drive.is_none());
        assert!(r.rows.iter().all(|r| r.peak.is_none()));
        assert!(flags(&r, 2).contains(&"Its limit cannot protect anything".to_owned()));
        assert_eq!(
            flags(&r, 3),
            ["Not predicted: the drive the test needs is not known"]
        );
        // Nothing came back at all: no number is made up.
        let r = found(&config(2.0, 5.0, 0.0, sweep()), &table(), &[]);
        assert!(r.drive.is_none() && r.rows.iter().all(|r| r.peak.is_none()));
    }

    #[test]
    fn a_line_the_controller_does_not_trust_is_counted_and_not_predicted() {
        let (cfg, rows, freqs) = (config(2.0, 5.0, 0.0, sweep()), table(), grid());
        let trusted: Vec<bool> = freqs.iter().map(|f| *f > 500.0).collect();
        let lines = Lines {
            freqs: &freqs,
            trusted: &trusted,
        };
        let r = review(&cfg, &rows, &live(&rows), lines, &heard()).unwrap();
        assert!(
            flags(&r, 1)[0].contains("cannot be predicted: too little coherence"),
            "{:?}",
            flags(&r, 1)
        );
    }
}
