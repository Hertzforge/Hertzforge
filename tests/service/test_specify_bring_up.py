"""Bring Up to Date, Remove Step and Undo Last Step."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import open_findings
from hertzforge.core.environment import content_hash
from hertzforge.service.stale_together import STALE

from .specify_requests import done, flat, request, words
from .test_specify_redo import ran, shaped, stale


def levels(project):
    return {name: content_hash(obj) for name, obj in project.items() if hasattr(obj, 'ordinate')}


def stands(project):
    life = project['Life'] if 'Life' in project else project[project['R'].environment]
    return [each for each in open_findings(project, project['R'], life,
                                           life.event(project['R'].event))
            if each.kind not in ('origin_not_stated',)]


def test_every_stale_step_and_what_follows_is_run_with_its_own_values():
    project = shaped()
    record, names = project['R'], set(project)
    chosen = [step['chosen'] for step in record.steps]
    params = [step['params'] for step in record.steps]
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=5.0, derivation='R')
    said = words(done(project, 'bring_up_to_date', derivation='R'))
    assert 'Shape Profile' in said and 'Add Margin' in said and 'Combine Sources' not in \
        said.split('Run again')[0]
    assert not stale(project) and set(project) == names
    assert [step['chosen'] for step in record.steps][1:] == chosen[1:]
    assert [step['params'] for step in record.steps][1:] == params[1:]


def test_a_changed_source_is_taken_as_it_is_now():
    project = shaped()
    project['S1'] = flat(9.0)
    done(project, 'bring_up_to_date', derivation='R')
    assert not [each for each in stands(project) if 'chang' in each.finding]
    assert ran(project) == ['combine_sources', 'shape_profile', 'add_margin']


def test_nothing_is_run_where_nothing_is_stale():
    project = shaped()
    answer = request(project, 'bring_up_to_date', derivation='R')
    assert answer.kind == 'refused' and 'up to date' in answer.said


def test_a_step_recorded_by_hand_leaves_all_as_it_was():
    project = shaped()
    last = project['R'].steps[-1]['produced'][0]['name']
    done(project, 'add_derivation_step', stage='check_issue', operation='Looked at it',
         reads=last, produced='', derivation='R')
    project['S1'] = flat(9.0)
    before, held = project['R'].as_dict(), levels(project)
    answer = request(project, 'bring_up_to_date', derivation='R')
    assert answer.kind == 'refused' and 'by hand' in answer.said \
        and 'Nothing was changed' in answer.said
    assert project['R'].as_dict() == before and levels(project) == held


def table(project, op, title):
    return next(dict(each) for each in done(project, op, derivation='R').views
                if each.get('title') == title)


def test_many_stale_steps_are_one_finding_and_it_lists_what_would_run():
    project = shaped()
    project['S1'] = flat(9.0)
    rows = [dict(zip([c if isinstance(c, str) else c['name'] for c in held['columns']], row,
                     strict=True)) for held in [table(project, 'open_findings', 'Open findings')]
            for row in held['rows']]
    waits = [row for row in rows if 'chang' in row['Finding'] or 'stale' in row['Finding']]
    assert len(waits) == 1 and waits[0]['What clears it'] == 'Bring everything up to date'
    assert waits[0]['Steps'] == '1, 2, 3' or waits[0]['Steps'] == '1'
    would = table(project, 'derivation_stages', 'What bringing it up to date runs')['rows']
    assert [row[1] for row in would] == ['Combine Sources', 'Shape Profile', 'Add Margin']
    done(project, 'accept_derivation_finding', finding=waits[0]['Finding'], by='A. Person',
         text='seen', derivation='R')
    assert not [each for each in stands(project) if each.kind in STALE]


@pytest.mark.parametrize('op', ['bring_up_to_date', 'undo_last_step', 'remove_derivation_step'])
def test_each_is_a_persons(op):
    project = shaped()
    given = {'step': 1} if op.startswith('remove') else {}
    answer = request(project, op, agent='helper', derivation='R', **given)
    assert answer.kind != 'done' and len(project['R'].steps) == 3


def test_a_step_removed_leaves_what_rests_on_it_stale():
    project = shaped()
    limit = project['R'].steps[0]['produced'][0]['name']
    said = words(done(project, 'remove_derivation_step', derivation='R', step=1, by='A. Person'))
    assert limit in said and limit not in project
    assert ran(project) == ['shape_profile', 'add_margin']
    assert [each.step for each in stands(project) if each.kind == 'input_taken_out'] == [0]
    (gone,) = project['R'].history
    assert (gone['what'], gone['by']['name']) == ('taken_out', 'A. Person')


def test_the_last_step_undone_is_as_before():
    project = shaped()
    before = levels(project)
    done(project, 'add_margin', specification=project['R'].steps[1]['produced'][0]['name'],
         margin_db=6.0, reason='more', derivation='R')
    assert levels(project) != before
    done(project, 'undo_last_step', derivation='R')
    assert levels(project) == before, 'a step done again goes back to what it was'
    done(project, 'undo_last_step', derivation='R')
    assert not stale(project)


def test_an_edit_in_place_is_undone():
    project = shaped()
    spec, before = project['R'].steps[1]['produced'][0]['name'], None
    done(project, 'undo_last_step', derivation='R')
    before = levels(project)
    done(project, 'set_band_edge', specification=spec, kind='abort', side='upper', segments='1',
         decibels=5.0, derivation='R')
    assert levels(project) != before
    done(project, 'undo_last_step', derivation='R')
    assert levels(project) == before and ran(project) == ['combine_sources', 'shape_profile']
