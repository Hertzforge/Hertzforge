"""Accepting a drafted finding or chronology of a report: a person's act where the report draws on
a derivation, for an agent at every level, and otherwise as the levels say."""

from __future__ import annotations

import copy

import pytest

from hertzforge.core.report import Report
from hertzforge.service import agent_levels
from hertzforge.service.protocol import ProtocolError

from .test_hand_edits import run
from .test_specify_shock import service, shaped

FINDING, CHRONOLOGY = 'project.accept_finding', 'project.accept_chronology'


@pytest.fixture
def derived():
    p = service()
    shaped(p)
    return p


def report(p, *blocks):
    p.add('Report', Report('Report', [{'kind': 'text', 'text': '## Results'}, *blocks]))
    p.report_features('Report', enable=('skeleton_sections', 'findings', 'run_sections'))
    run(p, 'project.report_finding', report='Report')


def draws(name):
    return {'kind': 'plot', 'source': name, 'mode': 'curves', 'caption': 'Drawn'}


@pytest.mark.parametrize('source', ['Release shock specification', 'Drop A', 'Record',
                                    '@any:ShockSpecification'])
@pytest.mark.parametrize('decision', ['accept', 'discard'])
def test_a_finding_of_a_derivation_is_a_persons_to_accept(derived, source, decision):
    report(derived, draws(source))
    given = {'report': 'Report', 'number': 'D-1', 'decision': decision}
    if decision == 'accept':
        given['fact'] = 'It rang'
    with pytest.raises(ProtocolError, match="a person's act") as refusal:
        run(derived, FINDING, 'helper', **given)
    assert refusal.value.reason == 'person_only' and 'Record rests on' in str(refusal.value)
    # a person's is asked nothing of the sort
    try:
        run(derived, FINDING, **given)
    except ProtocolError as said:
        assert 'no fact draft waiting' in str(said)


def test_a_chronology_of_a_derivations_runs_is_a_persons_to_accept(derived):
    report(derived)
    with pytest.raises(ProtocolError, match='the derivation Record rests on') as refusal:
        run(derived, CHRONOLOGY, 'helper', report='Report', text='Two drops.')
    assert refusal.value.reason == 'person_only'
    run(derived, CHRONOLOGY, report='Report', text='Two drops.')


def test_outside_a_derivation_the_level_decides():
    p = service()
    report(p, draws('Drop A'))
    run(p, CHRONOLOGY, 'helper', report='Report', text='Two drops.')
    with pytest.raises(ProtocolError, match='no fact draft waiting'):
        run(p, FINDING, 'helper', report='Report', number='D-1')
    for op in (FINDING, CHRONOLOGY):
        assert agent_levels.OPERATIONS[op] == agent_levels.PLAN


def test_a_report_of_something_else_is_no_derivations(derived):
    p = derived
    p.add('Bench', copy.deepcopy(p['Drop A']))
    report(p, draws('Bench'))
    with pytest.raises(ProtocolError, match='no fact draft waiting'):
        run(p, FINDING, 'helper', report='Report', number='D-1')
