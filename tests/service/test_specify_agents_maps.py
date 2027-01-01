"""An axis taken from maps an agent made: the agent's choices are in the derivation that holds the maps,
which has no specification of its own to issue. The person who issues the axis is told of them there,
and approves them with it. Every matrix here is simulated."""

from __future__ import annotations

import copy

import pytest
from issue_checks import accept_no_check

from hertzforge.core.derivation import since_issue
from hertzforge.service.specify_status import status

from .specify_states import ask, done, state
from .test_specify_derive_component import record
from .test_specify_single_axis import OWN, derivation, single, still_open, taken

HELPER = 'Helper'
MAPS = 'Cruise at Box Derivation'


def an_axis(maps_by, axis_by=HELPER):
    """A project whose maps `maps_by` made, with a specification along Z that `axis_by` made, and
    what a person sends to issue it."""
    p, _names = state('map')
    p.add('Run 2', record(5))
    done(p, 'add_environment_source', environment='Life', event='Cruise', source='Run 2',
         source_class='field', uncertainty_db=1.5)
    done(p, 'derive_for_component', maps_by, environment='Life', map='Map', keep=True)
    single(p, axis_by, axes='Z')
    where = {'derivation': derivation(p, 'Z')}
    first, second = taken(p, 'Z').values()
    (limit,) = done(p, 'combine_sources', axis_by, source=first, more=second, statistic='envelope',
                    keep=True, **where)
    (made,) = done(p, 'shape_profile', axis_by, limit=limit, max_breakpoints=5, keep=True, **where)
    accept_no_check(p)
    return p, {**where, 'specification': made, 'by': 'A. Person', 'with_open': True}


@pytest.fixture(scope='module')
def _agents():
    return an_axis(HELPER)


@pytest.fixture
def agents(_agents):
    p, given = _agents
    return copy.deepcopy(p), given


def chosen_by_an_agent(p, name):
    return [each for step in p[name].steps for each in step['chosen'].values() if each['by'] == 'agent']


def test_a_person_is_told_what_an_agent_chose_in_the_derivation_that_holds_the_maps(agents):
    p, given = agents
    assert len(p[MAPS].unapproved()) == 4
    said = ask(p, 'issue_derivation', **given)
    assert said.kind == 'refused' and 'approve them to issue' in said.said
    for each in (f'at the gauges in step 1 of {MAPS}', f'Map to the component in step 2 of {MAPS}',
                 'Axis in step 1,'):
        assert each in said.said, each
    # in Python the same
    with pytest.raises(ValueError, match=f'map in step 1 of {MAPS}.*no person has approved it'):
        p.issue_derivation(given['derivation'], 'A. Person', given['specification'])
    assert not p[given['derivation']].frozen and len(p[MAPS].unapproved()) == 4
    # it is one finding, which names the derivation, and no longer blocks for good
    held = [each for each in still_open(p, 'Z') if each.severity == 'blocks']
    assert [each.kind for each in held] == ['agent_chose', 'agent_chose']
    (there,) = [each for each in held if each.finding.startswith(f'{MAPS}: An agent chose in step 1: ')]
    assert 'Map to the component' in there.finding and not there.accepts
    listed = [each for each in status(p, given['derivation'], False)['to_approve']
              if each.get('derivation')]
    assert {each['derivation'] for each in listed} == {MAPS} and len(listed) == 4
    assert {each['agent'] for each in listed} == {HELPER}


def test_who_issues_the_axis_approves_what_the_agent_chose_of_the_maps_too(agents):
    p, given = agents
    said = ask(p, 'issue_derivation', approve_agent=True, **given)
    assert said.kind == 'ok', said.said
    axis = p[given['derivation']]
    assert axis.revision == 'A' and axis.intact
    # in the derivation that holds them, which is still open
    assert not p[MAPS].frozen and p[MAPS].unapproved() == []
    held = chosen_by_an_agent(p, MAPS)
    assert len(held) == 4 and {each['approved_by'] for each in held} == {'A. Person'}
    assert since_issue(axis, p) == []
    # the issue keeps that they were approved with it, and says nothing there still waits
    kept = [each for each in axis.issued['findings'] if each['finding'].startswith(f'{MAPS}: An agent chose')]
    assert [each['approved_by'] for each in kept] == ['A. Person']
    (below,) = [each for each in axis.issued['chain'] if each['derivation'] == MAPS]
    assert not [each for each in below['open'] if 'An agent chose' in each['finding']]
    # and the next axis asks for no more of the maps
    single(p, axes='X')
    assert not [each for each in still_open(p, 'X') if each.kind == 'agent_chose']


def test_an_issue_that_is_refused_approves_nothing(agents):
    p, given = agents
    p[given['specification']].ordinate = p[given['specification']].ordinate * 2.0
    said = ask(p, 'issue_derivation', approve_agent=True, **given)
    assert said.kind == 'refused' and 'changed since step 4 made it' in said.said
    assert len(p[MAPS].unapproved()) == 4 and p[given['derivation']].unapproved()


def test_what_an_agent_said_of_the_components_event_is_approved_with_the_axis(agents):
    p, given = agents
    p[OWN].event('Cruise')['chosen']['location'] = {'by': 'agent', 'name': HELPER}
    assert p[OWN].unapproved('Cruise') == [('Cruise', 'location')]
    said = ask(p, 'issue_derivation', **given)
    assert f'location of Cruise, which {MAPS} is of' in said.said
    assert ask(p, 'issue_derivation', approve_agent=True, **given).kind == 'ok'
    assert p[OWN].unapproved('Cruise') == []


@pytest.mark.parametrize('ticked', [False, True])
def test_an_agent_issues_and_approves_neither(agents, ticked):
    p, given = agents
    said = ask(p, 'issue_derivation', HELPER, approve_agent=ticked, **given)
    assert said.kind == 'refused' and 'person' in said.said
    assert not p[given['derivation']].frozen and len(p[MAPS].unapproved()) == 4
    assert not [each for each in chosen_by_an_agent(p, MAPS) if each.get('approved_by')]


@pytest.mark.parametrize('axis_by', [None, HELPER])
def test_maps_a_person_made_ask_for_no_approval(axis_by):
    p, given = an_axis(None, axis_by)
    said = ask(p, 'issue_derivation', **given)
    if axis_by is None:
        assert said.kind == 'ok', said.said
    else:
        assert said.kind == 'refused' and MAPS not in said.said
        assert ask(p, 'issue_derivation', approve_agent=True, **given).kind == 'ok'
    assert not [each for step in p[MAPS].steps for each in step['chosen'].values() if 'approved_by' in each]
