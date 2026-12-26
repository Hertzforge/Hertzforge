"""The two operations of a map to a component (`core.component_map`): one makes it from a region of
gauges, and the other applies it to the measured matrices of an event.

Make Map to Component answers with the routes there are first, before any is chosen: whether each
can run for these gauges, what it reaches, the band it holds over and what is known of its error. A
route that is stretched is listed and made like any other, with how far it is stretched. Map to
Component is a step at Reduce, and what it makes is recorded, marked and read as what Map Field to
Control Points makes is (`ops_specify_mimo`).

A stated level is a person's judgement: an agent may make a map, and may not state a level in it."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import component_map as cm
from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.brought_in import refuse_waiting
from hertzforge.core.canonical import text
from hertzforge.core.component import Component, place_of
from hertzforge.core.data import HARDWARE
from hertzforge.core.environment import content_hash
from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import Needs, count_of
from hertzforge.units import si_factor

from . import acting, band_ends, typed_units
from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Option, Param
from .made_names import after
from .ops_environment import INSIDE, _who_chose, step_of
from .ops_specify_component import COMPONENT, _in_meters
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

MAKE, APPLY = 'project.make_component_map', 'project.map_to_component'

NAME = Param('name', 'Name (blank: the component and the region)', 'string', default='')
REGION = Param('region', 'Region of the gauges', 'enum', options_from='objects:region')
GEOMETRY = Param('geometry', 'Geometry the gauges are on', 'enum', default='',
                 options_from='objects:geometry', required_when='a band is rigid')
TARGET = Param('target', 'Give', 'enum', options=(
    Option('interface', 'The interface\'s motions'), Option('interface_points', 'Interface points'),
    Option('response_points', 'Response points'),
    Option('points', 'Interface and response points')))
BANDS = Param('bands', 'Route of each band, one to a line (blank: show the routes)', 'string',
              default='', multiline=True, required_when='the map is made',
              reads='a line each, "20-60: rigid", "20-60: direct" or "60-2000: stated 0.01 g^2/Hz"; '
                    'a route alone is every line. A stated band takes a level with its unit, or a '
                    'factor on a gauge\'s density, "stated 2 x 12Z+", and "and" before a level for '
                    'the rotations, "0.5 (rad/s^2)^2/Hz"')
FIRST_MODE = Param('first_mode', 'First elastic mode (blank: not known)', 'number', default=None,
                   unit='Hz', min=0.0)
SHAPES = Param('shapes', 'Or read it from shapes', 'enum', default='',
               options_from='objects:shape_set')
BASIS = Param('basis', 'Basis of each stated level, one to a line', 'string', default='',
              multiline=True, required_when='a band is stated')
KEEP = Param('keep', 'Make it (else show it)', 'boolean', default=False)
MAP = Param('map', 'Map to the component', 'enum', options_from='objects:component_map')

_LINE = re.compile(r'(?:(?P<low>[\d.]+)\s*(?:Hz)?\s*(?:-|to)\s*(?P<high>[\d.]*)\s*(?:Hz)?\s*:\s*)?'
                   r'(?P<route>[a-z]+)(?:\s+(?P<rest>.+))?', re.IGNORECASE)
_FACTOR = re.compile(r'(?P<factor>[\d.eE+-]+)\s*(?:x|times)\s+(?P<channel>\S.*)')
#: how a mapped matrix says that its mapping was compared with nothing
_NOT_CHECKED = 'not made, since nothing was compared with a measurement'
#: why a map comes before a reference
_MAP_FIRST = ('A derived reference has had pairs set to zero and its levels changed channel by '
              'channel, so it is no longer the motion of one structure. The order that works: map '
              'each measured matrix, then derive the reference from the mapped ones.')


# ---- what is typed ------------------------------------------------------------------------------


def _band_lines(text: str) -> list[dict[str, Any]]:
    """The bands as typed: each its span, its route, and the terms of a stated one."""
    out = []
    for line in filter(None, map(str.strip, text.split('\n'))):
        found = _LINE.fullmatch(line)
        route = found['route'].lower() if found else ''
        if found is None or route not in cm.ROUTES or bool(found['rest']) != (route == 'stated'):
            raise bad_request(f'{typed_units.short_label(BANDS.label)}: {line!r} is not a band and '
                              'its route, such as "20-60: rigid" or "60-2000: stated 0.01 g^2/Hz"',
                              of_param('bands'))
        try:
            low, high = (float(found[each]) if found[each] else None for each in ('low', 'high'))
        except ValueError:
            raise bad_request(f'{line!r} does not begin with two frequencies in Hz',
                              of_param('bands')) from None
        out.append({'low': low or 0.0, 'high': high, 'route': route,
                    'stated': [_term(each) for each in re.split(r'\s+and\s+', found['rest'])]
                    if route == 'stated' else []})
    return out


def _term(text: str) -> dict[str, Any]:
    """One stated level, in the unit it was typed in where a map holds that one, or a factor."""
    found = _FACTOR.fullmatch(text.strip())
    if found:
        return {'factor': typed_units.quantity(found['factor'], '', 'a stated factor'),
                'channel': found['channel'].strip()}
    text = text.replace('²', '^2')
    for unit in cm.LEVEL_UNITS:
        if text.replace(' ', '').endswith(unit) and re.fullmatch(
                r'[\d.eE+-]+', text.replace(' ', '').removesuffix(unit)):
            return {'level': typed_units.quantity(text.replace(' ', '').removesuffix(unit), '',
                                                  'a stated level'), 'unit': unit}
    if re.fullmatch(r'[\d.eE+-]+', text.strip()):
        raise bad_request(f'a stated level needs its unit, such as {text.strip()} g^2/Hz',
                          of_param('bands'))
    try:
        return {'level': typed_units.quantity(text, '(m/s^2)^2/Hz', 'a stated level'),
                'unit': '(m/s^2)^2/Hz'}
    except ProtocolError:
        return {'level': typed_units.quantity(text, '(rad/s^2)^2/Hz', 'a stated level'),
                'unit': '(rad/s^2)^2/Hz'}


def _with_basis(bands: list[dict[str, Any]], text: str) -> None:
    """Put the basis with each stated band: one line for all of them, or a line for each."""
    said = [each.strip() for each in text.split('\n') if each.strip()]
    stated = [each for each in bands if each['route'] == 'stated']
    if stated and not said:
        raise bad_request('a stated level needs its basis in words: it is what the specification '
                          'says of that band', of_param('basis'))
    if len(said) not in (0, 1, len(stated)):
        raise bad_request(f'there are {count_of(len(stated), "stated band")} and '
                          f'{count_of(len(said), "basis", "bases")}: type one for all, or a line '
                          'for each', of_param('basis'))
    for k, each in enumerate(stated):
        each['basis'] = said[k] if len(said) > 1 else said[0]


def _elastic(project: Any, params: Mapping[str, Any]) -> tuple[cm.Elastic | None, list[str]]:
    """(the first elastic mode, what is said of it): the one typed, or the lowest elastic one of the
    shapes. An agent's figure is taken as a model's, since no person says it."""
    typed, name = params['first_mode'], params['shapes']
    if typed is not None:
        notes = [f'the first elastic mode typed is used, and not the one of {name}'] if name else []
        if acting.agent() is not None:
            notes.append('the first elastic mode was typed by an agent, so it is held as a '
                         'model\'s and not as a person\'s estimate')
            return cm.Elastic(typed, 'model'), notes
        return cm.Elastic(typed, 'estimate'), notes
    if not name:
        return None, []
    modes = mimo._modes(project[name])
    if not (modes > 0.0).any():
        return None, [f'{name} has no elastic mode, none at {mimo.RIGID_BELOW:g} Hz or over']
    measured = getattr(project[name], 'source', None) == HARDWARE
    return cm.Elastic(float(modes[modes > 0.0].min()), 'measured' if measured else 'model'), []


# ---- the gauges and the targets -----------------------------------------------------------------


class _Layout(NamedTuple):
    """The gauges of a region and what is asked for: every channel of the region, the targets, what
    each route gives (`by_rigid` None with `no_rigid` why), the gauges the rigid one reads, the
    reference point, and what is said."""

    channels: list[str]
    targets: list[str]
    by_direct: cm.Reached
    by_rigid: cm.Reached | None
    no_rigid: str
    placed: list[str]
    point: list[float] | None
    notes: list[str]


def _points_of(held: Component, target: str) -> tuple[list[dict[str, Any]], list[str]]:
    """(the component's points at a node, what is said of the others)."""
    points = [*(held.interface if target in ('interface_points', 'points') else ()),
              *(held.responses if target in ('response_points', 'points') else ())]
    if not points:
        raise bad_request('the component has no response points: add them, or ask for its interface',
                          of_param('target', 'component'))
    nodes = list({(each['geometry'], each['node']): each for each in points if 'node' in each}
                 .values())
    typed = [each['label'] for each in points if 'node' not in each]
    if not nodes:
        raise bad_request('every point asked for is typed as a place, and a matrix names a channel '
                          'by its node: declare the points by node, or ask for the interface\'s '
                          'motions', of_param('target', 'component'))
    left = f'{first_few(typed, "points")} left out: typed as a place, and a matrix names a channel ' \
           'by its node'
    return nodes, [left] if typed else []


def _why_not_placed(project: Any, held: Component, params: Mapping[str, Any],
                    nodes: Sequence[Mapping[str, Any]]) -> str:
    """Why nothing can be said of where the gauges and the points are; '' where it can."""
    if not params['geometry']:
        return 'name the geometry the gauges are on'
    if not project[params['geometry']].units_defined:
        return f'{params["geometry"]} has no declared length unit; declare it first'
    about = held.interface if held.reference is None else []
    if not _in_meters(project, [*about, *nodes]):
        return 'the geometry of the component\'s points has no declared length unit; declare it first'
    if held.reference is None and not held.interface:
        return 'the component has no reference point and no interface points to take the center of'
    return ''


def _layout(project: Any, params: Mapping[str, Any]) -> _Layout:
    """What every route gives for these gauges and this component."""
    from hertzforge.drawing.viz.geometry import dof_arrow_vectors

    held: Component = project[params['component']]
    channels, nodes, notes = list(project[params['region']].channels), [], []
    if params['target'] == 'interface':
        kind, targets = 'interface', list(tc.MOTIONS)
    else:
        kind = 'points'
        nodes, notes = _points_of(held, params['target'])
        targets = [f'{each["node"]}{axis}+' for each in nodes for axis in 'XYZ']
        if len(set(targets)) < len(targets):
            raise refused('two of the points are nodes of one number in two geometries, and a '
                          'matrix could not tell them apart', detail=of_param('component'))
    by_direct = cm.direct(channels, targets)
    why = _why_not_placed(project, held, params, nodes)
    if why:
        return _Layout(channels, targets, by_direct, None, why, [], None, notes)
    # the reader refuses a rotational gauge and one its geometry does not place: those are left out
    placed = [dof for dof, hit in zip(channels, dof_arrow_vectors(
        project[params['geometry']], channels), strict=True)
        if hit is not None and 'R' not in dof.upper()]
    lost = [each for each in channels if each not in placed]
    if not placed:
        return _Layout(channels, targets, by_direct, None,
                       f'{params["geometry"]} places no gauge of the region', [], None, notes)
    if lost:
        notes.append(f'the rigid body is fitted without {first_few(lost)}, which '
                     f'{params["geometry"]} does not place as '
                     + ('a gauge in one direction' if len(lost) == 1 else 'gauges in one direction'))
    at = held.reference_point(project)
    typed = ', '.join(repr(float(each)) for each in at)
    gauges = mimo._geometry(project, params['geometry'], placed, typed)
    points = None
    if kind == 'points':
        sensors = [sensor for each in nodes for sensor in mimo._geometry(
            project, each['geometry'], [f'{each["node"]}{axis}+' for axis in 'XYZ'], typed).sensors]
        points = tc.RigidGeometry(tuple(sensors), gauges.reference_point, gauges.sensor_unit,
                                  gauges.length_unit)
        others = sorted({each['geometry'] for each in nodes} - {params['geometry']})
        if others:
            notes.append(f'the points are of {", ".join(others)}, whose coordinates are taken to be '
                         f'those of {params["geometry"]}')
    center = np.mean([place_of(each, project) for each in held.interface], axis=0) \
        if held.interface and _in_meters(project, held.interface) else None
    return _Layout(channels, targets, by_direct, cm.rigid(gauges, targets, points, center), '',
                   placed, [float(each) for each in at], notes)


def _made(project: Any, params: Mapping[str, Any], layout: _Layout, bands: list[dict[str, Any]],
          elastic: cm.Elastic | None) -> cm.ComponentMap:
    """The map of these bands, with every target all of them reach."""
    whole = {'direct': (layout.by_direct, layout.channels), 'rigid': (layout.by_rigid, layout.placed)}
    if layout.by_rigid is None and any(each['route'] == 'rigid' for each in bands):
        raise Needs(f'a rigid band needs where the gauges are: {layout.no_rigid}', 'geometry')
    reached = [cm.stated(each['stated'], layout.targets) if each['route'] == 'stated' else
               whole[each['route']][0] for each in bands]
    kept, left = cm.across([((each['low'], each['high']), one) for each, one in
                            zip(bands, reached, strict=True)], layout.targets)
    if not kept:
        raise Needs('no target is reached in every band: '
                    + '; '.join(dict.fromkeys(left.values())), 'bands', 'region')
    read: set[str] = set()
    for each, one in zip(bands, reached, strict=True):
        read |= {term['channel'] for term in each['stated'] if 'channel' in term}
        if each['route'] == 'rigid':
            read |= set(layout.placed)
        elif each['route'] == 'direct':
            read |= {layout.channels[k] for k in np.flatnonzero(one.matrix[kept].any(axis=0))}
    strange = sorted(read - set(layout.channels))
    if strange:
        raise Needs(f'{first_few(strange)} is not a gauge of {params["region"]}, so its level '
                    'cannot be read', 'bands', 'region')
    inputs = [each for each in layout.channels if each in read]
    who = _who_chose(params, ('component', 'region', 'geometry', 'target', 'bands', 'first_mode',
                              'shapes', 'basis'))
    held = []
    for each, one in zip(bands, reached, strict=True):
        band = {**each, 'chosen': who['bands'], 'conditions': one.conditions}
        if each['route'] != 'stated':
            of = whole[each['route']][1]
            matrix = np.zeros((len(kept), len(inputs)))
            for column, name in enumerate(of):
                if name in inputs:
                    matrix[:, inputs.index(name)] = one.matrix[kept, column]
            band['matrix'] = matrix
        held.append(band)
    roles = ('component', 'region', 'geometry', 'shapes')
    rigid = any(each['route'] == 'rigid' for each in bands)
    return cm.ComponentMap(
        'interface' if params['target'] == 'interface' else 'points', inputs,
        [layout.targets[k] for k in kept], held,
        made_from=[{'as': role, 'name': params[role], 'sha256': content_hash(project[params[role]])}
                   for role in roles if params[role]],
        reference_point=layout.point if rigid or params['target'] == 'interface' else None,
        left_out=left, elastic=elastic, chosen=who)


# ---- how it is shown ----------------------------------------------------------------------------


def _route_table(layout: _Layout, elastic: cm.Elastic | None) -> dict:
    """The routes there are for these gauges, before one is chosen."""
    rows = []
    for each in cm.routes(layout.targets, layout.by_direct, layout.by_rigid, layout.no_rigid,
                          elastic):
        runs = ('Yes' if not each.why else f'In part: {each.why}') if each.runs else \
            f'No: {each.why}'
        rows.append([cm.ROUTES[each.route], runs, ', '.join(each.reaches), each.holds, each.error])
    return v.table('Routes', ('Route', 'Can Run', 'What It Reaches', 'Band It Holds Over',
                              'What Is Known of Its Error'), rows)


def _band_table(made: cm.ComponentMap) -> dict:
    rows = []
    for each in made.bands:
        past = made.past(each)
        rests = past[0].upper() + past[1:] if past else ('Within the band suggested' if each['route'] == 'rigid' else
                                    each['basis'] or 'The gauge itself')
        span = cm.span_said(each['low'], each['high'])
        rows.append([span[0].upper() + span[1:], cm.ROUTES[each['route']],
                     ' and '.join(map(cm.term_said, each['stated'])), rests])
    return v.table('Bands', ('Band', 'Route', 'Level Stated', 'What It Rests On'), rows)


def _map_rows(made: cm.ComponentMap) -> list[dict]:
    """A map in rows: what it gives, from what, and what is not in it."""
    point = made.reference_point
    return [
        v.row('Gives', ', '.join(made.targets), None, 'info'),
        v.row('From', ', '.join(made.inputs) or 'No gauge: every band is stated', None, 'info'),
        *([v.row('Reference point', ', '.join(
            f'{axis} {each:g} m' for axis, each in zip('XYZ', point, strict=True)), None, 'info')]
          if point else ()),
        v.row('First elastic mode', 'Not known' if made.elastic is None else
              made.elastic.describe(), None, 'info' if made.elastic else 'warn'),
        *(v.row(f'Left out: {target}', why, None, 'warn') for target, why in made.left_out.items()),
        *(v.row('Past the band suggested' if made.elastic else 'Not judged',
                f'{cm.span_said(each["low"], each["high"])}: {said}', None, 'warn')
          for each in made.bands if (said := made.past(each)))]


def make_component_map(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.make_component_map`: the routes for these gauges and, with bands typed, the map."""
    agent = acting.agent()
    bands = _band_lines(params['bands'])
    if agent is not None and (params['basis'].strip() or any(
            each['route'] == 'stated' for each in bands)):
        raise refused('a stated level and its basis are a person\'s judgement; agent '
                      f'"{agent}" may not state them. Leave that band out, or ask a person to make '
                      'the map', 'person_only', of_param('bands', 'basis'))
    with core_refusals():
        elastic, notes = _elastic(project, params)
        layout = _layout(project, params)
        table = _route_table(layout, elastic)
        notes = [*notes, *layout.notes]
        if not bands:
            if params['keep']:
                raise Needs('say which route reaches each band, such as "rigid" for every line or '
                            '"20-60: rigid"', 'bands')
            return [table, *([v.reading('Notes', v.notes(notes, 'warn'))] if notes else ())]
        _with_basis(bands, params['basis'])
        made = _made(project, params, layout, bands, elastic)
        name = text(params['name']).strip() or f'{params["component"]} from {params["region"]}'
    rows = [*v.notes(notes, 'warn')]
    if params['keep']:
        name = project.add(name, made)
        rows.insert(0, v.row('Added', name, None, 'info'))
    return [table, _band_table(made), v.reading(name, [*rows, *_map_rows(made)])]


# ---- applying it --------------------------------------------------------------------------------


class _Mapped(NamedTuple):
    """One matrix taken to the component: the object `made`, how it is drawn, and what is said."""

    name: str
    made: Any
    shown: rm.ReferenceMatrix
    reached: str
    routes: dict[str, Any]
    notes: list[str]


def _refuse_not_a_matrix(project: Any, name: str) -> None:
    """Refuse what this step does not take yet, in words."""
    from hertzforge.core.data import Psd, Specification

    if name not in project:
        raise refused(f'the project has no object {name!r} to map', detail=of_param('source'))
    if not isinstance(project[name], (Psd, Specification)):
        raise refused(f'{name} is not a spectral density matrix. A time history or a set of tones '
                      'is not mapped to a component yet: compute its cross-spectral matrix and map '
                      'that', detail=of_param('source'))


def _map_one(project: Any, held: cm.ComponentMap, map_name: str, name: str) -> _Mapped:
    """One matrix through the map (`ComponentMap.apply`), at the lines the data fills."""
    f, dofs, matrix, notes = mimo._field(project, name)
    missing = [each for each in held.inputs if each not in dofs]
    if missing:
        raise Needs(f'{name} does not have {first_few(missing)}, which {map_name} reads', 'source')
    f, matrix = mimo._filled(f, matrix, band_ends.ends_of(project, name).band)
    at = [dofs.index(each) for each in held.inputs]
    out = held.apply(f, matrix[:, at][:, :, at] * si_factor(mimo.UNITS['acceleration']) ** 2)
    if out.frequency.size < 2:
        raise Needs(f'{map_name} holds {count_of(out.frequency.size, "line")} of {name}: its bands '
                    f'are {", ".join(cm.span_said(x["low"], x["high"]) for x in held.bands)}', 'map')
    first, top = float(out.frequency[0]), float(out.frequency[-1])
    here = [each for k, each in enumerate(held.bands) if (out.band == k).any()]
    reached = held.reached(top, first)
    notes += out.notes + [f'{cm.span_said(each["low"], each["high"])}: {held.past(each, top)}'
                          for each in here if held.past(each, top)]
    made = mimo._marked(project, mimo._object_like(
        project[name], out.frequency, out.density, held.targets,
        f'{name} at the component by {map_name}', mimo._label(project, [name])), [name],
        reached=reached, check=_NOT_CHECKED if reached else '')
    averages = mimo._averages_of(project[name], 'acceleration')
    if averages is None:
        notes.append(f'{name} does not say how many averages it is worth, so the mapped matrix '
                     'does not either')
    elif any(each['route'] != 'stated' for each in here):
        made.statistical_dof = np.full(made.num_records, 2.0 * averages)
        notes.append(f'{averages:.4g} averages, inherited from {name}: they stand for the '
                     'measurement\'s scatter and not for the map\'s error'
                     + (', nor for a stated level' if 'stated' in reached else ''))
    turned = [cm.quantity_of(each) != 'acceleration' for each in held.targets]
    scale = np.array([1.0 if each else si_factor('g') for each in turned])
    shown = rm.ReferenceMatrix(
        out.frequency, out.density / np.outer(scale, scale), tuple(held.targets),
        tuple('rad/s**2' if each else 'g' for each in turned), 'levels', 'mapped', {})
    return _Mapped(name, made, shown, reached, {
        cm.span_said(each['low'], each['high']): {
            'route': each['route'], **({'stated': [cm.term_said(x) for x in each['stated']],
                                        'basis': each['basis']} if each['route'] == 'stated' else {}),
            **({'past_the_band_suggested': held.past(each, top)} if held.past(each, top) else {})}
        for each in here}, notes)


def _changed(project: Any, held: cm.ComponentMap, map_name: str) -> list[str]:
    """What the map was made from that is not in the project as it was."""
    return [f'{each["name"]} ' + ('is not in the project any more'
                                  if each['name'] not in project else 'has changed')
            + f' since {map_name} was made from it, and the map is used as it was made'
            for each in held.made_from if each['name'] not in project
            or content_hash(project[each['name']]) != each['sha256']]


def map_to_component(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.map_to_component`: measured matrices taken from a region's gauges to the component
    by a map made before. Every matrix named is mapped alike, in one step, or none is."""
    names = mimo._named_once([params['source'], *mimo._lines(params.get('more') or '')])
    for name in names:
        _refuse_not_a_matrix(project, name)
    map_name = params['map']
    held: cm.ComponentMap = project[map_name]
    with core_refusals():
        # a level an agent's import says a person stated is nobody's until a person confirms it
        refuse_waiting(map_name, held)
    with step_of(project, APPLY, params, 'reduce',
                 {'source': names[:1], 'more': names[1:], 'map': [map_name]}) as step:
        with core_refusals():
            mimo._room(project, names, 'Mapping', (7.0, 2.7), len(held.targets))
            mapped = []
            for name in names:
                try:
                    mapped.append(_map_one(project, held, map_name, name))
                except ValueError as error:
                    if len(names) == 1:
                        raise
                    raise ValueError(f'{name}: {error}. No matrix was mapped') from None
        shared = band_ends.shared(project, names)[1]
        findings = [mimo._finding('derived_before_mapping', name, effect=_MAP_FIRST)
                    for name in names if mimo._is_reference(project[name])]
        place = f'at {(held.read("component") or {"name": "the Component"})["name"]}'
        since = _changed(project, held, map_name)
        added = []
        for k, each in enumerate(mapped):
            added.append(mimo._added(project, after(each.name, place), each.made, each.name))
            step.produced.append(added[-1])
            step.of[added[-1]] = [each.name, map_name]
            mimo._quality(step, [*(shared if not k else []),
                                 *(x for x in findings if x.record_name == each.name)],
                          list(dict.fromkeys([*since, *each.notes])), each.name,
                          route_of_each_band=each.routes)
        if len(names) == 1:
            step.of.clear()                     # all that was read
        reached = list(dict.fromkeys(each.reached for each in mapped if each.reached))
        if reached:
            step.models.append(map_name)
        step.note = (f'a prediction and not a measurement: {"; ".join(reached)}' if reached else
                     'the gauges\' own values: every band is direct')
    title = added[0] if len(added) == 1 else f'{len(added)} matrices at the component'
    rows = [*(row for each in added for row in mimo._made_row(project, each, [*names, map_name])),
            *(v.row('Rests on' + ('' if len(mapped) == 1 else f', {each.name}'),
                    f'a prediction and not a measurement: {each.reached}' if each.reached else
                    'the gauges\' own values: every band is direct', None,
                    'warn' if each.reached else 'info') for each in mapped),
            *_map_rows(held)]
    plots = mimo.matrix_views(added[0], mapped[0].shown)
    for name, each in list(zip(added, mapped, strict=True))[1:]:
        plots += mimo.matrix_views(name, each.shown)[:1]
    notes = [*since, *(note if len(mapped) == 1 or each.name in note else f'{each.name}: {note}'
                       for each in mapped for note in each.notes)]
    return [v.reading(title, rows), _band_table(held),
            *mimo._said([*shared, *findings], notes), *plots]


OPERATIONS = all_whole((
    Operation(
        id=MAKE, title='Make Map to Component', workspace='specify',
        summary='How a component\'s motions are reached from the gauges of a region, a route for '
                'each band: a gauge that is there (direct), the gauges and the interface moving as '
                'one rigid body (rigid), or a level or factor a person states with its basis '
                '(stated). It shows first what each route can do for these gauges. The rigid body '
                f'is suggested up to {cm.HOLDS_KNOWN:.2f} of the first elastic mode where that was '
                f'measured or typed by a person, and {cm.HOLDS_MODEL:.2f} where it is a model\'s '
                'that nobody has checked; both are from studies in simulation. A band past that is '
                'made all the same, and the map says how far past.',
        params=(NAME, COMPONENT, REGION, GEOMETRY, TARGET, BANDS, FIRST_MODE, SHAPES, BASIS, KEEP),
        outputs=('table', 'reading'), run=make_component_map, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id=APPLY, title='Map to Component', workspace='specify',
        summary='Measured matrices taken from the gauges to the component by a map made before, one '
                'for each matrix named. Do this before the reference is derived. What a rigid body '
                'or a stated level reached is a prediction and is marked so, with the route of each '
                'band; what a gauge at the target gave is that gauge\'s own.',
        params=(mimo.FIELD, mimo.MAPPED_WITH, MAP, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=map_to_component, previews=True,
        preview_reads=mimo.preview_reads),
))
