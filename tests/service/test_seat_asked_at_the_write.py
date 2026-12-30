"""Whoever writes a file through the service is asked for again as the file is written, not only when
the work begins: a person may have taken the seat back in between. Every function that opens or
replaces a file asks, or is listed here with why it does not."""

from __future__ import annotations

import ast
import json
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge import Project
from hertzforge.core import plant, run_log
from hertzforge.core.data import TimeHistory
from hertzforge.core.report import Report
from hertzforge.io import article_model, article_model_convert, atomic, drive_convert
from hertzforge.recipes import recipe
from hertzforge.service import project_files, reports

SOURCE = Path(hertzforge.__file__).parent
LEDGER = Path(__file__).resolve().parents[2] / 'schema' / 'golden' / 'model_ledger.json'

#: modules no request of an agent reaches, by why
OUTSIDE = {
    'demo/': 'makes the example data', 'client/': 'runs on the caller\'s computer',
    'figure.py': 'a command', 'still.py': 'a command', 'screens.py': 'a command',
    'record.py': 'a command', 'animation.py': 'a command',
    'core/station_record.py': 'a command', 'report/__init__.py': 'a command\'s page',
    'mcp/server.py': 'the adapter\'s own log',
    'service/recovery.py': 'the service\'s own copies of work not saved',
    'service/station_saves.py': 'the service\'s own record of a person\'s saves',
    'service/uploads.py': 'what a client sends, in the service\'s own folder until it is opened',
    'io/apart.py': 'a copy in a temporary folder',
}
#: functions that do not ask for themselves, by why
NOT_ASKING = {name: why for why, names in {
    'an exporter: io.exporters.export_file asks before it': (
        'io/delimited.py:save', 'io/excel.py:save', 'io/exodus.py:_save_geometry',
        'io/nastran.py:save', 'io/rattlesnake_specification.py:save',
        'io/report_template.py:save', 'io/sdynpy_data.py:save', 'io/sdynpy_npz.py:save',
        'io/sdynpy_shapes.py:save', 'io/signalcalc_mat.py:save', 'io/stl.py:save',
        'io/unv.py:save', 'io/adf.py:_assemble'),
    'writes the unfinished file that io.atomic.replacing gives': (
        'io/native.py:save', 'io/native.py:save_test', 'io/tables.py:_write_delimited',
        'io/tables.py:_write_xlsx', 'io/tables.py:_write_hforge'),
    'in memory': ('io/escdf_objects.py:_whole', 'io/matlab.py:_memory_file',
                  'io/native.py:fingerprint', 'io/native.py:as_saved',
                  'io/run_convert.py:without_histories'),
    'after the first file of the same folder, which was asked for': (
        'core/table_coordinates.py:TableReference.write', 'io/drive_convert.py:_rewrite_sidecar'),
    'copies what was asked for': ('core/run_log.py:RunLog._mirror',
                                  'core/run_log.py:RunLog._copy_to_mirror'),
    'its callers ask before the first file of a model': ('io/article_model.py:_put_file',),
    'a person\'s alone': ('service/reports.py:_in_browser',),
}.items() for name in names}


class Taken(Exception):
    """The seat was taken back."""


def writes(call):
    """Whether a call opens a file for writing, or puts one in place."""
    name, given = ast.unparse(call.func), call.args
    if name.endswith('once_free'):                     # which makes the call it is given
        name, given = ast.unparse(given[0]), given[1:]
    modes = [each.value for each in (*given, *(k.value for k in call.keywords))
             if isinstance(each, ast.Constant) and isinstance(each.value, str)]
    if name in ('open', 'h5py.File', 'netCDF4.Dataset'):
        return any(mode and set(mode) <= set('wabx+t') and set(mode) & set('wax') for mode in modes)
    return (name in ('np.save', 'np.savez', 'np.savez_compressed', 'os.replace', 'os.rename',
                     'savemat', 'book.save') or name.endswith(('.write_text', '.write_bytes')))


def functions(tree, inside=''):
    for node in ast.iter_child_nodes(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            name = f'{inside}{node.name}'
            if not isinstance(node, ast.ClassDef):
                yield name, node
            yield from functions(node, f'{name}.')


def writers():
    """{'module.py:function': whether it asks} of every function of the package that writes."""
    out = {}
    for path in sorted(SOURCE.rglob('*.py')):
        module = path.relative_to(SOURCE).as_posix()
        if module.startswith(tuple(OUTSIDE)):
            continue
        for name, node in functions(ast.parse(path.read_text(encoding='utf-8'))):
            calls = [each for each in ast.walk(node) if isinstance(each, ast.Call)]
            if any(writes(each) for each in calls):
                out[f'{module}:{name}'] = any(ast.unparse(each.func).rsplit('.', 1)[-1] in (
                    'asked_first', '_asked_first', 'replacing') for each in calls)
    return out


def test_every_writer_asks_or_says_why_it_does_not():
    found = writers()
    assert {name for name, asks in found.items() if not asks} == set(NOT_ASKING)


def noise():
    rng = np.random.default_rng(1)
    return TimeHistory(np.arange(2048) / 1024.0, rng.standard_normal((1, 2048)),
                       response_dof=['1Z+'], ordinate_dim=['voltage'], ordinate_unit=['V'])


def a_report(folder):
    project = Project('Told')
    project.add('Report', Report([{'kind': 'text', 'text': 'Said'}]))
    return reports.export(project, {'name': 'Report', 'path': str(folder / 'r.html'),
                                         'anyway': True})


def an_entry(folder):
    with run_log.RunLog.open(folder / 'kept.hflog') as log:
        log.append('note', author='AP', text='Said')


WRITERS = {
    'a report\'s page': a_report,
    'a new project': lambda folder: project_files.new({'title': 'New', 'path': str(folder / 'in' / 'New')}),
    'a drive': lambda folder: drive_convert.write(
        noise().ordinate.real.T, 1024.0, ['Drive 1'], source={}, out=folder / 'drive'),
    'an exported object': lambda folder: _exported(folder),
    'a run log': lambda folder: run_log.RunLog.create(folder / 'new.hflog', title='Log').close(),
    'an entry': an_entry,
    'a recipe': lambda folder: recipe.save(_own_recipe(), folder / 'recipes'),
    'an article model': lambda folder: _computed(folder),
    'a check of an article model': lambda folder: _checked(folder),
    'a plant': lambda folder: _Plant().write(folder / 'plant.json'),
}


def _computed(folder):
    said = folder.with_name(f'{folder.name}_structure.json')
    said.write_text(json.dumps({
        'kind': 'modal', 'outputs': [{'dof': '1X+', 'unit': 'g'}],
        'drives': [{'dof': '90X+', 'unit': 'V'}],
        'modes': [{'f_hz': 50.0, 'q': 8.0, 'drive_shape': [2.0], 'output_shape': [0.5]}],
        'discretization': {'kind': 'fitted', 'band_hz': 200.0}}))
    article_model_convert.from_plant_file(said, folder / 'model', sample_rate=512.0,
                                          frame_length=512, band_hz=[10, 100])


def _checked(folder):
    article_model.replace_ledger(folder / 'model.ledger.json',
                                 json.loads(LEDGER.read_text(encoding='utf-8')))


class _Plant(plant._Written):
    def as_file(self):
        return {}


def _exported(folder):
    project = Project('Told')
    project.add('Run', noise())
    project.export('Run', folder / 'run.csv')


def _own_recipe():
    body = dict(recipe.every()[0].body)
    return {**body, 'id': 'own.check', 'version': 1}


def held(folder):
    return {path.relative_to(folder).as_posix(): path.read_bytes()
            for path in folder.rglob('*') if path.is_file()}


@pytest.mark.parametrize('what', sorted(WRITERS))
def test_nothing_is_written_once_the_seat_is_taken_back(what, tmp_path):
    with run_log.RunLog.create(tmp_path / 'kept.hflog', title='Kept'):
        pass
    before = held(tmp_path)

    def taken():
        raise Taken

    token = atomic.ASKED_FIRST.set(taken)
    try:
        with pytest.raises(Taken):
            WRITERS[what](tmp_path)
    finally:
        atomic.ASKED_FIRST.reset(token)
    assert held(tmp_path) == before
    WRITERS[what](tmp_path)
    assert held(tmp_path) != before
