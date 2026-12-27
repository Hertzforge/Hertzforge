"""The origin of a source, stated after it was added."""

from __future__ import annotations

from hertzforge.core.environment import HARDWARE, issued_object
from hertzforge.service.ops_environment import _open_now

from .specify_requests import done, flat, lived, request, words


def _open(project):
    found = _open_now(project, project['R'])
    return [each for each in found if each.kind == 'origin_not_stated'], {
        each.finding for each in found if each.kind != 'origin_not_stated'}


def _issued(project):
    limit = project['R'].steps[-1]['produced'][0]['name']
    done(project, 'shape_profile', limit=limit, max_breakpoints=6, keep=True, derivation='R')
    profile = project['R'].steps[-1]['produced'][0]['name']
    done(project, 'add_margin', specification=profile, margin_db=3.0, reason='ours',
         derivation='R')
    for each in _open_now(project, project['R']):
        if each.accepts:
            done(project, 'accept_derivation_finding', derivation='R', finding=each.finding,
                 by='A. Person')
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True)


def test_an_origin_is_stated_of_a_source_that_is_in_already_and_no_step_is_done_again():
    spectra = [flat(1.0), flat(2.0)]
    for each in spectra:
        each.source = None
    project = lived(*spectra)
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='R')
    silent, others = _open(project)
    assert silent
    before = len(project['R'].steps)
    for name in ('S1', 'S2'):
        answer = request(project, 'set_source_origin', 'helper' if name == 'S2' else None,
                         environment='Life', event='E', name=name, origin='measured')
        assert answer.kind == 'ok', answer.said
    # what an agent states waits for a person, as any value it chose does
    assert _open(project) == ([], others | {'An agent chose label of S2'})
    assert len(project['R'].steps) == before
    held = [project['Life']._source('E', name) for name in ('S1', 'S2')]
    assert [each['label'] for each in held] == [HARDWARE, HARDWARE]
    assert [each['chosen']['label']['by'] for each in held] == ['person', 'agent']


def test_an_origin_stated_after_the_issue_leaves_its_stages_done_and_is_said_once():
    spectra = [flat(1.0), flat(2.0)]
    for each in spectra:
        each.source = None
    project = lived(*spectra)
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='R')
    _issued(project)
    answer = words(done(project, 'set_source_origin', environment='Life', event='E', name='S1',
                        origin='measured'))
    said = 'The origin of S1 was changed since issue. No step is to be done again'
    assert said in answer and 'a new revision is needed' in answer
    stages = next(view for view in done(project, 'derivation_stages', derivation='R').views
                  if view.get('title') == 'Stages')['rows']
    assert not [row for row in stages if row[1].startswith('Inputs changed')]
    assert sum(row[2].count(said) for row in stages) == 1
    assert said in words(done(project, 'plan_specifications', environment='Life'))
    (issued,) = project['Life'].issues(project)
    assert issued['label'].endswith('in force')


def test_a_revision_that_was_changed_is_not_listed_as_in_force():
    project = lived(flat(1.0), flat(2.0))
    done(project, 'combine_sources', source='S1', more='S2', keep=True, derivation='R')
    _issued(project)
    (before,) = project['Life'].issues(project)
    done(project, 'remove_environment_source', environment='Life', event='E', name='S2')
    (after,) = project['Life'].issues(project)
    assert before['label'].endswith('in force') and after['label'].endswith('changed since issue')
    assert issued_object(project, before['label']) == after['object'] == issued_object(
        project, after['label'])
