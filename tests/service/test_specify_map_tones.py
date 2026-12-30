"""Tones taken to a component by a map: the amplitude and the phase they have there, what the map does in the
width about each, and how they move the component against the axes of a test. Every tone, record and FRF
here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import component_map as cm
from hertzforge.core import map_tones as mt
from hertzforge.core.data import SIM, Specification
from hertzforge.core.environment import how_mapped, marks_of
from hertzforge.core.sine import LOG, SineSweepSpecification, SineTone
from hertzforge.core.tone_phase import phased, phases_told

from .specify_states import RECORD, ask, done, state
from .test_specify_frf_map import MADE, frf_of, held  # noqa: F401 (a fixture)
from .test_specify_map_history import bar  # noqa: F401 (a fixture)
from .test_specify_mimo import CONTROLS, FORCES, GAUGES, G, found, frfs_of

#: six forces at one frequency, in newtons
PUSH = np.array([3.0, 1.0j, -2.0, 1.5 + 1.0j, 0.5, -1.0j]) * 10.0


def true_at(p, dofs, f):
    """The bar's own motion under `PUSH`, frequencies by `dofs`, complex, in m/s²."""
    return frf_of(p, np.atleast_1d(np.asarray(f, dtype=float)), dofs, FORCES) @ PUSH * G


def tones_at(p, dofs, *frequencies, seconds=10.0):
    return SineSweepSpecification(
        [SineTone.dwell(f'Tone {k}', f, np.abs(a := true_at(p, dofs, f)[0]), seconds, phase=np.angle(a))
         for k, f in enumerate(frequencies, 1)], list(dofs), 'acceleration', 'm/s**2', 'from simulated data')


def mapped(p, source, name='Fine', **given):
    done(p, 'map_tones', source=source, map=name, **{**RECORD, **given})
    return p[last_step(p)['produced'][0]['name']]


def values(spec, dofs, tone=0):
    """The complex amplitudes of a tone at `dofs`, points by dofs."""
    at = [[str(each) for each in spec.response_dof].index(dof) for dof in dofs]
    each = spec.tones[tone]
    return (each.amplitude * np.exp(1j * each.phase))[:, at]


def last_step(p):
    return p[RECORD['derivation']].steps[-1]


def kept(p):
    return next(each for each in last_step(p)['quality'] if 'mapped_tones' in each)['mapped_tones']


def rigid(vectors, name='Hums'):
    """The rigid fixture with a tone that moves its interface by each of `vectors` along X, Y and Z."""
    p, _names = state('map')
    done(p, 'make_component_map', component='Box', region='Face', geometry='Fixture', keep=True,
         give='interface', bands='rigid', name='Six')
    dofs = p['Six'].inputs
    made = []
    for k, vector in enumerate(vectors, 1):
        x = np.array([np.asarray(vector, dtype=complex)['XYZ'.index(dof[-2])] for dof in dofs])
        made.append(SineTone.dwell(f'Tone {k}', 40.0 * k, np.abs(x), 5.0, phase=np.angle(x)))
    p.add(name, SineSweepSpecification(made, dofs, 'acceleration', 'm/s**2'))
    return p


def test_a_tone_has_the_true_amplitude_and_phase_at_the_component(bar):  # noqa: F811
    bar.add('Hums', tones_at(bar, GAUGES, 633.0, 1402.0))
    got = mapped(bar, 'Hums', width_percent=0.5)
    worst = 0.0
    for k, f in enumerate((633.0, 1402.0)):
        want = true_at(bar, CONTROLS, f)[0]
        off = np.abs(values(got, CONTROLS, k)[0] - want) / np.abs(want).max()
        worst = max(worst, float(off.max()))
    print('simulated: worst complex error over the largest amplitude', worst)
    # a conjugate would be of the order of the tone itself
    assert worst < 0.02
    assert how_mapped(got) == 'carried through a measured map 633 to 1402 Hz' and marks_of(got)['predicted']
    assert 'simulated data' in got.comment and got.ordinate_unit == 'm/s**2'


def test_a_drifting_tone_is_followed_along_its_range(bar):  # noqa: F811
    ends = np.array([500.0, 700.0])
    truth = true_at(bar, GAUGES, np.geomspace(*ends, 60))
    phase = np.unwrap(np.angle(truth), axis=0)
    rate = np.log2(ends[1] / ends[0]) / 59 * 60.0
    bar.add('Drift', SineSweepSpecification(
        [SineTone('Drift', 2.0, np.geomspace(*ends, 60), np.abs(truth), [LOG] * 59, [rate] * 59, phase)],
        GAUGES, 'acceleration', 'm/s**2'))
    got = mapped(bar, 'Drift', width_percent=0.5)
    (tone,) = got.tones
    want = true_at(bar, CONTROLS, tone.frequency)
    np.testing.assert_allclose(values(got, CONTROLS), want, atol=0.03 * np.abs(want).max())
    assert tone.start_time == 2.0 and tone.duration() == pytest.approx(59.0)
    # two ends alone would miss what the map does between them
    two = SineTone('Two', 0.0, ends, np.ones((2, len(GAUGES))), [LOG], [1.0])
    assert len(mt.through_tone(bar['Fine'], two, range(len(GAUGES))).frequency) > 15


def test_a_phase_that_passes_half_a_turn_is_followed_the_short_way(bar):  # noqa: F811
    """From 170 to -170 degrees is 20 degrees on, and not 340 back through zero."""
    ends = np.radians([170.0, -170.0])
    tone = SineTone('Turn', 0.0, [500.0, 600.0], np.ones((2, len(GAUGES))), [0], [10.0],
                    np.tile(ends[:, None], (1, len(GAUGES))))
    got = mt.through_tone(bar['Fine'], tone, range(len(GAUGES)))
    k = int(np.argmin(np.abs(got.frequency - 550.0)))
    part = (got.frequency[k] - 500.0) / 100.0
    matrix, _each = mt.matrix_about(mt.band_at(bar['Fine'], 550.0), float(got.frequency[k]), mt.WIDTH)
    want = matrix.sum(axis=1) * np.exp(1j * np.radians(170.0 + 20.0 * part))
    np.testing.assert_allclose(got.values[k], want, rtol=1e-6)


def test_the_map_is_averaged_over_the_width_and_its_spread_is_told(bar):  # noqa: F811
    """Noise on each line of the FRFs moves one line far and their mean less."""
    lines = np.arange(150.0, 3001.0, 2.0)
    dofs = [*GAUGES, *CONTROLS]
    clean = frf_of(bar, lines, dofs, FORCES)
    rng = np.random.default_rng(3)
    size = np.abs(clean[:, len(GAUGES):]).mean()
    noisy = clean.copy()
    noisy[:, len(GAUGES):] += 0.2 * size * (rng.normal(size=noisy[:, len(GAUGES):].shape)
                                            + 1j * rng.normal(size=noisy[:, len(GAUGES):].shape))
    bar.add('Noisy FRFs', frfs_of(lines, noisy, dofs, FORCES))
    done(bar, 'make_component_map', **{**MADE, 'frfs': 'Noisy FRFs', 'name': 'Noisy', 'bands': 'measured'})
    asked = (850.0, 900.0, 950.0, 1000.0, 1050.0, 1100.0)
    bar.add('Hums', tones_at(bar, GAUGES, *asked))
    want = np.array([true_at(bar, CONTROLS, f)[0] for f in asked])

    def off(width):
        got = mapped(bar, 'Hums', 'Noisy', width_percent=width)
        return np.sqrt(np.mean([np.abs(values(got, CONTROLS, k)[0] - want[k]) ** 2 for k in range(6)]))

    one = off(0.0)
    assert {each['lines'] for each in kept(bar)} == {1}
    wide = off(4.0)
    assert min(each['lines'] for each in kept(bar)) >= 15
    print('simulated: rms error by one line and over 4 %', one, wide)
    assert wide < 0.5 * one
    spread = [at['spread_db'] for each in kept(bar) for at in each['at']]
    assert all(low < 0.0 < high for low, high in spread) and max(high for _low, high in spread) > 1.0
    said = ask(bar, 'map_tones', source='Hums', map='Noisy', **RECORD)
    assert any('Spread of the Map over 2%' in column for view in said.views for column in
               view.get('columns', ()))


def test_the_mean_of_a_map_that_rises_along_a_line_is_its_value_at_the_tone():
    lines = np.array([100.0, 101.0, 102.5, 103.0, 106.0])
    band = {'lines': lines, 'matrix': (lines * (1.0 + 2.0j)).reshape(-1, 1, 1), 'route': 'measured'}
    for f in (101.3, 103.0, 105.5, 106.0):
        got, _each = mt.matrix_about(band, f, 0.02)
        assert got[0, 0] == pytest.approx(f * (1.0 + 2.0j), rel=1e-9)


def test_equal_tones_in_phase_in_three_axes_are_strongest_between_them():
    p = rigid([(2.0, 2.0, 2.0), (3.0, 3.0j, 0.0), (0.0, 0.0, 1.0)])
    got = mapped(p, 'Hums', 'Six')
    assert [str(each) for each in got.response_dof] == ['X+', 'Y+', 'Z+']
    np.testing.assert_allclose(got.tones[0].amplitude[0], [2.0] * 3, atol=1e-9)
    (one,), (two,), (three,) = (each['strongest'] for each in kept(p))
    assert one['largest'] == pytest.approx(2.0 * np.sqrt(3.0)) and one['over_the_axes_db'] == pytest.approx(
        4.771, abs=1e-3)
    np.testing.assert_allclose(one['direction'], np.full(3, 1.0 / np.sqrt(3.0)), atol=1e-9)
    # in quadrature it is a circle of the axis amplitude, and one axis alone is itself
    assert two['largest'] == pytest.approx(3.0) and three['largest'] == pytest.approx(1.0)
    (off,) = [each for each in found(last_step(p)) if each.kind == 'tone_off_the_axes']
    assert off.severity == 'look' and not off.person_only and off.details['facts']['tones'] == ['Tone 1']
    assert '4.8 dB' in off.details['sheet'] and '0.58 X, 0.58 Y, 0.58 Z' in off.details['sheet']


def test_the_ellipse_is_the_largest_over_the_cycle_whatever_the_phases():
    rng = np.random.default_rng(4)
    turn = np.exp(1j * np.linspace(0.0, 2.0 * np.pi, 20001))
    for _k in range(5):
        a = rng.normal(size=3) + 1j * rng.normal(size=3)
        path = np.real(a[None] * turn[:, None])
        size = np.linalg.norm(path, axis=1)
        got = mt.ellipse(a)
        assert (got.largest, got.across) == pytest.approx((size.max(), size.min()), rel=1e-6)
        along = path[size.argmax()] / size.max()
        assert abs(along @ got.direction) == pytest.approx(1.0, abs=1e-6)
    assert mt.ellipse((1.0, 1.0j, 0.0))[0::2] == pytest.approx((1.0, 1.0))


def test_a_tone_in_a_band_that_is_a_level_is_left_out_and_the_others_go_on(bar):  # noqa: F811
    done(bar, 'make_component_map', **{**MADE, 'frfs': 'Fine FRFs', 'name': 'Split', 'geometry': 'Bar',
                                       'bands': '150-1000: measured\n1000-3000: zone'})
    spec = tones_at(bar, GAUGES, 633.0, 1402.0)
    spec.tones.append(SineTone('Climb', 0.0, [900.0, 1100.0], np.ones((2, len(GAUGES))), [0], [20.0]))
    bar.add('Hums', spec)
    got = mapped(bar, 'Hums', 'Split')
    assert [each.name for each in got.tones] == ['Tone 1', 'Climb']
    assert got.tones[1].frequency[-1] <= 1000.0 and got.tones[1].duration() < 5.0
    (left,) = [each for each in found(last_step(bar)) if each.kind == 'tone_not_mapped']
    assert left.severity == 'look' and left.details['facts']['tones'] == ['Tone 2', 'Climb']
    assert '1402 Hz' in left.details['sheet'] and 'Climb from' in left.details['sheet']
    bar.add('High', tones_at(bar, GAUGES, 1402.0))
    said = ask(bar, 'map_tones', source='High', map='Split', **RECORD)
    assert said.kind == 'refused' and 'no tone is in a band that gives one' in said.said


def test_a_tone_in_no_band_is_told_from_one_that_is_a_level_and_the_top_line_is_mapped():
    link = cm.ComponentMap('points', ['1X+'], ['2X+'], [
        {'low': low, 'high': high, 'route': route, 'matrix': [[2.0]]}
        for low, high, route in ((10.0, 20.0, 'nearest'), (20.0, 200.0, 'rigid'), (300.0, 1000.0, 'direct'))])

    def carried(f):
        return mt.through_tone(link, SineTone.dwell('T', f, [1.0], 5.0), [0])
    top = carried(1000.0)
    assert np.abs(top.values) == pytest.approx(2.0) and top.routes == ['direct']
    assert carried(15.0) is carried(250.0) is carried(1500.0) is None
    (none,) = mt.left_out(link, 'Hums', [('Gap', (250.0, 250.0)), ('High', (1500.0, 1500.0))])
    assert 'no band' in none.details['sheet'] and 'level' not in none.details['sheet']
    (both,) = mt.left_out(link, 'Hums', [('Low', (15.0, 15.0)), ('Gap', (250.0, 250.0))])
    assert 'Low at 15 Hz, as the route of the map there gives a level' in both.details['sheet']
    assert 'Gap at 250 Hz, as the map has no band there' in both.details['sheet']


def test_what_the_tones_at_the_gauges_assumed_is_said(bar):  # noqa: F811
    spec = tones_at(bar, GAUGES, 633.0)
    spec.tones = [SineTone.dwell('Tone 1', 633.0, [2.0] * len(GAUGES), 5.0)]
    bar.add('Hums', phased(spec, [None], [None]))
    got = mapped(bar, 'Hums')
    kinds = {each.kind for each in found(last_step(bar))}
    assert {'tone_phase_assumed', 'tone_level_shared'} <= kinds
    assert 'Tone 1' not in phases_told(got)
    bar.add('Known', phased(tones_at(bar, GAUGES, 633.0), [10.0 * np.arange(len(GAUGES))], ['Flight']))
    assert 'Flight, through Fine' in phases_told(mapped(bar, 'Known'))['Tone 1']
    assert not {'tone_phase_assumed', 'tone_level_shared'} & {
        each.kind for each in found(last_step(bar))}


def test_the_tones_route_lays_the_mapped_tones_on_a_floor(bar):  # noqa: F811
    done(bar, 'new_environment', name='Service')
    done(bar, 'add_environment_event', environment='Service', event='Cruise', kind='random_and_tones',
         duration_s=60.0, occurrences=1)
    done(bar, 'start_derivation', environment='Service', event='Cruise', name='Floor')
    bar.add('Hums', phased(tones_at(bar, GAUGES, 633.0), [np.degrees(np.angle(
        true_at(bar, GAUGES, 633.0)[0] / true_at(bar, GAUGES, 633.0)[0, 0]))], ['Flight']))
    (tones,) = done(bar, 'map_tones', source='Hums', map='Fine', width_percent=0.5, derivation='Floor')
    got = bar[tones]
    at = [str(each) for each in got.response_dof]
    f = np.arange(20.0, 2001.0, 5.0)
    held_at = np.zeros((len(at), len(at), f.size), dtype=complex)
    held_at[range(len(at)), range(len(at))] = 0.01
    pairs = [(i, j) for i in range(len(at)) for j in range(len(at))]
    floor = Specification(f, np.array([held_at[i, j] for i, j in pairs]), [at[i] for i, _j in pairs],
                          [at[j] for _i, j in pairs], ordinate_dim='acceleration**2/frequency')
    floor.source = SIM
    bar.add('Shaped', floor)
    done(bar, 'mixed_specification', floor='Shaped', tones=tones, derivation='Floor')
    laid = next(obj for name, obj in bar.items() if name.startswith('Mixed Specification')
                and type(obj).__name__ == 'SineSweepSpecification')
    want = true_at(bar, CONTROLS, 633.0)[0]
    have = values(laid, CONTROLS)[0]
    np.testing.assert_allclose(np.abs(have), np.abs(want), rtol=0.03)
    # the phase between the controls is the event's, from the first control on
    np.testing.assert_allclose(np.angle(have / have[0] / (want / want[0])), 0.0, atol=0.05)


def test_the_sine_route_limits_and_shapes_a_mapped_tone_that_drifts(bar):  # noqa: F811
    done(bar, 'new_environment', name='Service')
    done(bar, 'add_environment_event', environment='Service', event='Run Up', kind='sine', duration_s=30.0,
         occurrences=2)
    done(bar, 'start_derivation', environment='Service', event='Run Up', name='Sweep')
    ends = np.geomspace(500.0, 700.0, 60)
    truth = true_at(bar, GAUGES, ends)
    rate = float(np.log2(1.4)) / 59 * 60.0
    bar.add('Drift', SineSweepSpecification(
        [SineTone('Drift', 0.0, ends, np.abs(truth), [LOG] * 59, [rate] * 59,
                  np.unwrap(np.angle(truth), axis=0))], GAUGES, 'acceleration', 'm/s**2'))
    (tones,) = done(bar, 'map_tones', source='Drift', map='Fine', width_percent=0.5, derivation='Sweep')
    (limit,) = done(bar, 'limit_sines', source=tones, statistic='envelope', derivation='Sweep')
    f = np.asarray(bar[limit].abscissa)
    want = np.abs(true_at(bar, CONTROLS, f)).max(axis=1)
    np.testing.assert_allclose(np.abs(np.atleast_2d(bar[limit].ordinate)).max(axis=0), want, rtol=0.06)
    (profile,) = done(bar, 'shape_sine', limit=limit, dof='6Z+', derivation='Sweep')
    shaped = np.interp(f, bar[profile].abscissa, np.abs(np.atleast_2d(bar[profile].ordinate))[0])
    # as low as the limit allows, and not under it
    assert shaped.min() > 0.0 and np.all(shaped >= 0.98 * want)
