"""Work not saved is not lost without a word: a copy after every step that changes the project,
beside its file or under the data folder in force and nowhere else, offered when a service starts;
and who is at the station."""

from __future__ import annotations

import asyncio
import json
import os
import pathlib
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pytest
from websockets.asyncio.client import connect

from hertzforge.core.environment import Environment
from hertzforge.core.report import Report
from hertzforge.core.wording import when_said
from hertzforge.io import atomic
from hertzforge.io.atomic import FileChanged
from hertzforge.project import Project
from hertzforge.service import recovery
from hertzforge.service.server import Service, start

from .specify_clients import Client as Seat
from .test_server import Client as Wire


class Client(Wire):
    async def call(self, method, params=None):
        message = await super().call(method, params)
        assert 'result' in message, message
        return message['result']


@pytest.fixture
def places(tmp_path, monkeypatch):
    """A data folder and a home of the test's own, and what either holds."""
    data, home = tmp_path / 'data', tmp_path / 'home'
    home.mkdir()
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(data))
    monkeypatch.setenv('HOME', str(home))
    monkeypatch.chdir(home)
    return data, home


def files(folder):
    return sorted(os.path.join(at, name) for at, _dirs, names in os.walk(folder) for name in names)


def served(check):
    async def run():
        service = Service()
        async with await start(service, port=0) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f'ws://127.0.0.1:{port}', max_size=None) as socket:
                await socket.recv()
                client = Client(socket)
                await client.call('project.claim', {'session': 'page'})
                out = await check(client)
        service.close()
        return out
    return asyncio.run(asyncio.wait_for(run(), 60))


async def copied(data, count=1):
    for _ in range(200):
        if len([each for each in files(data) if each.endswith('.json')]) >= count:
            return
        await asyncio.sleep(0.05)
    raise AssertionError('no recovery copy was written')


async def an_environment(client, name='Life'):
    await client.call('op.run', {'op': 'project.new_environment', 'params': {'name': name}})


def test_a_project_never_saved_is_kept_under_the_data_folder_and_nowhere_else(places):
    data, home = places

    async def work(client):
        opened = (await client.call('project.new', {'title': 'Bracket'}))['project']['opened']
        await an_environment(client)
        await copied(data)
        return opened

    opened = served(work)
    assert files(home) == []
    held = files(data)
    assert held and all(os.path.dirname(each) == str(data / 'recovery') for each in held)

    async def after(client):
        (copy,) = (await client.call('project.recovery'))['copies']
        assert copy['title'] == 'Bracket' and copy['file'] == '' and 'UTC' in copy['at']
        assert copy['opened'] == opened, 'a run started in it is known by that'
        summary = (await client.call('project.recover', {'id': copy['id'], 'action': 'restore'})
                   )['project']
        assert [each['name'] for each in summary['objects']] == ['Life'] and summary['modified']
        assert (await client.call('project.recovery'))['copies'] == [], 'it is open here'

    served(after)


def test_the_copy_of_a_saved_project_lies_beside_it_and_goes_when_it_is_saved(places, tmp_path):
    data, home = places
    folder = tmp_path / 'work'
    folder.mkdir()
    file = str(folder / 'Bracket.hforge')
    project = Project('Bracket')
    project.add('Life', Environment())
    project.save(file)

    async def work(client):
        assert 'recovery' not in await client.call('project.open', {'path': file})
        await an_environment(client, 'Second')
        await copied(data)

    served(work)
    assert len(files(folder)) == 2 and files(home) == []
    assert 'Second' not in Project.open(file)

    async def again(client):
        (copy,) = (await client.call('project.open', {'path': file}))['recovery']
        summary = (await client.call('project.recover', {'id': copy['id'], 'action': 'restore'})
                   )['project']
        assert 'Second' in [each['name'] for each in summary['objects']]
        assert (await client.call('project.save'))['path'] == file

    served(again)
    assert files(folder) == [file] and 'Second' in Project.open(file)
    assert not [each for each in files(data) if 'last_saves' not in each]


def test_a_copy_is_discarded_only_when_asked(places):
    data, _home = places

    async def work(client):
        await an_environment(client)
        await copied(data)

    served(work)

    async def after(client):
        (copy,) = (await client.call('project.recovery'))['copies']
        await client.call('project.recover', {'id': copy['id'], 'action': 'discard'})
        assert (await client.call('project.recovery'))['copies'] == []

    served(after)
    assert files(data) == []


def test_writing_the_copy_changes_nothing_of_the_project(tmp_path):
    project = Project('Bracket')
    project.add('Life', Environment())
    recovery.write_copy(project, str(tmp_path / 'copy.hforge'))
    assert project.file is None


def test_who_is_at_the_station_is_on_every_choice(places):
    async def work(client):
        assert await client.call('project.station', {'name': 'A. Tester'}) == {'name': 'A. Tester'}
        await an_environment(client)
        answer = await client.call('op.run', {'op': 'project.add_environment_event', 'params': {
            'environment': 'Life', 'event': 'Cruise', 'kind': 'random', 'duration_s': 60.0}})
        assert answer
        await client.call('project.save', {'path': 'here.hforge'})

    served(work)
    chosen = Project.open('here.hforge')['Life'].event('Cruise')['chosen']
    assert (chosen['kind']['by'], chosen['kind']['name']) == ('person', 'A. Tester')
    assert chosen['occurrences']['by'] == 'default'


def test_a_recovery_copy_is_no_line_of_the_projects_script(tmp_path):
    from hertzforge import Project
    from hertzforge.service.recovery import write_copy

    project = Project('Held')
    project.new_environment('Life')
    before = list(project.journal)
    write_copy(project, str(tmp_path / 'a.recovery.hforge'))
    assert project.journal == before and project.file is None


def test_a_step_taken_while_the_copy_is_written_keeps_its_line(tmp_path, monkeypatch):
    """The copy is held inside its write while another thread runs a verb. The service decides by
    the journal whether an operation changed the project, so a line lost is work not kept."""
    project = Project('Held')
    project.new_environment('Life')
    before = list(project.journal)
    writing, go_on = threading.Event(), threading.Event()
    write = Project._write

    def held(self, *args, **kwargs):
        writing.set()
        assert go_on.wait(30)
        return write(self, *args, **kwargs)

    monkeypatch.setattr(Project, '_write', held)
    with ThreadPoolExecutor(1) as pool:
        copy = pool.submit(recovery.write_copy, project, str(tmp_path / 'a.recovery.hforge'))
        try:
            assert writing.wait(30)
            project.new_environment('Cruise')
        finally:
            go_on.set()
        copy.result()
    assert project.journal == [*before, "project.new_environment('Cruise')"]


def test_a_report_edited_while_a_copy_waits_its_turn_is_in_the_copy(places):
    """The copy of the step before waits for the project, and the edit waits behind it."""
    data, _home = places
    service = Service()

    async def waiting(lock, count):
        for _ in range(2000):
            if len(lock._waiters or ()) == count:
                return
            await asyncio.sleep(0.005)
        raise AssertionError(f'{count} never waited for the project')

    async def run():
        async with await start(service, port=0) as server:
            port = server.sockets[0].getsockname()[1]
            async with connect(f'ws://127.0.0.1:{port}', max_size=None) as socket:
                await socket.recv()
                client = Client(socket)
                await client.call('project.claim', {'session': 'page'})
                await client.call('project.new', {'title': 'Bracket'})
                page = service.pages['page']
                page.project.project.add('Report', Report('Report', [
                    {'kind': 'text', 'text': 'Before'}]))
                page.project.modified = True
                lock = page.project_lock
                async with lock:
                    page.set_aside()
                    await waiting(lock, 1)
                    edit = asyncio.create_task(client.call('report.operate', {
                        'name': 'Report', 'op': 'text', 'at': 0,
                        'value': 'After'}))
                    await waiting(lock, 2)
                await edit
                while service.writing:
                    await asyncio.gather(*service.writing)
                (copy,) = (json.loads(pathlib.Path(each).read_text())['copy']
                           for each in files(data) if each.endswith('.json'))
                return Project.open(copy)['Report'].blocks[0]['text']

    held = asyncio.run(asyncio.wait_for(run(), 60))
    service.close()
    assert held == 'After'


def test_a_restored_copy_is_not_saved_over_what_another_window_saved(places, tmp_path):
    file = str(tmp_path / 'Bracket.hforge')
    mine = Project('Bracket')
    mine.add('Life', Environment())
    mine.save(file)
    other = Project.open(file)
    other.add('Theirs', Environment())
    other.save(file)
    mine.add('Mine', Environment())
    aside = recovery.Aside()
    aside.write(mine)
    aside.let_go()
    (copy,) = recovery.found(file)
    restored = recovery.restore({'id': copy['id']})[0].project
    assert restored.file == mine.file and 'Mine' in restored
    with pytest.raises(FileChanged):
        restored.save(file)
    assert 'Theirs' in Project.open(file)
    restored.save(file, overwrite=True)
    assert 'Mine' in Project.open(file)


def left(client):
    """What a connection leaves when it ends."""
    from .specify_clients import _loop

    _loop().run_until_complete(client.connection._end_aside())


@pytest.fixture
def persons(places):
    """A person's file, saved here with what the person signed, and the data folder."""
    from .test_specify_brought_in import signed

    data, _home = places
    data.mkdir()
    project = signed()
    project.name = 'Bracket'
    person = Seat(project)
    file = data / 'Bracket.hforge'
    assert person.ask('project.save', path=str(file)).ok
    return data, file


def test_what_an_agent_left_is_offered_as_the_agents(persons):
    from hertzforge.core.brought_in import waits

    data, file = persons
    before = file.read_bytes()
    agent = Seat(Project('x'), 'Helper', 1)
    assert agent.ask('project.open', path=str(file)).ok
    agent.do('new_environment', name='By the agent')
    left(agent)
    assert file.read_bytes() == before
    assert not list(data.glob('*.recovery.hforge')), 'an agent at Plan writes nothing by the file'
    person = Seat(Project('y'))
    (copy,) = person.ask('project.open', path=str(file)).result['recovery']
    assert copy['agent'] == 'Helper' and 'The agent Helper changed Bracket' in copy['said']
    # taken back, what a person did waits, as in anything an agent brings
    assert person.ask('project.recover', id=copy['id'], action='restore').ok
    assert 'By the agent' in person.project and waits(person.project['Series'])
    assert person.project['Series'].signed('before_measuring') is None
    left(person)
    # another discards it, and the file is as it was
    other = Seat(Project('z'))
    (again,) = other.ask('project.recovery').result['copies']
    assert other.ask('project.recover', id=again['id'], action='discard').ok
    assert other.ask('project.recovery').result['copies'] == []
    assert file.read_bytes() == before


def test_a_persons_work_is_offered_as_theirs_beside_an_agents(persons):
    _data, file = persons
    for name in (None, 'Helper'):
        client = Seat(Project('x'), name)
        assert client.ask('project.open', path=str(file)).ok
        client.do('new_environment', name='More')
        left(client)
    copies = {copy['agent']: copy for copy in recovery.found(str(file))}
    assert set(copies) == {'', 'Helper'}
    assert copies['']['said'].startswith('Work on Bracket was not saved.')


def test_a_copy_says_which_opening_of_a_project_it_is_of(places):
    aside = recovery.Aside()
    aside.opened = 'the-first'
    aside.write(Project('Mine'))
    aside.let_go()
    (mine,) = recovery.found()
    assert mine['opened'] == 'the-first'
    state, restored = recovery.restore({'id': mine['id']})
    assert state.opened != 'the-first'
    restored.let_go()                    # the service ends before it is written again
    (again,) = recovery.found()
    assert again['opened'] == state.opened


def test_an_agent_neither_replaces_a_recovery_copy_nor_plants_one(persons):
    data, _file = persons
    never_saved = Project('Mine')
    never_saved.add('Life', Environment())
    aside = recovery.Aside()
    aside.write(never_saved)
    aside.let_go()
    (mine,) = recovery.found()
    line, copy = (data / 'recovery' / f'{mine["id"]}{end}' for end in ('.json', '.recovery.hforge'))
    held = {path: path.read_bytes() for path in (line, copy)}
    agent = Seat(Project('Theirs'), 'Helper')
    for path in (copy, data / 'recovery' / 'more.recovery.hforge', data / 'more.recovery.hforge'):
        answer = agent.ask('project.save', path=str(path), overwrite=True)
        assert not answer.ok and 'no agent client may name' in answer.said
    answer = agent.ask('tables.save', path=str(line), table={'columns': ['a'], 'rows': [[1]]})
    assert not answer.ok and 'no agent client may name' in answer.said
    assert {path: path.read_bytes() for path in (line, copy)} == held
    assert agent.ask('project.recovery').result == {'copies': []}, 'it is offered no other\'s'
    assert not agent.ask('project.recover', id=mine['id'], action='discard').ok
    assert [each['title'] for each in recovery.found()] == ['Mine']


def test_a_module_of_tests_leaves_none_of_its_own_copies_and_nobody_elses(
        places, monkeypatch, tmp_path):
    """What the shared fixture takes away: the copies this process wrote, and no other's."""
    from tests.conftest import CopiesLeft

    class Watched(recovery.Aside):
        pass

    left = CopiesLeft()
    left.watch(Watched, recovery.Aside.write)
    mine = Watched()
    mine.write(Project('Mine'))
    folder = os.path.dirname(mine.copy)
    theirs = os.path.join(folder, 'theirs.recovery.hforge')
    with open(theirs, 'w', encoding='utf-8') as out:
        out.write('')
    assert os.path.isfile(mine.copy)
    # one whose page closed and that another page took back, which holds its lock now
    left_behind, again = Watched(), Watched()
    left_behind.write(Project('Left'))
    again.id = left_behind.id
    left_behind.let_go()
    again._say({})
    assert mine._lock is not None and again._lock is not None
    # a module ends after its last test has put the data folder back
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'elsewhere'))
    left.clear()
    assert os.listdir(folder) == ['theirs.recovery.hforge']
    # let go of and not only removed: Windows removes no file that is open
    assert mine._lock is None and again._lock is None


def test_a_copy_written_while_a_module_ends_is_left_to_the_next(places, monkeypatch):
    """A write that takes longer than the wait: its lock is not taken from under it, nor left."""
    from tests.conftest import CopiesLeft

    class Watched(recovery.Aside):
        pass

    begun, go_on = threading.Event(), threading.Event()

    def slow(project, path):
        begun.set()
        assert go_on.wait(30)
        project.save_copy(path)

    monkeypatch.setattr(recovery, 'write_copy', slow)
    left = CopiesLeft()
    left.watch(Watched, recovery.Aside.write)
    mine = Watched()
    writing = threading.Thread(target=mine.write, args=(Project('Mine'),))
    writing.start()
    assert begun.wait(30)
    left.clear(0.01)
    go_on.set()
    writing.join()
    folder = os.path.dirname(mine.copy)
    assert mine._lock is not None and len(os.listdir(folder)) == 3
    left.clear()
    assert mine._lock is None and not os.listdir(folder)


#: a service of its own that a person or an agent works in, and that waits until it is killed
SERVICE = """
import sys, time
from hertzforge.core.environment import Environment
from hertzforge.core.report import Report
from hertzforge.core.wording import when_said
from hertzforge.project import Project
from hertzforge.service import acting, recovery
file, who = sys.argv[1:]
project = Project.open(file)
project.add('Not Saved', Environment())
asked = acting.Agent(who, 1) if who == 'Helper' else acting.Person(who) if who else None
acting.running_as(asked, recovery.Aside().write, project)
print('written', flush=True)
time.sleep(60)
"""


@pytest.fixture
def stopped(places):
    """`stopped(who)`: a person's file, and what a service that is still running, kept as `who`,
    has not saved of it; its process is ended with the test."""
    data, _home = places
    data.mkdir()
    file = data / 'Bracket.hforge'
    project = Project('Bracket')
    project.add('Life', Environment())
    project.save(str(file))
    os.utime(file, (time.time() - 100,) * 2)
    running = []

    def service(who=''):
        running.append(subprocess.Popen([sys.executable, '-c', SERVICE, str(file), who],
                                        stdout=subprocess.PIPE, text=True))
        assert running[-1].stdout.readline() == 'written\n'
        return file, running[-1]

    yield service
    for each in running:
        each.kill()
        each.wait()


def end(process):
    process.kill()
    process.wait()


def line_of(copy):
    return os.path.join(recovery._folder(), f'{copy["id"]}.json')


def test_work_is_offered_once_its_service_ended_and_not_before(stopped):
    file, process = stopped()
    assert recovery.found(str(file)) == [], 'the service that keeps it runs'
    end(process)
    assert [each['title'] for each in recovery.found(str(file))] == ['Bracket']


def test_work_is_offered_when_another_program_has_the_old_process_number(stopped):
    file, process = stopped()
    end(process)
    (copy,) = recovery.found(str(file))
    with open(line_of(copy), encoding='utf-8') as held:
        said = json.load(held)
    with open(line_of(copy), 'w', encoding='utf-8') as out:
        json.dump({**said, 'pid': os.getppid()}, out)     # as a build before this one wrote it
    assert [each['id'] for each in recovery.found(str(file))] == [copy['id']]


@pytest.mark.parametrize('by', ['', 'B. Person'])
def test_work_is_offered_after_the_file_was_saved_by_another(stopped, by, monkeypatch):
    file, process = stopped('A. Person')
    end(process)
    again = Project.open(str(file))
    again.add('By Another', Environment())
    again.save(str(file), overwrite=True)
    monkeypatch.setattr(recovery.station_saves, 'saved_by', lambda path: by if path == str(file) else '')
    before = file.read_bytes()
    person = Seat(Project('y'))
    (copy,) = person.ask('project.open', path=str(file)).result['recovery']
    assert copy['said'].startswith('Work by A. Person on Bracket was not saved.')
    assert f'Bracket.hforge was saved{" by B. Person" if by else ""} after that' in copy['said']
    assert 'replaces nothing' in copy['said'] and copy['saved_since']
    assert person.ask('project.recover', id=copy['id'], action='restore').ok
    assert 'Not Saved' in person.project and 'By Another' not in person.project
    assert person.project.file is None
    assert not person.ask('project.save').ok, 'it has no file until the person names one'
    assert file.read_bytes() == before


def test_a_person_is_offered_an_agents_work_as_the_agents_and_the_agent_its_own(stopped):
    _file, process = stopped('Helper')
    _file, mine = stopped('A. Person')
    end(process)
    end(mine)
    offered = {copy['agent']: copy for copy in Seat(Project('y')).ask('project.recovery').result['copies']}
    assert set(offered) == {'', 'Helper'}
    assert 'The agent Helper changed Bracket' in offered['Helper']['said']
    agent = Seat(Project('x'), 'Helper')
    (own,) = agent.ask('project.recovery').result['copies']
    assert own['id'] == offered['Helper']['id']
    assert Seat(Project('x'), 'Another').ask('project.recovery').result['copies'] == []
    for client, copy in ((agent, offered['']), (Seat(Project('x'), 'Another'), own)):
        for action in ('restore', 'discard'):
            assert not client.ask('project.recover', id=copy['id'], action=action).ok
    assert agent.ask('project.recover', id=own['id'], action='restore').ok
    assert 'Not Saved' in agent.project
    left(agent)


@pytest.mark.parametrize('gone', ['discarded', 'saved'])
def test_nothing_is_left_of_a_copy_that_goes(stopped, gone):
    file, process = stopped()
    end(process)
    (copy,) = recovery.found(str(file))
    (path,) = file.parent.glob('Bracket.*.recovery.hforge')
    parts = [path.with_name(f'.{path.name}.{atomic._HOST}.{number}-2.partial')
             for number in (process.pid, os.getppid())]
    parts.append(file.parent / 'recovery' / f'{copy["id"]}.json.part')
    for part in parts:
        part.write_bytes(b'x' * 1000)
    person = Seat(Project('y'))
    if gone == 'saved':
        assert person.ask('project.recover', id=copy['id'], action='restore').ok
        assert person.ask('project.save').ok
    else:
        assert person.ask('project.recover', id=copy['id'], action='discard').ok
    assert not path.exists() and not [part for part in parts if part.exists()]
    assert recovery.found() == []


def test_a_project_a_person_leaves_for_a_new_one_is_not_offered(places):
    data, _home = places

    async def check(client):
        await an_environment(client)
        await copied(data)
        await client.call('project.new', {'title': 'Next'})
        return await client.call('project.recovery')

    assert served(check) == {'copies': []}
    assert not [each for each in files(data) if each.endswith(('.json', '.recovery.hforge'))]


def test_an_offered_copy_says_what_it_holds(places):
    from .specify_states import RECORD, flat, life_of

    client = Seat(life_of(flat(1.0), flat(2.0)))
    client.do('combine_sources', source='S1', more='S2', statistic='envelope', keep=True, **RECORD)
    left(client)
    (copy,) = recovery.found()
    assert copy['last_step'] == 'Combine Sources, in Record'
    assert copy['title'] in copy['said']
    # the sentence is on the reader's clock; `at` is in UTC, which the page turns to its own
    assert when_said(datetime.fromisoformat(copy['at'].replace(' UTC', '+00:00')).isoformat()) \
        in copy['said'] and copy['at'].endswith(' UTC')
    assert 'The last step done in it is Combine Sources, in Record.' in copy['said']


@pytest.mark.parametrize('closed', ['tab', 'broken'])
@pytest.mark.parametrize('action', ['restore', 'discard'])
def test_a_page_opened_again_is_offered_the_work_at_once(places, closed, action):
    """A tab closed with unsaved work and a new one opened a moment later: the project is still held
    for a reload, and the new page is offered it then, not after the time a reload may take."""
    data, _home = places

    async def run():
        service = Service()
        async with await start(service, port=0) as server:
            url = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'
            async with connect(url, max_size=None) as open_still:
                await open_still.recv()
                other = Client(open_still)
                await other.call('project.claim', {'session': 'other'})
                socket = await connect(url, max_size=None)
                await socket.recv()
                client = Client(socket)
                await client.call('project.claim', {'session': 'closed'})
                await an_environment(client)
                assert (await other.call('project.recovery'))['copies'] == [], 'it is open there'
                # no wait for the copy: a tab is closed as soon as the last step is answered
                if closed == 'tab':
                    await socket.close(1001)
                else:
                    socket.transport.abort()
                while 'closed' not in service.kept:
                    await asyncio.sleep(0.01)
            async with connect(url, max_size=None) as new:
                await new.recv()
                page = Client(new)
                assert await page.call('project.claim', {'session': 'new'}) == {'project': None}
                (copy,) = (await page.call('project.recovery'))['copies']
                summary = (await page.call('project.recover', {'id': copy['id'], 'action': action})
                           )['project']
                assert [each['name'] for each in summary['objects']] == (
                    ['Life'] if action == 'restore' else [])
                assert (await page.call('project.recovery'))['copies'] == []
                assert 'closed' not in service.kept, 'one page has it, and no other takes it back'
        service.close()

    asyncio.run(asyncio.wait_for(run(), 60))
    assert len([each for each in files(data) if each.endswith('.recovery.hforge')]) == (
        1 if action == 'restore' else 0)


def test_a_page_that_reloads_still_takes_its_own_project_back_beside_an_offer(places):
    """What is offered to another page is still the reloaded page's, until someone takes it."""
    async def run():
        service = Service()
        async with await start(service, port=0) as server:
            url = f'ws://127.0.0.1:{server.sockets[0].getsockname()[1]}'
            socket = await connect(url, max_size=None)
            await socket.recv()
            client = Client(socket)
            await client.call('project.claim', {'session': 'page'})
            await an_environment(client)
            await socket.close(1001)
            while 'page' not in service.kept:
                await asyncio.sleep(0.01)
            async with connect(url, max_size=None) as other, connect(url, max_size=None) as again:
                await other.recv()
                await again.recv()
                (copy,) = (await Client(other).call('project.recovery'))['copies']
                back = (await Client(again).call('project.claim', {'session': 'page'}))['project']
                assert [each['name'] for each in back['objects']] == ['Life'] and back['modified']
                gone = await Wire.call(Client(other), 'project.recover',
                                       {'id': copy['id'], 'action': 'discard'})
                assert gone['error']['code'] == 'not_found', 'it is open in its own page again'
        service.close()

    asyncio.run(asyncio.wait_for(run(), 60))


def test_the_copy_stays_where_the_project_was_only_exported(places, tmp_path):
    data, _home = places

    async def work(client):
        await client.call('project.new', {'title': 'Bracket'})
        await an_environment(client)
        await copied(data)
        await client.call('project.save', {'path': str(tmp_path / 'out.mat')})
        await asyncio.sleep(0.3)
        assert files(data), 'the .mat is not the file of the project'

    served(work)

    async def after(client):
        (copy,) = (await client.call('project.recovery'))['copies']
        assert copy['title'] == 'Bracket'

    served(after)
