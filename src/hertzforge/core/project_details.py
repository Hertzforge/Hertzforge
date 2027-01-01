"""What a project says of itself beside its objects: the article under test, who runs the test, and
notes, each only where a person gave it (`Project.set_details`).

The form of a new test starts from the article and the operator. A run already made says who ran it
and on what: where its record names no operator nobody else is named, and where it names no article
a report gives the project's, said to be the project's, so that nothing reads as recorded that was
not.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

#: each detail, and what a person calls it
FIELDS: dict[str, str] = {
    'article': 'test article', 'part_number': 'part number', 'serial_number': 'serial number',
    'operator': 'operator', 'notes': 'notes'}

#: the key a project's id is kept under beside its details, of which it is none
ID = 'id'

#: what is said after a fact the project gives and the run's record does not
BY_PROJECT = '(from the project\'s details; the run record does not say)'

#: the details of the project whose report or record is being read (`reading`)
_READ: ContextVar[Mapping[str, Any] | None] = ContextVar('project_details_read', default=None)


def id_in(details: Mapping[str, Any] | None) -> str | None:
    """The id kept with the `details` of a file, None where there is none."""
    held = (details or {}).get(ID)
    return held if isinstance(held, str) and held else None


def kept(project: Any) -> dict[str, Any]:
    """The details of a project as its file keeps them, with its id where it has one."""
    return {**project.details, **({ID: project.identity} if project.identity else {})}


def checked(given: Mapping[str, Any]) -> dict[str, str]:
    """The details `given` as a project keeps them: each on one line but the notes, which keep
    their lines. A detail given as '' stays '', which clears it.

    Raises
    ------
    ValueError
        For a detail no project has.
    TypeError
        For one that is not text.
    """
    out = {}
    for name, value in given.items():
        if name not in FIELDS:
            raise ValueError(f'a project has no detail {name!r}: it has {", ".join(FIELDS)}')
        if not isinstance(value, str):
            raise TypeError(f'the {FIELDS[name]} is text, not {type(value).__name__}')
        out[name] = value.strip() if name == 'notes' else ' '.join(value.split())
    return out


def article_said(details: Mapping[str, Any]) -> str:
    """The test article on one line, '' where nothing says what it is: 'Bracket, part number
    123-4, serial number 007'."""
    return ', '.join(filter(None, (
        str(details.get('article') or ''),
        *(f'{FIELDS[name]} {details[name]}' for name in ('part_number', 'serial_number')
          if details.get(name)))))


@contextmanager
def reading(details: Mapping[str, Any] | None) -> Iterator[None]:
    """Read what follows for a project of these `details`."""
    before = _READ.set(dict(details or {}))
    try:
        yield
    finally:
        _READ.reset(before)


def read() -> Mapping[str, Any]:
    """The details of the project being read (`reading`), empty where none is."""
    return _READ.get() or {}


def article_instead() -> str:
    """The article the project being read names, where a run's record names none, with where it is
    from; '' where the project names none either."""
    said = article_said(read())
    return f'{said} {BY_PROJECT}' if said else ''
