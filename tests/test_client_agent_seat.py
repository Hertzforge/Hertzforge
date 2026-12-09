"""The client as an agent client of a station with the agent seat on, end to end over the agent
listener's TLS: a person hands the seat off, the agent asks for a run, a person sets Gate 2 and
approves, and the agent runs it, through the library; the same listener through the command
line; a person takes the seat back; a client that is not installed is refused.

The station is `seat_test_service`, an example of the `sds-control` package for tests only (it
is never installed or shipped), which serves a seat setting from a folder of its own. It is
built with `cargo build -p sds-control --examples` (or `cargo test`); without it the tests are
skipped. Every run here is SIMULATED; nothing in this file is evidence about hardware."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from hertzforge.client import ConnectionProblem, ServiceError, SyncClient
from hertzforge.client.__main__ import main

ROOT = Path(__file__).resolve().parent.parent
EXE = '.exe' if sys.platform == 'win32' else ''


def _cargo_target(environ) -> Path | None:
    """The target folder cargo itself would build this checkout into, or None without cargo."""
    try:
        done = subprocess.run(['cargo', 'metadata', '--format-version', '1', '--no-deps'],
                              cwd=ROOT, env=dict(environ), capture_output=True, text=True,
                              check=True, timeout=60)
        return Path(json.loads(done.stdout)['target_directory'])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def _example(environ=os.environ) -> Path | None:
    """The `seat_test_service` example, built in `CARGO_TARGET_DIR`, the target folder cargo
    reports for this checkout, or its `target`."""
    targets = []
    if environ.get('CARGO_TARGET_DIR'):
        targets.append(ROOT / Path(environ['CARGO_TARGET_DIR']).expanduser())
    targets.append(_cargo_target(environ))
    targets.append(ROOT / 'target')
    for target in targets:
        if target is None:
            continue
        for profile in ('debug', 'release'):
            found = target / profile / 'examples' / f'seat_test_service{EXE}'
            if found.is_file():
                return found
    return None


EXAMPLE = _example()
needs_example = pytest.mark.skipif(
    EXAMPLE is None,
    reason='no seat_test_service example (cargo build -p sds-control --examples)')

#: a short auto run on the simulator, with no review hold
SETUP = {
    'title': 'Agent Random',
    'profile': {'breakpoints': [{'freq_hz': 20, 'psd_g2_hz': 0.01},
                                {'freq_hz': 80, 'slope_db_oct': 3},
                                {'freq_hz': 350, 'psd_g2_hz': 0.04},
                                {'freq_hz': 2000, 'slope_db_oct': -3}],
                'alarm_db': [3, 3], 'abort_db': [6, 6]},
    'acquisition': {'fs_hz': 8192, 'n_pts': 512, 'n_avg': 8},
    'schedule': {'mode': 'auto', 'levels': [{'db': -6, 'dwell_s': 1}, {'db': 0}],
                 'full_level_s': 1},
    'control': {'review_after_sysid': False, 'drive_ceiling_vrms': 20,
                'shutdown_ramp_s': 0.75, 'pretest': {'averages': 4}},
    'limits': [], 'feasibility': None}


@pytest.fixture(scope='module')
def station(tmp_path_factory):
    """What `seat_test_service` writes on its first line: its addresses, the station's
    certificate and key, and the installed agent client's name, certificate and key."""
    folder = tmp_path_factory.mktemp('station')
    process = subprocess.Popen([str(EXAMPLE), str(folder)], stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True)
    lines: queue.Queue[str] = queue.Queue()
    threading.Thread(target=lambda: lines.put(process.stdout.readline()), daemon=True).start()
    try:
        first = lines.get(timeout=60)
    except queue.Empty:
        process.kill()
        pytest.fail('seat_test_service did not start')
    if not first:
        pytest.fail(f'seat_test_service exited ({process.wait()})')
    yield json.loads(first)
    process.stdin.close()               # it ends when its standard input closes
    try:
        process.wait(30)
    except subprocess.TimeoutExpired:
        process.kill()


def _agent(station) -> SyncClient:
    return SyncClient(station['agents'], cert=station['agent_cert'], key=station['agent_key'],
                      server_cert=station['station_cert'])


def _tls(station) -> list[str]:
    return ['--url', station['agents'], '--cert', station['agent_cert'], '--key',
            station['agent_key'], '--server-cert', station['station_cert']]


def _hand_off(person: SyncClient, agent: str, level: int = 3) -> dict:
    """Hand the seat to `agent` once the service has its connection."""
    deadline = time.monotonic() + 10
    while True:
        try:
            return person.seat_hand_off(agent, level, 'until_taken_back')
        except ServiceError as refused:
            if refused.reason != 'agent_not_connected' or time.monotonic() > deadline:
                raise
        time.sleep(0.05)


def _held_by(person: SyncClient, name: str) -> dict:
    deadline = time.monotonic() + 10
    while True:
        state = person.session_state()
        if (state.get('controller') or {}).get('name') == name and 'holder_kind' not in state:
            return state
        assert time.monotonic() < deadline, f'the seat did not return to {name}: {state}'
        time.sleep(0.05)


@needs_example
def test_an_agent_runs_an_approved_test_through_the_library(station):
    with SyncClient(station['people']) as person, _agent(station) as agent:
        assert agent.hello.protocol == 'sds/1'
        assert person.session_state()['agent_seat'] == {'enabled': True, 'ceiling': 3}
        # An agent client never claims the seat; a person hands it over.
        with pytest.raises(ServiceError) as refused:
            agent.claim('Agent')
        assert refused.value.reason == 'agent_cannot_claim'
        person.claim('Bench person')
        person.call('station.select', {'kind': 'sim'})
        person.call('random.configure', {'config': SETUP})
        handed = _hand_off(person, station['agent'])
        assert handed['holder_kind'] == 'agent' and handed['level'] == 3, handed
        assert handed['agent_seat'] == {'enabled': True, 'ceiling': 3}
        # Holding it, the agent learns its lease as a person does.
        assert agent.claim()['lease'] and agent.lease

        # It starts nothing without a person's approval.
        with pytest.raises(ServiceError) as refused:
            agent.call('random.start')
        assert refused.value.reason == 'not_approved'
        request = agent.seat_request('random', SETUP, 'a short run on the simulator')
        assert request['agent'] == station['agent'] and request['state'] == 'pending'
        asked = person.seat_why(request['id'], 'why this profile?')
        assert asked['question'] == 'why this profile?'
        assert agent.seat_answer(request['id'], 'the qualification profile')['by']
        with pytest.raises(ServiceError) as refused:
            agent.seat_approve(request['id'])
        assert refused.value.reason == 'person_only'
        assert person.seat_setup_ready()['ready'] is True
        assert person.seat_setup_ready()['changed'] is False
        approved = person.seat_approve(request['id'])
        assert approved['request']['state'] == 'approved', approved

        result = agent.run('random', SETUP, timeout_s=180)
        assert result['end']['outcome'] == 'completed', result['end']
        assert result['state']['source'] == 'SIM'
        assert result['outcome_from'] == 'end.json' and result['outcome']['module'] == 'random'
        outcome = agent.run_outcome('random')
        assert outcome['complete'] is True and outcome['folder'] == result['record']
        assert outcome['end']['outcome'] == result['outcome']

        back = person.seat_take_back('Bench person')
        assert back['role'] == 'controller' and person.client.lease == back['lease']
        _held_by(person, 'Bench person')
        with pytest.raises(ServiceError) as refused:
            agent.call('random.configure', {'config': SETUP})
        assert refused.value.reason == 'not_controller'


@needs_example
def test_the_command_line_over_the_agent_listener(station, capsys, tmp_path):
    (tmp_path / 'setup.json').write_text(json.dumps(SETUP))
    with SyncClient(station['people']) as person:
        person.claim('Bench person')
        person.call('station.select', {'kind': 'sim'})
        person.call('random.configure', {'config': SETUP})

        # A read at any level; a request from a connection that does not hold the seat.
        assert main([*_tls(station), 'call', 'run.outcome', '--params',
                     '{"module": "random"}']) == 0
        assert json.loads(capsys.readouterr().out)['module'] == 'random'
        assert main([*_tls(station), 'call', 'seat.request', '--params',
                     '{"kind": "run", "module": "random"}']) == 1
        assert json.loads(capsys.readouterr().out)['error']['reason'] == 'not_controller'

        # `run --no-claim` waits for the seat; handed it, it configures, and its start is
        # refused without an approval (approvals belong to one hand-off, of one connection).
        codes: list[int] = []
        runner = threading.Thread(target=lambda: codes.append(main(
            [*_tls(station), 'run', 'random', '--setup', str(tmp_path / 'setup.json'),
             '--no-claim', '--seat-wait', '60'])))
        runner.start()
        handed = _hand_off(person, station['agent'])
        assert handed['holder_kind'] == 'agent', handed
        runner.join(120)
        assert codes == [1]
        assert json.loads(capsys.readouterr().out)['error']['reason'] == 'not_approved'
        # Its clean close gave the seat back to the person who handed it off.
        _held_by(person, 'Bench person')


@needs_example
def test_a_client_that_is_not_installed_is_refused(station):
    """The station's own certificate is not an installed client's: the listener refuses it."""
    stranger = SyncClient(station['agents'], cert=station['station_cert'],
                          key=station['station_key'], server_cert=station['station_cert'],
                          open=False)
    try:
        with pytest.raises((ConnectionProblem, OSError)):
            stranger.open()
            stranger.session_state()
    finally:
        stranger.close()
