//! The identified gain the seed divides by, resting on lines that were identified.
//!
//! A short burst can leave a line with almost no drive. What the response reads there is
//! leakage and noise, so `Hv = sqrt(Gyy/Gxx)` is a spike with no coherence: one line of a
//! shaped burst read 9.6 g/V at a coherence of 0.04 between lines of 1.3 to 1.7 g/V. As the
//! band's peak it set the gain floor over the true gain of the lowest bands, whose
//! components were then seeded low.
//!
//! Such a line takes the larger gain of the nearest coherent lines, never one over its own.
//! A resonance also loses coherence, to leakage, and a gain read under it would drive it
//! harder. It is told apart by its response: a line whose response stands over that of the
//! coherent lines beside it keeps the gain it read, and so does one that was driven.

/// A line at or over this coherence was identified.
const COHERENT: f64 = 0.8;
/// A line under this coherence says nothing of the gain.
const INCOHERENT: f64 = 0.5;
/// A line was left out of the drive when its drive power is under this share of that of the
/// coherent lines beside it.
const UNDRIVEN: f64 = 0.5;
/// How far away the coherent lines may be, in octaves.
const NEAR_OCT: f64 = 1.0 / 6.0;

/// `mag` with each in-band line that was neither driven nor identified read from the nearest
/// coherent lines of the band. `gxx` is the drive's power at each line, in any unit.
pub(super) fn gain_from_coherent_lines(
    freqs_hz: &[f64],
    mag: &[f64],
    coherence: &[f64],
    gxx: &[f64],
    band_hz: (f64, f64),
) -> Vec<f64> {
    let mut out = mag.to_vec();
    if [mag.len(), coherence.len(), gxx.len()] != [freqs_hz.len(); 3] {
        return out;
    }
    let good: Vec<usize> = (0..freqs_hz.len())
        .filter(|&k| {
            freqs_hz[k] > 0.0
                && freqs_hz[k] >= band_hz.0
                && freqs_hz[k] <= band_hz.1
                && coherence[k] >= COHERENT
        })
        .collect();
    let gyy = |k: usize| mag[k] * mag[k] * gxx[k];
    for k in 0..freqs_hz.len() {
        let f = freqs_hz[k];
        if f <= 0.0 || f < band_hz.0 || f > band_hz.1 || coherence[k] >= INCOHERENT {
            continue;
        }
        let at = good.partition_point(|&g| g < k);
        let beside: Vec<usize> = [at.checked_sub(1), Some(at)]
            .into_iter()
            .flatten()
            .filter_map(|i| good.get(i).copied())
            .filter(|&g| (freqs_hz[g] / f).log2().abs() <= NEAR_OCT)
            .collect();
        let undriven = beside.iter().all(|&g| gxx[k] < UNDRIVEN * gxx[g]);
        let resonant = beside.iter().all(|&g| gyy(k) > gyy(g));
        if beside.is_empty() || !undriven || resonant {
            continue;
        }
        let gain = beside.iter().map(|&g| mag[g]).fold(0.0, f64::max);
        out[k] = mag[k].min(gain);
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    const F: [f64; 6] = [975.0, 981.0, 987.0, 993.0, 999.0, 1005.0];

    fn read(mag: [f64; 6], coh: [f64; 6], gxx: [f64; 6]) -> Vec<f64> {
        gain_from_coherent_lines(&F, &mag, &coh, &gxx, (20.0, 1016.0))
    }

    #[test]
    fn a_line_with_no_drive_and_no_coherence_takes_the_larger_gain_beside_it() {
        let coh = [0.99, 0.99, 0.95, 0.04, 0.95, 0.99];
        let gxx = [1.0, 1.0, 1.0, 0.01, 1.0, 1.0];
        let out = read([1.0, 1.1, 1.3, 9.6, 1.4, 1.2], coh, gxx);
        assert_eq!(out, vec![1.0, 1.1, 1.3, 1.4, 1.4, 1.2]);
        // Never over what the line itself read.
        assert_eq!(read([1.0, 1.1, 1.3, 0.7, 1.4, 1.2], coh, gxx)[3], 0.7);
    }

    #[test]
    fn a_resonance_that_leaks_keeps_its_gain_so_it_is_not_driven_harder() {
        let coh = [0.99, 0.95, 0.9, 0.3, 0.9, 0.95];
        // Driven as its neighbors are.
        let mag = [1.0, 2.0, 5.0, 30.0, 5.0, 2.0];
        assert_eq!(read(mag, coh, [1.0; 6]), mag.to_vec());
        // Driven 10 dB less, and its response still stands over theirs.
        assert_eq!(read(mag, coh, [1.0, 1.0, 1.0, 0.1, 1.0, 1.0]), mag.to_vec());
    }

    #[test]
    fn a_line_with_no_coherent_line_near_it_keeps_what_it_read() {
        let mag = [1.0, 1.0, 1.0, 9.0, 1.0, 1.0];
        let gxx = [1.0, 1.0, 1.0, 0.01, 1.0, 1.0];
        assert_eq!(read(mag, [0.3; 6], gxx), mag.to_vec());
        // Nor is anything outside the band read or changed.
        let coh = [0.99, 0.99, 0.99, 0.04, 0.99, 0.99];
        assert_eq!(
            gain_from_coherent_lines(&F, &mag, &coh, &gxx, (20.0, 990.0)),
            mag.to_vec()
        );
    }
}
