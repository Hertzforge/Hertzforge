"""Where an agent client of the analysis service may name files: inside the data folder alone,
as on the control service (`schema/PROTOCOL.md`, "Agent Seat", `path_outside_data_root`).

Every file or folder an agent's request names, to read or to write, must resolve inside the
service's data root (where the control service writes its runs; the records root is the same
folder unless the control service is given another, which the analysis service is not told).
The path must be absolute, without a `..` part, and land inside the folder once every link
along it is followed, a dangling one too (so a link out of the folder is out, even to a file not
yet written). A person's requests are not checked.

The analysis service's requests do not name their paths alike, so the check does not rely on a
list of methods:

- a member named in `PATH_KEYS`, at any depth, is a path (or several, one per line or separated
  by semicolons) whenever it is a non-empty string, a list of strings or an object of strings:
  the control service's names, and the ones the analysis service writes to or searches;
- a param of an operation is one where the operation declares it (`descriptors.Param.path`),
  whatever it is called;
- every other string, at any depth, is taken for a path when it looks like one (it starts with
  `/`, `\\`, `~`, `./` or `../`, or a drive letter) or names something that exists from the
  service's working folder, so a bare name that would be read where the service runs is caught
  too. A word that is not a path is left alone.

A param of an operation that names an object of the project is none of these, whatever it is called:
`check` leaves it to the operation, which finds the object or refuses.

What a person did or set at this station lies in the data folder too, and none of it is an agent's to
name, to read or to write: `KEPT` is the one list of it, with the recovery copies that lie beside
their files (`recovery`). An agent reaches a recipe, a report template or a calibration record by
the requests made for them, which name no file.

A request may put an ending on the name it is given, or take one off, so its paths are checked twice:
as they are named (`check`), before anything runs, and as they are written (`check_written`), which
every writer of a file asks just before it writes (`io.atomic.asked_first`). No writer can change a
path after that.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import PurePath
from typing import Any

from ..io.data_folder import data_root
from .protocol import ProtocolError, refused

#: members that are paths whenever they hold text: the control service's (`path`, `folder`,
#: `pair_path`), and the analysis service's own outputs and folder lists
PATH_KEYS = ('path', 'folder', 'pair_path', 'paths', 'out', 'search', 'runs')

#: the folder of what this station records of a person's saves (`station_saves`)
STATION = 'station'
#: the folder of the recovery copies, and how the name of each ends (`recovery`)
RECOVERY = 'recovery'
RECOVERY_SUFFIX = '.recovery.hforge'

#: every folder and file of the data folder that holds what a person did or set at this station, and
#: what it is; the last ones are the control service's
KEPT = {STATION: 'where this station records what a person saved',
        RECOVERY: 'where work not saved yet is kept',
        'recipes': 'where this station keeps its own recipes',
        'report_templates': 'where this station keeps its own report templates',
        'calibration': "where this station's calibration records are kept",
        'calibration_policy.json': 'the calibration policy of this station',
        'sensors': "where this station's sensor library is kept",
        'channel_table.json': 'the channel table of this station',
        'laws': 'where the control laws installed at this station are kept',
        'model_holds': "where this station's register of holds on stored models is kept"}
#: the folder a control service that simulates keeps the same names in
SIMULATED = 'simulate'

_LOOKS = re.compile(r'^(?:[/\\~]|\.{1,2}(?:[/\\]|$)|[A-Za-z]:)')

_HALF = re.compile('[\ud800-\udfff]')


def roots() -> list[str]:
    """The folders an agent may name files in: the data root."""
    return [data_root()]


def inside_roots(path: str, folders: Sequence[str]) -> bool:
    """`path` resolves inside one of `folders`: absolute, no `..` part, and where it lands
    once every link along it is followed (a dangling one to where it points) lies in a folder
    that exists, itself resolved."""
    if not os.path.isabs(path) or '..' in PurePath(path).parts:
        return False
    real = os.path.realpath(path)
    for folder in folders:
        if not os.path.isdir(folder):
            continue
        root = os.path.realpath(folder)
        if real == root or real.startswith(root.rstrip(os.sep) + os.sep):
            return True
    return False


def _as_a_disk_takes_it(part: str) -> str:
    """One part of a path as every disk takes it: the letters alike in any case, and the dots and
    spaces at its end, which some disks and some requests leave off, gone."""
    return part.casefold().rstrip('. \t\r\n')


def kept(path: str, folders: Sequence[str]) -> str:
    """What of a person's at this station `path`, inside one of `folders`, lands in (`KEPT`), in any
    case of letters and with any dots or spaces after it, since a disk may take them alike; '' for
    none."""
    real = os.path.realpath(path)
    for folder in folders:
        if not inside_roots(path, [folder]):
            continue
        inside = os.path.relpath(real, os.path.realpath(folder))
        parts = [_as_a_disk_takes_it(part) for part in PurePath(inside).parts]
        if parts and parts[0] == SIMULATED:
            parts = parts[1:]
        if parts and parts[0] in KEPT:
            return KEPT[parts[0]]
        if parts and parts[-1].endswith(RECOVERY_SUFFIX):
            return 'a copy of work not saved yet'
    return ''


def _pieces(text: str) -> list[str]:
    return [p.strip() for p in text.replace(';', '\n').splitlines() if p.strip()]


def _named(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield from _pieces(value)
    elif isinstance(value, Sequence):
        for one in value:
            if isinstance(one, str):
                yield from _pieces(one)
    elif isinstance(value, Mapping):
        for one in value.values():
            if isinstance(one, str):
                yield from _pieces(one)


def _no_name(text: str) -> str:
    """Which character of `text` the name of no file can hold, in words; '' for none: a NUL, or half
    of a surrogate pair, which is no character of its own and cannot be written."""
    if '\0' in text:
        return 'a NUL character'
    return 'half of a character (a lone surrogate)' if _HALF.search(text) else ''


def _like_a_path(text: str) -> bool:
    if _LOOKS.match(text) or _no_name(text):
        return True
    try:
        return os.path.lexists(text)
    except (OSError, ValueError):
        return True


def named_paths(params: Any, declared: Mapping[str, bool] | None = None) -> list[tuple[str, str]]:
    """Every path `params` names, by the member that names it: `PATH_KEYS` members whole, and
    any other text that looks like a path or names something that exists. `declared` says of a
    member, by where it is ('params.target'), whether it is a path, whatever it is called."""
    declared = declared or {}
    out: list[tuple[str, str]] = []

    def walk(value: Any, at: str) -> None:
        if isinstance(value, Mapping):
            for key, one in value.items():
                here = f'{at}.{key}' if at else str(key)
                if declared.get(here, key in PATH_KEYS):
                    out.extend((here, p) for p in _named(one))
                    if not isinstance(one, (Mapping, list, tuple)):
                        continue
                walk(one, here)
        elif isinstance(value, (list, tuple)):
            for i, one in enumerate(value):
                walk(one, f'{at}[{i}]')
        elif isinstance(value, str):
            texts = [value.strip(), *_pieces(value)] if value.strip() else []
            for text in dict.fromkeys(texts):
                if _like_a_path(text):
                    out.append((at, text))

    walk(params, '')
    return list(dict.fromkeys(out))


def _as_declared(method: str, params: Any) -> tuple[Any, dict[str, bool]]:
    """The params of a request without those of an operation that name an object of the project,
    which are looked up there and never read as a path, and whether each of the operation's other
    params is a path."""
    if method != 'op.run' or not isinstance(params, Mapping) \
            or not isinstance(params.get('params'), Mapping):
        return params, {}
    from .server import OPERATIONS  # it reads this module

    op = next((op for op in OPERATIONS if op.id == params.get('op')), None)
    known = {param.name: param for param in op.params} if op is not None else {}
    objects = {name for name, param in known.items() if param.kinds}
    return ({**params, 'params': {key: value for key, value in params['params'].items()
                                  if key not in objects}},
            {f'params.{name}': param.path for name, param in known.items()})


def _kept_refused(which: str, what: str, detail: dict[str, Any]) -> ProtocolError:
    return refused(f'{which} is {"in the folder " * what.startswith("where")}{what}, '
                   'which no agent client may name', 'station_folder', detail)


def check(method: str, params: Any) -> None:
    """Refuse an agent's request that names a file or folder anywhere but inside the data folder
    (`refused`, reason `path_outside_data_root`), one of a person's there (`station_folder`), or one
    no file can have (`path_not_valid`)."""
    folders = roots()
    named = named_paths(*_as_declared(method, params))
    for member, path in named:
        if what := _no_name(path):
            # shown escaped: the reply is written as text too
            shown = _HALF.sub(lambda half: ascii(half[0])[1:-1], path.replace('\0', '\\x00'))
            raise refused(f'{member} ({shown}) holds {what}, which the name of no file or folder '
                          'can hold.', 'path_not_valid',
                          {'method': method, 'param': member, 'path': shown})
    for member, path in named:
        what = kept(path, folders)
        if what:
            raise _kept_refused(f'{member} ({path})', what,
                                {'method': method, 'param': member, 'path': path})
    outside = [(m, p) for m, p in named if not inside_roots(p, folders)]
    if not outside:
        return
    member, path = outside[0]
    raise refused(f'An agent client may name files only inside the service\'s data folder '
                  f'({folders[0]}); {member} ({path}) is not.', 'path_outside_data_root',
                  {'method': method, 'param': member, 'path': path,
                   'params': list(dict.fromkeys(m for m, _ in outside))})


def check_written(path: str) -> None:
    """Refuse the file or folder an agent's request is about to write at `path`, every ending on it,
    where that is one of a person's (`station_folder`), or leaves the data folder by a link
    (`path_outside_data_root`). A place outside the data folder was chosen by the service, since
    `check` lets an agent name none. A file a person has open or last saved here is refused too
    (`persons_file`, `station_saves.a_persons`)."""
    from .station_saves import refuse_a_persons  # it reads this module

    folders = roots()
    if what := kept(path, folders):
        raise _kept_refused(f'{path}, the file this would write,', what, {'path': path})
    named = os.path.abspath(path)
    if any(named.startswith(os.path.join(as_said, '')) for folder in folders
           for as_said in (os.path.abspath(folder), os.path.realpath(folder))) \
            and not inside_roots(named, folders):
        raise refused(f'{path}, the file this would write, is a link out of the service\'s data '
                      f'folder ({folders[0]}), where alone an agent client may write',
                      'path_outside_data_root', {'path': path})
    refuse_a_persons(path)
