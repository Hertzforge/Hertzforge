"""A run folder with a station instrument's samples
(`instruments/<name>.jsonl`): the reader lists them, tolerates a torn
last line, and the converter carries them into the run record."""

from __future__ import annotations

import json
import os

import numpy as np
import run_folders as rf

from hertzforge import Project
from hertzforge.core.run_record import RunRecord
from hertzforge.io import run_convert, run_folder

DECLARED = {'name': 'chamber', 'file': 'instruments/chamber.jsonl',
            'driver': 'simulated_chamber', 'title': 'Chamber',
            'readings': [{'name': 'temperature_c', 'unit': 'degC'},
                         {'name': 'setpoint_c', 'unit': 'degC'}],
            'period_s': 1.0}

SAMPLES = [
    {'at_unix': 1794240001.0, 'readings': {'temperature_c': 20.0, 'setpoint_c': 25.0}},
    {'at_unix': 1794240002.0, 'readings': {'temperature_c': 21.5, 'setpoint_c': 25.0}},
    {'at_unix': 1794240003.0, 'fault': 'the chamber has failed'},
    {'at_unix': 1794240004.0, 'readings': {'temperature_c': 22.5, 'setpoint_c': 25.0}},
]


def _with_instrument(folder: str, *, declare: bool = True, torn: bool = False) -> str:
    rf.random_run(folder)
    os.makedirs(os.path.join(folder, 'instruments'))
    with open(os.path.join(folder, 'instruments', 'chamber.jsonl'), 'w') as f:
        for s in SAMPLES:
            f.write(json.dumps(s) + '\n')
        if torn:
            f.write('{"at_unix": 17942')
    if declare:
        path = os.path.join(folder, 'run.json')
        with open(path) as f:
            manifest = json.load(f)
        manifest['instruments'] = [DECLARED]
        with open(path, 'w') as f:
            json.dump(manifest, f)
    return folder


def test_the_reader_lists_an_instruments_samples(tmp_path):
    run = run_folder.read(_with_instrument(str(tmp_path / 'run')))
    assert list(run.instruments) == ['chamber']
    chamber = run.instruments['chamber']
    assert chamber.description['driver'] == 'simulated_chamber'
    assert chamber.samples == SAMPLES
    t, v = chamber.series('temperature_c')
    assert t.tolist() == [1794240001.0, 1794240002.0, 1794240004.0]
    assert v.tolist() == [20.0, 21.5, 22.5]
    assert not any('instrument' in m for m in run.missing)


def test_a_torn_last_line_is_left_out_and_said(tmp_path):
    run = run_folder.read(_with_instrument(str(tmp_path / 'run'), torn=True))
    assert run.instruments['chamber'].samples == SAMPLES
    assert any('instruments/chamber.jsonl was cut short' in m for m in run.missing)


def test_an_undeclared_file_is_listed_and_a_declared_missing_one_is_said(tmp_path):
    run = run_folder.read(_with_instrument(str(tmp_path / 'run'), declare=False))
    assert run.instruments['chamber'].description == {}
    assert len(run.instruments['chamber'].samples) == 4
    folder = _with_instrument(str(tmp_path / 'other'))
    os.remove(os.path.join(folder, 'instruments', 'chamber.jsonl'))
    run = run_folder.read(folder)
    assert run.instruments == {}
    assert any("instrument 'chamber' is declared" in m for m in run.missing)


def test_a_folder_without_instruments_has_none(tmp_path):
    run = run_folder.read(rf.random_run(str(tmp_path / 'run')))
    assert run.instruments == {}


def test_the_converter_still_converts_a_folder_with_instruments(tmp_path):
    folder = _with_instrument(str(tmp_path / 'run'))
    done = run_convert.convert(folder, str(tmp_path / 'run.hforge'))
    assert os.path.isfile(done.path)
    record = Project.open(done.path)['Run Record']
    assert isinstance(record, RunRecord)
    key = 'instruments/chamber'
    assert record.results[key]['kind'] == 'instrument_stream'
    assert record.results[key]['readings'] == DECLARED['readings']
    assert record.results[key]['faults'] == [SAMPLES[2]]
    arrays = record.arrays[key]
    assert arrays['at_unix'].tolist() == [s['at_unix'] for s in SAMPLES]
    t = arrays['temperature_c']
    assert t[[0, 1, 3]].tolist() == [20.0, 21.5, 22.5] and np.isnan(t[2])
    assert arrays['setpoint_c'][0] == 25.0
