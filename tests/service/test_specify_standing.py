"""A step rests on things, not on names: what stands of them is one answer, which the findings,
bringing up to date, removing, undoing and issuing all read."""

from __future__ import annotations

import copy
import random

import pytest
from issue_checks import accept_no_check

from hertzforge.core.derivation import STANDS, open_findings, replay, what_stands
from hertzforge.service.ops_environment import run_operation
from hertzforge.service.stale_together import STALE

from .specify_requests import done, request, words
from .test_specify_sine import SWEPT, with_records

RECORD = {'derivation': 'Record'}
PERSON = {'by': 'A. Person', **RECORD}
RUNS = ('Swept_Run_1', 'Swept_Run_2')


def made(project, step=-1):
    return [entry['name'] for entry in project['Record'].steps[step]['produced']]


def made_by(project, op):
    """What the last step of an operation made."""
    return next([entry['name'] for entry in step['produced']]
                for step in reversed(project['Record'].steps)
                if step['operation'] == f'project.{op}')


def tracked(project, sources=RUNS):
    done(project, 'track_sweep', source=sources[0], more=sources[1], **SWEPT, **RECORD)
    return made_by(project, 'track_sweep')


def limited(project, levels):
    done(project, 'limit_sines', source=levels[0], more=levels[1], statistic='envelope', **RECORD)
    return made(project)[0]


def screened(project):
    done(project, 'screen_data', source=RUNS[0], more=RUNS[1], **RECORD)
    return made(project)


def six_steps(project):
    limit = limited(project, tracked(project))
    done(project, 'shape_sine', limit=limit, **RECORD)
    done(project, 'margin_sine', source=made(project)[0], margin_db=3.0, why='Program', **RECORD)
    done(project, 'notch_sine', source=made(project)[0], how='hand', center_hz=30.0, width_hz=10.0,
         depth_db=3.0, why='Fixture', **RECORD)
    done(project, 'sweep_sine', source=made(project)[0], rate='2 oct/min', **RECORD)
    return made(project)[0]


@pytest.fixture(scope='module')
def _derived():
    project = with_records(*RUNS)
    six_steps(project)
    return project


@pytest.fixture
def derived(_derived):
    return copy.deepcopy(_derived)


def listed(project, specification=None):
    record, life = project['Record'], project['Life']
    return open_findings(project, record, life, life.event(record.event), specification)


def stale(project):
    return [each for each in listed(project) if each.kind in STALE]


def reads_what_is_there(project):
    """Every read of what an earlier step made is of what that step now makes."""
    steps, before = project['Record'].steps, set()
    every = {entry['name'] for step in steps for entry in step['produced']}
    for step in steps:
        for entry in step['reads']:
            assert entry['name'] not in every or entry['name'] in before, (
                step['operation'], entry['name'])
        before |= {entry['name'] for entry in step['produced']}


def test_a_step_done_again_from_the_screened_copies_stands_in_place_of_what_it_made(derived):
    copies = screened(derived)
    assert [each.step for each in stale(derived)], 'the tracking read what was screened since'
    tracked(derived, copies)
    record = derived['Record']
    assert len(record.steps) == 7
    assert [step['operation'] for step in record.steps[:2]] == [
        'project.screen_data', 'project.track_sweep']
    assert not stale(derived)
    assert all(each.state == STANDS for rests in what_stands(derived, record) for each in rests)
    reads_what_is_there(derived)
    accept_no_check(derived)
    asked = request(derived, 'issue_derivation', with_open=True, **PERSON)
    assert asked.kind == 'ok', asked.said
    assert len(derived['Record'].steps) == 7
    again = replay(derived, derived['Record'], run_operation)
    assert again['matches'], [(each['operation'], each['status'], each['why'])
                              for each in again['steps']]


def test_undoing_it_puts_back_what_the_steps_read(derived):
    def read():
        return [(step['operation'], [entry['name'] for entry in step['reads']])
                for step in derived['Record'].steps]

    copies = screened(derived)
    before, waited = read(), stale(derived)
    tracked(derived, copies)
    assert read() != before
    done(derived, 'undo_last_step', **PERSON)
    assert sorted(read()) == sorted(before)
    reads_what_is_there(derived)
    assert len(stale(derived)) == len(waited) == 1


def test_a_limit_done_again_beside_the_old_one_is_what_the_rest_are_run_from(derived):
    levels = tracked(derived, screened(derived))
    done(derived, 'limit_sines', source=levels[0], more=levels[1], statistic='mean_k', **RECORD)
    limit = made_by(derived, 'limit_sines')[0]
    assert stale(derived)
    count = words(done(derived, 'bring_up_to_date', keep=False, **RECORD))
    ran = done(derived, 'bring_up_to_date', **RECORD)
    assert not stale(derived), [each.words for each in stale(derived)]
    rows = next(view['rows'] for view in ran.views if view.get('title') == 'Run again')
    assert f'Steps to run again | {len(rows)}' in count
    shape = next(step for step in derived['Record'].steps
                 if step['operation'] == 'project.shape_sine')
    assert shape['params']['limit'] == limit
    accept_no_check(derived)
    assert request(derived, 'issue_derivation', with_open=True, **PERSON).kind == 'ok'


def test_a_preview_says_what_it_runs_and_changes_nothing(derived):
    screened(derived)
    record = derived['Record']
    before = (len(record.history), [step['at'] for step in record.steps], list(derived))
    said = words(request(derived, 'bring_up_to_date', preview=True, **RECORD))
    assert 'Steps to run again | 6' in said
    assert (len(record.history), [step['at'] for step in record.steps], list(derived)) == before


def test_what_an_issue_refuses_was_listed_whatever_the_last_step_made(derived):
    """The last step made two things, so none of them is what would be issued."""
    screened(derived)
    asked = request(derived, 'issue_derivation', with_open=True, **PERSON)
    assert asked.kind == 'refused'
    assert any(each.words in asked.said for each in listed(derived))


def test_what_is_open_of_an_earlier_specification_can_be_asked(derived):
    earlier = made_by(derived, 'margin_sine')[0]
    asked = done(derived, 'open_findings', specification=earlier, **RECORD)
    shown = [row for view in asked.views if view.get('title') == 'Open findings'
             for row in view['rows']]
    assert len(shown) == len(listed(derived, earlier))
    assert request(derived, 'open_findings', specification='None Such', **RECORD).kind == 'refused'


def _walk(project, rng, acts):
    """One act drawn at random, and what it was."""
    record = project['Record']
    copies = [name for name in project if name.endswith(' Screened')]
    levels = [entry['name'] for step in record.steps
              if step['operation'] == 'project.track_sweep' for entry in step['produced']]
    of = {op: [entry['name'] for step in record.steps if step['operation'] == f'project.{op}'
               for entry in step['produced']]
          for op in ('limit_sines', 'shape_sine', 'margin_sine', 'notch_sine')}
    act = rng.choice(acts)
    if act == 'screen':
        return act, request(project, 'screen_data', source=RUNS[0], more=RUNS[1], **RECORD)
    if act == 'track':
        two = copies if len(copies) == 2 and rng.random() < 0.6 else RUNS
        return act, request(project, 'track_sweep', source=two[0], more=two[1], **SWEPT, **RECORD)
    if act == 'limit' and len(levels) >= 2:
        return act, request(project, 'limit_sines', source=levels[-2], more=levels[-1],
                            statistic=rng.choice(('envelope', 'mean_k')), **RECORD)
    if act == 'shape' and of['limit_sines']:
        return act, request(project, 'shape_sine', limit=rng.choice(of['limit_sines']), **RECORD)
    if act == 'margin' and of['shape_sine']:
        return act, request(project, 'margin_sine', source=rng.choice(of['shape_sine']),
                            margin_db=rng.choice((3.0, 6.0)), why='Program', **RECORD)
    if act == 'sweep' and of['margin_sine']:
        return act, request(project, 'sweep_sine', source=rng.choice(of['margin_sine']),
                            rate='2 oct/min', **RECORD)
    if act == 'remove' and record.steps:
        return act, request(project, 'remove_derivation_step',
                            step=rng.randint(1, len(record.steps)), **PERSON)
    if act == 'undo' and record.steps:
        return act, request(project, 'undo_last_step', **PERSON)
    if act == 'bring':
        return act, request(project, 'bring_up_to_date', **RECORD)
    return act, None


ACTS = ('screen', 'track', 'track', 'limit', 'shape', 'margin', 'sweep', 'remove', 'undo', 'bring')


@pytest.mark.parametrize('seed', range(16))
def test_after_any_acts_an_issue_refuses_only_what_is_listed(derived, seed):
    rng, did = random.Random(seed), []
    for _k in range(7):
        act, answer = _walk(derived, rng, ACTS)
        did.append((act, None if answer is None else (answer.kind, answer.said)))
        assert answer is None or answer.kind != 'crash', did
        trial = copy.deepcopy(derived)
        shown = listed(trial)
        asked = request(trial, 'issue_derivation', with_open=True, **PERSON)
        assert asked.kind != 'crash', (did, asked.said)
        blocks = [each for each in shown if each.severity == 'blocks']
        if asked.kind == 'refused' and not asked.said.startswith('no step has made') \
                and ' specifications: ' not in asked.said:
            assert any(each.words in asked.said for each in blocks), (did, asked.said)
        if stale(derived):
            trial = copy.deepcopy(derived)
            brought = request(trial, 'bring_up_to_date', **RECORD)
            assert brought.kind != 'crash', (did, brought.said)
            if brought.kind == 'refused':
                assert 'step ' in brought.said, (did, brought.said)
            elif stale(trial):
                assert 'Not brought up to date' in words(brought), (
                    did, [each.words for each in stale(trial)])
