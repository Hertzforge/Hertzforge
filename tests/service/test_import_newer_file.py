"""A file brought in again from where a source came from: a person is asked whether what it holds now
takes the source's place, and the stages say that a source's file changed on the disk."""

import os
import time

import numpy as np
import pytest

from hertzforge import Project
from hertzforge.core.derivation import open_findings
from hertzforge.service import projects

from . import specify_states as st
from .specify_clients import Client


def written(path, seed=0, level=1.0, rows=64):
    values = level * np.random.default_rng(seed).normal(size=rows)
    path.write_text('time,1Z+\n' + '\n'.join(
        f'{k / 256.0!r},{y!r}' for k, y in enumerate(values.tolist())))
    return str(path)


def brought(tmp_path, agent=None):
    """A client on a project with one source, brought in from a file."""
    path = written(tmp_path / 'Run 7.csv')
    project = Project('Survey')
    projects.import_file(projects.OpenProject(project), {'path': path})
    st.done(project, 'new_environment', name='Life')
    st.done(project, 'add_environment_event', environment='Life', event='Cruise', kind='random',
            duration_s=60.0)
    st.done(project, 'add_environment_source', environment='Life', event='Cruise',
            source='Run 7', source_class='field', data_unit='g')
    st.done(project, 'start_derivation', environment='Life', event='Cruise', name='Record')
    return Client(project, agent), path


def answered(client, path, **more):
    answer = client.ask('project.import', path=path, **more)
    assert answer.ok, answer.said
    return answer.result


def sources_stage(project):
    answer = st.ask(project, 'derivation_stages', derivation='Record')
    assert answer.kind == 'ok', answer.said
    return answer.said


def test_a_newer_file_asks_and_takes_the_place_of_what_came_from_it(tmp_path):
    client, path = brought(tmp_path)
    before = client.project['Run 7']
    written(tmp_path / 'Run 7.csv', seed=1, level=2.0)
    held = answered(client, path)
    assert held['added'] == [] and client.project['Run 7'] is before
    ask = held['ask']
    assert ask['param'] == 'replaces' and 'Run 7 came from Run 7.csv' in ask['question']
    assert [each['label'] for each in ask['choices']] == ['Replace It', 'Bring It In Beside']
    held = answered(client, path, replaces=ask['value'])
    project = client.project
    assert held['added'] == ['Run 7'] and [n for n in project if n.startswith('Run 7')] == ['Run 7']
    assert not np.allclose(project['Run 7'].ordinate, before.ordinate)
    assert project['Run 7'].ordinate_unit[0] == before.ordinate_unit[0], 'the unit a person stated is kept'
    assert np.ptp(project['Run 7'].ordinate) > 9.8
    (entry,) = [each for each in project.data_index if 'Run 7' in each.objects]
    assert not projects.changed_on_disk(entry)
    # what rests on it says so
    life = project['Life']
    said = open_findings(project, project['Record'], life, life.event('Cruise'))
    assert any('Run 7 changed since it was added' in each.finding for each in said)
    assert 'not kept' in ask['question'], 'nothing puts back what the project held'


def test_a_newer_file_can_come_in_beside_and_says_what_does_not_use_it(tmp_path):
    client, path = brought(tmp_path)
    written(tmp_path / 'Run 7.csv', seed=1)
    held = answered(client, path, replaces=projects.BESIDE)
    assert len(held['added']) == 1 and held['added'] != ['Run 7'] and 'Run 7' in client.project
    assert any('newer version of Run 7.csv' in note for note in held['notes'])


def test_the_same_file_again_asks_nothing(tmp_path):
    client, path = brought(tmp_path)
    os.utime(path, (time.time() + 60, time.time() + 60))        # touched, and as it was
    assert 'ask' not in answered(client, path)


def test_an_agent_is_told_and_does_not_replace(tmp_path, monkeypatch):
    # an agent names files of the data folder alone
    monkeypatch.setenv('HERTZFORGE_DATA_ROOT', str(tmp_path))
    client, path = brought(tmp_path, agent='helper')
    written(tmp_path / 'Run 7.csv', seed=1)
    refused = client.ask('project.import', path=path, replaces=projects.REPLACE)
    assert not refused.ok and "a person's to say" in refused.said
    held = answered(client, path)
    assert 'ask' not in held and any('newer version' in note for note in held['notes'])


@pytest.mark.parametrize('rows', [64, 80])
def test_the_stages_say_a_source_file_changed_on_disk(tmp_path, rows):
    client, path = brought(tmp_path)
    assert 'has changed on disk' not in sources_stage(client.project)
    written(tmp_path / 'Run 7.csv', seed=1, rows=rows)
    said = sources_stage(client.project)
    assert 'The file of Run 7 has changed on disk' in said and path in said


def test_a_file_that_is_not_newer_is_not_read(tmp_path, monkeypatch):
    client, path = brought(tmp_path)
    (entry,) = client.project.data_index
    monkeypatch.setattr('hertzforge.core.data_index.digest',
                        lambda *_a, **_k: pytest.fail('the file was read'))
    os.utime(path, (time.time() - 60, time.time() - 60))
    assert not projects.changed_on_disk(entry)
