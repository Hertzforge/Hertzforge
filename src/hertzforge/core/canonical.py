"""What a derivation record and an environment are written as: plain data,
its canonical JSON, the hash of that, and who chose a value.

`plain` and `text` are the boundary: what they return, a file holds and
gives back the same, and what no file would is refused where it is given,
not when the project is saved.
"""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Mapping
from datetime import UTC, datetime
from typing import Any

import numpy as np

#: who can have chosen a value
CHOOSERS = ('person', 'default', 'agent')

#: how deep the lists and mappings of a value may go, and the most bits a
#: whole number may have. Both are this project's own: past what a parameter
#: needs, and short of what Python's JSON refuses to write or to read
DEEPEST, LONGEST = 50, 4096


def now() -> str:
    """The time, in UTC, as a record states it."""
    return datetime.now(UTC).isoformat(timespec='seconds')


def _written(value: str) -> str:
    said = str.__str__(value)
    try:
        said.encode('utf-8')
    except UnicodeEncodeError as error:
        raise ValueError(f'a file cannot hold the text {_shown(said, error.start)}: its character '
                         f'{error.start + 1}, {said[error.start]!a}, is half of a pair; type it '
                         'without that character') from None
    return said


def _shown(said: str, at: int) -> str:
    """The text about one of its characters, that one and any other not printed by its code."""
    first = max(0, at - 20)
    return ('...' * bool(first) + ascii(said[first:at + 21])
            + '...' * (len(said) > at + 21))


def text(value: Any) -> str:
    """`value` as text a file can hold as it is: ValueError for half of a
    surrogate pair, which UTF-8 has no form for, and for a zero character,
    which ends a text in HDF5."""
    said = _written(value if isinstance(value, str) else str(value))
    if '\0' in said:
        at = said.index('\0')
        raise ValueError(f'a file cannot hold the text {_shown(said, at)}: its character {at + 1} '
                         'is a zero character; type it without that character')
    return said


def plain(value: Any, _depth: int = 0) -> Any:
    """`value` as JSON holds it: numpy numbers and arrays as Python's,
    tuples as lists, a number of more precision than a double as the nearest
    double. TypeError for what JSON cannot hold, and ValueError for a number
    that is not finite, since no two readers agree on writing one, for a text
    UTF-8 has no form for, and for lists and mappings within one another
    past `DEEPEST`, as one that holds itself is."""
    if _depth > DEEPEST:
        raise ValueError(f'a derivation record holds lists and mappings {DEEPEST} deep at most')
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _written(value)
    if isinstance(value, np.bool_):
        return bool(value)
    # numpy counts a length of time as an integer; a record would lose its unit
    if isinstance(value, (int, np.integer)) and not isinstance(value, np.timedelta64):
        if int(value).bit_length() > LONGEST:
            raise ValueError('a derivation record holds whole numbers of '
                             f'{LONGEST} bits at most')
        return int(value)
    if isinstance(value, (float, np.floating)):
        with np.errstate(over='ignore'):
            number = float(value)
        if not math.isfinite(number):
            raise ValueError(f'a derivation record holds finite numbers, not {value}')
        return number
    if isinstance(value, np.ndarray) and value.dtype.kind in 'biufUO':
        # its rows rather than `tolist`, so every value comes back through here
        return (plain(value[()], _depth) if value.ndim == 0
                else [plain(each, _depth + 1) for each in value])
    if isinstance(value, Mapping):
        if not all(isinstance(key, str) for key in value):
            raise TypeError('a derivation record\'s mappings are keyed by text')
        return {_written(key): plain(each, _depth + 1) for key, each in value.items()}
    if isinstance(value, (list, tuple)):
        return [plain(each, _depth + 1) for each in value]
    what = f'{value.dtype} array' if isinstance(value, np.ndarray) else type(value).__name__
    raise TypeError(f'a derivation record cannot hold a {what}')


def canonical(value: Any) -> bytes:
    """`value` as canonical JSON: keys sorted, no spaces, UTF-8."""
    return json.dumps(plain(value), sort_keys=True, separators=(',', ':'),
                      ensure_ascii=False, allow_nan=False).encode('utf-8')


def digest(value: Any) -> str:
    """The SHA-256 of `value`'s canonical JSON, as hex."""
    return hashlib.sha256(canonical(value)).hexdigest()


def shared_digest(value: Any) -> str:
    """The SHA-256, as hex, of `value` in the canonical form of an article
    model's header (`io.article_model.canonical`): keys sorted, every number
    as the bits of its float64. It is for what another program works out for
    itself, a test series and a tailoring policy: no two languages need agree
    on how a number is spelled. What only Specify hashes keeps `digest`."""
    from ..io.article_model import canonical as shared

    return hashlib.sha256(shared(plain(value))).hexdigest()


def choice(by: str, name: str | None = None, approved_by: str | None = None,
           policy: str | None = None) -> dict[str, Any]:
    """Who chose a value, checked.

    Parameters
    ----------
    by : str
        One of `CHOOSERS`.
    name : str, optional
        The person's or the agent's name.
    approved_by : str, optional
        For an agent's choice, the person who approved it.
    policy : str, optional
        For an agent's choice, the signed policy it was made inside. It is
        the basis of the value and nobody's approval of it.

    Returns
    -------
    dict
        `by`, with `name`, `approved_by` and `policy` when there are any.
    """
    if by not in CHOOSERS:
        raise ValueError(f'a value is chosen by one of {", ".join(CHOOSERS)}, not {by!r}')
    if approved_by and by != 'agent':
        raise ValueError(f'only an agent\'s choice is approved, not a {by}\'s')
    if policy and by != 'agent':
        raise ValueError(f'only an agent chooses inside a policy, not a {by}')
    if name and by == 'default':
        raise ValueError('nobody chose a default, so it names nobody')
    return {'by': text(by), **({'name': text(name)} if name else {}),
            **({'approved_by': text(approved_by)} if approved_by else {}),
            **({'policy': text(policy)} if policy else {})}


def checked_choice(held: Any) -> dict[str, Any]:
    """Who chose a value, as `choice` gives it, from one of `CHOOSERS` or a
    mapping of what `choice` takes."""
    if isinstance(held, str):
        return choice(held)
    if not isinstance(held, Mapping) or not {'by'} <= set(held) <= {
            'by', 'name', 'approved_by', 'policy'}:
        raise ValueError('who chose a value is one of '
                         f'{", ".join(CHOOSERS)}, or a mapping of by, name, approved_by and policy')
    return choice(**held)
