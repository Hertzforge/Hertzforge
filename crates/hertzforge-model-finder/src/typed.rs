//! The ceiling a person typed for an article, as the run and whoever may lower it share it.

use std::sync::atomic::{AtomicU64, Ordering};

/// How far a level may read over the ceiling by rounding alone, dB.
pub(crate) const ROUNDING_DB: f64 = 0.01;

/// A share of the highest response of the series, in amplitude. Any thread may lower it, and
/// nothing raises it.
#[derive(Debug)]
pub struct TypedCeiling(AtomicU64);

impl TypedCeiling {
    pub(crate) fn new(share: f64) -> TypedCeiling {
        TypedCeiling(AtomicU64::new(share.to_bits()))
    }

    pub fn share(&self) -> f64 {
        f64::from_bits(self.0.load(Ordering::SeqCst))
    }

    /// Lower it to `share`. One that is not lower, or not a number above zero, changes nothing.
    pub fn lower(&self, share: f64) {
        if share.is_finite() && share > 0.0 {
            // Numbers above zero are in the order of their bits.
            self.0.fetch_min(share.to_bits(), Ordering::SeqCst);
        }
    }

    /// Against the highest reference of the series, dB.
    pub(crate) fn db(&self) -> f64 {
        20.0 * self.share().log10()
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_typed_ceiling_is_only_ever_lowered() {
        let c = TypedCeiling::new(0.5);
        for (asked, then) in [
            (0.8, 0.5),
            (0.3, 0.3),
            (0.4, 0.3),
            (0.0, 0.3),
            (-1.0, 0.3),
            (f64::NAN, 0.3),
        ] {
            c.lower(asked);
            assert_eq!(c.share(), then, "asked {asked}");
        }
    }
}
