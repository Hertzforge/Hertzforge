"""The policy a signature rests on stays as it was signed for an agent, and the series page and a
report's check say so where a person has put another in its place or taken it out."""

from __future__ import annotations

import pytest

from hertzforge.core.report import Report
from hertzforge.service import agent_levels

from .specify_clients import Client
from .test_specify_series_policy import policy
from .test_specify_tailor import agreed, issued


@pytest.fixture
def signed():
    project = agreed(issued())
    project.add('Report', Report('Report', [
        {'kind': 'text', 'text': '## Results'},
        {'kind': 'plot', 'source': 'Spec', 'mode': 'curves', 'caption': 'Drawn'}],
        features=['skeleton_sections']))
    return project


def said(project):
    person = Client(project)
    return [person.do('test_series', series='Series').said,
            person.do('report_check', report='Report').said]


@pytest.mark.parametrize('method, given', [
    ('project.remove', {'names': ['Policy']}),
    ('project.rename', {'name': 'Policy', 'to': 'Other'})])
def test_an_agent_leaves_the_policy_a_signature_rests_on(signed, method, given):
    held = signed['Policy']
    answer = Client(signed, 'Helper', max(agent_levels.NAMES)).ask(method, **given)
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert 'tailoring policy Policy' in answer.said and 'Tell the person: ' in answer.said
    assert signed['Policy'] is held


def test_what_a_person_does_with_it_is_said(signed):
    assert not any('no longer in the project' in each for each in said(signed))
    person = Client(signed)
    assert person.ask('project.rename', name='Policy', to='Agreed').ok
    assert not any('not the policy signed' in each for each in said(signed))
    assert person.ask('project.remove', names=['Agreed']).ok
    assert all('the policy signed, Agreed, is no longer in the project' in each
               for each in said(signed))
    signed.add('Agreed', policy(40.0))
    assert all('Agreed in the project is not the policy signed' in each for each in said(signed))
