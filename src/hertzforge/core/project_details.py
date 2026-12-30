"""What a project says of itself beside its objects: the article under test, who runs the test, and
notes, each only where a person gave it (`Project.set_details`).

A report of a run, and the record of a new test, need the article and the operator. A run's own
record always says who ran it and on what; where it says neither, the project's details are given
in its place, and are said to be the project's, so that nothing reads as recorded that was not.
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

#: what is said after a fact the project gives and the run's record does not
BY_PROJECT = '(from the project\'s details; the run record does not say)'

#: the details of the project whose report or record is being read (`reading`)
_READ: ContextVar[Mapping[str, Any] | None] = ContextVar('project_details_read', default=None)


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


def instead(field: str) -> str:
    """What the project being read gives where a run's record says no `field`, 'operator' or
    'article', with where it is from; '' where it gives none."""
    details = read()
    said = article_said(details) if field == 'article' else str(details.get(field) or '')
    return f'{said} {BY_PROJECT}' if said else ''
