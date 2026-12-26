//! Counts and lists in the sentences a person reads.

/// `1 frame`, `3 frames`.
pub fn count(n: usize, one: &str) -> String {
    format!("{n} {one}{}", if n == 1 { "" } else { "s" })
}

/// A time to the whole second: `1 second`, `12 seconds`.
pub fn seconds(s: f64) -> String {
    count(s.max(0.0).round() as usize, "second")
}

/// Channels by number: `gauge 1`, `gauges 1 and 2`, `gauges 1, 2 and 5`.
pub fn channels(one: &str, list: &[u32]) -> String {
    match list {
        [only] => format!("{one} {only}"),
        [first @ .., last] => {
            let first: Vec<String> = first.iter().map(u32::to_string).collect();
            format!("{one}s {} and {last}", first.join(", "))
        }
        [] => format!("no {one}"),
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::verdict::Reason;

    #[test]
    fn one_is_singular_and_more_are_plural() {
        assert_eq!(count(1, "frame"), "1 frame");
        assert_eq!(count(0, "frame"), "0 frames");
        assert_eq!(seconds(0.8), "1 second");
        assert_eq!(seconds(12.4), "12 seconds");
        assert_eq!(channels("gauge", &[4]), "gauge 4");
        assert_eq!(channels("gauge", &[4, 7]), "gauges 4 and 7");
        assert_eq!(channels("gauge", &[1, 4, 7]), "gauges 1, 4 and 7");
    }

    #[test]
    fn a_reason_names_one_gauge_as_one() {
        let said = |gauges| Reason::BroadChange { gauges }.words(&[1, 2, 5]);
        assert!(said(vec![0]).ends_with("at gauge 1."), "{}", said(vec![0]));
        assert!(said(vec![0, 2]).ends_with("at gauges 1 and 5."));
        let during = Reason::ChangedDuring {
            gauge: 0,
            f_hz: 90.0,
            frames: (1, 32),
        };
        let said = during.words(&[1]);
        assert!(said.contains("about 1 of its 32 frames"), "{said}");
    }
}
