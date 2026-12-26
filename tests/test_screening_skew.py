"""The skew between two channels: right within three of its own stated errors under a drift, between
two gauges of one structure too, and not determined where the phase between them is no one delay.

Two gauges move together or against each other, mode by mode, so the phase between them steps by a
half turn from band to band. That step is of the structure. A slope fitted across it reads as a
delay, and where a small change of the samples moves which way a line wraps, as another one.
"""

from __future__ import annotations

import math

import numpy as np
import pytest
from test_screening_drift import DRIFTS, tones

from hertzforge.core.data import TimeHistory
from hertzforge.core.screening import (
    PHASE_LIMIT_DEG,
    SKEW_UNKNOWN,
    SharedSignal,
    check_timing,
    estimate_skew,
)

RATE = 4096.0


def lateness(late, drift, seconds):
    """How late the second channel is at the middle of what the two share, on its own clock."""
    return (late + drift * seconds / 2.0) * (1.0 + drift / 2.0)


def gauges(r, damping):
    """Two gauges of one structure: what each has of the same motion, by frequency."""
    count = r.integers(4, 9)
    at, lost = r.uniform(60.0, 1500.0, count), damping * r.uniform(0.5, 1.5, count)

    def one():
        parts = r.normal(size=count)
        return lambda f: sum(part * f ** 2 / (a ** 2 - f ** 2 + 2j * c * a * f)
                             for part, a, c in zip(parts, at, lost, strict=True))
    return one(), one()


def pair(seed, damping, drift, late, seconds=32.0):
    r = np.random.default_rng(seed)
    a, b = (tones(RATE, seconds, d, x, seed, 1500, (20.0, 1800.0), gauge)
            for d, x, gauge in zip((0.0, drift), (0.0, late), gauges(r, damping), strict=True))
    return tuple(x / x.std() + 0.1 * r.standard_normal(x.size) for x in (a, b))


@pytest.mark.parametrize('rate, pairs, seconds', [
    (4096.0, 20, 32.0), (4096.0, 20, 60.0), (4096.0, 20, 120.0), (16384.0, 8, 32.0)])
def test_the_stated_error_covers_the_skew_under_a_drift(rate, pairs, seconds):
    over, r = [], np.random.default_rng(11)
    for seed in range(pairs):
        drift, late = r.uniform(-6e-5, 6e-5), r.uniform(-3e-3, 3e-3)
        read = estimate_skew(tones(rate, seconds, seed=seed, count=600),
                             tones(rate, seconds, drift, late, seed, 600), rate)
        over.append(abs(read.seconds - lateness(late, drift, seconds)) / read.error)
        assert read.error < 0.01 / rate, 'an error that covers by being wide is no answer'
    assert np.mean(np.array(over) <= 3.0) >= 0.95, sorted(over)[-4:]


def test_two_gauges_give_one_skew_whatever_the_drift():
    """What the drift adds to the mean lateness is all that may change."""
    reads = [estimate_skew(*pair(5, 0.003, drift, 0.0), RATE) for drift in DRIFTS]
    for drift, read in zip(DRIFTS, reads, strict=True):
        assert read.skew_unknown == '', read
        assert abs(read.seconds - lateness(0.0, drift, 32.0)) <= 3.0 * read.error, (drift, read)
        assert read.error < 1e-5


def test_a_delay_added_between_two_gauges_is_read_or_said_not_to_be():
    over, r = [], np.random.default_rng(3)
    for seed in range(60):
        drift, late = r.uniform(-3e-5, 3e-5), r.uniform(-3e-3, 3e-3)
        read = estimate_skew(*pair(seed, (0.003, 0.01)[seed % 2], drift, late), RATE)
        if read.skew_unknown:
            assert math.isnan(read.seconds) and math.isnan(read.error)
            continue
        over.append(abs(read.seconds - lateness(late, drift, 32.0)) / read.error)
    assert len(over) >= 20
    assert np.mean(np.array(over) <= 3.0) >= 0.9, sorted(over)[-4:]


TIME = np.arange(int(32 * RATE)) / RATE


def one_tone(t):
    return np.sin(2 * np.pi * 50.0 * t)


def two_tones(t):
    return np.sin(2 * np.pi * 120.0 * t) + 0.6 * np.sin(2 * np.pi * 200.0 * t + 1.0)


def many_tones(t):
    r = np.random.default_rng(3)
    return sum(a * np.sin(2 * np.pi * 50.0 * k * t + p) for k, a, p in
               zip(range(1, 31), r.uniform(0.3, 1.0, 30), r.uniform(0.0, 6.28, 30), strict=True))


def a_block_again(t):
    """One second of random signal, over and over."""
    r = np.random.default_rng(8)
    return sum(np.sin(2 * np.pi * k * t + p) for k, p in
               zip(range(20, 1200), r.uniform(0.0, 2 * np.pi, 1180), strict=True))


REPEATING = [one_tone, two_tones, many_tones, a_block_again]


def repeating(signal, late, noise=0.05, drift=0.0):
    both = [signal(TIME), signal(TIME * (1.0 - drift) - late)]
    return np.array([x + noise * x.std() * np.random.default_rng(k).standard_normal(x.size)
                     for k, x in enumerate(both)])


@pytest.mark.parametrize('noise', [0.0, 1.0])
@pytest.mark.parametrize('late', [1e-3, 61e-3, -35e-3])
@pytest.mark.parametrize('signal', REPEATING)
def test_the_skew_of_a_signal_that_repeats_is_not_determined(signal, late, noise):
    """It is known to a whole number of periods, so any one number is as likely wrong."""
    read = estimate_skew(*repeating(signal, late, noise), RATE)
    assert read.skew_unknown == 'repeats', read
    assert math.isnan(read.seconds) and math.isnan(read.error) and math.isnan(read.phase(100.0))


@pytest.mark.parametrize('noise', [0.05, 1.0])
@pytest.mark.parametrize('drift', [2e-5, 6e-5])
@pytest.mark.parametrize('signal', REPEATING)
def test_a_signal_that_repeats_is_told_under_a_drift(signal, drift, noise):
    read = estimate_skew(*repeating(signal, 1e-3, noise, drift), RATE)
    assert read.skew_unknown == 'repeats', read


def test_a_tone_whose_pitch_wanders_is_told_to_repeat():
    """A cycle later it is all but the same, so it is no surer which cycle it was."""
    def wanders(t):
        return np.sin(2 * np.pi * 50.0 * t + 6.0 * np.sin(2 * np.pi * 0.13 * t))
    assert estimate_skew(*repeating(wanders, 1e-3), RATE).skew_unknown == 'repeats'


@pytest.mark.parametrize('late', [1e-3, 61e-3, -35e-3])
@pytest.mark.parametrize('signal', REPEATING[:3])
def test_a_shared_event_that_repeats_gives_no_skew(signal, late):
    read = estimate_skew(*repeating(signal, late, 0.01), RATE, event=(10.0, 11.0))
    assert read.skew_unknown == 'repeats' and math.isnan(read.seconds), read


@pytest.mark.parametrize('damping', [0.003, 0.05])
def test_a_ring_that_starts_in_the_event_gives_its_skew(damping):
    def ring(t):
        t = np.maximum(t - 10.2, 0.0)
        return np.exp(-2 * np.pi * 100.0 * damping * t) * np.sin(2 * np.pi * 100.0 * t)
    read = estimate_skew(ring(TIME), ring(TIME - 61e-3), RATE, event=(10.0, 11.0))
    assert read.skew_unknown == '' and read.seconds == pytest.approx(61e-3, abs=2e-5)


def test_a_narrow_band_still_gives_its_skew():
    """It is alike a cycle or two later, and then no more."""
    both = [tones(RATE, 32.0, late=x, band=(500.0, 800.0)) for x in (0.0, 1e-3)]
    read = estimate_skew(*both, RATE)
    assert read.skew_unknown == '' and read.seconds == pytest.approx(1e-3, abs=1e-6)


def test_a_tone_over_a_random_signal_still_gives_its_skew():
    """What does not repeat tells the delay, whatever the level of the tone beside it."""
    late = 61e-3
    both = [30.0 * one_tone(TIME - x) + tones(RATE, 32.0, late=x) for x in (0.0, late)]
    read = estimate_skew(*both, RATE)
    assert read.skew_unknown == '' and read.seconds == pytest.approx(late, abs=1e-6)


def test_no_line_past_the_signal_is_read_beside_a_strong_tone():
    """Far from a strong tone what the window leaks is under the rounding of a product of
    transforms, which once said nothing leaks there: a few lines near the top of the frame were
    read, and which of them changed with the last digit of the samples."""
    from scipy.signal import welch

    from hertzforge.core.screening import _clear_of_leakage

    x = 30.0 * one_tone(TIME) + tones(RATE, 32.0)       # a tone at 50 Hz over a signal to 512 Hz
    _f, power = welch(x, RATE, 'hann', 4096, scaling='spectrum')
    clear = _clear_of_leakage(power)
    assert clear[20:512].sum() > 400 and not clear[600:].any()


def test_a_signal_that_repeats_is_a_finding_that_says_so():
    held = TimeHistory(TIME, repeating(many_tones, 1e-3), response_dof=['1Z+', '2Z+'],
                       ordinate_dim='acceleration')
    found = {each.kind: each for each in check_timing([held], [SharedSignal((0, 0), (0, 1))])}
    assert 'skew' not in found
    said = found['skew_not_determined']
    assert said.details['facts']['why'] == 'repeats' and 'align' not in said.actions
    assert 'the signal the two share repeats itself' in said.effect


def damped(drift=0.0):
    a, b = pair(2, 0.08, drift, 0.0)
    return TimeHistory(np.arange(a.size) / RATE, np.stack([a, b]),
                       response_dof=['1Z+', '2Z+'], ordinate_dim='acceleration')


def test_gauges_whose_phase_is_no_one_delay_are_not_given_one():
    h = damped()
    read = estimate_skew(h.ordinate[0], h.ordinate[1], RATE)
    assert math.isnan(read.seconds) and math.isnan(read.error)
    assert read.skew_unknown in SKEW_UNKNOWN and math.isnan(read.phase(100.0))


def test_a_skew_not_determined_is_a_finding_that_offers_no_shift():
    found = {each.kind: each for each in check_timing([damped()], [SharedSignal((0, 0), (0, 1))])}
    assert 'skew' not in found
    said = found['skew_not_determined']
    assert said.severity == 'look' and said.default_action == 'keep'
    assert 'drop_cross_terms' in said.actions and 'align' not in said.actions
    assert said.details['facts']['why'] in SKEW_UNKNOWN
    assert SKEW_UNKNOWN[said.details['facts']['why']] in said.effect


def test_a_drift_is_said_though_the_skew_is_not_determined():
    found = {each.kind: each for each in check_timing(
        [damped(5e-5)], [SharedSignal((0, 0), (0, 1))], top_frequency=500.0)}
    assert set(found) == {'skew_not_determined', 'drift'}
    assert found['drift'].default_action == 'drop_cross_terms'
    assert found['drift'].measured == pytest.approx(1e3 * 5e-5 * 32.0, rel=0.01)
    assert 'of the coherence between the two' in found['drift'].effect


def test_a_clock_that_jumps_is_not_given_to_a_part_of_a_sample():
    """Separate stretches must agree: the first half and the second are 4 samples apart."""
    a = tones(RATE, 32.0)
    b = np.concatenate([a[:a.size // 2], tones(RATE, 32.0, late=4 / RATE)[a.size // 2:]])
    read = estimate_skew(a, b, RATE)
    assert read.skew_unknown or read.error * RATE > 0.4, read


def test_the_limit_is_the_one_the_finding_has():
    assert f'{PHASE_LIMIT_DEG:g} degrees' in SKEW_UNKNOWN['too_uncertain']
