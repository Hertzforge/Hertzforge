//! The watch on each block of a play (D10, through the play watch of D6):
//! the envelope alarm and abort per control about the mean with its count
//! of points allowed out, each limit channel against its bound on the raw
//! signal and on its running rms, loss of response, and input overload
//! against each channel's range from the station's table (alarm, then stop).
//! A trip names the channel, the record frame and the value.

use crate::engine::{Excursion, Trip, TripKind};
use crate::limits::{
    INPUT_OVERLOAD_ALARM_FRACTION, RESPONSE_LOSS_ACTIVE_FRACTION, RESPONSE_LOSS_FRACTION,
    RESPONSE_LOSS_WINDOW_S,
};
use crate::setup::LimitBound;
use hertzforge_hal::INPUT_OVERLOAD_FRACTION;
use std::collections::VecDeque;

/// One control as the watch sees it.
#[derive(Debug, Clone)]
pub struct WatchedControl {
    pub channel: String,
    pub slot: usize,
    /// The reference at the rung, record frames.
    pub reference: Vec<f64>,
    /// The bands, in the control's units: a fraction of the reference's
    /// peak about its mean at the rung.
    pub alarm_band: f64,
    pub abort_band: f64,
    /// How far both bands grow at each record frame, in the control's
    /// units at the rung: a control whose tolerance was widened at the
    /// prediction's hold grows by its unreachable part. Empty: no growth.
    pub widening: Vec<f64>,
}

/// One limit channel as the watch sees it.
#[derive(Debug, Clone)]
pub struct WatchedLimit {
    pub channel: String,
    pub slot: usize,
    pub bound: LimitBound,
}

/// One input's range: its table row's full scale, in its units.
#[derive(Debug, Clone)]
pub struct WatchedInput {
    pub channel: String,
    pub slot: usize,
    pub range: f64,
}

/// What the watch judges a play by.
#[derive(Debug, Clone)]
pub struct WatchPlan {
    pub fs_hz: f64,
    pub record_len: usize,
    pub controls: Vec<WatchedControl>,
    pub limits: Vec<WatchedLimit>,
    pub inputs: Vec<WatchedInput>,
    /// Samples in a row outside the abort band that abort.
    pub points_out: u32,
    /// Judge the envelope and loss of response (off on the probe and
    /// identification, which have no reference).
    pub judge_reference: bool,
}

struct ControlState {
    sum: f64,
    ref_sum: f64,
    seen: usize,
    out_in_a_row: u32,
    alarmed: bool,
    win_y: f64,
    win_r: f64,
    win_n: usize,
    ref_rms: f64,
}

struct LimitState {
    sum: f64,
    seen: usize,
    window: VecDeque<f64>,
    win_sum: f64,
    win_sq: f64,
    frames: usize,
}

/// The judge the watch runs on each block.
pub struct BlockJudge {
    plan: WatchPlan,
    controls: Vec<ControlState>,
    limits: Vec<LimitState>,
    overload_alarmed: Vec<bool>,
    loss_window: usize,
    /// The largest excursion against the abort band so far this play, over
    /// every control.
    worst: Option<Excursion>,
    /// The alarms raised so far.
    pub alarms: Vec<Trip>,
}

fn mean(x: &[f64]) -> f64 {
    x.iter().sum::<f64>() / x.len().max(1) as f64
}

impl BlockJudge {
    pub fn new(plan: WatchPlan) -> Self {
        let controls = plan
            .controls
            .iter()
            .map(|c| {
                let m = mean(&c.reference);
                let rms = (c.reference.iter().map(|v| (v - m) * (v - m)).sum::<f64>()
                    / c.reference.len().max(1) as f64)
                    .sqrt();
                ControlState {
                    sum: 0.0,
                    ref_sum: 0.0,
                    seen: 0,
                    out_in_a_row: 0,
                    alarmed: false,
                    win_y: 0.0,
                    win_r: 0.0,
                    win_n: 0,
                    ref_rms: rms,
                }
            })
            .collect();
        let limits = plan
            .limits
            .iter()
            .map(|l| LimitState {
                sum: 0.0,
                seen: 0,
                window: VecDeque::new(),
                win_sum: 0.0,
                win_sq: 0.0,
                frames: ((l.bound.rms_window_s * plan.fs_hz).round() as usize).max(1),
            })
            .collect();
        let loss_window = ((RESPONSE_LOSS_WINDOW_S * plan.fs_hz).round() as usize).max(1);
        BlockJudge {
            overload_alarmed: vec![false; plan.inputs.len()],
            plan,
            controls,
            limits,
            loss_window,
            worst: None,
            alarms: Vec::new(),
        }
    }

    /// Judge one block: `frames` frames from record frame `first` (negative
    /// in the quiet lead-in), `row(slot)` each input's samples. The first
    /// trip, or `None`. An envelope trip carries the play's worst excursion
    /// against the abort band: every control is judged to the end of the
    /// block that tripped, and nothing after the trip raises an alarm or a
    /// second trip.
    pub fn judge<'a>(
        &mut self,
        first: i64,
        frames: usize,
        row: impl Fn(usize) -> &'a [f64],
    ) -> Option<Trip> {
        let trip = |kind, channel: &str, value: f64, bound: f64, at: i64| Trip {
            kind,
            channel: Some(channel.to_string()),
            value,
            bound,
            at_frame: Some(at.max(0) as usize),
            worst: None,
        };
        // Input overload, every input, on the raw samples.
        for (k, inp) in self.plan.inputs.iter().enumerate() {
            let x = row(inp.slot);
            for (i, v) in x.iter().take(frames).enumerate() {
                let a = v.abs();
                let at = first + i as i64;
                if a >= INPUT_OVERLOAD_FRACTION * inp.range {
                    return Some(trip(
                        TripKind::InputOverload,
                        &inp.channel,
                        a,
                        INPUT_OVERLOAD_FRACTION * inp.range,
                        at,
                    ));
                }
                if a >= INPUT_OVERLOAD_ALARM_FRACTION * inp.range && !self.overload_alarmed[k] {
                    self.overload_alarmed[k] = true;
                    self.alarms.push(trip(
                        TripKind::InputOverload,
                        &inp.channel,
                        a,
                        INPUT_OVERLOAD_ALARM_FRACTION * inp.range,
                        at,
                    ));
                }
            }
        }
        // Limit channels: the raw peak about the running mean, and the
        // running rms about the window's mean.
        for (l, st) in self.plan.limits.iter().zip(self.limits.iter_mut()) {
            let x = row(l.slot);
            for (i, &v) in x.iter().take(frames).enumerate() {
                let at = first + i as i64;
                st.sum += v;
                st.seen += 1;
                let m = st.sum / st.seen as f64;
                if let Some(pk) = l.bound.peak {
                    if (v - m).abs() > pk {
                        return Some(trip(TripKind::LimitPeak, &l.channel, (v - m).abs(), pk, at));
                    }
                }
                st.window.push_back(v);
                st.win_sum += v;
                st.win_sq += v * v;
                if st.window.len() > st.frames {
                    let o = st.window.pop_front().unwrap_or(0.0);
                    st.win_sum -= o;
                    st.win_sq -= o * o;
                }
                if let Some(rb) = l.bound.running_rms {
                    if st.window.len() == st.frames {
                        let n = st.frames as f64;
                        let wm = st.win_sum / n;
                        let r = (st.win_sq / n - wm * wm).max(0.0).sqrt();
                        if r > rb {
                            return Some(trip(TripKind::LimitRms, &l.channel, r, rb, at));
                        }
                    }
                }
            }
        }
        if !self.plan.judge_reference {
            return None;
        }
        let n = self.plan.record_len as i64;
        let mut tripped: Option<Trip> = None;
        for (c, st) in self.plan.controls.iter().zip(self.controls.iter_mut()) {
            let y = row(c.slot);
            for (i, &v) in y.iter().take(frames).enumerate() {
                let at = first + i as i64;
                if at < 0 || at >= n {
                    continue;
                }
                let r = c.reference[at as usize];
                st.sum += v;
                st.ref_sum += r;
                st.seen += 1;
                // Both about their running means over the same frames, so a
                // response that is its reference reads no error.
                let ym = st.sum / st.seen as f64;
                let rm = st.ref_sum / st.seen as f64;
                let e = ((v - ym) - (r - rm)).abs();
                let grow = c.widening.get(at as usize).copied().unwrap_or(0.0);
                let (abort, alarm) = (c.abort_band + grow, c.alarm_band + grow);
                if abort > 0.0
                    && self
                        .worst
                        .as_ref()
                        .is_none_or(|w| e / abort > w.value / w.bound)
                {
                    self.worst = Some(Excursion {
                        channel: c.channel.clone(),
                        value: e,
                        bound: abort,
                        at_frame: at as usize,
                    });
                }
                if tripped.is_some() {
                    continue;
                }
                if e > abort {
                    st.out_in_a_row += 1;
                    if st.out_in_a_row >= self.plan.points_out.max(1) {
                        tripped = Some(trip(TripKind::Envelope, &c.channel, e, abort, at));
                        continue;
                    }
                } else {
                    st.out_in_a_row = 0;
                }
                if e > alarm && !st.alarmed {
                    st.alarmed = true;
                    self.alarms
                        .push(trip(TripKind::Envelope, &c.channel, e, alarm, at));
                }
                st.win_y += (v - ym) * (v - ym);
                st.win_r += (r - rm) * (r - rm);
                st.win_n += 1;
                if st.win_n == self.loss_window {
                    let (wy, wr) = (
                        (st.win_y / st.win_n as f64).sqrt(),
                        (st.win_r / st.win_n as f64).sqrt(),
                    );
                    st.win_y = 0.0;
                    st.win_r = 0.0;
                    st.win_n = 0;
                    if wr >= RESPONSE_LOSS_ACTIVE_FRACTION * st.ref_rms
                        && wr > 0.0
                        && wy < RESPONSE_LOSS_FRACTION * wr
                    {
                        tripped = Some(trip(
                            TripKind::ResponseLost,
                            &c.channel,
                            wy,
                            RESPONSE_LOSS_FRACTION * wr,
                            at,
                        ));
                    }
                }
            }
        }
        tripped.map(|mut t| {
            if t.kind == TripKind::Envelope {
                t.worst = self.worst.clone();
            }
            t
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plan(reference: Vec<f64>) -> WatchPlan {
        WatchPlan {
            fs_hz: 1000.0,
            record_len: reference.len(),
            controls: vec![WatchedControl {
                channel: "3".into(),
                slot: 0,
                reference,
                alarm_band: 0.25,
                abort_band: 0.5,
                widening: Vec::new(),
            }],
            limits: vec![WatchedLimit {
                channel: "7".into(),
                slot: 1,
                bound: LimitBound {
                    peak: Some(2.0),
                    running_rms: Some(0.5),
                    rms_window_s: 0.1,
                },
            }],
            inputs: vec![
                WatchedInput {
                    channel: "3".into(),
                    slot: 0,
                    range: 10.0,
                },
                WatchedInput {
                    channel: "7".into(),
                    slot: 1,
                    range: 10.0,
                },
            ],
            points_out: 2,
            judge_reference: true,
        }
    }

    fn sine(n: usize) -> Vec<f64> {
        (0..n).map(|i| (i as f64 * 0.1).sin()).collect()
    }

    /// Feed `rows` in blocks of 100 from record frame `first`.
    fn feed(j: &mut BlockJudge, rows: &[Vec<f64>], first: i64) -> Option<Trip> {
        let n = rows[0].len();
        let mut s = 0;
        while s < n {
            let e = (s + 100).min(n);
            let t = j.judge(first + s as i64, e - s, |slot| &rows[slot][s..e]);
            if t.is_some() {
                return t;
            }
            s = e;
        }
        None
    }

    /// Whether a tone of `hz` at `times` the abort band, 1 s at 8192 Hz on a
    /// quiet reference, trips the envelope at `points_out`, and where.
    fn tone_trips(hz: f64, times: f64, points_out: u32) -> Option<usize> {
        let fs = 8192.0;
        let n = 8192;
        let mut p = plan(vec![0.0; n]);
        p.fs_hz = fs;
        p.points_out = points_out;
        let band = p.controls[0].abort_band;
        let y: Vec<f64> = (0..n)
            .map(|k| times * band * (2.0 * std::f64::consts::PI * hz * k as f64 / fs).sin())
            .collect();
        let mut j = BlockJudge::new(p);
        feed(&mut j, &[y, vec![0.0; n]], 0)
            .filter(|t| t.kind == TripKind::Envelope)
            .and_then(|t| t.at_frame)
    }

    /// At the default points out, a mid-band tone at twice the abort band
    /// trips the envelope within its first period, at every tone the review
    /// found the count of 8 blind to (512 to 1,500 Hz at 8192 Hz).
    #[test]
    fn mimo_twr_a_mid_band_tone_at_twice_the_abort_band_trips_the_envelope_at_the_default() {
        let d = crate::limits::DEFAULT_ENVELOPE_POINTS_OUT;
        for hz in [512.0, 600.0, 700.0, 800.0, 1000.0, 1200.0, 1500.0] {
            let at = tone_trips(hz, 2.0, d);
            let period = (8192.0 / hz).ceil() as usize;
            assert!(
                at.is_some_and(|f| f <= period),
                "{hz} Hz at twice the band, {d} points out: {at:?}"
            );
        }
    }

    #[test]
    fn mimo_twr_the_watch_trips_the_envelope_after_its_points_out_and_names_the_control() {
        let r = sine(1000);
        let mut y = r.clone();
        y[500] += 0.8;
        // One point out of two allowed: an alarm, no trip.
        let mut j = BlockJudge::new(plan(r.clone()));
        assert_eq!(feed(&mut j, &[y.clone(), vec![0.0; 1000]], 0), None);
        assert_eq!(j.alarms.len(), 1);
        assert_eq!(j.alarms[0].at_frame, Some(500));
        y[501] += 0.8;
        let mut j = BlockJudge::new(plan(r));
        let t = feed(&mut j, &[y, vec![0.0; 1000]], 0).unwrap();
        assert_eq!(t.kind, TripKind::Envelope);
        assert_eq!(t.channel.as_deref(), Some("3"));
        assert_eq!(t.at_frame, Some(501));
        assert!(t.value > 0.5 && t.bound == 0.5);
    }

    /// A tripped play reports its worst excursion against the band as well
    /// as the sample that tripped: here the trip at frame 501, and the worst
    /// at frame 530, later in the same block, on the same control.
    #[test]
    fn mimo_twr_an_envelope_trip_reports_the_play_s_worst_excursion_as_well() {
        let r = sine(1000);
        let mut y = r.clone();
        y[500] += 0.6;
        y[501] += 0.6;
        y[530] += 0.9;
        let mut j = BlockJudge::new(plan(r));
        let t = feed(&mut j, &[y, vec![0.0; 1000]], 0).unwrap();
        assert_eq!((t.kind, t.at_frame), (TripKind::Envelope, Some(501)));
        assert!(t.value > 0.5 && t.value < 0.7, "{t:?}");
        let w = t
            .worst
            .expect("an envelope trip carries its worst excursion");
        assert_eq!((w.channel.as_str(), w.at_frame), ("3", 530));
        assert!(w.value > 0.85 && w.bound == 0.5, "{w:?}");
        assert!(w.ratio() >= t.value / t.bound);
        // The alarm list holds only what came before the trip.
        assert_eq!(j.alarms.len(), 1);
        assert_eq!(j.alarms[0].at_frame, Some(500));
    }

    /// A widened control's bands grow at each frame by that frame's
    /// widening: an error inside the grown band neither alarms nor trips,
    /// and one over it trips against the grown band. A control with no
    /// widening keeps the bands entered.
    #[test]
    fn mimo_twr_the_watch_grows_a_widened_controls_bands_sample_by_sample() {
        let r = sine(1000);
        let widening: Vec<f64> = (0..1000).map(|k| 0.002 * k as f64).collect();
        let widened = |p: &mut WatchPlan| {
            p.controls[0].widening = widening.clone();
            p.points_out = 1;
        };
        // A step of 0.9 at frame 500: over the entered 0.5, under 0.5 + 1.0.
        let mut y = r.clone();
        y[500..].iter_mut().for_each(|v| *v += 0.9);
        let mut p = plan(r.clone());
        widened(&mut p);
        let mut j = BlockJudge::new(p);
        assert_eq!(feed(&mut j, &[y.clone(), vec![0.0; 1000]], 0), None);
        assert!(j.alarms.is_empty(), "{:?}", j.alarms);
        // The same step with no widening trips at the entered band.
        let mut p = plan(r.clone());
        p.points_out = 1;
        let mut j = BlockJudge::new(p);
        let t = feed(&mut j, &[y, vec![0.0; 1000]], 0).unwrap();
        assert_eq!(
            (t.kind, t.at_frame, t.bound),
            (TripKind::Envelope, Some(500), 0.5)
        );
        // A step of 0.9 at frame 100, where the band is 0.5 + 0.2: over the
        // grown band, so it trips there, against the grown band.
        let mut y = r.clone();
        y[100..].iter_mut().for_each(|v| *v += 0.9);
        let mut p = plan(r);
        widened(&mut p);
        let mut j = BlockJudge::new(p);
        let t = feed(&mut j, &[y, vec![0.0; 1000]], 0).unwrap();
        assert_eq!((t.kind, t.at_frame), (TripKind::Envelope, Some(100)));
        assert!((t.bound - (0.5 + widening[100])).abs() < 1e-12, "{t:?}");
        assert!(t.value > t.bound);
        // The alarm grew the same way: a step of 0.5 at frame 100 is over
        // the grown alarm band (0.25 + 0.2), under the grown abort band.
        let r = sine(1000);
        let mut y = r.clone();
        y[100..].iter_mut().for_each(|v| *v += 0.5);
        let mut p = plan(r);
        widened(&mut p);
        let mut j = BlockJudge::new(p);
        assert_eq!(feed(&mut j, &[y, vec![0.0; 1000]], 0), None);
        assert_eq!(j.alarms.len(), 1);
        assert_eq!(j.alarms[0].at_frame, Some(100));
        assert!((j.alarms[0].bound - (0.25 + widening[100])).abs() < 1e-12);
    }

    #[test]
    fn mimo_twr_the_watch_trips_a_limit_channel_on_its_peak_and_its_running_rms() {
        let r = sine(1000);
        let mut z = vec![0.0; 1000];
        z[300] = 2.5;
        let mut j = BlockJudge::new(plan(r.clone()));
        let t = feed(&mut j, &[r.clone(), z], 0).unwrap();
        assert_eq!(
            (t.kind, t.channel.as_deref(), t.at_frame),
            (TripKind::LimitPeak, Some("7"), Some(300))
        );
        // A steady 0.6 rms square wave: under the peak bound, over the rms.
        let z: Vec<f64> = (0..1000)
            .map(|i| if i % 2 == 0 { 0.6 } else { -0.6 })
            .collect();
        let mut j = BlockJudge::new(plan(r));
        let t = feed(&mut j, &[sine(1000), z], 0).unwrap();
        assert_eq!((t.kind, t.at_frame), (TripKind::LimitRms, Some(99)));
    }

    #[test]
    fn mimo_twr_the_watch_raises_an_overload_alarm_then_stops_at_the_range() {
        let r = sine(1000);
        let mut y = r.clone();
        y[200] = 9.2;
        let mut j = BlockJudge::new(plan(r.clone()));
        // 9.2 of a 10 range: the alarm (and an envelope trip follows from the
        // same sample, as it should; the alarm came first).
        let _ = feed(&mut j, &[y, vec![0.0; 1000]], 0);
        assert_eq!(j.alarms[0].kind, TripKind::InputOverload);
        assert_eq!(j.alarms[0].at_frame, Some(200));
        let mut z = vec![0.0; 1000];
        z[50] = -9.9;
        let mut j = BlockJudge::new(plan(r));
        let t = feed(&mut j, &[sine(1000), z], -100).unwrap();
        assert_eq!(t.kind, TripKind::InputOverload);
        assert_eq!(t.channel.as_deref(), Some("7"));
        assert!((t.bound - 9.8).abs() < 1e-12 && t.value == 9.9);
        // In the quiet lead-in the frame reads 0.
        assert_eq!(t.at_frame, Some(0));
    }

    #[test]
    fn mimo_twr_the_watch_trips_a_control_whose_response_is_lost() {
        let r = sine(1000);
        let mut y = r.clone();
        y[250..].iter_mut().for_each(|v| *v = 0.0);
        let mut p = plan(r);
        p.controls[0].abort_band = 10.0;
        p.controls[0].alarm_band = 10.0;
        let mut j = BlockJudge::new(p);
        let t = feed(&mut j, &[y, vec![0.0; 1000]], 0).unwrap();
        assert_eq!(t.kind, TripKind::ResponseLost);
        assert_eq!(t.channel.as_deref(), Some("3"));
        assert_eq!(t.at_frame, Some(499));
    }
}
