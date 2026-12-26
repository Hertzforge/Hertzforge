"""Confirmation runs end to end: a real control service on the simulator and a real analysis
service, both running, and a sequence whose confirm steps run the analysis service's recipes on
the run folder the series just made. The control service asks the analysis service on its
people's listener (`sds-control --analysis`).

- A low-level run, then the low-level probe, in-axis and polarity, the truth gauge and the
  amplifier projection pass; TEDS, with no TEDS data in the run folder, is undetermined with the
  reason, and stops the series before its full-level run.
- With the gauge's direction in the table flipped against what it reads, in-axis and polarity
  fails and stops the series. Both stops are in the series' log and the run folder's log.

It needs the `sds-control` binary (`cargo build -p sds-control`), found as
`test_client_sim.py` finds it; without it the tests are skipped. Every run here is SIMULATED;
nothing in this file is evidence about hardware."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest
from test_client_sim import BINARY, _free_port

from hertzforge import Project
from hertzforge.client import SyncClient
from hertzforge.io import run_convert
from hertzforge.report import runs as rr

needs_binary = pytest.mark.skipif(BINARY is None or not BINARY.is_file(),
                                  reason='no sds-control binary (cargo build -p sds-control)')

#: a low-level Random run: identification, three seconds at -12 dB, a second at full level
LOW = {
    'title': 'Low-level run',
    'profile': {'breakpoints': [{'freq_hz': 20, 'psd_g2_hz': 0.01},
                                {'freq_hz': 80, 'slope_db_oct': 3},
                                {'freq_hz': 350, 'psd_g2_hz': 0.04},
                                {'freq_hz': 2000, 'slope_db_oct': -3}],
                'alarm_db': [3, 3], 'abort_db': [6, 6]},
    'acquisition': {'fs_hz': 8192, 'n_pts': 512, 'n_avg': 8},
    'schedule': {'mode': 'auto', 'levels': [{'db': -12, 'dwell_s': 3}, {'db': 0}],
                 'full_level_s': 1},
    'control': {'review_after_sysid': False, 'drive_ceiling_vrms': 20,
                'shutdown_ramp_s': 0.75, 'pretest': {'averages': 4}},
    'limits': [], 'feasibility': None}
GAUGE = 3


def _wait_port(port: int, process: subprocess.Popen, what: str, seconds: float = 90) -> None:
    deadline = time.monotonic() + seconds
    while True:
        try:
            socket.create_connection(('127.0.0.1', port), 0.5).close()
            return
        except OSError:
            if time.monotonic() > deadline or process.poll() is not None:
                process.kill()
                pytest.fail(f'the {what} service did not start listening')
            time.sleep(0.2)


@pytest.fixture(scope='module')
def services(tmp_path_factory):
    """(control url, data folder): both services on one data folder, the control service
    asking the analysis service for its confirmation runs."""
    data = tmp_path_factory.mktemp('data')
    env = {**os.environ, 'HERTZFORGE_DATA_ROOT': str(data)}
    analysis_port, control_port = _free_port(), _free_port()
    analysis = subprocess.Popen(
        [sys.executable, '-m', 'hertzforge.service', '--port', str(analysis_port),
         '--watch-stdin'], env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL)
    _wait_port(analysis_port, analysis, 'analysis')
    control = subprocess.Popen(
        [str(BINARY), '--port', str(control_port), '--watch-stdin',
         '--analysis', f'ws://127.0.0.1:{analysis_port}/'],
        env=env, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    _wait_port(control_port, control, 'control')
    yield f'ws://127.0.0.1:{control_port}/', data
    for process in (control, analysis):
        process.stdin.close()
    for process in (control, analysis):
        try:
            process.wait(30)
        except subprocess.TimeoutExpired:
            process.kill()


def _table(client: SyncClient, gauge_direction: str) -> None:
    """The simulator's table with the control in Z+ and a level-check gauge beside it,
    whose direction the table gives as `gauge_direction` (the simulator reads it as the
    control reads, so Z- is a gauge mounted the other way from what the table says)."""
    table = client.call('channels.get')
    rows = [dict(r) for r in table['channels'] if r['index'] != GAUGE]
    control = next(r for r in rows if r['role'] == 'control')
    control['direction'] = 'Z+'
    gauge = {**control, 'index': GAUGE, 'description': 'Level check', 'role': 'monitor',
             'direction': gauge_direction}
    rows.insert(rows.index(control) + 1, gauge)
    client.call('channels.set', {'channels': rows, 'revision': table['revision']})


def _sequence(name: str, confirms: list[dict]) -> dict:
    return {'format': 'hertzforge-sequence/1', 'name': name,
            'steps': [{'step': 'run', 'module': 'random', 'setup': LOW}, *confirms,
                      {'step': 'run', 'module': 'random', 'setup': LOW}]}


def _confirm(recipe_id: str, **parameters) -> dict:
    step = {'step': 'confirm', 'name': recipe_id, 'version': 1}
    if parameters:
        step['parameters'] = parameters
    return step


def _series(url: str, sequence: dict, gauge_direction: str) -> tuple[dict, list[dict]]:
    """Run `sequence` as a person holding the seat; its end status and its log's lines."""
    with SyncClient(url, service='control') as client:
        client.claim('Confirm test')
        client.call('station.select', {'kind': 'sim'})
        _table(client, gauge_direction)
        loaded = client.call('sequence.load', {'sequence': sequence})
        assert loaded['valid'], loaded
        client.call('sequence.start')
        deadline = time.monotonic() + 240
        while True:
            status = client.call('sequence.status')
            if status['state'] in ('completed', 'stopped'):
                break
            assert time.monotonic() < deadline, status
            time.sleep(0.25)
        client.call('session.release')
    log = [json.loads(line) for line in Path(status['log']).read_text().splitlines()]
    return status, log


def _verdicts(lines: list[dict]) -> dict[str, dict]:
    return {e['data']['confirmation']: e['data'] for e in lines
            if isinstance(e.get('data'), dict) and 'confirmation' in e['data']}


def _folders(data: Path) -> list[Path]:
    return sorted(p for p in data.iterdir() if (p / 'run.json').is_file())


@needs_binary
def test_confirmations_pass_and_an_undetermined_teds_stops_the_series(services):
    url, data = services
    before = set(_folders(data))
    sequence = _sequence('confirm on the simulator', [
        _confirm('setup.low_level_probe'), _confirm('setup.in_axis_polarity'),
        _confirm('setup.truth_gauge', gauge=GAUGE), _confirm('setup.amplifier_projection'),
        _confirm('setup.teds')])
    status, log = _series(url, sequence, 'Z+')
    assert status['state'] == 'stopped', status
    states = [s['state'] for s in status['steps']]
    assert states == ['done', 'done', 'done', 'done', 'done', 'failed', 'pending'], status
    assert 'undetermined' in status['stop_reason'] and 'no TEDS data' in status['stop_reason']
    verdicts = _verdicts(log)
    for recipe_id in ('setup.low_level_probe', 'setup.in_axis_polarity', 'setup.truth_gauge',
                      'setup.amplifier_projection'):
        one = verdicts[recipe_id]
        assert one['passed'] is True and one['verdict']['verdict'] == 'pass', one
        assert one['verdict']['seal'] and one['verdict']['data']['source'] == 'SIM'
    # every input responds coherently with the simulator's drive (the seal of each verdict
    # was verified by the analysis service, or the step would have failed)
    probe = verdicts['setup.low_level_probe']['verdict']
    coherent = [c for c in probe['checks'] if c['criterion'] == 'coherent_response']
    assert coherent and all(c['result'] == 'pass' for c in coherent)
    assert probe['facts'][0]['coherence_against'] == 'drive'
    teds = verdicts['setup.teds']
    assert teds['passed'] is False and teds['verdict']['verdict'] == 'not_judged'
    new = [p for p in _folders(data) if p not in before]
    assert len(new) == 1, 'the full-level run after the stop never started'
    assert verdicts['setup.truth_gauge']['verdict']['data']['run_folder'] == str(new[0])
    folder_log = [json.loads(line) for line in (new[0] / 'log.jsonl').read_text().splitlines()]
    in_folder = [e['data']['confirmation'] for e in folder_log
                 if e.get('data', {}).get('action') == 'confirmation']
    assert in_folder == ['setup.low_level_probe', 'setup.in_axis_polarity', 'setup.truth_gauge',
                         'setup.amplifier_projection', 'setup.teds']
    # the analysis side reads the verdicts with the run record, and no report counts one as an
    # operator's action (rule 15)
    facts = rr.facts(Project.open(run_convert.convert(str(new[0])).path)['Run Record'])
    judged = [e for e in facts.events if e.data.get('action') == 'confirmation']
    assert [e.data['confirmation'] for e in judged] == in_folder
    assert judged[-1].data['verdict']['verdict'] == 'not_judged'
    assert not [e for e in facts.operator_actions if e.data.get('action') == 'confirmation']


@needs_binary
def test_a_flipped_gauge_fails_in_axis_and_polarity_and_stops_the_series(services):
    url, data = services
    before = set(_folders(data))
    sequence = _sequence('flipped gauge', [_confirm('setup.low_level_probe'),
                                           _confirm('setup.in_axis_polarity')])
    status, log = _series(url, sequence, 'Z-')
    assert status['state'] == 'stopped', status
    assert [s['state'] for s in status['steps']] == ['done', 'done', 'failed', 'pending']
    assert 'setup.in_axis_polarity failed' in status['stop_reason']
    assert 'polarity on Level check' in status['stop_reason']          # the gauge by its name
    one = _verdicts(log)['setup.in_axis_polarity']
    bad = [c for c in one['verdict']['checks'] if c['result'] == 'fail']
    assert [(c['criterion'], c['channel']) for c in bad] == [('polarity', GAUGE)]
    assert bad[0]['context']['expected_sign'] == '-' and bad[0]['context']['measured_sign'] == '+'
    assert len([p for p in _folders(data) if p not in before]) == 1
