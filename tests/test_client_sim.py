"""The client against a real control service on the simulator, end to end: a short Random test
through the library and through the command line, from the setup to the outcome summary in the
run folder's `end.json`.

It needs the `sds-control` binary, built with `cargo build -p sds-control`: the one
`HERTZFORGE_SDS_CONTROL` names, else the one in `CARGO_TARGET_DIR` or this checkout's `target`
folder. Without it the tests are skipped. Every run here is SIMULATED; nothing in this file is
evidence about hardware."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

from hertzforge.client import ServiceError, SyncClient
from hertzforge.client.__main__ import main

ROOT = Path(__file__).resolve().parent.parent
EXE = '.exe' if sys.platform == 'win32' else ''


def _binary() -> Path | None:
    named = os.environ.get('HERTZFORGE_SDS_CONTROL')
    if named:
        return Path(named)
    for target in (os.environ.get('CARGO_TARGET_DIR'), ROOT / 'target'):
        if target:
            for profile in ('debug', 'release'):
                found = Path(target) / profile / f'sds-control{EXE}'
                if found.is_file():
                    return found
    return None


BINARY = _binary()
pytestmark = pytest.mark.skipif(BINARY is None or not BINARY.is_file(),
                                reason='no sds-control binary (cargo build -p sds-control)')

#: a short auto run on the simulator: identification, a second at -6 dB, a second at full level
SETUP = {
    'title': 'Client Random',
    'profile': {'breakpoints': [{'freq_hz': 20, 'psd_g2_hz': 0.01},
                                {'freq_hz': 80, 'slope_db_oct': 3},
                                {'freq_hz': 350, 'psd_g2_hz': 0.04},
                                {'freq_hz': 2000, 'slope_db_oct': -3}],
                'alarm_db': [3, 3], 'abort_db': [6, 6]},
    'acquisition': {'fs_hz': 8192, 'n_pts': 512, 'n_avg': 8},
    'schedule': {'mode': 'auto', 'levels': [{'db': -6, 'dwell_s': 1}, {'db': 0}],
                 'full_level_s': 1},
    'control': {'review_after_sysid': True, 'drive_ceiling_vrms': 20, 'shutdown_ramp_s': 0.75,
                'pretest': {'averages': 4}},
    'limits': [], 'feasibility': None}


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(('127.0.0.1', 0))
        return s.getsockname()[1]


@pytest.fixture(scope='module')
def service(tmp_path_factory):
    """(url, data folder) of a control service of its own, stopped as its own parent would."""
    data = tmp_path_factory.mktemp('data')
    port = _free_port()
    process = subprocess.Popen([str(BINARY), '--port', str(port), '--watch-stdin'],
                               env={**os.environ, 'HERTZFORGE_DATA_ROOT': str(data)},
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
    deadline = time.monotonic() + 30
    while True:
        try:
            socket.create_connection(('127.0.0.1', port), 0.5).close()
            break
        except OSError:
            if time.monotonic() > deadline or process.poll() is not None:
                process.kill()
                pytest.fail('the control service did not start listening')
            time.sleep(0.1)
    yield f'ws://127.0.0.1:{port}/', data
    process.stdin.close()               # its parent goes: it stops any run and exits
    try:
        process.wait(30)
    except subprocess.TimeoutExpired:
        process.kill()


def test_a_random_run_through_the_library_from_setup_to_outcome(service):
    url, data = service
    with SyncClient(url, service='control') as client:
        assert client.hello.protocol == 'sds/1'
        with pytest.raises(ServiceError) as refused:
            client.call('random.configure', {'config': SETUP})
        assert (refused.value.code, refused.value.reason) == ('refused', 'not_controller')
        assert 'holder' in refused.value.detail
        claimed = client.claim('Client test')
        assert claimed['role'] == 'controller' and client.lease
        client.call('station.select', {'kind': 'sim'})
        stream = client.events('random.state')
        result = client.run('random', SETUP, proceed=True, timeout_s=180)
        states = []
        while (event := stream.next(0)) is not None:
            states.append(event.data['state'])
    assert 'review' in states, 'the run held for review and was proceeded'
    assert {c['code'] for c in result['checks']} >= {'uncorrected_lines', 'drive_headroom'}
    assert result['end']['outcome'] == 'completed', result['end']
    assert result['state']['source'] == 'SIM'
    folder = Path(result['record'])
    assert folder.parent == data and (folder / 'end.json').is_file()
    summary = result['outcome']
    assert result['outcome_from'] == 'end.json'
    assert (summary['module'], summary['reason'], summary['outcome']) == (
        'random', 'completed', 'completed')
    assert summary == json.loads((folder / 'end.json').read_text())['outcome']
    assert summary['full_level_s'] > 0 and isinstance(summary['all_within'], bool)


def test_a_random_run_through_the_command_line(service, capsys, tmp_path):
    url, _ = service
    setup = {**SETUP, 'title': 'Client Random, CLI',
             'control': {**SETUP['control'], 'review_after_sysid': False}}
    (tmp_path / 'setup.json').write_text(json.dumps(setup))
    assert main(['--url', url, 'call', 'station.select', '--params', '{"kind": "sim"}',
                 '--claim']) == 0
    capsys.readouterr()
    code = main(['--url', url, '--service', 'control', 'run', 'random', '--setup',
                 str(tmp_path / 'setup.json'), '--run-timeout', '180'])
    out = json.loads(capsys.readouterr().out)
    assert code == 0, out
    assert out['module'] == 'random' and out['held'] is False
    assert out['end']['outcome'] == 'completed'
    assert out['outcome']['module'] == 'random' and out['outcome_from'] == 'end.json'
    assert Path(out['record'], 'end.json').is_file()
    code = main(['--url', url, '--text', 'state'])
    assert code == 0 and 'control: nobody' in capsys.readouterr().out
