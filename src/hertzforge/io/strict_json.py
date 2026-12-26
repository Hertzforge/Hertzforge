"""Reading a JSON file that somebody else may have written, whole or not at all.

What a reader takes, a project later has to save and open again. Python's own
JSON reader takes more than that: a number that is not one (`NaN`), one too
large for a double (`1e400`, which becomes infinite), half of a surrogate pair,
a name given twice in one group (the last wins) and nesting without end. Each is
refused here in words that say where it stands. `of_form` then holds what was
read to the form its reader needs, so a wrong type is refused before anything is
taken and not where something first trips over it.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from .refusals import held_text, json_words, not_a_file

#: how deep the groups and lists of a file may go, as `core.canonical` holds a
#: project's own
DEEPEST = 50


@dataclass(frozen=True)
class Number:
    """A finite number, not under `least`, above `above` and not over `most`,
    a whole one where `whole` is set."""

    least: float | None = None
    above: float | None = None
    most: float | None = None
    whole: bool = False

    def wrong(self, value: Any) -> str:
        """What is wrong with `value`, in words; '' for nothing."""
        kind = 'whole number' if self.whole else 'number'
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return f'{_kind(value)} where a {kind} belongs'
        try:
            number = float(value)
        except OverflowError:
            return 'a number too large to hold'
        if math.isnan(number):
            return 'not a number (NaN)'
        if math.isinf(number):
            return 'infinite, or too large to hold'
        if self.whole and number != int(number):
            return f'{value:g} where a whole number belongs'
        if self.least is not None and number < self.least:
            return f'{value:g}, which is under {self.least:g}'
        if self.above is not None and number <= self.above:
            return f'{value:g}, which is not above {self.above:g}'
        if self.most is not None and number > self.most:
            return f'{value:g}, which is over {self.most:g}'
        return ''


@dataclass(frozen=True)
class Maybe:
    """What `form` is, or nothing (null)."""

    form: Any


#: a text, true or false, and anything at all
TEXT, FLAG, ANY = 'text', 'flag', 'any'
#: a finite number, one not under zero, one above zero, and a count from zero
NUMBER, FROM_ZERO, ABOVE_ZERO = Number(), Number(least=0.0), Number(above=0.0)
COUNT = Number(least=0.0, whole=True)

Place = tuple[str | int, ...]


class Missing(ValueError):
    """A part a form needs that is not there."""


def _kind(value: Any) -> str:
    if value is None:
        return 'nothing'
    if isinstance(value, bool):
        return 'true or false'
    if isinstance(value, (int, float)):
        return 'a number'
    if isinstance(value, str):
        return 'a text'
    return 'a group of parts' if isinstance(value, Mapping) else 'a list'


def _called(name: str) -> str:
    said = ascii(name)
    return said if len(said) <= 60 else f"{said[:57]}...'"


def where(place: Place) -> str:
    """A place in a file as a person finds it: `'required_s' of item 2 of
    'tests'`."""
    if not place:
        return 'the file'
    out, parts = [], list(place)
    while parts:
        last = parts.pop()
        out.append(f'item {last + 1}' if isinstance(last, int) else _called(last))
    return ' of '.join(out)


def of_form(value: Any, form: Any, place: Place = ()) -> None:
    """Refuse (ValueError) a value that is not of `form`, saying where and what
    is wrong.

    A form is `TEXT`, `FLAG`, `ANY`, a `Number`, a `Maybe`, a tuple of forms of
    which one has to fit, a list holding the form of every item, or a mapping of each part's name to its form. A name that ends
    in `?` may be missing, and the name `*` gives the form of every part not
    named. Parts a form does not name are left to the reader."""
    wrong = ''
    if isinstance(form, Maybe):
        if value is not None:
            of_form(value, form.form, place)
    elif isinstance(form, tuple):
        for each in form[:-1]:
            with contextlib.suppress(ValueError):
                return of_form(value, each, place)
        of_form(value, form[-1], place)
    elif isinstance(form, Number):
        wrong = form.wrong(value)
    elif form == TEXT:
        wrong = '' if isinstance(value, str) else f'{_kind(value)} where a text belongs'
    elif form == FLAG:
        wrong = '' if isinstance(value, bool) else f'{_kind(value)} where true or false belongs'
    elif isinstance(form, list):
        if not isinstance(value, (list, tuple)):
            wrong = f'{_kind(value)} where a list belongs'
        else:
            for k, each in enumerate(value):
                of_form(each, form[0], (*place, k))
    elif isinstance(form, Mapping):
        if not isinstance(value, Mapping):
            wrong = f'{_kind(value)} where a group of parts belongs'
        else:
            _parts(value, form, place)
    if wrong:
        raise ValueError(f'{where(place)} is {wrong}')


def _parts(value: Mapping[str, Any], form: Mapping[str, Any], place: Place) -> None:
    named = set()
    for key, inner in form.items():
        name = key.removesuffix('?')
        named.add(name)
        if key == '*':
            continue
        if name in value:
            of_form(value[name], inner, (*place, name))
        elif name == key:
            raise Missing(f'{where(place)} lacks a part: it has no {_called(name)}')
    if '*' in form:
        for name, each in value.items():
            if name not in named:
                of_form(each, form['*'], (*place, name))


#: whole numbers from here up are not each a double, so the hash another
#: program works out for itself (`io.article_model.canonical`) takes none
SHARED = 2 ** 53


def holdable(value: Any, below: float | None = None) -> None:
    """Refuse (ValueError) what a project cannot save and open again, wherever in
    `value` it stands: a number that is not finite or is too large, half of a
    surrogate pair, a zero character, and nesting past `DEEPEST`. With `below`
    a number of that size or more too."""
    for place, each in _leaves(value):
        if isinstance(each, bool) or each is None:
            continue
        if isinstance(each, (int, float)):
            wrong = NUMBER.wrong(each)
            if not wrong and below is not None and abs(each) >= below:
                wrong = f'{each:g}, larger than the {below:g} the file may hold'
        elif isinstance(each, str):
            wrong = held_text(each)
        else:
            wrong = f'nested deeper than {DEEPEST} groups and lists'
        if wrong:
            raise ValueError(f'{where(place[:8])} is {wrong}')


def _leaves(value: Any, place: Place = ()) -> Iterator[tuple[Place, Any]]:
    """Every value and name with its place; a group or a list only when it
    stands too deep to go into."""
    if isinstance(value, Mapping):
        if len(place) >= DEEPEST:
            yield place, value
            return
        for name, each in value.items():
            yield (*place, name), name
            yield from _leaves(each, (*place, name))
    elif isinstance(value, (list, tuple)):
        if len(place) >= DEEPEST:
            yield place, value
            return
        for k, each in enumerate(value):
            yield from _leaves(each, (*place, k))
    else:
        yield place, value


def _once(pairs: Sequence[tuple[str, Any]]) -> dict[str, Any]:
    out = dict(pairs)
    if len(out) != len(pairs):
        seen: set[str] = set()
        for name, _value in pairs:
            if name in seen:
                raise _Twice(name)
            seen.add(name)
    return out


class _Twice(Exception):
    """A name that stands twice in one group."""


def parsed(data: bytes | str, what: str, error: type[ValueError] = ValueError,
           checked: bool = True, kind: str = 'JSON') -> Any:
    """What `data` holds as JSON; `error`, in words that begin with `what` and
    name the `kind` of file, for what is not JSON, gives a name twice or cannot be held (`holdable`, which
    `checked` leaves out)."""
    raw = data.encode('utf-8', 'surrogatepass') if isinstance(data, str) else data
    try:
        held = json.loads(raw.decode('utf-8'), object_pairs_hook=_once)
    except _Twice as twice:
        raise error(f'{what} gives {_called(twice.args[0])} twice in one group, and only one can '
                    'be meant') from None
    except (ValueError, RecursionError) as failed:
        raise error(f'{what} is not {kind}: {json_words(failed, raw)}') from None
    if checked:
        try:
            holdable(held)
        except ValueError as wrong:
            raise error(f'{what}: {wrong}') from None
    return held


def bytes_of(path: str | os.PathLike, error: type[ValueError] = ValueError) -> bytes:
    """The bytes of the file at `path`. `error`, in words, for a path that cannot
    be one and for what is not a file; the system's own refusal (no such file, no
    permission) passes."""
    path = usable(path, error)
    with open(path, 'rb') as f:
        return f.read()


def usable(path: str | os.PathLike, error: type[ValueError] = ValueError) -> str:
    """`path` with `~` expanded, once it can be the path of a file: `error`, in
    words, for one no file can have and for a folder, a pipe or a device, whose
    reading may never end."""
    text = os.path.expanduser(os.fsdecode(path))
    wrong = not_a_file(text)
    if wrong:
        raise error(wrong)
    if os.path.isdir(text):
        raise error(f'{os.path.basename(os.path.normpath(text)) or text} is a folder, not a file')
    os.stat(text)
    return text


def read(path: str | os.PathLike, error: type[ValueError] = ValueError,
         kind: str = 'JSON') -> Any:
    """What the JSON file at `path` holds, read strictly (`parsed`)."""
    data = bytes_of(path, error)
    return parsed(data, os.path.basename(os.fspath(path)), error, kind=kind)
