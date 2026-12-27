"""A project file an agent opens: what a person did in it stands only where a person saved that very
file at this station."""

from __future__ import annotations

import datetime
import os

import pytest
from test_atomic_saves import refusing

from hertzforge import Project
from hertzforge.core import canonical
from hertzforge.core.brought_in import waits
from hertzforge.io import atomic
from hertzforge.service import station_saves

from .specify_clients import Client
from .test_specify_brought_in import WAITING, signed


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """The data folder, where an agent may name files."""
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))
    (tmp_path / 'data').mkdir()
    return tmp_path / 'data'


def saved(project, path, agent=None):
    answer = Client(project, agent).ask('project.save', path=str(path))
    assert answer.ok, answer.said
    return path


def opened(path, agent='Helper'):
    client = Client(Project('Station'), agent, 1 if agent else 3)
    answer = client.ask('project.open', path=str(path))
    assert answer.ok, answer.said
    return client, answer


def stands(client):
    series, policy = client.project['Series'], client.project['Policy']
    return series.signed('before_measuring') is not None and not policy.not_standing


def test_a_signature_stands_in_the_file_a_person_saved_here(data):
    client, answer = opened(saved(signed(), data / 'a.hforge'))
    assert stands(client) and WAITING not in answer.said
    assert not any(waits(obj) for obj in client.project.values())


def test_one_byte_changed_and_it_waits(data):
    path = saved(signed(), data / 'a.hforge')
    held = path.read_bytes()
    # after the end of the archive, so that it still opens and says the same
    path.write_bytes(held + b'\0')
    client, answer = opened(path)
    assert not stands(client) and WAITING in answer.said and 'Series' in answer.said
    # the file as it was saved stands again, wherever it lies
    (data / 'b.hforge').write_bytes(held)
    assert stands(opened(data / 'b.hforge')[0])


def test_a_file_from_elsewhere_waits_until_a_person_confirms_it(data):
    signed().save(data / 'a.hforge')
    client, answer = opened(data / 'a.hforge')
    assert not stands(client) and WAITING in answer.said
    assert not client.op('confirm_brought_in', object='Policy', by='A. Person').ok
    person = Client(client.project)
    person.do('confirm_brought_in', object='Policy', by='A. Person')
    person.do('confirm_brought_in', object='Series', by='A. Person')
    assert stands(client)
    # saved by the person at the station, it stands for the next agent
    assert stands(opened(saved(client.project, data / 'c.hforge'))[0])


def test_what_an_agent_saves_is_not_recorded(data):
    project = signed()
    path = saved(project, data / 'a.hforge', agent='Helper')
    assert not stands(opened(path)[0])
    # a person opens it as before
    client, answer = opened(path, agent=None)
    assert stands(client) and WAITING not in answer.said


def test_no_record_is_kept_of_a_project_no_person_did_anything_in(data):
    saved(Project('Plain'), data / 'a.hforge')
    assert not (data / 'station' / 'saves').exists()


def test_a_record_is_one_only_in_its_own_form(data):
    path = saved(signed(), data / 'a.hforge')
    (record,) = (data / 'station' / 'saves').iterdir()
    text = record.read_text()
    for wrong in ('', '{}', '[]', text.replace(record.stem, '0' * 64)):
        record.write_text(wrong)
        assert not stands(opened(path)[0]), wrong
    record.write_text(text)
    assert stands(opened(path)[0])


def test_another_file_put_in_its_place_while_it_is_read_is_not_the_one_read(data, monkeypatch):
    project = signed()
    good = saved(project, data / 'a.hforge').read_bytes()
    path = data / 'b.hforge'
    signed().save(path)
    hold = station_saves.hold

    def swapped(there, name, read):
        path.write_bytes(good)
        return hold(there, name, read)

    monkeypatch.setattr(station_saves, 'hold', swapped)
    assert not stands(opened(path)[0])


def test_an_agent_names_nothing_in_the_stations_folder(data):
    saved(signed(), data / 'a.hforge')
    folder = data / 'station' / 'saves'
    os.symlink(folder, data / 'way in')
    agent = Client(signed(), 'Helper', 3)
    for path in (folder / 'x.hforge', data / 'station', data / 'STATION' / 'saves' / 'x.hforge',
                 data / 'way in' / 'x.hforge'):
        for method in ('project.save', 'project.open'):
            answer = agent.ask(method, path=str(path))
            assert not answer.ok and 'no agent client may name' in answer.said, (method, path)
    # a folder of another name is not it
    assert agent.ask('project.save', path=str(data / 'stations.hforge')).ok


def test_a_save_that_cannot_be_recorded_is_still_a_save(data):
    (data / 'station').write_text('a file in the way')
    assert not stands(opened(saved(signed(), data / 'a.hforge'))[0])


def test_what_another_program_put_where_a_record_belongs_is_none_and_is_said(data):
    """A folder of the record's name, which another service told to write there could have made, and
    a link: neither is a record, and neither keeps the next save from being recorded."""
    path = saved(signed(), data / 'a.hforge')
    (record,) = (data / 'station' / 'saves').iterdir()
    text = record.read_text()
    (data / 'elsewhere.json').write_text(text)
    for put in (os.mkdir, lambda at: os.symlink(data / 'elsewhere.json', at)):
        record.unlink()
        put(record)
        assert not stands(opened(path)[0])
        person, _answer = opened(path, agent=None)
        answer = person.ask('project.save', path=str(path))
        assert answer.ok and 'moved aside' in answer.said, answer.said
        # the file a save makes again may be the same to the byte, and so may its record
        assert stands(opened(path)[0])
        for each in record.parent.iterdir():
            if each.suffix == '.json' and each.is_file():
                record = each
    assert len(list(record.parent.glob('*.not-a-record'))) == 2


def test_a_save_the_station_could_not_record_says_so(data):
    (data / 'station').write_text('a file in the way')
    answer = Client(signed()).ask('project.save', path=str(data / 'a.hforge'))
    assert answer.ok and 'could not record that a person saved it' in answer.said


@pytest.fixture(params=[0, 1], ids=['the clock stands still', 'the clock moves on'])
def clock(request, monkeypatch):
    """The time a signature, a save and a record state: the same at each reading, or a second on."""
    at = [datetime.datetime(2030, 1, 2, 3, 4, 5, tzinfo=datetime.UTC)]

    class Clock(datetime.datetime):
        @classmethod
        def now(cls, tz=None):
            at[0] += datetime.timedelta(seconds=request.param)
            return at[0]

    monkeypatch.setattr(canonical, 'datetime', Clock)


@pytest.mark.usefixtures('clock')
def test_a_record_another_program_has_for_a_moment_is_written_and_read(data, monkeypatch):
    """Each rename of a record and each read of one, refused as Windows refuses it."""
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 30.0)
    # signed once: a second signature may state another time, and its file has a record of its own
    project = signed()
    records = str(data / 'station')

    def of_records(path, *_):
        return str(path).startswith(records)

    with monkeypatch.context() as patch:
        # the first record, and then one that a folder stands in the way of
        for k in range(2):
            for folder in ('saves', 'last_saves'):
                patch.setattr(os, 'replace', refusing(
                    os.replace, 2, lambda part, *_, of=str(data / 'station' / folder) + os.sep:
                    str(part).startswith(of)))
            patch.setattr(os, 'rename', refusing(os.rename, 2, of_records))
            path = saved(project, data / 'a.hforge')
            (record,) = (data / 'station' / 'saves').glob('*.json')
            assert record.is_file() and station_saves.last(str(path)) is not None
            assert len(list(record.parent.glob('*.not-a-record'))) == k
            if not k:
                record.unlink()
                record.mkdir()
    for call in ('lstat', 'stat'):
        with monkeypatch.context() as patch:
            patch.setattr(os, call, refusing(getattr(os, call), 1, lambda each, *_: str(each) in (
                str(path), str(record))))
            assert stands(opened(path)[0]), call
    for of in (lambda each, *_: str(each) == str(path), of_records):
        with monkeypatch.context() as patch:
            patch.setattr(station_saves, 'open', refusing(open, 2, of), raising=False)
            assert stands(opened(path)[0])


def test_what_cannot_be_read_confirms_nothing(data, monkeypatch):
    path = saved(signed(), data / 'a.hforge')
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.0)
    for name in (str(path), str(data / 'station')):
        with monkeypatch.context() as patch:
            patch.setattr(station_saves, 'open', refusing(
                open, 10**6, lambda each, *_, name=name: str(each).startswith(name)),
                raising=False)
            client, answer = opened(path)
            assert not stands(client) and WAITING in answer.said, name


def test_a_record_the_system_does_not_show_is_not_moved_aside(data, monkeypatch):
    path = saved(signed(), data / 'a.hforge')
    (record,) = (data / 'station' / 'saves').iterdir()
    person, _answer = opened(path, agent=None)
    monkeypatch.setattr(atomic, 'OPEN_WAIT_S', 0.0)
    monkeypatch.setattr(station_saves, 'once_free', refusing(
        atomic.once_free, 10**6, lambda call, *_: call is os.lstat))
    answer = person.ask('project.save', path=str(path))
    assert answer.ok and 'could not record that a person saved it' in answer.said, answer.said
    assert [each.name for each in record.parent.iterdir()] == [record.name]
