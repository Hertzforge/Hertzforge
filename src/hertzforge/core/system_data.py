"""What a specification written for a component from data of the system it is in came from: the field
records, the gauges, the map and what is known of it, and what was added for its error.

It is worked out when the specification is issued and kept with the issue (`issued['system_data']`), as
its assumptions are. A fact the project does not hold is kept as not known, and none is worked out from
another."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Iterable, Mapping
from functools import reduce
from operator import or_
from typing import Any

from . import component_configuration as cc
from . import component_map as cm
from . import derivation as dv
from . import expansion_allowance as ea
from . import single_axis as sa
from .component import NOT_STATED, STOOD, Component
from .component_environment import TAKING, axes_of, mapped_sources
from .component_test import comparisons
from .data import HARDWARE, SIM, parse_dof
from .derivation import DerivationRecord
from .derivation_inputs import read_from
from .environment import content_hash
from .map_check import worst_of


def at_issue(objects: Mapping[str, Any], record: DerivationRecord, specification: str,
             _seen: frozenset[int] = frozenset()) -> list[dict[str, Any]]:
    """What `specification` came from the system by: one entry for the component's environment its
    derivation is of, or one for each it reads a product of. Empty where it rests on no map.

    Each has `derivation` ('' for the record itself), `environment` and `event` (the system's),
    `component`, `records` (each field record with its `name`, `sha256`, `label`, which says whether it
    is simulated, what `stood` in the component's place, and `through`, what was mapped from it and then
    taken along an axis, in order), `maps` (`_of_map`, with the `shares` of the records), and `allowances`
    (each with its `bands`, `basis` and `by`, who chose it). One of a test along one axis has `axis` too
    (`_axis`).
    """
    names, through = ea.maps_behind(objects, record)
    allowances = _allowances(record, specification)
    if names:
        span = ea.span_of(objects.get(specification))
        return [{'derivation': '', **_field(objects, record, specification),
                 'maps': [{**_of_map(objects, name, span), 'shares': _shares(
                     each for each in through if len(names) == 1 or name in {
                         read['name'] for read in each['reads'] if read.get('param') == 'map'})}
                     for name in names], 'allowances': allowances,
                 **_axis(objects, record, specification)}]
    out: list[dict[str, Any]] = []
    seen = _seen | {id(record)}
    for read in {(each.derivation, each.made): each
                 for each in read_from(objects, record, specification)}.values():
        if id(read.record) in seen:
            continue
        issued = read.record.issued
        below = at_issue(objects, read.record, read.made, seen) if issued is None \
            else issued.get('system_data', ())
        out += [{**each, 'derivation': each['derivation'] or read.derivation,
                 'allowances': [*each['allowances'], *allowances]} for each in below]
    return out


def _allowances(record: DerivationRecord, specification: str) -> list[dict[str, Any]]:
    """Every allowance for the error of a map that a level of `specification` was raised by."""
    steps = record.steps
    return [{'bands': ea.typed(steps[k]['params']['allowance']),
             'basis': str(steps[k]['params'].get('basis') or ''),
             'by': dict(steps[k]['chosen'].get('allowance') or {'by': 'person'})}
            for k in sorted(dv._rests_on(steps, specification)) if steps[k]['operation'] == ea.ADDS]


def _shares(steps: Iterable[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """How much of each field record's motion a map by FRFs carries, as the last step to take the record
    through it found (`ComponentMap.shares`), with the `record`."""
    last = {(entry['record'], each['low'], each['high']): {'record': entry['record'], **each}
            for step in steps for entry in step.get('quality', ())
            for each in entry.get('share_of_the_field') or ()}
    return list(last.values())


def _axis(objects: Mapping[str, Any], record: DerivationRecord, specification: str) -> dict[str, Any]:
    """`axis` of a specification for a test along one axis: the `axis`, each way it was `taken` with the
    `control` that matches it, `cross_axis` (`limited` or `free`), the environments of the other axes of
    the same component in `beside`, what is `known` of testing one at a time from simulation, for random
    vibration alone, and the response of the component to the tests where it was `compared`. Empty for
    any other."""
    called = record.aliases.get(record.environment, record.environment)
    rests = getattr(objects.get(called), 'rests_on', None) or {}
    if 'axis' not in rests:
        return {}
    steps, held = record.steps, rests['axis']
    entries = [entry for k in sorted(dv._rests_on(steps, specification)) if steps[k]['operation'] == TAKING
               for entry in steps[k].get('quality', ())]
    taken = {(entry['way'], entry['control_strategy']): None for entry in entries
             if entry.get('way') and entry.get('control_strategy')}
    kinds = {found['kind'] for entry in entries for found in entry.get('findings') or ()}
    return {'axis': {
        'axis': held['axis'], 'taken': [{'way': way, 'control': control} for way, control in taken],
        'cross_axis': held.get('cross_axis', '') if 'cross_axis_of_test' in kinds else '',
        'beside': {axis: name for axis, name in sorted(axes_of(objects, rests['environment']).items())
                   if axis != held['axis']},
        'known': sa.STANDING if 'axes_run_apart' in kinds else '',
        'compared': comparisons(objects, record)}}


def _field(objects: Mapping[str, Any], record: DerivationRecord, specification: str) -> dict[str, Any]:
    """The system's environment and event, the component, and the field records of the event that the
    specification was made from."""
    called, event = record.aliases.get(record.environment, record.environment), record.event
    component = ''
    found: dict[str, None] = {}
    used = cc.behind(objects, specification)
    # what was mapped from each record and, along an axis, taken of that
    into: dict[str, list[str]] = {}
    while (life := objects.get(called)) is not None and getattr(life, 'rests_on', None) is not None:
        held = next((each for each in life.events if each['name'] == event), None)
        if held is None or 'original' not in held:
            break
        component = life.rests_on['component']['name']
        sources = mapped_sources(objects, called, held)
        for (name, _sort), source in sources.items():
            into.setdefault(name, []).append(source['object'])
        if 'axis' not in life.rests_on:
            found = dict.fromkeys(name for name, _sort in sources)
        called, event = life.rests_on['environment'], held['original']['event']
    system = next((each for each in getattr(objects.get(called), 'events', ())
                   if each['name'] == event), {})
    of = objects.get(component)
    labels = {each['object']: each.get('label') for each in system.get('sources', ())}

    def through(name: str) -> list[dict[str, str]]:
        out, waiting = [], list(into.get(name, ()))
        while waiting:
            each = waiting.pop(0)
            if each in used and each in objects:
                out.append({'name': each, 'sha256': content_hash(objects[each])})
                waiting += [later for later in into.get(each, ()) if later != each]
        return out

    return {'environment': called, 'event': event, 'component': component, 'records': [
        {'name': name, 'sha256': content_hash(objects[name]),
         'label': labels.get(name) or getattr(objects[name], 'source', None),
         'stood': _stood(objects, of, name), 'through': through(name)}
        for name in found if name in used and name in objects]}


def _stood(objects: Mapping[str, Any], component: Any, name: str) -> list[str]:
    return cc.stood_of(objects, component, [name]) if isinstance(component, Component) else [NOT_STATED]


def _of_map(objects: Mapping[str, Any], name: str, span: tuple[float, float] | None) -> dict[str, Any]:
    """What a map is and what is known of it over the band of the specification: `gauges`, the points
    it reads, and how many `channels`; `routes`, a band each; `made_from`; `modes`, how many its modal
    bands use together; `checks`, the last with each lab test that has a check point; `basis`, each
    thing it rests on that something stood in the component's place of; and `not_checked`."""
    held: cm.ComponentMap = objects[name]
    low, top = span if span is not None else (0.0, None)
    here = [(max(low, each['low']), min((x for x in (top, each['high']) if x is not None), default=None),
             each) for each in held.bands]
    here = [each for each in here if each[1] is None or each[0] < each[1]]
    nodes = [parse_dof(each)[0] for each in held.inputs]
    component = objects.get((held.read('component') or {'name': ''})['name'])
    checks = [(each, bands) for each, bands in held._checks_here(low, top)
              if each['points'] and worst_of(bands) is not None]
    return {
        'name': name, 'sha256': content_hash(held), 'kind': held.kind,
        'gauges': list(dict.fromkeys(dof if node is None else str(node)
                                     for dof, node in zip(held.inputs, nodes, strict=True))),
        'channels': len(held.inputs),
        'routes': [{'low': a, 'high': b, 'route': each['route'],
                    'shapes': each['conditions'].get('shapes_from', '') if each['route'] == 'modal'
                    else None, 'simulated': cm.of_simulated(each)} for a, b, each in here],
        'made_from': _made_from(objects, held),
        # two modes at one frequency are two, and one that two bands use is one
        'modes': reduce(or_, (Counter(each['conditions'].get('modes_hz', ())) for _a, _b, each in here
                              if each['route'] == 'modal'), Counter()).total(),
        'checks': [{**_check(each, bands), 'simulated': _is_simulated(objects, each['with']['name'])}
                   for each, bands in checks],
        'basis': [{'name': each, 'what': what, 'stood': _stood(objects, component, each)}
                  for each, what in cc.rests_on(held, low, top).items()],
        'not_checked': _not_checked(here, checks)}


def _is_simulated(objects: Mapping[str, Any], name: str) -> bool:
    return getattr(objects.get(name), 'source', None) == SIM


def _made_from(objects: Mapping[str, Any], held: cm.ComponentMap) -> list[dict[str, Any]]:
    """Every object the map was made from but the component it is to, each once."""
    out: dict[str, dict[str, Any]] = {}
    for each in held.made_from:
        if each['as'] != 'component':
            out.setdefault(each['name'], {**each, 'simulated': _is_simulated(objects, each['name'])})
    return list(out.values())


def _check(check: Mapping[str, Any], bands: Iterable[Mapping[str, Any]]) -> dict[str, Any]:
    judged = [each for each in bands if each['worst_db'] is not None]
    medians = [each['median_db'] for each in judged if each.get('median_db') is not None]
    worst = worst_of(judged)
    assert worst is not None
    return {'with': check['with']['name'], 'sha256': check['with']['sha256'], 'points': len(check['points']),
            'medians_db': [min(medians), max(medians)] if medians else None,
            'worst_db': worst['worst_db'], 'worst_point': worst['worst_point'],
            'own_data': bool(check['own_data']), 'chosen_on_it': bool(check['chosen_on_it'])}


def _not_checked(here: Iterable[tuple[float, float | None, Mapping[str, Any]]],
                 checks: Iterable[tuple[Mapping[str, Any], Iterable[Mapping[str, Any]]]]
                 ) -> list[dict[str, Any]]:
    """The bands no lab test showed anything of at the component, a route each. A gauge at the target
    needs no check, and the lab's own gauges are not checked by the test they are of."""
    checks, out = list(checks), []
    for low, high, each in here:
        if each['route'] == 'direct':
            continue
        covered = [(band['low'], band['high']) for check, bands in checks
                   if each['route'] != 'lab' or not check['own_data']
                   for band in bands if band['worst_db'] is not None]
        left = cm._left_of([(low, math.inf if high is None else high)], covered)
        out += [{'low': a, 'high': None if b == math.inf else b, 'route': each['route']}
                for a, b in left]
    return out


def simulated(records: Iterable[Mapping[str, Any]]) -> tuple[int, int]:
    """(how many field records are simulated, of how many nobody said)."""
    labels = [each['label'] for each in records]
    return labels.count(SIM), sum(each not in (SIM, HARDWARE) for each in labels)


def stood_counts(records: Iterable[Mapping[str, Any]]) -> list[tuple[str, int]]:
    """What stood in the component's place, each answer with how many of the records it is of, and those
    nobody stated it of last."""
    held = [stood for each in records for stood in each['stood']]
    return [(each, held.count(each)) for each in (*STOOD, NOT_STATED) if each in held]


__all__ = ['at_issue', 'simulated', 'stood_counts']
