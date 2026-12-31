"""An agent writes over nothing a person keeps in the data folder, whatever a request puts on the
name it is given or takes off it before it writes."""

from __future__ import annotations

import ast
import json
import os
import re
import shutil
from pathlib import Path

import numpy as np
import pytest

import hertzforge
from hertzforge import Project
from hertzforge.core.data import TimeHistory
from hertzforge.core.report import Report
from hertzforge.io.exporters import exporters
from hertzforge.service import agent_levels, agent_paths
from hertzforge.service.ops_files import FORMAT, NATIVE

from . import specify_states as st
from .specify_clients import Client
from .test_article_models import RUN as IDENTIFIED
from .test_article_models import save_identification
from .test_hand_edits_issued import _issued  # noqa: F401  the fixture
from .test_specify_words_not_errors import everything  # noqa: F401  the fixture

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'
SOURCE = Path(hertzforge.__file__).parent

#: requests that write a file and take no path for it, by where the service puts it
OWN_PLACE = {
    'project.drag_out': 'a temporary folder', 'project.plant_file': 'a temporary folder',
    'project.apply_setup': 'the project',
    'project.save_setup': 'the project', 'project.put_channel_table': 'the project',
    'runlog.open': 'the log named, which is there', 'runlog.close': 'the log open',
    'runlog.write': 'the log open', 'runlog.accept_event': 'the log open',
    'recipe.save': 'the recipes of the station, by an id and a version',
}


def noise():
    rng = np.random.default_rng(1)
    return TimeHistory(np.arange(2048) / 1024.0, rng.standard_normal((1, 2048)),
                       response_dof=['1Z+'], ordinate_dim=['voltage'], ordinate_unit=['V'])


def _client(project):
    return Client(project, 'Helper')


def _save(_data):
    client = _client(Project('Mine'))
    client.project.add('Run', noise())
    return lambda path: client.ask('project.save', path=path, overwrite=True, leave_out=True)


def _report(_data):
    client = _client(Project('Mine'))
    client.project.add('Report', Report([{'kind': 'text', 'text': 'Said'}]))
    return lambda path: client.ask('report.export', name='Report', path=path, anyway=True)


def _log(data):
    client = _client(Project('Mine'))

    def ask(path):
        return client.ask('runlog.new', path=path, title='Log')

    ask.let_go = lambda: client.ask('runlog.close')
    return ask


def _log_export(data):
    client = _client(Project('Mine'))
    assert client.ask('runlog.new', path=str(data / 'work' / 'kept.hflog'), title='Log').ok
    return lambda path: client.ask('runlog.export', path=path, view='text')


def _table(_data):
    client = _client(Project('Mine'))
    return lambda path: client.ask(
        'tables.save', path=path, kind='breakpoints', table_kind='random_profile',
        columns=['freq_hz', 'psd_g2_hz'], rows=[[20.0, 0.01], [2000.0, 0.01]])


def _drive(_data):
    client = _client(Project('Mine'))
    client.project.add('Run', noise())
    key = client.ask('drive.inspect', objects=['Run']).result['signals'][0]['key']
    return lambda path: client.ask('drive.convert', objects=['Run'], selections=[key], out=path)


def _drive_ends(data):
    made = _drive(data)(str(data / 'work' / 'drive')).result['folder']
    client = _client(Project('Mine'))
    return lambda path: client.ask('drive.fix_ends', folder=made, out=path)


def _converted(data):
    save_identification(data / 'work' / 'saved')
    shutil.copytree(IDENTIFIED, data / 'work' / 'run')
    client = _client(Project('Mine'))
    return lambda path: client.ask('article_model.convert', path=str(data / 'work' / 'saved'),
                                   folder=str(data / 'work' / 'run'), out=path)


def _simulated(data):
    said = data / 'work' / 'structure.json'
    said.write_text(json.dumps({
        'kind': 'modal', 'outputs': [{'dof': '1X+', 'unit': 'g'}],
        'drives': [{'dof': '90X+', 'unit': 'V'}],
        'modes': [{'f_hz': 50.0, 'q': 8.0, 'drive_shape': [2.0], 'output_shape': [0.5]}],
        'discretization': {'kind': 'fitted', 'band_hz': 200.0}}))
    client = _client(Project('Mine'))
    return lambda path: client.ask('article_model.simulate', path=str(said), out=path,
                                   sample_rate_hz=512.0, frame_length=512, band_hz=[10, 100])


def _cut(data):
    shutil.copy(PLATE / 'random.nc4', data / 'work' / 'run.nc4')
    client = _client(Project('Mine'))
    return lambda path: client.op('truncate_rattlesnake_file', path=str(data / 'work' / 'run.nc4'),
                                  start=2.0, stop=2.1, target=path)


def _runs_report(data):
    # it is written beside the run where no folder is given, or into the folder
    shutil.copy(PLATE / 'random.nc4', data / 'work' / 'channel_table.nc4')
    client = _client(Project('Mine'))
    return lambda path: client.op('reports_from_runs', folder=path,
                                  runs=str(data / 'work' / 'channel_table.nc4'))


def _template(_data):
    client = _client(Project('Mine'))
    client.project.add('Report', Report([{'kind': 'text', 'text': 'Said'}]))
    return lambda path: client.op('export_report_template', report='Report', path=path)


def _state_space(_data):
    from hertzforge.core.channel_table import ChannelTable

    client = _client(Project('Mine'))
    client.project.add('Modes', st.state('field')[0]['Bar Modes'])
    dofs = [str(dof) for dof in client.project['Modes'].coordinate][:2]
    client.project.add('Table', ChannelTable({
        'channel': [1, 2], 'node': [int(dof[:-2]) for dof in dofs],
        'direction': [dof[-2:] for dof in dofs], 'unit': ['g', 'N'],
        'type': ['Accelerometer', 'Force'], 'role': ['response', 'reference']}))
    return lambda path: client.op('export_state_space', shapes='Modes', table='Table', path=path)


def _specify(op):
    def make(data):
        project, params = st.request(op, data / 'work' / 'asked')
        client = _client(project)
        at = next(key for key, value in params.items() if value == str(data / 'work' / 'asked'))
        return lambda path: client.op(op, **{**params, at: path})
    return make


#: every other request that writes a file, made ready to be asked of a path
WRITES = {
    'project.save': _save, 'report.export': _report, 'runlog.new': _log,
    'runlog.export': _log_export, 'tables.save': _table, 'drive.convert': _drive,
    'drive.fix_ends': _drive_ends, 'article_model.convert': _converted,
    'article_model.simulate': _simulated, 'op project.truncate_rattlesnake_file': _cut,
    'op project.reports_from_runs': _runs_report, 'op project.export_report_template': _template,
    'op project.export_state_space': _state_space,
    'op project.write_reference_folder': _specify('write_reference_folder'),
    'op project.write_test_series': _specify('write_test_series'),
}
#: asked for in every format there is (`test_no_format_saved_as_writes_over_what_a_person_keeps`)
FORMATS = {'op project.save_as'}


def test_every_request_that_writes_a_file_is_asked_here():
    writing = {method for method, level in agent_levels.METHODS.items()
               if level == agent_levels.PREPARE}
    writing |= {f'op {op}' for op, level in agent_levels.OPERATIONS.items()
                if level == agent_levels.PREPARE}
    assert writing == set(WRITES) | set(OWN_PLACE) | FORMATS


@pytest.fixture
def data(tmp_path, monkeypatch):
    """A data folder in which a person keeps something under every kept name."""
    root = tmp_path / 'data'
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(root))
    (root / 'work').mkdir(parents=True)
    for name in agent_paths.KEPT:
        path = root / name if '.' in name else root / name / 'kept.json'
        path.parent.mkdir(exist_ok=True)
        path.write_text('A person\'s\n', encoding='utf-8')
    (root / COPY).write_text('A person\'s\n', encoding='utf-8')
    return root


COPY = 'Bracket.c784a758.recovery.hforge'


def named_as(name):
    """The ways to name a kept file: whole and without its ending, in other letters, with a dot or a
    space after it, and with an ending that a request may take off."""
    stem = os.path.splitext(name)[0]
    return list(dict.fromkeys((name, stem, f'{name}.x', name.upper(), stem.upper(), *(
        f'{each}{after}' for each in (name, stem) for after in ('.', ' ')))))


#: what the service puts aside of the project of a connection by itself, while a request runs
ASIDE = re.compile(r'recovery/\.?[0-9a-f]{32}\.')


def held(root):
    return {name: path.read_bytes() if path.is_file() else None for path in root.rglob('*')
            if not ASIDE.match(name := path.relative_to(root).as_posix())}


def taken_as_kept(path):
    """Whether a disk may take a file at `path`, in the data folder, for one a person keeps."""
    parts = [part.casefold().rstrip('. ') for part in path.split('/')]
    return parts[0] in agent_paths.KEPT or parts[-1].endswith('.recovery.hforge')


def ask_each_way(root, ask):
    """Every kept name asked for in every way, with nothing kept changed or added to; how many were
    refused as a person's."""
    refused = 0
    for name in (*agent_paths.KEPT, COPY):
        for way in named_as(name):
            before = held(root)
            answer = ask(str(root / way))
            after = held(root)
            assert {key: after.get(key) for key in before} == before, (way, answer.said)
            new = [key for key in after if key not in before]
            # the service's own record of who saved a file last is no file the agent named
            assert not [key for key in new if taken_as_kept(key)
                        and not key.startswith('station/last_saves')], (way, answer.said)
            assert answer.ok or answer.error['code'] != 'internal', (way, answer.said)
            refused += not answer.ok and answer.error.get('reason') == 'station_folder'
            # a log stays open, with its lock beside it, and Windows removes no open file
            if hasattr(ask, 'let_go'):
                assert ask.let_go().ok
            for key in sorted(new, reverse=True):
                (root / key).rmdir() if after[key] is None else (root / key).unlink(missing_ok=True)
    return refused


@pytest.mark.parametrize('request_', WRITES)
def test_no_request_writes_over_what_a_person_keeps(data, request_):
    ask = WRITES[request_](data)
    assert ask_each_way(data, ask) >= 40
    # the request is one that writes, where it may
    before = held(data)
    answer = ask(str(data / 'work' / 'mine'))
    assert answer.ok, answer.said
    assert set(held(data)) > set(before)


@pytest.mark.parametrize('written', [each.value for each in FORMAT.options])
def test_no_format_saved_as_writes_over_what_a_person_keeps(data, everything, written):  # noqa: F811
    formats = {each.name: each for each in exporters()}
    of = [name for name, obj in everything.items()
          if written == NATIVE.value or formats[written].handles(obj)]
    if not of:
        pytest.skip('no object here is written so')
    project = Project('Mine')
    client = _client(project)
    for name in of:
        project.add(name, everything[name])
    done = [name for name in of if client.op('save_as', object=name, format=written,
                                             path=str(data / 'work' / f'mine {name}')).ok]
    if not done:
        pytest.skip('no object here is taken so')
    assert ask_each_way(data, lambda path: client.op(
        'save_as', object=done[0], format=written, path=path)) >= 40


@pytest.mark.skipif(os.name == 'nt', reason='a link needs a right of its own there')
def test_an_ending_leads_no_agent_out_by_a_link(data, tmp_path):
    away = tmp_path / 'away.json'
    (data / 'work' / 'mine.json').symlink_to(away)
    answer = _specify('write_test_series')(data)(str(data / 'work' / 'mine'))
    assert not answer.ok and answer.error.get('reason') == 'path_outside_data_root', answer.said
    assert not away.exists()


def test_every_writer_says_where_it_writes_or_chose_the_place_itself():
    silent = set()
    for path in sorted(SOURCE.rglob('*.py')):
        for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
            if (isinstance(node, ast.Call) and not node.args
                    and ast.unparse(node.func).rsplit('.', 1)[-1] in ('asked_first', '_asked_first')):
                silent.add(path.relative_to(SOURCE).as_posix())
    # the second writes into the folder it is given, under names of its own
    assert silent == {'recipes/recipe.py', 'core/article_model.py'}
