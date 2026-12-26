"""The drift between two clocks: right within its stated error on pairs whose late copy is exact,
and said not to be determined where correcting by it would not help.

The signals are sums of tones, so a copy read on another clock is computed and not resampled. They
stop well short of half the sample rate, as a filtered record does. Above that a frame holds only
what its window lets through from the tones below, which is coherent between the two and moves with
the tones' own frequencies: a phase fit that counts those lines reads the delay low.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from hertzforge.core import screening
from hertzforge.core.data import TimeHistory
from hertzforge.core.screening import (
    DRIFT_UNKNOWN,
    SharedSignal,
    check_timing,
    estimate_skew,
)

DRIFTS = (0.0, 1e-6, 5e-6, 2e-5, 5e-5)


def tones(rate, seconds, drift=0.0, late=0.0, seed=20261224, count=1500, band=(20.0, None),
          gauge=None):
    """A sum of `count` tones over `band`, to an eighth of the rate unless it says, read `late`
    seconds late on a clock that loses `drift` seconds a second: exact to rounding. `gauge` gives
    the size and phase of a second gauge at each tone's frequency."""
    n = round(rate * seconds)
    r = np.random.default_rng(seed)
    f = r.uniform(band[0], band[1] or rate / 8.0, count)
    phase = r.uniform(0.0, 2.0 * np.pi, count)
    size = np.ones(count, complex) if gauge is None else gauge(f)
    turn = 2.0 * np.pi * f * (1.0 - drift) / rate
    block = 1024
    starts = np.arange(0, n, block)
    first = np.exp(1j * (np.outer(starts, turn) + phase - 2.0 * np.pi * f * late)) * size
    out = (first @ np.exp(1j * np.outer(turn, np.arange(block)))).real
    return out.ravel()[:n] / math.sqrt(count / 2.0)


def modes(f):
    """What another gauge has of the same motion: four resonances of either sign."""
    out = np.zeros(f.size, complex)
    for at, part in ((90.0, 1.0), (260.0, -0.8), (610.0, 0.7), (1100.0, -0.9)):
        out += part * f ** 2 / (at ** 2 - f ** 2 + 2j * 0.03 * at * f)
    return out


@pytest.mark.parametrize('rate, seconds', [
    (4096.0, 32.0), (4096.0, 60.0), (4096.0, 120.0), (16384.0, 32.0)])
def test_the_drift_of_an_exact_pair_is_right_within_its_own_error(rate, seconds):
    first = tones(rate, seconds)
    for drift in DRIFTS:
        read = estimate_skew(first, tones(rate, seconds, drift), rate)
        assert read.drift_unknown == ''
        assert abs(read.drift - drift) <= 3.0 * read.drift_error, (drift, read)
        # an error that covers by being wide is no answer
        assert read.drift_error < 2e-8 + 0.01 * drift
        # and the skew is the lateness over the record as a whole, read to a third of a sample:
        # frames of a pair that drifts do not agree on one delay
        assert read.seconds == pytest.approx(drift * seconds / 2.0 * (1.0 + drift / 2.0),
                                             abs=max(3.0 * read.error, 1e-10))


def test_the_stated_error_covers_the_drift_over_many_exact_pairs():
    """Three standard errors hold 99.7 % of a normal scatter; 95 % is asked of 80 pairs."""
    rate, over, r = 4096.0, [], np.random.default_rng(7)
    for seed in range(80):
        drift, late = r.uniform(-6e-5, 6e-5), r.uniform(-3e-3, 3e-3)
        band = (20.0, r.uniform(200.0, 1500.0))
        read = estimate_skew(tones(rate, 32.0, seed=seed, count=600, band=band),
                             tones(rate, 32.0, drift, late, seed, 600, band), rate)
        over.append(abs(read.drift - drift) / read.drift_error)
    held = np.mean(np.array(over) <= 3.0)
    assert held >= 0.95, (held, sorted(over)[-6:])


def test_noise_on_both_channels_is_covered_too():
    """Noise at a tenth of the power on each, over 40 pairs."""
    rate, over, r = 4096.0, [], np.random.default_rng(8)
    for seed in range(40):
        drift = r.uniform(-3e-5, 3e-5)
        a, b = (tones(rate, 32.0, d, seed=seed, count=600) + 0.3 * r.standard_normal(131072)
                for d in (0.0, drift))
        read = estimate_skew(a, b, rate)
        over.append(abs(read.drift - drift) / read.drift_error)
    assert np.mean(np.array(over) <= 3.0) >= 0.95, sorted(over)[-6:]


@pytest.mark.parametrize('drift', DRIFTS)
def test_two_gauges_of_one_structure_drift_as_their_clocks_do(drift):
    """Each line has a phase of its own between two gauges, and it does not change along the
    record: only what changes is drift."""
    a = tones(16384.0, 32.0)
    b = tones(16384.0, 32.0, drift, gauge=modes)
    a, b = (x / x.std() + 0.1 * np.random.default_rng(k).standard_normal(x.size)
            for k, x in enumerate((a, b)))
    read = estimate_skew(a, b, 16384.0)
    assert read.drift_unknown or abs(read.drift - drift) <= 3.0 * read.drift_error, read
    assert not read.drift_unknown


def test_a_drift_that_does_not_bring_the_two_together_is_not_given(monkeypatch):
    """The guard, with an estimate made wrong: what it gives is tried on the samples."""
    a, b = tones(4096.0, 32.0), tones(4096.0, 32.0, 1e-6)
    right = screening._drift_of

    def wrong(*given):
        drift, error, used = right(*given)
        return drift - 3.4e-5, error, used

    monkeypatch.setattr(screening, '_drift_of', wrong)
    read = estimate_skew(a, b, 4096.0)
    assert math.isnan(read.drift) and math.isnan(read.drift_error)
    assert read.drift_unknown == 'no_better'
    assert read.seconds == pytest.approx(1.6e-5, abs=0.02 / 4096.0)


def test_a_record_too_short_to_tell_a_drift_says_so():
    a = tones(4096.0, 4.0)
    read = estimate_skew(a, a, 4096.0)
    assert math.isnan(read.drift) and read.drift_unknown == 'too_short'
    assert set(DRIFT_UNKNOWN) >= {'no_better', 'too_short', 'not_steady', 'event'}


def _finding(monkeypatch, why):
    a, b = tones(4096.0, 32.0), tones(4096.0, 32.0, late=1e-3)
    history = TimeHistory(np.arange(a.size) / 4096.0, np.stack([a, b]),
                          response_dof=['1Z+', '2Z+'], ordinate_dim='acceleration')
    if why == 'no_better':
        right = screening._drift_of
        monkeypatch.setattr(screening, '_drift_of', lambda *given: (
            right(*given)[0] + 3e-5, *right(*given)[1:]))
    return check_timing([history], [SharedSignal((0, 0), (0, 1))])


def test_a_drift_that_was_rejected_is_a_finding_and_the_skew_is_applied_alone(monkeypatch):
    found = {each.kind: each for each in _finding(monkeypatch, 'no_better')}
    assert set(found) == {'skew', 'drift_not_determined'}
    said = found['drift_not_determined']
    assert said.default_action == 'keep' and 'drop_cross_terms' in said.actions
    assert said.details['facts']['why'] == 'no_better'
    assert 'in simulation' in said.effect and '0.001' in said.effect and '0.01' in said.effect
    assert 'skew alone' in said.effect
    assert found['skew'].default_action == 'align'
    assert found['skew'].details['drift'] is None


def test_a_drift_that_was_read_raises_nothing(monkeypatch):
    assert {each.kind for each in _finding(monkeypatch, '')} == {'skew'}


def lost_to(late, f):
    """What a drift that adds `late` seconds over a record leaves of the coherence at `f`."""
    return float(np.sinc(f * late) ** 2)


def test_the_coherence_a_drift_leaves_is_what_the_warning_states():
    """The formula of the finding, against the coherence of an exact pair over the whole record."""
    rate, seconds, drift = 4096.0, 32.0, 2e-5
    a, b = tones(rate, seconds, count=6000), tones(rate, seconds, drift, count=6000)
    held = screening._stretched(a, b, np.ones(a.size, bool), rate, 1024)
    lines = held.turn * rate / (2.0 * np.pi)
    alone = screening._together(held, 0.0)[1]
    for f in (100.0, 250.0, 450.0):
        near = abs(lines - f) < 40.0
        assert np.mean(alone[near]) == pytest.approx(lost_to(drift * seconds, f), abs=0.02)


def test_a_drift_over_the_limit_says_what_it_leaves_of_the_coherence():
    a, b = tones(4096.0, 32.0), tones(4096.0, 32.0, 5e-5)
    history = TimeHistory(np.arange(a.size) / 4096.0, np.stack([a, b]),
                          response_dof=['1Z+', '2Z+'], ordinate_dim='acceleration')
    found = {each.kind: each for each in check_timing(
        [history], [SharedSignal((0, 0), (0, 1))], top_frequency=500.0)}
    drift = found['drift']
    late = drift.measured / 1e3
    assert late == pytest.approx(5e-5 * 32.0, rel=1e-3)
    assert 'sin(' not in drift.effect and 'sin(' not in found['skew'].effect
    assert f'{lost_to(late, 500.0):.2f} of the coherence between the two at 500 Hz' in drift.effect


@pytest.mark.parametrize('late, who, against', [(1.5e-3, '2Z+', '1Z+'), (-1.5e-3, '1Z+', '2Z+')])
def test_a_skew_is_said_as_which_channel_is_late_and_by_how_much(late, who, against):
    a, b = tones(4096.0, 32.0), tones(4096.0, 32.0, late=late)
    history = TimeHistory(np.arange(a.size) / 4096.0, np.stack([a, b]),
                          response_dof=['1Z+', '2Z+'], ordinate_dim='acceleration')
    found = {each.kind: each for each in check_timing([history], [SharedSignal((0, 0), (0, 1))])}
    said = found['skew'].describe()
    at = said.index(f'{who} is late by 1.5 ms against {against}, give or take ')
    assert at < said.index('degrees')
    assert 'give or take less than 0.001 ms' in said and 'e-' not in said
