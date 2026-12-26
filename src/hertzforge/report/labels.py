"""The words the screen has for what a step records by name: an operation's title, a setting's
label and unit, and an option's label, from the served table of operations. A name the table
does not have, of an operation taken out since or recorded by hand, has none here and is printed
as it was recorded."""

from __future__ import annotations

import re
from functools import cache
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ..service.descriptors import Operation, Param

#: what an event and a source hold, by the form that states it and the setting's name there
_STATED = {'class': ('project.add_environment_source', 'source_class'),
           **{name: ('project.add_environment_source', name)
              for name in ('weight', 'uncertainty_db', 'unit', 'origin')},
           **{name: ('project.add_environment_event', name)
              for name in ('kind', 'duration_s', 'occurrences', 'location')}}
#: what a label says of how to fill its field in, which is nothing beside a value
_HINT = re.compile(r' \((?:more than 0|-1: unchanged)\)$')
#: a name as code has it: an operation's id, or words joined by underscores
_NAMED = re.compile(r'(?<![\w.])(?:project\.\w+|[A-Za-z]\w*_\w+)(?![\w.]\w)')


@cache
def _operations() -> dict[str, Operation]:
    from ..service.server import OPERATIONS

    return {op.id: op for op in OPERATIONS}


@cache
def _marks() -> dict[str, Operation]:
    """{title: operation} of what marks a record in place, which a step names by its title."""
    from ..service.marked_sources import TITLES

    return {op.title: op for op in _operations().values() if op.title in TITLES}


@cache
def _options() -> dict[str, str]:
    """{value: label} of every option whose value is no word."""
    out: dict[str, str] = {}
    for op in _operations().values():
        for param in op.params:
            for each in param.options:
                if '_' in str(each.value):
                    out.setdefault(str(each.value), each.label)
    return out


def param_of(operation: str | None, name: str) -> Param | None:
    """An operation's param by its name, or None where there is none."""
    op = _operations().get(operation or '') or _marks().get(operation or '')
    return None if op is None else next((each for each in op.params if each.name == name), None)


def value_said(param: Param, value: Any) -> str:
    """A value of a setting as its form shows it: an option by its label, a number with its
    unit."""
    from ..service.ops_environment import value_words

    said = value_words(param, value)
    return f'"{said}"' if param.options_from and isinstance(value, str) else said


def title_of(operation: str | None) -> str | None:
    """An operation's title."""
    op = _operations().get(operation or '')
    return None if op is None else op.title


def setting(operation: str | None, name: str) -> str | None:
    """The label of an operation's setting."""
    held = param_of(operation, name)
    return None if held is None else _HINT.sub('', held.label)


def unit_of(operation: str | None, name: str) -> tuple[str, str | None]:
    """The unit a setting is recorded in, '' where it has none, and its dimension where the screen
    shows it in another."""
    held = param_of(operation, name)
    return ('', None) if held is None else (held.unit or '', held.quantity)


def option(operation: str | None, value: Any, name: str | None = None) -> str | None:
    """The label of the option of an operation that has this value: of the setting `name`, or of
    any of its settings."""
    op = _operations().get(operation or '')
    known = isinstance(value, str) and value or \
        name is not None and isinstance(value, int) and not isinstance(value, bool)
    return None if op is None or not known else next(
        (each.label for param in op.params if name in (None, param.name)
         for each in param.options if each.value == value), None)


#: what a number that states nothing means, where the setting's label does not say it
_STATES_NOTHING = {('project.screen_data', 'full_scale'): 'not stated',
                   ('project.screen_data', 'interval_s'): 'not stated',
                   ('project.screen_data', 'quiet_to_s'): 'no quiet stretch named'}


def nothing_stated(operation: str | None, name: str, value: Any) -> str | None:
    """What 0 says of such a setting, None for any other value or setting."""
    return _STATES_NOTHING.get((operation or '', name)) \
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value == 0 else None


def option_anywhere(value: Any) -> str | None:
    """The label of the option any operation has of this value, where the value is no word;
    a margin's as the form that adds one has it."""
    return option('project.add_margin', value) or _options().get(value) \
        if isinstance(value, str) else None


def stated(name: str) -> tuple[str, str]:
    """The operation and the setting that state what an event or a source holds under `name`."""
    return _STATED.get(name, ('', name))


#: what a step of an earlier version called a power spectral density, which has one name in a report
_NOW = {'ASD': 'PSD', 'ASDs': 'PSDs', 'an autospectral density': 'a power spectral density',
        'autospectral density': 'power spectral density'}
_OLDER = re.compile(r'\b(?:ASDs?|(?:an )?autospectral density)\b')


def in_words(text: str, operation: str | None = None) -> str:
    """A text a step wrote with each operation and option in it by its title or its label. A name
    neither has stays, since a person may have given it."""
    def said(found: re.Match[str]) -> str:
        name = found.group(0)
        return title_of(name) or option(operation, name) or _options().get(name) or name

    return _NAMED.sub(said, _OLDER.sub(lambda found: _NOW[found[0]], text))
