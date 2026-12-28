"""What an agent is told when it is refused, and what a person is told of its choices and of a
limit that was not the one used."""

import pytest

from hertzforge import Project
from hertzforge.core.derivation import open_findings
from hertzforge.service import agent_levels

from .specify_clients import Client
from .test_specify_tailor import WATCHED, agreed, article, issued

ALONE = [f'{name}' for table in (agent_levels.OPERATIONS, agent_levels.METHODS)
         for name, need in table.items() if need is None]


@pytest.mark.parametrize('what', ALONE)
def test_a_refusal_says_what_the_agent_may_do_and_tells_the_person(what):
    method, params = ('op.run', {'op': what}) if what in agent_levels.OPERATIONS else (what, {})
    with pytest.raises(Exception, match='You may .*Tell the person: '):
        agent_levels.admit(3, 'Helper', method, params)


def test_a_level_too_low_says_what_is_open_and_what_to_tell():
    with pytest.raises(Exception, match='needs level 2.*You may run the operations.*Tell the '
                                        'person: what you did is on your connection only'):
        agent_levels.admit(1, 'Helper', 'project.save', {})


def limited(value):
    return article(limits=[{'channel': 2, 'statistic': 'psd', 'value': value}])


def test_the_model_s_limit_that_governs_is_named_with_its_value():
    project = issued(limited(1.0))
    project['Policy'].classes['notches']['bands'][0]['deepest_db'] = 0.5
    agreed(project)
    given = {'article_model': 'Bracket', 'policy': 'Policy', 'derivation': 'Record'}
    said = 'model\'s limit of 1 g²/Hz at 102Z+ is lower than the 8 g²/Hz typed and was used'
    refusal = Client(project, 'Helper').op('tailor_specification', limits=f'{WATCHED}: 8', **given)
    assert not refusal.ok
    assert said in refusal.said, refusal.said
    answer = Client(project).do('tailor_specification', limits=f'{WATCHED}: 8', **given)
    assert said in answer.said


def test_what_an_agent_chose_is_listed_by_label_and_value():
    from .specify_requests import done
    from .test_specify_revisions_apart import derived

    project = derived(2.0)
    done(project, 'scale_specification', agent='Helper', specification=next(reversed(project)),
         decibels=1.5, derivation='R')
    life = project[project['R'].environment]
    (found,) = [each for each in open_findings(project, project['R'], life, life.event(
        project['R'].event)) if each.kind == 'agent_chose']
    assert f'in step {len(project["R"].steps)}: ' in found.finding
    assert 'Change 1.5 dB' in found.finding, found.finding


def test_a_refusal_goes_on_to_what_there_is():
    project = issued()
    agent = Client(project, 'Helper', agent_levels.PLAN)
    for name in ('', 'Nothing of the kind'):
        answer = agent.ask('project.derivation_status', derivation=name)
        assert not answer.ok and 'it has Record' in answer.said, answer.said
    none = Client(Project('Empty'), 'Helper', agent_levels.PLAN)
    assert 'project.start_derivation' in none.ask('project.derivation_status', derivation='').said
    # and never to what only a person may run
    answer = agent.op('add_derivation_step', derivation='Record', stage='check_issue',
                      operation='project.issue_derivation')
    assert not answer.ok and answer.error['reason'] == 'person_only', answer.said
    assert 'Tell the person: ' in answer.said and ': run it' not in answer.said
