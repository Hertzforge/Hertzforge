"""Whose a project file is: an agent never saves over one a person has open or last saved here, and
a person who opens one an agent saved is told whose it is and what the agent did in it."""

from __future__ import annotations

import pytest

from hertzforge import Project
from hertzforge.service import recovery, station_saves

from .specify_clients import RECORD, Client
from .specify_states import flat, life_of
from .test_station_saves import opened, saved


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))
    (tmp_path / 'data').mkdir()
    return tmp_path / 'data'


def test_an_agent_never_saves_over_what_a_person_last_saved(data):
    path = saved(Project('Plain'), data / 'a.hforge')
    held = path.read_bytes()
    station_saves.OPEN.clear()                         # the page that saved it is closed
    agent, _answer = opened(path)
    agent = Client(agent.project, 'Helper')
    for given in ({}, {'overwrite': True}, {'path': str(path), 'overwrite': True}):
        answer = agent.ask('project.save', **{'path': str(path), **given})
        assert not answer.ok and answer.error['reason'] == 'persons_file', answer.said
        assert 'last saved by a person' in answer.said and '"a, by Helper.hforge"' in answer.said
    # an operation that writes a file is held to it too
    assert path.read_bytes() == held
    saved(agent.project, data / 'a, by Helper.hforge', agent='Helper')
    # its own it may save again, until a person saves it
    saved(agent.project, data / 'a, by Helper.hforge', agent='Helper')
    person, _answer = opened(data / 'a, by Helper.hforge', agent=None)
    assert person.ask('project.save').ok
    assert not agent.ask('project.save', path=str(data / 'a, by Helper.hforge'),
                         overwrite=True).ok


def test_an_agent_never_saves_over_what_a_person_has_open(data):
    path = saved(Project('Plain'), data / 'a.hforge', agent='Helper')
    person, _answer = opened(path, agent=None)
    agent = Client(person.project, 'Helper')
    answer = agent.ask('project.save', path=str(path), overwrite=True)
    assert not answer.ok and 'is open at the station' in answer.said, answer.said


def test_a_project_an_agent_saved_says_whose_it_is_and_which_steps(data, validate):
    project = life_of(flat(1.0), flat(2.0))
    Client(project).do('combine_sources', source='S1', more='S2', statistic='envelope', keep=True,
                       **RECORD)
    limit = project['Record'].steps[-1]['produced'][0]['name']
    agent = Client(project, 'Helper')
    agent.do('shape_profile', limit=limit, max_breakpoints=4, keep=True, **RECORD)
    path = saved(project, data / 'a.hforge', agent='Helper')
    person, answer = opened(path, agent=None)
    summary = answer.result['project']
    validate(summary, 'project')
    assert summary['saved_by']['agent'] == 'Helper'
    assert summary['saved_by']['steps'] == 'step 2 of Record'
    assert summary['saved_by']['at'].endswith(' UTC')
    # saved by the person, it is theirs
    assert 'saved_by' not in person.ask('project.save').result['project']


def test_work_a_person_leaves_by_opening_another_is_not_offered(data):
    client = Client(life_of(flat(1.0), flat(2.0)))
    client.connection._aside.write(client.project)
    assert not recovery.found()                        # this page has it
    path = saved(Project('Plain'), data / 'a.hforge', agent='Helper')
    assert client.ask('project.open', path=str(path)).ok
    assert not recovery.found()
