//! The simulator's time against the clock on the wall.

use std::time::{Duration, Instant};

/// Behind by more than this, a run was held and nothing was simulated: time goes on from
/// there. Caught up instead, the levels that follow a hold would pass in an instant.
const MOST_BEHIND_S: f64 = 1.0;
const LONGEST_WAIT_S: f64 = 0.25;

pub struct Pace {
    speed: f64,
    /// A moment, and the simulated time it was, seconds.
    from: Option<(Instant, f64)>,
}

impl Pace {
    /// `speed` seconds of simulated time in one of the clock's; as fast as it goes at 0.
    pub fn new(speed: f64) -> Pace {
        Pace { speed, from: None }
    }

    /// How long to wait before the simulator may go on from `t_s` of its own time.
    pub fn wait(&mut self, t_s: f64, now: Instant) -> Duration {
        if self.speed <= 0.0 {
            return Duration::ZERO;
        }
        let (at, from_s) = *self.from.get_or_insert((now, t_s));
        let ahead = (t_s - from_s) / self.speed - now.duration_since(at).as_secs_f64();
        if ahead < -MOST_BEHIND_S {
            self.from = Some((now, t_s));
        }
        Duration::from_secs_f64(ahead.clamp(0.0, LONGEST_WAIT_S))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_hold_is_not_caught_up() {
        let start = Instant::now();
        let at = |s: f64| start + Duration::from_secs_f64(s);
        let mut p = Pace::new(1.0);
        assert_eq!(p.wait(0.0, at(0.0)), Duration::ZERO);
        assert_eq!(p.wait(0.2, at(0.0)), Duration::from_secs_f64(0.2));
        // A person took a minute; the simulator did nothing.
        assert_eq!(p.wait(0.4, at(60.0)), Duration::ZERO);
        assert_eq!(p.wait(0.6, at(60.0)), Duration::from_secs_f64(0.2));
        // A computer a little late is not a hold, and makes it up.
        assert_eq!(p.wait(0.8, at(60.9)), Duration::ZERO);
        assert_eq!(p.wait(1.5, at(60.9)), Duration::from_secs_f64(0.2));
        assert_eq!(Pace::new(0.0).wait(9.0, at(0.0)), Duration::ZERO);
    }
}
