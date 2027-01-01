"""A map to a component held against a measurement, and one route against another
(`core.map_check`).

Check Map Against the Lab Test applies a map to a lab test's own matrix and compares what it gives
with what the lab measured at the component. The answer opens with a verdict in words, says what the
check rests on, and is held by the map. No outcome stops the map from being used: a miss is a look,
which goes with the map to every step that reads what it makes.

Compare Routes takes one matrix through every route that can run, and makes nothing."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import component_map as cm
from hertzforge.core import field_to_lab as ftl
from hertzforge.core import frf_map as fm
from hertzforge.core import map_check as mc
from hertzforge.core import table_coordinates as tc
from hertzforge.core.component import Component
from hertzforge.core.data import Psd, Specification
from hertzforge.core.drive_prediction import through
from hertzforge.core.environment import content_hash, marks_of
from hertzforge.core.specify_findings import first_few
from hertzforge.core.wording import NOT_WHERE_NO_GAUGE, Needs, count_of
from hertzforge.units import si_factor

from . import band_ends
from . import ops_specify_map as maps
from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Param
from .ops_environment import _edited, _who_chose
from .ops_specify_component import COMPONENT
from .ops_specify_map import (
    GEOMETRY,
    MAP,
    REGION,
    RULE,
    TARGET,
    _in_set,
    _points_of,
    _rigid_points,
)
from .protocol import core_refusals, of_param, refused
from .whole_steps import all_whole

CHECK_MAP, COMPARE = 'project.check_component_map', 'project.compare_component_routes'

LAB = Param('against', 'Lab test\'s matrix, at the gauges and at the component', 'enum',
            options_from='objects:psd|specification')
FITTED_ON = Param('fitted_on', 'Run the map was fitted on (blank: as the map says itself)',
                  'enum', default='', options_from='objects:psd|specification')
FIELD_RECORDS = Param('records', 'Field records of the event, to compare its level with (one to a '
                      'line)', 'string', default='', multiline=True)
SHAPES = Param('shapes', 'Mode shapes for the rigid body\'s reach (blank: the map\'s own)', 'enum',
               default='', options_from='objects:shape_set')
ALLOWED = replace(mimo.ALLOWED, label='Error a check point may have (this project\'s own default)',
                  default=ftl.TOLERANCE_DB, min=0.1)

ROUTE_SHAPES = Param('shapes', 'Mode shapes to try, a set to a line (blank: none)', 'string',
                     default='', multiline=True)
MODES = replace(mimo.NEAREST, label='Modes, nearest first (0: as Make Map to Component suggests)',
                required_when='')
WITHIN = replace(mimo.FACTOR, label='Factor (0: as Make Map to Component suggests)',
                 required_when='')
SPANS = Param('bands', 'Bands to compare over (blank: an octave at a time)', 'string', default='',
              reads='bands are in Hz')
APART = replace(ALLOWED, label='Difference two routes may have (this project\'s own default)')

#: what one run can and cannot do for a map made from it
_ONE_RUN = ('Fitting on one part of a run and checking on the rest needs its time history, and is '
            'not built: name a second run')
#: what a second run of the one set-up shows, and does not
_SAME_FORCES = ('Where both runs have the same force locations, that checks noise, conditioning and '
                'linearity, and not whether the map holds for forces the lab test never applied')


class _Matrix(NamedTuple):
    """A matrix as it is read here: its lines, its channels, and its density in SI."""

    f: np.ndarray
    dofs: list[str]
    s: np.ndarray
    notes: list[str]

    def at(self, names: Sequence[str]) -> np.ndarray:
        pick = [self.dofs.index(each) for each in names]
        return self.s[:, pick][:, :, pick]


def _read(project: Any, name: str, param: str) -> _Matrix:
    if name not in project:
        raise Needs(f'the project has no object {name!r}', param)
    if not isinstance(project[name], (Psd, Specification)):
        raise Needs(f'{name} is not a spectral density matrix: compute its cross-spectral matrix '
                    'first', param)
    f, dofs, matrix, notes = mimo._field(project, name)
    f, matrix = mimo._filled(f, matrix, band_ends.ends_of(project, name).band)
    if marks_of(project[name])['predicted'] or mimo._is_reference(project[name]):
        notes = [*notes, f'{name} is not a measurement, so what is held against it is not either']
    return _Matrix(f, dofs, matrix * si_factor(mimo.UNITS['acceleration']) ** 2, notes)


# ---- what the lab measured at the component -----------------------------------------------------


def _measured(project: Any, held: cm.ComponentMap, lab: _Matrix
              ) -> tuple[list[int], np.ndarray | None, list[str]]:
    """(which targets of the map the lab measured, its matrix at them, what is said of it). A
    target the map reads as a gauge is no check of it."""
    if held.kind == 'points':
        there = cm.direct(lab.dofs, held.targets)
        read = cm.direct(held.inputs, held.targets).missed
        points = [k for k, each in enumerate(held.targets)
                  if each not in there.missed and each in read]
        own = [each for each in held.targets if each not in there.missed and each not in read]
        said = [f'{first_few(own)} left out of the check: the map reads the gauge there'] if own \
            else []
        return points, through(there.matrix[points][None], lab.s) if points else None, said
    role = held.read('component')
    component = project.get(role['name']) if role else None
    if not isinstance(component, Component) or not any('node' in x for x in component.interface):
        return [], None, [('the interface has no point at a node of the component in the project, so '
                          'nothing measured there can be read')]
    nodes, said = _points_of(component, 'interface_points')
    dofs = [each for each in lab.dofs if each not in held.inputs]
    names = {str(each['node']) for each in nodes}
    if not any(each[:-2] in names for each in dofs):
        return [], None, said
    body = _rigid_points(project, nodes, held.reference_point or (0.0, 0.0, 0.0), dofs)
    fitted = cm.rigid(body, held.targets)
    points = [k for k, each in enumerate(held.targets) if each not in fitted.missed]
    labels = [each.label for each in body.sensors]
    said.append(f'the interface\'s motions measured are the rigid body fitted to {first_few(labels)}')
    if fitted.missed:
        said.append(f'{first_few(fitted.missed)} not checked: the points measured do not give it')
    return points, through(fitted.matrix[points][None], lab.at(labels)) if points else None, said


class _Beside(NamedTuple):
    """What a map gives at its check points from a lab test's own matrix, and what that test measured
    there: the lines (`given.frequency`), the targets `at` (none measured: `want` is zero) and what is
    said of it."""

    given: cm.Applied
    at: list[int]
    got: np.ndarray
    want: np.ndarray
    notes: list[str]


def _beside(project: Any, held: cm.ComponentMap, map_name: str, lab: _Matrix, lab_name: str) -> _Beside:
    missing = [each for each in held.inputs if each not in lab.dofs]
    if missing:
        raise Needs(f'{lab_name} does not have {first_few(missing)}, which {map_name} reads', 'against')
    given = held.apply(lab.f, lab.at(held.inputs))
    if given.frequency.size < 2:
        raise Needs(f'{map_name} holds {count_of(given.frequency.size, "line")} of {lab_name}', 'against')
    at, want, notes = _measured(project, held, lab)
    got = given.density[:, at][:, :, at]
    return _Beside(given, at, got, np.zeros_like(got) if want is None else want[given.kept], notes)


def levels_beside(project: Any, held: cm.ComponentMap, map_name: str, lab_name: str
                  ) -> tuple[np.ndarray, dict[str, tuple[np.ndarray, np.ndarray]]]:
    """(the lines, {check point: (the level the lab test measured, the level the map gives)}), in SI, as
    Check Map Against the Lab Test compares them."""
    each = _beside(project, held, map_name, _read(project, lab_name, 'against'), lab_name)
    return each.given.frequency, {held.targets[k]: (np.real(each.want[:, n, n]), np.real(each.got[:, n, n]))
                                  for n, k in enumerate(each.at)}


# ---- what the check rests on --------------------------------------------------------------------


def _object(project: Any, name: str) -> dict[str, str] | None:
    return {'name': name, 'sha256': content_hash(project[name])} if name else None


def _same(one: Mapping[str, str] | None, two: Mapping[str, str] | None) -> bool:
    """Whether two objects a map or a check names are one, by name or by content."""
    return bool(one and two and (one['name'] == two['name'] or one['sha256'] == two['sha256']))


def _runs_of(project: Any, held: cm.ComponentMap) -> set[str]:
    """The runs a map says its bands by FRFs, by responses and by the lab's gauges are from, and those
    behind its test shapes."""
    runs = {run for each in held.bands for run in each['conditions'].get('runs', ())}
    shapes = held.read('shapes')
    if shapes and shapes['name'] in project and any(
            each['route'] == 'modal' and each['conditions'].get('shapes_from') != 'model'
            for each in held.bands):
        runs |= set(maps._runs_behind(project, shapes['name'])) - {shapes['name']}
    return runs


def _made_from(project: Any, held: cm.ComponentMap) -> dict[str, str] | None:
    """The run a map by FRFs or by the lab's gauges was made from, as it says itself; None where it is
    by neither, or is by FRFs whose run nothing recorded."""
    for each in held.bands:
        on = each['conditions']
        if each['route'] not in maps._BY_LINES or on['read'] not in project:
            continue
        if each['route'] == 'lab' or on.get('from') == 'responses' or len(on['runs']) > 1:
            return _object(project, on['read'])
    return None


def _rests_on(project: Any, held: cm.ComponentMap, lab: Mapping[str, str],
              fitted: Mapping[str, str] | None) -> tuple[bool, bool, str]:
    """(checked on its own data, chosen on this check, what the check rests on in words). `fitted` is the
    run named as the one it was fitted on, or the one the map says it was made from."""
    modal = [each['conditions'] for each in held.bands if each['route'] == 'modal']
    by_lines = [each for each in held.bands if each['route'] in maps._BY_LINES]
    test = [each for each in modal if each.get('shapes_from') != 'model']
    of_lab = [each['conditions']['read'] for each in by_lines if each['route'] != 'predicted']
    chosen = _same(held.read('check'), lab) or any(
        role['as'] == 'record' and _same(role, lab) for role in held.made_from)
    left_out = _same(held.read('check'), lab) and any(
        (each.get('left_out_check') or {}).get('status', ftl.UNCHECKED) != ftl.UNCHECKED
        for each in modal)
    of_run = bool(_runs_of(project, held) & set(maps._runs_behind(project, lab['name'])))
    on_it = bool(modal or by_lines) and _same(fitted, lab)
    own = left_out or on_it or of_run
    said = []
    if on_it or of_run:
        said.append(f'The map was {"made from" if by_lines else "fitted on"} {lab["name"]}, or the run it is '
                    f'of, and checked on it too, so it was checked on its own data and that says little. '
                    f'{_ONE_RUN}')
    elif left_out:
        said.append(f'The map was checked on its own data: {lab["name"]} is also the matrix its '
                    f'modal bands were checked with by leaving gauges out. {_ONE_RUN}')
    elif fitted and (of_lab or not by_lines and modal):
        what = 'map was made from' if of_lab else 'map\'s shapes were fitted on'
        said.append(f'The {what} {fitted["name"]}, and the map was checked on {lab["name"]}. '
                    f'{_SAME_FORCES}')
    elif of_lab:
        said.append(f'Which run {of_lab[0]} was measured in is not recorded. If it was {lab["name"]}, '
                    f'this check says little: name the run it was. {_ONE_RUN}')
    elif test:
        said.append(f'Which run the map\'s shapes were fitted to is not recorded. If it was '
                    f'{lab["name"]}, this check says little: name the run it was. {_ONE_RUN}')
    else:
        said.append('The check points are points the map never saw')
    if own and (others := _other_runs(project, held, lab['name'])):
        said.append(f'{first_few(others)} also has the gauges and the component: check the map with that')
    if chosen:
        said.append('Chosen on this check: the same matrix was used to choose the map\'s routes, so '
                    'the check is not independent')
    return own, chosen, '. '.join(said)


def _other_runs(project: Any, held: cm.ComponentMap, lab: str) -> list[str]:
    """The other matrices of the project that could check a map: measured, at its gauges and at the
    component, and of no run that is behind the map or behind `lab`."""
    behind, out = _runs_of(project, held) | set(maps._runs_behind(project, lab)), []
    for name in maps._run_matrices(project, held.inputs):
        if behind & set(maps._runs_behind(project, name)):
            continue
        try:
            if _measured(project, held, _read(project, name, 'against'))[0]:
                out.append(name)
        except (Needs, ValueError):
            continue
    return out


# ---- the rigid body's reach ---------------------------------------------------------------------


def _rigid_reach(project: Any, held: cm.ComponentMap, lab: _Matrix, shapes_name: str
                 ) -> tuple[list[dict[str, Any]], list[str]]:
    """For each rigid band, how well the gauges fit a rigid body in the lab test and, by the shapes,
    how far the interface leaves the motion of that body; and what is said."""
    bands = [each for each in held.bands if each['route'] == 'rigid']
    if not bands:
        return [], []
    role, names = held.read('geometry'), bands[0]['conditions']['gauges']
    if role is None or role['name'] not in project:
        return [], [('the geometry the map was made with is not in the project, so the fit of the '
                    'gauges to a rigid body was not looked at')]
    typed = ', '.join(repr(each) for each in held.reference_point or (0.0, 0.0, 0.0))
    gauges = mimo._geometry(project, role['name'], names, typed)
    s = lab.at(names)
    by_shapes = _by_shapes(project, held, shapes_name, gauges)
    out = []
    for each in bands:
        low, high = each['low'], min(each['high'] or np.inf, float(lab.f[-1]))
        if low >= high:
            continue
        fit = mc.gauge_fit(lab.f, s, gauges, low, high)
        parts = [{'low': a, 'high': b, **(
            {'words': by_shapes} if isinstance(by_shapes, str) else mc.departure(
                gauges, by_shapes[0], *by_shapes[1:], lab.f, s, a, b))}
            for a, b in ([(low, high)] if isinstance(by_shapes, str) else
                         cm.octaves(max(low, float(lab.f[0])), high))]
        out.append({'low': low, 'high': high, 'gauges': fit, 'by_shapes': parts})
    return out, []


def _by_shapes(project: Any, held: cm.ComponentMap, name: str, gauges: tc.RigidGeometry) -> Any:
    """What `map_check.departure` reads of a shape set, or in words why nothing says how far the
    interface leaves the rigid motion of the gauges."""
    own = held.read('shapes')
    name = name or (own['name'] if own and own['name'] in project else '')
    alone = f'Only the fit at the gauges is known. {NOT_WHERE_NO_GAUGE}'
    if not name:
        return f'{alone} Name mode shapes of the structure to see how far the interface leaves it'
    role = held.read('component')
    component = project.get(role['name']) if role else None
    if not isinstance(component, Component) or not any('node' in x for x in component.interface):
        return f'{alone} The component has no interface point at a node for the shapes to be read at'
    nodes, _said = _points_of(component, 'interface_points')
    shapes, labels = project[name], [each.label for each in gauges.sensors]
    there = _in_set(shapes, [f'{each["node"]}{axis}+' for each in nodes for axis in 'XYZ'])
    if not there or len(_in_set(shapes, labels)) < len(labels):
        return f'{alone} {name} does not have ' + ('the interface points' if not there else
                                                   'every gauge the rigid body is fitted to')
    points = _rigid_points(project, nodes, gauges.reference_point, there)
    try:
        return (points, mimo._phi(shapes, name, labels),
                mimo._phi(shapes, name, [each.label for each in points.sensors]),
                mimo._modes(shapes))
    except ValueError as error:
        return f'{alone} {error}'


# ---- how it is shown ----------------------------------------------------------------------------


def _shown(value: float | None, form: str = '.2f') -> str:
    return '' if value is None else format(value, form)


def _tables(check: Mapping[str, Any]) -> list[dict]:
    """The check by band, by check point, by field record and by rigid band."""
    out = []
    if check['points']:
        out.append(v.table('By Band', (
            'Band', 'Route', 'Median Level Error [dB]', 'Worst [dB]', 'Worst Point',
            'Coherence Error', 'Phase Error [°]', 'Within What Is Allowed'), [
            [cm.span_said(each['low'], each['high']), cm.ROUTES[each['route']],
             _shown(each['median_db']), _shown(each['worst_db']), each['worst_point'] or '',
             _shown(each['coherence_error'], '.3f'), _shown(each['phase_error_deg'], '.1f'),
             {True: 'Yes', False: 'No', None: 'Not judged'}[each['holds']]]
            for each in check['bands']]))
        out.append(v.table('By Check Point', (
            'Check Point', 'Band', 'Level Error [dB rms]', 'Mean, With Its Sign [dB]',
            'Coherence Error', 'Phase Error [°]'), [
            [name, cm.span_said(band['low'], band['high']), _shown(one['rms_db']),
             _shown(one['mean_db'], '+.2f'), _shown(one['coherence_error'], '.3f'),
             _shown(one['phase_error_deg'], '.1f')]
            for k, name in enumerate(check['points']) for band in check['bands']
            for one in (band['points'][k],)]))
    if check['levels']:
        out.append(v.table('Lab Level Over Each Field Record at the Reference Gauges', (
            'Field Record', 'Band', 'Median [dB]', 'Lowest [dB]', 'Highest [dB]'), [
            [each['record'], cm.span_said(each['low'], each['high']),
             f'{each["median_db"]:+.2f}', f'{each["lowest_db"]:+.2f} at {each["lowest_at"]}',
             f'{each["highest_db"]:+.2f} at {each["highest_at"]}'] for each in check['levels']]))
    if check['rigid']:
        out.append(v.table('Whether the Gauges and the Interface Move as One Rigid Body', (
            'Band', 'At the Gauges', 'At the Interface'), [
            [cm.span_said(part['low'], part['high']), each['gauges']['words'] if not k else '',
             part['words']]
            for each in check['rigid'] for k, part in enumerate(each['by_shapes'])]))
    return out


def _levels(project: Any, params: Mapping[str, Any], held: cm.ComponentMap, lab: _Matrix
            ) -> tuple[list[dict[str, Any]], list[str]]:
    """The lab's level against each field record's at the gauges the map reads, and what is said."""
    names = mimo._named_once(mimo._lines(params['records']))
    if not names:
        return [], [('no field record was named, so the lab test\'s level was not compared with the '
                    'field\'s')]
    out, said = [], []
    for name in names:
        field = _read(project, name, 'records')
        both = [each for each in held.inputs if each in field.dofs]
        found = both and mc.level_against(*(
            (one.f, np.real(np.einsum('kii->ki', one.at(both)))) for one in (lab, field)), both)
        if not found:
            said.append(f'{name} shares no gauge and band with the lab test')
            continue
        out.append({'record': name, **found})
        if abs(found['median_db']) > mc.FAR_LEVEL_DB:
            said.append(f'the lab test is {found["median_db"]:+.1f} dB from {name} at the reference '
                        'gauges, so it is another condition: what holds at its level may not at the '
                        'field\'s')
    return out, said


def _plot(lab_name: str, map_name: str, f: np.ndarray, got: np.ndarray, want: np.ndarray,
          check: Mapping[str, Any]) -> list[dict]:
    """The level given and the one measured, at the worst check point."""
    worst = mc.worst_of(check['bands'])
    if worst is None:
        return []
    k = check['points'].index(worst['worst_point'])
    turned = cm.quantity_of(worst['worst_point']) != 'acceleration'
    scale = 1.0 if turned else si_factor('g') ** 2
    unit = '(rad/s²)²/Hz' if turned else 'g²/Hz'
    return [v.spectrum(
        f'{worst["worst_point"]}, the worst check point', mimo.FREQUENCY, v.axis('Level', unit, 'log'),
        [v.drawable(f'Measured, {lab_name}', 'reference', f, np.real(want[:, k, k]) / scale,
                    positive=True, x_above_zero=True),
         v.drawable(f'Given by {map_name}', 'measured', f, np.real(got[:, k, k]) / scale,
                    positive=True, x_above_zero=True)], link='frequency')]


def check_component_map(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.check_component_map`: a map held against what a lab test measured at the component,
    and the check kept with the map."""
    map_name, lab_name = params['map'], params['against']
    held: cm.ComponentMap = project[map_name]
    with core_refusals():
        lab = _read(project, lab_name, 'against')
        given, at, got, want, notes = _beside(project, held, map_name, lab, lab_name)
        over = mc.spans(given.frequency, held.bands, given.band)
        points = [held.targets[k] for k in at]
        bands = mc.compare(given.frequency, got, want, points, over, params['allowed_db']) \
            if points else []
        status, words = mc.verdict(bands, params['allowed_db'])
        lab_of, fitted = _object(project, lab_name), _object(project, params['fitted_on'])
        fitted = fitted or _made_from(project, held)
        own, chosen, rests = _rests_on(project, held, lab_of, fitted)
        levels, said = _levels(project, params, held, lab)
        rigid, more = _rigid_reach(project, held, lab, params['shapes'])
    notes = [*lab.notes, *given.notes, *notes, *said, *more]
    who = _who_chose(params, ('against',))['against']
    check = {'with': lab_of, 'fitted_on': fitted, 'allowed_db': params['allowed_db'],
             'status': status, 'verdict': words, 'rests_on': rests, 'own_data': own,
             'chosen_on_it': chosen, 'points': points, 'bands': bands, 'levels': levels,
             'rigid': rigid, 'chosen': who,
             'made_with': {key: value for key, value in params.items() if key != 'map'}}
    _edited(project, map_name, 'add_check', check)
    worst = mc.worst_of(bands)
    rows = [v.row('Verdict', words, None, 'pass' if status == 'passed' else 'warn'),
            v.row('What the check rests on', rests, None, 'warn' if own or chosen else 'info')]
    if worst is not None:
        every = [one['rms_db'] for band in bands for one in band['points']
                 if one['rms_db'] is not None]
        rows += [v.row('Median over the check points and bands', float(np.median(every)), 'dB',
                       'info'),
                 v.row('Worst check point', f'{worst["worst_point"]}: {worst["worst_db"]:.2f} dB, '
                       f'{cm.span_said(worst["low"], worst["high"])}', None, 'info')]
    rows += [v.row('Checked with', lab_name, None, 'info'),
             *([v.row('Fitted on', fitted['name'], None, 'info')] if fitted else ()),
             v.row('Held by', f'{map_name}, as check {len(project[map_name].checks)} of it', None,
                   'info')]
    findings = [each for each in project[map_name].findings(
        map_name, float(given.frequency[0]), float(given.frequency[-1]))
        if (each.details.get('facts') or {}).get('checked_with') == lab_name]
    return [v.reading(f'{map_name} against {lab_name}', rows), *_tables(check),
            *mimo._said(findings, notes),
            *(_plot(lab_name, map_name, given.frequency, got, want, check) if points else ())]


# ---- one route against another ------------------------------------------------------------------


def _bands_typed(typed: str, f: np.ndarray) -> list[tuple[float, float]]:
    """The bands to compare over: those typed, or the source's lines an octave at a time."""
    if not typed.strip():
        return cm.octaves(float(f[0]), float(f[-1]))
    out = sorted(mimo._bands(typed, 'the bands to compare over'))
    if any(low >= high for low, high in out):
        raise Needs('a band goes from a lower frequency to a higher one', 'bands')
    return out


def _one_gauge_each(matrix: np.ndarray) -> bool:
    """Whether each target of a map is one of its gauges, as it is."""
    return bool(np.allclose(np.abs(matrix).max(axis=1), 1.0, atol=1e-9)
                and np.allclose(np.abs(matrix).sum(axis=1), 1.0, atol=1e-9))


def _every_route(project: Any, params: dict[str, Any], f: np.ndarray,
                 over: Sequence[tuple[float, float]]
                 ) -> tuple[list[tuple[str, tuple[str, ...], cm.ComponentMap]], list[str]]:
    """(each route that can run as a map of its own, by its name and what it rests on; why the
    others cannot)."""
    named = mimo._named_once(mimo._lines(params['shapes']))
    strange = [each for each in named if type(project.get(each)).__name__ != 'ShapeSet']
    if strange:
        raise Needs(f'{first_few(strange)} is not a set of mode shapes of the project', 'shapes')
    every = {'name': '', 'first_mode': None, 'shapes': '', 'shapes_of': '', 'check': '',
             'allowed_db': 0.0, 'basis': '', 'keep': False, 'regularize': 0.0,
             'inverse': '', 'truncation': fm.TRUNCATION, 'weight': fm.WEIGHT,
             'records': '',
             'rule': params['rule'], 'nearest': params['nearest'], 'factor': params['factor'],
             **{key: params[key] for key in ('component', 'region', 'geometry', 'give',
                                              'frfs', 'lab')}}
    layout = maps._layout(project, every)
    maps_made, why = [], list(layout.notes)
    lines = [{'low': 0.0, 'high': None, 'stated': []}]
    for route, rests in (('direct', _GAUGES), ('rigid', ('a rigid body',)), ('nearest', _GAUGES)):
        one = {'direct': layout.by_direct, 'rigid': layout.by_rigid,
               'nearest': layout.by_nearest}[route]
        if one is None or len(one.missed) == len(layout.targets):
            why.append(f'{cm.ROUTES[route]} not tried: '
                       + (layout.no_rigid if one is None else next(iter(one.missed.values()))))
            continue
        bands = [{**lines[0], 'route': route}]
        held = maps._made(project, every, layout, bands, None, maps._Modal(None), [None])
        if _one_gauge_each(held.bands[0]['matrix']):
            # a rigid body fitted to one location is that gauge, at that gauge
            rests = _GAUGES
        maps_made.append((cm.ROUTES[route], rests, held))
    for name in named:
        given = {**every, 'shapes': name}
        modal = maps._modal_layout(project, given, layout.channels, layout.targets, False)
        why += [f'{name}: {each}' for each in modal.notes]
        bands, reached = [], []
        for low, high in over:
            one = maps._modal_at(given, modal, layout.targets, low, high)
            if isinstance(one, str):
                why.append(f'Modal, {name}, not tried, {cm.span_said(low, high)}: {one}')
                continue
            bands.append({'low': low, 'high': high, 'route': 'modal', 'stated': []})
            reached.append(one)
        if bands:
            held = maps._made(project, given, layout, bands, None, modal, reached)
            of_test = held.bands[0]['conditions'].get('shapes_from') != 'model'
            maps_made.append((f'Modal, {name}', _rests_for(project, name, of_test), held))
    frfs = maps._frf_layout(project, every, layout.channels, layout.targets)
    lab = maps._lab_gauges(project, every, layout.channels, layout.targets)
    for route, one in ((frfs.route, frfs), ('lab', lab)):
        if one.at is None:
            why += [f'{cm.ROUTES[route]} not tried: {one.why}'] if one.why else []
            continue
        bands = [{**lines[0], 'route': route}]
        maps._to_the_lines(bands, frfs, lab)
        made = cm.by_lab(lab.at, layout.targets, *lab.span, lab.interface) if route == 'lab' else \
            maps._by_frfs(every, frfs, layout.targets, *frfs.span)
        if len(made.missed) == len(layout.targets):
            why.append(f'{cm.ROUTES[route]} not tried: {next(iter(made.missed.values()))}')
            continue
        why += one.notes
        maps_made.append((f'{cm.ROUTES[route]}, {one.at.read}',
                          _rests_for(project, one.at.read, route != 'predicted'), maps._made(
                              project, every, layout, bands, None, maps._Modal(None), [None], frfs, lab)))
    return maps_made, why


#: what a route that reads the gauges as they are rests on
_GAUGES = ('the gauges at the targets',)


def _rests_for(project: Any, name: str, of_test: bool) -> tuple[str, ...]:
    """What a route by this object rests on: a lab test, and all that are named in one comparison are
    taken to be one, since they share a unit and a mounting; or a model, by what it was computed from."""
    kinds = ('ShapeSet', 'Frf', 'ArticleModel')
    return ('a lab test',) if of_test else (name, *(
        each for each in project.names_behind(name) if type(project[each]).__name__ in kinds))


def _tried(f: np.ndarray, dofs: Sequence[str], s: np.ndarray, name: str,
           rests: tuple[str, ...],
           made: cm.ComponentMap) -> mc.Tried:
    """What a route gives of the source, on every line of it."""
    at = [list(dofs).index(each) for each in made.inputs]
    out = made.apply(f, s[:, at][:, :, at])
    whole = np.full((f.size, len(made.targets), len(made.targets)), np.nan + 0j)
    whole[out.kept] = out.density
    return mc.Tried(name, rests, list(made.targets), whole)


def _agreement(pairs: Sequence[Mapping[str, Any]], allowed: float) -> str:
    """What the pairs of one band say, in words."""
    apart = [each for each in pairs if not each['agree']]
    sound = [f'{each["one"]} and {each["two"]}' for each in pairs if each['agree'] and each['apart']]
    if apart:
        worst = max(apart, key=lambda each: each['worst_db'])
        return (f'{worst["one"]} and {worst["two"]} disagree by {worst["worst_db"]:.3g} dB at '
                f'{worst["worst_target"]}, against {allowed:g} dB allowed') + (
            f'. {"; ".join(sound)} agree there, and rest on different things, so that is evidence '
            'for them' if sound else '')
    if sound:
        return (f'The routes agree within {allowed:g} dB at every target. They rest on different '
                'things, so that is evidence')
    return f'The routes agree within {allowed:g} dB, and rest on the same thing, so that says little'


def _disagree(pairs: Sequence[Mapping[str, Any]], source: str, allowed: float) -> list[Any]:
    """A look for each two routes that disagree, over every band they do in."""
    held: dict[tuple[str, str], list[Mapping[str, Any]]] = {}
    for each in pairs:
        if not each['agree']:
            held.setdefault((each['one'], each['two']), []).append(each)
    out = []
    for (one, two), there in held.items():
        worst = max(there, key=lambda each: each['worst_db'])
        spans = mc.spans_said(there)
        out.append(mimo._finding(
            'routes_disagree', source, channel_name=worst['worst_target'],
            bands=tuple((each['low'], each['high']) for each in there),
            measured=worst['worst_db'], unit='dB', measure='apart', limit=allowed,
            facts={'routes': [one, two]},
            effect=f'{one} and {two} disagree in {spans}, by up to {worst["worst_db"]:.3g} dB at '
                   f'{worst["worst_target"]}, so at least one of them is off there.',
            details={'sheet': (
                f'In {spans} two ways to reach the component, {one} and {two}, differed by up to '
                f'{worst["worst_db"]:.3g} dB, at {worst["worst_target"]}.')}))
    return out


def compare_component_routes(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.compare_component_routes`: every route that can run, applied to one matrix and held
    against each other. No map is made and nothing in the project changes."""
    source, allowed = params['source'], params['allowed_db']
    with core_refusals():
        field = _read(project, source, 'source')
        missing = [each for each in project[params['region']].channels if each not in field.dofs]
        if missing:
            raise Needs(f'{source} does not have {first_few(missing)}, of the region '
                        f'{params["region"]}', 'source', 'region')
        over = _bands_typed(params['bands'], field.f)
        made, why = _every_route(project, params, field.f, over)
        if len(made) < 2:
            raise Needs('fewer than two routes can run here, so there is nothing to compare: '
                        + '; '.join(why), 'geometry', 'shapes', 'frfs', 'region')
        tried = [_tried(field.f, field.dofs, field.s, *each) for each in made]
        pairs = mc.between(field.f, tried, over, allowed)
    if not pairs:
        raise refused('no two routes reach a target in common in a band the source has lines in',
                      detail=of_param('bands', 'give'))
    said = []
    for low, high in dict.fromkeys((each['low'], each['high']) for each in pairs):
        here = [each for each in pairs if (each['low'], each['high']) == (low, high)]
        said.append((cm.span_said(low, high), _agreement(here, allowed), here))
    worst = max(pairs, key=lambda each: each['worst_db'])
    every = all(each['agree'] for each in pairs)
    first = said[0][1] if len(said) == 1 else (
        f'Every pair agrees within {allowed:g} dB in every band' + (
            '. They rest on different things, so that is evidence' if all(any(
                each['apart'] for each in here) for _span, _words, here in said) else '') if every else
        f'{worst["one"]} and {worst["two"]} disagree the most, by {worst["worst_db"]:.3g} dB at '
        f'{worst["worst_target"]}, {cm.span_said(worst["low"], worst["high"])}')
    rows = [v.row('Verdict', first, None, 'pass' if every else 'warn'),
            v.row('Routes tried', ', '.join(each.name for each in tried), None, 'info'),
            *(v.row(span[0].upper() + span[1:], words, None,
                    'info' if all(each['agree'] for each in here) else 'warn')
              for span, words, here in said),
            v.row('Made', 'No map: nothing in the project has changed', None, 'info')]
    table = v.table('Difference in Level Between Routes', (
        'Band', 'Routes', 'Median [dB]', 'Largest [dB]', 'At', 'Mean There, First Over Second [dB]',
        'Agree'), [
        [cm.span_said(each['low'], each['high']), f'{each["one"]} and {each["two"]}',
         _shown(each['median_db']), _shown(each['worst_db']), each['worst_target'],
         _shown(each['mean_db'], '+.2f'), 'Yes' if each['agree'] else 'No'] for each in pairs])
    return [v.reading(f'Routes to {params["component"]} from {params["region"]}', rows), table,
            *mimo._said(_disagree(pairs, source, allowed), [*field.notes, *dict.fromkeys(why)]),
            _levels_drawn(field.f, tried, worst['worst_target'])]


def _levels_drawn(f: np.ndarray, tried: Sequence[mc.Tried], target: str) -> dict:
    """The level each route gives at one target."""
    turned = cm.quantity_of(target) != 'acceleration'
    scale, unit = (1.0, '(rad/s²)²/Hz') if turned else (si_factor('g') ** 2, 'g²/Hz')
    return v.spectrum(
        f'{target}, by each route', mimo.FREQUENCY, v.axis('Level', unit, 'log'),
        [v.drawable(each.name, 'other', f, np.real(
            each.density[:, each.targets.index(target), each.targets.index(target)]) / scale,
            positive=True, x_above_zero=True) for each in tried if target in each.targets],
        link='frequency')


OPERATIONS = all_whole((
    Operation(
        id=CHECK_MAP, title='Check Map Against the Lab Test', workspace='specify',
        summary='Apply a map to a lab test\'s own matrix and compare what it gives with what the lab '
                'measured at the component, by band and by check point: the error in level, in '
                'coherence and in phase, with the worst point named. It says what the check rests '
                'on, how the lab\'s level compares with the field\'s, and for a rigid band how well '
                'the gauges fit a rigid body and, by mode shapes, how far the interface leaves it. '
                'The map holds the check. A map that misses is still usable, and says so wherever '
                'it is used.',
        params=(MAP, LAB, FITTED_ON, FIELD_RECORDS, SHAPES, ALLOWED),
        outputs=('reading', 'table', 'spectrum'), run=check_component_map, edits=True),
    Operation(
        id=COMPARE, title='Compare Routes', workspace='specify',
        summary='Take one matrix to the component by every route that can run, a gauge that is there, '
                'a rigid body, the nearest gauge as it is, each set of mode shapes named, a lab test\'s or a '
                'model\'s FRFs and the lab\'s own gauges, and show by band how far apart their levels are. Two routes that rest on different '
                'things and agree are evidence for both; two that disagree say that one is off. It '
                'makes no map and changes nothing.',
        params=(mimo.FIELD, COMPONENT, REGION, GEOMETRY, TARGET, ROUTE_SHAPES, RULE, MODES, WITHIN,
                maps.FRFS, maps.LAB, SPANS, APART),
        outputs=('reading', 'table', 'spectrum'), run=compare_component_routes),
))
