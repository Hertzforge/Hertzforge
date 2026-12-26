"""The mean square of a limit taken on the limit's own reading: constant across each band for a
limit of banded spectra, straight on log-log axes between lines for one at lines.

Two effects are apart from the reading and are not taken for it. The range: both sums run from the
first line of the limit to its last, the centers of the end bands, so over another range, 20 to
2,000 Hz, the same profile is up to 0.1 dB off the bands. The end bands: one its data only partly
fills reads low and the profile stands over it; it is low in both sums alike."""

from __future__ import annotations

from dataclasses import replace

import numpy as np
import pytest

from hertzforge.core import band_cover
from hertzforge.core import field_limit as fl
from hertzforge.core import profile_shape as ps
from hertzforge.core.compliance import log_log_area
from hertzforge.core.data import Psd

LINES = np.arange(8.0, 2404.0, 4.0)
CASES = {'flat': 0.0, 'one resonance, Q 25': 0.1}


def flight(scale, f0, peak, q=25.0):
    r = LINES / f0
    level = scale * 1e-4 * (1.0 + peak / ((1 - r**2) ** 2 + (r / q) ** 2))
    return Psd(LINES, level[None], ['1X+'], ['1X+'], ordinate_dim='acceleration**2/frequency')


def flights(peak, banded=True):
    each = [flight(s, f0, peak) for s, f0 in ((1.0, 310.0), (1.3, 322.0), (0.8, 298.0))]
    return [one.to_octave(6) for one in each] if banded else each


def as_bands(spectrum, levels, low, high):
    left, right = spectrum.bin_bounds()
    width = (np.minimum(right, high) - np.maximum(left, low)).clip(0.0)
    return float(np.sum(levels * width))


def decibels(ratio):
    return 10.0 * np.log10(ratio)


@pytest.mark.parametrize('peak', CASES.values(), ids=CASES)
def test_conserve_keeps_the_mean_square_of_a_banded_limit(peak):
    spectra = flights(peak)
    fit = fl.derive(spectra, rms='conserve', max_overshoot_db=3.0, max_breakpoints=8)
    low, high = fit.frequencies[[0, -1]]
    bands = as_bands(spectra[0], fit.limit.levels, low, high)
    profile = log_log_area(fit.frequencies, fit.levels, low, high)
    assert abs(decibels(profile / bands)) < 0.02
    assert fit.limit_area == pytest.approx(bands, rel=1e-9)


@pytest.mark.parametrize('peak', CASES.values(), ids=CASES)
@pytest.mark.parametrize('how', ['envelope', 'plateau', 'trade'])
def test_the_area_added_is_that_over_the_bands(how, peak):
    spectra = flights(peak)
    limit = fl.field_limit(fl.gather(spectra))
    fit = {'envelope': lambda: fl.fit_envelope(limit, 3.0, max_breakpoints=8),
           'plateau': lambda: ps.plateau(limit, 12.0, slopes=(-96, -48, -24, 0, 24, 48, 96)),
           'trade': lambda: ps.breakpoint_trade(limit, 3.0, 8).rows[-1].fit}[how]()
    low, high = fit.frequencies[[0, -1]]
    bands = as_bands(spectra[0], limit.levels, low, high)
    profile = log_log_area(fit.frequencies, fit.levels, low, high)
    assert fit.added_db == pytest.approx(decibels(profile / bands), abs=1e-6)


def test_the_two_readings_of_the_resonance_are_apart():
    """The case is one the reading matters to: read through the band centers the limit is over
    half a decibel short of its own bands."""
    spectra = flights(CASES['one resonance, Q 25'])
    limit = fl.field_limit(fl.gather(spectra))
    low, high = limit.frequencies[[0, -1]]
    assert decibels(log_log_area(limit.frequencies, limit.levels, low, high)
                    / as_bands(spectra[0], limit.levels, low, high)) < -0.5


@pytest.mark.parametrize('rms', fl.RMS_RULES)
def test_a_limit_at_lines_is_read_between_them_as_before(rms):
    limit = fl.field_limit(fl.gather(flights(CASES['one resonance, Q 25'], banded=False)))
    assert limit.fieldset.band_edges is None and limit.fieldset.area_read == 'lines'
    fit = fl.fit_envelope(limit, 3.0, rms)
    low, high = fit.frequencies[[0, -1]]
    between = log_log_area(limit.frequencies, limit.levels, low, high)
    cover = log_log_area(fit.frequencies, fit.levels, low, high)
    assert decibels(fit.limit_area / between) == pytest.approx(0.0, abs=0.01)
    assert decibels(cover / between) == pytest.approx(
        fit.added_db if rms == 'exceed' else 0.0, abs=0.01)


def test_part_of_a_banded_set_keeps_its_bands():
    spectra = flights(0.1)
    limit = fl.field_limit(fl.gather(spectra, band=(50.0, 900.0)))
    low, high = limit.frequencies[[0, -1]]
    assert limit.fieldset.area_read == 'bands'
    assert fl.fit_envelope(limit).limit_area == pytest.approx(
        limit.levels @ np.diff(np.clip(limit.fieldset.band_edges, low, high)))


def test_bands_that_do_not_meet_are_read_as_lines():
    """What stands between two bands with a gap is not known, so nothing is constant there."""
    whole = flights(0.1)[0]
    keep = np.arange(len(whole.abscissa)) != 20
    parted = Psd(whole.abscissa[keep], whole.ordinate[:, keep], ['1X+'], ['1X+'],
                 ordinate_dim='acceleration**2/frequency', bandwidth=whole.bandwidth[keep])
    assert fl.gather(whole).area_read == 'bands'
    assert fl.gather(parted).area_read == 'lines'


def test_one_loud_band_is_covered_from_edge_to_edge():
    """One loud band among quiet ones: the cover stands over all of it, so it holds more than the
    bands do, and keeping the rms lowers it."""
    level = np.full(12, 1e-4)
    level[6] = 1.0
    grid = flights(0.0)[0]
    data = Psd(grid.abscissa[:12], level[None], ['1X+'], ['1X+'], bandwidth=grid.bandwidth[:12],
               ordinate_dim='acceleration**2/frequency')
    limit = fl.field_limit(fl.gather(data), 'envelope')
    fit = fl.fit_envelope(limit, 3.0, band_rule='steps')
    left, right = data.bin_bounds()
    assert under_the_steps(fit, data) < 1e-6
    assert np.all(fit.at([left[6], right[6]]) >= 1.0 - 1e-9)
    kept = fl.fit_envelope(limit, 3.0, 'conserve', band_rule='steps')
    assert kept.added_db == pytest.approx(fit.added_db) and fit.added_db > 0.0
    assert f'lowered {fit.added_db:.2f} dB to keep the rms' in kept.describe()


def under_the_steps(fit, data):
    """The most a profile is under a banded spectrum's own steps, in dB, read inside every band
    and at both of its edges."""
    left, right = data.bin_bounds()
    low, high = fit.frequencies[[0, -1]]
    worst = -np.inf
    for a, b, level in zip(left, right, np.abs(data.ordinate[0]), strict=True):
        a, b = max(a, low), min(b, high)
        if a < b:
            at = np.clip(np.geomspace(a, b, 33), a, b)
            worst = max(worst, float(decibels(level / fit.at(at)).max()))
    return worst


def loud_band(per_octave, shift=0.0):
    """One resonance of Q 50 near 200 Hz, banded coarser than it is wide."""
    grid = np.arange(1.0, 2001.0)
    r = grid / (200.0 * 2.0 ** shift)
    level = 1e-3 * (1.0 + 1.0 / ((1.0 - r**2) ** 2 + (r / 50.0) ** 2))
    return Psd(grid, level[None], ['1X+'], ['1X+'],
               ordinate_dim='acceleration**2/frequency').to_octave(per_octave)


HOW = {
    'envelope': lambda limit, most, **rule: fl.fit_envelope(
        limit, 3.0, max_breakpoints=most, **rule),
    'plateau': lambda limit, most, **rule: ps.plateau(
        limit, 20.0, slopes=(-192, -96, -48, -24, 0, 24, 48, 96, 192), **rule),
    'free slopes': lambda limit, most, **rule: ps.plateau(limit, 60.0, slopes=None, **rule),
    'trade': lambda limit, most, **rule: ps.breakpoint_trade(
        limit, 3.0, most, **rule).rows[-1].fit}
STEPS = {'band_rule': 'steps'}


def holds_the_steps(fit, data):
    low, high = fit.frequencies[[0, -1]]
    assert under_the_steps(fit, data) < 1e-6
    more = decibels(log_log_area(fit.frequencies, fit.levels, low, high)
                    / as_bands(data, np.abs(data.ordinate[0]), low, high))
    assert more > -1e-6
    assert fit.added_db == pytest.approx(more, abs=1e-6)


@pytest.mark.parametrize('per_octave', [3, 6, 12])
@pytest.mark.parametrize('how', HOW)
def test_a_profile_covers_a_loud_band_from_edge_to_edge(how, per_octave):
    data = loud_band(per_octave)
    limit = fl.field_limit(fl.gather(data, band=(25.0, 1500.0)), 'envelope')
    fit = HOW[how](limit, 12, **STEPS)
    assert fit.band_rule == 'steps'
    holds_the_steps(fit, data)
    f, y = limit.covered()
    over = decibels(fit.at(f)) - y
    assert fit.overshoot_db == pytest.approx(over.max(), abs=1e-6)


@pytest.mark.parametrize('how', HOW)
@pytest.mark.parametrize('seed', range(16))
def test_a_profile_is_nowhere_under_the_bands_and_holds_their_area(seed, how):
    data, limit, most = random_bands(seed)
    fit = (ps.plateau(limit, 120.0, slopes=(-24, 0, 24), **STEPS) if how == 'plateau'
           else HOW[how](limit, most, **STEPS))
    holds_the_steps(fit, data)


def random_bands(seed):
    """Random bands, neighbors up to tens of decibels apart, some wide and some narrow: (the
    spectrum, its limit, a count of breakpoints to allow)."""
    rng = np.random.default_rng(seed)
    count = int(rng.integers(6, 40))
    edges = 20.0 * np.exp(np.cumsum(np.r_[0.0, rng.uniform(0.02, 0.25, count)]))
    level = 10.0 ** (np.cumsum(rng.normal(0.0, 3.0, count)) / 10.0
                     + rng.uniform(1.0, 3.0) * (rng.random(count) < 0.1))
    data = Psd(np.sqrt(edges[1:] * edges[:-1]), level[None], ['1X+'], ['1X+'],
               bandwidth=np.diff(edges), ordinate_dim='acceleration**2/frequency')
    limit = fl.field_limit(fl.gather(data), 'envelope')
    assert limit.fieldset.area_read == 'bands'
    held = Psd(np.array(data.abscissa), level[None], ['1X+'], ['1X+'],
               bandwidth=np.array(data.bandwidth), ordinate_dim='acceleration**2/frequency')
    return held, limit, int(rng.integers(2, 14))


def area_within(fit, a, b):
    """The area of a profile from a to b, a power of frequency on each stretch, summed over this
    band's own stretches: a running total from the low end loses digits under a profile that
    falls by a hundred decibels."""
    inside = (fit.frequencies > a * (1.0 + 1e-9)) & (fit.frequencies < b * (1.0 - 1e-9))
    f = np.r_[a, fit.frequencies[inside], b]
    g = np.interp(np.log(f), np.log(fit.frequencies), np.log(fit.levels))
    n = np.diff(g) / np.diff(np.log(f)) + 1.0
    ratio = np.log(f[1:] / f[:-1])
    grown = np.where(np.abs(n) < 1e-9, ratio, np.expm1(n * ratio) / np.where(n == 0.0, 1.0, n))
    return float(np.sum(f[:-1] * np.exp(g[:-1]) * grown))


def short_by_band(fit, data):
    """How far a profile's mean square is under each band's level, in dB, integrated band by
    band here and not by the code under test."""
    left, right = data.bin_bounds()
    low, high = fit.limit.frequencies[[0, -1]]
    level = np.abs(data.ordinate[0])
    short = []
    for a, b, y in zip(left, right, level, strict=True):
        a, b = max(a, low), min(b, high)
        if b > a * (1.0 + 1e-9) and np.isclose(y, fit.limit.read((a * b) ** 0.5)):
            short.append(decibels(y * (b - a) / area_within(fit, a, b)))
    return np.array(short)


def holds_the_mean_squares(fit, data):
    assert fit.band_rule == 'mean_square'
    short = short_by_band(fit, data)
    assert len(short) == len(fit.limit.frequencies) and short.max() < 1e-6
    # held in every band, so held in all of them together
    low, high = fit.frequencies[[0, -1]]
    more = decibels(log_log_area(fit.frequencies, fit.levels, low, high)
                    / as_bands(data, np.abs(data.ordinate[0]), low, high))
    assert more > -1e-6 and fit.added_db == pytest.approx(more, abs=1e-6)
    f, y = fit.limit.covered()
    over = float(np.max(decibels(fit.at(f)) - y))
    assert fit.overshoot_db == pytest.approx(max(over, 0.0), abs=1e-6)
    assert fit.met == (over <= fit.max_overshoot_db + fl.SAME_LEVEL_DB)


@pytest.mark.parametrize('how', HOW)
@pytest.mark.parametrize('seed', range(4))
def test_every_band_holds_its_mean_square_unless_the_steps_are_asked_for(seed, how):
    data, limit, most = random_bands(seed)
    fit = (ps.plateau(limit, 120.0, slopes=(-24, 0, 24)) if how == 'plateau'
           else HOW[how](limit, most))
    holds_the_mean_squares(fit, data)


@pytest.mark.parametrize('per_octave', [3, 6, 12])
@pytest.mark.parametrize('how', HOW)
def test_a_loud_band_holds_its_mean_square(how, per_octave):
    data = loud_band(per_octave)
    limit = fl.field_limit(fl.gather(data, band=(25.0, 1500.0)), 'envelope')
    fit = HOW[how](limit, 12)
    inside = np.isin(np.asarray(data.abscissa), limit.frequencies)
    left, right = data.bin_bounds()
    held = Psd(np.array(data.abscissa)[inside], np.array(data.ordinate)[:, inside], ['1X+'],
               ['1X+'], bandwidth=(right - left)[inside],
               ordinate_dim='acceleration**2/frequency')
    holds_the_mean_squares(fit, held)


@pytest.mark.parametrize('seed', range(3))
def test_covering_the_steps_never_takes_fewer_breakpoints(seed):
    """What covers the steps holds every band's mean square, so the first reading is never the
    dearer one."""
    _data, limit, _most = random_bands(seed)
    bands, steps = (ps.breakpoint_trade(limit, 3.0, 12, band_rule=rule)
                    for rule in ('mean_square', 'steps'))
    for one, other in zip(bands.rows, steps.rows, strict=True):
        assert one.overshoot_db <= max(other.overshoot_db, 3.0) + 1e-3
    if steps.fewest is not None:
        assert bands.fewest <= steps.fewest
        # within the allowance, the profile that adds the least and not the lowest one
        assert bands.chosen.added_db == pytest.approx(
            fl.fit_envelope(limit, 3.0, max_breakpoints=12).added_db)
    assert not bands.proven and steps.proven


def test_a_limit_at_lines_has_one_reading():
    limit = fl.field_limit(fl.gather(flights(0.1, banded=False)))
    each = [fl.fit_envelope(limit, 6.0, band_rule=rule) for rule in fl.BAND_RULES]
    assert [fit.band_rule for fit in each] == [None, None]
    assert np.array_equal(each[0].levels, each[1].levels)
    assert np.all(each[0].at(limit.frequencies) >= limit.levels * (1.0 - 1e-9))


def test_an_unknown_reading_is_refused():
    limit = fl.field_limit(fl.gather(flights(0.1)))
    for fit in (fl.fit_envelope, ps.plateau, ps.breakpoint_trade):
        with pytest.raises(ValueError, match='mean_square, steps'):
            fit(limit, 3.0, band_rule='corners')


@pytest.mark.parametrize('rule', ['mean_square', 'steps'])
def test_a_profile_is_judged_by_the_reading_it_was_fitted_with(rule):
    """Lowered by a decibel it is under its limit; as fitted it is not, though between the
    corners of the steps the default reading's stands under them."""
    limit = fl.field_limit(fl.gather(flights(0.1)))
    fit = fl.fit_envelope(limit, 3.0, band_rule=rule)
    strip = ps.overshoot(fit, 3.0)
    assert strip.lowest >= -fl.SAME_LEVEL_DB and strip.share_under == 0.0
    assert strip.highest == pytest.approx(fit.overshoot_db, abs=0.5)
    lowered = ps.overshoot((fit.frequencies, fit.levels * 10 ** -0.1), 3.0, limit,
                           band_rule=rule)
    assert lowered.lowest == pytest.approx(strip.lowest - 1.0, abs=1e-6)
    assert 0.0 < lowered.share_under <= 1.0


def hard_case():
    """Three flights with a resonance of Q 25 each, in twelfths of an octave."""
    grid, spectra = np.arange(5.0, 2001.0, 1.0), []
    for scale, f0 in ((1.0, 310.0), (1.3, 322.0), (0.8, 298.0)):
        r = grid / f0
        spectra.append(scale * 1e-4 * (1.0 + 0.1 / ((1 - r**2) ** 2 + (r / 25.0) ** 2)))
    return Psd(grid, np.array(spectra), ['1X+'] * 3, ['1X+'] * 3,
               ordinate_dim='acceleration**2/frequency').to_octave(12)


@pytest.mark.parametrize('rule', ['mean_square', 'steps'])
def test_a_fit_holds_the_overshoot_wherever_the_trade_finds_one_that_does(rule):
    for limit in (fl.field_limit(fl.gather(hard_case())),
                  *(random_bands(seed)[1] for seed in range(2))):
        for most in (6, 9, 12):
            found = ps.breakpoint_trade(limit, 3.0, most, band_rule=rule).chosen
            fit = fl.fit_envelope(limit, 3.0, max_breakpoints=most, band_rule=rule)
            assert fit.met == (found is not None)


@pytest.mark.parametrize('rms', fl.RMS_RULES)
@pytest.mark.parametrize('seed', range(3))
@pytest.mark.parametrize('rule', ['mean_square', 'steps'])
def test_a_breakpoint_more_never_stands_higher_over_the_limit(seed, rms, rule):
    rng = np.random.default_rng(seed)
    grid = np.arange(5.0, 2001.0, 5.0)
    level = np.full(grid.size, 1e-3)
    for _ in range(4):
        r = grid / np.exp(rng.uniform(np.log(30.0), np.log(1500.0)))
        level += 1e-3 * rng.uniform(0.2, 2.0) / ((1 - r**2) ** 2 + (r / rng.uniform(5, 40)) ** 2)
    data = Psd(grid, np.array([level * 10 ** rng.normal(0.0, 0.1) for _ in range(3)]),
               ['1X+'] * 3, ['1X+'] * 3, ordinate_dim='acceleration**2/frequency').to_octave(
                   int(rng.choice([3, 6, 12])))
    limit = fl.field_limit(fl.gather(data), 'tolerance')
    allowance = float(rng.choice([1.0, 3.0, 6.0]))
    fits = [fl.fit_envelope(limit, allowance, rms, max_breakpoints=most, band_rule=rule)
            for most in range(2, 14)]
    for most, fit in enumerate(fits, 2):
        assert fit.breakpoints <= most
    # within the allowance a profile with fewer breakpoints is preferred to one that stands lower
    over = [max(fit.overshoot_db, allowance) for fit in fits]
    assert np.all(np.diff(over) <= 1e-6), over
    rows = ps.breakpoint_trade(limit, allowance, band_rule=rule).rows
    assert np.all(np.diff([row.overshoot_db for row in rows]) <= 1e-6)


def test_an_srs_has_no_reading_of_an_area():
    held = fl.FieldSet(np.array([10.0, 20.0]), np.ones((1, 2)), ['a'], ['1X+'], 'srs', '')
    assert held.area_read is None
    assert replace(held, kind='psd').area_read == 'lines'


def test_moving_the_breakpoints_ends(monkeypatch):
    """Over a ragged limit in narrow bands, where a move that is a little further past the
    allowance for a little less area could be followed by another without end."""
    rng = np.random.default_rng(3)
    lines = np.arange(5.0, 2505.0)
    rng.normal(size=lines.size)                 # past these the draw is one that did go on
    level = 1e-3 * 10 ** rng.normal(0.0, 0.4, lines.size).clip(-1.0, 1.0)
    for center in (90.0, 230.0, 610.0, 1300.0):
        level *= 1.0 + 30.0 / (1.0 + ((lines - center) / (center / 40.0)) ** 2)
    ragged = Psd(lines, np.array([level * k * 10 ** rng.normal(0.0, 0.1, lines.size)
                                  for k in (1.0, 1.3, 0.8)]), ['1Z+'] * 3, ['1Z+'] * 3,
                 ordinate_dim='acceleration**2/frequency').to_octave(24)
    limit = fl.field_limit(fl.gather(ragged, band=(20.0, 2000.0)), 'tolerance')
    solved, count = band_cover.solve, [0]

    def counted(*args, **given):
        count[0] += 1
        assert count[0] < 3000, 'it goes on'
        return solved(*args, **given)
    monkeypatch.setattr(band_cover, 'solve', counted)
    fit = fl.fit_envelope(limit, 3.0, max_breakpoints=6)
    assert fit.breakpoints == 6 and not fit.met
