"""One record counts once in a limit.

A limit over records takes its factor and its scatter from how many there are. A record's spectra
and its cross spectra, or a history and its screened copy, are one measurement under two names, so
an operation that counts records refuses two inputs that come from one, unless whoever runs it says
that they are repeats. What an object comes from is read from the record's steps and the project's
own lineage, never from its name.

A copy is the same record wherever it is and whatever it is called, by what it holds: it is left out
of the count, and a finding says so. So is a history beside its copy with shocks marked on it, of
which the marked one is read. One row of a record held in two objects that are not copies, or twice in
one, is refused as two parts of one record are."""

from __future__ import annotations

import copy
import dataclasses
import functools
from collections.abc import Iterator, Mapping, Sequence
from contextlib import nullcontext
from typing import Any

import numpy as np

from hertzforge.core.derivation import DerivationRecord, being_replayed, made_from
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_findings import SpecifyFinding

from .by_rules import _BY_RULES, by_rules, found_before
from .descriptors import Operation, Param, Resolved
from .protocol import ProtocolError, refused
from .unused_params import with_notes

#: the operations that count the records of several sources in one result
COUNTS = frozenset(f'project.{name}' for name in (
    'combine_sources', 'derive_specification', 'limit_shocks', 'find_tones', 'lift_tones',
    'limit_sines', 'derive_reference_matrix', 'derive_limit_rebuild', 'derive_table_reference',
    'field_limit', 'response_limits'))
#: of those, the ones that read a matrix of every pair of channels where a source has one
MATRICES = frozenset(f'project.{name}' for name in (
    'derive_reference_matrix', 'derive_limit_rebuild', 'derive_table_reference', 'response_limits',
    # taken to the component or the control points: the matrix, where a record was reduced to one
    'expand_field', 'map_to_component'))
#: the params with one value for each source, in their order
IN_ORDER = {'weights': ',', 'adders': ',', 'averages': ',', 'events': ';'}
#: how many samples of a row tell it from another before the whole of it is compared
_SAMPLES = 32
REPEATS = Param('count_repeats', 'Count parts of one record as repeats', 'boolean', default=False)


def _parents(project: Any, name: str) -> list[str]:
    """What an object was made of: by the step that made it last, or by what the project keeps of
    the operation that did."""
    def measured(each: str) -> bool:
        # what maps or shapes a record, such as a set of mode shapes, is no record
        return each not in project or hasattr(project[each], 'ordinate')

    source = (project.provenance.get(name) or {}).get('source')
    source = source if source and measured(source) else None
    for record in project.values():
        if not isinstance(record, DerivationRecord):
            continue
        called = record.aliases
        for step in reversed(record.steps):
            for k, made in enumerate(step['produced']):
                if called.get(made['name'], made['name']) != name:
                    continue
                roles = {each['name'] for each in step['reads'] if each.get('role')}
                of = [called.get(each, each) for each in made_from(step, k)
                      if each not in roles and measured(called.get(each, each))]
                return [source] if source in of else of
    return [source] if source else []


def records_behind(project: Any, name: str) -> list[str]:
    """The records an object comes from, itself where nothing made it."""
    out, seen, waiting = [], {name}, [name]
    while waiting:
        now = waiting.pop(0)
        before = [each for each in _parents(project, now) if each != now]
        if not before:
            out.append(now)
        fresh = [each for each in before if each not in seen]
        seen.update(fresh)
        waiting += fresh
    return out


def channels(project: Any, name: str, records: Sequence[int] | None = None) -> set[str]:
    """The channels of an object's records, either way along each; of a cross term, both."""
    data = project[name]
    held = [str(each) for each in getattr(data, 'response_dof', None) or ()]
    other = [str(each) for each in getattr(data, 'reference_dof', None) or held]
    at = range(len(held)) if records is None else records
    return {dof.rstrip('+-') for k in at for dof in (held[k], other[k] or held[k])}


def shared(project: Any, names: Sequence[str], read: Mapping[str, Sequence[int]] | None = None
           ) -> list[tuple[str, list[str]]]:
    """(a record, the names that come from it) for each record two or more of the names come from
    in one channel or more; `read` gives the records of a name that are read, where not all."""
    of: dict[str, list[str]] = {}
    for name in names:
        for root in records_behind(project, name):
            known = next((each for each in of if each == root or _is_copy(project, each, root)), root)
            if name not in of.setdefault(known, []):
                of[known].append(name)
    out = []
    for root, held in of.items():
        dofs = [channels(project, name, (read or {}).get(name)) for name in held]
        twice = [name for k, name in enumerate(held) if any(
            j != k and (dofs[j] & dofs[k] or not dofs[j] or not dofs[k])
            for j in range(len(held)))]
        if len(twice) > 1 and twice not in [each for _root, each in out]:
            out.append((root, twice))
    return out


def _read(project: Any, op_id: str, params: Mapping[str, Any]) -> tuple[list[str], dict[str, list[int]]]:
    """(the sources an operation is given, the records of each it reads where it is told)."""
    from .ops_project import chosen_records

    names = [params['source'], *filter(None, map(str.strip, params.get('more', '').split('\n')))]
    names = [name for name in dict.fromkeys(names) if name in project]
    first = params.get('records') or ''
    # records said for the first source are read from every other but where tones are read
    rest = '' if op_id in ('project.find_tones', 'project.lift_tones') else first
    lines = (params.get('more_records') or '').split('\n')
    typed = dict(zip(names, [first, *(line if line.strip() else rest for line in
                                      [*lines, *[''] * len(names)])], strict=False))
    read = {}
    for name, text in typed.items():
        if str(text).strip():
            try:
                read[name] = chosen_records(text, project[name].num_records)
            except ProtocolError:                       # the operation refuses it, in its own words
                continue
    region = project.get(params.get('region') or '')
    if region is not None:
        read |= {name: region.records_of(project[name])[0] for name in names
                 if name not in read and hasattr(project[name], 'response_dof')}
    return names, read


# ---- the same content -----------------------------------------------------------------------


def _plain_hash(obj: Any) -> str:
    """The hash of what an object holds, without the shocks marked on it."""
    if not getattr(obj, 'shocks', ()):
        return content_hash(obj)
    bare = copy.copy(obj)
    bare.shocks = ()
    return content_hash(bare)


def _is_copy(project: Any, one: str, other: str) -> bool:
    """Whether two objects are one record under two names: all they hold is the same, what is
    marked on a history apart."""
    a, b = project.get(one), project.get(other)
    if a is None or type(a) is not type(b) or not hasattr(a, 'ordinate') \
            or np.shape(a.ordinate) != np.shape(b.ordinate):
        return False
    glance = (..., slice(None, None, max(1, np.shape(a.ordinate)[-1] // _SAMPLES)))
    return (np.array_equal(np.asarray(a.ordinate)[glance], np.asarray(b.ordinate)[glance],
                           equal_nan=True) and _plain_hash(a) == _plain_hash(b))


def _rows(data: Any, records: Sequence[int]
          ) -> Iterator[tuple[int, tuple[Any, ...], np.ndarray]]:
    """(record, what tells it at a glance, its values) of each; a constant one is no measurement
    and is left out."""
    held = np.asarray(data.ordinate)
    if held.ndim != 2:
        return
    responses = list(getattr(data, 'response_dof', None) or ())
    references = list(getattr(data, 'reference_dof', None) or ()) or responses
    at = np.linspace(0, held.shape[1] - 1, min(_SAMPLES, held.shape[1])).astype(int)
    for k in records:
        if k < len(held) and (held[k] != held[k, :1]).any():
            yield k, (type(data), held.shape[1], *(str(dofs[k]) if k < len(dofs) else ''
                                                for dofs in (responses, references)),
                   held[k, at].tobytes()), held[k]


def _all(project: Any, name: str) -> list[int]:
    return list(range(getattr(project[name], 'num_records', 0)))


def held_twice(project: Any, names: Sequence[str], read: Mapping[str, Sequence[int]]
               ) -> list[tuple[str, int, str, int]]:
    """(object, record, object, record) of each record the names hold that is, by its values and its
    channel, one held before it: in another object that is no copy of its own, or in the same."""
    seen: dict[tuple[Any, ...], list[tuple[str, int, np.ndarray]]] = {}
    out = []
    for name in names:
        records = read.get(name, _all(project, name))
        for k, key, values in _rows(project[name], records) if hasattr(
                project[name], 'ordinate') else ():
            before = next((each for each in seen.get(key, ())
                           if np.array_equal(each[2], values)), None)
            if before is None:
                seen.setdefault(key, []).append((name, k, values))
            else:
                out.append((before[0], before[1], name, k))
    return out


def copies(project: Any, names: Sequence[str], read: Mapping[str, Sequence[int]]
           ) -> dict[str, str]:
    """{a copy: the one read in its place} of the names whose every record read is read of another
    of them. The first is read, or the first with shocks marked on it."""
    out: dict[str, str] = {}
    left = [name for name in names if hasattr(project[name], 'ordinate')]
    while left:
        first, *rest = left
        same = [first, *(each for each in rest if _is_copy(project, first, each))]
        left = [each for each in left if each not in same]
        kept = next((each for each in same if getattr(project[each], 'shocks', ())), first)
        of = set(read.get(kept, _all(project, kept)))
        out |= {each: kept for each in same if each != kept
                and set(read.get(each, _all(project, each))) <= of}
    return out


def _without(params: Any, copied: Mapping[str, str]) -> Any:
    """The params of a request without these sources, and without what was said of each."""
    names = [params['source'], *params['more'].split('\n')]
    names = [name.strip() for k, name in enumerate(names) if not k or name.strip()]
    keep = [k for k, name in enumerate(names) if name not in copied]
    held = {**params, 'source': names[keep[0]], 'more': '\n'.join(names[k] for k in keep[1:])}
    if str(params.get('more_records') or '').strip():
        lines = [params['records'], *params['more_records'].split('\n')]
        lines += [''] * (len(names) - len(lines))
        held['records'] = lines[keep[0]] or params['records']
        held['more_records'] = '\n'.join(lines[k] for k in keep[1:])
    for key, comma in IN_ORDER.items():
        said = str(params.get(key) or '').strip()
        if not said:
            continue
        if ':' in said and key != 'events':              # by name, an entry each
            entries = [each for line in said.split('\n') for each in line.split(';')]
            held[key] = '; '.join(each.strip() for each in entries if each.strip()
                                  and each.rpartition(':')[0].strip() not in copied)
        elif len(each := said.split(comma)) == len(names):
            held[key] = f'{comma} '.join(each[k].strip() for k in keep)
    return params.with_values(held) if isinstance(params, Resolved) else held


def _left_out(project: Any, copied: Mapping[str, str]) -> tuple[tuple[str, SpecifyFinding], ...]:
    out = []
    for name, kept in copied.items():
        of = [each for each in records_behind(project, kept) if each != kept]
        out.append((kept, SpecifyFinding.of(
            'copy_left_out', record_name=name, facts={'copy_of': kept, 'record': of[0] if of else ''},
            effect=f'{name} holds the same as {kept}'
                   + (f', both from the record {of[0]}' if of else '')
                   + ', so it is not counted again')))
    return tuple(out)


def _same_rows(project: Any, twice: Sequence[tuple[str, int, str, int]]) -> str:
    one, k, other, j = twice[0]
    dof = next(iter(sorted(channels(project, one, [k]))), '')
    return (f'records {k + 1} and {j + 1} of {one} are the same' if one == other else
            f'record {j + 1} of {other} is record {k + 1} of {one}') + (f', at {dof}' if dof else '')


def _said(held: Sequence[tuple[str, list[str]]]) -> str:
    return '; '.join(f'{", ".join(names[:-1])} and {names[-1]} come from the one record {root}'
                     if root not in names else
                     f'{", ".join(each for each in names if each != root)} '
                     f'{"was" if len(names) == 2 else "were"} made from {root}'
                     for root, names in held)


def counted_once(operation: Operation) -> Operation:
    """The operation, which refuses to count one record twice where it counts records."""
    if operation.id not in COUNTS:
        return operation
    run = operation.run

    @functools.wraps(run)
    def held_run(project: Any, params: Any, *args: Any, **kwargs: Any) -> Any:
        if being_replayed() is not None:                # as it was recorded
            return run(project, params, *args, **kwargs)
        names, read = _read(project, operation.id, params)
        copied = copies(project, names, read)
        if copied:
            params = _without(params, copied)
            names = [each for each in names if each not in copied]
        found = _left_out(project, copied)
        try:
            with found_before(found) if found else nullcontext():
                views = counted(project, params, names, read, *args, **kwargs)
        except ProtocolError as error:
            if not found:
                raise
            # what is refused of the rest may be for want of the one left out
            raise ProtocolError(error.code, '; '.join(each.effect for _kept, each in found)
                                + f'. {error.message}', error.reason, error.detail) from None
        return with_notes(views, [each.describe() for _kept, each in found])

    def counted(project: Any, params: Any, names: list[str], read: dict[str, list[int]],
                *args: Any, **kwargs: Any) -> Any:
        twice = shared(project, names, read) if len(names) > 1 else []
        rows = [] if twice else held_twice(project, names, read)
        words = _said(twice) if twice else _same_rows(project, rows) if rows else ''
        repeats = params[REPEATS.name]
        if words and not repeats:
            raise refused(
                f'{words}, which would be counted {len(twice[0][1]) if twice else 2} times. Leave '
                f'all but one of them out, or switch on "{REPEATS.label}" if they are measurements '
                'repeated within it')
        if not repeats:
            return run(project, params, *args, **kwargs)
        said = (f'Counted as repeats, as asked: {words}.' if words else
                f'"{REPEATS.label}" was not used: no two of the sources come from one record.')
        why, chosen = _BY_RULES.get()
        with by_rules(' '.join(filter(None, (why, said))), chosen):
            return with_notes(run(project, params, *args, **kwargs), [said])

    params = list(operation.params)
    at = next((k for k, each in enumerate(params) if each.name == 'derivation'), len(params))
    return dataclasses.replace(operation, params=(*params[:at], REPEATS, *params[at:]),
                               run=held_run)
