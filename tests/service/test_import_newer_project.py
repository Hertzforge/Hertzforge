"""A project file imported again after it changed (`project.import`, `replaces`): each object takes the place of the one that is the same in the file, by what the file
calls it, and none the place of another of its kind."""

from __future__ import annotations

import pytest

from hertzforge import Project
from hertzforge.core import project_tests
from hertzforge.service import projects

from .specify_clients import Client


def contents(project):
    return {name: project_tests.content(obj) for name, obj in project.items()}


@pytest.fixture
def file(tmp_path):
    """A project file with three setups, and the project it was imported into."""
    from hertzforge.core.test_setup import TestSetup

    source = Project('Source')
    for level, name in enumerate(('Low', 'Middle', 'High')):
        source.add(name, TestSetup('random', {'level': level}))
    path = str(tmp_path / 'source.hforge')
    source.save(path)
    held = Project('Bench')                 # one with nothing in it would be the file opened
    held.new_geometry('Kept')
    client = Client(held)
    client.ask('project.import', path=path)
    return client, path


def newer(path, change):
    source = Project.open(path)
    change(source)
    source.save(path)
    return contents(source)


def raised(source):
    for name in list(source):
        source[name] = type(source[name])('random', {'level': source[name].config['level'] + 10})


def test_one_that_was_removed_leaves_its_place_to_no_other(file):
    client, path = file
    project = client.project
    project.remove('Low')
    now = newer(path, raised)
    client.ask('project.import', path=path, replaces=projects.REPLACE)
    held = contents(project)
    assert held['Middle'] == now['Middle'] and held['High'] == now['High']
    assert held['Low'] == now['Low']            # the import is of the whole file


def test_one_renamed_is_known_by_what_the_file_calls_it(file, tmp_path):
    client, path = file
    project = client.project
    kept = contents(project)['Kept']
    project.rename('Low', 'Mine')
    project.rename('Middle', 'Low')
    project.save(tmp_path / 'held.hforge')
    client.ask('project.open', path=str(tmp_path / 'held.hforge'))
    project = client.project
    now = newer(path, raised)
    client.ask('project.import', path=path, replaces=projects.REPLACE)
    assert contents(project) == {'Kept': kept, 'Mine': now['Low'], 'Low': now['Middle'], 'High': now['High']}


def test_one_new_in_the_file_comes_in_as_itself(file):
    client, path = file
    project = client.project
    project.rename('Low', 'Mine')
    held = contents(project)

    def change(source):
        source.add('Another', type(source['Low'])('random', {'level': 99}))
        source.remove('Low')
    now = newer(path, change)
    client.ask('project.import', path=path, replaces=projects.REPLACE)
    assert contents(project) == {**held, 'Another': now['Another']}
