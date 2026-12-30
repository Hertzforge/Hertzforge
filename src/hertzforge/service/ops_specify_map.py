"""The two operations of a map to a component (`core.component_map`): one makes it from a region of
gauges, and the other applies it to the measured matrices or the time histories of an event
(`history_at_component`).

Make Map to Component answers with the routes there are first, before any is chosen: whether each
can run for these gauges, what it reaches, the band it holds over and what is known of its error. A
route that is stretched is listed and made like any other, with how far it is stretched. Map to
Component is a step at Reduce, and what it makes is recorded, marked and read as what Map Field to
Control Points makes is (`ops_specify_mimo`).

A stated level is a person's judgement: an agent may make a map, and may not state a level in it."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any, NamedTuple

import numpy as np

from hertzforge.core import component_configuration
from hertzforge.core import component_map as cm
from hertzforge.core import frf_map as fm
from hertzforge.core import map_check as mc
from hertzforge.core import reference_matrix as rm
from hertzforge.core import table_coordinates as tc
from hertzforge.core.brought_in import refuse_waiting
from hertzforge.core.canonical import text
from hertzforge.core.component import Component, place_of
from hertzforge.core.data import SIM
from hertzforge.core.environment import content_hash, marks_of
from hertzforge.core.specify_findings import SpecifyFinding, first_few
from hertzforge.core.wording import Needs, count_of
from hertzforge.units import si_factor

from . import acting, band_ends, typed_units
from . import ops_specify_mimo as mimo
from . import views as v
from .descriptors import Operation, Option, Param
from .history_at_component import arithmetic_table, history_at_component, traces
from .made_names import after
from .ops_environment import INSIDE, _who_chose, run_operation, step_of
from .ops_specify_component import COMPONENT, _in_meters
from .protocol import ProtocolError, bad_request, core_refusals, of_param, refused
from .whole_steps import all_whole

MAKE, APPLY = 'project.make_component_map', 'project.map_to_component'

NAME = Param('name', 'Name (blank: the component and the region)', 'string', default='')
REGION = Param('region', 'Region of the gauges', 'enum', options_from='objects:region')
GEOMETRY = Param('geometry', 'Geometry the gauges are on', 'enum', default='',
                 options_from='objects:geometry', required_when='a band is rigid')
TARGET = Param('give', 'Give', 'enum', options=(
    Option('interface', 'The interface\'s motions'), Option('interface_points', 'Interface points'),
    Option('response_points', 'Response points'),
    Option('points', 'Interface and response points')))
BANDS = Param('bands', 'Route of each band, one to a line (blank: show them, and "suggested": use '
              'what is suggested)', 'string',
              default='', multiline=True, required_when='the map is made',
              reads='a line each, "20-60: rigid", "20-60: direct", "60-500: modal", '
                    '"60-2000: measured", "60-2000: predicted", "60-2000: lab", "500-2000: nearest", '
                    '"500-2000: zone" or "60-2000: stated 0.01 g^2/Hz"; '
                    'a route alone is every line, and "suggested" alone every line no other band '
                    'takes. A stated band takes a level with its unit, or a '
                    'factor on a gauge\'s density, "stated 2 x 12Z+", and "and" before a level for '
                    'the rotations, "0.5 (rad/s^2)^2/Hz"')
FIRST_MODE = Param('first_mode', 'First elastic mode (blank: not known)', 'number', default=None,
                   unit='Hz', min=0.0)
SHAPES = Param('shapes', 'Mode shapes, a model\'s or a test\'s (read for the first mode too)', 'enum',
               default='', options_from='objects:shape_set', required_when='a band is modal')
SHAPES_OF = Param('shapes_of', 'The shapes are', 'enum', default='', options=(
    Option('', 'As the shape set says'), Option('model', 'A model\'s'), Option('test', 'A test\'s')))
RULE = replace(mimo.RULE, label='Which modes a modal band takes', default='nearest')
REGULARIZE = replace(mimo.REGULARIZE, label='Tikhonov weight for an unresolved modal band (0: refuse it)')
CHECK = Param('check', 'Matrix of the event to check a modal band with (blank: not checked)', 'enum',
              default='', options_from='objects:psd|specification')
ALLOWED = replace(mimo.ALLOWED, label='Error a modal band may have in that check', default=0.0,
                  required_when='a matrix to check a modal band with is named')
FRFS = Param('frfs', 'FRFs, a lab test\'s from its drives or a model\'s, to the gauges and the '
             'component', 'enum', default='', options_from='objects:frf|article_model',
             required_when='a band is measured or predicted')
LAB = Param('lab', 'Lab test\'s matrix, at the gauges and at the component (with no FRFs, a measured band '
            'is estimated from it)', 'enum', default='', options_from='objects:psd|specification',
            required_when='a band is by the lab\'s gauges')
INVERSE = Param('inverse', 'How a band by FRFs holds a weak direction', 'enum', default='', options=(
    Option('', 'As the conditioning asks'), Option('truncated', 'Drop it'),
    Option('tikhonov', 'Hold it down, by a Tikhonov weight')))
TRUNCATION = Param('truncation', 'Drop a direction under this share of the line\'s largest', 'number',
                   default=fm.TRUNCATION, min=1e-9, max=1.0)
WEIGHT = Param('weight', 'Tikhonov weight of a band by FRFs, a share of the line\'s largest squared',
               'number', default=fm.WEIGHT, min=1e-15, max=1.0)
RECORDS = Param('records', 'Field matrices to hold the lab test and a band by FRFs against (one to a '
                'line)', 'string', default='', multiline=True)
BASIS = Param('basis', 'Basis of each stated level, one to a line', 'string', default='',
              multiline=True, required_when='a band is stated')
SOURCE = replace(mimo.FIELD, label='Field matrix or time history, at the gauges',
                 options_from='objects:psd|specification|time_history')
KEEP = Param('keep', 'Make it (else show it)', 'boolean', default=False)
MAP = Param('map', 'Map to the component', 'enum', options_from='objects:component_map')

_LINE = re.compile(r'(?:(?P<low>[\d.]+)\s*(?:Hz)?\s*(?:-|to)\s*(?P<high>[\d.]*)\s*(?:Hz)?\s*:\s*)?'
                   r'(?P<route>[a-z]+)(?:\s+(?P<rest>.+))?', re.IGNORECASE)
_FACTOR = re.compile(r'(?P<factor>[\d.eE+-]+)\s*(?:x|times)\s+(?P<channel>\S.*)')
#: the routes that hold a matrix to a line, and nothing past their lines
_BY_LINES = (*cm.BY_FRFS, 'lab')
#: typed in the place of a route: the package's own split of the lines no other band takes
SUGGESTED = 'suggested'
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
        if found is None or route not in (*cm.ROUTES, SUGGESTED) \
                or bool(found['rest']) != (route == 'stated'):
            raise bad_request(f'{typed_units.short_label(BANDS.label)}: {line!r} is not a band and '
                              'its route, such as "20-60: rigid", "60-2000: stated 0.01 g^2/Hz" '
                              'or "suggested"',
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


def elastic_of(project: Any, params: Mapping[str, Any]) -> tuple[cm.Elastic | None, list[str]]:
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
    # as the modal route reads whose the shapes are; an agent's word does not make them a test's
    own = cm.shapes_from(project[name], modes) or (
        params['shapes_of'] if acting.agent() is None else '')
    return cm.Elastic(float(modes[modes > 0.0].min()), 'test' if own == 'test' else 'model'), []


# ---- the gauges and the targets -----------------------------------------------------------------


class _Modal(NamedTuple):
    """What the modal route reads: the `shapes` at the gauges and the points, None with `why`; the
    interface points as a rigid body, for its motions, with the reference point; the matrix each
    band is checked with, or why there is none; and what is said."""

    shapes: cm.ShapesAt | None
    why: str = ''
    interface: tc.RigidGeometry | None = None
    point: list[float] | None = None
    event: tuple[np.ndarray, np.ndarray] | str = ''
    notes: tuple[str, ...] = ()


class _Layout(NamedTuple):
    """The gauges of a region and what is asked for: every channel of the region, the targets, what
    each route gives (`by_rigid` None with `no_rigid` why), the gauges the rigid one reads, the
    reference point, what is said, and what the nearest gauge and the zone's level give."""

    channels: list[str]
    targets: list[str]
    by_direct: cm.Reached
    by_rigid: cm.Reached | None
    no_rigid: str
    placed: list[str]
    point: list[float] | None
    notes: list[str]
    by_zone: cm.Reached
    by_nearest: cm.Reached | None = None


def _points_of(held: Component, target: str) -> tuple[list[dict[str, Any]], list[str]]:
    """(the component's points at a node, what is said of the others)."""
    points = [*(held.interface if target in ('interface_points', 'points') else ()),
              *(held.responses if target in ('response_points', 'points') else ())]
    if not points:
        raise bad_request('the component has no response points: add them, or ask for its interface',
                          of_param('give', 'component'))
    nodes = list({(each['geometry'], each['node']): each for each in points if 'node' in each}
                 .values())
    typed = [each['label'] for each in points if 'node' not in each]
    if not nodes:
        raise bad_request('every point asked for is typed as a place, and a matrix names a channel '
                          'by its node: declare the points by node, or ask for the interface\'s '
                          'motions', of_param('give', 'component'))
    left = f'{first_few(typed, "points")} left out: typed as a place, and a matrix names a channel ' \
           'by its node'
    return nodes, [left] if typed else []


def _interface_nodes(project: Any, held: Component
                     ) -> tuple[list[dict[str, Any]], list[str], str]:
    """(the interface points at a node, what is said of the others, why the interface's motions cannot
    be read from points at nodes)."""
    if not any('node' in each for each in held.interface):
        return [], [], ('the component has no interface point at a node, and what is read there is '
                        'named by node: declare the interface by node')
    nodes, left = _points_of(held, 'interface_points')
    if not _in_meters(project, [*(held.interface if held.reference is None else ()), *nodes]):
        return [], [], ('the geometry of the interface points has no declared length unit; declare '
                        'it first')
    return nodes, left, ''


def _rigid_points(project: Any, nodes: Sequence[Mapping[str, Any]], at: Sequence[float],
                  having: Sequence[str] | None = None) -> tc.RigidGeometry:
    """The component's points at nodes as sensors on a rigid body about `at`, in three directions
    each, or in those `having` names."""
    typed = ', '.join(repr(float(each)) for each in at)
    one = [mimo._geometry(project, each['geometry'], dofs, typed) for each in nodes
           if (dofs := [dof for dof in (f'{each["node"]}{axis}+' for axis in 'XYZ')
                        if having is None or dof in having])]
    return tc.RigidGeometry(tuple(sensor for each in one for sensor in each.sensors),
                            one[0].reference_point, one[0].sensor_unit, one[0].length_unit)


class _Frfs(NamedTuple):
    """What the route through FRFs reads: them `at` the gauges and the points, None with `why`;
    which `route` of `cm.BY_FRFS` they are; the interface points as a rigid body, for its motions,
    with the reference point; and what is said."""

    at: cm.FrfsAt | None
    why: str = ''
    route: str = 'measured'
    interface: tc.RigidGeometry | None = None
    point: list[float] | None = None
    notes: tuple[str, ...] = ()

    @property
    def span(self) -> tuple[float, float] | None:
        return None if self.at is None else (float(self.at.lines[0]), float(self.at.lines[-1]))


def _in_set(shapes: Any, dofs: Sequence[str]) -> list[str]:
    """Those of `dofs` a shape set has a value at."""
    from hertzforge.core.transform import matrix_at

    missing = set(matrix_at(shapes, dofs).missing) if dofs else set()
    return [each for each in dofs if each not in missing]


def _origin(shapes: Any, name: str, modes: np.ndarray, said: str) -> tuple[str, list[str]]:
    """(whose the shapes are, what is said of it): what the set says itself, else what was
    chosen."""
    own = cm.shapes_from(shapes, modes)
    if own and said and own != said:
        return own, [f'{name} says itself that its shapes are a {own}\'s, and is held as that']
    if not (own or said):
        return '', [(f'{name} does not say whether its shapes are a model\'s or a test\'s: say '
                     'which, since the mark of what the map makes names them')]
    return own or said, []


def _how_to_reach(project: Any, name: str, origin: str) -> str:
    """What to do where a shape set has no value at a point asked for."""
    if origin == 'model':
        return f'{name} has no value there: take the shapes at those nodes of the model too'
    drawn = project.geometry_for(name)
    unknown = drawn is not None and not drawn[1].units_defined
    return (f'{name} has no value there. For a test, gauge those points, or carry its shapes to '
            'them through a model with Expand to Model DOFs, which needs the length unit declared '
            'on both geometries' + (f'; {drawn[0]} has none declared' if unknown else ''))


def _modal_layout(project: Any, params: Mapping[str, Any], channels: Sequence[str],
                  targets: Sequence[str], checking: bool) -> _Modal:
    """What the modal route has to work with for these gauges, this component and these shapes; the
    matrix to check with where `checking`."""
    held, name = project[params['component']], params['shapes']
    if not name:
        return _Modal(None, 'name the mode shapes of the structure, a model\'s or a test\'s')
    shapes, notes = project[name], []
    modes = mimo._modes(shapes)
    origin, said = _origin(shapes, name, modes, params['shapes_of'])
    notes += said
    # a rotation is in other units than the gauges the modes are fitted to
    gauges = _in_set(shapes, [each for each in channels if not mimo._is_rotation(each)])
    if not gauges:
        return _Modal(None, f'{name} has no shape at any gauge of {params["region"]}')
    lost = [each for each in channels if each not in gauges]
    if lost:
        notes.append(f'the modes are fitted without {first_few(lost)}, where {name} has no value')
    interface = point = None
    wanted = list(targets)
    if params['give'] == 'interface':
        nodes, left, why = _interface_nodes(project, held)
        if why:
            return _Modal(None, why)
        notes += left
        wanted = [f'{each["node"]}{axis}+' for each in nodes for axis in 'XYZ']
    points = _in_set(shapes, wanted)
    gone = [each for each in wanted if each not in points]
    if gone:
        notes.append(f'{first_few(gone)}: {_how_to_reach(project, name, origin)}')
    if not points:
        return _Modal(None, f'no point asked for is in the shapes. {_how_to_reach(project, name, origin)}')
    if params['give'] == 'interface':
        point = [float(each) for each in held.reference_point(project)]
        interface = _rigid_points(project, nodes, point, points)
        points = [each.label for each in interface.sensors]
    if missing := mimo._rigid_missing(shapes, name, 'name the merged set here').removeprefix('. '):
        notes.append(missing)
    try:
        at = cm.ShapesAt(tuple(gauges), mimo._phi(shapes, name, gauges), tuple(points),
                         mimo._phi(shapes, name, points), modes, origin)
    except ValueError as error:
        return _Modal(None, str(error))
    event, said = _event(project, params, gauges) if checking else ('', [])
    return _Modal(at, '', interface, point, event, (*notes, *said))


def _event(project: Any, params: Mapping[str, Any], gauges: Sequence[str]
           ) -> tuple[tuple[np.ndarray, np.ndarray] | str, list[str]]:
    """The matrix of the event at the gauges, SI, to check a modal band with, or why there is none;
    and what is said of it."""
    name = params['check']
    if not name:
        return '', []
    if not params['allowed_db']:
        raise Needs('say the error a modal band may have in its check; there is no default',
                    'allowed_db')
    try:
        f, dofs, matrix, notes = mimo._field(project, name)
        f, matrix = mimo._filled(f, matrix, band_ends.ends_of(project, name).band)
    except ValueError as error:
        return f'{name} could not be read: {error}', []
    missing = [each for each in gauges if each not in dofs]
    if missing:
        return f'{name} does not have {first_few(missing)}, which the modes are fitted to', notes
    if marks_of(project[name])['predicted'] or mimo._is_reference(project[name]):
        notes = [*notes, (f'{name} is not a measurement, so a check with it is not one with a '
                          'measurement either')]
    at = [dofs.index(each) for each in gauges]
    return (f, matrix[:, at][:, :, at] * si_factor(mimo.UNITS['acceleration']) ** 2), notes


def _modal_bands(params: Mapping[str, Any], modal: _Modal, targets: Sequence[str],
                 bands: Sequence[Mapping[str, Any]]) -> list[cm.Reached | Needs | None]:
    """What the modal route gives in each band typed so, or why it gives nothing; None for a band of
    another route."""
    out: list[cm.Reached | Needs | None] = []
    for each in bands:
        if each['route'] != 'modal' or modal.shapes is None:
            out.append(None)
            continue
        if 'reached' in each:                   # suggested, and tried already
            out.append(each['reached'])
            continue
        rule = mimo._rule(params)
        event = _event_below(modal.event, each['high'],
                             any(other['low'] == each['high'] for other in bands))
        try:
            out.append(cm.modal(modal.shapes, targets, each['low'], each['high'], rule,
                                regularize=params['regularize'] or None,
                                interface=modal.interface, event=event,
                                allowed_db=params['allowed_db'] if params['check'] else 0.0))
        except Needs as error:
            out.append(error)
    return out


def _whose_frfs(project: Any, name: str) -> str:
    """Whether FRFs are a 'model''s or a 'test''s, by what they and what they were made from say; ''
    where nothing does. What was estimated from a run's time histories is a test's, simulated or not:
    the mark says which."""
    from hertzforge.core.article_model import ArticleModel
    from hertzforge.core.data import HARDWARE

    held, behind = project[name], [project[each] for each in project.names_behind(name)]
    kinds = {type(each).__name__ for each in behind}
    if isinstance(held, ArticleModel) or marks_of(held, *behind)['predicted'] \
            or getattr(held, 'synthesized', False):
        return 'model'
    if getattr(held, 'source', None) == HARDWARE or 'TimeHistory' in kinds:
        return 'test'
    return 'model' if 'ShapeSet' in kinds else ''


def _runs_behind(project: Any, name: str) -> list[str]:
    """The records an object was estimated from, and itself."""
    kinds = ('TimeHistory', 'Psd', 'Specification', 'Frf')
    return sorted({name, *(each for each in project.names_behind(name)
                           if type(project[each]).__name__ in kinds)})


def _run_matrices(project: Any, gauges: Sequence[str]) -> list[str]:
    """The matrices of the project with every one of these gauges that nothing marks a prediction or a
    reference."""
    from hertzforge.core.data import Psd, Specification

    return [name for name in project.ordered_names()
            if isinstance(project[name], (Psd, Specification))
            and set(gauges) <= {str(each) for each in project[name].response_dof}
            and not marks_of(project[name])['predicted'] and not mimo._is_reference(project[name])]


def _two_runs(project: Any, params: Mapping[str, Any], layout: _Layout) -> list[str]:
    """Where the project holds two runs of a lab test, each at the gauges and at the component: which to
    make a map from, which to check it on, and why."""
    runs: list[tuple[float, str]] = []
    behind: set[str] = set()
    for name in _run_matrices(project, _sensed(layout.channels)):
        own = set(_runs_behind(project, name))
        try:
            lab = _lab_at(project, {**params, 'lab': name}, layout.channels, layout.targets)
        except (Needs, ValueError):
            continue
        if isinstance(lab, str) or own & behind:
            continue
        behind |= own
        runs.append((fm.independent_directions(lab.matrix.at([*lab.gauges, *lab.points])), name))
    if len(runs) < 2:
        return []
    (most, first), (least, second) = max(runs), min(runs)
    if first == second or most <= 0.0:
        return []
    return [(f'{first} and {second} each have the gauges and the component, as a run of a lab test does. '
            f'Make a measured map from {first} and check it on {second}: the motion of {first} has about '
            f'{most:.2g} independent directions against {least:.2g}, as drives that are not correlated '
            'give, and a map learns only the directions its run excites. A check on the run a map was '
            'made from says little')]


def _frf_rows(outs: Sequence[tuple[str, str]], filled: np.ndarray, wanted: Sequence[str]
              ) -> tuple[str, dict[str, tuple[int, float]]]:
    """(the quantity read, {each DOF wanted with an FRF from every force: its row and its sign}). A
    transmissibility is a ratio, so any one quantity of motion gives it; the one the most of the
    DOFs have is read, an acceleration first."""
    motions = ('acceleration', 'velocity', 'length')
    best: tuple[str, dict[str, tuple[int, float]]] = ('', {})
    for quantity in motions:
        rows = {dof: k for k, (dof, held) in enumerate(outs) if held == quantity and filled[k].all()}
        turned = {f'{dof[:-1]}{"-" if dof[-1] == "+" else "+"}': k for dof, k in rows.items()
                  if dof[-1:] in '+-'}
        here = {dof: (rows[dof], 1.0) if dof in rows else (turned[dof], -1.0) for dof in wanted
                if dof in rows or dof in turned}
        if len(here) > len(best[1]):
            best = quantity, here
    return best


def _frf_layout(project: Any, params: Mapping[str, Any], channels: Sequence[str],
                targets: Sequence[str], typed: Sequence[str] = ()) -> _Frfs:
    """What the route through FRFs has to work with; `typed` is which of its two names the bands
    give it, which says whose FRFs are that do not say so themselves."""
    from hertzforge.core.article_model import ArticleModel
    from hertzforge.core.matrix_checks import frf_matrix

    name = params['frfs']
    if not name:
        return _from_run(project, params, channels, targets) if params['lab'] else _Frfs(None)
    own, notes = _whose_frfs(project, name), []
    # what nothing says is a test's is not called measured, unless it was typed so
    route = {'model': 'predicted', 'test': 'measured'}.get(own) or next(iter(typed), 'predicted')
    if not own:
        notes.append(f'{name} does not say whether it is a lab test\'s or a model\'s: it is held as '
                     + ('measured, as typed' if route == 'measured' else 'a model\'s; type '
                        '"measured" where it is a lab test\'s'))
    elif any(each != route for each in typed):
        notes.append(f'{name} says itself that it is a {own}\'s, so the band is held as {route}')
    held = project[name]
    try:
        frf = held.frf() if isinstance(held, ArticleModel) else held
    except ValueError as error:
        return _Frfs(None, str(error), route, notes=tuple(notes))
    interface = point = None
    wanted = list(targets)
    if params['give'] == 'interface':
        nodes, said, why = _interface_nodes(project, project[params['component']])
        if why:
            return _Frfs(None, why, route, notes=tuple(notes))
        notes += said
        wanted = [f'{each["node"]}{axis}+' for each in nodes for axis in 'XYZ']
    outs, into, matrix, filled = frf_matrix(frf)
    sensed = _sensed(channels)
    quantity, rows = _frf_rows(outs, filled, sensed)
    gauges = [each for each in sensed if each in rows]
    if not gauges:
        return _Frfs(None, f'{name} has no FRF from every force to a gauge of {params["region"]}',
                     route, notes=tuple(notes))
    if lost := [each for each in channels if each not in gauges]:
        notes.append(f'the map through FRFs is made without {first_few(lost)}, to which {name} has '
                     'no FRF from every force')
    _same, there = _frf_rows([each if each[1] == quantity else ('', '') for each in outs], filled,
                             wanted)
    points = [each for each in wanted if each in there]
    if gone := [each for each in wanted if each not in there]:
        notes.append(f'{first_few(gone)}: {name} has no FRF there. ' + (
            'Take the model\'s FRFs at those nodes too' if route == 'predicted' else
            'Gauge those points in the lab test'))
    if not points:
        return _Frfs(None, f'{name} has no FRF to a point asked for', route, notes=tuple(notes))
    if params['give'] == 'interface':
        point = [float(each) for each in project[params['component']].reference_point(project)]
        interface = _rigid_points(project, nodes, point, points)
        points = [each.label for each in interface.sensors]
    at_gauges, at_points = (matrix[:, [of[each][0] for each in names]]
                            * np.array([of[each][1] for each in names])[None, :, None]
                            for of, names in ((rows, gauges), (there, points)))
    f = np.asarray(frf.abscissa, dtype=float)
    good = (f > 0.0) & np.isfinite(at_gauges).all(axis=(1, 2)) & np.isfinite(at_points).all(
        axis=(1, 2)) & (np.abs(at_gauges).max(axis=(1, 2)) > 0.0)
    if good.sum() < 2:
        return _Frfs(None, f'{name} has fewer than two lines with every FRF in them', route,
                     notes=tuple(notes))
    whole = np.flatnonzero(good)
    if holes := int(whole[-1] - whole[0] + 1 - whole.size):
        notes.append(f'{count_of(holes, "line")} of {name} inside its span hold no FRFs, and the map '
                     'is read across them')
    return _Frfs(cm.FrfsAt(f[good], tuple(gauges), at_gauges[good], tuple(points), at_points[good],
                           tuple(dof for dof, _quantity in into), name,
                           tuple(_runs_behind(project, name)), simulated=_simulated(project, name)),
                 '', route, interface, point, tuple(notes))


def _from_run(project: Any, params: Mapping[str, Any], channels: Sequence[str], targets: Sequence[str]
              ) -> _Frfs:
    """What the route through FRFs has to work with where only the matrix of a lab run is there."""
    name = params['lab']
    route = 'predicted' if _whose_frfs(project, name) == 'model' else 'measured'
    lab = _lab_at(project, params, channels, targets)
    if isinstance(lab, str):
        return _Frfs(None, lab, route)
    both = [*lab.gauges, *lab.points]
    s = lab.matrix.at(both)
    count = len(lab.gauges)
    if not np.abs(s[:, count:, :count]).any():
        return _Frfs(None, f'{name} has no cross terms between the gauges and the component, so nothing '
                     'says how the one goes with the other', route, notes=lab.notes)
    good = np.real(np.einsum('kii->k', s[:, :count, :count])) > 0.0
    if good.sum() < 2:
        return _Frfs(None, f'{name} has fewer than two lines with a level at the gauges', route,
                     notes=lab.notes)
    return _Frfs(cm.FrfsAt(lab.matrix.f[good], lab.gauges, s[good][:, :count, :count], lab.points,
                           s[good][:, count:, :count], (), name, tuple(_runs_behind(project, name)),
                           responses=True, simulated=_simulated(project, name)), '', route, lab.interface,
                 lab.point, lab.notes)


def _simulated(project: Any, name: str) -> bool:
    """Whether an object says it is of simulated records."""
    return getattr(project[name], 'source', None) == SIM


class _Lab(NamedTuple):
    """A lab test's `matrix`, with the gauges of the region and the component's points it has; the
    interface points as a rigid body, for its motions, with the reference point; and what is said."""

    matrix: Any
    gauges: tuple[str, ...]
    points: tuple[str, ...]
    interface: tc.RigidGeometry | None
    point: list[float] | None
    notes: tuple[str, ...]


def _lab_at(project: Any, params: Mapping[str, Any], channels: Sequence[str], targets: Sequence[str]
            ) -> _Lab | str:
    """What a lab test measured at the gauges and at the component, or why it is of no use here."""
    from .ops_specify_map_check import _read

    name = params['lab']
    lab = _read(project, name, 'lab')
    notes, wanted, interface, point = list(lab.notes), list(targets), None, None
    if params['give'] == 'interface':
        nodes, said, why = _interface_nodes(project, project[params['component']])
        if why:
            return why
        notes += said
        wanted = [f'{each["node"]}{axis}+' for each in nodes for axis in 'XYZ']
    sensed = _sensed(channels)
    gauges = tuple(each for each in sensed if each in lab.dofs)
    if not gauges:
        return f'{name} has no gauge of {params["region"]}'
    if len(gauges) < len(sensed):
        notes.append(f'{name} does not have {first_few([x for x in sensed if x not in gauges])}, so what '
                     'is read from it goes without')
    points = tuple(each for each in wanted if each in lab.dofs)
    if not points:
        return f'{name} has no gauge at a point asked for: gauge the component in the lab test'
    if len(points) < len(wanted):
        notes.append(f'{first_few([x for x in wanted if x not in points])}: {name} has no gauge there')
    if params['give'] == 'interface':
        point = [float(each) for each in project[params['component']].reference_point(project)]
        interface = _rigid_points(project, nodes, point, points)
        points = tuple(each.label for each in interface.sensors)
    return _Lab(lab, gauges, points, interface, point, tuple(notes))


def _by_frfs(params: Mapping[str, Any], frfs: _Frfs, targets: Sequence[str], low: float, high: float
             ) -> cm.Reached:
    """The route through FRFs in one band."""
    return cm.by_frfs(frfs.at, targets, low, high, interface=frfs.interface,
                      inverse=params['inverse'], truncation=params['truncation'],
                      weight=params['weight'])


class _Held(NamedTuple):
    """What the lab's gauges give: the lab test `at` the gauges and the points, None with `why`; the
    interface points as a rigid body, for its motions, with the reference point; and what is said."""

    at: cm.LabAt | None
    why: str = ''
    interface: tc.RigidGeometry | None = None
    point: list[float] | None = None
    notes: tuple[str, ...] = ()

    @property
    def span(self) -> tuple[float, float] | None:
        return None if self.at is None else (float(self.at.lines[0]), float(self.at.lines[-1]))


def _lab_gauges(project: Any, params: Mapping[str, Any], channels: Sequence[str],
                targets: Sequence[str]) -> _Held:
    """What the lab's gauges have to work with for these gauges and this component."""
    name = params['lab']
    if not name:
        return _Held(None)
    lab = _lab_at(project, params, channels, targets)
    if isinstance(lab, str):
        return _Held(None, lab)
    s, at = lab.matrix.at(lab.gauges), lab.matrix.at(lab.points)
    good = np.real(np.einsum('kii->k', s)) > 0.0
    if good.sum() < 2:
        return _Held(None, f'{name} has fewer than two lines with a level at the gauges')
    whole = np.flatnonzero(good)
    holes = int(whole[-1] - whole[0] + 1 - whole.size)
    notes = [*lab.notes, *([(
        f'{count_of(holes, "line")} of {name} inside its span {"has" if holes == 1 else "have"} no level at '
        'the gauges, and the lab test is read across there')] if holes else [])]
    return _Held(cm.LabAt(lab.matrix.f[good], lab.gauges, s[good], lab.points, at[good], name,
                          tuple(_runs_behind(project, name)), _simulated(project, name)),
                 '', lab.interface, lab.point, tuple(notes))


def _to_the_lines(bands: list[dict[str, Any]], frfs: _Frfs, lab: _Held) -> list[str]:
    """Hold each band by FRFs, or by the lab's gauges, to their lines, since neither is read past them. A
    band that meets it there and gives a number on any line goes on to where it begins; a stated one
    does not, since a person said where it holds. What is said of each."""
    said: list[str] = []
    bands.sort(key=lambda each: each['low'])
    for k, each in enumerate(bands):
        held: _Frfs | _Held = lab if each['route'] == 'lab' else frfs
        span = held.span
        if each['route'] not in _BY_LINES or span is None:
            continue
        name = held.at.read
        if each['route'] != 'lab':
            each['route'] = frfs.route
        for end, other, at in (('low', k - 1, span[0]), ('high', k + 1, span[1])):
            now = each[end]
            past = now < at if end == 'low' else now is None or now > at
            if not past:
                continue
            if each['high'] is not None and each['high'] <= span[0] or each['low'] >= span[1]:
                raise Needs(f'{cm.span_said(each["low"], each["high"])}: {name} holds '
                            f'{cm.span_said(*span)}, and nothing is extrapolated', 'bands',
                            'lab' if each['route'] == 'lab' else 'frfs')
            beyond = 'under' if end == 'low' else 'over'
            meets = 'high' if end == 'low' else 'low'
            each[end] = at
            if 0 <= other < len(bands) and bands[other][meets] == now \
                    and bands[other]['route'] not in (*_BY_LINES, 'stated'):
                bands[other][meets] = at
                said.append(f'{name} holds {cm.span_said(*span)}: {beyond} that the '
                            f'{cm.ROUTES[bands[other]["route"]].lower()} band goes on')
            else:
                if now:                         # an end that was typed
                    cut = each.setdefault('cut', {'asked': [each['low'], each['high']], 'holds': [*span]})
                    cut['asked'][end == 'high'] = now
                said.append(f'{name} holds {cm.span_said(*span)}: what a record has {beyond} '
                            'that is left out, unless another band takes it')
    return said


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
    if params['give'] == 'interface':
        kind, targets = 'interface', list(tc.MOTIONS)
    else:
        kind = 'points'
        nodes, notes = _points_of(held, params['give'])
        targets = [f'{each["node"]}{axis}+' for each in nodes for axis in 'XYZ']
        if len(set(targets)) < len(targets):
            raise refused('two of the points are nodes of one number in two geometries, and a '
                          'matrix could not tell them apart', detail=of_param('component'))
    by_direct = cm.direct(channels, targets)
    sensed = _sensed(channels)
    by_zone = cm.zone(sensed, targets)
    why = _why_not_placed(project, held, params, nodes)
    if why:
        return _Layout(channels, targets, by_direct, None, why, [], None, notes, by_zone)
    # the reader refuses a rotational gauge and one its geometry does not place: those are left out
    placed = [dof for dof, hit in zip(channels, dof_arrow_vectors(
        project[params['geometry']], channels), strict=True)
        if hit is not None and 'R' not in dof.upper()]
    lost = [each for each in channels if each not in placed]
    if not placed:
        return _Layout(channels, targets, by_direct, None,
                       f'{params["geometry"]} places no gauge of the region', [], None, notes,
                       by_zone)
    if lost:
        notes.append(f'the rigid body is fitted without {first_few(lost)}, which '
                     f'{params["geometry"]} does not place as '
                     + ('a gauge in one direction' if len(lost) == 1 else 'gauges in one direction'))
    at = held.reference_point(project)
    typed = ', '.join(repr(float(each)) for each in at)
    gauges = mimo._geometry(project, params['geometry'], placed, typed)
    points = None
    if kind == 'points':
        points = _rigid_points(project, nodes, at)
        others = sorted({each['geometry'] for each in nodes} - {params['geometry']})
        if others:
            notes.append(f'the points are of {", ".join(others)}, whose coordinates are taken to be '
                         f'those of {params["geometry"]}')
    center = np.mean([place_of(each, project) for each in held.interface], axis=0) \
        if held.interface and _in_meters(project, held.interface) else None
    by_rigid = cm.rigid(gauges, targets, points, center)
    return _Layout(channels, targets, by_direct, by_rigid, '', placed, [float(each) for each in at],
                   notes, cm.zone(sensed, targets, gauges, points, by_rigid),
                   cm.nearest(gauges, targets, points))


def _sensed(channels: Sequence[str]) -> list[str]:
    """The gauges that sense an acceleration along a direction, and not a rotation."""
    return [each for each in channels if not mimo._is_rotation(each)]


class _Record(NamedTuple):
    """A field matrix as the share of it is asked: its lines, and its density at the gauges, SI."""

    name: str
    f: np.ndarray
    s: np.ndarray


def _records(project: Any, params: Mapping[str, Any], gauges: Sequence[str], what: str
             ) -> tuple[list[_Record], list[str]]:
    """(the field matrices named, or the one a modal band is checked with, at the `gauges` something
    reads; what is said of one without them, by `what` is then not judged)."""
    from .ops_specify_map_check import _read

    names = mimo._named_once(mimo._lines(params['records']))
    if gone := [each for each in names if each not in project]:
        raise Needs(f'the project has no object {gone[0]!r}', 'records')
    if not gauges:
        return [], []
    out, said = [], []
    for name in names or ([params['check']] if params['check'] else []):
        field = _read(project, name, 'records')
        missing = [each for each in gauges if each not in field.dofs]
        if missing:
            said.append(f'{name} does not have {first_few(missing)}, so {what} is not judged')
            continue
        out.append(_Record(name, field.f, field.at(gauges)))
    return out, said


def _share_between(one: cm.Reached, records: Sequence[_Record], low: float, high: float
                   ) -> list[tuple[str, float | None, str]]:
    """(field record, the share of it a band by FRFs carries from `low` to `high`, None with why)."""
    out = []
    for each in records:
        here = (each.f >= low) & (each.f <= high) & fm.within(one.beside['lines'], each.f)
        out.append((each.name, *(cm.share_in(one.conditions, one.beside['lines'], one.beside['directions'],
                                             each.f[here], each.s[here]) if here.any() else
                                 (None, 'not judged: it has no line there'))))
    return out


def _by_share(params: Mapping[str, Any], frfs: _Frfs, targets: Sequence[str],
              records: Sequence[_Record]) -> cm.ByShare | None:
    """The route through FRFs as a suggestion weighs it, by the record it carries least of."""
    if frfs.at is None:
        return None
    whole = _by_frfs(params, frfs, targets, *frfs.span)

    def share(low: float, high: float) -> tuple[float | None, str]:
        if not records:
            return None, ('how much of the field the map through FRFs carries is not known: name a field '
                          'matrix')
        held = _share_between(whole, records, low, high)
        judged = [each[1] for each in held if each[1] is not None]
        return (min(judged), '') if judged else (None, ('the share of the field the map through FRFs '
                                                 f'carries is {held[0][2]}'))

    return cm.ByShare(frfs.route, *frfs.span, whole.missed,
                      lambda low, high: _by_frfs(params, frfs, targets, low, high), share)


# ---- what is suggested --------------------------------------------------------------------------


def _event_below(event: Any, high: float, meets: bool) -> Any:
    """The matrix a modal band is checked with, without the line at its upper end where another band
    `meets` it there: that line is the upper one's, in the check as where the map is applied."""
    if isinstance(event, str) or not meets:
        return event
    below = event[0] < high
    return event[0][below], event[1][below]


def _modal_at(params: Mapping[str, Any], modal: _Modal, targets: Sequence[str],
              low: float, high: float) -> cm.Reached | str:
    """The modal route in a band to suggest, or why it gives nothing: by the rule of modes on the
    form where its number is typed, and else by the modes within a factor of 2 of the band, or the
    nearest where those are more than leave room to leave a point of gauges out. A band whose gauges
    do not resolve its modes is not suggested, so no weight is read."""
    from hertzforge.core.field_to_lab import ModeRule

    shapes = modal.shapes
    if shapes is None:
        return modal.why
    if params[params['rule']]:
        rule = mimo._rule(params)
    else:
        rule = ModeRule(factor=2.0)
        picked = rule.pick(shapes.modes, max(low, 1e-9), high)
        room = shapes.room - int((shapes.modes == 0.0).sum())
        if room < 1:
            return 'the gauges leave no room for an elastic mode with a point left out'
        if (shapes.modes[picked] > 0.0).sum() > room or not (shapes.modes[picked] > 0.0).any():
            rule = ModeRule(nearest=room)
    try:
        return cm.modal(shapes, targets, low, high, rule, interface=modal.interface,
                        event=_event_below(modal.event, high, True),
                        allowed_db=params['allowed_db'] if params['check'] else 0.0)
    except Needs as error:
        return str(error).removeprefix(f'{cm.span_said(low, high)}: ')


def _gaps(asked: Sequence[Mapping[str, Any]], typed: Sequence[Mapping[str, Any]]
          ) -> list[tuple[float, float | None]]:
    """The parts of the spans to suggest for that no typed band takes."""
    out = []
    for each in asked:
        at, top = each['low'], each['high']
        for band in sorted(typed, key=lambda one: one['low']):
            if at is None or (band['high'] is not None and band['high'] <= at) or (
                    top is not None and band['low'] >= top):
                continue
            if band['low'] > at:
                out.append((at, band['low']))
            at = band['high']
        if at is not None and (top is None or at < top):
            out.append((at, top))
    return out


def _data_end(project: Any, params: Mapping[str, Any]) -> float | None:
    """The last line of the field matrices named, or of the one a modal band is checked with: where a
    split of a span with no upper end stops, since past it there is nothing to map. None without any."""
    from .ops_specify_map_check import _read

    names = mimo._named_once(mimo._lines(params['records'])) or [params['check']]
    ends = [float(_read(project, name, 'records').f[-1]) for name in names if name in project]
    return max(ends, default=None)


def _to_the_end(spans: Sequence[tuple[float, float | None]], end: float | None
                ) -> list[tuple[float, float | None]]:
    """The spans to suggest for, one with no upper end up to the `end` of the data."""
    return [(low, end if high is None and end is not None and low < end else high) for low, high in spans]


def _suggested(params: Mapping[str, Any], layout: _Layout, modal: _Modal,
               elastic: cm.Elastic | None, spans: Sequence[tuple[float, float | None]],
               by_share: cm.ByShare | None = None) -> list[cm.Proposed]:
    """The package's own split of each span (`core.component_map.suggest`)."""
    top = 0.0 if modal.shapes is None else float(modal.shapes.modes.max())
    return [each for low, high in spans for each in cm.suggest(
        low, high, elastic=elastic, by_direct=layout.by_direct, by_rigid=layout.by_rigid,
        no_rigid=layout.no_rigid, by_nearest=layout.by_nearest, by_zone=layout.by_zone,
        modal_at=lambda a, b: _modal_at(params, modal, layout.targets, a, b), modal_top=top,
        by_share=by_share)]


def _suggestion_table(suggested: Sequence[cm.Proposed]) -> dict:
    """The split suggested, each band with its reason and as it would be typed."""
    rows = []
    for each in suggested:
        span = cm.span_said(each.low, each.high)
        typed = '' if not each.low and each.high is None else (
            f'{each.low:.6g}-{"" if each.high is None else format(each.high, ".6g")}: ')
        rows.append([span[0].upper() + span[1:], cm.ROUTES[each.route],
                     each.why[0].upper() + each.why[1:], typed + each.route])
        if each.beside:
            top = '' if each.high is None else format(each.high, '.6g')
            rows.append([rows[-1][0], cm.ROUTES[each.beside], ('As good a choice here as the row above, '
                         f'which "suggested" takes. {cm.SHARE_IS_NOT_PROOF}'),
                         f'{each.low:.6g}-{top}: {each.beside}'])
    return v.table('Suggested', ('Band', 'Route', 'Why', 'As Typed'), rows)


def _made(project: Any, params: Mapping[str, Any], layout: _Layout, bands: list[dict[str, Any]],
          elastic: cm.Elastic | None, modal: _Modal,
          by_modal: Sequence[cm.Reached | Needs | None],
          frfs: _Frfs = _Frfs(None),  # noqa: B008  (neither changes)
          lab: _Held = _Held(None)) -> cm.ComponentMap:  # noqa: B008
    """The map of these bands, with every target all of them reach; `by_modal` is what
    `_modal_bands` gives of them."""
    if layout.by_nearest is None and any(each['route'] == 'nearest' for each in bands):
        raise Needs(f'the nearest gauge needs where the gauges are: {layout.no_rigid}', 'geometry')
    whole = {'direct': layout.channels, 'rigid': layout.placed, 'nearest': layout.placed,
             'zone': _sensed(layout.channels),
             'modal': list(modal.shapes.gauges) if modal.shapes else [],
             **dict.fromkeys(cm.BY_FRFS, list(frfs.at.gauges) if frfs.at else []),
             'lab': list(lab.at.gauges) if lab.at else []}
    if lab.at is None and any(each['route'] == 'lab' for each in bands):
        raise Needs('a band by the lab\'s gauges cannot be made: ' + (
            lab.why or 'name the lab test\'s matrix'), 'lab', 'component')
    if frfs.at is None and any(each['route'] in cm.BY_FRFS for each in bands):
        raise Needs('a band by FRFs cannot be made: ' + (
            frfs.why or 'name the FRFs to the gauges and to the component, or the lab test\'s matrix'),
                    'frfs', 'lab', 'component')
    if layout.by_rigid is None and any(each['route'] == 'rigid' for each in bands):
        raise Needs(f'a rigid band needs where the gauges are: {layout.no_rigid}', 'geometry')
    if modal.shapes is None and any(each['route'] == 'modal' for each in bands):
        raise Needs(f'a modal band cannot be made: {modal.why}', 'shapes', 'component')
    for one in by_modal:
        if isinstance(one, Needs):
            raise one
    reached = [cm.stated(each['stated'], layout.targets) if each['route'] == 'stated' else
               each.get('reached') or _by_frfs(params, frfs, layout.targets, each['low'], each['high'])
               if each['route'] in cm.BY_FRFS else
               cm.by_lab(lab.at, layout.targets, each['low'], each['high'], lab.interface)
               if each['route'] == 'lab' else
               {'direct': layout.by_direct, 'rigid': layout.by_rigid, 'modal': one,
                'nearest': layout.by_nearest, 'zone': layout.by_zone}[each['route']]
               for each, one in zip(bands, by_modal, strict=True)]
    kept, left = cm.across([((each['low'], each['high']), one) for each, one in
                            zip(bands, reached, strict=True)], layout.targets)
    if not kept:
        raise Needs('no target is reached in every band: '
                    + '; '.join(dict.fromkeys(left.values())), 'bands', 'region')
    read: set[str] = set()
    for each, one in zip(bands, reached, strict=True):
        read |= {term['channel'] for term in each['stated'] if 'channel' in term}
        if each['route'] in ('rigid', 'modal', *_BY_LINES):
            read |= set(whole[each['route']])
        elif each['route'] != 'stated':
            read |= {whole[each['route']][k] for k in np.flatnonzero(one.matrix[kept].any(axis=0))}
    strange = sorted(read - set(layout.channels))
    if strange:
        raise Needs(f'{first_few(strange)} is not a gauge of {params["region"]}, so its level '
                    'cannot be read', 'bands', 'region')
    inputs = [each for each in layout.channels if each in read]
    who = _who_chose(params, ('component', 'region', 'geometry', 'give', 'bands', 'first_mode',
                              'shapes', 'shapes_of', 'rule', 'nearest', 'factor', 'regularize',
                              'check', 'allowed_db', 'frfs', 'lab', 'inverse', 'truncation', 'weight',
                              'records', 'basis'))
    held = []
    for each, one in zip(bands, reached, strict=True):
        # one suggested is the package's choice, whoever asked for the suggestion
        band = {**{key: value for key, value in each.items() if key != 'reached'},
                'chosen': {'by': 'default'} if 'reached' in each else who['bands'],
                'conditions': {**one.conditions, **({'cut': each['cut']} if 'cut' in each else {})}}
        if each['route'] != 'stated':
            of = whole[each['route']]
            if each['route'] == 'lab':
                band['matrix'] = one.matrix[:, kept][:, :, kept]
            else:
                matrix = np.zeros((*one.matrix.shape[:-2], len(kept), len(inputs)), one.matrix.dtype)
                for column, name in enumerate(of):
                    if name in inputs:
                        matrix[..., inputs.index(name)] = one.matrix[..., kept, column]
                band['matrix'] = matrix
            for what, array in one.beside.items():
                band[what] = array if what == 'lines' else _at_inputs(array, of, inputs)
                if what == 'at_gauges':         # by them both ways
                    band[what] = np.swapaxes(_at_inputs(np.swapaxes(band[what], 1, 2), of, inputs), 1, 2)
        held.append(band)
    used = {each['route'] for each in bands}
    checking = 'modal' in used or any('reached' in each for each in bands)
    roles = ('component', 'region', 'geometry', 'shapes', *(('check',) if checking else ()),
             *(('frfs',) if used & set(cm.BY_FRFS) and not frfs.at.responses else ()),
             *(('lab',) if 'lab' in used or used & set(cm.BY_FRFS) and frfs.at.responses else ()))
    return cm.ComponentMap(
        'interface' if params['give'] == 'interface' else 'points', inputs,
        [layout.targets[k] for k in kept], held,
        made_from=[{'as': role, 'name': params[role], 'sha256': content_hash(project[params[role]])}
                   for role in roles if params[role]]
        # a field matrix the split was suggested by is part of what the map rests on
        + [{'as': 'record', 'name': name, 'sha256': content_hash(project[name])}
           for name in mimo._lines(params['records'])
           if frfs.at is not None and any('reached' in each for each in bands)],
        reference_point=(layout.point or modal.point or frfs.point or lab.point)
        if 'rigid' in used or params['give'] == 'interface' else None,
        left_out=left, elastic=elastic, chosen=who,
        made_with={key: value for key, value in params.items() if key not in ('name', 'keep')})


def _at_inputs(array: np.ndarray, of: Sequence[str], inputs: Sequence[str]) -> np.ndarray:
    """What a band holds of the gauges `of`, lines by them, at the map's inputs, zero at one it does
    not read."""
    out = np.zeros((len(array), len(inputs), *array.shape[2:]), array.dtype)
    out[:, [inputs.index(each) for each in of]] = array
    return out


# ---- how it is shown ----------------------------------------------------------------------------


def _frf_rows_shown(params: Mapping[str, Any], frfs: _Frfs, targets: Sequence[str]
                    ) -> list[cm.Route]:
    """The two routes through FRFs, over all the lines of those named."""
    one = None if frfs.at is None else _by_frfs(params, frfs, targets, *frfs.span)
    return cm.frf_routes(frfs.route, one, frfs.why, targets, frfs.span)


def _route_table(layout: _Layout, elastic: cm.Elastic | None, by_modal: Sequence[cm.Route],
                 by_frf: Sequence[cm.Route] = ()) -> dict:
    """The routes there are for these gauges, before one is chosen."""
    rows = []
    for each in cm.routes(layout.targets, layout.by_direct, layout.by_rigid, layout.no_rigid,
                          elastic, by_modal, by_frf, {'nearest': layout.by_nearest,
                                              'zone': layout.by_zone}):
        runs = ('Yes' if not each.why else f'In part: {each.why}') if each.runs else \
            f'No: {each.why}'
        rows.append([cm.ROUTES[each.route], runs, ', '.join(each.reaches), each.holds, each.error])
    return v.table('Routes', ('Route', 'Can Run', 'What It Reaches', 'Band It Holds Over',
                              'What Is Known of Its Error'), rows)


#: the heading of the shares, which says what they do not show
_SHARES = 'Share of the Field\'s Motion at the Gauges That the Map Carries'


def _share_table(shares: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict]:
    """The share of each field record, an octave at a time; none where no band is by FRFs."""
    rows = []
    for name, held in shares.items():
        for each in held:
            share, why = each['share'], each['why']
            words = why[0].upper() + why[1:] if share is None else (
                'The map is incomplete. In simulation such a band was mostly wrong' if share < cm.SHARE_LOW
                else 'The map is incomplete' if share < cm.SHARE_HIGH else
                'Most of the motion is carried, which does not show that the map is right')
            rows.append([name, cm.span_said(each['low'], each['high']),
                         '' if share is None else f'{share:.2f}', words])
    return [v.table(_SHARES, ('Field Record', 'Band', 'Share', 'What It Says'), rows)] if rows else []


def _lab_table(differences: Mapping[str, Sequence[Mapping[str, Any]]]) -> list[dict]:
    """How far each field record is from the lab test at the gauges both have; none where no band is by
    the lab's gauges."""
    def said(value: float | None, form: str) -> str:
        return '' if value is None else format(value, form)

    rows = [[name, cm.span_said(each['low'], each['high']), said(each['level_db'], '+.2f'),
             said(each['left_db'], '.2f'), each['left_at'], said(each['coherence'], '.3f'),
             said(each['phase_deg'], '.1f'),
             {True: 'Yes', False: 'No: a known difference', None: 'Not known'}[each['matches']]]
            for name, held in differences.items() for each in held]
    return [v.table('Each Field Record Against the Lab Test at the Shared Gauges', (
        'Field Record', 'Band', 'Record Over Lab Test [dB]', 'Left Once Scaled, at Worst [dB]', 'At',
        'Coherence Error', 'Phase Error [°]', 'Match'), rows)] if rows else []


def _lab_shown(lab: _Held, records: Sequence[_Record]) -> list[dict]:
    """The same for the field matrices named, over all the lines of the lab test, before a map is
    made."""
    held = {}
    for each in records:
        here = fm.within(lab.at.lines, each.f)
        if here.sum() > 1:
            f = each.f[here]
            held[each.name] = cm.lab_difference(
                {'gauges': lab.at.gauges, 'read': lab.at.read}, lab.at.lines, lab.at.at_gauges, f,
                each.s[here], [mc.Span(a, b, 'lab') for a, b in cm.octaves(float(f[0]), float(f[-1]))])
    return _lab_table(held)


def _shares_shown(params: Mapping[str, Any], frfs: _Frfs, targets: Sequence[str],
                  records: Sequence[_Record]) -> list[dict]:
    """The share of each field matrix named over all the lines of the FRFs, before a map is made."""
    if frfs.at is None or not records:
        return []
    one = _by_frfs(params, frfs, targets, *frfs.span)
    held = {}
    for each in records:
        low, high = max(frfs.span[0], each.f[0]), min(frfs.span[1], each.f[-1])
        held[each.name] = [
            {'low': a, 'high': b, 'share': share, 'why': why} for a, b in cm.octaves(low, high)
            for _name, share, why in _share_between(one, [each], a, b)] if low < high else [
            {'low': low, 'high': low, 'share': None, 'why': 'not judged: it has no line of the FRFs'}]
    return _share_table(held)


def _band_table(made: cm.ComponentMap) -> dict:
    rows = []
    for each in made.bands:
        past = made.past(each)
        rests = past or {'rigid': 'Within the band suggested',
                         'direct': 'The gauge itself'}.get(each['route'], each['basis'])
        if each['route'] == 'modal':
            rests = '; '.join([*([past] if past else ()), cm.modal_error(each['conditions'])])
        if each['route'] in cm.BY_FRFS:
            rests = '; '.join([*([past] if past else ()), cm.frf_error(each['conditions']),
                               cm.FORCES_ALONE])
        if each['route'] == 'lab':
            rests = f'{each["conditions"]["read"]}, at the level of each field record. {cm.LAB_ALONE}'
        if each['route'] in cm.LEVEL_ALONE:
            rests = cm.alone_said(each['route'], each['conditions'])
        if each['why']:
            rests = f'{rests}. Suggested: {each["why"]}'
        rests = rests[0].upper() + rests[1:] if past or each['route'] in (
            'modal', *cm.BY_FRFS) else rests
        span = cm.span_said(each['low'], each['high'])
        rows.append([span[0].upper() + span[1:], cm.ROUTES[each['route']],
                     ' and '.join(map(cm.term_said, each['stated'])), rests])
        rows += [[cm.span_said(a, b), 'None', '',
                  'No route: the level there is drawn between the bands beside it']
                 for a, b in made.gaps() if a == each['high']]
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
        *(v.row('Stretched' if each['route'] in ('modal', *cm.BY_FRFS) else
                'Past the band suggested' if made.elastic else 'Not judged',
                f'{cm.span_said(each["low"], each["high"])}: {said}', None, 'warn')
          for each in made.bands if (said := made.past(each)))]


def map_views(project: Any, name: str) -> list[dict]:
    """A saved map to look at: its bands, each last check of it, the share of each field record that
    is still in the project, and what stood in the component's place."""
    from .ops_specify_component import _component_views
    from .ops_specify_map_check import _tables

    held: cm.ComponentMap = project[name]
    role = held.read('component')
    of = role['name'] if role else ''
    changed = held.changed_since(project)
    rows = [*([v.row('Component', of, None, 'info')] if of else ()), *_map_rows(held),
            *([v.row('Changed since it was made', ', '.join(changed), None, 'warn')] if changed else ()),
            *(v.row('Rests on what is out of date', f'{each}: {why}', None, 'warn')
              for each, why in held.out_of_date(project).items())]
    checks = []
    for lab, check in {each['with']['name']: each for each in held.checks}.items():
        rows += [v.row(f'Checked against {lab}', check['verdict'], None,
                       'pass' if check['status'] == 'passed' else 'warn'),
                 v.row('What that check rests on', check['rests_on'], None,
                       'warn' if check['own_data'] or check['chosen_on_it'] else 'info')]
        checks += [{**each, 'title': f'Against {lab}: {each["title"]}'} for each in _tables(check)
                   if each['title'] == 'By Band']
    if not held.checks:
        rows.append(v.row('Checked', 'Not checked against a lab test', None, 'warn'))
    stood = [each for each in _component_views(project, of) if each['view'] == 'table'] \
        if of in project else []
    return [v.reading(name, rows), _band_table(held), *checks, *_share_table(_shares_held(project, held)),
            *stood]


def _shares_held(project: Any, held: cm.ComponentMap) -> dict[str, list[dict[str, Any]]]:
    """The share of each field matrix a map was made with, those that are in the project and have
    every gauge it reads."""
    from .ops_specify_map_check import _read

    out = {}
    for name in mimo._named_once(mimo._lines(str(held.made_with.get('records') or ''))):
        if name in project:
            field = _read(project, name, 'records')
            if set(held.inputs) <= set(field.dofs):
                out[name] = held.shares(field.f, field.at(held.inputs))
    return out


def make_component_map(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.make_component_map`: the routes for these gauges and, with bands typed, the map."""
    agent = acting.agent()
    typed_bands = _band_lines(params['bands'])
    bands = [each for each in typed_bands if each['route'] != SUGGESTED]
    asked = [each for each in typed_bands if each['route'] == SUGGESTED]
    if agent is not None and (params['basis'].strip() or any(
            each['route'] == 'stated' for each in bands)):
        raise refused('a stated level and its basis are a person\'s judgement; agent '
                      f'"{agent}" may not state them. Leave that band out, or ask a person to make '
                      'the map', 'person_only', of_param('bands', 'basis'))
    with core_refusals():
        elastic, notes = elastic_of(project, params)
        layout = _layout(project, params)
        typed = any(each['route'] == 'modal' for each in bands)
        # with nothing typed the form is only looked at, so an error allowed not typed yet is not
        # asked for
        modal = _modal_layout(project, params, layout.channels, layout.targets,
                              typed or bool(asked) or not bands and bool(params['allowed_db']))
        by_name = [each['route'] for each in bands if each['route'] in cm.BY_FRFS]
        frfs = _frf_layout(project, params, layout.channels, layout.targets, by_name)
        lab = _lab_gauges(project, params, layout.channels, layout.targets)
        try:
            held_to, off = _to_the_lines(bands, frfs, lab), []
        except Needs as error:
            if params['keep']:
                raise
            held_to, off = [], [error]
        records, unread = _records(project, params, frfs.at.gauges if frfs.at else (),
                                   'the share of it a map by FRFs carries')
        suggested = _suggested(params, layout, modal, elastic, _to_the_end(_gaps(
            asked if typed_bands else [{'low': 0.0, 'high': None}], bands), _data_end(project, params)),
            _by_share(params, frfs, layout.targets, records))
        by_lines = {each['route'] for each in bands} & set(_BY_LINES)
        two_runs = _two_runs(project, params, layout) if not typed_bands or by_lines - {'lab'} else []
        shares = _shares_shown(params, frfs, layout.targets, records) \
            if not typed_bands or asked or by_lines - {'lab'} else []
        if lab.at is not None and (not typed_bands or 'lab' in by_lines):
            beside, more = _records(project, params, lab.at.gauges, 'how far it is from the lab test')
            unread += more
            shares += _lab_shown(lab, beside)
        if asked:
            bands = sorted([*bands, *({
                'low': each.low, 'high': each.high, 'route': each.route, 'stated': [],
                'why': each.why, 'reached': each.reached} for each in suggested)],
                key=lambda each: each['low'])
        by_modal = _modal_bands(params, modal, layout.targets, bands)
        unmade = [*off, *(one for one in by_modal if isinstance(one, Needs))]
        table = _route_table(layout, elastic, cm.modal_routes(
            modal.shapes, modal.why, [
                ((each['low'], each['high']), str(one) if isinstance(one, Needs) else one)
                for each, one in zip(bands, by_modal, strict=True) if one is not None],
            layout.targets), [*_frf_rows_shown(params, frfs, layout.targets), cm.lab_route(
                None if lab.at is None else cm.by_lab(lab.at, layout.targets, *lab.span, lab.interface),
                lab.why, layout.targets, lab.span)])
        notes = [*notes, *layout.notes, *(modal.notes if typed or asked or not bands else ()),
                 *dict.fromkeys([*frfs.notes, *lab.notes]), *unread, *held_to,
                 *two_runs]
        if not bands:
            if params['keep']:
                raise Needs('say which route reaches each band, such as "rigid" for every line or '
                            '"20-60: rigid", or "suggested" for the split suggested', 'bands')
            return [table, *shares, _suggestion_table(suggested),
                    *([v.reading('Notes', v.notes(notes, 'warn'))] if notes else ())]
        _with_basis(bands, params['basis'])
        if unmade and not params['keep']:
            # shown, so that the form says what to change before the map is asked for
            return [table, *shares, v.reading('Not made yet', v.notes([*map(str, unmade), *notes], 'warn'))]
        made = _made(project, params, layout, bands, elastic, modal, by_modal, frfs, lab)
        name = text(params['name']).strip() or f'{params["component"]} from {params["region"]}'
    rows = [*v.notes(notes, 'warn')]
    if params['keep']:
        asked, name = name, project.add(name, made)
        if name != asked:
            rows.insert(0, v.row('Beside', _beside_the_old(project, asked, name), None, 'warn'))
        rows.insert(0, v.row('Added', name, None, 'info'))
    return [table, *shares, *([_suggestion_table(suggested)] if asked else ()), _band_table(made),
            v.reading(name, [*rows, *_map_rows(made)])]


def _beside_the_old(project: Any, old: str, new: str) -> str:
    """That a map was made beside one whose name it was asked under, and what still reads the old."""
    from hertzforge.core.derivation import DerivationRecord

    reads = [called for called, record in project.items() if isinstance(record, DerivationRecord)
             and any(record.aliases.get(each['name'], each['name']) == old
                     for step in record.steps for each in step['reads'])]
    return (f'{old} was in the project already and stays as it was, and this map is {new}. ' + (
        f'{first_few(reads)} still read{"s" * (len(reads) == 1)} {old}: run Derive for a Component with '
        f'{new} to use this one' if reads else f'No derivation reads {old}'))


def made_again(project: Any, name: str) -> None:
    """Make a map again from what it was made from as that is now, with the values it was made with
    and who chose them, in its place and under its name; then each check of it, against the same
    lab test. ValueError, in words, for a map that does not say what it was made with."""
    from .ops_specify_map_check import CHECK_MAP
    from .redo import in_place_of

    held: cm.ComponentMap = project[name]
    if not held.made_with:
        raise ValueError(f'{name} does not say what it was made with: make it again with Make Map '
                         'to Component')
    with in_place_of(project, [name]):
        run_operation(project, MAKE, {**held.made_with, 'name': name, 'keep': True})
    made: cm.ComponentMap = project[name]
    made.chosen, made.notes = dict(held.chosen), held.notes
    for band in made.bands:
        was = next((each for each in held.bands if all(
            each[key] == band[key] for key in ('low', 'high', 'route'))), None)
        if was is not None:
            band['chosen'] = dict(was['chosen'])
    for check in held.checks:
        if check.get('made_with'):
            run_operation(project, CHECK_MAP, {**check['made_with'], 'map': name})
            made.checks[-1]['chosen'] = dict(check['chosen'])


# ---- applying it --------------------------------------------------------------------------------


class _Mapped(NamedTuple):
    """One matrix taken to the component: the object `made`, how it is drawn, and what is said."""

    name: str
    made: Any
    shown: rm.ReferenceMatrix
    reached: str
    checked: str
    routes: dict[str, Any]
    notes: list[str]
    shares: list[dict[str, Any]]
    against_lab: list[dict[str, Any]]
    findings: list[SpecifyFinding]


def _histories(project: Any, names: Sequence[str]) -> bool:
    """Whether what is named is time histories, or matrices; anything else is refused in words."""
    from hertzforge.core.data import Psd, Specification, TimeHistory

    for name in names:
        if name not in project:
            raise refused(f'the project has no object {name!r} to map', detail=of_param('source'))
        if not isinstance(project[name], (Psd, Specification, TimeHistory)):
            raise refused(f'{name} is not a spectral density matrix or a time history: map the matrix '
                          'or the history it was made from', detail=of_param('source'))
    of = [isinstance(project[name], TimeHistory) for name in names]
    if any(of) and not all(of):
        raise refused('matrices and time histories are mapped in a step each: name the ones of one kind',
                      detail=of_param('more'))
    return all(of)


def _map_one(project: Any, held: cm.ComponentMap, map_name: str, name: str) -> _Mapped:
    """One matrix through the map (`ComponentMap.apply`), at the lines the data fills."""
    f, dofs, matrix, notes = mimo._field(project, name)
    missing = [each for each in held.inputs if each not in dofs]
    if missing:
        raise Needs(f'{name} does not have {first_few(missing)}, which {map_name} reads', 'source')
    f, matrix = mimo._filled(f, matrix, band_ends.ends_of(project, name).band)
    at = [dofs.index(each) for each in held.inputs]
    density = matrix[:, at][:, :, at] * si_factor(mimo.UNITS['acceleration']) ** 2
    out = held.apply(f, density)
    if out.frequency.size < 2:
        raise Needs(f'{map_name} holds {count_of(out.frequency.size, "line")} of {name}: its bands '
                    f'are {", ".join(cm.span_said(x["low"], x["high"]) for x in held.bands)}', 'map')
    shares, against_lab = held.shares(f, density), held.against_lab(f, density)
    first, top = float(out.frequency[0]), float(out.frequency[-1])
    here = [each for k, each in enumerate(held.bands) if (out.band == k).any()]
    reached, checked = held.reached(top, first), '; '.join(filter(None, (
        held.checked(top, first), held.lab_said(top, first))))
    notes += out.notes + [f'{cm.span_said(each["low"], each["high"])}: {held.past(each, top)}'
                          for each in here if held.past(each, top)]
    if held.checked(top, first):
        # a simulated case passed two bands whose worst target was 8.2 dB off
        notes.append(cm.NOT_A_BOUND)
    made = mimo._marked(project, mimo._object_like(
        project[name], out.frequency, out.density, held.targets,
        f'{name} at the component by {map_name}', mimo._label(project, [name])), [name],
        reached=reached, check=(checked or cm.NOT_CHECKED) if reached else '')
    averages = mimo._averages_of(project[name], 'acceleration')
    if averages is None:
        notes.append(f'{name} does not say how many averages it is worth, so the mapped matrix '
                     'does not either')
    elif any(each['route'] != 'stated' for each in here):
        made.statistical_dof = np.full(made.num_records, 2.0 * averages)
        notes.append(f'{averages:.4g} averages, inherited from {name}: they stand for the '
                     'measurement\'s scatter and not for the map\'s error'
                     + (', nor for a stated level' if 'stated' in reached else '')
                     + (', nor for the lab test\'s own' if any(
                         each['route'] == 'lab' for each in here) else ''))
    turned = [cm.quantity_of(each) != 'acceleration' for each in held.targets]
    scale = np.array([1.0 if each else si_factor('g') for each in turned])
    shown = rm.ReferenceMatrix(
        out.frequency, out.density / np.outer(scale, scale), tuple(held.targets),
        tuple('rad/s**2' if each else 'g' for each in turned), 'levels', 'mapped', {})
    return _Mapped(name, made, shown, reached, checked, {
        cm.span_said(each['low'], each['high']): {
            'route': each['route'], **({'stated': [cm.term_said(x) for x in each['stated']],
                                        'basis': each['basis']} if each['route'] == 'stated' else {}),
            **({'conditions': each['conditions']} if each['route'] in (
                'modal', *_BY_LINES, *cm.LEVEL_ALONE)
               else {}),
            **({'suggested': each['why']} if each['why'] else {}),
            **({'past_the_band_suggested': held.past(each, top)} if held.past(each, top) else {})}
        for each in here}, notes, shares, against_lab,
        [*cm.share_findings(name, shares), *cm.lab_findings(name, against_lab)])


def _changed(project: Any, held: cm.ComponentMap, map_name: str) -> list[str]:
    """What the map was made from that is not in the project as it was."""
    return [f'{each["name"]} ' + ('is not in the project any more'
                                  if each['name'] not in project else 'has changed')
            + f' since {map_name} was {"checked with" if each["as"] == "check" else "made from"} it, '
              'and the map is used as it was made'
            for each in held.made_from if each['name'] not in project
            or content_hash(project[each['name']]) != each['sha256']]


def _kind_of(project: Any, params: Mapping[str, Any]) -> str:
    """The kind of the event a step is of; '' where it is of none."""
    record = project.get(params.get('derivation') or '')
    life = None if record is None else project.get(record.aliases.get(
        record.environment, record.environment))
    return next((each['kind'] for each in getattr(life, 'events', ())
                 if each['name'] == record.event), '')


def histories_to_component(project: Any, params: dict[str, Any], names: Sequence[str],
                           held: cm.ComponentMap, map_name: str) -> list[dict]:
    """Time histories through the map (`core.map_history`), each with its marks, its unit and the
    lines it holds, and the check of the arithmetic beside it."""
    with step_of(project, APPLY, params, 'reduce',
                 {'source': names[:1], 'more': names[1:], 'map': [map_name]}) as step:
        with core_refusals():
            kind = _kind_of(project, params)
            mapped = [history_at_component(project, held, map_name, name, kind) for name in names]
        place = f'at {(held.read("component") or {"name": "the Component"})["name"]}'
        since, added = _changed(project, held, map_name), []
        over = min(each.low for each in mapped), max(each.high for each in mapped)
        # a band that only begins where the histories end gives them nothing
        rests = [*(one for one in held.findings(map_name, *over)
                   if not one.bands or any(low < high for low, high in one.bands)),
                 *component_configuration.findings(project, held, map_name, names, *over)]
        for k, each in enumerate(mapped):
            added.append(mimo._added(project, after(each.name, place), each.made, each.name))
            step.produced.append(added[-1])
            step.of[added[-1]] = [each.name, map_name]
            mimo._quality(step, [*(rests if not k else ()), *each.findings],
                          list(dict.fromkeys([*since, *each.notes])), each.name,
                          route_of_each_band=each.routes,
                          waveform_mapped_hz=[each.low, each.high],
                          **({'left_out_check': each.checked} if each.checked else {}),
                          **({'share_of_the_field': each.shares} if each.shares else {}),
                          **({'against_the_mapped_matrix': each.arithmetic} if each.arithmetic else {}))
        if len(names) == 1:
            step.of.clear()                     # all that was read
        reached = list(dict.fromkeys(each.reached for each in mapped if each.reached))
        if reached:
            step.models.append(map_name)
        step.note = (f'a prediction and not a measurement: {"; ".join(reached)}' if reached else
                     'the gauges\' own values: every band is direct')
    title = added[0] if len(added) == 1 else f'{len(added)} time histories at the component'
    one = len(mapped) == 1
    rows = [*(row for each in added for row in mimo._made_row(project, each, [*names, map_name])),
            *(v.row('Rests on' + ('' if one else f', {each.name}'),
                    f'a prediction and not a measurement: {each.reached}' if each.reached else
                    'the gauges\' own values: every band is direct', None,
                    'warn' if each.reached else 'info') for each in mapped),
            *(v.row('Waveform mapped' + ('' if one else f', {each.name}'),
                    cm.span_said(each.low, each.high), None, 'info') for each in mapped),
            *_map_rows(held)]
    notes = [*since, *(note if one or each.name in note else f'{each.name}: {note}'
                       for each in mapped for note in each.notes)]
    return [v.reading(title, rows), _band_table(held), *arithmetic_table(mapped),
            *_share_table({each.name: each.shares for each in mapped}),
            *mimo._said([*rests, *(x for each in mapped for x in each.findings)], notes),
            *(traces(name, project[name]) for name in added)]


def map_to_component(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.map_to_component`: measured matrices, or time histories, taken from a region's
    gauges to the component by a map made before. All that is named is mapped alike, in one step, or
    none is."""
    names = mimo._named_once([params['source'], *mimo._lines(params.get('more') or '')])
    signals = _histories(project, names)
    map_name = params['map']
    held: cm.ComponentMap = project[map_name]
    with core_refusals():
        # a level an agent's import says a person stated is nobody's until a person confirms it
        refuse_waiting(map_name, held)
    if signals:
        return histories_to_component(project, params, names, held, map_name)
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
        findings = [mimo._before_mapping(project, name, _MAP_FIRST)
                    for name in names if mimo._is_reference(project[name])]
        # what the use of the map rests on, over the lines of every matrix together
        over = (min(each.shown.frequencies[0] for each in mapped),
                max(each.shown.frequencies[-1] for each in mapped))
        rests = [*held.findings(map_name, *over),
                 *component_configuration.findings(project, held, map_name, names, *over)]
        place = f'at {(held.read("component") or {"name": "the Component"})["name"]}'
        since = _changed(project, held, map_name)
        added = []
        for k, each in enumerate(mapped):
            added.append(mimo._added(project, after(each.name, place), each.made, each.name))
            step.produced.append(added[-1])
            step.of[added[-1]] = [each.name, map_name]
            mimo._quality(step, [*([*shared, *rests] if not k else []),
                                 *(x for x in findings if x.record_name == each.name),
                                 *each.findings],
                          list(dict.fromkeys([*since, *each.notes])), each.name,
                          route_of_each_band=each.routes,
                          **({'left_out_check': each.checked} if each.checked else {}),
                          **({'share_of_the_field': each.shares} if each.shares else {}),
                          **({'against_the_lab_test': each.against_lab} if each.against_lab else {}))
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
            *(v.row('Leave-one-out check' + ('' if len(mapped) == 1 else f', {each.name}'),
                    each.checked, None, 'info') for each in mapped if each.checked),
            *_map_rows(held)]
    plots = mimo.matrix_views(added[0], mapped[0].shown)
    for name, each in list(zip(added, mapped, strict=True))[1:]:
        plots += mimo.matrix_views(name, each.shown)[:1]
    notes = [*since, *(note if len(mapped) == 1 or each.name in note else f'{each.name}: {note}'
                       for each in mapped for note in each.notes)]
    return [v.reading(title, rows), _band_table(held),
            *_share_table({each.name: each.shares for each in mapped}),
            *_lab_table({each.name: each.against_lab for each in mapped}),
            *mimo._said([*shared, *findings, *rests, *(x for each in mapped for x in each.findings)],
                        notes), *plots]


OPERATIONS = all_whole((
    Operation(
        id=MAKE, title='Make Map to Component', workspace='specify',
        summary='How a component\'s motions are reached from the gauges of a region, a route for '
                'each band: a gauge that is there (direct), the gauges and the interface moving as '
                'one rigid body (rigid), the gauges fitted with the structure\'s mode shapes, a '
                'model\'s or a test\'s (modal), the FRFs of a lab test from its drives, or its matrix alone (measured), or '
                'of a model (predicted), what a lab test measured at the component, at the '
                'level of each field record (lab), the nearest gauge as it is (nearest), the highest level of the gauges with no coherence between targets (zone), or a level or '
                'factor a person states with its basis (stated). It shows first what each route can do for these gauges, and a split of '
                'the whole span with the reason for each band; type "suggested" to use it, alone or '
                'beside bands of your own, which it never changes. The rigid body '
                f'is suggested up to {cm.HOLDS_KNOWN:.2f} of the first elastic mode where that was '
                f'measured or typed by a person, and {cm.HOLDS_MODEL:.2f} where it is a model\'s '
                'that nobody has checked; both are from studies in simulation. A band past that is '
                'made all the same, and the map says how far past. A modal band is the matrix Map '
                'Field to Control Points uses for the same shapes, gauges and modes. Name a matrix of '
                'the event to check it by leaving each point of gauges out. Name field matrices to '
                'see how much of their motion a band by FRFs carries. It is a prediction either way.',
        params=(NAME, COMPONENT, REGION, GEOMETRY, TARGET, BANDS, FIRST_MODE, SHAPES, SHAPES_OF, RULE,
                mimo.NEAREST, mimo.FACTOR, REGULARIZE, CHECK, ALLOWED, FRFS, LAB, INVERSE, TRUNCATION,
                WEIGHT, RECORDS, BASIS, KEEP),
        outputs=('table', 'reading'), run=make_component_map, previews=True,
        previews_in_place=True, commits='keep', edits_when=lambda params: params['keep']),
    Operation(
        id=APPLY, title='Map to Component', workspace='specify',
        summary='Measured matrices, or time histories, taken from the gauges to the component by a map '
                'made before, one for each named. A history goes through the bands that give a waveform '
                '(direct, rigid, modal, measured, predicted) up to the first that gives a level alone, '
                'with no delay added and not across a gap, and says where it stops. Do this before the reference is derived. What a rigid body, '
                'mode shapes, FRFs or a stated level reached is a prediction and is marked so, with the route of each '
                'band; what a gauge at the target gave is that gauge\'s own.',
        params=(SOURCE, mimo.MAPPED_WITH, MAP, INSIDE),
        outputs=('spectrum', 'reading', 'table'), run=map_to_component, previews=True,
        preview_reads=mimo.preview_reads),
))
