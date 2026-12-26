"""The next revision of an issued specification: what it starts with, and what it is called."""

from __future__ import annotations

from hertzforge.core.derivation import open_findings

from .specify_requests import done, request
from .test_specify_redo import shaped


def issued():
    project = shaped()
    record = project['R']
    life = project[record.environment]
    spec = record.steps[-1]['produced'][0]['name']
    for each in open_findings(project, record, life, life.event(record.event)):
        if each.severity == 'blocks':
            done(project, 'accept_derivation_finding', finding=each.finding, by='A. Person',
                 text='seen', derivation='R')
    done(project, 'issue_derivation', with_open=True, derivation='R', by='A. Person', specification=spec)
    return project, spec


def begun(project, **given):
    before = set(project)
    done(project, 'start_derivation', environment=project['R'].environment,
         event=project['R'].event, revises='R', **given)
    (name,) = set(project) - before
    return name


def test_it_opens_with_every_step_and_the_name_of_its_specification():
    project, spec = issued()
    name = begun(project)
    assert name == f'{spec} Revision B Derivation'
    assert [each['operation'] for each in project[name].steps] == [
        each['operation'] for each in project['R'].steps]
    assert not project[name].history


def test_a_step_left_out_is_in_its_history_and_what_rests_on_it_is_stale():
    project, _spec = issued()
    name = begun(project, steps_kept='1, 3', by='A. Person')
    record = project[name]
    assert [each['operation'] for each in record.steps] == ['project.combine_sources',
                                                            'project.add_margin']
    assert [(each['what'], each['number']) for each in record.history] == [('not_kept', 2)]
    assert 1 in {each.step for each in open_findings(project, record)
                 if each.kind == 'input_taken_out'}


def test_none_and_a_step_there_is_not():
    project, _spec = issued()
    assert project[begun(project, steps_kept='none')].steps == []
    answer = request(project, 'start_derivation', environment=project['R'].environment,
                     event=project['R'].event, revises='R', steps_kept='1-9')
    assert answer.kind != 'done' and 'steps 1 to 3' in answer.said
