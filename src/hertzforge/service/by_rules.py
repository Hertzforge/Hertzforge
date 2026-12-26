"""Why a step was made, said by what runs the operation and not by the operation: Run All Stages
gives its reason, and an operation sent what it does not use says so."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

#: (the object read, a finding of it) of what was settled before the operation ran
_FOUND: ContextVar[tuple[tuple[str, Any], ...]] = ContextVar('found_before', default=())
_BY_RULES: ContextVar[tuple[str, Mapping[str, Any]]] = ContextVar('by_rules', default=('', {}))


@contextmanager
def found_before(found: tuple[tuple[str, Any], ...]) -> Iterator[None]:
    """Have the steps made inside keep these findings, each of an object the step reads."""
    token = _FOUND.set(found)
    try:
        yield
    finally:
        _FOUND.reset(token)


@contextmanager
def by_rules(why: str, chosen: Mapping[str, Any]) -> Iterator[None]:
    """Have the steps made inside say `why` after their own notes, and `chosen` of who chose the
    params it names."""
    token = _BY_RULES.set((why, chosen))
    try:
        yield
    finally:
        _BY_RULES.reset(token)
