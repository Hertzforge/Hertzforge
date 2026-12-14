//! The control band and the reference agree on the band's end lines.
//!
//! The band used to round the profile's ends to the NEAREST line while the
//! reference was exact, so an end line could land outside the profile with a
//! zero reference: undriven, uncontrolled, and with zero alarm and abort
//! bands. On a real NI station at 8533.33 Hz over 2048 points (4.1667 Hz
//! lines) the top line was 2000.0000000000002 Hz on a 2000 Hz profile; at
//! 3.125 Hz lines the first line was 18.75 Hz on a 20 Hz profile. Every band
//! line now lies within the profile, and an end line a rounding hair off a
//! breakpoint is that breakpoint.

use hertzforge_breakpoints::{BreakpointRow, BreakpointTable, Envelope};
use hertzforge_random::LoopConfig;

fn profile(lo: f64, hi: f64) -> BreakpointTable {
    let mut bt = BreakpointTable::new("flat");
    bt.push(BreakpointRow::psd(lo, 0.01));
    bt.push(BreakpointRow::psd(hi, 0.01));
    bt
}

/// The loop for `fs`/`nfft` with the band at the profile's ends (as the
/// controller's configuration sets it).
fn loop_for(fs: f64, nfft: usize, lo: f64, hi: f64) -> LoopConfig {
    let mut l = LoopConfig::demo_default();
    l.fs_hz = fs;
    l.nfft = nfft;
    l.band_lo_hz = lo.max(l.df());
    l.band_hi_hz = hi;
    l
}

/// The reference on every band line, as the controller and the live view
/// build it.
fn band_reference(l: &LoopConfig, t: &BreakpointTable) -> Vec<(f64, f64, f64)> {
    let (lo, hi) = l.band_bins();
    let df = l.df();
    let f_max = df * (l.nbins() as f64 - 1.0);
    let env = Envelope::from_table_on_grid(t, df, f_max, (3.0, 3.0), (6.0, 6.0)).unwrap();
    (lo..hi)
        .map(|k| (k as f64 * df, env.reference.psd[k], env.abort_hi[k]))
        .collect()
}

#[test]
fn no_band_line_has_a_zero_reference_on_4_1667_hz_lines() {
    let l = loop_for(25_600.0 / 3.0, 2048, 20.0, 2000.0);
    assert!((l.df() - 25.0 / 6.0).abs() < 1e-12);
    let t = profile(20.0, 2000.0);
    let lines = band_reference(&l, &t);
    let (f_top, r_top, _) = *lines.last().unwrap();
    assert!(
        f_top > 2000.0 - l.df() / 2.0,
        "the top line is the 2000 Hz line: {f_top}"
    );
    for (f, r, abort) in &lines {
        assert!(*r > 0.0, "the band line at {f} Hz has a zero reference");
        assert!(
            abort.is_finite(),
            "the band line at {f} Hz has no abort band"
        );
    }
    assert!((r_top - 0.01).abs() < 1e-12, "{r_top}");
}

#[test]
fn no_band_line_lies_below_a_20_hz_start_on_3_125_hz_lines() {
    let l = loop_for(6_400.0, 2048, 20.0, 2000.0);
    assert_eq!(l.df(), 3.125);
    let t = profile(20.0, 2000.0);
    let lines = band_reference(&l, &t);
    let (f_first, _, _) = lines[0];
    assert!(f_first >= 20.0, "the first band line is {f_first} Hz");
    assert!(
        f_first < 20.0 + l.df(),
        "and it is the first line in the profile"
    );
    for (f, r, _) in &lines {
        assert!(*r > 0.0, "the band line at {f} Hz has a zero reference");
    }
}

#[test]
fn a_grid_that_lands_exactly_keeps_its_band() {
    // 2.5 Hz lines: 20 Hz is line 8 and 2000 Hz line 800.
    let l = loop_for(5_120.0, 2048, 20.0, 2000.0);
    assert_eq!(l.band_bins(), (8, 801));
    // 1.25 Hz lines.
    let l = loop_for(5_120.0, 4096, 20.0, 2000.0);
    assert_eq!(l.band_bins(), (16, 1601));
}
