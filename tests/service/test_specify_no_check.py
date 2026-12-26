"""Issuing a specification that no check was made of: held by a finding a person settles by making
the check or accepting it by name, and the stage says so before the press."""

from __future__ import annotations

import pytest

from hertzforge.core.compliance import specification_rms
from hertzforge.core.derivation import open_findings
from hertzforge.service.ops_environment import _life_now

from . import specify_states as st
from .specify_clients import RECORD, Client
from .test_specify_end_to_end import tables

SAID = 'No check was made of '


@pytest.fixture
def ready():
    """A derivation with nothing else to settle, and its specification."""
    project, names = st.state('random')
    return Client(project), names['spec']


def held(project, spec):
    return [each for each in open_findings(project, project['Record'],
                                           *_life_now(project, project['Record']), spec)
            if each.kind == 'no_check']


def stage(client):
    out = tables(client.do('derivation_stages', **RECORD).result['views'])
    (check,) = [row for row in out['Stages'] if row['Stage'] == 'Check and issue']
    return check, out['What will be issued']


def issue(client, spec, **given):
    return client.op('issue_derivation', specification=spec, by='A. Person', with_open=True,
                     **RECORD, **given)


def test_an_issue_with_no_check_is_held_until_one_is_made(ready):
    person, spec = ready
    refused = issue(person, spec)
    assert not refused.ok and SAID + spec in refused.said
    (found,) = held(person.project, spec)
    assert found.severity == 'blocks' and found.accepts and 'Check Feasibility' in found.action
    person.do('check_feasibility', specification=spec, acceleration=1e4, **RECORD)
    assert held(person.project, spec) == []
    taken = issue(person, spec)
    assert taken.ok, taken.said


def test_a_person_may_issue_without_one_by_name_and_it_is_kept_who_did(ready):
    person, spec = ready
    agent = Client(person.project, 'helper')
    accept = {'finding': SAID + spec, 'by': 'A. Person', 'text': 'It was run before.', **RECORD}
    assert not agent.op('accept_derivation_finding', **accept).ok
    person.do('accept_derivation_finding', **accept)
    assert issue(person, spec).ok
    assert [each['by'] for each in person.project['Record'].acceptances
            if each['finding'] == SAID + spec] == ['A. Person']


def test_a_check_of_the_specification_before_it_changed_is_not_one_of_it(ready):
    person, spec = ready
    person.do('check_feasibility', specification=spec, acceleration=1e4, **RECORD)
    later = person.do('add_margin', specification=spec, preset='nasa_acceptance',
                      **RECORD).added[0]
    assert held(person.project, spec) == [] and len(held(person.project, later)) == 1


def test_a_check_of_what_it_was_before_an_edit_waits_to_be_made_again(ready):
    person, spec = ready
    person.do('check_feasibility', specification=spec, acceleration=1e4, **RECORD)
    person.project[spec].ordinate[:] *= 4.0
    assert not issue(person, spec).ok


def test_the_stage_says_what_will_be_issued_and_that_it_is_not_checked(ready):
    person, spec = ready
    check, rows = stage(person)
    assert 'Not checked' in check['Summary']
    (row,) = [row for row in rows if row['Specification'] == spec]
    assert row['Revision'] == 'A' and row['Name'] and row['Duration']
    level = specification_rms(person.project[spec], 0)
    assert row['Overall level'].split()[1:] == ['m/s²', 'rms']
    assert float(row['Overall level'].split()[0]) == pytest.approx(level, rel=5e-3)
    person.do('check_feasibility', specification=spec, acceleration=1e4, **RECORD)
    assert 'Not checked' not in stage(person)[0]['Summary']


def test_a_check_after_the_issue_adds_no_step(ready):
    person, spec = ready
    person.do('check_feasibility', specification=spec, acceleration=1e4, **RECORD)
    assert issue(person, spec).ok
    count = len(person.project['Record'].steps)
    person.do('check_feasibility', specification=spec, acceleration=1e4, **RECORD)
    assert len(person.project['Record'].steps) == count
    assert held(person.project, spec) == []
