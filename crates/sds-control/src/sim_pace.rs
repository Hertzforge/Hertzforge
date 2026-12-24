//! The simulator's time against the clock on the wall.

use std::time::{Duration, Instant};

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
        Duration::from_secs_f64(ahead.clamp(0.0, LONGEST_WAIT_S))
    }

    /// The run was held for this long with nothing simulated. The clock goes on from
    /// there: caught up instead, the levels after a hold would pass in an instant. Time
    /// lost to slow computing is not a hold, and is made up.
    pub fn held(&mut self, time: Duration) {
        if let Some((at, _)) = &mut self.from {
            *at += time;
        }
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
        p.held(Duration::from_secs(60));
        assert_eq!(p.wait(0.4, at(60.2)), Duration::from_secs_f64(0.2));
        // A computer that was slow is not a hold, and makes it up.
        assert_eq!(p.wait(0.6, at(65.0)), Duration::ZERO);
        assert_eq!(p.wait(5.0, at(65.0)), Duration::ZERO);
        assert_eq!(p.wait(5.2, at(65.0)), Duration::from_secs_f64(0.2));
        assert_eq!(Pace::new(0.0).wait(9.0, at(0.0)), Duration::ZERO);
    }
}
