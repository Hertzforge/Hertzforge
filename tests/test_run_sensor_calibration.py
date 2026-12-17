"""A sensor calibration's run folder (`run.json` `test` `calibrate_sensor`,
docs/run-folder.md, "What a Sensor Calibration Run Saves") opens in the
analysis side: the converter makes its channel table and its run record, and
every point's line and per-block tones, the swap points and the record the run
cites are kept in the run record. No analysis class holds a sensitivity, so
the points stay as named arrays; the record they made is read by
`core.sensor_record`. The folder here is built in the control service's form,
member for member as a simulated comparison wrote one."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import numpy as np

from hertzforge.core import sensor_record as sr
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.run_record import RunRecord
from hertzforge.io import run_convert
from hertzforge.project import Project
from hertzforge.report import calibration as rc

ROOT = Path(__file__).resolve().parents[1]
GOLDEN_RECORD = ROOT / 'schema' / 'golden' / 'sensor_calibration_record.json'
BLOCKS = 4


def _row(index: int, device: str, channel: str, role: str) -> dict:
    return {'index': index, 'enabled': True, 'description': f'calibration {device}/{channel}',
            'role': role, 'physical': {'device': device, 'channel': channel},
            'interface': 'single_ended', 'iepe_bias_v': None, 'units': 'V',
            'sensitivity_mv_per_eu': 1000, 'range_max': 10, 'polarity': 'positive',
            'control_group': None,
            'abort': {'accel_g': None, 'velocity_ips': None, 'displacement_mil': None}}


def _line(role: str, hz: float, ratio: float) -> dict:
    return {'point': {'role': role, 'hz': hz, 'level_g': 1.0, 'connection': 'direct',
                      'mount': 0},
            'reference_input': {'device_id': 'SimStackIn', 'channel': 'ai0',
                                'direction': 'input'},
            'test_input': {'device_id': 'SimStackIn', 'channel': 'ai1', 'direction': 'input'},
            'peak_v': 0.01, 'drive_v': 0.999, 'coherence': 0.9999999,
            'ratio': {'magnitude': ratio, 'phase_deg': 0.18}}


def _write(folder: Path, cited: Path) -> np.ndarray:
    """A finished simulated comparison's folder, citing the record at
    `cited`; the tones written, record by record."""
    (folder / 'results').mkdir(parents=True)
    points = [_line('reference', 159.2, 9.9259), _line('response', 80.0, 9.9301)]
    tones = np.array([[[0.01 + 0.0j, 0.0993 + 0.0003j]] * BLOCKS,
                      [[0.01 - 0.0001j, 0.0993 - 0.0002j]] * BLOCKS], dtype='<c16')
    manifest = {
        'schema': 'hertzforge-run/1', 'test': 'calibrate_sensor', 'run_uid': 'uid-sensor-1',
        'run_id': 'calibrate-sensor-0001', 'operator': 'operator', 'source': 'SIM',
        'sim': {'model': 'calibration-stack', 'parameters': {}, 'seed': 7},
        'station': {'class': 'sim', 'backend': 'hertzforge-hal-sim',
                    'devices': [], 'inputs': ['SimStackIn/ai0', 'SimStackIn/ai1'],
                    'outputs': ['SimStackOut/ao0']},
        'grid': {'fs_hz': 25600.0}, 'build': {'version': '0.0.0'},
        'recording': {'streams': 'off', 'why': 'a sensor calibration keeps each point’s '
                      'per-block tones, not the time histories'},
        'streams': [],
        'results': [{'name': 'points', 'kind': 'sensor_points'},
                    {'name': 'swap_points', 'kind': 'sensor_swap_points'}],
        'start': {'unix': 1797392488.0, 'utc_offset_s': 0},
        'complete': True,
        'sensor_record': {'record_id': '2026-12-15_sensor_T-2291', 'path': str(cited),
                          'sha256': 'ab' * 32, 'kind': 'check', 'passed': True,
                          'sensitivity_mv_per_g': 10.03883, 'accepted': True},
    }
    (folder / 'run.json').write_text(json.dumps(manifest), encoding='utf-8')
    table = {'revision': 0, 'rows': [_row(1, 'SimStackIn', 'ai0', 'monitor'),
                                     _row(2, 'SimStackIn', 'ai1', 'monitor'),
                                     _row(3, 'SimStackOut', 'ao0', 'drive')]}
    (folder / 'table.json').write_text(json.dumps(table), encoding='utf-8')
    (folder / 'setup.json').write_text(json.dumps(
        {'test': 'calibrate_sensor', 'config': {'mode': 'comparison'},
         'resolved': {'plan': {}, 'drive_limit_v': 5.0}}), encoding='utf-8')
    log = [{'kind': 'sensor_event', 'text': 'the procedure at step 0: acknowledged',
            'data': {'step': 0, 'kind': 'acknowledged'}},
           {'kind': 'end', 'text': 'the run ended (completed)',
            'data': {'outcome': 'completed', 'by': None}}]
    (folder / 'log.jsonl').write_text(''.join(json.dumps(e) + '\n' for e in log),
                                      encoding='utf-8')
    (folder / 'end.json').write_text(json.dumps(
        {'end': {'outcome': 'completed', 'message': 'finished'}, 'at_unix': 1797392500.0,
         'outcome': {'module': 'calibrate_sensor', 'outcome': 'completed',
                     'reason': 'finished', 'all_within': True}}), encoding='utf-8')
    held = folder / 'results'
    (held / 'points.json').write_text(json.dumps(
        {'name': 'points', 'kind': 'sensor_points', 'abscissa': {'name': 'block', 'unit': ''},
         'channels': ['reference', 'test'], 'words': 'Each point as measured.',
         'arrays': [{'name': 'tones', 'dtype': 'c16', 'shape': [BLOCKS, 2], 'unit': 'V',
                     'offset': 0}]}), encoding='utf-8')
    (held / 'points.jsonl').write_text(''.join(json.dumps(p) + '\n' for p in points),
                                       encoding='utf-8')
    (held / 'points.bin').write_bytes(tones.tobytes())
    (held / 'swap_points.json').write_text(json.dumps(
        {'name': 'swap_points', 'kind': 'sensor_swap_points',
         'swap_points': [{'hz': 159.2, 'channel_gain_ratio': 1.02, 'channel_phase_deg': 0.0,
                          'residual_pct': 0.0}], 'arrays': []}), encoding='utf-8')
    (held / 'swap_points.bin').write_bytes(b'')
    return tones


def test_a_sensor_calibration_run_opens_with_its_points_and_its_record(tmp_path):
    cited = tmp_path / 'data' / 'calibration' / 'sensors' / 'simulated' / 'record.json'
    cited.parent.mkdir(parents=True)
    shutil.copy(GOLDEN_RECORD, cited)
    folder = tmp_path / 'data' / '20261216-034128_calibrate_sensor_calibrate-sensor-0001'
    tones = _write(folder, cited)
    done = run_convert.convert(folder, tmp_path / 'run.hforge')
    assert done.lacked == []
    assert done.objects == ['Channel Table', 'Run Record']
    project = Project.open(done.path)
    table, record = project['Channel Table'], project['Run Record']
    assert isinstance(table, ChannelTable) and table.num_channels == 3
    assert isinstance(record, RunRecord)
    assert (record.test, record.source, record.outcome) == ('calibrate_sensor', 'SIM',
                                                            'completed')
    # every point's line and its per-block tones, in the order measured
    lines = record.results['points']['records']
    assert [line['point']['hz'] for line in lines] == [159.2, 80.0]
    assert lines[0]['ratio']['magnitude'] == 9.9259
    assert np.array_equal(record.arrays['points']['tones'], tones)
    assert record.results['swap_points']['swap_points'][0]['channel_gain_ratio'] == 1.02
    # the record the run cites is read back, and a report finds it by serial
    cite = record.manifest['sensor_record']
    assert sr.read(cite['path'])['record_id'] == cite['record_id']
    serial = ChannelTable({'channel': [1], 'node': ['1'], 'direction': ['Z+'], 'unit': ['g'],
                           'control': [True], 'serial_number': ['T-2291'],
                           'expiration': ['2027-01-01']})
    assert rc.sensor_lines(serial, {'Run Record': record}, root=str(tmp_path / 'none')) == [
        ('Sensor calibration for channel 1, serial T-2291: check record '
        '2026-12-15_sensor_T-2291 (on the simulator), dated 2026-12-15, passed, '
        '10.04 mV/g accepted, due 2027-12-15, not judged: no test date.')]
