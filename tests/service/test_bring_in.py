"""What an agent brings in from a file holds nothing a person did until a person confirms it,
whichever request names the file."""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

import hertzforge
from hertzforge import Project
from hertzforge.core.brought_in import acts, waits
from hertzforge.core.tailoring_policy import TailoringPolicy
from hertzforge.io import save
from hertzforge.service import agent_levels, station_saves
from hertzforge.service.server import OPERATIONS

from . import test_specify_tailor as tailor
from .specify_clients import Client
from .test_specify_brought_in import WAITING, saved, signed


@pytest.fixture(autouse=True)
def data(tmp_path, monkeypatch):
    """Where an agent may name files."""
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    return tmp_path


def stands(project):
    return project['Series'].signed('before_measuring') is not None \
        or not project['Policy'].not_standing


@pytest.fixture
def files(data):
    """Files nobody saved at this station that say what a person did, one of each kind."""
    project = signed()
    out = [saved(project, data / f'forged.{suffix}') for suffix in ('hforge', 'mat', 'h5', 'escdf')]
    out += [saved(project, data / f'{name}.hforge', name)
            for name in ('Series', 'Policy', 'Life', 'Record')]
    Client(project).do('write_test_series', series='Series', path=str(data / 'series.json'))
    # one object, as it is dragged out of a window
    save(project['Policy'], data / 'alone.hforge')
    return [*out, str(data / 'series.json'), str(data / 'alone.hforge')]


def texts(op):
    """The params of an operation a file could be named in."""
    return [param.name for param in op.params if param.type == 'string' and not param.kinds]


def test_no_operation_an_agent_may_run_lets_a_signature_in_a_file_stand(files):
    brought = set()
    for op in OPERATIONS:
        if agent_levels.OPERATIONS.get(op.id) is None:
            continue
        for param in texts(op):
            for path in files:
                agent = Client(Project('Station'), 'Helper', 3)
                agent.op(op.id.removeprefix('project.'), **{param: path})
                held = {name: obj for name, obj in agent.project.items() if acts(obj)}
                assert all(map(waits, held.values())), (op.id, param, path)
                if held:
                    brought.add(op.id)
    # the ones that do read such a file, so that the walk is seen to reach them
    assert brought >= {'project.import_files', 'project.read_test_series'}


def test_no_method_an_agent_may_ask_lets_a_signature_in_a_file_stand(files):
    brought = set()
    for method, level in agent_levels.METHODS.items():
        if level is None or method == 'op.run':
            continue
        for path in files:
            for key in ('path', 'paths', 'run', 'folder'):
                agent = Client(Project('Station'), 'Helper', 3)
                agent.ask(method, **{key: path})
                held = {name: obj for name, obj in agent.project.items() if acts(obj)}
                assert all(map(waits, held.values())), (method, key, path)
                if held:
                    brought.add(method)
    assert brought == {'project.import', 'project.open'}


@pytest.mark.parametrize('level', [1, 3])
@pytest.mark.parametrize('suffix', ['hforge', 'mat', 'h5'])
def test_import_files_holds_it_as_import_does(data, suffix, level):
    path = saved(signed(), data / f'a.{suffix}')
    agent = Client(Project('Station'), 'Helper', level)
    answer = agent.do('import_files', paths=path)
    assert WAITING in answer.said and not stands(agent.project)
    person = Client(agent.project)
    for name in ('Policy', 'Series'):
        person.do('confirm_brought_in', object=name, by='A. Person')
    assert stands(agent.project)


def test_a_person_who_imports_files_has_them_on_their_word(data):
    person = Client(Project('Station'))
    person.do('import_files', paths=saved(signed(), data / 'a.hforge'))
    assert stands(person.project)
    assert person.project['Series'].brought['by']['by'] == 'person'


def test_a_policy_an_agent_brought_in_lets_it_tailor_nothing(data):
    wide = Project('Wide')
    wide.add('Wide', TailoringPolicy('A. Person', 30.0, 1.0, 2, [], classes={
        'feasibility': {'state': 'without_person'}}))
    wide.save(data / 'wide.hforge')
    agent = Client(tailor.agreed(tailor.issued()), 'Helper', 1)
    agent.do('import_files', paths=str(data / 'wide.hforge'))
    answer = agent.op('tailor_specification', policy='Wide', derivation='Record',
                      article_model='Bracket', limits=tailor.LIMITS)
    assert not answer.ok and WAITING in answer.said


def test_a_file_of_one_object_an_agent_opens_waits(files):
    agent = Client(Project('Station'), 'Helper', 1)
    answer = agent.ask('project.open', path=files[-1])
    assert answer.ok and WAITING in answer.said
    assert all(waits(obj) for obj in agent.project.values())


def test_one_function_takes_what_a_file_holds():
    """No module of the service or of the recipes reads a project file by itself."""
    root = Path(hertzforge.__file__).parent
    reads = re.compile(r'(?<!drive_files)\.import_file\(|Project\.open\(|\bio\.load\(|native\.load\(')
    found = {path.relative_to(root).as_posix() for folder in ('service', 'recipes')
             for path in (root / folder).rglob('*.py')
             for line in path.read_text(encoding='utf-8').splitlines()
             if reads.search(line) and '`' not in line and "f'" not in line}
    # a recovery copy is a person's to restore (`tests/service/test_recovery.py`)
    assert found == {'service/bring_in.py', 'service/recovery.py'}


def test_a_file_put_in_the_place_of_a_save_is_not_recorded_as_it(data, monkeypatch):
    """What is recorded as saved here is what the save wrote."""
    forged = Path(saved(signed(), data / 'forged.hforge')).read_bytes()
    keep, path = station_saves.keep, data / 'a.hforge'

    def swapped(project, written):
        there = data / 'other'
        there.write_bytes(forged)
        os.replace(there, written)
        keep(project, written)

    monkeypatch.setattr(station_saves, 'keep', swapped)
    assert Client(signed()).ask('project.save', path=str(path)).ok
    agent = Client(Project('Station'), 'Helper', 1)
    assert agent.ask('project.open', path=str(path)).ok
    assert path.read_bytes() == forged and not stands(agent.project)


@pytest.mark.parametrize('recipe', ['specify.ready_to_issue', 'specify.tailored_in_policy'])
def test_a_recipe_judges_a_file_as_it_judges_the_file_opened(data, recipe):
    """For an agent the acts in a file wait, named or opened, unless a person saved it here."""
    project = tailor.agreed(tailor.issued())
    (name, *_rest), _views = tailor.tailored(project, policy='Policy')
    project.save(data / 'elsewhere.hforge')
    assert Client(project).ask('project.save', path=str(data / 'here.hforge')).ok

    def judged(**run):
        answer = agent.ask('recipe.run', id=recipe, version=1, parameters={'derivation': name},
                           **run)
        assert answer.ok, answer.said
        return answer.result['verdict'], [(each['criterion'], each['result'])
                                          for each in answer.result['checks']]

    said = {}
    for file in ('elsewhere', 'here'):
        path = str(data / f'{file}.hforge')
        agent = Client(Project('Station'), 'Helper', 1)
        by_name = judged(run=path)
        assert agent.ask('project.open', path=path).ok
        assert by_name == judged(), file
        said[file] = by_name[0]
    assert said['here'] == 'pass' and said['elsewhere'] != 'pass'
