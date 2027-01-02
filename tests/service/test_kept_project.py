"""A connection that breaks off: the line the service writes says why, and its project is
kept for the page to claim when it connects again (`project.claim`)."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import threading
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from hertzforge.service import frames, projects, recovery, server, station_saves
from hertzforge.service.server import Service, start

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'


async def call(socket, method, params, ident=1):
    await socket.send(frames.encode_text(
        {'type': 'request', 'id': ident, 'method': method, 'params': params}))
    while True:
        message = frames.decode(await socket.recv())
        if message['type'] != 'event':
            return message


#: longer than a step of the clock the service reads, 16 ms on Windows
CLOCK_S = 0.05

#: the longest wait for what is to come. A build machine with all its cores busy has taken more
#: than 10 s over an import that takes half a second by itself
PATIENCE_S = 60


def names(message):
    return [o['name'] for o in message['result']['project']['objects']]


def served(body):
    """Run `body(url)` against a service listening on a free port."""
    service = Service()

    async def run():
        listening = await start(service, '127.0.0.1', 0)
        url = f'ws://127.0.0.1:{listening.sockets[0].getsockname()[1]}/'
        try:
            await body(url, service)
        finally:
            listening.close()
            await listening.wait_closed()
            service.close()

    asyncio.run(run())


async def opened(url, session):
    """A connection that claimed `session` and imported the plate's random run."""
    socket = await connect(url, max_size=None)
    await socket.recv()
    claimed = await call(socket, 'project.claim', {'session': session})
    assert claimed['result'] == {'project': None}
    imported = await call(socket, 'project.import', {'path': str(PLATE / 'random.nc4')}, 2)
    assert 'Time History' in names(imported)
    return socket


async def ended(service, count=0):
    """Wait for the service to finish with the connections that went."""
    await until(lambda: service.connections == count)


def test_a_project_of_a_connection_that_broke_off_is_claimed_by_its_page(caplog):
    caplog.set_level(logging.WARNING, logger='hertzforge.service')

    async def body(url, service):
        socket = await opened(url, 'page-1')
        socket.transport.abort()
        await ended(service)
        assert list(service.kept) == ['page-1']
        async with connect(url, max_size=None) as other:
            await other.recv()
            # another page has nothing kept for it
            assert (await call(other, 'project.claim', {'session': 'page-2'}))['result'] == {
                'project': None}
        async with connect(url, max_size=None) as again:
            await again.recv()
            claimed = await call(again, 'project.claim', {'session': 'page-1'})
            assert 'Time History' in names(claimed)
            assert not service.kept, 'claimed once, and held no longer'
            plot = await call(again, 'op.run', {'op': 'project.plot',
                                                'params': {'data': 'Time History'}}, 2)
            assert 'error' not in plot

    served(body)
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert said[0] == ('The connection to the browser closed: it broke off with no closing '
                       "handshake from either side, as when the browser's page is ended or the "
                       'network between them fails. Its project is kept for 10 minutes for the '
                       'page to take back when it connects again.')


def test_a_browser_that_does_not_answer_the_keepalive_is_named(caplog, monkeypatch):
    caplog.set_level(logging.WARNING, logger='hertzforge.service')
    monkeypatch.setattr(server, 'PING_INTERVAL_S', 0.05)
    monkeypatch.setattr(server, 'PING_TIMEOUT_S', 0.1)
    monkeypatch.setattr(server, 'CLOSE_TIMEOUT_S', 0.1)

    async def body(url, service):
        # No project is imported: the short keepalive is in force from the first frame, and an
        # import holds the service for longer than it on a slow machine, which ends the
        # connection before the page stops reading.
        socket = await connect(url, max_size=None)
        await socket.recv()
        claimed = await call(socket, 'project.claim', {'session': 'page-1'})
        assert claimed['result'] == {'project': None}
        # a browser too busy to read answers no ping
        socket.transport.pause_reading()
        await ended(service)
        assert list(service.kept) == ['page-1']
        socket.transport.abort()

    served(body)
    said = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(said) == 1
    assert said[0].startswith("The connection to the browser closed: the browser did not answer "
                              "the service's keepalive ping within 0.1 s, as a browser or computer that is paused, "
                              "asleep or short of memory does.")
    assert said[0].endswith('Its project is kept for 10 minutes for the page to take back when '
                            'it connects again.')


def test_a_page_that_closes_its_connection_leaves_nothing_kept_and_no_line(caplog):
    caplog.set_level(logging.WARNING, logger='hertzforge.service')

    async def body(url, service):
        socket = await opened(url, 'page-1')
        await socket.close()
        await ended(service)
        assert not service.kept

    served(body)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_page_that_reloads_takes_its_project_back(caplog):
    """A browser closes with 1001 for a reload and for a closed tab alike."""
    caplog.set_level(logging.WARNING, logger='hertzforge.service')

    async def body(url, service):
        socket = await opened(url, 'page-1')
        await socket.close(1001)
        await ended(service)
        assert service.kept['page-1'].held_s == server.RELOAD_S < server.KEPT_S
        async with connect(url, max_size=None) as again:
            await again.recv()
            claimed = await call(again, 'project.claim', {'session': 'page-1'})
            assert 'Time History' in names(claimed)
            assert not service.kept

    served(body)
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_a_page_back_before_its_old_connection_has_ended_takes_its_project_over():
    """A reload can claim before the service has finished with the connection before: nothing is
    kept yet, and the page was given an empty project while its own was dropped later."""

    async def body(url, service):
        old = await opened(url, 'page-1')
        async with connect(url, max_size=None) as again:
            await again.recv()
            claimed = await call(again, 'project.claim', {'session': 'page-1'})
            assert claimed['result']['project'] is not None
            assert 'Time History' in names(claimed)
            await old.close(1001)
            await ended(service, 1)
            assert not service.kept, 'the old connection keeps nothing: its page has it'
            assert list(service.pages) == ['page-1']
            plot = await call(again, 'op.run', {'op': 'project.plot',
                                                'params': {'data': 'Time History'}}, 2)
            assert 'error' not in plot

    served(body)


def test_a_closed_tabs_project_is_let_go_after_the_time_a_reload_takes(monkeypatch):
    monkeypatch.setattr(server, 'RELOAD_S', 0.0)

    async def body(url, service):
        socket = await opened(url, 'page-1')
        await socket.close(1001)
        await ended(service)
        await asyncio.sleep(CLOCK_S)
        service.let_go()
        assert not service.kept

    served(body)


def test_a_kept_project_is_let_go_after_its_time(monkeypatch):
    monkeypatch.setattr(server, 'KEPT_S', 0.0)

    async def body(url, service):
        socket = await opened(url, 'page-1')
        socket.transport.abort()
        await ended(service)
        await asyncio.sleep(CLOCK_S)
        async with connect(url, max_size=None) as again:
            await again.recv()
            claimed = await call(again, 'project.claim', {'session': 'page-1'})
            assert claimed['result'] == {'project': None}
            assert not service.kept

    served(body)


@pytest.mark.parametrize('session', ['', 7, None])
def test_a_claim_names_its_page(session):
    async def body(url, service):
        async with connect(url, max_size=None) as socket:
            await socket.recv()
            message = await call(socket, 'project.claim', {'session': session})
            assert message['error']['code'] == 'bad_request'
            assert message['error']['message'] == (
                'project.claim "session" must be a string that names the page')

    served(body)


def test_a_second_connection_of_the_window_works_on_the_pages_project():
    """The Simulate workspace's frame joins the page that claimed a session
    (`project.join`): it reads the page's project, what it imports goes into that
    project, and its closing ends nothing of it. A session no page claimed is refused."""

    async def body(url, service):
        page = await opened(url, 'page-1')
        async with connect(url, max_size=None) as frame:
            await frame.recv()
            refused = await call(frame, 'project.join', {'session': 'page-9'})
            assert refused['error']['code'] == 'refused'
            assert 'none is connected under that name' in refused['error']['message']
            joined = await call(frame, 'project.join', {'session': 'page-1'}, 2)
            assert 'Time History' in names(joined)
            imported = await call(frame, 'project.import', {'path': str(PLATE / 'modal.nc4')}, 3)
            held = projects.summary(service.pages['page-1'].project)
            assert [o['name'] for o in held['objects']] == names(imported)
            assert len(names(imported)) > len(names(joined))
            # a new project from the frame takes the page's place
            await call(frame, 'project.new', {'title': 'Fresh'}, 4)
            assert projects.summary(service.pages['page-1'].project)['objects'] == []
        await ended(service, 1)
        assert list(service.pages) == ['page-1'] and not service.kept
        again = await call(page, 'project.import', {'path': str(PLATE / 'random.nc4')}, 3)
        assert 'Time History' in names(again), 'the page still works on the project'
        await page.close()

    served(body)


def test_a_hand_over_waits_for_the_work_in_progress_and_leaves_one_connection_on_the_project():
    """The connection before was left with the project it handed over and a lock of its own, so
    two connections could change one project at once."""

    async def body(url, service):
        old = await opened(url, 'page-1')
        before = service.pages['page-1']
        project, under_way, go_on = before.project, threading.Event(), threading.Event()

        def edit():
            under_way.set()
            assert go_on.wait(10)
            project.project['Late'] = project.project['Time History']

        async def working():
            async with before.holding():
                await service.in_worker(edit)

        async with connect(url, max_size=None) as frame, connect(url, max_size=None) as again:
            await frame.recv(), await again.recv()
            await call(frame, 'project.join', {'session': 'page-1'})
            joined = next(c for c in station_saves.OPEN if c.follows is before)
            work = asyncio.create_task(working())
            while not under_way.is_set():
                await asyncio.sleep(0.01)
            claim = asyncio.create_task(call(again, 'project.claim', {'session': 'page-1'}))
            while not service.claims["page-1"]:
                await asyncio.sleep(0.01)
            # asked after the claim, and waiting behind it
            late = [asyncio.create_task(call(each, 'project.import',
                                             {'path': str(PLATE / 'modal.nc4')}, 7))
                    for each in (old, frame)]
            await asyncio.sleep(0.1)
            assert not claim.done(), 'the work in progress is waited for'
            go_on.set()
            await work
            assert 'Late' in names(await claim)
            now = service.pages['page-1']
            assert now is not before and now.project is project
            assert joined.follows is now and joined.project_lock is now.project_lock
            refused, followed = await asyncio.gather(*late)
            assert refused['error']['code'] == 'refused'
            assert 'connected again since' in refused['error']['message']
            assert 'error' not in followed, 'the frame of the page goes on, on the newer connection'
            assert before.project is not project
            held = len(project.project)
            assert (await call(old, 'project.new', {'title': 'Other'}, 9))['error']
            assert service.pages['page-1'].project is project and len(project.project) == held
            await old.close()

    served(body)


@pytest.mark.parametrize('code, ended_first', [(1000, False), (1001, False), (1001, True)])
def test_a_page_that_ends_in_the_middle_of_its_work_is_taken_back_once_that_is_done(
        code, ended_first):
    """A request ends with its connection and the thread it started does not: the project was
    handed on with that thread still changing it. A page waiting for the project gets it however
    the connection before ends."""

    async def body(url, service):
        old = await opened(url, 'page-1')
        before = service.pages['page-1']
        project, under_way, go_on = before.project, threading.Event(), threading.Event()

        def edit():
            under_way.set()
            assert go_on.wait(10)
            project.project['Late'] = project.project['Time History']

        async def working():
            async with before.holding():
                await service.in_worker(edit)

        before.tasks.add(asyncio.create_task(working()))
        while not under_way.is_set():
            await asyncio.sleep(CLOCK_S)
        async with connect(url, max_size=None) as again:
            await again.recv()
            if ended_first:
                await old.close(code)
                await ended(service, 1)
            claim = asyncio.create_task(call(again, 'project.claim', {'session': 'page-1'}))
            while not (service.claims["page-1"] or ended_first):
                await asyncio.sleep(0.01)
            await old.close(code)
            await asyncio.sleep(0.1)
            assert not claim.done()
            go_on.set()
            assert 'Late' in names(await claim)
            assert not service.kept and service.pages['page-1'].project is project

    served(body)


def test_a_claim_that_ends_as_it_waits_loses_nothing():
    async def body(url, service):
        old = await opened(url, 'page-1')
        before = service.pages['page-1']
        async with before.holding():
            again = await connect(url, max_size=None)
            await again.recv()
            claim = asyncio.create_task(call(again, 'project.claim', {'session': 'page-1'}))
            while not service.claims["page-1"]:
                await asyncio.sleep(0.01)
            again.transport.abort()
            await ended(service, 1)
            while service.claims["page-1"]:
                await asyncio.sleep(0.01)
        claim.cancel()
        assert service.pages['page-1'] is before and not service.kept
        assert 'Time History' in names(await call(old, 'project.import',
                                                  {'path': str(PLATE / 'modal.nc4')}, 5))
        await old.close()

    served(body)


class Page:
    """A page's connection, its requests answered in any order and its events kept."""

    def __init__(self, socket):
        self.socket, self.events, self.waiting, self.last = socket, [], {}, 100
        self.reading = asyncio.create_task(self.read())

    @classmethod
    async def at(cls, url):
        socket = await connect(url, max_size=None)
        await socket.recv()
        return cls(socket)

    async def read(self):
        with contextlib.suppress(ConnectionClosed):
            async for frame in self.socket:
                message = frames.decode(frame)
                if message['type'] == 'event':
                    self.events.append(message)
                else:
                    self.waiting.pop(message['id']).set_result(message)

    def ask(self, method, params=None):
        self.last += 1
        answer = self.waiting[self.last] = asyncio.get_running_loop().create_future()
        frame = frames.encode_text({'type': 'request', 'id': self.last, 'method': method,
                                    'params': params or {}})

        async def sent():
            await self.socket.send(frame)
            return await answer
        return asyncio.create_task(sent())

    async def told(self, topic='project.waiting'):
        return (await until(lambda: [e for e in self.events if e['topic'] == topic]))[-1]['data']


async def until(ready):
    end = asyncio.get_running_loop().time() + PATIENCE_S
    while not (found := ready()):
        assert asyncio.get_running_loop().time() < end, 'it did not come'
        await asyncio.sleep(0.01)
    return found


@pytest.fixture
def slow(monkeypatch, tmp_path):
    """An import that stops in the middle of its work until it is let go on."""
    monkeypatch.setattr(recovery, '_folder', lambda: str(tmp_path / 'recovery'))
    under_way, go_on, real = threading.Event(), threading.Event(), projects.import_file

    def held(*args, **kwargs):
        if go_on.is_set() or not Path(args[1]['path']).name.startswith('modal'):
            return real(*args, **kwargs)
        under_way.set()
        assert go_on.wait(5 * PATIENCE_S)
        return real(*args, **kwargs)

    monkeypatch.setattr(projects, 'import_file', held)
    yield under_way, go_on
    go_on.set()


async def at_work(url, service, under_way):
    """A page with work that is not saved, its copy written, in the middle of an import."""
    socket = await opened(url, 'page-1')
    await service.copies_written()
    project = service.pages['page-1'].project
    assert project.modified
    await socket.send(frames.encode_text({'type': 'request', 'id': 50, 'method': 'project.import',
                                          'params': {'path': str(PLATE / 'modal.nc4')}}))
    await until(under_way.is_set)
    return socket, project


@pytest.mark.parametrize('ended_first', [True, False])
@pytest.mark.parametrize('method', ['project.open', 'project.new'])
def test_nothing_takes_the_place_of_a_project_that_is_still_being_brought_back(
        slow, tmp_path, method, ended_first):
    """A page that reloads in the middle of its work has no project to show and nothing to ask
    about: a file opened then replaced the project as it came back, and dropped the copy of it."""
    under_way, go_on = slow

    async def body(url, service):
        other = tmp_path / 'other.hforge'
        async with connect(url, max_size=None) as socket:
            await socket.recv()
            await call(socket, 'project.import', {'path': str(PLATE / 'random.nc4')})
            assert 'error' not in await call(socket, 'project.save', {'path': str(other)}, 2)
        await ended(service)
        old, project = await at_work(url, service, under_way)
        copies = list((tmp_path / 'recovery').glob('*.json'))
        assert len(copies) == 1
        if ended_first:
            await old.close(1001)
            await ended(service)
        page = await Page.at(url)
        claim = page.ask('project.claim', {'session': 'page-1'})
        # at once, with the claim barely sent, and again as it waits
        params = {'path': str(other)} if method == 'project.open' else {}
        first = page.ask(method, params)
        told = await page.told()
        assert told == {'title': project.project.name, 'doing': 'Import', 'unsaved': True}
        refused = await asyncio.wait_for(page.ask(method, params), PATIENCE_S)
        assert refused['error']['code'] == 'refused'
        assert refused['error']['reason'] == 'bringing_back'
        assert 'being brought back' in refused['error']['message']
        assert not claim.done()
        go_on.set()
        assert 'Time History' in names(await claim)
        assert (await first)['error']['reason'] == 'bringing_back'
        assert service.pages['page-1'].project is project and project.modified
        await service.copies_written()
        assert list((tmp_path / 'recovery').glob('*.json')) == copies
        # the page has it now, and what it asks from here on is its own choice
        assert 'error' not in await page.ask(method, params)
        await old.close()
        await page.socket.close()

    served(body)


def test_a_page_that_asks_for_nothing_kept_is_not_held(tmp_path):
    """Requests sent straight after a claim with nothing to bring back are answered as they come."""

    async def body(url, service):
        page = await Page.at(url)
        claim, new = page.ask('project.claim', {'session': 'page-1'}), page.ask('project.new')
        assert (await claim)['result'] == {'project': None}
        assert 'error' not in await new
        assert not page.events
        await page.socket.close()

    served(body)


def test_a_project_a_claim_waits_for_is_found_by_the_pages_next_one(slow, monkeypatch):
    """The second reload in the middle of one piece of work found nothing under the page's name,
    and the time the project is held ran on while a claim waited for it."""
    under_way, go_on = slow
    monkeypatch.setattr(server, 'RELOAD_S', 0.3)

    async def body(url, service):
        old, project = await at_work(url, service, under_way)
        await old.close(1001)
        await ended(service)
        page = await Page.at(url)
        page.ask('project.claim', {'session': 'page-1'})
        await page.told()
        assert list(service.kept) == ['page-1'], 'found under its name as it is waited for'
        assert not recovery.found(), 'and offered to no other page'
        await asyncio.sleep(0.5)
        service.let_go()
        assert list(service.kept) == ['page-1'], 'not let go while a claim waits'
        await page.socket.close(1001)
        await ended(service)
        service.let_go()
        assert list(service.kept) == ['page-1'], 'its time starts again as the claim ends'
        assert [copy['title'] for copy in recovery.found()] == [project.project.name]
        # two at once: the second comes before the service has seen the first go
        second, third = await Page.at(url), await Page.at(url)
        second.ask('project.claim', {'session': 'page-1'})
        await second.told()
        last = third.ask('project.claim', {'session': 'page-1'})
        await third.told()
        go_on.set()
        assert 'Time History' in names(await last)
        assert service.pages['page-1'].project is project and not service.kept
        await second.socket.close(1001)
        await third.socket.close()
        await ended(service)

    served(body)


def test_a_project_put_back_is_let_go_after_its_time(slow, monkeypatch):
    under_way, go_on = slow
    monkeypatch.setattr(server, 'RELOAD_S', 0.0)

    async def body(url, service):
        old, _ = await at_work(url, service, under_way)
        lock = service.pages['page-1']._project_lock
        page = await Page.at(url)
        page.ask('project.claim', {'session': 'page-1'})
        await page.told()
        await page.socket.close(1001)
        await old.close(1001)
        await ended(service)
        await asyncio.sleep(CLOCK_S)
        service.let_go()
        assert not service.kept
        go_on.set()
        await until(lambda: not lock.work)

    served(body)


@pytest.mark.parametrize('ended_first', [True, False])
def test_a_page_goes_on_without_a_project_whose_work_does_not_end(slow, ended_first):
    """Its unsaved work is offered as any other left behind is, up to the work that never ended."""
    under_way, go_on = slow

    async def body(url, service):
        old, project = await at_work(url, service, under_way)
        lock = service.pages['page-1']._project_lock
        if ended_first:
            await old.close(1001)
            await ended(service)
        page = await Page.at(url)
        claim = page.ask('project.claim', {'session': 'page-1'})
        await page.told()
        went = await asyncio.wait_for(page.ask('project.claim', {'session': 'page-1',
                                                                 'without': True}), PATIENCE_S)
        assert names(went) == []
        assert (await claim)['result'] == {'project': None}
        now = service.pages['page-1']
        assert now.project is not project and not len(now.project.project)
        assert 'error' not in await asyncio.wait_for(page.ask('project.new'), PATIENCE_S)
        if not ended_first:
            await old.close(1001)
            await ended(service, 1)
            await service.copies_written()
        assert service.pages['page-1'] is now
        (copy,) = (await asyncio.wait_for(page.ask('project.recovery'), PATIENCE_S))['result']['copies']
        back = await asyncio.wait_for(page.ask('project.recover', {
            'id': copy['id'], 'action': 'restore'}), PATIENCE_S)
        assert 'Time History' in names(back)
        go_on.set()
        await until(lambda: not lock.work)
        await page.socket.close()

    served(body)


def test_a_page_that_goes_on_as_its_project_arrives_has_it():
    async def body(url, service):
        old = await opened(url, 'page-1')
        await old.close(1001)
        await ended(service)
        page = await Page.at(url)
        assert 'Time History' in names(await page.ask('project.claim', {'session': 'page-1'}))
        again = await page.ask('project.claim', {'session': 'page-1', 'without': True})
        assert 'Time History' in names(again), 'there was nothing left to wait for'
        assert 'Time History' in names(await page.ask('project.claim', {'session': 'page-1'})), \
            'a page that asks again, having heard no answer, is told what it has'
        await page.socket.close()

    served(body)
