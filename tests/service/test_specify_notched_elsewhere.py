"""A person's notch or limit, and a second derivation from the same sources: it is allowed, and
said once, as a look that a person accepts."""

from __future__ import annotations

from hertzforge.core.derivation import open_findings

from .specify_clients import Client
from .test_specify_notch_kept import notched  # noqa: F401 (fixture)
from .test_specify_persons_notch import undone
from .test_specify_tailor import accept_no_check, cache, flight  # noqa: F401 (fixture)

KIND = 'person_set_elsewhere'


def said(project, name):
    record = project[name]
    life = project['Life']
    return [each for each in open_findings(project, record, life, life.event(record.event))
            if each.kind == KIND]


def second(project, sources=('Flight 1', 'Flight 2'), unit=''):
    """An agent's derivation in an event of its own, from the same sources."""
    agent = Client(project, 'Helper')
    for op, given in (
            ('add_environment_event', {'event': 'Ascent', 'kind': 'random', 'duration_s': 60.0,
                                       'occurrences': 10}),
            *(('add_environment_source', {'event': 'Ascent', 'source': source,
                                          'source_class': 'field', 'unit': unit})
              for source in sources),
            ('start_derivation', {'event': 'Ascent', 'name': 'Second'})):
        answer = agent.op(op, environment='Life', **given)
        assert answer.ok, answer.said
    answer = agent.op('derive_specification', source=sources[0], more='\n'.join(sources[1:]),
                      derivation='Second')
    assert answer.ok, answer.said


def test_a_notch_set_from_the_same_sources_is_said_once_and_holds_nothing(notched):  # noqa: F811
    project, name, _made = notched
    second(project)
    (found,) = said(project, 'Second')
    assert (found.severity, found.accepts, found.stage) == ('look', True, 'check_issue')
    assert '224 to 360 Hz' in found.finding and f' in {name}, derived from Flight 1' in found.finding
    assert found.finding.startswith('A person notched ')
    assert 'has no such notch' in found.finding
    # the derivation that has it is not told of it, and the other rule says nothing of another event
    assert not said(project, name) and not undone(project, 'Second')


def test_a_person_accepts_it_and_an_agent_does_not(notched):  # noqa: F811
    project, _name, _made = notched
    second(project)
    (found,) = said(project, 'Second')
    given = {'derivation': 'Second', 'finding': found.finding, 'text': 'Another mounting'}
    assert not Client(project, 'Helper').op('accept_derivation_finding', **given).ok
    answer = Client(project).op('accept_derivation_finding', by='A. Person', **given)
    assert answer.ok, answer.said
    assert not said(project, 'Second')


def test_the_issue_goes_on_and_the_report_says_it(notched):  # noqa: F811
    project, _name, _made = notched
    second(project)
    accept_no_check(project)
    answer = Client(project).op('issue_derivation', derivation='Second', by='A. Person',
                                approve_agent=True, with_open=True)
    assert answer.ok, answer.said
    assert any('A person notched ' in str(each) for each in project['Second'].issued.values())


def test_nothing_is_said_of_other_sources(notched):  # noqa: F811
    project, _name, _made = notched
    project.add('Flight 9', flight(0.011))
    second(project, ('Flight 9',))
    assert not said(project, 'Second')


def test_nothing_is_said_where_the_source_is_stated_to_be_of_another_article(notched):  # noqa: F811
    project, name, _made = notched
    for source in project['Life'].event(project[name].event)['sources']:
        source['unit'] = 'Unit 1'
    second(project, unit='Unit 2')
    assert not said(project, 'Second')
