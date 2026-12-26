"""What a Specify operation calls a product that is named after what it was made from."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any


def after(source: str, what: str) -> str:
    """`source` followed by `what` was made of it, said once: 'Flight 1 Screened' screened by
    somebody's choice is a second 'Flight 1 Screened', which the project numbers, and never
    'Flight 1 Screened Screened'. What is in brackets after `what` is said once too, and
    so is a word one ends in and the other begins with: the 'Sine Limit' of 'Sine'."""
    plain = re.sub(r'(?: \([^()]*\))+$', '', what)
    first, _, rest = what.partition(' ')
    if rest and (source == first or source.endswith(f' {first}')):
        return f'{source} {rest}'
    return re.sub(rf' {re.escape(plain)}(?: \([^()]*\))*$', '', source) + f' {what}'


def of_several(project: Any, sources: Sequence[str], what: str, derivation: str = '') -> str:
    """What was made of several objects, named for the event it is of, or for the words all of
    their names begin with; never for the first of them. One source names it as `after` does."""
    if len(set(sources)) == 1:
        return after(sources[0], what)
    if derivation:
        return after(project[derivation].event, what)
    common = []
    for words in zip(*(each.split() for each in sources), strict=False):
        if len(set(words)) > 1:
            break
        common.append(words[0])
    return after(' '.join(common), what) if common else f'{len(sources)} Sources {what}'
