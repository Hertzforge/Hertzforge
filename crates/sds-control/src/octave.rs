//! A density on proportional (octave) bands, as a run's plots draw it when the person picks
//! Bands. The bands and the rule are the analysis side's (`hertzforge.core.octave`), so a run
//! plot on bands reads as the report's banded plot of the same data:
//!
//! - The bands are the base-ten system of ANSI/ASA S1.11-2014 and IEC 61260-1:2014, on one
//!   fixed grid: an octave is a factor of `10^0.3`, the band ratio at 1/n octave is
//!   `10^(0.3/n)`, and for an even `n` the edges are on the grid (`10^(0.3 k/n)`), for an
//!   odd one the centers. The range only picks which bands of the grid are drawn.
//! - A band's value is the content of the lines' bins that fall in it, divided by the band's
//!   whole width, so the area under the curve, and its RMS, is unchanged. A band the lines
//!   only partly cover holds that content over its whole width; the bands are never cut to
//!   the data. A band with no line that is a number under it is not a number.
//!
//! - A plot offers several widths ([`OFFERED`]) and the law's own when it controls on bands
//!   of another, and each density is sent on all of them: the width is the person's choice
//!   on the plot, which then only picks among values the service sent.
//!
//! Only what is drawn: the run judges its abort lines on its own lines, never on bands.

/// Bands to the octave a run's plot offers, the coarsest first.
pub const OFFERED: [u32; 5] = [1, 3, 6, 12, 24];

/// Bands to the octave a plot opens on when the law does not control on bands of its own.
pub const DEFAULT: u32 = 6;

/// The most bands to the octave a plot is drawn on: the band-average law's own limit, and
/// as far as the edges' rounding is shown to hold ([`ten_figures`]).
pub const MAX_PER_OCTAVE: u32 = 48;

/// One octave as a power of ten.
const DECADE_FRACTION: f64 = 0.3;

/// How close to a whole step of the grid counts as on it: an edge that comes back from a
/// power and a logarithm a float's breadth under its own grid point is not floored a step
/// lower (the analysis side's `SNAP`).
const SNAP: f64 = 1e-9;

/// An edge to 10 significant figures. `10^x` is not correctly rounded in every math library:
/// macOS and Linux give edges a bit apart, and a plot's bands would then differ by platform
/// in their last bit (the golden frames hold the service to its bytes). Every edge of every
/// grid from 1 to [`MAX_PER_OCTAVE`] bands to the octave, from 1 mHz to 10 MHz, lies more
/// than 40 units of its last place away from a 10-figure rounding midpoint, so the rounded
/// edge is the same everywhere. At 12 figures some orders (13, 17, 23, 29 and others) come
/// within a unit of a midpoint, and only the 1/6 octave grid was clear.
fn ten_figures(x: f64) -> f64 {
    format!("{x:.9e}").parse().unwrap_or(x)
}

/// The edges of every band of the grid that overlaps `low` to `high` Hz, one more than there
/// are bands, each to 10 significant figures. Empty unless `0 < low < high`.
pub fn edges(low: f64, high: f64, per_octave: u32) -> Vec<f64> {
    if !(low > 0.0 && high > low && per_octave >= 1) {
        return Vec::new();
    }
    let step = DECADE_FRACTION / per_octave as f64;
    let offset = if per_octave % 2 == 1 { 0.5 } else { 0.0 };
    let first = (low.log10() / step - offset + SNAP).floor() as i64;
    let last = (high.log10() / step - offset - SNAP).ceil() as i64;
    (first..=last)
        .map(|k| ten_figures(10f64.powf(step * (k as f64 + offset))))
        .collect()
}

/// Each band's center, the geometric mean of its edges.
pub fn centers(edges: &[f64]) -> Vec<f64> {
    edges.windows(2).map(|w| (w[0] * w[1]).sqrt()).collect()
}

/// A density's values on bands, and the bands' edges.
#[derive(Debug, Clone, PartialEq)]
pub struct Banded {
    pub edges: Vec<f64>,
    pub y: Vec<f64>,
}

/// The widths a plot offers: [`OFFERED`], with `own` (the law's bands to the octave) among
/// them in order when it is not one of them already and is from 1 to [`MAX_PER_OCTAVE`].
pub fn offered(own: Option<u32>) -> Vec<u32> {
    let mut out = OFFERED.to_vec();
    if let Some(n) = own.filter(|n| (1..=MAX_PER_OCTAVE).contains(n)) {
        if !out.contains(&n) {
            out.push(n);
            out.sort_unstable();
        }
    }
    out
}

/// A density on every width a plot offers, and the width it opens on.
#[derive(Debug, Clone, PartialEq)]
pub struct Octaves {
    /// Bands to the octave the plot opens on: the law's own, else [`DEFAULT`].
    pub default: u32,
    /// Each width, coarsest first, and the density on it.
    pub widths: Vec<(u32, Banded)>,
}

/// `values` on the bands of `per_octave`, one per line whose bins have the ascending edges
/// `line_edges` (one more than there are lines), from the lowest bin edge above zero to the
/// highest. None when the lines span no range above zero hertz.
pub fn band_on(line_edges: &[f64], values: &[f64], per_octave: u32) -> Option<Banded> {
    let n = values.len();
    if n == 0 || line_edges.len() != n + 1 {
        return None;
    }
    // A line at zero hertz stands for a bin half below zero: the bands start at the
    // lowest edge above zero, as the analysis side's do.
    let low = line_edges[..n].iter().copied().find(|e| *e > 0.0)?;
    let edges = edges(low, line_edges[n], per_octave);
    if edges.len() < 2 {
        return None;
    }
    let y = resample(line_edges, values, &edges);
    Some(Banded { edges, y })
}

/// `values` on every width a plot offers ([`offered`]), opening on `own` (the law's bands
/// to the octave) when it is one of them, else on [`DEFAULT`]. None when the lines span no
/// range above zero hertz.
pub fn band(line_edges: &[f64], values: &[f64], own: Option<u32>) -> Option<Octaves> {
    let widths: Vec<(u32, Banded)> = offered(own)
        .into_iter()
        .map(|n| band_on(line_edges, values, n).map(|b| (n, b)))
        .collect::<Option<_>>()?;
    let default = own
        .filter(|n| widths.iter().any(|(w, _)| w == n))
        .unwrap_or(DEFAULT);
    Some(Octaves { default, widths })
}

/// `values` on the bands whose edges are `bands`: each band takes the part of every line's
/// bin inside it, times the line's value, over the band's whole width. Lines that are not a
/// number add nothing, and a band with none that is under it is not a number.
pub fn resample(line_edges: &[f64], values: &[f64], bands: &[f64]) -> Vec<f64> {
    let n = values.len().min(line_edges.len().saturating_sub(1));
    let mut out = Vec::with_capacity(bands.len().saturating_sub(1));
    let mut first = 0;
    for w in bands.windows(2) {
        let (lo, hi) = (w[0], w[1]);
        while first < n && line_edges[first + 1] <= lo {
            first += 1;
        }
        let (mut content, mut covered) = (0.0, false);
        let mut i = first;
        while i < n && line_edges[i] < hi {
            let overlap = line_edges[i + 1].min(hi) - line_edges[i].max(lo);
            if overlap > 0.0 && values[i].is_finite() {
                content += values[i] * overlap;
                covered = true;
            }
            i += 1;
        }
        out.push(if covered {
            content / (hi - lo)
        } else {
            f64::NAN
        });
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    fn close(a: f64, b: f64) -> bool {
        (a - b).abs() <= 1e-12 * a.abs().max(b.abs()).max(1e-300)
    }

    #[test]
    fn an_edge_is_its_value_to_ten_figures_whatever_the_platform_s_pow() {
        // 10^0.05 is 1.122018454301963..., and 10^3.05 is 1122.018454301963...
        let e = edges(1.05, 1.1, 6);
        assert_eq!(e, vec![1.0, 1.122018454], "{e:?}");
        let e = edges(1100.0, 1150.0, 6);
        assert_eq!(e, vec![1000.0, 1122.018454, 1258.925412], "{e:?}");
        // 1/43 octave, where an edge comes within a unit of its last place of a 12-figure
        // midpoint (23872.99882925 to 12 figures, a tie broken by the last bit of pow)
        let e = edges(23860.0, 23880.0, 43);
        assert!(e.contains(&23872.99883), "{e:?}");
    }

    #[test]
    fn sixth_octave_edges_are_on_the_base_ten_grid_and_1000_hz_is_an_edge() {
        let e = edges(900.0, 1100.0, 6);
        assert!(e.iter().any(|v| close(*v, 1000.0)), "{e:?}");
        for w in e.windows(2) {
            // each edge is rounded to 10 figures, so a ratio is good to about 1e-9
            let ratio = w[1] / w[0] / 10f64.powf(0.05);
            assert!((ratio - 1.0).abs() < 1e-9, "{e:?}");
        }
        // the band ratio is the base-ten one, not 2^(1/6)
        assert!((10f64.powf(0.05) - 2f64.powf(1.0 / 6.0)).abs() > 4e-4);
        assert!(e[0] <= 900.0 && *e.last().unwrap() >= 1100.0);
    }

    #[test]
    fn third_octave_centers_are_on_the_grid() {
        let e = edges(900.0, 1100.0, 3);
        let c = centers(&e);
        // the mean of two edges rounded to 10 figures is good to about 1e-10
        assert!(c.iter().any(|v| (v / 1000.0 - 1.0).abs() < 1e-9), "{c:?}");
    }

    #[test]
    fn an_edge_already_on_the_grid_adds_no_band() {
        let e = edges(1000.0, 10f64.powf(3.05), 6);
        assert_eq!(e.len(), 2, "{e:?}");
    }

    #[test]
    fn the_area_under_the_lines_is_kept() {
        // 1 Hz lines from 0 to 4096 Hz, a slope of density
        let n = 4097;
        let f: Vec<f64> = (0..n).map(|k| k as f64).collect();
        let y: Vec<f64> = f.iter().map(|v| 1e-3 * (1.0 + v / 100.0)).collect();
        let e = crate::views::bin_edges(&f);
        let b = band_on(&e, &y, 6).unwrap();
        // every part of a bin inside the bands, the 0 Hz line's included
        let (lo, hi) = (b.edges[0], *b.edges.last().unwrap());
        let area_lines: f64 = (0..n)
            .map(|i| y[i] * (e[i + 1].min(hi) - e[i].max(lo)).max(0.0))
            .sum();
        let area_bands: f64 =
            b.y.iter()
                .zip(b.edges.windows(2))
                .map(|(v, w)| v * (w[1] - w[0]))
                .sum();
        assert!(close(area_lines, area_bands), "{area_lines} {area_bands}");
        assert!(b.edges[0] <= 0.5 && b.edges[1] > 0.5, "{:?}", &b.edges[..3]);
    }

    #[test]
    fn a_flat_density_is_flat_on_every_band_the_lines_fill() {
        let f: Vec<f64> = (0..2049).map(|k| k as f64 * 2.0).collect();
        let e = crate::views::bin_edges(&f);
        let b = band_on(&e, &vec![0.25; f.len()], 6).unwrap();
        let last = *e.last().unwrap();
        for (v, w) in b.y.iter().zip(b.edges.windows(2)) {
            if w[1] <= last {
                assert!(close(*v, 0.25), "{v} on {w:?}");
            }
        }
        // the top band runs past the lines and holds their content over its whole width
        let (top, w) = (*b.y.last().unwrap(), &b.edges[b.edges.len() - 2..]);
        assert!(w[1] > last && top < 0.25, "{top} on {w:?}");
        assert!(close(top, 0.25 * (last - w[0]) / (w[1] - w[0])));
    }

    #[test]
    fn a_band_under_only_lines_that_are_not_numbers_is_not_a_number() {
        let f: Vec<f64> = (0..1025).map(|k| k as f64).collect();
        let e = crate::views::bin_edges(&f);
        let mut y = vec![1.0; f.len()];
        for v in y.iter_mut().take(200) {
            *v = f64::NAN;
        }
        let b = band_on(&e, &y, 6).unwrap();
        for (v, w) in b.y.iter().zip(b.edges.windows(2)) {
            if w[1] <= 199.5 {
                assert!(v.is_nan(), "{v} on {w:?}");
            } else if w[0] >= 199.5 && w[1] <= 1024.5 {
                assert!(close(*v, 1.0), "{v} on {w:?}");
            }
        }
        // the band across the edge of the numbers holds their part over its whole width
        let k = b
            .edges
            .windows(2)
            .position(|w| w[0] < 199.5 && w[1] > 199.5)
            .unwrap();
        let w = &b.edges[k..k + 2];
        assert!(
            close(b.y[k], (w[1] - 199.5) / (w[1] - w[0])),
            "{} on {w:?}",
            b.y[k]
        );
    }

    #[test]
    fn lines_with_no_range_above_zero_have_no_bands() {
        assert!(band(&[-1.0, 0.0], &[1.0], None).is_none());
        assert!(band(&[], &[], None).is_none());
        assert!(band(&[0.0, 1.0, 2.0], &[1.0], None).is_none());
    }

    /// The plot offers octave, third, sixth, twelfth and twenty-fourth octave bands, each
    /// with its own edges, and opens on the sixth; a law controlling on bands of its own
    /// adds its width among them and the plot opens on it.
    #[test]
    fn a_plot_offers_every_width_and_opens_on_the_law_s_own() {
        let f: Vec<f64> = (0..4097).map(|k| k as f64).collect();
        let e = crate::views::bin_edges(&f);
        let y = vec![1e-3; f.len()];
        let widths = |o: &Octaves| o.widths.iter().map(|(n, _)| *n).collect::<Vec<_>>();
        let plain = band(&e, &y, None).unwrap();
        assert_eq!(widths(&plain), [1, 3, 6, 12, 24]);
        assert_eq!(plain.default, 6);
        for (n, b) in &plain.widths {
            assert_eq!(b, &band_on(&e, &y, *n).unwrap(), "1/{n}");
        }
        // more bands to the octave, more bands
        let count: Vec<usize> = plain.widths.iter().map(|(_, b)| b.y.len()).collect();
        assert!(count.windows(2).all(|w| w[0] < w[1]), "{count:?}");
        let third = band(&e, &y, Some(3)).unwrap();
        assert_eq!((widths(&third), third.default), (vec![1, 3, 6, 12, 24], 3));
        let fourth = band(&e, &y, Some(4)).unwrap();
        assert_eq!(
            (widths(&fourth), fourth.default),
            (vec![1, 3, 4, 6, 12, 24], 4)
        );
        let beyond = band(&e, &y, Some(96)).unwrap();
        assert_eq!(
            (widths(&beyond), beyond.default),
            (vec![1, 3, 6, 12, 24], 6)
        );
    }
}
