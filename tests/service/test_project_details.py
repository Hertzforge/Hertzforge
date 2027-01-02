"""A new project with its details and its own file (`project.new`), the details later
(`project.set_details`), and what a list of recent files is (`project.describe`)."""

from __future__ import annotations

import asyncio
import os
import sys

import pytest

from hertzforge import Project
from hertzforge.service import agent_levels, project_files, projects
from hertzforge.service.protocol import ProtocolError

from .specify_clients import Client
from .test_projects import CORPUS, _exchange

GIVEN = {'article': 'Bracket', 'part_number': '123-4', 'operator': 'A. Tester'}


def test_a_new_project_with_a_file_is_written_at_once(tmp_path, validate):
    path = str(tmp_path / 'made' / 'here' / 'bench')
    (new,), (opened,) = asyncio.run(_exchange([
        ('project.new', {'title': 'Bracket Qual', 'details': GIVEN, 'units': 'in-slinch-lbf-s',
                         'path': path}),
        ('project.open', {'path': path + '.hforge'})]))
    said = new['result']['project']
    validate(said, 'project')
    assert (said['title'], said['file'], said['modified'], said['units']) == (
        'Bracket Qual', path + '.hforge', False, 'in-slinch-lbf-s')
    assert said['details'] == {**GIVEN, 'serial_number': '', 'notes': '',
                               'article_said': 'Bracket, part number 123-4'}
    assert opened['result']['project']['details'] == said['details']


def test_a_folder_names_the_file_for_the_title(tmp_path):
    state = project_files.new({'title': 'Qual: 1/2', 'folder': str(tmp_path / 'jobs')})
    assert state.project.file == str(tmp_path / 'jobs' / 'Qual- 1-2.hforge')
    assert os.path.isfile(state.project.file)
    assert project_files.new({'path': str(tmp_path / 'Wing.hforge')}).project.name == 'Wing'


def test_the_unit_system_of_the_page_is_kept_where_none_is_named(tmp_path):
    state = project_files.new({'title': 'T', 'folder': str(tmp_path)}, 'mm-kg-N-s')
    assert Project.open(state.project.file).display_units == 'mm-kg-N-s'


def test_a_file_that_is_there_is_never_written_over(tmp_path):
    there = tmp_path / 'Bench.hforge'
    there.write_bytes(b'mine')
    first, refusal, still = (got[-1] for got in asyncio.run(_exchange([
        ('project.new', {'title': 'Open Now'}),
        ('project.new', {'title': 'Bench', 'folder': str(tmp_path)}),
        ('project.retitle', {'title': 'Open Now'})])))
    assert 'result' in first and 'result' not in refusal
    assert refusal['error']['reason'] == 'file_exists'
    assert refusal['error']['detail'] == {'path': str(there)}
    assert there.read_bytes() == b'mine'
    assert still['result']['project']['title'] == 'Open Now'


@pytest.mark.skipif(sys.platform == 'win32' or not hasattr(os, 'geteuid') or os.geteuid() == 0,
                    reason='needs a folder this user may not write in')
def test_a_place_that_cannot_be_written_is_refused_and_leaves_nothing(tmp_path):
    shut = tmp_path / 'shut'
    shut.mkdir()
    shut.chmod(0o500)
    try:
        for given in ({'folder': str(shut)}, {'folder': str(shut / 'a' / 'b')}):
            with pytest.raises(ProtocolError, match='could not be written in .*Choose another'):
                project_files.new({'title': 'Bench', **given})
        assert os.listdir(shut) == []
    finally:
        shut.chmod(0o700)
    # a file where a folder would have to be
    (tmp_path / 'file').write_text('x')
    with pytest.raises(ProtocolError, match='could not be written'):
        project_files.new({'title': 'Bench', 'folder': str(tmp_path / 'file' / 'a')})


@pytest.mark.parametrize('title', ['N' * 300, 'N' * 249])
def test_a_name_too_long_for_the_disk_says_the_name_is(tmp_path, title):
    with pytest.raises(ProtocolError, match='is too long for this disk. Give the project a shorter '
                                            'name') as said:
        project_files.new({'title': title, 'folder': str(tmp_path / 'made')})
    assert said.value.reason == 'name_too_long'
    assert os.listdir(tmp_path) == []


def test_folders_made_for_a_save_that_failed_are_taken_away(tmp_path, monkeypatch):
    def full(*_args, **_kwargs):
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(Project, 'save', full)
    with pytest.raises(ProtocolError, match='No space left on device'):
        project_files.new({'title': 'Bench', 'folder': str(tmp_path / 'a' / 'b')})
    assert os.listdir(tmp_path) == []


@pytest.mark.parametrize('params, match', [
    ({'title': 'T', 'path': '/x', 'folder': '/y'}, 'not both'),
    ({'title': 'T', 'details': {'weight': '3'}}, 'no detail'),
    ({'title': 'T', 'details': {'article': 3}}, 'is text'),
    ({'title': 'T', 'details': []}, 'is an object'),
    ({'title': 'T', 'units': 'furlongs'}, 'no unit system'),
    ({'title': 'T', 'folder': ' '}, 'is a place')])
def test_what_is_not_a_new_project_is_refused(params, match):
    with pytest.raises(ProtocolError, match=match):
        project_files.new(params)


def test_details_are_changed_and_said_in_the_summary(validate):
    state = project_files.new({'title': 'T', 'details': GIVEN})
    project_files.set_details(state, {'details': dict(GIVEN)})
    assert not state.modified                     # nothing was changed
    project_files.set_details(state, {'details': {'operator': '', 'notes': 'a\nb'}})
    said = projects.summary(state)
    validate(said, 'project')
    assert state.modified
    assert (said['details']['operator'], said['details']['notes'],
            said['details']['article']) == ('', 'a\nb', 'Bracket')
    project_files.set_details(state, {'units': 'in-slinch-lbf-s'})
    assert projects.summary(state)['units'] == 'in-slinch-lbf-s'


def test_recent_files_are_described_without_being_loaded(tmp_path, validate, monkeypatch):
    path = project_files.new({'title': 'Bracket Qual', 'folder': str(tmp_path)}).project.file
    damaged = tmp_path / 'damaged.hforge'
    damaged.write_bytes(b'\x89HDF\r\n\x1a\n' + b'\0' * 50)
    monkeypatch.setattr('hertzforge.io.native.load_from',
                        lambda *_a, **_k: pytest.fail('a described file was loaded'))
    old = str(CORPUS / 'schema1.hforge')
    answer = project_files.describe({'paths': [path, str(tmp_path / 'gone.hforge'),
                                               str(damaged), old]})
    validate(answer, 'projectDescribeResult')
    mine, gone, broken, older = answer['files']
    assert (mine['title'], mine['exists'], mine['runs'], mine['problem']) == (
        'Bracket Qual', True, 0, '')
    assert mine['changed_unix'] == os.path.getmtime(path)
    assert (gone['exists'], gone['title'], gone['problem']) == (
        False, None, 'The file is not there.')
    assert broken['exists'] and 'cannot be read' in broken['problem']
    assert older['exists'] and older['problem'] == '' and older['tests'] is None


@pytest.mark.parametrize('name, held, words', [
    ('empty.hforge', b'', 'The file is empty.'),
    ('empty.unv', b'', 'The file is empty.'),
    ('words.hforge', b'Some notes', 'it is not a Hertzforge file, though its name ends in .hforge'),
    ('picture.PNG', b'\x89PNG\r\n', 'This is not a project. Its kind: PNG image (.png).'),
    ('folder', None, 'This is a folder, and no control run recorded it.')])
def test_what_is_no_project_says_what_it_is(tmp_path, validate, name, held, words):
    path = tmp_path / name
    if held is None:
        path.mkdir()
    else:
        path.write_bytes(held)
    answer = project_files.describe({'paths': [str(path)]})
    validate(answer, 'projectDescribeResult')
    said, = answer['files']
    assert words in said['problem'] and said['exists'] and said['title'] is None


def test_a_file_hertzforge_did_not_write_says_so(tmp_path):
    import h5py

    with h5py.File(tmp_path / 'other.hforge', 'w') as f:
        f['x'] = 1
    said, = project_files.describe({'paths': [str(tmp_path / 'other.hforge')]})['files']
    assert 'it holds nothing Hertzforge wrote' in said['problem']


def test_a_file_of_many_objects_is_described_without_going_through_them(tmp_path):
    import h5py

    from hertzforge.core.test_setup import TestSetup
    from hertzforge.io import native

    project = Project('Many')
    for k in range(native.MOST_GLANCED + 1):
        project.add(f'S{k}', TestSetup('random', {'k': k}))
    project.new_test('random')
    path = project.save(str(tmp_path / 'many.hforge'))
    assert native.glance(path) == {'title': 'Many', 'id': None, 'runs': 0, 'tests': 1}
    # one an earlier build saved does not say, and it is not gone through to find out
    with h5py.File(path, 'r+') as f:
        del f.attrs[native.COUNTS]
        for group in f['objects'].values():
            del group.attrs['kind']
    assert native.glance(path) == {'title': 'Many', 'id': None, 'runs': None, 'tests': 1}


def test_a_format_a_project_is_not_kept_in_is_refused_in_words(tmp_path):
    answer, = (got[-1] for got in asyncio.run(_exchange([
        ('project.new', {'title': 'T', 'path': str(tmp_path / 'old.vdyn')})])))
    assert answer['error']['code'] != 'internal'
    assert 'Hertzforge saves .hforge files' in answer['error']['message']
    assert os.listdir(tmp_path) == []


def test_a_file_that_comes_to_be_there_meanwhile_is_not_written_over(tmp_path, monkeypatch):
    made = project_files._made

    def and_another(folder):
        out = made(folder)
        (tmp_path / 'Bench.hforge').write_bytes(b'theirs')
        return out
    monkeypatch.setattr(project_files, '_made', and_another)
    with pytest.raises(ProtocolError, match='already has a file named'):
        project_files.new({'title': 'Bench', 'folder': str(tmp_path)})
    assert (tmp_path / 'Bench.hforge').read_bytes() == b'theirs'


def test_of_two_that_ask_for_one_file_at_once_one_has_it(tmp_path):
    from concurrent.futures import ThreadPoolExecutor

    def ask(k):
        try:
            return project_files.new({'title': f'P{k}', 'path': str(tmp_path / 'one')}).project.name
        except ProtocolError as error:
            return error.reason
    with ThreadPoolExecutor(8) as pool:
        got = sorted(pool.map(ask, range(8)))
    assert got.count('file_exists') == 7
    assert Project.open(str(tmp_path / 'one.hforge')).name in got


def test_too_many_files_or_none_are_refused():
    for paths in (None, 'a', [''], ['a'] * (project_files.MOST_DESCRIBED + 1)):
        with pytest.raises(ProtocolError):
            project_files.describe({'paths': paths})


def test_an_agent_needs_prepare_to_write_a_new_project_file(tmp_path, monkeypatch):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    assert agent_levels.level_of('project.new', {'title': 'T'}) == agent_levels.PLAN
    for key in ('path', 'folder'):
        assert agent_levels.level_of('project.new', {key: 'x'}) == agent_levels.PREPARE
    outside = Client(Project('T'), 'Helper').ask('project.new', title='T', folder='/usr/nowhere')
    assert not outside.ok


@pytest.mark.parametrize('stops', [RuntimeError, KeyboardInterrupt, ValueError])
def test_a_new_project_that_fails_in_any_way_leaves_no_file_and_no_folder(tmp_path, monkeypatch, stops):
    def fails(*_args, **_how):
        raise stops('stopped')

    monkeypatch.setattr(projects, 'save', fails)
    with pytest.raises(stops):
        project_files.new({'title': 'New', 'path': str(tmp_path / 'made' / 'New')})
    assert not os.listdir(tmp_path)
