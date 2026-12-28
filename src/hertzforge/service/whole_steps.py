"""A refused step changes nothing.

An operation adds what it made and then records its step, and the record may refuse the step: by
then the object is in the project, or has taken the place of the one that was there. An operation
held by `whole` puts the project back when its run does not finish, whatever stopped it, and every
request that changes a project is held the same way (`hand_edits.running`)."""

from __future__ import annotations

import copy
import dataclasses
import functools
import re
from collections.abc import Callable, Iterable
from typing import Any

import numpy as np
import pandas as pd

from ..core.lazy_copy import LazyCopy
from .descriptors import Operation
from .param_lists import with_lists
from .protocol import ProtocolError
from .same_record import counted_once
from .unused_params import says_unused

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


def whole(run: Callable[..., Any]) -> Callable[..., Any]:
    """An operation's `run`, which leaves the project as it was unless it finishes."""
    @functools.wraps(run)
    def held_run(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        put_back = as_it_was(project)
        try:
            return run(project, params, *args, **kwargs)
        except BaseException:                          # a request that is cancelled too
            put_back()
            raise
    return held_run


def _in_words(operation: Operation) -> Callable[[str], str]:
    """What a refusal calls the operation's params: a name in brackets after its label is left
    out, and one that stands alone is its label."""
    labels = {each.name: each.called for each in operation.params}
    bracketed = re.compile(r' \(`?(' + '|'.join(map(re.escape, labels)) + r')`?\)') if labels else None
    codes = [name for name in labels if '_' in name]
    alone = re.compile(r'(?<![\w."\'])(' + '|'.join(map(re.escape, codes)) + r')(?![\w="\'])') \
        if codes else None

    def said(text: str) -> str:
        if bracketed:
            text = bracketed.sub('', text)
        return alone.sub(lambda found: labels[found[1]], text) if alone else text
    return said


def says_words(operation: Operation) -> Callable[..., Any]:
    """The operation's `run`, whose refusals name a field as its form does."""
    run, said = operation.run, _in_words(operation)

    @functools.wraps(run)
    def held_run(*args: Any, **kwargs: Any) -> Any:
        try:
            return run(*args, **kwargs)
        except ProtocolError as error:
            error.message = said(error.message)
            error.args = (error.message, *error.args[1:])
            raise
    return held_run


def all_whole(operations: Iterable[Operation]) -> tuple[Operation, ...]:
    """The operations, each held to `whole`, to saying what it was sent and did not use, and to
    counting a record once (`same_record.counted_once`)."""
    held = (counted_once(dataclasses.replace(with_lists(each), run=says_unused(each)))
            for each in operations)
    return tuple(dataclasses.replace(each, run=whole(says_words(each))) for each in held)
