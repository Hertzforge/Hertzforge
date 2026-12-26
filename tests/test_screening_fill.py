"""A straight line across a gap: when it is a finding, and what it did to the spectrum of the record
it is in, read against the frames that hold no gap."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.averaging import Averaging
from hertzforge.core.data import TimeHistory
from hertzforge.core.ranges import BAND_DIFFERS_DB
from hertzforge.core.screening import (
    FILL_SAMPLES,
    check_averages,
    check_fill,
    fill_gap,
    masked_psds,
)
from hertzforge.core.time_mask import TimeMask

RATE = 4096


def record(quiet=True, seconds=80, seed=3):
    """Broad motion from 200 Hz up, and nearly none under it where `quiet`."""
    x = np.random.default_rng(seed).standard_normal(seconds * RATE)
    if quiet:
        f = np.fft.rfftfreq(x.size, 1.0 / RATE)
        x = np.fft.irfft(np.fft.rfft(x) * np.where(f < 200.0, 1e-3, 1.0), x.size)
    return x / x.std()


def filled(x, runs):
    """(the history with a straight line across each run, its mask, the runs)."""
    ok = np.ones(x.size, dtype=bool)
    for first, stop in runs:
        ok[first:stop] = False
    done = fill_gap(np.where(ok, x, np.nan), ok, method='linear', longest=x.size)
    history = TimeHistory(np.arange(x.size) / RATE, done.values[None], response_dof=['1Z+'],
                          ordinate_dim='acceleration')
    return history, TimeMask.empty(x.size, RATE, 1), done.repair.runs


def found(x, runs, high=1000.0, **given):
    history, mask, held = filled(x, runs)
    return check_fill(history, mask, 0, held, Averaging(RATE, overlap=0.5), high=high,
                      name='Run 1', **given)


def every(size, length, apart, start=5000):
    return [(at, at + length) for at in range(start, size - apart, apart)]


def test_a_few_short_gaps_are_no_finding():
    x = record()
    assert found(x, every(x.size, FILL_SAMPLES, 60000)) is None
    assert found(x, []) is None


def test_a_longer_line_is_a_finding_with_what_it_did_to_this_record():
    x = record()
    runs = every(x.size, 64, 40000)
    said = found(x, runs)
    facts = said.details['facts']
    assert said.kind == 'gaps_filled' and said.severity == 'look' and not said.person_only
    assert facts['gaps'] == len(runs) == 8
    assert facts['longest_s'] == pytest.approx(64 / RATE)
    assert said.measured == pytest.approx(100.0 * 8 * 64 / x.size)
    assert '8 gaps' in said.effect and 'the longest 15.62 ms' in said.effect
    assert 'slow motion that the record did not have' in said.effect
    # the quiet bands read high, and by as much as the two spectra say
    assert facts['largest_db'] > 5.0 and facts['largest_at_hz'] < 200.0
    assert said.bands and max(high for _low, high in said.bands) < 260.0
    assert 'this project\'s own mark' in said.effect
    history, mask, held = filled(x, runs)
    used = Averaging(RATE, overlap=0.5).filled(x.size, RATE)
    with_it, without = (masked_psds(history, each, used).spectrum for each in (
        mask, mask.mark_runs(held, 'gap', 0)))
    low, high = max(said.bands, key=lambda each: each[1] - each[0])
    f = np.asarray(with_it.abscissa)
    inside = (f >= low) & (f < high)
    ratio = with_it.ordinate[0, inside].real.sum() / without.ordinate[0, inside].real.sum()
    assert 10.0 * np.log10(ratio) > BAND_DIFFERS_DB


def test_a_line_that_moves_no_band_says_so():
    x = record(quiet=False)
    said = found(x, [(100000, 100000 + 8)])
    assert not said.bands and 'largest_db' not in said.details['facts']
    assert 'none' in said.effect and '1 dB' in said.effect


def test_many_single_samples_are_a_finding_by_their_share():
    x = record(quiet=False)
    lost = np.sort(np.random.default_rng(1).choice(
        np.arange(10, x.size - 10, 3), round(0.012 * x.size), replace=False))
    said = found(x, [(int(k), int(k) + 1) for k in lost])
    assert said.measured == pytest.approx(1.2, rel=1e-3)
    assert 'too few whole frames remain to measure it' in said.effect
    assert 'compared_hz' not in said.details['facts'] and not said.bands
    fewer = [(int(k), int(k) + 1) for k in lost[::2]]
    assert found(x, fewer) is None


def test_a_shock_is_not_measured_against_frames_without_it():
    x = record()
    said = found(x, every(x.size, 64, 40000), frames=False)
    assert 'too few whole frames remain to measure it' in said.effect


def test_single_samples_lost_everywhere_name_the_line_that_is_for_them():
    x = record(quiet=False, seconds=40)
    x[1000::3000] = np.nan
    history = TimeHistory(np.arange(x.size) / RATE, x[None], response_dof=['1Z+'],
                          ordinate_dim='acceleration')
    used = Averaging(RATE, overlap=0.5).filled(x.size, RATE)
    (few,) = check_averages(history, averaging=used).findings
    short = len(x[1000::3000])
    assert few.details['facts']['short_gaps'] == short
    assert f'{short} of its gaps are of 4 samples or fewer' in few.effect
    assert 'straight line' in few.effect and '79 frames would be whole' in few.effect
    with pytest.raises(ValueError, match='no frame of 4,096 samples is whole in 1Z\\+.*'
                                         'gaps are of 4 samples or fewer.*straight line'):
        masked_psds(history, averaging=used)
    # and not where the gaps are longer
    x[1000:1010] = np.nan
    y = record(quiet=False, seconds=40)
    for at in range(1000, y.size, 3000):
        y[at:at + 9] = np.nan
    (few,) = check_averages(TimeHistory(
        history.abscissa, y[None], response_dof=['1Z+'], ordinate_dim='acceleration'),
        averaging=used).findings
    assert 'straight line' not in few.effect and 'short_gaps' not in few.details['facts']
