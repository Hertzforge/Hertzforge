"""Who accepted, discarded or wrote something in a report, and when.

A record of an act says who did it in the words a derivation says who chose a
value (`canonical.choice`): a person, or an agent by its name. It adds the level
an agent worked at, the time, and a hash of the words as they then stood, so
words changed afterward are not read as the ones accepted.

A person nobody named is said to be "at the station, not named": the station's
own listener takes whoever reaches it as the person there, a program on the same
computer too, so the words claim no more than where the act came from.

An act nobody recorded, as in a file saved before they were kept, is said to be
not recorded. It is never read as a person's.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import datetime
from typing import Any

from .canonical import checked_choice, digest, now, text

#: a person whom nothing names
STATION = 'at the station, not named'
#: the same, where the words around it want a noun: 'chosen by ...'
PERSON = f'a person {STATION}'


def who(by: Any) -> dict[str, Any]:
    """Who did an act, checked: 'person', 'agent', or a mapping of `by` with
    `name`, an agent's `level`, and `at`, an ISO 8601 time (now when left out).

    ValueError for anything else, and for 'default': an act is somebody's."""
    held = {'by': by} if isinstance(by, str) else by
    if not isinstance(held, Mapping) or not {'by'} <= set(held) <= {'by', 'name', 'level', 'at'}:
        raise ValueError('who did it is person or agent, or a mapping of by, name, level and at, '
                         f'not {by!r}')
    out = checked_choice({key: held[key] for key in ('by', 'name') if key in held})
    if out['by'] == 'default':
        raise ValueError('an act is a person\'s or an agent\'s, never a default\'s')
    if held.get('level'):
        if out['by'] != 'agent':
            raise ValueError('only an agent works at a level')
        out['level'] = text(held['level'])
    at = held.get('at') or now()
    try:
        datetime.fromisoformat(at)
    except (TypeError, ValueError):
        raise ValueError(f'the time of an act is an ISO 8601 time, not {at!r}') from None
    return {**out, 'at': text(at)}


def act(what: str, by: Any, words: str) -> dict[str, Any]:
    """The act `what` as `by` did it (`who`) on `words`, to be kept."""
    return {'act': text(what), **who(by), 'of': digest(words)}


def checked(held: Any) -> list[dict[str, Any]]:
    """The acts a file keeps, each checked; [] for none."""
    if held is None:
        return []
    if isinstance(held, (str, bytes, Mapping)) or not isinstance(held, Sequence):
        raise TypeError(f'the acts on record are a list, not {type(held).__name__}')
    out = []
    for each in held:
        if not isinstance(each, Mapping) or not {'act', 'by', 'at', 'of'} <= set(each):
            raise ValueError(f'an act on record says what it was, by whom, when and of what, '
                             f'not {each!r}')
        rest = {key: value for key, value in each.items() if key not in ('act', 'of')}
        out.append({'act': text(each['act']), **who(rest), 'of': text(each['of'])})
    return out


def standing(held: Any, stated: Iterable[tuple[str, Any]], by: Any) -> list[dict[str, Any]]:
    """The acts behind what is now `stated`, each (what was done, the words): the one
    `held` for the same words, so sending them again does not make them another's, or
    else a new one by `by`; none where nobody says who."""
    past = {(each['act'], each['of']): each for each in checked(held)}
    out = []
    for done, words in stated:
        if (done, digest(words)) in past:
            out.append(past[done, digest(words)])
        elif by is not None:
            out.append(act(done, by, words))
    return out


def latest(held: Iterable[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    """The last act of each kind, in the order they were done."""
    held = list(held)
    last = {each['act']: k for k, each in enumerate(held)}
    return [held[k] for k in sorted(last.values())]


def said(held: Mapping[str, Any]) -> str:
    """Who did an act, in words that follow it: 'at the station, not named', 'by a person, EF',
    'by an agent, helper, at Plan level'."""
    name = held.get('name')
    if held['by'] == 'person':
        return f'by a person, {name}' if name else STATION
    level = held.get('level')
    return ', '.join(('by an agent', name or 'its name not known',
                      f'at {level.capitalize()} level' if level else 'its level not known'))


def line(done: str, held: Mapping[str, Any], words: str | None = None) -> str:
    """An act in words: what was `done`, by whom and when, and, given the
    `words` as they stand, whether they have changed since."""
    changed = words is not None and digest(words) != held['of']
    return (f'{done} {said(held)}, {held["at"]}'
            + ('; the words have changed since' if changed else ''))
