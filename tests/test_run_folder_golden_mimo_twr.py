"""The bridge from a MIMO TWR run to the analysis side, on a folder the
control service wrote: the golden MIMO TWR run folder
(`schema/golden/runs/mimo_twr/`, written by the control service's own
test `mimo_twr_golden_run` on the simulator) converts with
`hertzforge.io.run_convert` into a project that `Project.open` opens as a
Transient project, with the channel table that was set, every enabled input
and every drive as time histories of one record per shot, each control's
conditioned reference as a `TransientSpecification`, the identification's
transfer function matrix and multiple coherence, and the run record with the
setup, the log in order, every play's verdict, the law's calls, the drives and
the outcome; a run killed in mid-test converts with what it has; and
`docs/run-folder.md` says exactly what a MIMO TWR run saves.

The golden folder's streams and its results along time are cut to their first
frames, and say so (`cut_from_frames`). The run is simulated."""

from __future__ import annotations

import json
import os
import re
import shutil

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.data import Frf, MultipleCoherence, TimeHistory, TransientSpecification
from hertzforge.core.run_record import RunRecord
from hertzforge.io import run_convert, run_folder

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GOLDEN = os.path.join(ROOT, 'schema', 'golden', 'runs', 'mimo_twr')
G = 9.80665
CONTROLS = ['1', '2', '3', '4']
DRIVES = ['5', '6', '7', '8']


def _json(*parts):
    with open(os.path.join(GOLDEN, *parts), encoding='utf-8') as f:
        return json.load(f)


def _lines(*parts):
    with open(os.path.join(GOLDEN, *parts), encoding='utf-8') as f:
        return [json.loads(line) for line in f]


@pytest.fixture(scope='module')
def converted(tmp_path_factory):
    folder = str(tmp_path_factory.mktemp('runs') / 'mimo_twr')
    shutil.copytree(GOLDEN, folder)
    done = run_convert.convert(folder)
    return folder, done, Project.open(done.path)


def test_the_mimo_twr_folder_converts_and_opens_with_nothing_lacking(converted):
    _folder, done, project = converted
    assert done.lacked == []
    assert list(project) == done.objects
    assert project.project_type == 'Transient'
    assert project.name == 'Golden MIMO TWR'


def test_the_mimo_twr_channel_table_is_the_table_that_was_set(converted):
    _folder, _done, project = converted
    table = project['Channel Table']
    assert list(table['channel']) == [1, 2, 3, 4, 5, 6, 7, 8]
    rows = _json('table.json')['rows']
    back = run_convert.rows_from_channel_table(table)
    for given, read in zip(rows, back, strict=True):
        assert {k: v for k, v in read.items() if k not in run_convert.ANALYSIS_MEMBERS} == given


@pytest.mark.parametrize('stream, unit, scale', [('inputs', 'g', G), ('drives', 'V', 1.0)])
def test_each_mimo_twr_shot_is_a_record_of_its_length_unit_and_source(converted, stream,
                                                                      unit, scale):
    folder, _done, project = converted
    side = _json('streams', stream, 'stream.json')
    width = len(side['channels'])
    assert width == 4
    raw = np.fromfile(os.path.join(folder, 'streams', stream, 'telemetry.f32'),
                      dtype='<f4').reshape(-1, width)
    shots = side['shots']
    plays = [s for s in shots if s['what'] == 'play']
    identification = [s for s in shots if s['what'] == 'identification']
    rows = _lines('results', 'plays.jsonl')
    # the probe, a check play for each step up the identification took, then its estimate
    steps = _json('end.json')['engine']['identification']['steps']
    want_steps = ['probe'] + [f'check {k + 1}' for k in range(len(steps))] + ['estimate']
    assert len(steps) > 0
    assert [s['step'] for s in identification] == want_steps
    # a play's shot names its play counted from 0, as its row does; the record's line
    # wrapping the row counts from 1
    assert [s['play'] for s in plays] == [r['row']['index'] for r in rows]
    assert [s['play'] for s in plays] == [r['play'] - 1 for r in rows]
    assert [s['rung_db'] for s in plays] == [r['row']['rung_db'] for r in rows]
    assert len(shots) == len(want_steps) + len(rows)
    assert side['cut_from_frames'] > side['frames']
    assert all(s['cut_from_frames'] >= s['frames'] for s in shots)
    history = project[f'{stream} play']
    assert isinstance(history, TimeHistory)
    frames = plays[0]['frames']
    assert history.ordinate.shape == (width * len(plays), frames)
    assert history.ordinate_unit == [unit] * (width * len(plays))
    assert history.source == 'SIM'
    assert history.block == [f'play {s["play"] + 1}' for _c in range(width) for s in plays]
    rate = side['fs_hz']
    assert history.abscissa[1] - history.abscissa[0] == pytest.approx(1 / rate)
    for k, shot in enumerate(plays):
        span = raw[shot['first_frame']:shot['first_frame'] + shot['frames']]
        for c in range(width):
            want = (span[:, c].astype(np.float64) * scale).astype(np.float32)
            assert np.array_equal(history.ordinate[c * len(plays) + k], want), (k, c)
    ident = project[f'{stream} identification']
    assert ident.block == want_steps * width


def test_the_reference_and_the_identification_are_analysis_objects(converted):
    folder, _done, project = converted
    run = run_folder.read(folder)
    spec = project['Specification']
    assert isinstance(spec, TransientSpecification)
    assert spec.response_dof == CONTROLS
    reference = run.results['reference']
    assert reference.description['cut_from_frames'] == _json('run.json')['grid']['record_len']
    assert np.allclose(spec.ordinate, reference.arrays['reference'] * G)
    assert spec.abscissa[1] == pytest.approx(1 / _json('run.json')['grid']['fs_hz'])
    frf = project['identification_frf']
    assert isinstance(frf, Frf)
    assert np.iscomplexobj(frf.ordinate) and np.any(frf.ordinate.imag != 0)
    assert frf.ordinate.shape[0] == 16
    assert frf.response_dof == [c for c in CONTROLS for _d in DRIVES]
    assert frf.reference_dof == DRIVES * 4
    values = run.results['identification_frf'].arrays['values']
    assert values.shape[:2] == (4, 4)
    assert np.allclose(frf.ordinate[1], values[0, 1] * G)
    # the structure's direct paths dominate its cross paths on the band
    direct = np.mean([np.abs(values[k, k]).max() for k in range(4)])
    cross = np.mean([np.abs(values[r, c]).max() for r in range(4) for c in range(4) if r != c])
    assert direct > cross
    coherence = project['identification_coherence']
    assert isinstance(coherence, MultipleCoherence)
    assert coherence.response_dof == CONTROLS
    trusted = run.results['identification_coherence'].arrays['trusted'].astype(bool)
    assert np.all(coherence.ordinate[trusted] >= _json('setup.json')['config'][
        'identification']['coherence_floor'] - 1e-9)


def test_the_mimo_twr_run_record_holds_the_setup_the_log_and_the_outcome(converted):
    _folder, _done, project = converted
    record = project['Run Record']
    assert isinstance(record, RunRecord)
    assert record.setup == _json('setup.json')
    assert record.setup['config']['ladder']['rungs_db'] == [0]
    assert record.setup['reference']['sha256'] == record.setup['config']['reference']['sha256']
    log = _lines('log.jsonl')
    assert record.log == log
    assert [e['seq'] for e in record.log] == list(range(len(log)))
    rows = _lines('results', 'plays.jsonl')
    played = [e for e in record.log if e['kind'] == 'play']
    assert len(played) == len(rows) == 3
    assert [r['row']['verdict']['passed'] for r in rows] == [False, False, True]
    assert rows[0]['row']['seed'] is True
    held = record.arrays['plays']
    assert held['rms_error_pct'].shape == (len(rows), 4)
    assert list(held['passed'][-1]) == [1.0] * 4
    calls = _lines('results', 'law_calls.jsonl')
    assert [c['call']['call'] for c in calls] == ['seed', 'iterate', 'iterate']
    drives = record.arrays['drives']['values']
    assert drives.shape == (1, 4, 48) and np.max(np.abs(drives)) > 0
    assert record.arrays['last_drive']['values'].shape == (4, 48)
    assert record.arrays['prediction']['unreachable_pct'].shape == (4,)
    assert record.arrays['identification']['condition'].shape[0] == values_lines(record)
    end = _json('end.json')
    assert record.complete and record.outcome == 'completed' == end['end']['outcome']
    assert len(end['engine']['plays']) == len(rows)
    assert record.source == 'SIM' and record.test == 'mimo_twr'
    assert record.missing == []


def values_lines(record):
    return record.results['identification_frf']['arrays'][0]['shape'][-1]


def test_a_mimo_twr_run_killed_in_mid_test_converts_with_what_it_has(tmp_path):
    folder = str(tmp_path / 'killed')
    shutil.copytree(GOLDEN, folder)
    # killed after its plays: no end, no drives, the manifest never complete
    os.remove(os.path.join(folder, 'end.json'))
    with open(os.path.join(folder, 'run.json'), encoding='utf-8') as f:
        manifest = json.load(f)
    manifest['complete'] = False
    manifest['results'] = [r for r in manifest['results']
                           if r['name'] not in ('drives', 'last_drive')]
    for name in ('drives', 'last_drive'):
        for ext in ('json', 'bin'):
            os.remove(os.path.join(folder, 'results', f'{name}.{ext}'))
    with open(os.path.join(folder, 'run.json'), 'w', encoding='utf-8') as f:
        json.dump(manifest, f)
    done = run_convert.convert(folder)
    project = Project.open(done.path)
    record = project['Run Record']
    assert not record.complete
    assert 'Specification' in project and 'Channel Table' in project
    assert 'identification_frf' in project and 'inputs play' in project
    assert 'drives' not in record.arrays and 'plays' in record.arrays


def test_save_and_reopen_a_mimo_twr_project_loses_nothing(converted, tmp_path):
    _folder, _done, project = converted
    again = Project.open(project.save(tmp_path / 'again.hforge'))
    assert list(again) == list(project)
    for name in project:
        assert again[name] == project[name], name
    assert again.object_groups == project.object_groups


def _saved_by_the_guide():
    with open(os.path.join(ROOT, 'docs', 'run-folder.md'), encoding='utf-8') as f:
        text = f.read()
    section = text.split('## What a MIMO TWR Run Saves', 1)[1].split('\n## ', 1)[0]
    return re.findall(r'^\| `([^`]+)` \|', section, flags=re.MULTILINE)


def test_the_guide_says_exactly_what_a_mimo_twr_run_saves():
    named = _saved_by_the_guide()
    assert named, 'the guide lists nothing'
    run = run_folder.read(GOLDEN)
    on_disk = ([f'streams/{name}' for name in run.streams]
               + [f'results/{name}' for name in run.results] + ['end.json'])
    assert sorted(named) == sorted(on_disk)
