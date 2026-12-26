"""An agent writes over a person's project file by another spelling of its path."""

from __future__ import annotations

import os
import unicodedata

import pytest

from hertzforge import Project
from hertzforge.service import station_saves

from .specify_clients import Client
from .test_station_saves import saved


@pytest.mark.parametrize('spelled', ['as it is', 'capitals', 'decomposed', 'folder'])
def test_an_agent_is_refused_a_persons_file_however_it_is_spelled(tmp_path, monkeypatch, spelled):
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    (tmp_path / 'Runs').mkdir()
    held = saved(Project('Plain'), tmp_path / 'Runs' / 'Café.hforge', agent=None)
    station_saves.OPEN.clear()
    name = {'as it is': 'Runs/Café.hforge', 'capitals': 'Runs/CAFÉ.hforge',
            'decomposed': unicodedata.normalize('NFD', 'Runs/Café.hforge'),
            'folder': 'RUNS/Café.hforge'}[spelled]
    path = tmp_path / name
    if not (path.exists() and os.path.samefile(path, held)):
        pytest.skip('this disk keeps the two spellings as two files')
    was = held.read_bytes()
    answer = Client(Project('Agent'), 'Helper').ask('project.save', path=str(path), overwrite=True)
    assert held.read_bytes() == was, "the person's file was written over"
    assert not answer.ok and answer.error['reason'] == 'persons_file'
