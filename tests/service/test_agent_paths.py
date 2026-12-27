"""What an agent client may not name in the data folder: whatever a person did or set at the
station."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from hertzforge import Project
from hertzforge.service import agent_levels, agent_paths
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import OPERATIONS

from . import specify_states
from .specify_clients import Client

ROOT = Path(__file__).resolve().parents[2]

#: names in the data folder that hold nothing a person did or set: what runs recorded and what
#: requests made of them; a test series' record is read by `project.series_report`, an agent's too,
#: and refused once it was edited
OPEN = {'drives', 'mimo_twr_references', 'snapshots', 'sequences', 'series', 'simulate'}


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path / 'data'))
    (tmp_path / 'data').mkdir()
    return tmp_path / 'data'


def test_every_name_kept_in_the_data_folder_is_in_one_of_the_two_lists():
    from hertzforge.io import drive_convert

    constants = {**vars(agent_paths), **vars(drive_convert)}
    named = set()
    for path in (ROOT / 'src' / 'hertzforge').rglob('*.py'):
        for one in re.findall(r"data_root\(\)\)?(?:,| /) (\w+|'[^']+')", path.read_text('utf-8')):
            named.add(one.strip("'") if one.startswith("'") else constants[one])
    for path in (ROOT / 'crates').glob('*/src/**/*.rs'):
        named |= {one.split('/')[0] for one in
                  re.findall(r'data_root\.join\("([^"]+)"\)', path.read_text('utf-8'))}
        # a folder of the data folder a module names by a constant: the register of holds
        if path.name == 'holds.rs':
            named |= set(re.findall(r'const FOLDER: &str = "([^"]+)"', path.read_text('utf-8')))
    assert {'station', 'recovery', 'recipes', 'report_templates', 'calibration',
            'model_holds'} <= named
    assert named <= set(agent_paths.KEPT) | OPEN, named - set(agent_paths.KEPT) - OPEN


@pytest.mark.parametrize('name', [*agent_paths.KEPT, 'work/Bracket.0a1b2c3d.recovery.hforge',
                                  'RECOVERY', 'simulate/calibration', 'model_holds',
                                  'simulate/model_holds'])
def test_an_agent_names_nothing_in_what_a_person_keeps(data, name):
    for path in (data / name, data / name / 'x.json'):
        if path.name == 'x.json' and '.' in name:
            continue
        with pytest.raises(ProtocolError) as refusal:
            agent_paths.check('tables.save', {'path': str(path)})
        assert refusal.value.reason == 'station_folder', path
        assert 'no agent client may name' in str(refusal.value)
        assert not Client(Project('Bracket'), 'Helper').ask('project.save', path=str(path)).ok


#: characters no file name holds, a NUL and half of a pair: one no text can be written with, and
#: one Python would write as a byte
NOT_IN_A_NAME = ('\0', '\ud800', '\udc80')
#: what is not asked of the service here: it is answered over the wire, or ends the connection
ASKED = sorted(set(agent_levels.METHODS) - {'op.run'})


def refused_in_words(answer, member):
    assert not answer.ok, answer.said
    assert answer.error['code'] != 'internal' and answer.error['reason'] == 'path_not_valid', (
        answer.said)
    assert answer.error['detail']['param'] == member
    answer.said.encode('utf-8')


@pytest.mark.parametrize('character', NOT_IN_A_NAME, ids=ascii)
def test_no_operation_takes_from_an_agent_a_path_no_file_can_have(data, character):
    agent = Client(Project('Bracket'), 'Helper')
    asked = 0
    for op in OPERATIONS:
        level = agent_levels.OPERATIONS.get(op.id)
        for param in op.params:
            if param.kinds or level is None or level > 3:
                continue
            bad = str(data / f'a{character}b.csv')
            refused_in_words(agent.ask('op.run', op=op.id, params={param.name: bad}),
                             f'params.{param.name}')
            asked += 1
    assert asked > 500
    assert not list(data.iterdir())


@pytest.mark.parametrize('character', NOT_IN_A_NAME, ids=ascii)
@pytest.mark.parametrize('method', ASKED)
def test_no_request_takes_from_an_agent_a_path_no_file_can_have(data, character, method):
    if agent_levels.METHODS[method] is None or agent_levels.METHODS[method] > 3:
        pytest.skip('no agent asks it')
    agent = Client(Project('Bracket'), 'Helper')
    for given, member in (({'path': str(data / f'a{character}b')}, 'path'),
                          ({'folder': f'a{character}b'}, 'folder'),
                          ({'files': [{'at': f'/a{character}b'}]}, 'files[0].at')):
        refused_in_words(agent.ask(method, **given), member)


@pytest.mark.parametrize('who', [None, 'Helper'])
def test_a_request_with_half_a_character_in_it_is_answered(who):
    for params in ({'specification': 'a\ud800b'}, {'a\ud800b': 'B'}):
        answer = Client(Project('Bracket'), who).ask('op.run', op='project.add_margin',
                                                     params=params)
        assert not answer.ok and '\\ud800' in str(answer.error), answer.said


def test_the_rest_of_the_data_folder_is_an_agents_to_name(data):
    agent_paths.check('tables.save', {'path': str(data / 'work' / 'stations.csv')})
    agent_paths.check('tables.save', {'path': str(data / 'runs' / 'station' / 'a.csv')})
    agent_paths.check('runs.list', {'folder': str(data)})


#: params whose name or label speaks of a file and that name none
NO_PATH = {('project.unindex_file', 'file'): 'a name in the data index'}


def test_every_param_that_speaks_of_a_file_is_declared_a_path():
    """The guard goes by the declaration, so one left out would be held to less."""
    from hertzforge.service.server import OPERATIONS

    speaks = re.compile(r'\b(?:path|file|folder|directory|ledger)s?\b', re.IGNORECASE)
    left_out = {(op.id, param.name) for op in OPERATIONS for param in op.params
                if param.type == 'string' and not param.path
                and (param.name in agent_paths.PATH_KEYS
                     or speaks.search(f'{param.name.replace("_", " ")} {param.label}'))}
    assert left_out == set(NO_PATH)


def test_a_param_called_target_is_a_path_only_where_it_is_one(data):
    """Preview Lab Test's names a specification, Truncate Rattlesnake File's a file to write, and
    a run log's an entry."""
    agent = Client(Project('Paths'), 'Helper', agent_levels.PREPARE)
    project, given = specify_states.request('preview_lab_test', data / 'x.bin')
    lab = Client(project, 'Helper', agent_levels.OBSERVE).op('preview_lab_test', **given)
    assert given['target'] and lab.ok, lab.said
    for op, given in (('truncate_rattlesnake_file', {'target': '/elsewhere/copy.nc4'}),
                      ('truncate_rattlesnake_file', {'target': 'copy.nc4'}),
                      ('import_article_model', {'path': str(data / 'model'),
                                                'ledger_path': 'ledger.json'}),
                      ('reports_from_runs', {'geometry': 'geometry.unv'})):
        answer = agent.op(op, **given)
        assert not answer.ok and answer.error['reason'] == 'path_outside_data_root', answer.said
    agent_paths.check('runlog.form', {'form': 'correct', 'target': '3'})
