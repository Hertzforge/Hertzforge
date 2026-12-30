"""What the data was taken with, against what the specification is for: whether the component was in
place, and whether it was the same when the map was measured as when the field was.

What stood in the component's place is stated for a data set (`core.component`), and is never filled
in. Here it is read for a record and for what a map rests on, through every derivation that made them.
Each finding is a look: it says what is known, says what nobody stated as not stated, and the work goes
on. `details['sheet']` is its sentence for the specification sheet, and `details['known_difference']`
is set where the two are stated and differ."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from . import component_map as cm
from .component import NOT_STATED, STOOD, STOOD_SAID, Component
from .derivation import DerivationRecord, _said_from
from .specify_findings import SpecifyFinding, first_few

#: a stand-in within this share of the component's mass is not said to be of another mass. This
#: project's own
MASS_ALIKE = 0.1
#: what may not have carried the component's own motion
ABSENT = ('nothing', 'mass_simulator')


def behind(objects: Mapping[str, Any], name: str) -> set[str]:
    """An object and every one it was made from, through the steps of every derivation and the
    project's own account of what was made from what."""
    makers: dict[str, set[str]] = {}
    for record in objects.values():
        if isinstance(record, DerivationRecord):
            for step in record.steps:
                read = {each['name'] for each in step['reads']
                        if each.get('param') != 'map' and not each.get('role')}
                # a step that takes several records at once says which each product is of
                of = [set(_said_from(step, k) or ()) for k in range(len(step['produced']))]
                for made, own in zip(step['produced'], of, strict=True):
                    others = set().union(*of) - own if own else set()
                    makers.setdefault(record.aliases.get(made['name'], made['name']), set()).update(
                        record.aliases.get(each, each) for each in read - others)
    held = getattr(objects, 'provenance', None) or {}
    out, waiting = set(), [name]
    while waiting:
        each = waiting.pop()
        if each in out:
            continue
        out.add(each)
        waiting += makers.get(each, ())
        if source := (held.get(each) or {}).get('source'):
            waiting += [source] if isinstance(source, str) else list(source)
    return out


#: how the control channels of a Random test combine to match the way an axis was taken, by the
#: names of the test's own setup; a way with one control point has none to combine
COMPOSITES = {'average': 'weighted_avg', 'zone': 'weighted_avg', 'envelope': 'max'}


def ways_of(objects: Mapping[str, Any], name: str) -> list[str]:
    """The ways the axis behind an object was taken from its matrices, each once."""
    every = behind(objects, name)
    return list(dict.fromkeys(
        step['params']['way'] for record in objects.values() if isinstance(record, DerivationRecord)
        for step in record.steps if step['operation'] == 'project.take_axis' and step['quality']
        and step['quality'][0].get('control_strategy')
        and any(record.aliases.get(each['name'], each['name']) in every for each in step['produced'])))


def stood_of(objects: Mapping[str, Any], component: Component, names: Iterable[str]) -> list[str]:
    """What was stated to stand in the component's place in the data sets behind these objects, in the
    order of `STOOD`; `NOT_STATED` alone where nobody stated any."""
    here = {each['stood'] for each in stated(objects, component, names)}
    return [each for each in STOOD if each in here] or [NOT_STATED]


def stated(objects: Mapping[str, Any], component: Component, names: Iterable[str]
           ) -> list[dict[str, Any]]:
    """What the component holds of the data sets behind these objects."""
    every = set().union(*(behind(objects, name) for name in names))
    return [each for each in component.stood if each['source'] in every]


def said(stood: Iterable[str]) -> str:
    """What stood there, in words."""
    return ' and '.join(STOOD_SAID[each] for each in stood)


def rests_on(held: cm.ComponentMap, low: float | None = None, top: float | None = None
             ) -> dict[str, str]:
    """{what a map rests on from `low` to `top` Hz that something stood in the component's place of: what
    it is, in words}: the shapes, the FRFs and the lab matrix of its bands and the runs behind them, and
    the lab tests it was checked with. Empty for the gauges and the geometry alone."""
    out: dict[str, str] = {}
    for band in held.bands:
        if (top is not None and band['low'] >= top) or (
                low is not None and band['high'] is not None and band['high'] <= low):
            continue
        conditions, route = band['conditions'], band['route']
        if route == 'modal' and (shapes := held.read('shapes')) is not None:
            out[shapes['name']] = {'model': 'the mode shapes of a model', 'test': (
                'the mode shapes of a test')}.get(conditions.get('shapes_from'), 'the mode shapes')
        if (route in cm.BY_FRFS or route == 'lab') and conditions.get('read'):
            what = ('the lab test the level is from' if route == 'lab' else
                    'the FRFs of a model' if route == 'predicted' else 'the lab test the FRFs are from')
            out |= dict.fromkeys([conditions['read'], *conditions.get('runs', ())], what)
    for check, _here in held._checks_here(low, top):
        out.setdefault(check['with']['name'], 'the lab test that checks it')
    return out


def _of(objects: Mapping[str, Any], held: cm.ComponentMap) -> tuple[str, Component] | None:
    """The component a map is to, as the project has it."""
    name = (held.read('component') or {'name': ''})['name']
    return (name, objects[name]) if isinstance(objects.get(name), Component) else None


def findings(objects: Mapping[str, Any], held: cm.ComponentMap, map_name: str, names: Sequence[str],
             low: float | None = None, top: float | None = None) -> list[SpecifyFinding]:
    """What the records `names`, taken through a map, were measured with in the component's place: where
    that is not what the map rests on had, and where nothing or a stand-in was there."""
    found = _of(objects, held)
    if found is None:
        return []
    called, component = found
    out, basis = [], rests_on(held, low, top)
    records: dict[tuple[str, ...], list[str]] = {}
    for name in names:
        records.setdefault(tuple(stood_of(objects, component, [name])), []).append(name)
    for stood, mine in records.items():
        if basis:
            out += _differs(objects, component, called, map_name, basis, stood, mine)
        out += _loads(objects, component, called, stood, mine)
    return out


def _differs(objects: Mapping[str, Any], component: Component, called: str, map_name: str,
             basis: Mapping[str, str], stood: Sequence[str], mine: Sequence[str]
             ) -> list[SpecifyFinding]:
    apart: dict[tuple[str, ...], list[str]] = {}
    for name, what in basis.items():
        theirs = tuple(stood_of(objects, component, [name]))
        alike = NOT_STATED not in theirs and theirs == tuple(stood) and len(stood) == 1
        if not alike and what not in apart.setdefault(theirs, []):
            apart[theirs].append(what)
    out = []
    for theirs, whats in apart.items():
        known = NOT_STATED not in (*theirs, *stood) and theirs != tuple(stood)
        records = first_few(mine, 'field records')
        # what nobody stated of the map is of the map alone, and one finding however many records it is
        # applied to: what stood in theirs would make one of it for each
        alone = NOT_STATED in theirs and NOT_STATED not in stood
        words = (f'In the place of {called}, for {" and ".join(whats)}, was {said(theirs)}, and in {records} '
                 f'it was {said(stood)}' if NOT_STATED not in theirs else
                 f'What stood in the place of {called} for {" and ".join(whats)} is not stated'
                 + (', so whether it is what stood there in the field records is not known' if alone else
                    f', and neither is it for {records}'))
        then = ('A map holds for the structure as it was, and what stands there changes how the structure '
                'moves at its resonances and at the component\'s')
        out.append(SpecifyFinding.of(
            'component_differs', record_name=map_name,
            facts={'map_with': list(theirs), 'field_with': [] if alone else list(stood), 'rests_on': whats},
            effect=f'{words}. {then}.' + ('' if known else ' State it for each data set where it is known.'),
            details={'known_difference': known,
                     'sheet': f'{"Known difference. " if known else ""}{words}. {then}.'}))
    return out


def _loads(objects: Mapping[str, Any], component: Component, called: str, stood: Sequence[str],
           mine: Sequence[str]) -> list[SpecifyFinding]:
    """Where the data was taken with nothing in the component's place, or with a stand-in that is not
    known to be of its mass."""
    absent, own = [each for each in stood if each in ABSENT], component.mass_kg
    masses = [each.get('mass_kg') for each in stated(objects, component, mine)
              if each['stood'] == 'mass_simulator']
    if masses and own is not None and all(
            each is not None and abs(each - own) <= MASS_ALIKE * own for each in masses):
        absent.remove('mass_simulator')
    if not absent:
        return []
    known = sorted({each for each in masses if each is not None})
    of_it = (f'its mass was {" and ".join(f"{each:g} kg" for each in known)}, against '
             f'{f"{own:g} kg of the component" if own is not None else "a component whose mass is not known"}'
             if known else 'its mass is not stated')
    records = first_few(mine, 'field records')
    what = (f'{records} {"was" if len(mine) == 1 else "were"} taken with {said(absent)} in the place '
            f'of {called}')
    then = ('The component loads the structure it is mounted to, most at its own resonances, where the '
            'motion of its mount falls, so the levels may be high there'
            if 'nothing' in absent else
            f'A mass simulator loads the structure as a rigid mass, and {of_it}. It has none of the '
            'component\'s resonances, where the motion of its mount falls')
    return [SpecifyFinding.of(
        'component_loads_mount', record_name=mine[0],
        facts={'in_place': absent, 'records': list(mine), 'mass_kg': own, 'stand_in_kg': masses},
        effect=f'{what}. {then}.',
        details={'known_difference': True, 'sheet': f'Known difference. {what}. {then}.'})]


__all__ = ['ABSENT', 'COMPOSITES', 'MASS_ALIKE', 'behind', 'findings', 'rests_on', 'said', 'stood_of',
           'ways_of']
