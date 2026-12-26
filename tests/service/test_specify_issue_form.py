"""What issuing asks and says: the name, the findings left open, which specification it revises;
the time on test; and an acceptance taken back."""

from __future__ import annotations

import pytest

from hertzforge.core.derivation import open_findings

from .specify_requests import done, request, words
from .test_specify_next_revision import begun
from .test_specify_redo import shaped

LIFE = 'Life'


def accepted(project, record='R'):
    held = project[record]
    life = project[held.environment]
    for each in open_findings(project, held, life, life.event(held.event)):
        if each.severity == 'blocks':
            done(project, 'accept_derivation_finding', finding=each.finding, by='A. Person',
                 text='seen', derivation=record)
    return project


def looks(project, record='R'):
    held = project[record]
    life = project[held.environment]
    return [each for each in open_findings(project, held, life, life.event(held.event))
            if each.severity == 'look']


def asks(project):
    view = next(each for each in done(project, 'derivation_stages', derivation='R').views
                if each.get('title') == 'What issuing asks')
    return {row[0]: row[1:] for row in view['rows']}


def test_the_findings_left_open_are_stated():
    project = accepted(shaped())
    assert looks(project)
    answer = request(project, 'issue_derivation', derivation='R', by='A. Person')
    assert answer.kind == 'refused' and looks(project)[0].finding in answer.said
    assert not project['R'].frozen
    assert 'open' in asks(project)['with_open'][1]
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True)
    assert project['R'].frozen


def test_a_name_given_is_the_specifications_and_its_object_says_the_revision():
    project = accepted(shaped())
    name = asks(project)['name'][0]
    assert name == f'{project["R"].environment} {project["R"].event}'
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True,
         name='Bracket Vibration')
    life = project[project['R'].environment]
    assert life.specifications[0]['name'] == 'Bracket Vibration'
    assert 'Bracket Vibration Revision A' in project
    assert project['R'].specification['name'] == 'Bracket Vibration Revision A'
    second = begun(project)
    assert second == 'Bracket Vibration Revision B Derivation'
    spec = project[second].steps[1]['produced'][0]['name']
    done(project, 'add_margin', specification=spec, margin_db=6.0, reason='more',
         derivation=second)
    accepted(project, second)
    said = request(project, 'issue_derivation', derivation=second, by='A. Person',
                   with_open=True, name='Another')
    assert said.kind == 'refused' and 'keeps its name' in said.said
    done(project, 'issue_derivation', derivation=second, by='A. Person', with_open=True)
    (entry,) = life.specifications
    made = project[second].specification['name']
    assert made == 'Bracket Vibration Revision B' and made in project
    assert [(each['revision'], each['specification']) for each in entry['revisions']] == [
        ('A', 'Bracket Vibration Revision A'), ('B', made)]


def test_a_second_derivation_of_an_event_says_whether_it_revises():
    project = accepted(shaped())
    done(project, 'issue_derivation', derivation='R', by='A. Person', with_open=True, name='One')
    done(project, 'start_derivation', environment=project['R'].environment,
         event=project['R'].event, name='Again')
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, sigma_db=4.0, derivation='Again')
    limit = project['Again'].steps[-1]['produced'][0]['name']
    done(project, 'shape_profile', max_breakpoints=12, limit=limit, keep=True, derivation='Again')
    accepted(project, 'Again')
    given = {'derivation': 'Again', 'by': 'A. Person', 'with_open': True}
    answer = request(project, 'issue_derivation', **given)
    assert answer.kind == 'refused' and 'One revision A in force' in answer.said
    assert request(project, 'issue_derivation', name='One', **given).kind == 'refused'
    done(project, 'issue_derivation', revises='One', **given)
    (entry,) = project[project['R'].environment].specifications
    assert [each['revision'] for each in entry['revisions']] == ['A', 'B']


def test_a_time_on_test_is_asked_for_and_set():
    project = shaped()
    before = project[project['R'].steps[-1]['produced'][0]['name']]
    assert 'no_test_time' in {each.kind for each in looks(project)}
    spec = project['R'].steps[-1]['produced'][0]['name']
    levels = before.ordinate.copy()
    said = words(done(project, 'set_test_duration', specification=spec,
                      preset='nasa_qualification', derivation='R'))
    assert '2 min' in said and 'NASA-STD-7001' in said
    assert 'no_test_time' not in {each.kind for each in looks(project)}
    assert (project[spec].ordinate == levels).all()
    step = project['R'].steps[-1]
    assert step['params']['test_duration'] == 120.0 and step['presets']
    # its own value, and one a document does not have
    done(project, 'set_test_duration', specification=spec, test_duration=300.0, derivation='R')
    assert project['R'].steps[-1]['params']['test_duration'] == 300.0
    answer = request(project, 'set_test_duration', specification=spec, preset='smc_acceptance',
                     test_duration=90.0, derivation='R')
    assert answer.kind == 'refused' and 'Own value' in answer.said


def test_an_acceptance_is_withdrawn_and_both_acts_are_kept():
    project = accepted(shaped())
    given = {'finding': (project['R'].acceptances[0] if project['R'].acceptances else next(
        each._asdict() for each in looks(project) if each.accepts))['finding']}
    if not project['R'].acceptances:
        done(project, 'accept_derivation_finding', by='A. Persn', derivation='R', **given)
    held = len(project['R'].acceptances)
    agent = request(project, 'withdraw_acceptance', agent='helper', by='A', derivation='R', **given)
    assert agent.kind != 'done' and len(project['R'].acceptances) == held
    done(project, 'withdraw_acceptance', by='A. Person', text='mistyped', derivation='R', **given)
    assert len(project['R'].acceptances) == held - 1
    assert project['R'].history[-1]['what'] == 'withdrawn'
    view = next(each for each in done(project, 'derivation_stages', derivation='R').views
                if each.get('title') == 'What is no longer in it')
    assert view['rows'][-1][1:4] == ['Withdrawn', given['finding'], 'A. Person']


@pytest.mark.parametrize(('environment', 'event', 'name'), [
    ('Truck Climb', 'Climb', 'Truck Climb'), ('Truck climb', 'Climb', 'Truck climb'),
    ('Climb', 'Climb', 'Climb'), ('Life', 'Truck Climb', 'Life Truck Climb'),
    ('Aircraft Climb', 'Craft Climb', 'Aircraft Climb Craft Climb'),
    ('Climb Truck', 'Climb', 'Climb Truck Climb')])
def test_a_first_issues_name_doubles_no_word(environment, event, name):
    from hertzforge.service.ops_specify_check import first_name

    assert first_name(environment, event) == name
