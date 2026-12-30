"""A refused step changes nothing: not an object, not what one holds, not a line of the journal.

An operation's record of its step is the last thing it does, so what the record refuses is refused
after everything else is done. Every operation is run into that."""

from __future__ import annotations

import pytest

from hertzforge import Project
from hertzforge.service import views
from hertzforge.service.protocol import refused

from .specify_projects import OPERATIONS, REQUESTS, asked
from .specify_requests import request, state, words

#: takes a derivation to read what was done in it, or to take of that something back, and records
#: no step
READINGS = {'suggest_reduction', 'derivation_stages', 'open_findings', 'replay_derivation',
            'write_reference_folder', 'issue_derivation', 'accept_derivation_finding',
            'answer_changed_source', 'withdraw_acceptance', 'remove_derivation_step',
            'undo_last_step', 'add_assumption', 'take_back_assumption',
            'sheet_assumptions'}
#: runs other operations, and says of one that is refused that it stopped there
RUNS_OTHERS = {'run_all_stages'}
#: runs another operation on every record of an environment, each a step of a derivation it starts
#: or finds and so is not given: what it makes is of use whole, so one step refused refuses it all
RECORDS_IN_ITS_OWN = {'derive_for_component', 'derive_single_axis'}

#: change the project and record no step
CHANGES = {op for op in REQUESTS if 'derivation' not in asked(op)[1]} | READINGS


def test_every_operation_has_a_request():
    assert set(REQUESTS) == set(OPERATIONS)


def _refuses(self, *args, **kwargs):
    raise ValueError('this record takes no more')


@pytest.mark.parametrize('op', sorted(REQUESTS))
def test_a_step_refused_when_it_is_recorded_leaves_the_project_as_it_was(
        op, monkeypatch, tmp_path):
    project, params = asked(op, tmp_path / 'out')
    before = state(project)
    recorded = []
    append = Project.append_step
    if op in RUNS_OTHERS:
        monkeypatch.setattr(Project, 'append_step', _refuses)
        answer = request(project, op, **params)
        assert answer.kind == 'ok' and 'takes no more' in words(answer), answer.said
        assert state(project) == before
        return

    def refuses(self, *args, **kwargs):
        # refused with everything done, the step itself written
        recorded.append(append(self, *args, **kwargs))
        raise ValueError('this record takes no more')

    monkeypatch.setattr(Project, 'append_step', refuses)
    answer = request(project, op, **params)
    assert bool(recorded) == ('derivation' in params and op not in READINGS
                              or op in RECORDS_IN_ITS_OWN)
    if recorded:
        assert (answer.kind, 'takes no more' in answer.said) == ('refused', True), answer.said
    else:
        assert answer.kind == 'ok', answer.said
    if recorded or op not in CHANGES:
        assert state(project) == before


@pytest.mark.parametrize('op', sorted(REQUESTS))
def test_what_is_refused_once_all_is_done_leaves_the_project_as_it_was(op, monkeypatch, tmp_path):
    """The answer is made last, after every step and every object: refused there, nothing of them
    is left."""
    project, params = asked(op, tmp_path / 'out')
    before, journal = state(project), list(project.journal)

    def refuses(*args, **kwargs):
        raise refused('no answer')

    for made in ('table', 'reading', 'spectrum', 'row'):
        monkeypatch.setattr(views, made, refuses)
    answer = request(project, op, **params)
    assert answer.kind == 'refused' and 'no answer' in answer.said
    assert state(project) == before and project.journal == journal


@pytest.mark.parametrize(('op', 'late'), [
    ('screen_data', {'interval_s': 1e12}), ('add_margin', {'reason': 'a\x00b'}),
    ('compress_test', {'name': 'a\x00b'}), ('damage_test', {'basis': 'a\x00b'}),
    ('add_derivation_step', {
        'operation': 'project.generate_signal', 'run': True, 'produced': '',
        'params': '{"source": "Flight 1"}', 'note': 'a\x00b'})])
def test_an_input_that_is_refused_late_leaves_the_project_as_it_was(op, late):
    project, params = asked(op)
    before = state(project)
    answer = request(project, op, **{**params, **late})
    assert answer.kind == 'refused', answer.said
    if 'interval_s' in late:
        assert 'so many do not fit at a sample interval of' in answer.said
    assert state(project) == before


def test_what_is_refused_is_answered_after():
    """Nothing is left that stops the same step, asked rightly."""
    project, params = asked('screen_data')
    assert request(project, 'screen_data', **{**params, 'interval_s': 1e300}).kind == 'refused'
    answer = request(project, 'screen_data', **params)
    assert answer.kind == 'ok', answer.said
    assert 'Flight Screened' in words(answer)
