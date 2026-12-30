"""What an import brings of a person's acts: from an agent, nothing until a person confirms it at
the station; from a person, what is on that person's word, and said to be."""

from __future__ import annotations

import copy

import pytest

from hertzforge import Project
from hertzforge.core.brought_in import acts, waits
from hertzforge.core.component_map import ComponentMap
from hertzforge.core.environment import content_hash
from hertzforge.core.report import Report
from hertzforge.service import projects
from hertzforge.service.ops_environment import BROUGHT
from hertzforge.service.specify_status import status

from . import specify_states as st
from .specify_clients import RECORD, Client
from .test_specify_issue import with_findings

WAITING = 'not confirmed at this station'


@pytest.fixture(autouse=True)
def _data_folder(tmp_path, monkeypatch):
    """Where an agent may name files."""
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))


def saved(project, path, *names):
    out = Project('Source')
    for name in names or list(project):
        out.add(name, copy.deepcopy(project[name]))
    out.save(path)
    return str(path)


def signed():
    project, _ = st.state('tailor')
    Client(project).do('sign_test_series', policy='Policy', series='Series',
                       phase='before_measuring', by='A. Person')
    # a component, and what a person says stood in its place
    project.new_component('Box', interface=[{'xyz': [0.0, 0.0, 0.0]}])
    project['Box'].state_stood('Life', 'Cruise', 'Flight 1', 'mass_simulator',
                               by={'by': 'person', 'name': 'A. Person'})
    # and a map to it whose one level a person stated
    project.add('Map', ComponentMap('interface', (), ('X',), [
        {'low': 0.0, 'route': 'stated', 'stated': [{'level': 0.01, 'unit': 'g^2/Hz'}],
         'basis': 'Judged', 'chosen': {'by': 'person', 'name': 'A. Person'}}]))
    return project


def reported():
    """A report with a finding that a person entered."""
    project = Project('Reported')
    project.add('Report', Report(features=['skeleton_sections', 'findings']))
    project.report_finding('Report', kind='anomaly', run='R1', fact='The drive stopped.',
                           by={'by': 'person', 'name': 'A. Person'})
    return project


def imported(path, agent=None):
    client = Client(Project('Station'), agent, 1 if agent else 3)
    answer = client.ask('project.import', path=path)
    assert answer.ok, answer.said
    return client, answer


def test_every_kind_that_holds_a_persons_act_can_wait_and_be_confirmed():
    kinds = set()
    for project in (signed(), reported(), *(st.state(name)[0] for name in st.STATES)):
        for obj in project.values():
            if acts(obj):
                kinds.add(projects.kind_of(obj))
                assert hasattr(obj, 'brought'), projects.kind_of(obj)
    assert kinds == set(BROUGHT)


@pytest.mark.parametrize('kind', BROUGHT)
def test_an_agents_import_holds_nothing_until_a_person_confirms_it(tmp_path, kind):
    source = signed() if kind != 'report' else reported()
    name, obj = next((name, obj) for name, obj in source.items() if projects.kind_of(obj) == kind)
    was = content_hash(obj)
    client, answer = imported(saved(source, tmp_path / 'a.hforge'), 'Helper')
    there = client.project
    assert waits(there[name]) == bool(acts(obj)) and WAITING in answer.said
    refused = client.op('confirm_brought_in', object=name, by='A. Person')
    assert not refused.ok and waits(there[name])
    # a rename, a copy and a save lose nothing of it
    assert client.ask('project.rename', name=name, to='Renamed').ok
    assert client.ask('project.duplicate', names=['Renamed']).ok
    there.save(tmp_path / 'b.hforge')
    again = Project.open(tmp_path / 'b.hforge')
    assert all(waits(each) for each in again.values()
               if projects.kind_of(each) == kind)
    brought = imported(str(tmp_path / 'b.hforge'))[0].project     # by a person, unconfirmed yet
    assert waits(brought['Renamed'])
    person = Client(again)
    said = person.do('confirm_brought_in', object='Renamed', by='A. Person').said
    held = again['Renamed'].brought['confirmed']
    assert held['by'] == 'A. Person' and held['at'] and held['sha256'] == was
    assert was in said and 'cannot be checked' in said and not waits(again['Renamed'])
    # confirmed there, and brought here by an agent again: a file does not say that for it
    again.save(tmp_path / 'c.hforge')
    assert waits(imported(str(tmp_path / 'c.hforge'), 'Helper')[0].project['Renamed'])


@pytest.mark.parametrize('suffix', ['.hforge', '.mat', '.h5'])
def test_a_report_an_agent_brings_goes_nowhere_as_a_persons(tmp_path, suffix):
    """What a file says a person entered, accepted or issued in a report."""
    source = reported()
    source['Report'].identity = {'status': 'issued', 'record': [
        {'number': 'R-1', 'status': 'issued', 'sha256': '0' * 64}]}
    # the finding, who wrote the fact in it (each part of a finding names its writer), the issue
    assert acts(source['Report']) == 3
    source.save(tmp_path / 'a.hforge')
    client, _ = imported(str(tmp_path / 'a.hforge'), 'Helper')
    client.project.save(tmp_path / f'b{suffix}')
    project = Project.open(tmp_path / f'b{suffix}')
    assert waits(project['Report'])
    for who in ('Helper', None):
        answer = Client(project, who).ask('report.export', name='Report', anyway=True,
                                          path=str(tmp_path / 'page.html'))
        assert not answer.ok and WAITING in answer.said and 'Confirm Import' in answer.said
    assert not (tmp_path / 'page.html').exists()
    person = Client(project)
    assert WAITING in person.op('report_finding', report='Report').said
    person.do('confirm_brought_in', object='Report', by='B. Person')
    assert WAITING not in person.op('report_finding', report='Report').said
    # one an agent makes holds nothing of a person's, and waits for nobody
    plain = Project('Plain')
    plain.add('Report', Report())
    plain.save(tmp_path / 'c.hforge')
    assert not waits(imported(str(tmp_path / 'c.hforge'), 'Helper')[0].project['Report'])


def test_a_signature_an_agent_brings_does_not_stand(tmp_path):
    path = saved(signed(), tmp_path / 'a.hforge')
    client, _ = imported(path, 'Helper')
    series, policy = client.project['Series'], client.project['Policy']
    assert series.signed('before_measuring') is None and WAITING in policy.not_standing
    assert any(WAITING in each for each in series.changed_since('before_measuring'))
    person = Client(client.project)
    assert WAITING in person.do('test_series', series='Series').said
    # signed under a policy that does not stand is not signed
    refused = person.op('sign_test_series', policy='Policy', series='Series',
                        phase='before_measuring', by='B. Person')
    assert not refused.ok and WAITING in refused.said
    person.do('confirm_brought_in', object='Policy', by='B. Person')
    # signed again at the station it stands, whatever came with it
    person.do('sign_test_series', policy='Policy', series='Series', phase='before_measuring',
              by='B. Person')
    assert series.signed('before_measuring')['by'] == 'B. Person'
    assert waits(series)


def test_a_person_brings_a_signature_on_their_word_and_it_says_so(tmp_path):
    client, answer = imported(saved(signed(), tmp_path / 'a.hforge'))
    assert client.project['Series'].signed('before_measuring')['by'] == 'A. Person'
    assert not client.project['Policy'].not_standing
    for said in (answer.said, client.do('test_series', series='Series').said):
        assert 'who gave it is a name in the file, which cannot be checked' in said


def test_a_series_file_an_agent_reads_is_brought_in_the_same(tmp_path):
    project = signed()
    Client(project).do('write_test_series', series='Series', path=str(tmp_path / 's.json'))
    agent = Client(project, 'Helper', 1)
    name = agent.do('read_test_series', path=str(tmp_path / 's.json'), name='Read').added[0]
    assert project[name].signed('before_measuring') is None and waits(project[name])


def test_an_acceptance_an_agent_brings_settles_nothing(tmp_path):
    project = with_findings()
    finding = next(each for each in status(project, 'Record')['findings']
                   if each['severity'] == 'blocks')['finding']
    Client(project).do('accept_derivation_finding', finding=finding, by='A. Person', **RECORD)
    client, _ = imported(saved(project, tmp_path / 'a.hforge'), 'Helper')

    def blocks():
        return finding in [each['finding'] for each in status(client.project, 'Record')['findings']
                           if each['severity'] == 'blocks']
    assert blocks() and not client.project['Record'].acceptances
    assert 'project.confirm_brought_in' in [
        each['operation'] for each in status(client.project, 'Record')['for_a_person']]
    person = Client(client.project)
    refused = person.op('issue_derivation', by='A. Person', **RECORD)
    assert not refused.ok and WAITING in refused.said
    person.do('confirm_brought_in', object='Record', by='A. Person')
    assert not blocks() and client.project['Record'].acceptances


def test_an_issue_an_agent_brings_is_used_nowhere_until_it_is_confirmed(tmp_path):
    project, names = st.state('issued')
    spec = names['spec']
    client, _ = imported(saved(project, tmp_path / 'a.hforge'), 'Helper')
    person = Client(client.project)
    ways = [('op.run', {'op': 'project.issue_to_random', 'params': {'specification': spec}}),
            ('op.run', {'op': 'project.save_as', 'params': {
                'object': spec, 'path': str(tmp_path / 'out.hforge')}}),
            ('project.drag_out', {'names': [spec]})]
    for method, params in ways:
        refused = person.ask(method, **params)
        assert not refused.ok and WAITING in refused.said, (method, refused.said)
    for name in ('Record', 'Life'):
        person.do('confirm_brought_in', object=name, by='A. Person')
    for method, params in ways:
        answer = person.ask(method, **params)
        assert answer.ok, (method, answer.said)


def test_one_press_confirms_all_an_agent_brought_from_one_file(tmp_path):
    project, _names = st.state('issued')
    client, _ = imported(saved(project, tmp_path / 'a.hforge'), 'Helper')
    there = client.project
    held = [name for name, obj in there.items() if waits(obj)]
    assert len(held) > 1
    said = {each['name']: each['brought_from'] for each in projects.summary(
        projects.OpenProject(there))['objects'] if 'brought_from' in each}
    assert set(said) == set(held) and {tuple(each.values()) for each in said.values()} == {
        ('a.hforge', 'Helper')}
    other = there[held[-1]]
    other.brought['file'] = 'b.hforge'
    answer = Client(there).do('confirm_brought_in', object=held[0], by='A. Person', whole_file=True)
    assert [name for name in held if waits(there[name])] == [held[-1]]
    assert ', '.join(held[:-1]) in answer.said and 'T00:' not in str(answer.result['views'])
