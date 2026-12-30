"""What adding a run to a project brings in and what it leaves (`Project.add_run`): long time
histories stay in the run folder until they are asked for, each object is known by what it is in
the run, nothing a person changed is written over, and a run that cannot be added changes nothing."""

from __future__ import annotations

import collections
import json
import os
import shutil
import threading
import warnings
from concurrent.futures import ThreadPoolExecutor

import h5py
import numpy as np
import pytest
import run_folders
from test_project_tests import RUNS, _grown, golden, shape

from hertzforge import Project
from hertzforge.core import project_tests
from hertzforge.core.data import TimeHistory
from hertzforge.core.run_record import RunRecord
from hertzforge.io import import_file, native, run_convert, run_folder

Usage = collections.namedtuple('Usage', 'total used free')


def files(folder):
    """Every file under a folder, with what it holds."""
    out = {}
    for where, _folders, names in os.walk(folder):
        for name in names:
            path = os.path.join(where, name)
            with open(path, 'rb') as file:
                out[os.path.relpath(path, folder)] = file.read()
    return out


def contents(project):
    return {name: project_tests.content(obj) for name, obj in project.items()}


def run_of(project):
    run, = [run for test in project.tests for run in test['runs']]
    return run


def unfinished(tmp_path, called='run', **changes):
    """A run still going when it is added, with two streams."""
    return run_folders.random_run(str(tmp_path / called), complete=False, **changes)


def ends(folder):
    """The run goes on: every stream gets as much again."""
    _grown(folder)


# ---- long time histories -----------------------------------------------------------------------

@pytest.mark.parametrize('run', RUNS)
def test_a_run_added_without_its_histories_writes_nothing_and_says_what_it_left(tmp_path, run):
    folder = golden(tmp_path, run)
    before = files(folder)
    project = Project('Bench')
    added = project.add_run(folder, histories='none')
    assert files(folder) == before
    whole = Project('Whole')
    whole.add_run(folder, histories='all')
    left = {name: whole[name] for name in whole if name not in project}
    # all but the histories, each as the converted file gives it
    assert contents(project) == {name: held for name, held in contents(whole).items()
                                 if name not in left}
    assert all(isinstance(obj, TimeHistory) for obj in left.values())
    said = run_of(project)['left']
    assert said == added['left'] and bool(said) == bool(left)
    streams = run_folder.read(folder).streams
    for each in said:
        stream = streams[each['name']]
        assert (each['channels'], each['frames'], each['rate_hz'], each['seconds']) == (
            len(stream.channels), stream.frames, stream.rate, stream.frames / stream.rate)
    # what it says bringing them in writes is what is then written
    with h5py.File(run_convert.default_output(folder)) as file:
        assert sum(each['bytes'] for each in said) == sum(
            held[part].id.get_storage_size() for held in file['objects'].values()
            for part in ('abscissa', 'ordinate')
            if held.attrs['name'] in left)
    assert run_of(whole)['left'] == []


@pytest.fixture
def long(monkeypatch):
    """Any run's histories are over what comes in unasked."""
    monkeypatch.setattr(run_convert, 'HISTORIES_UP_TO_BYTES', 1000)


def histories(project):
    return [name for name, obj in project.items() if isinstance(obj, TimeHistory)]


def test_histories_come_in_unasked_up_to_the_limit(tmp_path, monkeypatch):
    folder = golden(tmp_path)
    size = sum(each['bytes'] for each in run_convert.without_histories(folder)[1])
    monkeypatch.setattr(run_convert, 'HISTORIES_UP_TO_BYTES', size - 1)
    over = Project('Over')
    over.add_run(folder)
    assert not histories(over) and not os.path.exists(run_convert.default_output(folder))
    monkeypatch.setattr(run_convert, 'HISTORIES_UP_TO_BYTES', size)
    under = Project('Under')
    assert under.add_run(folder)['left'] == [] and sorted(histories(under)) == ['drives', 'inputs']


def test_histories_left_come_in_later_and_nothing_else_changes(tmp_path, long):
    folder = golden(tmp_path)
    project = Project('Bench')
    record = project.add_run(folder)['record']
    project.rename('response_psd', 'Levels')
    project.rename(record, 'Run 1')
    assert project.add_run(folder)['was'] == 'already'
    project.save(tmp_path / 'bench.hforge')
    project = Project.open(tmp_path / 'bench.hforge')
    run = run_of(project)
    assert {each['name'] for each in run['left']} == {'inputs', 'drives'}
    before, objects = contents(project), run['objects']
    again = project.add_run(run['left_in'], histories='all')
    assert (again['was'], again['record'], again['left']) == ('updated', 'Run 1', [])
    assert sorted(again['added']) == ['drives', 'inputs']
    assert {name: contents(project)[name] for name in before} == before
    now = run_of(project)
    assert now['left'] == [] and set(now['objects']) == {*objects, 'inputs', 'drives'}
    # they join what came with the run
    group, = project.object_groups
    assert {'inputs', 'drives', 'Run 1'} <= set(group['members'])
    assert project.add_run(folder, histories='all')['was'] == 'already'
    project.save(tmp_path / 'bench.hforge')
    assert run_of(Project.open(tmp_path / 'bench.hforge')) == now


def test_histories_left_in_a_folder_that_is_gone_are_refused_in_words(tmp_path, long):
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    shutil.move(folder, tmp_path / 'elsewhere')
    before = shape(project), contents(project)
    with pytest.raises(ValueError, match='the run folder .* is not there: it was moved, renamed'):
        project.add_run(run_of(project)['left_in'], histories='all')
    assert (shape(project), contents(project)) == before
    # and they come in from where it is now
    assert project.add_run(tmp_path / 'elsewhere', histories='all')['was'] == 'updated'


def test_a_file_converted_already_is_used_and_not_written_again(tmp_path, long):
    folder = golden(tmp_path)
    file = run_convert.converted(folder)
    before = files(folder)
    project = Project('Bench')
    project.add_run(folder)
    assert sorted(histories(project)) == ['drives', 'inputs'] and files(folder) == before
    assert [entry.path for entry in project.data_index] == [file]


def test_a_run_opened_or_imported_on_purpose_comes_whole(tmp_path, long):
    assert len(histories(Project.open(golden(tmp_path, called='a')))) == 2
    project = Project('Bench')
    project.import_file(golden(tmp_path, called='b'))
    assert len(histories(project)) == 2


def test_a_session_brings_in_the_same_again(tmp_path, long):
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    assert "histories='none'" in project.journal[-1]
    project.add_run(folder, histories='all')
    assert "histories='all'" in project.journal[-1]
    again = Project('Bench')
    for line in project.journal[-2:]:
        exec(line, {'project': again})  # noqa: S102 - the session's own lines
    assert contents(again) == contents(project)


def test_two_projects_put_together_keep_what_their_runs_left(tmp_path, long):
    folder = golden(tmp_path)
    other = Project('Other')
    other.add_run(folder)
    other.save(tmp_path / 'other.hforge')
    project = Project('Bench')
    project.import_file(tmp_path / 'other.hforge')
    assert run_of(project)['left'] == run_of(other)['left']
    assert project.add_run(folder, histories='all')['was'] == 'updated'


# ---- room on the disk --------------------------------------------------------------------------

def test_a_conversion_the_disk_has_no_room_for_is_refused_before_it_writes(tmp_path, monkeypatch):
    folder = golden(tmp_path)
    before = files(folder)
    needs = sum(each['bytes'] for each in run_convert.without_histories(folder)[1])
    monkeypatch.setattr(run_convert.shutil, 'disk_usage',
                        lambda _at: Usage(10**12, 0, run_convert.KEEP_FREE_BYTES + needs))
    project = Project('Bench')
    with pytest.raises(run_convert.NoRoomError, match=r'needs [\d.]+ MB, and .* has 26\d\.\d MB free'):
        project.add_run(folder, histories='all')
    assert not project and not project.tests
    with pytest.raises(run_convert.NoRoomError, match='Nothing was written'):
        Project.open(folder)
    # nobody asked for them, so the run comes in without them and says why
    with pytest.warns(UserWarning, match='The time histories were left in the run folder: .* needs'):
        added = project.add_run(folder)
    assert len(added['left']) == 2 and files(folder) == before
    monkeypatch.setattr(run_convert.shutil, 'disk_usage', lambda _at: Usage(10**12, 0, 10**11))
    assert project.add_run(folder)['was'] == 'updated'


def test_a_conversion_that_fails_partway_leaves_no_file(tmp_path, monkeypatch):
    folder = golden(tmp_path)
    before = files(folder)
    write, wrote = native.save_streamed_history, []

    def fails(history, group):
        write(history, group)
        wrote.append(group.name)
        raise OSError(28, 'No space left on device')

    monkeypatch.setattr(native, 'save_streamed_history', fails)
    project = Project('Bench')
    with pytest.raises(OSError, match='No space left'):
        project.add_run(folder)
    assert wrote and files(folder) == before and not project


# ---- each object is known by what it is in the run ---------------------------------------------

def test_a_removed_history_does_not_come_back_as_another(tmp_path):
    folder = unfinished(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    project.remove('inputs')
    drives = project['drives'].stored.shape
    ends(folder)
    with pytest.warns(UserWarning, match='inputs has changed in the run since, and was removed'):
        project.add_run(folder)
    assert 'inputs' not in project and len(histories(project)) == 1
    assert project['drives'].stored.shape == (drives[0], 2 * drives[1])
    assert contents(project)['drives'] == contents(Project.open(folder))['drives']


def test_a_result_that_was_not_there_comes_in_as_itself(tmp_path):
    folder = golden(tmp_path, run={'complete': False})
    held = os.path.join(folder, 'results')
    away = tmp_path / 'away'
    away.mkdir()
    for name in os.listdir(held):
        if name.startswith('control_psd'):
            shutil.move(os.path.join(held, name), away)
    project = Project('Bench')
    project.add_run(folder)
    before = contents(project)
    assert 'control_psd' not in project and 'response_psd' in project
    project.rename('response_psd', 'Levels')
    for name in os.listdir(away):
        shutil.move(away / name, held)
    added = project.add_run(folder)
    now = contents(project)
    assert 'control_psd' in added['added'] and now['Levels'] == before['response_psd']
    assert now['control_psd'] == contents(Project.open(folder))['control_psd'] != now['Levels']


def test_histories_merged_since_are_left_alone(tmp_path):
    folder = unfinished(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    merged = project.merge('inputs', 'drives')
    before = contents(project)[merged]
    ends(folder)
    with pytest.warns(UserWarning):
        project.add_run(folder)
    assert contents(project)[merged] == before
    whole = contents(Project.open(folder))
    # what the run holds now is nowhere under another's name
    assert all(contents(project).get(name) in (None, before, whole[name])
               for name in ('inputs', 'drives'))


def test_an_object_renamed_is_brought_up_to_date_under_its_name(tmp_path):
    folder = unfinished(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    project.rename('inputs', 'Spare')
    project.rename('drives', 'inputs')
    ends(folder)
    added = project.add_run(folder)
    whole, now = contents(Project.open(folder)), contents(project)
    assert {'Spare', 'inputs'} <= set(added['added']) and set(histories(project)) == {'Spare', 'inputs'}
    assert (now['Spare'], now['inputs']) == (whole['inputs'], whole['drives'])


@pytest.mark.parametrize('saved', [False, True])
def test_an_object_changed_here_is_kept_and_the_new_data_comes_beside_it(tmp_path, saved):
    folder = unfinished(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    project['inputs'].comment[0] = 'Mounted on the lid'
    if saved:
        project.save(tmp_path / 'bench.hforge')
        project = Project.open(tmp_path / 'bench.hforge')
    before = contents(project)['inputs']
    ends(folder)
    with pytest.warns(UserWarning, match=r'inputs was changed in this project and is kept as it is. '
                                         r'What the run holds now is in inputs \(2\)'):
        added = project.add_run(folder)
    now = contents(project)
    assert now['inputs'] == before
    assert now['inputs (2)'] == contents(Project.open(folder))['inputs']
    assert 'inputs' not in added['added'] and 'inputs (2)' in run_of(project)['objects']
    # and the one beside it is the run's from here on
    ends(folder)
    project.add_run(folder)
    assert contents(project)['inputs'] == before and len(histories(project)) == 3


def test_a_run_opened_as_a_project_before_it_ended_keeps_what_was_there(tmp_path):
    """Whether a person changed it since is not known, so nothing is written over."""
    folder = unfinished(tmp_path)
    Project.open(folder).save(tmp_path / 'bench.hforge')
    project = Project.open(tmp_path / 'bench.hforge')
    before = contents(project)
    ends(folder)
    with pytest.warns(UserWarning, match='inputs may have been changed in this project, so it is kept'):
        assert project.add_run(folder)['was'] == 'updated'
    now, whole = contents(project), contents(Project.open(folder))
    assert now['inputs'] == before['inputs'] and now['inputs (2)'] == whole['inputs']
    assert len(project_tests.records_in(project)) == 1


def test_what_was_computed_from_a_history_brought_up_to_date_is_stale(tmp_path):
    folder = unfinished(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    psd = project.compute_psds('inputs')
    held = contents(project)[psd]
    assert not project.stale()
    ends(folder)
    project.add_run(folder)
    assert contents(project)[psd] == held and list(project.stale()) == [psd]


def test_a_record_changed_here_is_kept(tmp_path):
    folder = unfinished(tmp_path)
    project = Project('Bench')
    record = project.add_run(folder)['record']
    project[record].missing.append('noted by a person')
    manifest = run_folder.manifest_of(folder)
    with open(os.path.join(folder, 'run.json'), 'w') as file:
        json.dump({**manifest, 'title': 'Another title'}, file)
    with pytest.warns(UserWarning, match='was changed in this project and is kept'):
        project.add_run(folder)
    assert 'noted by a person' in project[record].missing
    assert len([obj for obj in project.values() if isinstance(obj, RunRecord)]) == 1


# ---- a converted file is never written over ----------------------------------------------------

def test_a_file_a_person_saved_is_never_written_over(tmp_path):
    folder = unfinished(tmp_path)
    file = run_convert.converted(folder)
    mine = Project.open(folder)
    mine['inputs'].comment[0] = 'Mounted on the lid'
    mine.save(mine.file)
    assert native.run_file_says(file) == (None, {mine['Run Record'].run_uid: False})
    held = files(folder)['run.hforge']
    ends(folder)
    later = os.path.getmtime(file) + 10
    for name in ('inputs', 'drives'):
        os.utime(os.path.join(folder, 'streams', name, 'telemetry.f32'), (later, later))
    with pytest.warns(UserWarning, match=r'run.hforge does not hold all the run holds now, and is kept'):
        opened = Project.open(folder)
    assert os.path.basename(opened.file) == 'run (2).hforge'
    assert files(folder)['run.hforge'] == held
    with pytest.raises(run_folder.RunFolderError, match='was saved since, and is not written over'):
        run_convert.convert(folder, file)
    assert run_convert.converted(folder) == opened.file    # and not once more


def test_a_file_of_an_earlier_build_is_not_known_to_be_untouched(tmp_path):
    folder = golden(tmp_path)
    file = run_convert.converted(folder)
    Project.open(file).save(file)               # as an earlier build wrote it: with no mark
    assert run_convert.converted(folder) == file
    with pytest.raises(run_folder.RunFolderError, match='not written over'):
        run_convert.convert(folder, file)


@pytest.mark.parametrize('complete', [False, True])
def test_only_what_the_run_writes_makes_it_another_run(tmp_path, complete):
    folder = run_folders.random_run(str(tmp_path / 'run'), complete=complete)
    file = run_convert.converted(folder)
    later = os.path.getmtime(file) + 10
    for name in ('streams/.DS_Store', 'streams/inputs/.DS_Store', 'results/._control_psd.json',
                 'notes.txt'):
        with open(os.path.join(folder, name), 'wb') as made:
            made.write(b'0')
        os.utime(os.path.join(folder, name), (later, later))
    with open(os.path.join(folder, 'log.jsonl'), 'a') as log:
        log.write('{"seq": 99, "at_unix": 1.0, "kind": "note", "text": "Met."}\n')
    os.utime(os.path.join(folder, 'log.jsonl'), (later, later))
    assert run_convert.converted(folder) == file
    Project.open(file).save(file)               # nor for a file told by its time alone
    os.utime(file, (later - 5, later - 5))
    assert run_convert.converted(folder) == file
    assert [name for name in os.listdir(folder) if name.endswith('.hforge')] == ['run.hforge']


def test_projects_that_hold_a_runs_histories_by_reference_still_find_them(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'REFERENCE_FROM_BYTES', 1000)
    folder = unfinished(tmp_path)
    first = Project('First')
    first.add_run(folder)
    assert 'inputs' in first.references
    first.save(tmp_path / 'first.hforge')
    held = contents(first)
    ends(folder)
    second = Project('Second')
    with pytest.warns(UserWarning, match='is kept as it is'):
        second.add_run(folder)
    again = Project.open(tmp_path / 'first.hforge')
    assert not again.unresolved and contents(again) == held
    assert contents(second)['inputs'] != held['inputs']


# ---- only the run --------------------------------------------------------------------------------

def test_only_the_run_comes_where_its_file_was_saved_with_more_in_it(tmp_path):
    folder, other = golden(tmp_path), golden(tmp_path, 'sine')
    mine = Project.open(folder)
    mine.add_run(other)
    mine.new_test('random', 'Mine')
    mine.save(mine.file)
    project = Project('Bench')
    added = add_quietly(project, folder)
    assert [project[name].run_uid for name in project_tests.records_in(project)] == ['golden-random']
    assert (added['made_test'], [test['name'] for test in project.tests]) == (True, ['Random'])
    assert 'inputs' in project


# ---- a file a person saved is never read as the run ----------------------------------------------

def add_quietly(project, folder, **how):
    with warnings.catch_warnings():
        warnings.simplefilter('ignore')
        return project.add_run(folder, **how)


def changed(name):
    def change(mine):
        mine[name].ordinate = 3.0 * np.asarray(mine[name].ordinate)
    return change


def cut(mine):
    whole = mine['inputs']
    mine['inputs'] = type(whole)(whole.abscissa[:1000], 3.0 * whole.ordinate[:, :1000],
                                 whole.response_dof)


SAVED = {'a result changed': changed('response_psd'), 'a history cut short': cut,
         'a history taken out': lambda mine: mine.remove('drives'),
         'its record taken out': lambda mine: mine.remove('Run Record')}


def saved_by_a_person(folder, change):
    """The run's own file as a person left it, who opened the run and saved it."""
    mine = Project.open(folder)
    change(mine)
    mine.save(mine.file)
    return os.path.basename(mine.file)


@pytest.mark.parametrize('how', SAVED)
def test_what_a_person_saved_is_not_taken_for_the_run(tmp_path, how):
    recorded = contents(Project.open(golden(tmp_path, called='recorded/random')))
    folder = golden(tmp_path)
    file = saved_by_a_person(folder, SAVED[how])
    held = files(folder)[file]
    project = Project('Bench')
    with pytest.warns(UserWarning, match=r'random.hforge may hold saved work, and is kept as it '
                                         r'is: .* is in random \(2\).hforge'):
        project.add_run(folder)
    assert set(contents(project).values()) == set(recorded.values())
    assert files(folder)[file] == held
    assert project.add_run(folder)['was'] == 'already'


@pytest.mark.parametrize('how', SAVED)
def test_a_long_run_whose_file_a_person_saved_leaves_its_histories(tmp_path, long, monkeypatch, how):
    folder = golden(tmp_path)
    recorded = run_convert.without_histories(folder)[1]
    saved_by_a_person(folder, SAVED[how])
    before = files(folder)
    # a full disk is no matter to what writes nothing
    monkeypatch.setattr(run_convert.shutil, 'disk_usage', lambda _at: Usage(10**12, 10**12, 0))
    project = Project('Bench')
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        added = project.add_run(folder)
    assert added['left'] == recorded and not histories(project) and files(folder) == before
    assert project.add_run(folder)['was'] == 'already'


def test_a_project_with_less_than_the_run_recorded_is_told_what_was_left(tmp_path, long):
    folder = golden(tmp_path)
    saved_by_a_person(folder, cut)
    project = Project.open(folder)              # the saved file itself, on purpose
    mine = contents(project)['inputs']
    added = project.add_run(folder)
    assert [(each['name'], each['frames']) for each in added['left']] == [
        (each['name'], each['frames']) for each in run_convert.without_histories(folder)[1]
        if each['name'] == 'inputs']
    add_quietly(project, folder, histories='all')
    recorded = contents(Project.open(golden(tmp_path, called='recorded/random')))['inputs']
    assert contents(project)['inputs'] == mine and contents(project)['inputs (2)'] == recorded
    assert project.add_run(folder)['was'] == 'already' and not run_of(project).get('left')


def test_what_a_person_saved_changes_nothing_of_a_run_that_is_in(tmp_path):
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add_run(folder, histories='none')
    before = contents(project)
    saved_by_a_person(folder, changed('response_psd'))
    added = add_quietly(project, folder, histories='all')
    now = contents(project)
    assert {name: now[name] for name in before} == before
    assert set(now) - set(before) == set(added['added']) == {'inputs', 'drives'}


def test_histories_asked_for_later_bring_nothing_else(tmp_path, monkeypatch):
    """As where another build converts a result in another way than the one that added the run."""
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add_run(folder, histories='none')
    before = contents(project)
    built = run_convert._built

    def otherwise(run, *args, **how):
        out = built(run, *args, **how)
        out.objects['response_psd'].comment[0] = 'Converted another way'
        return out

    monkeypatch.setattr(run_convert, '_built', otherwise)
    assert project.add_run(folder, histories='all')['added'] == ['inputs', 'drives']
    assert {name: contents(project)[name] for name in before} == before


OPENED = {'Project.open': Project.open, 'import_file': import_file,
          'Project.import_file': lambda path: _with(path)}


def _with(path):
    project = Project('Bench')
    project.import_file(path)
    return project


def renamed(name):
    return lambda mine: mine.rename('inputs', name)


def says(what, notes):
    """What `what` gives, which gives exactly these notes, each by how it starts."""
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        out = what()
    said = [str(each.message) for each in caught]
    assert len(said) == len(notes) and all(map(str.startswith, said, notes)), said
    return out


@pytest.mark.parametrize('how', OPENED)
def test_adding_a_run_elsewhere_changes_nothing_of_what_its_folder_opens_as(tmp_path, how):
    folder = golden(tmp_path)
    saved_by_a_person(folder, renamed('Accels'))
    add_quietly(Project('Another'), folder)
    assert os.path.exists(os.path.join(folder, 'random (2).hforge'))
    assert 'Accels' in says(lambda: OPENED[how](folder), [])


@pytest.mark.parametrize('how', OPENED)
def test_of_two_files_a_person_saved_the_last_saved_opens_and_the_other_is_named(tmp_path, how):
    folder = golden(tmp_path)
    saved_by_a_person(folder, renamed('Accels'))
    first = run_convert.default_output(folder)
    second = run_convert.convert(folder).path
    mine = Project.open(second)
    renamed('Lid')(mine)
    mine.save(second)
    now = os.path.getmtime(second)
    for last, name, other in ((first, 'Accels', 'random (2).hforge'), (second, 'Lid', 'random.hforge')):
        now += 10
        os.utime(last, (now, now))
        assert name in says(lambda: OPENED[how](folder), [
            f'{other} in the same run folder may hold saved work'])


def test_a_saved_file_older_than_the_run_is_named_at_every_opening(tmp_path):
    folder = unfinished(tmp_path)
    saved_by_a_person(folder, renamed('Accels'))
    ends(folder)
    later = os.path.getmtime(run_convert.default_output(folder)) + 10
    for name in ('inputs', 'drives'):
        os.utime(os.path.join(folder, 'streams', name, 'telemetry.f32'), (later, later))
    # one note of one file, when it is found and each time after
    opened = says(lambda: Project.open(folder), ['run.hforge does not hold all the run holds now'])
    assert os.path.basename(opened.file) == 'run (2).hforge' and 'inputs' in opened
    assert 'It may also hold saved work' in opened.file_notes[0]
    for _again in range(2):
        says(lambda: Project.open(folder), ['run.hforge in the same run folder may hold saved work'])


def test_a_saved_file_of_a_run_that_did_not_end_says_where_all_of_it_is(tmp_path):
    folder = unfinished(tmp_path)
    Project.open(folder)
    ends(folder)
    says(lambda: Project.open(folder), ['run.hforge does not hold all the run holds now'])
    mine = Project.open(run_convert.default_output(folder))
    mine.rename('inputs', 'Accels')
    mine.save(mine.file)
    assert 'Accels' in says(lambda: Project.open(folder), [
        'The run did not end cleanly, and run.hforge, which was opened, may hold less of it than run (2).hforge'])


# ---- what a person removed of a run that was opened or imported ----------------------------------

def got(folder, how, tmp_path):
    """A project that has the run by opening or importing it, without two of its objects."""
    project = _with(folder) if how == 'imported' else Project.open(folder)
    project.remove('drives', 'control_psd')
    project.rename('inputs', 'Accels')
    if how != 'imported':
        project.save(project.file if how == 'saved to its own file' else tmp_path / 'mine.hforge')
        project = Project.open(project.file)
    return project


@pytest.mark.parametrize('histories', ['auto', 'all'])
@pytest.mark.parametrize('how', ['imported', 'saved to its own file', 'saved elsewhere'])
def test_what_was_removed_of_a_run_that_was_opened_stays_out(tmp_path, how, histories):
    folder = golden(tmp_path)
    project = got(folder, how, tmp_path)
    before = contents(project)
    with pytest.warns(UserWarning, match='This project had drives, control_psd with the run and no '
                                         'longer has them under those names, so they were not'):
        added = project.add_run(folder, histories=histories)
    assert contents(project) == before and not added['left'] and not added['added']
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert project.add_run(folder, histories=histories)['was'] == 'already'


def test_a_run_taken_out_whole_of_the_project_it_was_opened_as_comes_in_again(tmp_path):
    folder = golden(tmp_path)
    project = Project.open(folder)
    before = contents(project)
    project.remove(*project)
    with warnings.catch_warnings():
        warnings.simplefilter('error')
        assert project.add_run(folder)['was'] == 'added'
    assert contents(project) == before


def test_a_long_history_removed_of_a_run_that_was_opened_is_not_listed_as_left(tmp_path, long):
    """Told with no sample read: no file beside the run is as it was converted."""
    folder = golden(tmp_path)
    project = got(folder, 'saved to its own file', tmp_path)
    before, there = contents(project), files(folder)
    with pytest.warns(UserWarning, match='This project had control_psd, drives with the run and no '
                                         'longer has them'):
        assert not project.add_run(folder)['left']
    assert contents(project) == before and files(folder) == there


def test_what_a_run_that_was_opened_has_since_is_brought_in_and_said(tmp_path):
    """What the record of then names was there; what it does not may never have been."""
    folder = golden(tmp_path, run={'complete': False})
    held, away = os.path.join(folder, 'results'), tmp_path / 'away'
    away.mkdir()
    for name in os.listdir(held):
        if name.startswith('control_psd'):
            shutil.move(os.path.join(held, name), away)
    project = _with(folder)
    project.remove('drives', 'response_psd', 'Specification')
    for name in os.listdir(away):
        shutil.move(away / name, held)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always')
        added = project.add_run(folder)
    said = ' | '.join(str(each.message) for each in caught)
    assert 'This project had drives, response_psd with the run and no longer has them' in said
    assert ('Specification, control_psd came in from the run: this project had none, and whether '
            'they were removed from it is not known') in said, said
    assert {'Specification', 'control_psd'} <= set(added['added'])
    assert not {'drives', 'response_psd'} & set(project)


def test_runs_added_at_once_are_each_added(tmp_path, monkeypatch):
    folders = [golden(tmp_path, called=name) for name in ('a', 'b')]
    both, write = threading.Barrier(2, timeout=20), native.save_test_into

    def writes(*args, **how):
        both.wait()                             # with the files of both open
        return write(*args, **how)

    monkeypatch.setattr(native, 'save_test_into', writes)
    with ThreadPoolExecutor(2) as pool:
        added = list(pool.map(lambda folder: Project('Bench').add_run(folder, histories='none'),
                              folders))
    assert [each['was'] for each in added] == ['added', 'added']


# ---- all or nothing ------------------------------------------------------------------------------

def test_a_run_that_cannot_be_added_changes_nothing(tmp_path, monkeypatch):
    project = Project('Bench')
    project.add_run(golden(tmp_path))
    project.new_test('sine')
    before = shape(project), contents(project), list(project.journal), len(project.data_index)
    with pytest.raises(ValueError, match='table.json'):
        project.add_run(golden(tmp_path, 'sine', 'damaged', table=None))
    golden(tmp_path, 'sine')

    def fails(self, *_args):
        assert len(project_tests.records_in(self)) == 2
        raise RuntimeError('stopped')

    monkeypatch.setattr(Project, '_place_run', fails)
    with pytest.raises(RuntimeError):
        project.add_run(str(tmp_path / 'sine'))
    assert (shape(project), contents(project), project.journal, len(project.data_index)) == before


def test_an_end_this_build_has_no_word_for_is_in_its_own():
    def ended(outcome, **summary):
        return RunRecord({'test': 'random', 'complete': True}, {}, {}, end={
            'end': {'outcome': outcome}, **({'outcome': summary} if summary else {})})

    assert project_tests.label_of(ended('operator_stop', reason='safe_stop')) == 'Stopped by the Service'
    assert project_tests.label_of(ended('coolant_lost')) == 'Coolant Lost'
    assert project_tests.label_of(ended('aborted', reason='quenched')) == 'Quenched'
    assert project_tests.label_of(ended('ended', reason='other')) == 'Ended'
    assert project_tests.label_of(ended('aborted', reason='protection')) == 'Aborted'


def test_what_stays_the_same_through_a_save_is_its_content(tmp_path):
    project = Project('Bench')
    project.add_run(golden(tmp_path))
    project.save(tmp_path / 'bench.hforge')
    assert contents(Project.open(tmp_path / 'bench.hforge')) == contents(project)
    assert np.isfinite(project['inputs'].ordinate).all()
