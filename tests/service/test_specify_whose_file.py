"""Whose a project file is: an agent never saves over one a person has open or last saved here, and
a person who opens one an agent saved is told whose it is and what the agent did in it."""

from __future__ import annotations

import os

import pytest
from test_atomic_saves import refusing

from hertzforge import Project
from hertzforge.io import atomic
from hertzforge.service import recovery, station_saves

from .specify_clients import RECORD, Client
from .specify_states import flat, life_of
from .test_specify_brought_in import signed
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


def refused_reads(data, path):
    """What the guard reads to say whose file it is, by a name for it: the file, the record of who
    last saved it, and the record of the save."""
    (last,) = (data / 'station' / 'last_saves').iterdir()
    (save,) = (data / 'station' / 'saves').iterdir()
    return {'the file': str(path), 'who saved it last': str(last), 'the save': str(save)}


@pytest.fixture
def a_persons_file(data):
    """A file a person signed and saved here, closed since, and an agent that opened it."""
    path = saved(signed(), data / 'a.hforge')
    station_saves.OPEN.clear()
    return path, Client(opened(path)[0].project, 'Helper')


@pytest.mark.parametrize('call', ['open', 'stat', 'lstat'])
def test_whose_a_file_is_waits_for_a_program_that_has_it_or_its_record(
        call, data, a_persons_file, monkeypatch):
    path, _agent = a_persons_file
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    names = refused_reads(data, path)
    if call != 'open':
        names = {'stat': {'the file': str(path)}, 'lstat': {
            what: each for what, each in names.items() if what != 'the file'}}[call]
    for what, name in names.items():
        if what == 'the save':
            (data / 'station' / 'last_saves').rename(data / 'station' / 'gone')
        with monkeypatch.context() as patch:
            once = refusing(open if call == 'open' else getattr(os, call), 2,
                            lambda each, *_, name=name: str(each) == name)
            patch.setattr(*((station_saves, 'open') if call == 'open' else (os, call)), once,
                          raising=False)
            assert 'last saved by a person' in station_saves.a_persons(str(path)), what


@pytest.mark.parametrize('call', ['open', 'stat', 'lstat'])
def test_an_agent_is_refused_a_file_nobody_can_say_whose_it_is(
        call, data, a_persons_file, monkeypatch):
    """The read that would say so is refused for the whole of the wait."""
    path, agent = a_persons_file
    held = path.read_bytes()
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.02)
    really = atomic.once_free
    for what, name in refused_reads(data, path).items():
        if (what == 'the file') is (call == 'lstat') and call != 'open':
            continue
        if what == 'the save':
            (data / 'station' / 'last_saves').rename(data / 'station' / 'gone')

        def reads(asked, each, *args, name=name, **kwargs):
            if str(each) == name and getattr(asked, '__name__', '') == call:
                raise PermissionError(13, 'Permission denied', each)
            return really(asked, each, *args, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(station_saves, 'once_free', reads)
            answer = agent.ask('project.save', path=str(path), overwrite=True)
        assert not answer.ok and answer.error['reason'] == 'persons_file', (what, answer.said)
        assert 'may be a person' in answer.said and 'nothing was written' in answer.said
        assert '"a, by Helper.hforge"' in answer.said and path.read_bytes() == held


def test_an_agent_is_refused_a_file_that_changes_while_it_is_read(
        a_persons_file, monkeypatch):
    path, agent = a_persons_file
    digest = station_saves.hashlib.file_digest

    def meanwhile(file, kind):
        said = digest(file, kind)
        with open(path, 'ab') as more:
            more.write(b'\0')
        return said

    monkeypatch.setattr(station_saves.hashlib, 'file_digest', meanwhile)
    answer = agent.ask('project.save', path=str(path), overwrite=True)
    assert not answer.ok and 'may be a person' in answer.said, answer.said


def test_a_folder_a_name_nothing_has_and_an_agents_own_file_are_nobodys(data, monkeypatch):
    """Windows refuses to open a folder as a file, which is no reason to keep an agent from it."""
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    monkeypatch.setattr(atomic.time, 'sleep', lambda _s: pytest.fail('it waited'))
    monkeypatch.setattr(station_saves, 'open', refusing(
        open, 10**6, lambda each, *_: os.path.isdir(each)), raising=False)
    path = saved(Project('Plain'), data / 'a.hforge', agent='Helper')
    station_saves.OPEN.clear()
    for each in (data, data / 'none.hforge', path):
        assert station_saves.a_persons(str(each)) == ''
