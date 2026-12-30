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
