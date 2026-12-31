"""A project's start and what it says of itself: a new project with its details and its own file
(`project.new`), those details later (`project.set_details`), and what a list of recent files is,
read without loading one (`project.describe`). schema/PROTOCOL.md, Projects, has the contract.
"""

from __future__ import annotations

import errno
import os
import stat
from collections.abc import Mapping
from typing import Any

from hertzforge.core import project_details
from hertzforge.io import atomic
from hertzforge.io.native import hforge_path

from . import projects
from .protocol import ProtocolError, bad_request, core_refusals, refused

#: how many files `project.describe` reads in one request
MOST_DESCRIBED = 100

#: the longest a file's name can be on the disks projects are kept on
LONGEST = 255

#: files a test's record carries beside its data, which open as no project
NO_DATA = ('.md', '.pdf', '.docx', '.png', '.jpg', '.jpeg', '.html')


def details_of(project: Any) -> dict[str, str]:
    """A project's details for its summary, '' where none was given, with the article on one line
    (`article_said`) as a test's record takes it."""
    return {**{name: str(project.details.get(name) or '') for name in project_details.FIELDS},
            'article_said': project_details.article_said(project.details)}


def _given(params: Mapping[str, Any], method: str) -> dict[str, str]:
    """What `params` says of a project, as `Project.set_details` takes it."""
    details, units = params.get('details'), params.get('units')
    if details is not None and not isinstance(details, Mapping):
        raise bad_request(f'{method} "details" is an object of '
                          f'{", ".join(project_details.FIELDS)}')
    try:
        given = project_details.checked(details or {})
    except (ValueError, TypeError) as error:
        raise bad_request(f'{method} "details": {error}') from None
    if units is not None:
        if not isinstance(units, str):
            raise bad_request(f'{method} "units" is the name of a unit system')
        given['display_units'] = units
    return given


def _where(params: Mapping[str, Any], title: str) -> str | None:
    """The file a new project is to have, None for none. A project given a folder is named for
    its title there."""
    if 'path' in params and 'folder' in params:
        raise bad_request('project.new takes "path", the file, or "folder", where a file named '
                          'for the title goes, not both')
    for key in ('path', 'folder'):
        given = params.get(key)
        if given is None:
            continue
        if not isinstance(given, str) or not given.strip():
            raise bad_request(f'project.new "{key}" is a place on the analysis service\'s machine')
        place = os.path.abspath(os.path.expanduser(given))
        with core_refusals():                   # a format a project is not kept in
            return hforge_path(place if key == 'path' else os.path.join(
                place, projects._file_name(title, 'Project') + '.hforge'))
    return None


def _made(folder: str) -> list[str]:
    """Make `folder` and those above it that are not there; the ones made, the innermost first."""
    missing, at = [], folder
    while not os.path.isdir(at) and os.path.dirname(at) != at:
        missing.append(at)
        at = os.path.dirname(at)
    os.makedirs(folder, exist_ok=True)
    return missing


def new(params: Mapping[str, Any], shown_in: str | None = None) -> projects.OpenProject:
    """`project.new`: an empty project with its title and its details, and, with `path` or
    `folder`, its file, written now. `shown_in` is the unit system of the page that asks, kept
    with the file where `units` names none. Refused with nothing written, and no folder made,
    where a file is there already or the place cannot be written."""
    given = _given(params, 'project.new')
    title = params.get('title')
    if title is None and isinstance(params.get('path'), str):
        title = os.path.splitext(os.path.basename(params['path'].strip()))[0]
    state = projects.new({} if title is None else {'title': title})
    with core_refusals():
        state.project.set_details(**given)
    path = _where(params, state.project.name)
    if path is None:
        return state
    name, folder = os.path.basename(path), os.path.dirname(path)
    atomic.asked_first(path)           # before the folder and the name, which are written first
    made: list[str] = []
    claimed = there = False
    try:
        made = _made(folder)
        there = True
        # the name is taken in the one step that finds it free, so of two that ask at once one is
        # refused, and a file that comes to be there meanwhile is not written over
        try:
            with open(path, 'xb'):
                claimed = True
        except FileExistsError:
            raise refused(f'{folder} already has a file named {name}. Give the project another '
                          'name or another folder, or open that file', 'file_exists',
                          {'path': path}) from None
        projects.save(state, {'path': path}, given.get('display_units') or shown_in)
    except BaseException as error:                  # one that is cancelled too
        if isinstance(error, ProtocolError) and error.reason == 'file_exists':
            raise
        if claimed and os.path.getsize(path) == 0:
            os.unlink(path)
        for each in made:
            try:
                os.rmdir(each)
            except OSError:
                break                           # it was not made, or something else is in it now
        if not isinstance(error, (ProtocolError, OSError)):
            raise
        if there and (getattr(error, 'errno', None) == errno.ENAMETOOLONG
                      or len(os.fsencode(name)) > LONGEST):
            raise refused(f'The name {name} is too long for this disk. Give the project a shorter '
                          'name', 'name_too_long', {'path': path}) from None
        why = (error.strerror if isinstance(error, OSError) else str(error)) or str(error)
        raise refused(f'{name} could not be written in {folder}: {why}. Choose another folder',
                      detail={'path': path}) from None
    return state


def set_details(state: projects.OpenProject | None, params: Mapping[str, Any]) -> None:
    """`project.set_details`: what the project says of its article, its operator and its units.
    One left out stays, and '' clears it."""
    state = projects._open(state, 'project.set_details')
    given = _given(params, 'project.set_details')
    project = state.project
    before = dict(project.details), project.display_units
    with core_refusals():
        project.set_details(**given)
    if (project.details, project.display_units) != before:
        state.modified = True


def describe(params: Mapping[str, Any]) -> dict[str, Any]:
    """`project.describe`: what each of `paths` is, for a list of recent projects. No object is
    loaded: a project file says its name and lists its objects by kind beside them."""
    paths = params.get('paths')
    if not isinstance(paths, list) or not all(isinstance(each, str) and each for each in paths):
        raise bad_request('project.describe "paths" is a list of paths')
    if len(paths) > MOST_DESCRIBED:
        raise bad_request(f'project.describe reads {MOST_DESCRIBED} files at most in one request')
    return {'files': [_described(each) for each in paths]}


def _described(given: str) -> dict[str, Any]:
    from hertzforge.io import format_of
    from hertzforge.io.atomic import gone
    from hertzforge.io.native import glance
    from hertzforge.io.run_folder import folder_of

    path = os.path.abspath(os.path.expanduser(given))
    out: dict[str, Any] = {'path': given, 'exists': False, 'gone': False, 'title': None, 'id': None,
                           'changed_unix': None, 'size': None, 'tests': None, 'runs': None, 'problem': ''}
    try:
        held = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return {**out, 'gone': gone(path), 'problem': 'The file is not there.'}
    except (OSError, ValueError) as error:
        said = getattr(error, 'strerror', None) or str(error)
        return {**out, 'problem': f'The file cannot be reached: {said}.'}
    out.update(exists=True, changed_unix=held.st_mtime)
    if folder_of(path) is not None:             # a control run opens as a project of that one run
        return {**out, 'title': os.path.basename(folder_of(path)), 'runs': 1}
    if stat.S_ISDIR(held.st_mode):
        return {**out, 'problem': 'This is a folder, and no control run recorded it.'}
    out['size'] = held.st_size
    if not held.st_size:
        return {**out, 'problem': 'The file is empty.'}
    if path.lower().endswith(NO_DATA):
        return {**out, 'problem': f'This is not a project. Its kind: {format_of(path)}.'}
    try:
        return {**out, **glance(path)}
    except Exception as error:  # noqa: BLE001 - whatever a damaged file raises is said of it
        return {**out, 'problem': f'The file cannot be read: {projects._unread(error, path)}'}
