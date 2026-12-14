"""Fractional-octave bands' edges and readings, pinned by value where a
mutation pass found them unguarded (2026-10-11).

`tools/mutate.py` over octave.py caught 48 of 65 against its tests;
what survived was reading a fraction back off band centers, the
default fraction, and the refusals and empty bands at the ends.
"""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import octave


@pytest.mark.parametrize('fraction', [1, 3, 6, 24])
def test_a_fraction_is_read_back_off_its_band_centers(fraction):
    centers, _widths, _edges = octave.bands(10.0, 1000.0, fraction)
    assert octave.per_octave_of(centers) == fraction
    # a dead first line, at zero or not a number, is passed over
    assert octave.per_octave_of(np.concatenate([[0.0, np.nan], centers])) == fraction


def test_the_default_is_a_sixth_of_an_octave():
    centers, _widths, _edges = octave.bands(10.0, 1000.0)
    assert octave.per_octave_of(centers) == 6


def test_the_ends_are_refused_by_name():
    with pytest.raises(ValueError, match='at least two bands'):
        octave.per_octave_of([10.0, 0.0])
    assert octave.per_octave_of([1000.0, 1000.0 * 10 ** 0.1]) == 3, 'two are enough'
    with pytest.raises(ValueError, match='band range 0.0 to 10.0 is not a range'):
        octave.edges(0.0, 10.0)
    with pytest.raises(ValueError, match='band range 10.0 to 10.0 is not a range'):
        octave.edges(10.0, 10.0)
    with pytest.raises(ValueError, match='at least two lines'):
        octave.resample([10.0], [[1.0]], [8.0, 12.0])


def test_a_band_with_no_line_under_it_says_nothing():
    """Lines at 10 and 11 Hz stand for 9.5 to 11.5: a band from 11.5 up
    holds none of it — not a zero, which would be a reading."""
    got = octave.resample([10.0, 11.0], [[2.0, 2.0]], np.array([9.5, 11.5, 13.0]))
    assert got[0, 0] == pytest.approx(2.0)
    assert np.isnan(got[0, 1])


def test_resample_takes_plain_lists_of_bounds_and_bins():
    lines = np.arange(0.0, 101.0)
    _centers, _widths, bounds = octave.bands(10.0, 100.0, 3)
    as_array = octave.resample(lines, np.ones(lines.size), bounds)
    left, right = octave.bin_bounds(lines)
    as_lists = octave.resample(lines, np.ones(lines.size), bounds.tolist(),
                               source=(left.tolist(), right.tolist()))
    np.testing.assert_array_equal(as_lists, as_array)


def test_a_band_holding_only_lines_that_are_not_a_number_is_nan():
    """No data under a band, NaN lines being none, says NaN rather than
    zero; the band beside it, only partly read, holds what it has."""
    lines = np.arange(0.0, 101.0)
    values = np.ones(lines.size)
    values[40:60] = np.nan
    centers, _widths, bounds = octave.bands(10.0, 100.0, 3)
    banded = octave.resample(lines, values, bounds)[0]
    at = {round(float(c)): float(v) for c, v in zip(centers, banded, strict=True)}
    assert np.isnan(at[50])
    assert 0.0 < at[40] < 1.0 and at[63] < 1.0
    assert at[20] == pytest.approx(1.0)


@pytest.mark.parametrize('call', [lambda: octave.edges(10.0, 100.0, 0),
                                  lambda: octave.bands(10.0, 100.0, 0)])
def test_no_bands_to_an_octave_is_refused(call):
    with pytest.raises(ValueError, match='there is at least one band to an octave'):
        call()
