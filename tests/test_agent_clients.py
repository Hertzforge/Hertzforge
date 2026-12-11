"""Agent clients of a station with the agent seat on, end to end over the agent listener's TLS:
the reference client's whole approved test, ``hertzforge client run --request``, and the MCP
adapter, each with a scripted person on the people's listener who hands the seat over and
approves (or declines).

The station is `seat_test_service`, as in `test_client_agent_seat.py` (for tests only, never
installed or shipped); without it these tests are skipped. Every run here is SIMULATED; nothing
in this file is evidence about hardware."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import sys
import threading
import time
from pathlib import Path
from typing import Self

import pytest
from test_client_agent_seat import SETUP, _hand_off, _held_by, _tls, needs_example
from test_client_agent_seat import station as station  # noqa: PLC0414 - the fixture, by name

from hertzforge.client import Client, ServiceError, SyncClient
from hertzforge.client.__main__ import main

ROOT = Path(__file__).resolve().parent.parent

#: the setup with the review hold after identification, where the reference client decides
HELD_SETUP = {**SETUP, 'title': 'Reference client Random',
              'control': {**SETUP['control'], 'review_after_sysid': True}}


def _reference_client():
    path = ROOT / 'tools' / 'reference_client' / 'reference_client.py'
    spec = importlib.util.spec_from_file_location('reference_client', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Person:
    """A scripted person on the people's listener: holds the seat on the simulator, hands it to
    the agent once it is connected, and answers its request (approve or decline)."""

    def __init__(self, station, approve: bool = True) -> None:
        self.station = station
        self.approve = approve
        self.client = SyncClient(station['people'])
        self.client.claim('Bench person')
        self.client.call('station.select', {'kind': 'sim'})
        self.answered: list[dict] = []
        self.thread = threading.Thread(target=self._work, daemon=True)
        self.error: BaseException | None = None

    def _work(self) -> None:
        try:
            requests = self.client.events('seat.request')
            handed = _hand_off(self.client, self.station['agent'])
            assert handed['holder_kind'] == 'agent', handed
            event = requests.next(120)
            assert event is not None, 'no request came'
            rid = event.data['request']['id']
            if self.approve:
                self.client.seat_setup_ready()
                self.answered.append(self.client.seat_approve(rid))
            else:
                self.answered.append(self.client.seat_decline(rid, 'not today'))
        except BaseException as error:  # noqa: BLE001 - surfaced by join
            self.error = error

    def __enter__(self) -> Self:
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.thread.join(150)
        try:
            if self.client.session_state().get('holder_kind') == 'agent':
                self.client.seat_take_back('Bench person')
            _held_by(self.client, 'Bench person')
            self.client.release()
        finally:
            self.client.close()
        if self.error is not None and exc[0] is None:
            raise self.error


def _tls_args(station) -> dict:
    return {'url': station['agents'], 'cert': station['agent_cert'],
            'key': station['agent_key'], 'server_cert': station['station_cert']}


# -- the reference client -------------------------------------------------------------------

@needs_example
def test_the_reference_client_completes_an_approved_run(station, tmp_path, capsys):
    reference = _reference_client()
    (tmp_path / 'setup.json').write_text(json.dumps(HELD_SETUP))
    with Person(station) as person:
        code = reference.main(['--setup', str(tmp_path / 'setup.json'), '--coherence', '0.5',
                               *_tls(station), '--seat-wait', '60', '--approval-wait', '120',
                               '--run-timeout', '240'])
    found = json.loads(capsys.readouterr().out)
    assert code == 0, found
    assert person.answered and person.answered[0]['request']['state'] == 'approved'
    assert found['request'] == person.answered[0]['id']
    assert found['proceeded'] is True
    assert 0.5 <= found['coherence']['mean'] <= 1 and found['coherence']['lines'] > 10, found
    assert found['end']['outcome'] == 'completed', found
    assert found['outcome']['module'] == 'random' and found['outcome_from'] == 'end.json'
    assert Path(found['record'], 'end.json').is_file()


@needs_example
def test_the_reference_client_stops_at_the_hold_under_its_threshold(station, tmp_path, capsys):
    """Falsifies the threshold: one the coherence does not reach (a mean of 1, which the
    simulator's identification comes near but under) stops the run at the hold, so it never
    reaches test level."""
    reference = _reference_client()
    (tmp_path / 'setup.json').write_text(json.dumps(HELD_SETUP))
    with Person(station):
        code = reference.main(['--setup', str(tmp_path / 'setup.json'), '--coherence', '1',
                               *_tls(station), '--seat-wait', '60', '--approval-wait', '120',
                               '--run-timeout', '240'])
    found = json.loads(capsys.readouterr().out)
    assert code == reference.LOW_COHERENCE, found
    assert found['proceeded'] is False and found['coherence']['mean'] < 1
    assert found['end']['outcome'] == 'operator_stop', found
    assert found['end']['level_db'] != 0, found


@needs_example
def test_the_reference_client_runs_nothing_when_declined(station, tmp_path, capsys):
    reference = _reference_client()
    (tmp_path / 'setup.json').write_text(json.dumps(HELD_SETUP))
    with SyncClient(station['people']) as watcher:
        before = watcher.call('random.state').get('run_id')
        with Person(station, approve=False):
            code = reference.main(['--setup', str(tmp_path / 'setup.json'), *_tls(station),
                                   '--seat-wait', '60', '--approval-wait', '120'])
        found = json.loads(capsys.readouterr().out)
        assert code == reference.NOT_APPROVED, found
        assert found['error']['reason'] == 'declined', found
        assert watcher.call('random.state').get('run_id') == before


# -- hertzforge client run --request ----------------------------------------------------------

@needs_example
def test_the_command_line_runs_a_whole_approved_test(station, tmp_path, capsys):
    (tmp_path / 'setup.json').write_text(json.dumps(SETUP))
    with Person(station) as person:
        code = main([*_tls(station), 'run', 'random', '--setup', str(tmp_path / 'setup.json'),
                     '--request', '--note', 'a short run', '--seat-wait', '60',
                     '--approval-wait', '120', '--run-timeout', '240'])
    found = json.loads(capsys.readouterr().out)
    assert code == 0, found
    assert found['request']['id'] == person.answered[0]['id']
    assert found['request']['state'] == 'approved' and found['request']['note'] == 'a short run'
    assert found['end']['outcome'] == 'completed', found
    assert found['outcome']['module'] == 'random'


@needs_example
def test_the_command_line_exits_7_when_declined(station, tmp_path, capsys):
    (tmp_path / 'setup.json').write_text(json.dumps(SETUP))
    with Person(station, approve=False):
        code = main([*_tls(station), 'run', 'random', '--setup', str(tmp_path / 'setup.json'),
                     '--request', '--seat-wait', '60', '--approval-wait', '120'])
    found = json.loads(capsys.readouterr().out)
    assert code == 7, found
    assert found['error']['reason'] == 'declined' and 'not today' in found['error']['message']


# -- the MCP adapter ----------------------------------------------------------------------------

def _interface() -> dict:
    return json.loads((ROOT / 'schema' / 'interface.json').read_text(encoding='utf-8'))


@needs_example
def test_the_mcp_adapter_runs_an_approved_test_in_process(station, tmp_path):
    mcp = pytest.importorskip('mcp')
    from hertzforge.mcp.server import Transcript, build

    leases: list[str] = []

    def text(result) -> dict:
        return json.loads(result.content[0].text)

    async def agent() -> None:
        server, adapter = build(Client(service='control', **_tls_args(station)),
                                log=Transcript(tmp_path / 'transcript.jsonl'))
        async with mcp.Client(server) as session:
            tools = (await session.list_tools()).tools
            names = {t.name for t in tools}
            methods = [m['name'] for m in _interface()['control']['methods']]
            assert names == {m.replace('.', '_') for m in methods} | {'events_read'}
            assert len(tools) == len(methods) + 1

            state = text(await session.call_tool('session_state', {}))
            assert state['agent_seat'] == {'enabled': True, 'ceiling': 3}, state
            # a refusal is the service's error, marked as an error
            refused = await session.call_tool('random_start', {})
            assert refused.is_error and text(refused)['reason'] in ('not_controller',
                                                                   'not_approved')
            # the seat, handed over by the person
            deadline = time.monotonic() + 60
            while text(await session.call_tool('session_state', {})).get('role') != 'controller':
                assert time.monotonic() < deadline, 'the seat was not handed over'
                await asyncio.sleep(0.1)
            # handed the seat, the adapter learned its lease with no call of the agent's
            deadline = time.monotonic() + 10
            while adapter.client.lease is None:
                assert time.monotonic() < deadline, 'no lease learned'
                await asyncio.sleep(0.05)
            leases.append(adapter.client.lease)
            claimed = text(await session.call_tool('session_claim', {}))
            leases.append(claimed['lease'])
            asked = await session.call_tool('seat_request', {'kind': 'run', 'module': 'random',
                                                             'config': SETUP})
            assert not asked.is_error, text(asked)
            rid = text(asked)['id']
            seen = text(await session.call_tool('events_read', {'topics': ['seat.approved'],
                                                                'wait_s': 60}))
            assert [e['data']['id'] for e in seen['events']] == [rid], seen
            configured = await session.call_tool('random_configure', {'config': SETUP})
            assert not configured.is_error, text(configured)
            started = await session.call_tool('random_start', {})
            assert not started.is_error, text(started)
            since = seen['next']
            deadline = time.monotonic() + 240
            while True:
                found = text(await session.call_tool('events_read', {
                    'since': since, 'topics': ['random.state'], 'wait_s': 10}))
                since = found['next']
                ended = [e for e in found['events'] if e['data'].get('state') == 'finished']
                if ended:
                    break
                assert time.monotonic() < deadline, 'the run did not end'
            assert ended[0]['data']['end']['outcome'] == 'completed', ended[0]
            outcome = text(await session.call_tool('run_outcome', {'module': 'random'}))
            assert outcome['folder'] == ended[0]['data']['record']['folder']

    with Person(station) as person:
        asyncio.run(agent())
    assert person.answered[0]['request']['state'] == 'approved'
    # the transcript has the calls and the events, never a lease
    written = (tmp_path / 'transcript.jsonl').read_text(encoding='utf-8')
    assert '"session.claim"' in written and '"seat.approved"' in written
    assert leases and all(lease and lease not in written for lease in leases)
    assert '"lease": "[redacted]"' in written
    assert '"topic": "random.live"' not in written and '"live_events"' in written


@needs_example
def test_the_mcp_adapter_resumes_the_seat_at_once_after_a_drop(station):
    """Handed the seat, the adapter learns its lease; when its connection drops with no
    goodbye it opens it again and resumes the seat, with no tool call to prompt it."""
    pytest.importorskip('mcp')
    from hertzforge.mcp.server import Adapter

    with SyncClient(station['people']) as person:
        person.claim('Bench person')

        async def agent() -> None:
            adapter = Adapter(Client(service='control', **_tls_args(station)), [])
            await adapter.connect()
            adapter.start()
            try:
                handed = await asyncio.to_thread(_hand_off, person, station['agent'])
                assert handed['holder_kind'] == 'agent', handed
                deadline = time.monotonic() + 10
                while adapter.client.lease is None:
                    assert time.monotonic() < deadline, 'no lease learned'
                    await asyncio.sleep(0.05)
                lease = adapter.client.lease
                first = adapter.client._socket
                first.transport.abort()                 # a drop, with no goodbye
                deadline = time.monotonic() + 10
                while True:
                    seen = await asyncio.to_thread(person.session_state)
                    holder = seen.get('controller') or {}
                    if (adapter.client._socket not in (None, first) and adapter.client.connected
                            and seen.get('holder_kind') == 'agent' and holder.get('present')):
                        break
                    assert time.monotonic() < deadline, f'the seat was not resumed: {seen}'
                    await asyncio.sleep(0.1)
                assert adapter.client.lease == lease
                assert (await adapter.client.session_state())['role'] == 'controller'
            finally:
                await adapter.close()

        asyncio.run(agent())
        _held_by(person, 'Bench person')
        person.release()


@needs_example
def test_the_mcp_adapters_claim_never_takes_a_seat_taken_back(station, tmp_path):
    """The adapter learns its lease with `session.claim` once handed the seat. Taken back
    between the hand-off and that claim, the claim is refused (`agent_cannot_claim`): the
    person keeps the seat, the adapter carries on as an observer, and the transcript says so."""
    pytest.importorskip('mcp')
    from hertzforge.mcp.server import Adapter, Transcript

    path = tmp_path / 'transcript.jsonl'
    with SyncClient(station['people']) as person:
        person.claim('Bench person')

        async def agent() -> None:
            log = Transcript(path)
            adapter = Adapter(Client(service='control', **_tls_args(station)), [], log)
            claim = adapter.client.claim
            refused: list[ServiceError] = []

            async def taken_back_first(*args, **kwargs):
                await asyncio.to_thread(person.seat_take_back, 'Bench person')
                try:
                    return await claim(*args, **kwargs)
                except ServiceError as error:
                    refused.append(error)
                    raise

            adapter.client.claim = taken_back_first
            await adapter.connect()
            adapter.start()
            try:
                handed = await asyncio.to_thread(_hand_off, person, station['agent'])
                assert handed['holder_kind'] == 'agent', handed
                deadline = time.monotonic() + 10
                while not refused or adapter.role == 'controller':
                    assert time.monotonic() < deadline, (refused, adapter.role)
                    await asyncio.sleep(0.05)
                assert refused[0].reason == 'agent_cannot_claim', refused
                assert adapter.client.lease is None
                assert adapter.client.connected
                assert (await adapter.client.session_state())['role'] == 'observer'
                seen = await asyncio.to_thread(_held_by, person, 'Bench person')
                assert 'holder_kind' not in seen, seen
            finally:
                await adapter.close()
                log.close()

        asyncio.run(agent())
        person.release()
    said = path.read_text()
    assert 'the lease could not be learned' in said and 'agent_cannot_claim' in said, said
    assert 'held; lease learned' not in said


@needs_example
def test_the_command_line_exits_7_when_the_approval_is_void_before_the_start(
        station, tmp_path, capsys, monkeypatch):
    """A person takes the seat back between the approval and the start: the run is never
    started, and the command says the request no longer stood (exit 7), not a service
    error."""
    import hertzforge.client.__main__ as cli

    (tmp_path / 'setup.json').write_text(json.dumps(SETUP))
    real = cli.request_approval
    with Person(station) as person:
        async def then_take_back(*args, **kwargs):
            approved = await real(*args, **kwargs)
            await asyncio.to_thread(person.client.seat_take_back, 'Bench person')
            return approved

        monkeypatch.setattr(cli, 'request_approval', then_take_back)
        before = person.client.call('random.state').get('run_id')
        code = main([*_tls(station), 'run', 'random', '--setup', str(tmp_path / 'setup.json'),
                     '--request', '--seat-wait', '60', '--approval-wait', '120'])
        assert person.client.call('random.state').get('run_id') == before
    found = json.loads(capsys.readouterr().out)
    assert code == 7, found
    assert found['error']['code'] == 'not_approved' and found['error']['reason'] == 'void'


@needs_example
def test_the_reference_client_stops_the_run_when_no_coherence_comes(station, tmp_path, capsys,
                                                                   monkeypatch):
    reference = _reference_client()

    async def none_comes(client, wait_s=0):
        raise TimeoutError('no coherence came within 0 s at the review hold')

    monkeypatch.setattr(reference, 'coherence_at_hold', none_comes)
    (tmp_path / 'setup.json').write_text(json.dumps(HELD_SETUP))
    with Person(station):
        code = reference.main(['--setup', str(tmp_path / 'setup.json'), *_tls(station),
                               '--seat-wait', '60', '--approval-wait', '120',
                               '--run-timeout', '240'])
    found = json.loads(capsys.readouterr().out)
    assert code == reference.TIMED_OUT, found
    assert found['proceeded'] is False and found['coherence'] is None
    assert 'no coherence' in found['coherence_error']
    assert found['end']['outcome'] == 'operator_stop', found


@needs_example
def test_the_reference_client_stops_a_run_past_the_hold_it_did_not_decide(
        station, tmp_path, capsys, monkeypatch):
    """Were the run to go on past the hold without this client's decision, the client stops
    it once it reaches test level."""
    reference = _reference_client()
    real = reference.run_approved

    async def proceeds_unasked(*args, **kwargs):
        return await real(*args, **{**kwargs, 'proceed': True})

    monkeypatch.setattr(reference, 'run_approved', proceeds_unasked)
    (tmp_path / 'setup.json').write_text(json.dumps(HELD_SETUP))
    with Person(station):
        code = reference.main(['--setup', str(tmp_path / 'setup.json'), *_tls(station),
                               '--seat-wait', '60', '--approval-wait', '120',
                               '--run-timeout', '240'])
    found = json.loads(capsys.readouterr().out)
    assert code == reference.NOT_COMPLETED, found
    assert 'before it was decided' in found['stopped']
    assert found['end']['outcome'] == 'operator_stop', found


@needs_example
def test_the_mcp_adapter_over_stdio(station):
    mcp = pytest.importorskip('mcp')
    from mcp.client.stdio import stdio_client

    async def host() -> None:
        command = mcp.StdioServerParameters(
            command=sys.executable,
            args=['-m', 'hertzforge', 'client', *_tls(station), 'mcp', '--only', 'session.*',
                  '--only', 'run.outcome'])
        # the SDK's default error log is the sys.stderr of its first import, which may have
        # been another test's capture with no file descriptor: give today's
        async with mcp.Client(stdio_client(command, errlog=sys.stderr)) as session:
            names = sorted(t.name for t in (await session.list_tools()).tools)
            assert names == ['events_read', 'run_outcome', 'session_claim', 'session_release',
                             'session_state'], names
            result = await session.call_tool('session_state', {})
            assert not result.is_error
            assert json.loads(result.content[0].text)['agent_seat']['enabled'] is True

    asyncio.run(host())


# -- the reference client's refusals, with no station --------------------------------------------

@pytest.mark.parametrize(('setup', 'said'), [
    ({**HELD_SETUP, 'control': {**HELD_SETUP['control'], 'review_after_sysid': False}},
     'review hold off'),
    ({'profile': {'segments': []}, 'test': {}, 'limits': []}, 'not a Random setup'),
    ({**HELD_SETUP, 'pulse': {}}, 'not a Random setup'),
    ([HELD_SETUP], 'not a JSON object'),
])
def test_the_reference_client_refuses_a_setup_it_must_not_run(setup, said, tmp_path, capsys):
    reference = _reference_client()
    (tmp_path / 'setup.json').write_text(json.dumps(setup))
    with pytest.raises(SystemExit) as refused:
        reference.main(['--setup', str(tmp_path / 'setup.json'), '--url',
                        'wss://127.0.0.1:1/', '--cert', 'c.pem', '--key', 'k.pem'])
    assert refused.value.code == 2
    assert said in capsys.readouterr().err


def test_the_reference_client_accepts_a_held_random_setup():
    reference = _reference_client()
    reference.check_setup(HELD_SETUP)
    reference.check_setup({k: v for k, v in HELD_SETUP.items() if k != 'control'})  # default on


@pytest.mark.parametrize('argv', [
    [],
    ['--url', 'ws://127.0.0.1:8792/', '--cert', 'c.pem', '--key', 'k.pem'],
    ['--url', 'wss://127.0.0.1:8794/', '--cert', 'c.pem'],
])
def test_the_reference_client_connects_only_to_the_agent_listener(argv, tmp_path, capsys,
                                                                  monkeypatch):
    for name in ('HERTZFORGE_URL', 'HERTZFORGE_CLIENT_CERT', 'HERTZFORGE_CLIENT_KEY'):
        monkeypatch.delenv(name, raising=False)
    reference = _reference_client()
    (tmp_path / 'setup.json').write_text(json.dumps(HELD_SETUP))
    with pytest.raises(SystemExit) as refused:
        reference.main(['--setup', str(tmp_path / 'setup.json'), *argv])
    assert refused.value.code == 2
    said = capsys.readouterr().err
    assert 'wss://' in said or 'certificate' in said, said
