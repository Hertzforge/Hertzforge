"""The names in a sentence, kept as they were given while its quantities are put in other units.

A record can be called *Drop 2 m*, an event *5 g Sine* and a file *Run 10 Hz to 2 kHz.csv*. What
puts the quantities of a sentence in the units its reader chose (`core.ranges.quantities_said`,
`report.shown.readings`, `service.display_units.lengths_in_words`) cannot tell such a name from a
quantity by looking at it, so whoever asks says which names there are (`kept`), and those are out
of the sentence while it is converted (`outside`)."""

from __future__ import annotations

import functools
import os
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

#: what is a name, or several, wherever a record of the project holds it
_NAMED = frozenset((
    'name', 'new_name', 'names', 'title', 'called', 'object', 'objects', 'record', 'records', 'record_name',
    'channel', 'channels', 'channel_name', 'dof', 'dofs', 'source', 'sources', 'more', 'environment',
    'event', 'events', 'specification', 'specifications', 'derivation', 'series', 'policy', 'test',
    'tests', 'location', 'unit', 'units', 'by', 'approved_by', 'accepted_by', 'at_station', 'path', 'file',
    'revises', 'supersedes', 'geometry', 'model', 'reference', 'spec'))
#: what a record knows by the name it had and the one it has
_RENAMED = frozenset(('aliases', 'event_names'))


class _Names:
    """Names as they are asked for: gathered once, and only for a sentence that has a quantity."""

    def __init__(self, gather: Callable[[], Iterable[str]], more: _Names | None) -> None:
        self._gather, self._more = gather, more
        self._given: frozenset[str] | None = None
        self._read_as_more: frozenset[str] | None = None

    def given(self) -> frozenset[str]:
        if self._given is None:
            self._given = frozenset(self._gather()) | (
                frozenset() if self._more is None else self._more.given())
        return self._given

    def with_numbers(self) -> frozenset[str]:
        """Those a quantity could be read in: with a number that is not in a word, such as *S2*, or
        a power of a unit, and more than that number."""
        if self._read_as_more is None:
            self._read_as_more = frozenset(
                name for each in self.given() for name in _forms(each)
                if re.search(r'(?<![\w*^])\d', name) and not re.fullmatch(r'[-+.\d]+', name))
        return self._read_as_more


_KEPT: ContextVar[_Names | None] = ContextVar('names_kept_as_written', default=None)


def _forms(name: str) -> tuple[str, ...]:
    """A name, and as a page of a report writes it, where a star or a backtick is no markup."""
    said = ' '.join(name.split())
    return name, said, re.sub(r'([\\*`])', r'\\\1', said), said.replace('|', '\\|')


@contextmanager
def kept(gather: Callable[[], Iterable[str]]) -> Iterator[None]:
    """Leave the names `gather` gives, and those kept already, as they are in what is converted
    here. It is called once, when the first sentence with a quantity is."""
    token = _KEPT.set(_Names(gather, _KEPT.get()))
    try:
        yield
    finally:
        _KEPT.reset(token)


def with_names(build: Callable[..., Any]) -> Callable[..., Any]:
    """`build` with the names of the projects and records it is given kept in what it writes. One
    called by another that has them already takes that one's."""
    @functools.wraps(build)
    def built(*args: Any, **named: Any) -> Any:
        if _KEPT.get() is not None:
            return build(*args, **named)
        held = [each if isinstance(each, Mapping) else {'': each}
                for each in (*args, *named.values()) if isinstance(each, Mapping)
                or hasattr(each, '__dict__')]
        with kept(lambda: (name for each in held for name in of_project(each) if name)):
            return build(*args, **named)

    return built


def outside(text: str, convert: Callable[[str], str]) -> str:
    """`convert(text)`, with the names of `kept` out of its reach."""
    out, names = convert(text), _KEPT.get()
    if out == text or names is None:
        return out
    here = sorted((name for name in names.with_numbers() if name in text), key=len, reverse=True)
    if not here:
        return out
    held: list[str] = []

    def put_away(found: re.Match[str]) -> str:
        held.append(found[0])
        return chr(0xF0000 + len(held) - 1)

    # 'Drop 2 m' is not in 'Drop 2 m/s', nor '5 g' in '0.5 g'
    whole = re.compile(rf'(?<![\w.])(?:{"|".join(map(re.escape, here))})(?!\w|[²^*·]|/(?:s|Hz|m)\b|\.\d)')
    return re.sub('[\U000F0000-\U000FFFFD]', lambda found: held[ord(found[0]) - 0xF0000],
                  convert(whole.sub(put_away, text)))


def is_name(text: str) -> bool:
    """Whether the whole of a text is one of the names kept, a number alone among them."""
    names = _KEPT.get()
    return names is not None and text in names.given()


def names_in(held: Any, named: bool = False) -> Iterator[str]:
    """The names in what a record holds, which is mappings and lists: the texts under a key of
    `_NAMED`, each line of one."""
    if isinstance(held, str):
        if named:
            yield from (line for line in map(str.strip, held.split('\n')) if line)
    elif isinstance(held, Mapping):
        for key, value in held.items():
            if key in _RENAMED and isinstance(value, Mapping):
                yield from map(str, (*value, *value.values()))
            else:
                yield from names_in(value, str(key) in _NAMED)
    elif isinstance(held, (list, tuple)):
        for each in held:
            yield from names_in(each, named)


def of_file(path: str) -> tuple[str, ...]:
    """What a file is called: its path, its name, and that without its ending."""
    name = os.path.basename(path)
    return path, name, os.path.splitext(name)[0]


def of_request(params: Iterable[Any], values: Mapping[str, Any]) -> Iterator[str]:
    """The names in the values of an operation's `params`: the objects it is given, and what it is
    to call by a name, which nothing in the project has yet or, where it is refused, ever."""
    yield from names_in(values)
    for param in params:
        if (param.kinds or param.verb) and isinstance(values.get(param.name), str):
            yield from names_in(values[param.name], True)
    for key in ('path', 'paths'):
        for path in names_in(values.get(key), True):
            yield from of_file(path)


def of_project(objects: Mapping[str, Any]) -> Iterator[str]:
    """Every name a project holds: its objects, what its records call by a name, its people, its
    files, the channels and solids that have names of their own."""
    from .component import Component, Region
    from .component_map import ComponentMap
    from .derivation import DerivationRecord
    from .environment import Environment
    from .tailoring_policy import TailoringPolicy
    from .test_series import TestSeries

    yield from objects
    for obj in list(objects.values()):
        if isinstance(obj, (DerivationRecord, Environment, TailoringPolicy, TestSeries, Component,
                            Region, ComponentMap)):
            yield from names_in({key.lstrip('_'): held for key, held in vars(obj).items()})
            continue
        comment = getattr(obj, 'comment', None)
        if isinstance(comment, list):
            yield from filter(None, map(str, comment))
        for part in getattr(obj, 'solids', None) or ():
            if isinstance(name := getattr(part, 'name', None), str):
                yield name
    if isinstance(name := getattr(objects, 'name', None), str):
        yield name
    if isinstance(file := getattr(objects, 'file', None), str):
        yield from of_file(file)
    for entry in getattr(objects, 'data_index', ()):
        yield from of_file(entry.path or entry.name)
        yield from entry.objects
    yield from names_in(getattr(objects, 'object_groups', None) or [])
    yield from (test['name'] for test in getattr(objects, '_tests', ()))
