"""Align Layout: a layout Infer Geometry made, set at the size and in
the frame of a geometry that holds some of its nodes, and shown there
before anything changes. It reads the two geometries and no signal."""

from __future__ import annotations

from typing import Any

import numpy as np

from hertzforge.core.geometry_alignment import Aligned, nearest_slide
from hertzforge.core.motion_geometry import AGREES

from . import views as v
from .descriptors import Operation, Param
from .ops_motion import MIRROR, expected, scene
from .protocol import core_refusals, refused

LAYOUT = Param('layout', 'Layout to align', 'enum', options_from='verb:align_layout')
KNOWN = Param('known', 'Geometry holding some of the nodes', 'enum',
              options_from='objects:geometry')
MODEL = Param('model', 'Model drawn behind the sensors', 'enum', default='',
              options_from='objects:geometry')
TOLERANCE = Param('tolerance', 'Known nodes agree within, of the widest distance', 'number',
                  default=2.0, unit='%', min=0.1, max=50.0)
KEEP = Param('keep', 'Move the layout', 'boolean', default=False)
#: how far each one-axis sensor is slid along its axis, in meters, as '90: 0.05, 100: -0.02':
#: set by clicking in the 3-D view where the sensor sits, and kept with the form
SLIDES = Param('slides', 'One-axis sensors slid along their axes', 'string', default='',
               in_view=True)
#: the place last clicked in the 3-D view, in meters, and the one already acted on: a click
#: is a place that is not the one seen, so the form run again does not act on it twice
X = Param('x', 'Clicked X', 'number', default=0.0, in_view=True)
Y = Param('y', 'Clicked Y', 'number', default=0.0, in_view=True)
Z = Param('z', 'Clicked Z', 'number', default=0.0, in_view=True)
SEEN = Param('seen', 'Place acted on', 'string', default='', in_view=True)
#: the one-axis sensor the arrow in the 3-D view is on (0: the first), and how far the arrow
#: was just dragged along its axis, in meters
HANDLE = Param('handle', 'One-axis sensor with the arrow', 'integer', default=0, in_view=True)
SLIDE_BY = Param('slide_by', 'Dragged along its axis', 'number', default=0.0, in_view=True)

#: from where the data puts a sensor to its known position (sRGB)
APART = (227, 122, 27)
ALIGN = 'project.align_layout'


def _slides(text: str) -> dict[int, float]:
    """{node: distance} from '90: 0.05, 100: -0.02', refused where a piece is not a node
    and a number."""
    out: dict[int, float] = {}
    for piece in filter(None, (part.strip() for part in text.split(','))):
        node, colon, distance = piece.partition(':')
        try:
            if not colon:
                raise ValueError(piece)
            out[int(node)] = float(distance)
        except ValueError:
            raise refused(f'{piece!r} is not a node and how far it is slid, as 90: 0.05') from None
    return out


def _handle(aligned: Aligned, node: int) -> int | None:
    """The one-axis sensor the arrow is on: `node` where it is one, or else the first; None
    where there is none."""
    sliding = [one.node for one in aligned.sensors if one.slides]
    return node if node in sliding else sliding[0] if sliding else None


def _clicked(params: dict[str, Any]) -> str:
    """The place the params hold as clicked, as `seen` keeps it."""
    return f"{params['x']:.9g}, {params['y']:.9g}, {params['z']:.9g}"


def _behind(project: Any, name: str, aligned: Aligned, known: str) -> Any:
    """The geometry to draw behind the sensors, refused where coordinates with a unit would
    be drawn with numbers of none."""
    model = project[name]
    if model.units_defined != (aligned.length_unit is not None):
        without, other = (name, known) if not model.units_defined else (known, name)
        raise refused(f'{without} has no length unit, so its coordinates cannot be drawn with '
                      f'those of {other}: define its units')
    return model


def _listed(nodes: tuple[int, ...]) -> str:
    return ', '.join(str(node) for node in nodes)


def _table(title: str, aligned: Aligned) -> dict:
    """The sensors where they would be, how far the data puts each known one from its known
    position, and which of the two it is given at."""
    unit = ' [m]' if aligned.length_unit else ''
    compared = bool(aligned.off)
    rows = []
    for one in aligned.sensors:
        axes = ' '.join('XYZ'[axis] for axis in one.axes)
        where = ('at its known position' if one.node in aligned.at_known
                 else 'known position not used' if one.node in aligned.left_out
                 else 'where the data puts it' if one.node in aligned.gap
                 else '' if aligned.relied else 'a guess')
        line = ('' if not one.slides or one.node in aligned.gap
                else f'slid along its {axes} to where it was put' if one.node in aligned.slid
                else f'anywhere along its {axes}')
        off = [aligned.off[channel.dof] for channel in aligned.channels
               if channel.node == one.node and channel.dof in aligned.off]
        rows.append([str(one.node), axes, *(f'{value:.6g}' for value in one.position),
                     '' if one.error is None else f'{one.error:.2g}',
                     f'{aligned.gap[one.node]:.2g}' if one.node in aligned.gap else '',
                     *([f'{max(off):.1f}' if off else ''] if compared else []),
                     '; '.join(filter(None, [where, line, one.note]))])
    return v.table(title, ['Node', 'Axes', f'X{unit}', f'Y{unit}', f'Z{unit}',
                           f'Expected error{unit}', f'From known position{unit}',
                           *(['Off [deg]'] if compared else []), 'Note'], rows)


def _readings(aligned: Aligned, known: str) -> list[dict]:
    """What the move was fitted to, what did not agree with it, and what is still open."""
    unit = 'm' if aligned.length_unit else None
    used, out = aligned.used, aligned.left_out
    most = max(aligned.gap[node] for node in used)
    rows = [v.row('Fitted to', f'{len(used)} of the {len(used) + len(out)} nodes of {known} with '
                  'sensors of two axes or more: one turn, one shift '
                  + ('and no change of size' if aligned.own_size else 'and one size'), None,
                  'warn' if out else 'pass'),
            v.row('Largest distance from a known position', most, unit,
                  'pass' if aligned.relied else 'warn')]
    rows += [v.row(f'Node {node} from its known position', aligned.gap[node], unit, 'warn')
             for node in out]
    held = [one.node for one in aligned.sensors if one.node in aligned.gap]
    kept = tuple(node for node in held if node not in aligned.at_known)
    if aligned.at_known:
        rows.append(v.row('At their known positions', f'{_listed(aligned.at_known)}: the data '
                          'does not contradict them', None, 'info'))
    if kept:
        rows.append(v.row('Where the data puts them', f'{_listed(kept)}: the data puts '
                          f'{"it" if len(kept) == 1 else "them"} further from the known position '
                          'than its own expected error explains', None, 'info'))
    if aligned.own_size:
        rows.append(v.row('Size', f'the layout\'s own, from its span; {known} would make it '
                          f'{aligned.size_ratio:.4g} times that', None,
                          'warn' if abs(aligned.size_ratio - 1.0) > 0.02 else 'pass'))
    if aligned.off:
        near = sum(angle <= AGREES for angle in aligned.off.values())
        rows.append(v.row('Directions', f'{near} of {len(aligned.off)} channels read within '
                          f'{AGREES:g} degrees of their directions in {known}. The sensors keep '
                          'the directions the data gives', None,
                          'pass' if near == len(aligned.off) else 'warn'))
    rows += expected(aligned.sensors)
    rows.append(v.row('Mirror image', 'open: the known nodes fit both images alike. Four that are '
                      'not in a plane settle it' if aligned.image_open else f'settled by {known}',
                      None, 'warn' if aligned.image_open else 'pass'))
    if aligned.sense_open:
        rows.append(v.row('Direction of the axes', 'open: every axis of every sensor may be '
                          'reversed at once, which fits the data as well. A geometry that '
                          'measures some of the nodes in the sensors\' own coordinate systems '
                          'settles it', None, 'warn'))
    if any(one.slides for one in aligned.sensors):
        rows.append(v.row('One-axis sensors', 'the data does not say where along its axis each '
                          'sits. One that is a known node is at the place nearest it. Click in '
                          'the 3-D view where another sits, on the model or beside it, and the '
                          'nearest slides along its axis to there, or drag the arrow on it'
                          + (f'. Slid: {_listed(tuple(aligned.slid))}' if aligned.slid else ''),
                          None, 'info'))
    return rows + v.notes(aligned.notes, 'warn')


def align_layout(project: Any, params: dict[str, Any]) -> list[dict]:
    """`project.align_layout`: a layout Infer Geometry made where a
    geometry that holds some of its nodes sets it
    (`Project.align_layout`). The first view is the sensors there,
    with a line from each to its known position where the two are apart
    and the model behind them; then the sensors as a table, and what
    agreed, what did not and what is still open. A click in the 3-D view
    slides the one-axis sensor nearest it along its axis to there, and the
    arrow on one is dragged. Apply moves the layout; without it nothing
    changes."""
    layout, known = params['layout'], params['known']
    settings = {'tolerance': params['tolerance'] / 100.0, 'mirror': params['mirror'],
                'slides': _slides(params['slides']) or None}
    # a place clicked that was not acted on yet: the one-axis sensor whose line passes nearest
    # it slides along its axis to there, and takes the arrow. The arrow dragged slides the
    # sensor it is on by that much. The form keeps how far, as `slides`
    clicked = _clicked(params)
    new_place = bool(params['seen']) and clicked != params['seen']
    if new_place or params['slide_by']:
        with core_refusals():
            before = project.geometry_alignment(layout, known, **settings)
            if new_place:
                node, along = nearest_slide(before, (params['x'], params['y'], params['z']))
            else:
                node, along = _handle(before, params['handle']), params['slide_by']
        if node is None:
            raise refused('no sensor of one axis is there to slide along its axis')
        slides = dict(settings['slides'] or {})
        slides[node] = slides.get(node, 0.0) + along
        settings['slides'] = slides
        params = {**params, 'seen': clicked, 'handle': node, 'slide_by': 0.0,
                  'slides': ', '.join(f'{n}: {d:.9g}' for n, d in slides.items())}
    with core_refusals():
        aligned = project.geometry_alignment(layout, known, **settings)
    model = _behind(project, params['model'], aligned, known) if params['model'] else None
    readings = _readings(aligned, known)
    if params['keep']:
        with core_refusals():
            project.align_layout(layout, known, **settings)
        readings.append(v.row('Moved', f'{layout} is at the size and in the frame of {known}',
                              None, 'info'))
    else:
        readings.append(v.row('Not moved', f'Apply moves {layout}', None, 'info'))
    truth = {int(node): np.asarray(xyz, dtype=float) for node, xyz in
             zip(project[known].node_id, project[known].node_xyz, strict=True)}
    drawn = scene(f'{layout} aligned to {known}', aligned.sensors,
                  [(channel, aligned.reads_along(channel)) for channel in aligned.channels],
                  aligned.length_unit,
                  lines={one.node for one in aligned.sensors if one.node not in aligned.gap},
                  model=model, marks=[(one.position, truth[one.node], APART)
                                      for one in aligned.sensors if one.node in aligned.gap
                                      and one.node not in aligned.at_known])
    handle = _handle(aligned, params['handle'])
    if handle is not None:
        # the params are the form's own, none of them a length, with the place last clicked as
        # the one seen, so that only a new click is acted on
        held = {key: params[key] for key in ('layout', 'known', 'model', 'tolerance', 'mirror',
                                             'slides', 'x', 'y', 'z')}
        held = {**held, 'keep': False, 'seen': _clicked(params), 'handle': handle}
        drawn['pick'] = v.picking(
            ALIGN, held, 'point', 'Click where a one-axis sensor sits and it slides along its '
            'axis to there, or drag the arrow on one',
            ids=[int(node) for node in drawn['node_ids']])
        one = aligned.sensor(handle)
        along = one.reads_along(one.axes[0])
        across = np.eye(3)[int(np.argmin(np.abs(along)))]
        across = across - (across @ along) * along
        across /= np.linalg.norm(across)
        # one arrow, along the axis: the sensor slides nowhere else and does not turn
        drawn['gizmo'] = v.gizmo(one.position, [along, across, np.cross(along, across)],
                                 {'op': ALIGN, 'params': held, 'values': {'x': 'slide_by'}})
    return [drawn, _table(f'Sensors of {layout}', aligned),
            v.reading(f'{layout} aligned to {known}', readings)]


OPERATIONS = (
    Operation(
        id=ALIGN, title='Align Layout', workspace='geometry',
        summary='A layout Infer Geometry made, moved as a whole to the size and the frame of a '
                'geometry that holds some of its nodes. The known nodes that agree with each '
                'other set the move, and one that does not is named and left out. Click or drag '
                'the arrow in the 3-D view to slide a sensor of one axis along it.',
        params=(LAYOUT, KNOWN, MODEL, TOLERANCE, MIRROR, SLIDES, X, Y, Z, SEEN, HANDLE, SLIDE_BY,
                KEEP),
        outputs=('shape3d', 'table', 'reading'), run=align_layout,
        edits=True, edits_when=lambda params: params['keep'], commits='keep',
        opens_previewed=True),
)
