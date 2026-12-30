"""An allowance for the error of a map: what is shown of that error, what an allowance does to each
kind of level, its rung of the ladder, and the one look at an error nobody allowed for. Every matrix
here is simulated, and the numbers are worked by hand."""

from __future__ import annotations

import copy

import numpy as np
import pytest

from hertzforge import Project, TimeHistory
from hertzforge.core import component_map as cm
from hertzforge.core import expansion_allowance as ea
from hertzforge.core.author import SpecificationDraft
from hertzforge.core.data import HARDWARE
from hertzforge.core.sine import LINEAR, LOG, SineSweepSpecification, SineTone
from hertzforge.core.specify_findings import KINDS, severity_of

from .specify_states import RECORD, ask, done, state
from .test_specify_component_map import matrix
from .test_specify_single_axis import (  # noqa: F401  (two fixtures)
    _flown,
    derivation,
    flown,
    single,
    still_open,
    taken,
)

ADD = 'add_expansion_allowance'
KIND = 'expansion_not_allowed_for'
BASIS = {'basis': 'As the error of the check', 'keep': True}
#: 10 log10 of two
TWICE = 10.0 * np.log10(2.0)


def checked(p, name='Map', worst=5.0, median=2.0, allowed=3.0, low=20.0, high=200.0):
    """A check of a map against a lab test, as Check Map holds one, with these errors."""
    p[name].add_check({
        'with': {'name': 'Bench', 'sha256': 'a' * 64}, 'fitted_on': None, 'allowed_db': allowed,
        'status': 'failed' if worst > allowed else 'passed', 'verdict': 'By hand', 'rests_on': 'By hand',
        'own_data': False, 'chosen_on_it': False, 'points': ['4Z+'], 'levels': [], 'rigid': [],
        'chosen': {'by': 'person'}, 'bands': [
            {'low': low, 'high': high, 'route': 'rigid', 'holds': worst <= allowed,
             'worst_db': worst, 'worst_point': '4Z+', 'median_db': median}]})


def table(said, title):
    view = next(each for each in said.views if each.get('title') == title)
    return [dict(zip(view['columns'], row, strict=True)) for row in view['rows']]


def along(p, axis='Z'):
    """A limit of one axis of the component, and the derivation it is in."""
    single(p, axes=axis)
    where = {'derivation': derivation(p, axis)}
    sources = list(taken(p, axis).values())
    (limit,) = done(p, 'combine_sources', source=sources[0], more=sources[1], statistic='envelope',
                    keep=True, **where)
    (profile,) = done(p, 'shape_profile', limit=limit, max_breakpoints=5, keep=True, **where)
    return profile, where


def looks(p, axis='Z'):
    return [each for each in still_open(p, axis) if each.kind == KIND]


# ---- what is typed ------------------------------------------------------------------------------


def test_what_is_typed_is_one_number_or_a_band_to_a_line():
    assert ea.typed('3') == ea.typed(' 3 dB ') == [{'low': 0.0, 'high': None, 'decibels': 3.0}]
    held = ea.typed('100-200: 6\n20 to 100 Hz: 3 dB')
    assert [tuple(each.values()) for each in held] == [(20.0, 100.0, 3.0), (100.0, 200.0, 6.0)]
    np.testing.assert_allclose(ea.decibels_at(held, [10.0, 50.0, 100.0, 150.0, 300.0]), [0, 3, 6, 6, 0])
    # the least anywhere in a band is what is held against its error
    assert ea.least_in(held, 50.0, 150.0) == 3.0 and ea.least_in(held, 10.0, 50.0) == 0.0


@pytest.mark.parametrize('typed, said', [
    ('some', 'is not an allowance'), ('-3', 'from 0 to 40 dB'), ('100-20: 3', 'lower frequency'),
    ('20-100: 3\n50-200: 4', 'overlap'), ('3; 20-100: 4', 'one number'), ('nan', 'from 0 to 40')])
def test_what_is_no_allowance_is_refused_in_words(typed, said):
    with pytest.raises(ValueError, match=said):
        ea.typed(typed)


# ---- on each kind of level ----------------------------------------------------------------------


def test_a_matrix_is_raised_whole_and_keeps_its_coherence_and_phase():
    from hertzforge import Specification

    p, _names = state('map')
    data = p['Table']
    p.add('Reference', Specification(
        data.abscissa, data.ordinate, response_dof=data.response_dof, reference_dof=data.reference_dof,
        ordinate_dim=data.ordinate_dim))
    was, _dofs = matrix(p, 'Reference')
    for typed, at in (('3', slice(None)), ('100-200: 3', p['Reference'].abscissa >= 100.0)):
        (name,) = done(p, ADD, specification='Reference', allowance=typed, **BASIS)
        now, _dofs = matrix(p, name)
        up = np.ones(len(was))
        up[at] = 10.0 ** 0.3
        # every term, each cross term with its phase, by the one factor of its line
        np.testing.assert_allclose(now, was * up[:, None, None], rtol=1e-12)


def test_a_profile_raised_by_band_is_under_what_was_asked_nowhere(flown):  # noqa: F811
    profile, _where = along(flown)
    (name,) = done(flown, ADD, specification=profile, allowance='60-120: 6', **BASIS)
    f = np.geomspace(20.0, 200.0, 4001)

    def level(which):
        spec = flown[which]
        return np.interp(np.log(f), np.log(spec.abscissa), 10.0 * np.log10(np.real(spec.ordinate[0])))
    up = level(name) - level(profile)
    inside, out = (f >= 60.0) & (f <= 120.0), (f < 60.0 * 0.989) | (f > 120.0 * 1.011)
    np.testing.assert_allclose(up[inside], 6.0, atol=1e-6)
    np.testing.assert_allclose(up[out], 0.0, atol=1e-6)


def history(n=8192, rate=1024.0):
    t = np.arange(n) / rate
    out = TimeHistory(t, np.array([np.sin(2 * np.pi * 40.0 * t), np.sin(2 * np.pi * 200.0 * t)]),
                      response_dof=['1Z+', '2Z+'], ordinate_dim='acceleration')
    out.source = HARDWARE
    return out


def test_a_time_history_is_raised_in_amplitude_and_its_shock_response_with_it():
    p = Project('Histories')
    p.add('Run', history())
    (name,) = done(p, ADD, specification='Run', allowance=f'{2 * TWICE}', **BASIS)
    # 6.02 dB is twice the amplitude, at every sample
    np.testing.assert_allclose(p[name].ordinate, 2.0 * np.asarray(p['Run'].ordinate), rtol=1e-12)
    was, now = (p[p.compute_srs(each)] for each in ('Run', name))
    np.testing.assert_allclose(now.ordinate, 2.0 * np.asarray(was.ordinate), rtol=1e-9)


def test_what_no_allowance_goes_on_is_refused_with_what_to_do():
    p = Project('Histories')
    p.add('Run', history())
    said = ask(p, ADD, specification=p.compute_srs('Run'), allowance='3', **BASIS).said
    assert 'use Add Expansion Allowance on the mapped time history, before the later steps' in said


def test_a_time_history_raised_by_band_is_raised_there_and_nowhere_else():
    p = Project('Histories')
    p.add('Run', history())
    (name,) = done(p, ADD, specification='Run', allowance=f'100-400: {2 * TWICE}', **BASIS)
    clear = slice(2000, -2000)
    low, high = (np.asarray(p[name].ordinate[k])[clear] / 1.0 for k in range(2))
    was = [np.asarray(p['Run'].ordinate[k])[clear] for k in range(2)]
    np.testing.assert_allclose(low, was[0], atol=2e-3)
    # in phase with what it was, sample by sample
    np.testing.assert_allclose(high, 2.0 * was[1], atol=4e-3)


def test_what_is_masked_of_one_channel_is_no_gap_in_another():
    run = history()
    run.ordinate[0, 3000:5000] = np.nan
    raised, _how = ea.on_history(run, ea.typed(f'100-400: {2 * TWICE}'))
    assert np.isnan(raised.ordinate[0, 3000:5000]).all()
    np.testing.assert_allclose(raised.ordinate[1, 3200:4800], 2.0 * run.ordinate[1, 3200:4800], atol=4e-3)


def test_tones_are_raised_at_their_own_frequencies_and_keep_their_phases():
    p = Project('Tones')
    tones = SineSweepSpecification(
        [SineTone.dwell('Low', 40.0, np.array([1.0, 2.0]), 10.0),
         SineTone.dwell('High', 150.0, np.array([3.0, 4.0]), 10.0)], ['1Z+', '2Z+'], 'acceleration', 'm/s**2')
    tones.tones[1].phase[:] = 0.7
    p.add('Hums', tones)
    (name,) = done(p, ADD, specification='Hums', allowance=f'100-200: {2 * TWICE}', **BASIS)
    low, high = p[name].tones
    np.testing.assert_allclose(low.amplitude, np.tile([1.0, 2.0], (len(low.frequency), 1)))
    np.testing.assert_allclose(high.amplitude, np.tile([6.0, 8.0], (len(high.frequency), 1)))
    np.testing.assert_allclose(high.phase, 0.7)


@pytest.mark.parametrize('typed, up', [
    ('50-500: 20', [(20.0, 49.0, 1.0), (50.0, 500.0, 10.0), (506.0, 2000.0, 1.0)]),
    ('20-50: 20', [(20.0, 50.0, 10.0), (51.0, 2000.0, 1.0)]),
    ('10-20: 20\n1000-3000: 20', [(20.0, 989.0, 1.0), (1000.0, 2000.0, 10.0)])])
@pytest.mark.parametrize('down', [False, True])
@pytest.mark.parametrize('law, rate', [(LINEAR, 100.0), (LOG, 2.0)])
def test_a_tone_that_sweeps_through_a_band_is_raised_in_all_of_it_and_nowhere_else(typed, up, down, law, rate):
    """One segment from 20 to 2000 Hz: no breakpoint is in a band, or one at its end alone is."""
    ends = [2000.0, 20.0] if down else [20.0, 2000.0]
    tone = SineTone('Sweep', 1.5, ends, [[1.0, 2.0], [3.0, 2.0]], [law], [-rate if down else rate],
                    [[0.0, 0.5], [1.0, 0.5]], abort_upper=[[2.0, 4.0], [6.0, 4.0]])
    held = SineSweepSpecification([tone], ['1Z+', '2Z+'], 'acceleration', 'm/s**2')
    (got,) = ea.on_tones(held, ea.typed(typed)).tones
    for low, high, factor in up:
        f = np.geomspace(low, high, 25)[1:-1]
        for curve in ('amplitude', 'abort_upper'):
            np.testing.assert_allclose(got.target(f, curve), factor * tone.target(f, curve), rtol=1e-9)
    # the sweep is the one it was
    assert got.duration() == pytest.approx(tone.duration()) and got.start_time == 1.5
    seconds = np.linspace(0.0, tone.duration(), 40)
    np.testing.assert_allclose(got.frequency_at(seconds), tone.frequency_at(seconds), rtol=1e-9)
    np.testing.assert_allclose(got.phase[:, 1], 0.5)
    assert np.all(np.diff(got.phase[:, 0]) > 0.0)


def test_an_allowance_between_two_tones_adds_nothing_and_a_profile_is_not_raised_under_its_start():
    p = Project('Tones')
    p.add('Hums', SineSweepSpecification(
        [SineTone.dwell(name, hz, np.array([1.0]), 10.0) for name, hz in (('Low', 40.0), ('High', 150.0))],
        ['1Z+'], 'acceleration', 'm/s**2'))
    said = ask(p, ADD, specification='Hums', allowance='60-100: 3', **BASIS)
    assert said.kind == 'refused' and 'adds nothing to Hums' in said.said
    # a dwell at the end of a band is in it
    (name,) = done(p, ADD, specification='Hums', allowance='100-150: 6', **BASIS)
    assert p[name].tones[1].amplitude.min() > 1.9 and p[name].tones[0].amplitude.max() == 1.0
    draft = SpecificationDraft(['1Z+'], ['acceleration'], [20.0, 2000.0], [[1.0, 1.0]])
    up = ea.on_draft(draft, ea.typed('5-20: 10\n1000-2000: 10'))
    assert up.levels[0][0] == 1.0 and up.levels[0][-1] == pytest.approx(10.0)


def test_a_floor_and_its_sines_are_raised_together():
    p, names = state('tones')
    done_now = ask(p, ADD, specification=names['spec'], allowance='6', **BASIS, **RECORD)
    assert done_now.kind == 'ok', done_now.said
    step = p['Record'].steps[-1]
    floor, sines = [each['name'] for each in step['produced']]
    was = p[p['Record'].steps[-1]['params']['tones']]
    np.testing.assert_allclose(p[sines].tones[0].amplitude, was.tones[0].amplitude * 10 ** 0.3, rtol=1e-9)
    np.testing.assert_allclose(np.real(p[floor].ordinate).max(),
                               np.real(p[names['spec']].ordinate).max() * 10 ** 0.6, rtol=1e-9)


# ---- what is shown first ------------------------------------------------------------------------


def test_the_measured_error_is_shown_before_anything_is_chosen_and_no_amount_is_suggested(flown):  # noqa: F811
    checked(flown, low=20.0, high=50.0)
    profile, where = along(flown)
    before = list(flown)
    said = ask(flown, ADD, specification=profile, **where)
    assert said.kind == 'ok' and list(flown) == before
    held = table(said, 'Measured Error of the Map')
    assert held[0]['Lab Check, Median [dB]'] == '2' and held[0]['Lab Check, Worst [dB]'] == '5'
    assert held[-1]['Lab Check, Worst [dB]'] == 'Not known'       # nothing was checked over 50 Hz
    # a rigid map says how much it raises an error at the gauges
    assert float(held[0]['Gain on Gauge Error']) > 0.0
    assert 'none is suggested' in said.said and 'Allowance [dB]' not in held[0]
    for given, param in (({}, 'none is suggested'), ({'allowance': '3'}, 'basis')):
        no = ask(flown, ADD, specification=profile, keep=True, **given, **where)
        assert no.kind == 'refused' and param in no.said
    assert 'adds nothing' in ask(flown, ADD, specification=profile, allowance='2000-3000: 3', **BASIS).said


def test_a_level_no_map_is_behind_is_said_to_have_no_measured_error():
    p, names = state('random')
    said = ask(p, ADD, specification=names['spec'], allowance='3', **BASIS, **RECORD)
    assert said.kind == 'ok' and 'map to a component is behind' in said.said


# ---- its rung, and the look ---------------------------------------------------------------------


def test_the_ladder_shows_the_allowance_as_its_own_rung_before_the_margin(flown):  # noqa: F811
    checked(flown)
    profile, where = along(flown)
    said = ask(flown, ADD, specification=profile, allowance='3', **BASIS, **where)
    assert said.kind == 'ok', said.said
    rungs = table(said, 'Ladder of Levels')
    assert [each['Level'] for each in rungs] == [
        'Environment limit', 'Shaped profile', 'After expansion allowance']
    assert rungs[2]['Step [dB]'] == '+3.00' and '5 dB' in rungs[2]['Beside It']
    record = flown[where['derivation']]
    allowed = record.steps[-1]['produced'][0]['name']
    (made,) = done(flown, 'add_margin', specification=allowed, preset='free', margin_db=2.0,
                   reason='Ours', **where)
    rows = ea.ladder_of(flown, record, made)
    assert [each['step'] for each in rows] == [
        'environment limit', 'shaped profile', 'after expansion allowance', 'after margin']
    assert [each['step_db'] for each in rows[2:]] == pytest.approx([3.0, 2.0])
    # the profile adds what the step that shaped it says it adds
    (shaped,) = [each for each in record.steps if each['operation'] == 'project.shape_profile']
    (added,) = [each['area_added_db'] for each in shaped['quality'] if 'area_added_db' in each]
    assert rows[1]['step_db'] == pytest.approx(added, abs=1e-6)
    # and it is nobody's margin
    from hertzforge.core.mission import margins_and_floors
    assert margins_and_floors(record.steps, made)[0] == [('free', 2.0)]


def test_an_error_nobody_allowed_for_is_said_once_with_its_numbers(flown):  # noqa: F811
    single(flown, axes='Z')
    checked(flown)
    assert not looks(flown)                     # there is no level yet for it to be of
    profile, where = along(flown)
    (one,) = looks(flown)
    assert one.severity == 'look' and one.accepts and '5 dB' in one.finding
    assert 'No allowance was added' in one.effect
    done(flown, ADD, specification=profile, allowance='3', **BASIS, **where)
    (short,) = looks(flown)
    assert '5.00 dB' in short.words and '3 dB' in short.words
    held = next(each for entry in flown[where['derivation']].steps[-1]['quality']
                for each in entry.get('findings', ()) if each['kind'] == KIND)
    assert 'up to 5 dB' in held['details']['sheet'] and 'is 3 dB' in held['details']['sheet']
    (more,) = done(flown, ADD, specification=flown[where['derivation']].steps[-1]['produced'][0]['name'],
                   allowance='2', **BASIS, **where)
    # three and two are the five that were measured
    assert not [each for entry in flown[where['derivation']].steps[-1]['quality']
                for each in entry.get('findings', ()) if each['kind'] == KIND]
    assert more in flown and severity_of(KIND, KINDS[KIND][3]) == 'look' and not KINDS[KIND][3]


def by_point(p, *bands):
    """A check of the map whose bands hold each point's rms error and the mean of it, as a real one does."""
    checked(p)
    p['Map'].checks[-1]['bands'] = [
        {'low': low, 'high': high, 'route': 'rigid', 'holds': False,
         'worst_db': max(rms for rms, _mean in of.values()), 'worst_point': max(of, key=lambda one: of[one][0]),
         'median_db': 2.0, 'points': [{'point': point, 'rms_db': rms, 'mean_db': mean}
                                      for point, (rms, mean) in of.items()]}
        for low, high, of in bands]


def test_an_allowance_is_held_against_the_error_along_its_own_axis_a_band_at_a_time(flown):  # noqa: F811
    by_point(flown, (20.0, 40.0, {'4X+': (1.0, 1.0), '4Z+': (4.0, -3.5)}),
             (40.0, 80.0, {'4X+': (3.0, 1.0), '4Z+': (2.0, 1.0)}),
             (80.0, 200.0, {'4X+': (11.86, 2.46), '4Z+': (5.95, 4.0), '3Z+': (1.0, -1.0)}))
    profile, where = along(flown)
    done(flown, ADD, specification=profile, allowance='20-40: 3\n40-80: 6\n80-200: 5', **BASIS, **where)
    (one,) = looks(flown)
    low, high, *rest = one.sheet.split('. ')
    # the band under 40 Hz read low, and the one from 80 Hz high: each has its own error and allowance
    assert low == ('In 20 to 40 Hz the map to the component was off by up to 4 dB along Z, at 4Z+, where it read '
                   '3.5 dB low on average; the allowance for it there is 3 dB')
    assert high == 'The levels there may be low by the difference'
    assert rest[0] == ('In 80 to 200 Hz the map to the component was off by up to 5.95 dB along Z, at 4Z+, where '
                       'it read 4 dB high on average (1.5 dB high over the points compared); the allowance for '
                       'it there is 5 dB')
    assert rest[1].startswith('At any point and direction it was off by up to 11.9 dB, at 4X+')
    assert 'may be low' not in '. '.join(rest) and 'read low in 20 to 40 Hz' in one.effect


def test_an_error_the_check_allowed_is_no_look(flown):  # noqa: F811
    checked(flown, worst=2.5)
    along(flown)
    assert not looks(flown)


def test_the_basis_of_an_agent_is_recorded_as_the_agents(flown):  # noqa: F811
    checked(flown)
    profile, where = along(flown)
    said = ask(flown, ADD, 'Helper', specification=profile, allowance='5', **BASIS, **where)
    assert said.kind == 'ok', said.said
    step = flown[where['derivation']].steps[-1]
    assert {step['chosen'][each]['by'] for each in ('allowance', 'basis')} == {'agent'}
    assert any(each.kind == 'agent_chose' for each in still_open(flown, 'Z'))


def test_an_allowance_is_not_the_margin_the_rules_stop_for(flown):  # noqa: F811
    profile, where = along(flown)
    done(flown, ADD, specification=profile, allowance='3', **BASIS, **where)
    said = ask(flown, 'run_all_stages', keep=True, **where)
    assert 'no rule chooses a margin' in said.said


def test_what_is_known_of_the_error_is_by_band_and_by_route():
    p, _names = state('map')
    held = copy.deepcopy(p['Map'])
    rows = ea.errors(held, 'Map', 20.0, 200.0, [{'quality': [{'share_of_the_field': [
        {'low': 20.0, 'high': 40.0, 'route': 'rigid', 'share': 0.6},
        {'low': 20.0, 'high': 40.0, 'route': 'modal', 'share': 0.1}]}]}])
    assert [(each['low'], each['high']) for each in rows] == cm.octaves(20.0, 200.0)
    assert rows[0]['share'] == 0.6 and rows[-1]['share'] is None
    assert all(each['measured_db'] is None for each in rows) and ea.finding(rows, []) is None
