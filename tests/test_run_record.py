"""The run record kind: saved and read back whole, alone or in a project;
a file holding one is stamped schema 3 and any other keeps the earlier
stamp; an older reader refuses it as written by a newer Hertzforge; an
object of a kind the reader does not know is refused by name."""

from __future__ import annotations

import pathlib
import shutil

import h5py
import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.run_record import RunRecord
from hertzforge.io import matlab, native


def _record():
    return RunRecord(
        {'schema': 'hertzforge-run/1', 'test': 'random', 'run_uid': 'uid-1',
         'run_id': 'r-0003', 'title': 'Qualification', 'source': 'HARDWARE',
         'complete': True},
        {'revision': 4, 'rows': [{'index': 1, 'role': 'control'}]},
        {'config': {'acquisition': {'n_pts': 1024}}, 'resolved': {'schedule': []}},
        log=[{'seq': k, 'kind': 'state', 'text': f'entry {k}'} for k in range(3)],
        end={'end': {'outcome': 'aborted', 'message': 'envelope abort'}},
        law={'name': 'Diagonal'}, law_file=('law.py', b'\x00\x01law'),
        streams={'inputs': {'kind': 'inputs', 'gaps': [{'at_frame': 9,
                                                        'dropped_frames': 2}]}},
        results={'verdicts': {'kind': 'verdicts'}},
        arrays={'verdicts': {'passed': np.array([1.0, 0.0]),
                             'line': np.arange(4, dtype=np.int64)}},
        missing=['the stream inputs did not complete'])


def test_a_run_record_reads_back_whole(tmp_path):
    record = _record()
    assert (record.test, record.outcome, record.complete, record.source) == (
        'random', 'aborted', True, 'HARDWARE')
    native.save(record, tmp_path / 'alone')
    assert native.load(tmp_path / 'alone.hforge') == record
    project = Project('run')
    project.add('Run Record', record)
    held = Project.open(project.save(tmp_path / 'project'))['Run Record']
    assert held == record
    assert held.law_file == ('law.py', b'\x00\x01law')
    assert held.arrays['verdicts']['line'].dtype == np.int64
    assert [entry['text'] for entry in held.log] == ['entry 0', 'entry 1', 'entry 2']


def test_only_a_file_holding_a_run_record_is_stamped_3(tmp_path):
    project = Project('plain')
    project.add('Table', ChannelTable({'channel': [1], 'node': ['1'], 'direction': ['X+'],
                                       'unit': ['g']}))
    with h5py.File(project.save(tmp_path / 'plain.hforge')) as f:
        assert f.attrs[native.STAMP] == native.BASE_SCHEMA
    project.add('Run Record', _record())
    with h5py.File(project.save(tmp_path / 'run.hforge')) as f:
        assert f.attrs[native.STAMP] == native.RUN_RECORD_SCHEMA
    native.save(_record(), tmp_path / 'alone')
    with h5py.File(tmp_path / 'alone.hforge') as f:
        assert f.attrs[native.STAMP] == native.RUN_RECORD_SCHEMA


def test_an_older_reader_refuses_a_run_record_file(tmp_path, monkeypatch):
    project = Project('run')
    project.add('Run Record', _record())
    path = project.save(tmp_path / 'run.hforge')
    monkeypatch.setattr(native, 'SCHEMA_VERSION', native.REFERENCE_SCHEMA)
    with pytest.raises(ValueError, match=(
            r'newer Hertzforge \(schema 3; this build reads up to 2\)')):
        native.load(path)


def test_an_unknown_kind_is_refused_by_name(tmp_path):
    project = Project('run')
    project.add('Run Record', _record())
    path = project.save(tmp_path / 'future.hforge')
    with h5py.File(path, 'r+') as f:
        f['objects/0000'].attrs['kind'] = 'future_kind'
    with pytest.raises(ValueError, match=(
            r"'Run Record' is of kind 'future_kind'.*newer Hertzforge")):
        native.load(path)


# ---- every run kind in every file kind -----------------------------------------

GOLDEN = pathlib.Path(__file__).resolve().parent.parent / 'schema' / 'golden'
RUNS = sorted(f'{under.name}/{each.name}' for under in (GOLDEN / 'runs', GOLDEN / 'seeded_runs')
              for each in under.iterdir() if (each / 'run.json').is_file())


@pytest.mark.parametrize('suffix', ['.hforge', '.mat', '.h5'])
@pytest.mark.parametrize('run', RUNS)
def test_a_project_holding_a_run_reads_back_from_every_file_kind(tmp_path, run, suffix):
    project = Project('Bench')
    project.add_run(shutil.copytree(GOLDEN / run, tmp_path / 'run'))
    records = {name: item for name, item in project.items() if isinstance(item, RunRecord)}
    assert records
    path = tmp_path / f'saved{suffix}'
    project.agreed_left_out[str(path)] = project.left_out_of(path)
    held = Project.open(project.save(path))
    assert list(held) == list(project)
    for name, record in records.items():
        assert held[name] == record
        assert {(result, array): values.shape for result, arrays in held[name].arrays.items()
                for array, values in arrays.items()} == {
                    (result, array): values.shape for result, arrays in record.arrays.items()
                    for array, values in arrays.items()}


@pytest.mark.parametrize('shape', [(), (1,), (5,), (1, 5), (5, 1), (0,), (0, 3), (2, 3, 1), (1, 1)])
@pytest.mark.parametrize('dtype', ['float64', 'float32', 'int64', 'uint8', 'complex128'])
def test_an_array_of_a_run_keeps_its_shape_and_its_type_in_every_file_kind(tmp_path, shape, dtype):
    record = _record()
    record.arrays['verdicts']['more'] = np.ones(shape, dtype=dtype)
    for suffix in ('.hforge', '.mat', '.h5'):
        project = Project('run')
        project.add('Run Record', record)
        path = tmp_path / f'saved{suffix}'
        project.agreed_left_out[str(path)] = project.left_out_of(path)
        held = Project.open(project.save(path))['Run Record']
        assert held == record, suffix
        assert held.arrays['verdicts']['more'].shape == shape, suffix


def test_a_matlab_file_written_without_the_arrays_opens_and_says_so(tmp_path, monkeypatch):
    """As one was before 2026-12-30: the names 0000, 0001 are none of MATLAB's."""
    whole = matlab._tree_out

    def without(group):
        return {name: value for name, value in whole(group).items()
                if name not in ('datasets', 'law_file_attributes')}

    project = Project('run')
    project.add('Run Record', _record())
    path = tmp_path / 'old.mat'
    project.agreed_left_out[str(path)] = project.left_out_of(path)
    monkeypatch.setattr(matlab, '_tree_out', without)
    project.save(path)
    monkeypatch.undo()
    held = Project.open(path)['Run Record']
    assert held.arrays == {}
    assert held.law_file == ('law.py', b'\x00\x01law')
    assert held.log == _record().log
    without = ', which the MATLAB file this was read from was written without'
    assert held.missing == ['the stream inputs did not complete',
                            'the arrays of the result verdicts' + without,
                            'the name of the law file, called law.py here' + without]


def test_a_matlab_file_keeps_the_order_of_more_results_than_ten(tmp_path):
    record = _record()
    record.arrays = {f'result {k}': {f'array {j}': np.array([k, j]) for j in range(12)}
                     for k in range(12)}
    matlab.save(record, tmp_path / 'many.mat')
    held = matlab.load(tmp_path / 'many.mat')
    assert held == record
    assert [list(each) for each in (held.arrays, held.arrays['result 11'])] == [
        [f'{what} {k}' for k in range(12)] for what in ('result', 'array')]


def test_a_matlab_file_refuses_a_name_it_would_leave_out(tmp_path, monkeypatch):
    whole = matlab._tree_out
    monkeypatch.setattr(matlab, '_tree_out', lambda group: {**whole(group), '0000': 1.0})
    with pytest.raises(ValueError, match='0000 is not a name a MATLAB file can hold'):
        matlab.save(_record(), tmp_path / 'bad.mat')
    assert not (tmp_path / 'bad.mat').exists()
