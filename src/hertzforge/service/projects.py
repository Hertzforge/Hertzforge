"""A connection's project: the `.hforge` (or new project) its requests
work on, and the summary the shell draws its tree from
(schema/PROTOCOL.md, Projects).

Each function here runs on a worker thread and raises a ProtocolError
with the core's own words when the core refuses a file.
"""

from __future__ import annotations

import atexit
import copy
import math
import os
import re
import shutil
import tempfile
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

import numpy as np

from hertzforge.core.article_model import ArticleModel
from hertzforge.core.brought_in import says, waits
from hertzforge.core.derivation import DerivationRecord, resting, void_acceptances
from hertzforge.core.environment import (
    Environment,
    by_a_map,
    content_hash,
    how_mapped,
    issued_object,
    nothing_changes,
)
from hertzforge.core.progress import Cancelled
from hertzforge.core.report import is_banded
from hertzforge.core.shown_name import shown_name
from hertzforge.core.specify_findings import SpecifyFinding, first_few, with_unit
from hertzforge.core.test_series import TestSeries
from hertzforge.io import apart
from hertzforge.io.refusals import own_words, refusal
from hertzforge.project import describe

from . import acting, tree
from .descriptors import Param
from .ops_settings import settings_of
from .param_lists import lists_of
from .protocol import (
    ProtocolError,
    bad_request,
    core_refusals,
    no_folder,
    not_found,
    of_param,
    refused,
)

if TYPE_CHECKING:
    from hertzforge.io.atomic import Held

#: what `project.open` reads as a whole project (`Project.open`); anything
#: else is a file to import into one
PROJECT_SUFFIXES = ('.hforge', '.vdyn', '.mat', '.h5', '.hdf5', '.escdf')


@dataclass
class OpenProject:
    """The project a connection has open, and whether it has changes its
    file does not."""
    project: Any
    modified: bool = False
    #: what was read of its objects since it last changed (`core.environment.nothing_changes`)
    read: dict[tuple[str, int], tuple[Any, Any]] = field(default_factory=dict, repr=False,
                                                         compare=False)
    #: who last saved its file at this station (`station_saves.last`)
    saved_by: dict[str, Any] | None = field(default=None, repr=False, compare=False)
    #: what the last save says of a file that is not the project's own (`project.save`'s `export`)
    export: dict[str, str] | None = field(default=None, init=False, repr=False, compare=False)
    #: which opening this is of the project in hand: a save, a Save As and a rename keep it, and what puts
    #: another project in its place, or opens the same file again, has another
    opened: str = field(default_factory=lambda: uuid.uuid4().hex, repr=False, compare=False)
    #: its file is from before projects had an id: the one given here is in it once it is saved
    id_new: bool = field(default=False, init=False, repr=False, compare=False)
    _key: tuple[str | None, str | None] | None = field(default=None, init=False, repr=False,
                                                       compare=False)

    def __post_init__(self) -> None:
        if self.project.identity is None:
            self.project.identity = uuid.uuid4().hex
            self.id_new = self.project.file is not None

    @property
    def file_key(self) -> str | None:
        """The one name of its file, whichever spelling or link it is open by; None where it has none.
        The disk is asked once for each path: a summary does not wait for a drive."""
        from hertzforge.io.atomic import key_of

        file = self.project.file
        if self._key is None or self._key[0] != file:
            self._key = (file, None if file is None else key_of(file))
        return self._key[1]


def reading(state: OpenProject | None, call: Callable[..., Any], *args: Any) -> Any:
    """`call(*args)`, which changes nothing, with what the questions before it read of the
    project: a screen asks a dozen after every change, and each would read every recording again.
    The service lets go of it (`forget_read`) at each request that may change the project."""
    if state is None:
        return call(*args)
    with nothing_changes(state.read):
        return call(*args)


def forget_read(state: OpenProject | None) -> None:
    """Let go of what was read of a project that may change, or may have. A question still being
    answered goes on with its own."""
    if state is not None:
        state.read = {}


def kind_of(obj: Any) -> str:
    """An object's kind: its class name in lower case with underscores
    (`Frf` 'frf', `TimeHistory` 'time_history', `ShapeSet` 'shape_set')."""
    return re.sub(r'(?<=[a-z0-9])(?=[A-Z])', '_', type(obj).__name__).lower()


def verbs_for(op: Any, project: Any) -> dict[str, list[str]]:
    """What `Operation.resolve` takes as `verbs`: the verbs that apply to each object
    (`verbs_of`), and nothing for an operation none of whose params asks. Every object is read
    against every verb, which a replay of hundreds of steps would do at each one. For an operation
    that takes what is issued, a revision another took the place of comes after the rest, so the
    first choice is one in force."""
    if not any(param.verb for param in op.params):
        return {}
    past = {each['object'] for life in project.values() if isinstance(life, Environment)
            for each in life.issues() if each['superseded_by'] is not None} \
        if any(param.issued for param in op.params) else ()
    return {name: verbs_of(project, name) for name in sorted(project, key=lambda each: each in past)}


def verbs_of(project: Any, name: str) -> list[str]:
    """The core's processing verbs that apply to the object `name`, by the
    table the core offers them by (`Project.verbs`), in its order: what a
    `verb:` param lists the object under. A time history that a linked
    channel table describes also lists `overload_check`, which reads it
    against that table's ranges: the Overload reading is offered there
    and nowhere else. A time history Infer Geometry reads also lists
    `rigid_body_check`, the reading of the same channels against a
    geometry. A shock specification does not list
    `generate_signal`: the one signal it makes is a synthesis, and that
    has an operation of its own, `project.srs_synthesis`. A spectrum of one record
    lists `shape_profile`, and an SRS that Shock Limit made lists `shape_shock`: each is
    one limit, which those operations shape and take nothing else for. A specification an
    environment issued lists `issued_` and its kind, which is what is issued to a test module."""
    verbs = [verb for verb, _summary in project.verbs(name)]
    kind = kind_of(project[name])
    if kind == 'time_history' and project.channel_table_for(name):
        verbs.append('overload_check')
    if 'geometry_from_motion' in verbs:
        verbs.append('rigid_body_check')
    if kind == 'shock_specification':
        verbs.remove('generate_signal')
    if kind == 'psd' and project[name].num_records == 1:
        verbs.append('shape_profile')
    if kind == 'srs' and (project.provenance.get(name) or {}).get('verb') == 'limit_shocks':
        verbs.append('shape_shock')
    if any(each['specification'] == name for life in project.values()
           if isinstance(life, Environment) for entry in life.specifications
           for each in entry['revisions']):
        verbs.append(f'issued_{kind}')
    return verbs


def takes(project: Any, param: Param, name: str) -> bool:
    """Whether a param that asks for an object takes this one, by its kind or by its verb."""
    return (param.verb in verbs_of(project, name) if param.verb
            else kind_of(project[name]) in param.kinds)


def summary(state: OpenProject) -> dict[str, Any]:
    """The project as the shell lists it: title, file, whether it has
    unsaved changes, and each object with its kind, record count, source,
    whether its units are declared, the groups it is in, the core verbs
    that apply to it, the analysis settings it carries, and why it is
    stale when its source's settings changed after it was computed."""
    from . import project_files, project_tests  # they read this module

    project = state.project
    labels = [group.get('role') or group.get('name') or f'Group {k + 1}'
              for k, group in enumerate(project.object_groups)]
    stale = project.stale()
    issues = compatibility_issues(project)
    run_folders = _run_folders(project)
    issued = [{'environment': name, **each} for name, life in project.items()
              if isinstance(life, Environment) for each in life.issues(project)]
    made_in: dict[str, list[str]] = {}
    for name, record in project.items():
        if isinstance(record, DerivationRecord):
            for each in dict.fromkeys(record.aliases.get(made['name'], made['name'])
                                      for step in record.steps for made in step['produced']):
                made_in.setdefault(each, []).append(name)
    objects = []
    for name, obj in project.items():
        entry: dict[str, Any] = {'name': name, 'kind': kind_of(obj)}
        if name in issues:
            entry['issue'] = issues[name]
        records = getattr(obj, 'num_records', None)
        if records is not None:
            entry['records'] = int(records)
        source = getattr(obj, 'source', None)
        if source is not None:
            entry['source'] = str(source)
        units = getattr(obj, 'units_defined', None)
        if units is not None:
            entry['units_defined'] = bool(units)
        entry['groups'] = [label for label, group
                           in zip(labels, project.object_groups, strict=True)
                           if name in group['members']]
        entry['verbs'] = verbs_of(project, name)
        if is_banded(obj):
            entry['banded'] = True
        between = _between(obj)
        if between:
            entry['between'] = between
        entry.update(lists_of(name, obj))
        if name in made_in:
            entry['made_in'] = made_in[name]
        entry['holds'] = describe(obj)
        entry['opens'] = tree.opens(obj)
        if isinstance(obj, Environment):
            entry['events'] = _events_of(obj, project)
            entry['title'] = obj.title
            if obj.rests_on is not None:
                entry['rests_on'] = {'environment': obj.rests_on['environment'],
                                     'component': obj.rests_on['component']['name'],
                                     'map': obj.rests_on['map']['name']}
        if isinstance(obj, DerivationRecord):
            entry['derives'] = {
                'environment': obj.aliases.get(obj.environment, obj.environment),
                'event': obj.event, 'revision': obj.revision,
                **next(({'specification': each['specification'],
                         'superseded_by': each['superseded_by']}
                        for each in issued if each['derivation'] == name), {})}
            if obj.acceptances:
                entry['derives']['accepted'] = _accepted(obj, project)
        if isinstance(obj, ArticleModel) and obj.is_refresh:
            entry['refresh_of'] = obj.parent
        if isinstance(obj, TestSeries):
            entry['tests'] = [test['name'] for test in obj.tests]
            entry['revisions'] = [test['specification']['object'] for test in obj.tests]
        if of := [each for each in issued if each['object'] == name]:
            entry['issued'] = [{key: value for key, value in each.items() if key != 'object'}
                               for each in of]
        if waits(obj):
            entry['brought_in'] = says(obj)
            entry['brought_from'] = {'file': obj.brought['file'],
                                     'agent': str(obj.brought['by'].get('name') or '')}
        settings = settings_of(obj)
        if settings:
            entry['settings'] = settings
        if name in stale:
            entry['stale'] = stale[name]
        if name in run_folders:
            entry['run_folder'] = run_folders[name]
        objects.append(entry)
    out = {'title': project.name, 'file': project.file, 'key': state.file_key, 'opened': state.opened, 'id': project.identity,
           'id_new': state.id_new, 'units': project.display_units,
           'modified': state.modified, 'objects': objects,
           'active_geometry': project.active_geometry
           if project.active_geometry in project else None,
           'links': [{'members': [m for m in group['members'] if m in project],
                      'role': group.get('role'), 'name': group.get('name') or ''}
                     for group in project.object_groups
                     if any(m in project for m in group['members'])],
           'details': project_files.details_of(project),
           **project_tests.listed(project, run_folders)}
    if state.saved_by is not None and state.saved_by['agent']:
        at = str(state.saved_by['at'])
        out['saved_by'] = {'agent': state.saved_by['agent'], 'steps': state.saved_by['steps'],
                           'at': f'{at[:16].replace("T", " ")} UTC'}
    if project.unresolved:
        # held by reference to a file that was not found or has changed:
        # not loaded, and kept for the next save (`Project.unresolved`)
        out['unresolved'] = [
            {'name': name, 'kind': reference.kind, 'path': reference.path,
             'reason': reference.reason}
            for name, reference in project.unresolved.items()]
    return out


def accepted_as_read(record: DerivationRecord) -> list[str]:
    """Each acceptance of a derivation as it is read, in SI, where the name the finding is accepted
    by leaves out a unit."""
    shown = {found.name: found.shown for step in record.steps for entry in step.get('quality', ())
             for held in entry.get('findings') or ()
             for found in [SpecifyFinding.from_dict(
                 {**held, 'record_name': held.get('record_name') or entry['record']})]}
    return [str(shown.get(each['finding']) or with_unit(each['finding']))
            for each in record.acceptances]


def _accepted(record: DerivationRecord, project: Any) -> list[dict[str, Any]]:
    """What people accepted in a derivation, each that no longer holds with `void`, why."""
    life = project.get(record.aliases.get(record.environment, record.environment))
    life = life if isinstance(life, Environment) else None
    event = None if life is None else next(
        (each for each in life.events if each['name'] == record.event), None)
    void = void_acceptances(record, project, life, event)
    out = []
    for each, as_read in zip(record.acceptances, accepted_as_read(record), strict=True):
        said = {key: each.get(key, '') for key in ('finding', 'by', 'text', 'at')}
        if as_read != each['finding']:
            said['shown'] = as_read
        why = next((one['why'] for one in void if one == {**each, 'why': one['why']}), None)
        out.append(said if why is None else {**said, 'void': f'No longer holds: {why}'})
    return out


def _changed(life: Environment, event: str, project: Any) -> dict[str, Any]:
    """`change`, what the revision in force of an event changed against the one before it, for an
    event whose last issue is no first revision."""
    from hertzforge.report.revision_change import change_since

    last = max((each for each in life.issues() if each['event'] == event
                and each['superseded_by'] is None), key=lambda each: each['at'], default=None)
    record = None if last is None else project.get(last['derivation'])
    change = change_since(project, record) if isinstance(record, DerivationRecord) else None
    return {} if change is None else {'change': {key: change[key] for key in ('before', 'words')}}


def _reached(source: Mapping[str, Any], project: Any) -> dict[str, str]:
    """Which routes of a map a source came by, `reached` with the band of each and `reached_short`
    without, and its `tag` where that is not its class; nothing for one that was not mapped."""
    from hertzforge.core.component_map import reached_short

    held = project.get(source['object'])
    how = (source.get('mapped') or {}).get('reached') or ('' if held is None else how_mapped(held))
    return {'reached': how, 'reached_short': reached_short(how),
            **({'tag': 'mapped'} if by_a_map(how) else {})} if how else {}


def _events_of(life: Environment, project: Any) -> list[dict[str, Any]]:
    """An environment's events as the Specify workspace lists them: what each is, what it will
    issue and has issued, and its sources by class, label, unit and the route of a mapped one."""
    return [{'name': event['name'], 'kind': event['kind'], 'duration_s': event['duration_s'],
             'occurrences': event['occurrences'], 'location': event['location'],
             'form': life.form(event, project), 'total_s': plan['total_s'], 'needs': plan['needs'],
             'issued': [{'specification': name, 'revision': revision}
                        for name, revision in plan['issued']],
             'sources': [{'object': source['object'], 'class': source['class'],
                          'label': source['label'],
                          **({'unit': source['unit']} if source.get('unit') else {}),
                          **_reached(source, project)}
                         for source in event['sources']],
             **_changed(life, event['name'], project)}
            for event, plan in zip(life.events, life.plan(), strict=True)]


def _run_folders(project: Any) -> dict[str, str]:
    """The run folder each run record came from, by object name, where
    that folder is still there: the folder of a run's own file, or its
    converted one, the project was opened from or imported, for Show Folder and Delete Run."""
    from hertzforge.io.native import is_run_file
    from hertzforge.io.run_folder import recorded_in

    records = [name for name, obj in project.items() if kind_of(obj) == 'run_record']
    if not records:
        return {}
    out: dict[str, str] = {}
    for entry in project.data_index.records():
        path = entry.get('path')
        folder = recorded_in(path) if isinstance(path, str) and path else None
        if folder is not None:
            for name in entry.get('objects', ()):
                if name in records:
                    out[name] = folder
    if project.file and is_run_file(project.file):
        for name in records:
            out.setdefault(name, os.path.dirname(os.path.abspath(project.file)))
    return out


def _between(obj: Any) -> list[str] | None:
    """The two shape sets a Matched Modes object pairs, first and second, for the tree to set it
    beside their groups and stripe its bracket with both (Brandon, 2026-11-14)."""
    from hertzforge.core.matches import MatchedModes

    return [obj.first, obj.second] if isinstance(obj, MatchedModes) else None


def compatibility_issues(project: Any) -> dict[str, dict[str, Any]]:
    """What does not fit, by object: the red rows
    (`compatibility.check_compatibility`). An object is judged against the
    geometry of its group, else the active one; a modal object against the
    shape sets of its group. `sub_items` are the records, modes or channels
    at fault, to mark in the grid. Incompatibility warns, it never blocks."""
    from hertzforge.compatibility import check_compatibility

    try:
        report = check_compatibility(dict(project.items()), project.active_geometry,
                                     project.object_groups)
    except Exception:  # noqa: BLE001 - a check that cannot run marks nothing
        return {}
    return {name: {'message': issue.message,
                   'sub_items': [int(i) for i in issue.sub_items]}
            for name, issue in report.issues.items()}


def _path(params: Mapping[str, Any], method: str) -> str:
    path = params.get('path')
    if not isinstance(path, str) or not path:
        raise bad_request(f'{method} needs "path", the file\'s path on the '
                          'analysis service\'s machine')
    return os.path.abspath(os.path.expanduser(path))


def _refusal(error: Exception) -> ProtocolError:
    """The core's refusal of a file as an error response."""
    if isinstance(error, FileNotFoundError):
        return not_found(no_folder(error) or str(error))
    from hertzforge.io.atomic import FileChanged

    if isinstance(error, FileChanged):
        when = error.when.isoformat(timespec='seconds') if error.when else None
        return refused(str(error), 'file_changed', {
            'path': error.path, 'saved_by': error.who or None, 'saved_at': when,
            **({'seen': error.now.said} if error.now else {}),
            'choices': ['save_as', 'open_again', 'overwrite']})
    return refused(str(error))


def _unread(error: Exception, path: str) -> ProtocolError:
    """What reading the file at `path` raised, of whatever type, as an error
    response in words that name the file."""
    if isinstance(error, FileNotFoundError) or (
            isinstance(error, (ValueError, OSError)) and own_words(error)):
        return _refusal(error)
    said = refusal(error, path)
    if isinstance(said, OSError) and said.strerror:
        return refused(f'{os.path.basename(path)} could not be read: {said.strerror}')
    return _refusal(said)


def new(params: Mapping[str, Any]) -> OpenProject:
    """`project.new`: an empty project named `title`."""
    import hertzforge as hz

    title = params.get('title', 'Project')
    if not isinstance(title, str) or not title.strip():
        raise bad_request('project.new "title" must be a name, not empty')
    return OpenProject(hz.Project(title.strip()))


def open_file(params: Mapping[str, Any], received: bool = False) -> OpenProject:
    """`project.open`: the project a `.hforge`, `.vdyn`, `.mat` or ESCDF
    file holds, or a new project holding the object when the file holds
    one (Export writes those formats for one object), or the project a
    control run's folder converts to (`Project.open`). Any other file is
    refused with a pointer to import it. A `received` file, one a browser
    sent by its contents (`uploads`), is a copy: the project has no file
    of its own until it is saved. What a person did in a file an agent
    opens holds as `station_saves` says."""
    import hertzforge as hz
    from hertzforge.io.run_folder import folder_of
    from hertzforge.project import SingleObjectFile

    from . import bring_in, station_saves  # they read modules that read this one

    path = _path(params, 'project.open')
    # a control run's folder opens as the project file it converts to
    if folder_of(path) is None and not path.lower().endswith(PROJECT_SUFFIXES):
        raise refused(f'{os.path.basename(path)} is not a project file '
                      f'({", ".join(PROJECT_SUFFIXES)}); import it into a '
                      'project instead')
    if not os.path.exists(path):
        raise not_found(f'no file at {path}')
    if received and folder_of(path) is not None:
        raise refused(f'{os.path.basename(path)} is a control run\'s; a run folder is opened '
                      'by its path')
    try:
        try:
            project = bring_in.opened(path)
            if received:
                # saved, it is written where the person says, never over the copy
                project.file = None
            opened = OpenProject(project, saved_by=station_saves.last(project.file)
                                 if project.file else None)
        except SingleObjectFile:
            project = hz.Project(shown_name(os.path.splitext(os.path.basename(path))[0]))
            # no save writes one, so an agent's waits as an import's does
            project.file_notes += bring_in.said(project, bring_in.into(
                project, path, received=received, named_for_file=True))
            opened = OpenProject(project, modified=True)
        return opened
    except ProtocolError as error:
        raise _as_named(error, path, received) from None
    except Cancelled:
        raise
    except Exception as error:  # noqa: BLE001 - whatever a damaged file raises is refused in words
        raise _as_named(_unread(error, path), path, received) from None


#: the pictures `project.import` takes, by suffix (`core.photos.FORMATS`)
PHOTO_FORMATS = ('.png', '.jpg', '.jpeg')


@apart.one_try()
def import_file(state: OpenProject | None, params: Mapping[str, Any],
                progress: Callable[[int, int], None] | None = None,
                received: bool = False, notes: list[str] | None = None
                ) -> tuple[OpenProject, list[str]]:
    """`project.import`: the file's objects added to the open project, or
    to a new one when none is open; the project and the names added.
    `units` declares what the file does not state, as `import_file`'s
    options (`length_unit`, `ordinate_unit` and the rest). A `received`
    file is a copy a browser sent by its contents (`uploads`), indexed
    with no location (`Project.import_file`). What the file's reader said of
    it goes in `notes` where one is given."""
    import hertzforge as hz
    from hertzforge.core.as_it_was import as_it_was
    from hertzforge.io import wav

    from . import bring_in  # these read modules that read this one

    path = _path(params, 'project.import')
    # the journal names a received file as the person had it, to be imported from beside the
    # script; the copy's own path is this service's and goes with the connection
    named = os.path.basename(path) if received else path
    if os.path.splitext(path)[1].lower() in PHOTO_FORMATS:
        return _import_photo(state, path, named)
    replaces = params.get('replaces')
    if replaces is not None and (isinstance(replaces, bool) or replaces not in (REPLACE, BESIDE)):
        raise bad_request(f'project.import "replaces" is {REPLACE} to take the place of what came '
                          f'from the file before, or {BESIDE} to be brought in beside it')
    if replaces == REPLACE and acting.agent() is not None:
        raise refused('whether a newer file takes the place of a source is a person\'s to say',
                      'person_only')
    known = came_from(state.project, path) if replaces == REPLACE and state is not None else None
    kept = '' if known is None or not wav.sniff(path) or str(
        params.get('full_scale') or '').strip() else _full_scale_before(state.project, known, path)
    options = _import_options({**params, 'full_scale': kept} if kept else params, path)
    units = params.get('units', {})
    if not isinstance(units, Mapping) or not all(
            isinstance(key, str) and isinstance(value, str)
            for key, value in units.items()):
        raise bad_request('project.import "units" must be an object of '
                          'option names to unit strings')
    #: a project open already keeps its name, whatever the file's project is called
    called = None if state is None else state.project.name
    if state is None:
        state = OpenProject(hz.Project())
    project = state.project
    options.update(units)
    # what a data file holds is called for the file, as `project.import_files` calls it
    options['named_for_file'] = True
    call = ', '.join([repr(named)] + [f'{key}={value!r}'
                                      for key, value in options.items()])
    put_back = as_it_was(project)
    try:
        # journaled as the one call a script makes, without the progress
        # callable the service passes
        with project.journal_as(f'project.import_file({call})'):
            added = bring_in.into(project, path, notes, progress=progress,
                                  received=received, **options)
        if known is not None:
            # shares of full scale are in a unit only at the full scale it was stated of
            same = not wav.sniff(path) or bool(known[0].read_as) and known[0].read_as == \
                wav.full_scale_of(options.get('scale'), options.get('units'))
            with core_refusals():
                added = project._in_its_place(known[1], added, same)
        if called is not None:
            project.name = called
    except BaseException as error:
        # an import that fails or is stopped partway leaves nothing behind
        put_back()
        if isinstance(error, ProtocolError):
            raise _as_named(error, path, received) from None
        if isinstance(error, Cancelled) or not isinstance(error, Exception):
            raise
        unknown = next((key for key in options if isinstance(error, TypeError)
                        and f"unexpected keyword argument '{key}'" in str(error)), None)
        if unknown is not None:
            raise refused(f'{os.path.basename(path)}: files of its kind are read without '
                          f'{unknown!r}; import it again without that option') from None
        raise _as_named(_unread(error, path), path, received) from None
    state.modified = True
    if kept and notes is not None:
        notes.append(f'{os.path.basename(path)}: read at {kept} full scale, as before')
    elif notes is not None and wav.sniff(path) and (
            read_as := wav.full_scale_of(options.get('scale'), options.get('units'))):
        notes.append(f'{os.path.basename(path)}: read as {read_as} full scale')
    return state, added


def _full_scale_before(project: Any, known: tuple[Any, list[str]], path: str) -> str:
    """The full scale the file at `path` was read at before, for a person who states none now; ''
    where it was read as shares. A project saved before the index said so has only that there was
    one, and then it is asked for: shares in the place of levels would read as levels."""
    from . import bring_in  # it reads modules that read this one

    entry, names = known
    if not entry.read_as and any(', scaled by ' in said for name in names
                                 for said in getattr(project[name], 'comment', ())):
        raise refused(f'{os.path.basename(path)} was read at a full scale that this project does '
                      'not hold in full: give it again, a number and its unit',
                      detail=of_param('full_scale'))
    if entry.read_as and not bring_in.has_units(entry.read_as):
        raise refused(f'{os.path.basename(path)} was read at {entry.read_as} before, with no unit: '
                      f'give full scale and its unit, such as {entry.read_as.split(",")[0]} g',
                      detail=of_param('full_scale'))
    return entry.read_as


def _as_named(error: ProtocolError, path: str, received: bool) -> ProtocolError:
    """A refusal of a file as the person knows it: where the file is this service's copy of one a
    browser sent, its name stands for the copy's path."""
    if received:
        folder = os.path.dirname(path) + os.sep
        for each in sorted({folder, os.path.realpath(folder) + os.sep}, key=len, reverse=True):
            error.message = error.message.replace(each, '')
        error.args = (error.message, *error.args[1:])
    return error


def first_to_look_at(notes: Iterable[str]) -> tuple[list[str], list[str]]:
    """What an import says that a person has to look at, and what is only how the file was read."""
    from hertzforge.io.notes import Routine

    notes = list(notes)
    return ([each for each in notes if not isinstance(each, Routine)],
            [each for each in notes if isinstance(each, Routine)])


def again_notes(project: Any, added: Iterable[str]) -> list[str]:
    """What an import says of a file brought in before: the same file, by its checksum, or one
    that holds the same data as an object the project has."""
    from hertzforge.core.environment import holds_data
    from hertzforge.core.run_record import RunRecord
    from hertzforge.io.seeds import kept_by_runs

    from .ops_specify_names import twin_of

    added, out, said = list(added), [], set()
    entries = project.data_index.records()
    for entry in entries:
        # the same path and other contents: a newer version, and nothing else says so
        older = [each for each in entries if entry.get('path') and each is not entry
                 and each.get('path') == entry['path'] and each['sha256'] != entry['sha256']]
        mine = [name for name in entry.get('objects', ()) if name in added]
        before = list(dict.fromkeys(name for each in older for name in each.get('objects', ())
                                    if name in project and name not in added))
        if mine and before:
            out.append(f'{", ".join(mine)} is from a newer version of {entry["name"]}, which '
                       f'{", ".join(before)} came from: what was made from {", ".join(before)} '
                       'does not use it')
    for entry in entries:
        mine = [name for name in entry.get('objects', ()) if name in added]
        before = [name for each in entries if each['sha256'] == entry['sha256']
                  for name in each.get('objects', ()) if name in project and name not in added]
        if mine and before:
            # one name and not every copy: the next copy of the file says the same of itself
            out.append(f'{entry["name"]}: the same file, byte for byte, as the one {before[0]} '
                       'came from')
            said.update(mine)
    # two runs of one setup are two runs, whatever a simulator repeats in the second: what came in
    # with a run's record is not a file brought in twice
    of_runs = {name for group in project.object_groups for name in group['members']
               if any(isinstance(project.get(each), RunRecord) for each in group['members'])}
    runs = kept_by_runs(project)
    out += [f'{name} holds exactly what {twin} holds: the same data may have been brought in twice'
            for name in added if name not in said and name not in of_runs
            and holds_data(project[name])
            and (twin := twin_of(project, name))
            and twin not in added
            and (name not in runs or runs.get(twin, runs[name]) == runs[name])]
    return out


def unit_notes(project: Any, added: Iterable[str], said: Iterable[str] = ()) -> list[str]:
    """What an import says of the data it added whose file states no unit, where its reader has
    not (`said`)."""
    from .ops_specify_names import no_unit

    silent = [name for name in added if no_unit(project[name])]
    if not silent or any('no unit is stated' in each for each in said):
        return []
    return [(f'{", ".join(silent)}: unit not stated for every channel: state it under Units, or '
             'when adding it as a source of a service life')]


def origin_notes(project: Any, added: Iterable[str]) -> list[str]:
    """What an import says of the data it added whose file states no origin, measured or
    simulated."""
    from hertzforge.core.data import Specification
    from hertzforge.core.environment import holds_data
    from hertzforge.core.run_record import RunRecord

    added = list(added)
    # a run's record and what the run was held to are neither measured nor simulated
    of_a_run = any(isinstance(project[name], RunRecord) for name in added)
    brought = [f'{name}: {said}' for name in added if (said := says(project[name]))]
    silent = [name for name in added
              if holds_data(project[name]) and hasattr(project[name], 'source')
              and not (of_a_run and isinstance(project[name], (RunRecord, Specification)))
              and not project[name].source]
    return [*brought, *[(f'{", ".join(silent)}: origin not stated: state it when adding it as a source '
             'of a service life')] * bool(silent)]


def _import_options(params: Mapping[str, Any], path: str) -> dict[str, Any]:
    """The reader options `project.import` takes besides `units`: the answer to
    its question, a `reference_node`, which only a UNV file takes, or a
    `full_scale`, which only a WAV does; and how the app reads such a file
    (`bring_in.options_for`)."""
    from hertzforge.io import unv

    from . import bring_in  # it reads modules that read this one

    if 'reference_node' not in params:
        return bring_in.options_for(path, params.get('full_scale'))
    node = params['reference_node']
    if isinstance(node, bool) or not isinstance(node, int) or node <= 0:
        raise bad_request('project.import "reference_node" is the node the reference '
                          'was measured at, a positive whole number')
    if not path.lower().endswith(unv.EXTENSIONS):
        raise refused(f'{os.path.basename(path)} is not a UNV file, and only a UNV '
                      "file's time-trace pairs take a reference_node")
    return {'reference_node': node}


#: what `project.import` takes as `replaces`: whether a file that changed since it was brought in
#: takes the place of what came from it, or is brought in beside it
REPLACE, BESIDE = 1, 2


def came_from(project: Any, path: str) -> tuple[Any, list[str]] | None:
    """The last entry of the project's index that was read from the file at `path` and has other
    contents than the file has now, with the objects of it the project still holds; None for a
    file that is new to the project, or is as it was."""
    from hertzforge.core.data_index import _same_file

    entry = next((each for each in reversed(list(project.data_index))
                  if each.path and _same_file(each.path, path)
                  and any(name in project for name in each.objects)), None)
    if entry is None or not changed_on_disk(entry):
        return None
    return entry, [name for name in entry.objects if name in project]


#: the checksum of a file as it was last read here, by its path, size and time
_READ: dict[tuple[str, int, int], str] = {}


def changed_on_disk(entry: Any) -> bool:
    """Whether the file of an entry of the index holds something else than it did. Its size and
    its time are asked first, and it is read only where they leave it open."""
    from datetime import datetime

    from hertzforge.core.data_index import digest, file_state

    try:
        size, time_ns = file_state(entry.path)
        if size != entry.size:
            return True
        # the index has the second it was read in, and a file can change within it
        if entry.indexed and time_ns < datetime.fromisoformat(entry.indexed).timestamp() * 1e9:
            return False
        key = entry.path, size, time_ns
        if key not in _READ:
            _READ[key] = digest(entry.path)[1]
        return _READ[key] != entry.sha256
    except (OSError, ValueError):
        return False                            # not at hand, which is said of it elsewhere


def import_question(params: Mapping[str, Any], project: Any = None) -> dict[str, Any] | None:
    """What `project.import` asks before it reads the file, or None when it
    asks nothing: the question, the param its answer goes back in, and the
    value that keeps the file as it is.

    A UNV file's labeled time-trace pairs name the node their reference was
    measured at, and some exporters write a channel number there instead.
    The person is shown the reference the file names and asked for the
    node; the direction stays the file's. A file with no labeled pairs, or
    one whose pairs name references at more than one node, asks nothing,
    and neither does an import that already gives `reference_node`.

    A file the open `project` has objects from, that holds something else
    now, asks whether it takes their place.

    A WAV holds shares of full scale and no unit: the person is asked what
    full scale reads, in words ('50 g'), and a blank leaves the file as it
    is, or, in the place of one read at a full scale, keeps that."""
    from hertzforge.core.data import parse_dof
    from hertzforge.io import unv, wav

    path = _path(params, 'project.import')
    known = None if project is None or 'replaces' in params or acting.agent() is not None \
        else came_from(project, path)
    if known is not None:
        file, names = os.path.basename(path), first_few(known[1], 'objects')
        return {
            'param': 'replaces', 'title': 'A newer version of a file in this project',
            'question': (f'{names} came from {file}, and the file has changed since. Use what it '
                         f'holds now in place of {names}? What the project held '
                         'is not kept. ' + (
                             'An origin stated here is. What full scale reads is asked next. '
                             if wav.sniff(path) else
                             'A unit and an origin stated here for data whose file states none '
                             'are. ') + 'What was made from it is out of date '
                         'until it is brought up to date.'),
            'label': f'{REPLACE} to replace {"it" if len(known[1]) == 1 else "them"}, '
                     f'{BESIDE} to bring it in beside',
            'value': REPLACE, 'answer': 'Import',
            'choices': [{'value': REPLACE,
                         'label': f'Replace {"It" if len(known[1]) == 1 else "Them"}'},
                        {'value': BESIDE, 'label': 'Bring It In Beside'}]}
    if 'full_scale' not in params and wav.sniff(path):
        before = came_from(project, path) if project is not None \
            and params.get('replaces') == REPLACE else None
        held = '' if before is None else before[0].read_as
        from . import bring_in  # it reads modules that read this one

        kept = held if held and bring_in.has_units(held) else ''
        return {
            'param': 'full_scale',
            'kind': 'text',
            'title': 'Full scale',
            'question': (f'{os.path.basename(path)} is a WAV file, which holds shares of full scale '
                         'and names no unit. What does full scale read on this recorder? Give a '
                         'number and its unit, or one for each channel with commas between. '
                         + (f'Left blank, it is read at {kept} full scale, as before.' if kept else
                            f'It was read at {held} before, with no unit, so its unit is needed '
                            'now.' if held else
                            "Left blank, the file's numbers come in with no unit.")),
            'label': 'Full scale, with its unit',
            'example': '50 g',
            'value': kept,
            'answer': 'Import',
        }
    if 'reference_node' in params or not path.lower().endswith(unv.EXTENSIONS):
        return None
    try:
        references = unv.trace_pair_references(path)
    except OSError:
        # the import itself says what is wrong with the file
        return None
    nodes = list(dict.fromkeys(parse_dof(dof)[0] for dof in references))
    if len(nodes) != 1:
        return None
    name = os.path.basename(path)
    named = references[0] if len(references) == 1 else ', '.join(references)
    return {
        'param': 'reference_node',
        'title': 'Reference node',
        'question': (f'{name} pairs each response with a reference trace at {named}. '
                     'Some exporters write a channel number in place of the reference '
                     'node. Which node was the reference measured at? The direction '
                     'stays as the file gives it.'),
        'label': 'Reference node',
        'value': nodes[0],
        'answer': 'Import',
    }


def _import_photo(state: OpenProject | None, path: str,
                  named: str | None = None) -> tuple[OpenProject, list[str]]:
    """A png or jpeg added to the project's Photos object, created on
    first use (`Photos()` is the replayable line; a photo is its bytes, so
    the file is added by its path). The Photos object is what was added."""
    import hertzforge as hz
    from hertzforge.core.photos import Photos

    if state is None:
        state = OpenProject(hz.Project())
    project = state.project
    name = next((n for n, obj in project.items() if isinstance(obj, Photos)), None)
    if name is None:
        with project.journal_as(None):
            name = project.add('Photos', Photos())
        project.journal.append(f'project.add({name!r}, Photos())')
    try:
        project[name].add_file(path)
    except (ValueError, OSError) as error:
        raise _refusal(error) from None
    project.journal.append(f'project[{name!r}].add_file({named or path!r})')
    state.modified = True
    return state, [name]


def _ask_left_out(project: Any, path: str) -> None:
    """Ask before a save to a format that does not hold all the project does. What was agreed to
    for a file is not asked of it again until there is something else to leave out."""
    left = project.left_out_of(path)
    if left and project.agreed_left_out.get(path) != left:
        raise refused(f'{os.path.basename(path)} would not hold ' + '; '.join(left) + '. Save the '
                      'project as .hforge to keep all of it, or save without it',
                      'format_leaves_out', {'path': path, 'left_out': left,
                                            'choices': ['save_as', 'leave_out']})


def _seen(params: Mapping[str, Any]) -> Held | None:
    """The file a person was asked about, as the refusal that asked said it."""
    from hertzforge.io.atomic import Held

    if (said := params.get('seen')) is None:
        return None
    try:
        return Held.of(said)
    except (ValueError, AttributeError):
        raise bad_request('project.save "seen" is what the refusal that asked said') from None


def _ask_replace(project: Any, path: str, seen: Held | None) -> None:
    """Ask before a save under another name takes the place of a file that is there and is not the
    project's own, and again where the file is not the one `seen` when it was asked."""
    from hertzforge.io.atomic import held, key_of
    from hertzforge.io.escdf_objects import SUFFIXES
    from hertzforge.io.native import hforge_path

    target = path if path.lower().endswith(('.mat', *SUFFIXES)) else hforge_path(path)
    if not os.path.exists(target) or project.file and key_of(target) == key_of(project.file):
        return
    try:
        now = held(target)
    except OSError as error:
        raise _refusal(error) from None
    if seen is None or now is None or not now.is_same(seen):
        folder, name = os.path.split(target)
        raise refused((f'{folder} already has a file named {name}. Saving over it replaces what '
                       'it holds') if seen is None else
                      f'{name} in {folder} was changed after the question about it, so nothing '
                      'was written. Saving over it replaces what it holds now', 'file_exists',
                      {'path': target, 'key': key_of(target), 'choices': ['save_as', 'replace'],
                       **({'seen': now.said} if now else {})})


def save(state: OpenProject | None, params: Mapping[str, Any],
         shown_in: str | None = None) -> str:
    """`project.save`: the project written to `path`, or to the file it
    came from; the path written. A file another window or program changed since
    the project was opened or last saved is not written over: the refusal names
    who changed it and when, where that is known, and what can be done, and
    `overwrite` saves over it on purpose. A format that does not hold all the
    project does is refused too, with what it would leave out, until
    `leave_out` says to. `ask_replace` refuses a file that is there and is not
    the project's own, for a front end to ask about first. `seen` is what such a refusal said of
    the file: one that changed after it is asked about again. A file of another format than .hforge
    that is not the project's own is an export: the project is as unsaved after it as before. `shown_in` is the unit system of the page that saves,
    kept with the project; an agent's is kept where the project has none."""
    from hertzforge.io.atomic import check, key_of, saved_by

    from . import station_saves  # it reads modules that read this one

    if state is None:
        raise refused('there is no project open to save')
    if 'path' in params:
        path = _path(params, 'project.save')
    elif state.project.file and not state.project.file.lower().endswith('.vdyn'):
        path = state.project.file
    else:
        raise bad_request('project.save needs "path": this project has no '
                          'file of its own to save to yet')
    compress = params.get('compress', False)
    if not isinstance(compress, bool):
        raise bad_request('project.save "compress" is true or false')
    overwrite = params.get('overwrite', False)
    if not isinstance(overwrite, bool):
        raise bad_request('project.save "overwrite" is true or false')
    ask_replace = params.get('ask_replace', False)
    if not isinstance(ask_replace, bool):
        raise bad_request('project.save "ask_replace" is true or false')
    leave_out = params.get('leave_out', False)
    if not isinstance(leave_out, bool):
        raise bad_request('project.save "leave_out" is true or false')
    if leave_out:
        state.project.agreed_left_out[path] = state.project.left_out_of(path)
    seen = _seen(params)
    station_saves.refuse_a_persons(path)
    if ask_replace:
        _ask_replace(state.project, path, seen)
    _ask_left_out(state.project, path)
    if shown_in and (acting.agent() is None or state.project.display_units is None):
        state.project.shown_in(shown_in)
    try:
        if overwrite and seen:
            check(os.path.abspath(os.path.expanduser(path)), seen, 'after the question about it')
        written = state.project.save(path, compress=compress, overwrite=overwrite)
    except (ValueError, OSError) as error:
        raise _refusal(error) from None
    state.export = None
    station_saves.keep(state.project, written)
    noted = station_saves.note(state.project, written)
    if key_of(written) == state.file_key:
        state.modified = state.id_new = False
        state.saved_by = noted
    elif state.modified:
        own = state.project.file
        state.export = {
            'note': f'{os.path.basename(written)} was written at {datetime.now():%H:%M} with the '
                    'project as it was then.',
            'unsaved': 'The project itself is still not saved'
                       f'{f" in {os.path.basename(own)}" if own else ": save it as .hforge"}.'}
    agent, now = acting.agent(), state.project._known_files.get(key_of(written))
    if agent and now is not None:
        saved_by(written, now, f'the agent client {agent}')
    return written


def opened_again(before: OpenProject | None, now: OpenProject) -> None:
    """The journal of a project opened again after a save to its file was refused, because the file
    had changed, says that this was the choice made."""
    changed = {} if before is None else before.project._changed_files
    for key in now.project._known_files:
        if key in changed:
            now.project.journal[0] += (
                f'  # opened again, as it was changed {changed[key].when:%Y-%m-%d %H:%M:%S}; what '
                'was not saved here is not in it')


#: where files dragged out of the window are written, made on first use and removed at exit:
#: the application they are dropped on copies them after the drop, so they outlive the drag
_DRAG_FOLDER: str | None = None


def _drag_folder() -> str:
    global _DRAG_FOLDER
    if _DRAG_FOLDER is None:
        _DRAG_FOLDER = tempfile.mkdtemp(prefix='hertzforge-drag-')
        atexit.register(shutil.rmtree, _DRAG_FOLDER, ignore_errors=True)
    return _DRAG_FOLDER


def _file_name(text: str, fallback: str) -> str:
    """A name a file can carry on every platform: the characters a path or a file manager
    reads specially made dashes. No name ends as the copy of unsaved work does (`recovery`)."""
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', '-', text).strip(' .')
    return re.sub(r'\.(?=recovery$)', '-', name, flags=re.IGNORECASE) or fallback


def drag_out(state: OpenProject | None, params: Mapping[str, Any]) -> list[str]:
    """`project.drag_out`: the project, or some of its objects, written to files for the shell
    to drag out of the window (Brandon, 2026-11-11: dragging the project out saves it, as the
    earlier toolset did). The project is one `.hforge` file named for its title; each object a
    `.hforge` object named for itself. They go to a folder of their own, so a name is never
    taken. A copy: the project stays bound to its own file and keeps its unsaved changes."""
    from hertzforge.io import save as save_object

    state = _open(state, 'project.drag_out')
    whole, names = params.get('project', False), params.get('names')
    if not isinstance(whole, bool):
        raise bad_request('project.drag_out "project" is true or false')
    if whole == (names is not None):
        raise bad_request('project.drag_out takes "project": true or "names", one of them')
    project = state.project
    if not whole:
        if not isinstance(names, list) or not names or not all(isinstance(n, str) for n in names):
            raise bad_request('project.drag_out "names" is a list of object names')
        missing = [n for n in names if n not in project]
        if missing:
            raise not_found(f'the project has no object named {missing[0]!r}')
        from . import exports, series_hold

        series_hold.written(project, names)
        exports.refuse_stale(project, names)
    folder = tempfile.mkdtemp(dir=_drag_folder())
    try:
        if whole:
            path = os.path.join(folder, _file_name(project.name or '', 'Project') + '.hforge')
            written = [project.save_copy(path)]
        else:
            written = []
            for name in names:
                path = os.path.join(folder, _file_name(name, 'Object') + '.hforge')
                save_object(project[name], path)
                written.append(path)
    except (ValueError, TypeError, OSError) as error:
        raise _refusal(error) from None
    return written


def _open(state: OpenProject | None, method: str) -> OpenProject:
    if state is None:
        raise refused(f'{method} works on a project, and none is open')
    return state


def _name(params: Mapping[str, Any], key: str, method: str) -> str:
    value = params.get(key)
    if not isinstance(value, str) or not value:
        raise bad_request(f'{method} needs "{key}", an object\'s name')
    return value


def retitle(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.retitle`: the project called `title`. Its file, if it has one, keeps its
    name until it is saved somewhere else."""
    state = _open(state, 'project.retitle')
    title = _name(params, 'title', 'project.retitle').strip()
    if not title:
        raise bad_request('project.retitle "title" must be a name, not empty')
    if title == state.project.name:
        return
    state.project.name = title
    state.modified = True


def rename(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.rename`: the object `name` called `to`, and every group,
    provenance record and report block that names it following
    (`Project.rename`); with `index`, one photo of a Photos object
    renamed instead, the report blocks that show it following; with
    `group`, `solid` or `mate`, one element group, solid or set of mated
    surfaces of a geometry, by its id; with `mode`, the description of
    one mode of a shape set, numbered from 1."""
    state = _open(state, 'project.rename')
    old = _name(params, 'name', 'project.rename')
    new = _name(params, 'to', 'project.rename').strip()
    if old not in state.project:
        raise not_found(f'the project has no object named {old!r}')
    if params.get('index') is not None:
        return _rename_photo(state, old, params['index'], new)
    for kind in SUB_ITEMS:
        if params.get(kind) is not None:
            return _rename_sub(state, old, kind, params[kind], new)
    if new == old:
        return
    with core_refusals():
        state.project.rename(old, new)
    state.modified = True


#: what `project.rename` names inside an object, besides a photo
SUB_ITEMS = ('group', 'solid', 'mate', 'mode')


def _rename_sub(state: OpenProject, name: str, kind: str, which: Any, new: str) -> None:
    """One sub-item of an object renamed, as the script call that does it:
    an element group (`Geometry.rename_group`), a solid
    (`Project.edit_solid`), a set of mated surfaces
    (`Project.edit_mated_surfaces`) or a mode's description
    (`ShapeSet.set_description`)."""
    from hertzforge.core import mates, solids
    from hertzforge.core.geometry import Geometry
    from hertzforge.core.shapes import ShapeSet

    project = state.project
    obj = project[name]
    if not isinstance(which, int) or isinstance(which, bool):
        raise bad_request(f'project.rename "{kind}" is a whole number')
    if kind == 'mode':
        if not isinstance(obj, ShapeSet):
            raise refused(f'{name} is not a shape set; only a shape set has modes')
        if not 1 <= which <= obj.num_shapes:
            raise not_found(f'{name} has {obj.num_shapes} modes; there is no mode {which}')
        if str(obj.description[which - 1]).strip() == new:
            return
        obj.set_description(which - 1, new)
        project.record_call(obj, 'set_description', which - 1, new)
        state.modified = True
        return
    if not isinstance(obj, Geometry):
        raise refused(f'{name} is not a geometry')
    with core_refusals():
        if kind == 'group':
            ids = [int(one) for one in obj.group_id]
            if which not in ids:
                raise not_found(f'{name} has no element group {which}')
            if obj.group_name[ids.index(which)].strip() == new:
                return
            obj.rename_group(which, new)
            project.record_call(obj, 'rename_group', which, new)
        elif kind == 'solid':
            if which not in {int(one.id) for one in obj.solids}:
                raise not_found(f'{name} has no solid {which}')
            if solids.solid(obj, which).name.strip() == new:
                return
            project.edit_solid(name, which, name=new)
        else:
            if which not in {int(one.id) for one in getattr(obj, 'mates', ())}:
                raise not_found(f'{name} has no mated surfaces {which}')
            if mates.find(obj, which).name.strip() == new:
                return
            project.edit_mated_surfaces(name, which, name=new)
    state.modified = True


def _rename_photo(state: OpenProject, name: str, index: Any, new: str) -> None:
    """One photo renamed (`Photos.rename`), journaled as the call, and the
    report blocks bound to it pointed at the new name."""
    from hertzforge.core.photos import Photos
    from hertzforge.core.report import Report

    photos = state.project[name]
    if not isinstance(photos, Photos):
        raise refused(f'{name} is not a Photos object; only a photo is renamed by index')
    if not isinstance(index, int) or isinstance(index, bool) or index < 0:
        raise bad_request('project.rename "index" is a photo\'s index, from 0')
    if index >= photos.num_photos:
        raise not_found(f'{name} has {photos.num_photos} photos; there is no photo {index}')
    was = photos.names[index]
    if new == was:
        return
    with core_refusals():
        photos.rename(index, new)
    state.project.record_call(photos, 'rename', index, new)
    for obj in state.project.values():
        if isinstance(obj, Report):
            for block in obj.blocks:
                if (block.get('kind') == 'photo' and block.get('source') == name
                        and block.get('photo') == was):
                    block['photo'] = new
    state.modified = True


#: how each kind of object deletes its sub-items, by the tree's word for them
_DELETERS = (('photos', 'delete_photos', 'photo'), ('shapes', 'delete_modes', 'mode'),
             ('channel_table', 'delete_channels', 'channel'), ('data', 'delete_records', 'record'))


def a_persons_to_remove(project: Any, names: Iterable[str], doing: str = 'removing') -> None:
    """Refuse an agent that removes a derivation record, or anything an issued specification
    rests on: what its record read, made or looked up, the record, and its service life.
    `doing` is what is asked, in words: one written over is as gone as one removed."""
    from . import acting

    agent = acting.agent()
    if agent is None:
        return
    issued = resting(project)
    for name in names:
        if isinstance(project.get(name), DerivationRecord):
            raise refused(f'{name} is a derivation record, and removing one is a person\'s act; '
                          f'agent "{agent}" may not. Tell the person: why it is to go, and that '
                          'they remove it in the project', 'person_only')
        if name in issued:
            raise refused(f'{issued[name]}, rests on {name}, so {doing} it is a person\'s act; '
                          f'agent "{agent}" may not. Tell the person: why you would, and that they '
                          'do it in the project', 'person_only')


def delete_parts(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.delete_parts`: the sub-items picked in the tree deleted
    from their objects, `parts` mapping each object's name to the indices
    picked: a data object's records, a shape set's modes, a channel table's
    channels, a Photos object's photos. Every item of an object picked deletes the object
    itself, as `project.remove` does, since none of these can be empty (Brandon,
    2026-11-13: it was refused). Nothing is deleted when any part is refused, and each
    deletion is journaled as the call a script would make."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.core.data import DataArray
    from hertzforge.core.photos import Photos
    from hertzforge.core.shapes import ShapeSet

    state = _open(state, 'project.delete_parts')
    parts = params.get('parts')
    if (not isinstance(parts, Mapping) or not parts or not all(
            isinstance(name, str) and isinstance(picks, list) and picks
            and all(isinstance(i, int) and not isinstance(i, bool) and i >= 0 for i in picks)
            for name, picks in parts.items())):
        raise bad_request('project.delete_parts needs "parts", an object\'s name to the '
                          'indices picked in it')
    from .tree import residual_picks

    # a Residual is the model's, not an item of the object: picked with modes or records it
    # is left out, and picked alone there is nothing to delete
    parts, residual = residual_picks(state.project, {str(k): list(v) for k, v in parts.items()})
    alone = sorted(name for name in residual if not parts[name])
    if alone:
        raise refused(f'the Residual of {alone[0]} is the flexibility of the modes the solve did '
                      'not reach, not an item of it: there is nothing to delete')
    kinds = {'photos': Photos, 'shapes': ShapeSet, 'channel_table': ChannelTable,
             'data': DataArray}
    counts = {'photos': 'num_photos', 'shapes': 'num_shapes', 'channel_table': 'num_channels',
              'data': 'num_records'}
    planned, whole = [], []
    a_persons_to_remove(state.project, parts)
    for name, picks in parts.items():
        if name not in state.project:
            raise not_found(f'the project has no object named {name!r}')
        obj = state.project[name]
        found = next(((kind, deleter, word) for kind, deleter, word in _DELETERS
                      if isinstance(obj, kinds[kind])), None)
        if found is None:
            raise refused(f'{name} has no parts to delete; remove the object instead')
        kind, deleter, word = found
        count = int(getattr(obj, counts[kind]))
        chosen = sorted(set(picks))
        if chosen[-1] >= count:
            raise not_found(f'{name} has {count} {word}s; there is no {word} {chosen[-1] + 1}')
        if len(chosen) >= count:
            whole.append(name)
            continue
        with core_refusals():
            state.project.check_not_issued(name)
        planned.append((name, obj, deleter, chosen))
    if whole:
        # before any part is deleted: one that is refused leaves everything as it was
        with core_refusals():
            state.project.check_not_issued(*whole, removed=True)
    for name, obj, deleter, chosen in planned:
        try:
            getattr(obj, deleter)(chosen)
        except ValueError as error:
            raise refused(f'{name}: {error}') from None
        state.project.record_call(obj, deleter, chosen)
    if whole:
        state.project.remove(*whole)
    state.modified = True


def remove(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.remove`: the objects named taken out of the project and its
    groups (`Project.remove`). A name the project does not have is
    refused before anything is removed."""
    state = _open(state, 'project.remove')
    names = params.get('names')
    if (not isinstance(names, list) or not names
            or not all(isinstance(name, str) for name in names)):
        raise bad_request('project.remove needs "names", a list of object names')
    missing = [name for name in names if name not in state.project
               and name not in state.project.unresolved]
    if missing:
        raise not_found(f'the project has no object named '
                        f'{", ".join(map(repr, missing))}')
    a_persons_to_remove(state.project, names)
    with core_refusals():
        state.project.remove(*names)
    state.modified = True


def _names(params: Mapping[str, Any], method: str, empty: bool = False) -> list[str]:
    names = params.get('names')
    if (not isinstance(names, list) or not (names or empty)
            or not all(isinstance(name, str) for name in names)):
        raise bad_request(f'{method} needs "names", a list of object names')
    return names


def duplicate(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.duplicate`: a copy of each object named added beside it,
    '<name> copy' (`Project.duplicate`), as Copy and Paste do in the tree. A copy's
    arrays are its own; it is in no group."""
    state = _open(state, 'project.duplicate')
    names = _names(params, 'project.duplicate')
    missing = [name for name in names if name not in state.project]
    if missing:
        raise not_found(f'the project has no object named {", ".join(map(repr, missing))}')
    state.project.duplicate(*names)
    state.modified = True


def refresh(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.refresh`: each derived object named computed again from its
    source in place, under its own name (`Project.refresh`); with no names,
    every stale object, sources first (`Project.refresh_stale`)."""
    state = _open(state, 'project.refresh')
    names = _names(params, 'project.refresh', empty=True)
    with core_refusals():
        if names:
            state.project.check_not_issued(*(name for name in names if name in state.project))
            for name in names:
                state.project.refresh(name)
        else:
            state.project.refresh_stale()
    state.modified = True


def journal(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.journal`: the session as Python, every verb and settings
    change since the project was made or opened as the line that replays
    it (`Project.journal`), for the console: read-only, to be
    copied into a script."""
    state = _open(state, 'project.journal')
    return {'lines': [str(line) for line in state.project.journal]}


def units(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.units`: the tables an object's units are declared in
    (`service.units.tables`)."""
    from . import units as declared

    state = _open(state, 'project.units')
    return declared.tables(state.project, _name(params, 'name', 'project.units'))


def children(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.children`: what an object holds, for the tree to open it
    into (`service.tree.children`)."""
    state = _open(state, 'project.children')
    name = _name(params, 'name', 'project.children')
    if name not in state.project:
        raise not_found(f'no object named {name!r}')
    return tree.children(state.project, name)


#: the most rows one `project.entity_rows` answers with
ENTITY_ROWS_MOST = 5000


def entity_rows(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.entity_rows`: rows `start` to `start + count` of an entity table that sent
    only its first ones (its `more`), as `{'columns', 'rows'}` in the geometry's stored
    unit; the server puts them in the display units as it does the table."""
    from .ops_geometry import ID_ARRAYS, entity_columns, entity_rows, picked_rows

    state = _open(state, 'project.entity_rows')
    name = _name(params, 'geometry', 'project.entity_rows')
    if name not in state.project:
        raise not_found(f'no object named {name!r}')
    geometry = state.project[name]
    kind = params.get('kind')
    if kind not in ID_ARRAYS or not hasattr(geometry, 'elem_group'):
        raise bad_request(f'kind is one of {", ".join(ID_ARRAYS)}, on a geometry')
    start, count = params.get('start'), params.get('count')
    if (not isinstance(start, int) or not isinstance(count, int) or start < 0
            or not 0 < count <= ENTITY_ROWS_MOST):
        raise bad_request(f'start is a row from 0, and count from 1 to {ENTITY_ROWS_MOST}')
    placement = str(params.get('placement') or '')
    try:
        picked = picked_rows(geometry, kind, str(params.get('family') or ''),
                             str(params.get('groups') or ''), placement)
    except ValueError as error:
        raise bad_request(str(error)) from None
    every = np.arange(len(getattr(geometry, ID_ARRAYS[kind]))) if picked is None else picked
    return {'columns': entity_columns(geometry, kind, placement),
            'rows': entity_rows(geometry, kind, every[start:start + count])}


def mesh_size(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.mesh_size`: the element size the solids `solids` ("1, 3") of `geometry` are
    likely to hold at as `elements`, in meters: Mesh's Detect button."""
    from .ops_solids import likely_size
    from .parsing import parse_id_runs

    state = _open(state, 'project.mesh_size')
    name = _name(params, 'geometry', 'project.mesh_size')
    if name not in state.project:
        raise not_found(f'no object named {name!r}')
    ids = parse_id_runs(str(params.get('solids') or ''))
    if not ids:
        raise bad_request('project.mesh_size needs "solids", the ids picked')
    with core_refusals():
        size = likely_size(state.project[name], ids, str(params.get('elements') or 'hexes'))
    return {'value': float(size), 'defined': state.project[name].units_defined}


def specify_suggestion(state: OpenProject | None, method: str,
                       params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.frame_length` and `project.high_pass_corner`: the value a Specify form's button
    fills in, and the reason for it."""
    from . import ops_specify_screen as screening

    state = _open(state, method)
    return {'project.frame_length': screening.frame_length,
            'project.high_pass_corner': screening.high_pass_corner}[method](state.project, params)


def time_column(params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.time_column`: the time column a delimited text file has, for the text import
    form's Suggest, and why."""
    from .ops_files import clock_found

    return clock_found(params)


def suggest_controls(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.suggest_controls`: the control points a Map Field form's Suggest offers, and the
    reason (`ops_specify_mimo.suggest_controls`)."""
    from .ops_specify_mimo import suggest_controls as suggested

    return suggested(_open(state, 'project.suggest_controls').project, params)


def averaging(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.averaging`: the regions that draw an averaging on a time history's
    plot, without the plot (`show.averaging_drawn`): `averaging` holds what the
    Averaging form holds, as `project.show`'s `prefs.averaging` does. The shell
    asks this as the form is typed into, so only the frames are drawn again."""
    from hertzforge.core.data import TimeHistory

    from . import show as showing

    state = _open(state, 'project.averaging')
    name = _name(params, 'name', 'project.averaging')
    if not isinstance(state.project[name], TimeHistory):
        raise bad_request(f'{name} is not a time history')
    drawn = params.get('averaging') or {}
    if not isinstance(drawn, Mapping) or set(drawn) - set(showing.AVERAGING_FIELDS):
        raise bad_request('project.averaging "averaging" holds '
                          + ', '.join(showing.AVERAGING_FIELDS))
    regions, note = showing.averaging_drawn(state.project, name, dict(drawn))
    return {'regions': regions or [], 'note': note}


def truncation(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.truncation`: the regions that draw a truncation on a time history's
    plot, without the plot (`show.truncation_drawn`): `truncation` holds what the
    Truncation form holds, as `project.show`'s `prefs.truncation` does. The shell
    asks this as the form is typed into and after a drag, so only the span and the
    cut ends are drawn again."""
    from hertzforge.core.data import TimeHistory

    from . import show as showing

    state = _open(state, 'project.truncation')
    name = _name(params, 'name', 'project.truncation')
    if not isinstance(state.project[name], TimeHistory):
        raise bad_request(f'{name} is not a time history')
    drawn = params.get('truncation') or {}
    if not _numbers_of(drawn, showing.TRUNCATION_FIELDS):
        raise bad_request('project.truncation "truncation" holds '
                          + ' and '.join(showing.TRUNCATION_FIELDS) + ', each a number')
    regions, note = showing.truncation_drawn(state.project, name, dict(drawn))
    return {'regions': regions or [], 'note': note}


def _numbers_of(held: Any, fields: Sequence[str]) -> bool:
    """Whether `held` is an object of numbers under some of `fields` and nothing else."""
    return isinstance(held, Mapping) and not set(held) - set(fields) and all(
        isinstance(value, (int, float)) and not isinstance(value, bool)
        for value in held.values())


def _selected(state: OpenProject, params: Mapping[str, Any], method: str,
              takes: Iterable[str]) -> tuple[list[str], Mapping, Any, Mapping]:
    """What is selected in the tree and how it is read, as `project.show` and
    `project.element_values` are sent it: the objects, the records and the part picked, and
    `prefs`, some of `takes`."""
    objects = params.get('objects')
    if not isinstance(objects, list) or not objects or not all(isinstance(n, str) for n in objects):
        raise bad_request(f'{method} needs "objects", the selected objects\' names')
    missing = [n for n in objects if n not in state.project]
    if missing:
        raise not_found(f'no object named {missing[0]!r}')
    records = params.get('records') or {}
    if not isinstance(records, Mapping) or not all(
            isinstance(v, list) and all(isinstance(i, int) and i >= 0 for i in v)
            for v in records.values()):
        raise bad_request(f'{method} "records" maps an object\'s name to its picked record '
                          'indices')
    part = params.get('part')
    if part is not None and not (isinstance(part, Mapping) and isinstance(part.get('kind'), str)):
        raise bad_request(f'{method} "part" is {{"kind", "id"}} or null')
    prefs = params.get('prefs') or {}
    if not isinstance(prefs, Mapping) or set(prefs) - set(takes):
        raise bad_request(f'{method} "prefs" takes ' + ', '.join(takes))
    if 'element_color' in prefs:
        from .ops_element_shapes import color_choices

        if prefs['element_color'] not in [choice['value'] for choice in color_choices()]:
            raise bad_request(f'{method} "element_color" is one of '
                              + ', '.join(choice['value'] for choice in color_choices()))
    top = prefs.get('element_max')
    if top is not None and not (
            isinstance(top, Mapping) and set(top) <= {'value', 'unit'}
            and isinstance(top.get('value'), (int, float)) and not isinstance(top['value'], bool)
            and 0 < top['value'] < float('inf') and isinstance(top.get('unit', ''), str)):
        raise bad_request(f'{method} "element_max" is null or {{"value", "unit"}}, the value '
                          'above 0')
    return objects, records, part, prefs


def element_values(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.element_values`: the colors alone of the element shape set a selection draws
    (`service.show.element_values`)."""
    from . import show as showing

    state = _open(state, 'project.element_values')
    objects, records, part, prefs = _selected(state, params, 'project.element_values',
                                              ('element_color', 'element_max'))
    return showing.element_values(state.project, objects, dict(records),
                                  dict(part) if part else None, dict(prefs))


def show(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.show`: what a selection in the tree shows (`service.show`)."""
    from . import show as showing

    state = _open(state, 'project.show')
    objects, records, part, prefs = _selected(state, params, 'project.show', showing.PREFS)
    if 'component' in prefs and prefs['component'] not in ('magnitude', 'real', 'imag', 'phase'):
        raise bad_request('project.show "component" is magnitude, real, imag or phase')
    if prefs.get('line') is not None and not isinstance(prefs['line'], (int, float)):
        raise bad_request('project.show "line" is a frequency in Hz, or null')
    if prefs.get('shape_view') not in (None, 'animate', 'table', 'mac', 'values'):
        raise bad_request('project.show "shape_view" is animate, table, mac or values, or null')
    for key in ('projection', 'arrows', 'sensors', 'limits'):
        if key in prefs and not isinstance(prefs[key], bool):
            raise bad_request(f'project.show "{key}" is true or false')
    from .show import TABLE_VIEWS, VALUES_CHOICES, VALUES_FORMS

    if 'values_dofs' in prefs and prefs['values_dofs'] not in VALUES_CHOICES:
        raise bad_request('project.show "values_dofs" is all, control, reference, response or '
                          'monitor')
    drawn = prefs.get('averaging')
    if drawn is not None and not (isinstance(drawn, Mapping)
                                  and not set(drawn) - set(showing.AVERAGING_FIELDS)):
        raise bad_request('project.show "averaging" is null or holds '
                          + ', '.join(showing.AVERAGING_FIELDS))
    cut = prefs.get('truncation')
    if cut is not None and not _numbers_of(cut, showing.TRUNCATION_FIELDS):
        raise bad_request('project.show "truncation" is null or holds '
                          + ' and '.join(showing.TRUNCATION_FIELDS) + ', each a number')
    if prefs.get('drive') is not None and not isinstance(prefs['drive'], str):
        raise bad_request('project.show "drive" is a DOF or null')
    if 'arrow_role' in prefs and prefs['arrow_role'] not in VALUES_CHOICES:
        raise bad_request('project.show "arrow_role" is all, control, reference, response or '
                          'monitor')
    if 'values_form' in prefs and prefs['values_form'] not in VALUES_FORMS:
        raise bad_request('project.show "values_form" is shapes, response or reference')
    if prefs.get('environment') is not None and not isinstance(prefs['environment'], str):
        raise bad_request('project.show "environment" is a name, or null')
    if 'table_view' in prefs and prefs['table_view'] not in TABLE_VIEWS:
        raise bad_request('project.show "table_view" is channels, response or reference')
    if prefs.get('tone') is not None and not isinstance(prefs['tone'], str):
        raise bad_request('project.show "tone" is a tone\'s name, or null')
    if prefs.get('quantity') is not None and not isinstance(prefs['quantity'], str):
        raise bad_request('project.show "quantity" is a quantity the view lists, or null')
    if 'sine_reading' in prefs and prefs['sine_reading'] not in ('curves', 'bars'):
        raise bad_request('project.show "sine_reading" is curves or bars')
    if 'coherence_reading' in prefs and prefs['coherence_reading'] not in ('curves', 'map'):
        raise bad_request('project.show "coherence_reading" is curves or map')
    from hertzforge.drawing.viz.geometry import drawing_once

    from .tree import residual_picks

    picked, residual = residual_picks(state.project,
                                      {str(k): list(v) for k, v in records.items()})
    # a view changes nothing, so its mesh is drawn once, and kept for the next view
    with drawing_once():
        return showing.show(state.project, list(objects), picked,
                            dict(part) if part else None, dict(prefs), residual)


def actions(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.actions`: what a selection can take (`service.actions`)."""
    from . import actions as acting

    state = _open(state, 'project.actions')
    objects = params.get('objects', [])
    if not isinstance(objects, list) or not all(isinstance(n, str) for n in objects):
        raise bad_request('project.actions needs "objects", the selected objects\' names')
    missing = [n for n in objects if n not in state.project]
    if missing:
        raise not_found(f'no object named {missing[0]!r}')
    records = params.get('records') or {}
    if not isinstance(records, Mapping):
        raise bad_request('project.actions "records" maps an object\'s name to its picked records')
    part = params.get('part')
    if part is not None and not isinstance(part, Mapping):
        raise bad_request('project.actions "part" names a part of a geometry in the tree')
    from .tree import residual_picks

    picked, residual = residual_picks(
        state.project, {str(k): [int(i) for i in v] for k, v in records.items()})
    return acting.actions(state.project, list(objects), picked, part, residual)


def read_ahead(state: OpenProject | None) -> None:
    """Parse every shape set's DOFs once (`ShapeSet._parsed_dofs`) and count the
    nodes it holds in fewer than three directions (`correlate.partial_nodes`), which
    the set then keeps: the action table reads both on every pick (which modes a
    model's elements can be read with, which way a pair is projected), and drawing
    the set reads the parsed DOFs too. A model's set holds millions of
    DOFs, which take seconds to parse, so they are parsed as a project comes in and
    not on the first pick that asks."""
    if state is None:
        return
    from hertzforge.core.correlate import partial_nodes
    from hertzforge.core.shapes import ShapeSet

    for obj in list(state.project.objects):
        if isinstance(obj, ShapeSet):
            obj._parsed_dofs()
            partial_nodes(obj)


def define_units(state: OpenProject | None, params: Mapping[str, Any]) -> list[int]:
    """`project.define_units`: units declared on an object by table and
    row (`service.units.define`); the records converted."""
    from . import units as declared

    state = _open(state, 'project.define_units')
    name = _name(params, 'name', 'project.define_units')
    converted = declared.define(state.project, name, params.get('units'))
    state.modified = True
    return converted


def activate(state: OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.activate`: the geometry data is drawn on when nothing else
    names one."""
    from hertzforge.core.geometry import Geometry

    state = _open(state, 'project.activate')
    name = _name(params, 'geometry', 'project.activate')
    if name not in state.project:
        raise not_found(f'the project has no object named {name!r}')
    if not isinstance(state.project[name], Geometry):
        raise refused(f'{name} is a {kind_of(state.project[name]).replace("_", " ")}, '
                      'not a geometry')
    if state.project.active_geometry != name:
        state.project.active_geometry = name
        state.project.journal.append(f'project.active_geometry = {name!r}')
        state.modified = True


# ---- test setups ------------------------------------------------------------------------------

def setups(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.setups`: what a test's screen can open, the project's
    saved setups and its runs' records, each with the module it is for.
    With no project open both lists are empty: there is nothing to open. With `origin`, that of a
    draft on a screen, the same origin as the project holds it now comes too: a specification may
    be superseded or changed while a setup made from it is open."""
    from hertzforge.core.run_record import RunRecord
    from hertzforge.core.test_setup import TestSetup
    from hertzforge.io.seeds import origin_now

    origin = params.get('origin')
    if origin is not None and not isinstance(origin, Mapping):
        raise bad_request('project.setups "origin" is the origin of a setup')
    if state is None:
        return {'setups': [], 'runs': [], **({} if origin is None else {'origin': dict(origin)})}
    if origin is not None:
        # asked of one draft at every change of the project: the lists are not wanted then
        return {'setups': [], 'runs': [], 'origin': origin_now(state.project, origin)}
    saved, runs = [], []
    for name, obj in state.project.items():
        if isinstance(obj, TestSetup):
            saved.append({'name': name, 'module': obj.module, 'title': obj.title,
                          'protocol': obj.protocol, 'origin': origin_now(state.project, obj.origin),
                          'holds': obj.describe()})
        elif isinstance(obj, RunRecord):
            runs.append({'name': name, 'module': obj.test, 'title': obj.title,
                         'run_uid': obj.run_uid, 'run_id': obj.run_id,
                         'outcome': obj.outcome, 'source': obj.source,
                         'has_config': bool(obj.config), 'holds': obj.describe()})
    return {'setups': saved, 'runs': runs}


def save_setup(state: OpenProject | None, params: Mapping[str, Any]) -> str:
    """`project.save_setup`: a test's setup saved into the project under
    `name`. A name the project already holds is refused unless `replace`
    is true and that object is itself a setup. Answers the name used."""
    from hertzforge.core.test_setup import TestSetup

    state = _open(state, 'project.save_setup')
    name = _name(params, 'name', 'project.save_setup')
    held = params.get('setup')
    if not isinstance(held, Mapping) or not isinstance(held.get('config'), Mapping):
        raise bad_request('project.save_setup needs "setup", with "module" and "config"')
    try:
        setup = TestSetup.from_dict(held)
    except (KeyError, TypeError, ValueError) as error:
        raise bad_request(f'project.save_setup: {error}') from error
    project = state.project
    if name in project or name in project.unresolved:
        if not (params.get('replace') is True and isinstance(project.get(name), TestSetup)):
            raise refused(f'the project already holds an object named {name!r}; '
                          'choose another name or replace a saved setup')
        a_persons_to_remove(project, [name], 'replacing')
        project[name] = setup
    else:
        name = project.add(name, setup)
    state.modified = True
    return name


def open_setup(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.open_setup`: a saved setup, or the setup a run's record
    holds, as the shell fills a test's draft with it. Nothing is
    configured: the shell's draft goes through the same configure call
    and checks as one typed in."""
    from hertzforge.core.run_record import RunRecord
    from hertzforge.core.test_setup import TestSetup

    state = _open(state, 'project.open_setup')
    name = _name(params, 'name', 'project.open_setup')
    if name not in state.project:
        raise not_found(f'the project has no object named {name!r}')
    obj = state.project[name]
    if isinstance(obj, TestSetup):
        from hertzforge.io.seeds import origin_now

        return {**obj.as_dict(), 'origin': origin_now(state.project, obj.origin)}
    if isinstance(obj, RunRecord):
        try:
            return TestSetup.from_run(obj, name).as_dict()
        except ValueError as error:
            raise refused(f'{name}: {error}') from error
    raise refused(f'{name} is a {kind_of(obj).replace("_", " ")}, not a setup or a run record')


# ---- the channel table's home ---------------------------------------------------------------

def _channel_tables(project: Any) -> list[str]:
    from hertzforge.core.channel_table import ChannelTable

    return [name for name, obj in project.items() if isinstance(obj, ChannelTable)]


def channel_table(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.channel_table`: one of the project's channel tables as the
    control service's rows, through the one mapping
    (`io.run_convert.rows_from_channel_table`), with its control loops.
    With no `name`, the project's only channel table; a project with
    several names them and asks for one. A table without the controller's
    columns is given them at their defaults, and the answer says so."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.io.run_convert import environment_to_json, rows_from_channel_table

    state = _open(state, 'project.channel_table')
    held = _channel_tables(state.project)
    name = params.get('name')
    if name is None:
        if not held:
            raise not_found('the project holds no channel table')
        if len(held) > 1:
            raise refused(f'the project holds {len(held)} channel tables '
                          f'({", ".join(held)}); name one')
        name = held[0]
    name = _name({'name': name}, 'name', 'project.channel_table')
    if name not in state.project:
        raise not_found(f'the project has no object named {name!r}')
    table = state.project[name]
    if not isinstance(table, ChannelTable):
        raise refused(f'{name} is a {kind_of(table).replace("_", " ")}, not a channel table')
    warnings: list[str] = []
    if not table.has_controller_settings:
        table = copy.deepcopy(table)
        table.add_controller_settings()
        warnings.append(f'{name} had no controller settings, so each channel was given them '
                        'at their defaults: on, unbound and without abort limits.')
    try:
        rows = rows_from_channel_table(table)
    except (ValueError, TypeError) as error:
        raise refused(f'{name}: {error}') from error
    return {'name': name, 'channels': rows, 'tables': held,
            'environments': {key: environment_to_json(env)
                             for key, env in table.environments.items()},
            'warnings': warnings}


def put_channel_table(state: OpenProject | None, params: Mapping[str, Any]) -> str:
    """`project.put_channel_table`: the control service's rows saved as the
    project's channel table `name`, through the one mapping
    (`io.tables.channel_table_of_rows`), each value checked as a write
    checks a column. A name the project already holds is refused unless
    `replace` is true and that object is itself a channel table; the
    table's control loops are kept when `environments` is not given.
    Answers the name used."""
    from hertzforge.core.channel_table import ChannelTable
    from hertzforge.io import tables
    from hertzforge.io.run_convert import environment_to_json

    state = _open(state, 'project.put_channel_table')
    name = _name(params, 'name', 'project.put_channel_table')
    project = state.project
    present = project.get(name) if name in project else None
    held = name in project or name in project.unresolved
    if held and not (params.get('replace') is True and isinstance(present, ChannelTable)):
        raise refused(f'the project already holds an object named {name!r}; '
                      'choose another name or replace a channel table')
    environments = params.get('environments')
    if environments is None and isinstance(present, ChannelTable):
        environments = {key: environment_to_json(env)
                        for key, env in present.environments.items()}
    try:
        table = tables.channel_table_of_rows(params.get('channels'), environments)
    except (tables.TableContentError, ValueError, TypeError) as error:
        raise bad_request(f'project.put_channel_table: {error}') from error
    if isinstance(present, ChannelTable):
        a_persons_to_remove(project, [name], 'replacing')
        with core_refusals():
            project.check_not_issued(name)
        project[name] = table
    else:
        name = project.add(name, table)
    state.modified = True
    return name


# ---- seeds: an analysis object fills part of a test's setup ------------------------------------

def seeds(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.seeds`: the objects in the open project that could fill
    part of `module`'s setup (`io.seeds.offers`); an empty list while no
    project is open."""
    from hertzforge.io import seeds as seeding

    module = _name(params, 'module', 'project.seeds')
    if state is None:
        return {'seeds': []}
    return {'seeds': seeding.offers(state.project, module)}


def checksums(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.checksums`: the SHA-256 of each object in `names` the
    open project holds (`io.seeds.checksum`, the one a seed's origin
    carries), so a screen that took an object can tell when it is no
    longer the object it took. A name the project does not hold is left
    out of the answer."""
    names = params.get('names')
    if not isinstance(names, list) or not all(isinstance(n, str) and n for n in names):
        raise bad_request('project.checksums needs "names", a list of object names')
    if state is None:
        return {'checksums': {}}
    return {'checksums': {name: content_hash(state.project[name])
                          for name in names if name in state.project}}


def _module_lines(given: Any) -> dict[str, Any]:
    """A seed's `lines`: the sample rate and the frame of the module the reference is put on;
    what the module runs of them is asked by the seed (`module_lines.why_not`)."""
    from hertzforge.io.module_lines import number_of

    if not isinstance(given, Mapping) or set(given) != {'fs_hz', 'n_pts'} or any(
            isinstance(each, bool) or not isinstance(each, (int, float))
            or not math.isfinite(number_of(each)) for each in given.values()
    ) or given['n_pts'] != int(given['n_pts']):
        raise bad_request('project.seed "lines" is {"fs_hz", "n_pts"}, a sample rate and a whole '
                          'number of points')
    return {'fs_hz': float(given['fs_hz']), 'n_pts': int(given['n_pts'])}


def _station_rows(given: Any) -> list[Mapping[str, Any]]:
    """A seed's `table`: the control service's rows, each with its number and its role."""
    if not isinstance(given, list) or not all(
            isinstance(row, Mapping) and isinstance(row.get('index'), int)
            and isinstance(row.get('role'), str) for row in given):
        raise bad_request('project.seed "table" is the rows of a channel table, each with its '
                          '"index" and "role"')
    return given


#: the unit each quantity a several-shaker setup is typed in has on the wire
_WIRE_UNITS = {'mass': 'lb', 'force': 'lbf', 'length': 'in', 'velocity': 'in/s'}


def _entry_units() -> dict[str, dict[str, Any]]:
    """For each quantity a several-shaker setup holds in one unit, the display system's unit to
    ask for it in and what takes a number typed there to the setup's."""
    from hertzforge.units import si_transform

    from .display_units import words_in

    out = {}
    for quantity, wire in _WIRE_UNITS.items():
        unit, per_si = words_in(quantity)
        out[quantity] = {'unit': unit, 'wire_unit': wire,
                         'to_wire': 1.0 / (per_si * si_transform(wire, quantity)[0])}
    return out


def seed(state: OpenProject | None, params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.seed`: the part of `module`'s configuration the object
    `name` fills, its protective numbers apart, and its origin
    (`io.seeds.seed`), with `shown`, the same in words for the person who
    checks it (`io.seeds.shown`). Nothing is configured: the shell puts the part
    into a test's draft once the operator has seen what it changes, and
    the draft goes through the same configure call and checks as one
    typed in. An object the module cannot control to is refused with
    the reason."""
    from hertzforge.io import seeds as seeding

    state = _open(state, 'project.seed')
    name = issued_object(state.project, _name(params, 'name', 'project.seed'))
    module = _name(params, 'module', 'project.seed')
    options: dict[str, Any] = {}
    for key, kind in (('channel', str), ('units', str), ('tones', str), ('record', int)):
        value = params.get(key)
        if value is None:
            continue
        if not isinstance(value, kind) or isinstance(value, bool):
            raise bad_request(f'project.seed "{key}" is a {kind.__name__}')
        options[key] = value
    if params.get('lines') is not None:
        options['lines'] = _module_lines(params['lines'])
    if params.get('table') is not None:
        options['table'] = _station_rows(params['table'])
    try:
        part = seeding.seed(state.project, name, module, **options)
        return {**part, 'shown': seeding.shown(part, state.project),
                **({'entry_units': _entry_units()} if 'channel_table' in part else {})}
    except KeyError as error:
        raise not_found(f'the project has no object named {error.args[0]!r}') from error
    except seeding.SeedRefused as error:
        raise refused(str(error)) from error
