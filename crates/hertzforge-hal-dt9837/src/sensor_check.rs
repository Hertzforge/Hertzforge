//! Is there a sensor on an IEPE input? Judged by turning its current on for a second and
//! off again.
//!
//! The current lifts the cable to the sensor's bias, and the AC coupling passes that step
//! and starts to charge. A shorted cable never lifts. With the current off again, a sensor
//! lets the coupling's charge drain; an open cable has nowhere for it to go. Measured on a
//! card at three on-times each (4 mA, +/-10 V range):
//!
//! | on the input | moved | left 1 s after the current went off |
//! |---|---|---|
//! | a sensor biased at 12.1 V, slow to come on | 6.6 V | 71 to 72 % |
//! | a sensor biased at 10.8 V, there at once | the 10 V limit | 65 to 66 % |
//! | an open cable | the 10 V limit | 96 % |
//! | a shorted cable | 0.03 V | |
//!
//! The size of the step does not tell an open cable from a sensor that is quick to its
//! bias: the front end stops near 11.7 V and clips both. Nor does the drop as the current
//! goes off: an open cable floats where it is.
//!
//! The watching is on the +/-10 V range: a smaller one puts every sensor at its limit.

/// How long the current is on for the check, seconds.
pub const ON_S: f64 = 1.0;
/// When what is left is read, seconds after the current went off.
pub const LEFT_AFTER_S: f64 = 1.0;
/// The mean over this long is what is judged, so vibration and mains do not count, seconds.
pub const WINDOW_S: f64 = 0.05;
/// The AC coupling's time constant with something on the cable, seconds.
pub const COUPLING_TAU_S: f64 = 2.85;
/// A cable that moved the input less than this is shorted, volts.
pub const SHORT_V: f64 = 0.5;
/// An open cable keeps more than this fraction of its reading.
pub const OPEN_LEFT: f64 = 0.85;
/// An open cable reads at least this as the current goes off, volts (1.3 V measured): with
/// less, the fraction left would be of the input's own offset.
pub const OPEN_LEAST_V: f64 = 0.3;
/// The most a previous run may leave on an input when the current comes on, volts.
pub const REST_V: f64 = 2.0;
/// The longest wait for that, seconds. Only an open cable is still over it by then.
pub const REST_LIMIT_S: f64 = 5.0;
/// The start of a scan that is not judged for it, seconds.
pub const REST_MIN_S: f64 = 0.15;

/// What an input's cable has on it.
#[derive(Debug, Clone, Copy, PartialEq)]
pub enum Verdict {
    /// Something drew the current.
    Sensor,
    /// Nothing did.
    Open,
    /// The current went straight to the shield.
    Shorted,
}

/// Means over [`WINDOW_S`] of chosen columns of an interleaved stream.
#[derive(Debug, Clone)]
pub struct Windows {
    columns: Vec<usize>,
    width: usize,
    frames: usize,
    seen: usize,
    sums: Vec<f64>,
}

impl Windows {
    pub fn new(columns: Vec<usize>, width: usize, rate_hz: f64) -> Self {
        Windows {
            sums: vec![0.0; columns.len()],
            columns,
            width: width.max(1),
            frames: ((WINDOW_S * rate_hz).round() as usize).max(1),
            seen: 0,
        }
    }

    /// Take a block in volts; `each` gets one mean per column for every window it closes.
    pub fn feed(&mut self, block: &[f64], mut each: impl FnMut(&[f64])) {
        for frame in block.chunks_exact(self.width) {
            for (s, &c) in self.sums.iter_mut().zip(&self.columns) {
                *s += frame[c];
            }
            self.seen += 1;
            if self.seen == self.frames {
                for s in &mut self.sums {
                    *s /= self.frames as f64;
                }
                each(&self.sums);
                self.sums.fill(0.0);
                self.seen = 0;
            }
        }
    }
}

/// How many windows make up `seconds`.
pub fn windows_in(seconds: f64) -> usize {
    (seconds / WINDOW_S).round() as usize
}

/// One input through the check.
#[derive(Debug, Clone)]
pub struct SensorCheck {
    /// The input just before the current came on, volts.
    rest_v: f64,
    on_windows: usize,
    /// The furthest the input moved for the current, volts.
    moved_v: f64,
    /// The input as the current went off, and [`LEFT_AFTER_S`] later, volts.
    off_v: f64,
    later_v: f64,
}

impl SensorCheck {
    pub fn new(rest_v: f64) -> Self {
        SensorCheck {
            rest_v,
            on_windows: 0,
            moved_v: 0.0,
            off_v: 0.0,
            later_v: 0.0,
        }
    }

    /// The mean of the next [`WINDOW_S`] with the current on.
    pub fn on(&mut self, mean_v: f64) {
        self.on_windows += 1;
        let t = self.on_windows as f64 * WINDOW_S;
        let resting = self.rest_v * (-t / COUPLING_TAU_S).exp();
        self.moved_v = self.moved_v.max((mean_v - resting).abs());
    }

    /// The mean of the `n`th [`WINDOW_S`] with it off again, from 0.
    pub fn off(&mut self, n: usize, mean_v: f64) {
        if n == 0 {
            self.off_v = mean_v;
        } else if n == windows_in(LEFT_AFTER_S) {
            self.later_v = mean_v;
        }
    }

    /// The furthest the input moved, volts.
    pub fn moved_v(&self) -> f64 {
        self.moved_v
    }

    /// The fraction of the reading left.
    pub fn left(&self) -> f64 {
        if self.off_v.abs() < OPEN_LEAST_V {
            0.0
        } else {
            self.later_v / self.off_v
        }
    }

    pub fn verdict(&self) -> Verdict {
        if self.moved_v < SHORT_V {
            Verdict::Shorted
        } else if self.left() > OPEN_LEFT {
            Verdict::Open
        } else {
            Verdict::Sensor
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// The verdict on an input that reads `on(t)` with the current on, then `off(t)`.
    fn judge(rest: f64, on: impl Fn(f64) -> f64, off: impl Fn(f64) -> f64) -> SensorCheck {
        let mut c = SensorCheck::new(rest);
        for n in 0..windows_in(ON_S) {
            c.on(on((n as f64 + 0.5) * WINDOW_S).clamp(-10.0, 10.0));
        }
        for n in 0..=windows_in(LEFT_AFTER_S) {
            c.off(n, off((n as f64 + 0.5) * WINDOW_S).clamp(-10.0, 10.0));
        }
        c
    }

    fn fade(from: f64, tau: f64) -> impl Fn(f64) -> f64 {
        move |t| from * (-t / tau).exp()
    }

    #[test]
    fn the_four_measured_inputs_are_told_apart() {
        // Volts off a card with the current on for 1 s: at the first window, the last, as it
        // went off, and 1 s after that.
        let line = |a: f64, b: f64| move |t: f64| a + (b - a) * t / ON_S;
        for (name, on, off, later, want) in [
            ("slow sensor", (4.3, 6.53), -1.813, 0.713, Verdict::Sensor),
            ("quick sensor", (10.0, 7.13), -3.709, 0.652, Verdict::Sensor),
            ("open cable", (10.0, 8.02), -1.434, 0.957, Verdict::Open),
            ("short", (0.026, 0.02), -0.01, 1.0, Verdict::Shorted),
        ] {
            let c = judge(0.0, line(on.0, on.1), |t| {
                off * (1.0 - (1.0 - later) * (t - 0.5 * WINDOW_S))
            });
            assert_eq!(c.verdict(), want, "{name}: {c:?}");
        }
    }

    #[test]
    fn what_an_earlier_run_left_does_not_change_the_verdict() {
        // A short under a resting reading only lets it fade.
        for rest in [-REST_V, REST_V] {
            let c = judge(rest, fade(rest, 2.85), fade(rest * 0.7, 2.85));
            assert_eq!(c.verdict(), Verdict::Shorted, "{c:?}");
        }
        // A cable that lost its sensor after a run rests far from zero, and is open.
        let c = judge(-9.0, fade(10.0, 2.85), fade(-9.5, 23.0));
        assert_eq!(c.verdict(), Verdict::Open, "{c:?}");
    }

    #[test]
    fn a_small_reading_is_never_called_open_on_its_offset() {
        let c = judge(0.0, fade(1.0, 2.85), |_| -0.02);
        assert_eq!(c.verdict(), Verdict::Sensor, "{c:?}");
    }

    #[test]
    fn vibration_and_mains_do_not_count() {
        let mut w = Windows::new(vec![1], 2, 10_000.0);
        let hum = |n: usize| 3.0 * (2.0 * std::f64::consts::PI * 60.0 * n as f64 / 1e4).sin();
        let mut c = SensorCheck::new(0.0);
        let on: Vec<f64> = (0..10_000).flat_map(|n| [9.9, hum(n)]).collect();
        w.feed(&on, |m| c.on(m[0]));
        assert_eq!(c.verdict(), Verdict::Shorted, "{c:?}");
    }
}
