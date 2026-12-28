"""Which findings a person can accept by name, decided for every kind, and why nobody can accept the
others: in the view, in the status, in the refusal, and at every use of the object."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import RECORD_KINDS, WHY_NOT_ACCEPTED, open_findings, stale_in
from hertzforge.core.specify_findings import KINDS
from hertzforge.service import specify_status
from hertzforge.service.stale_together import together

from .specify_states import RECORD, ask, done, flat, state
from .test_specify_stale_products import made, routes

#: nobody can accept one of these, in any state
NEVER = {'environment_missing', 'event_missing', 'agent_chose', 'screened_since', 'step_stale',
         'record_changed', 'input_blocked', 'unit_not_stated', 'source_added', 'source_unread',
         'mark_outside'}
#: nor these, but for the state of them that says who answers for the change
AT_TIMES = {'product_changed', 'model_changed', 'steps_stale'}


def found_in(project):
    life = project.get('Life', None)
    event = next((each for each in life.events if each['name'] == project['Record'].event),
                 None) if life is not None else None
    return open_findings(project, project['Record'], life, event)


def test_every_kind_is_decided_and_says_why():
    assert {kind for kind, why in WHY_NOT_ACCEPTED.items() if why} == NEVER | AT_TIMES
    assert tuple(WHY_NOT_ACCEPTED) == RECORD_KINDS and not set(RECORD_KINDS) & set(KINDS)
    assert all(why.endswith('.') for why in WHY_NOT_ACCEPTED.values() if why)


def stale():
    project, _name = made('random')
    project['Limit Again'] = flat(50.0)
    project.append_step('Record', 'combine', 'project.combine_sources', {}, {}, ['S1'],
                        ['Limit Again'])
    return project


def screened_again():
    """A product of a record that Screen then worked on under the same name."""
    project, _name = made('random')
    record = project['S1']
    record.ordinate = record.ordinate * 2.0
    project.append_step('Record', 'screen', 'project.screen_data', {}, {}, ['S1'], ['S1'])
    return project


def no_environment():
    project, _name = made('random')
    del project['Life']
    return project


def no_event():
    project, _name = made('random')
    project['Life'].remove_event(project['Record'].event)
    return project


def changed_with_no_step():
    project, name = made('random')
    project[name].ordinate = project[name].ordinate * 2.0
    return project


@pytest.mark.parametrize(('make', 'kind'), [
    (stale, 'step_stale'), (screened_again, 'screened_since'),
    (no_environment, 'environment_missing'), (no_event, 'event_missing'),
    (changed_with_no_step, 'product_changed')])
def test_what_nobody_can_accept_is_refused_and_says_why_everywhere(make, kind):
    project = make()
    found = next(each for each in found_in(project) if each.kind == kind)
    assert not found.accepts and found.why_not == WHY_NOT_ACCEPTED[kind]
    said = ask(project, 'accept_derivation_finding', finding=found.finding, by='A. Person',
               **RECORD)
    assert said.kind == 'refused' and found.why_not in said.said
    assert not project['Record'].acceptances
    sent = specify_status.status(project, 'Record', suggestions=False)['findings']
    shown, held = together(found_in(project))
    if found in held:           # listed with the others it is of, as one that nobody can accept
        (found,) = [each for each in shown if each.kind == 'steps_stale']
        said = ask(project, 'accept_derivation_finding', finding=found.finding, by='A. Person',
                   **RECORD)
        assert said.kind == 'refused' and not project['Record'].acceptances
    assert [(each['can_be_accepted'], each['why_not_accepted']) for each in sent
            if each['finding'] == found.finding] == [(False, found.why_not)]
    assert all(each['can_be_accepted'] == (not each['why_not_accepted']) for each in sent)
    # and what a record holds from before opens nothing
    project['Record'].accept(found.finding, 'A. Person')
    assert found in together(found_in(project))[0]


def test_a_product_of_a_record_screened_again_leaves_by_no_route():
    project, name = made('random')
    assert not stale_in(project, name)
    project['S1'].ordinate = project['S1'].ordinate * 2.0
    project.append_step('Record', 'screen', 'project.screen_data', {}, {}, ['S1'], ['S1'])
    (first, *_rest) = stale_in(project, name)
    assert 'as it was before it was worked on at Screen' in first
    assert all(said and first in said for said in routes(project, name, 'random').values())


def test_a_finding_a_person_can_accept_is_sent_without_a_reason_and_accepted():
    project, _names = state('random')
    for each in found_in(project):
        if each.accepts:
            assert each.why_not == ''
            done(project, 'accept_derivation_finding', finding=each.finding, by='A. Person',
                 **RECORD)
            assert each.finding not in {left.finding for left in found_in(project)}
