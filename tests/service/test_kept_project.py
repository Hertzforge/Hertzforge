"""A connection that breaks off: the line the service writes says why, and its project is
kept for the page to claim when it connects again (`project.claim`)."""

from __future__ import annotations

import asyncio
import logging
import threading
from pathlib import Path

import pytest
from websockets.asyncio.client import connect

from hertzforge.service import frames, projects, server, station_saves
from hertzforge.service.server import Service, start

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'


async def call(socket, method, params, ident=1):
    await socket.send(frames.encode_text(
        {'type': 'request', 'id': ident, 'method': method, 'params': params}))
    while True:
        message = frames.decode(await socket.recv())
        if message['type'] != 'event':
            return message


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
    for _ in range(200):
        if service.connections == count:
            return
        await asyncio.sleep(0.01)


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
        await asyncio.sleep(0.01)
        service.let_go()
        assert not service.kept

    served(body)


def test_a_kept_project_is_let_go_after_its_time(monkeypatch):
    monkeypatch.setattr(server, 'KEPT_S', 0.0)

    async def body(url, service):
        socket = await opened(url, 'page-1')
        socket.transport.abort()
        await ended(service)
        await asyncio.sleep(0.01)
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
            while not before.wanted:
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
            await asyncio.sleep(0.01)
        async with connect(url, max_size=None) as again:
            await again.recv()
            if ended_first:
                await old.close(code)
                await ended(service, 1)
            claim = asyncio.create_task(call(again, 'project.claim', {'session': 'page-1'}))
            while not (before.wanted or ended_first):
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
            while not before.wanted:
                await asyncio.sleep(0.01)
            again.transport.abort()
            await ended(service, 1)
            while before.wanted:
                await asyncio.sleep(0.01)
        claim.cancel()
        assert service.pages['page-1'] is before and not service.kept
        assert 'Time History' in names(await call(old, 'project.import',
                                                  {'path': str(PLATE / 'modal.nc4')}, 5))
        await old.close()

    served(body)
