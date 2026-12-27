"""From the System to the Component: the part of a derivation report that says how each field record of a
system became a level at a component, for a specification that rests on a map (`core.system_data`).

What was true when the specification was issued is read from the issue. What a route could give and what
a map was fitted under is read again from the map and what it was made from, where the project has them
as they were; where it does not, the section says so and has the rest."""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from typing import Any

from ..core import component_map as cm
from ..core.component_map import ComponentMap
from ..core.environment import content_hash
from . import derivation_body as body
from . import shown, system_lines
from .markdown import exactly
from .measured_behind import kept

HEADING = 'From the System to the Component'
#: how many characters of a hash name the content of an object beside its name
_SHORT = 12


def _tabled(columns: Sequence[str], rows: Iterable[Sequence[Any]]) -> str:
    return body.pipes(columns, [[body.prose(each) if isinstance(each, str) else each for each in row]
                                for row in rows])


def _view(table: Mapping[str, Any]) -> str:
    """A table an operation shows, as the report's."""
    return _tabled(table['columns'], table['rows'])


def _as_issued(objects: Mapping[str, Any], held: Mapping[str, Any]) -> ComponentMap | None:
    """A map as the specification was issued with, or None where the project does not have it so."""
    return next((each for each in (objects.get(held['name']), *objects.values())
                 if isinstance(each, ComponentMap) and content_hash(each) == held['sha256']), None)


def _routes(objects: Mapping[str, Any], made: ComponentMap) -> str:
    """What every route could give for these gauges and targets, worked out again as the map was made, or
    why that is not shown."""
    from ..service.ops_specify_map import make_component_map
    from ..service.protocol import ProtocolError

    if any(each['name'] not in objects or content_hash(objects[each['name']]) != each['sha256']
           for each in made.made_from):
        return ('What the map was made from is not in the project as it was, so the routes it was chosen '
                'among are not shown.')
    asked = {**made.made_with, 'name': '', 'keep': False}
    # an agent may not state a level, and may make a report of a map that holds one a person stated
    for params in (asked, {**asked, 'bands': '', 'basis': ''}):
        try:
            views = make_component_map(objects, params)
        except (ProtocolError, ValueError):
            continue
        return _view(next(each for each in views if each.get('title') == 'Routes'))
    return 'The routes the map was chosen among could not be worked out again, and are not shown.'


def _bands(made: ComponentMap) -> str:
    from ..service.ops_specify_map import _band_table

    return _view(_band_table(made))


_BY_BAND = ('Band', 'Route', 'Median error (dB)', 'Worst (dB)', 'Worst point', 'Coherence error',
            'Phase error (°)', 'Within what is allowed')


def _to(band: Mapping[str, Any], key: str, digits: int) -> float | None:
    """What a check found of a band, to so many decimals; None where it did not judge it."""
    return None if band.get(key) is None else round(float(band[key]), digits)


def _checks(made: ComponentMap, held: Mapping[str, Any]) -> list[tuple[str, str]]:
    """(the check in words, its table by band) for each lab test the map was checked with."""
    out = []
    names = {(each['with'], each['sha256']): each for each in held['checks']}
    for check in {(each['with']['name'], each['with']['sha256']): each for each in made.checks}.values():
        listed = names.get((check['with']['name'], check['with']['sha256']))
        if listed is None:
            continue
        rows = [[cm.span_said(each['low'], each['high']), cm.ROUTES[each['route']],
                 _to(each, 'median_db', 2), _to(each, 'worst_db', 2), each['worst_point'] or '',
                 _to(each, 'coherence_error', 3), _to(each, 'phase_error_deg', 1),
                 {True: 'yes', False: 'no', None: 'not judged'}[each['holds']]]
                for each in check['bands']]
        own = ' It was checked on the data it was fitted to.' if check['own_data'] else \
            ' The map was chosen by it.' if check['chosen_on_it'] else ''
        origin = ', which is simulated' if listed['simulated'] else ''
        points = ', '.join(check['points'])
        against = f'Against {exactly(check["with"]["name"])}{origin}, at {points}'
        out.append((f'{against}, with {check["allowed_db"]:g} dB allowed.{own}', _tabled(_BY_BAND, rows)))
    return out


def _shares(shares: Sequence[Mapping[str, Any]]) -> str:
    """The share of each field record's motion that a map carries, by band."""
    from ..service.ops_specify_map import _share_table

    by_record: dict[str, list[Mapping[str, Any]]] = {}
    for each in shares:
        by_record.setdefault(each['record'], []).append(each)
    return _view(_share_table(by_record)[0])


def _of_map(objects: Mapping[str, Any], held: Mapping[str, Any], several: bool) -> list[str]:
    """The parts of one map: what each route could give, what it was made under, its check and the share
    of the field it carries."""
    made = _as_issued(objects, held)
    called = f' of {exactly(held["name"])}' if several else ''
    out = []
    if made is None:
        out.append(f'{exactly(held["name"])} is not in the project as it was at the issue, so what each '
                   'route could give, what it was fitted under and its check by band are not shown.')
    else:
        out += [f'#### What Each Route Could Give{called}', _routes(objects, made),
                f'#### The Map{called}, Band by Band', _bands(made)]
        checks = _checks(made, held)
        out += [f'#### The Check Against a Lab Test{called}', *(
            each for one in checks for each in one)] if checks else [
            f'No lab test checked the map{called} at the component.']
    if held.get('shares'):
        out += [f'#### Share of the Field{called} That the Map Carries', _shares(held['shares']),
                f'{cm.SHARE_IS_NOT_PROOF}.']
    return out


def _allowance(allowances: Sequence[Mapping[str, Any]]) -> list[str]:
    said = [f'- {system_lines.allowance_said(each)}' for each in allowances]
    return ['#### The Allowance for the Error of the Map', '\n'.join(said) or (
        'None was added. The error of a map is a bias of one structure, and neither the statistic nor the '
        'margin stands for it.')]


def _down(records: Sequence[Mapping[str, Any]]) -> list[str]:
    """Each field record with its hash, and what was made of it on the way up."""
    def named(each: Mapping[str, Any]) -> str:
        return f'{exactly(each["name"])} `{each["sha256"][:_SHORT]}`'

    deep = max((len(each['through']) for each in records), default=0)
    if not records:
        return []
    return ['#### Down to the Field Records', body.pipes(
        ('Field record', 'SHA-256', 'Origin', *('Became', *('then',) * (deep - 1))[:deep]),
        [[exactly(each['name']), f'`{each["sha256"]}`', system_lines.origin_said(each['label']),
          *(named(one) for one in each['through']), *('',) * (deep - len(each['through']))]
         for each in records])]


def text(entries: Sequence[Mapping[str, Any]], objects: Mapping[str, Any]) -> str:
    """The section, under its heading; '' for a specification that rests on no map."""
    out: list[str] = []
    for held in entries:
        maps = held['maps']
        names = ', '.join(exactly(each['name']) for each in maps)
        out.append(f'{exactly(held["component"]) if held["component"] else "The component"} is reached from '
                   f'{exactly(held["environment"])}, event {exactly(held["event"])}, by {names}'
                   + (f', in {exactly(held["derivation"])}' if held['derivation'] else '') + '.')
        for each in maps:
            out += _of_map(objects, each, len(maps) > 1)
        out += [*_allowance(held['allowances']), *_down(held['records'])]
    return '\n\n'.join(out)


def _drawn(objects: Mapping[str, Any], held: Mapping[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """(the figures of a map's checks, a plot a check point, the lab tests nothing is drawn of)."""
    from ..service.ops_specify_map_check import levels_beside
    from ..service.protocol import ProtocolError
    from .derivation import PLOTS_A_FIGURE

    made, out, undrawn = _as_issued(objects, held), [], []
    for check in held['checks']:
        name, sha256 = check['with'], check['sha256']
        if not check['points']:
            continue                                    # it judged the gauges alone, and has no level to draw
        try:
            there = name in objects and content_hash(objects[name]) == sha256
            lines, levels = levels_beside(objects, made, held['name'], name) if there and made else ((), {})
        except (ProtocolError, ValueError):
            levels = {}
        if not levels:
            undrawn.append(name)
            continue
        panels = [{'label': point, 'quantity': cm.quantity_of(point), 'lab': kept(lines, lab),
                   'map': kept(lines, given)} for point, (lab, given) in levels.items()]
        out += [{'kind': 'plot', 'source': name, 'sha256': sha256, 'mode': 'checked',
                 'simulated': check['simulated'], 'panels': panels[k:k + PLOTS_A_FIGURE],
                 'caption': f'{held["name"]} against {name}: the level at each check point'}
                for k in range(0, len(panels), PLOTS_A_FIGURE)]
    return out, undrawn


def blocks(entries: Sequence[Mapping[str, Any]], objects: Mapping[str, Any]) -> list[dict[str, Any]]:
    """The section as a report's blocks, its tables and then the figures of its checks; none for a
    specification that rests on no map."""
    said = text(entries, objects)
    if not said:
        return []
    figures, undrawn = [], []
    for held in {each['name']: each for entry in entries for each in entry['maps']}.values():
        drawn, left = _drawn(objects, held)
        figures += drawn
        undrawn += left
    if undrawn:
        said += ('\n\nNot drawn, since the map or the lab test is not in the project as it was: the check '
                 f'against {", ".join(map(exactly, undrawn))}.')
    return [{'kind': 'text', 'tables': True, 'exact': True, 'entry': 3,
             'text': f'### {HEADING}\n\n{shown.readings(said)}'}, *figures]


__all__ = ['HEADING', 'blocks', 'text']
