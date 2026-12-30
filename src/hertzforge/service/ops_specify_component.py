"""What a specification is for, and where on the system its data was measured: the operations that
declare a component and a region of channels (`core.component`), and say what stood in the
component's place when a data set was taken.

A step reads a region by name (`ops_specify_mimo.REGION`), so which gauges an answer rests on is in
its record. Nothing here is a step of a derivation, and nothing a person left out is filled in: it
is said to be missing."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

from hertzforge.core.component import STOOD, STOOD_SAID, Component, Region, place_of
from hertzforge.core.environment import Environment
from hertzforge.core.wording import count_of, when_said

from . import typed_units
from . import views as v
from .descriptors import Operation, Option, Param
from .ops_environment import ENVIRONMENT, EVENT, SOURCE, _edited, _who_chose
from .protocol import bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

COMPONENT = Param('component', 'Component', 'enum', options_from='objects:component')
GEOMETRY = Param('geometry', 'Geometry the nodes are of', 'enum', default='',
                 options_from='objects:geometry')
#: in the form a line of either list of points is typed in
_A_LINE = ('a line each, "Bolt 1: 101" for a node of the geometry or "Bolt 1: 0, -73, 38.1 mm" for '
           'a place; the name may be left out. ' + typed_units.BARE_PLACE)
INTERFACE = Param('interface_points', 'Interface points, one to a line', 'string', multiline=True,
                  reads=_A_LINE)
RESPONSES = Param('response_points', 'Response points, one to a line (blank: none)', 'string',
                  default='', multiline=True, reads=_A_LINE)
POINT = Param('reference_point', 'Reference point (x, y, z; blank: the center of the interface '
              'points)', 'string', default='', length=True, reads=typed_units.BARE_PLACE)
MASS = Param('mass', 'Mass (blank: not known)', 'number', default=None, unit='kg',
             quantity='mass')
STAND_IN = Param('stand_in_mass', 'Mass of the simulator (blank: not known)', 'number', default=None,
                 unit='kg', quantity='mass')


def _points(text: str, geometry: str, param: Param) -> list[dict[str, Any]]:
    """The points of a text, those at a place in meters by now (`typed_units`)."""
    out: list[dict[str, Any]] = []
    for label, rest in typed_units.point_lines(text):
        numbers = [each for each in re.split(r'[,\s]+', rest) if each]
        point: dict[str, Any] = {'label': label}
        try:
            if len(numbers) == 1:
                point |= {'node': int(numbers[0]), 'geometry': geometry}
            elif len(numbers) == 3:
                point['xyz'] = [float(each) for each in numbers]
            else:
                raise ValueError(rest)
        except ValueError:
            raise bad_request(f'{param.called}: {rest!r} is not one node, "101", or a place, '
                              '"x, y, z"', of_param(param.name)) from None
        out.append(point)
    return out


def _place(project: Any, point: Mapping[str, Any]) -> str:
    """Where a point of a component is, in words; that its node is gone, where it is."""
    try:
        at = _at(place_of(point, project), _in_meters(project, [point]))
    except ValueError as error:
        return f'Not placed: {error}'
    return at if 'xyz' in point else f'Node {point["node"]} of {point["geometry"]}, {at}'


def _in_meters(project: Any, points: Iterable[Mapping[str, Any]]) -> bool:
    """Whether every point is placed in meters: not one at a node of a geometry that does not say
    what its numbers are in."""
    return all('xyz' in each or project[each['geometry']].units_defined for each in points)


def _at(xyz: Iterable[float], meters: bool) -> str:
    unit = ' m' if meters else ''
    return ', '.join(f'{axis} {each:g}{unit}' for axis, each in zip('XYZ', xyz, strict=True)) + (
        '' if meters else ' in the numbers of the geometry, whose units are not defined')


def _component_views(project: Any, name: str) -> list[dict]:
    """A component as its project holds it: its points and what is not known of it, and what stood
    in its place."""
    held: Component = project[name]
    try:
        middle = '' if held.reference is not None or not held.interface else ', ' + _at(
            held.reference_point(project), _in_meters(project, held.interface))
    except ValueError:      # a point that is not placed, which its own row says
        middle = ''
    rows = [
        *([v.row('Title', held.title, None, 'info')] if held.title else ()),
        *(v.row(f'Interface: {each["label"]}', _place(project, each), None, 'info')
          for each in held.interface),
        v.row('Reference point', held.reference_words() + middle, None, 'info'),
        *(v.row(f'Response: {each["label"]}', _place(project, each), None, 'info')
          for each in held.responses),
        v.row('Mass', 'Not known' if held.mass_kg is None else held.mass_kg,
              None if held.mass_kg is None else 'kg', 'info'),
        *([v.row('Notes', held.notes, None, 'info')] if held.notes else ())]
    said = {(each['environment'], each['event'], each['source']): each for each in held.stood}
    # every source of the project's environments is a data set, those nobody stated it of too
    sets = dict.fromkeys([*said, *((life, event['name'], source['object'])
                                   for life, obj in project.items() if isinstance(obj, Environment)
                                   for event in obj.events for source in event['sources'])])
    return [v.reading(name, rows), *([v.table(
        'What Stood in Its Place', ('Environment', 'Event', 'Source', 'In Its Place', 'Stated By'),
        [[*each, STOOD_SAID[held.stood_in(*each)], _by(said[each]['chosen']) if each in said else '']
         for each in sets])] if sets else ())]


def _by(chosen: Mapping[str, Any]) -> str:
    """Who stated it, and when."""
    who = str(chosen.get('name') or chosen['by']).capitalize()
    return f'{who}, {when_said(chosen["at"])}' if chosen.get('at') else who


def declare_component(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.declare_component`: another object each time, as an environment is."""
    if not params['name'].strip():
        raise bad_request('a component needs a name', of_param('name'))
    interface, responses = (_points(params[each.name], params['geometry'], each)
                            for each in (INTERFACE, RESPONSES))
    if not interface:
        raise bad_request('a component is mounted somewhere: name at least one interface point',
                          of_param(INTERFACE.name))
    typed = params['reference_point'].replace(',', ' ').split()
    try:
        reference = [float(each) for each in typed] or None
        if typed and len(typed) != 3:
            raise ValueError(typed)
    except ValueError:
        raise bad_request('Reference point: type x, y and z, or leave it blank for the center of '
                          'the interface points', of_param('reference_point')) from None
    geometry = project.get(params['geometry'])
    if geometry is not None and not geometry.units_defined and (
            reference or any('xyz' in each for each in (*interface, *responses))):
        raise refused(f'{params["geometry"]} has no declared length unit, so a place cannot be put '
                      'beside its nodes; declare it first, or name nodes alone',
                      detail=of_param('geometry'))
    with core_refusals():
        held = Component(params['title'], params['notes'], interface, reference, responses,
                         params['mass'])
        # a node the geometry does not have is found now, not when a specification is derived
        for param, points in ((INTERFACE, held.interface), (RESPONSES, held.responses)):
            for each in points:
                _held_by(project, each, param)
        added = project.new_component(
            params['name'].strip(), title=held.title, notes=held.notes, interface=held.interface,
            reference=held.reference, responses=held.responses, mass_kg=held.mass_kg)
    return _component_views(project, added)


def _held_by(project: Any, point: Mapping[str, Any], param: Param) -> None:
    """Refuse a node its geometry does not have, at the field it was typed in."""
    try:
        place_of(point, project)
    except ValueError as error:
        raise bad_request(f'{param.called}: {error}', of_param(param.name)) from None


def state_stood(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.state_stood`: said again of the same data set, it takes the place of what was."""
    if not params['stood']:
        raise bad_request('say what stood in the component\'s place; where nobody knows, leave the '
                          'data set as it is, not stated', of_param('stood'))
    with core_refusals():
        source = next((each for each in project[params['environment']].event(
            params['event'])['sources'] if each['object'] == params['source']), None)
        if source is None:
            raise bad_request(f'{params["source"]} is not a source of {params["event"]}: add it to '
                              'the event first', of_param('source'))
    _edited(project, params['component'], 'state_stood', params['environment'], params['event'],
            params['source'], params['stood'], sha256=source['sha256'],
            by=_who_chose(params, ('stood',))['stood'], mass_kg=params['stand_in_mass'])
    return _component_views(project, params['component'])


def declare_region(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.declare_region`: another object each time, as an environment is."""
    if not params['name'].strip():
        raise bad_request('a region needs a name', of_param('name'))
    channels = [each.strip() for each in re.split(r'[\n;,]', params['channels']) if each.strip()]
    if not channels:
        raise bad_request('a region names at least one channel', of_param('channels'))
    with core_refusals():
        added = project.new_region(params['name'].strip(), channels, params['notes'])
    return _region_views(project, added, params['source'])


def _region_views(project: Any, name: str, source: str = '') -> list[dict]:
    """A region as its project holds it: its channels, and which of them a `source` has."""
    region: Region = project[name]
    rows = [v.row('Channels', count_of(len(region.channels), 'channel'), None, 'info'),
            v.row('Named', ', '.join(region.channels), None, 'info'),
            *([v.row('Notes', region.notes, None, 'info')] if region.notes else ())]
    if source:
        found = region.select(project[source], source)
        rows.append(v.row(f'In {source}', found.said or 'Every channel of the region',
                          None, 'warn' if found.missing else 'info'))
    return [v.reading(name, rows)]


OPERATIONS = all_whole((
    Operation(
        id='project.declare_component', title='Declare Component', workspace='specify',
        summary='Say what a specification is for, a component or a whole subsystem: the points it '
                'is mounted at, the point its motions are referred to, the points its own response '
                'is read at, and its mass where that is known. What is left out is said to be '
                'missing.',
        params=(Param('name', 'Name', 'string', default='Component'),
                Param('title', 'Title', 'string', default=''), GEOMETRY, INTERFACE, POINT,
                RESPONSES, MASS, Param('notes', 'Notes', 'string', default='')),
        outputs=('reading', 'table'), run=declare_component),
    Operation(
        id='project.state_stood', title='Say What Stood in the Component\'s Place', workspace='specify',
        summary='Say what was mounted in the component\'s place when a source of an event was '
                'measured: the component itself, another unit of the same design, a mass '
                'simulator, or nothing. A source it is not stated of is shown as not stated.',
        params=(COMPONENT, ENVIRONMENT, EVENT, SOURCE,
                Param('stood', 'In the component\'s place', 'enum',
                      options=tuple(Option(key, said[0].upper() + said[1:])
                                    for key, said in STOOD.items())), STAND_IN),
        outputs=('reading', 'table'), run=state_stood, edits=True),
    Operation(
        id='project.declare_region', title='Declare Region', workspace='specify',
        summary='Name a set of channels on the system, such as the gauges on the box or on the '
                'mounting face, so that a reference is derived from those alone. A channel is '
                'named as the matrix names it, and the same region is read from any source.',
        params=(Param('name', 'Name', 'string', default='Region'),
                Param('source', 'Pick channels from (blank: type them)', 'enum', default='',
                      options_from=SOURCE.options_from),
                Param('channels', 'Channels, one to a line', 'string', multiline=True,
                      offers='source.dofs'),
                Param('notes', 'Notes', 'string', default='')),
        outputs=('reading',), run=declare_region),
))
