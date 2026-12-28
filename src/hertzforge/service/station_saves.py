"""The project files saved at this station by a person, by their SHA-256.

A project file holds what a person signed, accepted, approved or issued as names and hashes, and
nothing in it proves who gave them (`core.brought_in`). What this station can know is that a file
is one it wrote itself while a person was at it. `keep` records that of each project a person saves
that holds a person's act, in `<data folder>/station/saves`, a small file named by the hash.
`hold`, asked when an agent opens a project, lets those acts stand only in a file recorded so; in
any other they wait for a person to confirm them, as an import's do. One byte changed is another
file.

An agent adds nothing here: what it saves is not recorded, and no request of its may name a path in
the folder (`agent_paths`). A record that cannot be read, that is a folder or a link, or that is not
in the form `keep` writes, records nothing. Another program can write in the folder; what it leaves
where a record belongs is moved aside, and said.

`note` keeps beside those who last saved each project file here, a person or an agent, in
`<data folder>/station/last_saves`, a small file for each path. An agent never saves over a file a
person last saved (`a_persons`), and a person who opens one an agent saved is told whose it is.

Windows refuses for a moment a file that another program replaces or reads, so each read and rename
here waits (`atomic.once_free`). Where one is refused still, what it would have allowed is not
allowed: an agent's save is refused, and what a person did in a file an agent opens waits."""

from __future__ import annotations

import contextlib
import hashlib
import json
import logging
import os
import stat
import uuid
import weakref
from typing import Any

from hertzforge.core.brought_in import acts, waits
from hertzforge.core.canonical import now
from hertzforge.core.derivation import DerivationRecord
from hertzforge.io.atomic import key_of, once_free
from hertzforge.io.data_folder import data_root

from . import acting, bring_in
from .agent_paths import STATION
from .protocol import refused

log = logging.getLogger('hertzforge.service')

_FORM = 'hertzforge-station-save/1'
_LAST = 'hertzforge-last-save/1'


def _record(sha256: str) -> str:
    return os.path.join(data_root(), STATION, 'saves', f'{sha256}.json')


def _hashed(path: str) -> str:
    """The SHA-256 of the file at `path`; '' where it changed meanwhile. An OSError where it cannot
    be read."""
    before = once_free(os.stat, path)
    with once_free(open, path, 'rb') as file:
        said = hashlib.file_digest(file, 'sha256').hexdigest()
    return said if _when(before) == _when(once_free(os.stat, path)) else ''


def _sha256(path: str) -> str:
    """The SHA-256 of the file at `path`; '' where it cannot be read or changed meanwhile."""
    try:
        return _hashed(path)
    except OSError:
        return ''


def _read(record: str, form: str) -> dict[str, Any] | None:
    """What the record at `record` holds; None where there is none in this form. An OSError where
    there is one and it cannot be read, which says nothing of what it holds."""
    if not _is_a_file(record):
        return None
    try:
        with once_free(open, record, encoding='utf-8') as file:
            held = json.load(file)
    except (FileNotFoundError, ValueError):
        return None
    return held if isinstance(held, dict) and held.get('form') == form else None


def _when(found: os.stat_result) -> tuple[int, int, int]:
    return found.st_size, found.st_mtime_ns, found.st_ino


def when(path: str) -> tuple[int, int, int] | None:
    """What tells the file at `path` from another put in its place; None where there is none."""
    try:
        return _when(once_free(os.stat, path))
    except OSError:
        return None


def _last(path: str) -> str:
    return os.path.join(data_root(), STATION, 'last_saves',
                        f'{hashlib.sha256(os.fsencode(key_of(path))).hexdigest()}.json')


def note(project: Any, path: str) -> dict[str, Any] | None:
    """Record who saved the file just written at `path`: a person, or the agent and which steps
    are its own. What is recorded; None where nothing could be."""
    agent, sha256 = acting.agent(), _saved(project, path)
    if not sha256:
        return None
    held = {'form': _LAST, 'sha256': sha256, 'at': now(), 'agent': agent or '',
            'name': '' if agent else str(acting.person().get('name') or ''),
            'steps': _own_steps(project, agent) if agent else ''}
    record = _last(path)
    part = f'{record}.{uuid.uuid4().hex}.part'
    try:
        os.makedirs(os.path.dirname(record), exist_ok=True)
        with open(part, 'w', encoding='utf-8') as out:
            json.dump(held, out)
        once_free(os.replace, part, record)
    except OSError as error:
        log.warning('Who saved the file could not be recorded: %s', type(error).__name__)
        with contextlib.suppress(OSError):
            os.unlink(part)
    return held


def last(path: str) -> dict[str, Any] | None:
    """Who last saved the file at `path` as it is now (`note`); None where this station does not
    know, or another program changed it since."""
    try:
        held = _read(_last(path), _LAST)
        return None if held is None else _of(held, _hashed(path))
    except OSError:
        return None


def _of(held: dict[str, Any], sha256: str) -> dict[str, Any] | None:
    """Who saved, of a last-save record; None where it is of another file than `sha256`."""
    if not sha256 or held.get('sha256') != sha256:
        return None
    return {key: str(held.get(key) or '') for key in ('agent', 'name', 'at', 'steps')}


def _own_steps(project: Any, agent: str) -> str:
    """The steps an agent recorded, or chose a value of, in each derivation, in words."""
    out = []
    for name, record in project.items():
        if not isinstance(record, DerivationRecord) or record.frozen:
            continue
        own = [k + 1 for k, step in enumerate(record.steps) if any(
            who.get('by') == 'agent' and who.get('name') == agent
            for who in (step.get('recorded_by') or {}, *step['chosen'].values()))]
        if own:
            said = str(own[0]) if len(own) == 1 else \
                f'{", ".join(map(str, own[:-1]))} and {own[-1]}'
            out.append(f'step{"s" * (len(own) > 1)} {said} of {name}')
    return '; '.join(out)


#: the connections of this service, whose projects are open (`server.Connection`)
OPEN: weakref.WeakSet[Any] = weakref.WeakSet()


class Untold(Exception):
    """Whose a file is could not be found out: it, or a record of it, could not be read."""


def a_persons(path: str) -> str:
    """Why the file at `path` is a person's, in words: one has it open at this station, or last
    saved it here; '' where neither is so. `Untold` where a read that would say is refused, or the
    file changes while it is read: neither is an answer that it is nobody's."""
    try:
        if not stat.S_ISREG(once_free(os.stat, path).st_mode):
            return ''                                  # a folder too, which nobody saves over
    except PermissionError as error:
        raise Untold from error
    except (OSError, ValueError):
        return ''
    key = key_of(path)
    for each in list(OPEN):
        held = getattr(each, '_project', None)
        file = None if held is None else held.project.file
        if each.agent is None and each.follows is None and file and key_of(file) == key:
            return f'is open at the station{f" by {each.person}" if each.person else ""}'
    try:
        sha256 = _hashed(path)
        if not sha256:
            raise Untold
        said = _read(_last(path), _LAST)
        held = None if said is None else _of(said, sha256)
        kept = held is None and _kept(sha256)
    except FileNotFoundError:
        return ''
    except OSError as error:
        raise Untold from error
    if held is not None and not held['agent']:
        by = held['name'] or 'a person'
        return f'was last saved by {by} at this station'
    return f'was last saved by {saved_by(path) or "a person"} at this station' if kept else ''


def refuse_a_persons(path: str) -> None:
    """Refuse an agent the file at `path` where it is a person's (`a_persons`), or may be."""
    agent = acting.agent()
    if agent is None:
        return
    stem, suffix = os.path.splitext(os.path.basename(path))
    other = f'"{stem}, by {agent}{suffix}"'
    try:
        why = a_persons(path)
    except Untold:
        raise refused(
            f'{stem}{suffix} may be a person\'s file: it, or this station\'s record of who saved '
            'it, could not be read, as while another program has it open or writes it. An agent '
            'never saves over a person\'s file, so nothing was written. Try again in a moment, or '
            f'save under another name, such as {other}', 'persons_file', {'path': path}) from None
    if why:
        raise refused(
            f'{stem}{suffix} {why}, and an agent never saves over a person\'s file, so nothing was '
            f'written. Save under another name, such as {other}, and tell the '
            'person that name and what is new in it', 'persons_file', {'path': path})


def _saved(project: Any, path: str) -> str:
    """The SHA-256 of what this save wrote, and not of what has been put at `path` since: the one
    the save took of the finished file before it took its name, or, for a file too large for it
    to take one, that of the file there while it is the one written. '' for another."""
    wrote = project._known_files.get(key_of(path))
    if wrote is None or wrote.sha256:
        return '' if wrote is None else wrote.sha256
    found = when(path)
    said = _sha256(path)
    return said if found == when(path) and found is not None \
        and found[:2] == (wrote.size, wrote.modified_ns) else ''


def _is_a_file(path: str) -> bool:
    """Whether a file itself, and no link or folder, is at `path`. A PermissionError where the
    system does not say."""
    try:
        return stat.S_ISREG(once_free(os.lstat, path).st_mode)
    except PermissionError:
        raise
    except OSError:
        return False


def keep(project: Any, path: str) -> None:
    """Record the file just written at `path` as saved at this station, where a person asked for it
    and it holds a person's act. What stands where the record belongs and is none is moved aside.
    That, and a record the disk refuses, is told in `file_notes`: the file itself is saved, and
    with no record an agent that opens it finds the acts waiting."""
    if acting.agent() is not None or not any(acts(obj) for obj in project.values()):
        return
    sha256 = _saved(project, path)
    if not sha256:
        return
    record = _record(sha256)
    part = f'{record}.{uuid.uuid4().hex}.part'
    try:
        os.makedirs(os.path.dirname(record), exist_ok=True)
        with open(part, 'w', encoding='utf-8') as out:
            json.dump({'form': _FORM, 'sha256': sha256, 'file': os.path.basename(path),
                       'at': now(), 'by': acting.person()}, out)
            out.flush()
            os.fsync(out.fileno())
        if os.path.lexists(record) and not _is_a_file(record):
            aside = f'{record}.{uuid.uuid4().hex}.not-a-record'
            once_free(os.rename, record, aside)
            log.warning('Something that is no record stood where one belongs: %s', aside)
            project.file_notes.append(
                'Another program left something where this station records what a person saved. It '
                f'was moved aside, to {aside}, and the save is recorded')
        once_free(os.replace, part, record)
    except OSError as error:
        log.warning('The save could not be recorded as made at this station: %s',
                    type(error).__name__)
        with contextlib.suppress(OSError):
            os.unlink(part)
        project.file_notes.append(
            'The file is saved, but the station could not record that a person saved it '
            f'({error.strerror or type(error).__name__}), so what a person did in it waits to be '
            'confirmed where an agent opens it')


def saved_by(path: str) -> str:
    """The name of the person who saved the file at `path` as it is now, where this station
    recorded it and they gave one; '' otherwise."""
    try:
        with once_free(open, _record(_sha256(path)), encoding='utf-8') as held:
            by = json.load(held)['by']
        return str(by.get('name') or '')
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return ''


def _kept(sha256: str) -> bool:
    """Whether a person saved the file of this SHA-256 here. An OSError where the record of it
    cannot be read."""
    held = _read(_record(sha256), _FORM)
    return held is not None and held.get('sha256') == sha256


def hold(project: Any, path: str, read: tuple[int, int, int] | None) -> list[str]:
    """For an agent that opened the file at `path`, what a person did in it waits to be confirmed
    unless a person saved the file at this station; what is said of it, for the answer. `read` is
    `when` of the file before it was opened: another in its place since is not the one read."""
    if acting.agent() is None:
        return []
    held = [name for name, obj in project.items() if acts(obj) and not waits(obj)]
    if not held:
        return []
    with contextlib.suppress(OSError):                 # what cannot be read confirms nothing
        sha256 = _hashed(path)
        if sha256 and when(path) == read and _kept(sha256):
            return []
    return bring_in.said(project, bring_in.marked(project, held, path))
