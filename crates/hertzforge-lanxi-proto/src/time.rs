//! The protocol's 12-byte time stamp (page 74): the size of a clock tick as powers of
//! 2, 3, 5 and 7, and a count of those ticks.
//!
//! Kept as integers. A sample rate is a ratio of two of them, and one such as
//! 131,072 S/s has to come out exact for the arm gate, which refuses a rate that
//! differs from the profile's by more than one part in a million.

/// A time, or a period: `ticks` ticks of `1 / (2^k 3^l 5^m 7^n)` seconds.
///
/// As a time it counts from 1970-01-01 00:00. As a signal's period it is the time
/// between two samples.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct TimeStamp {
    /// The exponents of 2, 3, 5 and 7, in the order they are sent.
    pub exponents: [u8; 4],
    pub ticks: u64,
}

impl TimeStamp {
    /// Bytes on the wire.
    pub const LEN: usize = 12;

    /// From the wire: four exponents, then the count, little-endian.
    pub fn from_bytes(b: &[u8; Self::LEN]) -> Self {
        let [k, l, m, n, count @ ..] = *b;
        TimeStamp {
            exponents: [k, l, m, n],
            ticks: u64::from_le_bytes(count),
        }
    }

    /// Ticks in a second, exact. `None` when it does not fit: the guide's own largest
    /// is 2^22 x 3^2 x 5^3 x 7^2 (page 75), so such a value is damage, not a clock.
    pub fn ticks_per_second(&self) -> Option<u128> {
        [2u128, 3, 5, 7]
            .iter()
            .zip(self.exponents)
            .try_fold(1u128, |acc, (base, exp)| {
                acc.checked_mul(base.checked_pow(u32::from(exp))?)
            })
    }

    /// Read as a period, the rate it stands for in Hz. `None` for a period of zero or
    /// a tick that does not fit.
    pub fn rate_hz(&self) -> Option<f64> {
        let per_second = self.ticks_per_second()?;
        (self.ticks != 0).then(|| per_second as f64 / self.ticks as f64)
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn period(exponents: [u8; 4], ticks: u64) -> TimeStamp {
        TimeStamp { exponents, ticks }
    }

    #[test]
    fn the_exponents_come_first_and_the_count_is_little_endian() {
        let t = TimeStamp::from_bytes(&[17, 1, 2, 3, 0x04, 0x03, 0x02, 0x01, 0, 0, 0, 0x80]);
        assert_eq!(t.exponents, [17, 1, 2, 3]);
        assert_eq!(t.ticks, 0x8000_0000_0102_0304);
    }

    #[test]
    fn each_exponent_raises_its_own_base() {
        assert_eq!(period([1, 0, 0, 0], 1).ticks_per_second(), Some(2));
        assert_eq!(period([0, 1, 0, 0], 1).ticks_per_second(), Some(3));
        assert_eq!(period([0, 0, 1, 0], 1).ticks_per_second(), Some(5));
        assert_eq!(period([0, 0, 0, 1], 1).ticks_per_second(), Some(7));
        // The guide's tick, about 4.33 ps (page 73).
        let guide = period([22, 2, 3, 2], 1).ticks_per_second().unwrap();
        assert_eq!(guide, 4_194_304 * 9 * 125 * 49);
        assert!((1e12 / guide as f64 - 4.33).abs() < 0.01);
    }

    #[test]
    fn a_period_gives_its_rate_exactly() {
        assert_eq!(period([17, 0, 0, 0], 1).rate_hz(), Some(131_072.0));
        assert_eq!(period([17, 0, 0, 0], 8).rate_hz(), Some(16_384.0));
        // 51.2 kHz is 2^11 x 5^2; the same rate in a finer tick is the same number.
        assert_eq!(period([11, 0, 2, 0], 1).rate_hz(), Some(51_200.0));
        assert_eq!(
            period([22, 2, 3, 2], 2048 * 9 * 5 * 49).rate_hz(),
            Some(51_200.0)
        );
    }

    #[test]
    fn a_period_that_cannot_be_a_rate_has_none() {
        assert_eq!(period([17, 0, 0, 0], 0).rate_hz(), None);
        assert_eq!(period([255, 255, 255, 255], 1).rate_hz(), None);
        assert_eq!(period([128, 0, 0, 0], 1).rate_hz(), None);
        assert_eq!(period([127, 1, 0, 0], 1).rate_hz(), None);
    }
}
