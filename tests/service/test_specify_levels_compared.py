"""The levels a step moved are looked at whatever the specification is, and looking stops no step:
several tones, several channels, a matrix, a shock, and what cannot be compared, which is said."""

from __future__ import annotations

import numpy as np
import pytest

from hertzforge.core.data import ShockSpecification, Specification
from hertzforge.core.sine import LINEAR, SineSweepSpecification, SineTone
from hertzforge.service import levels_lowered

from .specify_clients import Client
from .specify_states import RECORD, flat, life_of

DENSITY = 'acceleration**2/frequency'
FREQUENCIES = (97.0, 194.0, 410.0)


def tones(count, level=5.0, dofs=('1Z+',)):
    """This many tones, each over one percent about its frequency."""
    return SineSweepSpecification([
        SineTone(f'Tone {k + 1}', 0.0, [f * 0.995, f * 1.005], np.full((2, len(dofs)), level),
                 [LINEAR], [f * 0.01 / 60.0]) for k, f in enumerate(FREQUENCIES[:count])], dofs)


def floor(level=0.01, dofs=('1Z+',)):
    return Specification([20.0, 2000.0], np.full((len(dofs), 2), level), response_dof=list(dofs),
                         ordinate_dim=DENSITY)


def mixed(count, **given):
    """(project, the floor with the tones on it, its sines), laid by a person."""
    project = life_of(flat(1.0), kind='random_and_tones')
    project['Floor'], project['Tones'] = floor(**given), tones(count, **given and {
        'dofs': given['dofs']})
    Client(project).do('mixed_specification', floor='Floor', tones='Tones', seconds=60.0, **RECORD)
    return project, 'Mixed Specification', 'Mixed Specification Sines'


def of_kind(project, kind):
    return [found for step in project['Record'].steps for entry in step.get('quality') or ()
            for found in entry.get('findings', ()) if found['kind'] == kind]


@pytest.mark.parametrize('agent', [None, 'Helper'])
@pytest.mark.parametrize('count', [1, 2, 3])
def test_every_operation_on_tones_takes_several(count, agent):
    project, name, sines = mixed(count)
    asked = Client(project, agent)
    for op, given in (('mixed_specification', {'floor': 'Floor', 'tones': 'Tones', 'seconds': 30.0}),
                      ('set_tolerance', {'specification': name, 'alarm_db': 2.0, 'abort_db': 4.0}),
                      ('margin_on_tones', {'floor': name, 'tones': sines, 'margin_db': 3.0})):
        if op != 'set_tolerance':                       # which has no preview
            seen = asked.ask('op.run', op=f'project.{op}', params={**given, **RECORD}, preview=True)
            assert seen.ok, seen.said
        asked.do(op, **given, **RECORD)
    again = Client(project).op('replay_derivation', derivation='Record')
    assert again.ok, again.said
    assert not of_kind(project, 'levels_not_compared')


def lowered_then_raised(before, lowered, raised):
    """The findings of an agent's step that made `raised` where a person had made `lowered`."""
    project = life_of(flat(1.0), kind='random_and_tones')
    project['Before'] = before
    person, agent = Client(project), Client(project, 'Helper')
    for by, reads, made, obj in ((person, 'Before', 'Lowered', lowered),
                                 (agent, 'Lowered', 'Raised', raised)):
        project[made] = obj
        by.do('add_derivation_step', stage='shape', operation='By hand', reads=reads,
              produced=made, **RECORD)
    return project


def one_changed(level, which=1, dofs=('1Z+',)):
    out = tones(3, dofs=dofs)
    out.tones[which].amplitude[:, -1] = level
    return out


def shock(level):
    return ShockSpecification([10.0, 2000.0], [level, level], response_dof=['1Z+'],
                              ordinate_dim='acceleration')


def matrix(level):
    dofs = np.array([[f'{a}Z+', f'{b}Z+'] for a in (1, 2) for b in (1, 2)])
    return Specification([20.0, 2000.0], np.array(
        [[level] * 2, [0.001] * 2, [0.001] * 2, [level] * 2], dtype=complex),
                         response_dof=dofs[:, 0], reference_dof=dofs[:, 1], ordinate_dim=DENSITY)


SHAPES = {
    'one of three tones': [one_changed(each) for each in (5.0, 2.0, 4.0)],
    'one channel of three tones': [
        one_changed(each, dofs=('1Z+', '2Z+')) for each in (5.0, 2.0, 4.0)],
    'several channels': [floor(each, ('1Z+', '2Z+')) for each in (0.01, 0.002, 0.008)],
    'a matrix': [matrix(each) for each in (0.01, 0.002, 0.008)],
    'a shock': [shock(each) for each in (50.0, 20.0, 40.0)],
}


@pytest.mark.parametrize('shape', SHAPES)
def test_what_an_agent_raised_is_found_in_every_shape(shape):
    project = lowered_then_raised(*SHAPES[shape])
    (found,) = of_kind(project, 'agent_raised')
    assert found['person_only'] and not of_kind(project, 'levels_not_compared')


def test_one_tone_raised_is_not_taken_for_another_a_person_lowered():
    raised = one_changed(2.0)
    raised.tones[2].amplitude[:] = 9.0
    project = lowered_then_raised(tones(3), one_changed(2.0), raised)
    assert not of_kind(project, 'agent_raised')


def test_what_cannot_be_compared_is_said_and_goes_through():
    """Tones under other names, and in a unit nobody knows."""
    renamed = one_changed(4.0)
    for tone in renamed.tones:
        tone.name += ' again'
    unknown = one_changed(4.0)
    unknown.ordinate_dim = 'unknown'
    for raised in (renamed, unknown):
        project = lowered_then_raised(tones(3), one_changed(2.0), raised)
        (found,) = of_kind(project, 'levels_not_compared')
        assert found['person_only'] and 'Lowered' in found['effect']
        assert found['severity'] == 'blocks'


@pytest.mark.parametrize('agent', [None, 'Helper'])
def test_a_tone_left_with_no_level_stops_nothing(agent):
    empty = one_changed(0.0)
    project = lowered_then_raised(tones(3), one_changed(2.0), empty)
    project['Next'] = empty
    Client(project, agent).do('add_derivation_step', stage='shape', operation='By hand',
                              reads='Raised', produced='Next', **RECORD)


def test_a_sweep_of_no_tones_has_nothing_to_compare():
    empty = SineSweepSpecification([], ['1Z+'])
    for before, after in ((tones(3), empty), (empty, tones(3)), (empty, empty)):
        assert levels_lowered._moved(before, after) == {}


def test_a_fault_in_the_comparison_is_said_and_stops_nothing(monkeypatch):
    def fails(*_given):
        raise IndexError('a shape nobody thought of')

    monkeypatch.setattr(levels_lowered, '_change', fails)
    project, name, _sines = mixed(3)
    Client(project).do('set_tolerance', specification=name, alarm_db=2.0, abort_db=4.0, **RECORD)
    said = of_kind(project, 'levels_not_compared')
    assert said and {each['severity'] for each in said} == {'look'}


def test_a_person_notching_a_sweep_holds_several_tones_made_of_it():
    """No one curve to hold to the notch: an agent is refused as one who raised it, a person is
    not, and Check says it cannot be checked."""
    from . import test_specify_sine as sine
    from .test_specify_persons_notch import of_sine

    project = sine.service()
    profile, _ = sine.to_profile(project)
    person, agent = Client(project), Client(project, 'Helper')
    notched = person.do('notch_sine', source=profile, center_hz=100.0, width_hz=20.0, how='hand',
                        depth_db=6.0, sides_db_per_octave=60.0, why='Agreed', **RECORD).added[0]
    project['Several'] = tones(3)
    step = {'stage': 'shape', 'operation': 'By hand', 'reads': notched, 'produced': 'Several',
            **RECORD}
    refused = agent.op('add_derivation_step', **step)
    assert not refused.ok and refused.error['reason'] == 'person_only', refused.said
    assert 'plays 3 tones at once' in refused.said
    person.do('add_derivation_step', **step)
    (found,) = of_sine(project, 'Several')
    assert 'cannot be checked' in found.finding
