"""The swept sine arithmetic against hand calculations."""

import numpy as np
import pytest

from hertzforge.core import sine_environment as sn
from hertzforge.core.field_limit import field_limit
from hertzforge.core.sine import SineLevel
from hertzforge.core.sine_profile import acceleration, displacement, velocity

G = 9.80665
INCH = 0.0254


def table(f, a, unit='acceleration', dof='101Z+'):
    return SineLevel(np.asarray(f, float), [np.asarray(a, float)], response_dof=[dof],
                     ordinate_dim=unit)


def test_a_displacement_under_an_acceleration_crosses_where_the_hand_form_says():
    # 0.20 in peak to peak below 2 g: f = sqrt(2 / (0.0511 * 0.20)) = 13.99 Hz
    made = sn.drawn([displacement(0.20, 'in', 'peak to peak', start=5.0),
                     acceleration(2.0, 'g', end=500.0)], [5.0, 500.0], [0.1, 0.1])
    assert made.crossovers() == [pytest.approx(np.sqrt(2.0 / (0.0511 * 0.20)), rel=1e-3)]
    assert made.at(5.0) == pytest.approx(0.0511 * 0.20 * 25.0 * G, rel=1e-3)
    assert made.at(100.0) == pytest.approx(2.0 * G)


def test_three_quantities_cross_at_velocity_over_displacement_and_acceleration_over_velocity():
    # 0.1 in peak, 6 in/s peak, 3 g peak
    made = sn.drawn([displacement(0.1, 'in', 'peak', start=5.0), velocity(6.0, 'in/s'),
                     acceleration(3.0, 'g', end=1000.0)], [5.0, 1000.0], [1e-3, 1e-3])
    assert made.crossovers() == [pytest.approx(6.0 / 0.1 / (2 * np.pi)),
                                 pytest.approx(3.0 * G / (6.0 * INCH) / (2 * np.pi))]
    peaks = made.peaks()
    assert peaks['displacement'] == pytest.approx(0.1 * INCH)
    assert peaks['velocity'] == pytest.approx(6.0 * INCH)
    assert peaks['acceleration'] == pytest.approx(3.0 * G)


def test_the_tightest_profile_is_the_profile_a_limit_was_drawn_from():
    f = np.geomspace(5.0, 1000.0, 300)
    drawn = sn.drawn([displacement(0.1, 'in', 'peak', start=5.0), velocity(6.0, 'in/s'),
                      acceleration(3.0, 'g', end=1000.0)], [5.0, 1000.0], [1e-3, 1e-3])
    found = sn.tightest(f, drawn.at(f))
    assert [each['quantity'] for each in found.segments] == ['displacement', 'velocity',
                                                             'acceleration']
    assert found.crossovers() == pytest.approx(drawn.crossovers(), rel=1e-6)


def test_the_tightest_profile_is_nowhere_under_a_rough_limit_and_touches_it():
    rng = np.random.default_rng(3)
    f = np.geomspace(5.0, 2000.0, 200)
    for quantities in (('displacement', 'velocity', 'acceleration'),
                       ('displacement', 'acceleration'), ('acceleration',)):
        a = np.exp(np.cumsum(rng.normal(0.03, 0.2, f.size)))
        made = sn.tightest(f, a, quantities)
        over = made.at(f) / a
        assert over.min() >= 1.0 - 1e-9
        for each in made.segments:
            inside = (f >= each['low_hz'] * (1 - 1e-9)) & (f <= each['high_hz'] * (1 + 1e-9))
            # lowered at all, its level would be under the limit at a line, wherever that stands
            top = np.max(a / (2 * np.pi * f) ** {'displacement': 2, 'velocity': 1,
                                                 'acceleration': 0}[each['quantity']])
            assert each['level'] == pytest.approx(top) and inside.any()


def test_segments_that_do_not_hold_the_limit_are_refused_with_where():
    with pytest.raises(ValueError, match=r'6\.02 dB under the limit at'):
        sn.drawn([acceleration(1.0, 'g', start=5.0, end=100.0)], [5.0, 100.0], [2 * G, 2 * G])


def test_segments_that_step_are_refused():
    with pytest.raises(ValueError):
        sn.drawn([acceleration(1.0, 'g', start=5.0, end=50.0),
                  acceleration(2.0, 'g', end=100.0)], [5.0, 100.0], [0.1, 0.1])


def test_a_response_limit_through_one_mode_gives_the_depth_worked_by_hand():
    # one mode, 100 Hz at Q = 10, on a base: abs(H(fn)) = sqrt(1 + Q**2) = 10.0499.
    # 5 g of input and 10 g allowed: 10 / 10.0499 = 0.99504 g, 20 log10(5 / 0.99504) = 14.02 dB
    f = np.arange(10.0, 1000.0, 0.25)
    r, q = f / 100.0, 10.0
    h = (1 + 1j * r / q) / (1 - r ** 2 + 1j * r / q)
    flat = sn.Profile(np.array([10.0, 900.0]), np.array([5 * G, 5 * G]))
    made = sn.notch_to_response(flat, f, h, 10.0 * G)
    (notch,) = made.notches
    assert made.at(100.0) == pytest.approx(0.99504 * G, rel=1e-4)
    assert notch['deepest_db'] == pytest.approx(14.02, abs=0.02)
    assert notch['deepest_hz'] == pytest.approx(100.0, abs=1.0)
    # its edges: abs(H) = 2, r**2 from 4 (1 - r**2)**2 + 4 r**2 / Q**2 = 1 + r**2 / Q**2
    roots = np.roots([4.0, -8.0 + 3.0 / q ** 2, 3.0])
    assert [notch['low_hz'], notch['high_hz']] == pytest.approx(
        sorted(100.0 * np.sqrt(roots)), rel=2e-3)
    assert np.max(made.at(f[f <= 900]) * np.abs(h[f <= 900])) <= 10.0 * G * (1 + 1e-6)


def test_two_modes_over_a_limit_are_two_notches():
    f = np.arange(10.0, 1000.0, 0.5)
    h = 1 + sum(9.0 * np.exp(-((f - at) / 5.0) ** 2) for at in (100.0, 400.0))
    made = sn.notch_to_response(sn.Profile(np.array([10.0, 900.0]), np.array([1.0, 1.0])),
                                f, h, 2.0)
    assert [round(each['deepest_hz']) for each in made.notches] == [100, 400]


def test_a_notch_by_hand_has_the_floor_and_the_sides_typed():
    flat = sn.Profile(np.array([10.0, 1000.0]), np.array([2.0, 2.0]))
    made = sn.notch_by_hand(flat, 100.0, 20.0, 12.0, 24.0)
    assert made.at([90.0, 100.0, 110.0]) == pytest.approx([2.0 * 10 ** -0.6] * 3)
    # 12 dB at 24 dB per octave is half an octave a side
    (notch,) = made.notches
    assert [notch['low_hz'], notch['high_hz']] == pytest.approx([90 / 2 ** .5, 110 * 2 ** .5])
    assert made.at([60.0, 160.0]) == pytest.approx([2.0, 2.0])


def test_a_notch_that_lowers_nothing_is_refused():
    flat = sn.Profile(np.array([10.0, 1000.0]), np.array([2.0, 2.0]))
    with pytest.raises(ValueError, match='nothing is notched'):
        sn.notch_to_response(flat, [10.0, 1000.0], [1.0, 1.0], 3.0)


def test_a_pass_takes_its_octaves_over_the_rate():
    # 5 to 500 Hz is 6.644 octaves: 398.6 s at 1 octave a minute
    assert sn.sweep_seconds((5.0, 500.0), 1.0, 'log') == pytest.approx(398.63, abs=0.01)
    assert sn.sweep_seconds((5.0, 500.0), 2.0, 'linear') == pytest.approx(247.5)


@pytest.mark.parametrize('law, rate', [('log', 2.0), ('linear', 3.0)])
@pytest.mark.parametrize('descending', [False, True])
def test_the_tone_follows_the_profile_and_takes_the_time_of_a_pass(law, rate, descending):
    made = sn.notch_by_hand(sn.drawn([displacement(0.2, 'in', 'peak to peak', start=5.0),
                                      acceleration(2.0, 'g', end=500.0)], [5, 500], [.1, .1]),
                            100.0, 10.0, 10.0)
    spec = sn.sweep(made, ['1Z+', '2Z+'], rate, law=law, descending=descending, alarm_db=1.5,
                    abort_db=3.0)
    (tone,) = spec.tones
    assert tone.duration() == pytest.approx(sn.sweep_seconds(made.band, rate, law))
    f = np.geomspace(5.0, 500.0, 997)
    assert np.max(np.abs(tone.target(f)[:, 1] / made.at(f) - 1.0)) < 0.0125
    assert tone.limits['abort_upper'] / tone.amplitude == pytest.approx(10 ** (3 / 20))


def test_an_amplitude_in_displacement_or_velocity_is_read_as_the_acceleration_it_is():
    (x,) = sn.curves_of(table([10.0, 20.0], [1e-3, 1e-3], 'length'), 'Table')
    assert x.level == pytest.approx([(20 * np.pi) ** 2 * 1e-3, (40 * np.pi) ** 2 * 1e-3])
    (v,) = sn.curves_of(table([10.0, 20.0], [0.1, 0.1], 'velocity'), 'Table')
    assert v.level == pytest.approx([2 * np.pi, 4 * np.pi])


def test_several_sources_are_read_on_the_band_they_share_and_a_peak_between_lines_is_kept():
    f = np.arange(5.0, 400.0, 0.1)
    peak = 1.0 + 9.0 / (1.0 + ((f - 87.35) / 0.3) ** 2)
    held = sn.gather([*sn.curves_of(table(f, peak), 'Tracked'),
                      *sn.curves_of(table([10.0, 1000.0], [2.0, 2.0]), 'Table')])
    assert (held.frequencies[0], held.frequencies[-1]) == pytest.approx((10.0, f[-1]))
    limit = field_limit(held, 'envelope')
    inside = (f >= 10.0)
    assert np.all(sn.between(f[inside], limit.frequencies, limit.levels)
                  >= np.maximum(peak[inside], 2.0) * (1 - 1e-9))
    assert held.db_scale == 20.0


def test_the_mean_plus_k_sigma_is_in_decibels_of_amplitude():
    # 1 and 4 m/s2: mean 6.0206 dB, deviation 8.5144 dB, one deviation over: 10**(14.535/20)
    held = sn.gather([*sn.curves_of(table([10.0, 100.0], [1.0, 1.0]), 'A'),
                      *sn.curves_of(table([10.0, 100.0], [4.0, 4.0]), 'B')])
    assert field_limit(held, 'mean_k', k=1.0).levels == pytest.approx(5.330, rel=1e-3)


def test_sources_that_share_no_band_are_refused():
    with pytest.raises(ValueError, match='no band in common'):
        sn.gather([*sn.curves_of(table([10.0, 20.0], [1.0, 1.0]), 'A'),
                   *sn.curves_of(table([30.0, 40.0], [1.0, 1.0]), 'B')])


def largest(curves, at):
    """The most of the curves at each frequency, each read on its own lines."""
    return np.max([sn.between(at, c.frequency, c.level) for c in curves], axis=0)


def drawn_curve(rng, low, high, label):
    """A curve of random lines: a coarse table or a fine sweep, with peaks and steep drops."""
    count = int(rng.choice([2, 5, 40, 400]))
    f = np.unique(np.r_[low, high, np.exp(rng.uniform(np.log(low), np.log(high), count))])
    a = 10.0 ** rng.uniform(-4.0, 2.0, f.size) if rng.random() < 0.5 else (
        1.0 + 50.0 / (1.0 + ((f - rng.uniform(low, high)) / rng.uniform(0.01, 5.0)) ** 2))
    return sn.SineCurve(f, a, label)


@pytest.mark.parametrize('seed', range(40))
def test_an_envelope_is_the_largest_of_its_curves_at_every_frequency(seed):
    rng = np.random.default_rng(seed)
    curves = [drawn_curve(rng, rng.uniform(5.0, 12.0), rng.uniform(180.0, 500.0), f'C{k}')
              for k in range(int(rng.integers(1, 5)))]
    held = sn.gather(curves)
    limit = field_limit(held, 'envelope')
    low, high = held.frequencies[[0, -1]]
    at = np.unique(np.clip(np.r_[np.geomspace(low, high, 20011),
                                 *[c.frequency for c in curves], limit.frequencies], low, high))
    ratio = sn.between(at, limit.frequencies, limit.levels) / largest(curves, at)
    assert np.max(np.abs(20 * np.log10(ratio))) < 1e-6


@pytest.mark.parametrize('seed', range(20))
def test_a_statistic_between_lines_is_that_of_the_curves_there(seed):
    rng = np.random.default_rng(100 + seed)
    curves = [drawn_curve(rng, 10.0, 300.0, f'C{k}') for k in range(int(rng.integers(2, 6)))]
    limit = field_limit(sn.gather(curves), 'mean_k', k=2.0)
    at = np.geomspace(10.0, 300.0, 5003)
    rows = np.array([20 * np.log10(sn.between(at, c.frequency, c.level)) for c in curves])
    said = rows.mean(axis=0) + 2.0 * rows.std(axis=0, ddof=1)
    over = 20 * np.log10(sn.between(at, limit.frequencies, limit.levels)) - said
    assert np.max(np.abs(over)) < 2.0 * 2.0 * sn.BETWEEN_DB + 1e-9


@pytest.mark.parametrize('q', [10.0, 20.0, 50.0])
def test_a_smooth_resonance_is_not_raised_by_the_lines_of_the_limit(q):
    f = np.geomspace(20.0, 2000.0, 400)
    r = f / 211.0
    a = 10.0 * np.sqrt((1 + (r / q) ** 2) / ((1 - r ** 2) ** 2 + (r / q) ** 2))
    (curve,) = sn.curves_of(table(f, a), 'Tracked')
    limit = field_limit(sn.gather([curve]), 'envelope')
    at = np.geomspace(20.0, 2000.0, 30011)
    over = 20 * np.log10(sn.between(at, limit.frequencies, limit.levels)
                         / sn.between(at, f, a))
    assert np.max(np.abs(over)) < 1e-6


def test_an_adder_moves_where_one_curve_passes_another():
    a = sn.SineCurve(np.array([10.0, 1000.0]), np.array([1.0, 100.0]), 'A')
    b = sn.SineCurve(np.array([10.0, 1000.0]), np.array([100.0, 1.0]), 'B')
    held = sn.gather([a, b], adder_db=[6.0, 0.0])
    cross = 100.0 * 10.0 ** (-6.0 / 40.0)
    assert np.min(np.abs(held.frequencies / cross - 1.0)) < 1e-9


def test_a_curve_short_of_the_band_is_named_with_what_it_covers():
    a = sn.SineCurve(np.array([10.0, 1000.0]), np.array([1.0, 1.0]), 'A')
    b = sn.SineCurve(np.array([20.0, 500.0]), np.array([1.0, 1.0]), 'B')
    assert sn.short_of([a, b]) == [('B', 20.0, 500.0, 10.0, 1000.0)]
    assert sn.short_of([a, b], (30.0, 400.0)) == []
    assert sn.short_of([a, b], (5.0, 400.0)) == [('A', 10.0, 400.0, 5.0, 400.0),
                                                 ('B', 20.0, 400.0, 5.0, 400.0)]
    held = sn.gather([a, b], (5.0, 400.0))
    assert held.frequencies[[0, -1]] == pytest.approx([20.0, 400.0])
    with pytest.raises(ValueError, match='no source'):
        sn.gather([a, b], (600.0, 900.0))


def test_lines_missing_inside_a_curve_are_said():
    f = np.arange(10.0, 21.0)
    a = np.ones(11)
    a[4:7] = np.nan
    (curve,) = sn.curves_of(table(f, a), 'Tracked')
    assert curve.holes == [(13.0, 17.0)]


def flat(low=5.0, high=2000.0, level=20.0):
    return sn.Profile(np.array([low, high]), np.array([level, level]))


def test_a_notch_lowers_nothing_where_the_function_has_no_lines():
    made = sn.notch_to_response(flat(), [100.0, 200.0, 300.0, 500.0], [10.0, 1.0, 1.0, 1.0], 20.0)
    assert made.at([5.0, 20.0, 99.9]) == pytest.approx([20.0, 20.0, 20.0])
    assert made.at([100.0]) == pytest.approx([2.0])
    assert made.notches[0]['unjudged_hz'] == [[5.0, 100.0], [500.0, 2000.0]]
    assert made.notches[0]['steps_hz'] == [100.0]
    # and none inside a hole of the function either
    held = sn.notch_to_response(flat(), [5.0, 100.0, 150.0, 200.0, 2000.0],
                                [1.0, 10.0, np.nan, 1.0, 1.0], 20.0)
    assert held.at([110.0, 150.0]) == pytest.approx([20.0, 20.0])
    assert held.notches[0]['unjudged_hz'] == [[100.0, 200.0]]


def test_a_line_equal_to_the_ceiling_stays():
    made = sn._least(flat(), np.array([100.0, 200.0, 300.0, 500.0]),
                     np.array([2.0, 20.0, 5.0, 20.0]))
    assert made.at([200.0]) == pytest.approx([20.0])


@pytest.mark.parametrize('seed', range(40))
def test_a_notch_is_the_least_of_the_two_and_never_raises(seed):
    rng = np.random.default_rng(seed)
    before = sn.Profile(np.array([5.0, 14.0, 80.0, 2000.0]), 10.0 ** rng.uniform(0, 2, 4))
    f = np.unique(np.exp(rng.uniform(np.log(2.0), np.log(3000.0), int(rng.integers(2, 60)))))
    gain = 10.0 ** rng.uniform(-1.0, 2.0, f.size)
    limit = 10.0
    # some lines give the limit exactly
    tie = rng.random(f.size) < 0.3
    inside = (f > 5.0) & (f < 2000.0)
    gain[tie & inside] = limit / before.at(f[tie & inside])
    try:
        made = sn.notch_to_response(before, f, gain, limit)
    except ValueError:
        return
    at = np.geomspace(5.0, 2000.0, 20011)
    want = before.at(at)
    judged = (at >= f[0]) & (at <= f[-1])
    want[judged] = np.minimum(want[judged], sn.between(at[judged], f, limit / gain))
    near = (np.abs(at / f[0] - 1.0) < 2 * sn.STEP) | (np.abs(at / f[-1] - 1.0) < 2 * sn.STEP)
    assert made.at(at)[~near] == pytest.approx(want[~near], rel=1e-9)
    assert np.all(made.at(at) <= before.at(at) * (1 + 1e-9))


def test_a_line_that_is_no_number_among_close_lines_raises_nothing_beside_it():
    f = 1000.0 * (1.0 + 1e-5 * np.arange(101))
    gain = np.full(101, 10.0)
    gain[50] = np.nan
    made = sn.notch_to_response(flat(), f, gain, 20.0)
    assert made.at(f[np.arange(101) != 50]) == pytest.approx(np.full(100, 2.0))
    assert made.at([f[50]]) == pytest.approx([20.0])


@pytest.mark.parametrize('law', ['log', 'linear'])
@pytest.mark.parametrize('slope', [2.0, 1.0, -1.0, 4.0, -6.0, 0.3, 12.0])
def test_the_tone_is_within_the_accuracy_stated_everywhere_on_the_sweep(law, slope):
    high = 2000.0 if abs(slope) < 5.0 else 40.0
    profile = sn.Profile(np.array([5.0, high]), np.array([1.0, (high / 5.0) ** slope]))
    tone, = sn.sweep(profile, ['1Z+'], 2.0, law=law).tones
    axis = np.log if law == 'log' else np.asarray
    f = np.geomspace(5.0, high, 200001)
    a = np.interp(axis(f), axis(tone.frequency), np.asarray(tone.amplitude)[:, 0])
    assert np.max(np.abs(a / profile.at(f) - 1.0)) <= sn.ACCURACY * (1 + 1e-6)
