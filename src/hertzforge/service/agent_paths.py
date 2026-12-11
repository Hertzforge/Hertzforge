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
- every other string, at any depth, is taken for a path when it looks like one (it starts with
  `/`, `\\`, `~`, `./` or `../`, or a drive letter) or names something that exists from the
  service's working folder, so a bare name that would be read where the service runs is caught
  too. A word that is not a path is left alone.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterator, Mapping, Sequence
from pathlib import PurePath
from typing import Any

from ..io.data_folder import data_root
from .protocol import refused

#: members that are paths whenever they hold text: the control service's (`path`, `folder`,
#: `pair_path`), and the analysis service's own outputs and folder lists
PATH_KEYS = ('path', 'folder', 'pair_path', 'paths', 'out', 'target', 'search', 'runs')

_LOOKS = re.compile(r'^(?:[/\\~]|\.{1,2}(?:[/\\]|$)|[A-Za-z]:)')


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


def _like_a_path(text: str) -> bool:
    if _LOOKS.match(text):
        return True
    try:
        return os.path.lexists(text)
    except (OSError, ValueError):
        return True


def named_paths(params: Any) -> list[tuple[str, str]]:
    """Every path `params` names, by the member that names it: `PATH_KEYS` members whole, and
    any other text that looks like a path or names something that exists."""
    out: list[tuple[str, str]] = []

    def walk(value: Any, at: str) -> None:
        if isinstance(value, Mapping):
            for key, one in value.items():
                here = f'{at}.{key}' if at else str(key)
                if key in PATH_KEYS:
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


def check(method: str, params: Any) -> None:
    """Refuse (`refused`, reason `path_outside_data_root`) an agent's request that names a file
    or folder anywhere but inside the data folder."""
    folders = roots()
    outside = [(m, p) for m, p in named_paths(params) if not inside_roots(p, folders)]
    if not outside:
        return
    member, path = outside[0]
    raise refused(f'An agent client may name files only inside the service\'s data folder '
                  f'({folders[0]}); {member} ({path}) is not.', 'path_outside_data_root',
                  {'method': method, 'param': member, 'path': path,
                   'params': list(dict.fromkeys(m for m, _ in outside))})
