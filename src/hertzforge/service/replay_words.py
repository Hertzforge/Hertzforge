"""What a replay found to differ, as a person reads it."""

from __future__ import annotations

import ast
import re
from collections.abc import Callable

#: what a place in a saved object is called; any other is its own name in words
PLACES = {'ordinate': 'its values', 'abscissa': 'its lines or times', 'comment': 'its comment',
          'response_dof': 'its channels', 'reference_dof': 'its reference channels'}

#: the most items of a list named as changed; the rest are counted
_NAMED = 3
_NUMBER = r'[-+]?(?:\d+\.?\d*(?:e[-+]?\d+)?|nan|inf)'
_LIST = r'\[[^\[\]]*\]'


def _place(found: re.Match[str]) -> str:
    last = found.group(1).rpartition('/')[2]
    return PLACES.get(last, last.replace('_', ' '))


def _numbers(found: re.Match[str]) -> str:
    """Two numbers at the fewest figures, four or more, that tell them apart."""
    was, now = float(found.group(1)), float(found.group(2))
    figures = next((n for n in range(4, 17) if f'{was:.{n}g}' != f'{now:.{n}g}'), 4)
    return f'was {was:.{figures}g} and is {now:.{figures}g}'


def _lists(found: re.Match[str]) -> str:
    """Two lists by the items that differ."""
    try:
        was, now = (ast.literal_eval(each) for each in found.groups())
    except (SyntaxError, ValueError):
        return 'changed'
    if len(was) != len(now):
        return f'were {len(was)} and are {len(now)}'
    apart = [f'{one}, now {two}' for one, two in zip(was, now, strict=True) if one != two]
    more = len(apart) - _NAMED
    return (f'{len(apart)} of {len(was)} changed: ' + '; '.join(apart[:_NAMED])
            + (f'; and {more} more' if more > 0 else ''))


def why(text: str, title: Callable[[str], str]) -> str:
    """`text`, a reason of `core.derivation.replay`, with each place by what it is, a list by
    what changed in it, a number at the figures that matter, and an operation by its `title`."""
    text = re.sub(r'project\.[a-z_]+', lambda found: title(found.group()), text)
    text = re.sub(rf'was ({_LIST}) and is ({_LIST})', _lists, text)
    text = re.sub(rf'was ({_NUMBER}) and is ({_NUMBER})(?![\w.])', _numbers, text)
    text = re.sub(r"was \{.*?\} and is \{.*?\}(?=;|$)", 'changed', text)
    # a place inside an object is written with a slash, as a file holds it
    return re.sub(r'(?<![\w./])([a-z_]+(?:/\w+)+)(?=[: ])', _place, text)
