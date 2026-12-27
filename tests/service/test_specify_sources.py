"""What a source is when it joins an event: one channel under two spellings, values in no stated
unit, a file imported twice, a source gone; and several files imported at once."""

from __future__ import annotations

import json

import numpy as np
import pytest

from hertzforge.core import environment
from hertzforge.core.data import Psd
from hertzforge.core.derivation import open_findings
from hertzforge.project import Project

from .specify_requests import done, request, state, words
from .specify_states import F, flat


def life(*objects):
    project = Project('Sources')
    for k, obj in enumerate(objects, 1):
        project.add(f'S{k}', obj)
    done(project, 'new_environment', name='Life')
    done(project, 'add_environment_event', environment='Life', event='E', kind='random',
         duration_s=60.0)
    return project


def add(project, source, **more):
    return request(project, 'add_environment_source', environment='Life', event='E',
                   source=source, source_class='field', **more)


def titled(answer, title):
    return next((each['rows'] for each in answer.views if each.get('title') == title), None)


def silent(level=1.0):
    return Psd(F, np.full((1, F.size), level), response_dof=['1Z+'])


@pytest.mark.parametrize('spelled', ['VIB Z', 'vib-z', 'VibZ', 'Vib_Z+'])
def test_one_channel_under_two_spellings_is_proposed_and_confirmed_by_a_person(spelled):
    project = life(flat(1.0, dof=['Vib_Z']), flat(2.0, dof=[spelled]))
    assert add(project, 'S1').kind == 'ok'
    answer = add(project, 'S2')
    assert titled(answer, 'Channels that may be the same') == [['S2', spelled, 'Vib_Z', 'S1']]
    assert project['S2'].response_dof == [spelled], 'nothing is merged unasked'
    done(project, 'start_derivation', environment='Life', event='E', name='R')
    if spelled != 'Vib_Z+':
        given = {'source': 'S1', 'more': 'S2', 'records': '1', 'more_records': '1', 'keep': True,
                 'derivation': 'R'}
        refusal = request(project, 'combine_sources', **given)
        assert refusal.kind == 'refused' and f'{spelled} of S2 and Vib_Z of S1' in refusal.said
        assert '`' not in refusal.said
    pairs = {'environment': 'Life', 'event': 'E', 'source': 'S2', 'by': 'A. Person',
             'pairs': f'{spelled} = Vib_Z'}
    assert request(project, 'same_channels', agent='helper', **pairs).kind != 'ok'
    done(project, 'same_channels', **pairs)
    assert project['S2'].response_dof == ['Vib_Z']
    (said,) = project['Life'].event('E')['sources'][1]['channels_named']
    assert (said['pairs'], said['by']) == ({spelled: 'Vib_Z'}, 'A. Person')
    assert not [each for each in open_findings(project, project['R'], project['Life'],
                                               project['Life'].event('E'))
                if each.kind == 'source_changed']


def test_channels_that_are_not_alike_are_not_proposed():
    project = life(flat(1.0, dof=['Vib_Z']), flat(2.0, dof=['Vib_Y']))
    add(project, 'S1')
    assert titled(add(project, 'S2'), 'Channels that may be the same') is None


def test_rename_takes_a_recorders_name():
    project = life(flat(1.0, dof=['1Z+']))
    done(project, 'rename_dof', source='S1', old='1Z+', new='Vib_X')
    assert project['S1'].response_dof == ['Vib_X']
    done(project, 'rename_dof', source='S1', old='Vib_X', new='101z')
    assert project['S1'].response_dof == ['101Z+']
    assert request(project, 'rename_dof', source='S1', old='101Z+', new='101').kind == 'refused'


def test_a_source_that_states_no_unit_is_asked_for_one():
    project = life(silent())
    answer = add(project, 'S1')
    assert answer.kind == 'refused' and 'Unit of its values' in answer.said
    assert not project['Life'].event('E')['sources']
    assert add(project, 'S1', data_unit='wibble').kind == 'refused'
    assert not project['Life'].event('E')['sources']
    assert add(project, 'S1', data_unit='g^2/Hz').kind == 'ok'
    assert project['S1'].ordinate[0, 0] == pytest.approx(9.80665 ** 2)


def test_a_unit_nobody_knows_holds_the_issue_until_it_is_stated():
    project = life(silent())
    assert add(project, 'S1', data_unit='not stated').kind == 'ok'
    done(project, 'start_derivation', environment='Life', event='E', name='R')

    def held():
        event = project['Life'].event('E')
        return [each for each in open_findings(project, project['R'], project['Life'], event)
                if each.kind == 'unit_not_stated']
    (found,) = held()
    assert found.severity == 'blocks' and not found.accepts
    project['S1'].define_units('g')
    assert not held()


def test_a_unit_typed_for_a_source_that_states_one_is_not_ignored():
    assert add(life(flat(1.0)), 'S1', data_unit='g^2/Hz').kind == 'refused'


def test_one_content_under_two_names_is_said():
    project = life(flat(1.0), flat(1.0))
    add(project, 'S1')
    assert 'imported twice' in str(add(project, 'S2').views)


def test_a_source_that_is_gone_is_one_finding_with_both_ways_out():
    project = life(flat(1.0), flat(2.0))
    add(project, 'S1')
    add(project, 'S2')
    done(project, 'start_derivation', environment='Life', event='E', name='R')
    done(project, 'combine_sources', source='S1', more='S2', records='1', more_records='1',
         keep=True, derivation='R')
    held = project['S2']
    project.remove('S2')
    found = [each for each in open_findings(project, project['R'], project['Life'],
                                            project['Life'].event('E'))
             if each.severity == 'blocks' and 'few' not in each.kind]
    assert [each.kind for each in found if 'S2' in each.finding or 'changed' in each.finding] == [
        'source_missing']
    said = next(each for each in found if each.kind == 'source_missing').action
    assert 'Import it again' in said and 'remove the source' in said
    table = request(project, 'open_findings', derivation='R').views[1]
    (row,) = [dict(zip(table['columns'], each, strict=True)) for each in table['rows']
              if 'S2 is not in the project' in each[2]]
    assert [(each['operation'], each['params']) for each in json.loads(row['Opens'])] == [
        ('project.remove_environment_source', {'environment': 'Life', 'event': 'E', 'name': 'S2'})]
    project.add('S2', held)
    assert not [each for each in open_findings(project, project['R'], project['Life'],
                                               project['Life'].event('E'))
                if each.kind == 'source_missing']


def test_several_files_are_imported_and_named_for_their_files(tmp_path):
    folder = tmp_path / 'flights'
    folder.mkdir()
    for k in (1, 2, 10):
        rows = '\n'.join(f'{t / 100:.2f},{np.sin(t) * k:.6f}' for t in range(200))
        (folder / f'Flight {k}.csv').write_text(f'Time (s),Vib_Z (g)\n{rows}\n')
    (folder / 'notes.bin').write_bytes(b'\x00\x01')
    project = Project('Files')
    answer = done(project, 'import_files', paths=str(folder))
    assert [row[1] for row in answer.views[0]['rows']] == ['Flight 1', 'Flight 2', 'Flight 10']
    assert 'notes.bin' in str(answer.views)
    names = set(project)
    assert request(project, 'import_files', paths=f'{folder}/Flight 1.csv\n{folder}/gone.csv'
                   ).kind != 'ok'
    assert set(project) == names


def listed(project):
    return project['Life'].event('E')['sources']


def test_several_objects_added_at_once_are_as_added_singly(monkeypatch):
    # a source keeps when it was added, to the second, and the two ways are compared whole
    monkeypatch.setattr(environment, 'now', lambda: '2030-06-07T08:09:10+00:00')

    def three():
        return life(silent(1.0), silent(2.0), flat(3.0))

    singly, at_once = three(), three()
    for name in ('S1', 'S2'):
        assert add(singly, name, data_unit='g^2/Hz', origin='measured').kind == 'ok'
    answer = add(at_once, 'S1', more='S2', data_unit='g^2/Hz', origin='measured')
    assert listed(at_once) == listed(singly)
    assert state(at_once)[0] == state(singly)[0], 'the objects, their units and the event'
    assert titled(answer, '2 sources added') is not None and 'S2' in words(answer)
    # each is a source of its own: one is taken out and the other stays
    done(at_once, 'remove_environment_source', environment='Life', event='E', name='S1')
    assert [each['object'] for each in listed(at_once)] == ['S2']
    # one of them that states its unit does not take the one typed for the others
    mixed = three()
    answer = add(mixed, 'S3', more='S1\nS2\nS3', data_unit='g^2/Hz')
    assert answer.kind == 'ok', answer.said
    assert [each['object'] for each in listed(mixed)] == ['S3', 'S1', 'S2']
    assert [each.get('data_unit') for each in listed(mixed)] == [None, 'g', 'g']


def test_where_one_of_several_is_refused_none_is_added_and_each_is_named():
    project = life(flat(1.0), silent(2.0), flat(3.0), flat(4.0))
    done(project, 'add_environment_source', environment='Life', event='E', source='S3',
         source_class='field')
    before = state(project)
    answer = add(project, 'S1', more='S2\nS3\nS4\nGone\nLife')
    assert answer.kind == 'refused' and state(project) == before
    for each in ('no source was added', 'S2: S2 states no unit', "S3: 'S3' is already a source",
                 "Gone: the project has no object 'Gone'", 'Life: Life is of a kind no event',
                 'Nothing is wrong with S1, S4'):
        assert each in answer.said, answer.said
    # a unit written into the first is taken back with it
    project = life(silent(1.0), flat(2.0))
    add(project, 'S2')
    before = state(project)
    assert add(project, 'S1', more='S2', data_unit='g^2/Hz').kind == 'refused'
    assert state(project) == before


def test_one_object_is_added_as_ever():
    project = life(flat(1.0), flat(2.0))
    answer = add(project, 'S1')
    assert [each.get('title') for each in answer.views if 'added' in str(each.get('title'))] == []
    assert add(project, 'S2', more='S2').kind == 'ok'
    assert [each['object'] for each in listed(project)] == ['S1', 'S2']
