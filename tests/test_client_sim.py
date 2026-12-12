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


def _binary(environ=os.environ) -> Path | None:
    """The `sds-control` binary: the one `HERTZFORGE_SDS_CONTROL` names, else a build in
    `CARGO_TARGET_DIR` (a `~` and a path relative to this checkout taken as a shell would),
    else in the target folder cargo reports for this checkout, else in its `target`."""
    named = environ.get('HERTZFORGE_SDS_CONTROL')
    if named:
        return Path(named).expanduser()
    targets = []
    if environ.get('CARGO_TARGET_DIR'):
        targets.append(ROOT / Path(environ['CARGO_TARGET_DIR']).expanduser())
    targets.append(_cargo_target(environ))
    targets.append(ROOT / 'target')
    for target in targets:
        if target is None:
            continue
        for profile in ('debug', 'release'):
            found = target / profile / f'sds-control{EXE}'
            if found.is_file():
                return found
    return None


def _cargo_target(environ) -> Path | None:
    """The target folder cargo itself would build this checkout into, or None without cargo."""
    try:
        done = subprocess.run(['cargo', 'metadata', '--format-version', '1', '--no-deps'],
                              cwd=ROOT, env=dict(environ), capture_output=True, text=True,
                              check=True,
                              timeout=60)
        return Path(json.loads(done.stdout)['target_directory'])
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


BINARY = _binary()
needs_binary = pytest.mark.skipif(BINARY is None or not BINARY.is_file(),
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


@needs_binary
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


@needs_binary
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


@needs_binary
def test_a_run_held_at_review_is_left_live_and_the_orphan_clock_runs(service, capsys,
                                                                       tmp_path):
    """Held at review, `run` exits 5 and its connection's close gives control back: the run
    stays in review with nobody holding control, and the orphan clock counts down from the
    service's timeout, which the command names."""
    url, _ = service
    (tmp_path / 'setup.json').write_text(json.dumps({**SETUP, 'title': 'Client Random, held'}))
    code = main(['--url', url, 'run', 'random', '--setup', str(tmp_path / 'setup.json'),
                 '--run-timeout', '180'])
    out = json.loads(capsys.readouterr().out)
    assert code == 5, out
    assert out['held'] is True and out['end'] is None
    with SyncClient(url) as client:
        session = client.session_state()
        state = client.call('random.state')
        assert state['state'] == 'review' and state['run_id'] == out['run_id']
        assert session['controller'] is None
        assert 0 < session['orphan_s'] <= session['timeout_s']
        assert out['left_running']['orphan_timeout_s'] == session['timeout_s']
        assert f"{session['timeout_s']:g} s" in out['left_running']['message']
        assert 'safe_stop' in out['left_running']['message']
        # end it here, so the service is free for the next test
        client.claim('Client test')
        client.call('random.stop')


def test_the_binary_is_found_in_cargo_target_dir_written_as_a_shell_would(tmp_path,
                                                                             monkeypatch):
    built = tmp_path / 'builds' / 'target' / 'debug' / f'sds-control{EXE}'
    built.parent.mkdir(parents=True)
    built.write_text('')
    monkeypatch.setenv('HOME', str(tmp_path))
    monkeypatch.setenv('USERPROFILE', str(tmp_path))
    for written in (str(tmp_path / 'builds' / 'target'), '~/builds/target'):
        assert _binary({'CARGO_TARGET_DIR': written, 'PATH': os.environ.get('PATH', '')}
                       ) == built
