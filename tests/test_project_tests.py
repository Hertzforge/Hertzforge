"""The tests a project holds (`core.project_tests`, `Project.new_test` and the rest): what a test
keeps through every change of the objects it names, runs added from their folders, and the tests of
files saved before projects held any."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path

import numpy as np
import pytest
import run_folders
from conftest import fixture_path

import hertzforge
from hertzforge import Project
from hertzforge.core import project_tests
from hertzforge.core.channel_table import ChannelTable
from hertzforge.core.data import TimeHistory
from hertzforge.core.run_record import RunRecord
from hertzforge.core.test_setup import TestSetup
from hertzforge.io import native, run_convert
from hertzforge.io.run_convert import rows_from_channel_table
from hertzforge.io.tables import channel_table_of_rows

HERE = os.path.dirname(__file__)
GOLDEN = os.path.join(HERE, '..', 'schema', 'golden', 'runs')
#: every project file an older Hertzforge saved that the repository keeps
CORPUS = sorted(str(path) for folder in ('hforge_corpus', 'vdyn_corpus')
                for path in Path(fixture_path(folder)).iterdir()
                if path.suffix in ('.hforge', '.vdyn'))

#: every run folder the repository keeps, one or more of each module
RUNS = {'classical_shock': 'classical_shock', 'explorer': 'explorer', 'mimo_mixed': 'mimo_mixed',
        'mimo_random': 'mimo_random', 'mimo_shock': 'mimo_shock', 'mimo_sine': 'mimo_sine',
        'mimo_twr': 'mimo_twr', 'mixed': 'mixed', 'modal_test/impact_roving': 'modal_test',
        'modal_test/shaker_burst_random': 'modal_test', 'model_finder/smooth': 'model_finder',
        'playback': 'playback', 'random': 'random', 'recorder': 'recorder', 'sine': 'sine',
        'srs': 'srs', 'twr': 'twr'}


def _read(path):
    with open(path, encoding='utf-8') as file:
        return json.load(file)


def golden(tmp_path, name='random', called=None, **changes):
    """A copy of a golden run's folder. `changes` are of its files, by name without the suffix:
    members to put in one, or None to take the file away."""
    folder = shutil.copytree(os.path.join(GOLDEN, name), tmp_path / (called or name.split('/')[-1]))
    for file, change in changes.items():
        path = folder / f'{file}.json'
        if change is None:
            path.unlink()
            continue
        held = json.loads(path.read_text())
        for key, value in change.items():
            held[key] = {**held[key], **value} if isinstance(value, dict) else value
        path.write_text(json.dumps(held))
    return str(folder)


def another(tmp_path, called, name='random', at=0.0, **changes):
    """Another run of the same setup, `at` seconds after the first."""
    first = _read(os.path.join(GOLDEN, name, 'run.json'))
    start = {**first['start'], 'unix': first['start']['unix'] + at}
    return golden(tmp_path, name, called, run={'run_uid': called, 'start': start}, **changes)


def setup_of(folder):
    return TestSetup.from_dict({
        'module': _read(os.path.join(folder, 'run.json'))['test'],
        'config': _read(os.path.join(folder, 'setup.json'))['config']})


def shape(project):
    """The tests without their ids: name, module, setup, table, each run's record and objects."""
    return [(test['name'], test['module'], test['setup'], test['table'],
             [(run['record'], run['objects']) for run in test['runs']]) for test in project.tests]


def names(project):
    return [test['name'] for test in project.tests]


# ---- a run of every module ---------------------------------------------------------------------

@pytest.mark.parametrize('run, module', RUNS.items())
def test_a_run_of_every_module_is_added_to_a_test_of_its_own(tmp_path, run, module):
    project = Project('Bench')
    folder = golden(tmp_path, run)
    added = project.add_run(folder)
    test, = project.tests
    assert (test['module'], test['name'], test['kept']) == (
        module, project_tests.module_name(module), True)
    held, = test['runs']
    assert (added['was'], added['made_test'], added['by']) == ('added', True, 'module')
    assert held['record'] == added['record'] and set(held['objects']) == set(added['added'])
    assert set(held['objects']) == set(project)
    assert isinstance(project[held['record']], RunRecord)
    # the same folder twice is one run, and changes nothing
    before, journal = shape(project), list(project.journal)
    again = project.add_run(folder)
    assert (again['was'], again['added'], again['by']) == ('already', [], 'held')
    assert (shape(project), project.journal) == (before, journal)
    # and stays what it is in the file
    project.save(tmp_path / 'saved.hforge')
    assert Project.open(tmp_path / 'saved.hforge').tests == project.tests


def test_an_empty_project_stays_the_one_it_was(tmp_path):
    project = Project('Bracket Qual')
    project.set_details(article='Bracket', display_units='mm-kg-N-s')
    project.add_run(golden(tmp_path))
    assert (project.name, project.details, project.display_units, project.project_type) == (
        'Bracket Qual', {'article': 'Bracket'}, 'mm-kg-N-s', None)
    # it is in the index, as an import into a project that holds something is
    assert [entry.name for entry in project.data_index] == ['random.hforge']


# ---- how a run ended ---------------------------------------------------------------------------

@pytest.mark.parametrize('reason, outcome, state', [
    ('completed', 'ended', 'complete'), ('stop', 'operator_stop', 'stopped'),
    ('abort', 'aborted', 'aborted'), ('protection', 'aborted', 'aborted'),
    ('safe_stop', 'operator_stop', 'stopped_by_service'), ('fault', 'law_fault', 'aborted'),
    ('not_started', 'reset', 'did_not_start'), ('other', 'ended', 'other'),
    ('quenched', 'aborted', 'other'), (None, 'safe_stop', 'stopped_by_service'),
    (None, 'held', 'aborted'), (None, 'limit_stop', 'aborted'), (None, 'arm_refused', 'did_not_start'),
    (None, 'completed', 'complete'), (None, 'operator_stop', 'stopped'),
    (None, 'aborted', 'aborted'), (None, 'cleared', 'did_not_start'), (None, 'a_later_word', 'other')])
def test_how_a_run_ended_is_what_its_record_says(tmp_path, reason, outcome, state):
    end = _read(os.path.join(GOLDEN, 'random', 'end.json'))
    record = RunRecord({'test': 'random', 'complete': True}, {}, {}, end={
        'end': {**end['end'], 'outcome': outcome},
        **({'outcome': {**end['outcome'], 'reason': reason}} if reason else {})})
    assert project_tests.state_of(record) == state


def test_a_run_that_did_not_end_is_added_and_says_so(tmp_path):
    project = Project('Bench')
    folder = golden(tmp_path, run={'complete': False}, end=None)
    added = project.add_run(folder)
    record = project[added['record']]
    assert project_tests.state_of(record) == 'did_not_end'
    assert project_tests.times_of(record)[1] is None
    assert any('did not end cleanly' in each for each in record.missing)
    assert names(project) == ['Random']


def test_a_run_cut_short_in_a_sample_is_added(tmp_path):
    folder = run_folders.unfinished_run(str(tmp_path / 'cut'))
    project = Project('Bench')
    record = project[project.add_run(folder)['record']]
    assert project_tests.state_of(record) == 'did_not_end' and record.missing


# ---- which test a run goes to ------------------------------------------------------------------

def test_a_run_goes_to_the_test_whose_setup_it_ran(tmp_path):
    first = golden(tmp_path)
    project = Project('Bench')
    other = setup_of(first)
    other.config['df_hz'] = 99.0
    project.apply_setup(other)
    project.apply_setup(setup_of(first))
    # who ran it and what it was called are the run's, not the setup's
    added = project.add_run(another(tmp_path, 'b', setup={'config': {
        'title': 'Third', 'operator': 'B. Tester', 'notes': 'n'}}))
    assert (added['test'], added['by'], added['made_test']) == ('Random (2)', 'setup', False)


def test_a_run_goes_to_the_test_whose_setup_was_made_from_it(tmp_path):
    folder = golden(tmp_path)
    project = Project('Bench')
    setup = setup_of(folder)
    setup.config['df_hz'] = 99.0
    setup.origin = {'kind': 'run', 'run_uid': 'golden-random'}
    project.apply_setup(setup)
    added = project.add_run(folder)
    assert (added['test'], added['by'], added['made_test']) == ('Random', 'origin', False)


def test_a_run_goes_to_the_test_that_ran_the_same_configuration(tmp_path):
    project = Project('Bench')
    project.add_run(golden(tmp_path))
    project.rename_test('Random', 'Axis X')
    added = project.add_run(another(tmp_path, 'b', at=60.0))
    assert (added['test'], added['by']) == ('Axis X', 'run')
    other = another(tmp_path, 'c', setup={'config': {'df_hz': 99.0}})
    assert project.add_run(other)['test'] == 'Random'


def test_a_run_goes_where_it_is_told_and_moves_there(tmp_path):
    project = Project('Bench')
    project.add_run(golden(tmp_path))
    project.new_test('random', 'Axis Y')
    told = project.add_run(str(tmp_path / 'random'), test='Axis Y')
    assert (told['was'], told['moved'], told['by'], told['test']) == (
        'already', True, 'told', 'Axis Y')
    assert [(test['name'], len(test['runs'])) for test in project.tests] == [
        ('Random', 0), ('Axis Y', 1)]


def test_a_test_takes_runs_of_its_own_module_and_a_series_any(tmp_path):
    project = Project('Bench')
    project.new_test('sine')
    project.new_test('series', 'Qual')
    run = golden(tmp_path)
    before, held = shape(project), list(project)
    with pytest.raises(ValueError, match='Sine is a Sine test, and the run is a Random run'):
        project.add_run(run, test='Sine')
    assert (shape(project), list(project)) == (before, held)
    assert project.add_run(run, test='Qual')['test'] == 'Qual'
    assert project.add_run(golden(tmp_path, 'sine'), test='Qual')['test'] == 'Qual'


def test_the_runs_of_a_test_are_in_time_order(tmp_path):
    project = Project('Bench')
    for called, at in (('b', 60.0), ('c', 120.0), ('a', 0.0)):
        project.add_run(another(tmp_path, called, at=at))
    test, = project.tests
    assert [project[run['record']].run_uid for run in test['runs']] == ['a', 'b', 'c']


# ---- what is refused changes nothing ------------------------------------------------------------

@pytest.mark.parametrize('spoil, words', [
    (lambda folder: os.remove(os.path.join(folder, 'table.json')), 'channel table'),
    (lambda folder: _put(folder, 'run.json', source=None), 'no source label'),
    (lambda folder: _put(folder, 'run.json', schema='sds.run/999'), 'newer Hertzforge'),
    (lambda folder: os.remove(os.path.join(folder, 'run.json')), 'not a run folder')])
def test_a_folder_that_cannot_be_converted_is_refused_in_words(tmp_path, spoil, words):
    folder = golden(tmp_path)
    if words == 'newer Hertzforge':
        name = _read(os.path.join(folder, 'run.json'))['schema'].partition('/')[0]
        _put(folder, 'run.json', schema=f'{name}/999')
    else:
        spoil(folder)
    project = Project('Bench')
    project.new_test('random')
    before, journal = shape(project), list(project.journal)
    with pytest.raises(ValueError, match=words):
        project.add_run(folder)
    assert (shape(project), list(project), project.journal, list(project.data_index)) == (
        before, [], journal, [])


def _put(folder, name, **members):
    path = os.path.join(folder, name)
    held = {**_read(path), **members}
    with open(path, 'w') as file:
        json.dump(held, file)


def test_a_run_an_older_file_holds_already_writes_no_test(tmp_path):
    first = golden(tmp_path)
    project = Project.open(_old(tmp_path, first, setups=[('Bracket X', setup_of(first))]))
    added = project.add_run(first)
    assert (added['was'], added['test'], project._tests) == ('already', 'Bracket X', [])


# ---- a folder that has more since --------------------------------------------------------------

def _later(folder):
    """Every file of the folder's run but its manifest written after its converted file."""
    at = os.path.getmtime(run_convert.default_output(folder)) + 10
    for where, _folders, files in os.walk(folder):
        for name in files:
            if name != 'run.json' and not name.endswith('.hforge'):
                os.utime(os.path.join(where, name), (at, at))


def _grown(folder):
    """Twice the frames in every stream, and no word of it in the manifest."""
    for where, _folders, files in os.walk(os.path.join(folder, 'streams')):
        for name in files:
            if name.endswith('.json'):
                continue
            path = os.path.join(where, name)
            with open(path, 'rb') as file:
                held = file.read()
            with open(path, 'ab') as file:
                file.write(held)


def test_a_run_that_went_on_is_brought_up_to_date_in_place(tmp_path):
    folder = run_folders.random_run(str(tmp_path / 'run'), complete=False)
    project = Project('Bench')
    first = project.add_run(folder)
    history = next(name for name in project if isinstance(project[name], TimeHistory))
    project.rename(history, 'Accels')
    psd = project.compute_psds('Accels')
    samples = project['Accels'].ordinate.shape[-1]
    held, test = set(project), project.tests[0]['id']
    _grown(folder)
    _later(folder)
    again = project.add_run(folder)
    assert (again['was'], again['record'], again['by']) == ('updated', first['record'], 'held')
    assert set(project) == held and 'Accels' in again['added']
    assert project['Accels'].ordinate.shape[-1] == 2 * samples
    assert project.tests[0]['id'] == test and len(project.tests[0]['runs']) == 1
    assert psd in project.stale()                       # and what was made of it says so
    # the file converted before is kept: another project may hold the histories in it
    assert sorted(entry.name for entry in project.data_index) == ['run (2).hforge', 'run.hforge']
    assert project.add_run(folder)['was'] == 'already'


def test_an_entry_the_log_got_after_the_end_is_brought_in(tmp_path):
    folder = golden(tmp_path)
    project = Project('Bench')
    record = project.add_run(folder)['record']
    held = len(project[record].log)
    with open(os.path.join(folder, 'log.jsonl'), 'a') as file:
        file.write(json.dumps({'seq': 99, 'at_unix': 1.0, 'kind': 'sequence', 'text': 'Met.'}) + '\n')
    again = project.add_run(folder)
    assert (again['was'], again['added']) == ('updated', [record])
    assert len(project[record].log) == held + 1
    assert project.add_run(folder)['was'] == 'already'


def test_a_run_opened_as_a_project_and_added_is_one_run(tmp_path):
    folder = golden(tmp_path)
    project = Project.open(folder)
    held = set(project)
    assert (project.tests, len(project.runs_in_no_test)) == ([], 1)
    added = project.add_run(folder)
    assert (added['was'], added['moved'], added['by']) == ('already', True, 'module')
    assert set(project) == held and set(project.tests[0]['runs'][0]['objects']) == held


# ---- the list follows the objects --------------------------------------------------------------

@pytest.fixture
def bench(tmp_path):
    """A project with a Random test that has a setup, a table and one run."""
    folder = golden(tmp_path)
    rows = _read(os.path.join(folder, 'table.json'))['rows']
    project = Project('Bench')
    project.apply_setup(setup_of(folder), channels=rows)
    project.add_run(folder)
    return project


def test_applying_makes_a_test_with_its_setup_and_table(bench):
    test, = bench.tests
    assert (test['name'], test['setup'], test['table'], len(test['runs'])) == (
        'Random', 'Random Setup', 'Random Channel Table', 1)


def test_renaming_any_object_of_a_test_keeps_the_test(bench, tmp_path):
    ident = bench.tests[0]['id']
    for name in list(bench):
        bench.rename(name, f'New {name}')
    test, = bench.tests
    assert (test['id'], test['setup'], test['table']) == (
        ident, 'New Random Setup', 'New Random Channel Table')
    assert set(test['runs'][0]['objects']) == set(bench) - {test['setup'], test['table']}
    bench.save(tmp_path / 'b.hforge')
    assert Project.open(tmp_path / 'b.hforge').tests == bench.tests


def test_an_object_removed_leaves_its_test(bench):
    run = bench.tests[0]['runs'][0]
    gone = next(name for name in run['objects'] if isinstance(bench[name], TimeHistory))
    bench.remove(gone, 'Random Setup')
    test, = bench.tests
    assert test['setup'] is None and test['table'] and gone not in test['runs'][0]['objects']
    bench.remove(run['record'])
    assert bench.tests[0]['runs'] == [] and bench.runs_in_no_test == []


@pytest.mark.parametrize('taken_out, put_in', [
    ('remove', 'add'), ('remove', 'rename'), ('__delitem__', 'add')])
def test_an_object_given_the_name_of_one_that_went_is_not_the_tests(bench, taken_out, put_in):
    getattr(bench, taken_out)('Random Setup')
    other = TestSetup('random', {'a': 1})
    if put_in == 'add':
        assert bench.add('Random Setup', other) == 'Random Setup'
    else:
        bench.rename(bench.add('Other', other), 'Random Setup')
    assert bench.tests[0]['setup'] is None


def test_a_copy_stands_outside_the_test(bench):
    before = shape(bench)
    bench.duplicate('Random Setup', bench.tests[0]['runs'][0]['objects'][0])
    assert shape(bench) == before


def test_what_is_computed_from_a_run_is_listed_with_it(bench):
    run = bench.tests[0]['runs'][0]
    source = next(name for name in run['objects'] if isinstance(bench[name], TimeHistory))
    psd = bench.compute_psds(source)
    octave = bench.compute_octave(psd, 3)
    assert {psd, octave} <= set(bench.tests[0]['runs'][0]['objects'])
    assert {psd, octave} <= set(bench.test_holds('Random'))
    # read, and not kept: it is the run's as long as it is made from it
    assert psd not in bench._tests[0]['runs'][0]['objects']


def test_objects_of_one_run_merged_stay_with_it(tmp_path):
    project = Project('Bench')
    record = project.add_run(golden(tmp_path))['record']
    source = next(name for name in project if isinstance(project[name], TimeHistory))
    psd = project.compute_psds(source)
    copy = project.duplicate(psd)[0]
    project._tests[0]['runs'][0]['objects'] += [psd, copy]
    project[copy].response_dof = np.array([f'{100 + k}Z+' for k in range(project[copy].num_records)])
    made = project.merge(psd, copy, name='Both')
    assert made in project.tests[0]['runs'][0]['objects']
    assert project.tests[0]['runs'][0]['record'] == record


# ---- two projects put together -----------------------------------------------------------------

def test_two_projects_put_together_keep_both_their_tests(bench, tmp_path):
    other = Project('Other')
    other.apply_setup(setup_of(golden(tmp_path, called='x')))
    other.add_run(another(tmp_path, 'b'))
    other.new_test('sine', 'Sweep')
    other.save(tmp_path / 'other.hforge')
    bench.save(tmp_path / 'bench.hforge')
    mine = shape(bench)
    bench.import_file(tmp_path / 'other.hforge')
    assert names(bench) == ['Random', 'Random (2)', 'Sweep'] and shape(bench)[:1] == mine
    second = bench.tests[1]
    assert second['setup'] == 'Random Setup (2)' and second['id'] == other.tests[0]['id']
    run, = second['runs']
    assert bench[run['record']].run_uid == 'b' and run['record'] in run['objects']
    assert not set(run['objects']) & set(bench.tests[0]['runs'][0]['objects'])
    # the same project again: a test's id is one test's
    bench.import_file(tmp_path / 'bench.hforge')
    idents = [test['id'] for test in bench.tests]
    assert len(idents) == len(set(idents)) == 4 and names(bench)[-1] == 'Random (3)'


# ---- a test's own verbs ------------------------------------------------------------------------

def test_a_test_is_named_for_its_module_and_no_two_alike():
    project = Project('Bench')
    assert [project.new_test(module) for module in ('random', 'random', 'mimo_random', 'series')] \
        == ['Random', 'Random (2)', 'MIMO Random', 'Test Series']
    assert project.rename_test('Random (2)', ' Axis X ') == 'Axis X'
    with pytest.raises(ValueError, match='another test is named'):
        project.rename_test('Random', 'Axis X')
    with pytest.raises(ValueError, match='cannot be empty'):
        project.rename_test('Random', '  ')
    with pytest.raises(ValueError, match='no test'):
        project.rename_test('Gone', 'X')
    with pytest.raises(ValueError, match='a test is of one of'):
        project.new_test('shaker')
    ident = project.tests[1]['id']
    assert project.rename_test(ident, 'Axis Y') == 'Axis Y' and project.tests[1]['id'] == ident


def test_a_test_starts_from_a_saved_setup_and_table(bench):
    bench.new_test('random', 'Axis Y', setup='Random Setup', table='Random Channel Table')
    assert bench.tests[1]['setup'] == 'Random Setup'
    with pytest.raises(ValueError, match='is a Sine test, and the setup is for Random'):
        bench.new_test('sine', setup='Random Setup')
    with pytest.raises(ValueError, match='no setup of its own'):
        bench.new_test('series', setup='Random Setup')
    with pytest.raises(ValueError, match='no setup named'):
        bench.new_test('random', setup='Random Channel Table')
    with pytest.raises(ValueError, match='no channel table named'):
        bench.new_test('random', table='Random Setup')
    assert len(bench.tests) == 2


def test_applying_again_changes_the_tests_own_setup_in_place(bench):
    ran = dict(bench[bench.tests[0]['runs'][0]['record']].config)
    setup = TestSetup.from_dict(bench['Random Setup'].as_dict())
    setup.config['df_hz'] = 7.0
    rows = rows_from_channel_table(bench['Random Channel Table'])
    rows[0]['sensitivity_mv_per_eu'] = 12.5
    held = set(bench)
    assert bench.apply_setup(setup, 'Random', channels=rows) == 'Random'
    assert set(bench) == held
    assert bench['Random Setup'].config['df_hz'] == 7.0
    assert bench['Random Channel Table']['sensitivity'][0] == '12.5'
    assert bench[bench.tests[0]['runs'][0]['record']].config == ran
    assert len(bench.tests[0]['runs']) == 1
    # the same again changes nothing, and is no line of the session
    lines = len(bench.journal)
    bench.apply_setup(setup, 'Random', channels=rows)
    assert len(bench.journal) == lines
    # without channels the table stays
    table = bench['Random Channel Table']
    setup.config['df_hz'] = 8.0
    bench.apply_setup(setup, 'Random')
    assert bench['Random Channel Table'] is table


def test_a_setup_two_tests_use_is_not_changed_for_one_of_them(bench):
    bench.new_test('random', 'Axis Y', setup='Random Setup', table='Random Channel Table')
    setup = TestSetup.from_dict(bench['Random Setup'].as_dict())
    setup.config['df_hz'] = 7.0
    bench.apply_setup(setup, 'Axis Y')
    first, second = bench.tests
    assert (first['setup'], second['setup']) == ('Random Setup', 'Axis Y Setup')
    assert 'df_hz' not in bench['Random Setup'].config


@pytest.mark.parametrize('started', ['told', 'gathered'])
def test_what_a_test_was_started_from_is_copied_at_the_first_apply(tmp_path, started):
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add('Master Setup', setup_of(folder))
    project.add('Master Table', channel_table_of_rows(_read(
        os.path.join(folder, 'table.json'))['rows']))
    if started == 'told':
        project.new_test('random', setup='Master Setup', table='Master Table')
    else:                                   # an older file: the run says which setup it ran
        project.add_run(folder)
        project._tests = []
    test, = project.tests
    assert test['setup'] == 'Master Setup' and 'own' not in test
    masters = {name: project_tests.content(project[name]) for name in ('Master Setup', 'Master Table')}
    # the same setup is a copy too: what is changed next is the test's
    for step in (None, 7.0, 8.0):
        setup = TestSetup.from_dict(project['Master Setup'].as_dict())
        if step:
            setup.config['df_hz'] = step
        project.apply_setup(setup, test['id'], channels=_read(
            os.path.join(folder, 'table.json'))['rows'])
        now, = project.tests
        assert (now['setup'], now['table']) == (
            f'{test["name"]} Setup', f'{test["name"]} Channel Table')
        assert {name: project_tests.content(project[name]) for name in masters} == masters
    project.save(tmp_path / 'saved.hforge')
    project = Project.open(tmp_path / 'saved.hforge')
    holds = project.test_holds(test['id'])
    assert now['setup'] in holds and now['table'] in holds and not masters.keys() & set(holds)
    project.remove_test(test['id'])
    assert set(project) == set(masters)


def test_a_test_started_from_a_setup_leaves_it_when_it_is_removed(tmp_path):
    project = Project('Bench')
    project.add('Master Setup', setup_of(golden(tmp_path)))
    project.new_test('random', 'A', setup='Master Setup')
    assert project_tests.removal_said(*project_tests.holds(project, 'A')) == (
        'A holds 0 runs. Removing it removes no object from the project. Master Setup stays: the '
        'test was started from it, and did not make it.')
    assert project.remove_test('A') == [] and set(project) == {'Master Setup'}


def test_the_table_a_run_recorded_is_no_other_tests_to_change_or_remove(tmp_path):
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    before = project_tests.content(project['Channel Table'])
    project.new_test('random', 'B', table='Channel Table')
    rows = rows_from_channel_table(project['Channel Table'])
    rows[0]['sensitivity_mv_per_eu'] = 12.5
    project.apply_setup(setup_of(folder), 'B', channels=rows)
    assert project_tests.content(project['Channel Table']) == before
    assert project.tests[1]['table'] == 'B Channel Table'
    assert sorted(project.remove_test('B')) == ['B Channel Table', 'B Setup']
    project.new_test('random', 'C', table='Channel Table')
    assert project.remove_test('C') == [] and 'Channel Table' in project


def test_a_setup_of_another_module_is_refused(bench):
    before = shape(bench)
    with pytest.raises(ValueError, match='Random is a Random test, and the setup is for Sine'):
        bench.apply_setup(TestSetup('sine', {'a': 1}), 'Random')
    with pytest.raises(ValueError, match='row 1: "index"'):
        bench.apply_setup(TestSetup('random', {'a': 1}), 'Random', channels=[{}])
    assert shape(bench) == before and bench['Random Setup'].config != {'a': 1}


def test_removing_a_test_removes_what_it_holds_and_no_folder(bench, tmp_path):
    bench.add('Kept', TestSetup('sine', {'a': 1}))
    bench.new_test('random', 'Axis Y', table='Random Channel Table')
    holds = bench.test_holds('Random')
    assert 'Random Channel Table' not in holds and 'Random Setup' in holds
    folder = tmp_path / 'random'
    files = sorted(os.listdir(folder))
    assert bench.remove_test('Random') == holds
    assert set(bench) == {'Kept', 'Random Channel Table'} and names(bench) == ['Axis Y']
    assert sorted(os.listdir(folder)) == files
    assert not list(bench.data_index)


def test_what_removing_does_is_said_in_words(bench):
    entry, goes, stays = project_tests.holds(bench, 'Random')
    assert project_tests.removal_said(entry, goes, stays) == (
        f'Random holds 1 run. Removing it removes {len(goes)} objects from the project. '
        'The run\'s folder on the disk stays.')
    bench.new_test('random', 'B', setup='Random Setup')
    assert 'Random Setup stays: another test uses it.' in project_tests.removal_said(
        *project_tests.holds(bench, 'B'))


def test_a_session_replays_its_tests(tmp_path):
    folder = golden(tmp_path)
    project = Project('Bench')
    project.apply_setup(setup_of(folder), channels=_read(
        os.path.join(folder, 'table.json'))['rows'])
    project.add_run(folder)
    project.rename_test(project.tests[0]['id'], 'Axis X')
    project.new_test('sine')
    project.add_run(another(tmp_path, 'b'), test=project.tests[0]['id'])
    project.add_run(golden(tmp_path, 'sine'))
    project.remove_test('Sine')
    space = {}
    exec(project.session_script(), space)               # noqa: S102
    assert shape(space['project']) == shape(project)
    assert not any(test['id'] in line for test in project.tests for line in project.journal)


def test_a_project_says_its_tests():
    project = Project('Bench')
    project.new_test('random')
    assert '  Tests: Random (0 runs)' in repr(project).splitlines()


# ---- files --------------------------------------------------------------------------------------

@pytest.mark.parametrize('suffix', ['.hforge', '.mat', '.h5'])
def test_every_project_format_keeps_the_tests(tmp_path, suffix):
    project = Project('Bench')
    project.apply_setup(TestSetup('random', {'a': 1}))
    project.new_test('sine', 'Sweep')
    path = str(tmp_path / f'bench{suffix}')
    if suffix == '.hforge':
        project.save(path)
    else:
        hertzforge.io.export_file(project, path)
    assert Project.open(path).tests == project.tests


def test_an_escdf_file_keeps_the_runs_of_a_test(bench, tmp_path):
    hertzforge.io.export_file(bench, str(tmp_path / 'bench.h5'))
    back = Project.open(tmp_path / 'bench.h5').tests
    assert [run['record'] for run in back[0]['runs']] == [
        run['record'] for run in bench.tests[0]['runs']]


def test_a_project_with_no_test_is_stored_as_it_always_was(tmp_path):
    import h5py

    project = Project('Bench')
    project.save(tmp_path / 'a.hforge')
    with h5py.File(tmp_path / 'a.hforge') as file:
        assert 'tests' not in file
    assert native.glance(tmp_path / 'a.hforge')['tests'] is None
    project.new_test('random')
    project.save(tmp_path / 'a.hforge')
    assert native.glance(tmp_path / 'a.hforge') == {'title': 'Bench', 'id': None, 'runs': 0, 'tests': 1}


def test_what_a_later_build_wrote_of_a_test_is_kept(tmp_path):
    later = [{'id': 'x', 'name': 'T', 'module': 'a_later_module', 'color': 'blue', 'runs': []}]
    project = Project('Bench', tests=later)
    project.save(tmp_path / 'a.hforge')
    back = Project.open(tmp_path / 'a.hforge')
    assert back._tests[0]['color'] == 'blue' and names(back) == ['T']


def test_a_run_whose_data_is_not_at_hand_is_still_in_its_test(tmp_path, monkeypatch):
    monkeypatch.setattr(native, 'REFERENCE_FROM_BYTES', 1)
    folder = golden(tmp_path)
    project = Project('Bench')
    project.add_run(folder)
    assert project.references                            # held by reference, not copied
    project.save(tmp_path / 'a.hforge')
    whole = Project.open(tmp_path / 'a.hforge').tests
    file = run_convert.default_output(folder)
    os.rename(file, file + '.away')
    away = Project.open(tmp_path / 'a.hforge')
    assert away.unresolved and away.tests[0]['runs'] == []
    away.save(tmp_path / 'a.hforge')
    os.rename(file + '.away', file)
    assert Project.open(tmp_path / 'a.hforge').tests == whole
    assert set(away.remove_test('Random')) >= set(away.unresolved) and not away.unresolved


# ---- files saved before projects held tests ----------------------------------------------------

def _old(tmp_path, *folders, setups=()):
    """A project file of those runs as it was saved before it held tests."""
    project = Project('Old')
    project.add('Something', TestSetup('sine', {'a': 1}))
    for folder in folders:
        project.import_file(folder)
    for name, setup in setups:
        project.add(name, setup)
    assert project._tests == []
    project.save(tmp_path / 'old.hforge')
    return str(tmp_path / 'old.hforge')


def test_the_runs_of_an_older_file_are_gathered_by_the_setup_they_ran(tmp_path):
    first, second = golden(tmp_path), another(tmp_path, 'b', at=60.0)
    path = _old(tmp_path, second, first, golden(tmp_path, 'srs'),
                setups=[('Bracket X', setup_of(first)), ('Copy', setup_of(first))])
    project = Project.open(path)
    test, = project.tests
    assert (test['name'], test['module'], test['setup'], test['kept']) == (
        'Bracket X', 'random', 'Bracket X', False)
    assert [project[run['record']].run_uid for run in test['runs']] == ['golden-random', 'b']
    loose, = project.runs_in_no_test
    assert project[loose['record']].test == 'srs'
    members = [set(run['objects']) for run in (*test['runs'], loose)]
    assert sum(map(len, members)) == len(set().union(*members)) == len(project) - 3
    # nothing was written, and the same test is found each time
    assert project._tests == [] and project.journal == Project.open(path).journal[:1]
    assert Project.open(path).tests == project.tests
    # its id is good to use, and it is kept by the first change
    project.rename_test(test['id'], 'Axis X')
    kept, = project.tests
    assert (kept['id'], kept['name'], kept['kept'], len(kept['runs'])) == (
        test['id'], 'Axis X', True, 2)
    assert len(project.runs_in_no_test) == 1


def test_a_run_added_to_an_older_file_joins_the_test_it_is_shown_in(tmp_path):
    first = golden(tmp_path)
    project = Project.open(_old(tmp_path, first, setups=[('Bracket X', setup_of(first))]))
    ident = project.tests[0]['id']
    # an earlier run, so the test's first run is another one now
    added = project.add_run(another(tmp_path, 'b', at=-60.0))
    assert (added['test'], added['made_test'], added['by']) == ('Bracket X', False, 'setup')
    assert (project.tests[0]['id'], len(project.tests[0]['runs'])) == (ident, 2)


def test_what_was_linked_with_a_run_by_a_person_is_not_the_runs(tmp_path):
    from hertzforge.core.geometry import Geometry

    folder = golden(tmp_path)
    project = Project.open(folder)
    project.add('Bracket', Geometry(np.array([1, 2]), np.zeros((2, 3))))
    project.link('Bracket', next(iter(project)))
    run, = project.runs_in_no_test
    assert 'Bracket' in project.object_group_of(run['record'])
    assert 'Bracket' not in run['objects']


@pytest.mark.parametrize('path', CORPUS, ids=os.path.basename)
def test_a_corpus_file_opens_with_its_tests_read_and_nothing_written(path, tmp_path):
    path = shutil.copy(path, tmp_path)
    try:
        project = Project.open(path)
    except hertzforge.project.SingleObjectFile:
        pytest.skip('one object, no project')
    journal = list(project.journal)
    listed = [run['record'] for test in project.tests for run in test['runs']] + [
        run['record'] for run in project.runs_in_no_test]
    assert sorted(listed) == sorted(project_tests.records_in(project))
    assert project._tests == [] and project.journal == journal
    project.save(tmp_path / 'again.hforge')
    assert Project.open(tmp_path / 'again.hforge').tests == project.tests


def test_a_table_is_a_channel_table(bench):
    assert isinstance(bench['Random Channel Table'], ChannelTable)
