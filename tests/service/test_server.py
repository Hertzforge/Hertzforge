"""The service over a real socket: hello, its methods, the errors, and an
event loop that stays free while the work runs."""

from __future__ import annotations

import asyncio
import contextlib
import gc
import json
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed

from hertzforge.service import __main__ as entry
from hertzforge.service import frames, projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import (
    OPERATIONS,
    SWITCH_INTERVAL,
    WORKING_S,
    Connection,
    Service,
    preload,
    start,
)

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'


class Client:
    def __init__(self, socket):
        self.socket = socket
        self.ident = 0

    async def call(self, method, params=None, *, raw=False):
        self.ident += 1
        await self.socket.send(frames.encode_text(
            {'type': 'request', 'id': self.ident, 'method': method,
             'params': {} if params is None else params}))
        while True:
            frame = await self.socket.recv()
            message = frames.decode(frame)
            # a long import reports progress events before its response
            if message['type'] != 'event':
                break
        assert message['id'] == self.ident
        return (message, frame) if raw else message


def wire(message):
    return frames.to_wire(message)[0]


#: packages whose first import, if it happened while serving, would hold the
#: interpreter lock against the event loop
HEAVY = ('hertzforge', 'netCDF4', 'h5py', 'pandas', 'scipy', 'pint')


def _heavy(modules):
    # a None entry is a module refused, not loaded
    return {name for name, module in modules.items()
            if module is not None and name.split('.')[0] in HEAVY}


async def _session(check, imported=None):
    # the process prepared as the entry point prepares it (__main__._serve);
    # the switch interval is put back after
    preload()
    interval = sys.getswitchinterval()
    service = Service()
    server = await start(service, '127.0.0.1', 0)
    port = server.sockets[0].getsockname()[1]
    before = _heavy(dict(sys.modules))
    lag = {'held': 0.0, 'busy': 0.0, 'collecting': 0.0, 'run': True}

    async def ticker():
        last, spent = time.perf_counter(), time.thread_time()
        while lag['run']:
            await asyncio.sleep(0.005)
            now, used = time.perf_counter(), time.thread_time()
            lag['held'] = max(lag['held'], now - last - 0.005)
            lag['busy'] = max(lag['busy'], used - spent)
            last, spent = now, used

    loop_thread, started = threading.get_ident(), {}

    def collected(phase, info):
        # the longest collection on the loop's thread, which the failure messages name
        if threading.get_ident() != loop_thread:
            return
        if phase == 'start':
            started['at'] = time.thread_time()
        else:
            lag['collecting'] = max(lag['collecting'], time.thread_time() - started['at'])

    # What the process held before the session is frozen out of the collector while it runs, so
    # a full collection that falls on the loop's thread walks what the session made and not the
    # heap the tests before it left in this worker. On Python 3.13, at test_smoke in a worker of
    # the full suite, that heap is about 360,000 objects and one full pass over it takes 87 ms of
    # the thread on an M-series Mac, where everything the service does in the session takes
    # 7-14 ms; on a CI runner five times slower such a pass held the thread 289 ms and failed the
    # 250 ms bar. What preload imported is frozen too, which the service never does.
    gc.collect()
    gc.freeze()
    gc.callbacks.append(collected)
    tick = asyncio.create_task(ticker())
    sys.setswitchinterval(SWITCH_INTERVAL)
    try:
        async with connect(f'ws://127.0.0.1:{port}/', max_size=None,
                           compression=None) as socket:
            await check(Client(socket), socket)
    finally:
        sys.setswitchinterval(interval)
        lag['run'] = False
        await tick
        gc.callbacks.remove(collected)
        gc.unfreeze()
        server.close()
        await server.wait_closed()
        service.close()
    if imported is not None:
        imported.update(_heavy(dict(sys.modules)) - before)
    return lag


async def _study(client, socket, validate, seen):
    hello = frames.decode(await socket.recv())
    validate(hello)
    assert hello == {'type': 'hello', 'protocol': 'sds/1',
                     'service': 'analysis', 'version': hello['version'],
                     'interface': '2.2', 'working_s': WORKING_S}

    catalog, frame = await client.call('catalog.list', raw=True)
    assert isinstance(frame, str)
    validate(catalog)
    validate(catalog['result'], 'catalog')

    opened = await client.call('project.import', {'path': str(PLATE / 'random.nc4')})
    validate(opened)
    names = [o['name'] for o in opened['result']['project']['objects']]
    assert 'Time History' in names
    for op in ('project.plot', 'project.waterfall'):
        response, frame = await client.call('op.run', {
            'op': op, 'params': {'data': 'Time History'}}, raw=True)
        assert isinstance(frame, bytes)
        validate(wire(response))
        validate(wire(response['result'])['views'], 'views')
        seen[op] = response['result']['views']

    await client.call('project.new', {'title': 'Survey'})
    await client.call('project.import', {'path': str(PLATE / 'modal_spectra.nc4')})
    await client.call('project.import', {'path': str(PLATE / 'test_geometry.npz')})
    actions = await client.call('project.actions', {'objects': ['FRF'], 'records': {}})
    validate(actions)
    response, frame = await client.call('op.run', {
        'op': 'project.fit_modes',
        'params': {'frf': 'FRF', 'low_hz': 300, 'high_hz': 1300, 'count': 4}}, raw=True)
    validate(wire(response))
    shape = next(v for v in response['result']['views'] if v['view'] == 'shape3d')
    assert 1 <= len(shape['modes']) <= 4
    assert shape['nodes'].dtype.name == 'float32'
    seen['project.fit_modes'] = shape


def _checked_after(validate):
    """`(collect, check_all)`: the study hands its messages to `collect`, and
    `check_all` checks them against the schema once the session has closed.

    The client shares the event loop the session measures, so a check made as
    a message arrives is counted as the service holding the loop. Building the
    validator for the catalog alone took 45-48 ms on an M-series Mac and about
    twice that on CI's runners, where it failed the 100 ms bar by itself; with
    the checks after the session the loop is held about 6 ms locally."""
    taken = []

    def collect(instance, name=None):
        taken.append((instance, name))

    def check_all():
        assert taken, 'the study handed over nothing to check'
        for instance, name in taken:
            validate(instance, name)

    return collect, check_all


# Beside other workers: what it holds to does not rest on the wall clock.
@pytest.mark.xdist_group('serving')
def test_smoke(validate):
    seen = {}
    collect, check_all = _checked_after(validate)

    async def check(client, socket):
        await _study(client, socket, collect, seen)

    imported = set()
    lag = asyncio.run(_session(check, imported))
    check_all()
    assert seen['project.plot'][0]['view'] == 'spectrum'
    assert seen['project.waterfall'][0]['view'] == 'waterfall'
    # Nothing heavy was first imported while serving: that is what stalls the
    # loop on a cold machine (server.PRELOAD), however fast this one is.
    assert not imported, f'imported while serving: {sorted(imported)}'
    # heavy work ran off the loop: what the loop's thread itself spent between two ticks, which
    # other processes sharing the cores do not add to as they do to the wall clock. Encoding
    # frames here comes to a few milliseconds; a fit run on the loop would be seconds.
    print(f'longest stretch on the event loop {lag["busy"] * 1000:.1f} ms of its thread')
    assert lag['busy'] < 0.25, (f'event loop kept busy for {lag["busy"]:.3f} s; its longest '
                                f'garbage collection took {lag["collecting"]:.3f} s')


@pytest.mark.xdist_group('serving')
def test_a_collection_while_serving_walks_only_what_the_session_made():
    """What the tests before it left in the worker is out of the collector's reach while a
    session runs, so a full collection on the loop's thread is not counted as the service
    holding the loop, and back in reach after."""
    left = [[] for _ in range(1000)]
    during = {}

    async def check(client, socket):
        await socket.recv()
        reach = {id(o) for o in gc.get_objects()}
        during['left'] = sum(id(o) in reach for o in left)

    asyncio.run(_session(check))
    reach = {id(o) for o in gc.get_objects()}
    assert during['left'] == 0
    assert sum(id(o) in reach for o in left) == len(left)


# A timing test: CI runs it alone, after the rest (`-m timing`, without xdist), because any
# worker beside it can starve its event loop on a small runner. Beside the fresh-interpreter
# preload test below the loop was held 136 ms on ubuntu-latest with Python 3.12, against a
# 25-41 ms worst case run alone; the xdist group that kept those two apart still left 175 ms
# on windows-latest with Python 3.13 beside the other workers. Under xdist it is skipped
# (tests/conftest.py), since 105 ms beside a local suite says nothing about the loop.
@pytest.mark.timing
@pytest.mark.xdist_group('serving')
def test_the_event_loop_is_not_held_up_for_long(validate):
    # The bar is on the wall clock, and on a hosted macOS runner (three cores in a virtual
    # machine) the host can take the CPU from the loop's thread for longer than the bar with
    # nothing in the service to cause it (169 ms once, its garbage collection 0 ms). So the
    # session is run up to three times and judged on its best run. Work done on the loop holds
    # it on every run, so a service that blocks the loop still fails; the loop's own thread
    # time has its bar in test_smoke.
    def one_run():
        seen = {}
        collect, check_all = _checked_after(validate)

        async def check(client, socket):
            await _study(client, socket, collect, seen)

        lag = asyncio.run(_session(check))
        check_all()
        return lag

    runs = []
    while len(runs) < 3 and (not runs or runs[-1]['held'] >= 0.1):
        runs.append(one_run())
    lag = min(runs, key=lambda run: run['held'])
    each = ', '.join(f'{run["held"] * 1000:.1f}' for run in runs)
    print(f'longest event-loop stall {lag["held"] * 1000:.1f} ms, best of {len(runs)} ({each} ms)')
    assert lag['held'] < 0.1, (f'event loop held for {lag["held"]:.3f} s on the best of '
                               f'{len(runs)} runs; its longest garbage collection took '
                               f'{lag["collecting"]:.3f} s')


#: Run in a fresh interpreter (argv: HEAVY and the plate folder, as JSON):
#: preload as the entry point does, then import the plate's runs into a
#: project, show every object and run the operations a study reaches
#: through the Service, framing each result as serving does, and print the
#: heavy modules imported for the first time after the preload.
_FIRST_IMPORTS = '''
import asyncio, json, sys
from hertzforge.io import apart
from hertzforge.service import frames, projects, server

apart.STALLED = 120.0    # as conftest.py sets it, which does not reach this interpreter

heavy_packages, plate = (json.loads(arg) for arg in sys.argv[1:])

def heavy():
    return {name for name, module in sys.modules.items()
            if module is not None and name.split('.')[0] in heavy_packages}

RUNS = (('project.plot', {'data': 'Time History'}),
        ('project.waterfall', {'data': 'Time History'}),
        ('project.compute_psds', {'history': 'Time History'}),
        ('project.fit_modes', {'frf': 'FRF', 'low_hz': 300, 'high_hz': 1300, 'count': 4}),
        ('project.mac', {}), ('project.mode_shapes', {}))

async def serve():
    service = server.Service()
    call = service.in_worker
    try:
        state = None
        for name in ('random.nc4', 'modal_spectra.nc4', 'test_geometry.npz'):
            state, _added = await call(projects.import_file, state,
                                       {'path': f'{plate}/{name}'}, None)
        project = state.project
        for name in list(project):
            shown = await call(projects.show, state, {'objects': [name]})
            await call(frames.pack, {'type': 'response', 'id': 1, 'result': shown})
        for op_id, given in RUNS:
            op = service.operations[op_id]
            values = op.resolve(
                given, objects={n: projects.kind_of(o) for n, o in project.items()},
                verbs={n: projects.verbs_of(project, n) for n in project})
            views = await call(op.run, project, values)
            await call(frames.pack, {'type': 'response', 'id': 1, 'result': {'views': views}})
    finally:
        service.close()

server.preload()
before = heavy()
asyncio.run(serve())
print(json.dumps(sorted(heavy() - before)))
'''


@pytest.mark.xdist_group('serving')
def test_the_preload_leaves_nothing_heavy_to_import_while_serving():
    """`server.PRELOAD` covers reading the controller's files, showing what
    they hold and the operations a study reaches. In a fresh interpreter:
    in this one, other tests import modules first and would hide a module
    the list misses."""
    done = subprocess.run(
        [sys.executable, '-c', _FIRST_IMPORTS, json.dumps(HEAVY), json.dumps(str(PLATE))],
        check=False, capture_output=True, text=True, timeout=300)
    assert done.returncode == 0, done.stderr[-2000:]
    imported = json.loads(done.stdout.splitlines()[-1])
    assert not imported, f'imported while serving: {imported}'


def test_errors_name_the_cause(validate):
    async def check(client, socket):
        await socket.recv()                                     # hello
        cases = [
            (('nope', {}), 'unknown_method', 'no method'),
            (('catalog.list', {'x': 1}), 'bad_request', "no 'x'"),
            (('op.run', {'op': 'random.nope'}), 'not_found',
             "No operation named 'random.nope'; catalog.list names the ones that exist."),
            (('op.run', {'op': 'project.waterfall', 'handle': 'h1'}), 'bad_request',
             "no 'handle'"),
            (('op.run', {'op': 'project.waterfall'}), 'refused', 'the project has none'),
        ]
        for (method, params), code, words in cases:
            message = await client.call(method, params)
            validate(message)
            assert message['error']['code'] == code, message
            assert words in message['error']['message']

        await client.call('project.import', {'path': str(PLATE / 'modal_spectra.nc4')})
        message = await client.call('op.run', {'op': 'project.mac'})
        assert message['error']['code'] == 'refused'
        assert 'needs a shape set' in message['error']['message']
        message = await client.call('op.run', {
            'op': 'project.fit_modes', 'params': {'count': 99}})
        assert message['error']['code'] == 'bad_request'
        assert 'the most it takes is 60' in message['error']['message']

        # not a request: the connection is closed with the reason
        await socket.send(frames.encode_text({'type': 'hello'}))
        with pytest.raises(ConnectionClosed):
            await socket.recv()
        assert socket.close_code == 1008
        assert 'integer "id"' in socket.close_reason

    asyncio.run(_session(check))


def test_a_project_belongs_to_its_connection():
    async def check(client, socket):
        await socket.recv()
        opened = await client.call('project.import', {'path': str(PLATE / 'random.nc4')})
        assert 'Time History' in [o['name'] for o in opened['result']['project']['objects']]

    service = Service()

    async def both():
        server = await start(service, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        url = f'ws://127.0.0.1:{port}/'
        try:
            async with connect(url, max_size=None) as first:
                await check(Client(first), first)
            async with connect(url, max_size=None) as second:
                await second.recv()
                message = await Client(second).call('op.run', {
                    'op': 'project.plot', 'params': {'data': 'Time History'}})
                # the second connection has its own project, empty
                assert message['error']['code'] == 'bad_request'
                assert "'Time History', which is not one of the choices" in message['error']['message']
        finally:
            server.close()
            await server.wait_closed()
            service.close()

    asyncio.run(both())


def test_start_changes_nothing_beyond_the_server(monkeypatch):
    # a plain constructor: no imports, no interpreter-wide setting, so a
    # caller (these tests among them) keeps its own
    calls = []
    monkeypatch.setattr('hertzforge.service.server.preload', lambda: calls.append('preload'))
    interval = sys.getswitchinterval()
    service = Service()

    async def listen_and_close():
        listening = await start(service, '127.0.0.1', 0)
        listening.close()
        await listening.wait_closed()

    try:
        asyncio.run(listen_and_close())
        assert calls == [], 'start() ran the preload'
        assert sys.getswitchinterval() == interval, 'start() set the switch interval'
    finally:
        service.close()
        sys.setswitchinterval(interval)


def test_the_entry_point_preloads_and_sets_the_switch_interval(monkeypatch, capsys):
    calls = []
    monkeypatch.setattr('hertzforge.service.server.preload', lambda: calls.append('preload'))
    interval = sys.getswitchinterval()

    async def serve_until_listening():
        serving = asyncio.create_task(entry._serve('127.0.0.1', 0))
        said = ''
        while 'listening on' not in said:
            await asyncio.sleep(0.01)
            said += capsys.readouterr().err
            if serving.done():
                serving.result()                # raises what stopped it
        observed = sys.getswitchinterval()
        serving.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await serving
        return observed

    try:
        observed = asyncio.run(asyncio.wait_for(serve_until_listening(), 60))
    finally:
        sys.setswitchinterval(interval)
    assert calls == ['preload']
    assert observed == SWITCH_INTERVAL


def test_console_entry_point_starts_headless_and_answers():
    process = subprocess.Popen(
        [sys.executable, '-m', 'hertzforge.service', '--port', '0'],
        stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 60
        url = None
        while time.monotonic() < deadline:
            line = process.stderr.readline()
            if not line:
                break
            found = re.search(r'listening on (ws://\S+)', line)
            if found:
                url = found.group(1)
                break
        assert url, 'the service never said where it listens'

        async def ask():
            async with connect(url) as socket:
                hello = json.loads(await socket.recv())
                await socket.send(json.dumps({'type': 'request', 'id': 1,
                                              'method': 'catalog.list',
                                              'params': {}}))
                return hello, json.loads(await socket.recv())

        hello, catalog = asyncio.run(ask())
        assert hello['protocol'] == 'sds/1'
        assert len(catalog['result']['operations']) == len(OPERATIONS)
    finally:
        process.terminate()
        process.wait(timeout=20)


def test_with_watch_stdin_the_end_of_standard_input_ends_the_service():
    """The desktop app stops the service by closing the pipe on its standard
    input, and the pipe closes by itself if the app dies: the service must
    end either way, cleanly, and not outlive the app."""
    process = subprocess.Popen(
        [sys.executable, '-m', 'hertzforge', 'serve', '--port', '0', '--watch-stdin'],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        deadline = time.monotonic() + 60
        said = []
        while time.monotonic() < deadline:
            line = process.stderr.readline()
            if not line:
                break
            said.append(line)
            if 'listening on ws://' in line:
                break
        assert 'listening on ws://' in ''.join(said), said
        time.sleep(0.5)
        assert process.poll() is None, 'the service ended with its input still open'
        process.stdin.close()
        assert process.wait(timeout=30) == 0
        assert 'standard input closed' in process.stderr.read()
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=20)


def test_the_schema_takes_a_photo_renamed_by_index(validate):
    validate({'name': 'Photos', 'to': 'Mount', 'index': 0}, 'projectRenameParams')


def _connection(path=None):
    service = Service()
    connection = Connection(service, None)
    connection.project = (projects.import_file(None, {'path': str(path)})[0] if path
                          else projects.new({'title': 't'}))
    return service, connection


def test_a_preview_of_an_operation_that_does_not_preview_is_refused_and_runs_nothing():
    service, connection = _connection()
    try:
        with pytest.raises(ProtocolError, match='does not preview') as error:
            asyncio.run(connection.project_op(
                {'op': 'project.new_geometry', 'params': {'name': 'H'}, 'preview': True}))
        assert error.value.code == 'bad_request'
        assert 'H' not in connection.project.project and not connection.project.modified
    finally:
        service.close()


def test_a_run_that_journals_marks_the_project_and_a_reading_does_not():
    service, connection = _connection(PLATE / 'random.nc4')
    state = connection.project
    try:
        asyncio.run(connection.project_op({'op': 'project.work_up_random', 'params': {}}))
        assert state.modified
        state.modified = False
        asyncio.run(connection.project_op({'op': 'project.plot', 'params': {'data': 'Time History'}}))
        assert not state.modified
        # a Work Up with nothing to compute that only says what kind of test this is
        state.project.project_type = None
        asyncio.run(connection.project_op({'op': 'project.work_up_random', 'params': {}}))
        assert state.project.project_type == 'Random Vibration' and state.modified
    finally:
        service.close()


def test_a_plain_request_gets_the_shells_pages_beside_the_protocol(tmp_path):
    """`hertzforge` with no command opens the interface from the service's
    own port: a plain GET is a page of the shell's build, a path with no
    suffix is the single-page app's index, a missing file and a path
    outside the folder are 404s, and a WebSocket on the same port still
    speaks the protocol."""
    import urllib.error
    import urllib.request

    (tmp_path / 'index.html').write_text('<html>shell</html>')
    (tmp_path / '_app' / 'immutable').mkdir(parents=True)
    (tmp_path / '_app' / 'immutable' / 'start.js').write_text('export {}')
    (tmp_path.parent / 'secret.txt').write_text('outside')
    service = Service()

    def get(url):
        try:
            with urllib.request.urlopen(url) as reply:
                return reply.status, reply.headers, reply.read()
        except urllib.error.HTTPError as error:
            return error.code, error.headers, error.read()

    async def run():
        server = await start(service, '127.0.0.1', 0, shell=tmp_path)
        port = server.sockets[0].getsockname()[1]
        base = f'http://127.0.0.1:{port}'
        try:
            loop = asyncio.get_running_loop()
            index = await loop.run_in_executor(None, get, f'{base}/?analysis=x&control=none')
            route = await loop.run_in_executor(None, get, f'{base}/report')
            script = await loop.run_in_executor(None, get, f'{base}/_app/immutable/start.js')
            missing = await loop.run_in_executor(None, get, f'{base}/_app/gone.js')
            outside = await loop.run_in_executor(None, get, f'{base}/%2E%2E/secret.txt')
            async with connect(f'ws://127.0.0.1:{port}/', max_size=None) as socket:
                said = frames.decode(await socket.recv())
        finally:
            server.close()
            await server.wait_closed()
        return index, route, script, missing, outside, said

    try:
        index, route, script, missing, outside, said = asyncio.run(run())
    finally:
        service.close()
    assert index[0] == 200 and index[2] == b'<html>shell</html>'
    assert index[1]['Content-Type'] == 'text/html; charset=utf-8'
    assert index[1]['Cache-Control'] == 'no-cache'
    assert route[0] == 200 and route[2] == b'<html>shell</html>'
    assert script[0] == 200 and script[1]['Content-Type'] == 'text/javascript; charset=utf-8'
    assert script[1]['Cache-Control'] == 'max-age=31536000, immutable'
    assert missing[0] == 404
    assert outside[0] == 404 and b'outside' not in outside[2]
    assert said['type'] == 'hello'


def test_without_the_shell_a_plain_request_is_refused_as_before():
    """A service started with no shell folder (the desktop app's, which
    draws its own) answers a plain GET as a WebSocket server does."""
    import urllib.error
    import urllib.request

    service = Service()

    async def run():
        server = await start(service, '127.0.0.1', 0)
        port = server.sockets[0].getsockname()[1]
        try:
            def get():
                try:
                    urllib.request.urlopen(f'http://127.0.0.1:{port}/')
                except urllib.error.HTTPError as error:
                    return error.code
                return 200
            return await asyncio.get_running_loop().run_in_executor(None, get)
        finally:
            server.close()
            await server.wait_closed()

    try:
        assert asyncio.run(run()) == 426
    finally:
        service.close()


def test_a_truncation_is_drawn_dragged_and_applied_through_the_service():
    """What the shell does with the Truncation form open: asks for the span's regions alone,
    runs the span's own drag when it is let go, and runs Apply."""
    service, connection = _connection(PLATE / 'random.nc4')
    state = connection.project
    history = state.project['Time History']
    times = history.abscissa
    # an import is itself a change; from here only the truncation is
    state.modified = False
    try:
        drawn = asyncio.run(connection.project_request(
            'project.truncation', {'name': 'Time History', 'truncation': {'start': 0.5}}))
        cut, span = drawn['regions']
        assert (cut['kind'], cut['x1'], span['kind'], span['x0']) == ('cut', 0.5, 'span', 0.5)
        assert history.truncation is None and not state.modified, 'drawn, not stored'
        with pytest.raises(ProtocolError, match="it has no 'span'"):
            asyncio.run(connection.project_request(
                'project.truncation', {'name': 'Time History', 'span': {}}))
        # the drag the span carries, let go between samples and past the record's end
        drag = span['drag']
        low = float(times[40]) + 0.3 * float(times[1] - times[0])
        answer = asyncio.run(connection.project_op(
            {'op': drag['op'], 'params': {**drag['params'], drag['low']: low, drag['high']: 1e9}}))
        assert (history.truncation.start, history.truncation.stop) \
            == (float(times[40]), float(times[-1]))
        assert state.modified
        held = next(o for o in answer['project']['objects'] if o['name'] == 'Time History')
        assert held['settings']['truncation'] == {'start': float(times[40]),
                                                 'stop': float(times[-1])}
        # Apply, with what the form then holds
        added = asyncio.run(connection.project_op(
            {'op': 'project.set_truncation',
             'params': {'source': 'Time History', 'start': float(times[40]),
                        'stop': float(times[400]), 'keep': True}}))
        assert 'Time History Truncated' in [o['name'] for o in added['project']['objects']]
        assert len(state.project['Time History Truncated'].abscissa) == 361
    finally:
        service.close()


def test_a_filter_previews_on_the_project_itself_and_changes_nothing(monkeypatch):
    """A preview of Filter changes nothing, so it is given the project and not a copy: a
    long history copied for every change typed would take seconds. A preview that asked to
    keep its result would change something, and gets the copy."""
    from hertzforge.service import server as serving

    service, connection = _connection(PLATE / 'random.nc4')
    state = connection.project
    state.modified = False
    copied = []
    copy_of = serving._preview_copy
    monkeypatch.setattr(serving, '_preview_copy',
                        lambda project, *names: copied.append(names) or copy_of(project, *names))
    params = {'source': 'Time History', 'kind': 'low-pass', 'high': 300.0}
    try:
        answer = asyncio.run(connection.project_op(
            {'op': 'project.set_filter', 'params': params, 'preview': True}))
        assert [view['view'] for view in answer['views']] == ['spectrum', 'spectrum',
                                                              'waterfall', 'reading']
        assert copied == [] and 'project' not in answer
        assert state.project['Time History'].filtering is None and not state.modified
        # the same run for real, without the go-ahead: still nothing changed
        asyncio.run(connection.project_op({'op': 'project.set_filter', 'params': params}))
        assert state.project['Time History'].filtering is None and not state.modified
        # what is drawn under a drag
        live = asyncio.run(connection.project_op(
            {'op': 'project.filter_response', 'params': params}))
        assert [view['view'] for view in live['views']] == ['spectrum'] and not state.modified
        asyncio.run(connection.project_op(
            {'op': 'project.set_filter', 'params': {**params, 'keep': True}, 'preview': True}))
        assert copied == [('Time History',)]
        assert 'Time History Filtered' not in state.project and not state.modified
        # Apply
        asyncio.run(connection.project_op(
            {'op': 'project.set_filter', 'params': {**params, 'keep': True}}))
        assert 'Time History Filtered' in state.project and state.modified
        assert state.project['Time History'].filtering.high == 300.0
    finally:
        service.close()
