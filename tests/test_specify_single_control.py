"""One set of flights, taken from its records to a test level.

Every module on the way has tests of its own. This is the join: what one
hands on is what the next takes, a fault put in at the start is not in the
answer, and the one simulated record marks everything made from it.
"""
from __future__ import annotations

import math

import numpy as np
import pytest

from hertzforge.core import mission as m
from hertzforge.core import profile_shape as ps
from hertzforge.core.averaging import Averaging
from hertzforge.core.compliance import log_interpolate
from hertzforge.core.data import HARDWARE, SIM, TimeHistory
from hertzforge.core.field_limit import field_limit, gather
from hertzforge.core.screening import masked_psds, screen
from hertzforge.core.tones import (
    across_records,
    find_tones,
    lift_tones,
    match_tones,
)

RATE = 2048.0
SAMPLES = 128 * 2048
#: laid over the whole of a record: 511 half-overlapped frames
FRAMES = Averaging(1024, 0.5, 'hann').filled(SAMPLES, RATE)
BAND = (20.0, 900.0)
#: the plateau of the floor, (m/s^2)^2/Hz, from 100 Hz up; 3 dB an octave
#: below it
LEVEL = 0.01
KNEE = 100.0
TONE = 300.0
AMPLITUDE = 4.0
#: how far each flight's level, floor and tone alike, is from the mean, dB
OFFSETS = (-2.0, -1.0, 0.0, 1.0, 2.0)
#: samples lost in flight: (first, stop)
GAPS = {0: ((90000, 90700),), 1: ((40000, 40100), (200000, 203000)),
        3: ((150000, 150010),)}
SPIKED, SPIKE = 2, 120000
SIMULATED = 4
#: the exponent on the rms the level is traded at
EXPONENT = 4.0


def _floor(f):
    return LEVEL * np.minimum(np.asarray(f, float) / KNEE, 1.0)


def _flight(k):
    """Shaped random and a tone at one level, with that flight's faults."""
    noise = np.random.default_rng(70 + k).standard_normal(SAMPLES)
    f = np.fft.rfftfreq(SAMPLES, 1.0 / RATE)
    x = np.fft.irfft(np.fft.rfft(noise) * np.sqrt(_floor(f) * RATE / 2), SAMPLES)
    t = np.arange(SAMPLES) / RATE
    x += AMPLITUDE * np.sin(2 * np.pi * TONE * t + k)
    x *= 10 ** (OFFSETS[k] / 20)
    if k == SPIKED:
        x[SPIKE] = 25.0 * x.std()
    kept = np.ones(SAMPLES, bool)
    for a, b in GAPS.get(k, ()):
        kept[a:b] = False
    flight = TimeHistory(t[kept], x[kept][None], response_dof=['1Z+'],
                         ordinate_dim='acceleration')
    flight.source = SIM if k == SIMULATED else HARDWARE
    return flight


@pytest.fixture(scope='module')
def screened():
    return screen([_flight(k) for k in range(5)], averaging=FRAMES,
                  names=[f'flight {k + 1}' for k in range(5)])


@pytest.fixture(scope='module')
def spectra(screened):
    """Each flight's spectrum over the frames its mask leaves whole, the
    spike masked as a person would settle it."""
    out = []
    for k, (record, mask) in enumerate(zip(screened.records, screened.masks)):
        if k == SPIKED:
            mask = mask.mark_runs([(SPIKE - 1, SPIKE + 2)], 'spike')
        out.append(masked_psds(record, mask, FRAMES))
    return out


@pytest.fixture(scope='module')
def found(screened):
    """The tones of each flight, read in its longest stretch with no gap
    and no spike."""
    out = []
    for k, (record, mask) in enumerate(zip(screened.records, screened.masks)):
        if k == SPIKED:
            mask = mask.mark_runs([(SPIKE - 1, SPIKE + 2)], 'spike')
        first, stop = max(mask.segments(0), key=lambda s: s.stop - s.first)[:2]
        whole = TimeHistory(record.abscissa[first:stop],
                            record.ordinate[:, first:stop],
                            response_dof=['1Z+'], ordinate_dim='acceleration')
        whole.source = record.source
        out.append(find_tones(whole, low=BAND[0], high=BAND[1],
                              averaging=Averaging(1024, 0.5, 'hann').filled(
                                  stop - first, RATE)).confirmed())
    return out


@pytest.fixture(scope='module')
def floors(spectra, found):
    return [lift_tones(made.spectrum, tones.tones, averaging=FRAMES)
            for made, tones in zip(spectra, found)]


@pytest.fixture(scope='module')
def limit(floors):
    named = ps.STATISTIC_PRESETS['P95/50']
    return field_limit(gather([each.floor for each in floors], band=BAND),
                       coverage=named.coverage, confidence=named.confidence)


def test_the_screen_finds_the_gaps_and_the_spike_and_no_other_fault(screened):
    gaps = {k: tuple((r.first, r.stop) for r in mask.runs(0, 'gap'))
            for k, mask in enumerate(screened.masks)}
    assert gaps == {k: GAPS.get(k, ()) for k in range(5)}
    assert {(f.kind, f.record) for f in screened.findings} == {
        *(('gap', k) for k in GAPS), ('spike', SPIKED),
        # which is what the spike does to the record's kurtosis
        ('kurtosis', SPIKED)}
    spike, = (f for f in screened.findings if f.kind == 'spike')
    assert spike.person_only
    assert spike.times[0][0] == pytest.approx(SPIKE / RATE, abs=2 / RATE)


def test_the_tone_is_read_at_its_amplitude_in_every_flight(found):
    for tones, offset in zip(found, OFFSETS):
        tone, = tones.tones
        assert tone.kind == 'sine'
        assert tone.frequency == pytest.approx(TONE, abs=0.01)
        assert tone.amplitude == pytest.approx(
            AMPLITUDE * 10 ** (offset / 20), rel=0.02)
    assert [t.source for t in found] == [HARDWARE] * 4 + [SIM]


def test_floor_and_tone_are_what_was_put_in(spectra, floors):
    for made, lifted, offset in zip(spectra, floors, OFFSETS):
        assert made.quality[0].share_used > 0.95
        assert lifted.balanced
        f = lifted.floor.abscissa
        at = (f >= BAND[0]) & (f <= BAND[1])
        error = 10 * np.log10(lifted.floor.ordinate[0].real[at]
                              / _floor(f[at])) - offset
        # 500 frames scatter by 0.2 dB a line; the spike left in, or the
        # tone, would be decibels
        assert abs(error.mean()) < 0.05 and np.abs(error).max() < 1.2


def test_the_limit_is_over_the_mean_by_the_published_factor(limit, found):
    """The levels -2 to 2 dB have a standard deviation of 1.5811 dB, and
    the one-sided factor for five records at P95/50 is 1.779."""
    over = 1.779 * np.std(OFFSETS, ddof=1)
    f = limit.frequencies
    np.testing.assert_allclose(limit.levels_db - limit.mean_db,
                               1.779 * limit.scatter_db, rtol=1e-3)
    assert np.mean(limit.levels_db - 10 * np.log10(_floor(f))
                   ) == pytest.approx(over, abs=0.1)
    # and the tone, by the same statistic
    named = ps.STATISTIC_PRESETS['P95/50']
    tone, = match_tones(found, statistic=across_records(
        coverage=named.coverage, confidence=named.confidence))
    assert tone.present == 5
    assert 10 * np.log10(tone.mean_square / (AMPLITUDE ** 2 / 2)
                         ) == pytest.approx(over, abs=0.1)
    assert tone.simulated


def test_the_profile_traded_for_time_covers_every_flight(limit, floors):
    fit = ps.plateau(limit)
    assert fit.met
    profile = fit.specification()
    raised = m.with_margin(profile, 'nasa_protoflight')
    np.testing.assert_allclose(raised.ordinate.real / profile.ordinate.real,
                               10 ** 0.3)
    event = m.Event('flight', raised, 1200.0, steady_gaussian=True)
    done = m.compress_event(event, exponent=EXPONENT, convention='rms_exponent',
                            test_duration=300.0, q=10.0,
                            frequencies=np.geomspace(30.0, 800.0, 12))
    # four times shorter at an exponent of 4 on the rms: 4^(1/4) on the
    # rms, so 2 on the density
    assert done.compression.level_db == pytest.approx(10 * math.log10(2.0))
    np.testing.assert_allclose(done.asd.ordinate.real / raised.ordinate.real, 2.0)

    f = limit.frequencies
    for lifted in floors:
        level = np.interp(f, lifted.floor.abscissa,
                          lifted.floor.ordinate[0].real)
        # the profile itself is over every flight, before any margin
        assert np.all(log_interpolate(f, profile.abscissa,
                                      profile.ordinate[0].real) >= level)
        assert np.all(log_interpolate(f, done.asd.abscissa,
                                      done.asd.ordinate[0].real) >= 3.9 * level)


def test_one_simulated_flight_marks_all_that_is_made_from_the_set(
        limit, floors):
    assert [each.floor.source for each in floors] == [HARDWARE] * 4 + [SIM]
    assert limit.source == SIM
    profile = ps.plateau(limit).specification()
    raised = m.with_margin(profile, 3.0)
    done = m.compress_event(m.Event('flight', raised, 1200.0,
                                    steady_gaussian=True),
                            exponent=EXPONENT, convention='rms_exponent',
                            test_duration=300.0, q=10.0, frequencies=[100.0])
    assert {each.source for each in (profile, raised, done.asd)} == {SIM}
    measured = field_limit(gather([each.floor for each in floors[:4]],
                                  band=BAND))
    assert ps.plateau(measured).specification().source == HARDWARE
