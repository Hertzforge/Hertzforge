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

from hertzforge.client import Client, SyncClient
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
def test_the_mcp_adapter_runs_an_approved_test_in_process(station):
    mcp = pytest.importorskip('mcp')
    from hertzforge.mcp.server import build

    def text(result) -> dict:
        return json.loads(result.content[0].text)

    async def agent() -> None:
        server, _ = build(Client(service='control', **_tls_args(station)))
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


@needs_example
def test_the_mcp_adapter_over_stdio(station):
    mcp = pytest.importorskip('mcp')

    async def host() -> None:
        command = mcp.StdioServerParameters(
            command=sys.executable,
            args=['-m', 'hertzforge', 'client', *_tls(station), 'mcp', '--only', 'session.*',
                  '--only', 'run.outcome'])
        async with mcp.Client(command) as session:
            names = sorted(t.name for t in (await session.list_tools()).tools)
            assert names == ['events_read', 'run_outcome', 'session_claim', 'session_release',
                             'session_state'], names
            result = await session.call_tool('session_state', {})
            assert not result.is_error
            assert json.loads(result.content[0].text)['agent_seat']['enabled'] is True

    asyncio.run(host())
