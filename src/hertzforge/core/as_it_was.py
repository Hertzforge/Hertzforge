"""What puts a project back as it was, when a change of it does not finish."""

from __future__ import annotations

import copy
from collections.abc import Iterable
from typing import Any

import numpy as np
import pandas as pd

from .lazy_copy import LazyCopy

#: kinds that nothing changes in place
_PLAIN = frozenset({str, int, float, bool, complex, bytes, type(None)})


def _changes_in_place(value: Any) -> bool:
    """Whether an operation may change `value` where it stands: a container, the cells of a table,
    or the words of channels (a link gives them their roles). An array of numbers is made anew,
    and a copy of a long record's would be its memory over again."""
    return type(value) in (list, dict, set) or isinstance(value, pd.DataFrame) or (
        isinstance(value, np.ndarray) and value.dtype.kind in 'OUS')


def _copied(value: Any) -> Any:
    """`value` with every container in it copied, down to what is no container: an event is a dict
    in a list, and its sources a list in that."""
    kind = type(value)
    if kind in _PLAIN:
        return value
    if kind in (dict, LazyCopy):
        return {key: _copied(each) for key, each in value.items()}
    if kind in (list, tuple):
        # most are the words of channels, by the thousand: copied whole and not one by one
        if _PLAIN.issuperset(map(type, value)):
            return value if kind is tuple else value.copy()
        return kind(_copied(each) for each in value)
    return copy.copy(value) if _changes_in_place(value) else value


def _fields(obj: Any) -> dict[str, Any]:
    # taken in one go first: the reader thread keeps what it read ahead on a shape set
    # (`projects.read_ahead`) while a step begins, and a dict that grows cannot be looped over
    return {key: _copied(value) for key, value in dict(getattr(obj, '__dict__', {})).items()}


class AsItWas:
    """What puts a project back as it is now, when it is called: its objects, each the one it is
    and not a copy of it, what each holds, and all the project keeps beside them.

    An array of numbers is taken to be made anew by what changes it. An object that may be written
    into where it stands is kept whole (`keep`), before it is."""

    def __init__(self, project: Any, also: Iterable[Any] = ()) -> None:
        self.project: Any = project
        self.objects: dict[str, Any] = dict(project)
        self.held: dict[int, tuple[Any, dict[str, Any]]] = {
            id(obj): (obj, _fields(obj)) for obj in (*self.objects.values(), *also)}
        self.whole: set[int] = set()
        self.beside: dict[str, Any] = _fields(project)
        if 'data_index' in self.beside:                # an object, changed where it stands
            self.beside['data_index'] = copy.deepcopy(self.beside['data_index'])

    def keep(self, name: str) -> None:
        """Keep every array of an object too. What else it held is kept as it was at first: an
        operation may have worked on the object, a record given a step, before it is asked."""
        obj = self.objects.get(name)
        if obj is not None and id(obj) not in self.whole:
            self.whole.add(id(obj))
            self.held[id(obj)] = obj, copy.deepcopy(self.held[id(obj)][1])

    def objects_then(self, name: str) -> Any:
        """An object as it was, for one kept whole (`keep`)."""
        obj = self.objects[name]
        then = copy.copy(obj)
        vars(then).clear()
        vars(then).update(self.held[id(obj)][1])
        return then

    def __call__(self) -> None:
        dict.clear(self.project)
        dict.update(self.project, self.objects)
        for obj, fields in (*self.held.values(), (self.project, self.beside)):
            if fields:
                vars(obj).clear()
                vars(obj).update(fields)


def as_it_was(project: Any) -> AsItWas:
    """What puts the project back as it is now. An import that fails partway is put back by it
    too."""
    return AsItWas(project)
