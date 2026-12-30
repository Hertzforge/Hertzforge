"""The recovery copy: the open project written aside after every step that changes it, so a service
or a page that ends takes nothing with it.

The copy of a project saved before lies beside its file; that of a project never saved lies under
the data folder in force (`io.data_folder.data_root`). Each has a line in `<data folder>/recovery`
that says what it is of, which is how a service that starts finds it. Nothing is written anywhere
else. A copy goes when the project is saved, when a person discards it, and when its page closes
with nothing unsaved.

The copy of a project an agent works on lies under the data folder too, whatever file it is of, and
its line names the agent, so it is offered as the agent's unsaved changes and never as a person's.
Whoever takes it back takes what an agent brings: nothing it says a person did holds until a person
confirms it (`core.brought_in`). An agent is offered its own copies and no other, and names none
(`agent_paths`).

A service that keeps a copy holds a lock beside its line, which the system lets go of when the
process ends, however it ends. So a copy is another service's only while that one runs, whatever
program has the number it had.

A page closed and a page read again look the same to the service, so it holds the project for a
moment for the page to take back. The copy is offered in that time too: whoever opens the
application again a moment after closing it is not shown an empty project with no word of the work."""

from __future__ import annotations

import contextlib
import json
import logging
import os
import uuid
from collections.abc import Mapping
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any, ClassVar

from hertzforge.core.derivation import DerivationRecord
from hertzforge.core.wording import when_said
from hertzforge.io import atomic
from hertzforge.io.atomic import Held, key_of

from . import acting, bring_in, station_saves
from .agent_paths import RECOVERY, RECOVERY_SUFFIX
from .protocol import bad_request, not_found, refused

log = logging.getLogger('hertzforge.service')

SUFFIX = RECOVERY_SUFFIX


def _folder() -> str:
    from hertzforge.io.data_folder import data_root

    return os.path.join(data_root(), RECOVERY)


def _iso(when: float) -> str:
    return datetime.fromtimestamp(when, UTC).isoformat()


def at_words(when: float) -> str:
    """A time as a page is sent it, which says it on its own clock: 2026-12-24 12:02 UTC."""
    return datetime.fromtimestamp(when, UTC).strftime('%Y-%m-%d %H:%M UTC')


def write_copy(project: Any, path: str) -> None:
    """The project written to `path` with nothing of it changed, and no line of its journal."""
    # not inside `journal_as`, which is the project's and not this thread's: an operation on another
    # thread would write no line either, and be taken for one that changed nothing
    project.save_copy(path)


def _lock_of(ident: str) -> str:
    return os.path.join(_folder(), f'{ident}.lock')


def _kept_by_another(ident: str) -> bool:
    """Whether a service that runs keeps this copy, by the lock it holds. What an ended one left
    of its lock is removed. A copy with none is of an ended service too, or of a build that held
    none."""
    lock = _lock_of(ident)
    if not os.path.exists(lock):
        return False
    try:
        file = atomic._taken(lock)
    except OSError:
        return True
    if file is None:
        return True
    atomic._let_go(lock, file)
    return False


def _last_step(project: Any) -> str:
    """The step done last in any derivation of the project, in words; '' where there is none."""
    from .ops_environment import _op_title

    last = max(((step['at'], _op_title(step['operation']), name)
                for name, record in project.items() if isinstance(record, DerivationRecord)
                for step in record.steps), default=None)
    return '' if last is None else f'{last[1]}, in {last[2]}'


class Aside:
    """The recovery copy of one connection's project."""

    #: the copies the connections of this process keep
    live: ClassVar[set[str]] = set()
    #: those of `live` whose page went away or broke off: offered to any page, while the project is
    #: still held for its own to take back (`server.Service.keep`)
    left: ClassVar[set[str]] = set()

    def __init__(self) -> None:
        self.id: str = uuid.uuid4().hex
        self.copy: str = ''
        #: which opening of a project it is of (`OpenProject.opened`)
        self.opened: str = ''
        self._lock: int | None = None

    def _line(self) -> str:
        return os.path.join(_folder(), f'{self.id}.json')

    def _say(self, line: Mapping[str, Any]) -> None:
        """Write the line of this copy, held by this process from the first."""
        if self._lock is None:
            self._lock = atomic._taken(_lock_of(self.id))
        part = f'{self._line()}.part'
        with open(part, 'w', encoding='utf-8') as out:
            json.dump(dict(line), out)
        atomic.once_free(os.replace, part, self._line())

    def write(self, project: Any) -> None:
        """Write the copy as the project is now, for whoever works on it (`acting`). What the disk
        refuses is said in the service's log, and the work goes on."""
        agent = acting.agent()
        file = project.file or ''
        stem = os.path.splitext(file)[0]
        # of its own name, so two windows on one file keep a copy each
        copy = (f'{stem}.{self.id[:8]}{SUFFIX}' if file and agent is None
                else os.path.join(_folder(), f'{self.id}{SUFFIX}'))
        try:
            os.makedirs(_folder(), exist_ok=True)
            write_copy(project, copy)
            known = project._known_files.get(key_of(file)) if file else None
            self._say({
                    'title': project.name, 'file': file, 'copy': copy, 'agent': agent,
                    'opened': self.opened,
                    'by': '' if agent else str(acting.person().get('name') or ''),
                    'last': _last_step(project),
                    # the file as it was last read or saved here, so a save of the copy over
                    # what another window saved since is refused as this project's own is
                    'known': None if known is None else asdict(known)})
        except Exception as error:  # noqa: BLE001 - the work itself must not stop for its copy
            log.warning('The recovery copy could not be written: %s', type(error).__name__)
            return
        if self.copy and self.copy != copy:
            _gone(self.copy)
        self.copy = copy
        Aside.live.add(self.id)

    def drop(self) -> None:
        """Remove the copy: the project is saved, or nothing of it is unsaved."""
        if self.copy:
            _gone(self.copy)
            _gone(self._line())
        self.let_go()

    def let_go(self) -> None:
        """Leave the copy where it is for a later page to find."""
        Aside.live.discard(self.id)
        Aside.left.discard(self.id)
        if self._lock is not None:
            atomic._let_go(_lock_of(self.id), self._lock)
            self._lock = None
        self.id, self.copy = uuid.uuid4().hex, ''


def _gone(path: str) -> None:
    """Remove a copy or a line, and every part of one that was not finished: a copy has a name of
    its own, so no other process is writing it."""
    for each in (path, f'{path}.part'):
        with contextlib.suppress(OSError):
            os.unlink(each)
    atomic.clean(path, ended=True)


def _held() -> list[dict[str, Any]]:
    """What each copy with no page on it is of; for an agent, its own alone."""
    out, asks = [], acting.agent()
    try:
        names = sorted(os.listdir(_folder()))
    except OSError:
        return []
    for name in names:
        if not name.endswith('.json'):
            continue
        ident = name.removesuffix('.json')
        try:
            with atomic.once_free(open, os.path.join(_folder(), name), encoding='utf-8') as held:
                line = json.load(held)
            copy, file = str(line['copy']), str(line['file'])
            when = os.path.getmtime(copy)
            agent = line.get('agent')
            known = None if line.get('known') is None else Held(**line['known'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
        if not copy.endswith(SUFFIX):
            continue
        if ident not in Aside.left and (ident in Aside.live or _kept_by_another(ident)):
            continue
        if asks is not None and agent != asks:
            continue
        saved = None
        if file and os.path.exists(file) and os.path.getmtime(file) >= when:
            saved = os.path.getmtime(file)
        out.append({'id': ident, 'title': str(line.get('title') or ''), 'file': file,
                    'copy': copy, 'when': when, 'known': known, 'saved': saved,
                    'saved_by': '' if saved is None else station_saves.saved_by(file),
                    'by': str(line.get('by') or ''), 'last': str(line.get('last') or ''), 'line': line,
                    'agent': None if agent is None else str(agent)})
    return sorted(out, key=lambda each: -each['when'])


def _said(held: Mapping[str, Any]) -> str:
    when = when_said(_iso(held['when']))
    last = f' The last step done in it is {held["last"]}.' if held['last'] else ''
    if held['agent'] is None:
        by = f' by {held["by"]}' if held['by'] else ''
        said = f'Work{by} on {held["title"]} was not saved. The last of it is from {when}.{last}'
    else:
        said = (f'The agent {held["agent"]} changed {held["title"]} and did not save it. The last '
                f'of its changes is from {when}.{last} Restore them to look at them, or discard '
                'them.')
    if held['saved'] is None:
        return said
    by = f' by {held["saved_by"]}' if held['saved_by'] else ''
    return (f'{said} {os.path.basename(held["file"])} was saved{by} after that, at '
            f'{when_said(_iso(held["saved"]))}. Restoring opens this copy as a project not saved yet, '
            'beside the file, and replaces nothing.')


def found(file: str = '') -> list[dict[str, Any]]:
    """The copies of work not saved, the latest first; of `file` alone where given. `agent` names
    the agent whose changes a copy holds, '' for a person's, `by` the person who gave a name,
    `last_step` the step done last, `opened` the opening of a project it is of, and `saved_since` when the file was saved after the copy was
    made, '' where it was not."""
    return [{'id': each['id'], 'title': each['title'], 'file': each['file'],
             'at': at_words(each['when']), 'agent': each['agent'] or '', 'by': each['by'],
             'last_step': each['last'], 'opened': str(each['line'].get('opened') or ''),
             'saved_since': '' if each['saved'] is None else at_words(each['saved']),
             'said': _said(each)}
            for each in _held()
            if not file or each['file'] and os.path.abspath(each['file']) == os.path.abspath(file)]


def _one(params: Mapping[str, Any]) -> dict[str, Any]:
    ident = params.get('id')
    if not isinstance(ident, str):
        raise bad_request('project.recover needs "id", one of those project.recovery gives')
    for each in _held():
        if each['id'] == ident:
            return each
    raise not_found('that recovery copy is not there any more')


def offered(params: Mapping[str, Any]) -> None:
    """Refuse a copy that is not there, or that is not for whoever asks."""
    _one(params)


def restore(params: Mapping[str, Any]) -> tuple[Any, Aside]:
    """The project a copy holds, bound to the file it was saved in, with what it was not saved
    of; and the copy, which stays until it is saved. What an agent left is brought in by it. Where
    the file was saved since, the project is bound to none, so nothing is written over it."""
    import hertzforge as hz

    from .projects import OpenProject

    held = _one(params)
    try:
        project = hz.Project.open(held['copy'])
    except Exception as error:
        raise refused(f'the recovery copy of {held["title"]} cannot be read '
                      f'({when_said(_iso(held["when"]))})') from error
    project.file = (held['file'] or None) if held['saved'] is None else None
    project._known_files.clear()
    if project.file and held['known'] is not None:
        project._known_files[key_of(project.file)] = held['known']
    if held['agent'] is not None:
        acting.running_as(held['agent'], bring_in.marked, project, list(project),
                          held['file'] or held['copy'])
    aside = Aside()
    aside.id, aside.copy = held['id'], held['copy']
    Aside.live.add(aside.id)
    state = OpenProject(project, modified=True)
    aside.opened = state.opened
    with contextlib.suppress(OSError):                 # this service's now, and no other's
        aside._say({**held['line'], 'opened': state.opened})
    return state, aside


def discard(params: Mapping[str, Any]) -> None:
    """Remove one copy kept aside and the line that says what it is of."""
    held = _one(params)
    _gone(held['copy'])
    _gone(os.path.join(_folder(), f'{held["id"]}.json'))
