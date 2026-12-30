"""The load of a component on its mount, by the ratio of two apparent weights: a mass on a mass by hand,
and what the correction is not made of. Every spectrum and weight here is simulated."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core import mass_loading as ml
from hertzforge.core.data import HARDWARE, Frf, Psd
from hertzforge.core.environment import marks_of
from hertzforge.core.ranges import hertz
from hertzforge.core.specify_findings import KINDS, severity_of

from .specify_states import RECORD, ask, done, mass, state
from .test_specify_mimo import found

CORRECT, KIND = 'correct_mass_loading', 'mass_loading_corrected'
GIVEN = {'component': 'Box', 'item': 'Box Weight', 'structure': 'Mount Weight'}
MADE = 'Flight 1 Corrected for Mass Loading'


@pytest.fixture
def p():
    project, _names = state('unloaded')
    return project


def correct(project, source='Flight 1', **given):
    return ask(project, CORRECT, **{**GIVEN, 'source': source, **RECORD, **given})


def fell(project, made=MADE, source='Flight 1'):
    """How far each line fell, in dB."""
    return 10.0 * np.log10(np.real(project[source].ordinate) / np.real(project[made].ordinate))


# ---- by hand --------------------------------------------------------------------------------------


def test_a_mass_on_an_equal_mass_falls_to_a_quarter(p):
    before = np.array(p['Flight 1'].ordinate)
    said = correct(p)
    assert said.kind == 'ok', said.said
    np.testing.assert_allclose(fell(p), 20.0 * np.log10(2.0), atol=1e-9)
    np.testing.assert_array_equal(p['Flight 1'].ordinate, before)
    (one,) = [each for each in found(p['Record'].steps[-1]) if each.kind == KIND]
    assert one.details['facts']['most_lowered_db'] == pytest.approx(6.0206, abs=1e-3)
    assert 'lowered by up to 6.0 dB' in one.details['sheet']
    assert 'a model\'s prediction' in one.details['sheet'] and marks_of(p[MADE])['predicted']
    assert severity_of(KIND, KINDS[KIND][3]) == 'note'


@pytest.mark.parametrize(('structure', 'change'), [
    (15.0, -20.0 * np.log10(4.0 / 3.0)),    # a mount three times as heavy
    (-10.0, 20.0 * np.log10(2.0)),          # a mount above its resonance moves against the force
    (5.0j, -10.0 * np.log10(2.0))])         # a quarter turn: the two add in power
def test_the_two_weights_add_with_their_phase(p, structure, change):
    p['Mount Weight'].ordinate = np.full_like(p['Mount Weight'].ordinate, structure)
    correct(p)
    np.testing.assert_allclose(-fell(p), change, atol=1e-9)


def test_an_acceleration_per_force_is_one_over_the_weight(p):
    f = p['Flight 1'].abscissa
    # the mount moved the other way for a pull on its other side: the same 15 kg
    over = Frf(f, np.full((1, len(f)), -1.0 / 15.0, dtype=complex), response_dof=['7Z-'],
               reference_dof=['7Z+'], ordinate_dim='acceleration/force')
    p.add('Mobility', over)
    correct(p, structure='Mobility')
    np.testing.assert_allclose(fell(p), 20.0 * np.log10(4.0 / 3.0), atol=1e-9)


def test_lines_the_weights_do_not_cover_stay_as_measured_and_are_counted(p):
    f = np.asarray(p['Flight 1'].abscissa)
    p.add('Short', mass(5.0, f[f < 100.0]))
    said = correct(p, item='Short')
    drop = fell(p)
    assert np.allclose(drop[:, f < 100.0], 20.0 * np.log10(2.0)) and np.allclose(drop[:, f >= 100.0], 0.0)
    assert f'{int((f >= 100.0).sum())} of {f.size} lines' in said.said
    (one,) = [each for each in found(p['Record'].steps[-1]) if each.kind == KIND]
    assert f'The correction is of {hertz(f[0], f[f < 100.0][-1])}' in one.details['sheet']
    assert f'{hertz(f[f >= 100.0][0], f[-1])}, are as they were measured' in one.details['sheet']


def test_lines_on_both_sides_of_the_weights_are_said_and_a_whole_correction_says_nothing_of_them():
    f, by = np.arange(10.0, 60.0, 10.0), np.array([np.nan, 4.0, 4.0, np.nan, np.nan])
    (said,) = ml.not_covered(f, by, ['A', 'B'])
    assert '20 to 30 Hz' in said and '3 of 5 lines, 10 Hz, 40 to 50 Hz, are' in said
    whole = ml.finding('Flight', 'Box', 'A', 'B', 'X', f, np.full(5, 4.0))
    assert 'as they were measured' not in whole.details['sheet']


def test_the_phase_and_coherence_between_points_are_kept(p):
    f = np.linspace(20.0, 200.0, 19)
    values = np.array([[4.0], [1.0 + 1.0j], [2.0]]) * np.ones(f.size)
    two = Psd(f, values, response_dof=['1Z+', '1Z+', '2Z+'], reference_dof=['1Z+', '2Z+', '2Z+'],
              ordinate_dim='acceleration**2/frequency')
    two.interpolation, two.source = 'bin', HARDWARE
    p.add('Pair', two)
    component = p['Box']
    component.stood.append({**component.stood[0], 'source': 'Pair'})
    said = correct(p, source='Pair')
    assert said.kind == 'ok' and 'to move together along the axis' in said.said
    np.testing.assert_allclose(p['Pair Corrected for Mass Loading'].ordinate, values / 4.0, rtol=1e-12)


# ---- what it is not made of -----------------------------------------------------------------------


@pytest.mark.parametrize(('stood', 'words'), [
    ('component', 'the component itself in the place of Box'), ('mass_simulator', 'Go on with the levels')])
def test_data_with_something_in_place_is_left_and_the_difference_stated(p, stood, words):
    done(p, 'state_stood', component='Box', environment='Life', event='Cruise', source='Flight 1', stood=stood)
    said = correct(p)
    assert said.kind == 'refused' and words in said.said and MADE not in p


def test_what_nobody_stated_is_asked_for(p):
    said = correct(p, source='Flight 2')
    assert said.kind == 'refused' and 'nobody stated what stood' in said.said


def test_a_limit_a_corrected_record_and_an_envelope_are_not_corrected(p):
    # a limit at Combine, and a profile over it
    for limit in ('Cruise Limit', 'Cruise Limit Profile'):
        why = ml.why_not(p, limit, p['Box'], 'Box')
        assert why.startswith(f'{limit} was derived from other spectra') and 'before its limit' in why
    correct(p)
    said = correct(p, source=MADE)
    assert said.kind == 'refused' and 'already corrected' in said.said


@pytest.mark.parametrize(('way', 'given'), [('envelope', True), ('average', True), ('reference_point', False)])
def test_an_axis_over_several_points_is_not_one_motions_spectrum(way, given):
    p, names = state('at component')
    done(p, 'take_axis', source=names['mapped'], component='Box', axis='Z', way=way, **RECORD)
    made = p['Record'].steps[-1]['produced'][0]['name']
    why = ml.why_not(p, made, p['Box'], 'Box')
    assert ('taken over several interface points' in why) is given
    assert given or 'nobody stated' in why


def test_a_record_of_three_axes_and_a_weight_of_another_say_what_to_give(p):
    three = Psd([20.0, 40.0], np.ones((2, 2)), response_dof=['1X+', '1Z+'],
                ordinate_dim='acceleration**2/frequency')
    three.source = HARDWARE
    p.add('Three', three)
    component = p['Box']
    component.stood.append({**component.stood[0], 'source': 'Three'})
    assert 'Take one axis of it first' in correct(p, source='Three').said
    other = mass(5.0, p['Flight 1'].abscissa)
    other.response_dof, other.reference_dof = ['1X+'], ['1X+']
    p.add('Sideways', other)
    said = correct(p, item='Sideways')
    assert said.kind == 'refused' and 'no drive points along Z' in said.said
