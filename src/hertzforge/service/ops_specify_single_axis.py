"""Derive Single-Axis Specifications: from the mapped records of a component's environment, what the
Random route needs to derive a test along X, along Y and along Z.

Each axis has an environment of its own, resting on the component's, with the same events and one
spectrum for each record. One environment for each axis, and not one with the axes side by side,
because every operation of the Random route reads all the sources of an event: a limit, a duration by
damage and Run All Stages would otherwise take the records of three axes for records of one.

Nothing here stops the work. What an axis rests on, what the way it was taken gives up, and what
testing one axis at a time leaves out are computed and said, before anything is made and in the step
that makes it."""

from __future__ import annotations

import contextvars
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from hertzforge.core import component_environment as ce
from hertzforge.core import single_axis as sa
from hertzforge.core import table_coordinates as tc
from hertzforge.core.canonical import text
from hertzforge.core.component import Component, place_of
from hertzforge.core.data import Psd
from hertzforge.core.environment import REACHED, content_hash, how_mapped
from hertzforge.core.ranges import hertz
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.tone_readout import density_label
from hertzforge.core.wording import Needs, count_of
from hertzforge.units import pretty_unit, si_factor

from . import acting, band_ends, display_units
from . import ops_specify_derive_component as dc
from . import ops_specify_mimo as mimo
from . import views as v
from . import waveform_axis as wa
from .descriptors import Operation, Option, Param
from .history_at_component import traces
from .made_names import after
from .ops_environment import INSIDE, _edited, _events, chosen_by, step_of
from .ops_specify_component import COMPONENT
from .ops_specify_map import _kind_of, _rigid_points
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

DERIVE, TAKE = 'project.derive_single_axis', ce.TAKING

NEW, AGAIN, STANDS, LEFT, CANNOT = 'Take', 'Take again', 'As it is', 'Left', 'Cannot be given'

SOURCE = Param('source', 'Matrix, time history or tones of the interface', 'enum',
               options_from='objects:psd|specification|time_history|sine_sweep_specification')
FROM = Param('environment', 'Environment of the component (or of one axis, to bring it up to date)',
             'enum', options_from='objects:environment')
AXES = Param('axes', 'Axes of the interface\'s reference frame ("X, Y, Z"; blank: all three, or the '
             'one of the environment)', 'string', default='')
AXIS = Param('axis', 'Axis', 'enum', options=tuple(Option(each, each) for each in sa.AXES))
WAY = Param('way', 'Way of taking the axis from a matrix', 'enum', default=sa.DEFAULT_WAY, options=tuple(
    Option(key, way.label + (' (the default, and not a finding)' if key == sa.DEFAULT_WAY else
                             ' (not available here)' if key == 'response' else ''),
           f'Keeps: {sa._lower(way.keeps)}. Gives up: {sa._lower(way.gives_up)}. In the simulated '
           f'study: {sa._lower(way.study)}.'
           + (f' It is {sa.RESPONSE_NEEDS}.' if key == 'response' else ''))
    for key, way in sa.WAYS.items()))
CROSS = Param('cross_axis', 'Motion along the other axes in the test', 'enum', default='limited',
              options=(Option('limited', 'Limited at the mapped level'), Option('free', 'Free')))
HISTORY_WAY = Param(
    'history_way', 'Way of taking the axis from a time history or tones (an envelope and an average are '
    'of spectra, and have no waveform)', 'enum', default=sa.DEFAULT_WAVEFORM_WAY, options=tuple(
        Option(key, way.label + (' (the default, and not a finding)'
                                 if key == sa.DEFAULT_WAVEFORM_WAY else ''),
               f'Keeps: {sa._lower(way.keeps)}. Gives up: {sa._lower(way.gives_up)}.'
               + (' A shock is enveloped over them by its response spectra; one waveform to play is one '
                  'of them.' if key == 'every_point' else ''))
        for key, way in sa.WAVEFORM_WAYS.items()))
POINT = Param('point', 'Interface point, by its name (for one interface point)', 'string', default='')
BY_MAP = Param('map', 'Map it came through (blank: none)', 'enum', default='',
               options_from='objects:component_map')
KEEP = Param('keep', 'Make them (else show them)', 'boolean', default=False)

_CHOICES = ('way', 'cross_axis')
#: the same of a time history or tones, kept only where there is one
_OF_WAVEFORMS = ('history_way', 'point')
#: who chose the way and how the other axes are held, for a step run for whoever chose them before
_CHOSEN: contextvars.ContextVar[dict[str, Any] | None] = contextvars.ContextVar(
    'axis_chosen', default=None)


# ---- one matrix, one axis -----------------------------------------------------------------------


def _interface(project: Any, component: str, name: str) -> tuple[sa.Interface, list[str]]:
    """(what a matrix says of a component's interface, in g, what is said of reading it)."""
    held: Component = project[component]
    data = project[name]
    if not ce.holds_interface(held, data):
        raise ValueError(f'{name} is no matrix of {component}\'s interface: it holds neither the '
                         'interface\'s motions nor channels at its points. Map the record to the '
                         'component first')
    turned = mimo.of_motions(data)
    dofs, matrix, notes = mimo._square(
        data, name, mimo.MOTIONS_OF_A_POINT if turned else 'acceleration')
    f = np.asarray(data.abscissa, dtype=float)
    f, matrix = mimo._filled(f[f > 0], matrix[f > 0], band_ends.ends_of(project, name).band)
    if f.size < 2:
        raise Needs(f'{name} has {count_of(f.size, "line")} its data fills, and a spectrum needs two: '
                    'name a matrix of a wider band', 'source')
    shape, said = shape_of(project, component, dofs, turned, f, matrix)
    return shape, [*notes, *said]


def shape_of(project: Any, component: str, dofs: list[str], turned: bool, f: np.ndarray,
             matrix: np.ndarray) -> tuple[sa.Interface, list[str]]:
    """(a component's interface by the channels `dofs`, its motions where `turned` and else channels at
    its points, what is said of a point passed over)."""
    held: Component = project[component]
    at = held.reference_point(project)
    points = {each['label']: place_of(each, project) - at for each in held.interface}
    if turned:
        return sa.Interface.from_motions(f, matrix, dofs, points), []
    nodes = [each for each in held.interface if 'node' in each]
    of = {f'{each["node"]}{axis}+': each['label'] for each in nodes for axis in sa.AXES}
    geometry = _rigid_points(project, nodes, at, dofs)
    here = [sensor.label for sensor in geometry.sensors]
    k = [dofs.index(each) for each in here]
    typed, notes = [each['label'] for each in held.interface if 'node' not in each], []
    if typed:
        notes.append(f'{first_few(typed, "points")} left out: typed as a place, and the record names '
                     'a channel by its node')
    return sa.Interface.from_points(f, matrix[:, k][:, :, k], geometry, [of[each] for each in here],
                                    points), notes


def _rigid_bands(project: Any, by: str) -> list[tuple[float, float]]:
    """The bands a rigid-body route of the map reached."""
    return [(each['low'], np.inf if each['high'] is None else each['high'])
            for each in (project[by].bands if by else ()) if each['route'] == 'rigid']


def _left_out(project: Any, held: sa.Interface, by: str) -> tuple[list[sa.LeftOut], bool]:
    rigid = [] if held.computed_points else _rigid_bands(project, by)
    return sa.left_out(held, rigid), bool(rigid)


def _others(held: sa.Interface, axis: str, way: str) -> tuple[dict[str, np.ndarray], list[str]]:
    """({other axis: its mapped level taken the same way}, why one has none). The levels of a zone
    are the highest of its points."""
    out, notes = {}, []
    for other in sa.AXES:
        if other == axis:
            continue
        try:
            out[other] = np.max(list(held.level(other, way).values()), axis=0)
        except ValueError as error:
            notes.append(f'no mapped level along {other}: {error}')
    return out, notes


@dataclass(frozen=True)
class _Taken:
    made: Psd
    lines: dict[str, np.ndarray]
    findings: list[SpecifyFinding]
    notes: list[str]
    ceilings: dict[str, float]


def _take_one(project: Any, component: str, name: str, by: str, axis: str, way: str, cross: str
              ) -> _Taken:
    """One axis of one matrix, one way."""
    held, notes = _interface(project, component, name)
    lines = held.level(axis, way)
    f, data, chosen = held.frequencies, project[name], sa.WAYS[way]
    made = Psd(f, np.array(list(lines.values())) * si_factor('g') ** 2,
               response_dof=[f'{axis}+'] * len(lines), ordinate_dim='acceleration**2/frequency',
               comment=[f'{name} along {axis}: {chosen.line}'
                        + (f', {each}' if way == 'zone' else '') for each in lines])
    made.interpolation = 'bin'
    made.source = mimo._label(project, [name])
    computed = held.computed_points and way != 'reference_point' and not how_mapped(data)
    made = mimo._marked(project, made, [name], reached=(
        f'{REACHED}the interface\'s six motions taken as a rigid body '
        f'{hertz(float(f[0]), float(f[-1]))}' if computed else ''))
    averages = mimo._averages_of(data, 'acceleration')
    if averages is not None:
        made.statistical_dof = np.full(made.num_records, 2.0 * averages)
        notes.append(f'{averages:.4g} averages, inherited from {name}')
    bands, rigid = _left_out(project, held, by)
    others, lost = _others(held, axis, way)
    along = np.max(list(lines.values()), axis=0)
    found = [*sa.findings(held, bands, name, axis, way, rigid, averages),
             sa.cross_finding(name, axis, cross, sa.cross_axis(f, along, others))]
    return _Taken(made, lines, found, notes + lost,
                  {each: mimo.rms(f, level) for each, level in others.items()}
                  if cross == 'limited' else {})


def take_axis(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.take_axis`: the spectrum of one axis of a component's interface, one way, from one
    matrix of its motion."""
    name, component, by = params['source'], params['component'], params['map']
    axis, way, cross = params['axis'], params['way'], params['cross_axis']
    wave = ce.is_waveform(project[name])
    unread = _unread(params, wave)
    with core_refusals():
        text(params['point'])                   # the step keeps it, used or not
    history_way, point = _waveform_way(project, component, params) if wave else ('', '')
    places = list(dict.fromkeys(each['geometry'] for each in project[component].interface
                                if each.get('geometry') in project))
    with step_of(project, TAKE, params, 'reduce', {
            'source': [name], 'component': [component], 'map': [by] if by else [],
            'geometry': places}) as step:
        if wave:
            return _take_waveform(project, params, step, history_way, point, unread)
        with core_refusals():
            mimo._room(project, [name], 'Taking an axis of', (4.0, 1.0))
            taken = _take_one(project, component, name, by, axis, way, cross)
            taken.notes.extend(unread)
        added = mimo._added(project, after(name, f'along {axis}'), taken.made, name)
        step.produced.append(added)
        step.of[added] = [name]
        step.chosen = dict(_CHOSEN.get() or {})
        states = tc.motion_states(None, **{
            each: 'specified' if each == axis else cross if each in sa.AXES else 'free'
            for each in tc.MOTIONS})
        mimo._quality(step, taken.findings, taken.notes, name, axis=axis, way=sa.WAYS[way].label,
                      control_strategy=sa.WAYS[way].control,
                      limited=[each for each in tc.MOTIONS if states[each] == 'limited'],
                      free=[each for each in tc.MOTIONS if states[each] == 'free'],
                      ceilings={each: {'rms': level * si_factor('g')}
                                for each, level in taken.ceilings.items()})
        step.note = f'{axis} is {sa.WAYS[way].line}; {sa.WAYS[way].control}'
    return [v.reading(added, [
        *mimo._made_row(project, added, [name]), *mimo._rests_on(project, [name]),
        v.row('Way', sa.WAYS[way].label, None, 'info'),
        v.row('Control', sa.WAYS[way].control, None, 'info'), *_ceiling_rows(taken.ceilings)]),
        *mimo._said(taken.findings, taken.notes), _drawn(added, taken)]


def _unread(params: Any, wave: bool) -> list[str]:
    """What was typed for the other sort of record than this one, in words."""
    given = getattr(params, 'given', None) or ()
    other = _CHOICES if wave else _OF_WAVEFORMS
    # a point typed with a way that takes none is said by `unused_params`
    typed = [each for each in other if each in given and params[each]
             and (each != 'point' or params['history_way'] == 'point')]
    said = ('a time history or tones are taken by the way of a waveform' if wave else
            'a matrix is taken by the way of a matrix')
    called = {'way': 'the way of a matrix', 'cross_axis': 'the motion along the other axes',
              'history_way': 'the way of a waveform', 'point': 'the interface point'}
    return [f'{called[each]} is not used: {said}' for each in typed]


def _waveform_way(project: Any, component: str, params: Mapping[str, Any]) -> tuple[str, str]:
    """(the way a waveform is taken, the point it names), refused where the point is none."""
    way = params['history_way']
    with core_refusals():
        point = text(params['point']).strip()
    if way != 'point':
        return way, ''
    labels = [each['label'] for each in project[component].interface]
    if point not in labels:
        raise refused((f'{point} is no interface point of {component}' if point else
                       'name the interface point to take the axis from') + (
            f': it has {first_few(labels, "points")}' if labels else
            ', which has none: declare them, or take the reference point'), detail=of_param('point'))
    return way, point


def _take_waveform(project: Any, params: Mapping[str, Any], step: Any, way: str, point: str,
                   unread: Sequence[str]) -> list[dict]:
    """The step for a time history or tones."""
    name, axis = params['source'], params['axis']
    chosen = sa.WAVEFORM_WAYS[way]
    with core_refusals():
        taken = wa.take(project, params['component'], wa.read(project, params['component'], name), axis,
                        way, point, _kind_of(project, params))
    added = mimo._added(project, after(name, f'along {axis}'), taken.made, name)
    step.produced.append(added)
    step.of[added] = [name]
    step.chosen = dict(_CHOSEN.get() or {})
    notes = [*taken.notes, *unread]
    over = [each.as_dict() for each in taken.strongest]
    mimo._quality(step, taken.findings, notes, name, axis=axis, way=chosen.label,
                  control_strategy=chosen.control, **({'strongest_tones': over} if over else {}))
    step.note = f'{axis} is {chosen.line}{f", {point}" if point else ""}; {chosen.control}'
    unit, scale = display_units.words_in('acceleration')
    return [v.reading(added, [
        *mimo._made_row(project, added, [name]), *mimo._rests_on(project, [name]),
        v.row('Way', chosen.label, None, 'info'), v.row('Control', chosen.control, None, 'info'),
        *(v.row(f'Largest at {dof}', scale * most, unit, 'info') for dof, most in wa.largest(taken))]),
        *mimo._said(taken.findings, notes), *wa.strongest_table(over),
        *([traces(added, taken.made)] if ce.is_history(taken.made) else [])]


def _ceiling_rows(ceilings: Mapping[str, float]) -> list[dict]:
    return [v.row(f'Ceiling along {axis}', float(level), 'g', 'info')
            for axis, level in ceilings.items()]


def _drawn(title: str, taken: _Taken) -> dict:
    f = np.asarray(taken.made.abscissa, dtype=float)
    return v.spectrum(title, mimo.FREQUENCY, v.axis('Level', density_label(pretty_unit('g')), 'log'), [
        v.drawable(each, 'reference', f, level, positive=True, x_above_zero=True)
        for each, level in taken.lines.items()], link='frequency')


# ---- what is asked ------------------------------------------------------------------------------


@dataclass
class _Axis:
    """One axis asked for: the environment there is of it or '', how it is taken, who chose that,
    and what is done with each record."""

    axis: str
    own: str
    values: dict[str, str]
    chosen: dict[str, Any]
    lines: list[dc._Line]
    said: list[str]


def _below(project: Any, params: Mapping[str, Any]) -> tuple[str, list[str]]:
    """(the component's environment, the axes asked for)."""
    named = params['environment']
    rests = project[named].rests_on
    if rests is None:
        raise refused(f'{named} is no component\'s environment, and an axis is one of a component\'s '
                      'interface: make its environment from this one and a map with Derive for a '
                      'Component, then run this on that', detail=of_param('environment'))
    with core_refusals():
        asked = text(params['axes']).replace(',', ' ').upper().split()
    strange = [each for each in asked if each not in sa.AXES]
    if strange:
        raise bad_request(f'{", ".join(strange)}: not an axis; type X, Y or Z, or several with '
                          'commas between', of_param('axes'))
    below = named
    if 'axis' in rests:
        below, asked = rests['environment'], asked or [rests['axis']['axis']]
    for each in (below, rests['component']['name']):
        if each not in project:
            raise refused(f'{named} rests on {each}, which is not in the project: import it again '
                          'under that name', detail=of_param('environment'))
    if project[below].rests_on is None:
        raise refused(f'{below}, which {named} rests on, is no component\'s environment now',
                      detail=of_param('environment'))
    return below, [each for each in sa.AXES if each in asked] or list(sa.AXES)


def _values(project: Any, own: str, params: Any, waves: bool = False
            ) -> tuple[dict[str, str], dict[str, Any], list[str]]:
    """(the way and the hold of the other axes, who chose each, what is said of one kept). What the
    environment there is was made with stands where nobody asks for another; an agent leaves what a
    person chose."""
    keys = (*_CHOICES, *(_OF_WAVEFORMS if waves else ()))
    values = {key: params[key] for key in keys}
    chosen, said = chosen_by(keys, params.given), []
    if own:
        held = project[own].rests_on['axis']
        for key in keys:
            if key not in held:                 # its first waveform came since it was made
                continue
            asked = chosen[key]['by'] != 'default'
            persons = acting.agent() is not None and held['chosen'][key]['by'] == 'person'
            if asked and persons and values[key] != held[key]:
                said.append(f'{own} keeps {_label(key, held[key])}, which a person chose')
            if not asked or persons or values[key] == held[key]:
                values[key], chosen[key] = held[key], held['chosen'][key]
    return values, chosen, said


def _label(key: str, value: str) -> str:
    if key == 'point':
        return f'the point {value}' if value else 'no one point'
    param = {'way': WAY, 'cross_axis': CROSS, 'history_way': HISTORY_WAY}[key]
    return {option.value: option.label for option in param.options}[value]


def _map_of(source: Mapping[str, Any], project: Any) -> str:
    by = (source.get('mapped') or {}).get('map', '')
    return by if by in project else ''


def _planned(project: Any, below: str, axes: Sequence[str], params: Any) -> list[_Axis]:
    """What is done for each axis with every source of every event, before anything is."""
    component = project[below].rests_on['component']['name']
    there, read, out = ce.axes_of(project, below), {}, []
    waves = any(ce.is_waveform(project.get(source['object'])) for event in project[below].events
                for source in event['sources'])
    if waves:
        way, point = _waveform_way(project, component, params)
        params = params.with_values({**params, 'history_way': way, 'point': point})
    for axis in axes:
        own = there.get(axis, '')
        values, chosen, said = _values(project, own, params, waves)
        lines = []
        for event in project[below].events:
            mine_event = dc._own_event(project, own, event['name'])
            mine = ce.mapped_sources(project, own, mine_event) if mine_event else {}
            passed = ce.left_out(project, own, mine_event['name']) if mine_event else set()
            for source in event['sources']:
                name = source['object']
                if name not in read:
                    read[name] = _readable(project, component, source)
                lines.append(_line(project, own, event['name'], source, read[name], axis, values,
                                   mine.pop((name, ce.is_history(project.get(name))), None), passed,
                                   mine_event['name'] if mine_event else ''))
            lines += [dc._Line(event['name'], record, LEFT, product=source['object'],
                               why=f'It is no source of {event["name"]} any more, and '
                                   f'{source["object"]} stays: take it out with Remove Source if it '
                                   'is not to count')
                      for (record, _sort), source in mine.items()]
        out.append(_Axis(axis, own, values, chosen, lines, said))
    return out


def _readable(project: Any, component: str, source: Mapping[str, Any]
              ) -> sa.Interface | wa.Waveform | str:
    """The interface as a source of the component's event says it, or why it says nothing."""
    name = source['object']
    if name not in project:
        return 'It is not in the project: import it again under that name'
    if source['class'] in ('lab', 'table'):
        return f'It is a {source["class"]} source, and not a field record'
    try:
        with core_refusals():
            if ce.is_waveform(project[name]):
                return wa.read(project, component, name)
            return _interface(project, component, name)[0]
    except ProtocolError as error:
        return str(error)


def _line(project: Any, own: str, event: str, source: Mapping[str, Any],
          held: sa.Interface | wa.Waveform | str, axis: str, values: Mapping[str, str], mine: Mapping[str, Any] | None, passed: set[str],
          there: str) -> dc._Line:
    name = source['object']
    line = dc._Line(event, name, CANNOT, name, product=mine['object'] if mine else '')
    if isinstance(held, str):
        line.why = held
    else:
        line.route = how_mapped(project[name]) or dc._DIRECT
        try:
            if isinstance(held, wa.Waveform):
                held.along(axis, values['history_way'], values['point'])
            else:
                held.level(axis, values['way'])
        except ValueError as error:
            line.why = str(error)
    if mine is None:
        if name in passed:
            line.done, line.why = LEFT, ('It was taken, and somebody took it out: name it a source '
                                         'again to use it')
        elif not line.why:
            line.done = NEW
    else:
        step = ce.mapped_by(project, own, line.product)
        if step is None:
            line.done, line.why = LEFT, (f'{line.product} was changed since it was taken, by somebody '
                                         'or by a later step, and stays as it is')
        elif line.why:
            line.done, line.why = LEFT, f'{line.why}. {line.product} stays as it was taken'
        elif step.read('source')[0] == name and _stands(project, step, _of_sort(project, name, values)):
            line.done = STANDS
        elif step.record.frozen:
            line.done, line.why = LEFT, (
                f'{step.derivation} was issued as revision {step.record.revision}: start the next '
                'revision from it, then run this again')
        else:
            line.done = AGAIN
    if line.done in (NEW, AGAIN) and there and (why := dc._not_an_agents(project, own, there)):
        line.done, line.why = LEFT, why
    return line


def _of_sort(project: Any, name: str, values: Mapping[str, str]) -> dict[str, str]:
    """The choices a record is taken by: those of a matrix or those of a waveform."""
    keys = _OF_WAVEFORMS if ce.is_waveform(project[name]) else _CHOICES
    return {key: values[key] for key in keys}


def _stands(project: Any, by: ce.MappedBy, values: Mapping[str, str]) -> bool:
    """Whether a step read what there is now, and took the axis the way asked."""
    step = by.record.steps[by.step]
    names = {each['name']: by.record.aliases.get(each['name'], each['name']) for each in step['reads']}
    return all(names[each['name']] in project
               and content_hash(project[names[each['name']]]) == each['sha256']
               for each in step['reads']) and all(
        step['params'].get(key) == value for key, value in values.items())


def _none(axes: Sequence[_Axis], below: str) -> None:
    """Refuse where there is no number to give for any axis."""
    if any(line.done != CANNOT for each in axes for line in each.lines):
        return
    why = list(dict.fromkeys(f'{line.record} along {each.axis}: {line.why}'
                             for each in axes for line in each.lines))
    raise refused(f'no axis can be given from {below}. ' + (
        '; '.join(why[:6]) + (f'; and {count_of(len(why) - 6, "other")}' if len(why) > 6 else '')
        if why else 'Its events have no sources: map the field records to the component first'),
        detail=of_param('environment' if not why else 'way'))


# ---- how it is shown ----------------------------------------------------------------------------


def _ways(waves: bool = False) -> dict:
    return v.table('Ways of Taking an Axis', ('Way', 'Keeps', 'Gives Up', 'In the Simulated Study'), [
        [_label('way', key), way.keeps, way.gives_up
         + (f'. It is {sa.RESPONSE_NEEDS}' if key == 'response' else ''), way.study]
        for key, way in sa.WAYS.items()] + [
        [f'{way.label}, of a time history or tones', way.keeps, way.gives_up, way.study]
        for way in (sa.WAVEFORM_WAYS.values() if waves else ())])


def _waves(axes: Sequence[_Axis]) -> bool:
    """Whether an environment has a time history or tones."""
    return any('history_way' in each.values for each in axes)


def _records(axes: Sequence[_Axis]) -> dict:
    return v.table('Records', ('Axis', 'Event', 'Record', 'What Is Done', 'Route',
                               'Why, or What to Do'),
                   [[each.axis, line.event, line.record, line.done, line.route, line.why]
                    for each in axes for line in each.lines])


def _data(project: Any, below: str, axes: Sequence[_Axis]
          ) -> tuple[list[dict], list[SpecifyFinding]]:
    """The tables of what the records say, and the finding of each record and axis, computed and
    not kept."""
    component = project[below].rests_on['component']['name']
    listed = {source['object']: source for event in project[below].events
              for source in event['sources']}
    used = list(dict.fromkeys(line.record for each in axes for line in each.lines
                              if line.done in (NEW, AGAIN, STANDS)))
    needs, levels, left, cross, found, drawn = [], [], [], [], [], []
    signals, tones = [], []
    kinds = {source['object']: event['kind'] for event in project[below].events
             for source in event['sources']}
    for name in used:
        if ce.is_waveform(project[name]):
            wave = wa.read(project, component, name)
            own = [each for each in axes if any(
                line.record == name and line.done in (NEW, AGAIN, STANDS) for line in each.lines)]
            for each in own:
                got = wa.take(project, component, wave, each.axis, each.values['history_way'],
                              each.values['point'], kinds[name])
                found += got.findings
                unit, scale = display_units.words_in('acceleration')
                signals += [[name, each.axis, dof, f'{scale * most:.4g} {unit}']
                            for dof, most in wa.largest(got)]
                if each is own[0]:
                    tones += [one.as_dict() for one in got.strongest]
            continue
        held, _notes = _interface(project, component, name)
        by = _map_of(listed[name], project)
        bands, _rigid = _left_out(project, held, by)
        left += [[name, hertz(each.low, each.high), sa.percent(each.rotations),
                  'not known' if each.pair is None else
                  f'{each.coherence:.2g}, {each.pair[0]} and {each.pair[1]}',
                  'not known' if each.strongest_db is None else f'{each.strongest_db:.1f}',
                  sa.percent(each.not_rigid)] for each in bands]
        for each in axes:
            if not any(line.record == name and line.done in (NEW, AGAIN, STANDS)
                       for line in each.lines):
                continue
            rests, lacks = held.rests_on(each.axis), held.lacks(each.axis)
            needs.append([name, each.axis, ', '.join(
                motion if motion == each.axis else f'{motion} (longest arm {arm:.3g} m)'
                for motion, arm in rests.items()),
                f'Not {", ".join(lacks)}' if lacks else 'Yes',
                'Computed from the six motions, as one rigid body' if held.computed_points else
                'In the matrix'])
            by_way = {}
            for way in ('reference_point', 'envelope', 'average'):
                try:
                    (by_way[way],) = held.level(each.axis, way).values()
                except ValueError:
                    continue
            levels.append([name, each.axis, *(
                f'{mimo.rms(held.frequencies, by_way[way]):.4g}' if way in by_way else 'None'
                for way in ('reference_point', 'envelope', 'average'))])
            taken = _take_one(project, component, name, by, each.axis, each.values['way'],
                              each.values['cross_axis'])
            found += taken.findings
            others, _lost = _others(held, each.axis, each.values['way'])
            cross += [[name, each.axis, one.axis, hertz(one.low, one.high), sa.percent(one.ratio),
                       sa.percent(one.bound), 'Over it' if one.over else 'Under it']
                      for one in sa.cross_axis(held.frequencies, np.max(
                          list(taken.lines.values()), axis=0), others)]
            if name == used[0]:
                drawn.append(v.spectrum(
                    f'{name} along {each.axis}, by way', mimo.FREQUENCY,
                    v.axis('Level', density_label(pretty_unit('g')), 'log'),
                    [v.drawable(sa.WAYS[way].label, 'reference', held.frequencies, level,
                                positive=True, x_above_zero=True) for way, level in by_way.items()],
                    link='frequency'))
    return [
        v.table('What Each Axis Rests On', (
            'Record', 'Axis', 'Motions', 'Held', 'Motion of the Points'),
                needs),
        v.table('Levels by Way', ('Record', 'Axis', 'Reference Point [g]', 'Envelope [g]',
                                  'Average [g]'), levels),
        v.table('What One Axis at a Time Leaves Out', (
            'Record', 'Band', 'Points\' Motion by the Rotations', 'Coherence of Two Translations',
            'Strongest Direction Over the Largest Axis [dB]', 'Motion Not Rigid'), left),
        v.table(f'Cross-Axis Motion Beside {sa.CROSS_REFERENCE} (a Reference, Not a Rule)', (
            'Record', 'Tested', 'Along', 'Band', 'Mapped', 'Published', 'Beside It'), cross),
        *([v.table('Time Histories and Tones Along Each Axis', ('Record', 'Axis', 'At', 'Largest'), signals)]
          if signals else []), *wa.strongest_table(tones),
        *drawn], found


def _said_once(found: Sequence[SpecifyFinding]) -> list[str]:
    """The sentences for the sheet, each with the record it is of, once."""
    return list(dict.fromkeys(f'{each.record_name}: {each.details["sheet"]}' for each in found))


def _heading(project: Any, below: str, axes: Sequence[_Axis]) -> list[dict]:
    rests, out = project[below].rests_on, []
    for each in axes:
        way = each.values['way']
        who = each.chosen['way']['by']
        if 'history_way' in each.values:
            chose = each.chosen['history_way']['by']
            out.append(v.row(f'Histories and tones along {each.axis}', sa.WAVEFORM_WAYS[
                each.values['history_way']].label + (
                f', {each.values["point"]}' if each.values['point'] else '') + (
                ', the default and not a finding' if chose == 'default' else f', chosen by the {chose}'),
                None, 'info'))
        out += [v.row(f'Along {each.axis}', sa.WAYS[way].label + (
            ', the default and not a finding' if who == 'default' else f', chosen by the {who}'),
            None, 'info'),
            v.row(f'Control along {each.axis}', sa.WAYS[way].control, None, 'info'),
            v.row(f'Other axes in the test along {each.axis}',
                  _label('cross_axis', each.values['cross_axis']), None, 'info')]
    return [v.row('Rests on', below, None, 'info'),
            v.row('Component', rests['component']['name'], None, 'info'), *out]


def _counts(axes: Sequence[_Axis]) -> list[dict]:
    return [v.row(f'{done}, along {each.axis}', count_of(many, 'record'), None, status)
            for each in axes for done, status in ((NEW, 'info'), (AGAIN, 'info'), (STANDS, 'info'),
                                                  (LEFT, 'warn'), (CANNOT, 'warn'))
            if (many := sum(line.done == done for line in each.lines))]


def _named(below: str, axis: str) -> str:
    return f'{below} along {axis}'


def _behind(project: Any, below: str) -> list[str]:
    """What the component's environment is itself behind, in words."""
    said = list(dict.fromkeys(said for event in project[below].events
                              for said, _what in ce.since_mapped(project, project[below], event)))
    return [(f'{below} is itself behind ({"; ".join(said[:3])}{" and more" if len(said) > 3 else ""})'
            ' and is used as it is: bring it up to date, then run this again')] if said else []


# ---- making them --------------------------------------------------------------------------------


def _made(project: Any, below: str, each: _Axis) -> tuple[list[str], list[str]]:
    """Make one axis, or bring it up to date: (what was changed, what was left), in words."""
    rests: dict[str, Any] = project[below].rests_on
    component, new = rests['component']['name'], not each.own
    if new:
        title = project[below].title.strip()
        each.own = project.new_environment(_named(below, each.axis),
                                           f'{title} along {each.axis}' if title else '')
    else:
        dc._named_again(project, each.own)
    said = {'axis': each.axis, **each.values, 'chosen': each.chosen}
    now = {'component': {'name': component, 'sha256': content_hash(project[component])},
           'map': dict(rests['map'])}
    if project[each.own].rests_on != {'environment': below, **now, 'axis': said}:
        _edited(project, each.own, 'rest_on', below, now['component'], now['map'], said)
    done, left = dc._events_linked(project, below, each.own, f' along {each.axis}')
    token = _CHOSEN.set(each.chosen)
    try:
        for line in each.lines:
            there = dc._own_event(project, each.own, line.event)
            if line.done not in (NEW, AGAIN) or there is None:
                continue
            by = _map_of(project[below]._source(line.event, line.record), project)
            dc._placed(project, below, by, each.own, component, line, there['name'], TAKE, {
                'component': component, 'axis': each.axis, **_of_sort(project, line.matrix, each.values),
                **({'map': by} if by else {})})
    finally:
        _CHOSEN.reset(token)
    dc._said_only(project, each.own, below, [line for line in each.lines if line.done == STANDS])
    left += dc._weights_kept(project, each.own, below)
    if any(line.done == AGAIN for line in each.lines):
        ran, not_run = dc._brought(project, dc._later(project, each.own))
        done += [f'the later steps of {name} were run again' for name in ran]
        left += not_run
    return [] if new else done, left


def derive_single_axis(project: Any, params: Any) -> list[dict]:
    """`project.derive_single_axis`: for each axis asked for, an environment with one spectrum of
    each record, made or brought up to date; without `keep`, what that would do."""
    below, asked = _below(project, params)
    with core_refusals():
        axes = _planned(project, below, asked, params)
        _none(axes, below)
        can = [each for each in axes if any(line.done != CANNOT for line in each.lines)]
        tables, found = _data(project, below, can)
    warned = [said for each in axes for said in each.said] + _behind(project, below)
    sorts = {ce.is_waveform(project[line.record]) for each in can for line in each.lines
             if line.done != CANNOT and line.record in project}
    if len(sorts) == 1:                         # what the other sort is taken by is read by nothing
        warned += _unread(params, *sorts)
    sentences = _said_once(found)
    if not params['keep']:
        rows = [*(v.row('Would make' if not each.own else 'Brings up to date',
                        each.own or _named(below, each.axis), None, 'info') for each in can),
                *_heading(project, below, axes), *_counts(axes), *v.notes(warned, 'warn')]
        return [v.reading(f'Single-Axis Specifications from {below}', rows), _ways(_waves(axes)),
                _records(axes), *tables,
                v.reading('For the Specification Sheet', v.notes([sa.STUDY, *sentences]))]
    done, left, views, new = [], list(warned), [], {}
    with core_refusals():
        for each in can:
            new[each.axis] = not each.own
            changed, stays = _made(project, below, each)
            done += changed
            left += stays
            views.append(_events(project, each.own))
    together = ce.axes_of(project, below)
    rows = [*(v.row('Made' if new[each.axis] else 'Brought up to date', each.own, None, 'info')
              for each in can),
            v.row('Go together', ', '.join(together[axis] for axis in sa.AXES if axis in together),
                  None, 'info'),
            *_heading(project, below, axes), *_counts(axes),
            *(v.row('Changed', each, None, 'info') for each in dict.fromkeys(done)),
            *(v.row('Left', each, None, 'warn') for each in dict.fromkeys(left))]
    return [v.reading(f'Single-Axis Specifications from {below}', rows), _ways(_waves(axes)), _records(axes),
            *views, *tables, v.reading('For the Specification Sheet', v.notes([sa.STUDY, *sentences]))]


OPERATIONS = all_whole((
    Operation(
        id=DERIVE, title='Derive Single-Axis Specifications', workspace='specify',
        summary='From the mapped records of a component\'s environment, what a test along X, Y or Z is '
                'derived from: for each axis an environment of its own, with one spectrum of each '
                'record, which the Random stages take as they take any field spectrum, and one time history '
                'of each shock or replication, which their stages take the same way. The way an '
                'axis is taken from the interface is a choice, and the envelope over the interface '
                'points is the default and not a finding. What testing one axis at a time leaves out '
                'is shown by band before anything is made, and goes with each specification. Run '
                'again, it brings the axes up to date and leaves what a person did.',
        params=(FROM, AXES, WAY, CROSS, HISTORY_WAY, POINT, KEEP), outputs=('reading', 'table', 'spectrum'),
        run=derive_single_axis, previews=True, previews_in_place=True, commits='keep',
        edits_when=lambda params: params['keep']),
    Operation(
        id=TAKE, title='Take One Axis', workspace='specify',
        summary='One axis of a component\'s interface from one matrix of its motion, from a mapped time '
                'history or from mapped tones. Of a matrix it is the spectrum of '
                'the translation of the reference point, or the interface points\' envelope, average '
                'or every one of them for a limit over the points as one zone. Of a history or tones it is the '
                'motion itself, of the reference point, of one interface point or of every one as a record '
                'of its own. It says which motions '
                'of the interface a test along one axis leaves out. Derive Single-Axis '
                'Specifications runs it on every record of an environment.',
        params=(SOURCE, COMPONENT, AXIS, WAY, CROSS, HISTORY_WAY, POINT, BY_MAP, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=take_axis, previews=True,
        preview_reads=mimo.preview_reads),
))
