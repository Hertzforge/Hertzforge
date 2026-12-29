"""The service names every request it has not yet answered, at a fixed interval, wherever the
request waits: on a worker, or queued behind the project's lock. The shell times a request out
only after a stretch with no word of it, so a slow answer (a show of a large model's modes) is
waited for and a service that has stopped is found."""

from __future__ import annotations

import asyncio
import threading
import time

from websockets.asyncio.client import connect

from hertzforge.service import frames
from hertzforge.service import server as server_module
from hertzforge.service.descriptors import Operation
from hertzforge.service.server import OPERATIONS, Service, start

#: set once the client has heard enough reports of the work to end it
HEARD = threading.Event()


def _sleeps(project, params):
    """Work that reports no progress of its own, until the client has heard of it."""
    assert HEARD.wait(60)
    return []


SLEEPS = Operation(id='project.test_sleeps', title='Sleeps', workspace='signals',
                   summary='A test operation that works until it is heard of.', params=(),
                   outputs=(), run=_sleeps)


async def _exchange():
    service = Service((*OPERATIONS, SLEEPS))
    server = await start(service, port=0)
    port = server.sockets[0].getsockname()[1]
    heard: list[tuple[float, dict]] = []
    try:
        async with connect(f'ws://127.0.0.1:{port}', max_size=None) as socket:
            hello = frames.decode(await socket.recv())
            started = time.monotonic()
            for ident, method, params in ((1, 'op.run', {'op': SLEEPS.id, 'params': {}}),
                                          # queued behind the operation's hold on the project
                                          (2, 'project.journal', {})):
                await socket.send(frames.encode_text({'type': 'request', 'id': ident,
                                                      'method': method, 'params': params}))
            answered = 0
            ends = None
            while ends is None or time.monotonic() < ends:
                try:
                    message = frames.decode(await asyncio.wait_for(socket.recv(), 0.1))
                except TimeoutError:
                    continue
                heard.append((time.monotonic() - started, message))
                if len(heard) == 5:
                    HEARD.set()
                if message['type'] == 'response':
                    answered += 1
                    if answered == 2:
                        # long enough for several reports, were any still sent
                        ends = time.monotonic() + 0.3
    finally:
        server.close()
        await server.wait_closed()
        service.close()
    return hello, heard


def test_every_unanswered_request_is_named_until_it_is_answered(monkeypatch):
    monkeypatch.setattr(server_module, 'WORKING_S', 0.05)
    HEARD.clear()
    hello, heard = asyncio.run(_exchange())
    assert hello['working_s'] == 0.05

    reports = [(at, m['data']['ids']) for at, m in heard
               if m['type'] == 'event' and m['topic'] == 'request.working']
    answered = {m['id']: at for at, m in heard if m['type'] == 'response'}
    assert set(answered) == {1, 2}
    assert all('error' not in m for _, m in heard if m['type'] == 'response')
    # the queued request as well as the running one
    before = [ids for at, ids in reports if at < min(answered.values())]
    assert len(before) >= 5, reports
    assert all(ids == [1, 2] for ids in before), reports
    # an answered request is named no more, and nothing is reported once all are answered
    for ident, at in answered.items():
        assert not [ids for t, ids in reports if t > at and ident in ids], reports
    assert not [ids for t, ids in reports if t > max(answered.values())], reports


def test_the_goldens_validate_and_are_what_the_service_sends(validate):
    import json

    from hertzforge.service import protocol

    from .conftest import GOLDEN

    hello = frames.decode((GOLDEN / 'hello_analysis.json').read_text(encoding='utf-8'))
    validate(hello)
    ours = protocol.hello(server_module.WORKING_S)
    assert list(hello) == list(ours), 'hello keys in contract order'
    assert (hello['interface'], hello['working_s']) == (ours['interface'], ours['working_s'])

    text = (GOLDEN / 'event_request_working.json').read_text(encoding='utf-8')
    event = frames.decode(text)
    validate(event)
    validate(event['data'], 'requestWorking')
    assert event['topic'] == 'request.working'
    assert frames.pack(event) == json.dumps(event, separators=(',', ':'), ensure_ascii=False)
