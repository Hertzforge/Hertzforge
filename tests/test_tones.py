"""Tones found in a record, told apart, read and lifted off the floor.

Every record here is synthetic with its answer known: Gaussian noise of a
stated density, sines of stated amplitude and frequency, and narrow bands of
random of stated mean square. The tolerances on an amplitude come from what
the floor under it makes uncertain: a sine of amplitude A in a floor of
density N, read over T seconds, scatters by sqrt(N/T), 0.3 % of the unit
sines here over 120 s, so 2 % is seven of those.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest
from scipy import signal

from hertzforge.core import tones
from hertzforge.core.averaging import Averaging
from hertzforge.core.data import SIM, Specification, TimeHistory
from hertzforge.core.field_limit import field_limit, gather
from hertzforge.core.mixed_mode import MixedSpecification
from hertzforge.core.profile_shape import plateau
from hertzforge.core.sine import LOG, SineSweepSpecification
from hertzforge.core.tone_readout import leakage
from hertzforge.core.tones import (
    ORDER_LINES,
    across_records,
    broadband_floor,
    find_candidates,
    find_tones,
    harmonic_families,
    lift_tones,
    match_tones,
    read_evidence,
    smallest_sine,
    tone_floor_specification,
    tone_specification,
    track_tone,
)

FS = 2048.0
SECONDS = 120.0
N = int(SECONDS * FS)
T = np.arange(N) / FS
FLOOR = 1e-3


def _noise(seed, density=FLOOR, n=N, shape=None):
    x = np.random.default_rng(seed).standard_normal(n) * np.sqrt(density * FS / 2)
    if shape is None:
        return x
    f = np.fft.rfftfreq(n, 1.0 / FS)
    return np.fft.irfft(np.fft.rfft(x) * np.sqrt(shape(f)), n)


def _band(seed, mean_square, low, high, n=N):
    """Gaussian random, flat between two frequencies, of a mean square."""
    x = np.fft.rfft(np.random.default_rng(seed).standard_normal(n))
    f = np.fft.rfftfreq(n, 1.0 / FS)
    x[(f < low) | (f > high)] = 0.0
    y = np.fft.irfft(x, n)
    return y * np.sqrt(mean_square / np.mean(y ** 2))


def _sine(frequency, amplitude, phase=0.4):
    return amplitude * np.sin(2.0 * np.pi * frequency * T + phase)


def _record(x, start=0.0):
    return TimeHistory(start + np.arange(len(x)) / FS, x[None],
                       response_dof=['1Z+'], ordinate_dim=['acceleration'])


def _averaging(length=2048, n=N, window='hann'):
    return Averaging(length, 0.5, window).filled(n, FS)


def _find(x, length=2048, window='hann', **options):
    return find_tones(_record(x), averaging=_averaging(length, len(x), window),
                      **options)


# ---- found, classed and read ------------------------------------------------

@pytest.fixture(scope='module')
def mixture():
    return (_noise(1) + _sine(100.3, 1.0) + _sine(200.6, 0.3)
            + _sine(451.7, 0.2) + _band(2, 0.5, 600.0, 612.0))


@pytest.mark.parametrize('length', [1024, 2048, 4096, 8192])
def test_the_mixture_reads_the_same_at_every_resolution(mixture, length):
    """An eightfold change of resolution moves the spike by 9 dB and the
    amplitude by nothing past the floor's own scatter."""
    found = _find(mixture, length)
    assert [t.suggestion for t in found.tones] == ['sine'] * 3 + ['narrowband']
    assert all(t.evidence.agree for t in found.tones)
    one, two, three, band = found.tones
    assert one.frequency == pytest.approx(100.3, abs=0.02)
    assert one.amplitude == pytest.approx(1.0, rel=0.02)
    # sqrt(N/T) is 0.003: 1 % of the 0.3 tone, 1.5 % of the 0.2 one
    assert two.amplitude == pytest.approx(0.3, abs=0.012)
    assert three.amplitude == pytest.approx(0.2, abs=0.012)
    assert band.band_mean_square == pytest.approx(0.5, rel=0.03)
    # an edge is read between lines, so to half of one
    assert band.width == pytest.approx(12.0, abs=max(0.6, FS / length / 2))
    assert band.level == pytest.approx(0.5 / 12.0, rel=0.07)
    # nobody confirmed anything
    assert all(t.kind is None for t in found.tones)


def test_the_spike_moves_where_the_amplitude_does_not(mixture):
    coarse, fine = _find(mixture, 1024).tones[0], _find(mixture, 8192).tones[0]
    assert fine.candidate.rise_db - coarse.candidate.rise_db > 7.0
    assert fine.amplitude == pytest.approx(coarse.amplitude, rel=0.01)


def test_the_evidence_carries_each_test_s_own_number(mixture):
    found = _find(mixture)
    sine, band = found.tones[0].evidence, found.tones[-1].evidence
    assert sine.width.value == pytest.approx(1.0, abs=0.1)
    assert sine.kurtosis.value == pytest.approx(1.5, abs=0.1)
    assert sine.spread.value < 0.05
    assert band.width.value > 4.0
    assert band.kurtosis.value == pytest.approx(3.0, abs=0.2)
    # 12 Hz over 1 s blocks: half of 1/sqrt(12), 0.14
    assert band.spread.value == pytest.approx(0.144, abs=0.03)
    edges, density = sine.histogram
    centers = 0.5 * (edges[1:] + edges[:-1])
    horns = centers[np.argsort(density)[-2:]]
    assert np.sort(np.abs(horns)) == pytest.approx([1.4, 1.4], abs=0.15)
    edges, density = band.histogram
    assert abs(centers[np.argmax(density)]) < 0.6
    for word in ('width', 'kurtosis', 'spread'):
        assert word in sine.describe()


@pytest.mark.parametrize('width', [1.0, 2.0, 4.0, 20.0])
def test_a_band_down_to_one_line_wide_is_no_sine(width):
    """At one line wide the width says 'sine' and the other two do not: the
    suggestion is theirs and the disagreement is flagged."""
    for seed in range(5):
        found = _find(_noise(seed) + _band(50 + seed, 0.5, 300.0 - width / 2,
                                           300.0 + width / 2))
        assert [t.suggestion for t in found.tones] == ['narrowband']
        if width == 1.0:
            assert not found.tones[0].evidence.agree


def test_a_sine_low_in_the_floor_is_still_a_sine():
    """Its kurtosis is 2.3, not 1.5, because two fifths of what is passed is
    floor; the test expects that."""
    for seed in range(5):
        found = _find(_noise(seed) + _sine(300.0 + 0.1 * seed, 0.15))
        assert [t.suggestion for t in found.tones] == ['sine']
        assert found.tones[0].evidence.kurtosis.value > 1.8


@pytest.mark.parametrize('window', ['boxcar', 'hann', 'flattop', 'kaiser'])
def test_a_strong_sine_is_one_tone_under_any_window(window):
    """A tone some 55 dB over the floor leaks over many lines under a
    rectangle: that is one tone and not a crowd."""
    found = _find(_noise(3, 1e-4) + _sine(100.3, 10.0), window=window)
    assert len(found.tones) == 1
    assert found.tones[0].suggestion == 'sine'
    assert found.tones[0].amplitude == pytest.approx(10.0, rel=0.01)


def test_side_lobes_are_not_tones():
    """Hamming's first side lobes, 43 dB down, stand 40 dB over this floor."""
    found = _find(_noise(3, 1e-9) + _sine(100.5, 10.0), window='hamming')
    assert [t.frequency for t in found.tones] == pytest.approx([100.5], abs=0.05)


def test_a_sine_with_no_floor_at_all_is_read():
    found = _find(_sine(100.3, 1.0))
    assert len(found.tones) == 1
    assert found.tones[0].amplitude == pytest.approx(1.0, rel=1e-3)


@pytest.mark.parametrize('frequency', [4.0, 1015.0])
def test_a_tone_near_the_end_of_the_spectrum_is_found(frequency):
    found = _find(_noise(4) + _sine(frequency, 1.0))
    assert [t.suggestion for t in found.tones] == ['sine']
    assert found.tones[0].amplitude == pytest.approx(1.0, rel=0.02)


def test_a_record_that_starts_late_reads_the_same():
    x = _noise(5) + _sine(100.3, 1.0)
    first = _find(x).tones[0]
    late = find_tones(_record(x, 100.0), averaging=_averaging()).tones[0]
    assert late.amplitude == pytest.approx(first.amplitude, rel=1e-6)


# ---- nothing there ------------------------------------------------------------

@pytest.mark.parametrize('shape', [
    None,
    lambda f: 1.0 / (1.0 + (f / 60.0) ** 4) + 1e-4,
    lambda f: np.minimum(f, 100.0) / 100.0 / (1.0 + (f / 500.0) ** 2),
], ids=['white', 'low-pass', 'rise and fall'])
@pytest.mark.parametrize('length, seconds', [(2048, 60), (2048, 8), (4096, 2)])
def test_a_clean_record_holds_nothing(shape, length, seconds):
    """Down to a single frame, whose lines alone reach 10 dB over their
    median: 60 records at one false candidate in a thousand give 2 or fewer
    but once in thirty thousand."""
    n = int(seconds * FS)
    hits = sum(bool(_find(_noise(s, n=n, shape=shape), length).tones)
               for s in range(60))
    assert hits <= 2


def test_the_floor_follows_a_slope_and_passes_over_a_tone():
    def shape(f):
        return 1.0 / (1.0 + (f / 60.0) ** 2)
    found = _find(_noise(6, shape=shape) + _sine(150.0, 1.0))
    f = found.psd.abscissa
    inside = (f > 5.0) & (f < 1000.0)
    off = 10.0 * np.log10(found.floor[inside] / (FLOOR * shape(f[inside])))
    # the median of 64 lines of 210 degrees of freedom scatters by 0.1 dB
    assert np.max(np.abs(off)) < 0.8


def test_the_smallest_sine_is_the_one_that_is_found():
    psd = _find(_noise(7)).psd
    limit = smallest_sine(psd, averaging=_averaging())[300]
    # (ratio - 1) N Bw df over a Hann line's worst share: 0.72/1.5 = 0.48
    assert limit == pytest.approx(np.sqrt(2 * (10 ** 0.6 - 1) * 1e-3 / 0.48),
                                  rel=0.05)
    found = [len(_find(_noise(s) + _sine(300.5, size * limit)).tones)
             for size in (0.6, 1.3) for s in range(8)]
    assert sum(found[:8]) == 0 and sum(found[8:]) == 8


# ---- two sines in one spike -------------------------------------------------------

def test_two_tones_nearer_than_the_lines_are_said_to_be_two():
    found = _find(_noise(8) + _sine(100.0, 1.0) + _sine(100.3, 0.6))
    (tone,) = found.tones
    assert tone.suggestion == 'unresolved' and not tone.evidence.agree
    assert any('several sines' in note for note in tone.evidence.notes)
    with pytest.raises(ValueError, match='unresolved'):
        tone.confirm()
    parts = tone.parts()
    assert [p.frequency for p in parts] == pytest.approx([100.0, 100.3], abs=0.01)
    assert [p.amplitude for p in parts] == pytest.approx([1.0, 0.6], abs=0.02)
    assert [p.confirm().kind for p in parts] == ['sine', 'sine']


def test_two_tones_nearer_than_the_record_resolves_are_not_called_a_sine():
    """0.02 Hz apart over 120 s is 2.4 cycles of beat: nothing can part them,
    and the tests disagree."""
    (tone,) = _find(_noise(9) + _sine(100.0, 1.0) + _sine(100.02, 1.0)).tones
    assert tone.suggestion != 'sine' and not tone.evidence.agree


def test_two_tones_the_lines_do_resolve_are_two():
    found = _find(_noise(10) + _sine(100.0, 1.0) + _sine(106.0, 0.5))
    assert [t.amplitude for t in found.tones] == pytest.approx([1.0, 0.5],
                                                               rel=0.02)


# ---- a tone that moves ----------------------------------------------------------------

@pytest.fixture(scope='module')
def drifting():
    path = 150.0 + 5.0 * np.sin(2.0 * np.pi * T / SECONDS)
    return path, _noise(11) + np.sin(2.0 * np.pi * np.cumsum(path) / FS)


def test_a_drifting_sine_is_a_sine_that_moves(drifting):
    _path, x = drifting
    (tone,) = _find(x).tones
    assert tone.suggestion == 'sine' and not tone.evidence.agree
    assert tone.evidence.width.says == 'narrowband'
    assert any('moves' in note for note in tone.evidence.notes)
    # summed over all it covered, not the one line it was tallest in
    assert tone.amplitude == pytest.approx(1.0, rel=0.02)


@pytest.mark.parametrize('how', ['band', 'seed', 'tachometer'])
def test_the_range_of_a_drifting_sine_is_found(drifting, how):
    path, x = drifting
    given = {'band': {'low': 120.0, 'high': 180.0},
             'seed': {'low': 120.0, 'high': 180.0, 'frequency': 150.0},
             'tachometer': {'frequency': path}}[how]
    track = track_tone(_record(x), frame_length=2048, **given)
    assert track.frequency_range == pytest.approx((145.0, 155.0), abs=0.1)
    # one-second readings scatter by sqrt(N/T) = 0.032; four of those
    assert track.amplitude_range == pytest.approx((1.0, 1.0), abs=0.13)
    assert track.lost == 0.0
    truth = np.interp(track.seconds, T, path)
    assert np.max(np.abs(track.frequency - truth)) < 0.15


def test_the_share_of_a_record_without_the_tone_is_said():
    """The tone is there for the first 90 of 120 s."""
    history = _record(_noise(8) + _sine(300.0, 1.0) * (T < 90.0))
    track = track_tone(history, low=290.0, high=310.0, frame_length=2048)
    assert track.lost == pytest.approx(0.25, abs=0.02)
    whole = track_tone(_record(_noise(8) + _sine(300.0, 1.0)), low=290.0,
                       high=310.0, frame_length=2048)
    assert whole.lost == 0.0


def test_a_seed_stays_with_its_own_tone():
    x = _noise(12) + _sine(100.0, 0.5) + _sine(140.0, 2.0)
    track = track_tone(_record(x), low=80.0, high=160.0, frequency=100.0,
                       frame_length=2048)
    assert track.frequency_range == pytest.approx((100.0, 100.0), abs=0.2)


def test_no_tone_is_not_followed():
    with pytest.raises(ValueError, match='no tone stands over the floor'):
        track_tone(_record(_noise(13)), low=100.0, high=130.0, frame_length=2048)
    with pytest.raises(ValueError, match='band the tone stays in'):
        track_tone(_record(_noise(13)), frame_length=2048)


# ---- families --------------------------------------------------------------------------

def test_a_family_is_grouped_by_its_fundamental():
    families = harmonic_families([17.0, 68.02, 101.0, 136.0, 333.3], 0.25)
    assert len(families) == 1
    assert families[0].fundamental == pytest.approx(17.0, abs=0.02)
    assert families[0].members == ((0, 1), (1, 4), (3, 8))


def test_a_missing_fundamental_needs_three_members():
    (family,) = harmonic_families([40.0, 60.0, 80.0], 0.25)
    assert family.orders == (2, 3, 4)
    assert family.fundamental == pytest.approx(20.0)
    assert harmonic_families([40.0, 60.0], 0.25) == []
    # and the even orders of half a fundamental are not a family's name
    (family,) = harmonic_families([40.0, 80.0, 120.0], 0.25)
    assert family.orders == (1, 2, 3)


def test_unrelated_frequencies_make_few_families():
    """Six frequencies at random, four thousand lines apart over the range:
    a pair falls on a multiple by accident in a small share of draws."""
    rng = np.random.default_rng(0)
    hits = sum(bool(harmonic_families(np.sort(rng.uniform(100.0, 2000.0, 6)),
                                      ORDER_LINES * 0.5)) for _ in range(300))
    assert hits < 45


def test_width_grows_with_order_for_bands_and_not_for_sines():
    sines = _noise(14, 1e-4) + sum(_sine(60.0 * k, 1.0 / k) for k in (1, 2, 4))
    found = _find(sines)
    assert found.families[0].orders == (1, 2, 4)
    assert [t.order for t in found.tones] == [1, 2, 4]
    assert found.families[0].width_growth == pytest.approx(0.0, abs=0.15)
    bands = _noise(15, 1e-4) + sum(
        _band(60 + k, 0.5, 98.0 * k, 102.0 * k) for k in (1, 2, 4))
    (family,) = _find(bands).families
    assert family.orders == (1, 2, 4)
    assert family.width_growth == pytest.approx(1.0, abs=0.15)


# ---- off the floor -----------------------------------------------------------------------

def test_floor_and_tones_add_up_to_the_record(mixture):
    found = _find(mixture)
    lifted = found.lift(tolerance=0.01)
    assert lifted.balanced
    assert lifted.total == pytest.approx(np.mean(mixture ** 2), rel=0.01)
    # a floor of known density, flat across the lines the tones stood on
    assert lifted.floor.ordinate[0][lifted.removed] == pytest.approx(
        FLOOR, rel=0.1)
    kept = ~lifted.removed
    assert np.array_equal(lifted.floor.ordinate[0][kept],
                          found.psd.ordinate[0][kept])
    assert lifted.floor.ordinate_dim == found.psd.ordinate_dim
    # and nothing is left to find in it
    assert find_candidates(lifted.floor, averaging=found.averaging) == []


def test_a_simulated_tone_makes_the_floor_it_left_simulated(mixture):
    found = _find(mixture).confirmed()
    plain = lift_tones(found.psd, found.tones, averaging=found.averaging)
    assert plain.floor.source is None
    marked = [replace(found.tones[0], source=SIM), *found.tones[1:]]
    assert lift_tones(found.psd, marked, averaging=found.averaging
                      ).floor.source == SIM


@pytest.mark.parametrize('frequency', [4.0, 1021.0])
def test_a_tone_at_the_end_of_the_spectrum_is_lifted_to_the_floor(frequency):
    """No line is left on its outer side, so the floor there is the level."""
    lifted = _find(_noise(5) + _sine(frequency, 1.0)).lift()
    end = 1 if frequency < 500 else -2
    assert lifted.removed[end]
    floor = lifted.floor.ordinate[0].real[lifted.removed][1:-1]
    # half the density is at 0 Hz and at half the sample rate
    assert np.max(np.abs(10.0 * np.log10(floor / FLOOR))) < 1.0
    assert lifted.balanced


def test_a_tone_left_out_of_the_lift_unbalances_nothing_and_stays(mixture):
    found = _find(mixture)
    lifted = lift_tones(found.psd, found.tones[1:], averaging=found.averaging)
    top = found.tones[0].candidate.top
    assert lifted.floor.ordinate[0][top] == found.psd.ordinate[0][top]
    assert abs(lifted.error) < 0.01


def test_tones_found_on_other_lines_are_refused(mixture):
    with pytest.raises(ValueError, match='other lines'):
        lift_tones(_find(mixture, 1024).psd, _find(mixture, 4096).tones,
                   averaging=_averaging(1024))


# ---- several records -----------------------------------------------------------------------

@pytest.fixture(scope='module')
def flights():
    """Three flights at three rotor speeds, one with a tone of its own."""
    made = []
    for i, (speed, size) in enumerate(((20.0, 1.0), (21.0, 2.0), (20.5, 1.5))):
        x = _noise(20 + i) + sum(_sine(speed * k, size / np.sqrt(k))
                                 for k in (1, 4, 8))
        if i == 1:
            x = x + _sine(333.0, 0.5)
        made.append(_find(x).confirmed())
    return made


def test_tones_are_matched_by_order_across_speeds(flights):
    """The eighth order moves 8 Hz between flights, the first 1 Hz."""
    matched = match_tones(flights)
    assert [m.order for m in matched] == [1, 4, 8, None]
    assert [m.present for m in matched] == [3, 3, 3, 1]
    assert (matched[2].low, matched[2].high) == pytest.approx((160.0, 168.0),
                                                              abs=0.05)
    assert matched[0].amplitude == pytest.approx(2.0, rel=0.02)
    assert matched[3].notes == ('in 1 of 3 records',)


def test_the_level_is_the_statistic_asked_for(flights):
    mean = match_tones(flights, statistic='mean')[0]
    assert mean.mean_square == pytest.approx((1 + 4 + 2.25) / 6, rel=0.03)
    seen = []

    def limit(values):
        seen.append(len(values))
        return 2.0 * np.max(values)
    given = match_tones(flights, statistic=limit)[0]
    assert given.mean_square == pytest.approx(4.0, rel=0.03)
    assert given.statistic == 'limit' and seen == [3, 3, 3, 1]
    with pytest.raises(ValueError, match='envelope'):
        match_tones(flights, statistic='median')


def test_a_tones_level_takes_the_same_limit_as_the_floor(flights):
    """The order found in all three records: its level is the mean of the
    three in decibels and k standard deviations over it: 1.645 of a known
    3 dB at P95/50, or the k asked for of the scatter estimated."""
    plain = match_tones(flights)
    seen = [t for t in plain if t.present == 3]
    db = 10 * np.log10(seen[0].values)
    take = across_records('mean_k', k=2.0)
    alone = [t for t in plain if t.present == 1]
    assert alone
    with pytest.raises(ValueError, match='in 1 of 3 records: one record has no'):
        match_tones(flights, statistic=take)
    assert 10 * np.log10(take(np.array(seen[0].values))) == pytest.approx(
        db.mean() + 2.0 * db.std(ddof=1), abs=1e-9)
    known = match_tones(flights, statistic=across_records(
        coverage=0.95, confidence=0.5, sigma_db=3.0))
    assert known[0].statistic == 'tolerance limit'
    assert 10 * np.log10(known[0].mean_square) == pytest.approx(
        db.mean() + 1.6449 * 3.0, abs=1e-3)


def test_a_tone_defeats_a_plateau_until_it_is_lifted():
    """A floor of 1e-3 over 960 frames scatters by about 0.2 dB, so with
    the tone off it a flat line holds it; the tone stands 20 dB up."""
    found = _find(_noise(31) + _sine(200.0, 2.0), 512).confirmed()
    assert [t.kind for t in found.tones] == ['sine']

    def limit(psd):
        return field_limit(gather(psd, band=(20.0, 900.0)), 'envelope')

    with pytest.raises(ValueError, match='lift the tones') as refused:
        plateau(limit(found.psd))
    assert 'off the spectra first and fit the floor' in str(refused.value)
    lifted = lift_tones(found.psd, found.tones, averaging=found.averaging)
    fit = plateau(limit(lifted.floor))
    assert fit.segments == 1 and fit.met
    assert fit.levels == pytest.approx(FLOOR * np.ones(2), rel=0.25)
    assert found.tones[0].amplitude == pytest.approx(2.0, rel=0.02)


def test_a_match_names_the_tones_it_is_of(flights):
    """So a class decided for the match can be given to each: every tone of
    every record is in one match, once, and lies in its range."""
    matched = match_tones(flights)
    members = [each for tone in matched for each in tone.members]
    assert sorted(members) == [(r, i) for r, finding in enumerate(flights)
                               for i in range(len(finding.tones))]
    for tone in matched:
        assert len(tone.members) == tone.present
        for r, i in tone.members:
            assert tone.low <= flights[r].tones[i].frequency <= tone.high


def test_bands_are_matched_by_frequency_and_levelled_by_density():
    found = [_find(_noise(30 + i) + _band(40 + i, ms, 300.0, 310.0)).confirmed()
             for i, ms in enumerate((0.2, 0.4))]
    (band,) = match_tones(found)
    assert band.kind == 'narrowband'
    assert band.level == pytest.approx(0.04, rel=0.08)
    # and what it holds is that over its width
    assert band.mean_square == pytest.approx(0.4, rel=0.08)
    assert band.mean_square == pytest.approx(max(
        f.tones[0].mean_square for f in found), rel=0.05)


def test_records_that_disagree_leave_the_class_open(flights):
    other = flights[0].confirmed(['narrowband', None, None])
    matched = match_tones([other, *flights[1:]])
    assert matched[0].kind is None and 'confirmed' in matched[0].notes[0]
    assert matched[1].kind == 'sine'


def _tones_at(*sizes, seed=60, length=2048):
    return _find(_noise(seed) + sum(_sine(f, a) for f, a in sizes),
                 length).confirmed()


@pytest.mark.parametrize('turn', [1, -1])
def test_a_tone_goes_with_its_nearest_neighbor(turn):
    """Both of the first record's tones are within tolerance of the
    second's one; only one is it."""
    found = [_tones_at((400.0, 1.0), (408.0, 5.0)),
             _tones_at((407.9, 5.0), seed=61)][::turn]
    low, high = match_tones(found)
    assert low.frequency == pytest.approx(400.0, abs=0.05)
    assert (low.present, high.present) == (1, 2)
    assert low.amplitude == pytest.approx(1.0, rel=0.03)
    assert high.amplitude == pytest.approx(5.0, rel=0.02)
    assert high.low > 407.5
    assert any('kept apart from the tone near 40' in n for n in low.notes)


def test_matches_do_not_chain_past_the_tolerance():
    """Four records whose tone steps by 2 %: the ends are 6 % apart."""
    found = [_tones_at((f, 1.0), seed=62 + i)
             for i, f in enumerate((400.0, 408.0, 416.0, 424.0))]
    for matched in (match_tones(found), match_tones(found[::-1])):
        assert sum(m.present for m in matched) == 4 and len(matched) >= 2
        for m in matched:
            assert m.high / m.frequency - 1 <= 0.025
            assert 1 - m.low / m.frequency <= 0.025


def test_two_families_of_one_record_find_their_own():
    """Fundamentals 20 and 23 Hz against one of 21.9 Hz, within reach of
    both."""
    orders = (1, 2, 3)
    one = _tones_at(*((f * k, 1.0) for f in (20.0, 23.0) for k in orders),
                    length=8192)
    two = _tones_at(*((21.9 * k, 1.0) for k in orders), seed=66,
                    length=8192)
    assert len(one.families) == 2
    for found in ([one, two], [two, one]):
        matched = match_tones(found)
        assert [m.present for m in matched] == [1, 2] * 3
        assert [m.order for m in matched] == [1, 1, 2, 2, 3, 3]


def test_a_tracked_tone_keeps_its_highest_level():
    """0.5 for 100 s and 3.0 for 20 s is 1.31 over the record."""
    size = np.where(T < 100.0, 0.5, 3.0)
    history = _record(_noise(67) + size * _sine(300.0, 1.0))
    found = find_tones(history, averaging=_averaging()).confirmed(['sine'])
    tone, = found.tones
    held = tone.with_track(track_tone(history, low=290.0, high=310.0,
                                      frame_length=2048))
    loud = replace(found, tones=(held,))
    plain = _tones_at((300.0, 1.0), seed=68)
    whole = np.sqrt((100 * 0.5 ** 2 + 20 * 3.0 ** 2) / 120)
    alone, = tone_specification([held], 60.0, ['1Z+']).tones
    assert alone.amplitude == pytest.approx(3.0, rel=0.05)
    matched, = match_tones([loud, plain])
    # one flight or several, the same level
    assert matched.amplitude == pytest.approx(alone.amplitude, rel=1e-9)
    assert matched.tracked == 'highest'
    assert any('1 of 2 records has no track' in n for n in matched.notes)
    over, = match_tones([loud, plain], tracked='record')
    assert over.amplitude == pytest.approx(whole, rel=0.03)
    assert over.tracked == 'record' and 'whole' in ' '.join(over.notes)
    with pytest.raises(ValueError, match='highest'):
        match_tones([loud], tracked='mean')


# ---- the specification ------------------------------------------------------------------------

def test_floor_and_tones_become_a_mixed_specification(mixture):
    found = _find(mixture)
    floor = found.lift().floor
    with pytest.raises(ValueError, match='not confirmed'):
        tone_floor_specification(floor, found.tones, 60.0)
    spec = tone_floor_specification(floor, found.confirmed().tones, 60.0)
    assert isinstance(spec, MixedSpecification)
    assert isinstance(spec.floor, Specification)
    table = spec.tone_table()
    assert [row.fixed for row in table] == [True] * 3
    assert [row.amplitude for row in table] == pytest.approx([1.0, 0.3, 0.2],
                                                             abs=0.012)
    assert spec.tones.tones[0].duration() == pytest.approx(60.0)
    (band,) = spec.narrowbands
    assert band.center == pytest.approx(606.0, abs=0.3)
    # what is specified holds what was measured
    written = (np.sum(floor.ordinate[0]) + sum(r.amplitude ** 2 / 2 for r in table)
               + band.mean_square())
    assert written == pytest.approx(np.mean(mixture ** 2), rel=0.01)
    assert not getattr(floor, 'narrowbands', ())


def test_a_drifting_tone_is_swept_over_its_range(drifting):
    _path, x = drifting
    found = _find(x).confirmed()
    track = track_tone(_record(x), low=120.0, high=180.0, frame_length=2048)
    tone = found.tones[0].with_track(track)
    spec = tone_specification([tone], 60.0, ['1Z+'], mode=LOG)
    assert isinstance(spec, SineSweepSpecification)
    (swept,) = spec.tones
    assert (swept.frequency[0], swept.frequency[-1]) == pytest.approx(
        (145.0, 155.0), abs=0.1)
    assert swept.duration() == pytest.approx(60.0)
    assert spec.ordinate_unit == 'm/s**2'
    held = tone_specification([tone], 60.0, ['1Z+'], fixed_hz=20.0)
    assert held.tones[0].is_dwell(0)


def test_tones_run_one_after_another_as_a_list_of_dwells(flights):
    spec = tone_specification(flights[0].tones, 30.0, ['1Z+', '2Z+'],
                              together=False)
    assert [t.start_time for t in spec.tones] == [0.0, 30.0, 60.0]
    assert all(t.is_dwell(0) and t.amplitude.shape[1] == 2 for t in spec.tones)
    # one level, in phase, at both channels, as its docstring says
    assert all(np.ptp(t.amplitude, axis=1).max() == 0 and np.ptp(t.phase, axis=1).max() == 0
               for t in spec.tones)


def test_a_band_alone_is_no_sine_test(mixture):
    band = _find(mixture).confirmed().tones[-1]
    with pytest.raises(ValueError, match='narrow band'):
        tone_specification([band], 60.0, ['1Z+'])


def test_simulated_stays_simulated(mixture):
    history = _record(mixture)
    history.source = SIM
    found = find_tones(history, averaging=_averaging()).confirmed()
    lifted = found.lift()
    assert found.source == found.psd.source == lifted.floor.source == SIM
    assert tone_floor_specification(lifted.floor, found.tones,
                                    60.0).floor.source == SIM
    assert all(m.simulated for m in match_tones([found]))
    assert 'simulated' in tone_specification(found.tones[:1], 60.0,
                                             ['1Z+']).comment
    # onto a floor that is not marked, too
    clean = _find(mixture).lift().floor
    assert tone_floor_specification(clean, found.tones,
                                    60.0).floor.source == SIM
    assert clean.source is None


# ---- what cannot be read --------------------------------------------------------------------------

@pytest.mark.parametrize('x, message', [
    (np.zeros(N), 'constant'),
    (np.full(N, 3.0), 'constant'),
    (np.r_[_noise(0)[:-1], np.nan], 'not a number'),
], ids=['dead', 'constant', 'NaN'])
def test_a_broken_record_is_refused_by_name(x, message):
    with pytest.raises(ValueError, match=message) as refused:
        _find(x)
    assert '1Z+' in str(refused.value)


def test_the_resolution_has_to_be_said():
    with pytest.raises(ValueError, match='frame length'):
        find_tones(_record(_noise(0)))


def test_a_spectrum_alone_suggests_nothing(mixture):
    found = _find(mixture)
    c = found.tones[0].candidate
    evidence = read_evidence(c, found.psd, averaging=found.averaging)
    assert evidence.suggestion == 'undecided' and len(evidence.tests) == 1
    assert 'only the width' in evidence.notes[0]


def test_too_few_blocks_suggest_nothing():
    n = int(4 * FS)
    x = _noise(16, n=n) + np.sin(2 * np.pi * 100.3 * np.arange(n) / FS)
    (tone,) = _find(x).tones
    assert tone.suggestion == 'undecided'
    assert any('too few' in note for note in tone.evidence.notes)


def test_a_floor_of_nothing_is_nothing():
    assert np.all(np.isnan(broadband_floor(np.zeros(100))))


def test_the_width_ratio_is_of_the_window_s_own_sine():
    """One line under a rectangle and two under Hann are both a ratio of
    one."""
    x = _noise(17, 1e-6) + _sine(100.0, 1.0)
    for window in ('boxcar', 'hann'):
        assert _find(x, window=window).tones[0].evidence.width.value \
            == pytest.approx(1.0, abs=0.03)
    share = leakage('hann').share(np.arange(-3, 4))
    assert np.sum(share) ** 2 / np.sum(share ** 2) == pytest.approx(2.0, rel=0.01)


# ---- a filter's edge ---------------------------------------------------------

EDGE_RATE = 2000.0


def _filtered(sos, seed, tone=None, seconds=60.0):
    """White noise through a filter over an instrument's own floor, 60 dB
    down, with the density put in at any frequency."""
    n = int(seconds * EDGE_RATE)
    rng = np.random.default_rng(seed)
    x = signal.sosfilt(sos, rng.standard_normal(n))
    x += 1e-3 * rng.standard_normal(n)
    if tone is not None:
        x += tone[1] * np.sin(2.0 * np.pi * tone[0] * np.arange(n) / EDGE_RATE)
    return TimeHistory(np.arange(n) / EDGE_RATE, x[None],
                       response_dof=['1Z+'], ordinate_dim=['acceleration'])


def _true_density(sos, f):
    _, h = signal.sosfreqz(sos, f, fs=EDGE_RATE)
    return (np.abs(h) ** 2 + 1e-6) * 2.0 / EDGE_RATE


def _edge_of(kind, order, corner):
    if kind == 'elliptic':
        return signal.ellip(order, 0.1, 60.0, corner, output='sos')
    if kind == 'high-pass':
        return signal.butter(order, corner, 'high', output='sos')
    return signal.butter(order, corner, output='sos')


def _find_filtered(history, length=2000, **options):
    return find_tones(history, averaging=Averaging(length, 0.5).filled(
        history.ordinate.shape[1], EDGE_RATE), **options)


@pytest.mark.parametrize('order', [4, 5, 6, 7, 8])
@pytest.mark.parametrize('kind', ['Butterworth', 'elliptic'])
def test_the_edge_of_a_pass_band_is_no_tone(kind, order):
    """150 records without a tone over the ten cases, at three cutoffs."""
    for corner in (0.3, 0.78, 0.9):
        sos = _edge_of(kind, order, corner)
        for seed in range(5):
            found = _find_filtered(_filtered(sos, seed))
            assert found.tones == ()
            assert found.band.rolls_high and not found.band.rolls_low
            # an elliptic filter of low order holds on past its cutoff
            assert found.band.high == pytest.approx(1000.0 * corner, rel=0.2)
            assert 'rolls off above' in found.notes[0]
            assert np.isnan(found.floor[found.band.last + 1:]).all()


@pytest.mark.parametrize('order, corner', [(4, 0.02), (4, 0.05), (8, 0.05)])
def test_a_high_pass_corner_is_no_tone(order, corner):
    sos = _edge_of('high-pass', order, corner)
    for seed in range(20):
        found = _find_filtered(_filtered(sos, seed))
        assert found.tones == () and not found.band.rolls_high


@pytest.mark.parametrize('kind, order, corner', [
    ('Butterworth', 4, 0.3), ('Butterworth', 6, 0.78), ('Butterworth', 8, 0.9),
    ('elliptic', 4, 0.78), ('elliptic', 8, 0.3), ('high-pass', 8, 0.05)])
def test_a_tone_by_the_edge_is_found_and_the_floor_there_is_true(
        kind, order, corner):
    """The floor is held to the density put in, at every line of the usable
    band, as the mean over ten records: one record's scatters."""
    sos = _edge_of(kind, order, corner)
    at = 1000.0 * corner * (1.1 if kind == 'high-pass' else 0.95) + 0.3
    off, seen = np.zeros(1001), np.zeros(1001)
    for seed in range(10):
        found = _find_filtered(_filtered(sos, seed, (at, 0.3)))
        tone, = found.tones
        assert tone.frequency == pytest.approx(at, abs=0.1)
        assert tone.amplitude == pytest.approx(0.3, rel=0.05)
        lifted = found.lift()
        assert lifted.balanced and lifted.band == found.band
        f = found.psd.abscissa
        # the lines lifted, and the floor elsewhere: the rest is as measured
        floor = np.where(lifted.removed, lifted.floor.ordinate[0].real,
                         found.floor)
        lines = found.band.lines
        off[lines] += 10.0 * np.log10(floor[lines]
                                      / _true_density(sos, f[lines]))
        seen[lines] += 1
    every = seen == 10
    assert every.sum() > 250
    assert np.max(np.abs(off[every] / 10.0)) < 1.0


def test_a_rise_in_the_stop_band_is_said_and_not_judged():
    sos = _edge_of('Butterworth', 8, 0.5)
    history = _filtered(sos, 3, (800.0, 0.05))
    found = _find_filtered(history)
    assert found.tones == ()
    assert any('not judged' in note and '800' in note for note in found.notes)
    stated = _find_filtered(history, band=(700.0, 1000.0))
    assert [round(t.frequency) for t in stated.tones] == [800]


def test_the_fall_past_a_resonance_is_not_a_filter_s():
    """12 dB an octave: the band stays whole and a tone up there is found."""
    def resonance(f):
        r = f / 50.0
        return 1.0 / ((1.0 - r ** 2) ** 2 + (r / 25.0) ** 2)

    found = _find(_noise(4, shape=resonance) + _sine(500.2, 0.02))
    assert not found.band.rolls_high
    assert any(abs(t.frequency - 500.2) < 0.1 for t in found.tones)


def test_taking_real_broadband_unbalances_the_lift(monkeypatch):
    """A floor read 10 dB low under a band takes the broadband with it. What
    is taken is the tones' in name, so only the level beside them shows it."""
    found = _find(_noise(1) + _band(3, 0.5, 600.0, 612.0))
    good = found.lift()
    assert good.balanced and good.not_tones < 1e-3 * good.total

    def low(*args, **options):
        return 0.1 * broadband_floor(*args, **options)

    tone, = found.confirmed().tones
    c = tone.candidate
    taken = 0.9 * FLOOR * (c.last - c.first + 200)
    greedy = replace(tone, band_mean_square=tone.mean_square + taken,
                     candidate=replace(c, first=c.first - 100,
                                       last=c.last + 100))
    monkeypatch.setattr(tones, 'broadband_floor', low)
    bad = lift_tones(found.psd, [greedy], averaging=found.averaging)
    # by the parts alone it balances
    parts = bad.floor_mean_square + bad.tones_mean_square
    assert parts == pytest.approx(bad.total, rel=0.05)
    assert bad.not_tones == pytest.approx(taken, rel=0.15)
    assert not bad.balanced and bad.error < -0.05


# ---- one floor from finding to lifting -----------------------------------------

def test_the_lift_reads_the_floor_the_tones_were_found_with():
    """Under a tone on the flank of a resonance, a narrow window follows the
    floor and the usual one does not."""
    def resonance(f):
        r = f / 200.0
        return 1.0 / ((1.0 - r ** 2) ** 2 + (r / 5.0) ** 2)

    found = _find(_noise(6, shape=resonance) + _sine(215.0, 3.0),
                  floor_lines=33)
    assert found.floor_lines == 33
    lifted = found.lift()
    at = np.flatnonzero(lifted.removed)
    f = found.psd.abscissa[at]
    true = FLOOR * resonance(f)
    near = np.abs(f - 215.0) < 3.0
    off = 10.0 * np.log10(lifted.floor.ordinate[0].real[at] / true)
    assert np.max(np.abs(off[near])) < 1.5
    # called by itself, it takes the setting from the tones
    alone = lift_tones(found.psd, found.tones, averaging=found.averaging)
    np.testing.assert_array_equal(alone.floor.ordinate, lifted.floor.ordinate)


def test_tones_of_two_settings_need_one_stated():
    x = _noise(1) + _sine(100.0, 1.0) + _sine(500.0, 1.0)
    a, b = _find(x), _find(x, floor_lines=65)
    mixed = [a.tones[0], b.tones[1]]
    with pytest.raises(ValueError, match='state floor_lines'):
        lift_tones(a.psd, mixed, averaging=a.averaging)
    lift_tones(a.psd, mixed, averaging=a.averaging, floor_lines=129)


# ---- a tone and nothing else ------------------------------------------------

@pytest.mark.parametrize('window', ['hann', 'hamming', 'boxcar', 'flattop'])
@pytest.mark.parametrize('noise', [0.0, 1e-6, 1e-3])
@pytest.mark.parametrize('tones', [
    ((100.0, 3.0),), ((100.3, 3.0),), ((100.0, 3.0), (310.0, 0.5)), ((100.0, 3.0), (310.3, 0.5)),
    tuple((50.0 * k, 1.0) for k in range(1, 13))])
def test_tones_over_no_floor_are_found(window, noise, tones):
    """On a line of its own a sine fills only the window's lines, and its own level is no
    floor under it."""
    x = noise * np.random.default_rng(5).standard_normal(N)
    for k, (frequency, amplitude) in enumerate(tones):
        x = x + _sine(frequency, amplitude, phase=0.3 * k)
    found = _find(x, window=window, length=int(FS)).tones
    assert [t.frequency for t in found] == pytest.approx([f for f, _a in tones], abs=0.02)
    assert [t.amplitude for t in found] == pytest.approx([a for _f, a in tones], rel=0.01)
    assert {t.suggestion for t in found} == {'sine'}


def test_a_narrow_floor_among_empty_lines_is_still_a_floor():
    """A band-limited record holds nothing past its band, and has no tone for that."""
    assert _find(_band(7, 1.0, 200.0, 700.0)).tones == ()
