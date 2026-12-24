//! Which level to read, and whether a request is inside what was measured.

use crate::{ArticleModel, ModelError};

/// What a caller wants to use a model for. A member left out is not asked about.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Request {
    /// The lowest and highest frequency, Hz.
    pub band_hz: Option<(f64, f64)>,
    /// The overall response, dB against `level_reference`.
    pub overall_db: Option<f64>,
    /// The rms response at single gauges, by channel, each in its gauge's unit.
    pub gauges: Vec<(u32, f64)>,
}

/// Where a request goes past what the model covers. Beyond it a model is held and
/// not extended.
#[derive(Clone, Debug, Default, PartialEq)]
pub struct Coverage {
    /// The band asked for and the band the model may be read on, when the first is
    /// not inside the second.
    pub band_hz: Option<Outside<(f64, f64)>>,
    /// The overall response asked for and the highest measured, when it is above.
    pub overall_db: Option<Outside<f64>>,
    /// The same for single gauges.
    pub gauges: Vec<GaugeOutside>,
}

/// What was asked for against what was measured.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Outside<T> {
    pub asked: T,
    pub measured: T,
}

/// A gauge asked for more than it measured.
#[derive(Clone, Copy, Debug, PartialEq)]
pub struct GaugeOutside {
    pub channel: u32,
    pub asked: f64,
    /// `None` when the model holds no response for the gauge, or has no such gauge.
    pub highest: Option<f64>,
}

impl Coverage {
    /// Whether everything asked about is inside.
    pub fn is_inside(&self) -> bool {
        self.band_hz.is_none() && self.overall_db.is_none() && self.gauges.is_empty()
    }
}

impl ArticleModel {
    /// The random levels, by number, with the overall response each reached in dB.
    pub fn random_levels(&self) -> Vec<(usize, f64)> {
        let levels = self.header().levels.iter().enumerate();
        levels
            .filter(|(_, l)| l.signal.kind.is_random())
            .filter_map(|(i, l)| Some((i, l.reached.overall_db?)))
            .collect()
    }

    /// The level a reader takes when it is not told which: the random level with
    /// the highest response, the later one on a tie.
    pub fn highest_level(&self) -> Result<usize, ModelError> {
        self.nearest_level(f64::INFINITY)
    }

    /// The random level whose reached overall response is nearest `overall_db`.
    /// Halfway between two it is the lower one; of levels that reached the same it
    /// is the later one.
    pub fn nearest_level(&self, overall_db: f64) -> Result<usize, ModelError> {
        if overall_db.is_nan() {
            return Err(ModelError::Unavailable(
                "the level asked for is not a number".into(),
            ));
        }
        let mut best: Option<(usize, f64)> = None;
        for (i, db) in self.random_levels() {
            let better = best.is_none_or(|(_, held)| {
                // Compared on the line between them, so an infinite request works.
                let middle = held / 2.0 + db / 2.0;
                if db > held {
                    overall_db > middle
                } else {
                    overall_db <= middle || db == held
                }
            });
            if better {
                best = Some((i, db));
            }
        }
        best.map(|(i, _)| i)
            .ok_or_else(|| ModelError::Unavailable("the model has no random level".into()))
    }

    /// The first and last frequency the model may be read at, Hz.
    pub fn valid_band_hz(&self) -> (f64, f64) {
        let h = self.header();
        let [lo, hi] = h.validity.band;
        (lo as f64 * h.grid.df_hz, (hi - 1) as f64 * h.grid.df_hz)
    }

    /// Where a request goes past the band of validity or the highest response
    /// measured. A figure that is not a number is outside.
    pub fn coverage(&self, request: &Request) -> Coverage {
        let highest = &self.header().validity.highest;
        let band = self.valid_band_hz();
        // A band edge worked out another way can differ from a line by rounding.
        let slack = 1e-9 * band.1;
        let inside =
            |(lo, hi): (f64, f64)| lo >= band.0 - slack && hi <= band.1 + slack && lo <= hi;
        let gauges = self.header().gauges();
        let gauge = |&(channel, asked): &(u32, f64)| {
            let place = gauges.iter().position(|r| r.channel == channel);
            let most = place.and_then(|i| highest.gauges[i]);
            (!most.is_some_and(|most| asked <= most)).then_some(GaugeOutside {
                channel,
                asked,
                highest: most,
            })
        };
        let measured = highest.overall_db;
        Coverage {
            band_hz: request
                .band_hz
                .filter(|&asked| !inside(asked))
                .map(|asked| Outside {
                    asked,
                    measured: band,
                }),
            overall_db: request
                .overall_db
                .filter(|&asked| asked > measured || asked.is_nan())
                .map(|asked| Outside { asked, measured }),
            gauges: request.gauges.iter().filter_map(gauge).collect(),
        }
    }
}
