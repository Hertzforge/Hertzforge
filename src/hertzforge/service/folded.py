"""The notes of a result with those that say the same of many records said once.

An operation that reads forty records has forty notes that differ in two numbers. The step keeps
each; what a person reads first says it once, with how many records it is of and the range of each
number."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence

from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import count_of

#: notes alike before they are said as one
FOLDED_AT = 3
_NUMBER = re.compile(r'(?<![\w.])[+-]?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?(?![\w.]*[A-Za-z][+-])(?!\.\d)')
#: a record's label, the DOF first: "101Z+", "3X- (run 2)"
_LABEL = re.compile(r'^, (?P<label>[^:;.]{1,60}): ')


def folded(notes: Sequence[str], records: Collection[str], what: str = 'record') -> list[str]:
    """`notes` in their order, each group of `FOLDED_AT` or more that begin with one of the names
    `records` and otherwise differ in their numbers alone as one note, where its first was."""
    named = sorted(filter(None, records), key=len, reverse=True)
    groups: dict[str, list[tuple[str, str, str]]] = {}
    keys: list[str | None] = []
    for note in notes:
        name = next((each for each in named if note.startswith(each)), None)
        rest = '' if name is None else note[len(name):]
        label = _LABEL.match(rest)
        if name is None or not (label or rest.startswith(': ')):
            keys.append(None)
            continue
        text = rest[label.end():] if label else rest[2:]
        key = _NUMBER.sub('#', text)
        groups.setdefault(key, []).append((name, label['label'] if label else '', text))
        keys.append(key)
    out, done = [], set()
    for note, key in zip(notes, keys, strict=True):
        if key is None or len(groups[key]) < FOLDED_AT:
            out.append(note)
        elif key not in done:
            done.add(key)
            out.append(_together(groups[key], what))
    return out


def one_text(texts: Sequence[str]) -> str | None:
    """Texts that differ in their numbers alone as one, with the range of each number; None for
    texts that differ in more."""
    if len({_NUMBER.sub('#', text) for text in texts}) != 1:
        return None
    ranges = iter([_range(column) for column in zip(*map(_NUMBER.findall, texts), strict=True)])
    return _NUMBER.sub(lambda _match: next(ranges), texts[0])


def _together(alike: Sequence[tuple[str, str, str]], what: str) -> str:
    names = list(dict.fromkeys(name for name, _label, _text in alike))
    said = one_text([text for _name, _label, text in alike])
    return f'{count_of(len(alike), what)} of {first_few(names, "sources")}: {said}'


def _range(texts: Sequence[str]) -> str:
    low, high = min(texts, key=float), max(texts, key=float)
    return low if float(low) == float(high) else f'({low} to {high})'
