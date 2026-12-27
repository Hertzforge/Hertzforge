"""The values of a step without the sources that left its event, and with those added to it since:
what named one that left, and what was typed of it, is gone from the params with it, and one that
is new is named after the others and read as they are."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from hertzforge.core.derivation import STATED_BY_EVENT, STATED_BY_NAME, line_names

#: what a form is given for each source of a list, in its order: (param, what parts one from the next)
_IN_ORDER = ('weights', 'adders', 'averages')


#: what one read with the others has where a number was typed for each: what the event says of it
_OF_SOURCE = {'weights': ('weight', 1.0), 'adders': ('uncertainty_db', 0.0)}


def _lines(value: Any) -> list[str]:
    return [line.strip() for line in str(value or '').split('\n') if line.strip()]


def without(params: Mapping[str, Any], gone: Collection[str]) -> dict[str, Any]:
    """The params of a step without these objects. The first of the others takes the place of a
    first source that is gone, with the records typed for it."""
    out = dict(params)
    if not gone:
        return out
    if 'source' in params and 'more' in params:
        _of_first_and_more(params, gone, out)
    elif 'sources' in params:
        _in_order(params, _lines(params['sources']), gone, out)
    for key, value in out.items():
        if key in STATED_BY_NAME and isinstance(value, str) and ':' in value:
            parted = '\n' if '\n' in value else ';'
            out[key] = parted.join(each for each in value.split(parted)
                                   if each.rpartition(':')[0].strip() not in gone).strip()
        elif key in STATED_BY_EVENT and isinstance(value, str):
            out[key] = '\n'.join(line for line in value.split('\n')
                                 if not any(line_names(line, name, gone) for name in gone))
        elif isinstance(value, str) and any(line in gone for line in _lines(value)):
            out[key] = '\n'.join(each for each in _lines(value) if each not in gone)
        elif isinstance(value, list):
            out[key] = [each for each in value
                        if (each[0] if isinstance(each, (list, tuple)) and each else each)
                        not in gone]
    return out


def _of_first_and_more(params: Mapping[str, Any], gone: Collection[str], out: dict[str, Any]
                       ) -> None:
    more = _lines(params['more'])
    names = [*_lines(params['source']), *more]
    kept = [k for k, name in enumerate(names) if name not in gone]
    out['source'], out['more'] = '', ''
    if not kept:
        return
    out['source'], out['more'] = names[kept[0]], '\n'.join(names[k] for k in kept[1:])
    if str(params.get('more_records') or '').strip():
        first = str(params.get('records') or '')
        typed = str(params['more_records']).split('\n')
        typed += [''] * (len(more) - len(typed))
        # a line left blank reads the records of the first, whichever is first now
        each = [first, *(line if line.strip() else first for line in typed)]
        out['records'] = each[kept[0]]
        out['more_records'] = '\n'.join(each[k] for k in kept[1:])
    _in_order(params, names, gone, out)


def _in_order(params: Mapping[str, Any], names: list[str], gone: Collection[str],
              out: dict[str, Any]) -> None:
    """Numbers typed one for each source, apart by commas or spaces, without those gone."""
    for key in _IN_ORDER:
        value = params.get(key)
        if not isinstance(value, str) or ':' in value:
            continue
        numbers = value.replace(',', ' ').replace(';', ' ').split()
        if len(numbers) == len(names) > 1:
            out[key] = ', '.join(each for each, name in zip(numbers, names, strict=True)
                                 if name not in gone)


def with_these(params: Mapping[str, Any], added: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """The params of a step with these objects beside those it names: each by what the event says of
    the source it is of, whose weight and adder are used where one was typed for every other."""
    out, more = dict(params), _lines(params['more'])
    names = [*_lines(params['source']), *more]
    new = {name: said for name, said in added.items() if name not in names}
    if not new:
        return out
    listed = [*names, *new]
    out['source'], out['more'] = listed[0], '\n'.join(listed[1:])
    if str(params.get('more_records') or '').strip():
        # a line left blank reads the records of the first
        typed = str(params['more_records']).split('\n')
        out['more_records'] = '\n'.join([*typed, *([''] * (len(listed) - 1 - len(typed)))])
    for key, (says, plain) in _OF_SOURCE.items():
        value = params.get(key)
        if isinstance(value, str) and ':' not in value:
            numbers = value.replace(',', ' ').replace(';', ' ').split()
            if len(numbers) == len(names) > 1:
                out[key] = ', '.join([*numbers, *(f'{said.get(says, plain):g}'
                                                  for said in new.values())])
    return out
