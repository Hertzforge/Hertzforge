"""Undo Last Step takes back the step done last, whatever it changed, and leaves everything as it
was before that step."""

from __future__ import annotations

import copy
import json
import random

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.environment import Environment, content_hash

from .specify_clients import Client
from .specify_requests import done, flat, lived, made, recording, request
from .test_specify_redo import shaped


def stands(project):
    """What an undo has to give back: every object but the record, and the record's steps."""
    return ({name: content_hash(obj) for name, obj in project.items() if name != 'R'},
            copy.deepcopy(list(project['R'].steps)),
            sorted(sorted(group['members']) for group in project.object_groups))


def undone(project):
    return done(project, 'undo_last_step', derivation='R', by='A. Person')


def test_a_step_that_changes_no_object_is_undone_and_not_the_one_before_it():
    project = lived(flat(1.0, 2.0, 4.0))
    given = {'source': 'S1', 'max_breakpoints': 5, 'derivation': 'R'}
    done(project, 'derive_specification', statistic='mean_k', k=2.0, sigma_db=3.0, **given)
    done(project, 'derive_specification', statistic='envelope', **given)
    before = stands(project)
    done(project, 'set_test_duration', specification=made(project), preset='free',
         test_duration=60.0, reason='ours', derivation='R')
    undone(project)
    assert stands(project) == before
    assert project['R'].history[-1]['step']['operation'] == 'project.set_test_duration'


def test_the_last_done_is_undone_and_not_the_last_in_the_list():
    """A step done again keeps its place, before steps done earlier than it, and the times of a
    record are to the second."""
    project = shaped()
    before = stands(project)
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    undone(project)
    assert stands(project) == before


def test_undoing_again_goes_on_to_the_step_before():
    project = shaped()
    spec = project['R'].steps[1]['produced'][0]['name']
    states = [stands(project)]
    for margin in (4.0, 5.0, 6.0):
        done(project, 'add_margin', specification=spec, margin_db=margin, reason='x', derivation='R')
        states.append(stands(project))
    for state in reversed(states[:-1]):
        undone(project)
        assert stands(project) == state
    undone(project)
    assert [step['operation'] for step in project['R'].steps] == [
        'project.combine_sources', 'project.shape_profile']


def test_what_the_step_before_read_and_is_no_more_is_made_again():
    """The profile was shaped from a limit that was made again since, so undoing the second
    shaping needs the first limit."""
    project = shaped()
    states = []
    for sigma in (4.0, 5.0):
        states.append(stands(project))
        done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
             keep=True, sigma_db=sigma, derivation='R')
        states.append(stands(project))
        done(project, 'shape_profile', max_breakpoints=12, keep=True, derivation='R',
             limit=project['R'].steps[0]['produced'][0]['name'])
    for state in reversed(states):
        undone(project)
        assert stands(project) == state


def test_a_step_put_back_follows_a_new_name():
    project = shaped()
    limit, spec = (project['R'].steps[k]['produced'][0]['name'] for k in (0, 1))
    done(project, 'shape_profile', max_breakpoints=12, high=900.0, limit=limit, keep=True,
         derivation='R')
    project.rename(spec, 'My Profile')
    project.rename(limit, 'My Limit')
    was = project['R'].history[0]['step']
    assert was['reads'][0]['name'] == was['params']['limit'] == 'My Limit'
    assert was['produced'][0]['name'] == 'My Profile'


def unnamed(project):
    """`stands`, whatever the objects are called."""
    return (sorted(content_hash(obj) for name, obj in project.items()
                   # the event follows the names of its sources
                   if name != 'R' and not isinstance(obj, Environment)),
            [step['operation'] for step in project['R'].steps],
            sorted(len(group['members']) for group in project.object_groups))


def names_of(project):
    """Every name the project holds but the record's."""
    return [name for name in project if name != 'R']


@pytest.mark.parametrize('renamed', ['source', 'limit', 'profile', 'all', 'swapped', 'twice'])
def test_undo_goes_by_the_object_and_not_by_its_name(renamed):
    """The comment a step wrote holds the name it read, and stays as it was written."""
    project = shaped()
    limit, spec = (project['R'].steps[k]['produced'][0]['name'] for k in (0, 1))
    source = project['R'].steps[0]['reads'][0]['name']
    done(project, 'shape_profile', max_breakpoints=12, high=900.0, limit=limit, keep=True,
         derivation='R')
    done(project, 'scale_specification', specification=spec, decibels=2.0, derivation='R')
    pairs = {'source': [(source, 'Flight 1')], 'limit': [(limit, 'Our Limit')],
             'profile': [(spec, 'Our Profile')],
             'all': [(name, f'Ours {k}') for k, name in enumerate(names_of(project))],
             'swapped': [(limit, 'Held'), (spec, limit), ('Held', spec)],
             'twice': [(limit, 'Our Limit'), ('Our Limit', 'Our Other Limit')]}[renamed]
    for old, new in pairs:
        project.rename(old, new)
    called = project['R'].steps[1]['produced'][0]['name']
    for _ in range(2):                       # the change in place, then the step done again
        undone(project)
    assert called in project and [s['operation'] for s in project['R'].steps] == [
        'project.combine_sources', 'project.shape_profile', 'project.add_margin']
    first = shaped()
    assert content_hash(project[called]) == content_hash(first[spec])
    for _ in range(3):
        undone(project)
    assert not project['R'].steps and called not in project


@pytest.mark.parametrize('others', [False, True], ids=['alone', 'with its objects'])
def test_undo_after_the_event_is_renamed(others, tmp_path):
    """The record follows its event's new name, and so does what an undo puts back."""
    project = shaped()
    limit, spec = (project['R'].steps[k]['produced'][0]['name'] for k in (0, 1))
    done(project, 'shape_profile', max_breakpoints=12, high=900.0, limit=limit, keep=True,
         derivation='R')
    done(project, 'scale_specification', specification=spec, decibels=2.0, derivation='R')
    life, event = project['R'].environment, project['R'].event
    project.edit_event(life, event, new_name='Landing')
    if others:
        project.rename(limit, 'Our Limit')
        project.rename(life, 'Our Life')
    project.save(str(tmp_path / 'p.hforge'))
    project = Project.open(str(tmp_path / 'p.hforge'))
    for _ in range(2):                       # the change in place, then the step done again
        undone(project)
    first = shaped()
    assert project['R'].event == 'Landing'
    assert content_hash(project[spec]) == content_hash(first[spec])
    assert [step['operation'] for step in project['R'].steps] == [
        step['operation'] for step in first['R'].steps]
    # and it goes on under the new name
    before = unnamed(project)
    done(project, 'scale_specification', specification=spec, decibels=2.0, derivation='R')
    assert unnamed(project) != before
    undone(project)
    assert unnamed(project) == before and project['R'].event == 'Landing'


def test_undo_after_a_rename_holds_through_a_save(tmp_path):
    project = shaped()
    limit, spec = (project['R'].steps[k]['produced'][0]['name'] for k in (0, 1))
    done(project, 'scale_specification', specification=spec, decibels=2.0, derivation='R')
    before = content_hash(shaped()[spec])
    project.rename(limit, 'Our Limit')
    project.save(str(tmp_path / 'p.hforge'))
    project = Project.open(str(tmp_path / 'p.hforge'))
    undone(project)
    assert content_hash(project[spec]) == before
    assert limit in project[spec].comment[0]


def test_a_change_made_since_is_not_lost():
    project = shaped()
    last = made(project)
    project[last].ordinate = 2.0 * np.asarray(project[last].ordinate)
    done(project, 'add_margin', specification=project['R'].steps[1]['produced'][0]['name'],
         margin_db=5.0, reason='x', derivation='R')
    last = made(project)
    project[last].ordinate = 2.0 * np.asarray(project[last].ordinate)
    before = stands(project)
    answer = request(project, 'undo_last_step', derivation='R', by='A. Person')
    if answer.kind == 'refused':
        assert 'changed since' in answer.said and stands(project) == before
    else:
        assert last in project


def test_the_order_is_kept_in_the_file():
    project = shaped()
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    undone(project)
    again = DerivationRecord.from_json(project['R'].to_json())
    assert again == project['R'] and again.before_last() == project['R'].before_last()


def test_a_history_that_does_not_agree_is_refused_in_words():
    project = shaped()
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    project['R']._history[0]['number'] = 40
    answer = request(project, 'undo_last_step', derivation='R', by='A. Person')
    assert answer.kind == 'refused' and 'does not agree with its steps' in answer.said


def step(project, chance, S1='S1', S2='S2'):
    """One step chosen by chance, of those the record can take now."""
    steps = project['R'].steps
    of = {name.removeprefix('project.'): entry['name'] for name, entry in (
        (each['operation'], each['produced'][0]) for each in steps if each['produced'])
        if entry['name'] in project}
    limit, shape = of.get('combine_sources'), of.get('shape_profile')
    margin, whole = of.get('add_margin'), of.get('derive_specification')
    # an edit in place of the shaped profile is a step's product too
    any_spec = [name for name in dict.fromkeys((shape, margin, whole)) if name]
    choices = [('screen_data', {'source': 'S3'}),
               ('combine_sources', {'source': S1, 'more': S2, 'records': '1',
                                    'more_records': '1', 'keep': True,
                                    'sigma_db': chance.choice((3.0, 4.0, 5.0))}),
               ('derive_specification', {'source': S1, 'statistic': 'envelope',
                                         'max_breakpoints': chance.choice((3, 5))})]
    if 'S3 Screened' in project:
        choices.append(('reduce_data', {'source': 'S3 Screened',
                                        'frame': chance.choice((0.25, 0.5))}))
    if limit:
        choices.append(('shape_profile', {'limit': limit, 'keep': True, 'max_breakpoints': 12,
                                          'high': chance.choice((900.0, 1200.0))}))
    if any_spec:
        spec = chance.choice(any_spec)
        choices += [
            ('scale_specification', {'specification': spec,
                                     'decibels': chance.choice((1.0, 2.0))}),
            ('set_test_duration', {'specification': spec, 'preset': 'free', 'reason': 'ours',
                                   'test_duration': chance.choice((30.0, 60.0))}),
            ('add_margin', {'specification': spec, 'reason': 'ours',
                            'margin_db': chance.choice((3.0, 6.0))})]
    op, given = chance.choice(choices)
    return op, request(project, op, derivation='R', **given)


def test_an_edit_in_place_done_again_is_one_step():
    project = shaped()
    limit, spec = (project['R'].steps[k]['produced'][0]['name'] for k in (0, 1))
    done(project, 'scale_specification', specification=spec, decibels=1.0, derivation='R')
    done(project, 'shape_profile', max_breakpoints=12, high=900.0, limit=limit, keep=True,
         derivation='R')
    count = len(project['R'].steps)
    done(project, 'scale_specification', specification=spec, decibels=2.0, derivation='R')
    assert len(project['R'].steps) == count
    assert not any(step.get('by_hand') for step in project['R'].steps)


@pytest.mark.parametrize('seed', range(12))
@pytest.mark.parametrize('renaming', [False, True])
def test_undo_restores_the_state_before_the_last_step(seed, renaming):
    """Of any sequence of steps, done again, undone and their objects renamed among them."""
    chance = random.Random(seed)
    noise = np.random.default_rng(seed).standard_normal((1, 8192))
    project = lived(flat(1.0, 2.0), flat(2.0, 3.0), recording(noise))
    states, ran, called = [], set(), {'S1': 'S1', 'S2': 'S2'}
    stands = unnamed if renaming else globals()['stands']
    for turn in range(25):
        if renaming and turn % 3 == 2:
            old = chance.choice([name for name in names_of(project) if 'S3' not in name])
            project.rename(old, f'Ours {turn}')
            called = {k: f'Ours {turn}' if name == old else name for k, name in called.items()}
        if states and chance.random() < 0.3:
            undone(project)
            assert stands(project) == states.pop()
            continue
        before = stands(project)
        count = len(project['R'].history), len(project['R'].steps)
        op, answer = step(project, chance, **called)
        assert answer.kind != 'crash', answer.said
        if answer.kind == 'ok':
            assert (len(project['R'].history), len(project['R'].steps)) != count
            states.append(before)
            ran.add(op)
    while states:
        undone(project)
        assert stands(project) == states.pop()
    assert not project['R'].steps and len(ran) > 2


# ---- what is said of it before it is pressed ------------------------------------------------


def said_to_undo(project, record='R'):
    """What the next undo takes back, as the data and as the screen's table say it."""
    client = Client(project)
    held = client.ask('project.derivation_status', derivation=record, suggestions=False).result['undo']
    views = client.op('derivation_stages', derivation=record).result['views']
    # by its headings, as the shell finds it
    rows = [view['rows'] for view in views if view.get('columns') == ['Undo takes back', 'Steps']]
    assert rows == ([] if held is None else [[[held['label'], str(held['steps'])]]])
    return held


def limit(project):
    return project['R'].steps[0]['produced'][0]['name']


def test_what_undo_takes_back_is_said_before_it_is_pressed():
    project = Project('Empty')
    project.add('R', DerivationRecord('Life', 'E'))
    assert said_to_undo(project) is None
    project = shaped()
    assert said_to_undo(project) == {'label': 'Add Margin, E Limit Profile with Margin', 'steps': 1}
    # done again, it keeps its place, and is what was done last
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    assert said_to_undo(project) == {'label': f'Combine Sources, {limit(project)}', 'steps': 1}
    done(project, 'bring_up_to_date', derivation='R', keep=True)
    assert said_to_undo(project) == {'label': 'Bring Up to Date (2 steps)', 'steps': 2}
    undone(project)
    assert said_to_undo(project) == {'label': f'Combine Sources, {limit(project)}', 'steps': 1}
    undone(project)
    assert said_to_undo(project) == {'label': 'Add Margin, E Limit Profile with Margin', 'steps': 1}


def test_bringing_up_to_date_is_what_is_taken_back_until_a_step_is_done():
    project = shaped()
    spec = made(project)
    done(project, 'add_margin', specification=spec, margin_db=3.0, reason='x', derivation='R')
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    done(project, 'bring_up_to_date', derivation='R', keep=True)
    assert said_to_undo(project) == {'label': 'Bring Up to Date (3 steps)', 'steps': 3}
    # what it had made before is kept only while the project is open: that undo is refused
    kept, project._before_brought = project._before_brought, {}
    assert said_to_undo(project) is None
    assert request(project, 'undo_last_step', derivation='R', by='A. Person').kind == 'refused'
    project._before_brought = kept
    done(project, 'set_test_duration', specification=made(project), preset='free',
         test_duration=60.0, reason='ours', derivation='R')
    assert said_to_undo(project) == {
        'label': 'Set Test Duration, E Limit Profile with Margin (2)', 'steps': 1}


# ---- a file of a build between two designs of the history -----------------------------------

#: the history of a step done again as each earlier development build wrote it, {part: now}
OLDER = {'its number alone': {},
         'where it stands and how many steps': {'stands': 'place', 'steps': 'count'},
         'where it stands, in one act': {'stands': 'place', 'steps': 'count', 'act': None},
         'where it stands': {'stands': 'place'}}


@pytest.mark.parametrize('shape', OLDER)
def test_a_record_of_a_development_build_is_refused_in_words(shape, tmp_path):
    project = shaped()
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    held = json.loads(project['R'].to_json())
    (entry,) = held['history']
    parts = {'place': entry.pop('place'), 'count': entry.pop('count')}
    for old, now in OLDER[shape].items():
        entry[old] = 0 if now is None else parts[now]
    with pytest.raises(ValueError, match='written by a development build of Hertzforge') as refusal:
        DerivationRecord.from_json(json.dumps(held))
    assert 'cannot be opened by this one' in str(refusal.value)
    # and the project that holds it, by the library and by the service
    project['R']._history = held['history']
    kept = project.save(str(tmp_path / 'p.hforge'))
    with pytest.raises(ValueError, match='written by a development build'):
        Project.open(kept)
    answer = Client(Project('Empty')).ask('project.open', path=kept)
    assert not answer.ok and answer.error['code'] != 'internal', answer.said
    assert 'written by a development build' in answer.said


@pytest.mark.parametrize('which', ['a product', 'a source', 'the derivation', 'two that swapped'])
def test_bringing_up_to_date_is_undone_after_a_rename(which):
    project = shaped()
    spec, name = made(project), 'R'
    limit = project['R'].steps[0]['produced'][0]['name']
    before = {each: content_hash(project[each]) for each in (spec, limit)}
    project['S1'] = flat(7.0)
    done(project, 'bring_up_to_date', derivation='R', keep=True)
    after = {each: content_hash(project[each]) for each in (spec, limit)}
    assert after != before
    if which == 'a product':
        project.rename(spec, 'New')
        before = {'New': before[spec], limit: before[limit]}
    elif which == 'a source':
        project.rename('S1', 'Flight 7')
    elif which == 'the derivation':
        name = project.rename('R', 'First')
    else:
        for old, new in ((spec, 'Between'), (limit, spec), ('Between', limit)):
            project.rename(old, new)
        before = {limit: before[spec], spec: before[limit]}
    done(project, 'undo_last_step', derivation=name, by='A. Person')
    assert {each: content_hash(project[each]) for each in before} == before


def test_why_bringing_up_to_date_is_not_undone_is_true():
    project = shaped()
    limit = project['R'].steps[0]['produced'][0]['name']
    project['S1'] = flat(7.0)
    done(project, 'bring_up_to_date', derivation='R', keep=True)
    project.remove(limit)
    said = request(project, 'undo_last_step', derivation='R', by='A. Person')
    assert said.kind == 'refused'
    assert f'{limit} is not in the project any more' in said.said, said.said
    assert 'was changed after' not in said.said
