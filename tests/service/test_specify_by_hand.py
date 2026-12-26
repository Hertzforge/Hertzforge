"""A step recorded by hand: one that names an operation and what it is given is run again like any
other, and one that records work done outside the package is said to be that, which neither
passes a replay nor fails it."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge.core.data import HARDWARE, TimeHistory
from hertzforge.core.derivation import replay
from hertzforge.core.environment import content_hash

from .specify_states import ask, done, flat, held, life_of
from .test_specify_step_facts import table

BY_HAND = 'Recorded by hand: not replayed'


@pytest.fixture
def project():
    """A time history and a level, the sources of an event with a derivation open."""
    rng = np.random.default_rng(3)
    history = TimeHistory(np.arange(4096) / 1024.0, rng.standard_normal((1, 4096)),
                          response_dof=['1Z+'], ordinate_dim='acceleration')
    history.source = HARDWARE
    return life_of(history, flat(1.0))


def step(project, operation, params=None, agent=None, **more):
    return done(project, 'add_derivation_step', agent, derivation='Record', stage='reduce',
                operation=operation, params=json.dumps(params or {}), **more)


def limit(project, source):
    return done(project, 'combine_sources', source=source, statistic='envelope',
                derivation='Record', keep=True)


def replayed(project):
    said = ask(project, 'replay_derivation', derivation='Record')
    assert said.kind == 'ok', said.said
    (result,) = [row for row in said.views[0]['rows'] if row['label'] == 'Result']
    return result, table(said.views, 'Steps')


def again(project):
    (steps,) = [each for each in ask(project, 'derivation_stages', derivation='Record').views
                if each.get('columns', [])[:3] == ['Step', 'Stage', 'Done']]
    return [dict(zip(steps['columns'], row, strict=True)) for row in steps['rows']]


def test_work_done_outside_the_package_neither_passes_nor_fails_a_replay(project):
    project.add('Read Off', flat(3.0))
    step(project, 'Read off a chart', reads='S2', produced='Read Off')
    limit(project, 'Read Off')
    result, steps = replayed(project)
    assert (steps[0]['Result'], steps[1]['Result']) == (BY_HAND, 'Identical')
    assert 'the package has no operation called "Read off a chart"' in steps[0]['Why']
    assert result['status'] == 'pass'
    assert result['value'] == ('Every step gave what was recorded, to the bit. 1 step recorded by '
                               'hand was not replayed')
    said = replay(project, project['Record'])
    assert said['matches'] and said['identical'] and said['by_hand'] == 1


def test_a_step_after_it_that_differs_still_fails(project):
    project.add('Read Off', flat(3.0))
    step(project, 'Read off a chart', reads='S2', produced='Read Off')
    limit(project, 'Read Off')
    project['Record']._steps[1]['params']['adders'] = 'Read Off: 3'
    result, steps = replayed(project)
    assert [each['Result'] for each in steps] == [BY_HAND, 'Differs']
    assert result['status'] == 'warn' and 'does not give' in result['value']


def test_what_it_left_that_is_not_there_now_cannot_be_confirmed(project):
    project.add('Read Off', flat(3.0))
    step(project, 'Read off a chart', reads='S2', produced='Read Off')
    limit(project, 'Read Off')
    project['Read Off'].ordinate = project['Read Off'].ordinate * 2.0
    result, steps = replayed(project)
    assert [each['Result'] for each in steps] == [BY_HAND, 'Cannot confirm']
    assert 'step 1, recorded by hand' in steps[1]['Why']
    assert 'cannot be confirmed' in result['value'] and result['status'] == 'warn'


def test_a_record_of_nothing_else_says_no_step_was_run(project):
    step(project, 'Weighed it', reads='S2')
    step(project, 'Weighed it twice', reads='S2')
    result, _steps = replayed(project)
    assert result['status'] == 'info'
    assert result['value'] == 'No step was run again. 2 steps recorded by hand were not replayed'
    assert not replay(project, project['Record'])['matches']


def test_an_object_changed_by_hand_where_it_stands_holds_no_later_step_back(project):
    was = content_hash(project['S2'])
    project['S2'].ordinate = project['S2'].ordinate * 2.0
    project.append_step('Record', 'reduce', 'Corrected the gain', {}, {},
                        [{'name': 'S2', 'sha256': was}], ['S2'], by_hand=True,
                        recorded_by='person')
    limit(project, 'S2')
    result, steps = replayed(project)
    assert [each['Result'] for each in steps] == [BY_HAND, 'Identical']
    assert result['status'] == 'pass', replay(project, project['Record'])


@pytest.mark.parametrize('named', ['project.compute_psds', 'Compute PSDs'])
def test_one_that_says_what_to_run_replays_and_can_be_done_again(project, named):
    (made,) = done(project, 'compute_psds', history='S1')
    step(project, named, {'history': 'S1'}, reads='S1', produced=made)
    result, steps = replayed(project)
    assert steps[0]['Result'] == 'Identical', steps
    assert result['value'] == 'Every step gave what was recorded, to the bit'
    (shown,) = again(project)
    assert (shown['Recorded by hand'], shown['Again'], shown['Not again']) == (
        'Yes', 'project.add_derivation_step', '')
    # and one whose result is not what it says it made is found out
    project[made].ordinate = project[made].ordinate * 2.0
    step(project, named, {'history': 'S1'}, reads='S1', produced=made)
    assert replayed(project)[1][1]['Result'] == 'Differs'


@pytest.mark.parametrize(('operation', 'params', 'why'), [
    ('Read off a chart', {}, 'the package has no operation called "Read off a chart"'),
    ('project.compute_psds', {}, 'the step does not say what Compute PSDs is to be given'),
    ('project.compute_psds', {'history': 'Gone'}, 'does not take what the step says'),
    ('project.save_as', {'path': 'x.csv'}, 'only computes')])
def test_one_that_does_not_says_why_in_words(project, operation, params, why):
    step(project, operation, params, reads='S1')
    (shown,) = again(project)
    assert (shown['Recorded by hand'], shown['Again']) == ('Yes', '')
    assert shown['Not again'].startswith('It was recorded by hand, and ') and why in shown[
        'Not again']
    assert replayed(project)[1][0]['Result'] == BY_HAND


def test_a_step_an_operation_recorded_is_done_again_by_it(project):
    limit(project, 'S2')
    (shown,) = again(project)
    assert (shown['Recorded by hand'], shown['Again']) == ('', 'project.combine_sources')


@pytest.mark.parametrize('agent', [None, 'Helper'])
def test_run_now_runs_the_operation_and_records_what_it_made(project, agent):
    (made,) = step(project, 'project.compute_psds', {'history': 'S1'}, agent, run=True)
    (taken,) = project['Record'].steps
    assert taken['by_hand'] and [each['name'] for each in taken['reads']] == ['S1']
    assert [(each['name'], each['sha256']) for each in taken['produced']] == [
        (made, content_hash(project[made]))]
    assert taken['chosen']['history']['by'] == ('agent' if agent else 'person')
    assert replayed(project)[1][0]['Result'] == 'Identical'


@pytest.mark.parametrize(('params', 'why'), [
    ({'operation': 'Read off a chart'}, 'no operation called'),
    ({'operation': 'project.save_as', 'params': '{"path": "x.csv"}'}, 'only computes'),
    ({'operation': 'project.compute_psds', 'params': '{"history": "S1"}', 'produced': 'S2'},
     'leave Made'),
    ({'operation': 'project.compute_psds', 'params': '{"history": "S1"}', 'chosen': '{"x": 1}'},
     'no parameter')])
def test_run_now_refused_changes_nothing(project, params, why):
    before = held(project)
    said = ask(project, 'add_derivation_step', derivation='Record', stage='reduce', run=True,
               **params)
    assert said.kind == 'refused' and why in said.said, said.said
    assert held(project) == before
