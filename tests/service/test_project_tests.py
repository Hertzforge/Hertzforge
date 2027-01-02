"""The tests of a project over the protocol: the summary a tree lists, the requests that change
them, and a run's folder added to one."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil

import pytest
import run_folders
from test_project_tests import GOLDEN, RUNS, _grown, another, golden, setup_of

from hertzforge import Project
from hertzforge.core.test_setup import TestSetup
from hertzforge.io import atomic
from hertzforge.service import agent_levels, bring_in, project_tests, projects
from hertzforge.service.protocol import ProtocolError

from .specify_clients import Client
from .test_projects import CORPUS, _exchange


def ask(*requests):
    return [got[-1] for got in asyncio.run(_exchange(list(requests)))]


@pytest.mark.parametrize('run, module', RUNS.items())
def test_the_summary_lists_a_run_of_every_module(tmp_path, validate, run, module):
    folder = golden(tmp_path, run)
    added, = ask(('project.add_run', {'path': folder}))
    out = added['result']
    validate(out, 'projectAddRunResult')
    test, = out['project']['tests']
    held, = test['runs']
    with open(os.path.join(folder, 'run.json'), encoding='utf-8') as file:
        manifest = json.load(file)
    stopped = module in ('explorer', 'recorder')
    assert (out['test'], test['module'], held['module']) == (test['id'], module, module)
    assert (held['record'], held['run_uid'], held['source'], held['run_folder']) == (
        out['record'], manifest['run_uid'], 'SIM', folder)
    assert (held['state'], held['label']) == (
        ('stopped', 'Stopped') if stopped else ('complete', 'Complete'))
    assert held['left'] == out['left'] == [] and 'left_in' not in held
    assert held['started_unix'] == manifest['start']['unix'] and held['ended_unix']
    # every object is listed once, the run's all among the project's
    assert sorted(held['objects']) == sorted(each['name'] for each in out['project']['objects'])
    assert out['project']['runs'] == [] and out['project']['modified']


def test_a_run_joins_the_empty_project_that_is_open(tmp_path):
    folder = golden(tmp_path)
    _new, added, again, saved, once_more = ask(
        ('project.new', {'title': 'Bracket Qual', 'details': {'article': 'Bracket'}}),
        ('project.add_run', {'path': folder}),
        ('project.add_run', {'path': os.path.join(folder, 'run.json')}),
        ('project.save', {'path': str(tmp_path / 'saved.hforge')}),
        ('project.add_run', {'path': folder}))
    project = added['result']['project']
    assert (project['title'], project['file'], project['details']['article']) == (
        'Bracket Qual', None, 'Bracket')
    assert (added['result']['was'], again['result']['was']) == ('added', 'already')
    assert again['result']['project']['tests'] == project['tests']
    # one it holds already does not mark a saved project modified
    assert not saved['result']['project']['modified']
    assert not once_more['result']['project']['modified']


def test_a_run_that_was_aborted_or_never_ended_says_so(tmp_path):
    aborted = golden(tmp_path, called='a', run={'run_uid': 'a'}, end={
        'end': {'outcome': 'aborted'}, 'outcome': {'reason': 'abort'}})
    cut = golden(tmp_path, called='b', run={'run_uid': 'b', 'complete': False}, end=None)
    first, second = ask(('project.add_run', {'path': aborted}), ('project.add_run', {'path': cut}))
    assert 'notes' not in first['result']
    assert any('did not end cleanly' in note for note in second['result']['notes'])
    runs = [run for test in second['result']['project']['tests'] for run in test['runs']]
    assert {run['run_uid']: (run['state'], run['label'], run['ended_unix'] is None)
            for run in runs} == {'a': ('aborted', 'Aborted', False),
                                 'b': ('did_not_end', 'Did Not End', True)}


def test_long_histories_stay_in_the_folder_and_are_listed(tmp_path, validate, monkeypatch):
    monkeypatch.setattr('hertzforge.io.run_convert.HISTORIES_UP_TO_BYTES', 1000)
    folder = golden(tmp_path)
    before = sorted(os.listdir(folder))
    first, saved, whole, again, bad = ask(
        ('project.add_run', {'path': folder}),
        ('project.save', {'path': str(tmp_path / 'saved.hforge')}),
        ('project.add_run', {'path': folder, 'histories': 'all'}),
        ('project.add_run', {'path': folder}),
        ('project.add_run', {'path': folder, 'histories': 'some'}))
    out = first['result']
    validate(out, 'projectAddRunResult')
    validate(out['project'], 'project')
    run, = out['project']['tests'][0]['runs']
    assert run['left'] == out['left'] and {each['name'] for each in out['left']} == {
        'inputs', 'drives'}
    assert run['left_in'] == folder == run['run_folder']
    assert not {'inputs', 'drives'} & {each['name'] for each in out['project']['objects']}
    out = whole['result']
    validate(out, 'projectAddRunResult')
    run, = out['project']['tests'][0]['runs']
    assert (out['was'], out['left'], run['left'], 'left_in' in run) == ('updated', [], [], False)
    assert {'inputs', 'drives'} <= set(run['objects'])
    assert not saved['result']['project']['modified'] and out['project']['modified']
    assert again['result']['was'] == 'already'
    assert '"auto", "all" or "none"' in bad['error']['message']
    assert sorted(os.listdir(folder)) == sorted([*before, 'random.hforge'])


def test_a_run_stopped_by_the_service_says_so(tmp_path, validate):
    folder = golden(tmp_path, end={'end': {'outcome': 'operator_stop'},
                                   'outcome': {'reason': 'safe_stop'}})
    added, = ask(('project.add_run', {'path': folder}))
    validate(added['result'], 'projectAddRunResult')
    run, = added['result']['project']['tests'][0]['runs']
    assert (run['state'], run['label']) == ('stopped_by_service', 'Stopped by the Service')


def test_an_update_says_what_it_kept(tmp_path):
    folder = run_folders.random_run(str(tmp_path / 'run'), complete=False)
    client = Client(Project('Bench'))
    client.ask('project.add_run', path=folder)
    client.project['inputs'].comment[0] = 'Mounted on the lid'
    client.project.remove('drives')
    _grown(folder)
    answer = client.ask('project.add_run', path=folder)
    assert answer.ok and answer.result['was'] == 'updated'
    said = ' '.join(answer.result['notes'])
    assert 'inputs was changed in this project and is kept as it is' in said
    assert 'drives has changed in the run since, and was removed from this project' in said


def test_a_source_the_record_does_not_say_is_said_to_be_missing(tmp_path):
    state = projects.OpenProject(Project('T'))
    project_tests.add_run(state, {'path': golden(tmp_path)})
    record = state.project[state.project.tests[0]['runs'][0]['record']]
    record.source = None
    run, = project_tests.listed(state.project, {})['tests'][0]['runs']
    assert run['source'] is None and 'run_folder' not in run


def test_a_test_is_made_applied_run_renamed_and_removed(tmp_path, validate):
    folder = golden(tmp_path)
    setup = setup_of(folder).as_dict()
    with open(os.path.join(folder, 'table.json'), encoding='utf-8') as file:
        rows = json.load(file)['rows']
    made, = ask(('project.new_test', {'module': 'random', 'name': 'Axis X'}))
    validate(made['result'], 'projectTestResult')
    client = Client(Project('T'))
    test = client.ask('project.new_test', module='random', name='Axis X').result['test']
    validate({'test': test, 'setup': setup, 'channels': rows, 'environments': {}},
             'projectApplySetupParams')
    applied = client.ask('project.apply_setup', test=test, setup=setup, channels=rows).result
    validate(applied, 'projectApplySetupResult')
    assert (applied['test'], applied['setup'], applied['table']) == (
        test, 'Axis X Setup', 'Axis X Channel Table')
    added = client.ask('project.add_run', path=folder).result
    assert (added['test'], added['by']) == (test, 'setup')
    renamed = client.ask('project.rename_test', test=test, name='Axis Y').result
    assert renamed['test'] == test and renamed['project']['tests'][0]['name'] == 'Axis Y'
    holds = client.ask('project.test_holds', test=test).result
    validate(holds, 'projectTestHoldsResult')
    assert holds['runs'] == 1 and holds['said'].startswith('Axis Y holds 1 run.')
    removed = client.ask('project.remove_test', test=test).result
    validate(removed, 'projectRemoveTestResult')
    assert removed['removed'] == holds['objects']
    assert (removed['project']['tests'], removed['project']['objects']) == ([], [])
    assert os.path.isfile(os.path.join(folder, 'run.json'))


def test_an_opening_of_a_project_is_named_and_only_it_takes_a_run_of_it(tmp_path, validate):
    folder, client = golden(tmp_path), Client(Project('Alpha'))
    first = client.ask('project.new', title='Alpha', folder=str(tmp_path / 'p')).result['project']
    validate(first, 'project')
    names = {first['opened']}
    for method, params in (('project.retitle', {'title': 'Alpha B'}), ('project.save', {}),
                           ('project.save', {'path': str(tmp_path / 'p' / 'C.hforge')})):
        names.add(client.ask(method, **params).result['project']['opened'])
    assert names == {first['opened']}
    again = client.ask('project.open', path=str(tmp_path / 'p' / 'C.hforge')).result['project']
    beta = client.ask('project.new', title='Beta').result['project']
    assert len({first['opened'], again['opened'], beta['opened']}) == 3
    refused = client.ask('project.add_run', path=folder, opened=again['opened'])
    assert (refused.error['reason'], client.ask('project.new_test', module='random')
            .result['project']['objects']) == ('other_project', [])
    for held, (method, params) in enumerate((
            ('project.new_test', {'module': 'random'}),
            ('project.apply_setup', {'setup': setup_of(folder).as_dict()})), start=2):
        refused = client.ask(method, **params, opened=again['opened'])
        assert refused.error['reason'] == 'other_project'
        taken = client.ask(method, **params, opened=beta['opened']).result['project']
        assert len(taken['tests']) == held
    assert client.ask('project.add_run', path=folder, opened=beta['opened']).result['was'] == 'added'


def test_a_project_has_an_id_of_its_own_that_its_file_keeps(tmp_path, validate):
    client = Client(Project('Alpha'))
    here = lambda name: str(tmp_path / f'{name}.hforge')
    alpha = client.ask('project.new', title='Alpha', path=here('Alpha')).result['project']
    validate(alpha, 'project')
    same = [client.ask('project.retitle', title='Alpha B').result['project'],
            client.ask('project.save').result['project'],
            client.ask('project.save', path=here('Alpha')).result['project'],
            client.ask('project.open', path=here('Alpha')).result['project']]
    assert {each['id'] for each in same} == {alpha['id']}
    assert not any(each['id_new'] for each in [alpha, *same])
    os.replace(here('Alpha'), here('Moved'))
    other = client.ask('project.new', title='Alpha', path=here('Alpha')).result['project']
    assert other['id'] != alpha['id']


def test_a_save_as_is_a_project_of_its_own_where_the_old_file_stays(tmp_path):
    client = Client(Project('T'))
    here = lambda name: str(tmp_path / f'{name}.hforge')
    ids = lambda *names: [Project.open(here(name)).identity for name in names]
    job1 = client.ask('project.new', title='Job1').result['project']
    # the first save of a project that was in no file keeps it
    assert client.ask('project.save', path=here('Job1')).result['project']['id'] == job1['id']
    job2 = client.ask('project.save', path=here('Job2')).result['project']
    assert job2['opened'] == job1['opened']
    assert job2['id'] != job1['id'] and ids('Job1', 'Job2') == [job1['id'], job2['id']]
    # an exchange file is another one too, and the project open stays with its own
    exported = client.ask('project.save', path=str(tmp_path / 'out.mat'), leave_out=True)
    assert exported.result['project']['id'] == job2['id']
    assert Project.open(str(tmp_path / 'out.mat')).identity not in (None, job1['id'], job2['id'])
    # its file was given another name behind it: there is nothing left behind
    os.replace(here('Job2'), here('Aside'))
    os.remove(here('Aside'))
    assert client.ask('project.save', path=here('Job3')).result['project']['id'] == job2['id']
    # a save that is refused changes nothing
    (tmp_path / 'folder.hforge').mkdir()
    assert not client.ask('project.save', path=here('folder')).ok
    assert client.ask('project.save').result['project']['id'] == job2['id']


def test_what_is_for_another_project_is_refused_by_its_id_and_its_file(tmp_path):
    client = Client(Project('T'))
    here = lambda name: str(tmp_path / f'{name}.hforge')
    first = client.ask('project.new', title='Home', path=here('Home')).result['project']
    home = {'opened': first['opened'], 'id': first['id'], 'file': first['file']}

    def taken(home, **more):
        reply = client.ask('project.new_test', module='random', home=home, **more)
        assert reply.ok or reply.error['reason'] == 'other_project'
        return reply.ok

    assert taken(home) and taken({'opened': first['opened']})
    # a Save As is the project that is open, and not the one its first file is
    client.ask('project.save', path=here('Next'))
    assert taken(home) and not taken({**home, 'opened': 'before'})
    client.ask('project.open', path=here('Home'))
    assert taken(home) and taken({**home, 'file': str(tmp_path / '.' / 'Home.hforge')})
    # a copy on the disk has the id, and is not the file
    shutil.copy(here('Home'), here('Copy'))
    client.ask('project.open', path=here('Copy'))
    assert not taken(home)
    # wherever the file is by now: a copy it was renamed beside has its id too
    said = lambda *paths: [(each['exists'], each['gone'], each['id']) for each in client.ask(
        'project.describe', paths=list(paths)).result['files']]
    assert said(here('Home')) == [(True, False, first['id'])]
    os.replace(here('Home'), here('Moved'))
    assert said(here('Home'), str(tmp_path / 'no drive' / 'Home.hforge')) == [
        (False, True, None), (False, False, None)]
    for file in ('Copy', 'Moved'):
        client.ask('project.open', path=here(file))
        assert not taken(home)
        assert not taken({**home, 'file': str(tmp_path / 'no drive' / 'Home.hforge')})
    # and the same file by another spelling of its path is that file
    os.replace(here('Moved'), here('Home'))
    os.symlink(tmp_path, tmp_path / 'link')
    linked = client.ask('project.open', path=str(tmp_path / 'link' / 'Home.hforge')).result['project']
    assert linked['file'] != first['file'] and linked['key'] == first['key']
    assert taken(home)
    client.ask('project.new', title='T')
    assert not taken({**home, 'id': 'another'})
    assert not taken({'opened': 'before', 'id': first['id'], 'file': None})
    assert client.ask('project.new_test', module='random', home={'path': 'x'}).error['code'] == \
        'bad_request'


def test_what_was_for_a_file_from_before_ids_needs_the_test_it_was_in(tmp_path):
    client = Client(Project('T'))
    folder, old = golden(tmp_path), Project('Old')
    old.new_test('random')
    path, name = old.save(str(tmp_path / 'old.hforge')), old.tests[0]['id']
    was = client.ask('project.open', path=path).result['project']
    home = {'opened': was['opened'], 'id': was['id'], 'id_new': True, 'file': path}
    client.ask('project.open', path=path)
    setup = setup_of(folder).as_dict()
    assert client.ask('project.apply_setup', setup=setup, home=home).error['reason'] == \
        'other_project'
    assert client.ask('project.apply_setup', setup=setup, home=home, test=name).ok


def test_a_file_from_before_ids_is_given_one_that_waits_for_its_save(tmp_path, validate):
    path = Project('Old').save(str(tmp_path / 'old.hforge'))
    client = Client(Project('T'))
    first = client.ask('project.open', path=path).result['project']
    validate(first, 'project')
    assert (first['id_new'], first['modified'], Project.open(path).identity) == (True, False, None)
    assert client.ask('project.open', path=path).result['project']['id'] != first['id']
    saved = client.ask('project.save').result['project']
    again = client.ask('project.open', path=path).result['project']
    assert (saved['id_new'], again['id_new'], again['id']) == (False, False, saved['id'])


def test_a_save_under_a_name_another_file_has_can_ask_first(tmp_path):
    client, there = Client(Project('T')), str(tmp_path / 'there.hforge')
    Project('Other').save(there)
    client.ask('project.new', title='Mine', path=str(tmp_path / 'mine.hforge'))
    # as it is typed, with no suffix
    asked = client.ask('project.save', path=there[:-len('.hforge')], ask_replace=True)
    assert (asked.error['reason'], asked.error['detail']['path']) == ('file_exists', there)
    assert Project.open(there).name == 'Other'
    # the answer is for the file as it was then: one changed since is asked about again
    seen = asked.error['detail']['seen']
    Project('Newer').save(there, overwrite=True)
    again = client.ask('project.save', path=there, ask_replace=True, seen=seen)
    assert (again.error['reason'], Project.open(there).name) == ('file_exists', 'Newer')
    assert 'was changed' in again.error['message'] and again.error['detail']['seen'] != seen
    # its own file, and a name that is free, are not asked about
    assert client.ask('project.save', path=str(tmp_path / 'mine.hforge'), ask_replace=True).ok
    assert client.ask('project.save', path=str(tmp_path / 'free'), ask_replace=True).ok
    assert client.ask('project.save', path=there, ask_replace=True,
                      seen=again.error['detail']['seen']).ok
    assert Project.open(there).name == 'Mine'


def test_a_save_over_a_changed_file_is_of_the_change_that_was_shown(tmp_path):
    client, there = Client(Project('T')), str(tmp_path / 'there.hforge')
    client.ask('project.new', title='Mine', path=there)
    shown = []
    for name in ('First', 'Second'):
        Project(name).save(there, overwrite=True)
        said = client.ask('project.save', overwrite=bool(shown), **({'seen': shown[0]} if shown else {}))
        assert said.error['reason'] == 'file_changed' and Project.open(there).name == name
        shown.insert(0, said.error['detail']['seen'])
    assert client.ask('project.save', overwrite=True, seen=shown[0]).ok
    assert Project.open(there).name == 'Mine'


def test_a_setup_changed_since_the_last_run_says_which_run(tmp_path, validate):
    folder, client = golden(tmp_path), Client(Project('T'))
    setup = setup_of(folder).as_dict()
    test = client.ask('project.apply_setup', setup=setup).result['test']
    added = client.ask('project.add_run', path=folder).result
    assert 'changed_since' not in added['project']['tests'][0]
    # who ran it and what for is the run's own, and no change of the setup
    told = {**setup, 'config': {**setup['config'], 'operator': 'Another', 'notes': 'Again'}}
    same = client.ask('project.apply_setup', test=test, setup=told).result['project']['tests'][0]
    assert 'changed_since' not in same
    new = {**setup, 'config': {**setup['config'], 'sample_rate_hz': 1.0}}
    changed = client.ask('project.apply_setup', test=test, setup=new).result['project']
    validate(changed, 'project')
    assert changed['tests'][0]['changed_since'] == added['record']


def test_a_setup_goes_only_over_what_it_was_applied_over(tmp_path, validate):
    """A drive limit that waited does not take the place of a newer one, whoever changed that, and
    neither does it where the channel table alone is another."""
    folder, client = golden(tmp_path), Client(Project('T'))
    setup = setup_of(folder).as_dict()
    with open(os.path.join(folder, 'table.json'), encoding='utf-8') as file:
        rows = json.load(file)['rows']

    def limited(volts):
        return {**setup, 'config': {**setup['config'], 'drive_vpk_ceiling': volts}}

    def mark(answer):
        return answer.result['project']['tests'][0]['mark']

    first = client.ask('project.apply_setup', setup=limited(2.0), channels=rows)
    validate(first.result, 'projectApplySetupResult')
    test, over = first.result['test'], mark(first)
    newer = client.ask('project.apply_setup', test=test, setup=limited(1.8), over=over)
    assert newer.ok and mark(newer) != over
    held = client.project.tests[0]
    journal, there = list(client.project.journal), client.project[held['setup']]
    waited = {'test': test, 'setup': limited(1.5), 'channels': rows, 'over': over}
    validate(waited, 'projectApplySetupParams')
    client.connection.project.modified = False
    late = client.ask('project.apply_setup', **waited)
    assert (late.error['code'], late.error['reason'], late.error['detail']) == (
        'refused', 'setup_changed', {'mark': mark(newer)})
    assert 'has changed since' in late.error['message']
    assert client.project[held['setup']] == there and list(client.project.journal) == journal
    assert client.project.tests[0] == held and not client.connection.project.modified
    # what the test holds already is no change, whatever it was applied over
    assert mark(client.ask('project.apply_setup', test=test, setup=limited(1.8), over=over)) == mark(newer)
    # the table is a part of what it was applied over
    moved = [{**rows[0], 'description': 'Moved'}, *rows[1:]]
    table = client.ask('project.apply_setup', test=test, setup=limited(1.8), channels=moved)
    assert mark(table) != mark(newer)
    assert client.ask('project.apply_setup', test=test, setup=limited(1.5), over=mark(newer)
                      ).error['reason'] == 'setup_changed'
    # and the mark is the same in the file, whichever kind it is
    for suffix in ('hforge', 'mat', 'h5'):
        path = str(tmp_path / f'kept.{suffix}')
        client.project.save(path)
        assert Client(Project.open(path)).ask('project.setups').ok
        opened = projects.summary(projects.open_file({'path': path}))
        assert opened['tests'][0]['mark'] == mark(table), suffix


def test_a_test_with_no_setup_yet_has_a_mark_too():
    client = Client(Project('T'))
    made = client.ask('project.new_test', module='random').result
    over = made['project']['tests'][0]['mark']
    setup = {'module': 'random', 'config': {'a': 1}}
    assert client.ask('project.apply_setup', test=made['test'], setup=setup, over=over).ok
    assert client.ask('project.apply_setup', test=made['test'], over=over,
                      setup={**setup, 'config': {'a': 2}}).error['reason'] == 'setup_changed'
    # one that was applied where there was no such test goes over none
    assert client.ask('project.apply_setup', test=made['test'], over=None,
                      setup={**setup, 'config': {'a': 2}}).error['reason'] == 'setup_changed'


@pytest.mark.parametrize('suffix', ['mat', 'h5', 'escdf'])
def test_a_save_to_an_exchange_format_is_an_export(tmp_path, suffix):
    """What was added stays unsaved until the project's own file has it."""
    folder, client = golden(tmp_path), Client(Project('T'))
    out, own = str(tmp_path / f'out.{suffix}'), str(tmp_path / 'own.hforge')
    client.ask('project.add_run', path=folder)
    # with no file of its own the project has none after it either
    first = client.ask('project.save', path=out, leave_out=True).result
    assert (first['path'], first['project']['file'], first['project']['modified']) == (out, None, True)
    # what stays true once the project changes or is saved, apart from what does not
    assert re.fullmatch(rf'out\.{suffix} was written at \d\d:\d\d with the project as it was then\.',
                        first['export']['note'])
    assert first['export']['unsaved'] == ('The project itself is still not saved: save it as '
                                          '.hforge.')
    assert 'not saved' not in ' '.join(first.get('notes', []))
    saved = client.ask('project.save', path=own).result
    assert not saved['project']['modified'] and not {'notes', 'export'} & set(saved)
    # one with nothing unsaved is saved still
    again = client.ask('project.save', path=out, leave_out=True).result
    assert not again['project']['modified'] and 'export' not in again
    client.ask('project.new_test', module='sine')
    by = client.connection.project.saved_by
    answer = client.ask('project.save', path=out, leave_out=True).result
    assert answer['export']['unsaved'] == 'The project itself is still not saved in own.hforge.'
    other = answer['project']
    assert (other['file'], other['modified'], client.connection.project.saved_by) == (own, True, by)
    # opened from such a file, that is its own
    client = Client(Project.open(out))
    client.ask('project.new_test', module='shock')
    assert not client.ask('project.save', leave_out=True).result['project']['modified']


@pytest.mark.parametrize('method, params, words', [
    ('project.new_test', {'module': 'shaker'}, 'a test is of one of'),
    ('project.new_test', {'module': 'random', 'name': ' '}, 'is a name, not empty'),
    ('project.rename_test', {'test': 'Gone', 'name': 'X'}, 'no test'),
    ('project.test_holds', {'test': 'Gone'}, 'no test'),
    ('project.remove_test', {'test': 'Gone'}, 'no test'),
    ('project.apply_setup', {'setup': {'module': 'sine', 'config': {'a': 1}}, 'test': 'Random'},
     'the setup is for Sine'),
    ('project.apply_setup', {'setup': {'module': 'sine'}}, 'needs "setup"'),
    ('project.add_run', {'path': '{folder}', 'test': 'Gone'}, 'no test'),
    ('project.add_run', {'path': '{empty}'}, 'not a run folder'),
    ('project.add_run', {'path': '{gone}'}, 'is not there: it was moved')])
def test_a_refusal_is_in_words_and_changes_nothing(tmp_path, method, params, words):
    (tmp_path / 'empty').mkdir()
    at = {'{folder}': golden(tmp_path), '{empty}': str(tmp_path / 'empty'),
          '{gone}': str(tmp_path / 'gone')}
    client = Client(Project('T'))
    client.ask('project.new_test', module='random')
    client.connection.project.modified = False
    before = (client.project.tests, list(client.project.journal))
    answer = client.ask(method, **{key: at.get(value, value) if isinstance(value, str) else value
                                   for key, value in params.items()})
    assert not answer.ok and words in answer.said, answer.said
    assert (client.project.tests, list(client.project.journal)) == before
    assert not client.connection.project.modified and not list(client.project)


def test_a_run_that_fails_after_it_came_in_changes_nothing(tmp_path, monkeypatch):
    state = projects.OpenProject(Project('T'))
    state.project.new_test('random')
    before = state.project.tests

    def late(project, path, *_rest):
        project.add_run(path)
        raise ValueError('not after all')
    monkeypatch.setattr(bring_in, 'run_into', late)
    with pytest.raises(ProtocolError, match='random could not be read'):
        project_tests.add_run(state, {'path': golden(tmp_path)})
    assert (state.project.tests, list(state.project), state.modified) == (before, [], False)


def test_opening_an_older_file_gathers_its_runs_and_marks_nothing(tmp_path, validate):
    first = golden(tmp_path)
    old = Project('Old')
    old.import_file(first)
    old.import_file(another(tmp_path, 'b', at=60.0))
    old.import_file(golden(tmp_path, 'srs'))
    old.add('Bracket X', setup_of(first))
    old.save(tmp_path / 'old.hforge')
    path = str(tmp_path / 'old.hforge')
    opened, described = ask(('project.open', {'path': path}),
                            ('project.describe', {'paths': [path]}))
    project = opened['result']['project']
    validate(project, 'project')
    test, = project['tests']
    assert (test['name'], test['setup'], test['kept'], len(test['runs'])) == (
        'Bracket X', 'Bracket X', False, 2)
    assert [run['module'] for run in project['runs']] == ['srs'] and not project['modified']
    assert (described['result']['files'][0]['tests'], described['result']['files'][0]['runs']) == (
        None, 3)


def test_a_file_with_no_run_has_no_tests():
    opened, = ask(('project.open', {'path': str(CORPUS / 'schema1.hforge')}))
    project = opened['result']['project']
    assert (project['tests'], project['runs'], project['modified']) == ([], [], False)


def test_what_an_agent_needs_for_each():
    level = {verb: agent_levels.level_of(f'project.{verb}', {}) for verb in (
        'test_holds', 'new_test', 'rename_test', 'remove_test', 'add_run', 'apply_setup')}
    assert level.pop('test_holds') == agent_levels.OBSERVE
    assert level.pop('apply_setup') == agent_levels.PREPARE
    assert set(level.values()) == {agent_levels.PLAN}
    refused = Client(Project('T'), 'agent', agent_levels.PLAN).ask(
        'project.apply_setup', setup=TestSetup('random', {'a': 1}).as_dict())
    assert not refused.ok


def test_every_module_has_a_run_here():
    from hertzforge.core.test_setup import MODULES

    assert set(RUNS.values()) == set(MODULES) and os.path.isdir(GOLDEN)


@pytest.mark.parametrize('method', ['project.open', 'project.import'])
def test_opening_a_run_folder_gives_what_a_person_saved_last_and_names_the_other(tmp_path, method):
    folder = golden(tmp_path)
    mine = Project.open(folder)
    mine.rename('inputs', 'Accels')
    mine.save(mine.file)
    Client(Project('Another')).ask('project.add_run', path=folder)
    assert os.path.exists(os.path.join(folder, 'random (2).hforge'))
    client = Client(Project('Bench'))
    said = client.ask(method, path=folder).result
    assert 'Accels' in client.project
    assert not [note for note in said.get('notes', ()) if 'random' in note]
    second = Project.open(os.path.join(folder, 'random (2).hforge'))
    second.save(second.file)
    later = os.path.getmtime(second.file) + 10
    os.utime(mine.file, (later, later))
    client = Client(Project('Bench'))
    said = client.ask(method, path=folder).result
    assert 'Accels' in client.project
    assert any(note.startswith('random (2).hforge in the same run folder may hold saved work')
               for note in said['notes']), said['notes']


def test_a_project_says_the_one_name_of_its_file_and_so_does_a_question_about_it(tmp_path, validate):
    client = Client(Project('T'))
    assert client.ask('project.new', title='T').result['project']['key'] is None
    for name in ('A', 'B'):
        here = client.ask('project.new', title=name,
                          path=str(tmp_path / f'{name}.hforge')).result['project']
    validate(here, 'project')
    assert here['key'] == atomic.key_of(tmp_path / 'B.hforge')
    os.symlink(tmp_path, tmp_path / 'link')
    asked = client.ask('project.save', path=str(tmp_path / 'link' / 'A.hforge'), ask_replace=True)
    assert asked.error['detail']['key'] == atomic.key_of(tmp_path / 'A.hforge')
    saved = client.ask('project.save', path=str(tmp_path / 'link' / 'C.hforge')).result['project']
    assert saved['key'] == atomic.key_of(tmp_path / 'C.hforge')
