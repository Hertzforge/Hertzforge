"""What a component's environment takes from the system's it rests on: the matrix or the time history
each field record came to there, told by what it was made from and never by a name, and what of all that is behind a
mapped source is not as it was when it was mapped.

An environment for a single axis of the interface rests on the component's in the same way, one
environment for each axis, and its sources are taken from the component's by a step of their own."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, NamedTuple

from .derivation import DerivationRecord, made_from, stale_in
from .environment import (
    Environment,
    content_hash,
    event_hash,
    holds_data,
    how_mapped,
    rests_on_expansion,
)
from .event_lineage import _makers, _records
from .table_coordinates import MOTIONS

#: the operation that takes a matrix to the component
MAPPING = 'project.map_to_component'
#: the operation that takes one axis of what was mapped
TAKING = 'project.take_axis'
MAPPINGS = (MAPPING, TAKING)


def is_matrix(obj: Any) -> bool:
    """Whether an object is a spectral density matrix: densities with cross terms."""
    return type(obj).__name__ in ('Psd', 'Specification') and obj.reference_dof is not None \
        and any(a != b for a, b in zip(obj.response_dof, obj.reference_dof, strict=True))


def is_history(obj: Any) -> bool:
    """Whether an object is a record against time, and no reference made from one."""
    return type(obj).__name__ == 'TimeHistory'


def is_waveform(obj: Any) -> bool:
    """Whether an object has a motion with a phase: a record against time, or tones."""
    return is_history(obj) or type(obj).__name__ == 'SineSweepSpecification'


#: the kinds of event a waveform is needed for: a shock response, a sine or a replication is read
#: from the record against time and not from its spectral density
OF_WAVEFORMS = ('sine', 'shock', 'replication')


def _made_of(objects: Mapping[str, Any], environment: str, name: str) -> set[str]:
    """The objects that `name` came from and no step made, by the names they have now."""
    out: set[str] = set()
    seen: set[str] = set()
    provenance = getattr(objects, 'provenance', {})

    def follow(each: str, record: DerivationRecord, k: int, j: int) -> None:
        step = record.steps[k]
        roles = {read['name'] for read in step['reads'] if read.get('role')}
        for read in made_from(step, j):
            now = record.aliases.get(read, read)
            if now != each:
                if read not in roles and (now not in objects or holds_data(objects[now])):
                    behind(now)
                continue
            # changed in place: what it was is an earlier step's, or the source itself
            before = next(((i, at) for i in reversed(range(k))
                           for at, made in enumerate(record.steps[i]['produced'])
                           if made['name'] == read), None)
            if before is None:
                out.add(each)
            else:
                follow(each, record, *before)

    def behind(each: str) -> None:
        if each in seen:
            return
        seen.add(each)
        made = _makers(objects, environment, each)
        came = (provenance.get(each) or {}).get('source')
        if made:
            follow(each, *made[-1][1:])
        elif came in objects and holds_data(objects[came]):
            behind(came)
        else:
            out.add(each)

    behind(name)
    return out


def matrices_of(objects: Mapping[str, Any], environment: str, event: str, source: str,
                histories: bool = False) -> list[str]:
    """The matrices a source of an event came to, in the order made, or its time `histories`.

    Parameters
    ----------
    objects : mapping
        The project.
    environment, event, source : str
        The source, by the environment and the event that list it.
    histories : bool, default False
        The records against time in place of the matrices: the source, and what Screen Data or a
        conditioning step of the event made of it.

    Returns
    -------
    list of str
        The source itself where it is a matrix, then every matrix made from it alone at Screen or
        Reduce of a derivation of the event, or outside one, that is as it was made. What was
        mapped or expanded to other points is not among them, nor what a later stage made.
    """
    made: dict[str, tuple[int, int]] = {}
    for at, (_called, record) in enumerate(_records(objects, environment)):
        if record.event != event:
            continue
        for k, step in enumerate(record.steps):
            if step['stage'] in ('screen', 'reduce'):
                made.update({record.aliases.get(each['name'], each['name']): (at, k)
                             for each in step['produced']})
    out = []
    for name, obj in objects.items():
        if not (is_history if histories else is_matrix)(obj) or rests_on_expansion(obj):
            continue
        steps = _makers(objects, environment, name)
        # a history cut or filtered by hand outside a step is another record until it is named one
        if histories and not steps and name != source:
            continue
        if name != source and (name not in made if steps else name not in getattr(
                objects, 'provenance', {})):
            continue
        # what the steps read has names a source is listed by, and a source no step made is itself
        if name == source or _made_of(objects, environment, name) == {source}:
            out.append(name)
    return sorted(out, key=lambda name: (-1, -1) if name == source else made.get(name, (-1, 0)))


def changed_matrices(objects: Mapping[str, Any], environment: str, event: str, source: str
                     ) -> list[tuple[str, str, int]]:
    """(name, derivation, step from 0) of each matrix that Screen or Reduce of the event made from a
    source alone and that is not as the step left it, which `matrices_of` leaves out."""
    out = []
    for called, record in _records(objects, environment):
        if record.event != event:
            continue
        came: dict[str, set[str]] = {}
        made: dict[str, tuple[int, str]] = {}
        for k, step in enumerate(record.steps):
            for j, each in enumerate(step['produced']):
                now = record.aliases.get(each['name'], each['name'])
                read = [record.aliases.get(name, name) for name in made_from(step, j)]
                came[now] = {first for name in read for first in came.get(name, {name})}
                if step['stage'] in ('screen', 'reduce'):
                    made[now] = (k, each['sha256'])
        out += [(name, called, k) for name, (k, was) in made.items()
                if came[name] == {source} and is_matrix(objects.get(name))
                and content_hash(objects[name]) != was]
    return out


def with_gauges(objects: Mapping[str, Any], names: Iterable[str], gauges: Iterable[str]
                ) -> tuple[str, list[str]]:
    """(the last of these matrices that has every one of these gauges, []), or the last of all and
    the gauges it does not have; ('', []) where there is no matrix."""
    wanted, names = list(gauges), list(names)
    if not names:
        return '', []
    lacking = {}
    for name in names:
        dim = 'acceleration' if is_history(objects[name]) else 'acceleration**2/frequency'
        held = {dof for k, dof in enumerate(objects[name].response_dof)
                if objects[name].known_dim(k) == dim}
        lacking[name] = [each for each in wanted if each not in held]
    last = next((name for name in reversed(names) if not lacking[name]), names[-1])
    return last, lacking[last]


def came_to(objects: Mapping[str, Any], environment: str, event: Mapping[str, Any], record: str,
            gauges: Iterable[str]) -> list[tuple[str, list[str]]]:
    """What is mapped of a record of an event, each with the gauges it does not have (`with_gauges`):
    its time history for a shock, a sine or a replication, and its matrix where it has no history;
    both for random with tones, whose floor is a density and whose tones are read against time; and
    its matrix for random. Empty where there is none of them."""
    gauges = list(gauges)
    of = {each: with_gauges(objects, matrices_of(objects, environment, event['name'], record, each),
                            gauges) for each in (False, True)}
    if event['kind'] in OF_WAVEFORMS:
        kept = [of[True] if of[True][0] else of[False]]
    else:
        kept = [of[False], *([of[True]] if event['kind'] == 'random_and_tones' else [])]
    return [each for each in kept if each[0]]


class MappedBy(NamedTuple):
    """The step that made a mapped source as it is: the derivation's name, the derivation and the
    step, from 0."""

    derivation: str
    record: DerivationRecord
    step: int

    def read(self, param: str) -> tuple[str, str]:
        """(name now, content then) of what the step read as `param`: `source` or `map`; ('', '')
        where it read none."""
        entry = next((each for each in self.record.steps[self.step]['reads']
                      if each.get('param') == param), {'name': '', 'sha256': ''})
        return self.record.aliases.get(entry['name'], entry['name']), entry['sha256']


def mapped_by(objects: Mapping[str, Any], environment: str, name: str) -> MappedBy | None:
    """The mapping step that made a source of a component's environment as it is now, one not issued
    before one that is; None for a source no such step left as it is."""
    held = [MappedBy(called, record, k) for called, record, k, _j
            in _makers(objects, environment, name) if record.steps[k]['operation'] in MAPPINGS]
    return next((each for each in reversed(held) if not each.record.frozen),
                held[-1] if held else None)


#: what a mapped source takes of what the system's event says of its record
TAKEN = ('weight', 'uncertainty_db', 'unit')


def mapped_sources(objects: Mapping[str, Any], environment: str, event: Mapping[str, Any]
                   ) -> dict[tuple[str, bool], dict[str, Any]]:
    """{(the system's record, whether it is against time): the source of a component's event it was
    mapped to}: a record of random with tones is mapped as a matrix and as a history. One a person took
    out and named again, which is how its weight is changed, is known by the step that made it.
    Of one axis they are the component's sources, and one mapped again under another name is known
    by the system's record it is of."""
    def against_time(source: Mapping[str, Any]) -> bool:
        return is_history(objects.get(source['object']))

    out = {(source['mapped']['record'], against_time(source)): source for source in event['sources']
           if 'mapped' in source}
    rests = objects[environment].rests_on or {}
    system = objects.get(rests.get('environment'))
    original = (event.get('original') or {}).get('event')
    theirs = next((each for each in getattr(system, 'events', ()) if each['name'] == original),
                  None)
    for source in event['sources']:
        by = None if 'mapped' in source or theirs is None else \
            mapped_by(objects, environment, source['object'])
        if by is None:
            continue
        matrix, one, sort = by.read('source')[0], by.read('map')[0], against_time(source)
        for each in theirs['sources']:
            record = each['object']
            # an axis is taken from the component's source itself
            if (record, sort) not in out and record in objects and (
                    record == matrix if 'axis' in rests else (one in objects and matrix in matrices_of(
                        objects, rests['environment'], original, record, sort))):
                out[record, sort] = {**source, 'mapped': {
                    'record': record, 'sha256': content_hash(objects[record]), 'matrix': matrix,
                    'map': one, 'reached': how_mapped(objects[source['object']]),
                    'taken': {key: each.get(key, '') for key in TAKEN},
                    **({'of': of} if 'axis' in rests and (of := _system_record(each)) else {})}}
    if 'axis' in rests and theirs is not None:
        listed = {(_system_record(each), against_time(each)): each['object']
                  for each in theirs['sources'] if (each['object'], against_time(each)) not in out}
        here = {each['object'] for each in theirs['sources']}
        out = {(record if record in here else listed.get(
            (source['mapped'].get('of', ''), sort), record), sort): source
            for (record, sort), source in out.items()}
    return out


def _system_record(source: Mapping[str, Any]) -> str:
    """The system's record a source of a component's event was mapped from; '' where none was."""
    return str((source.get('mapped') or {}).get('record', ''))


def left_out(objects: Mapping[str, Any], environment: str, event: str) -> set[str]:
    """The matrices an event of a component's environment was mapped from whose mapped product it
    does not list: somebody took that source out."""
    life = objects.get(environment)
    if not isinstance(life, Environment):
        return set()
    listed = {source['object'] for source in life.event(event)['sources']}
    return {record.aliases.get(read['name'], read['name'])
            for _called, record in _records(objects, environment) if record.event == event
            for step in record.steps if step['operation'] in MAPPINGS
            and not any(record.aliases.get(made['name'], made['name']) in listed
                        for made in step['produced'])
            for read in step['reads'] if read.get('param') == 'source'}


def since_mapped(objects: Mapping[str, Any], environment: Environment, event: Mapping[str, Any]
                 ) -> list[tuple[str, str]]:
    """(what is said, the content it is said of) of each thing behind an event of a component's
    environment that is not as it was when its records were mapped: the system's event, its
    records and their matrices, the map and what that was made from."""
    rests = environment.rests_on
    called = next((name for name, each in objects.items() if each is environment), '')
    if rests is None or 'original' not in event:
        return []
    system, original = objects.get(rests['environment']), event['original']
    if not isinstance(system, Environment):
        return [(f'{rests["environment"]} is not in the project', '')]
    out: list[tuple[str, str]] = []
    theirs = next((each for each in system.events if each['name'] == original['event']), None)
    if theirs is None:
        return [(f'{rests["environment"]} has no event {original["event"]} now', '')]
    if event_hash(theirs) != original['sha256']:
        out.append((f'the event {original["event"]} of {rests["environment"]} changed',
                    event_hash(theirs)))
    listed = {source['object']: source for source in theirs['sources']}
    if 'axis' in rests:
        return out + _since_taken(objects, called, rests, theirs, event)
    known = mapped_sources(objects, called, event)
    mapped = [*known.values()]
    maps = {source['mapped']['map'] for source in mapped} | {rests['map']['name']}
    for name in sorted(maps):
        if name not in objects:
            out.append((f'{name} is not in the project', ''))
            continue
        for each in objects[name].changed_since(objects):
            out.append((f'{each}, which {name} was made from or checked with, '
                        + ('changed' if each in objects else 'is not in the project'),
                        content_hash(objects[each]) if each in objects else ''))
        out += [((f'{each}, which {name} was made from or checked with, is out of date itself ({why}): '
                  'it is computed again first'), content_hash(objects[each]))
                for each, why in objects[name].out_of_date(objects).items()]
    stale_maps: set[str] = set()
    for source in mapped:
        said = source['mapped']
        record = said['record']
        out += _since_listed(objects, listed, original['event'], said)
        by = mapped_by(objects, called, source['object'])
        if by is None:
            continue                            # changed since by somebody, which is told of it
        (matrix, was), (one, held) = by.read('source'), by.read('map')
        if one in objects and content_hash(objects[one]) != held:
            stale_maps.add(one)
        sort = is_history(objects.get(source['object']))
        now = next((name for name, _missing in _now(objects, rests, theirs, record, one)
                    if is_history(objects[name]) == sort), '')
        if matrix not in objects:
            out.append((f'{matrix} is not in the project', ''))
        elif content_hash(objects[matrix]) != was:
            out.append((f'{matrix} changed', content_hash(objects[matrix])))
        elif now and now != matrix:
            out.append((f'{record} came to {now} since', content_hash(objects[now])))
        elif stale_in(objects, matrix):
            out.append((f'{matrix} is out of date itself', was))
    out += [(f'{each} changed', content_hash(objects[each])) for each in sorted(stale_maps)]
    passed = left_out(objects, called, event['name'])
    for record, source in listed.items():
        if source['class'] == 'field' and record in objects:
            out += [(f'{record} can be mapped and is not', content_hash(objects[now]))
                    for now, missing in _now(objects, rests, theirs, record, rests['map']['name'])
                    if (record, is_history(objects[now])) not in known and not missing
                    and now not in passed]
    return list(dict.fromkeys(out))


def _since_listed(objects: Mapping[str, Any], listed: Mapping[str, Any], event: str,
                  said: Mapping[str, Any]) -> list[tuple[str, str]]:
    """What changed of the record a source is of, and of what the event it is in says of it."""
    record, out = said['record'], []
    if record not in objects:
        out.append((f'{record} is not in the project', ''))
    elif content_hash(objects[record]) != said['sha256']:
        out.append((f'{record} changed', content_hash(objects[record])))
    if record not in listed:
        out.append((f'{record} is no source of {event} now', ''))
    elif {key: listed[record].get(key) or type(value)() for key, value in said['taken'].items()
          } != said['taken']:
        out.append((f'what {event} says of {record} changed',
                    str([listed[record].get(key) for key in said['taken']])))
    return out


def _since_taken(objects: Mapping[str, Any], called: str, rests: Mapping[str, Any],
                 theirs: Mapping[str, Any], event: Mapping[str, Any]) -> list[tuple[str, str]]:
    """`since_mapped` of an event of one axis: the component's event and its sources, the component
    and where its points are. What the component's environment is itself behind is told of the
    derivation there, which this one reads."""
    out: list[tuple[str, str]] = []
    listed = {source['object']: source for source in theirs['sources']}
    known = mapped_sources(objects, called, event)
    for (now, _sort), source in known.items():
        said = source['mapped']
        if now != said['record']:
            out.append((f'{said["record"]} was mapped again, as {now}', content_hash(objects[now])
                        if now in objects else ''))
            continue
        out += _since_listed(objects, listed, theirs['name'], said)
        by = mapped_by(objects, called, source['object'])
        for read in () if by is None else by.record.steps[by.step]['reads']:
            name = by.record.aliases.get(read['name'], read['name'])
            if name == said['record']:
                continue
            if name not in objects:
                out.append((f'{name} is not in the project', ''))
            elif content_hash(objects[name]) != read['sha256']:
                out.append((f'{name} changed', content_hash(objects[name])))
    passed = left_out(objects, called, event['name'])
    component = objects.get(rests['component']['name'])
    out += [(f'{name} can be taken along {rests["axis"]["axis"]} and is not',
             content_hash(objects[name]))
            for name in listed if name in objects and name not in passed
            and (name, is_history(objects[name])) not in known
            and holds_interface(component, objects[name])]
    return list(dict.fromkeys(out))


def holds_interface(component: Any, obj: Any) -> bool:
    """Whether a matrix, a time history or tones hold motions of a component's
    interface, or channels at its points."""
    if not is_matrix(obj) and not is_waveform(obj):
        return False
    wanted = {f'{motion}+' for motion in MOTIONS} | {
        f'{point["node"]}{axis}+' for point in getattr(component, 'interface', ())
        if 'node' in point for axis in 'XYZ'}
    return bool(wanted & {str(each) for each in obj.response_dof})


def axes_of(objects: Mapping[str, Any], environment: str) -> dict[str, str]:
    """{axis: its environment} of the single axes derived from a component's environment, which are
    the tests that go together."""
    return {each.rests_on['axis']['axis']: name for name, each in objects.items()
            if isinstance(each, Environment) and 'axis' in (each.rests_on or {})
            and each.rests_on['environment'] == environment}


def _now(objects: Mapping[str, Any], rests: Mapping[str, Any], event: Mapping[str, Any],
         record: str, component_map: str) -> list[tuple[str, list[str]]]:
    """`came_to` of a record of the system's event, for a map."""
    if component_map not in objects:
        return []
    return came_to(objects, rests['environment'], event, record, objects[component_map].inputs)


__all__ = ['MAPPING', 'MAPPINGS', 'TAKEN', 'TAKING', 'MappedBy', 'axes_of', 'came_to',
           'holds_interface', 'is_history', 'is_matrix', 'left_out', 'mapped_by', 'mapped_sources', 'matrices_of',
           'since_mapped', 'with_gauges']
