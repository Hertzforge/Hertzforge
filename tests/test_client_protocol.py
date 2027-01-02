"""The client library on sds/1 against servers in this process: a fake that answers as the
contract says (`schema/PROTOCOL.md`, "Messages"), and the analysis service itself.

The fake reads every request with the service's own codec and writes every answer with it, so a
binary round trip here is the codec's both ways through the client."""

from __future__ import annotations

import asyncio
import contextlib
import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import jsonschema
import numpy as np
import pytest
from websockets.asyncio.server import serve

from hertzforge.client import Client, ConnectionProblem, ServiceError, SyncClient, run_module
from hertzforge.service import frames

ROOT = Path(__file__).resolve().parent.parent

HELLO = {'type': 'hello', 'protocol': 'sds/1', 'service': 'control', 'version': '0.0.1'}


class Fake:
    """A server that greets with `hello` and answers by method:

    - `echo`: the params back, in a binary frame when they hold arrays
    - `fail`: the error in params (`code`, `message`, `reason`, `detail`)
    - `slow` / `fast`: `slow` answers only after `fast` has, so the answers cross
    - `emit`: sends the events in params (`events`: [topic, data]) then answers
    - `drop`: closes the connection without answering
    - `session.claim`: sends `session.changed`, then answers with the lease presented, or
      `lease-1`; `claims` keeps them
    - `seat.take_back` with `take_back_lease` set: answers as `session.claim` does, with it
    - `session.state`: answers as the control service does
    - `bad_error`: answers with `error` set to params' `error`, whatever it is
    - `silent`: never answers"""

    def __init__(self, hello=None, first=None):
        self.hello = HELLO if hello is None else hello
        self.first = first
        self.claims = []
        self.requests = []
        self.take_back_lease = None
        self._fast_done = asyncio.Event()

    async def handler(self, socket):
        await socket.send(self.first if self.first is not None
                          else frames.encode_text(self.hello))
        tasks = set()
        async for frame in socket:
            request = frames.decode(frame)
            self.requests.append(request)
            task = asyncio.create_task(self.answer(socket, request))
            tasks.add(task)
            task.add_done_callback(tasks.discard)

    async def answer(self, socket, request):
        ident, method, params = request['id'], request['method'], request['params']
        if method == 'echo':
            await socket.send(frames.pack({'type': 'response', 'id': ident, 'result': params}))
        elif method == 'fail':
            await socket.send(frames.encode_text(
                {'type': 'response', 'id': ident, 'error': params}))
        elif method == 'slow':
            await self._fast_done.wait()
            await socket.send(frames.encode_text(
                {'type': 'response', 'id': ident, 'result': {'was': 'slow'}}))
        elif method == 'fast':
            await socket.send(frames.encode_text(
                {'type': 'response', 'id': ident, 'result': {'was': 'fast'}}))
            self._fast_done.set()
        elif method == 'emit':
            for seq, (topic, data) in enumerate(params['events']):
                await socket.send(frames.pack(
                    {'type': 'event', 'topic': topic, 'seq': seq, 'data': data}))
            await socket.send(frames.encode_text({'type': 'response', 'id': ident,
                                                  'result': {}}))
        elif method == 'drop':
            await socket.close()
        elif method == 'session.claim':
            self.claims.append(dict(params))
            # as the control service does: the change is told before the claim is answered
            await socket.send(frames.encode_text({'type': 'event', 'topic': 'session.changed',
                                                  'seq': 0, 'data': {'role': 'controller'}}))
            await socket.send(frames.encode_text({'type': 'response', 'id': ident, 'result': {
                'role': 'controller', 'lease': params.get('lease', 'lease-1'),
                'resumed': 'lease' in params, 'heartbeat_s': 5, 'timeout_s': 30}}))
        elif method == 'seat.take_back' and self.take_back_lease is not None:
            await socket.send(frames.encode_text({'type': 'response', 'id': ident, 'result': {
                'role': 'controller', 'lease': self.take_back_lease, 'resumed': False,
                'heartbeat_s': 5, 'timeout_s': 30}}))
        elif method == 'session.state':
            await socket.send(frames.encode_text({'type': 'response', 'id': ident, 'result': {
                'role': 'controller', 'controller': {'name': 'x', 'present': True},
                'orphan_s': None, 'heartbeat_s': 5, 'timeout_s': 30}}))
        elif method == 'bad_error':
            await socket.send(frames.encode_text({'type': 'response', 'id': ident,
                                                  'error': params['error']}))
        elif method == 'silent':
            pass
        else:
            await socket.send(frames.encode_text({'type': 'response', 'id': ident, 'error': {
                'code': 'unknown_method', 'message': f'no method {method}'}}))


@contextlib.asynccontextmanager
async def running(fake):
    async with serve(fake.handler, '127.0.0.1', 0) as server:
        port = server.sockets[0].getsockname()[1]
        yield f'ws://127.0.0.1:{port}/'


def go(coroutine):
    return asyncio.run(asyncio.wait_for(coroutine, 30))


# -- hello ---------------------------------------------------------------------------------

def test_the_hello_is_read_and_its_optional_interface_exposed():
    async def check(hello):
        async with running(Fake(hello)) as url, Client(url) as client:
            return client.hello

    plain = go(check(HELLO))
    assert (plain.protocol, plain.service, plain.version, plain.interface) == (
        'sds/1', 'control', '0.0.1', None)
    newer = go(check({**HELLO, 'interface': '1.2', 'later': True}))
    assert newer.interface == '1.2'
    assert newer.raw['later'] is True


@pytest.mark.parametrize('hello, says', [
    ({**HELLO, 'protocol': 'sds/2'}, "speaks 'sds/2'"),
    ({**HELLO, 'protocol': 'sds/1.1'}, "speaks 'sds/1.1'"),
    ({k: v for k, v in HELLO.items() if k != 'protocol'}, 'speaks None'),
    ({'type': 'event', 'topic': 'x', 'data': {}}, 'did not greet with hello'),
])
def test_anything_but_an_exact_sds1_hello_is_refused(hello, says):
    async def check():
        async with running(Fake(hello)) as url:
            client = Client(url)
            with pytest.raises(ConnectionProblem, match=says):
                await client.open()
            assert not client.connected

    go(check())


@pytest.mark.parametrize('greeting, says', [
    ('close', 'closed the connection before its hello'),
    ('nothing', 'sent no hello in 0.5 s'),
    ('not json', 'sent an unreadable hello'),
    (b'SDS0 not a frame', 'sent an unreadable hello'),
])
def test_a_hello_that_never_comes_or_cannot_be_read_is_a_connection_problem(greeting, says):
    async def handler(socket):
        if greeting == 'close':
            await socket.close()
        elif greeting == 'nothing':
            await asyncio.sleep(3)
        else:
            await socket.send(greeting)
            await asyncio.sleep(3)

    async def check():
        async with serve(handler, '127.0.0.1', 0) as server:
            port = server.sockets[0].getsockname()[1]
            client = Client(f'ws://127.0.0.1:{port}/', open_timeout=0.5)
            with pytest.raises(ConnectionProblem, match=says):
                await client.open()
            assert not client.connected

    go(check())


def test_the_service_asked_for_must_be_the_one_that_greets():
    async def check():
        async with running(Fake()) as url:
            with pytest.raises(ConnectionProblem, match='is the control service, not the '
                                                        'analysis service'):
                await Client(url, service='analysis').open()
            async with Client(url, service='control') as client:
                assert client.hello.service == 'control'

    go(check())


def test_a_service_that_is_not_there_is_a_connection_problem():
    async def check():
        async with running(Fake()) as url:
            pass                                  # closed again: nothing listens there now
        with pytest.raises(ConnectionProblem, match='could not connect'):
            await Client(url, open_timeout=2).open()

    go(check())


# -- requests ------------------------------------------------------------------------------

def test_arrays_go_out_and_come_back_through_the_codec_with_their_dtypes_and_shapes():
    sent = {'f32': np.array([1.5, -2.25], dtype=np.float32),
            'f64': np.linspace(0, 1, 7).reshape(7, 1),
            'i32': np.array([[-3, 4], [5, -6]], dtype=np.int32),
            'u32': np.array([2**32 - 1], dtype=np.uint32),
            'u8': np.arange(250, 256, dtype=np.uint8),
            'nested': [{'x': np.zeros((2, 3, 4))}], 'plain': 'text'}
    fake = Fake()

    async def check():
        async with running(fake) as url, Client(url) as client:
            return await client.call('echo', sent)

    back = go(check())
    for key in ('f32', 'f64', 'i32', 'u32', 'u8'):
        assert isinstance(back[key], np.ndarray)
        assert back[key].dtype == sent[key].dtype and back[key].shape == sent[key].shape
        np.testing.assert_array_equal(back[key], sent[key])
    assert back['nested'][0]['x'].shape == (2, 3, 4)
    assert back['plain'] == 'text'
    # the request itself went as a binary frame the service's codec reads
    assert isinstance(fake.requests[0]['params']['u8'], np.ndarray)


def test_answers_are_matched_to_their_requests_by_id_when_they_come_back_out_of_order():
    async def check():
        async with running(Fake()) as url, Client(url) as client:
            return await asyncio.gather(client.call('slow'), client.call('fast'))

    assert go(check()) == [{'was': 'slow'}, {'was': 'fast'}]


def test_an_error_response_is_raised_with_its_code_reason_message_and_detail():
    error = {'code': 'refused', 'reason': 'controller_held',
             'message': 'Another client controls this service (Shell on bench-pc).',
             'detail': {'holder': 'Shell on bench-pc'}}

    async def check(params):
        async with running(Fake()) as url, Client(url) as client:
            with pytest.raises(ServiceError) as raised:
                await client.call('fail', params)
            return raised.value

    found = go(check(error))
    assert (found.code, found.reason, found.message, found.detail, found.method) == (
        'refused', 'controller_held', error['message'], error['detail'], 'fail')
    assert found.to_dict() == {**error, 'method': 'fail'}
    assert str(found) == f'controller_held: {error["message"]}'
    bare = go(check({'code': 'not_found', 'message': 'no such dataset'}))
    assert (bare.code, bare.reason, bare.detail) == ('not_found', None, {})
    unknown = go(check({'code': 'unknown_method', 'message': 'x'}))
    assert unknown.code == 'unknown_method'


@pytest.mark.parametrize('error', ['oops', ['refused'], 7])
def test_an_error_that_is_not_an_object_fails_that_call_only(error):
    async def check():
        async with running(Fake()) as url:
            client = Client(url)
            await client.open()
            with pytest.raises(ServiceError) as raised:
                await client.call('bad_error', {'error': error})
            assert raised.value.code == 'internal' and raised.value.detail == {'error': error}
            assert await client.call('echo', {'still': 'here'}) == {'still': 'here'}
            await client.close()                    # and closing raises nothing

    go(check())


def test_an_error_whose_detail_is_not_an_object_keeps_it_under_detail():
    async def check():
        async with running(Fake()) as url, Client(url) as client:
            with pytest.raises(ServiceError) as raised:
                await client.call('bad_error', {'error': {'code': 'refused', 'message': 'm',
                                                          'detail': 'words'}})
            return raised.value

    assert go(check()).detail == {'detail': 'words'}


def test_a_connection_lost_before_the_answer_fails_the_call_and_ends_the_event_streams():
    async def check():
        async with running(Fake()) as url, Client(url) as client:
            stream = client.events()
            with pytest.raises(ConnectionProblem, match='drop: the connection closed'):
                await client.call('drop')
            assert [e async for e in stream] == []
            assert not client.connected
            with pytest.raises(ConnectionProblem, match='not connected'):
                await client.call('echo')

    go(check())


def test_a_call_with_no_answer_times_out():
    async def check():
        async with running(Fake()) as url, Client(url, timeout=0.2) as client:
            with pytest.raises(TimeoutError, match='silent: no answer'):
                await client.call('silent')
            # the connection is still good for the next call
            assert await client.call('echo', {'a': 1}) == {'a': 1}

    go(check())


def test_params_a_frame_cannot_carry_are_refused_before_anything_waits_for_an_answer():
    # a NaN cannot go in a JSON frame: the call raises at once, and no request is left
    # pending to fail later (when the connection closes) with nobody to hear it
    async def check():
        async with running(Fake()) as url, Client(url) as client:
            with pytest.raises(frames.FrameError):
                await client.call('echo', {'x': float('nan')})
            assert client._pending == {}
            assert await client.call('echo', {'a': 1}) == {'a': 1}

    go(check())


# -- events --------------------------------------------------------------------------------

def test_events_reach_iterators_by_topic_pattern_and_callbacks_with_their_arrays():
    events = [['random.state', {'state': 'running'}], ['session.changed', {'role': 'observer'}],
              ['random.live', {'views': [{'y': np.arange(4.0)}]}],
              ['random.state', {'state': 'finished'}]]

    async def check():
        async with running(Fake()) as url, Client(url) as client:
            random_only = client.events('random.*')
            states = client.events('random.state')
            called = []
            seen_async = []

            async def later(event):
                seen_async.append(event.topic)

            client.on('session.changed', called.append)
            client.on(('random.live',), later)
            await client.call('emit', {'events': events})
            got = [await random_only.next(5) for _ in range(3)]
            got_states = [await states.next(5) for _ in range(2)]
            assert await states.next(0.1) is None
            return got, got_states, called, seen_async

    got, got_states, called, seen_async = go(check())
    assert [e.topic for e in got] == ['random.state', 'random.live', 'random.state']
    assert [e.seq for e in got] == [0, 2, 3]
    np.testing.assert_array_equal(got[1].data['views'][0]['y'], np.arange(4.0))
    assert [e.data['state'] for e in got_states] == ['running', 'finished']
    assert [e.data for e in called] == [{'role': 'observer'}]
    assert seen_async == ['random.live']


def test_a_callback_may_call_the_client_without_holding_up_the_answers():
    """The control service tells `session.changed` before it answers the claim. A callback
    that asks `session.state` from there must not stall the reader the answers come by."""
    async def check():
        async with running(Fake()) as url, Client(url, timeout=3) as client:
            asked = asyncio.Event()
            found = []

            async def ask(event):
                found.append(await client.session_state())
                asked.set()

            client.on('session.changed', ask)
            claimed = await client.claim('x')
            await asyncio.wait_for(asked.wait(), 3)
            return claimed, client.lease, found

    claimed, lease, found = go(check())
    assert claimed['lease'] == 'lease-1' and lease == 'lease-1'
    assert found[0]['timeout_s'] == 30


def test_a_callback_gets_its_events_one_at_a_time_in_order():
    events = [['t', {'n': n}] for n in range(12)]

    async def check():
        async with running(Fake()) as url, Client(url) as client:
            seen, busy = [], []

            async def slow(event):
                busy.append(1)
                assert len(busy) == 1, 'called again before it returned'
                await asyncio.sleep(0.01 * (event.data['n'] % 3))
                seen.append(event.data['n'])
                busy.pop()

            client.on('t', slow)
            await client.call('emit', {'events': events})
            for _ in range(100):
                if len(seen) == 12:
                    break
                await asyncio.sleep(0.02)
            return seen

    assert go(check()) == list(range(12))


def test_a_cancelled_callback_is_called_no_more():
    async def check():
        async with running(Fake()) as url, Client(url) as client:
            seen = []
            subscription = client.on('t', lambda e: seen.append(e.data['n']))
            await client.call('emit', {'events': [['t', {'n': 1}]]})
            await asyncio.sleep(0.1)
            subscription.cancel()
            await client.call('emit', {'events': [['t', {'n': 2}]]})
            await asyncio.sleep(0.1)
            return seen

    assert go(check()) == [1]


def test_an_unread_stream_keeps_its_latest_events_and_counts_what_it_dropped():
    events = [['t', {'n': n}] for n in range(10)]

    async def check():
        async with running(Fake()) as url, Client(url) as client:
            stream = client.events('t', buffer=3)
            await client.call('emit', {'events': events})
            kept = [(await stream.next(1)).data['n'] for _ in range(3)]
            return kept, stream.dropped

    assert go(check()) == ([7, 8, 9], 7)


def test_a_failing_callback_keeps_the_connection_and_its_subscription():
    async def check():
        async with running(Fake()) as url, Client(url) as client:
            def broken(event):
                raise RuntimeError('boom')

            client.on('t', broken)
            await client.call('emit', {'events': [['t', {}], ['t', {}]]})
            assert await client.call('echo', {'ok': True}) == {'ok': True}
            return client.unreadable

    assert len(go(check())) == 2


# -- the seat ------------------------------------------------------------------------------

def test_a_claim_after_a_reconnect_presents_the_lease_it_was_given():
    fake = Fake()

    async def check():
        async with running(fake) as url, Client(url) as client:
            first = await client.claim('Bench agent')
            await client.reconnect()
            return first, client.lease

    first, lease = go(check())
    assert first['lease'] == 'lease-1' and lease == 'lease-1'
    assert fake.claims == [{'name': 'Bench agent'}, {'name': 'Bench agent', 'lease': 'lease-1'}]


def test_the_seat_verbs_send_the_params_the_protocol_names():
    fake = Fake()
    setup = {'duration_s': 30}

    async def check():
        async with running(fake) as url, Client(url) as client:
            for call in (client.seat_hand_off('agent-1', 2, 'run', stop_on=['warning']),
                         client.seat_take_back(), client.seat_take_back('Bench person'),
                         client.seat_request('random', setup, 'a first run'),
                         client.seat_request(runs=[{'module': 'random', 'config': setup}]),
                         client.seat_request(act='laws.import', params={'path': '/data/a.wasm'},
                                             note='the law for the next test'),
                         client.seat_approve('r1'), client.seat_decline('r1', 'not today'),
                         client.seat_decline('r1'),
                         client.seat_why('r1', 'why this level?'),
                         client.seat_answer('r1', 'the fixture is rated for it'),
                         client.seat_setup_ready(), client.seat_setup_ready(False),
                         client.run_outcome('shock'),
                         client.run_judge(module='random', parameters={'lines_percent': 95}),
                         client.run_judge(folder='runs/a'),
                         client.series_read(), client.series_read('Life 1'),
                         client.series_propose('again', 'Only the stop itself ended it')):
                with pytest.raises(ServiceError):       # the fake has none of them
                    await call
            with pytest.raises(ValueError):
                await client.seat_request()
            with pytest.raises(ValueError):
                await client.seat_request('random', runs=[{'module': 'random'}])
            with pytest.raises(ValueError):
                await client.seat_request('random', act='laws.import')
            with pytest.raises(ValueError):
                await client.seat_request('random', params={'path': 'a'})

    go(check())
    sent = [(r['method'], r['params']) for r in fake.requests]
    assert sent == [
        ('seat.hand_off', {'to': 'agent-1', 'level': 2, 'scope': 'run', 'stop_on': ['warning']}),
        ('seat.take_back', {}), ('seat.take_back', {'name': 'Bench person'}),
        ('seat.request', {'kind': 'run', 'module': 'random', 'config': setup,
                          'note': 'a first run'}),
        ('seat.request', {'kind': 'series', 'runs': [{'module': 'random', 'config': setup}]}),
        ('seat.request', {'kind': 'act', 'method': 'laws.import',
                          'params': {'path': '/data/a.wasm'},
                          'note': 'the law for the next test'}),
        ('seat.approve', {'id': 'r1'}),
        ('seat.decline', {'id': 'r1', 'reason': 'not today'}), ('seat.decline', {'id': 'r1'}),
        ('seat.why', {'id': 'r1', 'question': 'why this level?'}),
        ('seat.answer', {'id': 'r1', 'text': 'the fixture is rated for it'}),
        ('seat.setup_ready', {'ready': True}), ('seat.setup_ready', {'ready': False}),
        ('run.outcome', {'module': 'shock'}),
        ('run.judge', {'module': 'random', 'parameters': {'lines_percent': 95}}),
        ('run.judge', {'folder': 'runs/a', 'parameters': {}}),
        ('series.read', {}), ('series.read', {'test': 'Life 1'}),
        ('series.propose', {'choice': 'again', 'reason': 'Only the stop itself ended it'})]
    # every one is what the protocol's schema takes
    schema = json.loads((ROOT / 'schema' / 'protocol.schema.json').read_text(encoding='utf-8'))
    for method, params in sent:
        name = ''.join(w if i == 0 else w[:1].upper() + w[1:]
                       for i, w in enumerate(method.replace('.', '_').split('_'))) + 'Params'
        jsonschema.Draft202012Validator(
            {'$schema': schema['$schema'], '$defs': schema['$defs'],
             '$ref': f'#/$defs/{name}'}).validate(params)


def test_a_take_back_keeps_the_lease_it_answers_with():
    fake = Fake()

    async def check():
        async with running(fake) as url, Client(url) as client:
            await client.claim('Bench person')
            fake.take_back_lease = 'lease-9'
            await client.seat_take_back('Bench person')
            return client.lease

    assert go(check()) == 'lease-9'


# -- the blocking client -------------------------------------------------------------------

def test_the_blocking_client_calls_raises_and_iterates_events():
    async def serve_for(seconds, ready, url_box):
        async with running(Fake()) as url:
            url_box.append(url)
            ready.set()
            await asyncio.sleep(seconds)

    ready, url_box = threading.Event(), []
    server = threading.Thread(target=lambda: asyncio.run(serve_for(8, ready, url_box)))
    server.start()
    try:
        assert ready.wait(5)
        with SyncClient(url_box[0]) as client:
            assert client.hello.protocol == 'sds/1'
            back = client.call('echo', {'x': np.arange(3, dtype=np.int32)})
            np.testing.assert_array_equal(back['x'], [0, 1, 2])
            with pytest.raises(ServiceError) as raised:
                client.call('fail', {'code': 'refused', 'reason': 'run_active', 'message': 'm'})
            assert raised.value.reason == 'run_active'
            stream = client.events('a.*')
            client.call('emit', {'events': [['a.one', {'n': 1}], ['b', {}], ['a.two', {}]]})
            assert [stream.next(5).topic, stream.next(5).topic] == ['a.one', 'a.two']
            assert client.claim('Script')['lease'] == 'lease-1'
            # a callback on its own thread may make blocking calls on the client
            answered, found = threading.Event(), []

            def ask(event):
                found.append(client.session_state())
                answered.set()

            subscription = client.on('session.changed', ask)
            done = asyncio.run_coroutine_threadsafe(client.client.claim('Script'),
                                                    client.loop).result(5)
            assert done['lease'] == 'lease-1'
            assert answered.wait(5) and found[0]['timeout_s'] == 30
            subscription.cancel()
    finally:
        server.join()


# -- following a run -----------------------------------------------------------------------

class FakeRun(Fake):
    """Random's verbs, a run that goes configured, running, review (with pre-run checks),
    running, finished; with `stale`, the configure's own event comes after the start's
    answer. With `end_on_station`, `run.outcome` answers as the control service does once the
    record has ended, the first `outcome_after` asks with the record still open (else, as a
    service from before it, `unknown_method`)."""

    def __init__(self, folder, stale=True, outcome='completed', end_on_station=None,
                 outcome_after=0):
        super().__init__()
        self.folder = str(folder)
        self.stale = stale
        self.outcome = outcome
        self.end_on_station = end_on_station
        self.outcome_after = outcome_after
        self.outcome_asks = []

    def state(self, state, phase, **more):
        return {'run_id': 'r-1', 'state': state, 'phase': phase,
                'record': {'folder': self.folder}, **more}

    def now(self, state, phase, **more):
        self.current = self.state(state, phase, **more)
        return self.current

    async def answer(self, socket, request):
        ident, method = request['id'], request['method']

        async def reply(result):
            await socket.send(frames.encode_text({'type': 'response', 'id': ident,
                                                  'result': result}))

        async def event(data):
            await socket.send(frames.encode_text({'type': 'event', 'topic': 'random.state',
                                                  'seq': 1, 'data': data}))

        if method == 'random.configure':
            assert 'config' in request['params']
            await reply({'state': self.state('configured', 'idle'), 'warnings': []})
            if not self.stale:
                await event(self.state('configured', 'idle'))
        elif method == 'random.start':
            await reply(self.now('running', 'sysid'))
            if self.stale:
                await event(self.state('configured', 'idle'))
            checks = [{'code': 'drive_headroom', 'severity': 'info', 'message': 'ok'}]
            await event(self.now('review', 'awaiting_review', feasibility={'checks': checks}))
        elif method == 'random.proceed':
            await reply(self.now('running', 'engaged'))
            await event(self.now('finished', 'stopped', end={'outcome': self.outcome}))
        elif method == 'random.state':
            await reply(self.current)
        elif method == 'run.outcome' and self.end_on_station is not None:
            self.outcome_asks.append(request['params'])
            complete = len(self.outcome_asks) > self.outcome_after
            await reply({'module': 'random', 'state': self.current['state'],
                         'folder': self.folder, 'complete': complete,
                         'end': self.end_on_station if complete else None})
        else:
            await super().answer(socket, request)


def test_a_run_is_followed_to_the_review_hold_and_left_there_unless_told_to_proceed(tmp_path):
    async def check(proceed):
        async with running(FakeRun(tmp_path)) as url, Client(url) as client:
            seen = []
            result = await run_module(client, 'random', {'title': 'x'}, proceed=proceed,
                                      on_state=lambda s: seen.append(s['state']),
                                      outcome_wait_s=0.5)
            return result, seen

    (tmp_path / 'end.json').write_text(json.dumps(
        {'end': {'outcome': 'completed'}, 'outcome': {'module': 'random', 'all_within': True}}))
    held, seen = go(check(False))
    assert held['held'] is True and held['state']['state'] == 'review'
    assert held['checks'][0]['code'] == 'drive_headroom'
    # the configure's event, come after the start, is not taken for the run going back
    assert seen == ['running', 'review']
    done, seen = go(check(True))
    assert done['held'] is False and done['end'] == {'outcome': 'completed'}
    assert done['outcome'] == {'module': 'random', 'all_within': True}
    assert done['outcome_from'] == 'end.json'
    assert seen == ['running', 'review', 'running', 'finished']


def test_an_outcome_whose_folder_is_not_here_is_said_to_be_unreachable_at_once(
        tmp_path, monkeypatch):
    """A folder that is not on this computer is not waited for, as an `end.json` still to be
    written is, and a service without `run.outcome` cannot say."""
    from hertzforge.client import runs

    def sleep(_seconds):
        raise AssertionError('it waited for a folder that is not here')

    monkeypatch.setattr(runs, 'time', SimpleNamespace(monotonic=time.monotonic, sleep=sleep))

    async def check():
        async with running(FakeRun(tmp_path / 'elsewhere')) as url, Client(url) as client:
            return await run_module(client, 'random', {}, proceed=True, outcome_wait_s=5)

    done = go(check())
    assert done['outcome'] is None and done['outcome_from'] == 'unreachable'


def test_an_outcome_whose_folder_is_not_here_is_asked_of_the_service(tmp_path):
    """From another computer the summary comes from `run.outcome`, the service reading the
    record's `end.json` on the station, once the record has ended."""
    end = {'end': {'outcome': 'completed'}, 'outcome': {'module': 'random', 'all_within': True}}
    fake = FakeRun(tmp_path / 'elsewhere', end_on_station=end, outcome_after=2)

    async def check():
        async with running(fake) as url, Client(url) as client:
            return await run_module(client, 'random', {}, proceed=True, outcome_wait_s=5)

    done = go(check())
    assert done['outcome'] == end['outcome'] and done['outcome_from'] == 'run.outcome'
    assert fake.outcome_asks == [{'module': 'random'}] * 3


def test_an_end_json_still_to_be_written_is_waited_for(tmp_path):
    async def check():
        async with running(FakeRun(tmp_path)) as url, Client(url) as client:
            async def write_later():
                await asyncio.sleep(0.5)
                (tmp_path / 'end.json').write_text('{"outcome": {"module": "random"}}')

            writer = asyncio.create_task(write_later())
            done = await run_module(client, 'random', {}, proceed=True, outcome_wait_s=5)
            await writer
            return done

    done = go(check())
    assert done['outcome'] == {'module': 'random'} and done['outcome_from'] == 'end.json'


# -- the analysis service itself -----------------------------------------------------------

def test_the_analysis_service_lists_its_operations_and_runs_one_by_name():
    from hertzforge.service.server import Service, start

    def arrays_in(node):
        if isinstance(node, np.ndarray):
            return 1
        if isinstance(node, dict):
            return sum(arrays_in(v) for v in node.values())
        if isinstance(node, list):
            return sum(arrays_in(v) for v in node)
        return 0

    async def check():
        listening = await start(Service(), '127.0.0.1', 0)
        port = listening.sockets[0].getsockname()[1]
        try:
            async with Client(f'ws://127.0.0.1:{port}/', service='analysis') as client:
                operations = await client.catalog()
                await client.call('project.new', {'title': 'Scripted'})
                made = await client.run_op('project.new_geometry',
                                           {'name': 'Part', 'unit': 'in'})
                block = await client.run_op('project.add_solid_block', {'geometry': 'Part'})
                with pytest.raises(ServiceError) as raised:
                    await client.run_op('project.no_such_operation')
                return client.hello, operations, made, block, raised.value
        finally:
            listening.close()
            await listening.wait_closed()

    hello, operations, made, block, refused = go(check())
    assert hello.service == 'analysis'
    ids = {op['id'] for op in operations}
    assert {'project.new_geometry', 'project.generate_signal'} <= ids
    assert 'Part' in json.dumps(made['project'], default=str)
    assert arrays_in(block['views']) > 0, 'a solid block is drawn with arrays'
    assert refused.code in ('not_found', 'bad_request')
