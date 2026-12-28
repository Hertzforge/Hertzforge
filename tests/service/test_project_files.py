"""What a project's file says of the project: what a format does not hold is asked and said, the
units it was shown in come back, an import is named for its file, says when the file came in
before, and is refused without the path of this service's copy."""

import asyncio
import copy
import shutil
from pathlib import Path

import numpy as np
import pytest

import hertzforge as hz
from hertzforge.core.data import TimeHistory
from hertzforge.core.environment import Environment, content_hash
from hertzforge.core.runs import RunIdentity
from hertzforge.io import import_file, matlab, run_convert
from hertzforge.service import acting, projects
from hertzforge.service.protocol import ProtocolError
from hertzforge.service.server import Connection, Service

PLATE = Path(__file__).resolve().parents[2] / 'testdata' / 'plate'


def history(seed=0, count=1, **more):
    values = np.random.default_rng(seed).normal(size=(count, 64))
    return TimeHistory(np.arange(64) / 256.0, values,
                       response_dof=[f'{k + 1}Z+' for k in range(count)],
                       ordinate_dim='acceleration', **more)


def text_file(folder, name='Run 7.csv', seed=0):
    held = history(seed)
    path = folder / name
    path.write_text('time,1Z+\n' + '\n'.join(
        f'{t!r},{y!r}' for t, y in zip(held.abscissa.tolist(), held.ordinate[0].tolist(),
                                       strict=True)))
    return str(path)


def imported(folder, **more):
    return projects.import_file(None, {'path': text_file(folder, **more)})


# ---- what a format does not hold ------------------------------------------------------------


@pytest.mark.parametrize('suffix', ['.mat', '.h5', '.hdf5', '.escdf'])
def test_a_save_to_a_format_that_holds_less_says_what_and_asks(tmp_path, suffix):
    state, _ = imported(tmp_path)
    target = tmp_path / f'survey{suffix}'
    with pytest.raises(ProtocolError) as asked:
        projects.save(state, {'path': str(target)})
    assert asked.value.reason == 'format_leaves_out' and not target.exists()
    assert state.modified
    (left,) = asked.value.detail['left_out']
    assert 'data index' in left and '1 file' in left and left in asked.value.message
    assert asked.value.detail['choices'] == ['save_as', 'leave_out']
    projects.save(state, {'path': str(target), 'leave_out': True})
    assert target.exists() and any(left in note for note in state.project.file_notes)
    # the same is not asked twice, and is said each time
    projects.save(state, {'path': str(target), 'overwrite': True})
    assert any(left in note for note in state.project.file_notes)
    # something else to leave out is
    projects.import_file(state, {'path': text_file(tmp_path, 'Run 8.csv', 1)})
    with pytest.raises(ProtocolError, match='2 files'):
        projects.save(state, {'path': str(target)})


def test_what_is_left_out_names_mappings_and_objects_not_at_hand():
    project = hz.Project('Survey', {'Run': history()})
    assert project.left_out_of('x.mat') == project.left_out_of('x.hforge') == []
    project.projections[('A', 'B')] = {'source': 'A', 'distance': None}
    project.unresolved['Long Run'] = object()
    said = project.left_out_of('x.h5')
    assert '1 DOF mapping between shape sets' in said[0] and 'Long Run' in said[1]
    assert project.left_out_of('x.hforge') == []


def test_a_format_that_holds_everything_asks_nothing(tmp_path):
    state = projects.OpenProject(hz.Project('Survey', {'Run': history()}))
    projects.save(state, {'path': str(tmp_path / 'survey.mat')})
    assert state.project.file_notes == []
    state, _ = imported(tmp_path)
    projects.save(state, {'path': str(tmp_path / 'survey.hforge')})
    assert state.project.file_notes == []


def test_a_script_that_saves_less_is_told(tmp_path):
    state, _ = imported(tmp_path)
    with pytest.warns(UserWarning, match='does not hold the data index'):
        state.project.save(tmp_path / 'survey.mat')


# ---- one object in a .mat file --------------------------------------------------------------


def test_one_object_saved_as_mat_keeps_its_identity_whatever_the_file_is_called(tmp_path):
    for held in (history(), history(1)):
        plain, named = tmp_path / 'plain.mat', tmp_path / 'Run 3 Z axis -6 dB.mat'
        matlab.save(held, plain)
        matlab.save(held, named)
        read = [import_file(path) for path in (plain, named)]
        assert [each.run_identity for each in read] == [None, None]
        assert {content_hash(each) for each in read} == {content_hash(held)}
    held.run_identity = RunIdentity(run='9', axis='X', sources=(('axis', 'entered'), ('run', 'entered')))
    matlab.save(held, named)
    assert import_file(named).run_identity == held.run_identity


def test_another_programs_file_is_still_read_by_its_name(tmp_path):
    from scipy.io import savemat

    matlab.save(history(), tmp_path / 'own.mat')
    from hertzforge.io.mat5 import loadmat

    fields = {key: value for key, value in loadmat(tmp_path / 'own.mat').items()
              if not key.startswith('__') and key != 'hertzforge_schema'}
    assert not matlab.written_here(tmp_path / 'none.mat')
    path = tmp_path / 'Run 3 Z axis.mat'
    savemat(path, fields)
    assert matlab.written_here(tmp_path / 'own.mat') and not matlab.written_here(path)


# ---- the units a project was shown in, and an environment's title ----------------------------


@pytest.mark.parametrize('suffix', ['.hforge', '.mat', '.h5'])
def test_a_project_comes_back_in_the_units_it_was_saved_in(tmp_path, suffix):
    from hertzforge.service import display_units

    state = projects.OpenProject(hz.Project('Survey', {'Run': history()}))
    assert projects.summary(state)['units'] is None
    other = next(each for each in display_units.systems() if each != display_units.START)
    path = projects.save(state, {'path': str(tmp_path / f'survey{suffix}')}, other)
    opened = projects.open_file({'path': path})
    assert projects.summary(opened)['units'] == other
    assert content_hash(opened.project['Run']) == content_hash(state.project['Run'])


def test_the_units_kept_are_those_of_the_page_that_saves_and_not_an_agents(tmp_path):
    from hertzforge.service import display_units

    service = Service()
    connection = Connection(service, None)
    first, second = display_units.systems()[:2]

    async def go():
        connection.units_request({'name': second})
        answer = await connection.project_request('project.save',
                                                  {'path': str(tmp_path / 'a.hforge')})
        assert answer['project']['units'] == second
        opened = await connection.project_request('project.open',
                                                  {'path': str(tmp_path / 'a.hforge')})
        assert opened['project']['units'] == second

    try:
        connection.project = projects.OpenProject(hz.Project('Survey', {'Run': history()}))
        asyncio.run(go())
    finally:
        service.close()
    state = projects.open_file({'path': str(tmp_path / 'a.hforge')})
    # a person saved the file, so an agent saves another
    acting.running_as(acting.Agent('Helper', 3), projects.save, state,
                      {'path': str(tmp_path / 'a, by Helper.hforge')}, first)
    assert projects.summary(state)['units'] == second


def test_the_summary_says_an_environments_title():
    state = projects.OpenProject(hz.Project('Survey', {'Life': Environment('Bracket, Flight')}))
    (entry,) = projects.summary(state)['objects']
    assert entry['title'] == 'Bracket, Flight'


# ---- what an import is called, a file brought in twice, and what a refusal shows -------------


def test_an_import_is_named_for_its_file(tmp_path):
    state, added = imported(tmp_path)
    assert added == ['Run 7']
    _state, more = projects.import_file(state, {'path': text_file(tmp_path, 'Run 8.csv', 1)})
    assert more == ['Run 8']
    again = hz.Project('Script')
    lines = [line for line in state.project.journal if line.startswith('project.import_file')]
    for line in lines:
        exec(line, {'project': again})  # noqa: S102 - the journal is what a script runs
    assert list(again) == ['Run 7', 'Run 8']


def test_one_of_several_has_the_files_name_only_where_the_kind_is_taken():
    """The group is named for the file; a second run's objects are told from the first's by name."""
    path = str(PLATE / 'modal.nc4')
    state, first = projects.import_file(None, {'path': path})
    assert 'Time History' in first and 'Channel Table' in first
    _state, second = projects.import_file(state, {'path': path})
    assert 'modal Time History' in second and 'modal Channel Table' in second
    assert not any('(2)' in name for name in state.project)
    each = hz.Project('Each').import_file(path, named_for_file='each')
    assert all(name.startswith('modal ') for name in each)


def test_an_object_opened_alone_is_named_for_its_file(tmp_path):
    from hertzforge.io import save

    save(history(), tmp_path / 'Mount.hforge')
    opened = projects.open_file({'path': str(tmp_path / 'Mount.hforge')})
    assert list(opened.project) == ['Mount']


def test_what_two_runs_hold_alike_is_not_said_to_be_brought_in_twice():
    from hertzforge.core.run_record import RunRecord

    project = hz.Project('Runs', {
        'inputs': history(), 'Run 1': RunRecord({'run_uid': 'a', 'run_id': 'Run 1'}, {}, {}),
        'inputs (2)': history(), 'Run 2': RunRecord({'run_uid': 'b', 'run_id': 'Run 2'}, {}, {}),
        'Typed': history()})
    project.object_groups = [{'title': '', 'role': '', 'members': each} for each in (
        ['inputs', 'Run 1'], ['inputs (2)', 'Run 2'])]
    assert projects.again_notes(project, ['inputs (2)', 'Run 2']) == []
    # a file beside them that is the same data still is
    (said,) = projects.again_notes(project, ['Typed'])
    assert 'holds exactly what' in said


def test_an_import_says_when_the_file_came_in_before(tmp_path):
    state, _ = imported(tmp_path)
    assert projects.again_notes(state.project, ['Run 7']) == []
    _state, added = imported_again(state, tmp_path / 'Run 7.csv')
    (said,) = projects.again_notes(state.project, added)
    assert 'the same file' in said and 'Run 7' in said
    # a copy under another name is the same file
    copy = tmp_path / 'Copy.csv'
    copy.write_bytes((tmp_path / 'Run 7.csv').read_bytes())
    _state, added = imported_again(state, copy)
    (said,) = projects.again_notes(state.project, added)
    assert said.startswith('Copy.csv: the same file') and 'Run 7' in said
    # a third says the same of itself, not a longer list: the shell folds them into one line
    third = tmp_path / 'Third.csv'
    third.write_bytes(copy.read_bytes())
    _state, added = imported_again(state, third)
    (again,) = projects.again_notes(state.project, added)
    assert again.partition(': ')[2] == said.partition(': ')[2]
    # another file with the same values is said to hold the same data
    imported_again(state, text_file(tmp_path, 'Mount.csv', 5))
    other = tmp_path / 'Spaced.csv'
    other.write_bytes((tmp_path / 'Mount.csv').read_bytes() + b'\n')
    _state, added = imported_again(state, other)
    (said,) = projects.again_notes(state.project, added)
    assert said.startswith('Spaced holds exactly what Mount holds')


def test_two_runs_are_not_one_file_brought_in_twice(tmp_path):
    golden = PLATE.parents[1] / 'schema' / 'golden' / 'runs' / 'random'
    folder = tmp_path / 'random'
    shutil.copytree(golden, folder)
    record = hz.Project.open(run_convert.convert(str(folder)).path)['Run Record']
    project = hz.Project()
    for number in ('', ' (2)'):
        project.add(f'inputs{number}', history())
        project.add(f'Run Record{number}', copy.deepcopy(record))
        project.object_groups.append({'name': f'Run{number}', 'members': [f'inputs{number}',
                                                                      f'Run Record{number}']})
    assert projects.again_notes(project, ['inputs (2)', 'Run Record (2)']) == []


def test_what_a_derivation_made_unchanged_is_not_taken_for_a_second_import():
    from hertzforge.core.derivation import DerivationRecord
    from hertzforge.service.ops_specify_names import twin_of

    project = hz.Project()
    project.add('Climb', history())
    project.add('Climb Screened', history())
    assert twin_of(project, 'Climb') == 'Climb Screened'
    project.add('Record', DerivationRecord('Life', 'Ascent'))
    project.append_step('Record', 'screen', 'project.screen_data', {}, {},
                        ['Climb'], ['Climb Screened'])
    assert twin_of(project, 'Climb') == ''


def imported_again(state, path):
    return projects.import_file(state, {'path': str(path)})


def test_a_channel_table_like_another_is_not_said_to_be_brought_in_twice():
    from hertzforge.core.channel_table import ChannelTable

    project = hz.Project('Runs')
    for name in ('Channel Table', 'Channel Table (2)'):
        project[name] = ChannelTable({'channel': [1], 'node': ['101'], 'direction': ['Z+'], 'unit': ['g']})
    assert projects.again_notes(project, ['Channel Table (2)']) == []


def test_what_an_import_says_leads_with_what_to_look_at(tmp_path):
    path = tmp_path / 'broken.csv'
    rows = ''.join(f'{k / 4096:.8f},{(k * 37) % 11}\n' for k in range(400))
    path.write_text('foo;;bar"baz,,\n' + rows)
    service = Service()
    connection = Connection(service, None)

    async def go():
        await connection.project_request('project.import', {'path': str(path)})
        return (await connection.project_request('project.import', {'path': str(path)}))['notes']

    try:
        notes = asyncio.run(go())
    finally:
        service.close()
    assert 'the same file, byte for byte' in notes[0]
    assert 'line 1 was left out' in notes[1]
    assert 'to within the rounding' in notes[-1] or 'within that rounding' in notes[-1]


def test_the_import_request_answers_that_the_file_came_in_before(tmp_path):
    service = Service()
    connection = Connection(service, None)
    path = text_file(tmp_path)

    async def go():
        first = await connection.project_request('project.import', {'path': path})
        again = await connection.project_request('project.import', {'path': path})
        assert not any('same file' in note for note in first.get('notes', ()))
        assert any('same file' in note for note in again['notes'])

    try:
        asyncio.run(go())
    finally:
        service.close()


@pytest.mark.parametrize('read', [
    lambda path: projects.import_file(None, {'path': path}, received=True),
    lambda path: projects.open_file({'path': path}, received=True)])
@pytest.mark.parametrize('name, content', [
    ('Run 7.hforge', b'not a file of this kind'), ('Run 7.mat', b'nothing'),
    ('Run 7.xyz', b'\x00\x01\x02'), ('Run 7.unv', b'')])
def test_a_refusal_of_a_received_file_shows_no_temporary_path(tmp_path, read, name, content):
    (tmp_path / name).write_bytes(content)
    with pytest.raises(ProtocolError) as refused:
        read(str(tmp_path / name))
    assert 'Run 7' in refused.value.message
    assert str(tmp_path) not in refused.value.message and str(tmp_path) not in str(refused.value)
