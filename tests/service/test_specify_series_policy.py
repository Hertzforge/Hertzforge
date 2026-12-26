"""An agent tailors under the policy a series was signed with, and under no other.

A policy a person signed for something else stands, and says nothing of this series."""

from __future__ import annotations

import pytest

from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.service import agent_levels
from hertzforge.service import ops_specify_tailor as ops

from .specify_clients import Client
from .test_specify_tailor import LIMITS, agreed, issued

GIVEN = {'derivation': 'Record', 'article_model': 'Bracket', 'limits': LIMITS}
OP = ops.TAILOR.removeprefix('project.')


def policy(deepest):
    return TailoringPolicy('A. Person', deepest, 1.0, 2, [(20.0, 100.0)],
                           classes={'feasibility': {'state': 'without_person'}})


@pytest.fixture
def two():
    """A series signed with a policy, beside another policy a person signed."""
    project = agreed(issued())
    project.add('Wide', policy(40.0))
    return project


def refused(answer, *words):
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    for each in ('only under the policy a series was signed with', *words):
        assert each in answer.said, answer.said


@pytest.mark.parametrize('level', [agent_levels.PLAN, max(agent_levels.NAMES)])
def test_another_policy_a_person_signed_is_not_this_series(two, level):
    agent, before = Client(two, 'Helper', level), set(two)
    refused(agent.op(OP, policy='Wide', **GIVEN), 'Series was signed with Policy', 'names Wide')
    assert set(two) == before
    assert agent.op(OP, policy='Policy', **GIVEN).ok


def test_the_policy_is_known_by_its_content_and_not_its_name(two):
    person = Client(two)
    for name, to in (('Policy', 'Agreed'), ('Wide', 'Policy')):
        assert person.ask('project.rename', name=name, to=to).ok
    agent = Client(two, 'Helper', agent_levels.PLAN)
    refused(agent.op(OP, policy='Policy', **GIVEN), 'Series was signed with Agreed')
    assert agent.op(OP, policy='Agreed', **GIVEN).ok


def test_a_check_takes_no_other_policy_either(two):
    """A policy may let a check stand without a person, so it is held to the same."""
    agent = Client(two, 'Helper', agent_levels.PLAN)
    person = Client(two)
    person.do('start_derivation', environment='Life', event='Cruise', name='Next',
              revises='Record', steps_kept='all')
    given = {'derivation': 'Next', 'specification': 'Spec', 'article_model': 'Bracket'}
    person.do(ops.ATTACH.removeprefix('project.'), policy='Policy', **given)
    refused(agent.op('tailor_feasibility', policy='Wide', **given), 'names Wide')
    assert agent.op('tailor_feasibility', policy='Policy', **given).ok


def test_a_person_tailors_under_any(two):
    assert Client(two).op(OP, policy='Wide', **GIVEN).ok
