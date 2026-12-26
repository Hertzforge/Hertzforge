"""Shaping a profile over a limit: the flat-line profile, breakpoints
against overshoot, where a profile over-tests, and the named statistics.

Pinned against a brute-force search that tries every set of breakpoints
and every choice of slopes on small limits, against limits whose answer
is known by hand (a written profile is its own cover), and against the
published numbers for a single flight and for five.
"""

from __future__ import annotations

import itertools
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from scipy.optimize import linprog

from hertzforge.core import field_limit as fl
from hertzforge.core import profile_shape as ps
from hertzforge.core.data import (
    HARDWARE,
    SIM,
    Psd,
    ShockSpecification,
    Specification,
    Srs,
    source_of,
)
from hertzforge.core.field_limit import (
    field_limit,
    fit_envelope,
    gather,
    tolerance_factor,
)

DENSITY = 'acceleration**2/frequency'


def limit_of(db, f=None):
    """A limit at these decibels: the envelope of one record."""
    db = np.asarray(db, float)
    f = 20.0 * 2.0 ** (np.arange(len(db)) / 2.0) if f is None else f
    psd = Psd(np.asarray(f, float), 10.0 ** (db[None, :] / 10.0), '1Z+',
              ordinate_dim=DENSITY)
    return field_limit(gather(psd), 'envelope')


def ragged(seed, count, spread=6.0):
    return np.random.default_rng(seed).uniform(0.0, spread, count)


def written():
    """+3 dB/oct from 20 to 160 Hz, flat to 640, -6 dB/oct to 2560, on
    sixth-octave lines, so every knee is a line."""
    f = 20.0 * 2.0 ** (np.arange(43) / 6.0)
    octaves = np.log2(f / 20.0)
    db = np.where(octaves < 3, 3.0 * octaves,
                  np.where(octaves < 5, 9.0, 9.0 - 6.0 * (octaves - 5)))
    return f, db


def brute_set(x, y, allowance, slopes):
    """The fewest segments with slopes from a set, trying them all."""
    n = len(x)
    for m in range(1, n):
        for inner in itertools.combinations(range(1, n - 1), m - 1):
            points = [0, *inner, n - 1]
            for used in itertools.product(slopes, repeat=m):
                shape = np.concatenate(
                    ([0.0], np.cumsum(np.array(used) * np.diff(x[points]))))
                over = np.interp(x, x[points], shape) - y
                if np.ptp(over) <= allowance + 1e-9:
                    return m
    return None


def brute_free(x, y, allowance, alternate):
    """The fewest segments of any slope, or flats and ramps in turn: a
    linear program for every set of breakpoints."""
    n = len(x)
    for m in range(1, n):
        for inner in itertools.combinations(range(1, n - 1), m - 1):
            points = [0, *inner, n - 1]
            basis = np.array([np.interp(x, x[points], row)
                              for row in np.eye(m + 1)]).T
            for begins in ((0, 1) if alternate else (None,)):
                held = (None if begins is None else np.array(
                    [np.eye(m + 1)[k + 1] - np.eye(m + 1)[k]
                     for k in range(begins, m, 2)]).reshape(-1, m + 1))
                solved = linprog(
                    np.zeros(m + 1), A_ub=np.vstack((-basis, basis)),
                    b_ub=np.concatenate((-y, y + allowance)), A_eq=held,
                    b_eq=None if held is None else np.zeros(len(held)),
                    bounds=[(None, None)] * (m + 1), method='highs')
                if solved.success:
                    return m
    return None


def stands(fit):
    """The profile less its limit at every line, in dB."""
    limit = fit.limit
    return 10.0 * np.log10(fit.at(limit.frequencies) / limit.levels)


@pytest.mark.parametrize('seed', range(8))
def test_a_plateau_uses_no_more_segments_than_a_brute_force_search(seed):
    limit = limit_of(ragged(seed, 7, 4.0))
    x = np.log2(limit.frequencies)
    for allowance in (3.0, 5.0):
        fewest = brute_set(x, limit.levels_db, allowance, ps.SLOPES)
        if fewest is None:
            with pytest.raises(ValueError, match='no profile with slopes'):
                ps.plateau(limit, allowance)
            continue
        fit = ps.plateau(limit, allowance)
        assert fit.segments == fewest
        assert set(fit.slopes) <= set(ps.SLOPES)


@pytest.mark.parametrize('seed', range(6))
@pytest.mark.parametrize('alternate', [True, False])
def test_the_free_search_agrees_with_brute_force(seed, alternate):
    y = ragged(seed, 7)
    x = np.arange(7) / 2.0
    for allowance in (1.5, 3.0):
        found = ps._free_slopes(x, y, y + allowance, alternate)
        fewest = brute_free(x, y, allowance, alternate)
        assert (None if isinstance(found, int) else len(found[0]) - 1) == fewest


@pytest.mark.parametrize('slopes', [ps.SLOPES, None])
def test_a_plateau_is_never_below_the_limit_and_within_its_allowance(slopes):
    f, db = written()
    for seed in range(6):
        limit = limit_of(db + ragged(seed, len(f), 2.0), f)
        fit = ps.plateau(limit, 3.0, slopes)
        over = stands(fit)
        # 1e-6 dB is the solver's slack, far under any level's meaning
        assert over.min() >= -1e-6
        assert over.max() <= 3.0 + 2e-6
        assert fit.met
        run = np.diff(10 * np.log10(fit.levels)) / np.diff(np.log2(fit.frequencies))
        np.testing.assert_allclose(run, fit.slopes, atol=1e-6)
        if slopes is None:
            flat = np.array(fit.slopes) == 0.0
            assert np.all(flat[1:] != flat[:-1])


def test_a_written_profile_is_its_own_plateau():
    f, db = written()
    fit = ps.plateau(limit_of(db, f), 0.0)
    assert fit.slopes == [3.0, 0.0, -6.0]
    np.testing.assert_allclose(fit.frequencies, [20, 160, 640, 2560])
    assert fit.overshoot_db == pytest.approx(0.0, abs=1e-6)
    assert fit.added_db == pytest.approx(0.0, abs=1e-6)
    spec = fit.specification(margin_db=3.0)
    assert isinstance(spec, Specification)
    # with room enough one segment does; held to flats, it is at the top
    assert ps.plateau(limit_of(db, f), 40.0).segments == 1
    flat = ps.plateau(limit_of(db, f), 40.0, [0.0])
    assert flat.slopes == [0.0]
    assert 10 * np.log10(flat.levels[0]) == pytest.approx(9.0)


def test_what_a_plateau_cannot_be_is_refused():
    steep = limit_of([0, 0, 0, 20, 20, 20])
    # the step is from 40 * sqrt(2) to 80 Hz, and 6 dB/oct climbs 3 dB
    # in it: the profile fails at 56.6 Hz's next line
    with pytest.raises(ValueError, match='past 56.57 Hz'):
        ps.plateau(steep, 3.0)
    assert ps.plateau(steep, 3.0, None).segments == 3
    with pytest.raises(ValueError, match='zero must be'):
        ps.plateau(steep, 3.0, [3.0, -3.0])
    with pytest.raises(ValueError, match='finite'):
        ps.plateau(steep, 3.0, [])
    with pytest.raises(ValueError, match='zero or more'):
        ps.plateau(steep, -1.0)
    many = limit_of(np.zeros(ps.MOST_LINES + 1),
                    np.arange(1.0, ps.MOST_LINES + 2))
    with pytest.raises(ValueError, match='band the spectra first'):
        ps.plateau(many, 3.0, None)


def test_a_plateau_over_an_srs_is_read_in_its_own_decibels():
    f = 100.0 * 2.0 ** (np.arange(13) / 6.0)
    srs = Srs(f, 10.0 ** (6.0 * np.log2(f / 100.0) / 20.0)[None], '1Z+',
              ordinate_dim='acceleration', q=10.0, kind='maximax')
    fit = ps.plateau(field_limit(gather(srs), 'envelope'), 0.0)
    assert fit.slopes == [6.0]
    assert np.isnan(fit.added_db)
    assert isinstance(fit.specification(), ShockSpecification)


@pytest.mark.parametrize('seed', range(5))
def test_more_breakpoints_never_raise_the_overshoot(seed):
    limit = limit_of(ragged(seed, 24, 10.0))
    trade = ps.breakpoint_trade(limit, 4.0, 14)
    table = trade.table()
    assert [row['breakpoints'] for row in table] == list(range(2, 15))
    over = [row['overshoot_db'] for row in table]
    assert np.all(np.diff(over) <= 0.0)
    for row in trade.rows:
        assert stands(row.fit).min() >= -1e-6
        assert stands(row.fit).max() == pytest.approx(row.overshoot_db, abs=1e-6)
        assert row.rms == pytest.approx(row.fit.limit_rms
                                        * 10 ** (row.added_db / 20))


@pytest.mark.parametrize('seed', range(6))
def test_the_fewest_breakpoints_are_the_fewest_there_are(seed):
    y = ragged(seed, 8)
    limit = limit_of(y)
    trade = ps.breakpoint_trade(limit, 2.0)
    fewest = brute_free(np.log10(limit.frequencies), limit.levels_db, 2.0, False)
    assert trade.proven
    assert trade.fewest == fewest + 1
    assert trade.chosen.overshoot_db <= 2.0 + 1e-6
    assert trade.fewest <= fit_envelope(limit, 2.0, max_breakpoints=None).breakpoints
    assert [row['chosen'] for row in trade.table()].count(True) == 1


def test_an_allowance_no_count_meets_chooses_nothing():
    trade = ps.breakpoint_trade(limit_of([0, 9, 0, 9, 0, 9, 0, 9]), 1.0, 3)
    assert trade.chosen is None and trade.fewest is None
    assert not any(row['within'] for row in trade.table())
    with pytest.raises(ValueError, match='two breakpoints'):
        ps.breakpoint_trade(limit_of([0, 1, 2]), 1.0, 1)


def test_the_strip_gives_the_range_and_the_bands_over_an_amount():
    f = np.array([10.0, 100.0, 1000.0, 10000.0])
    limit = limit_of([0.0, -6.0, 0.0, 0.0], f)
    fit = ps.plateau(limit, 6.0)
    assert fit.slopes == [0.0]
    strip = ps.overshoot(fit, 3.0)
    np.testing.assert_allclose(strip.db, [0, 6, 0, 0], atol=1e-9)
    assert (strip.lowest, strip.highest) == pytest.approx((0.0, 6.0), abs=1e-9)
    # 3 dB is crossed halfway along each side, in log frequency
    assert len(strip.bands) == 1
    np.testing.assert_allclose(strip.bands[0], [10 ** 1.5, 10 ** 2.5])
    assert ps.overshoot(fit, 6.1).bands == []
    assert ps.overshoot(fit, -1.0).bands == [(10.0, 10000.0)]


def test_the_strip_reads_a_knee_between_lines_and_says_what_it_cannot_reach():
    f = np.array([10.0, 100.0, 1000.0])
    limit = limit_of([0.0, 0.0, 0.0], f)
    typed = (np.array([10.0, 30.0, 100.0]), np.array([1.0, 100.0, 0.5]))
    strip = ps.overshoot(typed, 1.0, limit)
    assert strip.highest == pytest.approx(20.0)
    assert strip.lowest == pytest.approx(10 * np.log10(0.5))
    assert strip.uncovered == 1 and np.isnan(strip.db[-1])
    with pytest.raises(ValueError, match='share no frequency'):
        ps.overshoot((np.array([2e3, 3e3]), np.ones(2)), 1.0, limit)
    with pytest.raises(ValueError, match='give the limit'):
        ps.overshoot(typed, 1.0)


def test_the_named_statistics_give_the_published_numbers():
    assert ps.preset_factor('P95/50', 5) == pytest.approx(1.779, abs=5e-4)
    assert ps.above_mean_db('P95/50', 1, sigma_db=3.0) == pytest.approx(4.93, abs=5e-3)
    # the qualification level of a single flight, and the tabled factors
    assert ps.above_mean_db('P99/90', 1) == pytest.approx(10.8, abs=0.05)
    assert ps.preset_factor('P99/90', 5) == pytest.approx(4.67, abs=5e-3)
    assert ps.preset_factor('P99/50', 5) == pytest.approx(2.53, abs=5e-3)
    assert ps.above_mean_db('P95/50', 5, sigma_db=2.0, measured=True) \
        == pytest.approx(2 * 1.779, abs=1e-3)
    with pytest.raises(ValueError, match='one record'):
        ps.preset_factor('P95/50', 1)
    with pytest.raises(ValueError, match='unknown statistic'):
        ps.preset_factor('P90/90', 5)
    convention = ps.STATISTIC_PRESETS['P99/50']
    assert convention.convention
    assert 'not a requirement of any standard' in convention.reference
    assert not ps.STATISTIC_PRESETS['P95/50'].convention


def records(rows):
    f = np.array([20.0, 200.0, 2000.0])
    db = np.repeat(np.asarray(rows, float)[:, None], 3, axis=1)
    return gather(Psd(f, 10 ** (db / 10), [f'{k + 1}Z+' for k in range(len(rows))],
                      ordinate_dim=DENSITY))


def test_an_adder_raises_only_its_source_before_the_statistic():
    held = records([0.0, 2.0, 4.0])
    names = ['flight', 'flight', 'model']
    plain = field_limit(held, 'mean_k', k=2.0)
    same = ps.sourced_limit(held, 'mean_k', sources=names, k=2.0,
                            weight={'model': 3.0, 'flight': 3.0})
    np.testing.assert_array_equal(same.levels, plain.levels)
    raised = ps.sourced_limit(held, 'mean_k', sources=names, k=2.0,
                              adder_db={'model': 5.0})
    # 0, 2 and 9 dB have a mean of 11/3; the scatter is that of 0, 2 and 4
    np.testing.assert_allclose(raised.levels_db, 11 / 3 + 2 * 2.0, rtol=1e-6)
    np.testing.assert_allclose(raised.scatter_db, 2.0)
    assert any('5 dB of uncertainty' in note for note in raised.notes)
    np.testing.assert_allclose(held.levels_db[2], 4.0)
    top = ps.sourced_limit(held, 'envelope', sources=names,
                           adder_db={'model': 5.0})
    np.testing.assert_allclose(top.levels_db, 9.0)


def test_an_adder_on_a_shock_spectrum_is_in_its_own_decibels():
    """An SRS is an amplitude, 20 log10; a density's 10 log10 would raise
    it by twice the decibels asked for."""
    f = np.array([20.0, 200.0, 2000.0])
    held = gather(Srs(f, [[10.0] * 3, [20.0] * 3], ['1Z+', '2Z+'],
                      ordinate_dim=['acceleration'] * 2, q=10.0))
    raised = ps.sourced_limit(held, 'envelope', sources=['flight', 'model'],
                              adder_db={'model': 6.0})
    np.testing.assert_allclose(raised.levels, 20.0 * 10 ** (6 / 20))
    mean = ps.sourced_limit(held, 'mean_k', k=0.0,
                            sources=['flight', 'model'],
                            adder_db={'model': 6.0})
    np.testing.assert_allclose(mean.levels, np.sqrt(200.0) * 10 ** (3 / 20))


def test_an_adder_never_lowers_the_limit():
    """Raising a low source used to shrink the scatter by more than it
    raised the mean: records at 0, 0.5 and -0.5 dB with predictions at -6
    and -6.5 lost 2.99 dB at P95/50 for 6 dB added. Then for sets, adders,
    weights and statistics at random."""
    names = ['flight'] * 3 + ['model'] * 2
    held = records([0.0, 0.5, -0.5, -6.0, -6.5])
    kwargs = {'coverage': 0.95, 'confidence': 0.5, 'sources': names}
    bare = ps.sourced_limit(held, **kwargs)
    np.testing.assert_allclose(bare.levels_db, 3.63, atol=0.01)
    raised = ps.sourced_limit(held, adder_db={'model': 6.0}, **kwargs)
    np.testing.assert_allclose(raised.levels_db - bare.levels_db, 6 * 2 / 5)
    stated = ps.sourced_limit(held, adder_db={'model': 6.0}, sigma_db=3.0,
                              **kwargs)
    assert any('3 dB was stated' in note for note in stated.notes)

    rng = np.random.default_rng(11)
    for _ in range(300):
        count = int(rng.integers(2, 9))
        names = [str(rng.choice(['a', 'b', 'c'])) for _ in range(count)]
        present = sorted(set(names))
        held = records(rng.normal(0.0, rng.uniform(0.1, 8.0), count))
        weight = ({n: float(rng.uniform(0.7, 1.4)) for n in present}
                  if rng.random() < 0.5 and count > 3 else None)
        options = [{'statistic': 'tolerance', 'coverage': 0.95,
                    'confidence': float(rng.choice([0.5, 0.9]))},
                   {'statistic': 'tolerance', 'sigma_db': 3.0},
                   {'statistic': 'mean_k', 'k': float(rng.uniform(0, 4))}]
        if weight is None:
            options.append({'statistic': 'envelope'})
        some = {n: float(rng.uniform(0, 10)) for n in present
                if rng.random() < 0.6}
        more = {n: some.get(n, 0.0) + float(rng.uniform(0, 5))
                for n in present}
        for each in options:
            a, b, c = (ps.sourced_limit(held, sources=names, weight=weight,
                                        adder_db=adder, **each).levels_db
                       for adder in (None, some, more))
            assert np.all(b >= a - 1e-9) and np.all(c >= b - 1e-9), each


def test_rounding_the_count_down_raises_the_factor_where_the_text_says():
    """At a coverage under half it does not, which the text says too."""
    for coverage, confidence in ((0.5, 0.5), (0.95, 0.5), (0.99, 0.9),
                                 (0.5, 0.9)):
        k = [tolerance_factor(n, coverage, confidence) for n in range(2, 31)]
        assert np.all(np.diff(k) <= 1e-9), (coverage, confidence)
    assert tolerance_factor(2, 0.3, 0.5) < tolerance_factor(30, 0.3, 0.5)
    said = ' '.join(ps.sourced_limit.__doc__.split())
    assert 'a coverage and a confidence of 50 percent or more' in said


def test_what_is_fitted_over_a_simulated_record_is_simulated():
    """One simulated record in the set marks the limit, each kind of fit
    and the specification it writes; hardware is said only of a set that
    is all hardware."""
    assert source_of([HARDWARE, None, SIM]) == SIM
    assert source_of([HARDWARE, HARDWARE]) == HARDWARE
    assert source_of([HARDWARE, None]) is None and source_of([]) is None

    def one(db, source, kind=Psd):
        f = np.array([20.0, 200.0, 2000.0])
        rows = np.full((1, 3), 10 ** (db / 10))
        made = (Psd(f, rows, ['1Z+'], ordinate_dim=DENSITY) if kind is Psd
                else Srs(f, rows, ['1Z+'], ordinate_dim='acceleration',
                          q=10.0))
        made.source = source
        return made

    for other in (SIM, HARDWARE, None):
        held = gather([one(0.0, HARDWARE), one(2.0, other)])
        limit = ps.sourced_limit(held, 'envelope', sources=['flight', 'model'],
                                 adder_db={'model': 5.0})
        assert held.source == limit.source == other
        for fit in (ps.plateau(limit), fit_envelope(limit),
                    ps.breakpoint_trade(limit).chosen):
            assert fit.specification(3.0).source == other
    shock = field_limit(gather([one(0.0, None, Srs), one(1.0, SIM, Srs)]),
                        'envelope')
    assert fit_envelope(shock).specification().source == SIM


def test_weights_enter_the_mean_the_scatter_and_the_count():
    held = records([0.0, 2.0, 4.0, 6.0])
    names = ['a', 'a', 'a', 'b']
    out = ps.sourced_limit(held, sources=names, weight={'b': 0.5})
    # by hand: mean 9/3.5; sum w = 3.5, sum w^2 = 3.25, so an effective
    # count of 3.77, read as 3
    mean = 9 / 3.5
    squares = mean ** 2 + (2 - mean) ** 2 + (4 - mean) ** 2 + 0.5 * (6 - mean) ** 2
    sigma = np.sqrt(squares / (3.5 - 3.25 / 3.5))
    np.testing.assert_allclose(out.mean_db, mean)
    np.testing.assert_allclose(out.levels_db, mean + 1.938 * sigma, atol=2e-3)
    assert any('effective count of 3.77' in note for note in out.notes)
    with pytest.raises(ValueError, match='no weight changes'):
        ps.sourced_limit(held, 'envelope', sources=names, weight={'b': 2.0})
    with pytest.raises(ValueError, match='effective count of 1'):
        ps.sourced_limit(held, sources=names, weight={'b': 100.0})
    # two records weighted 2 and 1: an effective count of 9/5
    with pytest.raises(ValueError, match='effective count of 1.80 .*add a record or a model '
                                         'source, state a scatter, or use equal weights'):
        ps.sourced_limit(records([1.0, 3.0]), sources=['a', 'b'], weight={'a': 2.0})
    with pytest.raises(ValueError, match='no record is from'):
        ps.sourced_limit(held, sources=names, adder_db={'c': 1.0})
    with pytest.raises(ValueError, match='positive number'):
        ps.sourced_limit(held, sources=names, weight={'b': 0.0})
    with pytest.raises(ValueError, match='zero or more'):
        ps.sourced_limit(held, sources=names, adder_db={'b': -3.0})
    with pytest.raises(ValueError, match='one for each'):
        ps.sourced_limit(held, sources=['a'])


# ---- steep segments -------------------------------------------------------------------------


def test_steep_segments_are_those_over_the_slope_either_way():
    """12, 13, 0 and -20 dB per octave, by hand: only the second and the last are over 12."""
    f = 100.0 * 2.0 ** np.arange(5)
    y = 10.0 ** (np.cumsum([0.0, 12.0, 13.0, 0.0, -20.0]) / 10.0)
    found = ps.steep_segments(f, y)
    assert [(low, high) for low, high, _slope in found] == [(200.0, 400.0), (800.0, 1600.0)]
    assert [slope for *_ends, slope in found] == pytest.approx([13.0, -20.0])
    assert ps.steep_segments(f, y, 20.0) == []
    for wrong in (0.0, -3.0, float('nan')):
        with pytest.raises(ValueError, match='above zero'):
            ps.steep_segments(f, y, wrong)


# ---- a workmanship floor --------------------------------------------------------------------


def by_hand(f, y, ff, fy, at):
    """The larger of the two tables at each frequency, the floor nowhere past its ends."""
    own, floor = (np.exp(np.interp(np.log(at), np.log(a), np.log(b)))
                  for a, b in ((f, y), (ff, fy)))
    return np.maximum(own, np.where((at >= ff[0]) & (at <= ff[-1]), floor, 0.0))


def test_the_published_floors_have_the_overall_levels_their_documents_give():
    """6.8 and 4.4 g rms, integrated here in closed form segment by segment."""
    for name, said in (('nasa_component', 6.8), ('gsfc_component', 6.8), ('nasa_heavy', 4.4),
                       ('gsfc_heavy', 4.4)):
        floor = ps.FLOORS[name]
        total = 0.0
        for a, b, p, q in zip(floor.frequencies[:-1], floor.frequencies[1:],
                              floor.levels_g[:-1], floor.levels_g[1:]):
            n = np.log(q / p) / np.log(b / a)
            total += (p * a * np.log(b / a) if abs(n + 1.0) < 1e-9 else
                      p * a / (n + 1.0) * ((b / a) ** (n + 1.0) - 1.0))
        assert np.sqrt(total) == pytest.approx(said, abs=0.06), name
        assert floor.reference


def test_a_profile_is_raised_to_the_larger_of_the_two_and_lowered_nowhere():
    f, y = [20.0, 100.0, 200.0, 2000.0], [0.001, 0.2, 0.2, 0.002]
    floor = ps.FLOORS['nasa_component']
    ff, fy = floor.frequencies, floor.levels_g
    out = ps.lift_to_floor(f, y, ff, fy)
    at = np.geomspace(20.0, 2000.0, 4001)
    got = np.exp(np.interp(np.log(at), np.log(out.frequencies), np.log(out.levels)))
    assert got == pytest.approx(by_hand(f, y, ff, fy, at), rel=1e-9)
    assert np.all(got >= np.exp(np.interp(np.log(at), np.log(f), np.log(y))) * (1 - 1e-12))
    # below and above the hump it is the floor's, and the two stretches end where they cross
    assert [(each['low'], each['high']) for each in out.bands] == [
        (20.0, pytest.approx(out.bands[0]['high'])), (pytest.approx(out.bands[1]['low']), 2000.0)]
    assert out.bands[0]['most_db'] == pytest.approx(10.0)
    # the areas against a fine sum of the raised curve and of its raised bands
    fine = np.geomspace(20.0, 2000.0, 400001)
    level = by_hand(f, y, ff, fy, fine)
    total = np.trapezoid(level, fine)
    under = np.exp(np.interp(np.log(fine), np.log(f), np.log(y))) < level * (1 - 1e-12)
    part = np.trapezoid(np.where(under, level, 0.0), fine)
    assert out.rms_after == pytest.approx(np.sqrt(total), rel=1e-6)
    assert out.share == pytest.approx(part / total, rel=1e-3)
    assert out.added_share == pytest.approx(1 - (out.rms_before / out.rms_after) ** 2)
    assert (out.beyond, out.unfloored) == ([], [])


def test_a_profile_over_the_floor_is_left_as_it_is():
    f, y = np.array([20.0, 90.0, 2000.0]), np.array([1.0, 3.0, 1.0])
    out = ps.lift_to_floor(f, y, [20.0, 2000.0], [0.01, 0.01])
    assert out.bands == [] and out.share == out.added_share == 0.0
    assert np.array_equal(out.frequencies, f) and np.array_equal(out.levels, y)


def test_a_floor_that_ends_inside_the_profile_steps_up_just_outside_its_end():
    f, y = [10.0, 3000.0], [0.001, 0.001]
    out = ps.lift_to_floor(f, y, [20.0, 2000.0], [0.01, 0.01])
    edge = 2.0 ** (1 / 24)
    assert out.frequencies == pytest.approx([10.0, 20.0 / edge, 20.0, 2000.0, 2000.0 * edge,
                                             3000.0])
    assert out.levels == pytest.approx([0.001, 0.001, 0.01, 0.01, 0.001, 0.001])
    assert out.unfloored == [(10.0, 20.0), (2000.0, 3000.0)]


def test_a_floor_past_the_profile_is_said_and_the_band_is_not_widened():
    out = ps.lift_to_floor([50.0, 1000.0], [0.001, 0.001], [20.0, 2000.0], [0.01, 0.01])
    assert (out.frequencies[0], out.frequencies[-1]) == (50.0, 1000.0)
    assert out.beyond == [(20.0, 50.0), (1000.0, 2000.0)]
    with pytest.raises(ValueError, match='shares no band'):
        ps.lift_to_floor([3000.0, 4000.0], [1.0, 1.0], [20.0, 2000.0], [0.01, 0.01])


def test_the_guide_claims_no_more_of_the_documents_than_was_read():
    from pathlib import Path

    from hertzforge.core import shock_environment

    guide = (Path(__file__).parents[1] / 'docs' / 'specify.md').read_text(encoding='utf-8')
    assert 'NASA-HDBK-7005 (6.1.1) gives those usual slopes, 0, 3 and 6.' in guide
    for said in (guide, ps.__doc__, shock_environment.__doc__):
        flat = ' '.join(said.split())
        assert 'and no most' not in flat and 'no published rule was found' not in flat


# ---- a tie goes one way on every machine ----------------------------------


@pytest.mark.parametrize('last_digit', [-1e-12, 0.0, 1e-12])
def test_a_tie_in_overshoot_goes_to_the_fewer_breakpoints(monkeypatch, last_digit):
    """Two profiles whose overshoot differs in its last digits differ on another machine the
    other way; what is kept may not."""
    made = ps._as_fit

    def tied(limit, points, *rest):
        fit = made(limit, points, *rest)
        return replace(fit, overshoot_db=5.0 + (last_digit if len(points) > 2 else 0.0))

    monkeypatch.setattr(ps, '_as_fit', tied)
    trade = ps.breakpoint_trade(limit_of([0.0, 9.0, 1.0, 7.0, 0.0]), 1.0, 4)
    assert [row.used for row in trade.rows] == [2, 2, 2]


@pytest.mark.parametrize('order', [1, -1])
def test_a_tie_does_not_depend_on_which_profile_comes_first(order):
    fits = [SimpleNamespace(overshoot_db=24.35015226125112, breakpoints=2),
            SimpleNamespace(overshoot_db=24.350152261251115, breakpoints=3)][::order]
    assert ps._simplest(fits).breakpoints == 2
    # a real difference is still the first thing read
    apart = [*fits, SimpleNamespace(overshoot_db=24.34, breakpoints=9)][::order]
    assert ps._simplest(apart).breakpoints == 9


@pytest.mark.parametrize('last_digit', [-1e-12, 1e-12])
def test_the_lowest_level_is_read_with_a_tolerance(last_digit):
    assert ps._lowest([(3.0, 0), (3.0 + last_digit, 1)]) == (3.0, 0)
    assert ps._lowest([(3.0 + last_digit, 1), (3.0, 0)]) == (3.0, 0)
    assert ps._lowest([(3.0, 0), (2.9, 1)]) == (2.9, 1)


@pytest.mark.parametrize('last_digit', [-1e-12, 0.0, 1e-12])
def test_a_breakpoint_added_at_a_tie_goes_to_the_low_end(last_digit):
    """Two humps alike: which is trimmed first is not the last digit's to say."""
    x = np.arange(9.0)
    y = np.array([0.0, 0.0, 9.0, 0.0, 0.0, 0.0, 9.0 + last_digit, 0.0, 0.0])
    points, _levels = fl.cover(x, y, 0.0, 3)
    assert points[1] == 2
