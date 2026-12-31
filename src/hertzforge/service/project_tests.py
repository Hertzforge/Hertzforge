"""The tests a project holds, as the shell's tree lists them, and the requests that change them
(`project.new_test`, `project.rename_test`, `project.test_holds`, `project.remove_test`,
`project.apply_setup`, `project.add_run`). schema/PROTOCOL.md, Tests, has the contract; the rules
are the core's (`hertzforge.core.project_tests`, and `Project`'s own verbs).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from hertzforge.core import project_tests
from hertzforge.core.progress import Cancelled
from hertzforge.io import atomic

from . import projects
from .protocol import ProtocolError, bad_request, core_refusals, refused


def listed(project: Any, run_folders: Mapping[str, str]) -> dict[str, list[dict[str, Any]]]:
    """The project's `tests`, and its `runs` in none, for its summary."""
    tests, loose = project_tests.all_of(project)
    return {'tests': [{**{key: test[key] for key in ('id', 'name', 'module', 'kept', 'setup',
                                                     'table')},
                       'mark': project_tests.mark(project, test), **_since(project, test),
                       'runs': [_run(project, run, run_folders) for run in test['runs']]}
                      for test in tests],
            'runs': [_run(project, run, run_folders) for run in loose]}


def _since(project: Any, test: Mapping[str, Any]) -> dict[str, str]:
    """The last run of a test, where the setup the test has now is not what it ran."""
    if not test['setup'] or not test['runs']:
        return {}
    last = test['runs'][-1]['record']
    return {} if project_tests.ran(project, test, last) else {'changed_since': last}


def _run(project: Any, run: Mapping[str, Any], run_folders: Mapping[str, str]) -> dict[str, Any]:
    from hertzforge.io.run_folder import folder_of
    from hertzforge.report.run_records import ended_in_words

    record = project[run['record']]
    state = project_tests.state_of(record)
    started, ended, offset = project_tests.times_of(record)
    folder = run_folders.get(run['record']) or (
        folder_of(run['left_in']) if run['left'] else None)
    return {'record': run['record'], 'run_uid': record.run_uid, 'run_id': record.run_id,
            'title': record.title, 'module': record.test, 'state': state,
            'label': project_tests.label_of(record), 'said': ended_in_words(record),
            'source': record.source, 'started_unix': started, 'ended_unix': ended,
            'utc_offset_s': offset, 'objects': run['objects'],
            'left': run['left'], 'missing': list(record.missing),
            **({'left_in': run['left_in']} if run['left'] else {}),
            **({'run_folder': folder} if folder else {})}


def _test(params: Mapping[str, Any], method: str, needed: bool = True) -> str | None:
    test = params.get('test')
    if test is None and not needed:
        return None
    if not isinstance(test, str) or not test:
        raise bad_request(f'{method} "test" is the id of one of the project\'s tests')
    return test


def _text(params: Mapping[str, Any], key: str, method: str) -> str | None:
    value = params.get(key)
    if value is not None and (not isinstance(value, str) or not value.strip()):
        raise bad_request(f'{method} "{key}" is a name, not empty')
    return value


def _is_home(state: projects.OpenProject, home: Mapping[str, Any], test: Any) -> bool:
    """Whether the project open is the one `home` names. Two files can have one id, since a file is
    copied on the disk with all it holds, so the path has to say the same: the id in another file is
    that project under another name or a copy of it, and only a person knows which. A file from
    before projects had an id is known by its path and the `test` in it."""
    if home.get('opened') == state.opened:
        return True
    file = home.get('file')
    if not file or file != state.project.file and atomic.key_of(file) != state.file_key:
        return False
    if home.get('id') == state.project.identity:
        return True
    return (bool(home.get('id_new') or state.id_new)
            and test in [each['id'] for each in state.project.tests])


def _meant(state: projects.OpenProject, params: Mapping[str, Any], said: str) -> None:
    """Refuse what was meant for another project than this one: another than the `home` told, or
    another opening than `opened`."""
    home = params.get('home')
    if home is not None and not (
            isinstance(home, Mapping) and isinstance(home.get('opened'), str)
            and all(isinstance(home.get(key), str | None) for key in ('id', 'file'))
            and home.keys() <= {'opened', 'id', 'id_new', 'file'}):
        raise bad_request('"home" is {"opened","id"?,"id_new"?,"file"?}, as the summary of the '
                          'project it is for said them')
    if (params.get('opened') not in (None, state.opened)
            or home is not None and not _is_home(state, home, params.get('test'))):
        raise refused(f'{said} than the one open', 'other_project')


def _changed(state: projects.OpenProject, method: str, change: Callable[[Any], Any]) -> Any:
    """What `change` gives of the open project, which counts as modified where it changed anything:
    a verb that did is in the journal."""
    state = projects._open(state, method)
    lines = len(state.project.journal)
    with core_refusals():
        out = change(state.project)
    if len(state.project.journal) != lines:
        state.modified = True
    return out


def _id(project: Any, name: str) -> str:
    return project_tests.find(project.tests, name)['id']


def new_test(state: projects.OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.new_test`: a test of `module` in the project, called `name`, started from a saved
    `setup` and a channel `table` where they are named."""
    method = 'project.new_test'
    if not isinstance(params.get('module'), str):
        raise bad_request(f'{method} needs "module", what the test is run with')
    given = {key: _text(params, key, method) for key in ('name', 'setup', 'table')}
    state = projects._open(state, method)
    _meant(state, params, 'The test was not made: it is for another project')
    name = _changed(state, method, lambda project: project.new_test(params['module'], **given))
    return {'test': _id(state.project, name)}


def rename_test(state: projects.OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.rename_test`: a test called `name`."""
    method = 'project.rename_test'
    test, name = _test(params, method), params.get('name')
    if not isinstance(name, str):
        raise bad_request(f'{method} needs "name"')
    return {'test': _id(state.project, _changed(
        state, method, lambda project: project.rename_test(test, name)))}


def test_holds(state: projects.OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.test_holds`: what goes with a test, to ask with before it is removed."""
    method = 'project.test_holds'
    state = projects._open(state, method)
    with core_refusals():
        entry, goes, stays = project_tests.holds(state.project, _test(params, method))
    return {'objects': goes, 'runs': len(entry['runs']), 'stays': list(stays),
            'said': project_tests.removal_said(entry, goes, stays)}


def remove_test(state: projects.OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.remove_test`: a test, its setup, its table and its runs' objects removed. No run
    folder is deleted."""
    method = 'project.remove_test'
    test = _test(params, method)

    def remove(project: Any) -> list[str]:
        projects.a_persons_to_remove(project, project.test_holds(test))
        return project.remove_test(test)
    return {'removed': _changed(state, method, remove)}


def apply_setup(state: projects.OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.apply_setup`: a test's own setup, and its channel table where `channels` are given,
    made what a screen applies now. Nothing is configured, and the runs made before stay as they
    were. `over` is the `mark` of the test it was applied over: where the test has another by now, a
    change of it is refused."""
    from hertzforge.core.test_setup import TestSetup

    method = 'project.apply_setup'
    state = projects._open(state, method)
    _meant(state, params, 'The setup was not saved: it is for another project')
    test = _test(params, method, needed=False)
    given = params.get('setup')
    if not isinstance(given, Mapping) or not isinstance(given.get('config'), Mapping):
        raise bad_request(f'{method} needs "setup", with "module" and "config"')
    if params.get('channels') is not None and not isinstance(params['channels'], list):
        raise bad_request(f'{method} "channels" is the rows of a channel table')
    if not isinstance(over := params.get('over'), str | None):
        raise bad_request(f'{method} "over" is the "mark" of the test it was applied over')
    try:
        setup = TestSetup.from_dict(given)
    except (KeyError, TypeError, ValueError) as error:
        raise bad_request(f'{method}: {error}') from error

    def apply(project: Any) -> str:
        if test is not None:
            held = project_tests.find(project_tests.to_keep(project)[0], test)
            if 'over' in params and over != (now := project_tests.mark(project, held)):
                # what it holds already may be this very setup, and that is no change; a refused request
                # is put back whole (`hand_edits.running`)
                lines = len(project.journal)
                name = project.apply_setup(setup, test=test, channels=params.get('channels'),
                                           environments=params.get('environments'))
                if len(project.journal) == lines:
                    return name
                raise refused(f'The setup of {held["name"]} has changed since this one was applied, '
                              'so this one was not saved over it', 'setup_changed', {'mark': now})
            projects.a_persons_to_remove(project, [
                held[key] for key in project_tests.its_own(project, held)
                if key == 'setup' or params.get('channels')], 'replacing')
        return project.apply_setup(setup, test=test, channels=params.get('channels'),
                                   environments=params.get('environments'))
    name = _changed(state, method, apply)
    held = project_tests.find(state.project.tests, name)
    return {'test': held['id'], 'setup': held['setup'], 'table': held['table']}


def add_run(state: projects.OpenProject | None, params: Mapping[str, Any],
            progress: Callable[[int, int], None] | None = None) -> dict[str, Any]:
    """`project.add_run`: the run a folder holds, in a test of the project. The project stays the
    one open, and is not saved. A folder that is no run, or that cannot be converted, is refused
    with nothing changed."""
    from hertzforge.core.as_it_was import as_it_was

    from . import bring_in  # it reads modules that read this one

    method = 'project.add_run'
    state = projects._open(state, method)
    _meant(state, params, 'The run was not added: it is of another project')
    path, test = projects._path(params, method), _test(params, method, needed=False)
    histories = params.get('histories', 'auto')
    if histories not in ('auto', 'all', 'none'):
        raise bad_request(f'{method} "histories" is "auto", "all" or "none"')
    put_back, notes = as_it_was(state.project), []
    lines = len(state.project.journal)
    try:
        out = bring_in.run_into(state.project, path, test, notes, progress, histories)
    except BaseException as error:
        put_back()
        if isinstance(error, ProtocolError | Cancelled) or not isinstance(error, Exception):
            raise
        raise projects._unread(error, path) from None
    if len(state.project.journal) != lines:
        state.modified = True
    lacked = state.project[out['record']].missing if out['was'] != 'already' else []
    notes = [*lacked, *(note for note in notes if note not in lacked)]
    return {**out, 'test': _id(state.project, out['test']), **({'notes': notes} if notes else {})}
